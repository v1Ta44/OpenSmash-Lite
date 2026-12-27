"""Lite update protocol. Shipped as portable/update.py. No installer, extraction or shell commands."""
import argparse
import base64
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
import time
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
UPDATER_VERSION = "2.2.0"
_PROGRESS_CB = None


def _emit_progress(phase, percent, file="", done=0, total=0):
    if os.getenv("OPENSMASH_UPDATE_PROGRESS") != "1":
        return
    payload = {
        "phase": phase,
        "percent": int(max(0, min(100, percent))),
        "file": file,
        "done": int(done),
        "total": int(total),
    }
    sys.stderr.write("PROGRESS " + json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stderr.flush()
DEFAULT_REPO = "v1Ta44/OpenSmash-Lite"
GITEE_REPO = "vitas233/OpenSmash-Lite"
SIGNATURE = MANIFEST + ".sig"
PUBLIC_KEY = '-----BEGIN PUBLIC KEY-----\nMIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEA0f+8WLCeAhaGKr9PVrd0\nsr+bvE8FBeVsSwUkE+B+KVndioOKB0tpbKYKhmkkm22bne/ACHwUdOvsimzHf6zS\nuSkLf6pzbzWplIfzEcMB2y3uZRuKSVu+LM0e4+4zb28QmD5sBMeZH37w8nemdlBn\nUeSk6k3jTCW6qQV0G0H7BTZ73TVhtfSqmT9RJSOBzWvXZU+qvbSNP8LDsnk5ssHg\nCc21TqDs55fpTJDqD/m4lPKIRSRWZqjorCsnL6hUoh3qowQzccWSG96TBZfs/tYb\n9EAGO16NVWlI+1ZNEWpUQnQeg/TiMe59qgchzANyaRoUk9M0yTDHpTdRnNJSjtCY\nNXtrXlg1vncL3iY9PLmqcV1Vzk7Q4tI60tSZf1YYpWqojdqZCUiqqJbefXSz0zJK\n/KcJcs4pr7PJa0B9lCljWq/XrvliHOqqMy166Fc64UNsq7orR3KelNT6apJL+B0s\ngiqdCJi1oGhetk45At+zbPeDXPtwZISVp5WYT53Ygi6hAgMBAAE=\n-----END PUBLIC KEY-----'


def default_sources():
    return [{"provider": "gitee", "repo": GITEE_REPO},
            {"provider": "github", "repo": DEFAULT_REPO}]


def signed_manifest(raw, signature=None, required=False):
    if required or signature is not None:
        from Cryptodome.Hash import SHA256
        from Cryptodome.PublicKey import RSA
        from Cryptodome.Signature import pkcs1_15
        if not PUBLIC_KEY or not signature:
            raise ValueError("Missing release signature")
        try:
            pkcs1_15.new(RSA.import_key(PUBLIC_KEY)).verify(
                SHA256.new(raw), base64.b64decode(signature, validate=True))
        except (ValueError, TypeError) as error:
            raise ValueError("Invalid release signature") from error
    return validate(json.loads(raw))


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
    class Redirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, fp, code, message, headers, target):
            origin = urllib.parse.urlsplit(request.full_url).hostname
            dest = urllib.parse.urlsplit(target)
            domains = ({"gitee.com", "foruda.gitee.com"} if origin in {"gitee.com", "foruda.gitee.com"} else
                       {"api.github.com", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"})
            if dest.scheme != "https" or dest.hostname not in domains or dest.username or dest.password or dest.port not in (None, 443):
                raise ValueError("Untrusted release redirect")
            return super().redirect_request(request, fp, code, message, headers, target)
    req = urllib.request.Request(url, headers={"User-Agent": "OpenSmash-Lite"})
    with urllib.request.build_opener(Redirects()).open(req, timeout=45) as reply:
        raw_len = reply.headers.get("Content-Length") if getattr(reply, "headers", None) is not None else None
        try:
            total = int(raw_len) if raw_len else 0
        except (TypeError, ValueError):
            total = 0
        if total < 0:
            total = 0
        buf = bytearray()
        cb = _PROGRESS_CB
        last_emit = 0.0
        while True:
            chunk = reply.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > limit:
                raise ValueError("Oversize download")
            if cb is not None:
                now = time.monotonic()
                if now - last_emit >= 0.08:
                    cb(len(buf), total)
                    last_emit = now
        if cb is not None:
            cb(len(buf), total)
    return bytes(buf)


def _latest_from_atom(repo, channel, required=False):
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
        number = tag.removeprefix("v")
        if best and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", number) and version(number) <= version(best[0]["version"]):
            continue
        prefix = dl_base + urllib.parse.quote(tag, safe=".-_+") + "/"
        try:
            raw_manifest = download(prefix + MANIFEST, 2 << 20)
        except urllib.error.HTTPError as err:
            if err.code == 404:
                continue
            raise
        m = signed_manifest(raw_manifest, download(prefix + SIGNATURE, 16384) if required else None, required)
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


def source_latest(source, channel, required=False):
    provider, repo = source["provider"], repo_name(source["repo"])
    if provider not in ("github", "gitee"):
        raise ValueError("Unknown update provider")
    host = "github.com" if provider == "github" else "gitee.com"
    api = (f"https://api.github.com/repos/{repo}/releases?per_page=30" if provider == "github" else
           f"https://gitee.com/api/v5/repos/{repo}/releases?per_page=30&direction=desc")
    try:
        releases = json.loads(download(api, 4 << 20))
    except urllib.error.HTTPError as error:
        if provider == "github" and error.code in (403, 429):
            return _latest_from_atom(repo, channel, required)
        raise
    best = None
    for rel in releases:
        if rel.get("draft", False) or (channel == "stable" and rel.get("prerelease", False)):
            continue
        tag = rel.get("tag_name", "").removeprefix("v")
        if best and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", tag) and version(tag) <= version(best[0]["version"]):
            continue
        urls = {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}
        if MANIFEST not in urls:
            continue
        def get(name, urls=urls):
            url = urls[name]
            if not url.lower().startswith(f"https://{host}/{repo}/releases/download/".lower()):
                raise ValueError("Unexpected release asset origin")
            return download(url, (2 << 20) if name in (MANIFEST, SIGNATURE) else LIMIT)
        raw = get(MANIFEST)
        signature = get(SIGNATURE) if required or SIGNATURE in urls else None
        m = signed_manifest(raw, signature, required)
        if m["channel"] == channel and (best is None or version(m["version"]) > version(best[0]["version"])):
            best = m, get
    return best or (None, None)


def latest(root):
    config = read(path_at(root, "portable/update.json"))
    channel = config["channel"]
    if channel not in CHANNELS:
        raise ValueError("Unknown Lite channel")
    required = config.get("require_signature", False)
    local = os.getenv("OPENSMASH_RELEASE_DIR", "").strip()
    if local:
        folder = Path(local).resolve(strict=True)
        def get(name):
            file = path_at(folder, name)
            if file.stat().st_size > LIMIT:
                raise ValueError("Oversize file")
            return file.read_bytes()
        signature = get(SIGNATURE) if required or (folder / SIGNATURE).exists() else None
        m = signed_manifest(get(MANIFEST), signature, required)
        if m["channel"] != channel:
            raise ValueError("Wrong local release channel")
        return m, get
    override = os.getenv("OPENSMASH_REPO", "").strip()
    sources = ([{"provider": "github", "repo": override}] if override else config.get("sources"))
    if sources is None:
        repo = config.get("repo")
        sources = [{"provider": "github", "repo": repo}] if repo else []
    if not isinstance(sources, list) or len(sources) > 8:
        raise ValueError("Invalid update sources")
    failures = []
    for index, source in enumerate(sources):
        try:
            m, primary = source_latest(source, channel, required)
            if not m:
                continue
        except (OSError, urllib.error.URLError) as error:
            failures.append(str(error))
            continue
        # Keep an immutable identity even when stage narrows the pending asset groups.
        identity = json.dumps(m, sort_keys=True)
        def get(name, primary=primary, source_index=index, identity=identity):
            try:
                return primary(name)
            except (OSError, urllib.error.URLError) as first:
                for other_index, mirror in enumerate(sources):
                    if other_index == source_index:
                        continue
                    try:
                        candidate, fetch = source_latest(mirror, channel, required)
                        if candidate and json.dumps(candidate, sort_keys=True) == identity:
                            return fetch(name)
                    except (OSError, urllib.error.URLError):
                        continue
                raise OSError("All matching asset mirrors failed") from first
        return m, get
    if failures:
        raise OSError("No update source reachable: " + " | ".join(failures))
    return None, None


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
    if not check:
        _emit_progress("checking", 2)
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
        global _PROGRESS_CB
        if read(path_at(root, "portable/update.json")).get("require_signature", False):
            _emit_progress("verifying_manifest", 5)
            raw, signature = get(MANIFEST), get(SIGNATURE)
            if signed_manifest(raw, signature, True) != m:
                raise ValueError("Release changed while staging")
            (work / "verified-manifest.json").write_bytes(raw)
            (work / "verified-manifest.sig").write_bytes(signature)
        m["assets"] = changed
        total_bytes = sum(a["bytes"] for a in changed.values())
        total_assets = len(changed)
        downloaded_bytes = 0
        verified_assets = 0

        def pct(cur_done):
            dl_frac = min(1.0, (downloaded_bytes + cur_done) / max(total_bytes, 1))
            ver_frac = verified_assets / max(total_assets, 1)
            return min(97, 5 + int(dl_frac * 80 + ver_frac * 12))

        for asset in changed.values():
            asset_file, asset_bytes = asset["file"], asset["bytes"]
            _emit_progress("downloading", pct(0), asset_file, 0, asset_bytes)
            _PROGRESS_CB = lambda done, _total, af=asset_file, ab=asset_bytes: _emit_progress(
                "downloading", pct(min(done, ab)), af, min(done, ab), ab
            )
            try:
                raw = get(asset_file)
            finally:
                _PROGRESS_CB = None
            downloaded_bytes += asset_bytes
            _emit_progress("verifying", pct(0), asset_file, asset_bytes, asset_bytes)
            for _ in unpack(asset, raw):
                pass
            path = path_at(work, asset_file)
            path.unlink(missing_ok=True)
            path.write_bytes(raw)
            verified_assets += 1
            _emit_progress("verifying", pct(0), asset_file, asset_bytes, asset_bytes)
        write(work / "pending.json", m)
        _emit_progress("finalizing", 100)
    return "Available " + m["version"] + " (" + ", ".join(changed) + ")"


def probe(root):
    with tempfile.TemporaryDirectory(dir=root / "portable") as cwd:
        subprocess.run([str(root / "build/ssbu.exe"), "--game-library"], cwd=cwd,
                       capture_output=True, check=True, timeout=120)


class UpdateFileBusy(PermissionError):
    """An installation file cannot be replaced yet. Keep staging for a retry."""


def retry_file_operation(operation, path, timeout=8):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return operation()
        except OSError as error:
            if not isinstance(error, PermissionError) and getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            if time.monotonic() >= deadline:
                raise UpdateFileBusy(
                    "更新文件被占用或没有写入权限：" + str(path) +
                    "\n请关闭游戏和本目录的所有 OpenSmash 启动器后重试。"
                    "若仍失败，请检查文件只读属性、目录权限和安全软件拦截。"
                    "已保留下载内容，无需删除游戏目录或存档。") from error
            time.sleep(0.2)


def check_replaceable(root, names):
    if os.name != "nt":
        return
    for name in names:
        # Opening for write detects a mapped Windows executable without changing it.
        # The shell is intentionally running and has a separate rename-based swap.
        if name == SHELL:
            continue
        path = path_at(root, name)
        def check():
            with path.open("r+b"):
                pass
        retry_file_operation(check, path)


def replace_file(source, destination):
    retry_file_operation(lambda: os.replace(source, destination), destination)


def restore_file(root, work, name):
    backup = path_at(work, name + ".old")
    dest = path_at(root, name)
    if backup.exists() and (not dest.exists() or sha(backup.read_bytes()) != sha(dest.read_bytes())):
        if name == SHELL and dest.exists():
            replace_file(dest, work / f"running-rollback-{os.getpid()}.exe")
        replace_file(backup, dest)


def apply(root, work, test=probe):
    pending = path_at(work, "pending.json")
    journal = path_at(work, "rollback.json")
    manifest = path_at(root, LOCAL)
    if journal.exists():
        # A crash before removing pending means the whole transaction is replayed.
        if pending.exists():
            for name in read(journal):
                allowed_backup(name)
                restore_file(root, work, name)
        journal.unlink()
    for stale in work.glob("running*.exe"):
        try:
            stale.unlink()
        except OSError:
            pass
    if not pending.exists():
        return "No pending update"
    m = validate(read(pending))
    if read(path_at(root, "portable/update.json")).get("require_signature", False):
        authenticated = signed_manifest((work / "verified-manifest.json").read_bytes(),
                                        (work / "verified-manifest.sig").read_bytes(), True)
        if (any(m[k] != authenticated[k] for k in m if k != "assets") or
                any(a != authenticated["assets"].get(k) for k, a in m["assets"].items())):
            raise ValueError("Pending update differs from signed release")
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
    # Stop before touching installed files if another launcher or game still owns them.
    check_replaceable(root, changes)
    for name in changes:
        backup = path_at(work, name + ".old")
        backup.unlink(missing_ok=True)
        shutil.copy2(root / name, backup)
    write(journal, changes)
    try:
        for name in changes:
            if name == SHELL:
                # A running Windows image can be renamed, not overwritten.
                replace_file(root / name, work / f"running-{os.getpid()}.exe")
            replace_file(work / (name + ".new"), root / name)
        if "runtime" in m["assets"]:
            test(root)
        if __package__:
            from .portable_support import sync_build_timestamps
        else:
            sys.path.insert(0, str(root / "portable"))
            from support import sync_build_timestamps
        sync_build_timestamps(root)
        pending.unlink()
    except BaseException as error:
        for name in changes:
            restore_file(root, work, name)
        journal.unlink()
        if not isinstance(error, UpdateFileBusy):
            pending.replace(work / "failed.json")
        raise
    journal.unlink()
    return "Installed " + m["version"]


def recover(root, work):
    """Retry a locally staged failure with the usual manifest and payload checks."""
    pending = path_at(work, "pending.json")
    failed = path_at(work, "failed.json")
    if not pending.exists() and failed.exists() and not (work / "rollback.json").exists():
        m = validate(read(failed))
        if version(m["version"]) > version(read(path_at(root, LOCAL))["version"]):
            shutil.copy2(failed, pending)
    return apply(root, work)


@contextlib.contextmanager
def locked(work):
    import msvcrt
    with path_at(work, "update.lock").open("a+b") as file:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def migrate(root, source, bootstrap=None):
    """Install the updater carried by an authenticated launcher, with a separate rollback journal."""
    work = path_at(root, "portable/updates")
    work.mkdir(exist_ok=True)
    area = path_at(root, "portable/updates/migration")
    area.mkdir(exist_ok=True)
    journal = area / "journal.json"
    allowed = {"portable/update.py", "portable/update.json", LOCAL, SHELL}

    def restore():
        transaction = read(journal)
        for name in transaction:
            if name not in allowed:
                raise ValueError("Invalid migration recovery path")
            dest = path_at(root, name)
            backup = path_at(area, name + ".old")
            if not backup.is_file():
                raise ValueError("Missing migration backup")
            # Keep backups available throughout an interrupted recovery.
            new = path_at(area, name + ".restore")
            shutil.copy2(backup, new)
            if name == SHELL and dest.exists():
                os.replace(dest, work / f"running-migration-{os.getpid()}.exe")
            os.replace(new, dest)
        journal.unlink()

    if journal.exists():
        restore()
    installed = read(path_at(root, LOCAL))
    if installed.get("schema") != 1 or version(installed["version"]) < (2, 0, 4):
        raise ValueError("Migration requires Lite 2.0.4 or newer")
    records = {f["path"]: f for f in installed["files"]}
    current = path_at(root, "portable/update.py").read_bytes()
    current_record = records.get("portable/update.py", {})
    if current_record.get("mutable") or sha(current) != current_record.get("sha256"):
        raise ValueError("Modified migration baseline: portable/update.py")
    previous = re.search(rb'^UPDATER_VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"\r?$', current, re.MULTILINE)
    if previous and version(previous[1].decode()) > version(UPDATER_VERSION):
        return "Newer updater already installed"
    config = read(path_at(root, "portable/update.json"))
    if config.get("repo") not in (None, "", DEFAULT_REPO):
        raise ValueError("Custom update repository requires an explicit migration configuration")
    config.update(repo=DEFAULT_REPO, sources=default_sources(), require_signature=True)
    payloads = {"portable/update.py": source,
                "portable/update.json": json.dumps(config, ensure_ascii=False, indent=2).encode("utf-8")}
    if bootstrap is not None:
        if not bootstrap.startswith(b"MZ") or len(bootstrap) > 32 << 20:
            raise ValueError("Invalid migration bootstrap")
        payloads[SHELL] = bootstrap
    changes = {}
    for name, payload in payloads.items():
        dest = path_at(root, name)
        if name not in records or not dest.is_file():
            raise ValueError("Missing migration baseline: " + name)
        old = dest.read_bytes()
        if old == payload:
            continue
        if name != "portable/update.json" and (records[name].get("mutable") or sha(old) != records[name]["sha256"]):
            raise ValueError("Modified migration baseline: " + name)
        changes[name] = payload
        records[name].update(bytes=len(payload), sha256=sha(payload))
    if not changes:
        return "Updater migration already installed"
    if (work / "pending.json").exists() or (work / "rollback.json").exists():
        raise ValueError("Finish or recover the pending update before migrating")
    changes[LOCAL] = json.dumps(installed, ensure_ascii=False, indent=2).encode("utf-8")
    for name, payload in changes.items():
        backup = path_at(area, name + ".old")
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path_at(root, name), backup)
        path_at(area, name + ".new").write_bytes(payload)
    write(journal, list(changes))
    try:
        for name in changes:
            dest = path_at(root, name)
            if name == SHELL:
                os.replace(dest, work / f"running-migration-{os.getpid()}.exe")
            os.replace(path_at(area, name + ".new"), dest)
    except BaseException:
        restore()
        raise
    journal.unlink()
    return "Updater migrated to Gitee with GitHub fallback"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("check", "stage", "apply", "migrate", "recover"))
    parser.add_argument("--root", type=Path)
    parser.add_argument("--bootstrap", type=Path)
    args = parser.parse_args()
    if args.root and args.action not in ("migrate", "recover"):
        parser.error("--root is only supported for migration and recovery")
    root = args.root.resolve(strict=True) if args.root else Path(__file__).resolve().parents[1]
    work = path_at(root, "portable/updates")
    work.mkdir(exist_ok=True)
    with locked(work):
        if args.action == "migrate":
            print(migrate(root, Path(__file__).read_bytes(), args.bootstrap.read_bytes() if args.bootstrap else None))
            return
        if args.action in ("apply", "recover"):
            try:
                print(recover(root, work) if args.action == "recover" else apply(root, work))
            except UpdateFileBusy as error:
                print(str(error), file=sys.stderr)
                raise SystemExit(2)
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
