using System.Net.Http;
using OpenSmash.Core;
using OpenSmash.Launcher;

namespace OpenSmash;

// Keeps an already signed-in account session available to the official lobby ticket path.
public sealed partial class MainWindow
{
    Account? _account;
    string? _accountRoot;
    OnlinePass? _pass;
    Task? _accountResume;

    void AccountInit(string root)
    {
        if (_accountRoot == root && _account != null) return;
        _accountRoot = root;
        try { _account = new Account(root) { OpenBrowser = Commands.OpenPath }; }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or System.Text.Json.JsonException or ArgumentException) { _account = null; }
        if (_account?.Service.Configured == true && _backgroundActions) _accountResume = _account.ResumeAsync();
    }

    async Task<IReadOnlyDictionary<string, string>?> AccountPassForGame(string root)
    {
        if (_accountResume != null)
        {
            try { await _accountResume; }
            catch (Exception e) when (e is AccountException or HttpRequestException) { }
        }
        if (_account?.Service.Configured != true) return null;
        _pass?.Dispose();
        _pass = new OnlinePass(_account, root) { Log = s => Updater.Log(root, s) };
        if (!_account.SignedIn) { _pass.Remove(); return null; }
        return await _pass.WriteAsync()
            ? new Dictionary<string, string> { ["SSBU_ONLINE_TICKET_FILE"] = _pass.File }
            : null;
    }

    void AccountGameStarted()
    {
        if (_pass != null && File.Exists(_pass.File)) _pass.KeepFresh();
    }

    internal async Task<bool> AccountCrashReport(string root, DateTime started, int exit, string log)
    {
        if (!ExitCodeReport.On(Environment.GetEnvironmentVariable(ExitCodeReport.Variable)) || _account?.Service.Configured != true) return false;
        bool on;
        try { string f = Path.Combine(root, "config", "crash_reports.txt"); on = !(File.Exists(f) && File.ReadAllText(f).Trim().StartsWith("off", StringComparison.OrdinalIgnoreCase)); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { on = true; }
        try { return await CrashReport.SendIfAnyAsync(_account, root, started, on, Updater.InstalledCommit(root), s => Updater.Log(root, s), exit, log); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or HttpRequestException or AccountException) { Updater.Log(root, "crash report not sent: " + e.Message); return false; }
    }

    void AccountGameEnded()
    {
        _pass?.Dispose();
        _pass = null;
    }
}
