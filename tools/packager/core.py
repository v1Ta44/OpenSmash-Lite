from __future__ import annotations

from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import re
import struct
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

from . import plugins, split, portable_update as updates
from .portable_support import privacy_check
from .portable_support import safe_file, sha256, sync_build_timestamps, verify

GIB = 1024 ** 3
SHADER_SEED_TARGET = 'dump/shadercache/seed.tar.zst'
INCOMPRESSIBLE_SUFFIXES = {
    '.nca', '.zst', '.zip', '.7z', '.gz', '.xz', '.bz2',
    '.png', '.jpg', '.jpeg', '.webp', '.ogg', '.mp4', '.webm',
}
INCOMPRESSIBLE_NAMES = {'romfs_patch.bin'}
UTF8_SITE = ('import sys\n'
             'for stream in (sys.stdout, sys.stderr):\n'
             '    if stream is not None and hasattr(stream, "reconfigure"):\n'
             '        stream.reconfigure(encoding="utf-8", errors="backslashreplace")\n')
SKIP_DIRS = {'.git', '.venv', '__pycache__', '.pytest_cache', 'node_modules'}
SKIP_SUFFIXES = {'.log', '.tmp', '.partial', '.pdb', '.map', '.obj', '.rsp', '.pyc', '.pyo', '.keys', '.dmp', '.mdmp'}
SOURCE_DIRS = ['tools', 'runtime', 'third_party', 'launchers', 'locales', 'media',
               'ssbu-recomp/fighter_sdk', 'ssbu-recomp/runtime']
REQUIRED = [
    
    'dump/exefs/main', 'dump/exefs/main.npdm', 'dump/exefs/rtld', 'dump/exefs/sdk', 'dump/exefs/subsdk0',
    'dump/modules/main.reloc.bin', 'dump/modules/sdk.reloc.bin', 'dump/modules/subsdk0.reloc.bin',
    'dump/modules/romfs.cfg', 'dump/modules/aoc.cfg',
    'tools/install_opensmash.ps1', 'tools/modmanager/server.py', 'LICENSE',
]
ROOT_ALLOWED_FILES = {'LICENSE', 'NOTICE.md', 'requirements.txt'}
VC_RUNTIME_DLLS = ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')
DEFAULT_ONLINE_SERVER_TXT = 'off\n'
DEFAULT_BUILD_FOLDERS_TXT = (
    '# Portable OpenSmash package: original Switch source folders are not bundled.\n'
    'game=\n'
    'keys=\n'
)
CORE_PYTHON_DISTS = ('pycryptodomex', 'zstandard', 'tomli')
OPTIONAL_PYTHON_DISTS = (
    'py7zr', 'backports_zstd', 'pybcj', 'brotli', 'inflate64',
    'multivolumefile', 'psutil', 'pyppmd', 'texttable',
)
DIST_FALLBACK_PATHS = {
    'pycryptodomex': ['Cryptodome'],
    'zstandard': ['zstandard'],
    'tomli': ['tomli'],
    'py7zr': ['py7zr'],
    'texttable': ['texttable.py'],
}
FORBIDDEN_PREFIXES = (
    'save/', 'save_backups/', 'album/', 'screenshots/', 'captures/', 'miis/',
    'reports/', 'keys/', 'firmware/', 'user/', 'config/',
    'build/cache/', 'build/config/', 'build/work/',
    'dump/shadercrash/', 'dump/shadercache/nvidia/',
    'dump/skyline/sd/ultimate/arcropolis/config/',
    'dump/skyline/sd/ultimate/arcropolis/logs/',
    'deps/venv/', '.venv/', 'tools/nex/state/', 'portable/webview-profile/',
)
FORBIDDEN_FILES = {
    'netplay_id.txt', 'netplay_address.txt', 'online_name.txt', 'online_direct.txt',
    'online_delay.txt', 'online_protocol.txt', 'online_rollback.txt',
    'display.ini', 'controllers.ini', 'launcher.ini',
    'dump/game_source.txt', 'dump/shadercache/warm_picks.txt',
    'dump/shadercache/shader_backend.json', 'dump/shadercache/vulkan_pipelines.done',
    'dump/shadercache/complete.txt', 'dump/shadercache/vulkan_ready.txt',
    'dump/skyline/probe.log', 'build/mod-check-path.txt', 'build/launch_mode.txt',
    'tools/modmanager/installed.json', '.env',
}


class PackError(RuntimeError):
    pass


@dataclass
class Options:
    source: Path
    output: Path
    python_home: Path | None = None
    site_packages: Path | None = None
    webview: Path | None = None
    toolchain: bool = True
    shader_cache: bool = True
    archive: bool = False
    runtime: Path = split.OUT
    launcher: Path = split.ROOT / 'build/lite-launcher/OpenSmash.exe'
    repo: str = ''
    channel: str = 'testing'
    version: str = '1.0.0'


@dataclass
class Entry:
    source: Path
    target: str
    size: int
    mtime_ns: int
    mutable: bool = False


@dataclass
class Plan:
    options: Options
    entries: dict[str, Entry] = field(default_factory=dict)
    generated: dict[str, bytes] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    references: dict[str, list[str]] = field(default_factory=dict)
    commit: str = ''
    dirty: bool = False
    fonts_mode: str = ''
    privacy_clean: bool = False
    seed_shaders: list[Path] = field(default_factory=list)
    seed_raw_bytes: int = 0

    @property
    def size(self):
        return sum(e.size for e in self.entries.values()) + sum(map(len, self.generated.values()))

    def report(self):
        return {
            'source': str(self.options.source),
            'output': str(self.options.output),
            'files': len(self.entries) + len(self.generated),
            'bytes': self.size,
            'gib': round(self.size / GIB, 2),
            'commit': self.commit,
            'dirty': self.dirty,
            'toolchain': self.options.toolchain,
            'shader_cache': self.options.shader_cache,
            'shader_seed_files': len(self.seed_shaders),
            'fonts_mode': self.fonts_mode,
            'privacy_audit': 'ok' if self.privacy_clean else 'pending',
            'warnings': self.warnings,
            'romfs': self.references,
        }


def payload_root() -> Path:
    return Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))


def tree_files(folder: Path, filter_build=False):
    """List regular files only. Reject links and cycles."""
    def walk(current, ancestors):
        real = current.resolve()
        if real in ancestors:
            raise PackError('Directory link cycle: ' + str(current))
        for child in sorted(current.iterdir(), key=lambda p: p.name.casefold()):
            if child.resolve() != child.absolute():
                raise PackError('Linked source: ' + str(child))
            if child.is_dir():
                if (child.name in SKIP_DIRS
                        or (child.name in {'bin', 'obj'} and current.name in {'OpenSmash.Launcher', 'OpenSmash.Core', 'OpenSmash.Avalonia'})
                        or (child.name == 'state' and current.name == 'nex')
                        or child.name.endswith(('.work', '.backup'))
                        or '.work.' in child.name):
                    continue
                yield from walk(child, ancestors | {real})
            elif child.is_file():
                low = child.name.lower()
                if child.suffix.lower() in SKIP_SUFFIXES or low in {'thumbs.db', '.ds_store', '.env'}:
                    continue
                if low.startswith('.env.') and low != '.env.example':
                    continue
                if low == 'installed.json' and current.name == 'modmanager':
                    continue
                if filter_build and child.suffix.lower() not in {'.exe', '.dll', '.lib', '.txt', '.json'}:
                    continue
                yield child
            elif child.is_symlink():
                raise PackError('Broken file link: ' + str(child))
    if folder.is_dir():
        yield from walk(folder, set())


def is_mutable(name):
    return (name.startswith(('save/', 'album/', 'config/', 'mods/', 'skyline/', 'reports/',
                             'dump/shadercache/', 'dump/mods/', 'dump/skyline/', 'dump/aot/',
                             'build/cache/', 'build/rt/', 'build/nro/'))
            or (name.startswith('dump/modules/romfs') and name.endswith(('.cfg', '.layers')))
            or name in {
                'portable/update.json', 'dump/files_check.tsv', 'build/python_path.txt',
                'build/launch_mode.txt', 'build/online_files.txt',
                'netplay_id.txt', 'online_name.txt', 'online_direct.txt',
                'online_delay.txt', 'online_server.txt', 'online_protocol.txt', 'online_rollback.txt',
                'display.ini', 'controllers.ini', 'launcher.ini',
            })


def add(plan, source, target, mutable=None):
    source = Path(source)
    target = target.replace('\\', '/')
    if target.startswith('/') or '..' in Path(target).parts or ':' in target:
        raise PackError('Unsafe destination: ' + target)
    if not source.is_file() or source.absolute() != source.resolve():
        raise PackError('Required file is missing: ' + str(source))
    key = target.casefold()
    existing = plan.entries.get(key)
    if existing:
        if existing.source.resolve() != source.resolve():
            raise PackError('Two files map to the same destination: ' + target)
        return
    info = source.stat()
    plan.entries[key] = Entry(source, target, info.st_size, info.st_mtime_ns,
                              is_mutable(target) if mutable is None else mutable)


def add_tree(plan, source, target, **kwargs):
    for path in tree_files(source, **kwargs):
        add(plan, path, (Path(target) / path.relative_to(source)).as_posix())


def generated(plan, name, content):
    plan.entries.pop(name.casefold(), None)
    plan.generated[name] = content.encode('utf-8') if isinstance(content, str) else content


def _python_from_venv_cfg(cfg: Path) -> Path | None:
    if not cfg.is_file():
        return None
    for line in cfg.read_text(encoding='utf-8-sig').splitlines():
        key, separator, value = line.partition('=')
        if separator and key.strip() == 'home':
            candidate = Path(value.strip())
            if (candidate / 'python.exe').is_file():
                return candidate
    return None


def detect_python(opts):
    if opts.python_home:
        home = opts.python_home.resolve()
    else:
        local = opts.source / 'deps/python'
        if (local / 'python.exe').is_file():
            home = local
        elif not getattr(sys, 'frozen', False):
            home = Path(sys.base_prefix)
        else:
            home = (_python_from_venv_cfg(opts.source / 'deps/venv/pyvenv.cfg')
                    or _python_from_venv_cfg(opts.source / '.venv/pyvenv.cfg'))
            if home is None:
                for base in [Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs/Python',
                             Path(os.environ.get('ProgramFiles', 'C:/Program Files'))]:
                    candidates = sorted(base.glob('Python3*/python.exe'), reverse=True)
                    if candidates:
                        home = candidates[0].parent
                        break
            if home is None:
                raise PackError('No complete Python installation found. Set --python-home.')
    if not (home / 'python.exe').is_file():
        raise PackError('Not a Python installation: ' + str(home))
    site = opts.site_packages
    if site is None:
        candidates = [
            opts.source / 'deps/venv/Lib/site-packages',
            opts.source / '.venv/Lib/site-packages',
            home / 'Lib/site-packages',
        ]
        site = next((p for p in candidates if (p / 'Cryptodome').is_dir()), None)
    if site is None or not (site / 'Cryptodome').is_dir():
        raise PackError('Python package Cryptodome is required; set --site-packages.')
    # Validate ABI and required dependencies with the exact interpreter that will be copied.
    code = (
        'import importlib, sys, struct; '
        'sys.path.insert(0, sys.argv[1]); '
        'from Cryptodome.Cipher import AES; '
        'assert struct.calcsize("P") == 8; '
        'importlib.import_module("zstandard" if sys.version_info < (3, 14) else "compression.zstd"); '
        'importlib.import_module("tomli" if sys.version_info < (3, 11) else "tomllib"); '
        'print(sys.version_info.major, sys.version_info.minor)'
    )
    run = subprocess.run([str(home / 'python.exe'), '-I', '-c', code, str(site.resolve())],
                         capture_output=True, text=True, timeout=30)
    if run.returncode:
        raise PackError('Python/package ABI validation failed: ' + run.stderr)
    version = run.stdout.strip().splitlines()[-1].split()
    if int(version[0]) != 3 or int(version[1]) < 10:
        raise PackError('Python 3.10+ x64 is required')
    return home, site.resolve(), ''.join(version)


def _add_distribution(plan, site: Path, dist_prefix: str) -> bool:
    added = False
    for dist_info in sorted(site.glob(f'{dist_prefix}-*.dist-info')):
        add_tree(plan, dist_info, 'deps/python/Lib/site-packages/' + dist_info.name)
        added = True
        record = dist_info / 'RECORD'
        if record.is_file():
            with record.open('r', encoding='utf-8-sig', newline='') as handle:
                for row in csv.reader(handle):
                    if not row:
                        continue
                    rel = row[0].replace('\\', '/').lstrip('/')
                    if not rel or '..' in Path(rel).parts or rel.startswith('..') or ':' in rel:
                        continue
                    parts = Path(rel).parts
                    if '__pycache__' in parts or rel.lower().endswith(('.pyc', '.pyo')):
                        continue
                    src = site / rel
                    if src.is_file():
                        add(plan, src, 'deps/python/Lib/site-packages/' + rel)
    if not added:
        for fallback in DIST_FALLBACK_PATHS.get(dist_prefix, ()):
            src = site / fallback
            if src.is_dir():
                add_tree(plan, src, 'deps/python/Lib/site-packages/' + fallback)
                added = True
            elif src.is_file():
                add(plan, src, 'deps/python/Lib/site-packages/' + fallback)
                added = True
    return added


def add_python(plan):
    home, site, version = detect_python(plan.options)
    for file in home.iterdir():
        if file.is_file() and re.fullmatch(r'(pythonw?\.exe|python\d+\.dll|vcruntime140(_1)?\.dll|LICENSE\.txt)', file.name, re.I):
            add(plan, file, 'deps/python/' + file.name)
    # A complete stdlib plus DLLs is relocatable; never copy pyvenv.cfg or an entire developer site-packages.
    for folder in ['Lib', 'DLLs']:
        for file in tree_files(home / folder):
            rel = file.relative_to(home / folder)
            if rel.parts[0] in {'site-packages', 'test', 'tests', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip'}:
                continue
            add(plan, file, f'deps/python/{folder}/' + rel.as_posix())
    for dist in CORE_PYTHON_DISTS:
        _add_distribution(plan, site, dist)
    has_py7zr = False
    for dist in OPTIONAL_PYTHON_DISTS:
        if _add_distribution(plan, site, dist) and dist == 'py7zr':
            has_py7zr = True
    if not has_py7zr:
        plan.warnings.append('Python package py7zr was not found; .7z mod archives will require 7-Zip on the target PC.')
    pth = '.\nLib\nDLLs\nLib/site-packages\n../../tools\nimport site\n'
    generated(plan, f'deps/python/python{version}._pth', pth)
    generated(plan, 'deps/python/Lib/site-packages/sitecustomize.py', UTF8_SITE)
    # python.exe's subprocess SSL on another machine needs the bundled OpenSSL DLLs (in DLLs).
    plan.options.python_home = home


def find_webview(explicit):
    if explicit:
        path = explicit.resolve()
        if not (path / 'msedgewebview2.exe').is_file():
            raise PackError('--webview must contain msedgewebview2.exe')
        return path
    candidates = []
    for base in [os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)'),
                 os.environ.get('ProgramFiles', 'C:/Program Files'), os.environ.get('LOCALAPPDATA', '')]:
        candidates += list((Path(base) / 'Microsoft/EdgeWebView/Application').glob('*/msedgewebview2.exe'))
    def version(p):
        try:
            return tuple(map(int, p.parent.name.split('.')))
        except ValueError:
            return ()
    if not candidates:
        raise PackError('WebView2 runtime not found. Supply a local Fixed Version Runtime directory with --webview.')
    return max(candidates, key=version).parent


def _deps_record(folder: Path) -> Path | None:
    for name in ('windowsmash.json', 'opensmash.json'):
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def add_toolchain(plan):
    root = plan.options.source
    if not _deps_record(root / 'deps/llvm'):
        raise PackError('Bundled LLVM not found: deps/llvm/windowsmash.json')
    add_tree(plan, root / 'deps/llvm', 'deps/llvm')
    if _deps_record(root / 'deps/msvc'):
        add_tree(plan, root / 'deps/msvc', 'deps/msvc')
        return
    # Snapshot the locally installed headers and x64 libraries into clang's supported /winsysroot layout.
    vc, sdk = [], []
    for base in [os.environ.get('ProgramFiles', 'C:/Program Files'),
                 os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')]:
        vc += list(Path(base).glob('Microsoft Visual Studio/*/*/VC/Tools/MSVC/*/lib/x64/libcmt.lib'))
        sdk += list(Path(base).glob('Windows Kits/10/Lib/*/um/x64/kernel32.lib'))
    def version(path):
        return tuple(int(n) for n in path.name.split('.') if n.isdigit())
    if not vc or not sdk:
        raise PackError('Native mod compilation needs MSVC/Windows SDK. Install them or use --no-toolchain.')
    vc_root = max((p.parents[2] for p in vc), key=version)
    sdk_lib = max((p.parents[2] for p in sdk), key=version)
    sdk_root = sdk_lib.parents[1]
    for leaf in ['include', 'lib/x64']:
        add_tree(plan, vc_root / leaf, f'deps/msvc/VC/Tools/MSVC/{vc_root.name}/{leaf}')
    for leaf in ['ucrt', 'um', 'shared', 'winrt', 'cppwinrt']:
        add_tree(plan, sdk_root / 'Include' / sdk_lib.name / leaf,
                 f'deps/msvc/Windows Kits/10/Include/{sdk_lib.name}/{leaf}')
    for leaf in ['ucrt/x64', 'um/x64']:
        add_tree(plan, sdk_lib / leaf, f'deps/msvc/Windows Kits/10/Lib/{sdk_lib.name}/{leaf}')
    generated(plan, 'deps/msvc/windowsmash.json', json.dumps({
        'what': 'Local MSVC and Windows SDK snapshot for portable native mod builds',
        'msvc': vc_root.name, 'sdk': sdk_lib.name, 'source': 'locally installed toolchain'}, indent=2))


def _rewrite_romfs_cfg(plan, cfg: Path, target_name: str):
    root = plan.options.source
    lines = cfg.read_text(encoding='utf-8-sig').splitlines()
    if not lines:
        raise PackError('Empty RomFS config: ' + str(cfg))
    layered = lines[0] == 'layered'
    indices = range(1, len(lines)) if layered else [0]
    refs = []
    for index in indices:
        value = lines[index].strip().strip('"')
        if not value:
            continue
        path = Path(value)
        if not path.is_absolute():
            path = root / value
        if not path.is_file():
            # Mirrors the native runtime's relocation fallback for old dump paths.
            normalized = value.replace('\\', '/')
            marker = normalized.lower().rfind('/dump/')
            if marker >= 0:
                path = root / normalized[marker + 1:]
        if not path.is_file():
            raise PackError(f'{cfg.name} references missing file: {value}')
        rel = path.resolve().relative_to(root).as_posix()
        if not re.fullmatch(r'dump/modules/(base-[\da-fA-F]+\.nca|romfs\.layers|romfs_patch\.bin|romfs\.bin|data\.arc)', rel):
            raise PackError('Unexpected RomFS reference: ' + rel)
        add(plan, path, rel)
        lines[index] = rel
        refs.append(rel)
    plan.references[target_name] = refs
    generated(plan, target_name, '\n'.join(lines) + '\n')


def rewrite_romfs(plan):
    root = plan.options.source
    modules_dir = root / 'dump/modules'
    vanilla_cfg = modules_dir / 'romfs_vanilla.cfg'
    for cfg in (modules_dir / n for n in ('romfs.cfg', 'romfs_base.cfg', 'romfs_vanilla.cfg')):
        if not cfg.is_file():
            continue
        if cfg.name == 'romfs.cfg' and vanilla_cfg.is_file():
            # Always ship the clean unmodded RomFS config as romfs.cfg.
            continue
        _rewrite_romfs_cfg(plan, cfg, cfg.relative_to(root).as_posix())
    if vanilla_cfg.is_file():
        _rewrite_romfs_cfg(plan, vanilla_cfg, 'dump/modules/romfs.cfg')


def _shader_tool(plan):
    # Private baseline only. The public updater installs neither this helper nor game-derived files.
    import shader_aot
    exe = plan.options.runtime / 'shaderaot.exe'
    shader_aot.build_tool(str(exe), packaging=True)
    shader_aot.check_portable_tool(str(exe), plan.options.source)
    result = subprocess.run([exe, '--spirv-version'], capture_output=True, text=True, timeout=15,
                            env=dict(os.environ, SSBU_EXACT_F16='0'))
    tag = result.stdout.strip()
    if result.returncode or not re.fullmatch(r'g\d+\.[0-9a-f]{8}', tag):
        raise PackError('Packaged shaderaot cannot load the packaged glslang translator: ' + result.stderr)
    add(plan, exe, 'build/shaderaot.exe', mutable=False)
    return tag


def _open_zstd_writer(raw_stream):
    if sys.version_info < (3, 14):
        import zstandard
        return zstandard.ZstdCompressor(level=3, threads=-1).stream_writer(raw_stream, closefd=False)
    import compression.zstd as zstd_mod
    return zstd_mod.ZstdFile(raw_stream, mode='wb', level=3)


def _write_shader_seed(seed_files: list[Path], destination: Path, log=print) -> tuple[int, str]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + '.partial')
    meta_bytes = json.dumps({'schema': 1, 'count': len(seed_files)}, separators=(',', ':')).encode('utf-8')
    with temporary.open('wb') as raw:
        with _open_zstd_writer(raw) as zstream:
            with tarfile.open(fileobj=zstream, mode='w|') as tar:
                meta = tarfile.TarInfo(name='.seed-meta.json')
                meta.size = len(meta_bytes)
                meta.mtime = 0
                meta.mode = 0o644
                meta.uid = 0
                meta.gid = 0
                meta.uname = ''
                meta.gname = ''
                tar.addfile(meta, io.BytesIO(meta_bytes))
                for src in seed_files:
                    st = src.stat()
                    info = tarfile.TarInfo(name=src.name)
                    info.size = st.st_size
                    info.mtime = int(st.st_mtime)
                    info.mode = 0o644
                    info.uid = 0
                    info.gid = 0
                    info.uname = ''
                    info.gname = ''
                    with src.open('rb') as handle:
                        tar.addfile(info, handle)
    os.replace(temporary, destination)
    seed_bytes = destination.stat().st_size
    seed_sha = sha256(destination)
    log(f'Packed shader seed: {len(seed_files)} files -> {seed_bytes / (1024 ** 2):.1f} MiB')
    return seed_bytes, seed_sha


def _seed_shaders(plan, tag):
    # Incremental preparation checks coverage and writes this installation's own completion markers.
    import shader_aot
    root = plan.options.source
    folder = root / 'dump/shadercache'
    if not folder.is_dir():
        return
    header = (root / 'runtime/gpu_shader_cache.h').read_text(encoding='utf-8')
    base, library = tag.split('.')
    exact = 'g' + str(int(base[1:]) + int(shader_aot.EXACT_F16.search(header).group(1))) + '.' + library
    dxbc = 'v' + str(shader_aot.dxbc_version(root))
    pattern = re.compile(r'(.+?)_(vs|ps)_[0-9a-f]{16}_[0-9a-f]{8}_0{16}\.(dxbc|spv)')
    items = []
    for file in folder.iterdir():
        m = pattern.fullmatch(file.name)
        if not m or file.is_symlink() or not file.is_file():
            continue
        prefix, _, ext = m.groups()
        if prefix not in ((dxbc,) if ext == 'dxbc' else (tag, exact)):
            continue
        size = file.stat().st_size
        with file.open('rb') as stream:
            head = stream.read(32)
        if ext == 'spv':
            if size < 20 or size % 4 or head[:4] != b'\x03\x02\x23\x07':
                continue
        elif len(head) < 32 or head[:4] != b'DXBC' or struct.unpack_from('<I', head, 24)[0] != size:
            continue
        items.append((file.name, file, size))
    items.sort(key=lambda item: item[0])
    plan.seed_shaders = [file for _, file, _ in items]
    plan.seed_raw_bytes = sum(size for _, _, size in items)


def _add_clean_dump_and_mods(plan):
    source = plan.options.source
    records, bases, files = plugins.prepare(source)
    for _, rel in files:
        add(plan, source / rel, rel.as_posix())
    generated(plan, 'dump/nro/bases.txt', bases)
    for row in bases.splitlines():
        name = row.split()[0]
        if not re.fullmatch(r'lua2cpp_\w+|(' + '|'.join(plugins.ALL) + ')', name):
            raise PackError('Invalid NRO name')
        for rel in (f'dump/nro/{name}.nro', f'dump/modules/{name}.reloc.bin'):
            add(plan, source / rel, rel)
    for rel in REQUIRED:
        if rel.startswith('dump/') and not rel.endswith('romfs.cfg'):
            add(plan, source / rel, rel)
    for mod in plugins.ALL:
        for fname in ('g_module.c', 'inline_hooks.txt', 'plugin_patches.txt', 'translation.sha256', 'generator.txt'):
            rel = f'build/nro/{mod}/{fname}'
            if (plugins.WORK / rel).exists():
                add(plan, plugins.WORK / rel, rel)
        rel = f'build/plugins/{mod}.dll'
        add(plan, plugins.WORK / rel, rel)
        # Distribution cache is bound to the translated inputs and DLL content, never the compiler's install path.
        generated(plan, rel + '.portable', sha256(plugins.WORK / rel))
    generated(plan, 'dump/skyline/plugins.txt', '\n'.join(plugins.ALL) + '\n')
    generated(plan, 'dump/skyline/plugin_dlls.txt', ''.join(f'build/plugins/{m}.dll\n' for m in plugins.ALL))
    generated(plan, 'dump/skyline/mods.txt', 'TrainingModpack\n')
    generated(plan, 'dump/skyline/plugins.json', json.dumps(records, indent=1) + '\n')
    generated(plan, 'dump/skyline/csk.json', '[]\n')
    generated(plan, 'dump/skyline/paramconfig.json', '{"entries":[]}\n')
    generated(plan, 'dump/skyline/hidden.txt', '')
    generated(plan, 'dump/skyline/prcxml_redirects.txt', '')
    # Record only Training hooks proven against the build's generated tables.
    targets = plugins.training_targets(source)
    for file, rows in targets.items():
        seed = (source / 'tools/skyline_seed' / file).read_text(encoding='utf-8')
        suffix = ' training_modpack' if file == 'patches.txt' else ''
        lines = [' '.join((m, f'{a:x}', *args)) + suffix for m, a, *args in rows]
        generated(plan, 'dump/skyline/' + file, seed.rstrip() + '\n' + '\n'.join(lines) + '\n')
    generated(plan, 'build/training-targets.json', json.dumps(targets))
    skyline_dir = source / 'dump/skyline'
    arc_res = skyline_dir / 'sd/ultimate/arcropolis/resources'
    for file in tree_files(arc_res):
        name = file.relative_to(arc_res).as_posix()
        if name in ('config.json', 'ui/message/msg_menu.xmsbt') or re.fullmatch(
                r'ui/layout/menu/arcadia/arcadia(?:_changelog|_config|_loglevel|_top|_workspace)?/layout\.arc', name):
            add(plan, file, file.relative_to(source).as_posix())
    has_arcropolis = (source / 'skyline/plugins/libarcropolis.nro').is_file()
    generated(plan, 'dump/mods/applied.json',
              json.dumps({'mods': [], 'files': 0, 'skipped': {}, 'arcropolis': has_arcropolis}) + '\n')
    generated(plan, 'mods/mods.json', json.dumps({'order': ['TrainingModpack'],
              'mods': {'TrainingModpack': {'enabled': True}}, 'code_patches': True}))
    if (source / 'dump/aot/programs.pack').is_file():
        add(plan, source / 'dump/aot/programs.pack', 'dump/aot/programs.pack')
    tag = _shader_tool(plan)
    if plan.options.shader_cache:
        _seed_shaders(plan, tag)


def _generate_filecheck_metadata(plan):
    generated(plan, 'dump/build_folders.txt', DEFAULT_BUILD_FOLDERS_TXT)
    listed_dirs = ('dump/exefs/', 'dump/nro/', 'dump/fonts/', 'dump/modules/')
    items = []
    for entry in plan.entries.values():
        rel = entry.target
        if any(rel.startswith(prefix) and '/' not in rel[len(prefix):] for prefix in listed_dirs):
            if entry.size > 0:
                items.append((rel, entry.size))
    for rel, content in plan.generated.items():
        if any(rel.startswith(prefix) and '/' not in rel[len(prefix):] for prefix in listed_dirs):
            if len(content) > 0:
                items.append((rel, len(content)))
    items.sort(key=lambda pair: pair[0].casefold())
    lines = [f'{size}\t{rel}' for rel, size in items]
    generated(plan, 'dump/files_check.tsv', '\n'.join(lines) + ('\n' if lines else ''))


def _git_output(source: Path, *args: str) -> str:
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    return subprocess.check_output(
        ['git', '--no-pager', '-C', str(source), *args],
        text=True, encoding='utf-8', stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
    )


def _add_vc_runtime(plan):
    source_build = plan.options.source / 'build'
    sys32 = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32'
    for dll in VC_RUNTIME_DLLS:
        target = 'build/' + dll
        if target.casefold() in plan.entries:
            continue
        candidate = source_build / dll
        if not candidate.is_file():
            candidate = sys32 / dll
        if candidate.is_file():
            add(plan, candidate, target)
        else:
            plan.warnings.append(f'VC++ runtime DLL not found for bundling: {dll}')


def _check_leak_text(label: str, text: str, source: Path):
    low = text.lower()
    home = str(Path.home()).lower()
    src = str(source).lower()
    for needle in (home, src):
        if needle and len(needle) > 4 and needle in low:
            raise PackError(f'Privacy audit failed: {label} leaks host path {needle}')
    if re.search(r'[a-z]:[/\\]users[/\\](?!\.\.\.)', low):
        raise PackError(f'Privacy audit failed: {label} contains user directory path')
    if re.search(r'(?i)\bd:[/\\]yuzu\b', text):
        raise PackError(f'Privacy audit failed: {label} contains local emulator path')


def audit_privacy(plan: Plan) -> None:
    all_targets = [entry.target for entry in plan.entries.values()] + list(plan.generated.keys())
    for target in all_targets:
        norm = target.replace('\\', '/')
        low = norm.casefold()
        if low in FORBIDDEN_FILES:
            raise PackError('Privacy audit failed: forbidden file ' + norm)
        if low.startswith(FORBIDDEN_PREFIXES):
            raise PackError('Privacy audit failed: forbidden personal directory ' + norm)
        if low.startswith('mods/') and low != 'mods/mods.json' and low not in plugins.training_paths():
            raise PackError('Privacy audit failed: user mod file ' + norm)
        if Path(low).name in FORBIDDEN_FILES or low.endswith(('.keys', '.tik', '.dmp', '.mdmp')):
            raise PackError('Privacy audit failed: forbidden credential/dump suffix ' + norm)
        if Path(low).name.startswith('.env.') and Path(low).name != '.env.example':
            raise PackError('Privacy audit failed: forbidden environment secret ' + norm)
        if re.match(r'^dump/shadercache/vulkan_[^/]+\.(pipelines|warm(\..*)?|ssbo\.warm)$', low):
            raise PackError('Privacy audit failed: host-specific pipeline cache ' + norm)
    for name, content in plan.generated.items():
        if name.casefold().endswith(('.cfg', '.txt', '.tsv', '.json', '.layers', '.ini')):
            try:
                text = content.decode('utf-8')
            except UnicodeDecodeError:
                continue
            _check_leak_text(name, text, plan.options.source)
    for record_rel in ('deps/llvm/windowsmash.json', 'deps/llvm/opensmash.json',
                       'deps/msvc/windowsmash.json', 'deps/msvc/opensmash.json'):
        entry = plan.entries.get(record_rel.casefold())
        if entry and entry.source.is_file():
            _check_leak_text(record_rel, entry.source.read_text(encoding='utf-8', errors='replace'), plan.options.source)
    for entry in plan.entries.values():
        if entry.target.startswith(('tools/', 'dump/', 'build/', 'portable/', 'locales/', 'launchers/')) and entry.source.suffix.lower() in ('.json', '.cfg', '.txt', '.ini', '.tsv', '.py', '.ps1', '.bat'):
            data = entry.source.read_text(encoding='utf-8', errors='replace')
            _check_leak_text(entry.target, data.replace('\\\\', '\\'), plan.options.source)
    for entry in plan.entries.values():
        if entry.target.startswith('build/') and entry.source.suffix.lower() in {'.exe', '.dll'}:
            if entry.size > 64 << 20:
                continue
            data = entry.source.read_bytes().lower()
            if any(str(path).lower().encode(enc) in data for path in (plan.options.source, Path.home())
                   for enc in ('utf-8', 'utf-16le')):
                raise PackError('Local path in ' + entry.target)
    plan.privacy_clean = True


def make_plan(options: Options) -> Plan:
    options.source = options.source.resolve()
    options.output = options.output.resolve()
    source, output = options.source, options.output
    if not output.is_relative_to(source / 'dist') or output == source / 'dist' or output.is_relative_to(source / 'dist/releases'):
        raise PackError('Choose a fresh private folder under dist/')
    updates.version(options.version)
    if options.repo:
        updates.repo_name(options.repo)
    if options.channel not in updates.CHANNELS:
        raise ValueError('Unknown channel')
    if not options.runtime.resolve().is_relative_to(source / 'build') or not options.launcher.resolve().is_relative_to(source / 'build'):
        raise PackError('Use the isolated Lite build directory')
    split.probe(options.runtime)
    if (options.runtime / 'ssbu_game.dll').stat().st_size < 100 << 20:
        raise PackError('Expected a real split game library, not the runtime test fixture')
    if not (options.runtime / 'rt/nro_table.c').exists() or any(
            name not in {'main', 'sdk', 'subsdk0'} and not name.startswith('lua2cpp_')
            for name in re.findall(r'&rt_module_(\w+)', (options.runtime / 'rt/nro_table.c').read_text())):
        raise PackError('Rebuild the split game without linked mod plugins')
    if output.exists():
        raise PackError('Output already exists; choose a new output directory: ' + str(output))
    for name in REQUIRED:
        if not (source / name).is_file():
            raise PackError('Source is not fully built; missing ' + name)
    if (source / 'OpenSmash.Core/YuzuRoom.cs').is_file() or (source / 'build/yuzu').is_dir():
        for name in ('build/yuzu/enet.dll', 'build/yuzu/libzstd.dll'):
            if not (source / name).is_file():
                raise PackError('Source is missing Yuzu room client library: ' + name)
    has_fw_fonts = any((source / 'dump/fonts').glob('*.bfttf'))
    has_open_fonts = ((source / 'dump/fonts.none').is_file()
                      and (source / 'third_party/fonts_open').is_dir()
                      and any((source / 'third_party/fonts_open').glob('*.ttf')))
    if not has_fw_fonts and not has_open_fonts:
        raise PackError('Fonts are missing: need dump/fonts/* or dump/fonts.none with third_party/fonts_open/*.ttf')
    plan = Plan(options)
    plan.fonts_mode = 'firmware' if has_fw_fonts else 'open'
    tracked = _git_output(source, 'ls-files', '-z', '--', *SOURCE_DIRS)
    for rel in tracked.split('\0'):
        if rel and not rel.startswith(('tools/packager/', 'tools/weblauncher/')) and (source / rel).is_file():
            add(plan, source / rel, rel)
    if has_fw_fonts:
        for font in (source / 'dump/fonts').glob('*.bfttf'):
            add(plan, font, 'dump/fonts/' + font.name)
    if (source / 'dump/fonts.none').is_file():
        add(plan, source / 'dump/fonts.none', 'dump/fonts.none')
    _add_clean_dump_and_mods(plan)
    for rel in sorted(updates.RUNTIME | {'build/ssbu_game.dll'}):
        if rel == 'build/commit.txt':
            generated(plan, rel, _git_output(source, 'rev-parse', 'HEAD').strip() + '\n')
        else:
            path = source / rel if rel.startswith('build/yuzu/') else options.runtime / Path(rel).name
            add(plan, path, rel)
    _add_vc_runtime(plan)
    for file in ('enet-LICENSE.txt', 'zstd-LICENSE.txt', 'zstd-COPYING.txt', 'versions.json'):
        add(plan, source / 'build/yuzu' / file, 'build/yuzu/' + file)
    for name in ROOT_ALLOWED_FILES:
        add(plan, source / name, name)
    add(plan, options.launcher, updates.LAUNCHER)
    generated(plan, updates.CATALOG, json.dumps({'schema': 1, 'version': options.version, 'dlls': {}}))
    generated(plan, 'portable/update.json', json.dumps(dict(repo=options.repo, channel=options.channel, **({'sources': updates.default_sources(), 'require_signature': True} if options.repo == updates.DEFAULT_REPO else {}))))
    add(plan, payload_root() / 'portable_update.py', 'portable/update.py')
    # External developer headers are bundled only when native mod compilation is requested.
    if options.toolchain:
        add_toolchain(plan)
    add_python(plan)
    webview = find_webview(options.webview)
    # Browser runtime contains bin/ directories; its tree must be copied without the source-code exclusions.
    for base, dirs, files in os.walk(webview, followlinks=False):
        dirs[:] = [name for name in dirs if name not in {'Crashpad', 'BrowserMetrics'}]
        for name in files:
            path = Path(base) / name
            add(plan, path, 'deps/webview2/' + path.relative_to(webview).as_posix())
    rewrite_romfs(plan)
    add(plan, payload_root() / 'portable_support.py', 'portable/support.py')
    add(plan, payload_root() / 'LICENSE', 'portable/PACKAGER-LICENSE.txt')
    generated(plan, 'online_server.txt', DEFAULT_ONLINE_SERVER_TXT)
    generated(plan, 'Play Offline.bat', '@echo off\r\ncd /d "%~dp0"\r\nstart "" "%~dp0OpenSmash.exe" --offline\r\n')
    generated(plan, 'Play Direct.bat', '@echo off\r\ncd /d "%~dp0"\r\nstart "" "%~dp0OpenSmash.exe" --play\r\n')
    generated(plan, 'Verify Files.bat', '@echo off\r\ncd /d "%~dp0"\r\n"deps\\python\\python.exe" "portable\\support.py" verify\r\nset "result=%errorlevel%"\r\npause\r\nexit /b %result%\r\n')
    generated(plan, '使用说明.txt',
              'OpenSmash Lite 便携测试版（纯净无个人资料）\n\n'
              '双击 OpenSmash.exe 打开启动器。更新源位于 portable/update.json，未配置时跳过在线检查。\n'
              'Play Offline.bat 离线直接启动；Play Direct.bat 使用启动器联机流程直接进入游戏。\n'
              'Verify Files.bat 校验游戏与依赖完整性；运行记录在 portable 目录。\n\n'
              '请先退出游戏，再从启动器顶部进入“存档”或“模组”。\n'
              '在“存档”中选择 save_data 文件夹可替换整份存档。只导入 system_data.bin 会保留回放和自制内容。\n'
              '替换前的存档会保存在 save_backups。要撤销替换，请在右侧备份记录中找到原存档并点击“恢复”。\n'
              '在“模组”列表左侧勾选模组，或搜索后全选当前结果，再点击“启用所选”或“停用所选”。切换筛选时会保留勾选。\n'
              '点击模组右侧的角色与槽位，在列表下方选择原槽位和空闲的 c00 至 c07 槽位后点击“移动槽位”。原模组备份位于 mods/.slot-backups。\n\n'
              '请整体复制整个文件夹，保留 build、dump、deps、third_party 等子目录。\n'
              '无需另装 Python、.NET 8、WebView2、VC++ 运行库或 Visual Studio。\n'
              '运行平台：Windows 10/11 x64，CPU 指令集与 build/isa.txt 一致。\n'
              '本包已排除原机的存档、相册、Mii、账号与登录凭据、个人配置、个人模组及本机路径。\n'
              '首次启动可按需重新配置画面、手柄、昵称与在线选项；更换显卡后可能重新生成管线缓存。\n'
              '自动模式优先使用 Vulkan。AMD 显卡会准备精确半浮点着色器，避免场景变黑。\n'
              '仅在回退或选用 Direct3D 11 时准备 DXBC。首次校验和管线预热可在后台完成。\n'
              '请在英文路径下运行（可含空格），以兼容现有游戏运行时的路径处理。\n')
    # The Python hint is refreshed on every launch and intentionally has no old absolute path.
    generated(plan, 'build/python_path.txt', '')
    try:
        plan.commit = _git_output(source, 'rev-parse', 'HEAD').strip()
        commit_date = _git_output(source, 'log', '-1', '--format=%cs').strip()
        plan.dirty = bool(_git_output(source, 'status', '--porcelain').strip())
        if re.fullmatch(r'[0-9a-fA-F]{40}', plan.commit):
            generated(plan, 'tools/source_version.txt', f'{plan.commit.lower()} {commit_date}\n'.strip() + '\n')
    except (OSError, subprocess.CalledProcessError):
        plan.warnings.append('Source has no readable Git metadata; files will still be copied.')
    _generate_filecheck_metadata(plan)
    if plan.dirty:
        plan.warnings.append('The source has local edits. Current on-disk binaries and resources will be packaged as-is.')
    if not options.toolchain:
        plan.warnings.append('Native mod compilation is excluded. Existing compiled mods remain available.')
    audit_privacy(plan)
    return plan


def compile_launcher(log=print) -> Path:
    base = payload_root()
    prebuilt = split.ROOT / 'build/lite-bootstrap/PortableLauncher.exe'
    source = base / 'native/PortableLauncher.cs'
    if prebuilt.is_file() and source.exists() and prebuilt.stat().st_mtime_ns >= max(source.stat().st_mtime_ns, (base / "portable_update.py").stat().st_mtime_ns):
        return prebuilt
    csc = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    if not csc.is_file():
        raise PackError('C# compiler unavailable; build assets/PortableLauncher.exe on Windows first.')
    prebuilt.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(csc), '/nologo', '/target:winexe', '/platform:x64',
           '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll']
    ico = split.ROOT / 'media/opensmash.ico'
    if ico.is_file():
        cmd.append('/win32icon:' + str(ico))
    cmd.extend(['/resource:' + str(base / 'portable_update.py') + ',OpenSmash.portable_update.py', '/out:' + str(prebuilt), str(source)])
    run = subprocess.run(cmd, capture_output=True, text=True)
    if run.returncode:
        raise PackError('Portable launcher compilation failed: ' + run.stdout + run.stderr)
    log('Built portable bootstrap executable')
    return prebuilt


def copy_and_hash(entry, destination, progress):
    before = entry.source.stat()
    if before.st_size != entry.size or before.st_mtime_ns != entry.mtime_ns:
        raise PackError('Source changed since scan: ' + str(entry.source))
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + '.partial')
    digest = hashlib.sha256()
    with entry.source.open('rb') as src, temporary.open('wb') as dst:
        while block := src.read(8 * 1024 * 1024):
            dst.write(block)
            digest.update(block)
            progress(len(block), entry.target)
    after = entry.source.stat()
    if after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns:
        raise PackError('Source changed while copying: ' + str(entry.source))
    os.replace(temporary, destination)
    shutil.copystat(entry.source, destination, follow_symlinks=True)
    return digest.hexdigest()


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temp, path)


def _archive_compress_type(path: Path) -> int:
    if path.suffix.lower() in INCOMPRESSIBLE_SUFFIXES or path.name.lower() in INCOMPRESSIBLE_NAMES:
        return zipfile.ZIP_STORED
    return zipfile.ZIP_DEFLATED


def archive_package(output, log=print):
    output = Path(output)
    if not output.is_dir():
        raise PackError('Folder does not exist: ' + str(output))
    archive = output.with_suffix(output.suffix + '.zip')
    if archive.exists():
        raise PackError('Archive already exists: ' + str(archive))
    temporary = archive.with_name(archive.name + '.partial')
    entries = []
    total_bytes = 0
    for base, dirs, files in os.walk(output):
        dirs.sort()
        for name in sorted(files):
            path = Path(base) / name
            if path.is_file() and not path.is_symlink():
                size = path.stat().st_size
                entries.append((path, size))
                total_bytes += size
    started = time.monotonic()
    last_log = started
    done_bytes = 0
    stored_bytes = 0
    deflated_bytes = 0
    log('Creating hybrid ZIP64 archive: ' + str(archive))
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as handle:
            for path, size in entries:
                ctype = _archive_compress_type(path)
                arcname = (Path(output.name) / path.relative_to(output)).as_posix()
                level = None if ctype == zipfile.ZIP_STORED else 1
                handle.write(path, arcname, compress_type=ctype, compresslevel=level)
                done_bytes += size
                if ctype == zipfile.ZIP_STORED:
                    stored_bytes += size
                else:
                    deflated_bytes += size
                now = time.monotonic()
                if now - last_log >= 15:
                    last_log = now
                    log(f'Archive {done_bytes / GIB:.2f}/{total_bytes / GIB:.2f} GiB: {arcname}')
        os.replace(temporary, archive)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    elapsed = max(0.0, time.monotonic() - started)
    log(f'Archive ready: {archive} ({archive.stat().st_size / GIB:.2f} GiB, '
        f'stored {stored_bytes / GIB:.2f} GiB / deflated {deflated_bytes / GIB:.2f} GiB in {elapsed:.0f}s)')
    return archive


def build(plan: Plan, log=print, progress=None) -> Path:
    audit_privacy(plan)
    options = plan.options
    output = options.output
    if output.exists():
        raise PackError('Output already exists: ' + str(output))
    stage = output.with_name(output.name + '.partial')
    lock_path = output.with_name(output.name + '.lock')
    output.parent.mkdir(parents=True, exist_ok=True)
    # Kernel lock releases automatically on a crash. The next run rehashes partial copies.
    lock = lock_path.open('a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise PackError('Another build is active: ' + str(lock_path))
    try:
        if stage.is_symlink() or (stage.exists() and stage.resolve().parent != output.parent.resolve()):
            raise PackError('Staging folder is a link outside the output directory')
        stage.mkdir(exist_ok=True)
        for existing in stage.rglob('*'):
            if existing.is_symlink() or existing.absolute() != existing.resolve() or (
                    existing.is_file() and existing.stat().st_nlink > 1):
                raise PackError('Linked item in staging folder: ' + str(existing))
        marker = stage / '.packager-stage.json'
        if marker.exists():
            owner = json.loads(marker.read_text(encoding='utf-8'))
            if owner != {'source': str(options.source), 'output': str(output)}:
                raise PackError('Staging folder belongs to a different source/output')
        elif any(stage.iterdir()):
            raise PackError('Refusing to use an existing non-packager staging directory: ' + str(stage))
        atomic_json(marker, {'source': str(options.source), 'output': str(output)})
        existing_bytes = sum(p.stat().st_size for p in stage.rglob('*') if p.is_file() and not p.is_symlink())
        needed = max(0, plan.size + plan.seed_raw_bytes - existing_bytes) + 256 * 1024 ** 2
        free = shutil.disk_usage(output.parent).free
        if free < needed:
            raise PackError(f'Insufficient free space: need at least {plan.size / GIB:.2f} GiB plus 256 MiB')
        launcher = compile_launcher(log)
        state_path = stage / '.packager-state.json'
        state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
        records = []
        completed, last_time, last_log_time = 0, 0.0, 0.0
        def advance(amount, name):
            nonlocal completed, last_time, last_log_time
            completed += amount
            now = time.monotonic()
            if now - last_time >= 0.25:
                if progress:
                    progress(completed, plan.size, name)
                if now - last_log_time >= 15:
                    last_log_time = now
                    log(f'Copy {completed / GIB:.2f}/{plan.size / GIB:.2f} GiB: {name}')
                last_time = now
        ordered = sorted(plan.entries.values(), key=lambda e: e.target.casefold())
        reusable = {}
        if state:
            log('Validating staged files in parallel before resuming...')
            def reusable_file(entry):
                cached = state.get(entry.target)
                if not cached:
                    return None
                signature = [str(entry.source.resolve()), entry.size, entry.mtime_ns]
                if cached.get('source') != signature:
                    return None
                current = entry.source.stat()
                if current.st_size != entry.size or current.st_mtime_ns != entry.mtime_ns:
                    raise PackError('Source changed since scan: ' + str(entry.source))
                target = safe_file(stage, entry.target)
                if target.is_file() and target.stat().st_size == entry.size and sha256(target) == cached.get('sha256'):
                    return entry.target, cached['sha256']
                return None
            with ThreadPoolExecutor(max_workers=8) as pool:
                for start in range(0, len(ordered), 512):
                    for item in pool.map(reusable_file, ordered[start:start + 512]):
                        if item is not None:
                            reusable[item[0]] = item[1]
                    if start % 4096 == 0:
                        log(f'Resume check {min(start + 512, len(ordered))}/{len(ordered)} files')
        used = set()
        for index, entry in enumerate(ordered):
            target = safe_file(stage, entry.target)
            # A resumed stage may have been edited. Rehash before trusting any previous copy.
            signature = [str(entry.source.resolve()), entry.size, entry.mtime_ns]
            if entry.target in reusable:
                digest = reusable[entry.target]
                advance(entry.size, entry.target)
            else:
                digest = copy_and_hash(entry, target, advance)
            state[entry.target] = {'source': signature, 'sha256': digest}
            records.append({'path': entry.target, 'bytes': entry.size, 'sha256': digest, 'mutable': entry.mutable})
            used.add(entry.target.casefold())
            if index % 500 == 0 or entry.size > 64 << 20:
                atomic_json(state_path, state)
        for name, content in plan.generated.items():
            target = safe_file(stage, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            records.append({'path': name, 'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest(), 'mutable': is_mutable(name)})
            used.add(name.casefold())
        if plan.seed_shaders:
            seed_dest = safe_file(stage, SHADER_SEED_TARGET)
            seed_bytes, seed_sha = _write_shader_seed(plan.seed_shaders, seed_dest, log)
            records.append({'path': SHADER_SEED_TARGET, 'bytes': seed_bytes, 'sha256': seed_sha, 'mutable': True})
            used.add(SHADER_SEED_TARGET.casefold())
        shutil.copyfile(launcher, stage / 'OpenSmash.exe')
        records.append({'path': 'OpenSmash.exe', 'bytes': launcher.stat().st_size, 'sha256': sha256(launcher), 'mutable': False})
        used.add('opensmash.exe')
        # Remove stale files only inside a positively identified staging folder, e.g. when options changed on resume.
        if stage.resolve().parent != output.parent.resolve() or json.loads(marker.read_text(encoding='utf-8'))['output'] != str(output):
            raise PackError('Invalid staging directory boundary')
        for base, dirs, files in os.walk(stage):
            for name in files:
                path = Path(base) / name
                rel = path.relative_to(stage).as_posix()
                if rel.casefold() not in used and path not in {marker, state_path}:
                    path.unlink()
        atomic_json(state_path, state)
        sync_build_timestamps(stage)
        manifest = {'schema': 1, 'version': options.version, 'created_utc': datetime.now(timezone.utc).isoformat(),
                    'source_commit': plan.commit, 'source_had_local_edits': plan.dirty,
                    'features': {'toolchain': options.toolchain, 'privacy_clean': True,
                                 'fonts': plan.fonts_mode or 'unknown',
                                 'shader_cache': options.shader_cache, 'python': True, 'webview2': True},
                    'romfs': plan.references, 'files': sorted(records, key=lambda e: e['path'].casefold())}
        atomic_json(stage / 'portable-manifest.json', manifest)
        log('Verifying every copied file (SHA-256), including generated metadata...')
        result = verify(stage, strict=True, log=log)
        if not result['ok']:
            raise PackError('Package integrity check failed: ' + json.dumps(result))
        atomic_json(stage / 'portable/build-verification.json', result)
        audit = privacy_check(stage)
        if not audit['ok']:
            raise PackError(str(audit))
        state_path.unlink(missing_ok=True)
        marker.unlink()
        stage.rename(output)
        log('Package ready: ' + str(output))
        if options.archive:
            archive_package(output, log)
        if progress:
            progress(plan.size, plan.size, 'Done')
        return output
    except BaseException:
        if 'state_path' in locals() and 'state' in locals() and stage.exists():
            atomic_json(state_path, state)
        raise
    finally:
        lock.close()
        lock_path.unlink(missing_ok=True)
