using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

static class PortableLauncher
{
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
    static readonly Encoding Utf8 = new UTF8Encoding(false);
    static string FileAt(string name) { return Path.Combine(Root, name); }

    static string Quote(string value)
    {
        if (value == null) return "\"\"";
        if (value.Length == 0) return "\"\"";
        bool needsQuotes = false;
        foreach (char ch in value)
        {
            if (char.IsWhiteSpace(ch) || ch == '"') { needsQuotes = true; break; }
        }
        if (!needsQuotes) return value;
        var sb = new StringBuilder();
        sb.Append('"');
        int backslashes = 0;
        foreach (char ch in value)
        {
            if (ch == '\\')
            {
                backslashes++;
            }
            else if (ch == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
            }
            else
            {
                if (backslashes > 0) { sb.Append('\\', backslashes); backslashes = 0; }
                sb.Append(ch);
            }
        }
        if (backslashes > 0) sb.Append('\\', backslashes * 2);
        sb.Append('"');
        return sb.ToString();
    }

    static int Support(string command, bool update = false)
    {
        var info = new ProcessStartInfo(FileAt(@"deps\python\python.exe"),
             "-B " + Quote(FileAt(update ? @"portable\update.py" : @"portable\support.py")) + " " + command);
        info.WorkingDirectory = Root;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        info.StandardOutputEncoding = Utf8;
        info.StandardErrorEncoding = Utf8;
        using (var process = Process.Start(info))
        {
            string output = process.StandardOutput.ReadToEnd();
            string error = process.StandardError.ReadToEnd();
            process.WaitForExit();
            File.WriteAllText(FileAt(@"portable\bootstrap.log"), output + error, Utf8);
            if (process.ExitCode != 0) throw new Exception(output + error);
            return process.ExitCode;
        }
    }

    static readonly string[] ClearedEnvVars = new[]
    {
        // Python & toolchain isolation
        "PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "VIRTUAL_ENV",
        "SSBU_CLANG", "SSBU_SDL3_DIR", "SSBU_OPUS_LIBS", "SSBU_VPX_DIR",
        "SSBU_ISA", "SSBU_DATA_IN_PLACE", "SSBU_TRIM",
        // Game runtime / online / yuzu isolation (mirrors OpenSmash.Core)
        "SSBU_DATA_ROOT", "SSBU_INPUT", "SSBU_RENDERER", "SSBU_DISPLAY",
        "SSBU_NET_BACKEND", "SSBU_NET_HOST", "SSBU_NET_RELAY", "SSBU_NET_BIND",
        "SSBU_NET_ROOM", "SSBU_NET_NAME", "SSBU_NET_DIRECT", "SSBU_NET_PORT",
        "SSBU_ONLINE_TICKET_FILE", "SSBU_OFFICIAL_LOBBY",
        "SSBU_YUZU_SERVER", "SSBU_YUZU_PROXY_PROFILE", "SSBU_YUZU_PASSWORD",
        "SSBU_YUZU_TOKEN", "SSBU_YUZU_LIBDIR", "SSBU_YUZU_OPEN_PANEL", "SSBU_YUZU_DEFER_CONNECT",
        "SSBU_RB", "SSBU_RB_NET", "SSBU_RUNAHEAD",
        // Launcher settings / account service isolation
        "OPENSMASH_SETTINGS_DIR", "OPENSMASH_SUPABASE_URL", "OPENSMASH_SUPABASE_KEY",
        "OPENSMASH_SIGNIN_PAGE", "OPENSMASH_UPDATE_CHANNEL"
    };

    [STAThread]
    static int Main(string[] args)
    {
        bool check = Array.IndexOf(args, "--check") >= 0;
        bool cli = Array.IndexOf(args, "--lite-update") >= 0 || Array.IndexOf(args, "--lite-check") >= 0;
        bool quiet = check || cli;
        try
        {
            Directory.SetCurrentDirectory(Root);
            Directory.CreateDirectory(FileAt("portable"));
            Directory.CreateDirectory(FileAt(@"portable\settings"));
            foreach (string key in ClearedEnvVars)
                Environment.SetEnvironmentVariable(key, null);
            string existingPath = Environment.GetEnvironmentVariable("PATH") ?? "";
            Environment.SetEnvironmentVariable("PATH", FileAt(@"deps\python") + ";" + FileAt(@"deps\llvm\bin") + ";" + existingPath);
            if (File.Exists(FileAt(@"deps\webview2\msedgewebview2.exe")))
                Environment.SetEnvironmentVariable("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", FileAt(@"deps\webview2"));
            Environment.SetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER", FileAt(@"portable\webview-profile"));
            Environment.SetEnvironmentVariable("OPENSMASH_SETTINGS_DIR", FileAt(@"portable\settings"));
            Environment.SetEnvironmentVariable("OPENSMASH_PORTABLE", "1");
            Environment.SetEnvironmentVariable("OPENSMASH_ALLOW_MOD_RELINK", null);
            if (File.Exists(FileAt(@"portable\updates\pending.json"))) Support("apply", true);
            Support(check ? "check" : "prepare");
            if (check) return 0;
            if (Array.IndexOf(args, "--offline") >= 0)
            {
                string playLog = FileAt(@"build\play.log");
                string prevLog = FileAt(@"build\play.prev.log");
                try
                {
                    if (File.Exists(playLog) && new FileInfo(playLog).Length > 0)
                        File.Copy(playLog, prevLog, true);
                }
                catch { }
                var info = new ProcessStartInfo(FileAt(@"build\ssbu.exe"), @"dump\modules --status 30");
                info.WorkingDirectory = Root;
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                info.RedirectStandardOutput = true;
                info.RedirectStandardError = true;
                info.StandardOutputEncoding = Utf8;
                info.StandardErrorEncoding = Utf8;
                using (var log = new StreamWriter(playLog, false, Utf8))
                using (var game = new Process())
                {
                    var gate = new object();
                    game.StartInfo = info;
                    game.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) lock (gate) { log.WriteLine(e.Data); log.Flush(); } };
                    game.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) lock (gate) { log.WriteLine(e.Data); log.Flush(); } };
                    game.Start(); game.BeginOutputReadLine(); game.BeginErrorReadLine(); game.WaitForExit();
                    return game.ExitCode;
                }
            }
            string forwarded = string.Join(" ", Array.ConvertAll(args, Quote));
            var launch = new ProcessStartInfo(FileAt("OpenSmash.Launcher.exe"), forwarded);
            launch.WorkingDirectory = Root;
            launch.UseShellExecute = false;
            using (var process = Process.Start(launch))
            {
                process.WaitForExit();
                if (process.ExitCode != 0 || !File.Exists(FileAt(@"portable\updates\pending.json")))
                    return process.ExitCode;
            }
            Support("apply", true);
            launch.Arguments = cli ? "--lite-check" : "--updated";
            using (var restarted = Process.Start(launch)) { restarted.WaitForExit(); return restarted.ExitCode; }
        }
        catch (Exception error)
        {
            try { File.WriteAllText(FileAt(@"portable\bootstrap-error.log"), error.ToString(), Utf8); } catch { }
            if (!quiet) MessageBox.Show("启动失败，请查看 portable\\bootstrap-error.log。\n\n" + error.Message, "OpenSmash Portable", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
