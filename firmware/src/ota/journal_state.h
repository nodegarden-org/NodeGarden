// Derived journal state (F1-B2C-A): the `journal_state` a node reports and
// acts on, computed from the journal as read and selected (S1-S11, F1-B2A)
// and this boot's running-image observations. Pure: nothing here reads NVS
// or flash, writes, publishes, activates, confirms, rolls back or restarts.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.2.3 (the
// `journal_state` token set), §7.4 (S1-S11 states and "Derived states on a
// normally selected record", first match 1-6), §4.2.4 (record_seq
// exhaustion), §5.5.1 (who may resolve which state, with C-3), §4.5.1
// (`journal.op_seq_mark`, `journal.problem`, `assoc.*` presence), §9.6
// (conditions without a transaction), §5.5.6 and §9.4 (local safety).
//
// Precedence.
//   1. Selection decides first. Every state but a normal selection (S3 with
//      I2, S5, S6) is reported as selected: read_error (S1), unreadable (S2),
//      initializing (S3), inconsistent (S4, S8), conflict (S7), degraded
//      (S9), absent (S10), corrupt (S11). Running evidence never changes
//      them: degraded stays a lower bound, an INVALID1 copy is never read as
//      a record, and two VALID1 I1 records stay inconsistent (C-3).
//   2. On a normally selected record, the first match of §7.4:
//      D1 protocol_error flag -> protocol_error; D2 phase UNRESOLVED ->
//      unresolved; D3 any other transaction (terminal phases included) ->
//      active; D4 idle with record_seq > 0xFFFFFFE0 -> exhausted; D5 idle
//      and the observed running slot or identity differs from
//      last_running_*, or the observed img_state is not valid ->
//      external_change; D6 -> idle.
//   Running evidence is consulted only at D5.
//
// Unavailable observations (§7.4, C-4). D5 needs a positive condition: an
// observed slot or identity that differs, or an observed img_state other
// than valid (the error/no_entry codes included). An unobserved slot or an
// identity not computed this boot is not a difference. With no positive
// condition the state stays `idle` (D6), but the unknown bits are kept in
// `external`, and the record neither permits a new operation nor is a
// baseline state. A positive condition wins over unknown evidence. Unknown
// is never taken as equal, and nothing is inferred from the journal.
//
// Implications are reported, never performed, and only where the contract
// states them: whether the state permits a new operation (only idle with
// complete matching evidence, §7.4 C-4; never after an UNCERTAIN write this
// boot, §7.3), who may resolve it
// (§5.5.1), and the local-safety rule for a running pending_verify image
// (§5.5.6, §9.4). A permitted new operation is necessary, never sufficient:
// admission (§4.5.4) checks far more.
//
// Not here (F1-B2C-B): the §9.2 switch classifier and the §9.3 recovery
// rows (they need the raw otadata and the snapshot), the §5.5.3 baseline
// acceptance checks (positive raw otadata evidence, pending receipts,
// duplicate baseline_id), fences held in RAM, and every write.
//
// Memory: nothing allocates and nothing is static but constant tables. The
// Journal is read through a const reference and never copied; the result is
// a few bytes.
#pragma once

#include <cstdint>

#include "ota/journal_record.h"
#include "ota/journal_select.h"
#include "ota/journal_write.h"

namespace OtaJournal {

// §4.2.3 `journal_state`, in token order.
enum class JournalState : uint8_t {
  Absent,
  Initializing,
  Idle,
  Active,
  Unresolved,
  Degraded,
  ExternalChange,
  Exhausted,
  ProtocolError,
  Corrupt,
  Conflict,
  Inconsistent,
  Unreadable,
  ReadError,
};

// §4.2.4: an idle record above this reports `exhausted`.
const uint32_t kRecordSeqReserve = 0xFFFFFFE0u;

// Running slot, encoded as §7.2 last_running_slot.
const uint8_t kRunningOta0 = 0;
const uint8_t kRunningOta1 = 1;
const uint8_t kRunningSlotUnknown = 0xFF;  // not observed, or not an OTA slot

// This boot's observations of the running image (§9.1 inputs). Each field is
// what the platform reported; none may be filled from the journal. The
// ESP-IDF adapter is F1-B2C-B; host tests use fixtures.
struct RunningEvidence {
  // esp_ota_get_running_partition(): kRunningOta0 / kRunningOta1, else
  // kRunningSlotUnknown.
  uint8_t slot;
  // esp_ota_get_state_partition(running) as an OtaCodes img_state code
  // (1..9); kImgError when the call failed. Only kOtaValid counts as valid.
  uint8_t img_state;
  // H(R) over [0, L) was computed this boot (§10.3). sha256 and len are
  // read only when true.
  bool identity_known;
  uint8_t sha256[32];
  uint32_t len;
};

// Which rule produced the state.
enum class Via : uint8_t {
  Selection,  // the S1-S11 row decided (not a normal selection)
  D1,         // protocol_error flag
  D2,         // phase UNRESOLVED
  D3,         // another transaction
  D4,         // idle, record_seq > kRecordSeqReserve
  D5,         // idle, a positive D5 condition
  D6,         // idle (evidence may be incomplete: see DerivedState::external)
  // The Journal's selection and keys disagree: an in-memory programming
  // error, not an S4/S8 journal. Reported inconsistent with no holder and
  // Resolution::None; it authorizes nothing, and F1-B2C-B rejects it before
  // any baseline, transition or other action dispatch.
  Invariant,
};

// §5.5.1: who may leave the state. Reported only; nothing is performed.
enum class Resolution : uint8_t {
  None,           // idle, active, Via::Invariant: not a baseline state
  RD1First,       // degraded survivor with a transaction outside UNRESOLVED: R-D1 (§9.3), then a baseline
  Automatic,      // automatic baseline (T13)
  Local,          // initializing: the node completes I2 itself (T15); no Hub action
  Operator,       // operator baseline (T14)
  UsbOnly,        // inconsistent with two VALID1 I1 records: USB full-bundle flash only (C-3)
  RetryNextBoot,  // read_error: never overwritten; read again next boot
  NotThisImage,   // unreadable: never overwritten by this image
};

// §7.4 D5 evidence (bits of DerivedState::external), local diagnostics only.
const uint8_t kExtSlotMismatch = 1u << 0;      // observed running slot != last_running_slot
const uint8_t kExtSlotUnknown = 1u << 1;       // running slot unavailable; not a difference
const uint8_t kExtIdentityMismatch = 1u << 2;  // computed H(R) or L != last_running_*
const uint8_t kExtIdentityUnknown = 1u << 3;   // H(R) not computed this boot; not a difference
const uint8_t kExtNotValid = 1u << 4;          // observed running img_state != valid
// The positive D5 conditions; the other bits only mark evidence unavailable.
const uint8_t kExtPositive = kExtSlotMismatch | kExtIdentityMismatch | kExtNotValid;
const uint8_t kExtUnknown = kExtSlotUnknown | kExtIdentityUnknown;

// §5.5.6 / §9.4 for a running image observed pending_verify.
enum class LocalSafety : uint8_t {
  NotPending,  // running img_state is not pending_verify: no rule here
  NoConfirm,   // never mark valid; roll back if possible, else stay pending and refuse OTA
  Recovery,    // active: the §9.3 row and T09 decide (F1-B2C-B)
};

struct DerivedState {
  JournalState state;
  Via via;
  Rule rule;               // the selection row
  Holder holder;           // key of the selected record; None when no record is selected
  Resolution resolution;
  LocalSafety safety;
  uint8_t external;        // kExt* bits: external_change has a positive bit (unknown
                           // ones may join it); idle only unknown bits (C-4); else 0
  bool permits_operation;  // idle, external == 0 and no UNCERTAIN write this boot
  uint8_t phase;           // the selected record's phase; 0 when none is selected
  uint8_t problem;         // §4.5.1 journal.problem: unres_reason iff unresolved, else 0
  MarkEvidence mark;       // §4.5.1 journal.op_seq_mark
};

// The derived state of `j` (as loaded or last written) under `run`. Reads
// only j.key, j.sel and j.blocked.
DerivedState deriveState(const Journal& j, const RunningEvidence& run);

// §4.5.1 `assoc.*` is present iff a record is selected.
inline bool recordSelected(const DerivedState& d) { return d.holder != Holder::None; }

const char* journalStateToken(JournalState s);  // the §4.2.3 token
const char* viaName(Via v);
const char* resolutionName(Resolution r);
const char* localSafetyName(LocalSafety s);

}  // namespace OtaJournal
