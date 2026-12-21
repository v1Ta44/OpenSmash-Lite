using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using OpenSmash.Core;

namespace OpenSmash.Launcher;

// Quick Yuzu / Eden room dialog opened from the PLAY page card.
// Passwords stay in memory only and are never saved to disk.
internal sealed class YuzuRoomForm : Form
{
    public YuzuRoomSettings Settings { get; private set; }
    public string Password { get; private set; } = "";
    public bool DeferConnect { get; private set; }
    public bool WithMods { get; private set; }

    readonly TextBox host = new() { Name = "yuzu-host", MaxLength = 240, PlaceholderText = "127.0.0.1 or room.example.com" };
    readonly TextBox port = new() { Name = "yuzu-port", MaxLength = 5, PlaceholderText = "24872" };
    readonly TextBox nickname = new() { Name = "yuzu-nickname", MaxLength = 20, PlaceholderText = "OpenSmash" };
    readonly TextBox password = new() { Name = "yuzu-password", MaxLength = 128, UseSystemPasswordChar = true, PlaceholderText = "Optional (not saved)" };
    readonly CheckBox showPassword = new() { Name = "yuzu-show-password", Text = "Show", AutoSize = true };
    readonly ComboBox profile = new() { Name = "yuzu-profile", DropDownStyle = ComboBoxStyle.DropDownList };
    readonly CheckBox mods = new() { Name = "yuzu-mods", Text = "Start with enabled mods", AutoSize = true };
    readonly Label errorLabel = new() { Name = "yuzu-error", AutoSize = true, Visible = false };
    readonly TrackBar delay = new() { Name = "yuzu-delay", Minimum = OnlineDelay.Auto, Maximum = OnlineDelay.Max,
        TickFrequency = 1, SmallChange = 1, LargeChange = 1, AutoSize = false };
    public int Delay => delay.Value;

    internal static string DelayLabel(int frames) => frames == OnlineDelay.Auto ? UiLocale.Text("Auto")
        : UiLocale.Format(frames == 1 ? "{0} frame" : "{0} frames", frames);

    bool splitting;

    public YuzuRoomForm(YuzuRoomSettings initial, bool withMods, float scale, int initialDelay = OnlineDelay.Auto)
    {
        Settings = initial ?? new YuzuRoomSettings();
        Text = "Yuzu room";
        Name = "yuzu-room";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = false;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.CenterParent;
        BackColor = Theme.Bg2;
        ForeColor = Theme.Text;
        AutoScaleMode = AutoScaleMode.None;

        int width = (int)(480 * scale), pad = (int)(20 * scale), gap = (int)(8 * scale);
        var rows = new FlowLayoutPanel
        {
            FlowDirection = FlowDirection.TopDown,
            WrapContents = false,
            Padding = new Padding(pad),
        };

        Label Line(string text, Color color, float size = 14, bool bold = false, int above = 0, int below = 0) => new()
        {
            Text = text,
            ForeColor = color,
            Font = Theme.Body(size * scale, bold),
            AutoSize = true,
            MaximumSize = new Size(width, 0),
            Margin = new Padding(0, above, 0, below == 0 ? gap : below),
        };

        void StyleBox(TextBox box)
        {
            box.Font = Theme.Body(15 * scale);
            box.BackColor = Theme.Bg3;
            box.ForeColor = Theme.Text;
            box.BorderStyle = BorderStyle.FixedSingle;
            box.Margin = new Padding(0);
        }

        Button ActionBtn(string name, string text, Color bg)
        {
            var b = new Button
            {
                Name = name,
                Text = text,
                Width = width,
                Height = (int)(40 * scale),
                FlatStyle = FlatStyle.Flat,
                BackColor = bg,
                ForeColor = Theme.Text,
                Font = Theme.Body(14 * scale, true),
                Margin = new Padding(0, gap, 0, 0),
                UseVisualStyleBackColor = false,
            };
            b.FlatAppearance.BorderSize = 0;
            return b;
        }

        rows.Controls.Add(Line("YUZU ROOM", Theme.Text, 18, true, 0, (int)(4 * scale)));
        rows.Controls.Add(Line("Connect to an existing yuzu / Eden room server. After joining, open Local Wireless in the game to create or join a match.", Theme.Muted));

        host.PlaceholderText = UiLocale.Text("127.0.0.1 or room.example.com");
        password.PlaceholderText = UiLocale.Text("Optional (not saved)");
        var (initHost, initPort) = YuzuRoomSettings.SplitServer(Settings.Server);
        host.Text = initHost;
        port.Text = string.IsNullOrEmpty(initPort) ? YuzuRoomSettings.DefaultPort.ToString() : initPort;
        nickname.Text = string.IsNullOrEmpty(Settings.Nickname) ? "OpenSmash" : Settings.Nickname;

        StyleBox(host);
        StyleBox(port);
        StyleBox(nickname);
        StyleBox(password);

        rows.Controls.Add(Line("Room address and port", Theme.Text, 13, true, (int)(4 * scale), (int)(4 * scale)));
        var paste = new Button
        {
            Name = "yuzu-paste",
            Text = "Paste",
            Width = (int)(74 * scale),
            Height = host.PreferredHeight,
            FlatStyle = FlatStyle.Flat,
            BackColor = Theme.Accent2,
            ForeColor = Theme.Text,
            Font = Theme.Body(13 * scale, true),
            Margin = new Padding(gap, 0, 0, 0),
            UseVisualStyleBackColor = false,
        };
        paste.FlatAppearance.BorderSize = 0;
        port.Width = (int)(86 * scale);
        port.Margin = new Padding(gap, 0, 0, 0);
        host.Width = Math.Max((int)(180 * scale), width - port.Width - paste.Width - gap * 2);

        var serverRow = new FlowLayoutPanel { WrapContents = false, AutoSize = true, Margin = new Padding(0, 0, 0, gap) };
        serverRow.Controls.Add(host);
        serverRow.Controls.Add(port);
        serverRow.Controls.Add(paste);
        rows.Controls.Add(serverRow);

        host.TextChanged += (_, _) => TrySplitHostInput();
        port.KeyPress += (_, e) =>
        {
            if (!char.IsControl(e.KeyChar) && (e.KeyChar < '0' || e.KeyChar > '9'))
                e.Handled = true;
        };
        paste.Click += (_, _) =>
        {
            string copied = "";
            try { copied = Clipboard.GetText() ?? ""; } catch (ExternalException) { }
            ApplyHostAndMaybePort(copied);
            host.Focus();
            host.SelectionStart = host.TextLength;
        };

        rows.Controls.Add(Line("Room nickname", Theme.Text, 13, true, (int)(2 * scale), (int)(4 * scale)));
        nickname.Width = width;
        nickname.Margin = new Padding(0, 0, 0, gap);
        rows.Controls.Add(nickname);

        rows.Controls.Add(Line("Room password", Theme.Text, 13, true, (int)(2 * scale), (int)(4 * scale)));
        showPassword.ForeColor = Theme.Muted;
        showPassword.Font = Theme.Body(13 * scale);
        showPassword.Margin = new Padding(gap, (int)(4 * scale), 0, 0);
        showPassword.CheckedChanged += (_, _) => password.UseSystemPasswordChar = !showPassword.Checked;
        password.Width = Math.Max((int)(200 * scale), width - showPassword.PreferredSize.Width - gap - (int)(12 * scale));
        var pwdRow = new FlowLayoutPanel { WrapContents = false, AutoSize = true, Margin = new Padding(0, 0, 0, gap) };
        pwdRow.Controls.Add(password);
        pwdRow.Controls.Add(showPassword);
        rows.Controls.Add(pwdRow);

        rows.Controls.Add(Line("Compatibility", Theme.Text, 13, true, (int)(2 * scale), (int)(4 * scale)));
        profile.Font = Theme.Body(14 * scale);
        profile.BackColor = Theme.Bg3;
        profile.ForeColor = Theme.Text;
        profile.Width = width;
        profile.Margin = new Padding(0, 0, 0, gap);
        profile.Items.AddRange(new object[] { UiLocale.Text("Eden / compatible"), UiLocale.Text("Historical yuzu") });
        profile.SelectedIndex = string.Equals(Settings.Profile, "yuzu", StringComparison.OrdinalIgnoreCase) ? 1 : 0;
        rows.Controls.Add(profile);

        var delayLabel = Line("Input delay", Theme.Text, 13, true, 0, (int)(2 * scale));
        delayLabel.Name = "yuzu-delay-label";
        void UpdateDelay() => delayLabel.Text = UiLocale.Format("Input delay · {0}   (Auto / 0-25 frames)", DelayLabel(Delay));
        delay.AccessibleName = UiLocale.Text("Input delay");
        delay.Width = width;
        delay.Height = (int)(36 * scale);
        delay.Margin = Padding.Empty;
        delay.Value = initialDelay;
        delay.ValueChanged += (_, _) => UpdateDelay();
        UpdateDelay();
        rows.Controls.Add(delayLabel);
        rows.Controls.Add(delay);

        mods.Checked = withMods;
        mods.ForeColor = Theme.Text;
        mods.Font = Theme.Body(13 * scale);
        mods.Margin = new Padding(0, (int)(2 * scale), 0, (int)(4 * scale));
        rows.Controls.Add(mods);

        errorLabel.ForeColor = Theme.Warn;
        errorLabel.Font = Theme.Body(13 * scale);
        errorLabel.MaximumSize = new Size(width, 0);
        errorLabel.Margin = new Padding(0, (int)(2 * scale), 0, (int)(2 * scale));
        rows.Controls.Add(errorLabel);

        var connect = ActionBtn("yuzu-connect", "CONNECT & PLAY", Theme.Accent);
        var inGame = ActionBtn("yuzu-ingame", "OPEN IN-GAME PANEL", Theme.Accent2);
        connect.Click += (_, _) => Finish(deferConnect: false);
        inGame.Click += (_, _) => Finish(deferConnect: true);
        rows.Controls.Add(connect);
        rows.Controls.Add(inGame);

        // Keep both launch actions reachable even on small or scaled displays.
        rows.Dock = DockStyle.Fill;
        rows.AutoScroll = true;
        Controls.Add(rows);
        void Fit()
        {
            int height = rows.GetPreferredSize(new Size(width + 2 * pad, 0)).Height;
            int max = Screen.FromControl(this).WorkingArea.Height - (Height - ClientSize.Height) - 2 * gap;
            ClientSize = new Size(width + 2 * pad + SystemInformation.VerticalScrollBarWidth, Math.Min(height, max));
        }
        Fit();
        KeyPreview = true;
        KeyDown += (_, e) => { if (e.KeyCode == Keys.Escape) DialogResult = DialogResult.Cancel; };
        AcceptButton = connect;
        host.TextChanged += (_, _) => AcceptButton = string.IsNullOrWhiteSpace(host.Text) ? inGame : connect;
        Shown += (_, _) =>
        {
            Fit();
            AcceptButton = string.IsNullOrWhiteSpace(host.Text) ? inGame : connect;
            host.Focus();
            host.SelectAll();
        };
        UiLocale.Attach(this);
    }

    void ApplyHostAndMaybePort(string raw)
    {
        string text = (raw ?? "").Trim().Replace('\uFF1A', ':');
        if (text.Length == 0) return;
        int colon = text.LastIndexOf(':');
        splitting = true;
        try
        {
            if (colon >= 0)
            {
                string h = text[..colon].Trim();
                string p = text[(colon + 1)..].Trim();
                host.Text = h.Length > host.MaxLength ? h[..host.MaxLength] : h;
                if (p.Length > 0)
                {
                    string digits = "";
                    foreach (char c in p)
                        if (c >= '0' && c <= '9' && digits.Length < 5) digits += c;
                    if (digits.Length > 0) port.Text = digits;
                }
            }
            else
            {
                host.Text = text.Length > host.MaxLength ? text[..host.MaxLength] : text;
            }
        }
        finally { splitting = false; }
    }

    void TrySplitHostInput()
    {
        if (splitting) return;
        string text = host.Text ?? "";
        if (!text.Contains(':') && !text.Contains('\uFF1A')) return;
        string normalized = text.Replace('\uFF1A', ':');
        int colon = normalized.LastIndexOf(':');
        string h = normalized[..colon].Trim();
        string p = normalized[(colon + 1)..].Trim();
        if (p.Length == 0) return;
        splitting = true;
        try
        {
            host.Text = h;
            host.SelectionStart = host.TextLength;
            string digits = "";
            foreach (char c in p)
                if (c >= '0' && c <= '9' && digits.Length < 5) digits += c;
            if (digits.Length > 0) port.Text = digits;
        }
        finally { splitting = false; }
    }

    void ShowError(string message, Control? focus = null)
    {
        errorLabel.Text = UiLocale.Text(message);
        errorLabel.Visible = true;
        focus?.Focus();
    }

    void Finish(bool deferConnect)
    {
        errorLabel.Visible = false;
        string h = host.Text.Trim();
        string p = port.Text.Trim();
        string addrErr = YuzuRoomSettings.ValidateHostAndPort(h, p, requireServer: !deferConnect);
        if (addrErr != null)
        {
            ShowError(addrErr, addrErr.Contains("port", StringComparison.OrdinalIgnoreCase) ? port : host);
            return;
        }
        string combined = YuzuRoomSettings.CombineServer(h, p);
        var built = new YuzuRoomSettings
        {
            Server = combined,
            Nickname = nickname.Text,
            Profile = profile.SelectedIndex == 1 ? "yuzu" : "eden",
        };
        string pwd = password.Text ?? "";
        string err = built.Validate(pwd, requireServer: !deferConnect);
        if (err != null)
        {
            Control target = err.Contains("nickname", StringComparison.OrdinalIgnoreCase) ? nickname
                : err.Contains("password", StringComparison.OrdinalIgnoreCase) ? password
                : host;
            ShowError(err, target);
            return;
        }
        Settings = built;
        Password = pwd;
        DeferConnect = deferConnect;
        WithMods = mods.Checked;
        DialogResult = DialogResult.OK;
    }
}
