// OTA record codes (F1-B1C): the numeric codes the NGJ1 journal record stores
// for the closed token sets of docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md.
//
// Codes are append-only and never reused (§4.2.3, §7.2.1). Two sources:
//
//   * fixed by the contract (§7.2 / §7.2.1): Phase, OtadataState, ImgState,
//     DestImgState, Outcome, SlotKind, PartSubtype (ESP-IDF partition
//     subtype of the partitions.csv SubType column);
//   * assigned here, because §4.2.3 names this file as the token-to-code
//     table: FailedPhase, FailedReason, RollbackReason, UnresolvedReason and
//     ResetReason are numbered 1, 2, ... in the token order of §4.2.3 (the
//     order of TOKENS in hub/nodegarden/ota/protocol.py). 0 means "no code".
//
// Pure constants; nothing here allocates or depends on the platform.
#pragma once

#include <cstdint>

namespace OtaCodes {

// §7.2.1 phase; the tokens (§4.2.3 `phase`) are the lowercase names.
enum Phase : uint8_t {
  kPhaseNone = 0,
  kPhaseAdmitRequested = 1,
  kPhaseAuthorized = 2,
  kPhaseVerified = 3,
  kPhaseSelected = 4,
  kPhaseTrial = 5,
  kPhaseConfirmed = 6,
  kPhaseDoneFailed = 7,
  kPhaseDoneRolledBack = 8,
  kPhaseUnresolved = 9,
};

// §7.2.1 raw `otadata` state (snapshot); 0 = not CRC-intact.
enum OtadataState : uint8_t {
  kOtaNew = 1,
  kOtaPendingVerify = 2,
  kOtaValid = 3,
  kOtaInvalid = 4,
  kOtaAborted = 5,
  kOtaUndefined = 6,
  kOtaOther = 7,
};

// §7.2.1 `img_state`: the raw codes 1..7 plus these two.
enum ImgState : uint8_t {
  kImgNoEntry = 8,
  kImgError = 9,
  kImgMax = 9,
};

// §7.2.1 `dest_img_state`: raw codes 2 (pending_verify), 4 (invalid),
// 5 (aborted), plus this one.
enum DestImgState : uint8_t {
  kDestNotIntact = 10,
};

// §7.2 `last_outcome`.
enum Outcome : uint8_t {
  kOutcomeNone = 0,
  kOutcomeFailed = 1,
  kOutcomeRolledBack = 2,
  kOutcomeConfirmed = 3,
  kOutcomeUnresolved = 4,
  kOutcomeOperatorCleared = 5,
};

// §7.2 outbox slot `kind`.
enum SlotKind : uint8_t {
  kKindEmpty = 0,
  kKindAccepted = 1,
  kKindInstalled = 2,
  kKindFailed = 3,
  kKindConfirmed = 4,
  kKindRolledBack = 5,
};

// slot8 `subtype`: ESP-IDF app partition subtypes (partitions.csv ota_0/ota_1).
enum PartSubtype : uint8_t {
  kSubtypeOta0 = 0x10,
  kSubtypeOta1 = 0x11,
};

// §4.2.3 `failed_phase`: admission, download, verify, switch.
enum FailedPhase : uint8_t {
  kFailedAdmission = 1,
  kFailedDownload = 2,
  kFailedVerify = 3,
  kFailedSwitch = 4,
  kFailedPhaseMax = 4,
};

// §4.2.3 `failed_reason`, in token order.
enum FailedReason : uint8_t {
  kReasonNotAuthorized = 1,
  kReasonAdmissionTimeout = 2,
  kReasonAdmissionInterrupted = 3,
  kReasonGenerationReplaced = 4,
  kReasonJournalWriteFailed = 5,
  kReasonHttpError = 6,
  kReasonShortBody = 7,
  kReasonWriteFailed = 8,
  kReasonInstallTimeout = 9,
  kReasonInterrupted = 10,
  kReasonChecksumMismatch = 11,
  kReasonImageInvalid = 12,
  kReasonReadbackMismatch = 13,
  kReasonNoncanonicalImage = 14,
  kReasonTargetLabelMismatch = 15,
  kReasonIncompatibleTargetProtocol = 16,
  kReasonOtadataChanged = 17,
  kReasonInterruptedBeforeSwitch = 18,
  kReasonSwitchRejected = 19,
  kFailedReasonMax = 19,
};

// §4.2.3 `rollback_reason`, in token order.
enum RollbackReason : uint8_t {
  kRollbackTrialReset = 1,
  kRollbackTrialRejected = 2,
  kRollbackNotConfirmed = 3,
  kRollbackFallbackBoot = 4,
  kRollbackUnspecified = 5,
  kRollbackReasonMax = 5,
};

// §4.2.3 `unresolved_reason`, in token order.
enum UnresolvedReason : uint8_t {
  kUnresJournalDegraded = 1,
  kUnresSwitchAmbiguous = 2,
  kUnresForeignOtadata = 3,
  kUnresIdentityMismatch = 4,
  kUnresSelectionContradiction = 5,
  kUnresUnclassified = 6,
  kUnresolvedReasonMax = 6,
};

// §4.2.3 `reset_reason`, in token order: poweron, ext, sw, panic, int_wdt,
// task_wdt, wdt, deepsleep, brownout, sdio, unknown.
enum ResetReason : uint8_t {
  kResetPoweron = 1,
  kResetUnknown = 11,
  kResetReasonMax = 11,
};

}  // namespace OtaCodes
