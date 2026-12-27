// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;

namespace OpenSmash.Core
{
    // The bootstrap owns the swap. The running WinForms executable can only check or stage.
    public static class PortableUpdate
    {
        public sealed record Progress(string Phase, int Percent, string File = "", long Done = 0, long Total = 0);

        public static Progress ParseProgressLine(string line)
        {
            if (string.IsNullOrEmpty(line) || !line.StartsWith("PROGRESS ", StringComparison.Ordinal))
                return null;
            try
            {
                using var doc = JsonDocument.Parse(line.Substring("PROGRESS ".Length));
                var root = doc.RootElement;
                if (root.ValueKind != JsonValueKind.Object) return null;
                if (!root.TryGetProperty("phase", out var phaseEl) || phaseEl.ValueKind != JsonValueKind.String)
                    return null;
                if (!root.TryGetProperty("percent", out var pctEl) || !pctEl.TryGetInt32(out int pct))
                    return null;
                string file = root.TryGetProperty("file", out var fileEl) && fileEl.ValueKind == JsonValueKind.String
                    ? fileEl.GetString() ?? ""
                    : "";
                long done = root.TryGetProperty("done", out var doneEl) && doneEl.TryGetInt64(out long d) ? d : 0;
                long total = root.TryGetProperty("total", out var totalEl) && totalEl.TryGetInt64(out long t) ? t : 0;
                return new Progress(phaseEl.GetString() ?? "", Math.Clamp(pct, 0, 100), file, done, total);
            }
            catch (JsonException)
            {
                return null;
            }
        }
        // The managed UI cannot replace itself. Direct starts must enter through the shell.
        public static ProcessStartInfo BootstrapStartInfo(string root, string[] args, string exePath = null, string portableMode = null)
        {
            if (!File.Exists(Path.Combine(root, "portable-manifest.json")) ||
                !string.Equals(Path.GetFileName(exePath ?? Updater.ExePath), "OpenSmash.Launcher.exe", StringComparison.OrdinalIgnoreCase) ||
                (portableMode ?? Environment.GetEnvironmentVariable("OPENSMASH_PORTABLE")) == "1") return null;
            string shell = Path.Combine(root, "OpenSmash.exe");
            if (!File.Exists(shell)) throw new IOException("便携版启动外壳 OpenSmash.exe 缺失，请使用正式发行页的迁移工具修复。");
            var start = new ProcessStartInfo(shell) { WorkingDirectory = root, UseShellExecute = false };
            foreach (string arg in args) start.ArgumentList.Add(arg);
            return start;
        }

        public static bool IsPortable(string root) =>
            File.Exists(Path.Combine(root, "portable-manifest.json")) ||
            File.Exists(Path.Combine(root, "portable", "update.json")) ||
            string.Equals(Path.GetFileName(Updater.ExePath), "OpenSmash.Launcher.exe", StringComparison.OrdinalIgnoreCase);

        public static async Task EnsureUpdaterAsync(string root)
        {
            if (!File.Exists(Path.Combine(root, "portable-manifest.json"))) return;
            string temp = Path.Combine(Path.GetTempPath(), "OpenSmash-migrate-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(temp);
            try
            {
                string script = Path.Combine(temp, "update.py");
                using (var resource = typeof(PortableUpdate).Assembly.GetManifestResourceStream("OpenSmash.Core.portable_update.py")
                       ?? throw new IOException("Missing embedded Lite updater."))
                using (var output = File.Create(script)) await resource.CopyToAsync(output).ConfigureAwait(false);
                var start = new ProcessStartInfo(Path.Combine(root, "deps", "python", "python.exe"))
                {
                    WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                    RedirectStandardOutput = true, RedirectStandardError = true
                };
                foreach (var arg in new[] { "-B", script, "migrate", "--root", root }) start.ArgumentList.Add(arg);
                using var process = Process.Start(start) ?? throw new IOException("Could not start updater migration.");
                var stdout = process.StandardOutput.ReadToEndAsync();
                var stderr = process.StandardError.ReadToEndAsync();
                await process.WaitForExitAsync().ConfigureAwait(false);
                Updater.Log(root, (await stdout).Trim());
                if (process.ExitCode != 0) throw new IOException((await stderr).Trim());
            }
            finally { try { Directory.Delete(temp, true); } catch { } }
        }

        public static async Task<string> RunAsync(string root, bool stage, Action<Progress> onProgress = null)
        {
            if (!IsPortable(root)) throw new InvalidOperationException("No portable installation.");
            if (Updater.Off) return "Updates disabled";
            if (stage) onProgress?.Invoke(new Progress("preparing", 1));
            await EnsureUpdaterAsync(root).ConfigureAwait(false);
            var start = new ProcessStartInfo(Path.Combine(root, "deps", "python", "python.exe"))
            {
                WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            if (stage || onProgress != null)
                start.Environment["OPENSMASH_UPDATE_PROGRESS"] = "1";
            start.ArgumentList.Add("-B");
            start.ArgumentList.Add(Path.Combine(root, "portable", "update.py"));
            start.ArgumentList.Add(stage ? "stage" : "check");
            using var process = Process.Start(start) ?? throw new IOException("Could not start the Lite updater.");
            var output = process.StandardOutput.ReadToEndAsync();
            var errorLines = new StringBuilder();
            string line;
            while ((line = await process.StandardError.ReadLineAsync().ConfigureAwait(false)) != null)
            {
                var parsed = ParseProgressLine(line);
                if (parsed != null)
                {
                    onProgress?.Invoke(parsed);
                    continue;
                }
                errorLines.AppendLine(line);
            }
            await process.WaitForExitAsync().ConfigureAwait(false);
            string result = (await output).Trim();
            string problem = errorLines.ToString().Trim();
            Updater.Log(root, "Lite " + result + problem);
            if (process.ExitCode != 0) throw new IOException(problem);
            return result;
        }
    }
}
