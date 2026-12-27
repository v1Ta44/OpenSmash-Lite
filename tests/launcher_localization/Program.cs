using System.Drawing;
using System.Windows.Forms;
using OpenSmash.Launcher;

static class Tests
{
    static int count;
    static void Check(bool ok, string name) { if (!ok) throw new Exception(name); count++; Console.WriteLine("PASS " + name); }
    static Control Find(Control c, string name) => c.Controls.Find(name, true).Single();
    static void Until(Func<bool> condition, string message, int seconds = 10)
    {
        var until = DateTime.UtcNow.AddSeconds(seconds);
        while (!condition() && DateTime.UtcNow < until) { Application.DoEvents(); Thread.Sleep(20); }
        Check(condition(), message);
    }
    static void LocaleChecks(string repo, string[] args)
    {
        Environment.SetEnvironmentVariable("SSBU_UI_LANGUAGE", null);
        string file = Path.Combine(repo, "display.ini");
        File.WriteAllText(file, "; retained comment\nui_language = en\nlanguage = ja\nwindow = borderless\n");
        UiLocale.Initialize(repo);
        Check(UiLocale.Codes.Contains("en") && UiLocale.Codes.Contains("zh-CN"), "shared catalogs embedded");
        Check(UiLocale.Resolve("ZH_hAnS.UTF-8") == "zh-CN" && UiLocale.Resolve("xx-XX") == "en", "locale aliases and fallback");
        UiLocale.Select("zh-CN");
        Check(UiLocale.Text("Settings") == "设置" && UiLocale.Text("SETTINGS") == "设置", "Chinese and uppercase labels");
        Check(UiLocale.Text("New feature without a translation") == "New feature without a translation", "new messages fall back to English");
        Check(UiLocale.Interpolate($"A newer version is on GitHub: {42} new commits.") == "GitHub 上有新版本：42 个新提交。", "translated dynamic placeholders");
        UiLocale.Select("en");
        Directory.CreateDirectory(Path.Combine(repo, "build"));
        File.WriteAllText(Path.Combine(repo, "build", "ssbu.exe"), "preview only");
        File.WriteAllText(Path.Combine(repo, "portable-manifest.json"), "{}");
        using var launcher = new LauncherForm(repo, repo, Path.Combine(repo, "build"), preview: true);
        UiLocale.Attach(launcher);
        var type = typeof(LauncherForm);
        var flags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
        void Call(string name, params object[] values) => type.GetMethod(name, flags)!.Invoke(launcher, values);
        launcher.StartPosition = FormStartPosition.Manual;
        launcher.Location = new Point(-20000, -20000);
        launcher.ClientSize = new Size(1280, 720);
        launcher.Show(); Application.DoEvents();
        Call("GoView", "settings", true);
        Call("WriteSetting", "ui_language", "zh-CN");
        Check(UiLocale.Language == "zh-CN", "launcher setting switches immediately");
        string saved = File.ReadAllText(file);
        Check(saved.Contains("ui_language = zh-CN") && saved.Contains("language = ja") && saved.Contains("window = borderless") && saved.Contains("; retained comment"), "UI choice preserves game language and setting values");
        var tabs = (SettingTab[])type.GetField("_settingsTabs", flags)!.GetValue(launcher)!;
        Check(tabs[0].SettingKeys.Contains("ui_language"), "language is available on Display settings");
        Check(UiLocale.Text("Advanced") == "高级选项" && UiLocale.Text("Input delay") == "联机输入延迟"
              && YuzuRoomForm.DelayLabel(-1) == "自动" && YuzuRoomForm.DelayLabel(25) == "25 帧", "Chinese advanced section and delay values");
        using (var room = new YuzuRoomForm(new OpenSmash.Core.YuzuRoomSettings(), false, 1f))
        {
            room.StartPosition = FormStartPosition.Manual;
            room.Location = new Point(-20000, -20000);
            room.Show(); Application.DoEvents();
            var slider = (TrackBar)Find(room, "yuzu-delay");
            slider.Value = 12;
            Check(Find(room, "yuzu-delay-label").Text.Contains("12 帧") && slider.AccessibleName == "联机输入延迟", "room slider uses current locale");
            if (args.Length > 0)
            {
                Directory.CreateDirectory(args[0]);
                using var bitmap = new Bitmap(room.Width, room.Height);
                room.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                bitmap.Save(Path.Combine(args[0], "room-zh-CN.png"));
            }
        }
        var settings = (Setting[])type.GetField("_settings", flags)!.GetValue(launcher)!;
        Check(settings.Single(s => s.Key == "window").Values.Contains("borderless"), "display translation does not change stored choices");
        if (args.Length > 0)
        {
            Directory.CreateDirectory(args[0]);
            void Render(string name, int w, int h, string page = "settings")
            {
                launcher.ClientSize = new Size(w, h);
                type.GetField("_paintedView", flags)!.SetValue(launcher, page);
                type.GetField("_viewAt", flags)!.SetValue(launcher, -10d);
                type.GetField("_shownAt", flags)!.SetValue(launcher, 0d);
                using var warm = new Bitmap(w, h); launcher.DrawToBitmap(warm, new Rectangle(0, 0, w, h));
                Thread.Sleep(1100);
                using var bitmap = new Bitmap(w, h); launcher.DrawToBitmap(bitmap, new Rectangle(0, 0, w, h));
                bitmap.Save(Path.Combine(args[0], name));
            }
            Render("settings-zh-CN.png", 1280, 720);
            Render("settings-zh-CN-150.png", 1920, 1080);
            Call("ShowSettingsSection", Array.FindIndex(tabs, t => t.Name == "Online"));
            Call("WriteSetting", "lobby", "yuzu");
            Render("online-zh-CN.png", 1280, 720);
            Call("WriteSetting", "lobby", "offline");
            Call("GoView", "play", true);
            Render("play-zh-CN.png", 1280, 720, "play");
            Call("GoView", "settings", true);
            Call("ShowSettingsSection", Array.FindIndex(tabs, t => t.Name == "Update"));
            Render("portable-update-zh-CN.png", 1280, 720);
            Call("ShowSettingsSection", 0);
            Call("GoView", "home", true);
            Render("home-zh-CN.png", 1280, 720, "home");
            Call("GoView", "settings", true);
            Call("WriteSetting", "ui_language", "en");
            Render("settings-en.png", 1280, 720);
        }
        // The external menu may have changed the shared setting while the launcher was hidden.
        File.WriteAllText(file, File.ReadAllText(file).Replace("ui_language = zh-CN", "ui_language = en"));
        Call("PersistSettings");
        Check(File.ReadAllText(file).Contains("ui_language = en"), "launcher does not overwrite a newer in-game language choice");
        foreach (var (code, name) in new[] { ("ja", "日本語"), ("ko", "한국어"), ("es", "Español"), ("fr", "Français"), ("de", "Deutsch") })
        {
            Check(UiLocale.Codes.Contains(code) && UiLocale.Names.Contains(name), code + " is selectable by native name");
            Check(UiLocale.Resolve(code.ToUpperInvariant() + "_XX.UTF-8") == code, code + " regional alias");
            Call("WriteSetting", "ui_language", code);
            Check(UiLocale.Language == code && UiLocale.Text("Interface language") != "Interface language", code + " switches launcher text");
            Check(UiLocale.Text("untranslated fixture") == "untranslated fixture", code + " falls back to source");
            if (args.Length > 0) RenderLocale(code);
        }
        void RenderLocale(string code)
        {
            Call("GoView", "settings", true);
            type.GetField("_paintedView", flags)!.SetValue(launcher, "settings");
            type.GetField("_viewAt", flags)!.SetValue(launcher, -10d);
            using var bitmap = new Bitmap(1280, 720);
            launcher.ClientSize = bitmap.Size;
            launcher.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
            bitmap.Save(Path.Combine(args[0], "settings-" + code + ".png"));
        }
        BrowserLocaleChecks(launcher);
        Environment.SetEnvironmentVariable("SSBU_UI_LANGUAGE", "en");
        UiLocale.Select("zh-CN");
        Check(UiLocale.Language == "en", "environment override remains authoritative");
        UiLocale.Select("en");
        launcher.Close();
    }

    static void BrowserLocaleChecks(LauncherForm launcher)
    {
        // Real WebView2, but every request is answered locally: no GameBanana or other network calls.
        string cache = Path.Combine(Path.GetTempPath(), "OpenSmash UI web test " + Guid.NewGuid().ToString("N"));
        using var host = new Form { ClientSize = new Size(1000, 600), StartPosition = FormStartPosition.Manual, Location = new Point(-20000, -20000) };
        using var view = new Microsoft.Web.WebView2.WinForms.WebView2 { Dock = DockStyle.Fill };
        host.Controls.Add(view); host.Show();
        try
        {
            var environment = Microsoft.Web.WebView2.Core.CoreWebView2Environment.CreateAsync(null, cache);
            Until(() => environment.IsCompleted, "browser environment completes", 60);
            var initialize = view.EnsureCoreWebView2Async(environment.GetAwaiter().GetResult());
            // (a cold CI runner starts WebView2's browser process in 10-30 s: 10 s failed the Windows job now and then)
            Until(() => initialize.IsCompleted, "browser control initializes", 60);
            initialize.GetAwaiter().GetResult();
            var core = view.CoreWebView2;
            var requestedUrls = new System.Collections.Concurrent.ConcurrentQueue<string>();
            core.AddWebResourceRequestedFilter("*", Microsoft.Web.WebView2.Core.CoreWebView2WebResourceContext.All);
            core.WebResourceRequested += (_, e) => {
                requestedUrls.Enqueue(e.Request.Uri);
                var body = new MemoryStream(System.Text.Encoding.UTF8.GetBytes("{\"_aRecords\":[],\"_nRecordCount\":0}"));
                e.Response = core.Environment.CreateWebResourceResponse(body, 200, "OK", "Content-Type: application/json");
            };
            bool navigated = false;
            core.NavigationCompleted += (_, _) => navigated = true;
            UiLocale.Select("zh-CN");
            string html = (string)typeof(LauncherForm).GetMethod("GetMarketplaceHtml", System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic)!.Invoke(null, null)!;
            core.NavigateToString(html);
            Until(() => navigated, "embedded marketplace loads local fixtures");
            string Script(string code)
            {
                var task = core.ExecuteScriptAsync(code);
                Until(() => task.IsCompleted, "browser script completes");
                return System.Text.Json.JsonSerializer.Deserialize<string>(task.GetAwaiter().GetResult()) ?? "";
            }
            string LastIndexUrl() => requestedUrls.ToArray().LastOrDefault(u => u.Contains("/apiv12/") && u.Contains("/Index?")) ?? "";
            void WaitForUrl(Func<string, bool> match, string message) => Until(() => match(LastIndexUrl()), message, 10);

            Check(Script("document.querySelector('option').textContent") == "最新发布", "browser uses shared Chinese catalog");
            Check(Script("document.documentElement.lang") == "zh-CN", "browser document language matches selection");
            Check(Script("document.querySelector('option').value") == "Generic_Newest", "browser option value is not translated");
            Check(Script("document.querySelector('#fighterLabel').textContent") == "全部角色", "browser fighter filter defaults to localized All fighters");
            Check(Script("document.querySelector('#dTitle').textContent='Settings'; document.querySelector('#dTitle').textContent") == "Settings", "remote mod title stays verbatim");
            Script("window.__opensmashSetLocale({language:'en',messages:{}}); 'ok'");
            Check(Script("document.querySelector('option').textContent") == "Newest", "browser restores original English without reload");
            Check(Script("document.querySelector('#fighterLabel').textContent") == "All fighters", "browser fighter filter restores English label");
            string pager = Script("document.querySelector('#pageInfo').textContent");
            Check(pager.StartsWith("Page ") || pager == "Loading…", "browser dynamic pager follows language changes");

            // Fighter filter flow: Chinese alias search -> auto-switch to Skins exact category -> combine with keyword -> clear -> movesets fallback.
            requestedUrls.Clear();
            Script("document.querySelector('#fighterBtn').click(); 'ok'");
            Check(Script("String(document.querySelector('#fighterMenu').hidden)") == "false", "fighter menu opens");
            Script("(() => { const fs = document.querySelector('#fighterSearch'); fs.value = '罗伊'; fs.dispatchEvent(new Event('input')); })(); 'ok'");
            Check(Script("String(document.querySelectorAll('#fighterList [data-fighter-id=\"7563\"]').length)") == "1", "fighter search matches Chinese name");
            Script("document.querySelector('#fighterList [data-fighter-id=\"7563\"]').click(); 'ok'");
            Check(Script("document.querySelector('.tab.active').dataset.category") == "skins", "selecting fighter on All switches to Skins tab");
            Check(Script("String(document.querySelector('#fighterClear').hidden)") == "false", "fighter clear button appears when filtered");
            WaitForUrl(u => u.Contains("/apiv12/Mod/Index") && u.Contains("Generic_Category%5D=7563"), "fighter filter queries exact Roy Skins category");

            Script("(() => { const s = document.querySelector('#search'); s.value = 'Firefly'; s.dispatchEvent(new Event('input')); })(); 'ok'");
            WaitForUrl(u => u.Contains("Generic_Category%5D=7563") && u.Contains("Generic_Name%5D=contains%2CFirefly"), "fighter filter combines with keyword search");

            Script("(() => { const s = document.querySelector('#search'); s.value = ''; s.dispatchEvent(new Event('input')); })(); 'ok'");
            Script("document.querySelector('#fighterClear').click(); 'ok'");
            Check(Script("String(document.querySelector('#fighterClear').hidden)") == "true" && Script("document.querySelector('#fighterLabel').textContent") == "All fighters", "fighter clear resets button");
            WaitForUrl(u => u.Contains("Generic_Category%5D=3330") && !u.Contains("7563"), "clearing fighter keeps Skins category without fighter id");

            Script("document.querySelector('.tab[data-category=\"movesets\"]').click(); 'ok'");
            Script("document.querySelector('#fighterBtn').click(); document.querySelector('#fighterList [data-fighter-id=\"7615\"]').click(); 'ok'");
            WaitForUrl(u => u.Contains("Generic_Category%5D=3325") && u.Contains("Generic_Name%5D=contains%2CPyra"), "movesets tab falls back to fighter query filter");
        }
        catch (Microsoft.Web.WebView2.Core.WebView2RuntimeNotFoundException)
        {
            Console.WriteLine("SKIP browser locale rendering: WebView2 runtime is not installed");
        }
        finally
        {
            host.Close(); view.Dispose();
            try { Directory.Delete(cache, true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }

    [STAThread]
    static void Main(string[] args)
    {
        Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
        Application.EnableVisualStyles();
        string repo = Path.Combine(Path.GetTempPath(), "UI localization tests " + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(repo);
        try
        {
            LocaleChecks(repo, args);
            Console.WriteLine($"{count} checks passed");
        }
        finally { Directory.Delete(repo, true); }
    }
}
