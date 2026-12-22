"""Exercise the runtime's pacing math without starting a renderer."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import cc  # noqa: E402


def function(file, signature):
    source = (ROOT / 'runtime' / file).read_text(encoding='utf-8')
    start = source.index(signature)
    return source[start:source.index('\n}', start) + 2] + '\n'


def test_latency_policy():
    code = r'''
#include <assert.h>
#include <math.h>
#include <stdint.h>
typedef long long LONG64;
typedef uint64_t u64;
static LONG64 ll_freq=10000000, ll_margin=40000;
static u64 gft_total;
static int gft_ntail, gft_nafter, sample_count;
static double gft_tail[2], gft_after[2], work[2];
#define AcquireSRWLockShared(p) ((void)0)
#define ReleaseSRWLockShared(p) ((void)0)
static int gft_pct(double *ring, int n, double *a, double *b) {
    *a=ring[0]; *b=ring[1]; return n;
}
static int gpu_frame_ms_stats(double *a, double *b) {
    return gft_pct(work,sample_count,a,b);
}
'''
    code += function('ipc_vi.c', 'static double ll_guard_ms(')
    code += function('ipc_vi.c', 'static void ll_update_margin(')
    code += function('gpu_display.c', 'static int fast_present_wanted(')
    code += r'''
int main(void) {
    assert(!fast_present_wanted(-1,0,0,60));
    assert(!fast_present_wanted(-1,0,60,60));
    assert(!fast_present_wanted(-1,0,165,120));
    assert(fast_present_wanted(-1,0,120,60));
    assert(fast_present_wanted(-1,0,240,120));
    assert(!fast_present_wanted(0,0,240,60));
    assert(!fast_present_wanted(1,1,240,60));
    assert(fast_present_wanted(1,0,60,60));
    /* D3D timestamps can span most of a refresh even on an idle card. */
    assert(ll_guard_ms(16.67,16,17,0,0,0) < 4);
    assert(ll_guard_ms(8,1,30,0,0,0) == 8);
    assert(ll_guard_ms(16,1,2,1,9,10) > 4);
    assert(ll_guard_ms(16,1,2,1,2,16) > 4);
    work[0]=1; work[1]=2;
    sample_count=31; gft_total=31;
    ll_update_margin(166666);
    assert(ll_margin==40000);
    sample_count++; gft_total++;
    ll_update_margin(166666);
    assert(ll_margin==37500);
    gft_nafter=32; gft_after[1]=16; gft_total++;
    ll_update_margin(166666);
    assert(ll_margin>50000);
    /* No new timestamps: fall back to legacy margin. */
    ll_update_margin(166666);
    assert(ll_margin==40000);
    return 0;
}
'''
    with tempfile.TemporaryDirectory() as tmp:
        src, exe = Path(tmp) / 'policy.c', Path(tmp) / 'policy.exe'
        src.write_text(code)
        command = ([cc.CLANG, '/nologo', *cc.LINK_FLAGS, str(src), '/Fe' + str(exe), '/link', *cc.LINK_OPTIONS]
                   if os.name == 'nt' else ['cc', '-std=c11', str(src), '-lm', '-o', str(exe)])
        subprocess.run(command, cwd=tmp, check=True)
        subprocess.run([str(exe)], cwd=tmp, check=True)


def test_input_wakes_after_publication_and_before_dequeue():
    for file, signature, lock in [('hle_padusb.c', 'static void adapter_report(', 'usb_lock'),
                                  ('hle_padusb.c', 'static void switch2_report(', 'usb_lock'),
                                  ('hle_padble.c', 'static void on_report(', 'pads_lock')]:
        body = function(file, signature)
        assert body.index(f'ReleaseSRWLockExclusive(&{lock})') < body.index('pad_poll_wake(0)')
    release = function('ipc_vi.c', 'static void ll_release_held(')
    assert release.index('pad_poll_wake(1)') < release.index('queue_lock()')
    vsync = function('ipc_vi.c', 'static DWORD WINAPI vsync_thread(')
    assert vsync.index('if (!fast && !hold) pad_poll_wake(1)') < vsync.index('take_oldest_held(hold)')
    wake = function('hle_pad.c', 'void pad_poll_wake(')
    assert 'SetEvent' in wake and 'WaitFor' not in wake and 'pad_start' not in wake
