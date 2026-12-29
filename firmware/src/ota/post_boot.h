// Post-boot recovery and trial validation (docs/OTA_POST_BOOT_RECOVERY.md):
// the pure decisions of §9.3 for a transaction an EARLIER boot left in
// VERIFIED, SELECTED or TRIAL, and of §8.1 T09 / §9.4 for the running image.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §8.1 (T08,
// T09, T10), §9.1 (positive evidence only; D-13: rows that name this boot
// wait for its boot_id), §9.2 (the classifier, OtaSwitch::classify), §9.3
// (rows R-U, R-F, R-V1, R-V2, R-S1, R-P1..R-P8, R-Z, first matching row),
// §9.4 (local safety), §4.5.7 (`rolled_back` reasons).
//
// Inputs are observations only: the record selected now, the running
// partition (slot, the API img_state, this boot's H(R)) and both raw
// otadata entries read now. Equality of otadata with the snapshot is never
// by itself evidence of anything (the classifier decides). Nothing here
// writes, marks an image or calls an ESP-IDF API; the Core performs the one
// write a row names and the owner's BootControl performs the mark calls.
#pragma once

#include <cstdint>

#include "ota/journal_authorize.h"
#include "ota/journal_record.h"
#include "ota/journal_state.h"

namespace OtaPostBoot {

enum class Row : uint8_t {
  None,  // not a post-boot record (phase other than VERIFIED / SELECTED / TRIAL)
  RU,    // otadata unread or H(R) not computable: no write this boot
  RF,    // FOREIGN -> UNRESOLVED foreign_otadata
  RV1,   // VERIFIED + AMBIG -> UNRESOLVED switch_ambiguous
  RV2,   // VERIFIED + NOSEL -> DONE_FAILED switch / interrupted_before_switch
  RS1,   // SELECTED / TRIAL + NOSEL -> UNRESOLVED selection_contradiction
  RP1,   // selection proven, running image neither S-ok nor D-ok -> UNRESOLVED identity_mismatch
  RP2,   // D-ok, pending_verify, VERIFIED / SELECTED -> TRIAL (T08)
  RP3,   // D-ok, valid (raw and API), TRIAL -> CONFIRMED
  RP4,   // S-ok, aborted -> DONE_ROLLED_BACK trial_reset / not_confirmed
  RP5,   // S-ok, invalid -> DONE_ROLLED_BACK trial_rejected / rollback_unspecified
  RP6,   // S-ok, pending_verify, VERIFIED / SELECTED -> DONE_ROLLED_BACK fallback_boot
  RP7,   // S-ok, not_intact, SELECTED / TRIAL -> DONE_ROLLED_BACK rollback_unspecified
  RP8,   // any other selection-proven combination -> UNRESOLVED selection_contradiction
  RZ,    // anything not matched above -> UNRESOLVED unclassified
};

enum class Write : uint8_t { None, Unresolved, Failed, Trial, Confirmed, RolledBack };

struct Decision {
  Row row;
  Write write;
  uint8_t unres_reason;     // Write::Unresolved: OtaCodes::UnresolvedReason
  uint8_t rollback_reason;  // Write::RolledBack: OtaCodes::RollbackReason
  uint8_t dest_img_state;   // Write::RolledBack: pending_verify / invalid / aborted / kDestNotIntact
  bool needs_boot;          // the write names this boot (an event boot or trial_boot_id): D-13
};

// §9.3 for `r`, a transaction of an earlier boot. Row::None for a phase that
// is not VERIFIED, SELECTED or TRIAL (R-A1/R-A2/R-Q/R-D are elsewhere).
Decision decide(const OtaJournal::Record& r, const OtaJournal::RunningEvidence& run,
                const OtaJournal::OtadataEvidence& otadata);

// §8.1 T09, the guards before the call, in this order; Guard::Ok when all
// hold. The running partition is never written; H(R) is this boot's.
//
// A guard whose evidence could not be read now (running slot unknown, H(R)
// not computable, the API state an error or no_entry, otadata unread) is
// neither passed nor failed: Guard::Unavailable, returned only when no
// other guard failed on the evidence that was read. It marks nothing: the
// caller observes again (bounded) until the trial deadline.
enum class Guard : uint8_t {
  Ok,
  Phase,        // not TRIAL
  Boot,         // trial_boot_id != this boot
  Slot,         // running slot != destination
  Identity,     // H(R) != (artifact_sha256, artifact_size)
  Labels,       // this build's labels != the target labels
  State,        // the API state of the running image is positively not pending_verify
  Otadata,      // the raw entries are not SEL(pending_verify): mark-valid would not rewrite the predicted entry
  Unavailable,  // some evidence was not observed; nothing failed on the rest
};

Guard confirmGuards(const OtaJournal::Record& r, const uint8_t boot_id[16], const OtaJournal::RunningEvidence& run,
                    const OtaJournal::OtadataEvidence& otadata, const char* fw_version, const char* fw_build_hash);

// §8.1 T09 after `esp_ota_mark_app_valid_cancel_rollback()` returned ESP_OK:
// the post-call API state is `valid`, the running slot is still the
// destination with the same H(R), and the raw entry at pred_sector is
// CRC-intact {pred_seq, VALID} with the other sector unchanged (SEL(valid)).
bool confirmObserved(const OtaJournal::Record& r, const OtaJournal::RunningEvidence& run,
                     const OtaJournal::OtadataEvidence& otadata);

// §9.4 / §5.5.6 "call esp_ota_mark_app_invalid_rollback_and_reboot() if
// rollback is possible": additionally to the API's own check, the raw active
// entry must be the running slot in pending_verify, because the pinned call
// rewrites the ACTIVE entry, whichever image runs (esp_ota_ops.c
// esp_ota_current_ota_is_workable). Otherwise the image stays pending.
bool rollbackTargetsRunning(const OtaJournal::RunningEvidence& run, const OtaJournal::OtadataEvidence& otadata);

// PB-6: the entry the bootloader selects once the active one is INVALID is
// the other sector's; it must be selectable (CRC-intact, not INVALID or
// ABORTED) and map to the OTHER slot. The pinned feasibility check validates
// the image that entry maps to, but never compares that slot with the
// running one, so foreign otadata naming the running slot twice would pass
// it and boot the same candidate again.
bool alternateDistinct(const OtaJournal::RunningEvidence& run, const OtaJournal::OtadataEvidence& otadata);

// What the running image is, for the trial supervision (docs/OTA_POST_BOOT_RECOVERY.md):
//   Pending: the API state is pending_verify, or the raw ACTIVE entry maps to
//     the running slot in pending_verify (either is enough: a bootloader
//     reset would abort it);
//   NotPending: positively neither, witnessed from both sides: the API read
//     a state for the running slot (not an error, not no_entry: IDF also
//     answers NOT_FOUND when its own otadata read failed) AND the raw
//     sectors were read and hold a selectable entry for the running slot
//     whose newest one is not pending (the pinned bootloader writes seq 1
//     VALID into blank otadata of this factory-less table, so an erased or
//     entry-less otadata is no witness; a fallback boot's own VALID entry
//     is one, even while the active entry names the unloadable candidate);
//   Unknown: anything else. Inconclusive is never a decision either way.
enum class Supervision : uint8_t { Unknown, Pending, NotPending };
Supervision supervision(const OtaJournal::RunningEvidence& run, const OtaJournal::OtadataEvidence& otadata);

// T10 / §9.4 before the irreversible mark-invalid, on evidence observed now:
//   Unavailable: supervision() is Unknown (observe again later);
//   NotPending: nothing to roll back;
//   Unsafe: pending, but the call would not invalidate the running entry
//     (rollbackTargetsRunning) or the alternate is not distinct
//     (alternateDistinct): hold, reassess;
//   Safe: both hold (the caller still asks esp_ota_check_rollback_is_possible()).
enum class Rollback : uint8_t { Unavailable, NotPending, Unsafe, Safe };
Rollback rollbackCheck(const OtaJournal::RunningEvidence& run, const OtaJournal::OtadataEvidence& otadata);

const char* rowName(Row r);
const char* guardName(Guard g);

}  // namespace OtaPostBoot
