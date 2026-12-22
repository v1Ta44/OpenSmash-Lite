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
            bool Visible(string key) => (bool)type.GetMethod("SettingVisible", flags)!.Invoke(launcher, new object[] { key })!;
            string[] Modes() => (string[])lobbySetting.GetType().GetField("Values")!.GetValue(lobbySetting)!;
            int Index(string key) => Array.FindIndex((Setting[])settingsArr, s => s.Key == key);
            void Toggle(string group) => type.GetMethod("ActivateHit", flags)!.Invoke(launcher, new object[] { $"set:{Index(group)}:dd" });
            Check(values["lobby"] == "offline" && Modes().Order().SequenceEqual(new[] { "offline", "yuzu" }), "fresh install starts offline with only offline and Yuzu visible");
            string[] technical = { "gpu", "renderer", "pacing", "pads", "reports", "telemetry", "setup_reports", "net_ping" };
            Check(technical.All(key => !Visible(key)) && Visible("remap") && Visible("online_delay"), "advanced rows collapsed, controls and delay visible");
            Toggle("advanced_online");
            Check(Modes().Contains("custom") && Modes().Contains("private") && Modes().Contains("auto") && Visible("reports") && !Visible("pads"), "online advanced modes and reports");
            write.Invoke(launcher, new object[] { "lobby", "auto" });
            Check(Visible("region"), "region available for advanced official lobby");
            Toggle("advanced_online");
            Check(!Visible("region") && Modes().Contains("auto") && values["lobby"] == "auto", "collapse keeps selected legacy lobby");
            Toggle("advanced_display");
            Toggle("advanced_pads");
            Check(Visible("gpu") && Visible("renderer") && Visible("pads") && !Visible("reports"), "independent advanced controls");
            Toggle("advanced_display");
            Toggle("advanced_pads");
            string delayPath = Path.Combine(repo, "config", "online_delay.txt");
            Check(values["online_delay"] == "auto" && !File.Exists(delayPath), "no delay file on read");
            var delaySetting = ((Setting[])settingsArr)[Index("online_delay")];
            Check(delaySetting.Slider && delaySetting.Values.Length == 27 && delaySetting.Values[0] == "auto" && delaySetting.Values[^1] == "25", "slider has Auto and all frame values");
            type.GetMethod("CycleSetting", flags)!.Invoke(launcher, new object[] { Index("online_delay"), 1 });
            Check(File.ReadAllText(delayPath).Trim() == "0", "keyboard step from auto to zero");
            write.Invoke(launcher, new object[] { "online_delay", "25" });
            Check(OnlineDelay.Read(repo) == 25, "slider writes shared config");
            File.WriteAllText(delayPath, "8\n");
            type.GetMethod("PersistSettings", flags)!.Invoke(launcher, null);
            type.GetMethod("ReloadSettingsIfChanged", flags)!.Invoke(launcher, null);
            Check(values["online_delay"] == "8" && OnlineDelay.Read(repo) == 8, "game edit survives unrelated save and refreshes launcher");
            // Drive the rendered hit target, including a drag and a click at Auto.
            type.GetMethod("GoView", flags)!.Invoke(launcher, new object[] { "settings", true });
            int onlineTab = Array.FindIndex((SettingTab[])tabs, t => t.Name == "Online");
            type.GetMethod("ShowSettingsSection", flags)!.Invoke(launcher, new object[] { onlineTab });
            using (var bitmap = new Bitmap(launcher.Width, launcher.Height))
                launcher.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
            var hits = (System.Collections.IEnumerable)type.GetField("_hits", flags)!.GetValue(launcher)!;
            var hit = hits.Cast<object>().Single(h => (string)h.GetType().GetField("Id")!.GetValue(h)! == "slider:online_delay");
            float Coord(string field) => (float)hit.GetType().GetField(field)!.GetValue(hit)!;
            int y = (int)(Coord("Y") + Coord("H") / 2);
            int left = (int)Coord("X") + 2, right = left + (int)Coord("W") - 4;
            void Mouse(string action, int x) => type.GetMethod(action, flags, new[] { typeof(object), typeof(MouseEventArgs) })!
                .Invoke(launcher, new object[] { launcher, new MouseEventArgs(MouseButtons.Left, 1, x, y, 0) });
            Mouse("OnMouseDown", left);
            Mouse("OnMouseMove", right);
            Mouse("OnMouseUp", right);
            Check(OnlineDelay.Read(repo) == 25 && values["volume"] == "100", "drag to maximum does not alter volume");
            Mouse("OnMouseDown", left);
            Mouse("OnMouseUp", left);
            Check(OnlineDelay.Read(repo) == -1, "click restores auto");
            type.GetMethod("OnKeyDown", flags, new[] { typeof(object), typeof(KeyEventArgs) })!
                .Invoke(launcher, new object[] { launcher, new KeyEventArgs(Keys.Control | Keys.Right) });
            Check(OnlineDelay.Read(repo) == 0, "selected slider responds to Ctrl+Right");
            write.Invoke(launcher, new object[] { "online_delay", "8" });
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

            using (var yuzuDialog = new YuzuRoomForm(new YuzuRoomSettings { Server = "play.example:30000", Nickname = "QuickGuest", Profile = "yuzu" }, withMods: true, scale: 1f, initialDelay: OnlineDelay.Read(repo)))
            {
                var slider = (TrackBar)yuzuDialog.Controls.Find("yuzu-delay", true).Single();
                Check(slider.Minimum == -1 && slider.Maximum == 25 && slider.Value == 8, "dialog loads current delay");
                slider.Value = -1;
                Check(yuzuDialog.Delay == -1 && OnlineDelay.Read(repo) == 8, "dialog edit is staged until confirmation");
                slider.Value = 25;
                Check(yuzuDialog.Delay == 25 && yuzuDialog.Controls.Find("yuzu-delay-label", true).Single().Text.Contains("25"), "dialog updates delay label");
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

            string? originalUpdateMode = Environment.GetEnvironmentVariable("OPENSMASH_UPDATE");
            string? originalUpdateRepo = Environment.GetEnvironmentVariable("OPENSMASH_REPO");
            string? originalReleaseDir = Environment.GetEnvironmentVariable("OPENSMASH_RELEASE_DIR");
            string gitPath = Path.Combine(repo, ".git");
            string UpdateText(string field) => (string)type.GetField(field, flags)!.GetValue(launcher)!;
            void RunUpdateMethod(string name, params object[] args)
            {
                var task = (Task)type.GetMethod(name, flags)!.Invoke(launcher, args)!;
                var watch = Stopwatch.StartNew();
                while (!task.IsCompleted && watch.Elapsed < TimeSpan.FromSeconds(10))
                {
                    Application.DoEvents();
                    Thread.Sleep(10);
                }
                Check(task.IsCompleted, name + " completes locally");
                task.GetAwaiter().GetResult();
            }
            try
            {
                Environment.SetEnvironmentVariable("OPENSMASH_UPDATE", null);
                Environment.SetEnvironmentVariable("OPENSMASH_REPO", null);
                Environment.SetEnvironmentVariable("OPENSMASH_RELEASE_DIR", null);
                Directory.CreateDirectory(gitPath);
                Check(Updater.SourceCheckout(repo) && Updater.DevCopy(repo), "Git directory identifies a development workspace");
                type.GetField("_updateHead", flags)!.SetValue(launcher, new string('a', 40));
                RunUpdateMethod("CheckForUpdatesAsync", false, false);
                Check(UpdateText("_updateState") == "source" && UpdateText("_updateHead") == "", "source check clears stale GitHub comparison");
                Check(UpdateText("_updateMessage").Contains("source workspace"), "source workspace explains Git and local builds");
                RunUpdateMethod("ApplyUpdateAsync");
                Check(UpdateText("_updateState") == "source" && !File.Exists(Path.Combine(repo, "portable-manifest.json")), "source update cannot turn the checkout into a portable install");
                Directory.Delete(gitPath);
                File.WriteAllText(gitPath, "gitdir: missing-test-worktree\n");
                Check(Updater.SourceCheckout(repo) && Updater.DevCopy(repo), "Git worktree file identifies a development workspace");
                Check(!(bool)type.GetProperty("ReleaseMode", flags)!.GetValue(launcher)!, "Git worktree is excluded from release installation updates");
                RunUpdateMethod("CheckForUpdatesAsync", false, false);
                Check(UpdateText("_updateState") == "source", "Git worktree check stays local");
                Environment.SetEnvironmentVariable("OPENSMASH_REPO", "v1Ta44/OpenSmash-Lite");
                RunUpdateMethod("CheckForUpdatesAsync", false, false);
                Check(UpdateText("_updateState") == "source", "configured mirror does not bypass source workspace protection");
                Environment.SetEnvironmentVariable("OPENSMASH_REPO", null);
                Environment.SetEnvironmentVariable("OPENSMASH_UPDATE", "force");
                Check(Updater.SourceCheckout(repo) && !Updater.DevCopy(repo), "explicit force override is preserved");
                RunUpdateMethod("CheckForUpdatesAsync", false, false);
                Check(UpdateText("_updateState") == "disabled", "unconfigured source override does not claim to be current");
                Environment.SetEnvironmentVariable("OPENSMASH_UPDATE", "off");
                RunUpdateMethod("CheckForUpdatesAsync", false, false);
                Check(UpdateText("_updateState") == "disabled" && UpdateText("_updateMessage").Contains("OPENSMASH_UPDATE=off"), "disabled checks do not claim to be current");
            }
            finally
            {
                Environment.SetEnvironmentVariable("OPENSMASH_UPDATE", originalUpdateMode);
                Environment.SetEnvironmentVariable("OPENSMASH_REPO", originalUpdateRepo);
                Environment.SetEnvironmentVariable("OPENSMASH_RELEASE_DIR", originalReleaseDir);
                if (File.Exists(gitPath)) File.Delete(gitPath);
                if (Directory.Exists(gitPath)) Directory.Delete(gitPath);
            }

            File.WriteAllText(Path.Combine(repo, "portable-manifest.json"), "{}");
            using var portable = new LauncherForm(repo, repo, Path.Combine(repo, "build"), preview: true);
            var portableTabs = (SettingTab[])type.GetField("_settingsTabs", flags)!.GetValue(portable)!;
            Check(portableTabs.All(t => t.Name != "Storage") && portableTabs.Any(t => t.Name == "Update"), "portable retains update and hides source storage tools");
            Check((bool)type.GetProperty("Portable", flags)!.GetValue(portable)!, "portable manifest continues to select the signed Lite updater");
            string shellPath = Path.Combine(repo, "OpenSmash.exe");
            string guiPath = Path.Combine(repo, "OpenSmash.Launcher.exe");
            File.WriteAllText(shellPath, "bootstrap fixture");
            var bootstrap = PortableUpdate.BootstrapStartInfo(repo, new[] { "--play", "argument with spaces" }, guiPath, "");
            Check(bootstrap != null && bootstrap.FileName == shellPath && bootstrap.WorkingDirectory == repo && !bootstrap.UseShellExecute,
                  "direct portable GUI starts through the exact installation shell");
            Check(bootstrap!.ArgumentList.SequenceEqual(new[] { "--play", "argument with spaces" }), "portable handoff preserves argument boundaries");
            Check(PortableUpdate.BootstrapStartInfo(repo, Array.Empty<string>(), guiPath, "1") == null, "shell launched GUI does not redirect recursively");
            Check(PortableUpdate.BootstrapStartInfo(repo, Array.Empty<string>(), shellPath, "") == null, "managed source executable is not redirected to itself");
            File.Delete(shellPath);
            bool missingShell = false;
            try { PortableUpdate.BootstrapStartInfo(repo, Array.Empty<string>(), guiPath, ""); }
            catch (IOException) { missingShell = true; }
            Check(missingShell, "missing portable shell reports repair instructions");
            try
            {
                Environment.SetEnvironmentVariable("OPENSMASH_UPDATE", "off");
                var apply = (Task)type.GetMethod("ApplyUpdateAsync", flags)!.Invoke(portable, null)!;
                Check(apply.IsCompleted, "disabled portable apply completes without launching the updater");
                apply.GetAwaiter().GetResult();
                Check((string)type.GetField("_updateState", flags)!.GetValue(portable)! == "disabled", "disabled portable apply keeps the disabled state");
                Check(!Directory.Exists(Path.Combine(repo, "portable")), "disabled portable apply writes no updater files");
            }
            finally { Environment.SetEnvironmentVariable("OPENSMASH_UPDATE", originalUpdateMode); }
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
