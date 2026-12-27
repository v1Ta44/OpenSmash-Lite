#nullable enable
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace OpenSmash.Core;

public sealed class NativeCompiler(string python, string repository)
{
    public const string DefaultLicenseUrl = "https://go.microsoft.com/fwlink/?LinkId=2327714";

    public sealed record State(
        bool Ready,
        bool BundledReady,
        string Toolchain,
        string Clang,
        bool LlvmInstalled,
        bool LlvmPresent,
        string LlvmVersion,
        string ExpectedLlvmVersion,
        string LlvmAsset,
        string LlvmUrl,
        string LlvmSha256,
        long LlvmDiskBytes,
        bool MsvcInstalled,
        bool MsvcPresent,
        string MsvcVersion,
        string SdkVersion,
        long MsvcDiskBytes,
        string LicenseUrl,
        bool LicenseAccepted,
        int DownloadMbEstimate,
        int DiskMbEstimate)
    {
        public bool NeedsLicensePrompt => !MsvcInstalled || !LicenseAccepted;
        public bool HasBundledFiles => LlvmPresent || MsvcPresent;
        public long TotalDiskBytes => LlvmDiskBytes + MsvcDiskBytes;
    }

    static string GetString(JsonElement obj, string name, string fallback = "") =>
        obj.TryGetProperty(name, out var prop) && prop.ValueKind == JsonValueKind.String
            ? prop.GetString() ?? fallback
            : fallback;

    static bool GetBool(JsonElement obj, string name) =>
        obj.TryGetProperty(name, out var prop) && prop.ValueKind is JsonValueKind.True or JsonValueKind.False
            && prop.GetBoolean();

    static long GetInt64(JsonElement obj, string name) =>
        obj.TryGetProperty(name, out var prop) && prop.ValueKind == JsonValueKind.Number
            ? prop.GetInt64()
            : 0;

    static int GetInt32(JsonElement obj, string name, int fallback = 0) =>
        obj.TryGetProperty(name, out var prop) && prop.ValueKind == JsonValueKind.Number
            ? prop.GetInt32()
            : fallback;

    public static State ParseStatus(string output)
    {
        using var doc = JsonDocument.Parse(output);
        var root = doc.RootElement;
        if (root.TryGetProperty("error", out var error))
            throw new InvalidOperationException(error.GetString());

        var llvm = root.GetProperty("llvm");
        var msvc = root.GetProperty("msvc");
        string licenseUrl = GetString(msvc, "license");
        string licenseAccepted = GetString(msvc, "license_accepted");

        return new State(
            Ready: GetBool(root, "ready"),
            BundledReady: GetBool(root, "bundled_ready"),
            Toolchain: GetString(root, "toolchain"),
            Clang: GetString(root, "clang"),
            LlvmInstalled: GetBool(llvm, "installed"),
            LlvmPresent: GetBool(llvm, "present"),
            LlvmVersion: GetString(llvm, "version"),
            ExpectedLlvmVersion: GetString(llvm, "expected_version"),
            LlvmAsset: GetString(llvm, "asset"),
            LlvmUrl: GetString(llvm, "url"),
            LlvmSha256: GetString(llvm, "sha256"),
            LlvmDiskBytes: GetInt64(llvm, "disk_bytes"),
            MsvcInstalled: GetBool(msvc, "installed"),
            MsvcPresent: GetBool(msvc, "present"),
            MsvcVersion: GetString(msvc, "msvc"),
            SdkVersion: GetString(msvc, "sdk"),
            MsvcDiskBytes: GetInt64(msvc, "disk_bytes"),
            LicenseUrl: string.IsNullOrEmpty(licenseUrl) ? DefaultLicenseUrl : licenseUrl,
            LicenseAccepted: !string.IsNullOrEmpty(licenseAccepted),
            DownloadMbEstimate: GetInt32(root, "download_mb_estimate", 575),
            DiskMbEstimate: GetInt32(root, "disk_mb_estimate", 560));
    }

    public static bool IsMissingCompilerError(string? message)
    {
        if (string.IsNullOrEmpty(message)) return false;
        return message.Contains("COMPILER_MISSING", StringComparison.OrdinalIgnoreCase)
            || message.Contains("No compiler (clang-cl.exe) was found", StringComparison.OrdinalIgnoreCase);
    }

    static readonly Regex LlvmPct = new(@"LLVM:\s*(\d+)%", RegexOptions.Compiled);
    static readonly Regex MsiPct = new(@"the C runtime and the SDK's \.msi files:\s*(\d+)%", RegexOptions.Compiled);
    static readonly Regex CabPct = new(@"the SDK's \d+ \.cab files:\s*(\d+)%", RegexOptions.Compiled);

    public static (int? Progress, string? Step) ParseProgressLine(string line)
    {
        if (string.IsNullOrEmpty(line)) return (null, null);

        var m = LlvmPct.Match(line);
        if (m.Success && int.TryParse(m.Groups[1].Value, out int lp))
            return (10 + Math.Clamp(lp, 0, 100) * 35 / 100, "Downloading LLVM compiler...");

        m = MsiPct.Match(line);
        if (m.Success && int.TryParse(m.Groups[1].Value, out int mp))
            return (50 + Math.Clamp(mp, 0, 100) * 15 / 100, "Downloading Microsoft CRT & Windows SDK...");

        m = CabPct.Match(line);
        if (m.Success && int.TryParse(m.Groups[1].Value, out int cp))
            return (65 + Math.Clamp(cp, 0, 100) * 15 / 100, "Downloading Windows SDK components...");

        if (line.Contains("reading Microsoft's package manifest", StringComparison.OrdinalIgnoreCase))
            return (5, "Reading Microsoft package manifest...");
        if (line.Contains("downloading LLVM", StringComparison.OrdinalIgnoreCase))
            return (10, "Downloading LLVM compiler...");
        if (line.Contains("using local LLVM archive", StringComparison.OrdinalIgnoreCase))
            return (42, "Using local LLVM archive...");
        if (line.Contains("SHA-256 matches the release; unpacking", StringComparison.OrdinalIgnoreCase))
            return (46, "Unpacking LLVM compiler...");
        if (line.Contains("downloading Microsoft's C runtime", StringComparison.OrdinalIgnoreCase))
            return (50, "Downloading Microsoft CRT & Windows SDK...");
        if (line.Contains("unpacking them (msiexec", StringComparison.OrdinalIgnoreCase))
            return (84, "Unpacking Windows SDK...");
        if (line.Contains("trying them on a test program", StringComparison.OrdinalIgnoreCase))
            return (94, "Verifying compiler...");
        if (line.Contains("Done in ", StringComparison.OrdinalIgnoreCase))
            return (100, "Compiler ready");

        return (null, null);
    }

    ProcessStartInfo BaseCommand()
    {
        var start = new ProcessStartInfo(python)
        {
            WorkingDirectory = repository,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };
        start.Environment["PYTHONUTF8"] = "1";
        start.Environment["PYTHONUNBUFFERED"] = "1";
        start.ArgumentList.Add("-B");
        start.ArgumentList.Add(Path.Combine(repository, "tools", "msvc_deps.py"));
        return start;
    }

    public ProcessStartInfo StatusCommand()
    {
        var start = BaseCommand();
        start.ArgumentList.Add("status");
        start.ArgumentList.Add("--json");
        return start;
    }

    public ProcessStartInfo InstallCommand(bool acceptLicense, string? llvmArchive = null)
    {
        var start = BaseCommand();
        start.ArgumentList.Add("install");
        if (acceptLicense)
            start.ArgumentList.Add("--accept-license");
        if (!string.IsNullOrEmpty(llvmArchive))
        {
            start.ArgumentList.Add("--llvm-archive");
            start.ArgumentList.Add(llvmArchive);
        }
        return start;
    }

    public ProcessStartInfo RemoveCommand()
    {
        var start = BaseCommand();
        start.ArgumentList.Add("remove");
        return start;
    }

    public async Task<State> GetStatusAsync()
    {
        using var process = Process.Start(StatusCommand()) ?? throw new InvalidOperationException("Cannot start Python");
        var output = process.StandardOutput.ReadToEndAsync();
        var errors = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync().ConfigureAwait(false);
        string text = await output.ConfigureAwait(false);
        string diagnostics = await errors.ConfigureAwait(false);
        if (process.ExitCode != 0)
            throw new InvalidOperationException(string.IsNullOrWhiteSpace(diagnostics) ? text : diagnostics);
        if (string.IsNullOrWhiteSpace(text))
            throw new InvalidOperationException(diagnostics);
        return ParseStatus(text);
    }

    static async Task<int> RunStreamingAsync(ProcessStartInfo start, Action<string>? onLine, CancellationToken ct)
    {
        using var process = new Process { StartInfo = start };
        process.OutputDataReceived += (_, e) => { if (e.Data != null) onLine?.Invoke(e.Data); };
        process.ErrorDataReceived += (_, e) => { if (e.Data != null) onLine?.Invoke(e.Data); };
        if (!process.Start())
            throw new InvalidOperationException("Cannot start Python");
        process.BeginOutputReadLine();
        process.BeginErrorReadLine();
        using var reg = ct.Register(() =>
        {
            try
            {
                if (!process.HasExited)
                    process.Kill(entireProcessTree: true);
            }
            catch { }
        });
        await process.WaitForExitAsync(CancellationToken.None).ConfigureAwait(false);
        return process.ExitCode;
    }

    public Task<int> RunInstallAsync(bool acceptLicense, string? llvmArchive, Action<string>? onLine, CancellationToken ct = default) =>
        RunStreamingAsync(InstallCommand(acceptLicense, llvmArchive), onLine, ct);

    public Task<int> RunRemoveAsync(Action<string>? onLine) =>
        RunStreamingAsync(RemoveCommand(), onLine, CancellationToken.None);
}
