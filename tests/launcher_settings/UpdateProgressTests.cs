using System.Drawing;
using System.Reflection;
using OpenSmash.Launcher;

static partial class Tests
{
    static void UpdateProgressChecks(string root)
    {
        Directory.CreateDirectory(root);
        Directory.CreateDirectory(Path.Combine(root, "build"));
        File.WriteAllText(Path.Combine(root, "build", "ssbu.exe"), "");
        File.WriteAllText(Path.Combine(root, "portable-manifest.json"), "{}");

        using var launcher = new LauncherForm(root, root, Path.Combine(root, "build"), preview: true);
        var flags = BindingFlags.Instance | BindingFlags.NonPublic;
        void Set(string field, object? value) => typeof(LauncherForm).GetField(field, flags)!.SetValue(launcher, value);
        T Get<T>(string field) => (T)typeof(LauncherForm).GetField(field, flags)!.GetValue(launcher)!;
        object? Call(string method, params object[] args) => typeof(LauncherForm).GetMethod(method, flags)!.Invoke(launcher, args);

        launcher.ClientSize = new Size(1280, 720);
        launcher.StartPosition = FormStartPosition.Manual;
        launcher.Location = new Point(-20000, -20000);
        launcher.Show();
        Set("_built", true);
        Set("_shownAt", 0d);
        Set("_view", "home");

        Call("OpenUpdateTab");
        Check(Get<string>("_view") == "settings" && (bool)Call("IsOnUpdateSettingsTab")!,
            "update progress: OpenUpdateTab navigates to Settings -> Update");

        Call("SetUpdateProgress", "step", 0.65f);
        Check(Math.Abs(Get<float>("_updateProgress") - 0.65f) < 0.001f && Get<string>("_updateProgressStep") == "step",
            "update progress: SetUpdateProgress updates state");

        string[] Draw()
        {
            Set("_paintedView", Get<string>("_view"));
            Set("_viewAt", -10d);
            using var screen = new Bitmap(launcher.ClientSize.Width, launcher.ClientSize.Height);
            launcher.DrawToBitmap(screen, launcher.ClientRectangle);
            return Get<System.Collections.IEnumerable>("_hits").Cast<object>()
                .Select(h => (string)h.GetType().GetField("Id")!.GetValue(h)!).ToArray();
        }

        // 1. Determinate updating state at 1280x720 and 854x480
        Set("_updateApplying", true);
        Set("_updateChecking", false);
        Set("_updateState", "updating");
        Set("_updateMessage", "Downloading and verifying update…");
        Set("_updateProgress", 0.42f);
        Set("_updateProgressStep", "Downloading lite-launcher.zip — 30.0 / 70.0 MB");
        var hits = Draw();
        Check(!hits.Contains("update:check") && !hits.Contains("update:apply"),
            "update progress: buttons disabled while updating (1280x720)");

        launcher.ClientSize = new Size(854, 480);
        hits = Draw();
        Check(!hits.Contains("update:check") && !hits.Contains("update:apply"),
            "update progress: renders cleanly while updating (854x480)");

        // 2. Indeterminate marquee while applying
        Set("_updateProgress", -1f);
        hits = Draw();
        Check(!hits.Contains("update:apply"),
            "update progress: renders indeterminate marquee while updating (854x480)");

        // 3. Checking state marquee
        launcher.ClientSize = new Size(1280, 720);
        Set("_updateApplying", false);
        Set("_updateChecking", true);
        Set("_updateState", "checking");
        Set("_updateProgress", -1f);
        Set("_updateProgressStep", "Checking update sources…");
        hits = Draw();
        Check(!hits.Contains("update:check"),
            "update progress: renders checking marquee and disables check button");
    }
}
