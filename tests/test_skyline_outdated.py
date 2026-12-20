"""Version detection must work without a launcher, network or real plugins."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import mods
import os_mods
import skyline
import std_plugins


class SmashlineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree = mods.Tree(tmp.name)
        folder = Path(std_plugins.folder(tmp.name))
        folder.mkdir(parents=True, exist_ok=True)
        self.plugin = folder / 'libsmashline_plugin.nro'
        for name, plugin in std_plugins.PLUGINS.items():
            if plugin[5] == 'runs' and name != self.plugin.name:
                (folder / name).write_bytes(b'fixture')

    def test_only_older_copy_needs_refresh(self):
        self.assertEqual(std_plugins.outdated(self.tree.root), [])
        self.plugin.write_bytes(b'NRO0 smashline 1.6.8 smashline_replace_status')
        self.assertEqual(std_plugins.outdated(self.tree.root), [self.plugin.name])
        with mock.patch.object(skyline, 'program', return_value=str(self.plugin)):
            self.assertIn('older release', skyline.game_link_reason(self.tree.root))
        with mock.patch.object(std_plugins, 'fetch') as fetch:
            os_mods.fetch_plugins(self.tree, False, print)
            fetch.assert_called_once_with(self.tree.root, self.plugin.name, print)
            self.plugin.write_bytes(b'NRO0 smashline_replace_fighter_vtable')
            self.assertEqual(std_plugins.outdated(self.tree.root), [])
            os_mods.fetch_plugins(self.tree, False, print)
            self.assertEqual(fetch.call_count, 1)

    def test_download_failure_keeps_old_copy(self):
        self.plugin.write_bytes(b'NRO0 old')
        with mock.patch.object(std_plugins, 'download', side_effect=OSError('no network')):
            with self.assertRaisesRegex(mods.Error, 'libsmashline_plugin.nro 2.0.0.*no network'):
                os_mods.fetch_plugins(self.tree, False, print)
        self.assertEqual(self.plugin.read_bytes(), b'NRO0 old')
