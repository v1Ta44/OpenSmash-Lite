#!/usr/bin/env python3
"""Verified Lite libraries and Ultimate Training Modpack. One JSON response on stdout."""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mods
import skyline
import std_plugins

VERSION = "7.1.1"
URL = f"https://github.com/jugeeya/UltimateTrainingModpack/releases/download/v{VERSION}/TrainingModpack.zip"
SHA256 = "edf1ca8fdf479feb801e6afacc3abf440e05263af9f5d872d0d16978fb6590d9"
PREFIX = "atmosphere/contents/01006A800016E000/romfs/skyline/plugins/"
NAME = "TrainingModpack"
NRO = "libnro_hook.nro"
PARAM = "libparam_hook.nro"
TRAINING = "libtraining_modpack.nro"
FILES = {
    NRO: std_plugins.PLUGINS[NRO][3],
    PARAM: "3ed7a2945084176cbb7742d99878f1e8d3a0992feb0fef74be2cfbc68ac8fb88",
    TRAINING: "38260daeb8f917c99ea3443b7d533ce2bffd8bae4890fc4baca9b317d9fcf829",
}


def verify(name, data, sha):
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f"{name}: SHA-256 mismatch (expected {sha}). No unverified plugin will be loaded.")
    return data


def archive(raw):
    verify("TrainingModpack.zip", raw, SHA256)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        return {n: verify(n, z.read(PREFIX + n), sha) for n, sha in FILES.items()}


def directory(folder, installed=False):
    found = {}
    for rel in mods.plugins(str(folder)):
        name = Path(rel).name.lower()
        if name not in FILES:
            if installed and name != "libparam_config.nro":
                raise ValueError(f"Unexpected plugin in {folder}: {name}")
            continue
        data = verify(name, (Path(folder) / rel).read_bytes(), FILES[name])
        found[name] = data
    missing = FILES.keys() - found.keys()
    if missing:
        raise ValueError(f"{folder}: missing {', '.join(sorted(missing))}")
    return found


def install(tree, from_dir=None, from_zip=None):
    dest = Path(tree, "mods", NAME)
    if from_dir:
        payload = directory(from_dir)
    elif from_zip:
        payload = archive(Path(from_zip).read_bytes())
    elif dest.is_dir():
        return directory(dest, installed=True)
    else:
        payload = archive(std_plugins.download(URL))
    if dest.exists():
        # Never merge a second payload into an existing mod, including junctions.
        return directory(dest, installed=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".training-") as temp:
        folder = Path(temp, NAME, PREFIX)
        folder.mkdir(parents=True)
        for name, data in payload.items():
            (folder / name).write_bytes(data)
        Path(temp, NAME).rename(dest)
    return payload


# Offsets WITHIN the SHA-verified plugin file, never guest addresses. Matched byte for byte
# to v7.1.1 src/common/offsets.rs NEEDLE_* and the active #[hook(offset=...)] sites
# in src/training/{mod,input_record,tech,ui/mod,character_specific/{kirby,pikmin,ptrainer}}.rs.
# SSS_TRAINING is the NOP in src/training/mod.rs training_mods(). No code bytes are shipped.
NEEDLES = {
    "SET_CPU_CONTROLS": (1874640, 32), "ADD_DAMAGE": (1931821, 20),
    "CHANGE_ACTIVE_CAMERA": (1874288, 32), "SET_TRAINING_FIXED_CAMERA_VALUES": (1509104, 16),
    "DRAW": (1873840, 32), "CLOUD_ADD_LIMIT": (1931961, 48), "PLAY_SE": (1931793, 28),
    "CAN_FUTTOBI_BACK": (1932009, 48), "REUSED_UI": (1874000, 32), "FIM": (1873776, 32),
    "KIRBY_OPFF": (1931893, 48), "ACTIVATE_AUTONOMY": (1873872, 32),
    "STALE_MENU": (1511520, 16), "STALE": (1509296, 16), "POKEMON_DECIDE": (1510864, 16),
    "LAYOUT_ARC_MALLOC": (1511904, 16), "TRAINING_RESET_CHECK": (1875280, 32),
    "SSS_TRAINING": (1931941, 20),
}
INLINE = {"STALE_MENU", "STALE", "POKEMON_DECIDE", "LAYOUT_ARC_MALLOC", "TRAINING_RESET_CHECK"}

# Fixed/symbol-resolved hooks installed at runtime by libparam_hook.nro and
# libtraining_modpack.nro v7.1.1 on SSBU 13.0.5 (beyond the NEEDLES above).
# Runtime appends every observed hook to dump/skyline/hooks.txt; keeping them
# here lets portable installs and the packager recognize them as built-in.
TRAINING_RUNTIME_HOOKS = (
    # libparam_hook.nro
    ("main", 0x3720ec0),
    # libtraining_modpack.nro (main)
    ("main", 0xb308d0),
    ("main", 0x165be40), ("main", 0x165be60), ("main", 0x165be80), ("main", 0x165bea0),
    ("main", 0x165bec0), ("main", 0x165bee0), ("main", 0x165bf00), ("main", 0x165bf20),
    ("main", 0x1668c90), ("main", 0x1668cb0), ("main", 0x1668cd0), ("main", 0x1668cf0),
    ("main", 0x1668d10), ("main", 0x1668d30), ("main", 0x1668d50), ("main", 0x1668d70),
    ("main", 0x1ff0ab0), ("main", 0x1ff0ac0),
    ("main", 0x2001030), ("main", 0x2001080), ("main", 0x2001260), ("main", 0x2001280),
    ("main", 0x2001430), ("main", 0x2001440), ("main", 0x2001600), ("main", 0x2001610),
    ("main", 0x2001630), ("main", 0x2001710),
    ("main", 0x20176b0), ("main", 0x20176f0), ("main", 0x2017730), ("main", 0x2017bb0),
    ("main", 0x2027bb0), ("main", 0x205cb30), ("main", 0x2081940), ("main", 0x208dd60),
    ("main", 0x208de30), ("main", 0x208de50), ("main", 0x2092d40), ("main", 0x20aeda0),
    ("main", 0x2281a20), ("main", 0x2284b20), ("main", 0x22ac290),
    ("main", 0x2311bec, "inline"),
    # libtraining_modpack.nro (lua2cpp_common)
    ("lua2cpp_common", 0xa1e0), ("lua2cpp_common", 0x15df0), ("lua2cpp_common", 0x18cea0),
)


def match_targets(text, plugin):
    requests = {"hooks.txt": [], "patches.txt": []}
    for label, (start, size) in NEEDLES.items():
        needle = plugin[start:start + size]
        at = text.find(needle)
        if len(needle) != size or at < 0 or at % 4 or text.rfind(needle) != at:
            raise ValueError(f"Training {label}: no unique aligned match in main (13.0.5 required)")
        if label == "SSS_TRAINING":
            old = int.from_bytes(text[at:at + 4], "little")
            requests["patches.txt"].append(("main", at, f"{old:08x}", "d503201f"))
        else:
            suffix = ("inline",) if label in INLINE else ()
            requests["hooks.txt"].append(("main", at, *suffix))
    return requests


def training_targets(text, plugin):
    requests = match_targets(text, plugin)
    requests["hooks.txt"].extend(TRAINING_RUNTIME_HOOKS)
    return requests


def _nso_build_id(path):
    with open(path, "rb") as f:
        head = f.read(0x60)
    if len(head) < 0x60 or head[:4] != b"NSO0":
        raise ValueError(f"{path}: not an NSO")
    return head[0x40:0x60].hex().rstrip("0").upper() or "0"


def _cached_training_targets(tree, main, payload_training, build_id, allow_relink):
    contract = Path(tree, "build/training-targets.json")
    if (not skyline.allowed(allow_relink) and Path(tree, "portable-manifest.json").is_file()
            and skyline.windows_game_dll(tree) and contract.is_file()):
        try:
            raw = json.loads(contract.read_text(encoding="utf-8"))
            return {
                "hooks.txt": [tuple(row) for row in raw["hooks.txt"]] + list(TRAINING_RUNTIME_HOOKS),
                "patches.txt": [tuple(row) for row in raw["patches.txt"]],
            }
        except (OSError, ValueError, KeyError, TypeError):
            pass
    st = main.stat()
    key = {
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "build_id": build_id,
        "training_sha": FILES[TRAINING],
        "needles": [[k, v[0], v[1]] for k, v in sorted(NEEDLES.items())],
    }
    cache_path = Path(tree, "build/work/training_targets_cache.json")
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("key") == key:
                return {
                    "hooks.txt": [tuple(row) for row in cached["hooks.txt"]],
                    "patches.txt": [tuple(row) for row in cached["patches.txt"]],
                }
        except (OSError, ValueError, KeyError, TypeError):
            pass
    import nso
    module = nso.Module(str(main))
    requests = training_targets(module.image[:module.rodata.mem], payload_training)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({
            "key": key,
            "hooks.txt": [list(row) for row in requests["hooks.txt"]],
            "patches.txt": [list(row) for row in requests["patches.txt"]],
        }), encoding="utf-8")
    except OSError:
        pass
    return requests


def check_training(tree, sources, allow_relink=False):
    import game_version
    files = {Path(path).name.lower(): path for _, path in sources}
    payload = {}
    for name, sha in FILES.items():
        if name not in files:
            raise ValueError(f"Missing Training dependency {name}")
        payload[name] = verify(name, Path(files[name]).read_bytes(), sha)
    main = Path(tree, "dump/exefs/main")
    if not main.exists():
        return  # offline import / cached DLL selection; generation requires the local ExeFS
    build_id = _nso_build_id(main)
    if build_id != game_version.MAIN_BUILD_ID:
        raise ValueError("Training requires SSBU 13.0.5")
    requests = _cached_training_targets(tree, main, payload[TRAINING], build_id, allow_relink)
    skyline.guard(tree, allow_relink=allow_relink, extra=requests)
    if skyline.allowed(allow_relink):
        # Explicit opt-in stages only locally proven targets for the next game build.
        for filename, rows in requests.items():
            folder = Path(tree, "dump/skyline")
            have = set(skyline.targets(folder, filename))
            suffix = " training_modpack" if filename == "patches.txt" else ""
            new = [" ".join((mod, f"{at:x}", *args)) + suffix for mod, at, *args in rows
                   if (mod, at, *args) not in have]
            if new:
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / filename
                skyline.place(str(path), ("\n".join(skyline.lines(path) + new) + "\n").encode())


def prepare_core(tree, from_dir=None):
    for name, (_, url, member, _, _, mode) in std_plugins.PLUGINS.items():
        if mode != "runs":
            continue
        dest = Path(std_plugins.folder(tree), name)
        if std_plugins.verified(dest, name) and (name != "libarcropolis.nro" or
                Path(tree, "dump/skyline/sd/ultimate/arcropolis/resources").is_dir()):
            continue
        if from_dir:
            # Official archives are required for ARCropolis resources and unported CSK input.
            source = Path(from_dir, url.rsplit("/", 1)[1] + (".zip" if member and not url.endswith(".zip") else ""))
            raw = source.read_bytes()
        else:
            raw = None
        std_plugins.fetch(tree, name, raw=raw)


def portable_status(tree):
    """Show which private preset binaries match a public, digest-only release."""
    catalog = Path(tree, "portable/presets.json")
    if not catalog.is_file():
        return None
    spec = json.loads(catalog.read_text(encoding="utf-8"))
    pending = []
    for mod, pin in spec["dlls"].items():
        if not mod.isidentifier():
            raise ValueError("Invalid portable plugin name")
        path = Path(tree, "build/plugins", mod + ".dll")
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != pin["sha256"]:
            pending.append(mod)
    return {"version": spec["version"], "pending_local_dlls": pending}


def status(tree):
    state = mods.Tree(tree).load()
    folder = Path(tree, "mods", NAME)
    error = None
    if folder.is_dir():
        try:
            directory(folder, installed=True)
        except (ValueError, OSError) as e:
            error = str(e)
    core = []
    for name, (version, url, _, sha, _, mode) in std_plugins.PLUGINS.items():
        path = Path(std_plugins.folder(tree), name)
        health = "native" if mode == "native" else "missing" if not path.is_file() else (
            "verified" if std_plugins.verified(path, name) else "mismatch")
        core.append(dict(name=name, version=version, url=url, sha256=sha, status=health))
    p = skyline.Paths(tree)
    return dict(preset="training", portable=portable_status(tree), version=VERSION, url=URL, sha256=SHA256, files=FILES, core=core,
                installed=folder.is_dir(), verified=folder.is_dir() and not error, problem=error,
                enabled=bool(state["mods"].get(NAME, {}).get("enabled")),
                plugins=skyline.lines(p.list), dlls=skyline.lines(Path(p.skyline, "plugin_dlls.txt")))


def command(tree, action, preset=None, *, from_dir=None, from_zip=None, jobs=4, allow_relink=False):
    tree = os.path.abspath(tree)
    if action == "status":
        return status(tree)
    if action == "prepare" and (preset == "core" or (preset is None and not from_dir and not from_zip)):
        skyline.guard(tree, include_seed=True, allow_relink=allow_relink)
        prepare_core(tree, from_dir)
    elif action != "disable":
        install(tree, from_dir, from_zip)
        if action == "enable":
            for name in (NRO, PARAM, TRAINING):
                shared = Path(std_plugins.folder(tree), name)
                if shared.is_file():
                    verify(name, shared.read_bytes(), FILES[name])
    t = mods.Tree(tree)
    state = t.load()
    # Temporarily enable TrainingModpack during prepare so its DLL is built,
    # then restore the exact previous switch state.
    temporary_training = (action == "prepare" and preset == "training" and
                          state.get("mods", {}).get(NAME, {}).get("enabled") is not True)
    before = Path(t.state_path)
    saved = before.read_bytes() if before.exists() else None
    list_paths = [Path(tree, "dump", "skyline", name) for name in
                  ("plugins.txt", "plugin_dlls.txt", "mods.txt")]
    saved_lists = {path: path.read_bytes() if path.exists() else None for path in list_paths}
    if temporary_training and NAME in state.get("mods", {}):
        state["mods"][NAME]["enabled"] = True
        t.save(state)
    if action in ("enable", "disable"):
        if NAME not in state["mods"]:
            return status(tree)
        state["mods"][NAME]["enabled"] = action == "enable"
        t.save(state)
    try:
        if action == "disable":
            # Always allow removal even after the last game run discovered unsupported targets.
            skyline.deactivate(tree, NAME)
        else:
            skyline.prepare(tree, jobs, allow_relink=allow_relink)
    except (Exception, SystemExit):
        if action in ("enable", "disable") or temporary_training:
            if saved is None:
                before.unlink(missing_ok=True)
            else:
                skyline.place(str(before), saved)
        if temporary_training:
            for path, data in saved_lists.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    skyline.place(str(path), data)
        raise
    finally:
        if temporary_training:
            if saved is None:
                before.unlink(missing_ok=True)
            else:
                skyline.place(str(before), saved)
            for path, data in saved_lists.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    skyline.place(str(path), data)
    return status(tree)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "prepare", "enable", "disable"))
    parser.add_argument("preset", nargs="?", choices=("training", "core"))
    parser.add_argument("--tree", default=skyline.ROOT)
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--from-dir")
    sources.add_argument("--from-zip")
    parser.add_argument("--jobs", type=int, default=skyline.build_jobs())
    parser.add_argument("--allow-relink", action="store_true")
    args = parser.parse_args()
    if args.action in ("enable", "disable") and args.preset != "training":
        parser.error("enable/disable require training")
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = command(**vars(args))
    except (Exception, SystemExit) as e:
        print(json.dumps({"error": str(e)}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
