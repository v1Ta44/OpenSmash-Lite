"""M2-B removes ecosystem screens while keeping offline and online launch paths intact."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent


class M2BCleanupTests(unittest.TestCase):
    def test_fresh_install_defaults_to_offline(self):
        core = (ROOT / "OpenSmash.Core/OnlineSettings.cs").read_text(encoding="utf-8")
        launcher = (ROOT / "OpenSmash.Launcher/SettingDefaults.cs").read_text(encoding="utf-8")
        self.assertIn('lines.Add("off")', core)
        self.assertIn('("online_server.txt", "", "", "off")', launcher)

    def test_removed_ecosystem_screens_are_not_shipped(self):
        for relative in (
            "OpenSmash.Avalonia/CommunityFeed.cs",
            "OpenSmash.Avalonia/DiscordAccount.cs",
            "OpenSmash.Avalonia/DiscordPresence.cs",
            "OpenSmash.Avalonia/MainWindow.Discord.cs",
            "OpenSmash.Avalonia/Visuals/CommunityArtwork.cs",
            "OpenSmash.Avalonia/Visuals/CompetitiveArtwork.cs",
            "OpenSmash.Launcher/CommunityFeed.cs",
            "OpenSmash.Launcher/DiscordAccount.cs",
            "OpenSmash.Launcher/DiscordPresence.cs",
            "OpenSmash.Launcher/LauncherForm.Community.cs",
            "OpenSmash.Launcher/LauncherForm.Competitive.cs",
            "OpenSmash.Launcher/LauncherForm.Discord.cs",
            "OpenSmash.Core/CommunityPoll.cs",
            "OpenSmash.Core/OnlineCount.cs",
            "OpenSmash.Core/RankedBoard.cs",
            "OpenSmash.Core/StandaloneMode.cs",
        ):
            self.assertFalse((ROOT / relative).exists(), relative)

    def test_startup_has_no_social_or_forced_update_checks(self):
        launcher = (ROOT / "OpenSmash.Launcher/LauncherForm.cs").read_text(encoding="utf-8")
        avalonia = (ROOT / "OpenSmash.Avalonia/MainWindow.cs").read_text(encoding="utf-8")
        for removed in ("CheckUpdatesAtBootAsync", "DiscordInit()", "CommunityInit()", "ArenaInit()"):
            self.assertNotIn(removed, launcher)
        for removed in ("CheckForUpdatesAtBootAsync", "DiscordInit()", "CommunityInit()", "ArenaInit()"):
            self.assertNotIn(removed, avalonia)
        self.assertNotIn("SSBU_STANDALONE_ECOSYSTEM", launcher + avalonia)

    def test_region_yuzu_mods_and_manual_updates_remain(self):
        for relative in (
            "OpenSmash.Avalonia/MainWindow.Region.cs",
            "OpenSmash.Launcher/LauncherForm.Region.cs",
            "OpenSmash.Core/OnlineSettings.cs",
            "OpenSmash.Core/YuzuRoom.cs",
            "tools/mods.py",
            "tools/skyline.py",
            "tools/lite_presets.py",
            "OpenSmash.Core/LiteModPresets.cs",
        ):
            self.assertTrue((ROOT / relative).is_file(), relative)
        launcher = (ROOT / "OpenSmash.Launcher/LauncherForm.cs").read_text(encoding="utf-8")
        self.assertIn('CheckForUpdatesAsync(false)', launcher)
        self.assertIn("ENABLE TRAINING", (ROOT / "OpenSmash.Launcher/LauncherForm.Paint.cs").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
