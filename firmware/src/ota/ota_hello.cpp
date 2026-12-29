// Session hello. See ota_hello.h.
#include "ota/ota_hello.h"

#include <cstring>

#include "ota/canonical_json.h"
#include "ota/codes.h"

namespace OtaHello {

namespace {

const uint32_t kU31Max = 0x7FFFFFFFu;

void hex(const uint8_t* b, size_t n, char* out) {
  static const char d[] = "0123456789abcdef";
  for (size_t i = 0; i < n; ++i) {
    out[2 * i] = d[b[i] >> 4];
    out[2 * i + 1] = d[b[i] & 15];
  }
  out[2 * n] = '\0';
}

// `prefix` + 2n hex digits into out (NUL-terminated).
void prefixedHex(const char* prefix, const uint8_t* b, size_t n, char* out) {
  const size_t k = std::strlen(prefix);
  std::memcpy(out, prefix, k);
  hex(b, n, out + k);
}

// Code -> §4.2.3 token, or null (encode() then fails: no token, no hello).
const char* imgStateToken(uint8_t code) {
  switch (code) {
    case OtaCodes::kOtaNew: return "new";
    case OtaCodes::kOtaPendingVerify: return "pending_verify";
    case OtaCodes::kOtaValid: return "valid";
    case OtaCodes::kOtaInvalid: return "invalid";
    case OtaCodes::kOtaAborted: return "aborted";
    case OtaCodes::kOtaUndefined: return "undefined";
    case OtaCodes::kImgNoEntry: return "no_entry";
    case OtaCodes::kImgError: return "error";
    default: return nullptr;  // kOtaOther has no img_state token
  }
}

const char* phaseToken(uint8_t code) {
  static const char* const t[] = {"admit_requested", "authorized", "verified", "selected", "trial",
                                  "confirmed", "done_failed", "done_rolled_back", "unresolved"};
  return code >= OtaCodes::kPhaseAdmitRequested && code <= OtaCodes::kPhaseUnresolved ? t[code - 1] : nullptr;
}

const char* problemToken(uint8_t code) {
  static const char* const t[] = {"journal_degraded", "switch_ambiguous", "foreign_otadata",
                                  "identity_mismatch", "selection_contradiction", "unclassified"};
  return code >= 1 && code <= OtaCodes::kUnresolvedReasonMax ? t[code - 1] : nullptr;
}

const char* slotToken(uint8_t slot) {
  if (slot == OtaJournal::kRunningOta0) return "ota_0";
  if (slot == OtaJournal::kRunningOta1) return "ota_1";
  return nullptr;  // §4.2.3 slot: ota_0 or ota_1 only
}

bool txnState(OtaJournal::JournalState s) {
  return s == OtaJournal::JournalState::Active || s == OtaJournal::JournalState::Unresolved ||
         s == OtaJournal::JournalState::Degraded;
}

}  // namespace

void journalView(const OtaJournal::Journal& j, const OtaJournal::RunningEvidence& run, JournalView* out,
                 const OtaJournal::FinalReceipts* receipts, uint8_t ram_fence) {
  std::memset(out, 0, sizeof *out);
  const OtaJournal::DerivedState d = OtaJournal::deriveState(j, run);
  out->state = d.state;
  out->mark_present = d.mark.present;
  out->mark = d.mark.mark;
  out->problem = d.state == OtaJournal::JournalState::Unresolved ? d.problem : 0;
  if (!OtaJournal::recordSelected(d)) return;
  const OtaJournal::Record& r = j.key[d.holder == OtaJournal::Holder::B ? 1 : 0].rec;
  out->assoc = true;
  std::memcpy(out->assoc_generation, r.assoc_generation, 16);
  out->assoc_ordinal = r.assoc_ordinal;
  out->assoc_grant_rev = r.assoc_grant_rev;
  std::memcpy(out->baseline_id, r.baseline_id, 16);
  if (r.life_flags & OtaJournal::kLifeFenceRegression) out->fence = 1;
  else if (r.life_flags & OtaJournal::kLifeFenceConflict) out->fence = 2;
  else out->fence = ram_fence;  // §5.3 first row: a verdict held in RAM
  if (r.phase != OtaCodes::kPhaseNone && txnState(d.state)) {
    out->txn = true;
    std::memcpy(out->command_id, r.command_id, 8);
    out->op_seq = r.op_seq;
    out->phase = r.phase;
    // §4.5.1: present slots without a final receipt in this connection.
    const uint8_t final_mask = receipts != nullptr && std::memcmp(receipts->command_id, r.command_id, 8) == 0
                                   ? receipts->final_mask
                                   : 0;
    for (unsigned i = 0; i < 3; ++i)
      if (r.slots[i].kind != OtaCodes::kKindEmpty && (final_mask & (1u << i)) == 0)
        out->pending = static_cast<uint8_t>(out->pending | 1u << i);
  }
}

const char* reasonName(Reason r) {
  switch (r) {
    case Reason::Connect: return "connect";
    case Reason::Retry: return "retry";
    case Reason::Refresh: return "refresh";
  }
  return "?";
}

size_t encode(const OtaJournal::Session& s, uint32_t hello_seq, Reason reason, const uint8_t* challenge,
              const Evidence& e, char* out, size_t cap, OtaProtocol::Parsed& scratch) {
  const JournalView& jv = e.journal;
  const char* slot = slotToken(e.running_slot);
  const char* img = imgStateToken(e.img_state);
  if (slot == nullptr || img == nullptr || e.reset_reason == nullptr || e.fw_version == nullptr ||
      e.fw_build_hash == nullptr || (e.has_cfg && e.cfg_generation == nullptr))
    return 0;

  char node[7], boot[33], nonce[33], chal[33], agen[37], bsl[37], cmd[21];
  hex(s.conn.node_id, 3, node);
  hex(s.conn.boot_id, 16, boot);
  hex(s.conn.session_nonce, 16, nonce);

  OtaProtocol::MessageBuilder m;
  m.addString("msg", "hello");
  m.addUint("session_v", 1);
  m.addString("node_id", node);
  m.addString("boot_id", boot);
  m.addUint("conn_seq", s.conn.conn_seq);
  m.addUint("hello_seq", hello_seq);
  m.addString("session_nonce", nonce);
  m.addString("reason", reasonName(reason));
  if (challenge != nullptr) {
    hex(challenge, 16, chal);
    m.addString("challenge", chal);
  }
  m.addString("reset_reason", e.reset_reason);
  m.addUint("uptime_s", e.uptime_s > kU31Max ? kU31Max : e.uptime_s);
  m.addBool("provisioned", e.provisioned);
  if (e.has_cfg) {
    m.addString("cfg.node_generation", e.cfg_generation);
    m.addUint("cfg.config_version", e.cfg_version);
  }
  if (jv.assoc) {
    prefixedHex("gen_", jv.assoc_generation, 16, agen);
    prefixedHex("bsl_", jv.baseline_id, 16, bsl);
    m.addString("assoc.node_generation", agen);
    m.addUint("assoc.generation_ordinal", jv.assoc_ordinal);
    m.addUint("assoc.grant_rev", jv.assoc_grant_rev);
    m.addString("assoc.baseline_id", bsl);
    if (jv.fence == 1) m.addString("assoc.fence", "regressed");
    else if (jv.fence == 2) m.addString("assoc.fence", "conflict");
  }
  m.addString("running.slot", slot);
  m.addString("running.img_state", img);
  m.addString("running.fw_version", e.fw_version);
  m.addString("running.fw_build_hash", e.fw_build_hash);
  char app[65];
  if (e.identity_known) {  // §10.3 H(R), computed this boot; omitted otherwise (C-4)
    hex(e.app_sha256, 32, app);
    m.addString("running.app_sha256", app);
    m.addUint("running.image_len", e.image_len);
  }
  m.addString("journal.state", OtaJournal::journalStateToken(jv.state));
  if (jv.mark_present) m.addUint("journal.op_seq_mark", jv.mark);
  if (jv.problem != 0) {
    const char* p = problemToken(jv.problem);
    if (p == nullptr) return 0;
    m.addString("journal.problem", p);
  }
  uint32_t pending[3];
  uint8_t npending = 0;
  if (jv.txn) {
    const char* ph = phaseToken(jv.phase);
    if (ph == nullptr) return 0;
    prefixedHex("cmd_", jv.command_id, 8, cmd);
    m.addString("journal.command_id", cmd);
    m.addUint("journal.op_seq", jv.op_seq);
    m.addString("journal.phase", ph);
    for (uint32_t i = 0; i < 3; ++i)
      if (jv.pending & (1u << i)) pending[npending++] = i + 1;
    m.addUintArray("journal.pending", pending, npending);
  }
  static const uint32_t kV1[] = {1};
  m.addUintArray("supports.session", kV1, 1);
  m.addUintArray("supports.ota", kV1, 1);
  m.addUintArray("supports.journal_r", kV1, 1);
  m.addUintArray("supports.journal_w", kV1, 1);
  m.addString("executor", kExecutorToken);

  const size_t n = m.write(out, cap < kHelloCap ? cap : kHelloCap);
  if (n == 0) return 0;
  // The accepted codec decides: anything it refuses is never sent.
  if (OtaProtocol::parse(OtaProtocol::Channel::Hello, out, n, scratch) != OtaProtocol::Error::None ||
      scratch.kind != OtaProtocol::Kind::Hello)
    return 0;
  return n;
}

// ---- scheduler -------------------------------------------------------------------

const uint32_t Scheduler::kRetryFirstMs;
const uint32_t Scheduler::kRetryMaxMs;
const uint32_t Scheduler::kRefreshMs;

Scheduler::Scheduler()
    : conn_(0), seq_(0), last_ms_(0), wait_ms_(kRetryFirstMs), connect_due_(false), now_(false), soon_(false),
      refreshing_(false), exhausted_(false), held_(false), fail_ms_(0) {}

void Scheduler::track(uint32_t conn_seq, uint32_t now_ms) {
  if (conn_seq == conn_) return;
  conn_ = conn_seq;
  seq_ = 0;
  last_ms_ = now_ms;
  wait_ms_ = kRetryFirstMs;
  connect_due_ = conn_seq != 0;
  now_ = false;
  soon_ = false;
  refreshing_ = false;
  held_ = false;
}

void Scheduler::failed(uint32_t now_ms) {
  held_ = true;
  fail_ms_ = now_ms;
}

void Scheduler::onChallenge() {
  if (conn_ != 0) now_ = true;
}

void Scheduler::refreshNow() {
  if (conn_ != 0) soon_ = true;
}

bool Scheduler::due(OtaSession::State state, uint32_t now_ms, Reason* reason) {
  if (conn_ == 0 || exhausted_ || state == OtaSession::State::Disconnected) return false;
  if (held_) {
    if (now_ms - fail_ms_ < kRetryFirstMs) return false;
    held_ = false;
  }
  if (connect_due_) {
    *reason = Reason::Connect;
    return true;
  }
  if (now_) {
    *reason = Reason::Retry;
    return true;
  }
  // §4.5.1 / §5.9: the mode follows the applied grant. A change restarts the
  // interval from now: a new active grant has just answered (next refresh
  // in 300 s); an active grant has just gone (next retry in 15 s).
  if (registered(state) != refreshing_) {
    refreshing_ = registered(state);
    wait_ms_ = refreshing_ ? kRefreshMs : kRetryFirstMs;
    last_ms_ = now_ms;
    if (!soon_) return false;
  }
  if (soon_) {  // §4.4: a journal, baseline, retirement or association change
    *reason = refreshing_ ? Reason::Refresh : Reason::Retry;
    return true;
  }
  if (now_ms - last_ms_ < wait_ms_) return false;
  *reason = refreshing_ ? Reason::Refresh : Reason::Retry;
  return true;
}

bool Scheduler::nextSeq(uint32_t* hello_seq) const {
  if (exhausted_ || seq_ >= kU31Max) return false;
  *hello_seq = seq_ + 1;
  return true;
}

void Scheduler::sent(Reason reason, OtaSession::State state, uint32_t now_ms) {
  ++seq_;
  held_ = false;
  if (seq_ >= kU31Max) exhausted_ = true;  // §4.2.4: no further hello this boot
  last_ms_ = now_ms;
  now_ = false;
  soon_ = false;
  if (reason == Reason::Connect) connect_due_ = false;
  refreshing_ = registered(state);
  if (refreshing_) wait_ms_ = kRefreshMs;
  else if (reason == Reason::Retry && wait_ms_ < kRetryMaxMs)
    wait_ms_ = wait_ms_ * 2 > kRetryMaxMs ? kRetryMaxMs : wait_ms_ * 2;
  else if (reason != Reason::Retry) wait_ms_ = kRetryFirstMs;
}

}  // namespace OtaHello
