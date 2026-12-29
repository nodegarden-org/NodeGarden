// Post-boot recovery and trial validation. See post_boot.h.
#include "ota/post_boot.h"

#include <cstring>

#include "ota/codes.h"
#include "ota/ota_switch.h"

namespace OtaPostBoot {

using OtaJournal::OtadataEvidence;
using OtaJournal::Record;
using OtaJournal::RunningEvidence;

namespace {

uint8_t slotIndex(const OtaJournal::PartSlot& s) {
  return s.subtype == OtaCodes::kSubtypeOta1 ? OtaJournal::kRunningOta1 : OtaJournal::kRunningOta0;
}

bool runs(const RunningEvidence& run, const OtaJournal::PartSlot& slot, const uint8_t sha[32], uint32_t len) {
  return run.slot == slotIndex(slot) && run.identity_known && run.len == len && std::memcmp(run.sha256, sha, 32) == 0;
}

// A NUL-terminated label equal to a NUL-padded record label.
bool sameLabel(const char* s, const uint8_t* raw, size_t n) {
  if (s == nullptr) return false;
  const size_t len = std::strlen(s);
  if (len == 0 || len > n || std::memcmp(s, raw, len) != 0) return false;
  for (size_t i = len; i < n; ++i)
    if (raw[i] != 0) return false;
  return true;
}

Decision make(Row row, Write w) {
  Decision d;
  std::memset(&d, 0, sizeof d);
  d.row = row;
  d.write = w;
  d.needs_boot = w == Write::Failed || w == Write::Trial || w == Write::Confirmed || w == Write::RolledBack;
  return d;
}

Decision unresolved(Row row, uint8_t reason) {
  Decision d = make(row, Write::Unresolved);
  d.unres_reason = reason;
  return d;
}

Decision rolledBack(Row row, uint8_t reason, uint8_t dest) {
  Decision d = make(row, Write::RolledBack);
  d.rollback_reason = reason;
  d.dest_img_state = dest;
  return d;
}

}  // namespace

Decision decide(const Record& r, const RunningEvidence& run, const OtadataEvidence& otadata) {
  const uint8_t phase = r.phase;
  if (phase != OtaCodes::kPhaseVerified && phase != OtaCodes::kPhaseSelected && phase != OtaCodes::kPhaseTrial)
    return make(Row::None, Write::None);
  // R-U: without the raw otadata or H(R) nothing is known; no write this boot.
  if (!otadata.read_ok || !run.identity_known) return make(Row::RU, Write::None);
  const OtaSwitch::Verdict v = OtaSwitch::classify(r, otadata);
  const bool verified = phase == OtaCodes::kPhaseVerified;
  const bool trial = phase == OtaCodes::kPhaseTrial;
  if (v.cls == OtaSwitch::Class::Foreign) return unresolved(Row::RF, OtaCodes::kUnresForeignOtadata);
  if (verified && v.cls == OtaSwitch::Class::Ambig) return unresolved(Row::RV1, OtaCodes::kUnresSwitchAmbiguous);
  if (verified && v.cls == OtaSwitch::Class::NoSel) return make(Row::RV2, Write::Failed);
  if (!verified && v.cls == OtaSwitch::Class::NoSel)
    return unresolved(Row::RS1, OtaCodes::kUnresSelectionContradiction);
  // "same": VERIFIED + SEL, or SELECTED / TRIAL + SEL or AMBIG.
  const bool same = v.cls == OtaSwitch::Class::Sel || (!verified && v.cls == OtaSwitch::Class::Ambig);
  if (!same) return unresolved(Row::RZ, OtaCodes::kUnresUnclassified);
  const bool sOk = runs(run, r.source_slot, r.source_sha256, r.source_len);
  const bool dOk = runs(run, r.dest_slot, r.artifact_sha256, r.artifact_size);
  if (!sOk && !dOk) return unresolved(Row::RP1, OtaCodes::kUnresIdentityMismatch);
  // dest_obs: the state of the intact pred_seq entry, else not_intact.
  const int ps = (r.snap_flags & OtaJournal::kSnapPredSector) != 0 ? 1 : 0;
  const OtaJournal::OtadataEntry p = OtaJournal::decodeOtadataEntry(otadata.entry[ps]);
  const uint8_t dest = p.intact ? p.state : static_cast<uint8_t>(OtaCodes::kDestNotIntact);
  if (dOk && dest == OtaCodes::kOtaPendingVerify && !trial) return make(Row::RP2, Write::Trial);
  if (dOk && dest == OtaCodes::kOtaValid && trial && run.img_state == OtaCodes::kOtaValid)
    return make(Row::RP3, Write::Confirmed);
  if (sOk && dest == OtaCodes::kOtaAborted)
    return rolledBack(Row::RP4, trial ? OtaCodes::kRollbackTrialReset : OtaCodes::kRollbackNotConfirmed, dest);
  if (sOk && dest == OtaCodes::kOtaInvalid)
    return rolledBack(Row::RP5, trial ? OtaCodes::kRollbackTrialRejected : OtaCodes::kRollbackUnspecified, dest);
  if (sOk && dest == OtaCodes::kOtaPendingVerify && !trial)
    return rolledBack(Row::RP6, OtaCodes::kRollbackFallbackBoot, dest);
  if (sOk && dest == OtaCodes::kDestNotIntact && !verified)
    return rolledBack(Row::RP7, OtaCodes::kRollbackUnspecified, dest);
  return unresolved(Row::RP8, OtaCodes::kUnresSelectionContradiction);
}

Guard confirmGuards(const Record& r, const uint8_t boot_id[16], const RunningEvidence& run,
                    const OtadataEvidence& otadata, const char* fw_version, const char* fw_build_hash) {
  if (r.phase != OtaCodes::kPhaseTrial) return Guard::Phase;
  if (boot_id == nullptr || std::memcmp(r.trial_boot_id, boot_id, 16) != 0) return Guard::Boot;
  // Each guard below fails only on evidence that was read; unread evidence
  // is remembered and reported only if nothing failed.
  bool unread = false;
  if (run.slot == OtaJournal::kRunningSlotUnknown) unread = true;
  else if (run.slot != slotIndex(r.dest_slot)) return Guard::Slot;
  if (!run.identity_known) unread = true;
  else if (!runs(run, r.dest_slot, r.artifact_sha256, r.artifact_size) && run.slot == slotIndex(r.dest_slot))
    return Guard::Identity;
  if (!sameLabel(fw_version, r.target_version, sizeof r.target_version) ||
      !sameLabel(fw_build_hash, r.target_build_hash, sizeof r.target_build_hash))
    return Guard::Labels;
  if (run.img_state == OtaCodes::kImgError || run.img_state == OtaCodes::kImgNoEntry) unread = true;
  else if (run.img_state != OtaCodes::kOtaPendingVerify) return Guard::State;
  if (!otadata.read_ok) {
    unread = true;
  } else {
    const OtaSwitch::Verdict v = OtaSwitch::classify(r, otadata);
    if (v.cls != OtaSwitch::Class::Sel || v.state != OtaCodes::kOtaPendingVerify) return Guard::Otadata;
  }
  return unread ? Guard::Unavailable : Guard::Ok;
}

bool confirmObserved(const Record& r, const RunningEvidence& run, const OtadataEvidence& otadata) {
  if (run.img_state != OtaCodes::kOtaValid) return false;
  if (!runs(run, r.dest_slot, r.artifact_sha256, r.artifact_size)) return false;
  const OtaSwitch::Verdict v = OtaSwitch::classify(r, otadata);
  return v.cls == OtaSwitch::Class::Sel && v.state == OtaCodes::kOtaValid;
}

bool rollbackTargetsRunning(const RunningEvidence& run, const OtadataEvidence& otadata) {
  if (run.img_state != OtaCodes::kOtaPendingVerify || run.slot == OtaJournal::kRunningSlotUnknown) return false;
  const OtaJournal::OtadataActive a = OtaJournal::activeOtadata(otadata);
  return a.present && a.slot == run.slot && a.state == OtaCodes::kOtaPendingVerify;
}

bool alternateDistinct(const RunningEvidence& run, const OtadataEvidence& otadata) {
  if (!otadata.read_ok || run.slot == OtaJournal::kRunningSlotUnknown) return false;
  const OtaJournal::OtadataActive a = OtaJournal::activeOtadata(otadata);
  if (!a.present) return false;
  const OtaJournal::OtadataEntry o = OtaJournal::decodeOtadataEntry(otadata.entry[a.sector == 0 ? 1 : 0]);
  if (!o.intact || o.state == OtaCodes::kOtaInvalid || o.state == OtaCodes::kOtaAborted) return false;
  // uint32 arithmetic as in pinned IDF (activeOtadata).
  return static_cast<uint8_t>((o.seq - 1u) % 2u) != run.slot;
}

Supervision supervision(const RunningEvidence& run, const OtadataEvidence& otadata) {
  const bool known = otadata.read_ok && run.slot != OtaJournal::kRunningSlotUnknown;
  if (run.img_state == OtaCodes::kOtaPendingVerify) return Supervision::Pending;
  if (known) {
    const OtaJournal::OtadataActive a = OtaJournal::activeOtadata(otadata);
    if (a.present && a.slot == run.slot && a.state == OtaCodes::kOtaPendingVerify) return Supervision::Pending;
  }
  // Not pending needs a positive witness from both sides: the API read a
  // state for the running slot (not error, not no_entry), and the raw
  // sectors hold a selectable entry for the running slot (the newest one)
  // that is not pending. Unread, erased or entry-less otadata establishes
  // nothing.
  if (!known || run.img_state == OtaCodes::kImgError || run.img_state == OtaCodes::kImgNoEntry)
    return Supervision::Unknown;
  bool own = false;
  OtaJournal::OtadataEntry mine;
  std::memset(&mine, 0, sizeof mine);
  for (int i = 0; i < 2; ++i) {
    const OtaJournal::OtadataEntry e = OtaJournal::decodeOtadataEntry(otadata.entry[i]);
    if (!e.intact || e.state == OtaCodes::kOtaInvalid || e.state == OtaCodes::kOtaAborted) continue;
    if (static_cast<uint8_t>((e.seq - 1u) % 2u) != run.slot || (own && e.seq < mine.seq)) continue;
    own = true;
    mine = e;
  }
  if (!own) return Supervision::Unknown;
  return mine.state == OtaCodes::kOtaPendingVerify ? Supervision::Pending : Supervision::NotPending;
}

Rollback rollbackCheck(const RunningEvidence& run, const OtadataEvidence& otadata) {
  switch (supervision(run, otadata)) {
    case Supervision::Unknown: return Rollback::Unavailable;
    case Supervision::NotPending: return Rollback::NotPending;
    case Supervision::Pending: break;
  }
  // The API state is read again here: the pinned call checks it too.
  if (run.img_state == OtaCodes::kImgError || run.img_state == OtaCodes::kImgNoEntry) return Rollback::Unavailable;
  return rollbackTargetsRunning(run, otadata) && alternateDistinct(run, otadata) ? Rollback::Safe
                                                                                  : Rollback::Unsafe;
}

const char* rowName(Row r) {
  switch (r) {
    case Row::None: return "none";
    case Row::RU: return "R-U";
    case Row::RF: return "R-F";
    case Row::RV1: return "R-V1";
    case Row::RV2: return "R-V2";
    case Row::RS1: return "R-S1";
    case Row::RP1: return "R-P1";
    case Row::RP2: return "R-P2";
    case Row::RP3: return "R-P3";
    case Row::RP4: return "R-P4";
    case Row::RP5: return "R-P5";
    case Row::RP6: return "R-P6";
    case Row::RP7: return "R-P7";
    case Row::RP8: return "R-P8";
    case Row::RZ: return "R-Z";
  }
  return "?";
}

const char* guardName(Guard g) {
  switch (g) {
    case Guard::Ok: return "ok";
    case Guard::Phase: return "phase";
    case Guard::Boot: return "boot";
    case Guard::Slot: return "slot";
    case Guard::Identity: return "identity";
    case Guard::Labels: return "labels";
    case Guard::State: return "state";
    case Guard::Otadata: return "otadata";
    case Guard::Unavailable: return "evidence_unavailable";
  }
  return "?";
}

}  // namespace OtaPostBoot
