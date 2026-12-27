using System.Diagnostics;

namespace OpenSmash.Launcher;

public partial class LauncherForm
{
    readonly SaveLibrary _saves;
    string[] _backups = [];
    string _saveInfo = "";
    bool _hasSave;
    int _saveOffset;
    const int SavePageSize = 5;

    bool _libraryWorking, _libraryError;
    string _libraryNote = "", _libraryDetail = "";
    Func<Task<string>>? _pendingLibrary;
    bool LibraryFooterOpen => _pendingLibrary != null || _slotMod != null || _libraryWorking || _libraryError;

    bool LibraryGameRunning() => OpenSmashGameRunning || OpenSmashGameRunningElsewhere();

    void ResetLibraryAction()
    {
        _pendingLibrary = null;
        _libraryNote = _libraryDetail = "";
        _libraryError = false;
        _slotMod = null;
        Invalidate();
    }

    void LibraryError(Exception error)
    {
        ResetLibraryAction();
        _libraryError = true;
        _libraryNote = UiLocale.Text("Operation failed.");
        _libraryDetail = UiLocale.Text(error.Message);
        if (OpenSmash.Core.NativeCompiler.IsMissingCompilerError(error.Message))
            PromptMissingCompiler(error.Message);
    }

    void AskLibrary(string prompt, string detail, Func<Task<string>> action)
    {
        ResetLibraryAction();
        _libraryNote = prompt;
        _libraryDetail = detail;
        _pendingLibrary = action;
    }

    async Task RunLibrary(Func<Task<string>> action)
    {
        if (Busy) return;
        ResetLibraryAction();
        _libraryWorking = true;
        _libraryNote = UiLocale.Text("Working…");
        try
        {
            if (LibraryGameRunning()) throw new IOException(UiLocale.Text("Close the game first."));
            _libraryNote = await action();
        }
        catch (Exception ex) { LibraryError(ex); }
        finally { _libraryWorking = false; Invalidate(); }
    }

    void ReadSaves()
    {
        try
        {
            _hasSave = File.Exists(_saves.SystemFile);
            _saveInfo = _hasSave
                ? UiLocale.Format("Current save · last changed {0:g}", File.GetLastWriteTime(_saves.SystemFile))
                : UiLocale.Text("No save yet. Import one or start the game to create one.");
            _backups = _saves.History().ToArray();
            _saveOffset = 0;
        }
        catch (Exception ex) { LibraryError(ex); }
    }

    void ScrollSaves(int delta)
    {
        _saveOffset = Math.Clamp(_saveOffset + delta, 0, Math.Max(0, _backups.Length - SavePageSize));
        Invalidate();
    }

    void PickSave(bool single)
    {
        if (single)
        {
            using var file = new OpenFileDialog { Filter = "system_data.bin|system_data.bin|*.bin|*.bin|*.*|*.*" };
            if (file.ShowDialog(this) == DialogResult.OK) PrepareSave(file.FileName, true);
        }
        else
        {
            using var folder = new FolderBrowserDialog { Description = UiLocale.Text("Choose the save_data folder or its parent"), UseDescriptionForTitle = true };
            if (folder.ShowDialog(this) == DialogResult.OK) PrepareSave(folder.SelectedPath, false);
        }
    }

    void PrepareSave(string path, bool single)
    {
        string source = _saves.ResolveSource(path, single);
        AskLibrary(UiLocale.Text(single ? "Replace only system_data.bin?" : "Replace the entire save, including replays and creations?"),
            source, async () =>
            {
                await Task.Run(() => _saves.Replace(source, single));
                ReadSaves();
                return UiLocale.Text("Save imported. Start the game to use it.");
            });
    }

    bool ActivateLibraryHit(string id)
    {
        if (_view is not ("mods" or "saves")) return false;
        if (id == "lib:cancel") { ResetLibraryAction(); return true; }
        if (_pendingLibrary != null)
        {
            if (id == "lib:confirm") _ = RunLibrary(_pendingLibrary);
            return id.StartsWith("lib:") || id.StartsWith("mod") || id.StartsWith("act:");
        }
        if (!id.StartsWith("lib:")) return false;
        if (Busy) return true;
        try
        {
            if (_view == "mods") ModToolHit(id);
            else if (id == "lib:folder") PickSave(false);
            else if (id == "lib:file") PickSave(true);
            else if (id == "lib:backup") _ = RunLibrary(async () =>
            {
                await Task.Run(_saves.Backup);
                ReadSaves();
                return UiLocale.Text("Backup created.");
            });
            else if (id == "lib:open")
            {
                Directory.CreateDirectory(_saves.Backups);
                Process.Start(new ProcessStartInfo(_saves.Backups) { UseShellExecute = true });
            }
            else if (id == "lib:prev") ScrollSaves(-SavePageSize);
            else if (id == "lib:next") ScrollSaves(SavePageSize);
            else if (id.StartsWith("lib:restore:")) PrepareSave(_backups[int.Parse(id["lib:restore:".Length..])], false);
        }
        catch (Exception ex) { LibraryError(ex); }
        Invalidate();
        return true;
    }

    bool LibraryKey(KeyEventArgs e)
    {
        if (_libraryWorking) return true;
        if (e.Control && e.KeyCode == Keys.S && _view == "home") { GoView("saves"); return true; }
        if (_view is not ("mods" or "saves") || _showSetupPrompt) return false;
        if (e.KeyCode == Keys.Escape && LibraryFooterOpen) { ResetLibraryAction(); return true; }
        if (_pendingLibrary != null)
        {
            if (e.KeyCode == Keys.Enter) _ = RunLibrary(_pendingLibrary);
            return true;
        }
        if (_view != "mods" || Busy || _openDropdownKey != null) return false;
        if (e.Control && e.KeyCode == Keys.F) { BeginModSearch(); return true; }
        if (e.Control && e.KeyCode == Keys.A) { ModToolHit("lib:all"); return true; }
        if (e.KeyCode == Keys.Space && _sel >= ModActionCount) { ModToolHit("lib:check:" + (_sel - ModActionCount)); return true; }
        return false;
    }

    void LibraryButton(Graphics g, string id, string text, float x, float y, float w, float h,
        bool primary = false, bool enabled = true, bool hot = false)
    {
        enabled &= !Busy;
        float size = Math.Min(13 * _s, 13 * _s * (w - 18 * _s) /
            Math.Max(1, Theme.TextWidth(g, text, FB(13 * _s, true), 1.3f * _s)));
        Theme.ButtonAnimated(g, text, x, y, w, h, _s, primary, Hov(id, enabled && (_hover == id || hot)),
            enabled, size, _alpha, press: Press(id));
        if (enabled) AddHit(id, x, y, w, h);
    }

    bool PaintLibraryFooter(Graphics g, int W, int H)
    {
        if (!LibraryFooterOpen) return false;
        float s = _s, x = Gutter * s, w = W - 2 * x, y = H - 149 * s;
        using (var panel = new SolidBrush(A(Theme.Bg3))) g.FillRectangle(panel, x, y, w, 94 * s);
        using (var stripe = new SolidBrush(A(_libraryError ? Theme.Warn : Theme.Accent))) g.FillRectangle(stripe, x, y, 3 * s, 94 * s);
        if (_slotMod != null) { PaintSlotBar(g, x, y, w); return true; }
        if (_pendingLibrary != null || _libraryWorking) _hits.Clear();
        Theme.DrawText(g, _libraryNote, FB(16 * s, true), A(Theme.Text), x + 20 * s, y + 10 * s, w - 290 * s, 26 * s);
        if (_view == "saves" && _pendingLibrary != null)
            Theme.DrawPath(g, _libraryDetail, FM(14 * s), A(Theme.Muted), x + 20 * s, y + 38 * s, w - 290 * s, 40 * s);
        else
            Theme.DrawWrapped(g, _libraryDetail, FB(13 * s), A(Theme.Muted), x + 20 * s, y + 39 * s, w - 290 * s, 50 * s);
        if (_pendingLibrary != null)
            LibraryButton(g, "lib:confirm", "Confirm", x + w - 248 * s, y + 27 * s, 112 * s, 40 * s, true);
        if (!_libraryWorking)
            LibraryButton(g, "lib:cancel", _libraryError ? "Close" : "Cancel", x + w - 126 * s, y + 27 * s, 106 * s, 40 * s);
        return true;
    }

    void PaintSaves(Graphics g, int W, int H)
    {
        PaintSectionHead(g, "04 / SAVES", "SAVES");
        float s = _s, x = Gutter * s, w = W - 2 * x, y = ContentTop * s;
        float half = (w - 24 * s) / 2, right = x + half + 24 * s;
        var st = PushReveal(g, 0);
        foreach (var left in new[] { x, right })
        {
            using var path = Theme.CutCorner(left, y, half, 354 * s, 22 * s);
            using var bg = new SolidBrush(A(Theme.Bg2));
            using var pen = new Pen(A(Theme.Line), Math.Max(1, s));
            g.FillPath(bg, path);
            g.DrawPath(pen, path);
        }
        x += 24 * s;
        right += 24 * s;
        half -= 48 * s;
        Theme.DrawText(g, _saveInfo, FB(16 * s, true), A(Theme.Text), x, y + 18 * s, half, 32 * s);
        HLine(g, x, x + half, y + 62 * s);
        LibraryButton(g, "lib:folder", "Replace from folder", x, y + 86 * s, half, 46 * s, true);
        LibraryButton(g, "lib:file", "Import system_data.bin", x, y + 142 * s, half, 44 * s);
        Theme.DrawWrapped(g, "Replace all save data from a folder, or import only system_data.bin to keep replays and creations.",
            FB(14 * s), A(Theme.Muted), x, y + 202 * s, half, 65 * s);
        LibraryButton(g, "lib:backup", "Back up now", x, y + 288 * s, (half - 10 * s) / 2, 40 * s, enabled: _hasSave);
        LibraryButton(g, "lib:open", "Open backup folder", x + (half + 10 * s) / 2, y + 288 * s, (half - 10 * s) / 2, 40 * s);
        Theme.DrawText(g, "Backups · newest first", FB(16 * s, true), A(Theme.Text), right, y + 18 * s, half - 125 * s, 32 * s);
        if (_backups.Length > SavePageSize)
        {
            LibraryButton(g, "lib:prev", "‹", right + half - 96 * s, y + 18 * s, 42 * s, 30 * s, enabled: _saveOffset > 0);
            LibraryButton(g, "lib:next", "›", right + half - 46 * s, y + 18 * s, 42 * s, 30 * s, enabled: _saveOffset + SavePageSize < _backups.Length);
        }
        HLine(g, right, right + half, y + 62 * s);
        if (_backups.Length == 0)
            Theme.DrawText(g, "No backups yet.", FB(15 * s), A(Theme.Muted), right, y + 62 * s, half, 260 * s, StringAlignment.Center);
        for (int i = _saveOffset; i < Math.Min(_backups.Length, _saveOffset + SavePageSize); i++)
        {
            float row = y + (68 + (i - _saveOffset) * 54) * s;
            string stamp = Path.GetFileName(_backups[i]);
            if (stamp.Length >= 23)
            {
                bool sameSecond = i > 0 && Path.GetFileName(_backups[i - 1]).StartsWith(stamp[..19])
                    || i + 1 < _backups.Length && Path.GetFileName(_backups[i + 1]).StartsWith(stamp[..19]);
                stamp = stamp[..19].Replace('.', ':') + (sameSecond ? stamp[19..23] : "");
            }
            Theme.DrawText(g, stamp, FM(15 * s), A(Theme.Text), right, row, half - 130 * s, 52 * s);
            LibraryButton(g, "lib:restore:" + i, "Restore", right + half - 112 * s, row + 10 * s, 112 * s, 32 * s);
            HLine(g, right, right + half, row + 52 * s);
        }
        PopFade(g, st);
        if (!PaintLibraryFooter(g, W, H))
        {
            Theme.DrawText(g, "Before each replacement, your current save is moved to save_backups.", FB(15 * s),
                A(Theme.Muted), Gutter * s, H - 150 * s, w, 44 * s);
            Theme.DrawText(g, _libraryNote, FB(15 * s, true), A(Theme.Ready), Gutter * s, H - 106 * s, w, 38 * s);
        }
    }
}
