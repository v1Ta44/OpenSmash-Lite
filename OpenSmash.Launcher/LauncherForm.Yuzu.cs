using System;
using System.Windows.Forms;
using OpenSmash.Core;

namespace OpenSmash.Launcher;

public partial class LauncherForm
{
    sealed record YuzuLaunchRequest(YuzuRoomSettings Settings, string Password, bool DeferConnect);
    YuzuLaunchRequest? _yuzuLaunch;

    async void StartYuzuRoom()
    {
        if (Busy) return;
        if (!YuzuRoomSettings.Supported)
        {
            UiLocale.Message("Yuzu room mode requires Windows.", "OpenSmash");
            return;
        }
        if (_gameProcess != null && !_gameProcess.HasExited)
        {
            UiLocale.Message("Close the game first.", "OpenSmash");
            return;
        }
        if (ArenaGameRunningNow())
        {
            UiLocale.Message("Close SSBU Arena's game first.", "OpenSmash");
            return;
        }

        YuzuRoomSettings saved;
        try { saved = YuzuRoomSettings.Load(_repo); }
        catch { saved = new YuzuRoomSettings(); }

        YuzuRoomSettings chosen;
        string pwd;
        bool defer;
        bool withMods;
        int initialDelay = OnlineDelay.Read(_repo), delay;
        using (var dialog = new YuzuRoomForm(saved, _launchMode == "mods", DeviceDpi / 96f, initialDelay))
        {
            if (dialog.ShowDialog(this) != DialogResult.OK) return;
            delay = dialog.Delay;
            chosen = dialog.Settings;
            pwd = dialog.Password;
            defer = dialog.DeferConnect;
            withMods = dialog.WithMods;
        }

        try
        {
            chosen.Save(_repo, requireServer: false);
            if (delay != initialDelay) OnlineDelay.Save(_repo, delay);
        }
        catch (Exception ex) { UiLocale.Message(UiLocale.Text("Could not save the settings.\n\n") + ex.Message, "OpenSmash"); return; }

        if (_settingsLoaded)
        {
            var (h, p) = YuzuRoomSettings.SplitServer(chosen.Server);
            _iniValues["yuzu_server"] = h;
            _iniValues["yuzu_port"] = string.IsNullOrEmpty(p) ? YuzuRoomSettings.DefaultPort.ToString() : p;
            _iniValues["yuzu_nickname"] = chosen.Nickname;
            _iniValues["yuzu_profile"] = chosen.Profile;
            _iniValues["online_delay"] = OnlineDelay.Format(OnlineDelay.Read(_repo));
            _settingsStamp = SettingsFilesStamp();
        }

        string mode = _launchMode;
        _yuzuLaunch = new YuzuLaunchRequest(chosen, pwd, defer);
        _launchMode = withMods ? "mods" : "vanilla";
        _startingPlay = true;
        Invalidate();
        try { await StartPlayCore(); }
        finally
        {
            _launchMode = mode;
            _yuzuLaunch = null;
            _startingPlay = false;
            Invalidate();
        }
    }
}
