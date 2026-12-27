"""Drive the Windows display policy with simulated guest room transitions."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import cc  # noqa: E402


def source(name):
    return (ROOT / 'runtime' / (name + '.c')).read_text(encoding='utf-8')


def function(name, signature):
    code = source(name)
    start = code.index(signature)
    return code[start:code.index('\n}', start) + 2] + '\n'


class Wiring(unittest.TestCase):
    def test_input_and_renderers(self):
        pad = source('hle_pad')
        self.assertIn("align && *align == '0' ? NULL : CreateEventW", pad)
        self.assertNotIn('display_latency_active', pad)
        self.assertIn('display_latency_start(net_configured())', source('host'))
        self.assertIn('display_latency_room(latency_room_now())', source('host'))
        self.assertIn('if (latency != requested_latency) set_frame_latency(latency)', source('gpu_d3d11'))
        self.assertNotIn('display_latency_active', source('gpu_vk'))
        self.assertNotIn('display_dxgi_', source('gpu_vk'))


@unittest.skipUnless(os.name == 'nt' and (os.path.exists(cc.CLANG) or shutil.which(cc.CLANG)),
                     'Windows display driver needs clang-cl')
class OnlineLatencyGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.exe = cls.folder / 'gate.exe'
        # Keep the real display loader, room predicates, VI selector and Vulkan mode
        # choice. Only emulate monitor capabilities, guest state and timestamps.
        ldn = source('hle_net').splitlines()
        driver = r"""
#define main renderertest_main
#include "tools/dev/renderertest.c"
#undef main
static int session, melee, gn, rb, rb_online, connected = 1;
static struct { SRWLOCK lock; int state; } L;
static int node_of(u32 ip) { return ip == 1 ? 0 : -1; }
u32 net_local_ip(void) { return connected; }
int rb_net_fight_now(void) { return rb; }
int rb_online_match_now(void) { return rb_online; }
static int penalty_session_state(void) { return session; }
int online_gn_match_now(void) { return gn; }
#define ld8(addr) melee
static LONG64 ll_freq = 10000000, ll_margin;
static int ll_update, ll_adaptive, window_sync;
int gpu_timestamps_on(void) { return !getenv("NO_TIMESTAMPS"); }
#ifndef VK_KHR_swapchain
typedef int VkPresentModeKHR;
enum { VK_PRESENT_MODE_IMMEDIATE_KHR, VK_PRESENT_MODE_MAILBOX_KHR, VK_PRESENT_MODE_FIFO_KHR };
#endif
static int have_immediate = 1, have_mailbox = 1;
"""
        driver += next(line for line in ldn if line.startswith('enum { LS_NONE')) + '\n'
        driver += next(line for line in ldn if line.startswith('static int has_network(')) + '\n'
        driver += function('hle_net', 'int ldn_in_network(u32 ip) {')
        driver += function('hle_online_delay', 'int online_room_now(void) {')
        driver += function('host', 'static const char *latency_room_now(void) {')
        driver += function('ipc_vi', 'static void ll_select_margin(void) {')
        driver += function('gpu_vk', 'static VkPresentModeKHR wanted_mode(void) {')
        driver += function('hle_latency', 'static int frame_index(void) {')
        driver += r"""
static void sample(void) {
    display_latency_room(latency_room_now());
    ll_select_margin();
    printf("%d %d %d %d %d %d %d %d\n", display_latency_active(), ll_adaptive,
           (int)(ll_margin / 100), display_dxgi_latency(), display_dxgi_fast_present(),
           display_latency(), wanted_mode(), frame_index());
    if (ll_adaptive) ll_margin = 12500;  /* simulate convergence */
}
int main(int argc, char **argv) {
    display_latency_start(atoi(argv[1]));
    tf_hz = atoi(argv[2]);
    current_mode = MODE_BORDERLESS;
    have_mailbox = atoi(argv[3]);
    sample();                                      /* transport alone */
    L.state = LS_STATION; sample();                /* scan */
    L.state = LS_AP; sample();
    L.state = LS_AP_CREATED; sample(); sample();   /* host */
    L.state = LS_INITIALIZED; sample();            /* left */
    L.state = LS_CONNECTED; sample();              /* station */
    connected = 0; sample();                       /* disconnect */
    L.state = LS_NONE; connected = 1;
    session = 2; sample();                         /* gathering, including Native Arena */
    session = 1; gn = fight = 1; melee = 20; sample();
    melee = 14; sample();                          /* Quickplay */
    fight = 0; sample();                           /* stale mode */
    fight = 1; melee = 1; sample();                /* training */
    rb = 1; sample(); rb = 0; sample();
    rb_online = 2; sample(); rb_online = 0; sample();
    display_set_latency(2); sample();
    display_set_latency(0); sample();
    return 0;
}
"""
        src = cls.folder / 'gate.c'
        src.write_text(driver, encoding='utf-8')
        cmd = [cc.CLANG, '/nologo', '/O1', *cc.LINK_FLAGS, *cc.CFLAGS, '/I' + str(ROOT), str(src),
               '/Fe' + str(cls.exe), '/Fo' + tmp.name + os.sep, '/link', *cc.LINK_OPTIONS]
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)

    def run_gate(self, configured=1, hz=240, mailbox=1, ini='', timestamps=True, **opts):
        path = self.folder / 'display.ini'
        path.write_text('pacing = clock\n' + ini)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('SSBU_') and k != 'NO_TIMESTAMPS'}
        env.update({'SSBU_' + k: str(v) for k, v in opts.items()})
        env['SSBU_DISPLAY'] = str(path)
        if not timestamps:
            env['NO_TIMESTAMPS'] = '1'
        result = subprocess.run([self.exe, str(configured), str(hz), str(mailbox)], cwd=self.folder,
                                capture_output=True, text=True, env=env, timeout=10, check=True)
        return [tuple(map(int, line.split())) for line in result.stdout.splitlines()], result.stderr

    def test_offline_and_force_off(self):
        for options in (dict(configured=0), dict(ONLINE_LATENCY_GATE=0)):
            rows, log = self.run_gate(**options)
            self.assertEqual(set(rows[:-2]), {(0, 0, 400, 3, 0, 3, 1, 1)})
            self.assertNotIn('online gate live=', log)

    def test_auto_room_edges_and_stable_vulkan(self):
        for options in ({}, dict(ONLINE_LATENCY_GATE='auto', ini='latency = auto')):
            rows, log = self.run_gate(**options)
            live = [0, 0, 0, 1, 1, 0, 1, 0, 1, 1, 1, 0, 0, 1, 0, 1, 0]
            for i, active in enumerate(live):
                margin = 125 if active and live[i-1] else 400
                self.assertEqual(rows[i], (active, active, margin, 1 if active else 3, active, 1, 0, 1))
            for edge in ('on', 'off'):
                self.assertEqual(log.count('online gate live=' + edge), 5)
            self.assertEqual([r[3] for r in rows[-2:]], [2, 3])

    def test_force_on_and_refresh_policy(self):
        for hz, fast in ((60, 0), (119, 0), (120, 1), (240, 1)):
            rows, log = self.run_gate(configured=0, hz=hz, ONLINE_LATENCY_GATE=1)
            self.assertEqual(rows[0], (1, 1, 400, 1, fast, 1, 1 - fast, 1))
            self.assertEqual({r[0] for r in rows}, {1})
            self.assertNotIn('online gate live=', log)

    def test_saved_mode_and_env_priority(self):
        for configured in (0, 1):
            for mode, gate in (("low", 1), ("stable", 0), ("auto", "auto"), ("unknown", "auto")):
                with self.subTest(configured=configured, mode=mode):
                    rows, _ = self.run_gate(configured, ini="latency_mode = " + mode)
                    expected, _ = self.run_gate(configured, ONLINE_LATENCY_GATE=gate)
                    self.assertEqual(rows, expected)
            for gate in ("auto", 0, 1):
                expected, _ = self.run_gate(configured, ONLINE_LATENCY_GATE=gate)
                rows, _ = self.run_gate(configured, ini="latency_mode = low", ONLINE_LATENCY_GATE=gate)
                self.assertEqual(rows, expected)
        rows, _ = self.run_gate(0, ini="latency_mode = low\nlatency = 3")
        self.assertEqual(rows[0], (1, 1, 400, 3, 1, 3, 0, 1))

    def test_individual_overrides(self):
        rows, _ = self.run_gate(ONLINE_LATENCY_GATE=0, LATENCY=1, ini='latency = 2',
                                FAST_PRESENT=1, LOW_LATENCY_ADAPTIVE=1, FRAME_INDEX=0, hz=60)
        self.assertEqual(rows[0], (0, 1, 400, 1, 1, 1, 0, 0))
        self.assertEqual({r[3] for r in rows}, {1})
        rows, _ = self.run_gate(ONLINE_LATENCY_GATE=1, LOW_LATENCY_ADAPTIVE=0,
                                FAST_PRESENT=0, ini='latency = 3', FRAME_INDEX=2)
        self.assertEqual(set(rows[:-2]), {(1, 0, 400, 3, 0, 3, 1, 2)})
        rows, _ = self.run_gate(LOW_LATENCY_MARGIN=2.75, LOW_LATENCY_ADAPTIVE=1, ini='latency = 2')
        self.assertEqual({(r[1], r[2], r[3], r[5]) for r in rows[:-2]}, {(0, 275, 2, 2)})
        rows, _ = self.run_gate(timestamps=False, LOW_LATENCY_ADAPTIVE=1)
        self.assertEqual({r[1] for r in rows}, {0})

    def test_auto_depth_and_saved_menu_selection(self):
        rows, _ = self.run_gate(LATENCY='auto', ini='latency = 2')
        self.assertEqual([rows[i][3] for i in (0, 3, 5, -2)], [3, 1, 3, 3])
        rows, _ = self.run_gate(LATENCY='invalid', ini='latency = 2')
        self.assertEqual([rows[i][3] for i in (0, 3, 5, -1)], [2, 2, 2, 3])
        rows, _ = self.run_gate(configured=0, ini='latency = invalid')
        self.assertEqual(rows[0][3], 3)

    def test_tearfree_and_legacy_fallback(self):
        for value in (1, 2):
            rows, _ = self.run_gate(VK_TEARFREE=value, FAST_PRESENT=1)
            self.assertEqual({r[6] for r in rows}, {1})
        rows, _ = self.run_gate(configured=0, mailbox=0)
        self.assertEqual(rows[0][6], 2)  # original high refresh FIFO without mailbox
        rows, _ = self.run_gate(configured=0, mailbox=0, VK_TEARFREE=0)
        self.assertEqual(rows[0][6], 0)
        rows, _ = self.run_gate(configured=0, FAST_PRESENT='auto')
        self.assertEqual(rows[0][4:7], (1, 3, 0))
