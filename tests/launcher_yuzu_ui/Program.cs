using System.Diagnostics;
using System.Drawing;
using System.Reflection;
using System.Windows.Forms;
using OpenSmash.Core;
using OpenSmash.Launcher;

static class Tests
{
    static int count;
    static void Check(bool ok, string name) { if (!ok) throw new Exception(name); count++; Console.WriteLine("PASS " + name); }

    [STAThread]
    static int Main()
    {
        Application.SetHighDpiMode(HighDpiMode.DpiUnaware);
        Application.EnableVisualStyles();
        string repo = Path.Combine(Path.GetTempPath(), "yuzu UI tests " + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(Path.Combine(repo, "config"));
        File.WriteAllText(Path.Combine(repo, "config", "version.ini"), "version = 1\n");
        try
        {
            var settings = new YuzuRoomSettings { Server = "room.example:24872", Nickname = "TestGuest" };
            Check(settings.Validate() == null, "valid settings");
            Check(settings.Validate(new string('密', 43)) != null, "password UTF-8 byte limit");
            Check(settings.Validate("x\0y") != null, "null password rejected");
            foreach (string server in new[] { "", "bad host", "room:0", "room:65536", "room:abc", "-bad\nargument" })
            {
                settings.Server = server;
                Check(settings.Validate() != null, "invalid server " + server.Replace('\n', ' '));
            }
            settings.Server = "room.example:24872";
            settings.Save(repo);
            var loaded = YuzuRoomSettings.Load(repo);
            Check(loaded.Server == settings.Server && loaded.Profile == "eden", "settings round trip");
            Check(!File.ReadAllText(YuzuRoomSettings.ConfigPath(repo)).Contains("password", StringComparison.OrdinalIgnoreCase), "configuration has no password property");
            File.WriteAllText(YuzuRoomSettings.ConfigPath(repo), "{\"server\":\"old.example\",\"nickname\":\"Legacy\"}");
            Check(YuzuRoomSettings.Load(repo).Profile == "eden", "old config defaults to Eden");

            settings.Save(repo);
            var env = settings.BuildGameEnvironment("secret-for-this-launch");
            Check(env["SSBU_NET_BACKEND"] == "yuzu" && env["SSBU_YUZU_SERVER"] == "room.example:24872"
                  && env["SSBU_YUZU_PASSWORD"] == "secret-for-this-launch" && env["SSBU_RB"] == "0" && env["SSBU_RUNAHEAD"] == "0",
                  "game environment includes yuzu backend, password, and rb/runahead=0");
            var deferred = new YuzuRoomSettings { Nickname = "TestGuest" };
            var panelEnv = deferred.BuildGameEnvironment("", deferConnect: true, openPanel: true);
            Check(panelEnv["SSBU_YUZU_DEFER_CONNECT"] == "1" && panelEnv["SSBU_YUZU_OPEN_PANEL"] == "1",
                  "deferred panel launch environment carries panel flags");

            Check(YuzuRoomSettings.RoomStatus("[yuzu] tx udp anything") == null, "packet trace is not a connection state");
            Check(YuzuRoomSettings.RoomStatus("[yuzu] joined room as Guest")!.StartsWith("Connected"), "room admission shown");
            Check(YuzuRoomSettings.RoomStatus("[yuzu] state: connection lost; retrying")!.Contains("retrying"), "reconnect state replaces connected state");
            Check(YuzuRoomSettings.RoomStatus("[yuzu] wrong room password")!.Contains("rejected"), "password rejection shown");

            string logPath = Path.Combine(repo, "build", "play.log");
            Directory.CreateDirectory(Path.GetDirectoryName(logPath)!);
            File.WriteAllText(logPath, "[yuzu] wrong room password\n" + new string('x', 150000) + "\n[gfx] window closed\n");
            Check(YuzuRoomSettings.EarlyExitMessage(logPath).Contains("password"), "early refusal survives long boot logs");
            File.Delete(logPath);
            Check(YuzuRoomSettings.EarlyExitMessage(logPath).Contains("Open the log"), "early exit without log has actionable fallback");

            using var launcher = new LauncherForm(repo, repo, Path.Combine(repo, "build"), preview: true);
            launcher.ClientSize = new Size(1280, 720);
            launcher.StartPosition = FormStartPosition.Manual;
            launcher.Location = new Point(-20000, -20000);
            launcher.Show();
            Application.DoEvents();

            var type = typeof(LauncherForm);
            var flags = BindingFlags.Instance | BindingFlags.NonPublic;
            Check(!((string[])type.GetField("_menuItems", flags)!.GetValue(launcher)!).Contains("YUZU ROOM"), "room is absent from home buttons");
            var tabs = (Array)type.GetField("_settingsTabs", flags)!.GetValue(launcher)!;
            Check((string)tabs.GetValue(tabs.Length - 1)!.GetType().GetField("Name")!.GetValue(tabs.GetValue(tabs.Length - 1))! != "Advanced",
                  "standalone Advanced tab removed");

            type.GetMethod("ReadSettings", flags)!.Invoke(launcher, null);
            var values = (Dictionary<string, string>)type.GetField("_iniValues", flags)!.GetValue(launcher)!;
            var write = type.GetMethod("WriteSetting", flags)!;
            var settingsArr = (Array)type.GetField("_settings", flags)!.GetValue(launcher)!;
            object lobbySetting = settingsArr.Cast<object>().Single(s => (string)s.GetType().GetField("Key")!.GetValue(s)! == "lobby");
            Check(((string[])lobbySetting.GetType().GetField("Values")!.GetValue(lobbySetting)!).Contains(OnlineSettings.Yuzu), "Yuzu remains available after settings reload");
            var editBox = (TextBox)type.GetField("_settingEdit", flags)!.GetValue(launcher)!;
            var beginEdit = type.GetMethod("BeginEdit", flags)!;
            var commitEdit = type.GetMethod("CommitEdit", flags)!;

            write.Invoke(launcher, new object[] { "lobby", OnlineSettings.Yuzu });
            Check(values["lobby"] == OnlineSettings.Yuzu, "lobby switches to yuzu");
            var editRects = (Dictionary<string, Rectangle>)type.GetField("_editRects", flags)!.GetValue(launcher)!;
            editRects["yuzu_password"] = new Rectangle(100, 100, 240, 40);
            object pwdSetting = settingsArr.Cast<object>().Single(s => (string)s.GetType().GetField("Key")!.GetValue(s)! == "yuzu_password");
            beginEdit.Invoke(launcher, new[] { pwdSetting });
            Check(!editBox.Multiline && editBox.UseSystemPasswordChar, "WinForms password field masks input via single-line UseSystemPasswordChar");
            editBox.Text = "masked-pass";
            commitEdit.Invoke(launcher, null);
            Check(values["yuzu_password"] == "masked-pass" && editBox.Multiline && !editBox.UseSystemPasswordChar, "password committed in memory and edit box restored");
            Check(!File.ReadAllText(YuzuRoomSettings.ConfigPath(repo)).Contains("masked-pass"), "password never written to yuzu_client.json");

            write.Invoke(launcher, new object[] { "yuzu_server", "new.example:5000" });
            Check(values["yuzu_server"] == "new.example" && values["yuzu_port"] == "5000", "WinForms splits pasted host:port into separate address and port fields");
            write.Invoke(launcher, new object[] { "yuzu_port", "5001" });
            write.Invoke(launcher, new object[] { "yuzu_nickname", "WinFormsGuest" });
            write.Invoke(launcher, new object[] { "yuzu_profile", "yuzu" });
            Check(YuzuRoomSettings.Load(repo).Server == "new.example:5001" && YuzuRoomSettings.Load(repo).Profile == "yuzu", "WinForms settings persisted with combined port");
            write.Invoke(launcher, new object[] { "yuzu_server", "" });
            var saveSettings = type.GetMethod("SaveGameSettings", flags)!;
            Check((bool)saveSettings.Invoke(launcher, null)!, "WinForms allows empty server at Play for in-game connection panel");
            write.Invoke(launcher, new object[] { "yuzu_server", "bad host" });
            var cur = (YuzuRoomSettings)type.GetMethod("CurrentYuzuSettings", flags)!.Invoke(launcher, null)!;
            Check(cur.Validate("", requireServer: false) != null, "WinForms still validates malformed server");
            var privatePlay = type.GetField("_privatePlay", flags)!;
            privatePlay.SetValue(launcher, PrivatePlay.Environment(true, ""));
            Check((bool)saveSettings.Invoke(launcher, null)!, "Host / Join ignores invalid saved Yuzu settings");
            privatePlay.SetValue(launcher, null);

            var playChoicesProp = type.GetProperty("PlayChoices", BindingFlags.Static | BindingFlags.NonPublic)!;
            var playChoices = (string[])playChoicesProp.GetValue(null)!;
            Check(playChoices.Contains("play:yuzu"), "Play page includes Yuzu quick card");

            using (var yuzuDialog = new YuzuRoomForm(new YuzuRoomSettings { Server = "play.example:30000", Nickname = "QuickGuest", Profile = "yuzu" }, withMods: true, scale: 1f))
            {
                var hostBox = (TextBox)yuzuDialog.Controls.Find("yuzu-host", true).Single();
                var portBox = (TextBox)yuzuDialog.Controls.Find("yuzu-port", true).Single();
                var nickBox = (TextBox)yuzuDialog.Controls.Find("yuzu-nickname", true).Single();
                var profileBox = (ComboBox)yuzuDialog.Controls.Find("yuzu-profile", true).Single();
                Check(hostBox.Text == "play.example" && portBox.Text == "30000" && nickBox.Text == "QuickGuest" && profileBox.SelectedIndex == 1,
                      "YuzuRoomForm populates split address, port, nickname, and profile");
                hostBox.Text = "pasted.example\uFF1A24888";
                Check(hostBox.Text == "pasted.example" && portBox.Text == "24888",
                      "YuzuRoomForm auto-splits full-width host:port input");
            }

            launcher.Close();
            Console.WriteLine($"{count} checks passed");
            return 0;
        }
        finally
        {
            try { Directory.Delete(repo, true); } catch (IOException) { }
        }
    }
}
