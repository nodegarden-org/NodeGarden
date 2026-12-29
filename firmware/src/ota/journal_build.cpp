// Pure T01 / I1 record construction (F1-B2C-B2 step 1). See journal_build.h.
#include "ota/journal_build.h"

#include <cstring>

#include "ota/codes.h"
#include "ota/protocol_v1.h"

namespace OtaJournal {

namespace {

const size_t kVersionMax = 32;  // §4.2.3 version_label
const size_t kBuildMax = 40;    // §4.2.3 build_label

bool allZero(const uint8_t* p, size_t n) {
  for (size_t i = 0; i < n; ++i) {
    if (p[i] != 0) return false;
  }
  return true;
}

// The selected record, or null (as journal_authorize.cpp).
const Record* held(const Journal& j) {
  switch (j.sel.holder) {
    case Holder::A:
    case Holder::Both: return j.key[0].cls == KeyClass::Valid1 ? &j.key[0].rec : nullptr;
    case Holder::B: return j.key[1].cls == KeyClass::Valid1 ? &j.key[1].rec : nullptr;
    case Holder::None: break;
  }
  return nullptr;
}

bool alnum(char c) { return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'); }

// §4.2.3: [0-9A-Za-z][0-9A-Za-z._+-]{0,max-1}, NUL-terminated within max + 1
// bytes. Reads at most max + 1 bytes of s.
bool labelOk(const char* s, size_t max) {
  if (s == nullptr || !alnum(s[0])) return false;
  for (size_t i = 1; i <= max; ++i) {
    const char c = s[i];
    if (c == '\0') return true;
    if (i == max || !(alnum(c) || c == '.' || c == '_' || c == '+' || c == '-')) return false;
  }
  return false;
}

// lbl32 / lbl40: the label, NUL-padded. labelOk(s, n) holds.
void putLabel(uint8_t* dst, size_t n, const char* s) {
  std::memset(dst, 0, n);
  std::memcpy(dst, s, std::strlen(s));
}

void hex(const uint8_t* p, size_t n, char* out) {
  static const char kHex[] = "0123456789abcdef";
  for (size_t i = 0; i < n; ++i) {
    out[2 * i] = kHex[p[i] >> 4];
    out[2 * i + 1] = kHex[p[i] & 0x0F];
  }
  out[2 * n] = '\0';
}

// §4.5.4 step 3 over the decoded fields T01 stores (§4.3 preimage).
bool fingerprintMatches(const OtaRequest& r) {
  char cmd[4 + 16 + 1] = "cmd_", gen[4 + 32 + 1] = "gen_", art[65], given[65], fp[65];
  hex(r.command_id, 8, cmd + 4);
  hex(r.node_generation, 16, gen + 4);
  hex(r.artifact_sha256, 32, art);
  hex(r.fingerprint, 32, given);
  const OtaProtocol::OtaBinding b = {cmd, gen, r.op_seq, art, r.size,
                                     r.target_version, r.target_build_hash, r.firmware_target};
  return OtaProtocol::fingerprint(b, fp) && std::memcmp(fp, given, sizeof fp) == 0;
}

void partSlot(uint8_t slot, PartSlot* p) {
  p->subtype = slot == kRunningOta0 ? OtaCodes::kSubtypeOta0 : OtaCodes::kSubtypeOta1;
  p->offset = slot == kRunningOta0 ? kOta0Offset : kOta1Offset;
}

// B-5: the smallest (dest + 1) % 2 + 2i >= seq. seq <= kOtadataSeqMax
// (step 9), so nothing overflows.
uint32_t predictSeq(uint32_t seq, uint8_t dest) {
  const uint32_t base = (dest + 1u) % 2u;
  return seq <= base ? base : base + 2u * ((seq - base + 1u) / 2u);
}

// The tombstone of a retired transaction (§5.5.4, §5.5.5).
void retire(const Record& t, BaselineKind kind, Record* r) {
  std::memcpy(r->last_command_id, t.command_id, sizeof r->last_command_id);
  r->last_op_seq = t.op_seq;
  const EventSlot& s3 = t.slots[2];
  switch (s3.kind) {
    case OtaCodes::kKindFailed:
      r->last_outcome = OtaCodes::kOutcomeFailed;
      r->last_reason = s3.reason;
      return;
    case OtaCodes::kKindRolledBack:
      r->last_outcome = OtaCodes::kOutcomeRolledBack;
      r->last_reason = s3.reason;
      return;
    case OtaCodes::kKindConfirmed:
      r->last_outcome = OtaCodes::kOutcomeConfirmed;
      r->last_reason = 0;
      return;
    default: break;
  }
  // No terminal event. Automatic baselines leave only UNRESOLVED
  // transactions (an active one is no baseline state; a degraded one needs
  // R-D1 first), whose unres_reason is non-zero (V12).
  r->last_outcome = kind == BaselineKind::Operator ? OtaCodes::kOutcomeOperatorCleared : OtaCodes::kOutcomeUnresolved;
  r->last_reason = kind == BaselineKind::Operator ? 0 : t.unres_reason;
}

BuildResult done(BuildError e, const Authorization& a, Check c, Built* out) {
  if (e != BuildError::None) std::memset(out, 0, sizeof *out);
  BuildResult res;
  res.error = e;
  res.auth = a;
  res.check = c;
  return res;
}

// W1: encode() runs V1-V15 on the bytes.
BuildResult finish(const Authorization& a, Built* out) {
  const Check c = encode(out->rec, out->image);
  return done(c == Check::Ok ? BuildError::None : BuildError::Encode, a, c, out);
}

}  // namespace

BuildResult buildT01(const Journal& j, const NodeEvidence& ev, const Session& s, const OtaRequest& r,
                     const uint8_t admission_nonce[16], Built* out) {
  const Authorization a = authorizeOta(j, ev, s, r);
  const Record* cur = held(j);
  if (a.action != Action::AdmitT01 || cur == nullptr) return done(BuildError::NotAuthorized, a, Check::Ok, out);
  // The labels the record keeps (first: the fingerprint reads them as C
  // strings), then step 3 on exactly what is stored.
  if (!labelOk(r.target_version, kVersionMax) || !labelOk(r.target_build_hash, kBuildMax) ||
      !labelOk(ev.platform.fw_version, kVersionMax) || !labelOk(ev.platform.fw_build_hash, kBuildMax))
    return done(BuildError::Label, a, Check::Ok, out);
  if (!fingerprintMatches(r)) return done(BuildError::Fingerprint, a, Check::Ok, out);
  if (allZero(admission_nonce, 16)) return done(BuildError::Nonce, a, Check::Ok, out);

  // AdmitT01 established: idle (phase NONE, transaction area zero), the
  // running slot and identity observed, an intact valid active otadata
  // entry selecting the running slot with seq <= kOtadataSeqMax.
  const RunningEvidence& run = ev.running;
  const OtadataActive act = activeOtadata(ev.otadata);
  const uint8_t dest = run.slot == kRunningOta0 ? kRunningOta1 : kRunningOta0;

  Record& n = out->rec;
  n = *cur;
  n.record_seq = cur->record_seq + 1;
  n.hw_op_seq = r.op_seq;
  n.phase = OtaCodes::kPhaseAdmitRequested;
  std::memcpy(n.txn_generation, cur->assoc_generation, 16);
  n.txn_ordinal = cur->assoc_ordinal;
  std::memcpy(n.command_id, r.command_id, 8);
  n.op_seq = r.op_seq;
  std::memcpy(n.fingerprint, r.fingerprint, 32);
  std::memcpy(n.admission_nonce, admission_nonce, 16);
  std::memcpy(n.session_nonce, s.conn.session_nonce, 16);
  std::memcpy(n.admit_boot_id, s.conn.boot_id, 16);
  std::memcpy(n.artifact_sha256, r.artifact_sha256, 32);
  n.artifact_size = r.size;
  putLabel(n.target_version, sizeof n.target_version, r.target_version);
  putLabel(n.target_build_hash, sizeof n.target_build_hash, r.target_build_hash);
  partSlot(run.slot, &n.source_slot);
  partSlot(dest, &n.dest_slot);
  std::memcpy(n.source_sha256, run.sha256, 32);
  n.source_len = run.len;
  putLabel(n.source_version, sizeof n.source_version, ev.platform.fw_version);
  putLabel(n.source_build_hash, sizeof n.source_build_hash, ev.platform.fw_build_hash);

  // Snapshot (§9.2): both sectors as decoded (B-3), and the prediction.
  const OtadataEntry e0 = decodeOtadataEntry(ev.otadata.entry[0]);
  const OtadataEntry e1 = decodeOtadataEntry(ev.otadata.entry[1]);
  n.snap_seq0 = e0.seq;
  n.snap_seq1 = e1.seq;
  n.snap_state0 = e0.state;
  n.snap_state1 = e1.state;
  n.snap_flags = static_cast<uint8_t>((e0.intact ? kSnapIntact0 : 0) | (e1.intact ? kSnapIntact1 : 0) |
                                      (e0.blank ? kSnapBlank0 : 0) | (e1.blank ? kSnapBlank1 : 0) |
                                      (act.sector == 0 ? kSnapPredSector : 0));
  n.pred_seq = predictSeq(act.seq, dest);
  return finish(a, out);
}

BuildResult buildI1(const Journal& j, const NodeEvidence& ev, const Session& s, const BaselineRequest& b,
                    Built* out) {
  const Authorization a = authorizeBaseline(j, ev, s, b);
  if (a.action != Action::BaselineI1) return done(BuildError::NotAuthorized, a, Check::Ok, out);
  const Record* cur = held(j);  // null: absent, corrupt, conflict, inconsistent

  Record& n = out->rec;
  std::memset(&n, 0, sizeof n);
  n.record_seq = 1;
  n.life_flags = kLifeInitIncomplete;
  std::memcpy(n.assoc_generation, b.node_generation, 16);
  n.assoc_ordinal = b.generation_ordinal;
  n.assoc_grant_rev = b.grant_rev;
  std::memcpy(n.baseline_id, b.baseline_id, 16);
  n.baseline_floor = b.op_seq_floor;
  n.hw_op_seq = b.op_seq_floor;
  if (j.sel.maxMark.present && j.sel.maxMark.mark > n.hw_op_seq) n.hw_op_seq = j.sel.maxMark.mark;
  std::memcpy(n.last_running_sha256, ev.running.sha256, 32);
  n.last_running_len = ev.running.len;
  n.last_running_slot = ev.running.slot;

  if (cur != nullptr) {
    if (cur->phase != OtaCodes::kPhaseNone) {
      retire(*cur, b.kind, &n);
    } else {
      std::memcpy(n.last_command_id, cur->last_command_id, sizeof n.last_command_id);
      n.last_op_seq = cur->last_op_seq;
      n.last_outcome = cur->last_outcome;
      n.last_reason = cur->last_reason;
    }
    if (b.kind == BaselineKind::Automatic && (cur->life_flags & kLifeProtocolError) != 0)
      n.life_flags = static_cast<uint16_t>(n.life_flags | kLifeProtocolError);
    const uint16_t fence = static_cast<uint16_t>(cur->life_flags & (kLifeFenceRegression | kLifeFenceConflict));
    if (fence != 0 && b.generation_ordinal == cur->assoc_ordinal) {
      n.life_flags = static_cast<uint16_t>(n.life_flags | fence);
      std::memcpy(n.fence_generation, cur->fence_generation, 16);
      n.fence_ordinal = cur->fence_ordinal;
    }
  }
  return finish(a, out);
}

const char* buildErrorName(BuildError e) {
  switch (e) {
    case BuildError::None: return "none";
    case BuildError::NotAuthorized: return "not_authorized";
    case BuildError::Fingerprint: return "fingerprint";
    case BuildError::Label: return "label";
    case BuildError::Nonce: return "nonce";
    case BuildError::Encode: return "encode";
  }
  return "?";
}

}  // namespace OtaJournal
