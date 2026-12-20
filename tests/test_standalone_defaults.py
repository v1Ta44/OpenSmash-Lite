"""Lite defaults and preserved online/Mod paths."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent


class StandaloneDefaultsTests(unittest.TestCase):
    def test_fresh_online_configuration_is_offline(self):
        core = (ROOT / "OpenSmash.Core" / "OnlineSettings.cs").read_text(encoding="utf-8")
        defaults = (ROOT / "OpenSmash.Launcher" / "SettingDefaults.cs").read_text(encoding="utf-8")
        self.assertIn('lines.Add("off")', core)
        self.assertIn('("online_server.txt", "", "", "off")', defaults)

    def test_removed_discord_runtime_is_not_in_build_startup(self):
        for relative in ("runtime/net_discord.c", "runtime/net_discord.h", "runtime/net_discord_core.c",
                         "runtime/net_discord_core.h", "runtime/macos/discord.c", "tools/discord_fetch.py",
                         "tools/online_files.py"):
            self.assertFalse((ROOT / relative).exists(), relative)
        for relative in ("runtime/host.c", "runtime/hle_net.c", "tools/build_game.py", "tools/install_opensmash.ps1"):
            source = (ROOT / relative).read_text(encoding="utf-8").lower()
            self.assertNotIn("discord_start", source, relative)
            self.assertNotIn("discord_init", source, relative)
            self.assertNotIn("online_files.py", source, relative)

    def test_yuzu_and_local_network_choices_remain_available(self):
        defaults = (ROOT / "OpenSmash.Launcher" / "SettingDefaults.cs").read_text(encoding="utf-8")
        self.assertIn('"lan", OpenSmash.Core.OnlineSettings.Yuzu, "offline"', defaults)
        yuzu = (ROOT / "OpenSmash.Core" / "YuzuRoom.cs").read_text(encoding="utf-8")
        self.assertIn('"SSBU_NET_BACKEND"] = "yuzu"', yuzu)

    def test_m2a_mod_pipeline_remains(self):
        for relative in ("tools/mods.py", "tools/skyline.py", "tools/lite_presets.py",
                         "OpenSmash.Core/LiteModPresets.cs"):
            self.assertTrue((ROOT / relative).is_file(), relative)
        launcher = (ROOT / "OpenSmash.Launcher" / "LauncherForm.Paint.cs").read_text(encoding="utf-8")
        self.assertIn("ENABLE TRAINING", launcher)


if __name__ == "__main__":
    unittest.main()
