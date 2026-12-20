/* Online lobby helpers used by result reporting. */
#pragma once
#include <stddef.h>
#include <stdint.h>
const char *results_auth_fighter_key(int kind);
const char *results_auth_fighter_key_at(int i);
int results_auth_fighter_of_key(const char *key);
void results_auth_player_id(const char *nsa_hex, char out[17]);
void results_auth_sign(const char *nsa_hex, const char *what, const char *player, int64_t t, const char *payload, char out[65]);
int results_auth_ticket(char *out, size_t cap);
