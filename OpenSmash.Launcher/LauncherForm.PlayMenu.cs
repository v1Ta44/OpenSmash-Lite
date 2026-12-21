using System;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using OpenSmash.Core;

namespace OpenSmash.Launcher
{
    // The PLAY page: PLAY (the header's and the home page's) opens it, and its cards start the game without or with
    // mods, or host / join a private room; below them the RANKED card of SSBU Arena (LauncherForm.Arena.cs: install, update,
    // play, all from here) across the page.
    public partial class LauncherForm
    {
        /// <summary>the play choices, including direct host/join and Yuzu room</summary>
        static string[] PlayChoices => OpenSmash.Core.YuzuRoomSettings.Supported
            ? new[] { "play:vanilla", "play:mods", "play:hostjoin", "play:yuzu" }
            : new[] { "play:vanilla", "play:mods", "play:hostjoin" };

        static int PlayColumns => 2;

        void OpenPlayPage()
        {
            if (Busy) return;
            if (!_built)
            {
                UiLocale.Message("The game is not built yet. Run the installer first.", "OpenSmash");
                return;
            }
            GoView("play");
            _ = ArenaLook();   // (LauncherForm.Arena.cs: the install looked at again, at most every 30 s)
            _sel = Math.Max(0, Array.IndexOf(PlayChoices, "play:" + _launchMode));   // (the last of the two started)
            Invalidate();
        }

        bool ActivatePlayHit(string id)
        {
            switch (id)
            {
                case "play:vanilla":
                case "play:mods":
                    if (!Busy) { SetLaunchMode(id == "play:vanilla" ? "vanilla" : "mods"); StartPlay(); }
                    return true;
                case "play:hostjoin": StartHostJoin(); return true;
                case "play:yuzu": StartYuzuRoom(); return true;
            }
            return false;
        }

        // Remembered in build\launch_mode.txt.
        void SetLaunchMode(string mode)
        {
            if (_privatePlay != null || _yuzuLaunch != null) return;   // (Host / Join or Yuzu quick card starts with its chosen mode, and the saved choice stays)
            _launchMode = mode;
            try
            {
                Directory.CreateDirectory(_buildDir);
                File.WriteAllText(Path.Combine(_buildDir, "launch_mode.txt"), _launchMode + "\n");
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }

        bool PlayKey(KeyEventArgs e)
        {
            int n = PlayChoices.Length, cols = PlayColumns;
            if (e.KeyCode == Keys.Left) _sel = (_sel + n - 1) % n;
            else if (e.KeyCode == Keys.Right) _sel = (_sel + 1) % n;
            else if (e.KeyCode == Keys.Up) { if (_sel >= cols) _sel = Math.Max(0, _sel - cols); }
            else if (e.KeyCode == Keys.Down) _sel = Math.Min(n - 1, _sel + cols);
            else if (e.KeyCode == Keys.Enter) ActivateHit(_hover.StartsWith("play:") ? _hover : PlayChoices[Math.Min(_sel, n - 1)]);
            else if (e.KeyCode == Keys.Escape || e.KeyCode == Keys.Back) GoBack();
            else return false;
            Invalidate();
            return true;
        }

        void PaintPlayPage(Graphics g, int W, int H)
        {
            float s = _s, x = Gutter * s, y = ContentTop * s;
            int cols = PlayColumns;
            float gap = 18 * s, cw = (W - 2 * x - gap * (cols - 1)) / cols, ch = 200 * s;
            PaintSectionHead(g, "01 / PLAY", "PLAY");
            var choices = PlayChoices;
            for (int i = 0; i < choices.Length; i++)
            {
                string id = choices[i];
                bool selected = _keys && i == _sel && !_hover.StartsWith("play:");
                var (badge, title, desc) = id switch
                {
                    "play:vanilla" => ("VANILLA", "PLAY VANILLA", "The game as it is: your mods stay off."),
                    "play:mods" => ("MODS", "PLAY MODDED", "The game with your enabled mods."),
                    "play:hostjoin" => ("FRIENDS", "HOST / JOIN", "A private room by code, with your mods."),
                    _ => ("YUZU", "YUZU ROOM", "Connect to a yuzu / Eden room server by address and port."),
                };
                bool live = !Busy;
                PaintCard(g, live ? id : "", x + (i % cols) * (cw + gap), y + 16 * s + (i / cols) * (ch + gap), cw, ch, i, selected,
                    badge, id == "play:mods" ? Theme.Accent : Color.Empty, Theme.Text, title, desc, wrap: cols > 2, number: (i + 1).ToString("00"));
            }
        }
    }
}
