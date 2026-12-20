using OpenSmash.Core;

namespace OpenSmash;

public sealed partial class MainWindow
{
    async Task RegionMeasure(string root)
    {
        if (OfficialLobby.Override(root) != null || ServerRegion.Setting(root) != ServerRegion.Auto) return;
        try { await ServerRegion.Measure(root); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or System.Net.Sockets.SocketException) { return; }
        if (root != _project?.Root) return;
        Surface.RegionMeasured();
    }

    internal async Task RegionChanged()
    {
        if (_project == null || !_backgroundActions) return;
        await RegionMeasure(_project.Root);
    }
}
