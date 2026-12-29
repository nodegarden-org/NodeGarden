// Session/grant lifecycle, step 1. See ota_session.h.
#include "ota/ota_session.h"

#include <cstring>

namespace OtaSession {

using namespace OtaJournal;
using OtaProtocol::Kind;
using OtaProtocol::Parsed;

namespace {

const uint32_t kPos31Max = 0x7FFFFFFFu;

bool same(const uint8_t* a, const uint8_t* b, size_t n) { return std::memcmp(a, b, n) == 0; }

bool allZero(const uint8_t* a, size_t n) {
  for (size_t i = 0; i < n; ++i)
    if (a[i] != 0) return false;
  return true;
}

int nibble(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;  // the v1 domains are lowercase
}

// `n` bytes from exactly 2n lowercase hex characters after `prefix`.
bool hexField(const Parsed& p, const char* path, const char* prefix, size_t n, uint8_t* out) {
  const char* s;
  size_t len;
  const size_t k = std::strlen(prefix);
  if (!p.getString(path, s, len) || len != k + 2 * n || std::memcmp(s, prefix, k) != 0) return false;
  for (size_t i = 0; i < n; ++i) {
    const int hi = nibble(s[k + 2 * i]), lo = nibble(s[k + 2 * i + 1]);
    if (hi < 0 || lo < 0) return false;
    out[i] = static_cast<uint8_t>(hi << 4 | lo);
  }
  return true;
}

bool uintIn(const Parsed& p, const char* path, uint32_t lo, uint32_t hi, uint32_t* out) {
  uint64_t v;
  if (!p.getUint(path, v) || v < lo || v > hi) return false;
  *out = static_cast<uint32_t>(v);
  return true;
}

bool isToken(const Parsed& p, const char* path, const char* tok) {
  const char* s;
  size_t len;
  return p.getString(path, s, len) && len == std::strlen(tok) && std::memcmp(s, tok, len) == 0;
}

bool registration(const Parsed& p, Registration* out) {
  if (isToken(p, "registration", "active")) *out = Registration::Active;
  else if (isToken(p, "registration", "removed")) *out = Registration::Removed;
  else if (isToken(p, "registration", "unknown")) *out = Registration::Unknown;
  else if (isToken(p, "registration", "recovery_pending")) *out = Registration::RecoveryPending;
  else return false;
  return true;
}

bool authority(const Parsed& p, Authority* out) {
  if (isToken(p, "authority", "ok")) *out = Authority::Ok;
  else if (isToken(p, "authority", "fenced_regressed")) *out = Authority::FencedRegressed;
  else if (isToken(p, "authority", "fenced_conflict")) *out = Authority::FencedConflict;
  else if (isToken(p, "authority", "quarantined")) *out = Authority::Quarantined;
  else return false;
  return true;
}

// The grant body below the session head (§4.5.2), every field the node
// keeps. Absent fields stay zero, so two decodes compare field by field.
bool decodeBody(const Parsed& p, AppliedGrant* g) {
  uint32_t v = 0;
  if (!uintIn(p, "grant_rev", 0, kPos31Max, &g->grant_rev) || !registration(p, &g->registration)) return false;
  if (g->registration == Registration::Active) {
    if (!hexField(p, "node_generation", "gen_", 16, g->generation) ||
        !uintIn(p, "generation_ordinal", 1, kPos31Max, &g->ordinal) || !authority(p, &g->authority))
      return false;
  }
  if (p.find("ota_v") >= 0) {
    if (!uintIn(p, "ota_v", 1, 0xFF, &v)) return false;
    g->ota_v = static_cast<uint8_t>(v);
  }
  return true;
}

bool sameBody(const AppliedGrant& a, const AppliedGrant& b) {
  return a.grant_rev == b.grant_rev && a.registration == b.registration && a.authority == b.authority &&
         same(a.generation, b.generation, 16) && a.ordinal == b.ordinal && a.ota_v == b.ota_v;
}

}  // namespace

Tracker::Tracker()
    : s_(), prev_nonce_(), challenge_(), last_conn_seq_(0), begun_(false), live_(false), had_conn_(false),
      has_challenge_(false), blocked_(false), n_() {}

bool Tracker::begin(const uint8_t node_id[3], const uint8_t boot_id[16]) {
  if (begun_ || node_id == nullptr || boot_id == nullptr || allZero(boot_id, 16)) return false;
  std::memcpy(s_.conn.node_id, node_id, 3);
  std::memcpy(s_.conn.boot_id, boot_id, 16);
  begun_ = true;
  return true;
}

void Tracker::clear() {
  live_ = false;
  s_.conn.conn_seq = 0;
  std::memset(s_.conn.session_nonce, 0, sizeof s_.conn.session_nonce);
  std::memset(&s_.grant, 0, sizeof s_.grant);
  std::memset(&s_.receipts, 0, sizeof s_.receipts);
  std::memset(challenge_, 0, sizeof challenge_);
  has_challenge_ = false;
  blocked_ = false;
}

Connect Tracker::onConnected(const uint8_t session_nonce[16]) {
  clear();
  if (!begun_) return Connect::NotBegun;
  if (last_conn_seq_ >= kPos31Max) return Connect::Exhausted;  // sticky for the boot (§4.2.4)
  if (session_nonce == nullptr || allZero(session_nonce, 16)) return Connect::InvalidNonce;
  if (had_conn_ && same(session_nonce, prev_nonce_, 16)) return Connect::NonceReused;
  s_.conn.conn_seq = ++last_conn_seq_;
  std::memcpy(s_.conn.session_nonce, session_nonce, 16);
  std::memcpy(prev_nonce_, session_nonce, 16);
  had_conn_ = true;
  live_ = true;
  return Connect::Connected;
}

void Tracker::onDisconnected() { clear(); }

bool Tracker::noteFinalReceipt(const uint8_t command_id[8], uint8_t slot, bool protocol) {
  if (!live_ || command_id == nullptr || slot > 2) return false;
  FinalReceipts& r = s_.receipts;
  if (!same(r.command_id, command_id, 8)) {  // another transaction: start over
    std::memset(&r, 0, sizeof r);
    std::memcpy(r.command_id, command_id, 8);
  }
  const uint8_t bit = static_cast<uint8_t>(1u << slot);
  if ((r.final_mask & bit) != 0) return false;  // final dominates: the first final stands
  r.final_mask = static_cast<uint8_t>(r.final_mask | bit);
  if (protocol) r.protocol_mask = static_cast<uint8_t>(r.protocol_mask | bit);
  return true;
}

Disposition Tracker::onGrantChannel(const OtaIngress::V1Message& m) {
  if (!live_) return Disposition::NotConnected;
  if (m.channel != OtaProtocol::Channel::Grant || m.parsed == nullptr ||
      m.parsed->error != OtaProtocol::Error::None)
    return Disposition::Invalid;
  const Parsed& p = *m.parsed;
  if (p.kind == Kind::Baseline) return Disposition::NotSession;
  if (p.kind != Kind::Grant && p.kind != Kind::Challenge) return Disposition::Invalid;

  // The session head (§4.5.2, §4.5.13): exactly the live connection.
  uint8_t node_id[3], boot_id[16], nonce[16];
  uint32_t session_v = 0, conn_seq = 0;
  if (!uintIn(p, "session_v", 1, 1, &session_v) || !hexField(p, "node_id", "", 3, node_id) ||
      !hexField(p, "boot_id", "", 16, boot_id) || !uintIn(p, "conn_seq", 1, kPos31Max, &conn_seq) ||
      !hexField(p, "session_nonce", "", 16, nonce)) {
    ++n_.local_fault;
    return Disposition::LocalFault;
  }
  if (!same(node_id, s_.conn.node_id, 3) || !same(boot_id, s_.conn.boot_id, 16) || conn_seq != s_.conn.conn_seq ||
      !same(nonce, s_.conn.session_nonce, 16))
    return Disposition::SessionMismatch;

  if (p.kind == Kind::Challenge) {
    uint8_t c[16];
    if (!hexField(p, "challenge", "", 16, c)) {
      ++n_.local_fault;
      return Disposition::LocalFault;
    }
    std::memcpy(challenge_, c, 16);
    has_challenge_ = true;
    return Disposition::ChallengeStored;
  }

  // C-6: after a protocol error no grant of this connection counts.
  if (blocked_) return Disposition::Blocked;

  AppliedGrant g;
  std::memset(&g, 0, sizeof g);
  if (!decodeBody(p, &g)) {
    ++n_.local_fault;
    return Disposition::LocalFault;
  }
  if (s_.grant.applied) {
    if (g.grant_rev < s_.grant.grant_rev) return Disposition::StaleGrant;
    if (g.grant_rev == s_.grant.grant_rev) {
      if (sameBody(g, s_.grant)) return Disposition::Duplicate;
      // §4.5.2, C-6: not applied, counted, and the applied grant revoked.
      ++n_.protocol_error;
      std::memset(&s_.grant, 0, sizeof s_.grant);
      blocked_ = true;
      return Disposition::ProtocolError;
    }
  }
  g.applied = true;
  std::memcpy(g.boot_id, s_.conn.boot_id, 16);
  g.conn_seq = s_.conn.conn_seq;
  std::memcpy(g.session_nonce, s_.conn.session_nonce, 16);
  s_.grant = g;
  return Disposition::GrantApplied;
}

State Tracker::state() const {
  if (!live_) return State::Disconnected;
  if (blocked_) return State::Blocked;
  const AppliedGrant& g = s_.grant;
  if (!g.applied) return State::HelloWait;
  if (g.registration != Registration::Active) return State::NotAssociated;
  return g.authority == Authority::Ok ? State::Granted : State::Fenced;
}

bool Tracker::challenge(uint8_t out[16]) const {
  if (!has_challenge_) return false;  // clear() resets it whenever live_ drops
  std::memcpy(out, challenge_, 16);
  return true;
}

const char* stateName(State s) {
  switch (s) {
    case State::Disconnected: return "disconnected";
    case State::HelloWait: return "hello_wait";
    case State::Granted: return "granted";
    case State::NotAssociated: return "not_associated";
    case State::Fenced: return "fenced";
    case State::Blocked: return "blocked";
  }
  return "?";
}

const char* connectName(Connect c) {
  switch (c) {
    case Connect::Connected: return "connected";
    case Connect::NotBegun: return "not_begun";
    case Connect::InvalidNonce: return "invalid_nonce";
    case Connect::NonceReused: return "nonce_reused";
    case Connect::Exhausted: return "exhausted";
  }
  return "?";
}

const char* dispositionName(Disposition d) {
  switch (d) {
    case Disposition::NotConnected: return "not_connected";
    case Disposition::Invalid: return "invalid";
    case Disposition::NotSession: return "not_session";
    case Disposition::SessionMismatch: return "session_mismatch";
    case Disposition::StaleGrant: return "stale_grant";
    case Disposition::Duplicate: return "duplicate";
    case Disposition::ProtocolError: return "protocol_error";
    case Disposition::Blocked: return "blocked";
    case Disposition::LocalFault: return "local_fault";
    case Disposition::ChallengeStored: return "challenge_stored";
    case Disposition::GrantApplied: return "grant_applied";
  }
  return "?";
}

}  // namespace OtaSession
