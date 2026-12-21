using System;
using System.Globalization;
using System.IO;
using System.Linq;

namespace OpenSmash.Core
{
    // Same first non-empty, non-comment line as runtime/hle_settings.c.
    public static class OnlineDelay
    {
        public const int Auto = -1, Max = 25;
        public const string FileName = "online_delay.txt";

        public static string Format(int frames) =>
            frames < 0 ? "auto" : Math.Min(frames, Max).ToString(CultureInfo.InvariantCulture);

        public static int Parse(string text)
        {
            text = text?.Trim();
            if (string.IsNullOrEmpty(text)) return Auto;
            int value = 0;
            foreach (char c in text)
            {
                if (c < '0' || c > '9') return Auto;
                value = Math.Min(Max, value * 10 + c - '0');
            }
            return value;
        }

        static bool IsValue(string line) => line.TrimStart() is { Length: > 0 } s && s[0] != '#';

        static string Source(string repo)
        {
            string path = Path.Combine(repo, "config", FileName);
            // The runtime copies legacy files only before config/version.ini exists.
            return File.Exists(path) || File.Exists(Path.Combine(repo, "config", "version.ini"))
                ? path : Path.Combine(repo, FileName);
        }

        public static int Read(string repo)
        {
            try { return Parse(File.ReadLines(Source(repo)).FirstOrDefault(IsValue)); }
            catch (IOException) { return Auto; }
            catch (UnauthorizedAccessException) { return Auto; }
        }

        public static void Save(string repo, int frames)
        {
            string source = Source(repo);
            var lines = File.Exists(source) ? File.ReadAllLines(source).ToList() : new();
            int index = lines.FindIndex(IsValue);
            if (index < 0) lines.Add(Format(frames));
            else lines[index] = Format(frames);

            string path = Path.Combine(repo, "config", FileName);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllLines(temp, lines);
                File.Move(temp, path, overwrite: true);
            }
            finally { File.Delete(temp); }
        }
    }
}
