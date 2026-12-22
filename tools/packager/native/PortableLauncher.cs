using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

static class PortableLauncher
{
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
    static readonly Encoding Utf8 = new UTF8Encoding(false);
    static string FileAt(string name) { return Path.Combine(Root, name); }

    static void Trace(string message)
    {
        string path = FileAt(@"portable\bootstrap.log");
        if (File.Exists(path) && new FileInfo(path).Length > 1024 * 1024)
            File.Copy(path, path + ".previous", true);
        if (File.Exists(path) && new FileInfo(path).Length > 1024 * 1024)
            File.WriteAllText(path, "", Utf8);
        File.AppendAllText(path, DateTime.UtcNow.ToString("o") + " " + message + Environment.NewLine, Utf8);
    }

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

    static int Support(string command, bool update = false, Action<string> onStderrLine = null, string script = null)
    {
        var info = new ProcessStartInfo(FileAt(@"deps\python\python.exe"),
             "-B " + Quote(script ?? FileAt(update ? @"portable\update.py" : @"portable\support.py")) + " " + command);
        info.WorkingDirectory = Root;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        info.StandardOutputEncoding = Utf8;
        info.StandardErrorEncoding = Utf8;
        var outBuf = new StringBuilder();
        var errBuf = new StringBuilder();
        var gate = new object();
        using (var process = new Process())
        {
            process.StartInfo = info;
            process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e)
            {
                if (e.Data != null) lock (gate) { outBuf.AppendLine(e.Data); }
            };
            process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
            {
                if (e.Data == null) return;
                lock (gate) { errBuf.AppendLine(e.Data); }
                if (onStderrLine != null) onStderrLine(e.Data);
            };
            process.Start();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            process.WaitForExit();
            string combined = outBuf.ToString() + errBuf.ToString();
            Trace(command + " exit=" + process.ExitCode + Environment.NewLine + combined);
            if (process.ExitCode != 0) throw new Exception(combined);
            return process.ExitCode;
        }
    }

    static void MigrateUpdater(bool installShell)
    {
        string temp = Path.Combine(Path.GetTempPath(), "OpenSmash-migrate-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(temp);
        try
        {
            string script = Path.Combine(temp, "update.py");
            using (var resource = System.Reflection.Assembly.GetExecutingAssembly().GetManifestResourceStream("OpenSmash.portable_update.py"))
            using (var output = File.Create(script))
            {
                if (resource == null) throw new Exception("Missing embedded Lite updater.");
                resource.CopyTo(output);
            }
            string command = "migrate --root " + Quote(Root);
            if (installShell) command += " --bootstrap " + Quote(System.Reflection.Assembly.GetExecutingAssembly().Location);
            if (installShell)
                Support("recover --root " + Quote(Root), true, null, script);
            Support(command, true, null, script);
        }
        finally { try { Directory.Delete(temp, true); } catch { } }
    }

    static void RunPrepareWithSplash()
    {
        Exception failure = null;
        using (var form = new Form())
        {
            form.Text = "OpenSmash Lite";
            form.FormBorderStyle = FormBorderStyle.FixedDialog;
            form.StartPosition = FormStartPosition.CenterScreen;
            form.MaximizeBox = false;
            form.MinimizeBox = false;
            form.ControlBox = false;
            form.ClientSize = new Size(420, 120);

            var title = new Label();
            title.Text = "首次启动：正在释放预编译着色器缓存，请稍候...";
            title.SetBounds(20, 18, 380, 24);

            var bar = new ProgressBar();
            bar.Style = ProgressBarStyle.Marquee;
            bar.MarqueeAnimationSpeed = 30;
            bar.SetBounds(20, 48, 380, 22);

            var detail = new Label();
            detail.Text = "正在准备...";
            detail.SetBounds(20, 80, 380, 22);

            form.Controls.Add(title);
            form.Controls.Add(bar);
            form.Controls.Add(detail);

            form.Shown += delegate
            {
                var worker = new Thread(delegate()
                {
                    try
                    {
                        Support("prepare", false, delegate(string line)
                        {
                            if (!line.StartsWith("SEED ")) return;
                            string[] parts = line.Split(' ');
                            int done, total;
                            if (parts.Length < 3 || !int.TryParse(parts[1], out done) || !int.TryParse(parts[2], out total))
                                return;
                            try
                            {
                                form.BeginInvoke((Action)delegate
                                {
                                    if (form.IsDisposed) return;
                                    if (total > 0)
                                    {
                                        if (bar.Style != ProgressBarStyle.Continuous)
                                        {
                                            bar.Style = ProgressBarStyle.Continuous;
                                            bar.Minimum = 0;
                                            bar.Maximum = 100;
                                        }
                                        int pct = (int)Math.Max(0, Math.Min(100, (long)done * 100 / total));
                                        bar.Value = pct;
                                        detail.Text = string.Format("已释放 {0:N0} / {1:N0}", done, total);
                                    }
                                    else
                                    {
                                        detail.Text = string.Format("已释放 {0:N0}", done);
                                    }
                                });
                            }
                            catch { }
                        });
                    }
                    catch (Exception ex)
                    {
                        failure = ex;
                    }
                    finally
                    {
                        try
                        {
                            form.BeginInvoke((Action)delegate
                            {
                                if (!form.IsDisposed) form.Close();
                            });
                        }
                        catch { }
                    }
                });
                worker.IsBackground = true;
                worker.Start();
            };

            Application.Run(form);
        }
        if (failure != null) throw failure;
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
        bool migration = Array.IndexOf(args, "--migrate") >= 0 ||
            Path.GetFileNameWithoutExtension(System.Reflection.Assembly.GetExecutingAssembly().Location).StartsWith("OpenSmash-Migrate", StringComparison.OrdinalIgnoreCase);
        if (migration) args = new[] { "--lite-update" };
        bool check = Array.IndexOf(args, "--check") >= 0;
        bool cli = Array.IndexOf(args, "--lite-update") >= 0 || Array.IndexOf(args, "--lite-check") >= 0;
        bool quiet = check || cli;
        Mutex instance = null;
        bool ownsInstance = false;
        try
        {
            string identity;
            using (var hash = SHA256.Create())
                identity = BitConverter.ToString(hash.ComputeHash(Utf8.GetBytes(Root.ToUpperInvariant()))).Replace("-", "");
            instance = new Mutex(false, @"Local\OpenSmashPortable-" + identity);
            try { ownsInstance = instance.WaitOne(0); }
            catch (AbandonedMutexException) { ownsInstance = true; }
            if (!ownsInstance)
            {
                if (!quiet || migration)
                    MessageBox.Show("此目录的 OpenSmash 已在运行。请关闭游戏和启动器后重试。", "OpenSmash Portable", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return 2;
            }
            Directory.SetCurrentDirectory(Root);
            Directory.CreateDirectory(FileAt("portable"));
            Directory.CreateDirectory(FileAt(@"portable\settings"));
            Trace("bootstrap=" + System.Reflection.Assembly.GetExecutingAssembly().Location + " migration=" + migration);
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
            MigrateUpdater(migration);
            if (File.Exists(FileAt(@"portable\updates\pending.json"))) Support("apply", true);
            if (migration)
            {
                // Old distributed GUI builds may not implement the headless update flags.
                // Own the whole migration here instead of depending on their command line.
                Support("stage", true);
                Support("apply", true);
                // A 2.1.0 release can carry an older shell. Keep this repair after applying it.
                MigrateUpdater(true);
                return 0;
            }
            if (check) { Support("check"); return 0; }
            if (cli && File.ReadAllText(FileAt(@"portable\support.py"), Utf8).Contains("--no-seed")) Support("prepare --no-seed");
            else if (!quiet && File.Exists(FileAt(@"dump\shadercache\seed.tar.zst"))) RunPrepareWithSplash();
            else Support("prepare");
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
            Trace("launcher=" + launch.FileName + " args=" + forwarded + " portable=" + Environment.GetEnvironmentVariable("OPENSMASH_PORTABLE"));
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
            if (!quiet || migration) MessageBox.Show("启动失败，请查看 portable\\bootstrap-error.log。\n\n" + error.Message, "OpenSmash Portable", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            if (ownsInstance) instance.ReleaseMutex();
            if (instance != null) instance.Dispose();
        }
    }
}
