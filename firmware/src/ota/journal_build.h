// Pure construction of the T01 and I1 records (F1-B2C-B2 step 1): the exact
// NGJ1 record that admits a new OTA transaction (T01, ADMIT_REQUESTED) and
// the I1 record that begins a baseline (T13 automatic / T14 operator).
// Nothing here reads NVS, flash or otadata, writes, publishes, draws random
// numbers, sets a boot partition, confirms, rolls back or restarts. The API
// takes no JournalStore, so it cannot write.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §8.1 T01 and
// T13/T14, §4.5.4 (steps 1-9; step 3 the fingerprint), §4.5.5 (what
// ADMIT_REQUESTED holds), §4.5.3 and §5.5.2-§5.5.5 (the decision, R, I1),
// §5.1 (which lifecycle fields change only how), §7.2 (layout), §7.3 W1,
// §7.5 (E0, V1-V15), §9.2 and §1.1 B-3/B-5 (snapshot, prediction), with
// C-3, C-4 and C-5.
//
// Authority. A builder accepts no Authorization: each re-derives it itself
// from the inputs it builds from (authorizeOta / authorizeBaseline, which
// call deriveState), and builds only on AdmitT01 / BaselineI1. A result
// computed earlier, for another Journal, session, grant or observation,
// therefore can never stand in for permission. Then:
//   * T01 recomputes the §4.5.3 fingerprint from the very fields it stores
//     and requires it to equal the received one (step 3);
//   * every label it stores must be in its v1 domain (version_label /
//     build_label), so the later admission_request and events encode;
//   * the supplied admission_nonce must be non-zero;
//   * encode() (V1-V15) must accept the record; a refusal is a programming
//     error and nothing is returned.
// On any refusal `*out` is zeroed and must not be written.
//
// Where every field comes from.
//   T01 (ADMIT_REQUESTED) = the selected idle record, unchanged, plus:
//     from the record     txn_generation / txn_ordinal = the association;
//                         record_seq = current + 1 (as writeTransition sets);
//     from the request    command_id, op_seq, fingerprint, artifact_sha256,
//                         artifact_size = size, target labels; hw_op_seq =
//                         op_seq (step 5: op_seq > the mark);
//     from the session    session_nonce and admit_boot_id = the live
//                         connection's (this boot);
//     measured this boot  source slot = the running slot, dest = the other
//                         (partitions.csv offsets); source_sha256 / len =
//                         H(R) and L; the snapshot of both raw otadata
//                         entries (B-3: CRC-intact, blank, seq, state; 0 when
//                         not intact) and pred_sector = 1 - active sector,
//                         pred_seq = the smallest (dest + 1) % 2 + 2i >= the
//                         active seq (B-5);
//     from this build     source labels = Platform::fw_version / fw_build_hash;
//     supplied            admission_nonce (see "Randomness").
//   Kept from the record: association and grant_rev, baseline_id / floor,
//   fences (none: step 2), last_running_*, the tombstone and life_flags
//   (none set: idle). Left zero: admission_id, entry_phase, unres_reason,
//   trial_boot_id and all three outbox slots (E0).
//
//   I1 (R of §5.5.4 with record_seq 1 and init_incomplete, as
//   writeBaselineI1 sets) = phase NONE, all-zero transaction and outbox, and:
//     from the decision   assoc_generation / ordinal / grant_rev,
//                         baseline_id, baseline_floor = op_seq_floor;
//     marks               hw_op_seq = max(op_seq_floor, every surviving mark
//                         = Selection::maxMark over both keys);
//     measured this boot  last_running_slot / sha256 / len = the running
//                         slot and H(R), L (equal to expect_*: authorizer);
//     the selected record only (a normal selection, or the degraded
//     survivor, a lower bound; never an INVALID1, PAST, BAD or unselected
//     VALID1 copy):
//       tombstone  a transaction, if any, is retired: its command_id and
//                  op_seq, outcome = its slot 3 kind (reason as slot 3),
//                  else automatic: unresolved (reason = unres_reason),
//                  operator: operator_cleared (reason 0); without a
//                  transaction the record's tombstone is kept;
//       protocol_error  kept by an automatic baseline (§5.1: cleared only
//                  by an operator baseline), cleared by an operator one;
//       fence      kept when the decision's ordinal equals the record's
//                  association ordinal, cleared when it is higher (§5.1,
//                  §5.3: cleared by a strictly higher ordinal).
//     With no selected record (absent, corrupt, conflict, inconsistent)
//     nothing but marks is taken from the keys.
//   C-3 (two VALID1 I1 records), C-4 (unknown running evidence) and C-5
//   (a newer grant pending adoption) are refused by the authorizer before
//   anything is built. A replayed held decision while initializing is
//   CompleteI2, not BaselineI1: I2 stays completeI2's (journal_write.h).
//
// Trusted inputs (the caller's duty; nothing here can check it):
//   * Journal: loaded by loadJournal / left by the writer, this boot.
//   * NodeEvidence: observed this boot by the platform adapters, never
//     filled from the journal (journal_state.h, journal_authorize.h).
//   * Session: the live connection and the grant accepted in it (§5.9).
//   * OtaRequest / BaselineRequest: decoded from a message that passed the
//     §4.5.4 step 1 / §4.5.3 schema; the dispatcher has also run step 3
//     (verifyOtaFingerprint) on the wire bytes, which T01 repeats here over
//     the decoded fields.
// Randomness: admission_nonce is 16 bytes from esp_fill_random while the
// RNG is RF-backed (D-13; Platform::rng, which authorizeOta checks), drawn
// for this T01 only and never reused. I1 needs no random value.
//
// Before the write. Build and write in one OTA-core step (§8.1: one
// transition at a time; handlers only post inputs): pass `out->rec` at once
// to writeTransition (T01) / writeBaselineI1 (I1) with the same Journal
// object, with no load, write, grant, receipt, disconnect or new
// observation in between. Any of those makes the record stale: rebuild, do
// not reuse. The writer re-checks only its own gate (blocked, selection
// state, W1, the surviving-mark floor), not the authorization.
//
// Memory: nothing allocates and nothing is static but constant tables. The
// Journal and the inputs are read through const references and never
// copied. Built (1460 B) is caller-owned, long-lived storage; keep it off
// the 8 KiB loop-task stack. Stack (Xtensa -fstack-usage, deepest chain):
// buildT01 ~1.5 KB (its frame 400 B, then fingerprint() and SHA-256);
// buildI1 ~0.3 KB.
#pragma once

#include <cstdint>

#include "ota/journal_authorize.h"
#include "ota/journal_record.h"

namespace OtaJournal {

// The constructed record and its validated encode() bytes.
struct Built {
  Record rec;                  // pass to the writer
  uint8_t image[kRecordSize];  // encode(rec): what W3 will write
};

enum class BuildError : uint8_t {
  None,
  NotAuthorized,  // the authorizer did not return AdmitT01 / BaselineI1 (see auth)
  Fingerprint,    // T01: the fingerprint of the stored fields != the received one
  Label,          // T01: a target or source label outside its v1 domain
  Nonce,          // T01: admission_nonce all zero
  Encode,         // encode() refused the record (programming error; see check)
};

struct BuildResult {
  BuildError error;
  Authorization auth;  // what the builder derived; never an input
  Check check;         // encode()'s check; Ok unless Encode
};

// T01 (§8.1) for `r` under `j`, `ev` and `s`, with a fresh admission_nonce.
BuildResult buildT01(const Journal& j, const NodeEvidence& ev, const Session& s, const OtaRequest& r,
                     const uint8_t admission_nonce[16], Built* out);

// I1 (§5.5.4, T13 / T14) of the decision `b` under `j`, `ev` and `s`.
BuildResult buildI1(const Journal& j, const NodeEvidence& ev, const Session& s, const BaselineRequest& b,
                    Built* out);

const char* buildErrorName(BuildError e);

}  // namespace OtaJournal
