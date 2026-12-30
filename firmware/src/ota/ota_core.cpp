// OTA core, first integration path (F1-B2C step 1). See ota_core.h.
#include "ota/ota_core.h"

#include <cstring>

#include "ota/codes.h"
#include "ota/ota_switch.h"
#include "ota/post_boot.h"
#include "ota/sha256.h"

namespace OtaCore {

using namespace OtaJournal;
using OtaProtocol::Parsed;

namespace {

const uint32_t kPos31Max = 0x7FFFFFFFu;

bool same(const uint8_t* a, const uint8_t* b, size_t n) { return std::memcmp(a, b, n) == 0; }

int nibble(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;  // the v1 domains are lowercase
}

// `n` bytes from 2n lowercase hex characters.
bool unhex(const char* s, size_t n, uint8_t* out) {
  for (size_t i = 0; i < n; ++i) {
    const int hi = nibble(s[2 * i]), lo = nibble(s[2 * i + 1]);
    if (hi < 0 || lo < 0) return false;
    out[i] = static_cast<uint8_t>(hi << 4 | lo);
  }
  return true;
}

bool nonZero(const uint8_t* b, size_t n) {
  for (size_t i = 0; i < n; ++i) {
    if (b[i] != 0) return true;
  }
  return false;
}

// Bounded deep copy of trusted platform observations. Null stays null;
// overlong values keep an invalid length for the existing domain checks.
template <size_t N>
const char* snapshotText(const char* src, char (&dst)[N]) {
  if (src == nullptr) return nullptr;
  size_t i = 0;
  for (; i < N - 1 && src[i] != '\0'; ++i) dst[i] = src[i];
  dst[i] = '\0';
  return dst;
}

// `prefix` + 2n hex (cmd_id, gen_id): the value, not all zero (§4.2.3).
bool id(const Parsed& p, const char* path, const char* prefix, size_t n, uint8_t* out) {
  const char* s;
  size_t len;
  const size_t k = std::strlen(prefix);
  return p.getString(path, s, len) && len == k + 2 * n && std::memcmp(s, prefix, k) == 0 && unhex(s + k, n, out) &&
         nonZero(out, n);
}

bool sha(const Parsed& p, const char* path, uint8_t out[32]) {
  const char* s;
  size_t len;
  return p.getString(path, s, len) && len == 64 && unhex(s, 32, out);
}

bool pos31(const Parsed& p, const char* path, uint32_t* out) {
  uint64_t v;
  if (!p.getUint(path, v) || v < 1 || v > kPos31Max) return false;
  *out = static_cast<uint32_t>(v);
  return true;
}

template <size_t N>
bool text(const Parsed& p, const char* path, char (&out)[N]) {
  const char* s;
  size_t len;
  if (!p.getString(path, s, len) || len == 0 || len >= N) return false;
  std::memcpy(out, s, len);
  out[len] = '\0';
  return true;
}

// The §4.5.8 echo: command_id, node_generation and op_seq, each in its
// domain. Read from a failed message too (step 1 decides on it).
bool echo(const Parsed& p, Echo* e) {
  return id(p, "command_id", "cmd_", 8, e->command_id) && id(p, "node_generation", "gen_", 16, e->node_generation) &&
         pos31(p, "op_seq", &e->op_seq);
}

// The request of a valid `ota`: values only, every domain was checked by
// the codec. url_artifact is the <sha256> of the url's path, which the
// codec fixed as /api/ota/artifacts/<sha256>.bin at the end of the url.
bool toRequest(const Parsed& p, const Echo& e, OtaRequest* r) {
  std::memset(r, 0, sizeof *r);
  std::memcpy(r->command_id, e.command_id, 8);
  std::memcpy(r->node_generation, e.node_generation, 16);
  r->op_seq = e.op_seq;
  const char* url;
  size_t len;
  return sha(p, "fingerprint", r->fingerprint) && sha(p, "artifact_sha256", r->artifact_sha256) &&
         pos31(p, "size", &r->size) && text(p, "firmware_target", r->firmware_target) &&
         p.getString("url", url, len) && len > 68 && std::memcmp(url + len - 4, ".bin", 4) == 0 &&
         unhex(url + len - 68, 32, r->url_artifact) && text(p, "target_version", r->target_version) &&
         text(p, "target_build_hash", r->target_build_hash);
}

void reject(Outcome* o, Stage st, const char* reason) {
  o->stage = st;
  o->intent = Intent::Reject;
  o->reason = reason;
}

// A decision without a write (steps 4-9, or the builder's own).
void decided(Outcome* o, const Authorization& a) {
  o->stage = Stage::Authorized;
  switch (a.action) {
    case Action::Ignore: return;
    case Action::Reject:
      if (refusalToken(a.reason) != nullptr)
        reject(o, Stage::Authorized, refusalToken(a.reason));
      else
        o->diag = Diagnostic::LocalFault;  // a Reject without a token: programming error
      return;
    case Action::Replay: o->intent = Intent::Replay; return;
    case Action::AlreadyCurrent: o->intent = Intent::AlreadyCurrent; return;
    case Action::AdmitT01:
    case Action::BaselineI1:
    case Action::CompleteI2: o->diag = Diagnostic::LocalFault; return;  // not a decision without a write
  }
}

}  // namespace

bool granted(const Session& s) {
  const AppliedGrant& g = s.grant;
  return g.applied && g.ota_v == 1 && g.registration == Registration::Active && g.authority == Authority::Ok &&
         same(g.boot_id, s.conn.boot_id, 16) && g.conn_seq == s.conn.conn_seq &&
         same(g.session_nonce, s.conn.session_nonce, 16);
}

Core::Core(JournalStore& store, NonceSource& rng)
    : store_(store), rng_(rng), authority_(nullptr), x_(nullptr), clock_(nullptr), j_(), scratch_(), req_(), evidence_(), session_(),
      parsed_(), text_(), target_(), version_(), build_(), boot_(), boot_known_(false), recovery_unread_(false),
      initialized_(false), busy_(false), halted_(false), window_(false), sent_(false), replay_(false),
      t02_failed_(false), t03_reason_(0), t01_ms_(0), first_send_ms_(0), last_send_ms_(0), start_timer_(false),
      t02_ms_(0), start_within_ms_(0), install_within_ms_(0), x_failed_(false), x_failure_(), verified_here_(false),
      switched_(false), act_(false), act_slot_(-1), act_ms_(0), prog_conn_(0), prog_ms_(0), retry_at_ms_(0),
      retry_wait_ms_(0), t16_pending_(false), t16_gen_(),
      t16_ord_(0), t16_rev_(0), t16_run_(), out_conn_(0), out_nonce_(), ev_need_(0), ev_kick_(false),
      ev_sent_(false), ev_slot_(-1), ev_last_ms_(0), ev_wait_ms_(0), ram_fence_(0), ram_fence_conn_(0),
      boot_ctl_(nullptr), boot_clock_(nullptr), boot_ver_(), boot_build_(), boot_run_(), boot_od_(),
      reset_(OtaCodes::kResetUnknown), early_done_(false), pb_unread_(false), trial_due_(false), hold_(false),
      app_ready_(nullptr), sup_(OtaPostBoot::Supervision::NotPending), pb_at_ms_(0), pb_wait_ms_(0),
      hold_wait_ms_(0), rb_failed_(0), reject_(false), deadline_passed_(false), cause_(Cause::None),
      beacon_armed_(false), beacon_n_(0), beacon_ms_(0), beacon_last_ms_(0),
      beacon_up_(0), n_() {}

bool Core::begin(Step* boot) {
  if (busy_ || initialized_ || halted_) return false;
  busy_ = true;
  loadJournal(store_, &j_);
  initialized_ = true;
  Step st = {StepEffect::None, nullptr, nullptr};
  if (j_.sel.state == State::Initializing) {
    // R-I: I2 of the held I1, once per boot (journal_persist.h F-2).
    const PersistResult r = persistLocalI2(store_, &j_, &scratch_);
    st.row = "R-I";
    st.why = progressName(r.progress);
    switch (r.effect) {
      case Effect::RefreshHello: st.effect = StepEffect::Written; break;
      case Effect::Restart:
        st.effect = StepEffect::Restart;
        haltFor(r.progress == Progress::Uncertain ? Cause::Storage : Cause::Mandatory);
        break;
      case Effect::ReportInconsistent: st.effect = StepEffect::Inconsistent; ++n_.inconsistent; break;
      default: st.effect = StepEffect::NotWritten; break;
    }
  } else if (j_.sel.state == State::Degraded && j_.sel.next == Next::RD1) {
    st = write("R-D1", "journal_degraded", true, buildDegraded(j_, &scratch_));
  }
  std::memset(&scratch_, 0, sizeof scratch_);
  if (boot != nullptr) *boot = st;
  busy_ = false;
  return true;
}

bool Core::setBoot(const uint8_t boot_id[16], const RunningEvidence& run, const OtadataEvidence& otadata,
                   uint8_t reset_reason) {
  if (boot_known_ || boot_id == nullptr || !nonZero(boot_id, 16)) return false;
  std::memcpy(boot_, boot_id, 16);
  boot_known_ = true;
  // §9.3 R-U, also when recoverEarly() already found the evidence missing.
  recovery_unread_ = pb_unread_ || !run.identity_known || !otadata.read_ok;
  boot_run_ = run;
  boot_od_ = otadata;
  reset_ = resetReasonToken(reset_reason) != nullptr ? reset_reason : static_cast<uint8_t>(OtaCodes::kResetUnknown);
  return true;
}

Outcome Core::onOta(const Parsed& p, const NodeEvidence& ev, const Session& s, uint32_t now_ms) {
  if (busy_) {
    Outcome o;
    std::memset(&o, 0, sizeof o);
    o.stage = Stage::Busy;
    o.diag = Diagnostic::LocalFault;
    note(&o);
    return o;
  }
  busy_ = true;
  Outcome o = {};
  if (!initialized_) {
    o.stage = Stage::Uninitialized;
    o.diag = Diagnostic::LocalFault;
  } else if (halted_) {
    o.stage = Stage::Halted;
  } else {
    evidence_ = ev;
    session_ = s;
    evidence_.platform.firmware_target = snapshotText(ev.platform.firmware_target, target_);
    evidence_.platform.fw_version = snapshotText(ev.platform.fw_version, version_);
    evidence_.platform.fw_build_hash = snapshotText(ev.platform.fw_build_hash, build_);
    o = run(p, evidence_, session_);
    if (o.intent == Intent::SendAdmissionRequest) {
      // This boot's admission window (§4.5.5): anchored at the first send,
      // bounded from the T01 write while nothing could be sent.
      window_ = true;
      sent_ = false;
      replay_ = false;
      t02_failed_ = false;
      t03_reason_ = 0;
      t01_ms_ = now_ms;
      start_timer_ = false;
      // The record holds no URL: the executor keeps this T01's in RAM for its
      // transaction (a reboot ends it, R-A1 / R-A2). `p` is still the message
      // being dispatched; only a bounded copy is kept.
      const Record* r = selectedRecord(j_);
      const char* url;
      size_t len;
      if (x_ != nullptr && r != nullptr && p.getString("url", url, len)) x_->arm(r->command_id, url, len);
    }
  }
  std::memset(&req_, 0, sizeof req_);
  note(&o);
  busy_ = false;
  return o;
}

Outcome Core::run(const Parsed& p, const NodeEvidence& ev, const Session& s) {
  Outcome o;
  std::memset(&o, 0, sizeof o);
  o.stage = Stage::Halted;
  if (halted_) return o;
  o.stage = Stage::Gate;
  if (!granted(s)) return o;
  if (p.error != OtaProtocol::Error::None) {
    o.stage = Stage::Schema;
    o.echoed = p.kind == OtaProtocol::Kind::Ota && echo(p, &o.echo);
    if (o.echoed) reject(&o, Stage::Schema, "protocol_invalid");
    return o;
  }
  o.stage = Stage::NotOta;
  if (p.kind != OtaProtocol::Kind::Ota) return o;
  o.stage = Stage::Decode;
  o.echoed = echo(p, &o.echo);
  if (!o.echoed || !toRequest(p, o.echo, &req_)) {
    o.diag = Diagnostic::LocalFault;
    return o;
  }
  o.auth = authorizeOta(j_, ev, s, req_);
  o.stage = Stage::Step2;
  if (ramFence(s) != 0 || t16_pending_) {
    // §5.3 with C-5: a verdict held in RAM (a fence, or an association not
    // yet written) refuses like a stored fence (the authorizer sees only
    // the record): ignored without a reply.
    o.auth.action = Action::Ignore;
    o.auth.reason = Refusal::NotGranted;
  }
  if (o.auth.action == Action::Ignore) return o;
  if (!OtaProtocol::verifyOtaFingerprint(p)) {
    reject(&o, Stage::Fingerprint, "fingerprint_invalid");
    return o;
  }
  if (o.auth.action != Action::AdmitT01) {
    decided(&o, o.auth);
    return o;
  }
  admit(ev, s, &o);
  return o;
}

void Core::admit(const NodeEvidence& ev, const Session& s, Outcome* o) {
  uint8_t nonce[16];
  std::memset(nonce, 0, sizeof nonce);
  if (!rng_.draw(nonce)) {
    std::memset(nonce, 0, sizeof nonce);
    o->stage = Stage::Nonce;
    o->diag = Diagnostic::LocalFault;
    return;
  }
  if (!stillCurrent(s)) {
    // The evidence was collected and the decision taken under a connection
    // that is gone (or going): no T01, nothing sent (§8.4).
    std::memset(nonce, 0, sizeof nonce);
    o->stage = Stage::Revoked;
    return;
  }
  o->stage = Stage::Persist;
  o->persisted = true;
  o->persist = persistT01(store_, &j_, ev, s, req_, nonce, &scratch_);
  std::memset(nonce, 0, sizeof nonce);
  const PersistResult& r = o->persist;
  switch (r.effect) {
    case Effect::SendAdmissionRequest:
      if (r.progress == Progress::Durable) {
        o->intent = Intent::SendAdmissionRequest;
        return;
      }
      break;  // never sent before DURABLE: fail closed
    case Effect::RejectJournalWriteFailed: reject(o, Stage::Persist, "journal_write_failed"); return;
    case Effect::RejectFingerprintInvalid: reject(o, Stage::Persist, "fingerprint_invalid"); return;
    case Effect::LocalFault: o->diag = Diagnostic::LocalFault; return;
    case Effect::ReportInconsistent: o->diag = Diagnostic::Inconsistent; return;
    case Effect::Restart: break;
    case Effect::None:
      if (r.auth.action != Action::AdmitT01) {
        decided(o, r.auth);  // the builder's fresh decision
        o->stage = Stage::Persist;
        return;
      }
      break;  // admitted, yet nothing to do: fail closed
    case Effect::RefreshHello: break;  // not a T01 effect: fail closed
  }
  o->intent = Intent::Restart;
  // Only an UNCERTAIN T01 is storage; a fail-closed outcome is not.
  haltFor(r.effect == Effect::Restart && r.progress == Progress::Uncertain ? Cause::Storage : Cause::Mandatory);
}

void Core::note(Outcome* o) {
  if (o->diag == Diagnostic::LocalFault) ++n_.local_fault;
  if (o->diag == Diagnostic::Inconsistent) ++n_.inconsistent;
}

// ---- admission side (docs/OTA_DURABLE_ADMISSION.md) ---------------------------

namespace {

const Step kNone = {StepEffect::None, nullptr, nullptr};

bool hex128(const Parsed& p, const char* path, uint8_t out[16]) {
  const char* s;
  size_t len;
  return p.getString(path, s, len) && len == 32 && unhex(s, 16, out) && nonZero(out, 16);
}

bool connLive(const Session& s) { return s.conn.conn_seq != 0; }

// The applied grant echoes the live connection and negotiated ota_v 1:
// evidence flows (§4.4), whatever the registration and authority.
bool evidenceFlows(const Session& s) {
  const AppliedGrant& g = s.grant;
  return connLive(s) && g.applied && g.ota_v == 1 && same(g.boot_id, s.conn.boot_id, 16) &&
         g.conn_seq == s.conn.conn_seq && same(g.session_nonce, s.conn.session_nonce, 16);
}

const uint16_t kFences = kLifeFenceRegression | kLifeFenceConflict;

// §5.3 verdict of a grant (g, o) against the stored association: 0 none or
// adoption (o > oa), 1 regressed (o < oa), 2 conflict (o == oa, g != ga).
uint8_t verdict(const Record* a, const uint8_t g[16], uint32_t o) {
  if (a == nullptr || a->assoc_ordinal == 0) return 0;
  if (o < a->assoc_ordinal) return 1;
  if (o == a->assoc_ordinal && !same(g, a->assoc_generation, 16)) return 2;
  return 0;
}

// §5.3 last row: an association changes only under an applied grant of
// this connection with registration active and authority ok.
bool grantApplies(const Session& s) {
  const AppliedGrant& g = s.grant;
  return connLive(s) && g.applied && g.registration == Registration::Active && g.authority == Authority::Ok &&
         same(g.boot_id, s.conn.boot_id, 16) && g.conn_seq == s.conn.conn_seq;
}

uint8_t presentMask(const Record& r) {
  uint8_t m = 0;
  for (int i = 0; i < 3; ++i)
    if (r.slots[i].kind != OtaCodes::kKindEmpty) m = static_cast<uint8_t>(m | 1u << i);
  return m;
}

uint8_t finalMask(const Session& s, const Record& r) {
  return same(s.receipts.command_id, r.command_id, 8) ? s.receipts.final_mask : 0;
}

// A raw lbl32 / lbl40 as a C string.
template <size_t N>
const char* label(const uint8_t (&raw)[N], char* out) {
  std::memcpy(out, raw, N);
  out[N] = '\0';
  return out;
}

bool elapsed(uint32_t now, uint32_t since, uint32_t span) { return static_cast<uint32_t>(now - since) >= span; }

// The record holding the association hello reports (§4.5.1 assoc).
const Record* associationRecord(const Journal& j) {
  if (j.sel.holder == Holder::None) return nullptr;
  if (j.sel.state != State::Selected && j.sel.state != State::Degraded && j.sel.state != State::Initializing)
    return nullptr;
  return &j.key[j.sel.holder == Holder::B ? 1 : 0].rec;
}

}  // namespace

Step Core::write(const char* row, const char* why, bool degraded, TxnError built) {
  Step st = {StepEffect::None, row, why};
  if (built == TxnError::Nothing) {
    st.why = "nothing";
    return st;
  }
  if (built != TxnError::None) {
    // A record of this boot's own construction did not encode (§7.3 W1,
    // §4.5.7): reported, nothing written, nothing sent.
    ++n_.inconsistent;
    st.effect = StepEffect::Inconsistent;
    st.why = txnErrorName(built);
    return st;
  }
  const TxnResult t = persistTxn(store_, &j_, scratch_, degraded);
  std::memset(&scratch_, 0, sizeof scratch_);
  switch (t.progress) {
    case TxnProgress::Durable: st.effect = StepEffect::Written; break;
    case TxnProgress::NotWritten: st.effect = StepEffect::NotWritten; break;
    case TxnProgress::Refused:
      if (t.write.basis == Basis::W1Invalid) {
        ++n_.inconsistent;
        st.effect = StepEffect::Inconsistent;
      } else {
        st.effect = StepEffect::NotWritten;
      }
      break;
    case TxnProgress::Uncertain:
    case TxnProgress::Invariant:
      st.effect = StepEffect::Restart;
      haltFor(t.progress == TxnProgress::Uncertain ? Cause::Storage : Cause::Mandatory);
      break;
  }
  if (st.effect != StepEffect::Written) st.why = txnProgressName(t.progress);
  return st;
}

// T03 / R-A1: ADMIT_REQUESTED -> DONE_FAILED, phase admission. §8.1 T03
// "hello reports · restart": DEFINITE_NOT_WRITTEN keeps ADMIT_REQUESTED
// (the hello reports it) and the same reason is retried by service() after
// the retry wait; UNCERTAIN restarts (write()). The window is over either
// way: nothing more is requested or adopted.
Step Core::failAdmission(uint8_t reason, const char* row, const char* why) {
  t03_reason_ = reason;
  window_ = false;
  Step st = write(row, why, false,
                  buildFailed(j_, OtaCodes::kFailedAdmission, reason, true, 0, boot_, text_, parsed_, &scratch_));
  if (st.effect == StepEffect::Written) endAdmission();
  return st;
}

void Core::endAdmission() {
  window_ = false;
  t02_failed_ = false;
  t03_reason_ = 0;
}

// GRANTED with the record's association (§5.9, C-5), no fence stored and no
// fence verdict held in RAM: a fence is sticky until a grant with a
// strictly higher ordinal is adopted (§5.1) or a baseline replaces the
// record. A grant naming the same association, at any grant_rev, is not
// such a grant.
bool Core::mayExecute(const Session& s, const Record& r) const {
  return granted(s) && s.grant.ordinal == r.assoc_ordinal && same(s.grant.generation, r.assoc_generation, 16) &&
         (r.life_flags & kFences) == 0 && ramFence(s) == 0 && !t16_pending_;
}

bool Core::stillCurrent(const Session& s) { return authority_ == nullptr || authority_->current(s); }

bool Core::retryDue(uint32_t now_ms) const {
  return retry_wait_ms_ == 0 || elapsed(now_ms, retry_at_ms_, retry_wait_ms_);
}

void Core::noteRetry(StepEffect e, uint32_t now_ms) {
  if (e == StepEffect::Written) {
    retry_wait_ms_ = 0;
  } else if (e == StepEffect::NotWritten) {
    retry_wait_ms_ = retry_wait_ms_ == 0                      ? kRetryFirstMs
                     : retry_wait_ms_ >= kRetryMaxMs / 2 ? kRetryMaxMs
                                                              : retry_wait_ms_ * 2;
    retry_at_ms_ = now_ms;
  }
}

bool Core::sameConnection(const Session& s) const {
  const Record* r = selectedRecord(j_);
  return r != nullptr && connLive(s) && boot_known_ && same(r->admit_boot_id, boot_, 16) &&
         same(r->admit_boot_id, s.conn.boot_id, 16) && same(r->session_nonce, s.conn.session_nonce, 16);
}

void Core::resetOutbound() const {
  ev_need_ = 0;
  ev_kick_ = false;
  ev_sent_ = false;
  ev_slot_ = -1;
  ev_last_ms_ = 0;
  ev_wait_ms_ = 0;
}

void Core::trackConnection(const Session& s) const {
  if (s.conn.conn_seq == out_conn_ && same(s.conn.session_nonce, out_nonce_, 16)) return;
  out_conn_ = s.conn.conn_seq;
  std::memcpy(out_nonce_, s.conn.session_nonce, 16);
  resetOutbound();  // resend restarts on a new connection (§7.5)
}

Step Core::onAuthorize(const Parsed& p, const Session& s, uint32_t now_ms) {
  if (busy_ || !initialized_ || halted_) return kNone;
  busy_ = true;
  Step st = kNone;
  st.row = "T02";
  const Record* r = selectedRecord(j_);
  uint8_t nonce[16], boot[16], sn[16], cmd[8], gen[16], fp[32], adm[16];
  uint32_t op_seq = 0;
  uint64_t start_s = 0, install_s = 0;
  const char* decision;
  size_t dlen;
  // Valid only in ADMIT_REQUESTED, in this connection, GRANTED with the
  // record's association, within admission_wait_s of the first request,
  // and with every echoed field equal to the record (§4.5.6).
  const bool ok =
      p.error == OtaProtocol::Error::None && p.kind == OtaProtocol::Kind::OtaAuthorize && r != nullptr &&
      r->phase == OtaCodes::kPhaseAdmitRequested && mayExecute(s, *r) && sameConnection(s) && window_ && sent_ &&
      !t02_failed_ &&
      !elapsed(now_ms, first_send_ms_, kAdmissionWaitMs) && hex128(p, "admission_nonce", nonce) &&
      hex128(p, "boot_id", boot) && hex128(p, "session_nonce", sn) && id(p, "command_id", "cmd_", 8, cmd) &&
      id(p, "node_generation", "gen_", 16, gen) && pos31(p, "op_seq", &op_seq) && sha(p, "fingerprint", fp) &&
      same(nonce, r->admission_nonce, 16) && same(boot, r->admit_boot_id, 16) && same(sn, r->session_nonce, 16) &&
      same(cmd, r->command_id, 8) && same(gen, r->txn_generation, 16) && op_seq == r->op_seq &&
      same(fp, r->fingerprint, 32) && p.getString("decision", decision, dlen);
  if (!ok) {
    ++n_.authorize_ignored;
    st.why = "ignored";
    busy_ = false;
    return st;
  }
  if (dlen == 10 && std::memcmp(decision, "authorized", 10) == 0) {
    if (!id(p, "admission_id", "adm_", 16, adm) || !p.getUint("start_within_s", start_s) || start_s == 0 ||
        !p.getUint("install_within_s", install_s) || install_s == 0) {
      ++n_.local_fault;  // the codec checked these: a programming error
      st.why = "decode";
      busy_ = false;
      return st;
    }
    if (!stillCurrent(s)) {
      // The connection the decision belongs to is gone (or going): no T02;
      // the window ends with T03 at the next service().
      st.why = "authority_lost";
      busy_ = false;
      return st;
    }
    st = write("T02", "authorized", false, buildAuthorized(j_, adm, text_, parsed_, &scratch_));
    if (st.effect == StepEffect::Written) {
      endAdmission();
      start_timer_ = true;
      t02_ms_ = now_ms;
      start_within_ms_ = static_cast<uint32_t>(start_s) * 1000u;
      install_within_ms_ = static_cast<uint32_t>(install_s) * 1000u;
      x_failed_ = verified_here_ = switched_ = act_ = false;
    } else if (st.effect == StepEffect::NotWritten) {
      // §8.1 T02 "§7.7 · restart", §7.7: DEFINITE_NOT_WRITTEN is not
      // UNCERTAIN. No erase, no `accepted`; ADMIT_REQUESTED stays, nothing
      // more is requested or accepted, and the window's end writes T03
      // journal_write_failed (service()).
      t02_failed_ = true;
    }
  } else {
    st = failAdmission(OtaCodes::kReasonNotAuthorized, "T03", "not_authorized");
    noteRetry(st.effect, now_ms);
  }
  busy_ = false;
  return st;
}

Receipt Core::onReceipt(const Parsed& p, const Session& s) {
  Receipt out;
  std::memset(&out, 0, sizeof out);
  out.kind = Receipt::Ignored;
  if (busy_ || !initialized_ || halted_) return out;
  const Record* r = selectedRecord(j_);
  uint8_t cmd[8], gen[16], digest[32];
  uint64_t seq = 0;
  const int fi = p.find("final");
  const char* disp;
  size_t dlen;
  if (p.error != OtaProtocol::Error::None || p.kind != OtaProtocol::Kind::OtaReceipt || !evidenceFlows(s) ||
      r == nullptr || r->phase == OtaCodes::kPhaseNone || !id(p, "command_id", "cmd_", 8, cmd) ||
      !id(p, "node_generation", "gen_", 16, gen) || !p.getUint("event_seq", seq) || seq < 1 || seq > 3 ||
      !sha(p, "payload_sha256", digest) || fi < 0 || p.doc.m[fi].type != OtaProtocol::JType::Bool ||
      !p.getString("disposition", disp, dlen) || !same(cmd, r->command_id, 8) || !same(gen, r->txn_generation, 16)) {
    ++n_.receipt_ignored;
    return out;
  }
  const int slot = static_cast<int>(seq) - 1;
  if (r->slots[slot].kind == OtaCodes::kKindEmpty || !same(digest, r->slots[slot].payload_sha256, 32)) {
    ++n_.receipt_ignored;  // §4.5.9: not the stored digest of that slot
    return out;
  }
  out.slot = static_cast<uint8_t>(slot);
  std::memcpy(out.command_id, r->command_id, 8);
  if (p.doc.m[fi].flag) {
    out.kind = Receipt::Final;
    out.protocol = (dlen == 17 && std::memcmp(disp, "rejected_protocol", 17) == 0) ||
                   (dlen == 8 && std::memcmp(disp, "conflict", 8) == 0);
    return out;
  }
  if ((finalMask(s, *r) & (1u << slot)) != 0) {
    ++n_.receipt_ignored;  // final dominates
    return out;
  }
  const int ni = p.find("need");
  if (ni >= 0 && p.doc.m[ni].type == OtaProtocol::JType::Array) {
    for (uint8_t k = 0; k < p.doc.m[ni].arrLen && k < OtaProtocol::kMaxArray; ++k) {
      const uint32_t e = p.doc.m[ni].arr[k];
      if (e >= 1 && e <= 3 && r->slots[e - 1].kind != OtaCodes::kKindEmpty)
        out.need_mask = static_cast<uint8_t>(out.need_mask | 1u << (e - 1));
    }
  }
  out.kind = Receipt::Staged;
  trackConnection(s);
  ev_need_ = static_cast<uint8_t>(ev_need_ | out.need_mask);
  return out;
}

Step Core::onGrant(const Session& s, const RunningEvidence& run, uint32_t now_ms) {
  if (busy_ || !initialized_ || halted_ || !grantApplies(s)) return kNone;
  busy_ = true;
  const Step st = association(s, run);
  noteRetry(st.effect, now_ms);
  busy_ = false;
  return st;
}

// §5.3 / §5.4 (T16) for the applied grant of `s` (grantApplies). The value
// written is this grant's, unless a verdict whose write was
// DEFINITE_NOT_WRITTEN is still held (t16_pending_) and this grant does not
// adopt (o <= oa): then the held verdict is written ("retried at the next
// grant"), so a later grant naming the stored association cannot clear a
// fence. While a verdict is held nothing executes (mayExecute, run()).
Step Core::association(const Session& s, const RunningEvidence& run) {
  const AppliedGrant& g = s.grant;
  Step st = kNone;
  st.row = "T16";
  const Record* a = associationRecord(j_);
  const DerivedState d = deriveState(j_, run);
  // §5.4: the executor's exact position for an AUTHORIZED / VERIFIED record.
  ExecProgress prog;
  const Record* cur = selectedRecord(j_);
  const bool hasProg = cur != nullptr && execProgress(*cur, &prog);
  // VERIFIED whose set_boot is not known to be uncalled (an earlier boot):
  // adoption cannot apply §5.4's row (recovery decides, R-V1 / R-V2), so the
  // verdict is held in RAM like the first row.
  const bool verifiedOpen = d.phase == OtaCodes::kPhaseVerified && !(hasProg && prog.unswitched) && a != nullptr &&
                            g.ordinal > a->assoc_ordinal;
  if (recovery_unread_ || verifiedOpen || (d.state != JournalState::Idle && d.state != JournalState::Active)) {
    // §5.3 first row (and §9.3 R-U: nothing recovered this boot): the
    // verdict is held in RAM only; only a baseline writes an association.
    // Within the connection a fence verdict is sticky: a later grant naming
    // the stored association does not clear it; a new contradiction or an
    // ordinal above the association replaces it.
    const uint8_t v = verdict(a, g.generation, g.ordinal);
    if (ram_fence_conn_ != s.conn.conn_seq || v != 0 || (a != nullptr && g.ordinal > a->assoc_ordinal))
      ram_fence_ = v;
    ram_fence_conn_ = s.conn.conn_seq;
    st.why = recovery_unread_ ? "recovery_unread" : verifiedOpen ? "verified_pending_recovery" : "ram_only";
    return st;
  }
  if (!boot_known_) {
    st.why = "no_boot_id";
    return st;
  }
  uint8_t wg[16];
  uint32_t wo = g.ordinal, wrev = g.grant_rev;
  std::memcpy(wg, g.generation, 16);
  if (t16_pending_ && a != nullptr && g.ordinal <= a->assoc_ordinal) {
    std::memcpy(wg, t16_gen_, 16);
    wo = t16_ord_;
    wrev = t16_rev_;
  }
  if (!stillCurrent(s)) {
    st.why = "authority_lost";  // the verdict (if any) stays held; retried
    return st;
  }
  Fence f = Fence::None;
  const uint8_t phase = d.phase;
  st = write("T16", nullptr, false,
             buildAssociation(j_, wg, wo, wrev, boot_, hasProg ? &prog : nullptr, text_, parsed_, &scratch_, &f));
  if (st.effect == StepEffect::Written) {
    st.why = f == Fence::Conflict ? "fence_conflict" : f == Fence::Regression ? "fence_regression" : "adopted";
    t16_pending_ = false;
    if (f == Fence::None && phase == OtaCodes::kPhaseAdmitRequested) endAdmission();
    if (f == Fence::None && (phase == OtaCodes::kPhaseAuthorized || phase == OtaCodes::kPhaseVerified)) {
      // §5.4: the transaction ended generation_replaced in this write; the
      // transfer stops here (a block boundary: no unit runs inside a grant).
      start_timer_ = false;
      x_failed_ = false;
      if (x_ != nullptr) x_->cancel();
    }
  } else if (st.effect == StepEffect::NotWritten) {
    // §8.1 T16 DEFINITE: "RAM verdict kept; retried at the next grant".
    t16_pending_ = true;
    std::memcpy(t16_gen_, wg, 16);
    t16_ord_ = wo;
    t16_rev_ = wrev;
    t16_run_ = run;
  } else if (st.effect == StepEffect::None) {
    t16_pending_ = false;  // nothing to write: the record already holds it
  }
  return st;
}

Step Core::onBaseline(const Parsed& p, const NodeEvidence& ev, const Session& s) {
  if (busy_ || !initialized_ || halted_) return kNone;
  Step st = kNone;
  st.row = "baseline";
  BaselineRequest b;
  std::memset(&b, 0, sizeof b);
  const char* t;
  size_t len;
  uint64_t v;
  bool ok = p.error == OtaProtocol::Error::None && p.kind == OtaProtocol::Kind::Baseline;
  ok = ok && p.getString("node_id", t, len) && len == 6 && unhex(t, 3, b.node_id);
  ok = ok && hex128(p, "boot_id", b.boot_id) && pos31(p, "conn_seq", &b.conn_seq) &&
       hex128(p, "session_nonce", b.session_nonce) && pos31(p, "grant_rev", &b.grant_rev) &&
       id(p, "baseline_id", "bsl_", 16, b.baseline_id) && id(p, "node_generation", "gen_", 16, b.node_generation) &&
       pos31(p, "generation_ordinal", &b.generation_ordinal) && p.getUint("op_seq_floor", v) && v <= kPos31Max &&
       sha(p, "expect_app_sha256", b.expect_app_sha256) && pos31(p, "expect_image_len", &b.expect_image_len);
  if (ok) b.op_seq_floor = static_cast<uint32_t>(v);
  ok = ok && p.getString("kind", t, len);
  if (ok) b.kind = len == 8 && std::memcmp(t, "operator", 8) == 0 ? BaselineKind::Operator : BaselineKind::Automatic;
  ok = ok && p.getString("expect_slot", t, len) && len == 5;
  if (ok) b.expect_slot = t[4] == '1' ? kRunningOta1 : kRunningOta0;
  ok = ok && p.getString("expect_journal", t, len);
  bool known = false;
  for (uint8_t k = 0; ok && k <= static_cast<uint8_t>(JournalState::ReadError); ++k) {
    const char* tok = journalStateToken(static_cast<JournalState>(k));
    if (std::strlen(tok) == len && std::memcmp(tok, t, len) == 0) {
      b.expect_journal = static_cast<JournalState>(k);
      known = true;
    }
  }
  if (!ok || !known) {
    st.why = "invalid";
    return st;
  }
  busy_ = true;
  evidence_ = ev;
  session_ = s;
  evidence_.platform.firmware_target = snapshotText(ev.platform.firmware_target, target_);
  evidence_.platform.fw_version = snapshotText(ev.platform.fw_version, version_);
  evidence_.platform.fw_build_hash = snapshotText(ev.platform.fw_build_hash, build_);
  if (!stillCurrent(session_)) {
    st.why = "authority_lost";  // §8.4: the baseline's connection is gone; nothing written
    busy_ = false;
    return st;
  }
  const PersistResult r = persistBaseline(store_, &j_, evidence_, session_, b, &scratch_);
  st.row = r.auth.action == Action::CompleteI2 ? "T15" : b.kind == BaselineKind::Operator ? "T14" : "T13";
  st.why = r.progress == Progress::Refused && r.effect == Effect::None ? refusalName(r.auth.reason)
                                                                        : progressName(r.progress);
  switch (r.effect) {
    case Effect::RefreshHello: st.effect = StepEffect::Written; break;
    case Effect::Restart:
      st.effect = StepEffect::Restart;
      haltFor(r.progress == Progress::Uncertain ? Cause::Storage : Cause::Mandatory);
      break;
    case Effect::ReportInconsistent: st.effect = StepEffect::Inconsistent; ++n_.inconsistent; break;
    default:
      // I1 DURABLE, I2 not: the journal changed (initializing), so the
      // hello must say so; I2 follows at the next boot or replay.
      st.effect = r.progress == Progress::Initializing ? StepEffect::Written
                  : r.progress == Progress::NotWritten ? StepEffect::NotWritten
                                                       : StepEffect::None;
      break;
  }
  if (st.effect == StepEffect::Written) {
    endAdmission();
    start_timer_ = false;
    t16_pending_ = false;  // a baseline writes the association itself
  }
  busy_ = false;
  return st;
}

Step Core::service(const Session& s, uint32_t now_ms) {
  if (busy_ || !initialized_ || halted_) return kNone;
  trackConnection(s);
  const Record* r = selectedRecord(j_);
  if (r == nullptr || !boot_known_) return kNone;
  // The confirmation THIS boot made (T09 / R-P3) is final at the Hub (the
  // ledger applied it: H3-B `verifying`): its health observations start
  // now, before T11 below can retire the record. Once per boot.
  if (!beacon_armed_ && r->phase == OtaCodes::kPhaseConfirmed && r->slots[2].kind == OtaCodes::kKindConfirmed &&
      same(r->slots[2].event_boot_id, boot_, 16) && (finalMask(s, *r) & 4u) != 0) {
    beacon_armed_ = true;
    beacon_n_ = 0;
    beacon_ms_ = now_ms;
    beacon_last_ms_ = now_ms;
    beacon_up_ = 0;
  }
  // A DEFINITE_NOT_WRITTEN row waits (kRetryFirstMs doubling to
  // kRetryMaxMs) before any row is written again: one attempt per due time,
  // never a flash-write loop.
  if (!retryDue(now_ms)) return kNone;
  busy_ = true;
  Step st = kNone;
  const bool thisBoot = same(r->admit_boot_id, boot_, 16);
  // §9.3: R-U precedes R-A1 / R-A2. With H(R) not computable or otadata
  // unread, an earlier boot's transaction is not recovered this boot:
  // nothing written, nothing invented; the next boot retries.
  const bool recoverEarlier = !thisBoot && !recovery_unread_;
  switch (r->phase) {
    case OtaCodes::kPhaseAdmitRequested:
      if (!thisBoot) {
        if (recoverEarlier) st = failAdmission(OtaCodes::kReasonAdmissionInterrupted, "R-A1", "admission_interrupted");
        else st.row = "R-U";
      } else if (t03_reason_ != 0) {
        st = failAdmission(t03_reason_, "T03", "retry");  // the decided reason, as is
      } else if (!window_) {
        st = failAdmission(OtaCodes::kReasonAdmissionInterrupted, "T03", "admission_interrupted");
      } else if (!sameConnection(s) ||
                 (sent_ ? elapsed(now_ms, first_send_ms_, kAdmissionWaitMs) : elapsed(now_ms, t01_ms_, kAdmissionWaitMs))) {
        // The window ended: disconnect / reconnect, or admission_wait_s. §7.7:
        // after a T02 DEFINITE_NOT_WRITTEN the reason is journal_write_failed.
        const uint8_t reason = t02_failed_         ? OtaCodes::kReasonJournalWriteFailed
                               : !sameConnection(s) ? OtaCodes::kReasonAdmissionInterrupted
                                                    : OtaCodes::kReasonAdmissionTimeout;
        st = failAdmission(reason, "T03",
                           t02_failed_                ? "journal_write_failed"
                           : reason == OtaCodes::kReasonAdmissionInterrupted ? "admission_interrupted"
                                                                             : "admission_timeout");
      }
      break;
    case OtaCodes::kPhaseAuthorized:
      if (thisBoot && start_timer_ && x_ != nullptr) {
        break;  // the executor's (execute()): T05 / T04 with its exact position
      } else if (!thisBoot && !recoverEarlier) {
        st.row = "R-U";
      } else if (!thisBoot || !start_timer_) {
        // R-A2: authorized in an earlier boot; the bytes written are unknown.
        st = write("R-A2", "interrupted", false,
                   buildFailed(j_, OtaCodes::kFailedDownload, OtaCodes::kReasonInterrupted, false, 0, boot_, text_,
                               parsed_, &scratch_));
      } else if (elapsed(now_ms, t02_ms_, start_within_ms_)) {
        // §8.2: esp_ota_begin did not start within start_within_s. No
        // executor is bound in this build, so nothing was written. §8.1 T05
        // "hello reports · restart": DEFINITE_NOT_WRITTEN keeps AUTHORIZED
        // and the timer, so T05 is retried after the retry wait.
        st = write("T05", "install_timeout", false,
                   buildFailed(j_, OtaCodes::kFailedDownload, OtaCodes::kReasonInstallTimeout, true, 0, boot_, text_,
                               parsed_, &scratch_));
        if (st.effect != StepEffect::NotWritten) start_timer_ = false;
      }
      break;
    case OtaCodes::kPhaseConfirmed:
    case OtaCodes::kPhaseDoneFailed:
    case OtaCodes::kPhaseDoneRolledBack:
      // §8.1 T11 "stay; retry": the receipts this boot are in RAM, so a
      // DEFINITE_NOT_WRITTEN is retried after the retry wait, without a new
      // receipt.
      if (same(s.receipts.command_id, r->command_id, 8) && connLive(s))
        st = write("T11", "retired", false, buildRetired(j_, s.receipts.final_mask, s.receipts.protocol_mask, &scratch_));
      break;
    case OtaCodes::kPhaseVerified:
    case OtaCodes::kPhaseSelected:
    case OtaCodes::kPhaseTrial: {
      // VERIFIED of this boot: execute(); SELECTED of this boot: the
      // activation restart; TRIAL of this boot: validate(). An earlier
      // boot's: the post-boot row, decided on the evidence of setBoot()
      // (D-13: the rows that name this boot run once its boot_id exists;
      // the first service() of the boot precedes its first hello).
      const bool earlier = r->phase == OtaCodes::kPhaseTrial ? !same(r->trial_boot_id, boot_, 16) : !thisBoot;
      if (!earlier) break;
      if (recovery_unread_) {
        st.row = "R-U";
        trial_due_ = false;
        break;
      }
      st = postBootRow(boot_run_, boot_od_, &trial_due_);
      break;
    }
    default:
      // NONE, UNRESOLVED (a baseline).
      break;
  }
  // T16 DEFINITE_NOT_WRITTEN: retried here too, under the applied grant of
  // this connection, when no transaction row was due.
  if (st.effect == StepEffect::None && t16_pending_ && grantApplies(s)) st = association(s, t16_run_);
  noteRetry(st.effect, now_ms);
  busy_ = false;
  return st;
}

// ---- Firmware Execution (docs/OTA_FIRMWARE_EXECUTION.md) -------------------------

bool Core::newerGeneration(const Session& s) const {
  const Record* a = associationRecord(j_);
  if (a == nullptr) return false;
  if (t16_pending_ && t16_ord_ > a->assoc_ordinal) return true;  // an adoption whose write failed
  return grantApplies(s) && s.grant.ordinal > a->assoc_ordinal;
}

// §5.4's position of this boot's transfer for `r` (AUTHORIZED / VERIFIED of
// this boot); false: none (an earlier boot's AUTHORIZED is unknown bytes).
bool Core::execProgress(const Record& r, ExecProgress* p) const {
  std::memset(p, 0, sizeof *p);
  if (r.phase != OtaCodes::kPhaseAuthorized && r.phase != OtaCodes::kPhaseVerified) return false;
  const bool thisBoot = boot_known_ && same(r.admit_boot_id, boot_, 16);
  if (!thisBoot) {
    // The earlier boot may have written any prefix: download, bytes omitted
    // (as R-A2). VERIFIED stays not unswitched.
    p->phase = OtaCodes::kFailedDownload;
    p->bytes_known = false;
    return true;
  }
  if (r.phase == OtaCodes::kPhaseVerified) {
    p->phase = OtaCodes::kFailedVerify;
    p->bytes_known = true;
    p->bytes = r.artifact_size;
    p->unswitched = verified_here_ && !switched_;
    return true;
  }
  if (x_failed_) {
    p->phase = x_failure_.phase;
    p->bytes_known = x_failure_.bytes_known;
    p->bytes = x_failure_.bytes;
  } else if (x_ == nullptr || !x_->started()) {
    p->phase = OtaCodes::kFailedDownload;  // nothing written yet
    p->bytes_known = true;
  } else {
    p->phase = x_->phase();
    p->bytes_known = x_->bytesKnown();
    p->bytes = x_->bytes();
  }
  return true;
}

// T05: the decided failure, written now or retried as is (§8.1 "hello
// reports"). The slot write is already aborted (Transfer::fail / cancel).
Step Core::failExec(const OtaExec::Failure& f) {
  if (x_ != nullptr && x_->started() && x_->status() != OtaExec::Status::Failed) x_->cancel();
  x_failed_ = true;
  x_failure_ = f;
  Step st = write("T05", failedReasonToken(f.reason), false,
                  buildFailed(j_, f.phase, f.reason, f.bytes_known, f.bytes, boot_, text_, parsed_, &scratch_));
  if (st.effect == StepEffect::Written || st.effect == StepEffect::Inconsistent) {
    x_failed_ = false;
    start_timer_ = false;
  }
  return st;
}

void Core::activate(int slot, uint32_t now_ms) {
  act_ = true;
  act_slot_ = slot;
  act_ms_ = now_ms;
}

Step Core::execute(const Session& s, uint32_t now_ms) {
  if (busy_ || !initialized_ || halted_ || x_ == nullptr || !boot_known_ || act_) return kNone;
  const Record* r = selectedRecord(j_);
  if (r == nullptr || !same(r->admit_boot_id, boot_, 16) || !retryDue(now_ms)) return kNone;
  Step st = kNone;
  busy_ = true;
  if (r->phase == OtaCodes::kPhaseAuthorized && start_timer_) st = executeAuthorized(s, now_ms);
  else if (r->phase == OtaCodes::kPhaseVerified && verified_here_ && !switched_) st = executeSwitch(s, now_ms);
  if (halted_) x_->cancel();  // UNCERTAIN / invariant: nothing stays open
  noteRetry(st.effect, now_ms);
  busy_ = false;
  return st;
}

Step Core::executeAuthorized(const Session& s, uint32_t now_ms) {
  const Record& r = *selectedRecord(j_);
  if (x_failed_) return failExec(x_failure_);  // the decided reason, as is
  ExecProgress pos;
  execProgress(r, &pos);
  if (newerGeneration(s)) {
    // §5.4 / T05 "generation change": stop at this block boundary.
    const OtaExec::Failure f = {pos.phase, OtaCodes::kReasonGenerationReplaced, pos.bytes_known, pos.bytes};
    return failExec(f);
  }
  Step st = kNone;
  st.row = "T02";
  if (!x_->started()) {
    // §8.2: esp_ota_begin (the erase) only after T02 is DURABLE (it is: the
    // record is AUTHORIZED with `accepted`) and within start_within_s.
    if (elapsed(now_ms, t02_ms_, start_within_ms_)) {
      const OtaExec::Failure f = {OtaCodes::kFailedDownload, OtaCodes::kReasonInstallTimeout, true, 0};
      return failExec(f);
    }
    if (!x_->start(r)) return failExec(x_->failure());
    st.why = "begin";
    return st;
  }
  if (elapsed(now_ms, t02_ms_, install_within_ms_)) {
    // §8.2: install_within_s is checked at every block and before T04.
    const OtaExec::Failure f = {pos.phase, OtaCodes::kReasonInstallTimeout, pos.bytes_known, pos.bytes};
    return failExec(f);
  }
  switch (x_->step(r)) {
    case OtaExec::Status::Idle:
    case OtaExec::Status::Busy: return st;
    case OtaExec::Status::Failed: return failExec(x_->failure());
    case OtaExec::Status::Verified: break;
  }
  // T04: D1-D7 passed; raw otadata must equal the T01 snapshot.
  OtadataEvidence now;
  std::memset(&now, 0, sizeof now);
  x_->flash().otadata(&now);
  if (!OtaSwitch::snapshotMatches(r, now)) {
    const OtaExec::Failure f = {OtaCodes::kFailedVerify, OtaCodes::kReasonOtadataChanged, true, r.artifact_size};
    return failExec(f);
  }
  // §8.2 "before T04", on the clock as it is now: this unit read the last
  // block back, ran D3-D7 and read otadata since `now_ms` (acceptance F3).
  if (elapsed(clock_(), t02_ms_, install_within_ms_)) {
    const OtaExec::Failure f = {OtaCodes::kFailedVerify, OtaCodes::kReasonInstallTimeout, true, r.artifact_size};
    return failExec(f);
  }
  st = write("T04", "verified", false, buildVerified(j_, &scratch_));
  if (st.effect == StepEffect::Written) {
    // The switch is the next call's: a grant processed in between meets
    // §5.4's VERIFIED row (set_boot not called), and the last guard runs
    // immediately before set_boot with no input between them.
    verified_here_ = true;
    switched_ = false;
  }
  if (st.effect == StepEffect::NotWritten || st.effect == StepEffect::Inconsistent) {
    // §8.1 T04 DEFINITE: no set_boot; T05 when writable (retried by the wait).
    x_failed_ = true;
    x_failure_.phase = OtaCodes::kFailedVerify;
    x_failure_.reason = OtaCodes::kReasonJournalWriteFailed;
    x_failure_.bytes_known = true;
    x_failure_.bytes = r.artifact_size;
  }
  return st;
}

// VERIFIED of this boot, set_boot not yet called (the call after T04). One
// task: no grant, `ota` or receipt runs between this last guard and
// set_boot (the switch mutex of §5.4 / §8.2); a grant before it has already
// ended the transaction by T16 (§5.4 row 3), or is seen here.
Step Core::executeSwitch(const Session& s, uint32_t now_ms) {
  const Record& r = *selectedRecord(j_);
  const uint32_t size = r.artifact_size;
  if (!x_failed_) {
    // The last guard (§8.2): immediately before set_boot, on the clock as
    // it is now.
    if (elapsed(clock_(), t02_ms_, install_within_ms_)) {
      x_failed_ = true;
      x_failure_.reason = OtaCodes::kReasonInstallTimeout;
    } else if (newerGeneration(s)) {
      x_failed_ = true;
      x_failure_.reason = OtaCodes::kReasonGenerationReplaced;
    }
    x_failure_.phase = OtaCodes::kFailedSwitch;
    x_failure_.bytes_known = true;
    x_failure_.bytes = size;
  }
  if (x_failed_) return failExec(x_failure_);
  switched_ = true;
  const bool ok = x_->flash().setBoot();
  OtadataEvidence now;
  std::memset(&now, 0, sizeof now);
  x_->flash().otadata(&now);
  const OtaSwitch::Verdict v = OtaSwitch::classify(r, now);
  Step st = kNone;
  if (OtaSwitch::selectedNew(v)) {
    // T06 (set_boot OK and the predicted entry {pred_seq, NEW}), or T07's
    // "SEL with state NEW -> as T06" after an error return.
    st = write(ok ? "T06" : "T07", "selected", false, buildSelected(j_, text_, parsed_, &scratch_));
    if (st.effect == StepEffect::Written) {
      activate(1, now_ms);  // publish `installed`, wait <= 10 s for its receipt
      return st;
    }
  } else if (v.cls == OtaSwitch::Class::NoSel) {
    // Positive non-selection witness: nothing was or can be selected.
    st = write("T07", "switch_rejected", false,
               buildFailed(j_, OtaCodes::kFailedSwitch, OtaCodes::kReasonSwitchRejected, true, size, boot_, text_,
                           parsed_, &scratch_));
    if (st.effect == StepEffect::Written) {
      activate(2, now_ms);
      return st;
    }
  } else {
    const uint8_t reason = v.cls == OtaSwitch::Class::Foreign ? OtaCodes::kUnresForeignOtadata
                           : v.cls == OtaSwitch::Class::Sel   ? OtaCodes::kUnresUnclassified
                                                              : OtaCodes::kUnresSwitchAmbiguous;
    st = write("T07", OtaSwitch::className(v.cls), false, buildUnresolved(j_, reason, &scratch_));
    if (st.effect == StepEffect::Written) {
      activate(-1, now_ms);  // no event: restart at once
      return st;
    }
  }
  // §8.1 T06 / T07: any write that is not DURABLE after set_boot restarts
  // now; recovery decides from the record and the physical evidence. A
  // boot-state restart, never a storage one (PB-7).
  st.effect = StepEffect::Restart;
  haltFor(Cause::Mandatory);
  return st;
}

// ---- Post-boot validation, confirmation and recovery (docs/OTA_POST_BOOT_RECOVERY.md)

void Core::bindBoot(BootControl* bc, uint32_t (*now_ms)(), const char* fw_version, const char* fw_build_hash,
                    bool (*app_ready)()) {
  boot_ctl_ = now_ms != nullptr ? bc : nullptr;
  boot_clock_ = boot_ctl_ != nullptr ? now_ms : nullptr;
  app_ready_ = boot_ctl_ != nullptr ? app_ready : nullptr;
  snapshotText(fw_version, boot_ver_);
  snapshotText(fw_build_hash, boot_build_);
}

// The §9.3 row of an earlier boot's VERIFIED / SELECTED / TRIAL record on
// `run` / `otadata`, and its one write. A row that names this boot waits
// while the boot_id is unknown (recoverEarly). `trial_due`: R-P2 is decided
// and its TRIAL not yet written (local safety then waits for it).
Step Core::postBootRow(const RunningEvidence& run, const OtadataEvidence& otadata, bool* trial_due) {
  const Record* r = selectedRecord(j_);
  *trial_due = false;
  if (r == nullptr) return kNone;
  const OtaPostBoot::Decision d = OtaPostBoot::decide(*r, run, otadata);
  Step st = kNone;
  st.row = OtaPostBoot::rowName(d.row);
  if (d.row == OtaPostBoot::Row::None) return kNone;
  if (d.row == OtaPostBoot::Row::RU) {
    pb_unread_ = true;
    st.why = "evidence_unavailable";
    return st;
  }
  if (d.needs_boot && !boot_known_) {
    *trial_due = d.row == OtaPostBoot::Row::RP2;
    st.why = "awaits_boot_id";
    return st;
  }
  const uint32_t size = r->artifact_size;
  switch (d.write) {
    case OtaPostBoot::Write::Unresolved:
      st = write(st.row, "unresolved", false, buildUnresolved(j_, d.unres_reason, &scratch_));
      break;
    case OtaPostBoot::Write::Failed:
      st = write(st.row, "interrupted_before_switch", false,
                 buildFailed(j_, OtaCodes::kFailedSwitch, OtaCodes::kReasonInterruptedBeforeSwitch, true, size, boot_,
                             text_, parsed_, &scratch_));
      break;
    case OtaPostBoot::Write::Trial:
      // PB-1: the TRIAL deferred to the first CONNACK is a trial of THIS
      // boot and is bounded by its deadline. Once the deadline passed, no
      // TRIAL is written: the record stays SELECTED, validate()'s local
      // safety decides, and the next boot's row reports what it observes
      // (never a late trial boot_id). (§9.4 is selected only once no R-P2
      // is due before the deadline, so it never precedes a timely T08.)
      if (deadlinePassed()) {
        *trial_due = false;
        st.why = "trial_deadline";
        break;
      }
      st = write(st.row, "trial", false, buildTrial(j_, boot_, text_, parsed_, &scratch_));
      // §7.7 / T08: even DEFINITE_NOT_WRITTEN ends this boot's trial.
      // Only waiting for a boot_id may defer T08; a failed write cannot be
      // retried into a later confirmation in this boot. The running image
      // is the pending candidate: a boot-state restart (PB-7).
      if (st.effect != StepEffect::Written) {
        st.effect = StepEffect::Restart;
        haltFor(Cause::Mandatory);
      }
      break;
    case OtaPostBoot::Write::Confirmed:
      st = write(st.row, "confirmed", false, buildConfirmed(j_, boot_, reset_, text_, parsed_, &scratch_));
      break;
    case OtaPostBoot::Write::RolledBack:
      st = write(st.row, rollbackReasonToken(d.rollback_reason), false,
                 buildRolledBack(j_, d.rollback_reason, d.dest_img_state, boot_, text_, parsed_, &scratch_));
      break;
    case OtaPostBoot::Write::None: break;
  }
  return st;
}

Step Core::recoverEarly(const RunningEvidence& run, const OtadataEvidence& otadata) {
  if (busy_ || !initialized_ || halted_ || early_done_) return kNone;
  busy_ = true;
  early_done_ = true;
  // What the running image is, as observed now; inconclusive stays Unknown
  // and validate() observes again (never "not pending" by default).
  sup_ = OtaPostBoot::supervision(run, otadata);
  // §9.1: before MQTT. Every record found here is an earlier boot's (this
  // boot has written nothing yet, and its boot_id does not exist).
  const Step st = postBootRow(run, otadata, &trial_due_);
  busy_ = false;
  return st;
}

// Trial health (PB-2): the Hub answered this boot's hello (which reports the
// running identity, `provisioned` and `cfg`) in THIS connection with a grant
// that is GRANTED (§5.9: ota_v 1, registration active, authority ok), the
// grant is no fence verdict against the record's association (§5.3), and
// the owner reports the application locally ready (the configuration a
// previously configured node had at T01 is loaded and its runtime started).
// A challenge, a CONNACK, a recovery_pending / unknown registration, a
// non-ok authority, a fence or a lost configuration is not health.
bool Core::trialHealthy(const Session& s, const Record& r) const {
  return granted(s) && ramFence(s) == 0 && (r.life_flags & kFences) == 0 && app_ready_ != nullptr && app_ready_();
}

void Core::reassessAfter(uint32_t now_ms, uint32_t wait_ms) {
  pb_at_ms_ = now_ms;
  pb_wait_ms_ = wait_ms;
}

// The trial deadline on the clock as it is now; once passed, passed for the
// rest of the boot (a wrap of the 32-bit clock cannot reopen it).
bool Core::deadlinePassed() {
  if (!deadline_passed_ && boot_clock_ != nullptr && elapsed(boot_clock_(), 0, kTrialDeadlineMs))
    deadline_passed_ = true;
  return deadline_passed_;
}

void Core::haltFor(Cause c) {
  halted_ = true;
  if (c == Cause::Mandatory) cause_ = Cause::Mandatory;
  else if (cause_ == Cause::None) cause_ = Cause::Storage;
}

Step Core::validate(const Session& s, uint32_t /*now_ms*/) {
  if (busy_ || !initialized_ || halted_ || boot_ctl_ == nullptr || !early_done_ ||
      sup_ == OtaPostBoot::Supervision::NotPending)
    return kNone;
  // The deadline and every pacing decision on the clock as it is now.
  const uint32_t now = boot_clock_();
  if (pb_wait_ms_ != 0 && !elapsed(now, pb_at_ms_, pb_wait_ms_)) return kNone;
  pb_wait_ms_ = 0;
  busy_ = true;
  Step st = kNone;
  RunningEvidence run;
  OtadataEvidence od;
  std::memset(&run, 0, sizeof run);
  std::memset(&od, 0, sizeof od);
  if (sup_ == OtaPostBoot::Supervision::Unknown) {
    // Settle what the running image is before anything else; a read that
    // fails again waits, it never ends the supervision.
    boot_ctl_->observe(&run, &od);
    sup_ = OtaPostBoot::supervision(run, od);
    if (sup_ != OtaPostBoot::Supervision::Pending) {
      st.row = "supervision";
      st.why = sup_ == OtaPostBoot::Supervision::NotPending ? "not_pending" : "evidence_unavailable";
      if (sup_ == OtaPostBoot::Supervision::Unknown) reassessAfter(now, kReobserveMs);
      busy_ = false;
      return st;
    }
  }
  const Record* r = selectedRecord(j_);
  const bool trialHere =
      r != nullptr && boot_known_ && r->phase == OtaCodes::kPhaseTrial && same(r->trial_boot_id, boot_, 16);
  const bool expired = deadlinePassed();
  if (reject_) {
    // T10 / §9.4 was selected this boot: only the rollback is pursued, on
    // fresh evidence (a hold's backoff, a retry's wait elapsed above).
    st = rollbackOrHold(trialHere ? "T10" : "local_safety", "reassess", now);
  } else if (trialHere) {
    if (expired) {
      st = rollbackOrHold("T10", "trial_deadline", now);
    } else if (trialHealthy(s, *r)) {
      boot_ctl_->observe(&run, &od);
      const OtaPostBoot::Guard g = OtaPostBoot::confirmGuards(*r, boot_, run, od, boot_ver_, boot_build_);
      if (g == OtaPostBoot::Guard::Unavailable) {
        // Neither passed nor failed: no mark, observe again (deadline bounds it).
        st.row = "T09";
        st.why = OtaPostBoot::guardName(g);
        reassessAfter(now, kReobserveMs);
      } else if (g != OtaPostBoot::Guard::Ok) {
        st = rollbackOrHold("T10", OtaPostBoot::guardName(g), now);
      } else if (deadlinePassed()) {
        st = rollbackOrHold("T10", "trial_deadline", boot_clock_());
      } else {
        st = confirmTrial(s);
      }
    }
  } else if (!(trial_due_ && !expired)) {
    // §9.4 / §5.5.6: not a TRIAL of this boot, and no R-P2 still due.
    st = rollbackOrHold("local_safety", "not_this_boots_trial", now);
  }
  busy_ = false;
  return st;
}

// T09: the guards held just now. The decision boundary: the deadline, the
// local readiness and the owner's authority barrier (no Wi-Fi loss pending,
// the live connection is still the grant's) are sampled again immediately
// before the call; a loss after this point cannot be excluded by any check
// (the grant answered a hello of this connection, which is the evidence).
// Mark valid, then observe; CONFIRMED only on the positive observation. Any
// other result: no write, restart (§8.1 T09, §7.7: "T09 not written after
// an observed VALID: restart; recovery confirms from a positive observation
// (R-P3)").
Step Core::confirmTrial(const Session& s) {
  const Record* r = selectedRecord(j_);
  if (r == nullptr || deadlinePassed() || !trialHealthy(s, *r) || !stillCurrent(s)) {
    // Health no longer holds at the boundary: no decision this pass.
    const Step none = {StepEffect::None, "T09", "health_lost_at_boundary"};
    return none;
  }
  Step st = {StepEffect::Restart, "T09", "not_observed"};
  const bool ok = boot_ctl_->markValid();
  RunningEvidence run;
  OtadataEvidence od;
  std::memset(&run, 0, sizeof run);
  std::memset(&od, 0, sizeof od);
  boot_ctl_->observe(&run, &od);
  r = selectedRecord(j_);
  if (ok && r != nullptr && OtaPostBoot::confirmObserved(*r, run, od)) {
    st = write("T09", "confirmed", false, buildConfirmed(j_, boot_, reset_, text_, parsed_, &scratch_));
    if (st.effect == StepEffect::Written) {
      sup_ = OtaPostBoot::Supervision::NotPending;
      return st;
    }
  } else if (!ok) {
    st.why = "mark_valid_failed";
  }
  st.effect = StepEffect::Restart;
  haltFor(Cause::Mandatory);
  return st;
}

// T10 and §9.4 (PB-5): never confirm. On evidence observed now:
//   * unavailable: no decision, observe again after kReobserveMs;
//   * not pending: the supervision ends;
//   * unsafe (the call would not invalidate the running entry, the
//     alternate is not a distinct selectable slot, or the pinned feasibility
//     check says no): hold pending, refuse OTA, report once; reassess with
//     a backoff of kRetryFirstMs doubling to kRetryMaxMs, never a mark;
//   * safe: call mark-invalid. It returns only on failure on the device (a
//     host model returns true for the restart it recorded). After a failure
//     the raw entries are observed again:
//       - both byte-identical to just before the call: a definite failure;
//         retried (with every precondition re-checked) after kRetryFirstMs,
//         at most kRollbackAttempts calls, then a restart: the bootloader
//         aborts the pending entry and the verified alternate boots;
//       - anything else (INVALID landed without the reboot, erased, torn,
//         unreadable): uncertain; restart at once and never call again.
//     Neither is a rollback outcome: the next boot's §9.3 row decides it
//     from observation (R-P4 / R-P5 / R-P7).
Step Core::rollbackOrHold(const char* row, const char* why, uint32_t now_ms) {
  Step st = {StepEffect::None, row, why};
  reject_ = true;  // selected: T09 is closed for this boot
  RunningEvidence run;
  OtadataEvidence od;
  std::memset(&run, 0, sizeof run);
  std::memset(&od, 0, sizeof od);
  boot_ctl_->observe(&run, &od);
  const OtaPostBoot::Rollback c = OtaPostBoot::rollbackCheck(run, od);
  if (c == OtaPostBoot::Rollback::NotPending) {
    sup_ = OtaPostBoot::Supervision::NotPending;  // nothing to decide any more
    hold_ = false;
    st.why = "not_pending";
    return st;
  }
  if (c == OtaPostBoot::Rollback::Unavailable) {
    st.why = "evidence_unavailable";
    reassessAfter(now_ms, kReobserveMs);
    return st;
  }
  if (c == OtaPostBoot::Rollback::Unsafe || !boot_ctl_->rollbackPossible()) {
    if (!hold_) {
      boot_ctl_->onRollbackHold();
      hold_ = true;
      hold_wait_ms_ = 0;
      ++n_.rollback_hold;
    }
    hold_wait_ms_ = hold_wait_ms_ == 0 ? kRetryFirstMs
                    : hold_wait_ms_ >= kRetryMaxMs / 2 ? kRetryMaxMs
                                                       : hold_wait_ms_ * 2;
    reassessAfter(now_ms, hold_wait_ms_);
    st.why = "rollback_not_possible";
    return st;
  }
  hold_ = false;
  const OtadataEvidence before = od;
  if (boot_ctl_->rollback()) {
    st.effect = StepEffect::Restart;  // a host model: the device restarts into the other image now
    haltFor(Cause::Mandatory);
    return st;
  }
  boot_ctl_->observe(&run, &od);
  const bool unchanged = od.read_ok && std::memcmp(od.entry, before.entry, sizeof od.entry) == 0;
  if (unchanged && ++rb_failed_ < kRollbackAttempts) {
    st.why = "rollback_failed_retry";
    reassessAfter(now_ms, kRetryFirstMs);
    return st;
  }
  st.why = unchanged ? "rollback_failed_restart" : "rollback_uncertain_restart";
  st.effect = StepEffect::Restart;
  haltFor(Cause::Mandatory);
  return st;
}

bool Core::healthObservationDue(uint32_t now_ms) const {
  if (!beacon_armed_ || beacon_n_ >= kHealthCount || elapsed(now_ms, beacon_ms_, kHealthWindowMs)) return false;
  if (!elapsed(now_ms, beacon_ms_, kHealthFirstMs)) return false;
  return beacon_n_ == 0 || elapsed(now_ms, beacon_last_ms_, kHealthEveryMs);
}

bool Core::healthUptimeNew(uint32_t uptime_s) const { return beacon_n_ == 0 || uptime_s > beacon_up_; }

void Core::healthObservationSent(uint32_t now_ms, uint32_t uptime_s) {
  if (beacon_n_ < kHealthCount) ++beacon_n_;
  beacon_last_ms_ = now_ms;
  if (uptime_s > beacon_up_) beacon_up_ = uptime_s;
}

bool Core::activationRestartDue(const Session& s, uint32_t now_ms) const {
  if (!act_) return false;
  if (act_slot_ < 0) return true;
  const Record* r = selectedRecord(j_);
  if (r != nullptr && (finalMask(s, *r) & (1u << act_slot_)) != 0) return true;
  return elapsed(now_ms, act_ms_, kSelectedReceiptWaitMs);
}

bool Core::progressDue(const Session& s, uint32_t now_ms) const {
  const Record* r = selectedRecord(j_);
  if (halted_ || x_ == nullptr || r == nullptr || r->phase != OtaCodes::kPhaseAuthorized || !start_timer_ ||
      x_->status() != OtaExec::Status::Busy || !boot_known_ || !same(r->admit_boot_id, boot_, 16) ||
      !evidenceFlows(s))
    return false;
  // Rate-limited per connection; a new connection starts afresh (§4.5.8:
  // nothing queued survives a reconnect).
  return prog_conn_ != s.conn.conn_seq || elapsed(now_ms, prog_ms_, kProgressEveryMs);
}

size_t Core::progress(char* out, size_t cap, Parsed& scratch) const {
  const Record* r = selectedRecord(j_);
  if (r == nullptr || x_ == nullptr || r->phase != OtaCodes::kPhaseAuthorized) return 0;
  char cmd[21], gen[37];
  idText("cmd_", r->command_id, 8, cmd);
  idText("gen_", r->txn_generation, 16, gen);
  const OtaProtocol::ReplyHead h = {cmd, gen, r->op_seq};
  return OtaProtocol::encodeProgress(h, x_->bytes(), r->artifact_size, out, cap, scratch);
}

void Core::progressSent(const Session& s, uint32_t now_ms) {
  prog_conn_ = s.conn.conn_seq;
  prog_ms_ = now_ms;
}

bool Core::admissionRequestDue(const Session& s, uint32_t now_ms) const {
  const Record* r = selectedRecord(j_);
  if (halted_ || r == nullptr || r->phase != OtaCodes::kPhaseAdmitRequested || !window_ || t02_failed_ ||
      t03_reason_ != 0 || !mayExecute(s, *r) || !sameConnection(s))
    return false;
  if (!sent_) return !elapsed(now_ms, t01_ms_, kAdmissionWaitMs);
  if (elapsed(now_ms, first_send_ms_, kAdmissionWaitMs)) return false;  // never extended
  return replay_ || elapsed(now_ms, last_send_ms_, kAdmissionResendMs);
}

size_t Core::admissionRequest(char* out, size_t cap, Parsed& scratch) const {
  const Record* r = selectedRecord(j_);
  if (r == nullptr || r->phase != OtaCodes::kPhaseAdmitRequested) return 0;
  char cmd[21], gen[37], fp[65], boot[33], sn[33], nonce[33], src[65], ver[33], build[41];
  idText("cmd_", r->command_id, 8, cmd);
  idText("gen_", r->txn_generation, 16, gen);
  idText("", r->fingerprint, 32, fp);
  idText("", r->admit_boot_id, 16, boot);
  idText("", r->session_nonce, 16, sn);
  idText("", r->admission_nonce, 16, nonce);
  idText("", r->source_sha256, 32, src);
  OtaProtocol::AdmissionRequest q;
  q.op.command_id = cmd;
  q.op.node_generation = gen;
  q.op.op_seq = r->op_seq;
  q.fingerprint = fp;
  q.boot_id = boot;
  q.session_nonce = sn;
  q.admission_nonce = nonce;
  q.source_slot = slotToken(r->source_slot);
  q.source.fw_version = label(r->source_version, ver);
  q.source.fw_build_hash = label(r->source_build_hash, build);
  q.source.app_sha256 = src;
  q.source.image_len = r->source_len;
  q.dest_slot = slotToken(r->dest_slot);
  if (q.source_slot == nullptr || q.dest_slot == nullptr) return 0;
  return OtaProtocol::encodeAdmissionRequest(q, out, cap, scratch);
}

void Core::admissionRequestSent(uint32_t now_ms) {
  if (!sent_) first_send_ms_ = now_ms;
  sent_ = true;
  replay_ = false;
  last_send_ms_ = now_ms;
}

void Core::replayRequested(uint32_t /*now_ms*/) {
  const Record* r = selectedRecord(j_);
  if (r == nullptr) return;
  if (r->phase == OtaCodes::kPhaseAdmitRequested) replay_ = sent_;  // within the window only (admissionRequestDue)
  else if (r->phase != OtaCodes::kPhaseNone) ev_kick_ = true;       // the lowest non-final slot, now
}

int Core::eventDue(const Session& s, uint32_t now_ms) const {
  const Record* r = selectedRecord(j_);
  if (halted_ || r == nullptr || r->phase == OtaCodes::kPhaseNone || !evidenceFlows(s)) return -1;
  trackConnection(s);
  const uint8_t present = presentMask(*r);
  const uint8_t need = static_cast<uint8_t>(ev_need_ & present);
  for (int i = 0; i < 3; ++i)
    if ((need & (1u << i)) != 0) return i;  // a staged receipt's `need`: republish, final or not
  const uint8_t open = static_cast<uint8_t>(present & ~finalMask(s, *r));
  int slot = -1;
  for (int i = 0; i < 3 && slot < 0; ++i)
    if ((open & (1u << i)) != 0) slot = i;
  if (slot < 0) return -1;
  if (ev_kick_ || !ev_sent_ || slot != ev_slot_) return slot;
  return elapsed(now_ms, ev_last_ms_, ev_wait_ms_) ? slot : -1;
}

size_t Core::eventBytes(int slot, char* out, size_t cap, Parsed& scratch) {
  const Record* r = selectedRecord(j_);
  if (r == nullptr || slot < 0 || slot > 2) return 0;
  const size_t n = encodeSlot(*r, slot, out, cap, scratch);
  uint8_t digest[32];
  if (n != 0) {
    OtaProtocol::Sha256 h;
    h.update(out, n);
    h.finish(digest);
  }
  if (n == 0 || !same(digest, r->slots[slot].payload_sha256, 32)) {
    // §4.5.7: nothing is published; the record is reported inconsistent.
    ++n_.event_encoding_mismatch;
    ++n_.inconsistent;
    return 0;
  }
  return n;
}

void Core::eventSent(int slot, uint32_t now_ms) {
  if (slot < 0 || slot > 2) return;
  const uint8_t bit = static_cast<uint8_t>(1u << slot);
  if ((ev_need_ & bit) != 0) {
    ev_need_ = static_cast<uint8_t>(ev_need_ & ~bit);
    return;  // a republish on request does not move the stop-and-wait slot
  }
  if (ev_sent_ && slot == ev_slot_ && !ev_kick_)
    ev_wait_ms_ = ev_wait_ms_ * 2 > kEventResendMaxMs ? kEventResendMaxMs : ev_wait_ms_ * 2;
  else
    ev_wait_ms_ = kEventResendFirstMs;
  ev_kick_ = false;
  ev_sent_ = true;
  ev_slot_ = slot;
  ev_last_ms_ = now_ms;
}

uint8_t Core::ramFence(const Session& s) const {
  if (t16_pending_) {
    const uint8_t v = verdict(associationRecord(j_), t16_gen_, t16_ord_);
    if (v != 0) return v;  // a fence whose write failed: this boot, until written
  }
  return connLive(s) && ram_fence_conn_ == s.conn.conn_seq ? ram_fence_ : 0;
}

const char* stageName(Stage s) {
  switch (s) {
    case Stage::Halted: return "halted";
    case Stage::Busy: return "busy";
    case Stage::Gate: return "gate";
    case Stage::NotOta: return "not_ota";
    case Stage::Schema: return "schema";
    case Stage::Decode: return "decode";
    case Stage::Uninitialized: return "uninitialized";
    case Stage::Step2: return "step2";
    case Stage::Fingerprint: return "fingerprint";
    case Stage::Authorized: return "authorized";
    case Stage::Nonce: return "nonce";
    case Stage::Revoked: return "revoked";
    case Stage::Persist: return "persist";
  }
  return "?";
}

const char* intentName(Intent i) {
  switch (i) {
    case Intent::None: return "none";
    case Intent::Reject: return "reject";
    case Intent::AlreadyCurrent: return "already_current";
    case Intent::Replay: return "replay";
    case Intent::SendAdmissionRequest: return "send_admission_request";
    case Intent::Restart: return "restart";
  }
  return "?";
}

const char* diagnosticName(Diagnostic d) {
  switch (d) {
    case Diagnostic::None: return "none";
    case Diagnostic::LocalFault: return "local_fault";
    case Diagnostic::Inconsistent: return "inconsistent";
  }
  return "?";
}

}  // namespace OtaCore
