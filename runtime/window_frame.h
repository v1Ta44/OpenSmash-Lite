/* Index 0 handoff. Only the display thread waits, outside both VI and renderer locks. */
#pragma once
#include "host.h"

typedef struct WindowFrame {
    u64 guest, floor, serial, write;
    u32 slot, tick;
} WindowFrame;

int frame_index_sync(void);
extern int window_sync;
void window_reset(void);
void window_queue(u32 slot, u64 guest, u64 mark);
WindowFrame window_take(u32 slot);
int window_wait(WindowFrame *frame, u64 deadline_ns);
u64 window_write(u64 guest);   /* after the back end recorded a colour write */
extern _Thread_local WindowFrame window_request;
extern _Thread_local int window_presented;
int window_matches(u64 guest, u64 write);   /* renderer lock held, never waits for a job */
