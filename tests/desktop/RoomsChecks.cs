// Integrated yuzu room settings and launch tests for OpenSmash.Avalonia (replaces standalone RoomsArtwork/Advanced tab).
using System.Reflection;
using OpenSmash;
using OpenSmash.Core;

static class RoomsChecks
{
    static void Check(bool ok, string message) { if (!ok) throw new Exception(message); Console.WriteLine("PASS " + message); }

    public static void Run(string temporary)
    {
        string repo = Path.Combine(temporary, "rooms");
        Directory.CreateDirectory(Path.Combine(repo, "tools"));
        Directory.CreateDirectory(Path.Combine(repo, "runtime"));
        Directory.CreateDirectory(Path.Combine(repo, "config"));
        File.WriteAllText(Path.Combine(repo, "config", "version.ini"), "version = 1\n");
        File.WriteAllText(Path.Combine(repo, "tools", "os_mods.py"), "");

        var settings = new YuzuRoomSettings { Server = "room.example:24872", Nickname = "TestGuest" };
        Check(settings.Validate() == null, "valid room settings");
        Check(settings.Validate(new string('密', 43)) != null, "room password UTF-8 byte limit");
        Check(settings.Validate("x\0y") != null, "null room password rejected");
        foreach (string server in new[] { "", "bad host", "room:0", "room:65536", "room:abc", "-bad\nargument" })
        {
            settings.Server = server;
            Check(settings.Validate() != null, "invalid room server " + server.Replace('\n', ' '));
        }
        settings.Server = "room.example:24872";
        settings.Save(repo);
        Check(YuzuRoomSettings.Load(repo).Server == settings.Server && YuzuRoomSettings.Load(repo).Profile == "eden", "room settings round trip");
        Check(!File.ReadAllText(YuzuRoomSettings.ConfigPath(repo)).Contains("password", StringComparison.OrdinalIgnoreCase), "room configuration has no password property");

        // Verify GameLaunch applies command.Environment AFTER clearing inherited SSBU_* vars.
        string fixture = typeof(App).Assembly.Location.Replace("OpenSmash.Avalonia.dll", "OpenSmash.Tests.dll");
        string logPath = Path.Combine(repo, "yuzu-env-launch.log");
        string marker = Path.Combine(repo, "yuzu-launch-marker");
        Environment.SetEnvironmentVariable("SSBU_NET_BACKEND", "stale");
        Environment.SetEnvironmentVariable("SSBU_YUZU_TOKEN", "stale-token");
        try
        {
            var env = settings.BuildGameEnvironment("launch-secret");
            File.WriteAllText(marker + ".release", "");
            int exit = Task.Run(() => GameLaunch.Monitor(
                new Command("dotnet", [fixture, "--game-launch-fixture", marker, "yuzu-arg"], repo) { Environment = env },
                logPath, () => { })).GetAwaiter().GetResult();
            Check(exit == 0, "fixture launch with yuzu environment succeeded");
            string log = File.ReadAllText(logPath);
            Check(log.Contains("yuzu-arg") && log.Contains("RENDERER=cleared"), "explicit game env applied while stale SSBU_* cleared");
        }
        finally
        {
            Environment.SetEnvironmentVariable("SSBU_NET_BACKEND", null);
            Environment.SetEnvironmentVariable("SSBU_YUZU_TOKEN", null);
        }

        // Verify integrated Settings > Online > Lobby = yuzu (and removal of Advanced tab).
        var window = new MainWindow([], repo, enableBackgroundActions: false);
        var surface = window.Surface;
        var type = typeof(OpenSmash.Visuals.ClassicSurface);
        const BindingFlags flags = BindingFlags.Instance | BindingFlags.NonPublic;
        var tabs = (Array)type.GetField("_settingsTabs", flags)!.GetValue(surface)!;
        string last = (string)tabs.GetValue(tabs.Length - 1)!.GetType().GetField("Name")!.GetValue(tabs.GetValue(tabs.Length - 1))!;
        Check(last != "Advanced", "standalone Advanced tab removed");

        if (!OperatingSystem.IsWindows())
        {
            window.Close();
            return;
        }

        surface.Navigate("settings");
        surface.ChangeSetting("lobby", OnlineSettings.Yuzu);
        Check(surface.IsYuzuLobby, "Online Lobby switches into Yuzu room mode");
        surface.ChangeSetting("yuzu_server", "");
        Check(surface.ValidateSettingsForPlay(), "empty yuzu server allowed at Play for in-game connection panel");
        surface.ChangeSetting("yuzu_server", "bad host");
        Check(!surface.ValidateSettingsForPlay(), "invalid yuzu server fails Play validation");
        surface.ChangeSetting("yuzu_server", "new.example:5000");
        surface.ChangeSetting("yuzu_nickname", "TestGuest");
        surface.ChangeSetting("yuzu_profile", "yuzu");
        surface.ChangeSetting("yuzu_password", "not-saved");
        Check(surface.ValidateSettingsForPlay(), "valid yuzu settings pass Play validation");
        Check(YuzuRoomSettings.Load(repo).Profile == "yuzu" && YuzuRoomSettings.Load(repo).Server == "new.example:5000", "integrated Online tab saves yuzu settings");
        Check(!File.ReadAllText(YuzuRoomSettings.ConfigPath(repo)).Contains("not-saved"), "integrated Online tab never saves password");
        surface.ClearYuzuPassword();
        Check(surface.CurrentYuzuPassword == "", "password cleared after launch handoff");
        window.Close();
    }
}
