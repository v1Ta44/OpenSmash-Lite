/* ssbu-native-arena v0.1.0. The room worker owns the entire matcher and links.
 * Addresses are host-order IPv4. All buffers are borrowed for one call. */
#pragma once
#include <stdint.h>
#include <stddef.h>

enum { NA_PORT = 39733, NA_PACKET = 1200, NA_PAYLOAD = 1140, NA_BUILD = 20 };
enum { NA_RESET, NA_OPEN, NA_OPENED, NA_BYTES, NA_CLOSE, NA_DATAGRAM, NA_REPLY };
typedef struct NaMessage {
    unsigned kind;
    uint32_t id, ip;
    uint16_t port, server_port;
    int ok;
    const uint8_t *data;
    size_t size;
} NaMessage;
typedef struct NaIo {
    void *ctx;
    uint64_t (*nonce)(void *ctx);
    void (*send)(void *ctx, uint32_t dst, const uint8_t *wire, size_t n);
    void (*deliver)(void *ctx, const NaMessage *msg);
} NaIo;
typedef struct NativeArena NativeArena;
NativeArena *na_new(NaIo io, uint32_t ip, const uint8_t build[NA_BUILD], uint64_t now);
void na_free(NativeArena *a);
void na_tick(NativeArena *a, uint64_t now);
void na_receive(NativeArena *a, uint32_t src, const uint8_t *wire, size_t n, uint64_t now);
/* A zero return means keep the command queued until election or an ACK. */
int na_submit(NativeArena *a, const NaMessage *msg);
