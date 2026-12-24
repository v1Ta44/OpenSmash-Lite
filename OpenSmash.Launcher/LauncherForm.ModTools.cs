using System.Text.Json;

namespace OpenSmash.Launcher;

public partial class LauncherForm
{
    readonly HashSet<string> _checkedMods = new();
    readonly HashSet<string> _visibleMods = new();
    readonly Dictionary<string, ModInfo> _modIndex = new();
    HashSet<(string Fighter, string Slot)> _slotConflicts = new();
    TextBox? _modSearch;
    string _query = "";
    int _filter;
    int _hiddenCount;
    string? _slotMod;
    string _fromSlot = "", _toSlot = "";
    readonly HashSet<string> _occupied = new();
    static readonly string[] Filters = ["All mods", "Enabled", "Disabled", "Costumes", "Slot conflicts"];
    static readonly string[] ModActions = ["BROWSE MODS", "TRAINING & PLUGINS", "CONFLICTS & UPDATES", "MOD LIST"];
    static readonly string[] StandardSlots = Enumerable.Range(0, 8).Select(i => $"c0{i}").ToArray();
    bool FilteringMods => _filter != 0 || _query.Length != 0;

    void IndexCostumes()
    {
        _modIndex.Clear();
        foreach (var m in _mods)
            if (m.Name != ":code_patches") _modIndex[m.Name] = m;
        _checkedMods.IntersectWith(_modIndex.Keys);
        _slotConflicts = _modIndex.Values.Where(m => m.Enabled).SelectMany(m => m.Keys)
            .GroupBy(k => k).Where(g => g.Count() > 1).Select(g => g.Key).ToHashSet();
        _visibleMods.Clear();
        foreach (var m in _modIndex.Values.Where(MatchesMod)) _visibleMods.Add(m.Name);
        _hiddenCount = _checkedMods.Count(n => !_visibleMods.Contains(n));
        if (_slotMod != null)
        {
            if (!_visibleMods.Contains(_slotMod)) _slotMod = null;
            else UpdateOccupied(_modIndex[_slotMod]);
        }
    }

    bool Clashes(ModInfo m) => m.Enabled && m.Keys.Any(_slotConflicts.Contains);
    bool MatchesMod(ModInfo m)
    {
        if (!FilteringMods) return true;
        if (m.Name == ":code_patches") return false;
        if (_filter switch { 1 => !m.Enabled, 2 => m.Enabled, 3 => m.Slots.Count == 0, 4 => !Clashes(m), _ => false })
            return false;
        return _query.Length == 0 || (m.Name + " " + m.Title + " " + m.CostumeText + " " + string.Join(" ", m.Slots.Keys))
            .Contains(_query, StringComparison.OrdinalIgnoreCase);
    }

    int ModRowHeight(int index) => _modLines[index].RowH +
        (index + ModActionCount == _sel && !string.IsNullOrEmpty(_modLines[index].About) ? 44 : 0);

    ModInfo? CostumeFor(ModLine line) => !line.Header && !line.Pick && line.Names.Length == 1
        && _modIndex.TryGetValue(line.Names[0], out var m) && m.Slots.Count > 0 ? m : null;

    void FilterMods(int filter, string query)
    {
        ResetLibraryAction();
        _filter = filter;
        _query = query.Trim();
        _modScroll = _sel = 0;
        BuildModLines();
    }

    void BeginModSearch()
    {
        if (_modSearch == null)
        {
            var field = new TextBox { BorderStyle = BorderStyle.None, MaxLength = 120, Visible = false };
            field.TextChanged += (_, _) => FilterMods(_filter, field.Text);
            field.KeyDown += (_, e) =>
            {
                if (e.KeyCode is Keys.Escape or Keys.Enter)
                {
                    if (e.KeyCode == Keys.Escape) field.Clear();
                    EndModSearch();
                    e.SuppressKeyPress = true;
                }
            };
            field.Leave += (_, _) => field.Visible = false;
            Controls.Add(field);
            _modSearch = field;
        }
        _modSearch.Text = _query;
        PositionModSearch();
        _modSearch.Visible = true;
        _modSearch.BringToFront();
        _modSearch.Focus();
        _modSearch.SelectAll();
    }

    void PositionModSearch()
    {
        var field = _modSearch!;
        field.BackColor = Theme.Bg3;
        field.ForeColor = Theme.Text;
        field.Font = FB(15 * _s);
        field.Bounds = new Rectangle((int)((Gutter + 14) * _s), (int)((ContentTop + 18) * _s - field.Height / 2f),
            (int)(300 * _s), field.Height);
    }

    void EndModSearch()
    {
        if (_modSearch?.Visible != true) return;
        _modSearch.Visible = false;
        Focus();
    }

    void ModToolHit(string id)
    {
        switch (id)
        {
            case "lib:search": BeginModSearch(); break;
            case "lib:reset": FilterMods(_filter, ""); break;
            case "lib:all": _checkedMods.UnionWith(_visibleMods); break;
            case "lib:none": _checkedMods.Clear(); break;
            case "lib:on": case "lib:off": PrepareBatch(id == "lib:on"); break;
            case "lib:move": MoveSlot(); break;
            default:
                var parts = id.Split(':');
                if (parts.Length != 3) return;
                if (parts[1] == "filter") FilterMods(int.Parse(parts[2]), _query);
                else if (parts[1] == "slot" && _slotMod != null)
                {
                    if (_modIndex[_slotMod].Keys.Any(k => k.Slot == parts[2]))
                        (_fromSlot, _toSlot) = (parts[2], "");
                    else if (!_occupied.Contains(parts[2])) _toSlot = parts[2];
                }
                else if (int.TryParse(parts[2], out int i) && i >= 0 && i < _modLines.Count)
                {
                    var line = _modLines[i];
                    if (parts[1] == "check")
                    {
                        if (line.Names.All(_checkedMods.Contains)) _checkedMods.ExceptWith(line.Names);
                        else _checkedMods.UnionWith(line.Names.Where(_modIndex.ContainsKey));
                    }
                    else if (parts[1] == "costume" && CostumeFor(line) is { } m)
                    {
                        bool close = _slotMod == m.Name;
                        ResetLibraryAction();
                        if (!close)
                        {
                            _sel = ModActionCount + i;
                            _slotMod = m.Name;
                            UpdateOccupied(m);
                            EnsureModVisible();
                        }
                    }
                }
                break;
        }
        _hiddenCount = _checkedMods.Count(n => !_visibleMods.Contains(n));
        Invalidate();
    }

    void PrepareBatch(bool on)
    {
        var names = _modIndex.Values.Where(m => _checkedMods.Contains(m.Name) && m.Enabled != on).Select(m => m.Name).ToHashSet();
        if (names.Count == 0) { ResetLibraryAction(); _libraryNote = UiLocale.Text("No switches need changing."); return; }
        string info = string.Join(", ", names.Take(4)) + (names.Count > 4 ? "…" : "");
        int hidden = names.Count(n => !_visibleMods.Contains(n));
        if (hidden > 0) info = UiLocale.Format("Includes {0} checked mods outside the current filter.", hidden) + "  " + info;
        if (on)
        {
            var conflicts = _modIndex.Values.Where(m => m.Enabled || names.Contains(m.Name)).SelectMany(m => m.Keys)
                .GroupBy(k => k).Where(g => g.Count() > 1 && !_slotConflicts.Contains(g.Key)).Select(g => g.Key).ToArray();
            if (conflicts.Length > 0) info = UiLocale.Text("New slot conflicts") + "  "
                + string.Join(", ", conflicts.Take(5).Select(k => k.Fighter + " " + k.Slot)) + "   ·   " + info;
            if (names.Any(n => _modIndex[n].Pick)) info = UiLocale.Text("Only one variant per color pack can be active.") + "  " + info;
        }
        AskLibrary(UiLocale.Format(on ? "Enable {0} mods?" : "Disable {0} mods?", names.Count), info, async () =>
        {
            await Task.Run(() => OsMods(["batch", on ? "enable" : "disable"], input: JsonSerializer.Serialize(names)));
            _checkedMods.Clear();
            await RefreshMods();
            return UiLocale.Format("Changed {0} of {1} requested switches.", _mods.Count(m => names.Contains(m.Name) && m.Enabled == on), names.Count);
        });
    }

    void UpdateOccupied(ModInfo mod)
    {
        _occupied.Clear();
        foreach (var m in _modIndex.Values.Where(m => m.Enabled && m != mod))
            foreach (var key in m.Keys)
                if (mod.Linked.Contains(key.Fighter) || mod.Slots.ContainsKey(key.Fighter)) _occupied.Add(key.Slot);
        var own = mod.Keys.Select(k => k.Slot).ToHashSet();
        _fromSlot = StandardSlots.FirstOrDefault(s => own.Contains(s) && _occupied.Contains(s))
            ?? StandardSlots.FirstOrDefault(own.Contains) ?? "";
        _toSlot = "";
    }

    void MoveSlot()
    {
        if (_slotMod is not string name || _fromSlot == "" || _toSlot == "" || _occupied.Contains(_toSlot)) return;
        string old = _fromSlot, next = _toSlot;
        AskLibrary($"{name}   ·   {old} → {next}", UiLocale.Text("Move this costume and linked fighters? The original mod is kept in mods/.slot-backups."), async () =>
        {
            await Task.Run(() => OsMods(["reslot", name, old, next]));
            await RefreshMods();
            return UiLocale.Format("Moved {0} → {1}. Backup in {2}", old, next, "mods/.slot-backups");
        });
    }

    void PaintModTools(Graphics g, float x, float width)
    {
        float s = _s, y = ContentTop * s, end = x + width;
        float actionWidth = (width - 300 * s) / ModActionCount;
        for (int i = 0; i < ModActionCount; i++)
            LibraryButton(g, ModActionId(i), ModActions[i], x + 300 * s + i * actionWidth, 124 * s,
                actionWidth - 6 * s, 38 * s, hot: _keys && _sel == i);

        float searchWidth = 352 * s;
        using (var bg = new SolidBrush(A(Theme.Bg3))) g.FillRectangle(bg, x, y, searchWidth, 36 * s);
        using (var border = new Pen(A(_modSearch?.Visible == true ? Theme.Accent : Theme.Line), Math.Max(1, s)))
            g.DrawRectangle(border, x, y, searchWidth, 36 * s);
        if (_modSearch?.Visible == true) PositionModSearch();
        else Theme.DrawText(g, _query.Length == 0 ? UiLocale.Text("Search mods, fighters or c00…") : _query, FB(14 * s),
            A(_query.Length == 0 ? Theme.Muted : Theme.Text), x + 12 * s, y, searchWidth - 50 * s, 36 * s, localize: false);
        AddHit("lib:search", x, y, searchWidth, 36 * s);
        if (_query.Length > 0)
        {
            Theme.DrawText(g, "×", FB(20 * s), A(Theme.Text), x + searchWidth - 32 * s, y, 32 * s, 36 * s, StringAlignment.Center);
            AddHit("lib:reset", x + searchWidth - 32 * s, y, 32 * s, 36 * s);
        }
        float left = x + searchWidth + 24 * s, tab = (end - left) / Filters.Length;
        for (int i = 0; i < Filters.Length; i++)
        {
            string id = "lib:filter:" + i;
            string label = UiLocale.Text(Filters[i]);
            if (i == 4 && _slotConflicts.Count > 0) label += $" ({_slotConflicts.Count})";
            Color color = i == 4 && _slotConflicts.Count > 0 ? Theme.Warn : _filter == i || _hover == id ? Theme.Text : Theme.Muted;
            Theme.DrawText(g, label, FB(14 * s, _filter == i), A(color), left, y, tab, 36 * s, StringAlignment.Center);
            if (_filter == i)
            {
                using var bar = new SolidBrush(A(Theme.Accent));
                g.FillRectangle(bar, left + 12 * s, y + 34 * s, tab - 24 * s, 2 * s);
            }
            AddHit(id, left, y, tab, 36 * s);
            left += tab;
        }

        y += 48 * s;
        LibraryButton(g, "lib:all", "Select results", x, y, 155 * s, 32 * s, enabled: _visibleMods.Count != 0);
        LibraryButton(g, "lib:none", "Clear selection", x + 164 * s, y, 164 * s, 32 * s, enabled: _checkedMods.Count > 0);
        string count = _hiddenCount > 0 ? UiLocale.Format("{0} checked · {1} hidden", _checkedMods.Count, _hiddenCount)
            : UiLocale.Format("{0} checked", _checkedMods.Count);
        Theme.DrawText(g, count, FB(14 * s), A(Theme.Muted), x + 350 * s, y, width - 710 * s, 32 * s);
        LibraryButton(g, "lib:on", "Enable selected", end - 350 * s, y, 170 * s, 32 * s, true, _checkedMods.Count > 0);
        LibraryButton(g, "lib:off", "Disable selected", end - 170 * s, y, 170 * s, 32 * s, enabled: _checkedMods.Count > 0);
    }

    void PaintModControls(Graphics g, int index, ModLine line, ModInfo? costume, float x, float y,
        float height, float toggleX, float hitTop, float hitH)
    {
        float s = _s, cy = y + height / 2;
        if (line.Names.Length == 0 || !_modIndex.ContainsKey(line.Names[0])) return;
        string check = "lib:check:" + index;
        int n = line.Names.Count(_checkedMods.Contains);
        Color ink = n > 0 ? Theme.Accent : _hover == check ? Theme.Text : Theme.Dim;
        using (var border = new Pen(A(ink), Math.Max(1, 1.5f * s)))
            g.DrawRectangle(border, x + 16 * s, cy - 9 * s, 18 * s, 18 * s);
        if (n > 0)
        {
            using var mark = new Pen(A(ink), 2.5f * s);
            if (n == line.Names.Length)
                g.DrawLines(mark, [new PointF(x + 19 * s, cy), new PointF(x + 24 * s, cy + 5 * s), new PointF(x + 31 * s, cy - 5 * s)]);
            else g.DrawLine(mark, x + 20 * s, cy, x + 30 * s, cy);
        }
        AddHit(check, x, hitTop, 48 * s, hitH);
        if (costume == null) return;
        string id = "lib:costume:" + index;
        bool active = _slotMod == costume.Name || _hover == id;
        float bx = toggleX - 320 * s, bw = 190 * s;
        Color edge = Clashes(costume) ? Theme.Warn : active ? Theme.Accent : Theme.Muted;
        using (var frame = Theme.Para(bx, cy - 16 * s, bw, 32 * s, 7 * s))
        using (var pen = new Pen(A(active || Clashes(costume) ? edge : Theme.Line), Math.Max(1, s)))
            g.DrawPath(pen, frame);
        Theme.DrawText(g, costume.CostumeText, FB(13 * s, true), A(edge), bx + 12 * s, cy - 16 * s, bw - 37 * s, 32 * s, localize: false);
        Theme.DrawText(g, Clashes(costume) ? "!" : "›", FB(17 * s, true), A(edge), bx + bw - 24 * s, cy - 16 * s, 16 * s, 32 * s);
        AddHit(id, bx, hitTop, bw, hitH);
    }

    void PaintSlotBar(Graphics g, float x, float y, float w)
    {
        var mod = _modIndex[_slotMod!];
        float s = _s;
        var own = mod.Keys.Select(k => k.Slot).ToHashSet();
        string hint = _fromSlot.Length == 0 ? "Extended slots are read-only." :
            !StandardSlots.Any(c => !own.Contains(c) && !_occupied.Contains(c)) ? "No free standard slots." :
            "Select an assigned slot, then a free slot.";
        Theme.DrawText(g, mod.Name + "  ·  " + mod.CostumeText, FB(15 * s, true), A(Theme.Text),
            x + 18 * s, y + 6 * s, w - 450 * s, 30 * s, localize: false);
        Theme.DrawText(g, hint, FB(13 * s), A(Theme.Muted), x + w - 425 * s, y + 6 * s, 405 * s, 30 * s, StringAlignment.Far);
        float bx = x + 18 * s;
        foreach (string slot in StandardSlots)
        {
            bool assigned = own.Contains(slot), occupied = _occupied.Contains(slot);
            LibraryButton(g, "lib:slot:" + slot, slot, bx, y + 43 * s, 67 * s, 34 * s,
                slot == _fromSlot || slot == _toSlot, _fromSlot.Length > 0 && (assigned || !occupied));
            if (assigned || occupied)
            {
                using var bar = new SolidBrush(A(occupied ? Theme.Warn : Theme.Accent));
                g.FillRectangle(bar, bx + 7 * s, y + 80 * s, 53 * s, 3 * s);
            }
            bx += 74 * s;
        }
        if (_fromSlot.Length > 0)
            Theme.DrawText(g, $"{_fromSlot} → {(_toSlot.Length > 0 ? _toSlot : "…")}", FM(14 * s, true), A(Theme.Text),
                bx, y + 43 * s, 166 * s, 34 * s, StringAlignment.Center);
        LibraryButton(g, "lib:move", "Move slot", x + w - 298 * s, y + 43 * s, 155 * s, 34 * s, true, _toSlot.Length > 0);
        LibraryButton(g, "lib:cancel", "Cancel", x + w - 131 * s, y + 43 * s, 112 * s, 34 * s);
    }
}
