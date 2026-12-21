/* NARENA01 v2, compatible with v1Ta44/ssbu-native-arena (GPLv3),
 * transport/src/lib.rs and plugin/src/runtime.rs. No OS sockets here. */
#include "net_native_arena.h"
#include "net_nex_int.h"

enum { PKT_HELLO = 1, PKT_HOST, PKT_DATA, PKT_ACK };
enum { WINDOW = 32, BUFFER_LIMIT = 256 * 1024, MAX_PEERS = 16, MAX_STREAMS = 8 };
typedef struct Packet {
    unsigned kind;
    uint64_t sender, target, epoch, seq, ack;
    const uint8_t *data;
    size_t size;
} Packet;

static uint64_t get_le(const uint8_t *p, unsigned n) {
    uint64_t v = 0;
    while (n) v = (v << 8) | p[--n];
    return v;
}
static void put_le(uint8_t *p, uint64_t v, unsigned n) {
    while (n--) { *p++ = (uint8_t)v; v >>= 8; }
}
static uint32_t crc32_wire(const uint8_t *p, size_t n) {
    uint32_t c = UINT32_MAX;
    while (n--) {
        c ^= *p++;
        for (int j = 0; j < 8; j++) c = (c >> 1) ^ (0xedb88320u & (0u - (c & 1)));
    }
    return ~c;
}
static size_t encode(uint8_t *b, const Packet *p) {
    if (!p->sender || p->size > NA_PAYLOAD) return 0;
    memcpy(b, "NARENA01\x02\0", 10);
    b[10] = (uint8_t)p->kind; b[11] = 0;
    put_le(b + 12, p->sender, 8); put_le(b + 20, p->target, 8);
    put_le(b + 28, p->epoch, 8); put_le(b + 36, p->seq, 8); put_le(b + 44, p->ack, 8);
    put_le(b + 52, p->size, 4);  /* u16 length and two reserved zeroes */
    if (p->size) memcpy(b + 56, p->data, p->size);
    put_le(b + 56 + p->size, crc32_wire(b, 56 + p->size), 4);
    return 60 + p->size;
}
static int decode(Packet *p, const uint8_t *b, size_t n) {
    if (n < 60 || n > NA_PACKET || memcmp(b, "NARENA01\x02\0", 10) || b[11] ||
        get_le(b + 52, 4) != n - 60 || get_le(b + n - 4, 4) != crc32_wire(b, n - 4)) return 0;
    *p = (Packet){b[10], get_le(b+12,8), get_le(b+20,8), get_le(b+28,8),
                  get_le(b+36,8), get_le(b+44,8), b+56, n-60};
    if (!p->sender) return 0;
    if (p->kind == PKT_HELLO || p->kind == PKT_HOST)
        return !p->target && !p->seq && !p->ack && p->size == NA_BUILD && !!p->epoch == (p->kind == PKT_HOST);
    return p->target && p->epoch && ((p->kind == PKT_DATA && p->seq && p->size) ||
                                     (p->kind == PKT_ACK && !p->seq && !p->size));
}
static size_t pack(uint8_t *b, const NaMessage *m) {
    b[0] = (uint8_t)m->kind;
    put_le(b+1, m->id, 4);
    size_t head;
    switch (m->kind) {
    case NA_OPEN: put_le(b+5, m->port, 2); put_le(b+7, m->server_port, 2); return 9;
    case NA_OPENED: b[5] = !!m->ok; return 6;
    case NA_CLOSE: return 5;
    case NA_BYTES: if (!m->size) return 0; head = 5; break;
    case NA_DATAGRAM: case NA_REPLY:
        put_le(b+1, m->port, 2); put_le(b+3, m->server_port, 2); put_le(b+5, m->ip, 4);
        head = 9; break;
    default: return 0;
    }
    if (m->size > NA_PAYLOAD - head) return 0;
    if (m->size) memcpy(b+head, m->data, m->size);
    return head + m->size;
}
static int unpack(NaMessage *m, const uint8_t *b, size_t n) {
    if (n < 5 || n > NA_PAYLOAD) return 0;
    *m = (NaMessage){.kind=b[0], .id=(uint32_t)get_le(b+1,4)};
    switch (m->kind) {
    case NA_OPEN:
        if (n != 9) return 0;
        m->port = (uint16_t)get_le(b+5,2); m->server_port = (uint16_t)get_le(b+7,2); return 1;
    case NA_OPENED: if (n != 6 || b[5] > 1) return 0; m->ok = b[5]; return 1;
    case NA_CLOSE: return n == 5;
    case NA_BYTES: m->data = b+5; m->size = n-5; return n > 5;
    case NA_DATAGRAM: case NA_REPLY:
        if (n < 9) return 0;
        m->id = 0; m->ip = (uint32_t)get_le(b+5,4);
        m->port = (uint16_t)get_le(b+1,2); m->server_port = (uint16_t)get_le(b+3,2);
        m->data = b+9; m->size = n-9; return 1;
    default: return 0;
    }
}

/* One cumulative ACK covers all streams of a node. Only the first WINDOW
 * frames may be in flight. A receive slot cannot alias another in that window. */
typedef struct Frame {
    struct Frame *next;
    uint64_t seq, retry;
    size_t size;
    uint8_t data[];
} Frame;
typedef struct Link {
    Frame *head, *tail, *held[WINDOW];
    uint64_t last, pending, sent, received;
    size_t count, bytes;
    int active, ack;
} Link;
typedef struct Channel { uint32_t id; uint16_t port, sport; } Channel;
typedef struct Peer {
    uint64_t node, seen;
    uint32_t ip;
    Link link;
    Channel channels[MAX_STREAMS];
} Peer;
struct NativeArena {
    NaIo io;
    uint8_t build[NA_BUILD];
    Peer self, peers[MAX_PEERS], *host;
    uint64_t epoch, election, beacon, tick;
    NexServer *server;
    int mismatch, overflow;
};
static void transmit(NativeArena *a, uint32_t dst, const Packet *p) {
    uint8_t wire[NA_PACKET];
    size_t n = encode(wire, p);
    if (n) a->io.send(a->io.ctx, dst, wire, n);
}
static Frame *frame(uint64_t seq, const uint8_t *data, size_t n) {
    Frame *f = malloc(sizeof *f + n);
    if (!f) return NULL;
    *f = (Frame){.seq=seq, .size=n};
    memcpy(f->data, data, n);
    return f;
}
static void pop(Link *l) {
    Frame *f = l->head;
    if (!(l->head = f->next)) l->tail = NULL;
    l->bytes -= f->size; l->count--;
    free(f);
}
static void clear_link(Peer *p) {
    while (p->link.head) pop(&p->link);
    for (int j = 0; j < WINDOW; j++) free(p->link.held[j]);
    memset(&p->link, 0, sizeof p->link);
    memset(p->channels, 0, sizeof p->channels);
}
static int enqueue(Link *l, const NaMessage *m) {
    uint8_t b[NA_PAYLOAD];
    size_t n = pack(b, m);
    if (!n || l->bytes + n > BUFFER_LIMIT || l->last - l->pending >= 1024 || l->last >= UINT64_MAX-1) return 0;
    Frame *f = frame(l->last + 1, b, n);
    if (!f) return 0;
    if (l->tail) l->tail->next = f; else l->head = f;
    l->tail = f; l->last++; l->count++; l->bytes += n; l->active = 1;
    return 1;
}
static void poll_link(NativeArena *a, Peer *p, uint64_t now) {
    Link *l = &p->link;
    if (l->head) {
        uint64_t end = l->head->seq - 1 + WINDOW;
        l->pending = l->last < end ? l->last : end;
    }
    Packet pkt = {PKT_DATA, a->self.node, p->node, a->epoch, 0, l->received, NULL, 0};
    unsigned budget = 8, window = WINDOW;
    for (Frame *f = l->head; f && budget && window; f = f->next, window--) {
        if (now < f->retry) continue;
        pkt.seq = f->seq; pkt.data = f->data; pkt.size = f->size;
        transmit(a, p->ip, &pkt);
        f->retry = now + 150;
        if (l->sent < f->seq) l->sent = f->seq;
        budget--; l->ack = 0;
    }
    if (l->ack) { pkt.kind = PKT_ACK; transmit(a, p->ip, &pkt); l->ack = 0; }
}

static int probe(const NaMessage *m) {
    return (m->ip == NEX_HOST || m->ip == NEX_NAT_SECOND) &&
           (m->server_port == NEX_NAT_PORT1 || m->server_port == NEX_NAT_PORT2 || m->server_port == NEX_PIA_KEEPALIVE_PORT);
}
static void deliver(NativeArena *a, const NaMessage *m) {
    if (m->kind == NA_OPENED || m->kind == NA_BYTES || m->kind == NA_CLOSE || (m->kind == NA_REPLY && probe(m)))
        a->io.deliver(a->io.ctx, m);
}
static void reply(NativeArena *a, Peer *p, const NaMessage *m) {
    if (p == &a->self) deliver(a, m);
    else if (!enqueue(&p->link, m)) a->overflow = 1; /* defer reset until NEX returns */
}
static void close_channel(NativeArena *a, Peer *p, Channel *c) {
    c->id = 0;
    nex_stream_closed(a->server, p->ip, c->port, c->sport);
}
static void serve(NativeArena *a, Peer *p, const NaMessage *m) {
    if (m->kind == NA_DATAGRAM) {
        if (probe(m)) nex_datagram(a->server, p->ip, m->port, m->server_port, m->ip, m->data, m->size);
        return;
    }
    Channel *slot = NULL, *found = NULL;
    for (int i = 0; i < MAX_STREAMS; i++) {
        Channel *c = &p->channels[i];
        if (!c->id) slot = c;
        else if (c->id == m->id) found = c;
    }
    if (m->kind == NA_OPEN) {
        int ok = m->id && m->port && (m->server_port == NEX_AUTH_PORT || m->server_port == NEX_SECURE_PORT) &&
                 slot && !found && nex_stream_open(a->server, p->ip, m->port, m->server_port);
        if (ok) *slot = (Channel){m->id, m->port, m->server_port};
        reply(a, p, &(NaMessage){.kind=NA_OPENED, .id=m->id, .ok=ok});
    } else if (found && m->kind == NA_CLOSE) close_channel(a, p, found);
    else if (found && m->kind == NA_BYTES && !nex_stream_bytes(a->server, p->ip, found->port, found->sport, m->data, m->size)) {
        close_channel(a, p, found);
        reply(a, p, &(NaMessage){.kind=NA_CLOSE, .id=m->id});
    }
}
int na_submit(NativeArena *a, const NaMessage *m) {
    if (!a->host) return 0;
    if (!a->server) return enqueue(&a->host->link, m);
    serve(a, &a->self, m);
    return 1;
}
static void stream_out(void *ctx, uint32_t ip, uint16_t port, uint16_t sport, const uint8_t *data, size_t n) {
    NativeArena *a = ctx;
    for (int i = -1; i < MAX_PEERS; i++) {
        Peer *p = i < 0 ? &a->self : &a->peers[i];
        if (p->ip != ip) continue;
        for (int j = 0; j < MAX_STREAMS; j++) {
            Channel *c = &p->channels[j];
            if (!c->id || c->port != port || c->sport != sport) continue;
            while (n && !a->overflow) {
                size_t k = n > NA_PAYLOAD-5 ? NA_PAYLOAD-5 : n;
                reply(a, p, &(NaMessage){.kind=NA_BYTES, .id=c->id, .data=data, .size=k});
                data += k; n -= k;
            }
            return;
        }
    }
}
static void datagram_out(void *ctx, uint32_t ip, uint16_t port, uint32_t src, uint16_t sport, const uint8_t *data, size_t n) {
    NativeArena *a = ctx;
    Peer *p = &a->self;
    if (ip != p->ip) {
        p = NULL;
        for (int i = 0; i < MAX_PEERS; i++)
            if (a->peers[i].ip == ip && (!p || p->node > a->peers[i].node)) p = &a->peers[i];
    }
    if (p) reply(a, p, &(NaMessage){.kind=NA_REPLY, .ip=src, .port=port, .server_port=sport, .data=data, .size=n});
}
static const char *partition(void *ctx, uint32_t ip) {
    (void)ctx; (void)ip;
    return "eden020-ssbu1305-native-arena-1";
}
static void log_line(void *ctx, int level, const char *text) {
    (void)ctx; (void)level;
    if (!strncmp(text, "Matchmake 109/", 14) || !strncmp(text, "room PID collision", 18))
        fprintf(stderr, "[native-arena] %s\n", text);
}
static void set_host(NativeArena *a, Peer *p, uint64_t epoch) {
    if (a->host) a->io.deliver(a->io.ctx, &(NaMessage){.kind=NA_RESET});
    nex_server_free(a->server); a->server = NULL;
    clear_link(&a->self);
    for (int i = 0; i < MAX_PEERS; i++) clear_link(&a->peers[i]);
    a->overflow = 0; a->host = p; a->epoch = epoch;
    if (!p) return;
    if (p == &a->self) {
        NexIo io = {.ctx=a, .stream_out=stream_out, .datagram_out=datagram_out, .part_of=partition, .log=log_line};
        NexStore store = nex_store_local();
        a->server = nex_server_new(&io, store, 1);
        if (!a->server) {
            if (store.destroy) store.destroy(store.ctx);
            a->host = NULL;
            return;
        }
        a->server->native_arena = 1;
        nex_server_set_idle_timeout(a->server, 0);
    } else p->link.active = 1;
    fprintf(stderr, "[native-arena] matcher %s host=%016llx epoch=%016llx\n", a->server ? "local" : "remote",
            (unsigned long long)p->node, (unsigned long long)epoch);
}
NativeArena *na_new(NaIo io, uint32_t ip, const uint8_t build[NA_BUILD], uint64_t now) {
    NativeArena *a = calloc(1, sizeof *a);
    if (!a) return NULL;
    a->io = io; a->self.ip = ip;
    a->self.node = (io.nonce(io.ctx) & UINT64_C(0xffffffff00000000)) | ip;
    memcpy(a->build, build, NA_BUILD);
    a->election = now + 2500; a->beacon = now + 500;
    fprintf(stderr, "[native-arena] NARENA01 v2 UDP 39733 node=%016llx\n", (unsigned long long)a->self.node);
    return a;
}
void na_free(NativeArena *a) {
    if (!a) return;
    a->host = NULL; /* the owner already stopped accepting socket commands */
    set_host(a, NULL, 0);
    free(a);
}
static void remove_peer(NativeArena *a, Peer *p, uint64_t now) {
    if (a->host == p) {
        set_host(a, NULL, 0);
        a->election = now + 2500;
    }
    if (a->server) {
        for (int j = 0; j < MAX_STREAMS; j++)
            if (p->channels[j].id) close_channel(a, p, &p->channels[j]);
        /* Keepalive ports also belong to the departed connection. */
        NexServer *s = a->server;
        for (int j = 0; j < s->npia; j++)
            if (s->pia[j].ip == p->ip) { s->pia[j] = s->pia[--s->npia]; break; }
    }
    clear_link(p);
    p->node = 0;
    p->ip = 0;
}
void na_tick(NativeArena *a, uint64_t now) {
    int smallest = 1;
    for (int i = 0; i < MAX_PEERS; i++) {
        Peer *p = &a->peers[i];
        if (!p->node) continue;
        if (now > p->seen + (p->link.active ? 10000 : 6000)) {
            fprintf(stderr, "[native-arena] timeout node=%016llx\n", (unsigned long long)p->node);
            remove_peer(a, p, now);
        } else if (p->node < a->self.node) smallest = 0;
    }
    if (a->overflow) {
        fprintf(stderr, "[native-arena] matcher output exhausted, resetting epoch\n");
        set_host(a, NULL, 0);
    }
    if (!a->host && smallest && now >= a->election) {
        uint64_t epoch = a->io.nonce(a->io.ctx);
        set_host(a, &a->self, epoch ? epoch : 1);
    }
    if (now >= a->beacon) {
        a->beacon = now + 500;
        Packet b = {a->server ? PKT_HOST : PKT_HELLO, a->self.node, 0, a->server ? a->epoch : 0, 0, 0, a->build, NA_BUILD};
        uint32_t subnet = a->self.ip | 255u;
        transmit(a, UINT32_MAX, &b);
        if (subnet != UINT32_MAX) transmit(a, subnet, &b);
        if ((subnet >> 16) == 0xc0a8 && subnet != 0xc0a8ffff) transmit(a, 0xc0a8ffff, &b);
    }
    if (a->server) {
        nex_server_set_now(a->server, (double)now / 1000.0);
        if (now >= a->tick) {
            nex_server_tick(a->server, (double)now / 1000.0);
            a->tick = now + 1000;
        }
    }
    for (int i = 0; i < MAX_PEERS; i++)
        if (a->peers[i].link.active) poll_link(a, &a->peers[i], now);
}
void na_receive(NativeArena *a, uint32_t src, const uint8_t *wire, size_t n, uint64_t now) {
    Packet pkt;
    if (!decode(&pkt, wire, n) || pkt.sender == a->self.node || src == a->self.ip) return;
    Peer *p = NULL, *empty = NULL, *previous = NULL;
    for (int i = 0; i < MAX_PEERS; i++) {
        if (a->peers[i].node == pkt.sender) p = &a->peers[i];
        if (a->peers[i].node && a->peers[i].ip == src) previous = &a->peers[i];
        if (!a->peers[i].node) empty = &a->peers[i];
    }
    if (!p) {
        if (pkt.kind > PKT_HOST) return;
        /* A room IP belongs to one member. A quick rebind must not route
         * probes to its former link or leave a duplicate NEX port in use. */
        if (previous) { remove_peer(a, previous, now); empty = previous; }
        if (!empty) return;
        p = empty; p->node = pkt.sender; p->ip = src;
        fprintf(stderr, "[native-arena] peer=%016llx ip=%08x\n", (unsigned long long)p->node, src);
    }
    if (p->ip != src) return;
    if (pkt.kind <= PKT_HOST) {
        p->seen = now;
        if (!a->mismatch && memcmp(pkt.data, a->build, NA_BUILD)) {
            a->mismatch = 1;
            fprintf(stderr, "[native-arena] different game build allowed, check versions if desynced\n");
        }
        /* Existing host wins over later arrivals. Resolve competing hosts by node ID. */
        if (pkt.kind == PKT_HOST && (!a->host || p->node < a->host->node || (p == a->host && pkt.epoch != a->epoch)))
            set_host(a, p, pkt.epoch);
        return;
    }
    if (!a->host || pkt.target != a->self.node || pkt.epoch != a->epoch || (!a->server && p != a->host)) return;
    p->seen = now;
    Link *l = &p->link;
    l->active = 1;
    if (pkt.ack <= l->sent) while (l->head && l->head->seq <= pkt.ack) pop(l);
    if (pkt.kind == PKT_ACK) return;
    l->ack = 1;
    if (pkt.seq <= l->received || pkt.seq - l->received >= WINDOW) return;
    Frame **slot = &l->held[pkt.seq % WINDOW];
    if (!*slot) *slot = frame(pkt.seq, pkt.data, pkt.size);
    while (*(slot = &l->held[(l->received + 1) % WINDOW])) {
        Frame *f = *slot; *slot = NULL; l->received++;
        NaMessage m;
        if (unpack(&m, f->data, f->size)) {
            if (a->server) serve(a, p, &m); else deliver(a, &m);
        }
        free(f);
    }
}
