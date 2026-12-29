// Operation and baseline authorization (F1-B2C-B1): whether a request may
// lead to a journal write, decided from the journal as selected, this boot's
// platform observations and the live session. Pure: nothing here reads NVS,
// flash or otadata, writes, publishes, sets a boot partition, confirms,
// rolls back or restarts. An authorized result is consumed by the T01 /
// T13-T15 record builders and the writer (F1-B2C-B2); it is never a write.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.5.4 (ota
// validation, steps 2 and 4-9), §4.5.3 (baseline binding and idempotency),
// §4.5.11 (duplicates), §5.3 (generation rows), §5.5.1-§5.5.4 (who may
// resolve which state, node acceptance, I2), §5.9 (GRANTED), §7.3 (blocked
// after UNCERTAIN), §7.4 with C-3 and C-4, §7.7 (storage filter), §8.1 T01
// and T13-T15, §9.2 B-3 (otadata entries) and §11.
//
// Authority. A state name or Resolution hint is never enough. Each function
// derives the state itself (deriveState) from the same Journal and evidence,
// so the state and the evidence cannot come from different moments, and then
// checks every clause the contract assigns to the node, in contract order:
//   * running slot, identity and img_state come only from RunningEvidence;
//   * the otadata condition only from the raw entries in OtadataEvidence,
//     decoded here (B-3); nothing is inferred from the journal's snapshot;
//   * session and grant only from Session, checked against each other;
//   * unknown evidence is never a match (C-4).
//
// Common precedence: Via::Invariant refuses first (a programming error
// authorizes nothing, A-4), then a blocked Journal (§7.3: after an
// UNCERTAIN write no dependent step and no new publication; S1 at load:
// nothing written this boot). Both are ignored without a reply.
//
// Order of an `ota` (§5.9, §4.5.4). The dispatcher (F1-B2C-B2) must:
//   1. outside GRANTED with ota_v 1 (§5.9): ignore; call nothing here;
//   2. step 1 (codec): on failure, protocol_invalid when command_id,
//      node_generation and op_seq parse, else ignore;
//   3. call authorizeOta with the received fingerprint, verified or not;
//   4. Action::Ignore: no reply, whatever the fingerprint (step 2, or
//      invariant / blocked, refused first);
//   5. otherwise step 3: a fingerprint that does not verify gives
//      rejected / fingerprint_invalid, replacing every later result;
//   6. otherwise act on the result (steps 4-9).
// After step 2 holds, authorizeOta never returns Ignore, so item 4 is
// exactly "step 2 did not hold"; the result of steps 4-9, which writes
// nothing, is discarded when step 3 fails. An invalid fingerprint thus
// never gets a reply before step 2 is established.
//
// Not here: steps 1 and 3 of §4.5.4 (the codec and verifyOtaFingerprint),
// conversion of parsed messages into the request structs below, grant
// acceptance and T16 (§5.3), ota_authorize (T02), T04-T12, retirement
// (T11), the §9.2 switch classifier and §9.3 rows, record construction and
// every write (F1-B2C-B2 and later).
//
// Memory: nothing allocates and nothing is static but constant tables. The
// Journal and the inputs are read through const references and never
// copied; the result is 4 bytes.
#pragma once

#include <cstdint>

#include "ota/journal_state.h"
#include "ota/journal_write.h"

namespace OtaJournal {

// ---- raw otadata (§9.2, B-3) ------------------------------------------------

const uint32_t kOtadataSeqMax = 0xFFFFFFF0u;  // §4.5.4 step 9: a higher active seq refuses

// esp_partition_read of both 32-byte esp_ota_select_entry_t (sector 0 at
// otadata + 0, sector 1 at + 0x1000), as read. The adapter is F1-B2C-B2.
struct OtadataEvidence {
  bool read_ok;          // both reads returned ESP_OK; entry[] is read only when true
  uint8_t entry[2][32];  // {ota_seq u32 LE, seq_label[20], ota_state u32 LE, crc u32 LE}
};

// One decoded entry (B-3).
struct OtadataEntry {
  bool blank;     // all 32 bytes 0xFF
  bool intact;    // seq != 0xFFFFFFFF and crc == esp_rom_crc32_le(UINT32_MAX, &seq, 4)
  uint32_t seq;   // 0 when not intact
  uint8_t state;  // OtaCodes::OtadataState of ota_state; 0 when not intact
};

OtadataEntry decodeOtadataEntry(const uint8_t raw[32]);

// The active entry: the selectable (intact, state not INVALID / ABORTED)
// entry with the higher seq, sector 0 on a tie. slot = (seq - 1) % 2 in
// uint32 arithmetic, as pinned IDF 4.4.7 computes it: an intact seq 0 (CRC
// 0xFFFFFFFF) selects ota_1. An erased entry (seq 0xFFFFFFFF) is never
// intact. kRunningSlotUnknown only when no entry is present.
struct OtadataActive {
  bool present;  // false: read failed, or no selectable entry
  uint8_t sector;
  uint32_t seq;
  uint8_t state;
  uint8_t slot;  // kRunningOta0 / kRunningOta1 / kRunningSlotUnknown
};

OtadataActive activeOtadata(const OtadataEvidence& o);

// ---- platform and session evidence -----------------------------------------

// §4.2.3 `executor`.
enum class Executor : uint8_t { Absent, TestFake, Ready };

// D-13: whether esp_fill_random is RF-backed this boot.
enum class Rng : uint8_t { NotRfBacked, RfBacked };

// This boot's platform observations for admission (§4.5.4 steps 7 and 9).
struct Platform {
  const char* firmware_target;  // this build's target, NUL-terminated; null refuses
  uint32_t inactive_slot_size;  // bytes of the partition an OTA would write; 0 = unknown
  uint32_t nvs_free_entries;    // nvs_get_stats().free_entries; 0 when the call failed
  Rng rng;
  Executor executor;            // Absent in every production build (§0.5 item 9)
  // This build's FW_VERSION / FW_BUILD_HASH (the running image's labels),
  // NUL-terminated. Not read by authorizeOta; T01 stores them as the source
  // labels (journal_build.h).
  const char* fw_version;
  const char* fw_build_hash;
};

// Everything observed this boot; nothing may be filled from the journal.
struct NodeEvidence {
  RunningEvidence running;  // journal_state.h
  OtadataEvidence otadata;
  Platform platform;
};

// §4.2.3 `registration` and `authority`.
enum class Registration : uint8_t { Active, Removed, Unknown, RecoveryPending };
enum class Authority : uint8_t { Ok, FencedRegressed, FencedConflict, Quarantined };

// The live MQTT connection (§5.9); ids in binary, as the record stores them.
struct Connection {
  uint8_t node_id[3];
  uint8_t boot_id[16];
  uint32_t conn_seq;
  uint8_t session_nonce[16];
};

// The last grant accepted in a connection (§4.5.2 node acceptance), with
// the session fields it echoed. Ids in binary.
struct AppliedGrant {
  bool applied;  // a grant was accepted; the fields below are read only when true
  uint8_t boot_id[16];
  uint32_t conn_seq;
  uint8_t session_nonce[16];
  uint32_t grant_rev;
  Registration registration;
  Authority authority;
  uint8_t generation[16];  // registration Active only
  uint32_t ordinal;
  uint8_t ota_v;           // the negotiated ota_v; 0 when the grant had none
};

// Final ota_receipts held in RAM for one transaction (§4.5.9, §7.6): bit i
// set = slot i (event_seq i + 1) has a final receipt this boot. Cleared at
// disconnect (§5.9). Counts only for the record whose command_id it names.
struct FinalReceipts {
  uint8_t command_id[8];
  uint8_t final_mask;
  uint8_t protocol_mask;  // of final_mask: disposition rejected_protocol or conflict (§7.6)
};

// RAM state of the current connection. A grant, receipts or a session from
// another connection count as absent.
struct Session {
  Connection conn;
  AppliedGrant grant;
  FinalReceipts receipts;
};

// ---- requests (parsed, schema-valid messages in binary) --------------------

// An `ota` in GRANTED with ota_v 1 that passed §4.5.4 step 1 (codec).
// `fingerprint` is the received value; step 3 is the caller's, after the
// call (see "Order of an `ota`" above). Fields are trusted as decoded.
struct OtaRequest {
  uint8_t command_id[8];
  uint8_t node_generation[16];
  uint32_t op_seq;
  uint8_t fingerprint[32];
  uint8_t artifact_sha256[32];
  uint32_t size;
  char firmware_target[17];  // NUL-terminated
  uint8_t url_artifact[32];  // the <sha256> of the url path /api/ota/artifacts/<sha256>.bin
  // Not read by authorizeOta; bound by the fingerprint and stored by T01
  // (journal_build.h). NUL-terminated.
  char target_version[33];
  char target_build_hash[41];
};

enum class BaselineKind : uint8_t { Automatic, Operator };  // §4.2.3 `baseline_kind`

// A schema-valid `baseline` (§4.5.3).
struct BaselineRequest {
  uint8_t node_id[3];
  uint8_t boot_id[16];
  uint32_t conn_seq;
  uint8_t session_nonce[16];
  uint32_t grant_rev;
  uint8_t baseline_id[16];
  BaselineKind kind;
  uint8_t node_generation[16];
  uint32_t generation_ordinal;
  uint32_t op_seq_floor;
  JournalState expect_journal;  // a `baseline_from` token
  uint8_t expect_slot;          // kRunningOta0 / kRunningOta1
  uint8_t expect_app_sha256[32];
  uint32_t expect_image_len;
};

// ---- result -----------------------------------------------------------------

enum class Action : uint8_t {
  Ignore,          // no write, no reply
  Reject,          // stateless `rejected` / refusalToken(reason) (§4.5.8); no write
  Replay,          // duplicate of the active transaction (§4.5.11): no write
  AlreadyCurrent,  // stateless `already_current` (§4.5.4 step 8); no write
  AdmitT01,        // may write ADMIT_REQUESTED (T01), then send admission_request
  BaselineI1,      // may write I1 of this baseline (T13 automatic / T14 operator)
  CompleteI2,      // may write I2 over the other key (T15, R-I)
};

enum class Refusal : uint8_t {
  None,
  // Ignored, every request
  Invariant,        // Via::Invariant (A-4)
  Blocked,          // Journal::blocked (§7.3, S1)
  // ota, ignored (§4.5.4 step 2, §5.9, §11 item 2)
  NotGranted,
  // ota, rejected: §4.2.3 `reject_reason`, in §4.5.4 order
  FingerprintConflict,      // step 4
  StaleOperation,           // step 5
  OtaInProgress,            // step 6, a transaction
  JournalNotReady,          // step 6, every other state; idle with the slot unobserved (C-4)
  TargetMismatch,           // step 7
  ImageTooLarge,
  UrlInvalid,
  RunningImageUnconfirmed,
  ExecutorAbsent,
  StorageInsufficient,      // step 9
  RecordSeqReserve,
  RngUnavailable,
  IdentityUnavailable,
  OtadataPrecondition,
  // baseline, ignored (§4.5.3, §4.5.11, §5.5.3); no reply exists
  SessionMismatch,     // another connection's decision
  BaselineHeld,        // the journal already holds this baseline_id: nothing written
  GrantMismatch,       // not the grant applied in this connection, or not active / ok
  AssociationLower,    // the baseline would lower the selected record's association
  JournalMismatch,     // present journal_state != expect_journal
  NotBaselineState,    // the state is not left by a baseline (§5.5.1)
  KindMismatch,        // automatic for an operator state or the reverse (T13 / T14)
  UsbOnly,             // two VALID1 I1 records (C-3)
  RunningMismatch,     // observed slot or identity != expect_*
  RunningUnavailable,  // slot or identity not observed this boot (C-4)
  ImageNotValid,       // API img_state not observed valid
  OtadataNotValid,     // no intact, valid active otadata entry selecting the running slot
  PendingReceipts,     // a present slot lacks a final receipt this boot
  // local I2
  NotInitializing,
};

struct Authorization {
  Action action;
  Refusal reason;      // None for Replay, AlreadyCurrent and the authorized actions
  JournalState state;  // the derived state the decision was taken on
  Via via;
};

// True only for AdmitT01, BaselineI1 and CompleteI2.
bool authorizesWrite(const Authorization& a);

// §4.5.4 steps 2 and 4-9 (T01) for `r` under `j`, `ev` and `s`. Step 2
// requires the applied grant to equal the record's association; while a
// newer grant waits in RAM for adoption (§5.3), even a duplicate of the
// active transaction is ignored without a reply (C-5).
Authorization authorizeOta(const Journal& j, const NodeEvidence& ev, const Session& s, const OtaRequest& r);

// §4.5.3 idempotency, then §5.5.3 node acceptance (T13 / T14), for `b`.
// A replay of the held I1's decision while initializing gives CompleteI2.
Authorization authorizeBaseline(const Journal& j, const NodeEvidence& ev, const Session& s,
                                const BaselineRequest& b);

// T15 / R-I at boot: initializing completes I2 locally, with no Hub
// decision and no running evidence (R-I precedes R-U).
Authorization authorizeLocalI2(const Journal& j);

const char* actionName(Action a);
const char* refusalName(Refusal r);
// The §4.2.3 `reject_reason` token for an Action::Reject reason, else null.
const char* refusalToken(Refusal r);

}  // namespace OtaJournal
