namespace OpenSmash.Launcher;

// Matches runtime/hle_fs.c and the 13.0.5 layout in tools/unlock_all.py.
internal sealed class SaveLibrary(string repo, Func<bool> gameRunning)
{
    const string User = "0123456789abcdeffedcba9876543210";
    const string Main = "system_data.bin";
    const int Size = 0x5B4AF8;
    readonly string userDir = Path.Combine(repo, "save", User);
    public string Current => Path.Combine(userDir, "save_data");
    public string SystemFile => Path.Combine(Current, Main);
    public string Backups => Path.Combine(repo, "save_backups");

    static void CheckLink(string path)
    {
        if (File.GetAttributes(path).HasFlag(FileAttributes.ReparsePoint))
            throw new IOException(UiLocale.Text("Save folders cannot contain links."));
    }

    static void CopyFolder(string source, string target)
    {
        CheckLink(source);
        Directory.CreateDirectory(target);
        foreach (string entry in Directory.EnumerateFileSystemEntries(source))
        {
            CheckLink(entry);
            string dest = Path.Combine(target, Path.GetFileName(entry));
            if (Directory.Exists(entry)) CopyFolder(entry, dest);
            else File.Copy(entry, dest);
        }
    }

    static void Validate(string file)
    {
        if (!File.Exists(file)) throw new InvalidDataException(UiLocale.Text("Choose a save_data folder containing system_data.bin."));
        CheckLink(file);
        using var reader = new BinaryReader(File.OpenRead(file));
        if (reader.BaseStream.Length != Size || reader.ReadInt32() != Size)
            throw new InvalidDataException(UiLocale.Text("The size or header of system_data.bin does not match version 13.0.5."));
    }

    public string ResolveSource(string path, bool single)
    {
        path = Path.TrimEndingDirectorySeparator(Path.GetFullPath(path));
        if (!single)
        {
            if (Directory.Exists(Path.Combine(path, User))) path = Path.Combine(path, User);
            if (Directory.Exists(Path.Combine(path, "save_data"))) path = Path.Combine(path, "save_data");
            CheckLink(path);
            if (File.Exists(Path.GetDirectoryName(path) + ".commit"))
                throw new IOException(UiLocale.Text("A save is pending. Start the game, reach the main menu and close it first."));
        }
        string file = single ? path : Path.Combine(path, Main);
        string prefix = Path.EndsInDirectorySeparator(path) ? path : path + Path.DirectorySeparatorChar;
        if (file.StartsWith(Current + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase) ||
            (!single && new[] { Current, Backups }.Any(d => d.Equals(path, StringComparison.OrdinalIgnoreCase)
                || d.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))))
            throw new IOException(UiLocale.Text("Choose a different save outside the active save folder."));
        Validate(file);
        return path;
    }

    public IEnumerable<string> History() => !Directory.Exists(Backups) ? Array.Empty<string>() :
        Directory.EnumerateDirectories(Backups, "20*")
            .Where(d => File.Exists(Path.Combine(d, "save_data", Main)))
            .OrderByDescending(d => d, StringComparer.Ordinal);

    void EnsureIdle()
    {
        if (gameRunning()) throw new IOException(UiLocale.Text("Close the game first."));
        if (File.Exists(userDir + ".commit"))
            throw new IOException(UiLocale.Text("A save is pending. Start the game, reach the main menu and close it first."));
    }

    public void Backup() => Update(null, false);
    public void Replace(string source, bool single) => Update(ResolveSource(source, single), single);

    void Update(string? source, bool single)
    {
        using var journal = new Mutex(false, @"Local\ssbu-save-journal");
        try
        {
            if (!journal.WaitOne(0)) throw new IOException(UiLocale.Text("Close the game first."));
        }
        catch (AbandonedMutexException) { } // We now hold the lock. Check for a pending commit below.
        try
        {
            EnsureIdle();
            foreach (string dir in new[] { Path.GetDirectoryName(userDir)!, userDir, Current, Backups })
                if (Directory.Exists(dir)) CheckLink(dir);
            var backup = Path.Combine(Backups, DateTime.Now.ToString("yyyy-MM-dd HH.mm.ss.fff") + "-" + Guid.NewGuid().ToString("N")[..6], "save_data");
            // Prepare on the same volume. Never overlay a full save with files from the old one.
            string stage = Path.Combine(Backups, ".import-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(Backups);
            try
            {
                if (source == null || !single) CopyFolder(source ?? Current, stage);
                else
                {
                    if (Directory.Exists(Current)) CopyFolder(Current, stage);
                    else Directory.CreateDirectory(stage);
                    File.Copy(source, Path.Combine(stage, Main), true);
                }
                Validate(Path.Combine(stage, Main));
                EnsureIdle();
                if (source == null || Directory.Exists(Current))
                    Directory.CreateDirectory(Path.GetDirectoryName(backup)!);
                if (source == null) { Directory.Move(stage, backup); return; }
                Directory.CreateDirectory(userDir);
                bool existing = Directory.Exists(Current);
                if (existing) Directory.Move(Current, backup);
                try { Directory.Move(stage, Current); }
                catch
                {
                    if (existing) Directory.Move(backup, Current);
                    throw;
                }
            }
            finally
            {
                if (Directory.Exists(stage)) Directory.Delete(stage, true);
            }
        }
        finally { journal.ReleaseMutex(); }
    }
}
