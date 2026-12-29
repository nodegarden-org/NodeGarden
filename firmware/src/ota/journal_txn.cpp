// Transaction records after admission. See journal_txn.h.
#include "ota/journal_txn.h"

#include <cstring>

#include "ota/codes.h"
#include "ota/journal_state.h"
#include "ota/sha256.h"

namespace OtaJournal {

namespace {

using OtaProtocol::Parsed;

// §4.2.3 token order (hub/nodegarden/ota/protocol.py TOKENS), codes.h codes.
const char* const kFailedPhase[] = {"admission", "download", "verify", "switch"};
const char* const kFailedReason[] = {
    "not_authorized",    "admission_timeout",  "admission_interrupted", "generation_replaced",
    "journal_write_failed", "http_error",      "short_body",            "write_failed",
    "install_timeout",   "interrupted",        "checksum_mismatch",     "image_invalid",
    "readback_mismatch", "noncanonical_image", "target_label_mismatch", "incompatible_target_protocol",
    "otadata_changed",   "interrupted_before_switch", "switch_rejected"};
const char* const kResetReason[] = {"poweron",  "ext",      "sw",       "panic", "int_wdt", "task_wdt",
                                    "wdt",      "deepsleep", "brownout", "sdio",  "unknown"};
const char* const kRollbackReason[] = {"trial_reset", "trial_rejected", "not_confirmed", "fallback_boot",
                                       "rollback_unspecified"};

int index(Holder k) { return k == Holder::B ? 1 : 0; }

bool zero(const uint8_t* b, size_t n) {
  for (size_t i = 0; i < n; ++i)
    if (b[i] != 0) return false;
  return true;
}

TxnError refuse(Built* out, TxnError e) {
  std::memset(out, 0, sizeof *out);
  return e;
}

// The frozen event of `slot` gets its digest (§4.5.7).
bool freeze(Record* r, int slot, char* text, Parsed& scratch) {
  const size_t n = encodeSlot(*r, slot, text, kEventCap, scratch);
  if (n == 0) return false;
  OtaProtocol::Sha256 h;
  h.update(text, n);
  h.finish(r->slots[slot].payload_sha256);
  return true;
}

// `r` is out->rec: every builder works in the caller's Built, so no Record
// (~700 B) is copied onto the stack inside the MQTT pump.
TxnError finish(Record* r, Built* out) {
  r->record_seq = r->record_seq + 1;  // as the writer sets it
  const Check c = encode(out->rec, out->image);
  if (c != Check::Ok) return refuse(out, TxnError::Encode);
  return TxnError::None;
}

// Slot 3 `failed` (§4.5.7, V14) on `r`: phase admission from
// ADMIT_REQUESTED, download or verify from AUTHORIZED, switch from VERIFIED
// (T05 / T07 before or without a selection). Verify and switch follow a
// complete download: bytes known and equal to the artifact size.
bool setFailed(Record* r, uint8_t phase, uint8_t reason, bool bytes_known, uint32_t bytes,
               const uint8_t boot_id[16]) {
  switch (r->phase) {
    case OtaCodes::kPhaseAdmitRequested:
      if (phase != OtaCodes::kFailedAdmission || !bytes_known || bytes != 0) return false;
      break;
    case OtaCodes::kPhaseAuthorized:
      if (phase != OtaCodes::kFailedDownload && phase != OtaCodes::kFailedVerify) return false;
      break;
    case OtaCodes::kPhaseVerified:
      if (phase != OtaCodes::kFailedSwitch) return false;
      break;
    default: return false;
  }
  if ((phase == OtaCodes::kFailedVerify || phase == OtaCodes::kFailedSwitch) &&
      (!bytes_known || bytes != r->artifact_size))
    return false;
  if (bytes_known && bytes > r->artifact_size) return false;
  if (boot_id == nullptr || zero(boot_id, 16)) return false;
  EventSlot& s = r->slots[2];
  std::memset(&s, 0, sizeof s);
  s.kind = OtaCodes::kKindFailed;
  s.flags = bytes_known ? kSlotBytesKnown : 0;
  s.reason = reason;
  s.aux8 = phase;
  s.aux32 = bytes_known ? bytes : 0;
  std::memcpy(s.event_boot_id, boot_id, 16);
  r->phase = OtaCodes::kPhaseDoneFailed;
  return true;
}

uint8_t runningSlot(const PartSlot& s) { return s.subtype == OtaCodes::kSubtypeOta1 ? 1 : 0; }

// Slot 2 `installed` (§4.5.7: boot = admitting boot) unless present. Only a
// post-boot row on a proven selection creates it (§9.1 rule 1: a durable
// SELECTED, or a SEL witness); from VERIFIED the event set is E1, so it is
// absent there and present from SELECTED on.
bool ensureInstalled(Record* r, char* text, Parsed& scratch) {
  EventSlot& s = r->slots[1];
  if (s.kind == OtaCodes::kKindInstalled) return true;
  if (s.kind != OtaCodes::kKindEmpty) return false;
  s.kind = OtaCodes::kKindInstalled;
  std::memcpy(s.event_boot_id, r->admit_boot_id, 16);
  return freeze(r, 1, text, scratch);
}

void labelText(const uint8_t* raw, size_t n, char* out) {
  std::memcpy(out, raw, n);
  out[n] = '\0';
}

}  // namespace

const char* resetReasonToken(uint8_t code) {
  return code >= 1 && code <= OtaCodes::kResetReasonMax ? kResetReason[code - 1] : nullptr;
}

uint8_t resetReasonCode(const char* token) {
  for (uint8_t i = 0; token != nullptr && i < OtaCodes::kResetReasonMax; ++i)
    if (std::strcmp(token, kResetReason[i]) == 0) return static_cast<uint8_t>(i + 1);
  return OtaCodes::kResetUnknown;
}

const char* rollbackReasonToken(uint8_t code) {
  return code >= 1 && code <= OtaCodes::kRollbackReasonMax ? kRollbackReason[code - 1] : nullptr;
}

const char* destImgStateToken(uint8_t code) {
  switch (code) {
    case OtaCodes::kOtaPendingVerify: return "pending_verify";
    case OtaCodes::kOtaInvalid: return "invalid";
    case OtaCodes::kOtaAborted: return "aborted";
    case OtaCodes::kDestNotIntact: return "not_intact";
  }
  return nullptr;
}

const Record* selectedRecord(const Journal& j) {
  if (j.sel.state != State::Selected || j.sel.holder == Holder::None) return nullptr;
  return &j.key[index(j.sel.holder)].rec;
}

void idText(const char* prefix, const uint8_t* b, size_t n, char* out) {
  static const char kHex[] = "0123456789abcdef";
  size_t k = 0;
  for (; prefix[k] != '\0'; ++k) out[k] = prefix[k];
  for (size_t i = 0; i < n; ++i) {
    out[k++] = kHex[b[i] >> 4];
    out[k++] = kHex[b[i] & 15];
  }
  out[k] = '\0';
}

const char* slotToken(const PartSlot& s) {
  if (s.subtype == OtaCodes::kSubtypeOta0 && s.offset == kOta0Offset) return "ota_0";
  if (s.subtype == OtaCodes::kSubtypeOta1 && s.offset == kOta1Offset) return "ota_1";
  return nullptr;
}

const char* failedReasonToken(uint8_t code) {
  return code >= 1 && code <= OtaCodes::kFailedReasonMax ? kFailedReason[code - 1] : nullptr;
}

const char* failedPhaseToken(uint8_t code) {
  return code >= 1 && code <= OtaCodes::kFailedPhaseMax ? kFailedPhase[code - 1] : nullptr;
}

size_t encodeSlot(const Record& r, int slot, char* out, size_t cap, Parsed& scratch) {
  if (slot < 0 || slot > 2 || r.phase == OtaCodes::kPhaseNone) return 0;
  const EventSlot& s = r.slots[slot];
  char cmd[21], gen[37], adm[37], boot[33], nonce[33];
  idText("cmd_", r.command_id, 8, cmd);
  idText("gen_", r.txn_generation, 16, gen);
  idText("adm_", r.admission_id, 16, adm);
  idText("", s.event_boot_id, 16, boot);
  const bool authorized = r.slots[0].kind == OtaCodes::kKindAccepted && !zero(r.admission_id, 16);
  OtaProtocol::EventHead h = {cmd, gen, r.op_seq, authorized ? adm : nullptr, boot};
  if (slot == 0 && s.kind == OtaCodes::kKindAccepted) {
    idText("", r.admission_nonce, 16, nonce);
    return OtaProtocol::encodeAccepted(h, nonce, out, cap, scratch);
  }
  if (slot == 1 && s.kind == OtaCodes::kKindInstalled) {
    // The binding D1-D7 verified (§4.5.7 installed): destination slot, target
    // labels, artifact hash and canonical length.
    const char* dest = slotToken(r.dest_slot);
    if (dest == nullptr) return 0;
    char ver[33], build[41], art[65];
    std::memcpy(ver, r.target_version, 32);
    ver[32] = '\0';
    std::memcpy(build, r.target_build_hash, 40);
    build[40] = '\0';
    idText("", r.artifact_sha256, 32, art);
    const OtaProtocol::ImageIdentity target = {ver, build, art, r.artifact_size};
    return OtaProtocol::encodeInstalled(h, dest, target, out, cap, scratch);
  }
  if (slot == 2 && s.kind == OtaCodes::kKindFailed) {
    const char* phase = failedPhaseToken(s.aux8);
    const char* reason = failedReasonToken(s.reason);
    if (phase == nullptr || reason == nullptr) return 0;
    return OtaProtocol::encodeFailed(h, phase, reason, (s.flags & kSlotBytesKnown) != 0, s.aux32, out, cap,
                                     scratch);
  }
  if (slot == 2 && (s.kind == OtaCodes::kKindConfirmed || s.kind == OtaCodes::kKindRolledBack)) {
    // §4.5.7: `confirmed` names the target identity, `rolled_back` the
    // recorded source identity (labels, hash and length of the T01 record).
    const bool confirmed = s.kind == OtaCodes::kKindConfirmed;
    char ver[33], build[41], sha[65];
    labelText(confirmed ? r.target_version : r.source_version, 32, ver);
    labelText(confirmed ? r.target_build_hash : r.source_build_hash, 40, build);
    idText("", confirmed ? r.artifact_sha256 : r.source_sha256, 32, sha);
    const OtaProtocol::ImageIdentity id = {ver, build, sha, confirmed ? r.artifact_size : r.source_len};
    if (confirmed) {
      const char* reset = resetReasonToken(s.reset_reason);
      if (reset == nullptr || s.aux8 != OtaCodes::kOtaValid) return 0;
      return OtaProtocol::encodeConfirmed(h, reset, id, out, cap, scratch);
    }
    const char* reason = rollbackReasonToken(s.reason);
    const char* dest = destImgStateToken(s.aux8);
    if (reason == nullptr || dest == nullptr) return 0;
    return OtaProtocol::encodeRolledBack(h, reason, dest, id, out, cap, scratch);
  }
  return 0;  // empty, or not an event of this slot
}

TxnError buildAuthorized(const Journal& j, const uint8_t admission_id[16], char* text, Parsed& scratch,
                         Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  if (cur->phase != OtaCodes::kPhaseAdmitRequested) return refuse(out, TxnError::Phase);
  if (admission_id == nullptr || zero(admission_id, 16)) return refuse(out, TxnError::Event);
  Record& r = out->rec;
  r = *cur;
  r.phase = OtaCodes::kPhaseAuthorized;
  std::memcpy(r.admission_id, admission_id, 16);
  EventSlot& s = r.slots[0];
  std::memset(&s, 0, sizeof s);
  s.kind = OtaCodes::kKindAccepted;
  std::memcpy(s.event_boot_id, r.admit_boot_id, 16);
  if (!freeze(&r, 0, text, scratch)) return refuse(out, TxnError::Event);
  return finish(&r, out);
}

TxnError buildFailed(const Journal& j, uint8_t phase, uint8_t reason, bool bytes_known, uint32_t bytes,
                     const uint8_t boot_id[16], char* text, Parsed& scratch, Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  Record& r = out->rec;
  r = *cur;
  if (!setFailed(&r, phase, reason, bytes_known, bytes, boot_id)) return refuse(out, TxnError::Phase);
  if (!freeze(&r, 2, text, scratch)) return refuse(out, TxnError::Event);
  return finish(&r, out);
}

TxnError buildVerified(const Journal& j, Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  if (cur->phase != OtaCodes::kPhaseAuthorized) return refuse(out, TxnError::Phase);
  Record& r = out->rec;
  r = *cur;
  r.phase = OtaCodes::kPhaseVerified;
  return finish(&r, out);
}

TxnError buildSelected(const Journal& j, char* text, Parsed& scratch, Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  if (cur->phase != OtaCodes::kPhaseVerified) return refuse(out, TxnError::Phase);
  Record& r = out->rec;
  r = *cur;
  r.phase = OtaCodes::kPhaseSelected;
  EventSlot& s = r.slots[1];
  std::memset(&s, 0, sizeof s);
  s.kind = OtaCodes::kKindInstalled;
  std::memcpy(s.event_boot_id, r.admit_boot_id, 16);  // §4.5.7: boot = admitting boot
  if (!freeze(&r, 1, text, scratch)) return refuse(out, TxnError::Event);
  return finish(&r, out);
}

TxnError buildTrial(const Journal& j, const uint8_t boot_id[16], char* text, Parsed& scratch, Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  if (cur->phase != OtaCodes::kPhaseVerified && cur->phase != OtaCodes::kPhaseSelected)
    return refuse(out, TxnError::Phase);
  if (boot_id == nullptr || zero(boot_id, 16) || std::memcmp(boot_id, cur->admit_boot_id, 16) == 0)
    return refuse(out, TxnError::Event);  // the trial boot is a later boot
  Record& r = out->rec;
  r = *cur;
  r.phase = OtaCodes::kPhaseTrial;
  std::memcpy(r.trial_boot_id, boot_id, 16);
  if (!ensureInstalled(&r, text, scratch)) return refuse(out, TxnError::Event);
  return finish(&r, out);
}

TxnError buildConfirmed(const Journal& j, const uint8_t boot_id[16], uint8_t reset_reason, char* text,
                        Parsed& scratch, Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  if (cur->phase != OtaCodes::kPhaseTrial) return refuse(out, TxnError::Phase);
  if (boot_id == nullptr || zero(boot_id, 16) || resetReasonToken(reset_reason) == nullptr)
    return refuse(out, TxnError::Event);
  Record& r = out->rec;
  r = *cur;
  r.phase = OtaCodes::kPhaseConfirmed;
  EventSlot& s = r.slots[2];
  std::memset(&s, 0, sizeof s);
  s.kind = OtaCodes::kKindConfirmed;
  s.aux8 = OtaCodes::kOtaValid;  // as observed (T09 / R-P3)
  s.reset_reason = reset_reason;
  std::memcpy(s.event_boot_id, boot_id, 16);
  if (!freeze(&r, 2, text, scratch)) return refuse(out, TxnError::Event);
  return finish(&r, out);
}

TxnError buildRolledBack(const Journal& j, uint8_t reason, uint8_t dest_img_state, const uint8_t boot_id[16],
                         char* text, Parsed& scratch, Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  if (cur->phase != OtaCodes::kPhaseVerified && cur->phase != OtaCodes::kPhaseSelected &&
      cur->phase != OtaCodes::kPhaseTrial)
    return refuse(out, TxnError::Phase);
  if (boot_id == nullptr || zero(boot_id, 16) || rollbackReasonToken(reason) == nullptr ||
      destImgStateToken(dest_img_state) == nullptr)
    return refuse(out, TxnError::Event);
  Record& r = out->rec;
  r = *cur;
  r.phase = OtaCodes::kPhaseDoneRolledBack;
  if (!ensureInstalled(&r, text, scratch)) return refuse(out, TxnError::Event);
  EventSlot& s = r.slots[2];
  std::memset(&s, 0, sizeof s);
  s.kind = OtaCodes::kKindRolledBack;
  s.reason = reason;
  s.aux8 = dest_img_state;
  std::memcpy(s.event_boot_id, boot_id, 16);
  if (!freeze(&r, 2, text, scratch)) return refuse(out, TxnError::Event);
  return finish(&r, out);
}

TxnError buildUnresolved(const Journal& j, uint8_t reason, Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  if (cur->phase < OtaCodes::kPhaseAdmitRequested || cur->phase > OtaCodes::kPhaseTrial)
    return refuse(out, TxnError::Phase);  // terminal / UNRESOLVED: only R-D1 (buildDegraded)
  if (reason < 1 || reason > OtaCodes::kUnresolvedReasonMax) return refuse(out, TxnError::Event);
  Record& r = out->rec;
  r = *cur;
  r.entry_phase = r.phase;
  r.phase = OtaCodes::kPhaseUnresolved;
  r.unres_reason = reason;
  return finish(&r, out);
}

TxnError buildRetired(const Journal& j, uint8_t final_mask, uint8_t protocol_mask, Built* out) {
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  uint8_t outcome;
  switch (cur->phase) {
    case OtaCodes::kPhaseConfirmed: outcome = OtaCodes::kOutcomeConfirmed; break;
    case OtaCodes::kPhaseDoneFailed: outcome = OtaCodes::kOutcomeFailed; break;
    case OtaCodes::kPhaseDoneRolledBack: outcome = OtaCodes::kOutcomeRolledBack; break;
    default: return refuse(out, TxnError::Phase);  // UNRESOLVED: only a baseline (§7.6)
  }
  uint8_t present = 0;
  for (int i = 0; i < 3; ++i)
    if (cur->slots[i].kind != OtaCodes::kKindEmpty) present = static_cast<uint8_t>(present | 1u << i);
  if ((final_mask & present) != present) return refuse(out, TxnError::Nothing);  // §7.6: every present slot final
  Record& r = out->rec;
  std::memset(&r, 0, sizeof r);
  r.record_seq = cur->record_seq;
  r.life_flags = cur->life_flags;
  if ((protocol_mask & present) != 0) r.life_flags = static_cast<uint16_t>(r.life_flags | kLifeProtocolError);
  std::memcpy(r.assoc_generation, cur->assoc_generation, 16);
  r.assoc_ordinal = cur->assoc_ordinal;
  r.assoc_grant_rev = cur->assoc_grant_rev;
  std::memcpy(r.baseline_id, cur->baseline_id, 16);
  r.baseline_floor = cur->baseline_floor;
  std::memcpy(r.fence_generation, cur->fence_generation, 16);
  r.fence_ordinal = cur->fence_ordinal;
  r.hw_op_seq = cur->hw_op_seq;
  // Tombstone: outcome = the slot 3 kind, its reason.
  std::memcpy(r.last_command_id, cur->command_id, 8);
  r.last_op_seq = cur->op_seq;
  r.last_outcome = outcome;
  r.last_reason = outcome == OtaCodes::kOutcomeConfirmed ? 0 : cur->slots[2].reason;
  // The identity the outcome implies: the target for confirmed, the source
  // otherwise.
  if (outcome == OtaCodes::kOutcomeConfirmed) {
    std::memcpy(r.last_running_sha256, cur->artifact_sha256, 32);
    r.last_running_len = cur->artifact_size;
    r.last_running_slot = runningSlot(cur->dest_slot);
  } else {
    std::memcpy(r.last_running_sha256, cur->source_sha256, 32);
    r.last_running_len = cur->source_len;
    r.last_running_slot = runningSlot(cur->source_slot);
  }
  return finish(&r, out);
}

TxnError buildAssociation(const Journal& j, const uint8_t g[16], uint32_t o, uint32_t grant_rev,
                          const uint8_t boot_id[16], const ExecProgress* progress, char* text, Parsed& scratch,
                          Built* out, Fence* fence) {
  *fence = Fence::None;
  const Record* cur = selectedRecord(j);
  if (cur == nullptr) return refuse(out, TxnError::NotSelected);
  if (cur->phase == OtaCodes::kPhaseUnresolved) return refuse(out, TxnError::Phase);  // §5.4: RAM only
  if (g == nullptr || zero(g, 16) || o == 0) return refuse(out, TxnError::Nothing);
  Record& r = out->rec;
  r = *cur;
  const uint16_t fences = kLifeFenceRegression | kLifeFenceConflict;
  if (o > cur->assoc_ordinal) {
    std::memcpy(r.assoc_generation, g, 16);
    r.assoc_ordinal = o;
    r.assoc_grant_rev = grant_rev;
    r.life_flags = static_cast<uint16_t>(r.life_flags & ~fences);  // cleared by a strictly higher ordinal
    std::memset(r.fence_generation, 0, 16);
    r.fence_ordinal = 0;
    // §5.4: only the rows before the switch end the transaction.
    if (r.phase == OtaCodes::kPhaseAdmitRequested) {
      if (!setFailed(&r, OtaCodes::kFailedAdmission, OtaCodes::kReasonGenerationReplaced, true, 0, boot_id))
        return refuse(out, TxnError::Phase);
      if (!freeze(&r, 2, text, scratch)) return refuse(out, TxnError::Event);
    } else if (r.phase == OtaCodes::kPhaseAuthorized) {
      // The executor stopped at a block boundary: its exact position; with
      // no executor nothing was written (download, bytes 0).
      const uint8_t phase =
          progress != nullptr ? progress->phase : static_cast<uint8_t>(OtaCodes::kFailedDownload);
      const bool known = progress != nullptr ? progress->bytes_known : true;
      const uint32_t bytes = progress != nullptr ? progress->bytes : 0;
      if (!setFailed(&r, phase, OtaCodes::kReasonGenerationReplaced, known, bytes, boot_id))
        return refuse(out, TxnError::Phase);
      if (!freeze(&r, 2, text, scratch)) return refuse(out, TxnError::Event);
    } else if (r.phase == OtaCodes::kPhaseVerified) {
      // §5.4 row 3 only while set_boot is known not to have been called
      // (the switch mutex); otherwise recovery decides (R-V1 / R-V2).
      if (progress == nullptr || !progress->unswitched) return refuse(out, TxnError::Phase);
      if (!setFailed(&r, OtaCodes::kFailedSwitch, OtaCodes::kReasonGenerationReplaced, true, r.artifact_size,
                     boot_id))
        return refuse(out, TxnError::Phase);
      if (!freeze(&r, 2, text, scratch)) return refuse(out, TxnError::Event);
    }
    return finish(&r, out);
  }
  if ((cur->life_flags & fences) != 0) return refuse(out, TxnError::Nothing);  // written once
  if (o == cur->assoc_ordinal && std::memcmp(g, cur->assoc_generation, 16) == 0)
    return refuse(out, TxnError::Nothing);
  *fence = o == cur->assoc_ordinal ? Fence::Conflict : Fence::Regression;
  r.life_flags = static_cast<uint16_t>(r.life_flags | (*fence == Fence::Conflict ? kLifeFenceConflict
                                                                                  : kLifeFenceRegression));
  std::memcpy(r.fence_generation, g, 16);
  r.fence_ordinal = o;
  return finish(&r, out);
}

TxnError buildDegraded(const Journal& j, Built* out) {
  if (j.sel.state != State::Degraded || j.sel.next != Next::RD1 || j.sel.holder == Holder::None ||
      j.sel.holder == Holder::Both)
    return refuse(out, TxnError::NotSelected);
  Record& r = out->rec;
  r = j.key[index(j.sel.holder)].rec;
  if (r.phase == OtaCodes::kPhaseNone || r.phase == OtaCodes::kPhaseUnresolved) return refuse(out, TxnError::Phase);
  r.entry_phase = r.phase;
  r.phase = OtaCodes::kPhaseUnresolved;
  r.unres_reason = OtaCodes::kUnresJournalDegraded;
  return finish(&r, out);
}

TxnResult persistTxn(JournalStore& port, Journal* j, const Built& b, bool degraded) {
  TxnResult t;
  t.write = degraded ? writeDegradedUnresolved(port, j, b.rec) : writeTransition(port, j, b.rec);
  switch (t.write.outcome) {
    case Durability::Durable: {
      const Holder k = t.write.target;
      const bool ok = !j->blocked && (k == Holder::A || k == Holder::B) && j->sel.state == State::Selected &&
                      j->sel.holder == k && j->key[index(k)].cls == KeyClass::Valid1 &&
                      j->key[index(k)].len == kRecordSize &&
                      std::memcmp(j->key[index(k)].blob, b.image, kRecordSize) == 0;
      if (ok) {
        t.progress = TxnProgress::Durable;
      } else {
        j->blocked = true;  // fail closed (§7.3: anything else is not DURABLE)
        t.progress = TxnProgress::Invariant;
      }
      return t;
    }
    case Durability::DefiniteNotWritten:
      t.progress = t.write.basis == Basis::W5 ? TxnProgress::NotWritten : TxnProgress::Refused;
      return t;
    case Durability::Uncertain: t.progress = TxnProgress::Uncertain; return t;
  }
  t.progress = TxnProgress::Uncertain;
  return t;
}

const char* txnErrorName(TxnError e) {
  switch (e) {
    case TxnError::None: return "none";
    case TxnError::NotSelected: return "not_selected";
    case TxnError::Phase: return "phase";
    case TxnError::Event: return "event";
    case TxnError::Encode: return "encode";
    case TxnError::Nothing: return "nothing";
  }
  return "?";
}

const char* txnProgressName(TxnProgress p) {
  switch (p) {
    case TxnProgress::Durable: return "durable";
    case TxnProgress::NotWritten: return "not_written";
    case TxnProgress::Uncertain: return "uncertain";
    case TxnProgress::Invariant: return "invariant";
    case TxnProgress::Refused: return "refused";
  }
  return "?";
}

}  // namespace OtaJournal
