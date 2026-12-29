// The H3-B `ota` (no `ota_v`) answered by v1 firmware: rejected /
// protocol_unsupported in the H3-B event envelope (P2).
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.5.12 (and
// the §4.2.3 note on protocol_unsupported); the envelope is the H3-B node
// event of docs/OTA_IMPLEMENTATION_CONTRACT.md §2.4.6, as the Hub's
// AckHandler -> record_node_event applies it.
//
// OtaInbound routes such a message Legacy, so it reaches the legacy handler
// (config/config_handler.cpp) with every other legacy command; that handler
// calls this for `cmd` "ota" and publishes the reply, if any, on its
// provisioned status topic. The message is not a v1 execution message: the
// answer does not depend on the v1 session (GRANTED) and is not a
// privileged operation. Nothing here reads or writes the session, journal,
// OTA core, executor, RNG or otadata; the reply carries only the two
// identifiers it echoes, never ota_v, op_seq or node state.
//
// The reply, byte for byte (field order of the legacy config acks):
//   {"cmd":"ota","command_id":"<cmd_id>","status":"rejected",
//    "reason":"protocol_unsupported","node_generation":"<gen_id>"}
// Both identifiers have a fixed length, so every reply is kRejectionLen.
#pragma once

#include <cstddef>

namespace OtaLegacy {

const size_t kRejectionLen = 158;                 // every reply, without NUL
const size_t kRejectionCap = kRejectionLen + 1;   // buffer for the reply and its NUL

// §4.2.3: cmd_id = "cmd_" + [0-9a-f]{16}, not all 0;
//         gen_id = "gen_" + [0-9a-f]{32}, not all 0. Exact length, no NUL.
bool cmdId(const char* s, size_t len);
bool genId(const char* s, size_t len);

// Writes the reply and its NUL to `out` and returns kRejectionLen, iff both
// identifiers are in their domain and `cap` >= kRejectionCap. Otherwise
// returns 0 and leaves `out` untouched: the command is ignored.
size_t protocolUnsupported(const char* command_id, size_t command_id_len,
                           const char* node_generation, size_t node_generation_len,
                           char* out, size_t cap);

}  // namespace OtaLegacy
