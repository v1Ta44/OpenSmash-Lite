"""Real list/placement/cache code on a synthetic tree, with no game inputs."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from test_plugin_untouched import nro
import mods
import skyline


class Pipeline(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tree = mods.Tree(temp.name)
        self.sky = self.root / "dump/skyline"
        self.sky.mkdir(parents=True)
        self.enterContext(mock.patch.dict(os.environ, OPENSMASH_ALLOW_MOD_RELINK="0"))
        self.enterContext(mock.patch.object(skyline, "link_commands", side_effect=AssertionError("game link")))
        self.enterContext(mock.patch.object(skyline, "recomp_stream", side_effect=AssertionError("codegen")))
        self.enterContext(mock.patch.object(skyline, "recomp", side_effect=AssertionError("image")))

    def put(self, path, data=b"x"):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return f

    def switch(self, on):
        state = self.tree.load()
        state["mods"]["Example"]["enabled"] = on
        self.tree.save(state)

    def test_asset_apply_with_standard_plugins_never_generates(self):
        self.put("dump/modules/romfs.cfg", b"layered\n")
        self.put("skyline/plugins/libarcropolis.nro")
        for rel in ("fighter/mario/c08/a.prc", "fighter/a.prcxml", "fighter/a.prcx", "ui/a.xmsbt",
                    "ui/a.nutexb", "stage/a.numdlb", "sound/a.nus3audio"):
            self.put("mods/Example/" + rel)
        self.switch(True)
        for func in ("characters_mod", "hide_shadowed_sources", "select_screen_arcropolis", "missing_shares"):
            self.enterContext(mock.patch.object(mods, func))
        with mock.patch.object(skyline, "generate", side_effect=AssertionError), \
             mock.patch("subprocess.run", side_effect=AssertionError), mock.patch("subprocess.Popen", side_effect=AssertionError):
            self.assertEqual(mods.apply(self.tree)["mods"], ["Example"])
        self.assertEqual((self.sky / "mods.txt").read_text().strip(), "Example")

    def test_observed_missing_hooks_block_before_codegen(self):
        self.put("dump/skyline/hooks.txt", b"main abc0\nmain abc4 inline\n")
        self.put("dump/skyline/patches.txt", b"main abc8 00000001 00000002 example\n")
        with self.assertRaisesRegex(skyline.RelinkRequired, "abc0.*abc4.*abc8.*--allow-relink"):
            skyline.prepare(str(self.root), 1)
        with self.assertRaisesRegex(skyline.RelinkRequired, "abc0"):
            skyline.build(str(self.root), 1)
        with mock.patch.dict(os.environ, OPENSMASH_ALLOW_MOD_RELINK="1"):
            skyline.guard(self.root)
        skyline.guard(self.root, allow_relink=True)

    def portable(self):
        self.put("portable-manifest.json", b"{}")
        self.put("build/ssbu.exe")
        self.put("build/ssbu_game.dll")
        with self.put("dump/modules/main.reloc.bin").open("wb") as f:
            f.truncate(0x1400000)

    def test_portable_observed_function_hooks_survive_repeated_prepare(self):
        self.portable()
        hooks = b"main 139ae60\nmain 139b550\nmain bca0\n"
        path = self.put("dump/skyline/hooks.txt", hooks)
        self.put("mods/Example/plugin.nro", nro())
        mods.check_code(self.tree, str(self.root / "mods/Example"))
        # Even after turning the mod off, its persisted targets are present.
        for _ in range(2):
            skyline.prepare(str(self.root), 1)
            self.assertTrue(path.read_bytes().startswith(hooks))
        self.assertEqual(skyline.missing_targets(self.root, include_seed=True), [])
        with self.assertRaisesRegex(skyline.RelinkRequired, "139ae60"):
            skyline.guard(self.root, extra={"hooks.txt": [("main", 0x139ae60)]})
        with self.assertRaisesRegex(skyline.RelinkRequired, "independent"):
            skyline.guard(self.root, reason="independent build prerequisite")

    def test_portable_does_not_promote_inline_patch_or_invalid_targets(self):
        self.portable()
        self.put("dump/skyline/hooks.txt", b"main bca0\nmain bca0 inline\nmain bca1\n"
                 b"main 1400000\nmain -4\nunknown bca0\n")
        self.put("dump/skyline/patches.txt", b"main bca0 00000001 00000002 example\n")
        self.assertCountEqual(skyline.missing_targets(self.root), [
            "inline main+0xbca0", "hook main+0xbca1", "hook main+0x1400000",
            "hook main+0x-4", "hook unknown+0xbca0", "patch main+0xbca0 00000001->00000002"])
        with self.assertRaisesRegex(skyline.RelinkRequired, "inline.*patch"):
            skyline.prepare(str(self.root), 1)

    def test_portable_requires_split_game_and_module_image_without_generated_table(self):
        self.portable()
        self.put("dump/skyline/hooks.txt", b"main bca0\n")
        for name in ("portable-manifest.json", "build/ssbu.exe", "build/ssbu_game.dll",
                     "dump/modules/main.reloc.bin"):
            path = self.root / name
            with self.subTest(name=name):
                tmp = path.rename(path.with_suffix(".held"))
                try:
                    with self.assertRaisesRegex(skyline.RelinkRequired, "bca0"):
                        skyline.guard(self.root)
                finally:
                    tmp.rename(path)
        self.put("build/main/g_module.c")
        with self.assertRaisesRegex(skyline.RelinkRequired, "bca0"):
            skyline.guard(self.root)

    def test_portable_nro_uses_registered_text_range(self):
        self.portable()
        image = bytearray(512)
        image[16:20] = b"NRO0"
        struct.pack_into("<II", image, 0x20, 0, 256)
        self.put("dump/modules/lua2cpp_test.reloc.bin", image)
        self.put("dump/skyline/hooks.txt", b"lua2cpp_test fc\nlua2cpp_test 100\n")
        self.assertEqual(len(skyline.missing_targets(self.root)), 2)
        self.put("dump/nro/bases.txt", b"lua2cpp_test 7200000000 7200000200 TEST\n")
        self.assertEqual(skyline.missing_targets(self.root), ["hook lua2cpp_test+0x100"])
        self.put("dump/modules/lua2cpp_test.reloc.bin", b"bad image")
        self.assertEqual(len(skyline.missing_targets(self.root)), 2)

    def test_existing_build_can_cover_non_seed_targets(self):
        self.put("dump/skyline/hooks.txt", b"main abc0\nmain abc4 inline\n")
        self.put("build/main/g_module.c", b"GuestFn f_710000abc0_orig;")
        self.assertEqual(skyline.missing_targets(self.root), ["inline main+0xabc4"])
        self.put("build/main/inline_hooks.txt", b"abc4\n")
        self.assertEqual(skyline.missing_targets(self.root), [])

    def test_existing_build_can_cover_native_forwarder_hooks(self):
        self.put("dump/skyline/hooks.txt", b"main abc0\nsdk abc0\n")
        self.put("build/main/g_module.c")
        self.put("build/sdk/g_module.c")
        self.put("build/main/g0000.c", b"void f_710000abc0(Cpu *c) { hle_wrap_710000abc0(c); }\n")
        self.put("build/sdk/g0000.c", b"void f_710900abc0(Cpu *c) { hle_native(c); }\n")
        self.assertEqual(skyline.missing_targets(self.root), [])

    def test_install_and_enable_check_before_state_changes(self):
        self.put("dump/skyline/hooks.txt", b"main abc0\n")
        self.put("pack/plugin.nro", nro())
        with self.assertRaisesRegex(mods.Error, "abc0"):
            mods.install(self.tree, str(self.root / "pack"))
        self.put("mods/Example/plugin.nro", nro())
        with mock.patch.object(sys, "argv", ["mods.py", "enable", "Example", "--tree", str(self.root)]):
            self.assertEqual(mods.main(), 1)
        self.assertFalse(self.tree.load()["mods"]["Example"]["enabled"])

    @unittest.skipUnless(os.name == "nt", "Windows plugin DLLs")
    def test_cached_toggle_remove_and_invalidation(self):
        import recomp
        exe = self.put("build/ssbu.exe")
        lib = self.put("build/ssbu_game.dll")
        self.portable()
        self.put("dump/skyline/hooks.txt", b"main 139ae60\nmain 139b550\n")
        original = [(f.stat().st_mtime_ns, f.read_bytes()) for f in (exe, lib)]
        src = self.put("mods/Example/plugin.nro", nro(b"example"))
        self.switch(True)
        p = skyline.Paths(self.root)
        Path(p.nro).mkdir()
        key, name = skyline.module_of(p, str(src), {})
        self.put("build/nro/example/manifest.tsv")
        self.put("build/nro/example/g_module.c")
        self.put("dump/modules/example.reloc.bin")
        self.put("build/nro/example/translation.sha256", skyline.translation_key(p, name, False).encode())
        self.put("build/plugins/example.dll")
        self.put("build/plugins/example.dll.sha256", skyline.dll_key(self.root, name).encode())
        self.enterContext(mock.patch.object(recomp, "compile_dir", side_effect=AssertionError("compile")))
        for on in (True, False, True, None):
            if on is None:
                mods.remove_folder(str(src.parent))
            else:
                self.switch(on)
            mods.sync_plugins(self.tree, lambda _: None)
            self.assertEqual((self.sky / "plugins.txt").read_text().split(), [name] if on else [])
            self.assertEqual((self.sky / "plugin_dlls.txt").read_text().split(), ["build/plugins/example.dll"] if on else [])
        self.assertEqual(original, [(f.stat().st_mtime_ns, f.read_bytes()) for f in (exe, lib)])
        self.assertTrue(skyline.dll_current(self.root, name))
        with mock.patch.object(skyline, "_BIND", "abi changed"):
            self.assertFalse(skyline.dll_current(self.root, name))
        with mock.patch("game_version.main_build_id", return_value="other"):
            self.assertFalse(skyline.dll_current(self.root, name))
        placed = Path(p.nro, "example.nro")
        placed.write_bytes(placed.read_bytes() + b"changed")
        self.assertFalse(skyline.dll_current(self.root, name))
