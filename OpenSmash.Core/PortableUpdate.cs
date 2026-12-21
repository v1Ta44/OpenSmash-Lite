// SPDX-License-Identifier: GPL-3.0-or-later
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;

namespace OpenSmash.Core
{
    // The bootstrap owns the swap. The running WinForms executable can only check or stage.
    public static class PortableUpdate
    {
        public static bool IsPortable(string root) =>
            File.Exists(Path.Combine(root, "portable-manifest.json")) ||
            File.Exists(Path.Combine(root, "portable", "update.json")) ||
            string.Equals(Path.GetFileName(Updater.ExePath), "OpenSmash.Launcher.exe", StringComparison.OrdinalIgnoreCase);

        public static async Task<string> RunAsync(string root, bool stage)
        {
            if (!IsPortable(root)) throw new InvalidOperationException("No portable installation.");
            if (Updater.Off) return "Updates disabled";
            var start = new ProcessStartInfo(Path.Combine(root, "deps", "python", "python.exe"))
            {
                WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            start.ArgumentList.Add("-B");
            start.ArgumentList.Add(Path.Combine(root, "portable", "update.py"));
            start.ArgumentList.Add(stage ? "stage" : "check");
            using var process = Process.Start(start) ?? throw new IOException("Could not start the Lite updater.");
            var output = process.StandardOutput.ReadToEndAsync();
            var error = process.StandardError.ReadToEndAsync();
            await process.WaitForExitAsync().ConfigureAwait(false);
            string result = (await output).Trim();
            string problem = (await error).Trim();
            Updater.Log(root, "Lite " + result + problem);
            if (process.ExitCode != 0) throw new IOException(problem);
            return result;
        }
    }
}
