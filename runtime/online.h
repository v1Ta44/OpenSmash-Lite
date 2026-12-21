/* The game's Online mode (runtime/hle_online.c): NEX's stream sockets.
 *
 * The virtual LAN of runtime/net.h carries datagrams. NEX connects to its game server with TCP; a
 * stream socket the game connects to the online server (10.13.0.1) is carried by a real TCP
 * connection to the lobby. hle_net.c hands every stream socket's calls here (errors are the
 * guest's errno values: 0 or a positive E...). */
#pragma once
#include "recomp.h"
#include <string.h>

/* Both game resolvers and the room host parser must stop these before DNS. */
static inline int nintendo_name(const char *name) {
    static const char suffix[] = "nintendo.net";
    size_t n = name ? strlen(name) : 0, len = sizeof suffix - 1;
    while (n && name[n-1] == '.') n--;
    if (n < len || (n > len && name[n-len-1] != '.')) return 0;
    for (size_t i = 0; i < len; ++i) {
        char c = name[n-len+i];
        if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
        if (c != suffix[i]) return 0;
    }
    return 1;
}

int online_stream_connect(i32 fd, u32 ip, u16 port, u32 my_ip, u16 my_port, int nonblock);   /* 0, or an errno */
i64 online_stream_send(i32 fd, const void *data, u64 len, int nonblock);   /* bytes, or -errno */
i64 online_stream_recv(i32 fd, void *buf, u64 len, int peek, int nonblock);   /* bytes (0: closed), or -errno */
u16 online_stream_revents(i32 fd, u16 events);   /* poll: POLLIN / POLLOUT / POLLERR / POLLHUP */
int online_stream_error(i32 fd);                 /* SO_ERROR: the connect's outcome, once */
void online_stream_close(i32 fd);

/* (rollback, SSBU_RB: hle_net.c's net_rb_save / net_rb_load) Each stream's place in what the game read and
 * sent at a save; a load puts back what was read since (read again) and leaves out what is sent again. */
#define ONLINE_RB_STREAMS 16
typedef struct OnlineRb { struct { i32 fd; u32 gen; u64 taken, sent; } s[ONLINE_RB_STREAMS]; } OnlineRb;
void online_rb_save(OnlineRb *o);
void online_rb_load(const OnlineRb *o);
void online_rb_counts(long long *back, long long *left_out, long long *differ);

/* (hle_net.c's sendto) 1: a datagram for the game server's addresses, answered by the server in the game
 * (SSBU_NEX_LOCAL=1: Pia's NAT check and keepalive) */
int online_nex_datagram(u32 src_ip, u16 sport, u32 dst, u16 dport, const void *data, u32 len);

/* (hle_net.c) Wake poll() and blocking calls: something changed on a stream. */
void net_wake(void);

/* Yuzu room worker lifecycle, in order on the same thread. */
int online_room_start(u32 ip);
void online_room_stop(void);
void backend_socket_reset(void);
void online_room_tick(void);
void online_room_receive(u32 ip, const u8 *wire, size_t n);
int online_room_probe(u32 ip, u16 port, u32 dst, u16 dport, const void *data, u32 len);
