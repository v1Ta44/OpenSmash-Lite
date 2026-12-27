using System;
using System.IO;
using System.Linq;
using OpenSmash.Core;

static partial class Program
{
    static void NativeCompilerChecks()
    {
        var compiler = new NativeCompiler("python", Path.GetTempPath());

        var statusCmd = compiler.StatusCommand();
        Check(statusCmd.ArgumentList.Contains("status") && statusCmd.ArgumentList.Contains("--json"),
            "native compiler: status command passes status --json");

        var installCmd = compiler.InstallCommand(acceptLicense: true, llvmArchive: @"C:\tmp\llvm.tar.zst");
        Check(installCmd.ArgumentList.Contains("install")
              && installCmd.ArgumentList.Contains("--accept-license")
              && installCmd.ArgumentList.Contains("--llvm-archive")
              && installCmd.ArgumentList.Contains(@"C:\tmp\llvm.tar.zst"),
            "native compiler: install command passes accept-license and llvm-archive");

        var installNoLicense = compiler.InstallCommand(acceptLicense: false);
        Check(!installNoLicense.ArgumentList.Contains("--accept-license")
              && !installNoLicense.ArgumentList.Contains("--llvm-archive"),
            "native compiler: install command omits optional flags when unset");

        var removeCmd = compiler.RemoveCommand();
        Check(removeCmd.ArgumentList.Contains("remove"),
            "native compiler: remove command passes remove");

        string json = """
        {
          "ready": false,
          "bundled_ready": false,
          "toolchain": "",
          "clang": "",
          "llvm": {
            "installed": false,
            "present": false,
            "version": "",
            "expected_version": "23.1.3",
            "missing": [],
            "disk_bytes": 0,
            "url": "https://example.com/llvm.tar.zst",
            "asset": "clang+llvm-23.1.3-x86_64-pc-windows-msvc.tar.zst",
            "sha256": "abc",
            "size": 123
          },
          "msvc": {
            "installed": false,
            "present": false,
            "msvc": "",
            "sdk": "",
            "visual_studio": "",
            "missing": [],
            "disk_bytes": 0,
            "license": "",
            "license_accepted": ""
          },
          "download_mb_estimate": 575,
          "disk_mb_estimate": 560
        }
        """;
        var state = NativeCompiler.ParseStatus(json);
        Check(!state.Ready && !state.BundledReady && state.NeedsLicensePrompt && !state.HasBundledFiles,
            "native compiler: parses uninstalled status");
        Check(state.ExpectedLlvmVersion == "23.1.3" && state.LicenseUrl == NativeCompiler.DefaultLicenseUrl,
            "native compiler: default license url fallback");

        Check(NativeCompiler.IsMissingCompilerError("COMPILER_MISSING: foo"),
            "native compiler: detects COMPILER_MISSING");
        Check(NativeCompiler.IsMissingCompilerError("No compiler (clang-cl.exe) was found."),
            "native compiler: detects clang-cl not found");
        Check(!NativeCompiler.IsMissingCompilerError("Game relink blocked"),
            "native compiler: does not misclassify relink guard");

        Check(NativeCompiler.ParseProgressLine("    LLVM: 50% of 276 MB").Progress == 27,
            "native compiler: parses LLVM download percentage");
        Check(NativeCompiler.ParseProgressLine("  using local LLVM archive (SHA-256 verified)").Progress == 42,
            "native compiler: parses local archive step");
        Check(NativeCompiler.ParseProgressLine("  trying them on a test program").Progress == 94,
            "native compiler: parses verification step");
        Check(NativeCompiler.ParseProgressLine("Done in 12 s").Progress == 100,
            "native compiler: parses done step");
        Check(NativeCompiler.ParseProgressLine("unrelated log line").Progress == null,
            "native compiler: ignores unrelated lines");
    }
}
