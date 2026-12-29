// Operation and baseline authorization (F1-B2C-B1). See journal_authorize.h.
#include "ota/journal_authorize.h"

#include <cstring>

#include "ota/codes.h"

namespace OtaJournal {

namespace {

// §7.7 runtime filter: F = free_entries - 126 >= 104.
const uint32_t kNvsReservedEntries = 126;
const uint32_t kNvsAdmitEntries = 104;
const uint8_t kOtaV1 = 1;

bool eq(const uint8_t* a, const uint8_t* b, size_t n) { return std::memcmp(a, b, n) == 0; }

uint32_t le32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | static_cast<uint32_t>(p[1]) << 8 | static_cast<uint32_t>(p[2]) << 16 |
         static_cast<uint32_t>(p[3]) << 24;
}

// esp_rom_crc32_le(UINT32_MAX, buf, len) (B-3; firmware/scripts/otadata.py
// seq_crc): reflected 0xEDB88320, register 0 on entry, final xor.
uint32_t romCrc32Le(const uint8_t* buf, size_t len) {
  uint32_t c = 0;
  for (size_t i = 0; i < len; ++i) {
    c ^= buf[i];
    for (int k = 0; k < 8; ++k) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
  }
  return ~c;
}

// esp_ota_img_states_t -> OtaCodes::OtadataState.
uint8_t otadataState(uint32_t raw) {
  switch (raw) {
    case 0: return OtaCodes::kOtaNew;
    case 1: return OtaCodes::kOtaPendingVerify;
    case 2: return OtaCodes::kOtaValid;
    case 3: return OtaCodes::kOtaInvalid;
    case 4: return OtaCodes::kOtaAborted;
    case 0xFFFFFFFFu: return OtaCodes::kOtaUndefined;
    default: return OtaCodes::kOtaOther;
  }
}

bool selectable(const OtadataEntry& e) {
  return e.intact && e.state != OtaCodes::kOtaInvalid && e.state != OtaCodes::kOtaAborted;
}

// The selected record, or null (as journal_state.cpp; deriveState has
// already refused a selection without a VALID1 holder as Via::Invariant).
const Record* held(const Journal& j) {
  switch (j.sel.holder) {
    case Holder::A:
    case Holder::Both: return j.key[0].cls == KeyClass::Valid1 ? &j.key[0].rec : nullptr;
    case Holder::B: return j.key[1].cls == KeyClass::Valid1 ? &j.key[1].rec : nullptr;
    case Holder::None: break;
  }
  return nullptr;
}

// C-3: both keys VALID1 with init_incomplete.
bool twoI1(const Journal& j) {
  for (int k = 0; k < 2; ++k) {
    if (j.key[k].cls != KeyClass::Valid1 || (j.key[k].rec.life_flags & kLifeInitIncomplete) == 0) return false;
  }
  return true;
}

bool sameConnection(const Connection& c, const uint8_t boot_id[16], uint32_t conn_seq, const uint8_t nonce[16]) {
  return eq(c.boot_id, boot_id, 16) && c.conn_seq == conn_seq && eq(c.session_nonce, nonce, 16);
}

// The grant applied in this connection, with execution authority.
bool currentActiveGrant(const Session& s) {
  const AppliedGrant& g = s.grant;
  return g.applied && sameConnection(s.conn, g.boot_id, g.conn_seq, g.session_nonce) &&
         g.registration == Registration::Active && g.authority == Authority::Ok;
}

// Every present slot of `rec` has a final receipt this boot (§5.5.3).
bool receiptsFinal(const Record* rec, const FinalReceipts& rc) {
  if (rec == nullptr) return true;
  uint8_t present = 0;
  for (int i = 0; i < 3; ++i) {
    if (rec->slots[i].kind != OtaCodes::kKindEmpty) present = static_cast<uint8_t>(present | (1u << i));
  }
  if (present == 0) return true;
  return eq(rc.command_id, rec->command_id, 8) && (rc.final_mask & present) == present;
}

Authorization result(Action a, Refusal r, const DerivedState& d) {
  Authorization out;
  out.action = a;
  out.reason = r;
  out.state = d.state;
  out.via = d.via;
  return out;
}

// Via::Invariant, then blocked. True when `*out` is decided.
bool common(const Journal& j, const DerivedState& d, Authorization* out) {
  if (d.via == Via::Invariant) {
    *out = result(Action::Ignore, Refusal::Invariant, d);
    return true;
  }
  if (j.blocked) {
    *out = result(Action::Ignore, Refusal::Blocked, d);
    return true;
  }
  return false;
}

// §5.5.1 / §8.1 T13-T14: which baseline may leave the state, independently
// of DerivedState::resolution. Refusal::None with *kind set, or why not.
Refusal baselineFor(const Journal& j, const DerivedState& d, BaselineKind* kind) {
  switch (d.state) {
    case JournalState::Absent:
    case JournalState::ExternalChange:
    case JournalState::Unresolved:
    case JournalState::Exhausted: *kind = BaselineKind::Automatic; return Refusal::None;
    case JournalState::Degraded:
      // Only an idle or UNRESOLVED survivor (R-D2); another transaction
      // needs R-D1 first.
      if (j.sel.next != Next::AwaitBaseline) return Refusal::NotBaselineState;
      *kind = BaselineKind::Automatic;
      return Refusal::None;
    case JournalState::Inconsistent:
      if (twoI1(j)) return Refusal::UsbOnly;
      *kind = BaselineKind::Operator;
      return Refusal::None;
    case JournalState::Corrupt:
    case JournalState::Conflict:
    case JournalState::ProtocolError: *kind = BaselineKind::Operator; return Refusal::None;
    case JournalState::Idle:
    case JournalState::Active:
    case JournalState::Initializing:
    case JournalState::Unreadable:
    case JournalState::ReadError: break;
  }
  return Refusal::NotBaselineState;
}

}  // namespace

OtadataEntry decodeOtadataEntry(const uint8_t raw[32]) {
  OtadataEntry e;
  e.blank = true;
  for (int i = 0; i < 32; ++i) e.blank = e.blank && raw[i] == 0xFF;
  const uint32_t seq = le32(raw);
  e.intact = seq != 0xFFFFFFFFu && le32(raw + 28) == romCrc32Le(raw, 4);
  e.seq = e.intact ? seq : 0;
  e.state = e.intact ? otadataState(le32(raw + 24)) : 0;
  return e;
}

OtadataActive activeOtadata(const OtadataEvidence& o) {
  OtadataActive a;
  std::memset(&a, 0, sizeof a);
  a.slot = kRunningSlotUnknown;
  if (!o.read_ok) return a;
  const OtadataEntry e0 = decodeOtadataEntry(o.entry[0]);
  const OtadataEntry e1 = decodeOtadataEntry(o.entry[1]);
  const OtadataEntry* pick = nullptr;
  if (selectable(e0) && (!selectable(e1) || e0.seq >= e1.seq)) {
    pick = &e0;
  } else if (selectable(e1)) {
    pick = &e1;
    a.sector = 1;
  }
  if (pick == nullptr) return a;
  a.present = true;
  a.seq = pick->seq;
  a.state = pick->state;
  // uint32 arithmetic as in pinned IDF: an intact seq 0 selects ota_1.
  a.slot = static_cast<uint8_t>((pick->seq - 1u) % 2u);
  return a;
}

bool authorizesWrite(const Authorization& a) {
  return a.action == Action::AdmitT01 || a.action == Action::BaselineI1 || a.action == Action::CompleteI2;
}

Authorization authorizeOta(const Journal& j, const NodeEvidence& ev, const Session& s, const OtaRequest& r) {
  const DerivedState d = deriveState(j, ev.running);
  Authorization out;
  if (common(j, d, &out)) return out;

  // Step 2 (§5.9, §5.3): GRANTED in this connection with ota_v 1, active /
  // ok, the grant equal to the record's association (the §5.3 "nothing"
  // row: no fence and no adoption pending), no fence recorded, and the
  // operation in that generation. Otherwise ignored without a reply, a
  // duplicate of the active transaction included (C-5).
  const Record* rec = held(j);
  if (!currentActiveGrant(s) || s.grant.ota_v != kOtaV1 || rec == nullptr ||
      (rec->life_flags & (kLifeFenceRegression | kLifeFenceConflict)) != 0 ||
      s.grant.ordinal != rec->assoc_ordinal || !eq(s.grant.generation, rec->assoc_generation, 16) ||
      !eq(r.node_generation, rec->assoc_generation, 16))
    return result(Action::Ignore, Refusal::NotGranted, d);

  // Step 4: the active transaction's command_id.
  if (rec->phase != OtaCodes::kPhaseNone && eq(r.command_id, rec->command_id, 8)) {
    if (eq(r.fingerprint, rec->fingerprint, 32)) return result(Action::Replay, Refusal::None, d);
    return result(Action::Reject, Refusal::FingerprintConflict, d);
  }
  // Step 5.
  if (r.op_seq <= rec->hw_op_seq) return result(Action::Reject, Refusal::StaleOperation, d);
  // Step 6 (C-4: an unobserved running slot is not ready; an uncomputed
  // identity is refused at step 9).
  if (d.state != JournalState::Idle) {
    return result(Action::Reject, rec->phase != OtaCodes::kPhaseNone ? Refusal::OtaInProgress : Refusal::JournalNotReady,
                  d);
  }
  if ((d.external & kExtSlotUnknown) != 0) return result(Action::Reject, Refusal::JournalNotReady, d);

  // Step 7.
  const Platform& p = ev.platform;
  if (p.firmware_target == nullptr || std::memchr(r.firmware_target, '\0', sizeof r.firmware_target) == nullptr ||
      std::strcmp(r.firmware_target, p.firmware_target) != 0)
    return result(Action::Reject, Refusal::TargetMismatch, d);
  if (r.size > p.inactive_slot_size) return result(Action::Reject, Refusal::ImageTooLarge, d);
  if (!eq(r.url_artifact, r.artifact_sha256, 32)) return result(Action::Reject, Refusal::UrlInvalid, d);
  if (ev.running.img_state != OtaCodes::kOtaValid) return result(Action::Reject, Refusal::RunningImageUnconfirmed, d);
  if (p.executor == Executor::Absent) return result(Action::Reject, Refusal::ExecutorAbsent, d);

  // Step 8: identity equality only; labels never qualify.
  if (ev.running.identity_known && ev.running.len == r.size && eq(ev.running.sha256, r.artifact_sha256, 32))
    return result(Action::AlreadyCurrent, Refusal::None, d);

  // Step 9.
  if (p.nvs_free_entries < kNvsReservedEntries + kNvsAdmitEntries)
    return result(Action::Reject, Refusal::StorageInsufficient, d);
  if (rec->record_seq > kRecordSeqReserve) return result(Action::Reject, Refusal::RecordSeqReserve, d);
  if (p.rng != Rng::RfBacked) return result(Action::Reject, Refusal::RngUnavailable, d);
  if (!ev.running.identity_known) return result(Action::Reject, Refusal::IdentityUnavailable, d);
  const OtadataActive a = activeOtadata(ev.otadata);
  if (!a.present || a.state != OtaCodes::kOtaValid || a.slot != ev.running.slot || a.seq > kOtadataSeqMax)
    return result(Action::Reject, Refusal::OtadataPrecondition, d);

  // Every step held, so this is idle with complete matching evidence; the
  // evaluator's permit must agree.
  if (!d.permits_operation) return result(Action::Reject, Refusal::JournalNotReady, d);
  return result(Action::AdmitT01, Refusal::None, d);
}

Authorization authorizeBaseline(const Journal& j, const NodeEvidence& ev, const Session& s,
                                const BaselineRequest& b) {
  const DerivedState d = deriveState(j, ev.running);
  Authorization out;
  if (common(j, d, &out)) return out;

  // A decision for another connection is ignored (§4.5.11).
  if (!eq(b.node_id, s.conn.node_id, 3) || !sameConnection(s.conn, b.boot_id, b.conn_seq, b.session_nonce))
    return result(Action::Ignore, Refusal::SessionMismatch, d);

  // §4.5.3: a held baseline_id writes nothing, except that a replay of the
  // held I1's decision completes I2. Any VALID1 copy counts as holding it.
  const Record* rec = held(j);
  if (d.state == JournalState::Initializing && rec != nullptr && eq(rec->baseline_id, b.baseline_id, 16))
    return result(Action::CompleteI2, Refusal::None, d);
  for (int k = 0; k < 2; ++k) {
    if (j.key[k].cls == KeyClass::Valid1 && eq(j.key[k].rec.baseline_id, b.baseline_id, 16))
      return result(Action::Ignore, Refusal::BaselineHeld, d);
  }

  // §5.5.3, in contract order.
  if (!currentActiveGrant(s) || s.grant.grant_rev != b.grant_rev || s.grant.ordinal != b.generation_ordinal ||
      !eq(s.grant.generation, b.node_generation, 16))
    return result(Action::Ignore, Refusal::GrantMismatch, d);
  if (rec != nullptr && (rec->assoc_ordinal > b.generation_ordinal ||
                         (rec->assoc_ordinal == b.generation_ordinal && !eq(rec->assoc_generation, b.node_generation, 16))))
    return result(Action::Ignore, Refusal::AssociationLower, d);
  if (d.state != b.expect_journal) return result(Action::Ignore, Refusal::JournalMismatch, d);
  BaselineKind kind = BaselineKind::Automatic;
  const Refusal why = baselineFor(j, d, &kind);
  if (why != Refusal::None) return result(Action::Ignore, why, d);
  if (kind != b.kind) return result(Action::Ignore, Refusal::KindMismatch, d);

  const RunningEvidence& run = ev.running;
  const bool slotKnown = run.slot == kRunningOta0 || run.slot == kRunningOta1;
  if ((slotKnown && run.slot != b.expect_slot) ||
      (run.identity_known && (run.len != b.expect_image_len || !eq(run.sha256, b.expect_app_sha256, 32))))
    return result(Action::Ignore, Refusal::RunningMismatch, d);
  if (!slotKnown || !run.identity_known) return result(Action::Ignore, Refusal::RunningUnavailable, d);
  if (run.img_state != OtaCodes::kOtaValid) return result(Action::Ignore, Refusal::ImageNotValid, d);
  const OtadataActive a = activeOtadata(ev.otadata);
  if (!a.present || a.state != OtaCodes::kOtaValid || a.slot != run.slot)
    return result(Action::Ignore, Refusal::OtadataNotValid, d);
  if (!receiptsFinal(rec, s.receipts)) return result(Action::Ignore, Refusal::PendingReceipts, d);
  return result(Action::BaselineI1, Refusal::None, d);
}

Authorization authorizeLocalI2(const Journal& j) {
  // Selection rows do not read running evidence; an all-unknown observation
  // keeps every D5 input unavailable.
  RunningEvidence none;
  std::memset(&none, 0, sizeof none);
  none.slot = kRunningSlotUnknown;
  none.img_state = OtaCodes::kImgError;
  const DerivedState d = deriveState(j, none);
  Authorization out;
  if (common(j, d, &out)) return out;
  if (d.state != JournalState::Initializing || j.sel.next != Next::CompleteI2)
    return result(Action::Ignore, Refusal::NotInitializing, d);
  return result(Action::CompleteI2, Refusal::None, d);
}

const char* actionName(Action a) {
  switch (a) {
    case Action::Ignore: return "ignore";
    case Action::Reject: return "reject";
    case Action::Replay: return "replay";
    case Action::AlreadyCurrent: return "already_current";
    case Action::AdmitT01: return "admit_t01";
    case Action::BaselineI1: return "baseline_i1";
    case Action::CompleteI2: return "complete_i2";
  }
  return "?";
}

const char* refusalName(Refusal r) {
  switch (r) {
    case Refusal::None: return "none";
    case Refusal::Invariant: return "invariant";
    case Refusal::Blocked: return "blocked";
    case Refusal::NotGranted: return "not_granted";
    case Refusal::FingerprintConflict: return "fingerprint_conflict";
    case Refusal::StaleOperation: return "stale_operation";
    case Refusal::OtaInProgress: return "ota_in_progress";
    case Refusal::JournalNotReady: return "journal_not_ready";
    case Refusal::TargetMismatch: return "target_mismatch";
    case Refusal::ImageTooLarge: return "image_too_large";
    case Refusal::UrlInvalid: return "url_invalid";
    case Refusal::RunningImageUnconfirmed: return "running_image_unconfirmed";
    case Refusal::ExecutorAbsent: return "executor_absent";
    case Refusal::StorageInsufficient: return "storage_insufficient";
    case Refusal::RecordSeqReserve: return "record_seq_reserve";
    case Refusal::RngUnavailable: return "rng_unavailable";
    case Refusal::IdentityUnavailable: return "identity_unavailable";
    case Refusal::OtadataPrecondition: return "otadata_precondition";
    case Refusal::SessionMismatch: return "session_mismatch";
    case Refusal::BaselineHeld: return "baseline_held";
    case Refusal::GrantMismatch: return "grant_mismatch";
    case Refusal::AssociationLower: return "association_lower";
    case Refusal::JournalMismatch: return "journal_mismatch";
    case Refusal::NotBaselineState: return "not_baseline_state";
    case Refusal::KindMismatch: return "kind_mismatch";
    case Refusal::UsbOnly: return "usb_only";
    case Refusal::RunningMismatch: return "running_mismatch";
    case Refusal::RunningUnavailable: return "running_unavailable";
    case Refusal::ImageNotValid: return "image_not_valid";
    case Refusal::OtadataNotValid: return "otadata_not_valid";
    case Refusal::PendingReceipts: return "pending_receipts";
    case Refusal::NotInitializing: return "not_initializing";
  }
  return "?";
}

// The Reject reasons are named by their §4.2.3 `reject_reason` token.
const char* refusalToken(Refusal r) {
  switch (r) {
    case Refusal::FingerprintConflict:
    case Refusal::StaleOperation:
    case Refusal::OtaInProgress:
    case Refusal::JournalNotReady:
    case Refusal::TargetMismatch:
    case Refusal::ImageTooLarge:
    case Refusal::UrlInvalid:
    case Refusal::RunningImageUnconfirmed:
    case Refusal::ExecutorAbsent:
    case Refusal::StorageInsufficient:
    case Refusal::RecordSeqReserve:
    case Refusal::RngUnavailable:
    case Refusal::IdentityUnavailable:
    case Refusal::OtadataPrecondition: return refusalName(r);
    case Refusal::None:
    case Refusal::Invariant:
    case Refusal::Blocked:
    case Refusal::NotGranted:
    case Refusal::SessionMismatch:
    case Refusal::BaselineHeld:
    case Refusal::GrantMismatch:
    case Refusal::AssociationLower:
    case Refusal::JournalMismatch:
    case Refusal::NotBaselineState:
    case Refusal::KindMismatch:
    case Refusal::UsbOnly:
    case Refusal::RunningMismatch:
    case Refusal::RunningUnavailable:
    case Refusal::ImageNotValid:
    case Refusal::OtadataNotValid:
    case Refusal::PendingReceipts:
    case Refusal::NotInitializing: break;
  }
  return nullptr;
}

}  // namespace OtaJournal
