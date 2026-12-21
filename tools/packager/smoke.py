"""Real offline upgrade exercise on a new independent copy, never on a tester installation.

python -m tools.packager.smoke dist/private/Lite-1.0.0 dist/releases/2.0.0 build/lite-smoke
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

from . import portable_update as protocol, release
from .portable_support import sha256
from .split import ROOT


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(source, assets, root, cache=None, probe=False):
    check(root.is_relative_to(ROOT / "build") and not root.exists(), "Use a new smoke folder under build/")
    check(source.is_relative_to(ROOT / "dist/private"), "Use a private package")
    target = release.audit(assets)
    shutil.copytree(source, root)
    temp = root / "portable/temp"
    temp.mkdir()
    env = dict(os.environ, TEMP=str(temp), TMP=str(temp), OPENSMASH_RELEASE_DIR=str(assets),
               OPENSMASH_UPDATE="on", OPENSMASH_REPO="", PYTHONDONTWRITEBYTECODE="1")
    exe = root / protocol.SHELL
    python = root / "deps/python/python.exe"

    def start(*args, timeout=240):
        subprocess.run(args, cwd=root, env=env, check=True, timeout=timeout)

    def boot():
        start(exe, "--check")
        subprocess.run([root / "build/ssbu.exe", "--yuzu-client-check"], cwd=temp, env=env, check=True)
        start(python, "-B", "portable/support.py", "verify", timeout=1800)

    boot()
    names = ["save/LiteTest/slot", "config/controllers.ini", "config/display.ini", "config/launcher.ini",
             "config/yuzu_client.json", "online_server.txt", "mods/LiteTest/info.txt",
             "portable/settings/preferences", "portable/webview-profile/preferences", "dump/shadercache/test.spv"]
    for name in names:
        file = root / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(b"off\n" if name == "online_server.txt" else b"{}")
    names.append("build/ssbu_game.dll")
    if "bootstrap" not in target["assets"]:
        names.append(protocol.SHELL)
    if cache:
        folder = root / "portable/plugin-cache"
        folder.mkdir(exist_ok=True)
        shutil.copyfile(cache, folder / (sha256(cache) + ".dll"))
    keep = {n: sha256(root / n) for n in names}
    before = protocol.read(root / protocol.LOCAL)
    start(exe, "--lite-update", timeout=600)
    after = protocol.read(root / protocol.LOCAL)
    check(after["version"] == target["version"] != before["version"], "Version did not change")
    check(keep == {n: sha256(root / n) for n in names}, "Protected file changed")
    prior = {f["path"]: f["sha256"] for f in before["files"]}
    changed = [f["path"] for f in after["files"] if prior[f["path"]] != f["sha256"]]
    print("Updated", before["version"], "->", after["version"], changed, flush=True)
    boot()
    start(python, "-B", "tools/lite_presets.py", "enable", "training")
    loaded = (root / "dump/skyline/plugin_dlls.txt").read_text().splitlines()
    check({Path(file).stem for file in loaded} == protocol.PLUGINS, "Incomplete plugin list")
    if probe:
        start(python, "-B", "-c", "import os,skyline; skyline.probe(os.getcwd())")
        log = (root / "dump/skyline/probe.log").read_text(encoding="utf-8", errors="replace")
        for mod in protocol.PLUGINS:
            check(f"[plugins] {mod} will load" in log, f"Missing {mod} in game log")
    start(python, "-B", "tools/lite_presets.py", "disable", "training")
    check(keep == {n: sha256(root / n) for n in names}, "Protected data changed during plugin test")
    print("PASS", len(keep), "protected files and all seven plugins")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "assets", "root"):
        parser.add_argument(name, type=lambda p: Path(p).resolve())
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--probe", action="store_true")
    run(**vars(parser.parse_args()))
