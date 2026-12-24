using System.Drawing;
using System.Reflection;
using System.Text.Json;
using OpenSmash.Launcher;

static partial class Tests
{
    static void LibraryChecks(string root)
    {
        bool running = false;
        var saves = new SaveLibrary(root, () => running);
        string source = Path.Combine(root, "input", "save_data");
        Directory.CreateDirectory(source);
        string file = Path.Combine(source, "system_data.bin");
        void Write(byte marker)
        {
            using var writer = new BinaryWriter(File.Create(file));
            writer.Write(0x5B4AF8);
            writer.Write(marker);
            writer.BaseStream.SetLength(0x5B4AF8);
        }
        void Reject(Action action, string reason)
        {
            try { action(); }
            catch (Exception e) when (e is IOException or InvalidDataException)
            {
                Check(File.ReadAllBytes(saves.SystemFile)[4] == 1, reason);
                return;
            }
            throw new Exception(reason);
        }
        Write(1);
        saves.Replace(Path.GetDirectoryName(source)!, false);
        Check(File.Exists(saves.SystemFile) && !saves.History().Any(), "first save from parent folder");
        string replay = Path.Combine(saves.Current, "replay", "one.bin");
        Directory.CreateDirectory(Path.GetDirectoryName(replay)!);
        File.WriteAllText(replay, "keep");
        File.WriteAllText(file, "short");
        Reject(() => saves.Replace(file, true), "reject truncated save");
        Write(2);
        using (var stream = File.OpenWrite(file)) stream.WriteByte(0);
        Reject(() => saves.Replace(source, false), "check save header");
        Write(2);
        Reject(() => saves.Replace(saves.Current, false), "reject self import");
        running = true;
        Reject(() => saves.Replace(file, true), "block live saves");
        running = false;
        string journal = Path.GetDirectoryName(saves.Current) + ".commit";
        File.WriteAllText(journal, "pending");
        Reject(() => saves.Replace(file, true), "block interrupted saves");
        File.Delete(journal);
        saves.Replace(file, true);
        string backup = saves.History().Single();
        Check(File.ReadAllText(replay) == "keep" && File.ReadAllBytes(saves.SystemFile)[4] == 2, "single import keeps replays");
        saves.Replace(source, false);
        Check(!File.Exists(replay), "folder replacement removes stale files");
        saves.Replace(backup, false);
        Check(File.ReadAllText(replay) == "keep" && File.ReadAllBytes(saves.SystemFile)[4] == 1, "restore full backup");
        saves.Backup();
        Check(saves.History().Count() == 4, "back up before restore and on demand");

        string? render = Environment.GetEnvironmentVariable("LIBRARY_TEST_RENDER");
        if (render != null) UiLocale.Select("auto");
        File.WriteAllText(Path.Combine(root, "portable-manifest.json"), "{}");
        using var launcher = new LauncherForm(root, root, Path.Combine(root, "build"), preview: true);
        var flags = BindingFlags.Instance | BindingFlags.NonPublic;
        void Set(string field, object value) => typeof(LauncherForm).GetField(field, flags)!.SetValue(launcher, value);
        T Get<T>(string field) => (T)typeof(LauncherForm).GetField(field, flags)!.GetValue(launcher)!;
        void Call(string method, params object[] args) => typeof(LauncherForm).GetMethod(method, flags)!.Invoke(launcher, args);
        void Hit(string id) => Call("ActivateHit", id);
        launcher.ClientSize = new Size(1280, 720);
        launcher.StartPosition = FormStartPosition.Manual;
        launcher.Location = new Point(-20000, -20000);
        launcher.Show();
        Set("_built", true);
        Set("_shownAt", 0d);
        if (render != null) { Directory.CreateDirectory(render); Thread.Sleep(1100); }
        string[] Draw(string? name = null)
        {
            Set("_paintedView", Get<string>("_view"));
            Set("_viewAt", -10d);
            using var screen = new Bitmap(launcher.ClientSize.Width, launcher.ClientSize.Height);
            launcher.DrawToBitmap(screen, launcher.ClientRectangle);
            if (render != null && name != null) screen.Save(Path.Combine(render, name + ".png"));
            return Get<System.Collections.IEnumerable>("_hits").Cast<object>()
                .Select(h => (string)h.GetType().GetField("Id")!.GetValue(h)!).ToArray();
        }
        int windows = Application.OpenForms.Count;
        Hit("nav:saves");
        Check(Get<string>("_view") == "saves" && Draw("saves").Contains("lib:restore:0"), "save history in main window");
        Check(Get<string>("_saveInfo").Contains(File.GetLastWriteTime(saves.SystemFile).ToString("g")), "show current save date");
        Hit("lib:restore:0");
        Check(Draw("restore").Contains("lib:confirm"), "inline restore confirmation");
        Hit("lib:cancel");
        Check(!Draw().Contains("lib:confirm") && saves.History().Count() == 4, "cancel keeps backup count");
        Hit("lib:backup");
        for (int i = 0; i < 300 && Get<bool>("_libraryWorking"); i++) { Application.DoEvents(); Thread.Sleep(10); }
        Check(saves.History().Count() == 5 && Get<string[]>("_backups").Length == 5, "backup refreshes history");
        Call("ResetLibraryAction");
        Set("_view", "mods");
        var rows = Enumerable.Range(0, 400).Select(i => new
        {
            name = i switch { 0 => "Roy - Ruby", 1 => "Roy - Crimson", 2 => "Roy - Winter", _ => $"Costume {i}" },
            title = "", enabled = i < 3, files = i * 15 + 34, online = "safe", about = "Costume",
            slots = new { roy = new[] { i < 2 ? "c02" : "c06" } }, fighters = new { roy = "Roy" }, linked = new[] { "roy" }
        });
        Call("ApplyModStatus", 0, JsonSerializer.Serialize(new { mods = rows }), false);
        var hits = Draw("launcher");
        Check(Get<HashSet<string>>("_visibleMods").Count == 400 && hits.Contains("nav:saves") && hits.Contains("lib:all")
            && hits.Contains("lib:check:0") && hits.Contains("modtoggle:0") && !hits.Contains("act:rebuild"), "portable list exposes both switch types");
        Hit("lib:check:0");
        Hit("lib:check:1");
        Check(Get<HashSet<string>>("_checkedMods").Count == 2 && Draw("mods").Contains("lib:off"), "check two mods on existing rows");
        Hit("lib:off");
        Check(Draw("batch").Contains("lib:confirm"), "batch confirmation inside launcher");
        Hit("lib:cancel");
        Hit("lib:costume:0");
        hits = Draw();
        Check(hits.Contains("lib:slot:c03") && !hits.Contains("lib:slot:c06"), "unavailable occupied target");
        Hit("lib:slot:c03");
        Check(Draw("slots").Contains("lib:move"), "move after choosing target");
        launcher.ClientSize = new Size(854, 480);
        Check(Draw("compact").Contains("lib:move"), "small launcher keeps slot controls");
        launcher.ClientSize = new Size(1280, 720);
        Hit("lib:move");
        Check(Draw().Contains("lib:confirm"), "confirm slot change inline");
        Hit("lib:cancel");
        Hit("lib:none");
        Hit("lib:filter:4");
        Hit("lib:all");
        Check(Get<HashSet<string>>("_checkedMods").Count == 2, "select all active conflicts");
        Hit("lib:search");
        Get<TextBox>("_modSearch").Text = "Ruby";
        Check(Get<HashSet<string>>("_visibleMods").Count == 1 && Get<int>("_hiddenCount") == 1, "preserve checks across search");
        Get<TextBox>("_modSearch").Text = "c06";
        Check(Get<HashSet<string>>("_visibleMods").Count == 0 && !Draw().Contains("lib:move"), "no stale move on empty results");
        Hit("nav:saves");
        Check(Application.OpenForms.Count == windows && !Get<TextBox>("_modSearch").Visible, "all management stays in one window");

        // Optional end-to-end run with the portable build's isolated interpreter and a disposable
        // library. It uses only the scripts on the interpreter's path, no installed mods or game data.
        if (Environment.GetEnvironmentVariable("LIBRARY_TEST_PYTHON") is not string python) return;
        var tools = Path.GetFullPath("tools");
        foreach (var fileName in new[] { "os_mods.py", "mods.py", "skyline.py", "modmanager/describe.py", "modmanager/packs.py" })
        {
            string target = Path.Combine(root, "tools", fileName);
            Directory.CreateDirectory(Path.GetDirectoryName(target)!);
            File.Copy(Path.Combine(tools, fileName), target);
        }
        foreach (var relative in new[] { "dump/modules/romfs.cfg", "skyline/plugins/libarcropolis.nro",
            "mods/中文 服装/fighter/roy/model/body/c00/a", "mods/Test/fighter/roy/model/body/c01/b" })
        {
            string target = Path.Combine(root, relative);
            Directory.CreateDirectory(Path.GetDirectoryName(target)!);
            File.WriteAllText(target, "layered\n");
        }
        void WaitUntil(Func<bool> ready)
        {
            for (int i = 0; i < 1500 && !ready(); i++) { Application.DoEvents(); Thread.Sleep(10); }
            if (!ready() || Get<bool>("_libraryError")) throw new Exception(Get<string>("_libraryDetail"));
        }
        Set("_pythonExe", python);
        Call("FilterMods", 0, "");
        Hit("nav:mods");
        WaitUntil(() => Get<HashSet<string>>("_visibleMods").Count == 2);
        Hit("lib:all");
        Hit("lib:on");
        Hit("lib:confirm");
        WaitUntil(() => !Get<bool>("_libraryWorking"));
        string applied = Path.Combine(root, "dump/skyline/mods.txt");
        Check(File.ReadAllLines(applied).Length == 2, "inline enable applies both mods");
        Call("FilterMods", 0, "中文");
        Hit("lib:costume:0");
        Hit("lib:slot:c04");
        Hit("lib:move");
        Hit("lib:confirm");
        WaitUntil(() => !Get<bool>("_libraryWorking"));
        Check(File.Exists(Path.Combine(root, "mods/中文 服装/fighter/roy/model/body/c04/a")), "inline move applied");
        Call("FilterMods", 0, "");
        Hit("lib:all");
        Hit("lib:off");
        Hit("lib:confirm");
        WaitUntil(() => !Get<bool>("_libraryWorking"));
        Check(File.ReadAllLines(applied).Length == 0, "inline disable updates launch list");
    }
}
