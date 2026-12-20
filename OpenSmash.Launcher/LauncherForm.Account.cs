using OpenSmash.Core;

namespace OpenSmash.Launcher
{
    public partial class LauncherForm
    {
        Account? _account;
        OnlinePass? _pass;
        Task _afterGame = Task.CompletedTask;

        bool AccountMode => _account?.Service.Configured == true;

        void AccountInit()
        {
            try { _account = new Account(_repo); }
            catch (Exception e) { Updater.Log(_repo, "accounts: " + e.Message); _account = null; }
            if (AccountMode) _ = _account!.ResumeAsync(e => Updater.Log(_repo, "accounts: " + e));
        }

        async Task<string?> AccountPassForGame()
        {
            if (_account == null || !AccountMode) return null;
            _pass?.Dispose();
            _pass = new OnlinePass(_account, _repo) { Log = s => Updater.Log(_repo, s) };
            if (!_account.SignedIn) { _pass.Remove(); return null; }
            return await _pass.WriteAsync() ? _pass.File : null;
        }

        void AccountWatchGame(System.Diagnostics.Process? proc)
        {
            if (proc == null) return;
            OnlinePass? pass = _pass;
            if (pass != null && File.Exists(pass.File)) pass.KeepFresh();
            _afterGame = Task.Run(async () =>
            {
                await GameFolder.Ended(proc);
                pass?.Dispose();
            });
        }
    }
}
