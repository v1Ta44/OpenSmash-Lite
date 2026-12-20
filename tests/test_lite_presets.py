"""Offline fixtures only. No player mod, game dump or network required."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from test_plugin_untouched import nro
import lite_presets as lite
import mods
import skyline
import std_plugins


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Presets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tree = mods.Tree(tmp.name)
        self.folder = self.root / "local"
        self.folder.mkdir()
        self.zip = self.root / "training.zip"
        self.files = {name: nro(Path(name).stem[3:].encode(), bytes([idx]) * 16)
                      for idx, name in enumerate(lite.FILES, 1)}
        with zipfile.ZipFile(self.zip, "w") as archive:
            for name, data in self.files.items():
                archive.writestr(lite.PREFIX + name, data)
                (self.folder / name).write_bytes(data)
        self.enterContext(mock.patch.dict(os.environ, OPENSMASH_ALLOW_MOD_RELINK="0"))
        self.enterContext(mock.patch.object(lite, "SHA256", sha(self.zip.read_bytes())))
        self.enterContext(mock.patch.object(lite, "FILES", {n: sha(d) for n, d in self.files.items()}))
        pin = list(std_plugins.PLUGINS[lite.NRO])
        pin[3] = lite.FILES[lite.NRO]
        self.enterContext(mock.patch.dict(std_plugins.PLUGINS, {lite.NRO: tuple(pin)}))
        self.enterContext(mock.patch.object(skyline, "generate"))
        self.cache = self.enterContext(mock.patch.object(skyline, "cache_mod_plugins"))
        self.enterContext(mock.patch.object(skyline, "link_commands", side_effect=AssertionError("game link")))
        self.enterContext(mock.patch.object(skyline, "probe", side_effect=AssertionError("game launch")))
        self.download = self.enterContext(mock.patch.object(std_plugins, "download", side_effect=AssertionError("network")))

    def run_action(self, action, **kwargs):
        return lite.command(self.root, action, "training", **kwargs)

    def test_zip_enable_disable_returns_to_vanilla(self):
        self.assertFalse(self.run_action("status")["installed"])
        on = self.run_action("enable", from_zip=self.zip)
        self.assertTrue(on["enabled"] and on["verified"])
        self.assertEqual(on["plugins"], ["nro_hook", "param_hook", "training_modpack"])
        self.cache.assert_called_once()
        self.assertEqual(self.run_action("disable")["plugins"], [])
        self.assertFalse(self.run_action("status")["enabled"])
        self.assertTrue(self.run_action("enable")["enabled"])
        self.download.assert_not_called()

    def test_prepare_training_builds_without_changing_disabled_switch(self):
        result = self.run_action("prepare", from_zip=self.zip)
        self.assertTrue(result["verified"])
        self.assertFalse(result["enabled"])
        self.cache.assert_called_once()
        self.assertEqual(self.run_action("status")["plugins"], [])

    def test_reject_zip_and_directory_tampering(self):
        self.zip.write_bytes(self.zip.read_bytes() + b"x")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.run_action("enable", from_zip=self.zip)
        (self.folder / lite.PARAM).write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, lite.PARAM):
            self.run_action("enable", from_dir=self.folder)
        self.assertFalse(self.run_action("status")["installed"])

    def test_auto_existing_checked_every_time(self):
        lite.install(self.root, from_dir=self.folder)
        path = self.root / "mods" / lite.NAME / lite.PREFIX / lite.TRAINING
        path.write_bytes(b"changed")
        self.assertFalse(self.run_action("status")["verified"])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.run_action("enable")
        self.assertFalse(self.run_action("status")["enabled"])

    def test_preserve_other_mod_and_shared_provider(self):
        shared = self.root / "skyline/plugins"
        shared.mkdir(parents=True)
        (shared / lite.NRO).write_bytes(self.files[lite.NRO])
        (shared / "libparam_config.nro").write_bytes(b"never load")
        other = self.root / "mods/Other"
        other.mkdir(parents=True)
        (other / "plugin.nro").write_bytes(nro(b"other"))
        for name in (lite.PARAM, lite.NRO, "libparam_config.nro", "libone_slot_eff.nro"):
            (other / name).write_bytes(b"old bundled copy")
        state = self.tree.load()
        state["mods"]["Other"].update(enabled=True, title="keep me")
        self.tree.save(state)
        self.assertEqual(self.run_action("enable", from_dir=self.folder)["plugins"],
                         ["nro_hook", "param_hook", "other", "training_modpack"])
        sky = self.root / "dump/skyline"
        (sky / "hooks.txt").write_text("main abc4 inline\n")
        (sky / "plugin_dlls.txt").write_text("build/plugins/other.dll\nbuild/plugins/training_modpack.dll\n")
        off = self.run_action("disable")
        self.assertEqual(off["plugins"], ["nro_hook", "other"])
        self.assertEqual(off["dlls"], ["build/plugins/other.dll"])
        self.assertEqual(self.tree.load()["mods"]["Other"], state["mods"]["Other"])

    def test_official_fetch_and_rollback_on_failure(self):
        self.download.side_effect = None
        self.download.return_value = self.zip.read_bytes()
        self.cache.side_effect = RuntimeError("failed to compile")
        with self.assertRaisesRegex(RuntimeError, "failed to compile"):
            self.run_action("enable")
        self.download.assert_called_once_with(lite.URL)
        state = self.run_action("status")
        self.assertFalse(state["enabled"])
        self.assertEqual(state["plugins"], [])

    def test_core_skips_native_reuses_verified_files(self):
        native = "libparam_config.nro"
        with mock.patch.dict(std_plugins.PLUGINS, {n: std_plugins.PLUGINS[n] for n in (lite.NRO, native)}, clear=True):
            self.download.side_effect = None
            self.download.return_value = self.files[lite.NRO]
            for _ in range(2):
                result = lite.command(self.root, "prepare", "core")
            self.assertEqual([r["status"] for r in result["core"]], ["verified", "native"])
            self.download.assert_called_once()
            self.assertEqual(self.cache.call_count, 2)
            self.assertFalse((self.root / "skyline/plugins" / native).exists())

    def test_target_search_requires_unique_aligned_matches(self):
        with mock.patch.object(lite, "NEEDLES", {"STALE": (0, 4), "SSS_TRAINING": (4, 4)}):
            data = b"abcdefgh"
            result = lite.match_targets(b"____" + data, data)
            self.assertEqual(result["hooks.txt"], [("main", 4, "inline")])
            self.assertEqual(result["patches.txt"], [("main", 8, "68676665", "d503201f")])
            with self.assertRaisesRegex(skyline.RelinkRequired, "0x4.*0x8"):
                skyline.guard(self.root, extra=result)
            for text in (data + data, b"x" + data, b"missing"):
                with self.assertRaisesRegex(ValueError, "unique aligned"):
                    lite.match_targets(text, data)
