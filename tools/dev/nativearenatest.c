/* Offline test adapter. Includes the implementation so malformed wire frames,
 * bounded queues and cleanup can be inspected without changing the shipped ABI.
 * NATIVE_ARENA_PEER builds the same adapter against a read-only reference NEX
 * snapshot copied to a temporary directory by tests/test_native_arena.py. */
#define _CRT_RAND_S
#define _CRT_SECURE_NO_WARNINGS
#include "net_nex_core.c"
#ifndef NATIVE_ARENA_PEER
#include "net_native_arena.c"
#endif
#ifdef _WIN32
#define TESTAPI __declspec(dllexport)
#else
#define TESTAPI __attribute__((visibility("default")))
#endif

/* A normal client opens its own issued ticket with its source key and sends
 * the inner ticket plus its encrypted CONNECT request. */
TESTAPI size_t natest_secure(uint64_t pid, const uint8_t *ticket, size_t n,
                             const char *source, uint8_t *out) {
    uint8_t key[16], *plain = malloc(n), request[16] = {0};
    if (!plain) abort();
    for (int i = 0; i < 16; ++i) {
        unsigned x = 0;
        if (sscanf(source + 2*i, "%2x", &x) != 1) abort();
        key[i] = (uint8_t)x;
    }
    if (!kerberos_decrypt(key, 16, ticket, n, plain)) abort();
    NexIn p = ni_make(plain, n-16, NULL);
    ni_read(&p, 40);
    size_t inner_n;
    const uint8_t *inner = ni_buf(&p, &inner_n);
    if (p.err) abort();
    for (int i = 0; i < 8; ++i) request[i] = (uint8_t)(pid >> (8*i));
    request[8] = 1; request[12] = 41;
    NexOut encrypted = {0}, connect = {0};
    kerberos_encrypt(plain, 32, request, sizeof request, &encrypted);
    no_buf(&connect, inner, inner_n);
    no_buf(&connect, encrypted.p, encrypted.n);
    memcpy(out, connect.p, connect.n);
    n = connect.n;
    no_free(&connect); no_free(&encrypted); free(plain);
    return n;
}

#ifdef NATIVE_ARENA_PEER
static const char *test_partition(void *ctx, uint32_t ip) {
    (void)ctx; (void)ip;
    return "eden020-ssbu1305-native-arena-1";
}
TESTAPI NexServer *natest_matcher(void *ctx,
    void (*stream)(void *, uint32_t, uint16_t, uint16_t, const uint8_t *, size_t),
    void (*datagram)(void *, uint32_t, uint16_t, uint32_t, uint16_t, const uint8_t *, size_t)) {
    NexIo io = {.ctx=ctx, .stream_out=stream, .datagram_out=datagram, .part_of=test_partition};
    NexServer *s = nex_server_new(&io, nex_store_local(), 0);
    nex_server_set_idle_timeout(s, 0);
    return s;
}
TESTAPI void natest_matcher_free(NexServer *s) { nex_server_free(s); }
TESTAPI int natest_open(NexServer *s, uint32_t ip, uint16_t p, uint16_t sp) { return nex_stream_open(s,ip,p,sp); }
TESTAPI int natest_bytes(NexServer *s, uint32_t ip, uint16_t p, uint16_t sp, const uint8_t *b, size_t n) { return nex_stream_bytes(s,ip,p,sp,b,n); }
TESTAPI void natest_close(NexServer *s, uint32_t ip, uint16_t p, uint16_t sp) { nex_stream_closed(s,ip,p,sp); }
TESTAPI void natest_datagram(NexServer *s, uint32_t ip, uint16_t p, uint16_t sp, uint32_t dst, const uint8_t *b, size_t n) { nex_datagram(s,ip,p,sp,dst,b,n); }
#else
TESTAPI NativeArena *natest_new(NaIo io, uint32_t ip, const uint8_t *build, uint64_t now) {
    return na_new(io, ip, build, now);
}
TESTAPI void natest_free(NativeArena *a) { na_free(a); }
TESTAPI void natest_tick(NativeArena *a, uint64_t now) { na_tick(a, now); }
TESTAPI void natest_receive(NativeArena *a, uint32_t ip, const uint8_t *wire, size_t n, uint64_t now) {
    na_receive(a, ip, wire, n, now);
}
TESTAPI int natest_submit(NativeArena *a, const NaMessage *m) { return na_submit(a, m); }
/* Exact decode/encode round trips, including the private Message codec. */
TESTAPI size_t natest_wire(const uint8_t *in, size_t n, uint8_t *out) {
    Packet p;
    return decode(&p, in, n) ? encode(out, &p) : 0;
}
TESTAPI size_t natest_message(const uint8_t *in, size_t n, uint8_t *out) {
    NaMessage m;
    return unpack(&m, in, n) ? pack(out, &m) : 0;
}
TESTAPI uint32_t natest_crc(const uint8_t *data, size_t n) { return crc32_wire(data, n); }
/* node=0 selects the worker, otherwise its peer. */
TESTAPI uint64_t natest_state(NativeArena *a, uint64_t node, unsigned field) {
    if (!node) {
        switch (field) {
        case 0: return a->self.node;
        case 1: return a->host ? a->host->node : 0;
        case 2: return a->epoch;
        case 3: return a->server != NULL;
        case 4: return a->server ? a->server->nstreams : 0;
        case 5: return a->server ? a->server->npia : 0;
        }
    }
    for (int i = 0; i < MAX_PEERS; i++) {
        Peer *p = &a->peers[i];
        if (p->node != node) continue;
        switch (field) {
        case 0: return 1;
        case 1: return p->link.count;
        case 2: return p->link.bytes;
        case 3: return p->link.received;
        case 4: return p->seen;
        }
    }
    return 0;
}
#endif
