"""Create and re-open only the public Lite artifacts, separate from all private staging."""
import json
from pathlib import Path
import re
import runpy
import tempfile
import zipfile

from . import core, portable_update as protocol
from .split import ROOT, probe

RULES = runpy.run_path(str(ROOT / ".github/scripts/check_no_game_data.py"))
# No binary plugin is cleared for redistribution. The preset group carries the
# versioned providers, dependency rules and NRO hashes used by lite_presets.
SCRIPTS = {
    "tools/" + n for n in (
        "skyline.py", "shader_aot.py", "os_mods.py", "mods.py", "modcache.py", "game_dll.py", "runtime_fetch.py",
        "msvc_deps.py", "install_opensmash.ps1", "modmanager/server.py", "modmanager/ui/app.js",
        "modmanager/ui/app.css", "modmanager/ui/index.html",
    )
}
RESOURCES = {"media/opensmash.ico", "launchers/OpenSmash Mods.bat"}
BINARY = {protocol.SHELL, protocol.LAUNCHER, *(n for n in protocol.RUNTIME if n.endswith((".dll", ".exe")))}


def audit_file(name, data):
    protocol.group(name)
    if name == protocol.CATALOG:
        protocol.catalog(data)
    if (Path(name).suffix.lower() in RULES["SWITCH_TYPES"] or RULES["KEY_NAME"].search(name)
            or RULES["KEY_LINE"].search(data) or re.search(rb"(?im)^\s*[a-f0-9]{32}\s*=\s*[a-f0-9]{32}", data)
            or data[:4] in (b"NSO0", b"PFS0", b"NRO0", b"PK\x03\x04") or data[16:20] == b"NRO0"
            or data[512:516] in (b"NCA2", b"NCA3") or b"-----BEGIN PRIVATE KEY-----" in data):
        raise ValueError("Game data or key material: " + name)
    for encoding in ("utf-8", "utf-16le"):
        if any(str(path).lower().encode(encoding) in data.lower() for path in (ROOT, Path.home())):
            raise ValueError("Host path: " + name)
    if name in BINARY:
        pe = int.from_bytes(data[60:64], "little")
        if (data[:2] != b"MZ" or data[pe:pe+4] != b"PE\0\0" or (name != "build/ssbu.exe" and
                any(marker in data for marker in (b"ssbu_plugin_module\0", b"rt_game_build_commit\0", b"rt_game_tables\0")))
                or len(data) > (120 if name == protocol.LAUNCHER else 32) << 20):
            raise ValueError("Unexpected binary: " + name)
        if name == "build/ssbu.exe" and (b"--game-library" not in data or b"rt_game_tables\0" not in data
                                          or int.from_bytes(data[pe+22:pe+24], "little") & 0x2000):
            raise ValueError("Monolithic game forbidden")
        if name == protocol.LAUNCHER and b".NETCoreApp" not in data and len(data) < 10 << 20:
            raise ValueError("Expected the published Lite launcher")
        if name == protocol.LAUNCHER and (b"0.0.0-dev" in data or "0.0.0-dev".encode("utf-16le") in data):
            raise ValueError("Dev launcher version (0.0.0-dev) forbidden in public release; publish with -p:Version=<version>")
    elif name == "media/opensmash.ico":
        if data != (ROOT / name).read_bytes() or not data.startswith(b"\0\0\1\0"):
            raise ValueError("Unexpected icon")
    else:
        if len(data) > RULES["MAX_BYTES"] or b"\0" in data:
            raise ValueError("Unexpected binary or large file: " + name)
        core._check_leak_text(name, data.decode("utf-8-sig").replace("\\\\", "\\"), ROOT)
        if name.startswith("build/") and (re.search(rb"(?i)[a-z]:[\\/]", data) or len(data) > 512):
            raise ValueError("Invalid runtime metadata")
        if name.endswith(".json"):
            json.loads(data)


def inputs(runtime, launcher, shell):
    tracked = set(core._git_output(ROOT, "ls-files", "-z").split("\0"))
    files = {n: ROOT / n for n in SCRIPTS | RESOURCES | (protocol.PRESETS - {protocol.CATALOG}) |
             {n for n in tracked if re.fullmatch(r"locales/[\w-]+\.json", n)}}
    if not set(files) <= tracked:
        raise ValueError("Untracked script")
    files[protocol.LAUNCHER] = launcher
    files["portable/support.py"] = Path(__file__).with_name("portable_support.py")
    for name in protocol.RUNTIME - {"build/commit.txt"}:
        files[name] = ROOT / name if name.startswith("build/yuzu/") else runtime / Path(name).name
    if shell:
        files[protocol.SHELL] = core.compile_launcher()
    return files


def record(data):
    return {"sha256": protocol.sha(data), "bytes": len(data)}


def sums(folder):
    return "".join(f"{core.sha256(path)}  {path.name}\n" for path in sorted(folder.iterdir()) if path.name != "SHA256SUMS")


def audit(folder):
    manifest = protocol.validate(protocol.read(folder / protocol.MANIFEST))
    expected = {protocol.MANIFEST, "SHA256SUMS", *(a["file"] for a in manifest["assets"].values())}
    signature = folder / protocol.SIGNATURE
    if signature.exists():
        protocol.signed_manifest((folder / protocol.MANIFEST).read_bytes(), signature.read_bytes(), True)
        expected.add(protocol.SIGNATURE)
    helper = folder / f"OpenSmash-Migrate-{manifest['version']}.exe"
    if helper.exists():
        bootstrap = manifest["assets"].get("bootstrap")
        if not signature.exists() or not bootstrap:
            raise ValueError("Migration helper requires a signed bootstrap release")
        payload = dict(protocol.unpack(bootstrap, (folder / bootstrap["file"]).read_bytes()))[protocol.SHELL]
        if helper.read_bytes() != payload:
            raise ValueError("Migration helper differs from authenticated bootstrap")
        expected.add(helper.name)
    if {p.name for p in folder.iterdir()} != expected or any(p.resolve() != p.absolute() for p in folder.iterdir()):
        raise ValueError("Unexpected files in public output")
    if sums(folder) != (folder / "SHA256SUMS").read_text():
        raise ValueError("SHA256SUMS mismatch")
    for asset in manifest["assets"].values():
        for name, data in protocol.unpack(asset, (folder / asset["file"]).read_bytes()):
            audit_file(name, data)
    return manifest


def export(folder, runtime, launcher, version, channel, shell=False, plugins=(), signed=False, migration=False):
    folder = folder.resolve()
    if folder.exists() or not folder.is_relative_to(ROOT / "dist/releases"):
        raise ValueError("Use a fresh folder under dist/releases/")
    protocol.version(version)
    if migration and (not signed or not shell):
        raise ValueError("Migration releases require --sign and --bootstrap")
    # Check the actual linker inputs too. Loading the DLL proves ABI, not provenance.
    rsp = (runtime / "ssbu.exe.rsp").read_text(encoding="utf-8-sig").splitlines()
    objects = [Path(line.strip('"')).resolve() for line in rsp]
    bad = [obj for obj in objects if obj != runtime / "ssbu.res" and
           (obj.parent != runtime / "rt" or not re.fullmatch(
               r"(host|kernel|gpu\w*|hle\w*|ipc\w*|debug\w*|net\w*|tex_decode|cpu_check|kind_room|game_funcs)\.obj", obj.name))]
    if bad or (runtime / "rt/game_funcs.obj") not in objects:
        raise ValueError(f"Unexpected runtime link inputs: {bad}")
    audit_file("build/ssbu.exe", (runtime / "ssbu.exe").read_bytes())
    probe(runtime)
    commit = core._git_output(ROOT, "rev-parse", "HEAD").strip()
    files = inputs(runtime, launcher, shell)
    dlls = {}
    for mod in plugins:
        if mod not in protocol.PLUGINS:
            raise ValueError("Not a preset provider")
        base = core.plugins.WORK / "build"
        dlls[mod] = dict(sha256=core.sha256(base / "plugins" / (mod + ".dll")),
                         translation=(base / "nro" / mod / "translation.sha256").read_text().strip())
    assets = {}
    manifest = dict(schema=2, product="OpenSmash-Lite", version=version, channel=channel,
                    isa=(runtime / "isa.txt").read_text().split()[0], commit=commit, assets=assets)
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        target = Path(tmp) / "public"
        target.mkdir()
        for kind in protocol.GROUPS:
            names = [n for n in files if protocol.group(n) == kind]
            if not names:
                continue
            if kind == "presets":
                names.append(protocol.CATALOG)
            if kind == "runtime":
                names.append("build/commit.txt")
            archive = target / f"lite-{kind}.zip"
            members = []
            with zipfile.ZipFile(archive, "w") as z:
                for name in sorted(names):
                    if name == protocol.CATALOG:
                        data = json.dumps(dict(schema=1, version=version, dlls=dlls), sort_keys=True).encode()
                    elif name == "build/commit.txt":
                        data = (commit + "\n").encode()
                    else:
                        path = files[name]
                        if path.resolve() != path.absolute() or not path.resolve().is_relative_to(ROOT):
                            raise ValueError("External or linked input")
                        data = path.read_bytes()
                    audit_file(name, data)
                    z.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=3)
                    members.append(dict(path=name, **record(data)))
            assets[kind] = dict(file=archive.name, files=members, **record(archive.read_bytes()))
        protocol.write(target / protocol.MANIFEST, manifest)
        if signed:
            from .signing import sign
            (target / protocol.SIGNATURE).write_bytes(sign((target / protocol.MANIFEST).read_bytes()))
        if migration:
            (target / f"OpenSmash-Migrate-{version}.exe").write_bytes(files[protocol.SHELL].read_bytes())
        (target / "SHA256SUMS").write_text(sums(target), encoding="ascii")
        audit(target)
        target.rename(folder)
    return folder
