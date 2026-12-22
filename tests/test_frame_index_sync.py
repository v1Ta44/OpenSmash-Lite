"""Index 0 producer, VI handoff, and renderer revalidation."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import cc  # noqa: E402


def source(name):
    return (ROOT / 'runtime' / name).read_text(encoding='utf-8')


class FrameIndexTests(unittest.TestCase):
    def run_c(self, harness):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'window.c'
            exe = Path(tmp) / 'window.exe'
            src.write_text(harness, encoding='utf-8')
            subprocess.run([cc.CLANG, '/nologo', *cc.LINK_FLAGS, *cc.BASE_CFLAGS,
                            '/I' + str(ROOT / 'runtime'), str(src), '/Fe' + str(exe),
                            '/link', *cc.LINK_OPTIONS], cwd=tmp, check=True)
            subprocess.run([exe], cwd=tmp, check=True, timeout=10)

    def tracker(self):
        gpu = source('gpu.c')
        return r'''
        #include "window_frame.h"
        #include <assert.h>
        #include <stdio.h>
        #include <stdlib.h>
        static u64 gpu_stat_batches;
        static u32 gpu_lat_job_tick;
        u64 rt_clock_ns(void) { return GetTickCount64() * 1000000ull; }
        ''' + gpu[gpu.index('int window_sync;'):gpu.index('#define LATT ')]

    @unittest.skipUnless(os.name == 'nt' and shutil.which(cc.CLANG), 'Windows renderer handoff')
    def test_window_generations(self):
        policy = source('hle_latency.c').split('static int frame_index_shift(')[0]
        harness = policy + self.tracker() + r'''
        static DWORD WINAPI producer(void *p) {
            (void)p;
            Sleep(4);
            gpu_stat_batches = 43;
            gpu_lat_job_tick = 71;
            window_write(0x3000);
            window_publish();
            return 0;
        }
        int main(void) {
            _putenv("SSBU_FRAME_INDEX=");
            _putenv("SSBU_FRAME_INDEX_SYNC=");
            assert(frame_index()==1 && !frame_index_sync());
            _putenv("SSBU_FRAME_INDEX=2");
            assert(frame_index()==2 && !frame_index_sync());
            _putenv("SSBU_FRAME_INDEX=0");
            assert(frame_index_sync());
            _putenv("SSBU_FRAME_INDEX_SYNC=0");
            assert(!frame_index_sync());
            window_queue(0,0x1000,40);
            window_queue(2,0x3000,40);
            WindowFrame f=window_take(2);
            gpu_stat_batches=40;
            window_write(0x3000); window_publish();
            assert(!window_wait(&f,0));  /* pre-Q */
            gpu_stat_batches=41;
            window_write(0x1000); window_publish();
            assert(!window_wait(&f,rt_clock_ns()+2000000)); /* wrong slot */
            gpu_stat_batches=42;
            window_publish(); /* hidden submission */
            assert(!window_wait(&f,0));
            HANDLE thread=CreateThread(NULL,0,producer,NULL,0,NULL);
            assert(thread && window_wait(&f,rt_clock_ns()+1000000000));
            WaitForSingleObject(thread,INFINITE); CloseHandle(thread);
            window_request=f;
            assert(f.write==43 && f.tick==71 && window_matches(0x3000,43));
            assert(!window_matches(0x1000,43) && !window_matches(0x3000,0));
            gpu_stat_batches=44;
            u64 new_stamp=window_write(0x3000);
            assert(!window_matches(0x3000,new_stamp)); /* partially recorded */
            window_publish();
            assert(!window_matches(0x3000,43)); /* superseded */
            window_queue(2,0x3000,44);
            assert(!window_wait(&f,0)); /* same guest, new Q */
            f=window_take(2);
            window_reset(); /* load or new buffers */
            window_queue(2,0x3000,45);
            gpu_stat_batches=46;
            window_write(0x3000); window_publish();
            assert(!window_wait(&f,0));
            f=window_take(2);
            assert(window_wait(&f,0) && f.write==46);
            batch_started=47;
            window_queue(63,0x4000,0); /* inline mode, highest bitmap bit */
            f=window_take(63);
            gpu_stat_batches=48;
            window_write(0x4000); window_publish();
            assert(f.floor==47 && window_wait(&f,0) && f.write==48);
            return 0;
        }
        '''
        self.run_c(harness)

    @unittest.skipUnless(os.name == 'nt' and shutil.which(cc.CLANG), 'Windows VI rollback')
    def test_load_catchup_and_next_acquire(self):
        vi = source('ipc_vi.c')

        def section(start, end):
            pos = vi.index(start)
            return vi[pos:vi.index(end, pos)]

        # Exercise the real queue, load and acquisition code without switching host stacks.
        harness = self.tracker() + section('#define SLOTS ', 'DWORD present_queue_holder') + r'''
        static int vi_last_dq,vi_prev_dq,vi_reacq,ready_on=1,ready_last_q,ready_grace;
        static int keep_pending,shown_slot,shown_left,rb_fast,speed_mode,fast_freed;
        static u64 vi_order_loads,ll_held,ll_rb_from,ll_release,ready_mark[SLOTS],shown_mark;
        static u32 shown_size;
        static u8 shown[sizeof queue.slots[0].buffer];
        static WindowFrame acquired;
        static int catching;
        static int rb_vi_catchup(void) { return catching; }
        static u64 qpc_now(void) { return 1; }
        static void kernel_signal_event(u32 event) {}
        static void ll_rb_kept(void) {}
        ''' + section('typedef struct ViSlot', 'void *vi_rb_save') + section(
            'void vi_rb_load(', '/* ---- parcels') + section(
            'static int take_oldest_held(int hold) {', '/* Shown outside') + r'''
        static void queue_fast(u32 slot) {
            queue.slots[slot].state = QUEUED;
            window_queue(slot,0x2000,gpu_stat_batches);
        ''' + section('static int qfree =', '\n        }\n        queue_output') + r'''
        }
        int main(void) {
            _putenv("SSBU_RB_VI_REACQ=1");
            _putenv("SSBU_RB_QFREE=1");
            window_sync=1;
            ViSlot snapshot[SLOTS+1]={0};
            snapshot[0].state=ACQUIRED;
            snapshot[1]=(ViSlot){QUEUED,2,10};
            snapshot[2].state=DEQUEUED;
            window_queue(1,0x2000,10);
            gpu_stat_batches=13;
            window_write(0x2000); window_publish();
            window_request=window_take(1);
            assert(window_matches(0x2000,13));
            vi_rb_load(snapshot);
            assert(!window_matches(0x2000,13));
            assert(take_oldest_held(0)==1 && !window_wait(&acquired,0));
            queue.slots[1].state=FREE;
            queue.slots[0].state=ACQUIRED;
            queue.slots[0].has_buffer=1;
            catching=1;
            vi_rb_load(snapshot);
            assert(queue.slots[0].state==FREE && queue.slots[1].state==FREE);
            assert(queue.slots[2].state==DEQUEUED && vi_reacq==0 && ready_grace==8);
            rb_fast=2;
            queue_fast(1);
            assert(fast_freed && !keep_pending && queue.slots[1].state==FREE);
            WindowFrame hidden=window_take(1);
            gpu_stat_batches=14;
            window_publish();
            rb_fast=1;
            queue_fast(1);
            assert(keep_pending && queue.slots[1].keep && !window_wait(&hidden,0));
            rb_fast=0;
        ''' + section('if (vi_reacq >= 0', '\n        for (int i') + r'''
            assert(queue.slots[0].state==ACQUIRED && vi_reacq==-1);
            assert(take_oldest_held(0)==1 && !keep_pending && queue.slots[0].state==FREE);
            assert(!window_wait(&acquired,0));
            gpu_stat_batches=17;
            window_write(0x2000); window_publish();
            assert(window_wait(&acquired,0) && acquired.write==17);
            assert(!window_matches(0x2000,17));
            window_request=acquired;
            assert(window_matches(0x2000,17));
            return 0;
        }
        '''
        self.run_c(harness)

    def test_wait_is_after_release_and_before_renderer(self):
        vi = source('ipc_vi.c')
        loop = vi.split('static DWORD WINAPI vsync_thread(')[1].split('static void start(')[0]
        self.assertEqual(loop.count('kernel_signal_event(queue.vsync_event)'), 1)
        seq = ['vi_ready_skip()', 'take_oldest_held(hold)', 'kernel_signal_event(queue.buffer_event)',
               'fe_wait_past(release_gen)', 'kernel_signal_event(queue.vsync_event)', 'show_immediate(']
        pos = [loop.index(op) for op in seq]
        self.assertEqual(pos, sorted(pos))
        handoff = vi.split('static void show_immediate(')[1].split('\n}')[0]
        self.assertLess(handoff.index('window_wait('), handoff.index('show_held('))
        self.assertNotIn('queue_lock()', handoff)
        self.assertIn('window_reset()', vi.split('void vi_rb_load(')[1].split('\n}')[0])
        for renderer in ['gpu_vk.c', 'gpu_d3d11.c']:
            code = source(renderer)
            self.assertIn('window_matches(guest, target->write_batch)', code)
            self.assertIn('window_write(rts[i]->guest)', code)
            self.assertIn('window_write(dst->guest)', code)
            self.assertNotIn('window_wait(', code)
