// Transaction records after admission (Durable OTA Admission): the exact
// NGJ1 records of the admission-side transitions, the canonical bytes of
// the events they freeze, and their one-write persistence.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §8.1 T02, T03,
// T05 (only the admission-boundary case below), T11, T16, T12 via R-D1;
// §9.3 R-A1, R-A2, R-D1; §5.4 (generation change during a transaction);
// §5.1 (lifecycle fields); §7.2 (layout); §7.3 (W1-W5, caller rules); §7.5
// (event sets E0/E1/E3fa/E3fp, V1-V15); §7.6 (retirement); §4.5.7 (durable
// events: "the node builds the canonical bytes once, from facts frozen in
// the same record write that creates the event, and stores their SHA-256";
// every publication re-serialises and must reproduce it).
//
// Each builder starts from the record selected NOW (journal as loaded or
// last written) and changes only what its transition names; nothing else
// is touched (I11: "only the named bytes change"). record_seq is current +
// 1, as the writer sets it, so the encoded image is exactly what W3 writes.
// A builder refuses (and zeroes *out) when the selected record is not in
// the phase its transition leaves, or when an event it freezes does not
// encode as a valid v1 message.
//
// Transitions (from -> to, event created):
//   buildAuthorized   T02  ADMIT_REQUESTED -> AUTHORIZED, slot 1 accepted
//                          (boot = admit_boot_id, admission_id given)
//   buildFailed       T03 / R-A1 / T16 (§5.4 row 1): ADMIT_REQUESTED ->
//                          DONE_FAILED, slot 3 failed phase admission, bytes 0
//                     R-A2 / T05 / T16 (§5.4 row 2): AUTHORIZED ->
//                          DONE_FAILED, slot 3 failed phase download or
//                          verify, the given reason and bytes (known or not)
//                     T05 (last guard) / T07 (NOSEL) / T16 (§5.4 row 3):
//                          VERIFIED -> DONE_FAILED, slot 3 failed phase
//                          switch. Phases verify and switch always carry the
//                          full size, known (§4.5.7).
//   buildVerified     T04  AUTHORIZED -> VERIFIED (switch intent); nothing
//                          else changes
//   buildSelected     T06 / T07 (SEL with NEW): VERIFIED -> SELECTED, slot 2
//                          installed (boot = admit_boot_id; slot, labels, hash
//                          and length = the binding verified by D1-D7)
//   buildUnresolved   T07 / T12: a non-terminal transaction -> UNRESOLVED
//                          (entry_phase, unres_reason); only bytes 152-154 and
//                          record_seq change, every slot is kept
//   buildRetired      T11  CONFIRMED / DONE_* -> NONE (§7.6)
//   buildAssociation  T16  idle / active: association adoption (o > oa,
//                          fences cleared) or one fence (conflict /
//                          regression), with §5.4 for ADMIT_REQUESTED,
//                          AUTHORIZED and unswitched VERIFIED; SELECTED ..
//                          DONE_* keep 152-743
//   buildDegraded     R-D1 degraded survivor with a transaction -> UNRESOLVED
//                          (journal_degraded); every slot kept
// Post-boot rows (docs/OTA_POST_BOOT_RECOVERY.md; §8.1 T08 / T09, §9.3):
//   buildTrial        T08 / R-P2: VERIFIED or SELECTED -> TRIAL;
//                          trial_boot_id = this boot; slot 2 `installed` if
//                          missing (boot = admit_boot_id)
//   buildConfirmed    T09 / R-P3: TRIAL -> CONFIRMED, slot 3 `confirmed`
//                          (boot = the boot that observed valid, img_state
//                          valid, its reset reason; target identity)
//   buildRolledBack   R-P4..R-P7: VERIFIED, SELECTED or TRIAL ->
//                          DONE_ROLLED_BACK; slot 2 if missing; slot 3
//                          `rolled_back` (boot = the boot that observed the
//                          source, reason, dest_img_state; source identity)
//   buildFailed       also R-V2: VERIFIED -> DONE_FAILED, phase switch,
//                          interrupted_before_switch, bytes = size
// Encodable events: all five kinds (`accepted`, `installed`, `failed`,
// `confirmed`, `rolled_back`).
//
// Memory: nothing allocates; nothing static but constant tables. Built is
// caller-owned (journal_build.h); the event text buffer (>= 768 B) and the
// Parsed scratch are the caller's, off the task stack.
#pragma once

#include <cstddef>
#include <cstdint>

#include "ota/journal_build.h"
#include "ota/journal_write.h"
#include "ota/protocol_v1.h"

namespace OtaJournal {

const size_t kEventCap = 768;  // the status channel cap (§4.2.4)

enum class TxnError : uint8_t {
  None,
  NotSelected,  // no normally selected record (or, for R-D1, no degraded survivor)
  Phase,        // the selected record is not in a phase this transition leaves
  Event,        // an event this write would freeze does not encode
  Encode,       // encode() (V1-V15) refused the record: a programming error (§7.3 W1)
  Nothing,      // T16 / T11: nothing to write (no change, or not every slot final)
};

// The selected record of a normal selection, else null.
const Record* selectedRecord(const Journal& j);

// The canonical bytes of outbox slot `slot` (0-based) of `r`, from its frozen
// facts; 0 if empty, not encodable here, or not valid.
size_t encodeSlot(const Record& r, int slot, char* out, size_t cap, OtaProtocol::Parsed& scratch);

// Text forms of binary ids (NUL-terminated; out has room).
void idText(const char* prefix, const uint8_t* b, size_t n, char* out);  // prefix + 2n hex
const char* slotToken(const PartSlot& s);                                  // "ota_0" / "ota_1" / null
const char* failedReasonToken(uint8_t code);
const char* failedPhaseToken(uint8_t code);

TxnError buildAuthorized(const Journal& j, const uint8_t admission_id[16], char* text,
                         OtaProtocol::Parsed& scratch, Built* out);

// `boot_id`: the boot that determined the failure (§4.5.7). For phase
// admission bytes are always known and 0 (V14); for verify and switch they
// are known and equal artifact_size. The phase must belong to the phase
// left: admission from ADMIT_REQUESTED, download / verify from AUTHORIZED,
// switch from VERIFIED.
TxnError buildFailed(const Journal& j, uint8_t phase, uint8_t reason, bool bytes_known, uint32_t bytes,
                     const uint8_t boot_id[16], char* text, OtaProtocol::Parsed& scratch, Built* out);

TxnError buildVerified(const Journal& j, Built* out);
TxnError buildSelected(const Journal& j, char* text, OtaProtocol::Parsed& scratch, Built* out);

// T08 (R-P2). `boot_id`: this boot (the trial boot), never admit_boot_id.
TxnError buildTrial(const Journal& j, const uint8_t boot_id[16], char* text, OtaProtocol::Parsed& scratch,
                    Built* out);
// T09 / R-P3. `boot_id`: the boot that observed `valid` (V14: not the
// admitting boot); `reset_reason`: OtaCodes::ResetReason of that boot.
TxnError buildConfirmed(const Journal& j, const uint8_t boot_id[16], uint8_t reset_reason, char* text,
                        OtaProtocol::Parsed& scratch, Built* out);
// R-P4..R-P7. `reason`: OtaCodes::RollbackReason; `dest_img_state`:
// OtaCodes pending_verify / invalid / aborted / kDestNotIntact; `boot_id`:
// the boot that observed the source running.
TxnError buildRolledBack(const Journal& j, uint8_t reason, uint8_t dest_img_state, const uint8_t boot_id[16],
                         char* text, OtaProtocol::Parsed& scratch, Built* out);

const char* resetReasonToken(uint8_t code);     // OtaCodes::ResetReason -> §4.2.3 token, else null
uint8_t resetReasonCode(const char* token);     // the inverse; kResetUnknown for anything else
const char* rollbackReasonToken(uint8_t code);  // OtaCodes::RollbackReason -> token, else null
const char* destImgStateToken(uint8_t code);    // dest_img_state code -> token, else null
// `reason`: OtaCodes::UnresolvedReason. From ADMIT_REQUESTED .. TRIAL only.
TxnError buildUnresolved(const Journal& j, uint8_t reason, Built* out);

// The executor's position for §5.4 (T16 adopting o > oa in AUTHORIZED, or in
// VERIFIED before set_boot): what the same write freezes into `failed`.
struct ExecProgress {
  uint8_t phase;     // AUTHORIZED: OtaCodes::kFailedDownload or kFailedVerify
  bool bytes_known;  // the exact bytes written to the destination are known
  uint32_t bytes;
  bool unswitched;   // VERIFIED in this boot and set_boot not called
};

// `final_mask` / `protocol_mask`: slots with a final receipt this boot, and
// those whose final disposition was rejected_protocol or conflict (§7.6).
TxnError buildRetired(const Journal& j, uint8_t final_mask, uint8_t protocol_mask, Built* out);

enum class Fence : uint8_t { None, Regression, Conflict };

// §5.3 for a grant with (g, o, grant_rev), registration active / authority
// ok. Adopt when o > oa; a conflict fence when o == oa and g != ga; a
// regression fence when o < oa; nothing when equal, or when a fence is
// already recorded and this grant does not adopt (written once). With §5.4:
// ADMIT_REQUESTED, AUTHORIZED and VERIFIED before set_boot end DONE_FAILED /
// generation_replaced (boot_id = this boot) in the same write. `progress`
// is the executor's; null means no executor ran (AUTHORIZED: phase
// download, bytes 0 known). VERIFIED adopts only with `progress->unswitched`:
// otherwise whether set_boot ran is not known here, so it is refused (Phase)
// and the caller holds the verdict in RAM.
TxnError buildAssociation(const Journal& j, const uint8_t g[16], uint32_t o, uint32_t grant_rev,
                          const uint8_t boot_id[16], const ExecProgress* progress, char* text,
                          OtaProtocol::Parsed& scratch, Built* out, Fence* fence_written);

TxnError buildDegraded(const Journal& j, Built* out);

// One write of a record built above, then the §7.3 caller check.
enum class TxnProgress : uint8_t {
  Durable,     // the built record is selected
  NotWritten,  // DEFINITE_NOT_WRITTEN: the previous record stays selected
  Uncertain,   // UNCERTAIN: Journal::blocked; restart
  Invariant,   // DURABLE but not the built record: Journal::blocked; restart
  Refused,     // W1 or the writer's gate refused: nothing written (W1Invalid: report inconsistent)
};

struct TxnResult {
  TxnProgress progress;
  WriteResult write;
};

// writeTransition, or writeDegradedUnresolved when `degraded` (R-D1).
TxnResult persistTxn(JournalStore& port, Journal* j, const Built& b, bool degraded);

const char* txnErrorName(TxnError e);
const char* txnProgressName(TxnProgress p);

}  // namespace OtaJournal
