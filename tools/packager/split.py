"""Build an isolated split runtime from the accepted build's generated C.
Leave the development build, game modules and plugin load lists untouched.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build/lite-split"
sys.path.insert(0, str(ROOT / "tools"))


def build(jobs):
    import recomp
    source = ROOT / "build"
    dirs = []
    fighters = sorted((source / "nro").glob("lua2cpp_*"))
    if not fighters:
        raise ValueError("No generated fighter modules in build/nro")
    for folder in [source / n for n in ("main", "subsdk0", "sdk")] + fighters:
        if not (folder / "manifest.tsv").is_file():
            raise ValueError(f"Missing generated sources in {folder}")
        target = OUT / folder.relative_to(source)
        target.mkdir(parents=True, exist_ok=True)
        for path in folder.iterdir():
            if path.suffix in (".c", ".h", ".txt", ".tsv"):
                dest = target / path.name
                if not dest.exists() or path.stat().st_mtime_ns != dest.stat().st_mtime_ns:
                    shutil.copy2(path, dest)
        expected = {row.split("\t")[0] for row in (target / "manifest.tsv").read_text().splitlines()}
        expected.add("g_module.c")
        if not all((target / n).is_file() for n in expected) or any(
                p.with_suffix(".c").name not in expected for p in target.glob("*.obj")):
            raise ValueError(f"Missing C or stale objects in {target}. Use a fresh split directory.")
        dirs.append(str(target))
    if recomp.compile_dirs(dirs, jobs):
        raise RuntimeError("Compiling split game failed")
    subprocess.run([sys.executable, str(ROOT / "tools/recomp.py"), "link", "--game-dll",
                    "--dirs", ",".join(dirs), "--out", str(OUT / "ssbu.exe")],
                   env=dict(os.environ, SSBU_PREBUILT_RUNTIME="0"), cwd=ROOT, check=True)
    probe(OUT)


def probe(folder):
    exe = folder / "ssbu.exe"
    if not (folder / "ssbu_game.dll").is_file() or exe.stat().st_size > 32 << 20 or b"--game-library" not in exe.read_bytes():
        raise ValueError(f"Expected a split build in {folder}. Run the split command first.")
    with tempfile.TemporaryDirectory(dir=OUT) as cwd:
        subprocess.run([str(exe.resolve()), "--game-library"], cwd=cwd, timeout=120, check=True)
