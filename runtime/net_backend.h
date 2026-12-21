/* Optional client transport. Native-only test programs need no extra dependencies. */
#pragma once
#include <stddef.h>
#include <stdint.h>

typedef void (*NetLdnSink)(uint32_t from, unsigned type, const void *data, uint32_t len);
enum { YLDN_SCAN, YLDN_SCAN_RESP, YLDN_CONNECT, YLDN_SYNC, YLDN_DISCONNECT, YLDN_DESTROY, YLDN_RESET = 255 };
typedef struct NetYuzuConfig {
    char server[256];
    char nickname[33];
    char profile[16];
    int has_password;
    int connected;
    int active;
    int ready;
    char address[256];
    uint16_t port;
    unsigned members;
    uint32_t virtual_ip;
    char state_detail[256];
} NetYuzuConfig;
typedef struct NetBackend {
    int (*selected)(void);
    void (*start)(void);
    uint32_t (*ip)(void);
    const char *(*name)(void);
    int (*unreachable)(void);
    void (*send)(uint32_t src, uint16_t sport, uint32_t dst, uint16_t dport, const void *data, uint32_t len);
    void (*ldn_send)(uint32_t dst, unsigned type, const void *data, uint32_t len);
    int (*has_peer)(uint32_t ip);
    void (*status)(char *out, size_t cap);
    void (*get_config)(NetYuzuConfig *out);
    int (*connect)(const char *server, const char *nickname, const char *password, const char *profile, char *err, size_t err_cap);
    void (*disconnect)(void);
} NetBackend;
extern const NetBackend *net_backend_candidate, *net_backend;
extern NetLdnSink net_backend_ldn_sink;
