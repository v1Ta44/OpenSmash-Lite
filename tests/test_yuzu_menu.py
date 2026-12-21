"""Interactive post-launch Yuzu room connection panel and mid-game server switching in gpu_menu.c."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from test_yuzu_client import ROOT, RoomFixture
from test_lobby_menu import Menu, build, until


@unittest.skipUnless(os.name == 'nt', 'Windows compatibility client')
class YuzuMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all((ROOT / 'build/yuzu' / name).is_file() for name in ('enet.dll', 'libzstd.dll')):
            raise unittest.SkipTest('run python tools/yuzu_client_deps.py first')
        cls.folder = tempfile.TemporaryDirectory(prefix='yuzu menu ')
        try:
            cls.exe = build(cls.folder.name, yuzu=True)
        except BaseException:
            cls.folder.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def _edit_text_row(self, menu, label, text):
        menu.go_to(label)
        menu.key('ENTER')
        for _ in range(40):
            menu.key('BKSP')
        menu.type(text)

    def test_room_delay_steps_sync_and_match_boundary(self):
        for arena in ('0', '1'):
            with self.subTest(native_arena=arena):
                m = Menu(self.exe, self.folder.name, args=['--online'], SSBU_NET_BACKEND='yuzu',
                         SSBU_YUZU_DEFER_CONNECT='1', SSBU_YUZU_OPEN_PANEL='1', SSBU_RB='0',
                         SSBU_NATIVE_ARENA=arena, SSBU_YUZU_LIBDIR=str(ROOT / 'build/yuzu'))
                self.addCleanup(m.close)
                m.net(wait=0.2)
                m.go_to('Input delay')
                self.assertEqual(m.at()['value'], 'Auto')
                self.assertIn('next match without restarting', m.at()['help'])
                m.pad('RIGHT')
                self.assertEqual(m.file('online_delay.txt'), '0')
                # Setter path, followed by the first frame and a mid-match change.
                self.assertEqual(m.ask('delay 3 8 1'), '0')
                self.assertEqual(m.ask('delay 4 0 0'), '0')
                self.assertIn('8', m.at()['note'])
                m.key('RIGHT', 25)
                self.assertEqual(m.at()['value'], '25 frames')
                self.assertEqual(m.ask('delay 4 0 0'), '0')
                self.assertEqual(m.ask('delay 4 9 1'), '0')
                # Next setup can also run without a setter.
                self.assertEqual(m.ask('delay 2 7 0'), '25')
                self.assertEqual(m.ask('delay 4 25 0'), '25')
                self.assertIn('7', m.at()['note'])
                rows = m.rows()
                y = 262 + 50 * (1 + rows[1]['gaps'])
                m.ok(f'mouse 1500 {y}')
                m.ok('click L')
                self.assertEqual(m.file('online_delay.txt'), 'auto')
                self.assertEqual(m.ask('delay 4 25 0'), '25')
                self.assertEqual(m.ask('delay 1 25 0'), '7')
                m.ok(f'mouse 805 {y}')
                m.ok('click L')
                self.assertEqual(m.file('online_delay.txt'), '25')
                for line, expected in [('12', '12 frames'), ('-3', 'Auto'), ('7x', 'Auto'), ('99', '25 frames')]:
                    (m.dir / 'online_delay.txt').write_text(line)
                    self.assertEqual(m.at()['value'], expected)
                self.assertTrue(until(lambda: any('online step: state 4, delay 25' in line for line in m.log), 2))
                self.assertFalse(any("rollback's Online match" in line or 'cannot write' in line for line in m.log))

    def test_chinese_delay_and_room(self):
        m = Menu(self.exe, self.folder.name, args=['--online'], SSBU_NET_BACKEND='yuzu',
                 SSBU_YUZU_DEFER_CONNECT='1', SSBU_YUZU_OPEN_PANEL='1', SSBU_RB='0',
                 SSBU_UI_LANGUAGE='zh-CN', SSBU_YUZU_LIBDIR=str(ROOT / 'build/yuzu'))
        self.addCleanup(m.close)
        m.net(wait=0.2)
        self.assertIn('房间地址', m.labels())
        m.go_to('联机输入延迟')
        self.assertEqual(m.at()['value'], '自动')
        self.assertIn('下一局生效，无需重启', m.at()['help'])
        self.assertEqual(m.ask('delay 4 6 0'), '6')
        m.key('LEFT')
        self.assertEqual(m.at()['note'], '上局自动值 6 帧')
        self.assertEqual(m.at()['value'], '25 帧')
        self.assertNotIn('5 大厅', m.draw())

    def test_post_launch_connection_panel_and_live_server_switch(self):
        room1 = RoomFixture(expected_name='PanelOne', expected_password='pw1')
        room2 = RoomFixture(expected_name='PanelTwo', expected_password='pw2')
        self.addCleanup(room1.close)
        self.addCleanup(room2.close)
        menu = Menu(self.exe, self.folder.name, args=['--online'], name='PanelOne',
                    files={'online_server.txt': 'native.example:39420 friends\n',
                           'online_protocol.txt': '3\n', 'online_rollback.txt': 'on\n'},
                    SSBU_NET_BACKEND='yuzu', SSBU_YUZU_SERVER='', SSBU_YUZU_PASSWORD='',
                    SSBU_YUZU_DEFER_CONNECT='1', SSBU_YUZU_OPEN_PANEL='1',
                    SSBU_YUZU_LIBDIR=str(ROOT / 'build/yuzu'), SSBU_YUZU_PROXY_PROFILE='eden',
                    SSBU_RB='0', SSBU_RUNAHEAD='0')
        self.addCleanup(menu.close)
        self.assertEqual(menu.net(wait=0.2), (0, 0, 0))  # deferred start: not connected yet

        is_open, page, _, _ = menu.page()
        self.assertEqual((is_open, page), (1, 2))  # automatically opened onto Online tab
        self.assertIn('Not connected', menu.row('Now')['value'])
        self.assertEqual(menu.labels(),
                         ['Now', 'Input delay', 'Room address', 'Room port', 'Room nickname', 'Room password', 'Compatibility', 'Connect'])

        # No lobby shortcut is needed: the room panel is the Online page.
        drawing = menu.draw()
        self.assertNotIn('5 Lobby', drawing)
        self.assertIn('5 Mods', drawing)
        menu.type('5')
        self.assertEqual(menu.page()[1], 5)
        menu.pad('L')
        self.assertEqual(menu.page()[1], 3)
        menu.key('TAB')
        self.assertEqual(menu.page()[1], 5)
        menu.type('3')
        menu.ok('mouse 1330 185 1920 1080')
        menu.ok('click L')
        self.assertEqual(menu.page()[1], 5)
        menu.type('3')
        self.assertEqual(menu.page()[1], 2)

        # Configure room 1 in-game via separate address + port fields and verify password masking.
        self._edit_text_row(menu, 'Room address', '127.0.0.1')
        menu.key('ENTER')
        self._edit_text_row(menu, 'Room port', 'abc99999')  # letters ignored, 99999 rejected
        menu.key('ENTER')
        self.assertEqual(menu.row('Room port')['value'], '24872')
        self._edit_text_row(menu, 'Room port', str(room1.port))
        menu.key('ENTER')
        self.assertEqual(menu.row('Room port')['value'], str(room1.port))
        self._edit_text_row(menu, 'Room nickname', 'PanelOne')
        menu.key('ENTER')

        menu.go_to('Room password')
        menu.key('ENTER')
        for _ in range(20):
            menu.key('BKSP')
        menu.type('pw1')
        drawn = '\n'.join(menu.draw())
        self.assertIn('***_', drawn)
        self.assertNotIn('pw1', drawn)
        menu.key('ENTER')

        menu.go_to('Connect')
        menu.key('ENTER')
        menu.value_until('Now', lambda v: f'127.0.0.1:{room1.port}' in v and '2 players' in v, wait=6.0)
        self.assertIn('Disconnect', menu.labels())
        self.assertIn('Switch / Reconnect', menu.labels())

        cfg1 = json.loads((menu.dir / 'config/yuzu_client.json').read_text(encoding='utf-8'))
        self.assertEqual(cfg1, {'server': f'127.0.0.1:{room1.port}', 'nickname': 'PanelOne', 'proxy_profile': 'eden'})

        # Switch live in-game to room 2 by pasting host:port into Room address (auto-splits port).
        self._edit_text_row(menu, 'Room address', f'127.0.0.1:{room2.port}')
        menu.key('ENTER')
        self.assertEqual(menu.row('Room address')['value'], '127.0.0.1')
        self.assertEqual(menu.row('Room port')['value'], str(room2.port))
        self._edit_text_row(menu, 'Room nickname', 'PanelTwo')
        menu.key('ENTER')
        self._edit_text_row(menu, 'Room password', 'pw2')
        menu.key('ENTER')
        menu.go_to('Compatibility')
        menu.key('RIGHT')
        self.assertEqual(menu.row('Compatibility')['value'], 'Historical yuzu')
        menu.go_to('Switch / Reconnect')
        menu.key('ENTER')
        menu.value_until('Now', lambda v: f'127.0.0.1:{room2.port}' in v and '2 players' in v, wait=6.0)

        cfg2 = json.loads((menu.dir / 'config/yuzu_client.json').read_text(encoding='utf-8'))
        self.assertEqual(cfg2, {'server': f'127.0.0.1:{room2.port}', 'nickname': 'PanelTwo', 'proxy_profile': 'yuzu'})

        # Disconnect cleanly in-game.
        menu.go_to('Disconnect')
        menu.key('ENTER')
        menu.value_until('Now', lambda v: 'Not connected' in v, wait=5.0)
        self.assertNotIn('Disconnect', menu.labels())

        # Native files stayed untouched throughout.
        self.assertEqual(menu.file('online_server.txt'), 'native.example:39420 friends')
        self.assertEqual(menu.file('online_protocol.txt'), '3')
        self.assertEqual(menu.file('online_rollback.txt'), 'on')
        self.assertEqual(room1.packets(6), [])
        self.assertEqual(room2.packets(6), [])


if __name__ == '__main__':
    unittest.main()
