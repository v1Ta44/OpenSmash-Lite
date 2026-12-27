#!/usr/bin/env python3
"""Compile the game's shaders ahead of time, into the renderer's disk cache.

Usage:
  shader_aot.py [--jobs N] [--dry] [--parts] [--no-warm] [--rewarm]
  shader_aot.py --files <file or folder>... [--tree <dir>] [--warm] [--jobs N]

--files takes the programs of loose files instead of data.arc's: .eff, .nushdb and .arc files, or
folders searched for them (a new fighter's folder, a mod's). Their keys not in the cache yet are
compiled, and with --warm every one of their cache files is dated now, so the start's prewarm makes
them: the fighter's effects are ready before its first match instead of compiling while the match
loads (tools/fighter_mod.py --shaders runs this for a fighter folder). The cache is <tree>/dump/shadercache
(default: this checkout's); the "every shader compiled" marker is left as it is.

The game's GPU programs are stored in data.arc as they are uploaded: in the effect files
(.eff), the shader databases (.nushdb) and nested archives (.arc); a few more are built into the
game's main executable (dump/modules/main.reloc.bin). This finds every program there (by its
header word: 256-byte boundaries + 0x30 in effects and archives, 8-byte ones in databases - half
of a database's programs start 8 bytes past a 16-byte one - and 16-byte ones in the executables),
keeps one copy of each, pairs each pixel program with the vertex programs of its file (a vertex
program's outputs are its pixel program's inputs), and has tools/shaderaot.c translate and
compile them all into dump/shadercache, exactly as the renderer would: a program's first
use in the game then loads its cache file. On Windows --status asks the runtime which device
will draw. Prepare only that device's SPIR-V (including exact-f16 on AMD) or Direct3D 11's DXBC.

The files are dated 2001-01-01 until the game first uses them, so the start's prewarm only
makes the shaders the game has used. Programs with indirect branches are left out (their key
depends on a draw's constant buffers), as are compute programs (on their launch's size).
--dry translates without compiling and compares the keys with the cache that is there.

On Linux, after a successful compile, the cache is drawn once by the game itself
(build-linux/ssbu --warm-shaders dump/shadercache): DXVK then makes each Vulkan pipeline and the
Vulkan driver compiles its GPU code, so the first use in a game does not have to (on Windows the
game draws the cache for AMD's driver itself, when it closes: runtime/gpu_d3d11.c, "first draws").
It is skipped with --no-warm. It draws what warm.done says an earlier run has not; warm.done is
keyed by this game and the graphics driver, so a Mesa, RADV, DXVK or other driver update (which
may empty those caches) draws everything again by itself. --rewarm forces that. A warm pass that fails (no GPU, say) is reported, but does not fail the
compile: the game still works as without it.

How the work is shared out: one discovery pass (shaderaot --dry) lists every key once; the
keys not in the cache yet go into one queue, longest compile first (by the times recorded in
dump/aot/compile_times.txt on earlier runs; keys never timed go first of all, vertex
programs before pixel programs, larger first), and N worker processes (shaderaot --serve) each
pull the next key from it until it is empty, so no worker sits idle while another finishes a
long one. --parts runs the older way instead: the keys split between N processes by hash.
Measured on a 16-thread Linux desktop, 14 processes, a cold cache: 46 min split by hash (the
last 2 % took 16 min, on two processes), 34 min queued on a first run, 33 min with the times
of an earlier run, which is the floor: 450 CPU-minutes over 14, with the two longest compiles,
29 and 20 min each, started first.
"""
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import queue
import subprocess
import sys
import threading
import time
try:
    from compression.zstd import decompress as zstd_decompress   # Python 3.14
except ImportError:                                               # 3.10 to 3.13: the zstandard package
    import zstandard

    def zstd_decompress(data):
        decoder = zstandard.ZstdDecompressor().decompressobj()
        result = decoder.decompress(data)
        # The package accepts partial frames; a truncated game file must count as unreadable.
        if not decoder.eof:
            raise zstandard.ZstdError("incomplete zstd frame")
        return result

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arc as A    # noqa: E402
from progress import bar, time_left   # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LINUX = sys.platform.startswith("linux")   # (compiled with vkd3d-shader there, with fxc on Windows)
LOW40 = (1 << 40) - 1
MAX_PROGRAM = 0x40000   # as the renderer reads


def is_header(w):
    """A vertex (type 1, shader type 1) or pixel (type 2, shader type 5) program's first word:
    header version 3, SASS version 3."""
    t, v, st, sass = w & 0x1F, (w >> 5) & 0x1F, (w >> 10) & 0xF, (w >> 17) & 0xF
    return v == 3 and sass == 3 and ((t == 1 and st == 1) or (t == 2 and st == 5))


def containers(arc):
    """(extension, (offset, stored size, size, flags)) of every distinct .eff/.nushdb/.arc."""
    want = {A.hash40(e): e for e in ("eff", "nushdb", "arc")}
    seen, out = set(), []
    off, size, count = arc.tab["paths"]
    progress = getattr(containers, "_progress", None)
    last_pct = -1
    for i in range(count):
        if progress and count:
            pct = int(100 * (i + 1) / count)
            if pct != last_pct:
                last_pct = pct
                progress(i + 1, count)
        full, ext = struct.unpack_from("<QQ", arc.t, off + i * size)
        e = want.get(ext & LOW40)
        if not e:
            continue
        try:
            info = arc._entry("info_indices", full >> 40, "<2I")[1]
            where = arc._data(arc._entry("infos", info, "<4I")[2])
        except struct.error:
            continue
        if where and where[0] not in seen:
            seen.add(where[0])
            out.append((e, where))
    return out


READ_TRIES = 3          # a read the disk fails is tried this many times (a flaky SD card can manage the next)
READ_GIVE_UP = 10       # this many files running that the disk can't read: it has stopped answering


class DiskGone(Exception):
    """The disk fails every read (taken out, unmounted, failing): no point going on."""


def read_retried(arc, off, size, pause=0.5):
    """arc.read, tried again after a disk's read error; the error once every try failed."""
    for attempt in range(READ_TRIES):
        try:
            return arc.read(off, size)
        except OSError:
            if attempt == READ_TRIES - 1:
                raise
            time.sleep(pause)


# the first two bytes of every word is_header takes (the second's top bits are flags: MRT, kills pixels)
HEADER_START = re.compile(rb"\x61[\x04\x44\x84\xc4]|\x62[\x14\x54\x94\xd4]")


def add_file(programs, ids, data, step, start):
    """The programs in one file's bytes (at start + a multiple of step) into programs/ids, each
    pixel program paired with every vertex program of the file: the one before it is right for
    only about 60 % of the cache's pairs, the file's for about 95 % (the game has only a few dozen
    distinct vertex output masks, so this stays small)."""
    mv = memoryview(data)
    at = [k for k in (m.start() for m in HEADER_START.finditer(data))
          if k >= start and (k - start) % step == 0 and k < len(data) - 0x60 and is_header(int.from_bytes(mv[k:k + 4], "little"))]
    here = ([], [])
    for j, k in enumerate(at):
        end = min(len(data), k + MAX_PROGRAM, at[j + 1] if j + 1 < len(at) else len(data))
        blob = bytes(mv[k:end])
        stage = 0 if blob[0] & 0x1F == 1 else 1
        key = hashlib.blake2b(blob, digest_size=16).digest()
        pid = ids.get(key)
        if pid is None:
            pid = ids[key] = len(programs)
            programs.append([stage, blob, set()])
        here[stage].append(pid)
    for pid in here[1]:
        programs[pid][2].update(here[0])


MODULES = ("main", "sdk", "subsdk0")


def module_images(tree):
    """The game's executables as loaded (<tree>/dump/modules/<name>.reloc.bin) that are there: some
    programs are built into main (the menus', the title's, the screen's own passes)."""
    paths = [os.path.join(tree, "dump", "modules", name + ".reloc.bin") for name in MODULES]
    return [p for p in paths if os.path.isfile(p)]


def find_programs(arc, read_errors=None, pause=0.5, modules=(), progress=None):
    """Distinct programs: list of [stage, bytes, set of paired vertex program ids], and how many
    files could not be read. A file the disk can't read is left out (its shaders compile when the
    game first uses them, as without this tool); read_errors, a list, gets each such error.
    modules: executables' images, scanned too (their programs on 16-byte boundaries; one that
    isn't one - no end within MAX_PROGRAM - shaderaot leaves out)."""
    programs, ids = [], {}
    unread, failing, seen = 0, 0, 0
    mods = list(modules)
    containers._progress = (lambda done, total: progress("listing", done, total)) if progress else None
    try:
        found = list(containers(arc))
    finally:
        containers._progress = None
    boxes = [item for item in found if item[1][1] and item[1][2]]
    total = len(mods) + len(boxes)
    last_pct = -1

    def tick():
        nonlocal seen, last_pct
        seen += 1
        if not progress or total <= 0:
            return
        pct = int(100 * seen / total)
        if seen == 1 or seen == total or pct != last_pct:
            last_pct = pct
            progress("reading", seen, total)

    if progress:
        progress("reading", 0, total)
    for path in mods:
        with open(path, "rb") as f:
            add_file(programs, ids, f.read(), 16, 0)
        tick()
    for ext, (off, stored, size, flags) in boxes:
        try:
            data = read_retried(arc, off, stored, pause)
            failing = 0
        except OSError as e:
            unread += 1
            failing += 1
            if read_errors is not None:
                read_errors.append(e)
            tick()
            if failing >= READ_GIVE_UP:
                raise DiskGone(e) from e
            continue
        if flags & 3:
            try:
                data = zstd_decompress(data)
            except Exception:
                unread += 1
                tick()
                continue
        step, start = (8, 0) if ext == "nushdb" else (256, 0x30)
        add_file(programs, ids, data, step, start)
        tick()
    return programs, unread


LOOSE_EXT = {".eff": (256, 0x30), ".arc": (256, 0x30), ".nushdb": (8, 0)}


def loose_files(paths):
    """The .eff / .arc / .nushdb files among paths (folders searched), sorted."""
    out = []
    for p in paths:
        if os.path.isdir(p):
            for d, _dirs, names in os.walk(p):
                out += [os.path.join(d, n) for n in names if os.path.splitext(n)[1].lower() in LOOSE_EXT]
        elif os.path.splitext(p)[1].lower() in LOOSE_EXT:
            out.append(p)
    return sorted(set(out))


def find_loose_programs(files):
    """Distinct programs of loose files, as find_programs makes them from data.arc."""
    programs, ids = [], {}
    for path in files:
        with open(path, "rb") as f:
            data = f.read()
        step, start = LOOSE_EXT[os.path.splitext(path)[1].lower()]
        add_file(programs, ids, data, step, start)
    return programs


def warm(exe, pack, cache):
    """Every key of the pack whose file is in the cache dated now (the runtime's prewarm makes the files
    the game has used, newest first: gpu_d3d11.c prewarm_main). -> (dated, keys)."""
    keys, _untranslated = discover(exe, pack, cache)
    version, now, dated = dxbc_version(), time.time(), 0
    for k in keys:
        path = os.path.join(cache, cache_file_name(k, version))
        if os.path.exists(path):
            os.utime(path, (now, now))
            dated += 1
    return dated, len(keys)


def read_error_text(errors, tree=None):
    """What to say about the files the disk could not read."""
    files = list(dict.fromkeys(e.filename for e in errors if getattr(e, "filename", None)))
    why = errors[0].strerror or str(errors[0])
    lines = [f"The disk could not read {len(errors)} of the game's files ({why}"
             + (f", in {', '.join(files)}" if files else "") + "). Their shaders are left out: they compile when the game "
             "first uses them, as they would without this. The rest go ahead.",
             "A read error comes from the disk itself: most often an SD card or drive that is failing or not seated "
             "well, or a damaged copy of that file. The game can stop with the same error when it needs those files."]
    dump = os.path.join(os.path.abspath(tree or ROOT), "dump") + os.sep
    if any(os.path.abspath(f).startswith(dump) for f in files):
        lines.append("That file is a copy OpenSmash made: delete it and run the installer again to make it afresh.")
    if LINUX:
        lines.append("The system's own record of the error: sudo dmesg | grep -i error")
    return "\n".join(lines)


def write_pack(programs, path):
    with open(path, "wb") as f:
        f.write(b"SAOT" + struct.pack("<I", len(programs)))
        for stage, blob, pairs in programs:
            pairs = sorted(pairs)
            f.write(struct.pack(f"<3I{len(pairs)}I", stage, len(blob), len(pairs), *pairs))
            f.write(blob)


def check_portable_tool(exe, root=ROOT):
    """Packaged tools are matched by cache ABI, never by archive timestamps."""
    with open(os.path.join(root, "runtime", "gpu_shader_cache.h"), encoding="utf-8") as f:
        text = f.read()
    spv = int(re.search(r"#define SHADER_CACHE_VERSION (\d+)", text).group(1)) * 100 + int(SPV_VERSION.search(text).group(1))
    expected = f"v{dxbc_version(root)} g{spv}"
    try:
        result = subprocess.run([exe, "--cache-versions"], capture_output=True, text=True, timeout=15)
        if result.returncode == 0 and result.stdout.strip() == expected:
            return
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"Cannot start packaged shaderaot.exe ({error}). Repair the Lite installation.") from error
    raise SystemExit(f"Expected shaderaot.exe for {expected}. Repair the Lite installation.")


def build_tool(exe, *, packaging=False):
    if not packaging and not LINUX and os.path.isfile(os.path.join(ROOT, "portable-manifest.json")):
        check_portable_tool(exe, ROOT)
        return
    sources = [os.path.join(ROOT, "tools", "shaderaot.c"), os.path.join(ROOT, "runtime", "gpu_shader.c")]
    headers = [os.path.join(ROOT, "runtime", n) for n in ("host.h", "gpu_shader.h", "gpu_shader_cache.h")]
    if LINUX:
        sources.append(os.path.join(ROOT, "runtime", "linux", "d3dcompile_vkd3d.c"))
    else:   # (--spirv: the Vulkan back end's translator, through ssbu_glslang.dll beside the tool)
        sources.append(os.path.join(ROOT, "runtime", "gpu_spirv.c"))
        headers.append(os.path.join(ROOT, "runtime", "gpu_spirv.h"))
    if os.path.exists(exe) and os.path.getmtime(exe) > max(os.path.getmtime(p) for p in sources + headers):
        return
    os.makedirs(os.path.dirname(exe), exist_ok=True)
    if LINUX:
        build_tool_linux(exe, sources)
        return
    import cc
    # (/U: gpu_spirv.c without its vkd3d-shader half, whose library a build that has it would need linked here)
    r = subprocess.run([cc.CLANG, "/nologo", "/O2", *cc.LINK_FLAGS, *cc.CFLAGS, "/USSBU_HAVE_VKD3D", *sources, "/Fe" + exe, "/link", *cc.LINK_OPTIONS,
                        "d3dcompiler.lib"],
                       capture_output=True, text=True, cwd=os.path.dirname(exe))
    if r.returncode:
        raise SystemExit("cannot build shaderaot:\n" + (r.stdout + r.stderr)[-3000:])


SPIRV = None   # (main: the start of the SPIR-V files' names, "g<version>.<library>", when they are made too)


def spirv_names(exe, log=print):
    """Whether the tool can make the Vulkan back end's SPIR-V too (Windows: ssbu_glslang.dll beside it, which
    the game's build puts in build\\ and tools/glslang_lib.py makes when deps/glslang is there): the start of
    its files' names (shaderaot --spirv-version, "g<version>.<library>"), else None."""
    if LINUX or os.environ.get("SSBU_AOT_SPIRV") == "0":
        return None
    try:
        import glslang_lib
        if glslang_lib.have():
            glslang_lib.build(os.path.join(os.path.dirname(exe), glslang_lib.DLL_NAME), log=lambda *_: None)
        r = subprocess.run([exe, "--spirv-version"], capture_output=True, text=True, timeout=60)
    except (OSError, SystemExit, subprocess.SubprocessError, ImportError):
        return None
    m = re.fullmatch(r"g\d+\.[0-9a-f]{8}", r.stdout.strip())
    if r.returncode or not m:
        return None
    log("Vulkan only: SPIR-V and driver pipelines, no Direct3D 11 compilation")
    return m.group(0)


def tool_command(exe, pack, cache, *more):
    """shaderaot's command line, with --spirv when the SPIR-V is made too."""
    return [exe, pack, cache, *more, *(["--spirv"] if SPIRV else [])]


def build_tool_linux(exe, sources):
    """On Linux the renderer's D3DCompile is vkd3d-shader (runtime/linux/d3dcompile_vkd3d.c): the tool
    is linked with it, so that it makes the same DXBC the game would."""
    sys.path.insert(0, os.path.join(ROOT, "tools", "linux"))
    import toolchain as T
    vkd3d = os.path.join(T.VKD3D_BUILD, "linux", "libvkd3d-shader.a")
    if not os.path.isfile(vkd3d):
        print("the shader compiler (vkd3d-shader), once:", flush=True)
        if subprocess.run([sys.executable, os.path.join(ROOT, "tools", "linux", "build_vkd3d.py"), "linux"]).returncode:
            raise SystemExit("vkd3d-shader could not be built (see above)")
    includes = ["-I", os.path.join(ROOT, "runtime", "linux", "include"), "-I", os.path.join(T.DXVK_INCLUDE, "windows"),
                "-I", os.path.join(T.DXVK_INCLUDE, "directx"), "-I", os.path.join(T.SYSROOT, "usr", "include", "SDL2"),
                "-I", os.path.join(T.VKD3D_SRC, "include")]
    r = subprocess.run([T.CLANG, "-O2", *T.CFLAGS, "-D_GNU_SOURCE", "-D_REENTRANT", *includes, *sources, vkd3d, "-fuse-ld=lld",
                        "-no-pie", "-lm", "-lpthread", "-ldl", "-o", exe], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("cannot build shaderaot:\n" + (r.stdout + r.stderr)[-3000:])


def default_jobs():
    """One process per core but two (the PC stays usable), and as many as the RAM holds: each
    reads the whole pack of programs (about 0.4 GB) and translates them."""
    jobs = max(1, (os.cpu_count() or 2) - 2)
    if LINUX:
        try:
            gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1 << 30)
            jobs = min(jobs, max(1, int(gb // 2)))
        except (ValueError, OSError):
            pass
    return jobs


# (Windows priority class, Linux nice). Never above normal: high was Windows' high class on every core, which left
# nothing to the launcher's window (its bar stayed at 0 while the shaders compiled) or to a game started meanwhile
# (it stopped as Direct3D started, on a 4-core laptop). High is every core at normal priority instead.
_PRIORITY = {
    "low": (0x00004000, 10),
    "medium": (0x00000020, 0),
    "high": (0x00000020, 0),
}


def apply_priority(name):
    """This process, and Popen arguments so the compile workers match. Unknown names are low."""
    cls, nice = _PRIORITY.get(name, _PRIORITY["low"])
    if os.name != "nt":   # (Linux, and macOS where ctypes has no windll: #542)
        try:
            os.nice(nice)
        except OSError:
            pass
        return {"preexec_fn": (lambda n: (lambda: os.nice(n)))(nice)}
    import ctypes
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), cls)
    return {"creationflags": cls}


_POPEN_PRIORITY = None    # (main: apply_priority's Popen arguments, for every worker)
PRIORITY_SAID = "low"


def low_priority():
    """Popen's arguments for the compile workers: the --priority main applied, else below normal."""
    if _POPEN_PRIORITY is not None:
        return dict(_POPEN_PRIORITY)
    if LINUX:
        return {"preexec_fn": lambda: os.nice(10)}
    return {"creationflags": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)}


def jobs_for(priority, jobs):
    """How many compile processes. An explicit --jobs wins; otherwise high uses every core."""
    if jobs:
        return jobs
    cpus = os.cpu_count() or 2
    if priority == "high":
        return max(1, cpus)
    if priority == "medium":
        return max(1, cpus - 1)
    return default_jobs()


WARM_GAME_STARTED = 3   # (ssbu --warm-shaders' exit code when a game started: runtime/gpu_d3d11.c WARM_GAME_LOCK)


def warm_shaders(cache, rewarm):
    """Linux: draw every shader of the cache once through DXVK (ssbu --warm-shaders). DXVK and the
    Vulkan driver then have each program's pipeline and GPU code before the game first uses it.
    Its lines ([warm] ...) go to this console as they come; True when it warmed. While a game runs
    (game_running) the pass waits, and a game that starts stops it (exit code WARM_GAME_STARTED):
    once the game has closed it carries on from what warm.done says was drawn."""
    exe = os.path.join(ROOT, "build-linux", "ssbu")
    what = "DXVK/Vulkan"
    if not os.path.isfile(exe):
        print(f"warm: skipped: {os.path.relpath(exe, ROOT)} is not there (build the game first); the cache is compiled, "
              "and the game will make the driver's code as it first uses each shader", flush=True)
        return False
    while True:
        if game_running(cache):
            print("warm: paused: the game is running; the warm pass goes on when it closes", flush=True)
            while game_running(cache):
                time.sleep(PAUSE_POLL * 2)
            print("warm: the game has closed: the warm pass goes on", flush=True)
        cmd = [exe, "--warm-shaders", cache] + (["rewarm"] if rewarm else [])
        print(f"warm: drawing the cache once through {what} so the first use does not compile it"
              + (" (rewarm: every shader again)" if rewarm else ""), flush=True)
        try:
            proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, bufsize=1, **low_priority())
        except OSError as e:
            print(f"warm: not warmed: cannot start {os.path.relpath(exe, ROOT)}: {e}", flush=True)
            return False
        tail = []
        try:
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    tail.append(line)
                    if len(tail) > 20:
                        tail.pop(0)
                # (DXVK's device setup logs at info level: keep the console to the warm progress,
                # its warnings and errors, not a page for each of its threads' devices)
                if line.startswith(("[warm]", "warm:", "[gfx]", "warn:", "err:")):
                    print(line, flush=True)
            code = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
            print("warm: stopped; the compiled shaders are kept", flush=True)
            return False
        if code == WARM_GAME_STARTED:
            rewarm = False   # (what it drew is in warm.done: the next pass carries on from there)
            continue
        break
    if code:
        if tail:
            print("warm: last output before failure:", flush=True)
            for l in tail[-10:]:
                print("  " + l, flush=True)
        print(f"warm: not warmed (the warm pass stopped with code {code}); the compiled shaders are kept, "
              "and the game will make the driver's code as it first uses each shader", flush=True)
        return False
    print(f"warm: warmed: {what}'s pipelines and the driver's GPU code are in their caches", flush=True)
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--status", action="store_true", help="report the selected backend and cache readiness as JSON")
    ap.add_argument("--if-needed", action="store_true", help="resume only the missing work for the launcher")
    ap.add_argument("--jobs", type=int, default=0)
    ap.add_argument("--priority", choices=("low", "medium", "high"), default="low")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--parts", action="store_true", help="split the keys between the processes by hash (the older way)")
    warm_args = ap.add_mutually_exclusive_group()
    warm_args.add_argument("--no-warm", action="store_true",
                           help="do not draw the cache through the graphics driver after compiling")
    warm_args.add_argument("--rewarm", action="store_true",
                           help="draw every shader through the driver again, even ones warm.done has "
                                "(a driver update does this by itself)")
    ap.add_argument("--files", nargs="+", help="loose .eff/.nushdb/.arc files or folders instead of data.arc")
    ap.add_argument("--tree", default=ROOT, help="with --files: the tree whose dump/shadercache gets the files")
    ap.add_argument("--warm", action="store_true", help="with --files: date their cache files now (the start's prewarm makes them)")
    ap.add_argument("--no-spirv", action="store_true", help="leave out the Vulkan renderer's SPIR-V files (Windows makes them "
                    "when ssbu_glslang.dll is there; SSBU_AOT_SPIRV=0 does the same)")
    ap.add_argument("--forget-stale", action="store_true", help="only remove complete.txt when its SPIR-V names are not "
                    "the ones the built game reads, so that the launcher asks for Prepare Shaders again")
    ap.add_argument("--by-game", action="store_true", help="run by the game itself at its start (runtime/gpu_vk.c), which "
                    "waits for this and needs the processors: the pause while a game runs is left out")
    a = ap.parse_args()
    if a.by_game:
        os.environ["SSBU_AOT_BY_GAME"] = "1"
    if a.forget_stale:
        forget_stale_marker()
        return 0
    if a.no_spirv:
        os.environ["SSBU_AOT_SPIRV"] = "0"
    if a.status:
        print(json.dumps(shader_status(ROOT)))
        return 0
    if a.no_warm:
        os.environ["SSBU_SHADER_WARM"] = "0"
    if a.files:
        return main_files(a)
    tree = ROOT
    global _POPEN_PRIORITY, PRIORITY_SAID, PREP
    _POPEN_PRIORITY, PRIORITY_SAID = apply_priority(a.priority), a.priority
    t0 = time.time()
    cache = os.path.join(tree, "dump", "shadercache")
    if share_on() and not a.dry:   # (one preparation at a time: the launcher's background one, or a game's own)
        os.makedirs(cache, exist_ok=True)
        PREP = PrepareLock(cache)
        if not PREP.wait():
            PREP = None
            return 1
        if a.by_game and vulkan_ready(cache, spirv_expected(tree)):
            print("the Vulkan renderer's shaders were prepared meanwhile by the other preparation: nothing to do", flush=True)
            PREP.release()
            PREP = None
            return 0
    try:
        return prepare(a, tree, cache, t0)
    finally:
        if PREP:
            PREP.release()
            PREP = None


def select_shaders(tree, choice=None):
    # The game has already created its Vulkan device and supplied the exact-f16 override.
    if LINUX:
        return False
    if os.environ.get("SSBU_AOT_BY_GAME"):
        return True
    choice = choice or shader_backend(tree)
    print(f"Renderer: {choice['backend']} ({choice['reason']})", flush=True)
    if choice["backend"] != "vulkan":
        if os.environ.get("SSBU_SHADER_VULKAN_ONLY") == "1":
            raise SystemExit("Vulkan-only preparation requested but the game selected Direct3D 11.")
        return False
    if choice["exact"]:
        os.environ["SSBU_EXACT_F16"] = "1"
        print("Vulkan exact-f16: precise half conversion prevents black stages on AMD GPUs.", flush=True)
    return True


def prepare(a, tree, cache, t0):
    """main()'s whole-game preparation, with the lock held (PrepareLock) when the preparations are shared."""
    exe = os.path.join(ROOT, "build-linux", "shaderaot") if LINUX else os.path.join(ROOT, "build", "shaderaot.exe")
    global SPIRV
    status = None
    if a.if_needed and not a.dry and not a.by_game:
        status = shader_status(tree)
        if status["ready"]:
            SPIRV = status["tag"]
            if status["warm"]:
                if status["exact"]:
                    os.environ["SSBU_EXACT_F16"] = "1"
                pipeline_warm(cache)
            return 0
    vulkan = select_shaders(tree, status)
    build_tool(exe)  # Fail before scanning the game if the tool is missing or incompatible.
    SPIRV = spirv_names(exe) if vulkan else None
    if vulkan and not SPIRV:
        raise SystemExit("Cannot load the Vulkan shader compiler. Repair ssbu_glslang.dll.")
    arc = A.Arc(os.path.join(tree, "dump", "modules", "romfs.cfg"))
    read_errors = []

    def report(kind, done, total):
        print(f"{kind} shader files: {done:,} of {total:,}", flush=True)
        if PREP and total:
            PREP.say("list", done * 100 // total)

    try:
        programs, unread = find_programs(
            arc, read_errors, modules=module_images(tree), progress=report)
    except DiskGone as e:
        raise SystemExit(f"\nThe disk stopped answering: {READ_GIVE_UP} of the game's files running could not be read "
                         f"({e}). Check that it is still there (an SD card that came loose, a drive that went to sleep), "
                         "then run this again: what is done stays done.")
    nvs = sum(1 for p in programs if p[0] == 0)
    print(f"{len(programs)} distinct programs ({nvs} vertex, {len(programs) - nvs} pixel) in {time.time() - t0:.0f} s"
          + (f"; {unread} files could not be read" if unread else ""), flush=True)
    if read_errors:
        print(read_error_text(read_errors, tree), flush=True)
    work = os.path.join(tree, "dump", "aot")
    os.makedirs(work, exist_ok=True)
    pack = os.path.join(work, "programs.pack")
    write_pack(programs, pack)
    os.makedirs(cache, exist_ok=True)
    marker = Path(cache) / "complete.txt"
    if not a.dry and (unread or not programs):
        print("Incomplete shader scan. No readiness marker written.", flush=True)
        return 1
    if not a.dry:
        if not vulkan_part_only():
            update_completion(marker, SPIRV, False)
        if SPIRV:
            forget_vulkan_ready(cache, SPIRV)
    if PREP and not SPIRV:
        PREP.say("rest")   # (no Vulkan shaders are made by this run: a game that starts does not wait for it)
    jobs = jobs_for(a.priority, a.jobs)
    try:
        if a.parts and not SPIRV and not a.dry:   # --spirv-only requires serve mode
            ok = run_parts(exe, pack, cache, jobs)
        else:
            ok = run_queue(exe, pack, cache, jobs, a.dry)
    except KeyboardInterrupt:   # (said by run_parts or run_queue, under the bar)
        return 1
    if ok is None:
        if not share_on():
            update_completion(marker, SPIRV, True)
        print("Vulkan shaders ready. The game handles its own pipelines.", flush=True)
        return 0
    if not a.dry and ok:
        update_completion(marker, SPIRV, True)
    state = "skipped"
    if a.dry:
        print("warm: skipped (--dry)", flush=True)
    elif not ok:
        print("warm: skipped: the compile did not finish", flush=True)
    elif SPIRV:
        state = "Vulkan only (no DXBC)"
    elif not LINUX:
        why = d3d11_first_warm(tree)
        if not why and os.environ.get("SSBU_D3D11_FIRST_WARM", "").strip() != "0":
            why = "Direct3D 11 selected for this GPU"
        if why and start_driver_warm(cache):
            state = "being filled in the background"
            print(f"warm: {why}: the cache is drawn for AMD's driver now, before the first game (SSBU_D3D11_FIRST_WARM=0: "
                  "only when a game closes)", flush=True)
        else:
            print("warm: on Windows the game draws the cache for AMD's driver when it closes", flush=True)
    elif a.no_warm:
        print("warm: skipped (--no-warm): the game makes the driver's pipeline and GPU code at first use", flush=True)
    else:
        state = "warmed" if warm_shaders(cache, a.rewarm) else "not warmed"
    print(f"done in {time.time() - t0:.0f} s; driver cache {state}")
    return 0 if ok or a.dry else 1


def main_files(a):
    global _POPEN_PRIORITY, PRIORITY_SAID
    _POPEN_PRIORITY, PRIORITY_SAID = apply_priority(a.priority), a.priority
    t0 = time.time()
    files = loose_files(a.files)
    if not files:
        print("no .eff / .nushdb / .arc file in " + ", ".join(a.files))
        return 0
    programs = find_loose_programs(files)
    nvs = sum(1 for p in programs if p[0] == 0)
    print(f"{len(programs)} distinct programs ({nvs} vertex, {len(programs) - nvs} pixel) in {len(files)} files", flush=True)
    if not programs:
        return 0
    work = os.path.join(a.tree, "dump", "aot")
    os.makedirs(work, exist_ok=True)
    pack = os.path.join(work, "programs_files.pack")
    write_pack(programs, pack)
    exe = os.path.join(ROOT, "build-linux", "shaderaot") if LINUX else os.path.join(ROOT, "build", "shaderaot.exe")
    build_tool(exe)
    global SPIRV
    vulkan = select_shaders(ROOT)
    SPIRV = spirv_names(exe) if vulkan else None
    if vulkan and not SPIRV:
        raise SystemExit("Cannot load the Vulkan shader compiler.")
    cache = os.path.join(a.tree, "dump", "shadercache")
    os.makedirs(cache, exist_ok=True)
    try:
        if not run_queue(exe, pack, cache, jobs_for(a.priority, a.jobs), a.dry, loose=True) and not a.dry:
            return 1
    except KeyboardInterrupt:
        return 1
    if a.warm and not a.dry and not SPIRV:
        dated, total = warm(exe, pack, cache)
        print(f"{dated} of {total} keys dated now: the next start's prewarm makes them")
    if not a.dry and not SPIRV:
        start_driver_warm(cache)
    print(f"done in {time.time() - t0:.0f} s")
    return 0


def start_driver_warm(cache, game=None):
    """AMD's Direct3D 11 driver makes a shader's GPU code at its first draw, not when it is created (runtime/gpu_d3d11.c,
    "first draws"), so a fresh cache still stutters in the first matches. The game draws the cache once for the driver's
    own cache when it closes (ssbu --warm-shaders); this starts that pass now too, in the background at idle priority, so
    the first match already finds the shaders it needs (the game's own list first). The exe decides: with no AMD card it
    exits at once. It must be the exe the game runs as (the driver's cache goes by the exe), so build\\ssbu.exe. Returns
    the process, or None."""
    if LINUX or os.environ.get("SSBU_SHADER_WARM") == "0":
        return None
    game = game or os.path.join(ROOT, "build", "ssbu.exe")
    if not os.path.exists(game):
        return None
    # (CREATE_NO_WINDOW alone: Windows ignores it next to DETACHED_PROCESS)
    flags = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = subprocess.Popen([game, "--warm-shaders", cache, "auto"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, creationflags=flags)
    except OSError:
        return None
    print("the graphics driver's own shader cache is being filled in the background (AMD cards only; it stops while the game runs)")
    return p


STOPPED = "stopped: what is done stays done; run this again to carry on"


def run_parts(exe, pack, cache, jobs):
    """The older way: N processes, each translating every vertex program and compiling the keys
    that are its by hash (shaderaot <part> <parts>)."""
    procs = [subprocess.Popen(tool_command(exe, pack, cache, str(i), str(jobs)), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              text=True, **low_priority()) for i in range(jobs)]
    print(f"compiling with {jobs} processes at {PRIORITY_SAID} priority (stop it with " + ("Ctrl+C" if LINUX else "closing this window") + ": "
          "what is done stays done)", flush=True)
    try:
        parts = follow(procs, Progress(sys.stdout))
    except KeyboardInterrupt:
        print("\n" + STOPPED)
        raise
    totals = totals_from_parts(parts)
    print(summary(totals) if totals else "\n".join(parts))
    return bool(totals) and not totals["failed"] and all(p.returncode == 0 for p in procs)


def spirv_keys(cache, spirv):
    """The keys whose SPIR-V file is in the cache folder."""
    have = set()
    for name in os.listdir(cache):
        k = parse_spirv_file_name(name, spirv)
        if k:
            have.add(k)
    return have


def run_spirv_pass(exe, pack, cache, keys, jobs):
    """The keys without a SPIR-V file yet, through the same queue and workers, each
    making only that file. Compiler errors and lost workers leave the pass incomplete."""
    have = spirv_keys(cache, SPIRV)
    todo = [k for k in keys if not cached(k, have)]
    print(f"Vulkan {SPIRV}: {len(keys) - len(todo):,} of {len(keys):,} are there, {len(todo):,} to make "
          "(no DXBC needed)", flush=True)
    if not todo:
        return True
    jobs = max(1, min(jobs, len(todo)))
    # (the order of the keys' sizes: none is timed for this pass, and glslang's time goes by the size)
    todo = sorted(todo, key=lambda k: -k.size)
    popen = lambda: subprocess.Popen(tool_command(exe, pack, cache, "--serve", "--spirv-only"), stdin=subprocess.PIPE,   # noqa: E731
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, **low_priority())
    t0 = time.time()
    totals = serve(exe, pack, cache, todo, jobs, {}, said_to_lock(Progress(sys.stdout, window=None)), popen=popen, paused=game_running)
    print(f"Vulkan {SPIRV}: {totals['compiled']:,} made in {time.time() - t0:.0f} s"
          + (f", {totals['tables']:,} jump tables left for the game" if totals["tables"] else "")
          + (f", {totals['failed']:,} glslang could not make" if totals["failed"] else ""), flush=True)
    return not (totals["died"] or totals["failed"] or totals["untranslated"])


PIPELINE_DONE = "vulkan_pipelines.done"   # (in the cache folder: the exe path whose driver cache pipeline_warm filled)


def warm_strict():
    """SSBU_WARM_STRICT (on unless 0; #665): the windowless warm start is only made for a game that may draw with Vulkan,
    and that start (runtime/gpu_backend.c, hle_pad.c) ends as soon as it draws with Direct3D 11 and opens no controller.
    0: as v0.5.4 (started whatever the renderer; with Direct3D 11 it ran on as a headless game for up to an hour and held
    a GameCube adapter, the shader bar stuck at 100%)."""
    return os.environ.get("SSBU_WARM_STRICT") != "0"


D3D11_NAMES = ("direct3d11", "direct3d", "dx11")   # (runtime/renderer.h renderer_parse: Direct3D 11 whatever the card)


def renderer_settings(root=None):
    """Renderer and GPU as runtime/gpu_display.c reads them.
    SSBU_RENDERER over config/display.ini's renderer (the port's own display.ini before config/ existed, SSBU_DISPLAY
    for a file of its own). "d3d11" is the old spelling of auto, unless renderer_menu (the settings menu's last choice)
    says otherwise. Auto, vulkan, an unknown value or no file: False (the game may draw with Vulkan)."""
    root = root or ROOT
    path = os.environ.get("SSBU_DISPLAY") or os.path.join(root, "config", "display.ini")
    if not os.environ.get("SSBU_DISPLAY") and not os.path.exists(path):
        path = os.path.join(root, "display.ini")
    values = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.split(";", 1)[0].split("#", 1)[0]
                if "=" in line:
                    key, value = line.split("=", 1)
                    values[key.strip().lower()] = value.strip().lower()
    except OSError:
        pass
    renderer = values.get("renderer", "")
    if renderer == "d3d11" and values.get("renderer_menu"):
        renderer = values["renderer_menu"]
    renderer = os.environ.get("SSBU_RENDERER", "").strip().lower() or renderer
    gpu = os.environ.get("SSBU_GPU", "").strip().lower() or values.get("gpu") or "auto"
    return ("direct3d11" if renderer in D3D11_NAMES else "vulkan" if renderer in ("vk", "vulkan") else "auto"), gpu


def renderer_is_d3d11(root=None):
    return not LINUX and renderer_settings(root)[0] == "direct3d11"


PLAY_LOG_HEAD = 256 * 1024   # (the game's start, where it says which renderer draws: runtime/gpu_renderer.c, gpu_d3d11.c)


def display_drivers():
    """Active display adapters, without starting Vulkan or WMI. VIDEO can have many heads per card."""
    if os.name != "nt":
        return {}
    import winreg
    cards = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\VIDEO") as video:
            for i in range(winreg.QueryInfoKey(video)[1]):
                name, path, _ = winreg.EnumValue(video, i)
                if not name.startswith(r"\Device\Video") or not isinstance(path, str):
                    continue
                key = path.lower().removeprefix("\\registry\\machine\\")
                if key.endswith("\\0000"):
                    try:
                        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as adapter:
                            cards[key] = [winreg.QueryValueEx(adapter, n)[0] for n in
                                          ("DriverDesc", "MatchingDeviceId", "DriverVersion")]
                    except OSError:
                        cards[key] = []
    except OSError:
        return {}
    return cards


def stamp(path):
    try:
        st = path.stat()
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


def _runtime_mtime_ns(root):
    loader = os.environ.get("SSBU_VULKAN_LOADER") or "vulkan-1.dll"
    stamps = (stamp(root / "build/ssbu.exe"), stamp(root / "build/ssbu_glslang.dll"), stamp(root / "build" / loader))
    return max((s[1] for s in stamps if s), default=0)


def backend_inputs(root, renderer, gpu):
    cache = root / "dump/shadercache"
    loader = os.environ.get("SSBU_VULKAN_LOADER") or "vulkan-1.dll"
    system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
    files = [root / "build/ssbu.exe", root / "build/ssbu_glslang.dll", system / loader, root / "build" / loader]
    drivers = display_drivers()
    if renderer == "auto":
        # No wildcard enumeration of a 65k-file directory on a portable disk.
        files.append(cache / "vulkan_auto_trial.txt")
        for card in drivers.values():
            pci = re.search(r"ven_([0-9a-f]{4})&dev_([0-9a-f]{4})", card[1].lower()) if card else None
            if pci:
                files.append(cache / f"vulkan_{pci[1]}_{pci[2]}.lost")
    return dict(renderer=renderer, gpu=gpu, drivers=drivers,
                files={str(p): stamp(p) for p in files}, overrides={k: os.environ.get(k) for k in
                ("SSBU_EXACT_F16", "SSBU_VK_AUTO_VENDOR", "SSBU_VK_SPIRV", "VK_DRIVER_FILES", "VK_ICD_FILENAMES")})


def parse_backend(log, requested):
    choice = re.search(r"\[gfx\] shader-backend requested=(\w+) selected=(vulkan|direct3d11) reason=([^\r\n]*)", log)
    if not choice or choice[1] != requested:
        return None
    device = re.search(r"Vulkan device vendor=(\w+) device=(\w+) driver=(\d+) name=([^\r\n]*)", log)
    exact = re.search(r"Vulkan exact-f16=([01])", log)
    if choice[2] == "vulkan" and not (device and exact):
        return None
    return dict(backend=choice[2], reason=choice[3], exact=bool(choice[2] == "vulkan" and exact and exact[1] == "1"),
                device=dict(zip(("vendor", "device", "driver", "name"), device.groups())) if device else {})


def probe_backend(root, renderer):
    game = root / "build/ssbu.exe"
    # Older builds interpret unknown options as a modules folder. Never launch one as a probe.
    import mmap
    with game.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as image:
        if image.find(b"--shader-backend\0") < 0:
            raise SystemExit("Update the runtime to check Vulkan support (--shader-backend).")
    run = subprocess.run([game, "--shader-backend"], cwd=root, capture_output=True, timeout=20,
                         text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    result = parse_backend(run.stderr, renderer)
    if run.returncode or not result:
        # A driver crashing after DXGI selection is a failed probe. A broken runtime isn't evidence for fxc.
        if run.returncode and "[gfx] graphics cards:" in run.stderr:
            return dict(backend="direct3d11", exact=False, device={}, reason=f"Vulkan probe crashed ({run.returncode})")
        raise SystemExit(f"Cannot determine the renderer (probe exit {run.returncode}). Check the runtime installation.")
    return result


def runtime_choice(root, requested):
    """Only a confirmed fallback counts. A plain D3D11 ready line can be an earlier explicit choice."""
    min_mtime = _runtime_mtime_ns(root)
    for name in ("play.log", "play.prev.log"):
        path = root / "build" / name
        log_stamp = stamp(path)
        if not log_stamp or log_stamp[1] < min_mtime:
            continue
        try:
            with path.open("rb") as f:
                log = f.read(PLAY_LOG_HEAD).decode("utf-8", errors="replace")
        except OSError:
            continue
        if not log:
            continue
        result = parse_backend(log, requested)
        if not result and re.search(r"\[gfx\] renderer = " + requested + r": .*Direct3D 11 draws", log):
            result = dict(backend="direct3d11", exact=False, device={}, reason="last game fell back to Direct3D 11")
        return log_stamp, result
    return None, None


def atomic_text(path, text):
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def shader_backend(root):
    root = Path(root)
    renderer, gpu = renderer_settings(root)
    if os.environ.get("SSBU_AOT_SPIRV") == "0":
        return dict(backend="direct3d11", exact=False, reason="SPIR-V disabled for preparation")
    if LINUX or renderer == "direct3d11" or (renderer == "auto" and gpu == "warp"):
        return dict(backend="direct3d11", exact=False, reason="gpu = warp" if gpu == "warp" else "Direct3D 11 selected")
    path = root / "dump/shadercache/shader_backend.json"
    inputs = backend_inputs(root, renderer, gpu)
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            saved = {}
    except (ValueError, OSError):
        saved = {}
    min_mtime = _runtime_mtime_ns(root)
    saved_log = saved.get("log")
    stale_saved_fallback = (
        isinstance(saved_log, list) and len(saved_log) == 2
        and isinstance(saved_log[1], int) and saved_log[1] < min_mtime
        and isinstance(saved.get("result"), dict)
        and saved["result"].get("backend") == "direct3d11"
    )
    same = saved.get("inputs") == inputs and any(inputs["drivers"].values()) and not stale_saved_fallback
    log, observed = runtime_choice(root, renderer)
    result = saved.get("result") if same else None
    if not (isinstance(result, dict) and result.get("backend") in ("direct3d11", "vulkan")
            and isinstance(result.get("exact"), bool) and isinstance(result.get("reason"), str)):
        result = probe_backend(root, renderer)
    # Never carry a previous PC's fallback across a driver, GPU or settings change.
    if observed and log != saved.get("log") and (same or (not saved and observed["backend"] == "direct3d11")):
        result = observed
    record = dict(inputs=inputs, log=log, result=result)
    if saved != record:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_text(path, json.dumps(record, indent=2))
    return result


def shader_status(root):
    choice = shader_backend(root)
    cache = Path(root) / "dump/shadercache"
    vk = choice["backend"] == "vulkan"
    tag = spirv_expected(root, exact=choice["exact"]) if vk else None
    try:
        lines = (cache / "complete.txt").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        lines = []
    valid = f"version {cache_version(root)}" in lines
    if vk:
        ready = bool(tag and ((valid and f"spirv {tag}" in lines) or (share_on() and vulkan_ready(cache, tag))))
    else:
        ready = valid and f"dxbc v{dxbc_version(root)}" in lines
    return dict(choice, tag=tag, ready=ready, warm=vk and ready and os.environ.get("SSBU_SHADER_WARM") != "0"
                and not pipelines_ready(cache, Path(root) / "build/ssbu.exe", tag))


def drew_with_d3d11(root=None):
    """True when the last game (build\\play.log, else play.prev.log) drew with Direct3D 11: "[gfx] Direct3D 11 ready" in
    its start - an auto or vulkan setting that fell back (no Vulkan driver, Vulkan refused), as well as direct3d11."""
    base = Path(root or ROOT)
    min_mtime = _runtime_mtime_ns(base)
    build = base / "build"
    for name in ("play.log", "play.prev.log"):
        path = build / name
        log_stamp = stamp(path)
        if not log_stamp or log_stamp[1] < min_mtime:
            continue
        try:
            with path.open("rb") as f:
                head = f.read(PLAY_LOG_HEAD)
        except OSError:
            continue
        return b"[gfx] Direct3D 11 ready" in head
    return False


def d3d11_first_warm(root=None):
    """SSBU_D3D11_FIRST_WARM (on unless 0; Windows): the driver warm pass (start_driver_warm: ssbu --warm-shaders, AMD
    cards only, idle priority, it pauses while a game runs, and warm.done leaves out what it drew for this exe and driver
    before) is started at the end of Prepare Shaders when the game draws with Direct3D 11 - set so (renderer_is_d3d11),
    or the last game fell back to it (drew_with_d3d11). Before, it ran only as a game closed, so the FIRST Direct3D 11
    game of an install (or after a driver update) found AMD's shader cache cold: measured on an RX 6800 XT, about 115
    frames over 50 ms in its first 2.5 minutes (Present waiting for the driver's compiles, up to 1.4 s) against 10-13
    with the cache warm. AMD keeps that cache by the exe's path, so it is build\\ssbu.exe, the game's own. Not for a
    game that draws with Vulkan (its pass is pipeline_warm; nothing more runs beside it). The reason in words, or ''."""
    if LINUX or os.environ.get("SSBU_D3D11_FIRST_WARM", "").strip() == "0":
        return ""
    if renderer_is_d3d11(root):
        return "the game is set to draw with Direct3D 11"
    if drew_with_d3d11(root):
        return "the last game drew with Direct3D 11"
    return ""


def pipeline_key(cache, game, tag):
    try:
        record = json.loads((Path(cache) / "shader_backend.json").read_text(encoding="utf-8"))
        device = record["result"]["device"]
        drivers = record["inputs"]["drivers"]
    except (OSError, ValueError, KeyError, TypeError):
        device, drivers = {}, {}
    return json.dumps([os.path.normcase(os.path.abspath(game)), stamp(Path(game)), tag, device, drivers], sort_keys=True)


def pipelines_ready(cache, game, tag):
    try:
        return (Path(cache) / PIPELINE_DONE).read_text(encoding="utf-8").strip() == pipeline_key(cache, game, tag)
    except (OSError, UnicodeError):
        return False


def pipeline_warm(cache, game=None, limit=3600.0):
    """The graphics driver's own pipelines, made before the first play (Windows, Vulkan): the game started once with
    no window (SSBU_HEADLESS=1) and SSBU_VK_WARM_ONLY=1, where it makes every pipeline of its list from the SPIR-V
    just made and ends (runtime/gpu_vk.c vk_warm_only_run). The driver keeps what it compiled by the exe's path, so
    it must be the exe the game runs as, build\\ssbu.exe. Without this a new install compiled them while the player
    waited: 18 s before the first frame and up to 120 s before each of the first matches (measured 2026-11-17).
    At idle priority; it ends by itself when a game starts (and is started again here once that game has closed),
    and after `limit` seconds whatever happens (a PC whose game does not draw with Vulkan ends at once). Done once
    for an exe path (PIPELINE_DONE). SSBU_SHADER_WARM=0: not at all; a game set to Direct3D 11: not either (#665,
    warm_strict). True when it finished."""
    if LINUX or os.environ.get("SSBU_SHADER_WARM") == "0":
        return False
    if os.environ.get("SSBU_AOT_BY_GAME"):
        # (the game that waits for this tool holds the "game running" mutex: the windowless start would end at once
        # with code 3 and be started again for the whole `limit`, the game waiting. Its own warm start makes them.)
        print("the graphics driver's pipelines: left to the game's own start (this run was started by the game)", flush=True)
        return False
    if warm_strict() and renderer_is_d3d11():
        print("the graphics driver's pipelines: left out, the game is set to draw with Direct3D 11 (display.ini's renderer)",
              flush=True)
        return False
    game = os.path.abspath(game or os.path.join(ROOT, "build", "ssbu.exe"))
    marker = os.path.join(cache, PIPELINE_DONE)
    if not os.path.exists(game):
        return False
    if pipelines_ready(cache, game, SPIRV):
        print("Vulkan pipelines ready for this device, driver and shader version.", flush=True)
        return True
    key = pipeline_key(cache, game, SPIRV)
    data = os.path.join(ROOT, "dump", "aot", "warm_data")   # (a save of its own: the player's is not opened)
    os.makedirs(data, exist_ok=True)
    env = dict(os.environ, SSBU_VK_WARM_ONLY="1", SSBU_HEADLESS="1", SSBU_ERROR_DIALOG="0", SDL_AUDIO_DRIVER="dummy",
               SSBU_VOLUME="0", SSBU_SKIP_MOVIES="1", SSBU_DATA_ROOT=data, SSBU_CWD=ROOT)
    flags = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    print("the graphics driver's pipelines: made now, in the background, so the first matches do not wait for them "
          "(some minutes; it stops while the game runs)", flush=True)
    t0 = time.time()
    said = -1
    while time.time() - t0 < limit:
        while game_running():
            time.sleep(2.0)
        try:
            p = subprocess.Popen([game, os.path.join("dump", "modules")], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace", creationflags=flags)
        except OSError as e:
            print(f"the graphics driver's pipelines: not made ({e})", flush=True)
            return False
        result = {}

        def read(p=p, result=result):
            nonlocal said
            for line in p.stderr:
                m = re.match(r"\[vulkan\] warm only: (\d+) of (\d+)$", line.strip())
                if m and int(m.group(2)):
                    pct = int(m.group(1)) * 100 // int(m.group(2))
                    if pct != said:
                        said = pct
                        print(f"{int(m.group(1)):,} of {int(m.group(2)):,} pipelines", flush=True)
                elif "[gfx] shader-backend " in line and "selected=direct3d11" in line:
                    result["fallback"] = line
                elif line.startswith("[vulkan] warm only:"):
                    result["line"] = line.strip()
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            p.wait(timeout=max(1.0, limit - (time.time() - t0)))
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        reader.join(5.0)
        if "fallback" in result:
            # This headless runtime writes to our pipe, not play.log. Preserve its explicit fallback
            # for the next launcher check, provided the user has not switched devices in the meantime.
            path = Path(cache) / "shader_backend.json"
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                fallback = parse_backend(result["fallback"], record["inputs"]["renderer"])
                if fallback and key == pipeline_key(cache, game, SPIRV):
                    record["result"] = fallback
                    atomic_text(path, json.dumps(record, indent=2))
            except (OSError, ValueError, KeyError, TypeError):
                pass
            print(result["fallback"].strip(), flush=True)
            return False
        if p.returncode == 0 and "line" in result:
            print(result["line"].replace("[vulkan] warm only: ", "the graphics driver's pipelines: "), flush=True)
            atomic_text(Path(marker), key + "\n")
            return True
        if p.returncode == 0:   # (it ended without making any: the game does not draw with Vulkan here, or has no list)
            print("the graphics driver's pipelines: nothing to make here (the game does not draw with Vulkan on this PC)", flush=True)
            return False
        if p.returncode != 3:   # (3: a game was started - once it has closed, again)
            print(f"the graphics driver's pipelines: the pass stopped (code {p.returncode}); the game makes them as it runs", flush=True)
            return False
    return False


def run_queue(exe, pack, cache, jobs, dry, loose=False):
    """Discovery once, then the keys not cached yet through N workers pulling from one queue."""
    print("getting ready: listing the shaders (translating the vertex programs)...", flush=True)
    keys, untranslated = discover(exe, pack, cache)
    known = {k.key for k in keys}
    drawn = [k for k in drawn_keys(cache) if k.key not in known]   # (the variants the game drew that the files don't say)
    if drawn:
        print(f"{len(drawn):,} more keys the game compiled at a first draw ({DRAWN_KEYS})", flush=True)
    keys = keys + drawn
    if SPIRV and not dry:
        made = run_spirv_pass(exe, pack, cache, keys, jobs)
        if not made or loose:
            return made
        write_vulkan_ready(cache, SPIRV)
        if PREP:
            PREP.say("rest")
        if vulkan_part_only():
            return None
        pipeline_warm(cache)
        return True
    have = spirv_keys(cache, SPIRV) if SPIRV else cached_keys(cache)
    todo = [k for k in keys if not cached(k, have)]
    if dry:
        print(f"the cache has {len(have)} vertex/pixel keys; {len(have & {k.key for k in keys})} of them are among the {len(keys)} found here"
              + (f"; {untranslated} programs not translated (no key)" if untranslated else ""))
        return False
    times_dir = os.path.dirname(pack)   # (dump/aot: the times outlive a cleared cache)
    times = load_times(times_dir)
    todo = order(todo, times)
    print(f"{len(keys):,} shaders, {len(keys) - len(todo):,} in the cache already, {len(todo):,} to compile"
          + (f"; {sum(1 for k in todo if k.key in times):,} of them timed on an earlier run (longest first)" if times else ""), flush=True)
    totals = collections.Counter()
    totals["keys"] = len(keys)
    totals["existing"] = len(keys) - len(todo)
    totals["untranslated"] = untranslated   # (the discovery pass's: the workers add any of their own)
    if todo:
        jobs = max(1, min(jobs, len(todo)))
        print(f"compiling with {jobs} processes at {PRIORITY_SAID} priority (stop it with " + ("Ctrl+C" if LINUX else "closing this window") + ": "
              "what is done stays done)", flush=True)

        kept = []   # (what the last save wrote: said once the bar's line is complete, or the stop said)

        def save(snapshot, last):
            saved = save_times(times_dir, snapshot)
            if last:
                kept.append(len(saved))

        def kept_said():
            if kept:
                print(f"compile times kept for {kept[-1]:,} shaders ({os.path.join(os.path.relpath(times_dir, ROOT), TIMES_FILE)})", flush=True)
        try:
            show = Progress(sys.stdout, window=None)
            totals.update(serve(exe, pack, cache, todo, jobs, times, show, save=save, paused=game_running))
        except KeyboardInterrupt:
            print("\n" + STOPPED)
            kept_said()
            raise
        kept_said()
    print(summary(totals))
    return not (totals["died"] or totals["failed"] or totals["untranslated"] > untranslated)


# ---- one preparation at a time: the launcher's background one and a game's own (runtime/gpu_vk.c prep_main) ----
# Both run this tool on the same cache. They share (SSBU_SHADER_SHARE=0: not shared, each as before):
#   prepare.lock      held by the run that prepares, for its life (Windows: the file goes with the process, however it
#                     ends). It holds one line, "list <percent>", "vulkan <percent>" or "rest": a game that starts while
#                     the launcher's run is still making the Vulkan renderer's shaders shows that progress and waits for
#                     that run instead of starting a second one; a second run of this tool waits for the first.
#   game_waits.lock   held by a game while it waits: the run does not pause for that game (game_running), it is the
#                     one the game is waiting for.
#   vulkan_ready.txt  The game can use the SPIR-V as soon as it is made, even during pipeline warm-up.
PREPARE_LOCK = "prepare.lock"
GAME_WAITS = "game_waits.lock"
VULKAN_READY = "vulkan_ready.txt"
PREP = None   # (this run's PrepareLock, while it holds it)


def share_on():
    return os.environ.get("SSBU_SHADER_SHARE", "1").strip() != "0"


def vulkan_part_only():
    """Only the game itself warms pipelines when it launched Prepare Shaders."""
    return bool(os.environ.get("SSBU_AOT_BY_GAME")) and bool(SPIRV)


def spirv_siblings(spirv):
    """The names of both translations this build makes for the library of `spirv` ("g<version>.<library>"): the plain
    one and the exact-f32tof16 one an AMD card's game reads (#353, runtime/gpu_shader_cache.h SHADER_CACHE_SPV_EXACT_F16).
    Both can coexist, but the selected GPU needs its own translation."""
    m = re.fullmatch(r"g(\d+)\.([0-9a-f]{8})", spirv or "")
    try:
        text = Path(ROOT, "runtime", "gpu_shader_cache.h").read_text(encoding="utf-8")
    except OSError:
        return {spirv}
    spv, offset = SPV_VERSION.search(text), EXACT_F16.search(text)
    if not m or not spv or not offset:
        return {spirv}
    base = cache_version() * 100 + int(spv.group(1))
    both = {f"g{base}.{m.group(2)}", f"g{base + int(offset.group(1))}.{m.group(2)}"}
    return both if spirv in both else {spirv}   # (another translator's names: on their own)


def write_vulkan_ready(cache, spirv):
    if not spirv or not share_on():
        return
    path = os.path.join(cache, VULKAN_READY)
    keep = []
    try:   # (the other translation's line stays: the launcher's and an AMD game's runs share the folder)
        with open(path, encoding="utf-8") as f:
            keep = [l for l in f.read().splitlines() if l.startswith("spirv ") and l[6:] in spirv_siblings(spirv) and l[6:] != spirv]
    except (OSError, UnicodeError):
        pass
    atomic_text(Path(path), "".join(l + "\n" for l in keep) + f"spirv {spirv}\n")


def vulkan_ready(cache, spirv):
    """Whether vulkan_ready.txt says the SPIR-V files named `spirv` are all made."""
    if not spirv:
        return False
    try:
        with open(os.path.join(cache, VULKAN_READY), encoding="utf-8") as f:
            return f"spirv {spirv}" in f.read().splitlines()
    except (OSError, UnicodeError):
        return False


def forget_vulkan_ready(cache, spirv):
    """vulkan_ready.txt for other names than this run makes (another translator): removed. One for these names stays
    while this run looks for new keys, so a game started meanwhile does not wait for a cache that is there."""
    path = os.path.join(cache, VULKAN_READY)
    if os.path.exists(path) and not any(vulkan_ready(cache, s) for s in spirv_siblings(spirv)):
        os.remove(path)
        return True
    return False


def held(path):
    """Windows: whether a process holds the lock file `path` now (its holder shares neither writing nor deleting, so
    removing it is refused). One nobody holds - left by a power cut - is removed by the asking."""
    if not os.path.exists(path):
        return False
    try:
        os.remove(path)
    except PermissionError:
        return True
    except OSError:
        return os.path.exists(path)
    return False


def game_waits(cache):
    """A game is waiting for the Vulkan renderer's shaders (it holds game_waits.lock: gpu_vk.c prep_main)."""
    return os.name == "nt" and share_on() and held(os.path.join(cache, GAME_WAITS))


class PrepareLock:
    """prepare.lock (see above). Windows: made new with delete-on-close and no write or delete sharing, so it is
    there exactly while this process lives. Elsewhere: made new with this process's id in a second line, and one
    whose process is gone is taken over."""

    RECORD = 64

    def __init__(self, cache):
        self.cache = cache
        self.path = os.path.join(cache, PREPARE_LOCK)
        self.fd = None
        self.said = None

    def acquire(self):
        if self.fd is not None:
            return True
        if os.name == "nt":
            import ctypes
            import msvcrt
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateFileW.restype = ctypes.c_void_p
            k.CreateFileW.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                      ctypes.c_uint32, ctypes.c_void_p)
            for _ in range(2):
                # (GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ, CREATE_NEW, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_DELETE_ON_CLOSE)
                h = k.CreateFileW(self.path, 0xC0000000, 0x1, None, 1, 0x80 | 0x04000000, None)
                if h and h != ctypes.c_void_p(-1).value:
                    self.fd = msvcrt.open_osfhandle(h, 0)
                    return True
                if held(self.path):   # (else: it was nobody's and is gone - once more)
                    return False
            return False
        for _ in range(2):
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o644)
                os.write(self.fd, b" " * (self.RECORD - 1) + b"\n" + str(os.getpid()).encode() + b"\n")
                return True
            except FileExistsError:
                try:
                    with open(self.path, encoding="utf-8", errors="replace") as f:
                        pid = int(f.read().split("\n")[1])
                    os.kill(pid, 0)
                    return False
                except (OSError, ValueError, IndexError):
                    try:
                        os.remove(self.path)
                    except OSError:
                        return False
        return False

    def wait(self, poll=1.0, sleep=time.sleep, log=print):
        """Holds the lock, after waiting for the run that has it. False when interrupted."""
        said = False
        try:
            while not self.acquire():
                if not said:
                    log("another shader preparation is running (the game's own, or the launcher's): waiting for it; "
                        "what it makes is not made twice", flush=True)
                    said = True
                sleep(poll)
        except KeyboardInterrupt:
            return False
        if said:
            log("the other shader preparation has ended: going on from what it made", flush=True)
        return True

    def say(self, phase, pct=0):
        """The run's state for a game that starts meanwhile: "list <pct>", "vulkan <pct>" or "rest"."""
        if self.fd is None:
            return
        text = f"{phase} {max(0, min(100, int(pct)))}"
        if text == self.said:
            return
        self.said = text
        try:
            os.lseek(self.fd, 0, os.SEEK_SET)
            os.write(self.fd, text.ljust(self.RECORD - 1).encode("ascii") + b"\n")
        except OSError:
            pass

    def release(self):
        if self.fd is None:
            return
        try:
            os.close(self.fd)   # (Windows: the file goes with its last handle)
        except OSError:
            pass
        self.fd = None
        if os.name != "nt":
            try:
                os.remove(self.path)
            except OSError:
                pass


def said_to_lock(show):
    """`show` (a Progress), with the percent it draws also written to the lock as the Vulkan part's."""
    def both(state, **more):
        if PREP and all(of is not None for _d, of in state):
            done, of = sum(d for d, _o in state), sum(o for _d, o in state)
            PREP.say("vulkan", int(100 * share(done, of, more.get("work"))))
        return show(state, **more)
    return both


# ---- the queue: discovery, ordering, the workers ---------------------------------------------------------
Key = collections.namedtuple("Key", "kind hash mask size")   # kind "vs", "ps" or "pa" (alpha-tested pixel); mask None for a vertex program
TIMES_FILE = "compile_times.txt"   # (in dump/aot, with the pack: "<kind> <hash> [<mask>] <ms>" per key compiled)


def key_of(kind, hash_, mask):
    """What a key is known by in sets and the times file: ("vs", hash) or ("ps", hash, mask)."""
    return (kind, hash_) if kind == "vs" else (kind, hash_, mask)


Key.key = property(lambda k: key_of(k.kind, k.hash, k.mask))
Key.line = property(lambda k: f"{k.kind} {k.hash}" if k.kind == "vs" else f"{k.kind} {k.hash} {k.mask}")


def parse_key_line(line):
    """A key of shaderaot --dry's output ("vs <hash> <size>", "ps <hash> <mask> <size>"; the size
    is optional, as older tools printed none), else None."""
    p = line.split()
    if len(p) >= 2 and p[0] == "vs" and len(p[1]) == 16:
        return Key("vs", p[1].lower(), None, int(p[2]) if len(p) > 2 and p[2].isdigit() else 0)
    if len(p) >= 3 and p[0] in ("ps", "pa") and len(p[1]) == 16 and len(p[2]) == 8:
        return Key(p[0], p[1].lower(), p[2].lower(), int(p[3]) if len(p) > 3 and p[3].isdigit() else 0)
    return None


ALPHA_SALT = 0x616C706861743032   # (gpu_d3d11.c find_shader_ex: an alpha-tested variant's cache key)


def alpha_file_hash(hash_):
    """The cache file's hash of a program's alpha-tested variant."""
    return f"{((int(hash_, 16) ^ ALPHA_SALT) * 1099511628211) & 0xFFFFFFFFFFFFFFFF:016x}"


def cached(key, have):
    """Whether a key's file is in the cache (an alpha-tested variant under its salted hash)."""
    if key.kind == "pa":
        return key_of("ps", alpha_file_hash(key.hash), key.mask) in have
    return key.key in have


DRAWN_KEYS = "drawn_keys.txt"   # (in the cache folder: the renderer's programs compiled at their first draw)


def drawn_keys(cache):
    """The keys the game compiled at a first draw (gpu_d3d11.c writes them), once each."""
    try:
        with open(os.path.join(cache, DRAWN_KEYS), encoding="ascii", errors="replace") as f:
            keys = [k for k in (parse_key_line(line) for line in f) if k]
    except OSError:
        return []
    return list({k.key: k for k in keys}.values())


def parse_done_line(line):
    """A worker's answer ("done vs <hash> <outcome> <ms>", "done ps <hash> <mask> <outcome> <ms>"):
    (key, outcome, ms), else None."""
    p = line.split()
    if len(p) == 5 and p[0] == "done" and p[1] == "vs":
        return key_of("vs", p[2].lower(), None), p[3], int(p[4]) if p[4].isdigit() else 0
    if len(p) == 6 and p[0] == "done" and p[1] in ("ps", "pa"):
        return key_of(p[1], p[2].lower(), p[3].lower()), p[4], int(p[5]) if p[5].isdigit() else 0
    return None


def discover(exe, pack, cache):
    """Every key once, in pack order, and how many programs got no key because the translator gave
    up on them: shaderaot --dry (one process: it translates the vertex programs to know the pixel
    programs' inputs; a vertex program it cannot translate, or a pixel program with no vertex
    program whose inputs it cannot read, is listed in no key, only counted on its last line)."""
    r = subprocess.run([exe, pack, cache, "0", "1", "--dry"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode:
        raise SystemExit(f"shaderaot --dry failed (code {r.returncode}): {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ''}")
    keys = [k for k in (parse_key_line(l) for l in r.stdout.splitlines()) if k]
    counts = totals_from_parts([l for l in r.stderr.splitlines() if l.startswith("part ")])
    return keys, counts["untranslated"] if counts else 0


def cache_file_name(key, version):
    """The cache file a key is kept in (runtime/gpu_shader_cache.h: jump-table hash 0)."""
    return f"v{version}_{key.kind}_{key.hash}_{key.mask or '00000000'}_{'0' * 16}.dxbc"


def cached_keys(cache, version=None, spirv=None):
    """The keys of this version's files in the cache folder; with `spirv` (the start of the SPIR-V files'
    names: spirv_names), the keys that have that file as well."""
    version = dxbc_version() if version is None else version
    have, have_spirv = set(), set()
    for name in os.listdir(cache):
        k = parse_cache_file_name(name, version)
        if k:
            have.add(k)
        elif spirv:
            k = parse_spirv_file_name(name, spirv)
            if k:
                have_spirv.add(k)
    return have & have_spirv if spirv else have


def spirv_file_name(key, spirv):
    """The SPIR-V file of a key (runtime/gpu_shader_cache.h's shader_cache_file_spv: jump-table hash 0)."""
    return f"{spirv}_{key.kind}_{key.hash}_{key.mask or '00000000'}_{'0' * 16}.spv"


def parse_spirv_file_name(name, spirv):
    parts = name[:-4].split("_") if name.endswith(".spv") else []
    if len(parts) == 5 and parts[0] == spirv and parts[1] in ("vs", "ps") and parts[4] == "0" * 16:
        return key_of(parts[1], parts[2], parts[3])
    return None


def parse_cache_file_name(name, version):
    parts = name[:-5].split("_") if name.endswith(".dxbc") else []
    if len(parts) == 5 and parts[0] == "v" + str(version) and parts[1] in ("vs", "ps") and parts[4] == "0" * 16:
        return key_of(parts[1], parts[2], parts[3])
    return None


def load_times(folder):
    """The compile times recorded by earlier runs: {key: ms}. A missing or damaged file is empty."""
    times = {}
    try:
        with open(os.path.join(folder, TIMES_FILE), encoding="utf-8") as f:
            for line in f:
                p = line.split()
                if len(p) == 3 and p[0] == "vs" and p[2].isdigit():
                    times[key_of("vs", p[1].lower(), None)] = int(p[2])
                elif len(p) == 4 and p[0] == "ps" and p[3].isdigit():
                    times[key_of("ps", p[1].lower(), p[2].lower())] = int(p[3])
    except OSError:
        pass
    return times


def save_times(folder, times):
    """The times merged with what the file has (a run that stopped keeps the earlier records),
    written whole, through a temporary file."""
    merged = load_times(folder)
    merged.update(times)
    path = os.path.join(folder, TIMES_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for key, ms in merged.items():
            f.write(" ".join(key) + f" {ms}\n")
    os.replace(tmp, path)
    return merged


MS_PER_BYTE = {"vs": 0.16, "ps": 0.10}   # (a compile's cost by its input's size, where no time is recorded: measured on one
                                         # PC, only their ratio matters; recalibrated from the timed keys when there are any)


def weights(keys, times):
    """How much of the work each key is, by key: its recorded compile time where there is one,
    else its input's size at the going rate for its kind, from the keys of that kind that were
    timed (the sizes track the times closely: a rank correlation of 0.96 over the game's)."""
    rate = dict(MS_PER_BYTE)
    for kind in rate:
        timed = [(times[k.key], k.size) for k in keys if k.kind == kind and k.key in times and k.size > 0]
        if timed:
            rate[kind] = sum(ms for ms, _size in timed) / sum(size for _ms, size in timed)
    return {k.key: float(times[k.key]) if k.key in times else k.size * rate.get(k.kind, rate["ps"]) + 1.0 for k in keys}   # ("pa": a pixel program)


def order(keys, times):
    """The queue's order: keys never timed first (an unknown is taken for expensive until measured),
    vertex programs before pixel programs and larger first among them; then the timed ones,
    longest first. Ties keep the order given (the pack's)."""
    def rank(ik):
        i, k = ik
        ms = times.get(k.key)
        return (0, k.kind != "vs", -k.size, i) if ms is None else (1, -ms, i)
    return [k for _i, k in sorted(enumerate(keys), key=rank)]


class Worker:
    """One shaderaot --serve process: keys written to it, answers read back."""
    IN_FLIGHT = 1   # keys a worker holds at once: one. A second sent ahead would wait behind the first,
                    # and the queue's first keys are its longest compiles (a key behind the 29-minute one
                    # waits 29 minutes); the pipe's round trip is well under a millisecond against an
                    # average compile of about 400 ms, so nothing is gained by it either.

    def __init__(self, proc):
        self.proc = proc
        self.pending = collections.deque()   # keys sent, not answered yet
        self.errors = []                     # compiler failures it reported (its stderr)
        self.drain = threading.Thread(target=self._drain_stderr, daemon=True)
        self.drain.start()

    def _drain_stderr(self):   # (the compiler's own chatter would fill the pipe and stop the worker)
        for line in self.proc.stderr:
            if ("shader compiler failed" in line or "glslang failed" in line or "could not be written" in line) and len(self.errors) < 50:
                self.errors.append(line.rstrip())

    def send(self, key):
        self.proc.stdin.write(key.line + "\n")
        self.proc.stdin.flush()
        self.pending.append(key)

    def receive(self):
        """(key, outcome, ms) of the next answer; None once the worker has stopped."""
        while True:
            line = self.proc.stdout.readline()
            if not line:
                return None
            got = parse_done_line(line)
            if got:
                return got

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass


GAME_RUNNING = "Local\\ssbu-game-running"   # (runtime/gpu_d3d11.c WARM_GAME: the game holds it while it runs)
GAME_LOCK = "game.lock"   # (Linux: runtime/gpu_d3d11.c WARM_GAME_LOCK, in the shader cache, held shared by each game)
PAUSE_POLL = 1.0   # seconds between looks at whether the game still runs


def game_holds_lock(cache):
    """Linux: whether a game holds <cache>/game.lock now (shared, flock): then it cannot be taken exclusively."""
    import fcntl
    try:
        fd = os.open(os.path.join(cache, GAME_LOCK), os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    finally:
        os.close(fd)   # (and with it the exclusive lock, when it was taken)
    return False


def game_running(cache=None):
    """Whether the game runs (Windows: its mutex is there; Linux: it holds game.lock in the shader cache). The
    compile pauses meanwhile: its workers on every core left the game nothing as it started. On Linux they went on
    beside the game until this lock (#589 made the launcher's background run every player's case: a Steam Deck's
    menus and first matches shared its 4 cores with it). Not when the game itself started it (--by-game): then the
    game waits for the compile, with its progress on the loading screen."""
    if os.environ.get("SSBU_AOT_BY_GAME"):
        return False
    if sys.platform != "win32":
        if not LINUX:
            return False
        return game_holds_lock(cache or (PREP.cache if PREP else os.path.join(ROOT, "dump", "shadercache")))
    if PREP and game_waits(PREP.cache):   # (a game waits for this very run, with its progress on the loading screen)
        return False
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenMutexW.restype = ctypes.c_void_p
    k.OpenMutexW.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p)
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    h = k.OpenMutexW(0x00100000, 0, GAME_RUNNING)   # (SYNCHRONIZE)
    if h:
        k.CloseHandle(h)
    return bool(h)


def offer(worker, todo):
    """The queue's next key to the worker; False when the queue is empty or the worker is gone."""
    try:
        key = todo.get_nowait()
    except queue.Empty:
        return False
    try:
        worker.send(key)
    except (OSError, ValueError):   # (gone: feed() reports its pending keys, this one among them)
        worker.pending.append(key)
        return False
    return True


def feed(worker, todo, report, paused=None):
    """(a thread) The worker's share of the queue: whatever is next, once it has answered its last,
    until the queue is empty. report(key, outcome, ms) for each answer; a worker that stops with a
    key pending reports it as "died". While paused() (the game runs) it sends no new key."""
    while True:
        while paused and not worker.pending and not todo.empty() and paused():
            time.sleep(PAUSE_POLL)
        while len(worker.pending) < Worker.IN_FLIGHT and offer(worker, todo):
            pass
        if not worker.pending:
            break
        got = worker.receive()
        if got is None:
            for key in worker.pending:
                report(key.key, "died", 0)
            worker.pending.clear()
            break
        worker.pending.popleft()   # (a worker answers in the order asked)
        reported, outcome, ms = got
        report(reported, outcome, ms)
    worker.close()


def serve(exe, pack, cache, todo, jobs, times, show, every=1.0, popen=None, out=None, save=None, save_every=30.0, paused=None):
    """The keys compiled by `jobs` workers pulling from one queue, the progress shown through
    `show` ([(done, of)], work=(done, of) in compile time, by weights()) and the compiler's
    failures printed to `out`; compile times recorded in `times`, and given to save(times, last)
    every save_every seconds and once at the end - from a thread of its own, which a Ctrl+C (a
    KeyboardInterrupt lands in the main thread alone, and twice when pressed twice) cannot cut
    short: the last save is waited for before the interrupt goes on. While paused() (game_running)
    no new key is sent, said once on `out` when it pauses and once when it goes on. Returns the
    outcomes counted."""
    out = out or sys.stdout
    popen = popen or (lambda: subprocess.Popen(tool_command(exe, pack, cache, "--serve"), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                               stderr=subprocess.PIPE, text=True, bufsize=1, **low_priority()))
    q = queue.Queue()
    for k in todo:
        q.put(k)
    weight = weights(todo, times)
    work_of = sum(weight.values())
    totals = collections.Counter()
    lock = threading.Lock()
    done = [0]
    work = [0.0]

    def report(key, outcome, ms):
        with lock:
            totals[outcome] += 1
            done[0] += 1
            work[0] += weight.get(key, 0.0)
            if outcome == "compiled":
                times[key] = ms

    procs = [popen() for _ in range(jobs)]   # (all started before any thread: low_priority's preexec_fn)
    stop = threading.Event()

    def saving():   # (joined in the finally below, so that its last save is waited for, Ctrl+C or not)
        main = threading.main_thread()
        last = time.monotonic()
        while not stop.is_set() and main.is_alive():
            # (the time left, not a whole save_every: on Windows a wait may come back a few ms early - the timer's 15.6 ms
            # steps - and the save then waited one more round; a test of three saves in a second failed so, #567's CI)
            stop.wait(min(1.0, max(0.01, save_every - (time.monotonic() - last))))
            if not stop.is_set() and time.monotonic() - last >= save_every:
                with lock:
                    snapshot = dict(times)
                save(snapshot, False)
                last = time.monotonic()
        with lock:
            snapshot = dict(times)
        save(snapshot, True)
    saver = threading.Thread(target=saving) if save else None
    workers = [Worker(p) for p in procs]   # (each is given one key, and its next once that is answered: longest
                                           # first, so the longest compiles go to as many workers as there are)
    feeders = [threading.Thread(target=feed, args=(w, q, report, paused), daemon=True) for w in workers]
    was_paused = False
    try:
        if saver:
            saver.start()
        for t in feeders:
            t.start()
        while any(t.is_alive() for t in feeders):
            show([(done[0], len(todo))], work=(work[0], work_of))
            now_paused = bool(paused and not q.empty() and paused())
            if now_paused != was_paused:
                print("paused: the game is running; the compile goes on when it closes" if now_paused
                      else "the game has closed: the compile goes on", file=out, flush=True)
                was_paused = now_paused
            time.sleep(every)
        if was_paused:   # (the workers all finished between two looks: the game had closed)
            print("the game has closed: the compile goes on", file=out, flush=True)
        for w in workers:
            w.proc.wait()
            w.drain.join()
            w.proc.stdout.close()
            w.proc.stderr.close()
        show([(done[0], len(todo))], work=(work[0], work_of), final=True)
    finally:
        stop.set()   # (the saver's last save follows the bar's last line, or an interrupted bar's;
        while saver and saver.is_alive():   # a second Ctrl+C waits for it too, the file is written whole)
            try:
                saver.join()
            except KeyboardInterrupt:
                pass
    errors = [e for w in workers for e in w.errors]
    for e in errors[:20]:
        print(e, file=out)
    if len(errors) > 20:
        print(f"... and {len(errors) - 20} more compiler failures", file=out)
    return totals


# ---- progress: shaderaot's "progress <done> <of>" lines, from every part, as one bar ------------
def parse_progress(line):
    """(done, of) from a "progress <done> <of>" line, else None."""
    p = line.split()
    if len(p) == 3 and p[0] == "progress" and p[1].isdigit() and p[2].isdigit():
        return int(p[1]), int(p[2])
    return None


def progress_text(done, of, rate=None, width=30, work=None):
    """The bar, the share done, and the time left at `rate` shaders a second (once there is one).
    With `work` (done, of) in units of compile time, the share and the time left go by it, at
    `rate` units a second: the queue starts with its longest compiles, so the count says little."""
    wdone, wof = work if work and work[1] else (done, of)
    frac = share(done, of, work)
    text = f"{bar(frac, width)} {frac:4.0%}  {done:,} of {of:,} shaders"
    if rate and 0 < done < of and wdone < wof:
        text += ", " + time_left((wof - wdone) / rate)
    return text


def share(done, of, work=None):
    """The share done, by work when there is any, else by count."""
    wdone, wof = work if work and work[1] else (done, of)
    return min(1.0, wdone / wof) if wof else 1.0


class Progress:
    """Shows the progress (the parts' combined, or the queue's): one line drawn over itself in a
    console, else a line every percent (for a log, and the launcher's bar), and one at least every
    LOG_EVERY seconds the count has moved: by work, the queue's first percent is its longest
    compiles, which a 4-core PC takes many minutes over (the launcher said "0 of 65,189" meanwhile)."""

    LOG_EVERY = 5.0   # seconds: the longest a log goes without a line while shaders are being done
    WINDOW = 120  # seconds of recent pace the time left goes by (the parts' pace picks up after the start);
                   # None for the pace since the start (the queue's, by work: steadier than a window a long compile lands in)

    def __init__(self, out, console=None, window=WINDOW):
        self.out = out
        self.console = out.isatty() if console is None else console
        self.window = window
        self.samples = []   # (time, shaders done), once every part has said how much it has
        self.ready_said = False
        self.shown = -1     # (the last percent a log line was written for)
        self.last = None
        self.last_at = None   # (when the last log line was written, and its count)
        self.last_done = None
        self.width = 0

    def rate(self, now, done):
        """Shaders (or work) a second over the last `window` seconds, once there are 10 seconds of them."""
        self.samples.append((now, done))
        while self.window is not None and len(self.samples) > 2 and self.samples[1][0] <= now - self.window:
            self.samples.pop(0)
        t0, d0 = self.samples[0]
        return (done - d0) / (now - t0) if now - t0 >= 10 and done > d0 else None

    def __call__(self, state, now=None, final=False, work=None):
        now = time.time() if now is None else now
        if any(of is None for _done, of in state):
            if not self.ready_said:
                self.out.write("getting ready: translating the vertex programs...\n")
                self.out.flush()
                self.ready_said = True
            return
        done, of = sum(d for d, _o in state), sum(o for _d, o in state)
        text = progress_text(done, of, self.rate(now, work[0] if work else done), work=work)
        if self.console:
            self.out.write("\r" + text.ljust(self.width) + ("\n" if final else ""))
            self.width = len(text)
            self.out.flush()
        else:
            wdone, wof = work if work and work[1] else (done, of)
            step = int(min(100, 100 * wdone // wof)) if wof else 100   # (100 * done // of: exact for counts)
            moved = self.last_at is not None and done != self.last_done and now - self.last_at >= self.LOG_EVERY
            if step > self.shown or (final and text != self.last) or moved:
                self.out.write(text + "\n")
                self.out.flush()
                self.shown, self.last = step, text
                self.last_at, self.last_done = now, done


def follow(procs, show, every=1.0):
    """Waits for the parts, showing their progress as it comes; returns their last lines ("part ...")."""
    state = [(0, None)] * len(procs)
    lasts = []

    def read(i, p):
        for line in p.stderr:
            got = parse_progress(line)
            if got:
                state[i] = got
            elif line.startswith("part "):
                lasts.append(line.rstrip())
    readers = [threading.Thread(target=read, args=(i, p), daemon=True) for i, p in enumerate(procs)]
    for r in readers:
        r.start()
    while any(r.is_alive() for r in readers):
        show(state)
        time.sleep(every)
    for p in procs:
        p.wait()
    show([(d, o if o is not None else d) for d, o in state], final=True)
    return lasts


def totals_from_parts(lines):
    """The parts' last lines (--parts) added up: the outcomes counted as serve() counts them, or
    None if a line doesn't read as expected."""
    fields = ("keys", "compiled", "existing", "tables", "failed", "untranslated")
    total = collections.Counter()
    for line in lines:
        m = re.search(r": (\d+) keys; (\d+) compiled, (\d+) already cached, (\d+) with jump tables \(left out\), "
                      r"(\d+) fxc failures, (\d+) not translated", line)
        if not m:
            return None
        for k, v in zip(fields, m.groups()):
            total[k] += int(v)
    return total


def summary(totals):
    """One line of what was done, from the outcomes counted (serve(), totals_from_parts())."""
    t = collections.Counter(totals)
    text = (f"{t['keys']:,} shaders: {t['compiled']:,} compiled, {t['existing']:,} already there, "
            f"{t['tables']:,} left out (jump tables), {t['failed']:,} that {'fxc or glslang' if SPIRV else 'fxc'} could not compile, "
            f"{t['untranslated']:,} not translated")
    extra = {k: v for k, v in t.items() if v and k in ("missing", "died")}
    if extra:
        text += " (" + ", ".join(f"{v:,} {'not in the pack' if k == 'missing' else 'lost when a worker stopped'}" for k, v in extra.items()) + ")"
    return text


def marker_text(version, spirv, dxbc=None):
    """complete.txt: the cache's version, "dxbc v<version>" for the D3D11 HLSL revision, and "spirv <names>"
    when the Vulkan renderer's SPIR-V was made too (the launcher asks for Prepare Shaders again when a
    required part is missing or older)."""
    return (f"version {version}\n"
            + (f"dxbc v{dxbc}\n" if dxbc is not None else "")
            + (f"spirv {spirv}\n" if spirv else ""))


def update_completion(marker, spirv, ready):
    """Keep independently verified translations and DXBC when switching renderers."""
    version = f"version {cache_version()}"
    dxbc = f"dxbc v{dxbc_version()}"
    target = f"spirv {spirv}" if spirv else dxbc
    try:
        lines = marker.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        lines = []
    keep = [line for line in lines if version in lines and line != target and
            (line == dxbc or re.fullmatch(r"spirv g\d+\.[0-9a-f]{8}", line))]
    if ready:
        keep.append(target)
    atomic_text(marker, "\n".join([version, *keep]) + "\n")


def cache_version(root=None):
    text = Path(root or ROOT, "runtime", "gpu_shader_cache.h").read_text(encoding="utf-8")
    return int(re.search(r"#define SHADER_CACHE_VERSION (\d+)", text).group(1))


DXBC_VERSION = re.compile(r"#define SHADER_CACHE_DXBC_VERSION \(SHADER_CACHE_VERSION \* 100 \+ (\d+)\)")


def dxbc_version(root=ROOT):
    with open(os.path.join(root, "runtime", "gpu_shader_cache.h"), encoding="utf-8") as f:
        text = f.read()
    ver = int(re.search(r"#define SHADER_CACHE_VERSION (\d+)", text).group(1))
    dxbc = DXBC_VERSION.search(text)
    return ver * 100 + int(dxbc.group(1)) if dxbc else ver


SPV_VERSION = re.compile(r"#define SHADER_CACHE_SPV_VERSION \(SHADER_CACHE_VERSION \* 100 \+ (\d+)\)")


EXACT_F16 = re.compile(r"#define SHADER_CACHE_SPV_EXACT_F16 (\d+)")


def spirv_expected(root=ROOT, exact=None):
    """The start of the SPIR-V files' names the built game reads, "g<version>.<library>" (runtime/gpu_shader_cache.h's
    shader_cache_file_spv), or None: no build\\ssbu_glslang.dll (no SPIR-V), or a header or DLL this can't read. The
    library is asked of the DLL as the game asks it (gpu_spirv.c: ssbu_glslang_version, 0 for a DLL without it)."""
    import ctypes
    dll = os.path.join(root, "build", "ssbu_glslang.dll")
    try:
        text = Path(root, "runtime", "gpu_shader_cache.h").read_text(encoding="utf-8")
        lib = ctypes.CDLL(dll) if os.name == "nt" and os.path.exists(dll) else None
    except OSError:
        return None
    spv, version = SPV_VERSION.search(text), re.search(r"#define SHADER_CACHE_VERSION (\d+)", text)
    if not lib or not spv or not version:
        return None
    try:
        ask = lib.ssbu_glslang_version
        ask.restype = ctypes.c_uint
        library = ask()
    except AttributeError:
        library = 0
    # (exact: the exact-f32tof16 SPIR-V's names, an AMD card's (#353): SSBU_EXACT_F16=1, which that card's game sets for
    # the preparation it runs, as shaderaot's --spirv-version then says)
    exact = os.environ.get("SSBU_EXACT_F16") == "1" if exact is None else exact
    offset = EXACT_F16.search(text)
    extra = int(offset.group(1)) if exact and offset else 0
    return f"g{int(version.group(1)) * 100 + int(spv.group(1)) + extra}.{library:08x}"


def forget_stale_marker(root=ROOT, expected=None, log=print):
    """Drop obsolete translations after an update, retaining independent DXBC and current SPIR-V."""
    marker = Path(root, "dump/shadercache/complete.txt")
    try:
        lines = marker.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return False
    current = {expected} if expected else {spirv_expected(root, exact=False), spirv_expected(root, exact=True)}
    stale = [line for line in lines if line.startswith("spirv ") and line[6:] not in current]
    if not stale or not any(current):
        return False
    keep = [line for line in lines if line not in stale]
    if any(line.startswith(("spirv ", "dxbc ")) for line in keep):
        atomic_text(marker, "\n".join(keep) + "\n")
    else:
        marker.unlink()
    log(f"shaders: obsolete Vulkan preparation removed ({', '.join(stale)}). Only missing files will be prepared.")
    return True


if __name__ == "__main__":
    sys.exit(main())
