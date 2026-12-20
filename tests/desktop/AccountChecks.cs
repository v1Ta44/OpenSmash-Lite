using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using Avalonia.Headless;
using Avalonia.Threading;
using OpenSmash;
using OpenSmash.Core;

// (v0.5.0) The account on Windows, Linux and macOS (MainWindow.Account.cs over OpenSmash.Core.Account), against
// tools/dev/fake_accounts.py on 127.0.0.1 (no real service, no real account): sign-in in the "browser" (the authorize
// URL fetched, its 302 followed back to the launcher's loopback address: PKCE), the session kept for this user only
// (0600 off Windows; CI's Linux and macOS legs check that), resumed by a new launcher, the lobby ticket written for the
// game and named to it by SSBU_ONLINE_TICKET_FILE, sign-out removing both, and the account card's buttons.
static class AccountChecks
{
    static void Check(bool ok, string message) { if (!ok) throw new Exception(message); Console.WriteLine("PASS " + message); }

    // The server region row (v0.5.0, OpenSmash.Core.ServerRegion): on the Online tab, read from and written to
    // config/server_region.txt (the game's menu writes it too), greyed out for a lobby of one's own.
    public static void Region(string temporary)
    {
        string root = Path.Combine(temporary, "region " + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(Path.Combine(root, "runtime")); Directory.CreateDirectory(Path.Combine(root, "tools")); Directory.CreateDirectory(Path.Combine(root, "config"));
        File.WriteAllText(Path.Combine(root, "tools", "os_mods.py"), "");
        File.WriteAllText(Path.Combine(root, "config", "version.ini"), "1\n");
        File.WriteAllText(Path.Combine(root, "config", "online_server.txt"), "auto\n");
        File.WriteAllText(Path.Combine(root, "config", "server_region.txt"), "# the server region\nna-east\n");
        var window = new MainWindow([], root, enableBackgroundActions: false);
        var s = window.Surface;
        var t = typeof(OpenSmash.Visuals.ClassicSurface);
        var values = (Dictionary<string, string>)t.GetField("_iniValues", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(s)!;
        t.GetMethod("LoadSettings", BindingFlags.Instance | BindingFlags.NonPublic)?.Invoke(s, null);
        Check(values.GetValueOrDefault("region") == "na-east", "Server region read from config/server_region.txt");
        var tabs = (Array)t.GetField("_settingsTabs", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(s)!;
        var online = tabs.Cast<object>().First(x => (string)x.GetType().GetField("Name")!.GetValue(x)! == "Online");
        // (after the original rows; v0.5.4's Ping in online fights, net_ping, comes after it)
        var onlineKeys = (string[])online.GetType().GetField("SettingKeys")!.GetValue(online)!;
        Check(onlineKeys.Contains("region") && Array.IndexOf(onlineKeys, "region") > Array.IndexOf(onlineKeys, "direct"), "the Online tab has the Server region row");
        Check(onlineKeys.Last() == "net_ping", "the Online tab has the Ping in online fights row");
        values["region"] = "eu";
        ((HashSet<string>)t.GetField("_changedSettings", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(s)!).Add("region");
        t.GetMethod("WriteSettingsFiles", BindingFlags.Instance | BindingFlags.NonPublic)!.Invoke(s, null);
        var lines = File.ReadAllLines(Path.Combine(root, "config", "server_region.txt"));
        Check(lines.Length == 2 && lines[0].StartsWith("#") && lines[1] == "eu" && ServerRegion.Setting(root) == "eu", "a changed region is written for the game (its comments kept)");
        window.Close();
    }
}
