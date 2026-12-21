"""Lite update protocol. Shipped as portable/update.py. No installer, extraction or shell commands."""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

MANIFEST = "opensmash-lite-release.json"
LOCAL = "portable-manifest.json"
RUNTIME = {"build/" + f for f in ("ssbu.exe", "SDL3.dll", "ssbu_glslang.dll", "isa.txt", "commit.txt",
                                 "yuzu/enet.dll", "yuzu/libzstd.dll")}
LAUNCHER = "OpenSmash.Launcher.exe"
SHELL = "OpenSmash.exe"
CATALOG = "portable/presets.json"
PRESETS = {"tools/lite_presets.py", "tools/std_plugins.py", CATALOG}
PLUGINS = {"nro_hook", "param_hook", "arcropolis", "one_slot_eff", "smashline",
           "the_csk_collection", "training_modpack"}
GROUPS = ("runtime", "launcher", "presets", "bootstrap")
LIMIT = 192 << 20
CHANNELS = ("stable", "testing")


def repo_name(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", value)
            or value.lower().removesuffix(".git") == "opensmash-ultimate/opensmash-ultimate" or value.endswith(".")):
        raise ValueError("Configure a Lite GitHub owner/repo or OPENSMASH_RELEASE_DIR")
    return value


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(0|[1-9]\d{0,8})(\.(0|[1-9]\d{0,8})){2}", value):
        raise ValueError("Expected a numeric x.y.z version")
    return tuple(map(int, value.split(".")))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def path_at(root, name):
    parts = name.split("/")
    for part in parts:
        if (not re.fullmatch(r"[\w. +()-]+", part) or part.endswith((" ", ".")) or part.startswith(".")
                or Path(part).is_reserved()):
            raise ValueError("Unsafe path " + name)
    target = root.joinpath(*parts)
    if target.resolve() != target.absolute() or any(p.is_symlink() or
            (getattr(p.lstat(), "st_file_attributes", 0) & 1024) for p in [target, *target.parents] if p.exists()):
        raise ValueError("Linked update path " + name)
    return target


def group(name):
    if name in RUNTIME:
        return "runtime"
    if name == SHELL:
        return "bootstrap"
    if name in PRESETS:
        return "presets"
    if name in (LAUNCHER, "media/opensmash.ico", "portable/support.py"):
        return "launcher"
    if re.fullmatch(r"(tools/(?:modmanager/(?:ui/)?)?[\w-]+\.(?:py|ps1|js|css|html)|locales/[\w.-]+\.json|launchers/[\w -]+\.bat)", name):
        return "launcher"
    raise ValueError("Unmanaged file " + name)


def catalog(data):
    obj = json.loads(data)
    if set(obj) != {"schema", "version", "dlls"} or obj["schema"] != 1 or not obj["dlls"].keys() <= PLUGINS:
        raise ValueError("Invalid preset catalog")
    version(obj["version"])
    for spec in obj["dlls"].values():
        if set(spec) != {"sha256", "translation"} or not all(re.fullmatch("[a-f0-9]{64}", v) for v in spec.values()):
            raise ValueError("Invalid preset digest")
    return obj


def plugin_payloads(root, data):
    # Only already translated, local DLLs. No DLL or NRO can occur in a release ZIP.
    for mod, spec in catalog(data)["dlls"].items():
        digest = spec["sha256"]
        dest = f"build/plugins/{mod}.dll"
        if sha(path_at(root, dest).read_bytes()) == digest:
            continue
        stamp = path_at(root, f"build/nro/{mod}/translation.sha256")
        if stamp.read_text().strip() != spec["translation"]:
            raise ValueError("Different plugin inputs: " + mod)
        local = path_at(root, "portable/plugin-cache/" + digest + ".dll")
        if not local.exists():
            print("Keeping installed plugin (local cache missing): " + mod, file=sys.stderr)
            continue
        payload = local.read_bytes()
        if sha(payload) != digest or not payload.startswith(b"MZ") or b"ssbu_plugin_module" not in payload:
            raise ValueError("Invalid cached plugin: " + mod)
        yield dest, payload
        yield dest + ".portable", digest.encode()


def allowed_backup(name):
    if name != LOCAL and name not in {f"build/plugins/{mod}.dll{suffix}"
                                     for mod in PLUGINS for suffix in ("", ".portable")}:
        group(name)


def validate(m):
    if set(m) != {"schema", "product", "version", "channel", "isa", "commit", "assets"}:
        raise ValueError("Unexpected release fields")
    if m["schema"] != 2 or m["product"] != "OpenSmash-Lite" or m["channel"] not in CHANNELS:
        raise ValueError("Unknown release")
    version(m["version"])
    if m["isa"] not in ("avx2", "x86-64-v2") or not re.fullmatch("[a-f0-9]{40}", m["commit"]):
        raise ValueError("Invalid ISA or commit")
    assets = m["assets"]
    if not assets or not assets.keys() <= set(GROUPS):
        raise ValueError("Unknown asset group")
    seen = set()
    for kind, asset in assets.items():
        if set(asset) != {"file", "sha256", "bytes", "files"}:
            raise ValueError("Unexpected asset fields")
        if asset["file"] != f"lite-{kind}.zip" or not asset["files"]:
            raise ValueError("Invalid asset name")
        for item in [asset, *asset["files"]]:
            if (not re.fullmatch("[a-f0-9]{64}", item["sha256"]) or type(item["bytes"]) is not int
                    or not 0 <= item["bytes"] <= LIMIT):
                raise ValueError("Invalid digest or size")
        if sum(f["bytes"] for f in asset["files"]) > LIMIT:
            raise ValueError("Asset too large")
        for f in asset["files"]:
            if set(f) != {"path", "sha256", "bytes"}:
                raise ValueError("Unexpected member fields")
            name = f["path"]
            if group(name) != kind or name.casefold() in seen:
                raise ValueError("Wrong group or duplicate " + name)
            seen.add(name.casefold())
        if kind == "runtime" and {f["path"] for f in asset["files"]} != RUNTIME:
            raise ValueError("Incomplete runtime")
    return m


def unpack(asset, data):
    if len(data) != asset["bytes"] or sha(data) != asset["sha256"]:
        raise ValueError("Asset SHA-256 mismatch: " + asset["file"])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.namelist() != [f["path"] for f in asset["files"]]:
            raise ValueError("Unexpected ZIP entries")
        for info, f in zip(archive.infolist(), asset["files"]):
            if info.file_size != f["bytes"]:
                raise ValueError("Unexpected ZIP size")
            payload = archive.read(info)
            if sha(payload) != f["sha256"]:
                raise ValueError("File SHA-256 mismatch: " + f["path"])
            yield f["path"], payload


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as tmp:
        json.dump(value, tmp, ensure_ascii=False, indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def download(url, limit):
    req = urllib.request.Request(url, headers={"User-Agent": "OpenSmash-Lite"})
    with urllib.request.urlopen(req, timeout=45) as reply:
        data = reply.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Oversize download")
    return data


def _latest_from_atom(repo, channel):
    """Fallback when api.github.com hits anonymous 403/429 rate limits."""
    tag_prefix = f"https://github.com/{repo}/releases/tag/"
    dl_base = f"https://github.com/{repo}/releases/download/"
    feed = ET.fromstring(download(f"https://github.com/{repo}/releases.atom", 2 << 20))
    atom = "{http://www.w3.org/2005/Atom}"
    best = None
    for entry in feed.findall(atom + "entry")[:15]:
        link = next((el for el in entry.findall(atom + "link") if el.attrib.get("rel", "alternate") == "alternate"), None)
        href = link.attrib.get("href", "") if link is not None else ""
        if not href.lower().startswith(tag_prefix.lower()):
            continue
        tag = urllib.parse.unquote(href[len(tag_prefix):])
        if not tag or any(bad in tag for bad in ("/", "\\", "..", "?", "#")) or any(ch.isspace() for ch in tag):
            continue
        prefix = dl_base + urllib.parse.quote(tag, safe=".-_+") + "/"
        try:
            raw_manifest = download(prefix + MANIFEST, 2 << 20)
        except urllib.error.HTTPError as err:
            if err.code == 404:
                continue
            raise
        m = validate(json.loads(raw_manifest))
        if m["channel"] != channel:
            continue
        def get(name, prefix=prefix):
            if "/" in name or "\\" in name or ".." in name:
                raise ValueError("Unsafe asset name: " + name)
            url = prefix + name
            if not url.lower().startswith(dl_base.lower()):
                raise ValueError("Unexpected GitHub asset origin")
            return download(url, LIMIT)
        if best is None or version(m["version"]) > version(best[0]["version"]):
            best = m, get
    return best or (None, None)


def latest(root):
    config = read(path_at(root, "portable/update.json"))
    channel = config["channel"]
    if channel not in CHANNELS:
        raise ValueError("Unknown Lite channel")
    local = os.getenv("OPENSMASH_RELEASE_DIR", "").strip()
    if local:
        folder = Path(local).resolve(strict=True)
        def get(name):
            file = path_at(folder, name)
            if file.stat().st_size > LIMIT:
                raise ValueError("Oversize file")
            return file.read_bytes()
        m = validate(json.loads(get(MANIFEST)))
        if m["channel"] != channel:
            raise ValueError("Wrong local release channel")
        return m, get
    repo = os.getenv("OPENSMASH_REPO", "").strip() or config.get("repo")
    if not repo:
        return None, None
    repo = repo_name(repo)
    try:
        releases = json.loads(download(f"https://api.github.com/repos/{repo}/releases?per_page=30", 4 << 20))
    except urllib.error.HTTPError as err:
        if err.code in (403, 429):
            return _latest_from_atom(repo, channel)
        raise
    best = None
    for rel in releases:
        if rel["draft"] or (channel == "stable" and rel["prerelease"]):
            continue
        urls = {a["name"]: a["browser_download_url"] for a in rel["assets"]}
        if MANIFEST not in urls:
            continue
        def get(name, urls=urls):
            url = urls[name]
            if not url.lower().startswith(f"https://github.com/{repo}/releases/download/".lower()):
                raise ValueError("Unexpected GitHub asset origin")
            return download(url, (2 << 20) if name == MANIFEST else LIMIT)
        m = validate(json.loads(get(MANIFEST)))
        if m["channel"] == channel and (best is None or version(m["version"]) > version(best[0]["version"])):
            best = m, get
    return best or (None, None)


def managed(root, m, installed):
    records = {f["path"]: f for f in installed["files"] if not f["mutable"]}
    if m["isa"] != path_at(root, "build/isa.txt").read_text().split()[0]:
        raise ValueError("Wrong CPU instruction set")
    for asset in m["assets"].values():
        for item in asset["files"]:
            name = item["path"]
            path_at(root, name)
            if name not in records:
                raise ValueError("Outside installed file set: " + name)
    return records


def stage(root, work, check):
    if os.getenv("OPENSMASH_UPDATE", "").strip().lower() == "off":
        return "Updates disabled"
    if (work / "pending.json").exists():
        return "Pending update"
    installed = read(path_at(root, LOCAL))
    m, get = latest(root)
    if not m:
        return "No Lite release. Configure portable/update.json or OPENSMASH_RELEASE_DIR."
    if version(m["version"]) <= version(installed["version"]):
        return "Up to date"
    records = managed(root, m, installed)
    changed = {k: a for k, a in m["assets"].items() if any(
        records[f["path"]]["sha256"] != f["sha256"] for f in a["files"])}
    if not changed:
        return "Up to date"
    if not check:
        m["assets"] = changed
        for asset in changed.values():
            raw = get(asset["file"])
            for _ in unpack(asset, raw):
                pass
            path = path_at(work, asset["file"])
            path.unlink(missing_ok=True)
            path.write_bytes(raw)
        write(work / "pending.json", m)
    return "Available " + m["version"] + " (" + ", ".join(changed) + ")"


def probe(root):
    with tempfile.TemporaryDirectory(dir=root / "portable") as cwd:
        subprocess.run([str(root / "build/ssbu.exe"), "--game-library"], cwd=cwd,
                       capture_output=True, check=True, timeout=120)


def apply(root, work, test=probe):
    pending = path_at(work, "pending.json")
    journal = path_at(work, "rollback.json")
    manifest = path_at(root, LOCAL)
    if journal.exists():
        # A crash before removing pending means the whole transaction is replayed.
        if pending.exists():
            for name in read(journal):
                allowed_backup(name)
                backup = path_at(work, name + ".old")
                if backup.exists():
                    os.replace(backup, path_at(root, name))
        journal.unlink()
    for stale in work.glob("running*.exe"):
        try:
            stale.unlink()
        except OSError:
            pass
    if not pending.exists():
        return "No pending update"
    m = validate(read(pending))
    installed = read(manifest)
    if version(m["version"]) <= version(installed["version"]):
        raise ValueError("Stale pending update")
    records = managed(root, m, installed)
    changes = []

    def replace(name, payload):
        if sha(payload) == records[name]["sha256"]:
            return
        dest = path_at(root, name)
        if not dest.is_file() or sha(dest.read_bytes()) != records[name]["sha256"]:
            raise ValueError("Modified managed file: " + name)
        new = path_at(work, name + ".new")
        new.parent.mkdir(parents=True, exist_ok=True)
        new.unlink(missing_ok=True)
        new.write_bytes(payload)
        changes.append(name)
        records[name].update(bytes=len(payload), sha256=sha(payload))

    for asset in m["assets"].values():
        data = path_at(work, asset["file"]).read_bytes()
        for name, payload in unpack(asset, data):
            if name == "build/isa.txt" and payload.decode().split()[0] != m["isa"]:
                raise ValueError("Runtime ISA mismatch")
            if name == CATALOG:
                for dest, dll in plugin_payloads(root, payload):
                    replace(dest, dll)
            replace(name, payload)
    installed.update(version=m["version"], source_commit=m["commit"])
    write(work / (LOCAL + ".new"), installed)
    changes.append(LOCAL)
    for name in changes:
        backup = path_at(work, name + ".old")
        backup.unlink(missing_ok=True)
        shutil.copy2(root / name, backup)
    write(journal, changes)
    try:
        for name in changes:
            if name == SHELL:
                # A running Windows image can be renamed, not overwritten.
                os.replace(root / name, work / f"running-{os.getpid()}.exe")
            os.replace(work / (name + ".new"), root / name)
        if "runtime" in m["assets"]:
            test(root)
        if __package__:
            from .portable_support import sync_build_timestamps
        else:
            sys.path.insert(0, str(root / "portable"))
            from support import sync_build_timestamps
        sync_build_timestamps(root)
        pending.unlink()
    except BaseException:
        for name in changes:
            backup = work / (name + ".old")
            if backup.exists() and (not (root / name).exists() or sha(backup.read_bytes()) != sha((root / name).read_bytes())):
                os.replace(backup, root / name)
        journal.unlink()
        pending.replace(work / "failed.json")
        raise
    journal.unlink()
    return "Installed " + m["version"]


@contextlib.contextmanager
def locked(work):
    import msvcrt
    with path_at(work, "update.lock").open("a+b") as file:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("check", "stage", "apply"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    work = path_at(root, "portable/updates")
    work.mkdir(exist_ok=True)
    with locked(work):
        if args.action == "apply":
            try:
                print(apply(root, work))
            except Exception:
                # Quarantine invalid/tampered staging. Only an unfinished rollback
                # should block starting the last good installation on the next run.
                pending = work / "pending.json"
                if pending.exists() and not (work / "rollback.json").exists():
                    pending.replace(work / "failed.json")
                raise
        else:
            print(stage(root, work, args.action == "check"))


if __name__ == "__main__":
    main()
