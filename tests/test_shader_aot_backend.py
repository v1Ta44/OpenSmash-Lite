"""Exercise the Windows preflight, seed unpack, discovery queue and markers without needing a specific GPU."""
from collections import Counter
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import shader_aot as S
from tools.packager import core, portable_support, release

PLAIN = "g1002.01100600"
AMD = "g1052.01100600"
KEY = S.parse_key_line("vs 1234567890abcdef")
SPV = struct.pack("<5I", 0x07230203, 0x10000, 0, 1, 0)


def vk(vendor):
    return S.parse_backend(f"[gfx] Vulkan device vendor={vendor} device=1234 driver=567 name=Test GPU\n"
                           f"[gfx] Vulkan exact-f16={int(vendor == '1002')}\n"
                           "[gfx] shader-backend requested=auto selected=vulkan reason=Vulkan device ready", "auto")


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = self.root / "dump/shadercache"
        for d in (self.cache, self.root / "runtime", self.root / "config", self.root / "build"):
            d.mkdir(parents=True)
        shutil.copy(ROOT / "runtime/gpu_shader_cache.h", self.root / "runtime")
        self.ini = self.root / "config/display.ini"
        self.ini.write_text("renderer = auto\n")
        self.marker = self.cache / "complete.txt"
        self.enterContext(mock.patch.dict(os.environ, {k: "" for k in os.environ if k.startswith("SSBU_")}))
        self.enterContext(mock.patch("builtins.print"))
        for name, value in dict(ROOT=str(self.root), LINUX=False, SPIRV=None, PREP=None).items():
            self.enterContext(mock.patch.object(S, name, value))
        self.cards = {"adapter": ["GPU", "PCI", "driver1"]}
        self.patch("display_drivers", return_value=self.cards)
        self.probe = self.patch("probe_backend", return_value=vk("10de"))
        self.patch("spirv_expected", side_effect=lambda root, exact: AMD if exact else PLAIN)
        self.patch("spirv_names", side_effect=lambda exe: AMD if os.getenv("SSBU_EXACT_F16") == "1" else PLAIN)
        self.patch("build_tool")
        self.enterContext(mock.patch.object(S.A, "Arc"))
        self.patch("find_programs", return_value=([(0, b"abc", set())], 0))
        self.discovery = self.patch("discover", return_value=([KEY], 0))
        self.warm = self.patch("pipeline_warm")
        self.d3d_warm = self.patch("start_driver_warm")
        self.worker = self.patch("serve", side_effect=self.compile)
        self.args = SimpleNamespace(if_needed=True, dry=False, by_game=False, parts=False, jobs=1,
                                    priority="low", no_warm=False, rewarm=False)
        self.commands = []

    def patch(self, name, **kwargs):
        return self.enterContext(mock.patch.object(S, name, **kwargs))

    def compile(self, exe, pack, cache, todo, *args, **kwargs):
        self.assertEqual(todo, [KEY])
        self.assertIs(kwargs["paused"], S.game_running)
        if "popen" in kwargs:
            with mock.patch.object(S.subprocess, "Popen") as start:
                kwargs["popen"]()
            command = start.call_args.args[0]
            self.assertIn("--spirv-only", command)
            self.commands.append(S.SPIRV)
            (self.cache / S.spirv_file_name(KEY, S.SPIRV)).write_bytes(SPV)
        else:
            self.assertIsNone(S.SPIRV)
            self.commands.append("dxbc")
            (self.cache / S.cache_file_name(KEY, 1002)).write_bytes(b"DXBC")
        return Counter(compiled=1)

    def prepare(self):
        self.assertEqual(S.prepare(self.args, str(self.root), str(self.cache), time.time()), 0)

    def seed(self, tag):
        file = self.root / S.spirv_file_name(KEY, tag)
        file.write_bytes(SPV)
        core._write_shader_seed([file], self.root / portable_support.SHADER_SEED_REL, log=lambda *_: None)
        for marker in ("complete.txt", S.VULKAN_READY, S.PIPELINE_DONE):
            (self.cache / marker).write_text("stale")
        self.assertEqual(portable_support.unpack_shader_seed(self.root)["unpacked"], 1)
        for marker in ("complete.txt", S.VULKAN_READY, S.PIPELINE_DONE):
            self.assertFalse((self.cache / marker).exists())

    def test_nvidia_seed_no_dxbc_or_compiler_and_warm_resume(self):
        self.seed(PLAIN)
        self.prepare()
        self.assertEqual(self.marker.read_text(), "version 10\nspirv " + PLAIN + "\n")
        self.warm.assert_called_once()
        self.assertTrue(S.shader_status(self.root)["ready"])
        self.prepare()
        self.discovery.assert_called_once()
        self.assertEqual(self.warm.call_count, 2)
        (self.cache / S.PIPELINE_DONE).write_text(S.pipeline_key(self.cache, self.root / "build/ssbu.exe", PLAIN))
        self.prepare()
        self.assertEqual(self.warm.call_count, 2)
        self.worker.assert_not_called()
        self.d3d_warm.assert_not_called()
        self.probe.assert_called_once()

    def test_intel_and_driver_change_reprobe(self):
        self.probe.return_value = vk("8086")
        self.seed(PLAIN)
        self.prepare()
        self.assertTrue(S.shader_status(self.root)["ready"])
        self.worker.assert_not_called()
        self.probe.assert_called_once()
        self.cards["adapter"][2] = "driver2"
        S.shader_status(self.root)
        self.cards["adapter"][1] = "other GPU"
        S.shader_status(self.root)
        self.assertEqual(self.probe.call_count, 3)

    def test_amd_only_compiles_exact_even_with_plain_marker_and_parts(self):
        self.probe.return_value = vk("1002")
        self.seed(PLAIN)
        self.marker.write_text(S.marker_text(10, PLAIN))
        self.assertFalse(S.shader_status(self.root)["ready"])
        self.args.parts = True
        self.prepare()
        self.assertEqual(os.environ["SSBU_EXACT_F16"], "1")
        self.assertEqual(self.commands, [AMD])
        self.assertTrue(S.vulkan_ready(self.cache, AMD))
        self.assertNotIn("dxbc", self.marker.read_text())
        self.d3d_warm.assert_not_called()

    def test_amd_seed_is_ready_without_workers(self):
        self.probe.return_value = vk("1002")
        self.seed(AMD)
        self.prepare()
        self.assertTrue(S.shader_status(self.root)["ready"])
        self.worker.assert_not_called()
        self.assertEqual(self.marker.read_text(), "version 10\nspirv " + AMD + "\n")

    def require_dxbc(self):
        self.marker.write_text(S.marker_text(10, PLAIN))
        S.write_vulkan_ready(self.cache, PLAIN)
        self.assertFalse(S.shader_status(self.root)["ready"])
        self.prepare()
        self.assertEqual(self.commands, ["dxbc"])
        self.assertIn("dxbc v1002\n", self.marker.read_text())
        self.assertTrue(S.shader_status(self.root)["ready"])
        self.warm.assert_not_called()
        self.prepare()
        self.worker.assert_called_once()

    def test_direct3d11_even_after_vulkan_then_back_to_auto(self):
        self.ini.write_text("renderer = direct3d11")
        self.require_dxbc()
        self.probe.assert_not_called()
        self.ini.write_text("renderer = auto")
        self.assertEqual(S.shader_status(self.root)["backend"], "vulkan")
        self.assertTrue(S.shader_status(self.root)["ready"])

    def test_warp(self):
        self.ini.write_text("renderer = auto\ngpu = warp")
        self.require_dxbc()
        self.probe.assert_not_called()

    def test_device_failure(self):
        self.probe.return_value = S.parse_backend(
            "[gfx] shader-backend requested=auto selected=direct3d11 reason=vkCreateDevice failed (-3)", "auto")
        self.require_dxbc()

    def test_no_driver_and_instance_failures(self):
        for why in ("no Vulkan loader", "vkCreateInstance failed (-9)", "unsupported GPU"):
            log = "[gfx] shader-backend requested=auto selected=direct3d11 reason=" + why
            result = S.parse_backend(log, "auto")
            self.assertEqual(result["backend"], "direct3d11")
            self.assertEqual(result["reason"], why)

    def test_real_fallback_overrides_cached_success_until_driver_changes(self):
        self.assertEqual(S.shader_status(self.root)["backend"], "vulkan")
        log = self.root / "build/play.log"
        log.write_text("[gfx] shader-backend requested=auto selected=direct3d11 reason=swap chain failed\n")
        self.require_dxbc()
        self.cards["adapter"][2] = "driver2"
        self.assertEqual(S.shader_status(self.root)["backend"], "vulkan")

    def test_old_auto_log_and_explicit_play_are_distinct(self):
        log = self.root / "build/play.log"
        log.write_text("[gfx] Direct3D 11 ready\n")
        self.assertEqual(S.shader_status(self.root)["backend"], "vulkan")
        log.write_text("[gfx] renderer = auto: no Vulkan loader. Direct3D 11 draws\n[gfx] Direct3D 11 ready\n")
        self.require_dxbc()

    def test_stale_play_log_predating_runtime_binaries_is_ignored(self):
        import json
        exe = self.root / "build/ssbu.exe"
        glsl = self.root / "build/ssbu_glslang.dll"
        log = self.root / "build/play.log"
        exe.write_bytes(b"exe")
        glsl.write_bytes(b"dll")
        log.write_text("[gfx] renderer = auto: no shader translator for Vulkan. Direct3D 11 draws\n")
        old_ns = 1_700_000_000_000_000_000
        new_ns = old_ns + 10_000_000_000
        os.utime(log, ns=(old_ns, old_ns))
        os.utime(exe, ns=(new_ns, new_ns))
        os.utime(glsl, ns=(new_ns, new_ns))
        status = S.shader_status(self.root)
        self.assertEqual(status["backend"], "vulkan")
        saved = json.loads((self.cache / "shader_backend.json").read_text(encoding="utf-8"))
        self.assertIsNone(saved["log"])
        os.utime(log, ns=(new_ns, new_ns))
        self.assertEqual(S.shader_status(self.root)["backend"], "direct3d11")

    def test_poisoned_cache_from_stale_log_self_heals(self):
        import json
        exe = self.root / "build/ssbu.exe"
        glsl = self.root / "build/ssbu_glslang.dll"
        exe.write_bytes(b"exe")
        glsl.write_bytes(b"dll")
        old_ns = 1_700_000_000_000_000_000
        new_ns = old_ns + 10_000_000_000
        os.utime(exe, ns=(old_ns, old_ns))
        os.utime(glsl, ns=(new_ns, new_ns))
        record = dict(
            inputs=S.backend_inputs(self.root, "auto", "auto"),
            log=[123, old_ns],
            result=dict(backend="direct3d11", exact=False, device={}, reason="last game fell back to Direct3D 11"),
        )
        path = self.cache / "shader_backend.json"
        path.write_text(json.dumps(record, indent=2), encoding="utf-8")
        status = S.shader_status(self.root)
        self.assertEqual(status["backend"], "vulkan")
        self.assertEqual(self.probe.call_count, 1)
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsNone(saved["log"])
        self.assertEqual(S.shader_status(self.root)["backend"], "vulkan")
        self.assertEqual(self.probe.call_count, 1)

    def test_stale_revision_and_library_do_not_match(self):
        self.marker.write_text("version 10\nspirv g1001.01100600\nspirv g1002.01110000\ndxbc v1001\n")
        self.assertFalse(S.shader_status(self.root)["ready"])
        self.ini.write_text("renderer = direct3d11")
        self.assertFalse(S.shader_status(self.root)["ready"])

    def test_device_loss_and_trial_records_invalidate_the_probe(self):
        self.cards["adapter"][1] = r"PCI\VEN_10DE&DEV_1234"
        S.shader_status(self.root)
        for file in ("vulkan_10de_1234.lost", "vulkan_auto_trial.txt"):
            (self.cache / file).write_text("driver 567" if file.endswith(".lost") else "strikes 2")
            S.shader_status(self.root)
        self.assertEqual(self.probe.call_count, 3)

    def test_compiler_failure_does_not_switch_to_fxc_or_publish_markers(self):
        self.worker.side_effect = None
        self.worker.return_value = Counter(failed=1)
        self.assertEqual(S.prepare(self.args, str(self.root), str(self.cache), time.time()), 1)
        self.worker.assert_called_once()
        self.assertIn("popen", self.worker.call_args.kwargs)
        self.assertFalse(S.shader_status(self.root)["ready"])
        self.warm.assert_not_called()
        self.d3d_warm.assert_not_called()

    def test_legacy_combined_marker_keeps_independent_dxbc(self):
        self.marker.write_text("version 10\ndxbc v1002\nspirv g1001.01100600\n")
        self.assertTrue(S.forget_stale_marker(self.root, PLAIN))
        self.assertEqual(self.marker.read_text(), "version 10\ndxbc v1002\n")

    def test_local_markers_cannot_ship_in_private_package(self):
        for name in ("shader_backend.json", "complete.txt", S.VULKAN_READY, S.PIPELINE_DONE):
            plan = core.Plan(core.Options(self.root, self.root / "out"))
            core.generated(plan, "dump/shadercache/" + name, "local")
            with self.assertRaises(core.PackError):
                core.audit_privacy(plan)

    def test_hot_update_includes_preflight_but_no_cache_or_private_tool(self):
        self.assertIn("tools/shader_aot.py", release.SCRIPTS)
        release.audit_file("tools/shader_aot.py", (ROOT / "tools/shader_aot.py").read_bytes())
        for name in ("dump/shadercache/shader_backend.json", "build/shaderaot.exe"):
            with self.assertRaises(ValueError):
                release.audit_file(name, b"data")
