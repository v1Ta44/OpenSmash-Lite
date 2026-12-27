using System.Diagnostics;
using OpenSmash.Core;

namespace OpenSmash.Launcher;

public partial class LauncherForm
{
    NativeCompiler.State? _compiler;
    bool _compilerChecking;
    bool _compilerBusy;
    string? _compilerConfirmMode;   // "install", "offline", "remove", or null
    string? _compilerOfflineArchive;
    CancellationTokenSource? _compilerCts;

    void ResetCompilerConfirm()
    {
        _compilerConfirmMode = null;
        _compilerOfflineArchive = null;
    }

    async Task RefreshCompilerStatusAsync()
    {
        if (_compilerChecking) return;
        string script = Path.Combine(_repo, "tools", "msvc_deps.py");
        if (string.IsNullOrWhiteSpace(_pythonExe) || !File.Exists(script))
            return;
        _compilerChecking = true;
        Invalidate();
        try
        {
            var service = new NativeCompiler(_pythonExe, _repo);
            var state = await service.GetStatusAsync();
            if (!IsDisposed) _compiler = state;
        }
        catch (Exception ex)
        {
            if (!IsDisposed)
                _setupLog = ex.Message;
        }
        finally
        {
            _compilerChecking = false;
            if (!IsDisposed) Invalidate();
        }
    }

    void AppendCompilerLog(string line)
    {
        if (string.IsNullOrWhiteSpace(line) || IsDisposed) return;
        var (pct, step) = NativeCompiler.ParseProgressLine(line);
        if (pct.HasValue) _setupProgress = Math.Max(_setupProgress, pct.Value);
        if (step != null) _setupStep = step;
        _setupLog = string.IsNullOrEmpty(_setupLog) ? line : _setupLog + "\n" + line;
        Invalidate();
    }

    async Task RunCompilerInstallAsync(string? llvmArchive)
    {
        if (_compilerBusy || _setupModding || _modsBusy) return;
        if (LibraryGameRunning())
        {
            UiLocale.Message("Close the game before changing plugins.", "OpenSmash");
            return;
        }
        _compilerBusy = true;
        _setupModding = true;
        _setupProgress = 2;
        _setupStep = string.IsNullOrEmpty(llvmArchive)
            ? "Installing NRO Plugin Compiler"
            : "Installing NRO Plugin Compiler (offline LLVM)";
        _setupLog = string.IsNullOrEmpty(llvmArchive)
            ? "Starting compiler setup..."
            : $"Starting compiler setup with local LLVM archive: {Path.GetFileName(llvmArchive)}";
        _compilerCts = new CancellationTokenSource();
        Invalidate();
        int exitCode = 1;
        try
        {
            var service = new NativeCompiler(_pythonExe, _repo);
            exitCode = await service.RunInstallAsync(
                acceptLicense: true,
                llvmArchive: llvmArchive,
                onLine: line =>
                {
                    if (!IsDisposed)
                    {
                        try { BeginInvoke(() => AppendCompilerLog(line)); } catch { }
                    }
                },
                ct: _compilerCts.Token);
            if (exitCode == 0)
            {
                _setupProgress = 100;
                _setupStep = "Compiler ready";
                PlayDone();
            }
            else if (exitCode == 2)
            {
                _setupStep = "License declined";
            }
            else
            {
                _setupStep = "Compiler setup failed";
                if (!_compilerCts.IsCancellationRequested)
                    UiLocale.Message("Compiler setup failed. Check the setup log for details.", "OpenSmash Mods");
            }
        }
        catch (Exception ex)
        {
            _setupStep = "Compiler setup failed";
            _setupLog += "\n" + ex.Message;
            UiLocale.Message(ex.Message, "OpenSmash Mods");
        }
        finally
        {
            _compilerCts?.Dispose();
            _compilerCts = null;
            _compilerBusy = false;
            _setupModding = false;
            if (!IsDisposed)
            {
                _ = RefreshCompilerStatusAsync();
                Invalidate();
            }
        }
    }

    async Task RunCompilerRemoveAsync()
    {
        if (_compilerBusy || _setupModding || _modsBusy) return;
        if (LibraryGameRunning())
        {
            UiLocale.Message("Close the game before changing plugins.", "OpenSmash");
            return;
        }
        _compilerBusy = true;
        _setupModding = true;
        _setupProgress = 20;
        _setupStep = "Removing bundled compiler";
        _setupLog = "Removing deps\\llvm and deps\\msvc...";
        Invalidate();
        try
        {
            var service = new NativeCompiler(_pythonExe, _repo);
            int exitCode = await service.RunRemoveAsync(line =>
            {
                if (!IsDisposed)
                {
                    try { BeginInvoke(() => AppendCompilerLog(line)); } catch { }
                }
            });
            _setupProgress = exitCode == 0 ? 100 : _setupProgress;
            _setupStep = exitCode == 0 ? "Bundled compiler removed" : "Remove failed";
        }
        catch (Exception ex)
        {
            _setupStep = "Remove failed";
            _setupLog += "\n" + ex.Message;
            UiLocale.Message(ex.Message, "OpenSmash Mods");
        }
        finally
        {
            _compilerBusy = false;
            _setupModding = false;
            if (!IsDisposed)
            {
                _ = RefreshCompilerStatusAsync();
                Invalidate();
            }
        }
    }

    bool CompilerKey(KeyEventArgs e)
    {
        if (_view != "setup_modding" || _compilerConfirmMode == null) return false;
        if (e.KeyCode == Keys.Escape)
        {
            ResetCompilerConfirm();
            Invalidate();
            return true;
        }
        return false;
    }

    bool ActivateCompilerHit(string id)
    {
        if (!id.StartsWith("compiler:")) return false;
        if (id == "compiler:cancel")
        {
            ResetCompilerConfirm();
            Invalidate();
            return true;
        }
        if (id == "compiler:license")
        {
            string url = _compiler?.LicenseUrl;
            if (string.IsNullOrEmpty(url)) url = NativeCompiler.DefaultLicenseUrl;
            try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); }
            catch (Exception ex) { UiLocale.Message(ex.Message, "OpenSmash Mods"); }
            return true;
        }
        if (Busy) return true;
        if (LibraryGameRunning())
        {
            UiLocale.Message("Close the game before changing plugins.", "OpenSmash");
            return true;
        }
        switch (id)
        {
            case "compiler:install":
                if (_compiler != null && !_compiler.NeedsLicensePrompt)
                {
                    ResetCompilerConfirm();
                    _ = RunCompilerInstallAsync(null);
                }
                else
                {
                    _compilerOfflineArchive = null;
                    _compilerConfirmMode = "install";
                }
                break;
            case "compiler:offline":
                using (var dlg = new OpenFileDialog
                {
                    Filter = "LLVM Archive (*.tar.zst)|*.tar.zst|All files (*.*)|*.*",
                    Title = UiLocale.Text("Select clang+llvm-23.1.3-x86_64-pc-windows-msvc.tar.zst"),
                })
                {
                    if (dlg.ShowDialog(this) == DialogResult.OK)
                    {
                        if (_compiler != null && !_compiler.NeedsLicensePrompt)
                        {
                            ResetCompilerConfirm();
                            _ = RunCompilerInstallAsync(dlg.FileName);
                        }
                        else
                        {
                            _compilerOfflineArchive = dlg.FileName;
                            _compilerConfirmMode = "offline";
                        }
                    }
                }
                break;
            case "compiler:remove":
                _compilerConfirmMode = "remove";
                break;
            case "compiler:confirm":
                string? mode = _compilerConfirmMode;
                string? archive = _compilerOfflineArchive;
                ResetCompilerConfirm();
                if (mode == "remove") _ = RunCompilerRemoveAsync();
                else if (mode is "install" or "offline") _ = RunCompilerInstallAsync(archive);
                break;
        }
        Invalidate();
        return true;
    }

    void PromptMissingCompiler(string errorMessage)
    {
        if (!NativeCompiler.IsMissingCompilerError(errorMessage))
        {
            UiLocale.Message(errorMessage, "OpenSmash");
            return;
        }
        var choice = MessageBox.Show(
            this,
            UiLocale.Text("This mod contains a new .nro code plugin that needs the NRO plugin compiler. Open TRAINING & PLUGINS to install it now?"),
            UiLocale.Text("OpenSmash Mods"),
            MessageBoxButtons.YesNo,
            MessageBoxIcon.Information);
        if (choice == DialogResult.Yes) GoView("setup_modding");
    }

    void PaintCompilerRow(Graphics g, float x, float y, float cw, float rowH)
    {
        float s = _s;
        bool ready = _compiler?.Ready == true;
        bool bundled = _compiler?.BundledReady == true;
        float badgeW;
        if (ready)
            badgeW = Badge(g, "READY", x, y + (rowH - 20 * s) / 2, Color.FromArgb(255, 34, 197, 94), Theme.Bg);
        else if (_compilerChecking)
            badgeW = Badge(g, "CHECKING", x, y + (rowH - 20 * s) / 2, Color.Empty, Theme.Muted, outline: true);
        else
            badgeW = Badge(g, "NOT INSTALLED", x, y + (rowH - 20 * s) / 2, Color.Empty, Theme.Muted, outline: true);

        string label;
        if (bundled)
            label = UiLocale.Format("NRO Plugin Compiler · LLVM {0} + MSVC {1}", _compiler!.LlvmVersion, _compiler.MsvcVersion);
        else if (ready)
            label = UiLocale.Text("NRO Plugin Compiler · System toolchain ready");
        else
            label = UiLocale.Text("NRO Plugin Compiler · Needed for new .nro code mods (~575 MB)");

        bool disabled = Busy;
        float btnH = 30 * s, btnY = y + (rowH - btnH) / 2;
        float rightUsed = 0;
        var bf = FB(12 * s, true);
        if (!ready)
        {
            string installText = "INSTALL COMPILER";
            string offlineText = "OFFLINE LLVM…";
            float wOffline = Theme.TextWidth(g, offlineText, bf, 1.1f * s) + 30 * s;
            float wInstall = Theme.TextWidth(g, installText, bf, 1.1f * s) + 30 * s;
            float xOffline = x + cw - wOffline;
            float xInstall = xOffline - 8 * s - wInstall;
            Theme.ButtonAnimated(g, installText, xInstall, btnY, wInstall, btnH, s, true,
                Hov("compiler:install", !disabled && _hover == "compiler:install"), !disabled, 12 * s, _alpha, press: Press("compiler:install"));
            if (!disabled) AddHit("compiler:install", xInstall, btnY, wInstall, btnH);
            Theme.ButtonAnimated(g, offlineText, xOffline, btnY, wOffline, btnH, s, false,
                Hov("compiler:offline", !disabled && _hover == "compiler:offline"), !disabled, 12 * s, _alpha, press: Press("compiler:offline"));
            if (!disabled) AddHit("compiler:offline", xOffline, btnY, wOffline, btnH);
            rightUsed = wInstall + wOffline + 20 * s;
        }
        else if (bundled)
        {
            string removeText = "REMOVE";
            float wRemove = Theme.TextWidth(g, removeText, bf, 1.1f * s) + 30 * s;
            float xRemove = x + cw - wRemove;
            Theme.ButtonAnimated(g, removeText, xRemove, btnY, wRemove, btnH, s, false,
                Hov("compiler:remove", !disabled && _hover == "compiler:remove"), !disabled, 12 * s, _alpha, press: Press("compiler:remove"));
            if (!disabled) AddHit("compiler:remove", xRemove, btnY, wRemove, btnH);
            rightUsed = wRemove + 12 * s;
        }

        float labelX = x + Math.Max(104 * s, badgeW + 14 * s);
        float labelW = Math.Max(40 * s, cw - (labelX - x) - rightUsed);
        Theme.DrawText(g, label, FB(14.5f * s), A(ready ? Theme.Text : Theme.Muted), labelX, y, labelW, rowH, localize: false);
        HLine(g, x, x + cw, y + rowH);
    }

    void PaintCompilerConfirm(Graphics g, float x, float y, float w, float h)
    {
        float s = _s;
        using (var panel = new SolidBrush(A(Theme.Bg3))) g.FillRectangle(panel, x, y, w, h);
        using (var stripe = new SolidBrush(A(_compilerConfirmMode == "remove" ? Theme.Warn : Theme.Accent)))
            g.FillRectangle(stripe, x, y, 3 * s, h);

        bool removing = _compilerConfirmMode == "remove";
        bool offline = _compilerConfirmMode == "offline";
        string title = removing
            ? "Remove bundled NRO Plugin Compiler?"
            : offline
                ? "Install with local LLVM archive?"
                : "Install NRO Plugin Compiler?";
        string detail = removing
            ? "Deletes deps\\llvm and deps\\msvc (~560 MB). Prebuilt plugins and asset mods keep working."
            : offline
                ? "Unpacks LLVM from the selected file and downloads Microsoft CRT & Windows SDK (~300 MB) after accepting Microsoft Build Tools terms. Standalone .nro DLLs only; plugins needing new game hooks stay blocked."
                : "Downloads Microsoft CRT & Windows SDK (~300 MB) and LLVM (~276 MB) after accepting Microsoft Build Tools terms. Standalone .nro DLLs only; plugins needing new game hooks stay blocked.";

        var bf = FB(12.5f * s, true);
        float btnH = 38 * s, btnY = y + (h - btnH) / 2;
        float cancelW = Math.Max(92 * s, Theme.TextWidth(g, "CANCEL", bf, 1.2f * s) + 32 * s);
        string confirmLabel = removing ? "REMOVE" : "ACCEPT & INSTALL";
        float confirmW = Math.Max(110 * s, Theme.TextWidth(g, confirmLabel, bf, 1.2f * s) + 36 * s);
        float licenseW = removing ? 0 : Math.Max(118 * s, Theme.TextWidth(g, "VIEW LICENSE", bf, 1.2f * s) + 30 * s);

        float right = x + w - 16 * s;
        float xCancel = right - cancelW;
        float xConfirm = xCancel - 10 * s - confirmW;
        float xLicense = xConfirm - 10 * s - licenseW;
        float textW = (removing ? xConfirm : xLicense) - (x + 20 * s) - 16 * s;

        Theme.DrawText(g, title, FB(15 * s, true), A(Theme.Text), x + 20 * s, y + 8 * s, Math.Max(60 * s, textW), 26 * s);
        Theme.DrawWrapped(g, detail, FB(12.5f * s), A(Theme.Muted), x + 20 * s, y + 34 * s, Math.Max(60 * s, textW), h - 40 * s);

        if (!removing)
        {
            Theme.ButtonAnimated(g, "VIEW LICENSE", xLicense, btnY, licenseW, btnH, s, false,
                Hov("compiler:license", _hover == "compiler:license"), true, 12.5f * s, _alpha, press: Press("compiler:license"));
            AddHit("compiler:license", xLicense, btnY, licenseW, btnH);
        }
        Theme.ButtonAnimated(g, confirmLabel, xConfirm, btnY, confirmW, btnH, s, true,
            Hov("compiler:confirm", _hover == "compiler:confirm"), true, 12.5f * s, _alpha, press: Press("compiler:confirm"));
        AddHit("compiler:confirm", xConfirm, btnY, confirmW, btnH);
        Theme.ButtonAnimated(g, "CANCEL", xCancel, btnY, cancelW, btnH, s, false,
            Hov("compiler:cancel", _hover == "compiler:cancel"), true, 12.5f * s, _alpha, press: Press("compiler:cancel"));
        AddHit("compiler:cancel", xCancel, btnY, cancelW, btnH);
    }
}
