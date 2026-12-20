using System;

namespace OpenSmash.Core
{
    /// <summary>Community services and upstream update checks require an explicit opt-in in this fork.</summary>
    public static class StandaloneMode
    {
        public static bool EcosystemEnabled => string.Equals(
            Environment.GetEnvironmentVariable("SSBU_STANDALONE_ECOSYSTEM"), "1", StringComparison.Ordinal);
    }
}
