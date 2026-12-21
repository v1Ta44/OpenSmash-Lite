"""Portable shader packaging, frame waits and match lookups. No game files or GPU required."""
from pathlib import Path
from unittest import mock
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from tools.packager import core, portable_support, release
import shader_aot as aot


class LiteShaders(unittest.TestCase):
    def test_portable_tool_ignores_mtime_but_checks_versions(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(aot, "ROOT", tmp), \
                mock.patch.object(aot, "LINUX", False), mock.patch.object(subprocess, "run") as run:
            Path(tmp, "portable-manifest.json").touch()
            Path(tmp, "runtime").mkdir()
            shutil.copy(ROOT / "runtime/gpu_shader_cache.h", Path(tmp, "runtime"))
            base = aot.dxbc_version(ROOT) // 100
            revision = aot.SPV_VERSION.search((ROOT / "runtime/gpu_shader_cache.h").read_text()).group(1)
            run.return_value = subprocess.CompletedProcess([], 0, f"v{aot.dxbc_version(ROOT)} g{base * 100 + int(revision)}")
            aot.build_tool("portable.exe")
            self.assertEqual(run.call_args.args[0], ["portable.exe", "--cache-versions"])
            run.return_value = subprocess.CompletedProcess([], 0, "v1 g2")
            with self.assertRaises(SystemExit):
                aot.build_tool("portable.exe")
            run.side_effect = FileNotFoundError()
            with self.assertRaises(SystemExit):
                aot.build_tool("missing.exe")

    def test_compile_errors_never_mark_vulkan_ready(self):
        from collections import Counter
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(aot, "SPIRV", "g1002.01100600"), \
                mock.patch.object(aot, "serve", return_value=Counter(failed=1)), mock.patch("builtins.print"):
            keys = [aot.parse_key_line("vs 0000000000000001")]
            self.assertFalse(aot.run_spirv_pass("tool", "pack", tmp, keys, 1))

    def test_only_current_portable_files_and_no_completion_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cache = root / "dump/shadercache"
            cache.mkdir(parents=True)
            (root / "runtime").mkdir()
            shutil.copy(ROOT / "runtime/gpu_shader_cache.h", root / "runtime")
            plan = core.Plan(core.Options(root, root / "out"))
            key = "_vs_1234567890abcdef_00000000_0000000000000000"
            spv = struct.pack("<5I", 0x07230203, 0x10000, 0, 1, 0)
            dxbc = b"DXBC" + bytes(20) + struct.pack("<II", 32, 0)
            good = {"v" + str(aot.dxbc_version(root)) + key + ".dxbc": dxbc,
                    "g1002.01100600" + key + ".spv": spv, "g1052.01100600" + key + ".spv": spv}
            bad = {"complete.txt": b"old", "vulkan_ready.txt": b"old", "vulkan_123.pipelines": b"driver",
                   "g1002.11111111" + key + ".spv": spv, "v10" + key + ".dxbc": dxbc,
                   "g1002.01100600" + key.replace("_vs_", "_ps_") + ".spv": spv[:-1],
                   "g1002.01100600" + key[:-1] + "1.spv": spv}
            for name, data in {**good, **bad}.items():
                (cache / name).write_bytes(data)
            core._seed_shaders(plan, "g1002.01100600")
            self.assertEqual({f.name for f in plan.seed_shaders}, set(good))
            self.assertEqual(plan.entries, {})
            self.assertEqual(plan.seed_raw_bytes, sum(len(d) for d in good.values()))
            for name in [*("dump/shadercache/" + n for n in good), "dump/shadercache/seed.tar.zst",
                         "dump/aot/programs.pack", "build/shaderaot.exe"]:
                with self.assertRaises(ValueError):
                    release.audit_file(name, b"test")

    def test_shader_seed_pack_unpack_and_security(self):
        import io, json, tarfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src_cache = root / "src"
            src_cache.mkdir()
            pkg = root / "pkg"
            (pkg / "dump/shadercache").mkdir(parents=True)
            (pkg / "build").mkdir()
            (pkg / "dump/exefs").mkdir(parents=True)
            (pkg / "dump/modules").mkdir(parents=True)
            (pkg / "deps/python").mkdir(parents=True)
            (pkg / "tools").mkdir()
            (pkg / "dump/fonts").mkdir()
            for rel in ("OpenSmash.Launcher.exe", "build/ssbu.exe", "build/SDL3.dll",
                        "build/ssbu_glslang.dll", "build/ssbu_game.dll", "dump/exefs/main",
                        "dump/modules/main.reloc.bin", "dump/modules/romfs.cfg", "dump/modules/aoc.cfg",
                        "deps/python/python.exe", "tools/install_opensmash.ps1", "dump/fonts/a.ttf"):
                (pkg / rel).write_bytes(b"ok")

            key = "_vs_1234567890abcdef_00000000_0000000000000000"
            f1 = src_cache / ("g1002.01100600" + key + ".spv")
            f2 = src_cache / ("v1002" + key + ".dxbc")
            f1.write_bytes(struct.pack("<5I", 0x07230203, 0x10000, 0, 1, 0))
            f2.write_bytes(b"DXBC" + bytes(20) + struct.pack("<II", 32, 0))
            os.utime(f1, (1700000100, 1700000100))
            os.utime(f2, (1700000200, 1700000200))

            seed = pkg / portable_support.SHADER_SEED_REL
            size, digest = core._write_shader_seed([f1, f2], seed, log=lambda *_: None)
            self.assertGreater(size, 0)
            self.assertEqual(len(digest), 64)

            info = portable_support.inspect_shader_seed(pkg)
            self.assertEqual(info["count"], 2)
            self.assertTrue(info["packed"])

            # prepare(..., unpack_seed=False) must leave seed intact
            portable_support.prepare(pkg, unpack_seed=False)
            self.assertTrue(seed.is_file())
            self.assertFalse((pkg / "dump/shadercache" / f1.name).exists())

            events = []
            res = portable_support.unpack_shader_seed(pkg, progress=lambda d, t: events.append((d, t)))
            self.assertEqual(res, {"unpacked": 2, "skipped": 0, "total": 2, "removed": True})
            self.assertFalse(seed.exists())
            self.assertTrue(events and events[-1] == (2, 2))
            self.assertEqual((pkg / "dump/shadercache" / f1.name).read_bytes(), f1.read_bytes())
            self.assertEqual((pkg / "dump/shadercache" / f2.name).read_bytes(), f2.read_bytes())
            self.assertEqual(int((pkg / "dump/shadercache" / f1.name).stat().st_mtime), 1700000100)
            self.assertEqual(int((pkg / "dump/shadercache" / f2.name).stat().st_mtime), 1700000200)

            # second call is a no-op
            self.assertEqual(portable_support.unpack_shader_seed(pkg),
                             {"unpacked": 0, "skipped": 0, "total": 0, "removed": False})

            # malicious path traversal entry must be rejected
            evil_dir = root / "evil"
            (evil_dir / "dump/shadercache").mkdir(parents=True)
            evil_seed = evil_dir / portable_support.SHADER_SEED_REL
            meta = json.dumps({"schema": 1, "count": 1}).encode()
            with evil_seed.open("wb") as raw, core._open_zstd_writer(raw) as zs, tarfile.open(fileobj=zs, mode="w|") as tar:
                mi = tarfile.TarInfo(".seed-meta.json"); mi.size = len(meta); tar.addfile(mi, io.BytesIO(meta))
                ti = tarfile.TarInfo("../evil.spv"); ti.size = 4; tar.addfile(ti, io.BytesIO(b"abcd"))
            with self.assertRaises(ValueError):
                portable_support.unpack_shader_seed(evil_dir)
            self.assertFalse((evil_dir / "dump/evil.spv").exists())

            # symlink entry must be rejected
            link_seed = evil_dir / portable_support.SHADER_SEED_REL
            with link_seed.open("wb") as raw, core._open_zstd_writer(raw) as zs, tarfile.open(fileobj=zs, mode="w|") as tar:
                mi = tarfile.TarInfo(".seed-meta.json"); mi.size = len(meta); tar.addfile(mi, io.BytesIO(meta))
                ti = tarfile.TarInfo("g1002.01100600" + key + ".spv")
                ti.type = tarfile.SYMTYPE; ti.linkname = "target"
                tar.addfile(ti)
            with self.assertRaises(ValueError):
                portable_support.unpack_shader_seed(evil_dir)

    def test_hybrid_archive_stores_incompressible_and_deflates_others(self):
        import zipfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "Lite-test"
            files = {
                "dump/modules/base-01006a800016e000.nca": b"NCA" * 64,
                "dump/modules/romfs_patch.bin": b"PATCH" * 64,
                "dump/shadercache/seed.tar.zst": b"ZSTD" * 64,
                "build/ssbu_game.dll": b"DLLDATA" * 128,
                "README.txt": b"hello opensmash " * 64,
            }
            for rel, content in files.items():
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            archive = core.archive_package(root, log=lambda *_: None)
            self.assertTrue(archive.is_file())
            with zipfile.ZipFile(archive, "r") as zf:
                for rel, content in files.items():
                    arcname = f"{root.name}/{rel}"
                    info = zf.getinfo(arcname)
                    want = (zipfile.ZIP_STORED
                            if rel.endswith((".nca", "romfs_patch.bin", ".zst"))
                            else zipfile.ZIP_DEFLATED)
                    self.assertEqual(info.compress_type, want, rel)
                    self.assertEqual(zf.read(arcname), content, rel)

    @unittest.skipUnless(os.name == "nt", "Windows runtime")
    def test_native_match_index_and_frame_policy(self):
        import cc
        if not shutil.which(cc.CLANG):
            self.skipTest("clang-cl required")
        d3d = (ROOT / "runtime/gpu_d3d11.c").read_text(encoding="utf-8")
        backend = (ROOT / "runtime/gpu_backend.c").read_text(encoding="utf-8")
        code = r"""
#define _CRT_SECURE_NO_WARNINGS
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gpu_wait_budget.h"
typedef uint64_t u64;
typedef uint32_t u32;
typedef long LONG;
#define InterlockedExchange(p, val) (*(p) = (val))
static int fps, complete;
static u64 tick;
static volatile LONG state;
static u64 rt_clock_ns(void) { return tick; }
static int display_frame_rate(void) { return fps; }
static int display_shader_complete(void) { return complete; }
static void SwitchToThread(void) { tick += 1000; if (complete) state = 1; }
"""
        code += d3d[d3d.index("typedef struct MatchProgram"):d3d.index("/* One game's thread submits")]
        code += backend[backend.index("void gfx_shader_wait("):backend.index("static const GfxBackend D3D11")]
        code += r"""
int main(void) {
    match_index();
    if (!match_count || gfx_match_wait_seconds() != 2.0) return 1;
    printf("%ld\n", match_count);
    fps = 60;
    gfx_shader_wait(&state, 1);
    gfx_shader_wait(&state, 1);
    if (tick != 1500000) return 2;
    fps = 120;
    gfx_shader_wait(&state, 2);
    if (tick != 2250000) return 3;
    complete = 1;
    gfx_shader_wait(&state, 2);
    if (state != 1) return 4;
    state = 2;
    gfx_shader_wait(&state, 2);
    if (state != 2) return 5;
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp, "test.c"), Path(tmp, "test.exe")
            src.write_text(code)
            subprocess.run([cc.CLANG, "/nologo", *cc.LINK_FLAGS, "/I", ROOT / "runtime",
                            src, "/Fe" + str(exe), "/link", *cc.LINK_OPTIONS], cwd=tmp, check=True)
            env = {k: v for k, v in os.environ.items() if not k.startswith("SSBU_")}
            run = subprocess.run([exe], cwd=ROOT, env=env, check=True, capture_output=True, text=True, timeout=10)
            groups = (ROOT / "media/vulkan_pipelines.groups").read_text().splitlines()
            data = (ROOT / "media/vulkan_pipelines.warm").read_bytes()
            stride = struct.unpack_from("<I", data, 8)[0]
            graphics = {struct.unpack_from("<I", data, i + 4)[0] for i in range(32, len(data), stride)
                        if struct.unpack_from("<I", data, i)[0] == 1}
            expected = sum(int(key, 16) in graphics for line in groups if line.startswith(("fighter ", "stage "))
                           for key in line.split()[2:])
            self.assertEqual(int(run.stdout), expected)
