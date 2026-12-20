"""Standalone mode defaults must remain offline and avoid background ecosystem calls."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent


class StandaloneDefaultsTests(unittest.TestCase):
    def test_fresh_online_configuration_is_offline(self):
        core = (ROOT / "OpenSmash.Core" / "OnlineSettings.cs").read_text(encoding="utf-8")
        defaults = (ROOT / "OpenSmash.Launcher" / "SettingDefaults.cs").read_text(encoding="utf-8")
        self.assertIn('lines.Add("off")', core)
        self.assertIn('("online_server.txt", "", "", "off")', defaults)

    def test_ecosystem_services_require_explicit_opt_in(self):
        mode = (ROOT / "OpenSmash.Core" / "StandaloneMode.cs").read_text(encoding="utf-8")
        self.assertIn('GetEnvironmentVariable("SSBU_STANDALONE_ECOSYSTEM")', mode)
        self.assertIn('), "1", StringComparison.Ordinal)', mode)
        for relative, marker in (
            ("OpenSmash.Avalonia/Updates.cs", "if(!StandaloneMode.EcosystemEnabled)return;"),
            ("OpenSmash.Avalonia/MainWindow.Discord.cs", "if(!StandaloneMode.EcosystemEnabled)return;"),
            ("OpenSmash.Launcher/LauncherForm.Discord.cs", "if (!OpenSmash.Core.StandaloneMode.EcosystemEnabled) return;"),
            ("OpenSmash.Launcher/LauncherForm.cs", "if (!OpenSmash.Core.StandaloneMode.EcosystemEnabled) return;"),
        ):
            self.assertIn(marker, (ROOT / relative).read_text(encoding="utf-8"), relative)
        for relative in ("runtime/net_discord.c", "runtime/macos/discord.c"):
            source = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIn('getenv("SSBU_STANDALONE_ECOSYSTEM")', source, relative)
            self.assertIn('strcmp(standalone, "1") != 0', source, relative)

    def test_yuzu_and_local_network_choices_remain_available(self):
        defaults = (ROOT / "OpenSmash.Launcher" / "SettingDefaults.cs").read_text(encoding="utf-8")
        self.assertIn('"lan", OpenSmash.Core.OnlineSettings.Yuzu, "offline"', defaults)
        yuzu = (ROOT / "OpenSmash.Core" / "YuzuRoom.cs").read_text(encoding="utf-8")
        self.assertIn('"SSBU_NET_BACKEND"] = "yuzu"', yuzu)


if __name__ == "__main__":
    unittest.main()
