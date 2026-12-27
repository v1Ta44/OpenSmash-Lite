using System.Drawing;
using System.Reflection;
using OpenSmash.Core;
using OpenSmash.Launcher;

static partial class Tests
{
    static void CompilerChecks(string root)
    {
        Directory.CreateDirectory(root);
        Directory.CreateDirectory(Path.Combine(root, "build"));
        File.WriteAllText(Path.Combine(root, "build", "ssbu.exe"), "");
        File.WriteAllText(Path.Combine(root, "portable-manifest.json"), "{}");

        using var launcher = new LauncherForm(root, root, Path.Combine(root, "build"), preview: true);
        var flags = BindingFlags.Instance | BindingFlags.NonPublic;
        void Set(string field, object? value) => typeof(LauncherForm).GetField(field, flags)!.SetValue(launcher, value);
        T Get<T>(string field) => (T)typeof(LauncherForm).GetField(field, flags)!.GetValue(launcher)!;
        void Call(string method, params object[] args) => typeof(LauncherForm).GetMethod(method, flags)!.Invoke(launcher, args);
        void Hit(string id) => Call("ActivateHit", id);

        launcher.ClientSize = new Size(1280, 720);
        launcher.StartPosition = FormStartPosition.Manual;
        launcher.Location = new Point(-20000, -20000);
        launcher.Show();
        Set("_built", true);
        Set("_shownAt", 0d);
        Set("_view", "setup_modding");
        Set("_pythonExe", "");   // keep status check local/offline in unit tests

        string[] Draw()
        {
            Set("_paintedView", Get<string>("_view"));
            Set("_viewAt", -10d);
            using var screen = new Bitmap(launcher.ClientSize.Width, launcher.ClientSize.Height);
            launcher.DrawToBitmap(screen, launcher.ClientRectangle);
            return Get<System.Collections.IEnumerable>("_hits").Cast<object>()
                .Select(h => (string)h.GetType().GetField("Id")!.GetValue(h)!).ToArray();
        }

        // Uninstalled state renders Install & Offline buttons at both 1280x720 and 854x480.
        var missing = new NativeCompiler.State(
            Ready: false, BundledReady: false, Toolchain: "", Clang: "",
            LlvmInstalled: false, LlvmPresent: false, LlvmVersion: "", ExpectedLlvmVersion: "23.1.3",
            LlvmAsset: "clang+llvm-23.1.3-x86_64-pc-windows-msvc.tar.zst", LlvmUrl: "", LlvmSha256: "", LlvmDiskBytes: 0,
            MsvcInstalled: false, MsvcPresent: false, MsvcVersion: "", SdkVersion: "", MsvcDiskBytes: 0,
            LicenseUrl: NativeCompiler.DefaultLicenseUrl, LicenseAccepted: false,
            DownloadMbEstimate: 575, DiskMbEstimate: 560);
        Set("_compiler", missing);
        var hits = Draw();
        Check(hits.Contains("compiler:install") && hits.Contains("compiler:offline") && !hits.Contains("compiler:remove"),
            "compiler row: install and offline buttons shown when missing (1280x720)");

        launcher.ClientSize = new Size(854, 480);
        hits = Draw();
        Check(hits.Contains("compiler:install") && hits.Contains("compiler:offline"),
            "compiler row: install and offline buttons shown when missing (854x480)");
        launcher.ClientSize = new Size(1280, 720);

        // Clicking install opens inline license confirmation bar.
        Hit("compiler:install");
        hits = Draw();
        Check(Get<string?>("_compilerConfirmMode") == "install"
            && hits.Contains("compiler:confirm") && hits.Contains("compiler:license") && hits.Contains("compiler:cancel"),
            "compiler confirm: inline license confirmation shown");

        // Escape cancels confirmation without leaving setup_modding.
        bool handled = (bool)typeof(LauncherForm).GetMethod("CompilerKey", flags)!
            .Invoke(launcher, new object[] { new KeyEventArgs(Keys.Escape) })!;
        Check(handled && Get<string?>("_compilerConfirmMode") == null && Get<string>("_view") == "setup_modding",
            "compiler confirm: Escape closes confirmation without navigating back");

        // Cancel button also clears confirmation.
        Hit("compiler:install");
        Hit("compiler:cancel");
        Check(Get<string?>("_compilerConfirmMode") == null && !Draw().Contains("compiler:confirm"),
            "compiler confirm: Cancel dismisses confirmation");

        // Bundled ready state shows REMOVE button and opens remove confirmation.
        var ready = missing with
        {
            Ready = true, BundledReady = true, LlvmInstalled = true, LlvmPresent = true,
            LlvmVersion = "23.1.3", MsvcInstalled = true, MsvcPresent = true,
            MsvcVersion = "14.52.37025", SdkVersion = "10.0.26100.0", LicenseAccepted = true
        };
        Set("_compiler", ready);
        hits = Draw();
        Check(hits.Contains("compiler:remove") && !hits.Contains("compiler:install"),
            "compiler row: remove shown when bundled compiler ready");
        Hit("compiler:remove");
        hits = Draw();
        Check(Get<string?>("_compilerConfirmMode") == "remove" && hits.Contains("compiler:confirm") && !hits.Contains("compiler:license"),
            "compiler confirm: remove confirmation hides license button");
        Hit("compiler:cancel");
        Check(Get<string?>("_compilerConfirmMode") == null, "compiler confirm: remove cancel resets state");
    }
}
