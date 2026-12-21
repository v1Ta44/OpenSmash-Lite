from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile

PRIVACY_FORBIDDEN_DIRS = (
    'save', 'save_backups', 'album', 'screenshots', 'captures', 'miis',
    'reports', 'keys', 'firmware', 'user', 'config',
    'build/cache', 'build/config',
    'dump/shadercrash', 'dump/shadercache/nvidia',
    'dump/skyline/sd/ultimate/arcropolis/config',
    'dump/skyline/sd/ultimate/arcropolis/logs',
    'deps/venv', '.venv', 'tools/nex/state',
)
PRIVACY_FORBIDDEN_FILES = (
    'netplay_id.txt', 'netplay_address.txt', 'online_name.txt', 'online_direct.txt',
    'online_delay.txt', 'online_protocol.txt', 'online_rollback.txt',
    'display.ini', 'controllers.ini', 'launcher.ini',
    'dump/game_source.txt', 'dump/shadercache/warm_picks.txt',
    'dump/skyline/probe.log', 'build/mod-check-path.txt', 'build/launch_mode.txt',
    'tools/modmanager/installed.json', '.env',
)


def safe_file(root: Path, name: str) -> Path:
    rel = PurePosixPath(name)
    if not rel.parts or rel.is_absolute() or '..' in rel.parts or '\\' in name or ':' in name:
        raise ValueError('Unsafe manifest path: ' + name)
    path = root.joinpath(*rel.parts)
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('Manifest path escapes package: ' + name)
    return path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        while block := handle.read(8 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def sync_build_timestamps(root: Path) -> bool:
    """Ensure ssbu.exe and standard plugin stamps remain newer than runtime/tools after packaging or extraction."""
    ssbu = root / 'build/ssbu.exe'
    if not ssbu.is_file():
        return False
    max_src = 0.0
    for folder_name in ('runtime', 'tools'):
        folder = root / folder_name
        if not folder.is_dir():
            continue
        for base, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(('.', '__pycache__'))]
            for name in files:
                if name.startswith('.') or '.before-' in name or name.endswith(('.orig', '.pyc', '.pyo')):
                    continue
                try:
                    mtime = (Path(base) / name).stat().st_mtime
                    if mtime > max_src:
                        max_src = mtime
                except OSError:
                    pass
    patches = root / 'dump/skyline/patches.txt'
    if patches.is_file():
        max_src = max(max_src, patches.stat().st_mtime)
    if max_src <= 0.0:
        return False
    changed = False
    target_gen = max_src + 4.0
    max_gen = target_gen
    nro_dir = root / 'build/nro'
    if nro_dir.is_dir():
        for g_mod in nro_dir.glob('*/g_module.c'):
            if g_mod.is_file():
                mtime = g_mod.stat().st_mtime
                if mtime < target_gen:
                    os.utime(g_mod, (target_gen, target_gen))
                    changed = True
                else:
                    max_gen = max(max_gen, mtime)
    target_exe = max_gen + 4.0
    for bin_path in (ssbu, root / 'build/ssbu_game.dll'):
        if bin_path.is_file() and bin_path.stat().st_mtime < target_exe:
            os.utime(bin_path, (target_exe, target_exe))
            changed = True
    return changed


def verify(root: Path, strict: bool = False, log=print) -> dict:
    manifest = json.loads((root / 'portable-manifest.json').read_text(encoding='utf-8'))
    failures, checked, skipped = [], 0, 0
    seen = set()
    if manifest.get('schema') != 1 or not isinstance(manifest.get('files'), list):
        raise ValueError('Unsupported manifest')
    pending = []
    for item in manifest['files']:
        name = item['path']
        rel = PurePosixPath(name)
        if not rel.parts or rel.is_absolute() or '..' in rel.parts or '\\' in name or ':' in name:
            raise ValueError('Unsafe manifest path: ' + name)
        if name.casefold() in seen:
            raise ValueError('Duplicate manifest path: ' + name)
        seen.add(name.casefold())
        if item.get('mutable', False) and not strict:
            skipped += 1
        else:
            pending.append(item)
    def verify_one(item):
        target = safe_file(root, item['path'])
        if not target.is_file():
            return item['path'] + ': missing'
        if target.stat().st_size != item['bytes'] or sha256(target) != item['sha256']:
            return item['path'] + ': changed'
        return None
    # Bounded batches avoid allocating one Future for every shader cache file.
    with ThreadPoolExecutor(max_workers=8) as pool:
        for start in range(0, len(pending), 512):
            for failure in pool.map(verify_one, pending[start:start + 512]):
                if failure:
                    failures.append(failure)
                checked += 1
                if checked % 2000 == 0:
                    log('Verified %s files' % checked)
    return {'ok': not failures, 'checked': checked, 'skipped_mutable': skipped, 'failures': failures}


def _fonts_mode(root: Path) -> str | None:
    fw_dir = root / 'dump/fonts'
    if fw_dir.is_dir() and any(p.is_file() for p in fw_dir.iterdir()):
        return 'firmware'
    open_dir = root / 'third_party/fonts_open'
    if (root / 'dump/fonts.none').is_file() and open_dir.is_dir() and any(open_dir.glob('*.ttf')):
        return 'open'
    return None


def privacy_check(root: Path) -> dict:
    findings = []
    for rel in PRIVACY_FORBIDDEN_DIRS:
        p = safe_file(root, rel)
        if p.exists():
            findings.append('forbidden directory present: ' + rel)
    for rel in PRIVACY_FORBIDDEN_FILES:
        p = safe_file(root, rel)
        if p.exists():
            findings.append('forbidden file present: ' + rel)
    mods_dir = root / 'mods'
    if mods_dir.is_dir():
        prefix = "TrainingModpack/atmosphere/contents/01006A800016E000/romfs/skyline/plugins/"
        allowed = {"mods.json", *(prefix + file for file in
                    ("libnro_hook.nro", "libparam_hook.nro", "libtraining_modpack.nro"))}
        for child in mods_dir.rglob("*"):
            if child.is_file() and child.relative_to(mods_dir).as_posix() not in allowed:
                findings.append("unexpected mod entry: " + str(child))
    for child in root.rglob("*"):
        if child.suffix.lower() in {".keys", ".tik", ".mdmp", ".dmp"} or child.name.lower() in {"keys.txt", ".env"}:
            findings.append("private file: " + str(child))
    cache_dir = root / 'dump/shadercache'
    if cache_dir.is_dir():
        for child in cache_dir.iterdir():
            if child.is_file() and re.match(r'^vulkan_[^/]+\.(pipelines|warm(\..*)?|ssbo\.warm)$', child.name, re.I):
                findings.append('host pipeline cache present: dump/shadercache/' + child.name)
    bf = root / 'dump/build_folders.txt'
    if bf.is_file():
        for raw in bf.read_text(encoding='utf-8', errors='replace').splitlines():
            line = raw.strip()
            if line.lower().startswith(('game=', 'keys=', 'firmware=')):
                _, _, val = line.partition('=')
                if val.strip():
                    findings.append('dump/build_folders.txt contains path: ' + line)
    return {'ok': not findings, 'findings': findings}


def prepare(root: Path) -> dict:
    """Refresh only machine-dependent hints; all ROM paths stay relative to root."""
    required = [
        'OpenSmash.Launcher.exe', 'build/ssbu.exe', 'build/SDL3.dll',
        'build/ssbu_glslang.dll', 'build/ssbu_game.dll', 'dump/exefs/main',
        'dump/modules/main.reloc.bin', 'dump/modules/romfs.cfg', 'dump/modules/aoc.cfg',
        'deps/python/python.exe', 'tools/install_opensmash.ps1',
    ]
    missing = [name for name in required if not (root / name).is_file()]
    if missing:
        raise RuntimeError('Package is incomplete: ' + ', '.join(missing))
    fonts = _fonts_mode(root)
    if not fonts:
        raise RuntimeError('Package is incomplete: missing dump/fonts/* or dump/fonts.none with third_party/fonts_open/*.ttf')
    (root / 'build/python_path.txt').write_text(str(root / 'deps/python/python.exe') + '\n', encoding='utf-8')
    portable_dir = root / 'portable'
    portable_dir.mkdir(parents=True, exist_ok=True)
    marker = portable_dir / 'synced-root.txt'
    current_root = str(root)
    recorded = marker.read_text(encoding='utf-8').strip() if marker.is_file() else ''
    if recorded != current_root:
        sync_build_timestamps(root)
        marker.write_text(current_root + '\n', encoding='utf-8')
    return {'ok': True, 'root': str(root), 'python': sys.executable, 'fonts': fonts}


def check(root: Path) -> dict:
    result = prepare(root)
    code = (
        'import importlib, sys; '
        'from Cryptodome.Cipher import AES; '
        'import ssl; '
        'importlib.import_module("zstandard" if sys.version_info < (3, 14) else "compression.zstd"); '
        'importlib.import_module("tomli" if sys.version_info < (3, 11) else "tomllib"); '
        'print("python-ok")'
    )
    run = subprocess.run([str(root / 'deps/python/python.exe'), '-c', code], cwd=root,
                         capture_output=True, text=True, timeout=30)
    if run.returncode:
        raise RuntimeError('Bundled Python failed: ' + run.stdout + run.stderr)
    result['python_dependencies'] = 'ok'
    py7zr_run = subprocess.run([str(root / 'deps/python/python.exe'), '-c', 'import py7zr'], cwd=root,
                               capture_output=True, text=True, timeout=15)
    result['py7zr'] = py7zr_run.returncode == 0
    result['webview2'] = (root / 'deps/webview2/msedgewebview2.exe').is_file()
    result['native_mod_compiler'] = ((root / 'deps/msvc/windowsmash.json').is_file()
                                     or (root / 'deps/msvc/opensmash.json').is_file())
    vc_missing = [dll for dll in ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')
                  if not (root / 'build' / dll).is_file()]
    result['vc_runtime'] = 'ok' if not vc_missing else ('missing: ' + ', '.join(vc_missing))
    with tempfile.TemporaryDirectory(dir=root / "portable") as cwd:
        subprocess.run([str(root / "build/ssbu.exe"), "--game-library"], cwd=cwd,
                       check=True, capture_output=True, timeout=120)
    result["game_library"] = True
    result['yuzu_client'] = (root / 'build/yuzu/enet.dll').is_file() and (root / 'build/yuzu/libzstd.dll').is_file()
    cfg = root / 'dump/modules/romfs.cfg'
    lines = cfg.read_text(encoding='utf-8-sig').splitlines()
    references = lines[1:] if lines and lines[0] == 'layered' else lines[:1]
    for ref in references:
        if not ref.strip():
            continue
        path = safe_file(root, ref.replace('\\', '/'))
        if not path.is_file():
            raise RuntimeError('Missing RomFS input: ' + ref)
    result['romfs_inputs'] = len(references)
    plugins_txt = root / 'dump/skyline/plugins.txt'
    if plugins_txt.is_file():
        plugins = [line.strip() for line in plugins_txt.read_text(encoding='utf-8').splitlines()
                   if line.strip() and not line.strip().startswith('#')]
        for mod in plugins:
            if not (root / 'dump/modules' / f'{mod}.reloc.bin').is_file():
                raise RuntimeError('Missing plugin module image: ' + mod)
        result['standard_plugins'] = len(plugins)
    if result['native_mod_compiler']:
        cmd = 'import sys; sys.path.insert(0,"tools"); import cc; print(cc.WINSYSROOT or "NO_BUNDLED_SDK")'
        run = subprocess.run([str(root / 'deps/python/python.exe'), '-c', cmd], cwd=root,
                             capture_output=True, text=True, timeout=30)
        if run.returncode or str(root / 'deps/msvc') not in run.stdout:
            raise RuntimeError('Bundled compiler configuration failed: ' + run.stdout + run.stderr)
        result['compiler_configuration'] = 'ok'
    os_mods = root / 'tools/os_mods.py'
    if os_mods.is_file():
        status_run = subprocess.run([str(root / 'deps/python/python.exe'), str(os_mods), 'status'], cwd=root,
                                    capture_output=True, text=True, timeout=30)
        if status_run.returncode:
            raise RuntimeError('os_mods status check failed: ' + status_run.stdout + status_run.stderr)
        status_data = json.loads(status_run.stdout)
        needs = status_data.get('needs_build') or status_data.get('needs_build_vanilla') or ''
        if needs:
            raise RuntimeError('Packaged game reports rebuild needed: ' + needs)
        result['game_uptodate'] = True
    result['privacy_clean'] = privacy_check(root)['ok']
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['prepare', 'check', 'verify', 'privacy'])
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == 'verify':
            result = verify(root, args.strict)
        elif args.command == 'check':
            result = check(root)
        elif args.command == 'privacy':
            result = privacy_check(root)
        else:
            result = prepare(root)
        code = 0 if result['ok'] else 1
    except Exception as error:
        result, code = {'ok': False, 'error': str(error)}, 1
    portable_dir = root / 'portable'
    portable_dir.mkdir(parents=True, exist_ok=True)
    (portable_dir / (args.command + '-result.json')).write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
