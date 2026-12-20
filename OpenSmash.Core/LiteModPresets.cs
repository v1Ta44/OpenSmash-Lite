using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;

namespace OpenSmash.Core;

// The launcher can only request no-relink operations. Keep the CLI escape hatch explicit.
public sealed class LiteModPresets(string python, string repository)
{
    public sealed record State(string Version, bool Installed, bool Verified, bool Enabled, string CoreSummary);

    public static State Parse(string output)
    {
        using var json = JsonDocument.Parse(output);
        var root = json.RootElement;
        if (root.TryGetProperty("error", out var error)) throw new InvalidOperationException(error.GetString());
        string summary = string.Join("\n", root.GetProperty("core").EnumerateArray().Select(lib =>
            $"{lib.GetProperty("name").GetString()}  {lib.GetProperty("status").GetString()}"));
        return new State(root.GetProperty("version").GetString(), root.GetProperty("installed").GetBoolean(),
            root.GetProperty("verified").GetBoolean(), root.GetProperty("enabled").GetBoolean(), summary);
    }

    public ProcessStartInfo Command(string action, string source = null)
    {
        if (action is not ("enable" or "disable" or "status" or "prepare"))
            throw new ArgumentException("Unknown preset action", nameof(action));
        var start = new ProcessStartInfo(python)
        {
            WorkingDirectory = repository, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        start.Environment["PYTHONUTF8"] = "1";
        start.ArgumentList.Add("-B");
        start.ArgumentList.Add(Path.Combine(repository, "tools", "lite_presets.py"));
        start.ArgumentList.Add(action);
        if (action != "status") start.ArgumentList.Add(action == "prepare" ? "core" : "training");
        start.ArgumentList.Add("--tree");
        start.ArgumentList.Add(repository);
        if (!string.IsNullOrEmpty(source))
        {
            start.ArgumentList.Add(Directory.Exists(source) ? "--from-dir" : "--from-zip");
            start.ArgumentList.Add(source);
        }
        return start;
    }

    public async Task<State> RunAsync(string action, string source = null)
    {
        using var process = Process.Start(Command(action, source)) ?? throw new InvalidOperationException("Cannot start Python");
        var output = process.StandardOutput.ReadToEndAsync();
        var errors = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync().ConfigureAwait(false);
        string text = await output.ConfigureAwait(false);
        string diagnostics = await errors.ConfigureAwait(false);
        if (string.IsNullOrWhiteSpace(text)) throw new InvalidOperationException(diagnostics);
        var result = Parse(text);
        if (process.ExitCode != 0) throw new InvalidOperationException(diagnostics);
        return result;
    }
}
