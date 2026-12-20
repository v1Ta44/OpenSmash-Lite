using OpenSmash.Core;

namespace OpenSmash.Launcher
{
    public partial class LauncherForm
    {
        string? _regionShown;
        string _regionLabel = "";
        bool _regionOverride;

        void RegionView()
        {
            _regionOverride = OfficialLobby.Override(_repo) != null;
            _regionShown = SettingDefaults.RegionShown(_repo, ServerRegion.Auto);
            _regionLabel = ServerRegion.Current(_repo)?.Label.ToUpperInvariant() ?? "";
        }

        async Task RegionMeasure()
        {
            if (OfficialLobby.Override(_repo) == null && ServerRegion.Setting(_repo) == ServerRegion.Auto)
            {
                try { await ServerRegion.Measure(_repo); }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or InvalidOperationException) { }
            }
            RegionView();
            Invalidate();
        }

        async Task RegionSelectionChanged()
        {
            await RegionMeasure();
        }
    }
}
