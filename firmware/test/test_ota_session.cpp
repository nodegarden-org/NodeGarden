// Host test: session/grant lifecycle, step 1 (src/ota/ota_session.cpp):
// the live connection identity, grant and challenge acceptance and their
// loss on disconnect, as the OtaJournal::Session that the accepted
// authorizer and OtaCore::Core consume.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_ota_session.cpp
//       src/ota/ota_session.cpp src/ota/ota_core.cpp src/ota/journal_persist.cpp
//       src/ota/journal_build.cpp src/ota/journal_authorize.cpp
//       src/ota/journal_state.cpp src/ota/journal_write.cpp
//       src/ota/journal_select.cpp src/ota/journal_record.cpp
//       src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp
//       -o /tmp/t && /tmp/t
//
// Expectations come from the contract, not from the code under test:
//   §5.9  DISCONNECTED -mqtt up-> HELLO_WAIT; grant(active, ok) -> GRANTED;
//         grant(removed|unknown|recovery_pending) -> NOT_ASSOCIATED;
//         grant(active, fenced_*|quarantined) -> FENCED; a new grant_rev
//         re-evaluates; mqtt down -> DISCONNECTED with nonce, challenge,
//         grant and receipt RAM cleared; execution only in GRANTED, ota_v 1.
//   §4.5.1 a new connection gets a new session_nonce and conn_seq.
//   §4.5.2 acceptance: exact node_id, boot_id, conn_seq, session_nonce;
//         grant_rev not lower than the applied one; an equal grant_rev with
//         another body is a protocol error: not applied, counted, and (C-6)
//         the connection's authority is revoked until a new connection.
//   §4.2.2 / §4.2.3 / D-13 boot_id and session_nonce are hex128, never
//         all zero; §4.3 conn_seq from 1 per boot; §4.2.4 exhaustion stops
//         OTA for the boot.
//   §4.5.13 a matching challenge is kept (the latest) in RAM.
//   §4.5.11 stale challenge / grant / baseline (session mismatch): ignored.
//   §5.3 / C-5: a grant held in RAM that differs from the association
//         silences every `ota` (authorizeOta step 2, not this component).
// Sections:
//   1. initial state and begin(); 2. connection identity; 3. challenge;
//   4. grant variants -> state; 5. session mismatch per field; 6. repeated,
//   stale and conflicting grants; 7. disconnect / reconnect invalidation;
//   8. codec failures, other channels and kinds; 9. the real authorizer
//   (C-5, no authority from a previous connection); 10. the real Core
//   (no execution outside GRANTED, none after reconnect); 11. protocol
//   error (C-6) through authorizeOta, authorizeBaseline and the Core;
//   12. local identifier domains; 13. conn_seq maximum and exhaustion;
//   14. BLOCKED forbids new admissions but not the completion of an
//   already durable I1 (§5.9, §4.5.3, §5.5.4), with a real buildI1 image.
// Every ignored input is checked to leave the Session bytes unchanged.
//
// Exit status: 0 all checks passed, 1 a check failed, 2 setup failed.

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <type_traits>
#include <vector>

#include "ota/codes.h"
#include "ota/journal_authorize.h"
#include "ota/journal_build.h"
#include "ota/journal_record.h"
#include "ota/journal_select.h"
#include "ota/journal_write.h"
#include "ota/ota_core.h"
#include "ota/ota_ingress.h"
#include "ota/ota_session.h"
#include "ota/protocol_v1.h"

using namespace OtaJournal;
using OtaProtocol::Channel;
using OtaProtocol::Parsed;
using OtaSession::Connect;
using OtaSession::Disposition;
typedef OtaSession::State SState;  // OtaJournal has a State too
using OtaSession::Tracker;

static_assert(!std::is_copy_constructible<Tracker>::value, "one session owner");
static_assert(!std::is_copy_assignable<Tracker>::value, "one session owner");

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    std::printf("FAIL %s: %s\n", id.c_str(), what.c_str());
  }
}

static void setupFail(const std::string& what) {
  std::printf("SETUP FAILED: %s\n", what.c_str());
  std::exit(2);
}

// ---- identities ---------------------------------------------------------------

typedef std::vector<uint8_t> Bytes;

static std::string hexOf(const uint8_t* b, size_t n) {
  static const char* d = "0123456789abcdef";
  std::string s;
  for (size_t i = 0; i < n; ++i) {
    s += d[b[i] >> 4];
    s += d[b[i] & 15];
  }
  return s;
}

static Bytes unhexS(const std::string& s) {
  Bytes b;
  for (size_t i = 0; i + 1 < s.size(); i += 2) b.push_back(static_cast<uint8_t>(std::stoi(s.substr(i, 2), nullptr, 16)));
  return b;
}

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}

static const char* kNodeHex = "3c71bf";
static const char* kBootHex = "9f2c4e1a7b3d5f6081a2b3c4d5e6f708";
static const char* kNonce1 = "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f";
static const char* kNonce2 = "a1a2a3a4a5a6a7a8a9aaabacadaeafb0";
static const char* kNonce3 = "0f1e2d3c4b5a69788796a5b4c3d2e1f0";
static const char* kChal1 = "e3b0c44298fc1c149afbf4c8996fb924";
static const char* kChal2 = "00112233445566778899aabbccddeeff";

static const int kGenSeed = 1;   // the record's association (as test_ota_core.cpp)
static const int kGen2Seed = 5;  // another generation
static const uint32_t kOrd = 3;

static std::string genHex(int seed) {
  uint8_t g[16];
  pat(g, seed);
  return "gen_" + hexOf(g, 16);
}

// ---- canonical messages (§4.2.1: sorted keys, no whitespace) -------------------

typedef std::map<std::string, std::string> Fields;  // key -> raw JSON value

static std::string q(const std::string& s) { return "\"" + s + "\""; }
static std::string n(uint64_t v) { return std::to_string(v); }

static std::string canon(const Fields& f) {
  std::string s = "{";
  for (Fields::const_iterator it = f.begin(); it != f.end(); ++it) {
    if (s.size() > 1) s += ",";
    s += q(it->first) + ":" + it->second;
  }
  return s + "}";
}

static Fields head(const char* msg, uint32_t conn_seq, const char* nonce) {
  Fields f;
  f["msg"] = q(msg);
  f["session_v"] = "1";
  f["node_id"] = q(kNodeHex);
  f["boot_id"] = q(kBootHex);
  f["conn_seq"] = n(conn_seq);
  f["session_nonce"] = q(nonce);
  return f;
}

static Fields grantActive(uint32_t conn_seq, const char* nonce, uint32_t rev, int genSeed = kGenSeed,
                          uint32_t ord = kOrd, const char* authority = "ok", bool otaV = true) {
  Fields f = head("grant", conn_seq, nonce);
  f["grant_rev"] = n(rev);
  f["registration"] = q("active");
  f["node_generation"] = q(genHex(genSeed));
  f["generation_ordinal"] = n(ord);
  f["authority"] = q(authority);
  if (otaV) f["ota_v"] = "1";
  return f;
}

static Fields grantOther(uint32_t conn_seq, const char* nonce, uint32_t rev, const char* reg, bool otaV) {
  Fields f = head("grant", conn_seq, nonce);
  f["grant_rev"] = n(rev);
  f["registration"] = q(reg);
  if (otaV) f["ota_v"] = "1";
  return f;
}

static Fields challengeMsg(uint32_t conn_seq, const char* nonce, const char* c) {
  Fields f = head("challenge", conn_seq, nonce);
  f["challenge"] = q(c);
  return f;
}

// One parsed message, kept alive for the duration of a call.
struct Msg {
  std::string topic;
  std::string bytes;
  Parsed parsed;
  OtaIngress::V1Message m;
};

static void build(Msg* x, Channel ch, const std::string& bytes, bool mustParse) {
  x->topic = ch == Channel::Grant ? "nodegarden/session/3c71bf/grant" : "nodegarden/3c71bf/cmd";
  x->bytes = bytes;
  const OtaProtocol::Error e = OtaProtocol::parse(ch, x->bytes.data(), x->bytes.size(), x->parsed);
  if (mustParse && e != OtaProtocol::Error::None)
    setupFail("fixture does not parse (" + std::string(OtaProtocol::errorName(e)) + " " + x->parsed.field + "): " + bytes);
  x->m.channel = ch;
  x->m.topic = x->topic.c_str();
  x->m.data = reinterpret_cast<const uint8_t*>(x->bytes.data());
  x->m.len = x->bytes.size();
  x->m.parsed = &x->parsed;
}

// ---- tracker helpers ------------------------------------------------------------

static Bytes snap(const Tracker& t) {
  const uint8_t* p = reinterpret_cast<const uint8_t*>(&t.session());
  Bytes b(p, p + sizeof(Session));
  uint8_t c[16];
  const bool has = t.challenge(c);
  b.push_back(has ? 1 : 0);
  if (has) b.insert(b.end(), c, c + 16);
  b.push_back(static_cast<uint8_t>(t.state()));
  return b;
}

static Disposition feed(Tracker& t, const Fields& f) {
  Msg x;
  build(&x, Channel::Grant, canon(f), true);
  return t.onGrantChannel(x.m);
}

// An input that must be ignored: its disposition, and no byte of the
// session, challenge or state changed.
static void ignored(Tracker& t, const Fields& f, Disposition want, const std::string& id) {
  const Bytes before = snap(t);
  const Disposition d = feed(t, f);
  check(d == want, id, std::string("disposition ") + OtaSession::dispositionName(d) + ", want " +
                           OtaSession::dispositionName(want));
  check(snap(t) == before, id + "/unchanged", "an ignored input changes nothing");
}

static void begun(Tracker& t) {
  const Bytes node = unhexS(kNodeHex), boot = unhexS(kBootHex);
  if (!t.begin(node.data(), boot.data())) setupFail("begin");
}

static bool connect(Tracker& t, const char* nonce) {
  const Bytes b = unhexS(nonce);
  return t.onConnected(b.data()) == Connect::Connected;
}

static bool emptySession(const Session& s) {
  Session z;
  std::memset(&z, 0, sizeof z);
  return s.conn.conn_seq == 0 && std::memcmp(s.conn.session_nonce, z.conn.session_nonce, 16) == 0 &&
         !s.grant.applied && std::memcmp(&s.receipts, &z.receipts, sizeof z.receipts) == 0;
}

// ---- 1. initial state ---------------------------------------------------------

static void testInitial() {
  Tracker t;
  check(t.state() == SState::Disconnected, "init/state", "a new tracker is DISCONNECTED");
  check(emptySession(t.session()), "init/session", "no identity, no grant, no receipts");
  check(!OtaCore::granted(t.session()), "init/gate", "the Core gate is closed");
  uint8_t c[16];
  check(!t.challenge(c), "init/challenge", "no challenge");
  check(!connect(t, kNonce1), "init/connect_before_begin", "no session identity before begin()");
  check(t.state() == SState::Disconnected, "init/still_disconnected", "a refused connect stays DISCONNECTED");
  ignored(t, grantActive(1, kNonce1, 12), Disposition::NotConnected, "init/grant");
  ignored(t, challengeMsg(1, kNonce1, kChal1), Disposition::NotConnected, "init/challenge_msg");

  const Bytes node = unhexS(kNodeHex), boot = unhexS(kBootHex);
  check(!t.begin(nullptr, boot.data()) && !t.begin(node.data(), nullptr), "init/begin_null", "null ids refused");
  check(t.begin(node.data(), boot.data()), "init/begin", "begin once");
  check(!t.begin(boot.data(), node.data()), "init/begin_twice", "begin is once per boot");
  check(std::memcmp(t.session().conn.node_id, node.data(), 3) == 0 &&
            std::memcmp(t.session().conn.boot_id, boot.data(), 16) == 0,
        "init/ids", "the first begin's ids are kept");
  check(t.state() == SState::Disconnected && emptySession(t.session()), "init/begun_disconnected",
        "begin alone opens no session");
  ignored(t, grantActive(1, kNonce1, 12), Disposition::NotConnected, "init/begun_grant");
}

// ---- 2. connection identity -----------------------------------------------------

static void testConnect() {
  Tracker t;
  begun(t);
  check(connect(t, kNonce1), "conn/first", "first connection");
  check(t.state() == SState::HelloWait, "conn/hello_wait", "mqtt up -> HELLO_WAIT, not GRANTED");
  check(t.session().conn.conn_seq == 1, "conn/seq1", "conn_seq 1 for the first connection of the boot");
  check(hexOf(t.session().conn.session_nonce, 16) == kNonce1, "conn/nonce", "the given nonce");
  check(!t.session().grant.applied && !OtaCore::granted(t.session()), "conn/no_grant",
        "connectivity alone grants nothing");

  t.onDisconnected();
  check(!connect(t, kNonce1), "conn/nonce_reuse", "the previous connection's nonce is refused");
  check(t.state() == SState::Disconnected && emptySession(t.session()), "conn/nonce_reuse_state",
        "a refused connect leaves no identity");
  check(t.onConnected(nullptr) == Connect::InvalidNonce, "conn/null_nonce", "a null nonce is refused");
  check(connect(t, kNonce2), "conn/second", "a fresh nonce connects");
  check(t.session().conn.conn_seq == 2, "conn/seq2", "conn_seq advances; refused connects consume none");
  check(connect(t, kNonce3), "conn/implicit", "connect without a disconnect");
  check(t.session().conn.conn_seq == 3 && hexOf(t.session().conn.session_nonce, 16) == kNonce3, "conn/seq3",
        "a new identity for every connection");
  check(connect(t, kNonce1), "conn/older_nonce", "only the immediately previous nonce is known");
  check(t.session().conn.conn_seq == 4, "conn/seq4", "conn_seq 4");
}

// ---- 3. challenge -------------------------------------------------------------

static void testChallenge() {
  Tracker t;
  begun(t);
  connect(t, kNonce1);
  check(feed(t, challengeMsg(1, kNonce1, kChal1)) == Disposition::ChallengeStored, "chal/stored", "matching challenge");
  uint8_t c[16];
  check(t.challenge(c) && hexOf(c, 16) == kChal1, "chal/value", "the challenge is kept");
  check(t.state() == SState::HelloWait, "chal/state", "a challenge does not leave HELLO_WAIT");
  check(feed(t, challengeMsg(1, kNonce1, kChal2)) == Disposition::ChallengeStored, "chal/latest", "a later one");
  check(t.challenge(c) && hexOf(c, 16) == kChal2, "chal/latest_value", "the latest challenge is kept");
  ignored(t, challengeMsg(2, kNonce1, kChal1), Disposition::SessionMismatch, "chal/conn_seq");
  ignored(t, challengeMsg(1, kNonce2, kChal1), Disposition::SessionMismatch, "chal/nonce");
  Fields f = challengeMsg(1, kNonce1, kChal1);
  f["boot_id"] = q("00000000000000000000000000000001");
  ignored(t, f, Disposition::SessionMismatch, "chal/boot_id");
  f = challengeMsg(1, kNonce1, kChal1);
  f["node_id"] = q("3c71c0");
  ignored(t, f, Disposition::SessionMismatch, "chal/node_id");
  check(feed(t, grantActive(1, kNonce1, 12)) == Disposition::GrantApplied && t.challenge(c) && hexOf(c, 16) == kChal2,
        "chal/kept_after_grant", "a grant does not clear the challenge");
  t.onDisconnected();
  check(!t.challenge(c), "chal/cleared", "mqtt down clears the challenge");
  connect(t, kNonce2);
  check(!t.challenge(c), "chal/not_carried", "a new connection starts without a challenge");
  ignored(t, challengeMsg(1, kNonce1, kChal1), Disposition::SessionMismatch, "chal/previous_conn");
}

// ---- 4. grant variants -> §5.9 state ----------------------------------------------

static void testVariants() {
  struct Case {
    const char* id;
    bool active;
    const char* tok;  // authority (active) or registration (other)
    bool otaV;
    SState want;
    bool gate;  // OtaCore::granted: GRANTED with ota_v 1
  };
  const Case cases[] = {
      {"active_ok", true, "ok", true, SState::Granted, true},
      {"active_ok_no_ota_v", true, "ok", false, SState::Granted, false},
      {"fenced_regressed", true, "fenced_regressed", true, SState::Fenced, false},
      {"fenced_conflict", true, "fenced_conflict", true, SState::Fenced, false},
      {"quarantined", true, "quarantined", true, SState::Fenced, false},
      {"removed", false, "removed", true, SState::NotAssociated, false},
      {"recovery_pending", false, "recovery_pending", true, SState::NotAssociated, false},
      {"unknown", false, "unknown", false, SState::NotAssociated, false},
  };
  for (size_t i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
    const Case& k = cases[i];
    const std::string id = std::string("variant/") + k.id;
    Tracker t;
    begun(t);
    connect(t, kNonce1);
    const uint32_t rev = std::strcmp(k.tok, "unknown") == 0 ? 0 : 12;
    const Fields f = k.active ? grantActive(1, kNonce1, rev, kGenSeed, kOrd, k.tok, k.otaV)
                              : grantOther(1, kNonce1, rev, k.tok, k.otaV);
    check(feed(t, f) == Disposition::GrantApplied, id + "/applied", "accepted");
    check(t.state() == k.want, id + "/state", std::string("state ") + OtaSession::stateName(t.state()));
    check(OtaCore::granted(t.session()) == k.gate, id + "/gate", "Core gate iff GRANTED with ota_v 1");
    const AppliedGrant& g = t.session().grant;
    check(g.grant_rev == rev && g.conn_seq == 1 && hexOf(g.session_nonce, 16) == kNonce1 &&
              hexOf(g.boot_id, 16) == kBootHex,
          id + "/echo", "the applied grant carries this connection's identity");
    check(g.ota_v == (k.otaV ? 1 : 0), id + "/ota_v", "ota_v as received, 0 when absent");
    if (k.active) {
      uint8_t gen[16];
      pat(gen, kGenSeed);
      check(std::memcmp(g.generation, gen, 16) == 0 && g.ordinal == kOrd, id + "/assoc", "generation and ordinal");
    } else {
      uint8_t z[16] = {0};
      check(std::memcmp(g.generation, z, 16) == 0 && g.ordinal == 0, id + "/no_assoc", "no association held");
    }
  }
}

// ---- 5. session mismatch, per field -----------------------------------------------

static void testMismatch() {
  Tracker t;
  begun(t);
  connect(t, kNonce1);
  connect(t, kNonce2);  // conn_seq 2
  struct Case {
    const char* id;
    const char* key;
    std::string value;
  };
  const Case cases[] = {
      {"node_id", "node_id", q("3c71be")},
      {"boot_id", "boot_id", q("9f2c4e1a7b3d5f6081a2b3c4d5e6f709")},
      {"conn_seq_prev", "conn_seq", "1"},
      {"conn_seq_next", "conn_seq", "3"},
      {"nonce_prev", "session_nonce", q(kNonce1)},
      {"nonce_other", "session_nonce", q(kNonce3)},
  };
  for (int state = 0; state < 2; ++state) {
    // first in HELLO_WAIT, then in GRANTED (a mismatching grant must not
    // replace, re-evaluate or revoke the applied one)
    if (state == 1) feed(t, grantActive(2, kNonce2, 12));
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
      const std::string id = std::string(state ? "mismatch/granted/" : "mismatch/hello_wait/") + cases[i].id;
      Fields f = grantActive(2, kNonce2, 20);
      f[cases[i].key] = cases[i].value;
      ignored(t, f, Disposition::SessionMismatch, id);
      f = grantOther(2, kNonce2, 20, "removed", true);
      f[cases[i].key] = cases[i].value;
      ignored(t, f, Disposition::SessionMismatch, id + "/revocation");
    }
  }
  check(t.state() == SState::Granted && t.session().grant.grant_rev == 12, "mismatch/kept", "rev 12 still applied");
}

// ---- 6. repeated, stale and conflicting grants --------------------------------------

static void testRevisions() {
  Tracker t;
  begun(t);
  connect(t, kNonce1);
  check(feed(t, grantActive(1, kNonce1, 12)) == Disposition::GrantApplied, "rev/first", "rev 12");
  ignored(t, grantActive(1, kNonce1, 12), Disposition::Duplicate, "rev/duplicate");
  ignored(t, grantActive(1, kNonce1, 11), Disposition::StaleGrant, "rev/lower");
  ignored(t, grantOther(1, kNonce1, 11, "removed", true), Disposition::StaleGrant, "rev/lower_revocation");
  ignored(t, grantOther(1, kNonce1, 0, "unknown", false), Disposition::StaleGrant, "rev/lower_unknown");

  check(t.state() == SState::Granted && OtaCore::granted(t.session()) && t.counters().protocol_error == 0,
        "rev/duplicate_keeps", "an identical duplicate and stale grants revoke nothing");

  // Equal grant_rev, each body field different (C-6): not applied, counted
  // once, the applied grant revoked and the connection blocked. One fresh
  // tracker per body; section 11 drives the authorizer and the Core.
  const Fields conflicts[] = {
      grantActive(1, kNonce1, 12, kGen2Seed),
      grantActive(1, kNonce1, 12, kGenSeed, kOrd + 1),
      grantActive(1, kNonce1, 12, kGenSeed, kOrd, "quarantined"),
      grantActive(1, kNonce1, 12, kGenSeed, kOrd, "ok", false),
      grantOther(1, kNonce1, 12, "removed", true),
      grantOther(1, kNonce1, 12, "recovery_pending", false),
  };
  for (size_t i = 0; i < sizeof conflicts / sizeof conflicts[0]; ++i) {
    const std::string id = "rev/conflict/" + std::to_string(i);
    Tracker c;
    begun(c);
    connect(c, kNonce1);
    feed(c, grantActive(1, kNonce1, 12));
    const Disposition d = feed(c, conflicts[i]);
    check(d == Disposition::ProtocolError, id, std::string("disposition ") + OtaSession::dispositionName(d));
    check(c.counters().protocol_error == 1 && c.counters().local_fault == 0, id + "/counted", "counted once");
    check(c.state() == SState::Blocked && !c.session().grant.applied && !OtaCore::granted(c.session()),
          id + "/revoked", "the applied grant is revoked, not replaced");
    check(c.session().conn.conn_seq == 1 && hexOf(c.session().conn.session_nonce, 16) == kNonce1,
          id + "/still_connected", "the connection identity stays (no disconnect)");
    ignored(c, conflicts[i], Disposition::Blocked, id + "/again");
    check(c.counters().protocol_error == 1, id + "/counted_once", "a blocked connection counts nothing more");
  }
  check(t.counters().local_fault == 0, "rev/no_fault", "no local fault");

  // A higher grant_rev re-evaluates (§5.9), in every direction.
  check(feed(t, grantActive(1, kNonce1, 13, kGenSeed, kOrd, "fenced_conflict")) == Disposition::GrantApplied &&
            t.state() == SState::Fenced && !OtaCore::granted(t.session()),
        "rev/to_fenced", "GRANTED -> FENCED");
  check(feed(t, grantActive(1, kNonce1, 14)) == Disposition::GrantApplied && t.state() == SState::Granted,
        "rev/to_granted", "FENCED -> GRANTED");
  check(feed(t, grantOther(1, kNonce1, 15, "removed", true)) == Disposition::GrantApplied &&
            t.state() == SState::NotAssociated && !OtaCore::granted(t.session()),
        "rev/revoked", "GRANTED -> NOT_ASSOCIATED: authority revoked");
  ignored(t, grantActive(1, kNonce1, 14), Disposition::StaleGrant, "rev/no_resurrection");
  check(feed(t, grantActive(1, kNonce1, 16, kGenSeed, kOrd + 1)) == Disposition::GrantApplied &&
            t.session().grant.ordinal == kOrd + 1,
        "rev/newer_ordinal", "a newer association is held in RAM (adoption is not this component's)");
  check(feed(t, grantActive(1, kNonce1, 0x7FFFFFFF)) == Disposition::GrantApplied, "rev/max", "u31 max");
  ignored(t, grantActive(1, kNonce1, 0x7FFFFFFF), Disposition::Duplicate, "rev/max_duplicate");

  // A new connection starts from no applied grant: any grant_rev is the first.
  connect(t, kNonce2);
  check(feed(t, grantOther(2, kNonce2, 0, "unknown", false)) == Disposition::GrantApplied &&
            t.state() == SState::NotAssociated,
        "rev/per_connection", "grant_rev order is per connection");
}

// ---- 7. disconnect / reconnect invalidation -------------------------------------------

static void testDisconnect() {
  {
    Tracker t;
    begun(t);
    connect(t, kNonce1);
    feed(t, challengeMsg(1, kNonce1, kChal1));
    t.onDisconnected();
    check(t.state() == SState::Disconnected && emptySession(t.session()), "disc/not_granted", "cleared");
    t.onDisconnected();
    check(t.state() == SState::Disconnected && emptySession(t.session()), "disc/twice", "idempotent");
    ignored(t, grantActive(1, kNonce1, 12), Disposition::NotConnected, "disc/late_grant");
  }
  {
    Tracker t;
    begun(t);
    connect(t, kNonce1);
    feed(t, grantActive(1, kNonce1, 12));
    check(OtaCore::granted(t.session()), "disc/granted_before", "GRANTED before the disconnect");
    t.onDisconnected();
    check(t.state() == SState::Disconnected && emptySession(t.session()) && !OtaCore::granted(t.session()),
          "disc/granted", "mqtt down drops the grant");
    ignored(t, grantActive(1, kNonce1, 13), Disposition::NotConnected, "disc/delayed_grant");

    check(connect(t, kNonce2), "disc/reconnect", "reconnect");
    check(t.state() == SState::HelloWait && !t.session().grant.applied && !OtaCore::granted(t.session()),
          "disc/reconnect_hello_wait", "the old grant does not survive the reconnect");
    // Every message of the previous connection is now stale, the delayed
    // grant with a higher grant_rev included.
    ignored(t, grantActive(1, kNonce1, 12), Disposition::SessionMismatch, "disc/old_grant");
    ignored(t, grantActive(1, kNonce1, 99), Disposition::SessionMismatch, "disc/old_grant_higher_rev");
    ignored(t, grantActive(2, kNonce1, 12), Disposition::SessionMismatch, "disc/new_seq_old_nonce");
    ignored(t, grantActive(1, kNonce2, 12), Disposition::SessionMismatch, "disc/old_seq_new_nonce");
    check(feed(t, grantActive(2, kNonce2, 12)) == Disposition::GrantApplied && OtaCore::granted(t.session()),
          "disc/regrant", "only a grant for the new connection grants again");
  }
  {
    // Reconnect without a disconnect callback (implicit): nothing carried.
    Tracker t;
    begun(t);
    connect(t, kNonce1);
    feed(t, grantActive(1, kNonce1, 12));
    feed(t, challengeMsg(1, kNonce1, kChal1));
    connect(t, kNonce2);
    uint8_t c[16];
    check(t.state() == SState::HelloWait && !t.session().grant.applied && !t.challenge(c), "disc/implicit",
          "a new connection clears grant and challenge");
  }
  {
    // A refused connect also ends the previous connection's authority.
    Tracker t;
    begun(t);
    connect(t, kNonce1);
    feed(t, grantActive(1, kNonce1, 12));
    check(t.onConnected(nullptr) == Connect::InvalidNonce && t.state() == SState::Disconnected &&
              emptySession(t.session()),
          "disc/refused_connect", "no nonce: the old grant is gone and no new session exists");
  }
}

// ---- 8. codec failures, other channels and kinds -----------------------------------------

static void testInvalid() {
  Tracker t;
  begun(t);
  connect(t, kNonce1);
  feed(t, grantActive(1, kNonce1, 12));
  struct Bad {
    const char* id;
    std::string bytes;
  };
  Fields extra = grantOther(1, kNonce1, 20, "removed", true);
  extra["zz"] = "1";
  Fields sv2 = grantOther(1, kNonce1, 20, "removed", true);
  sv2["session_v"] = "2";
  Fields unknownRev = grantOther(1, kNonce1, 20, "unknown", false);
  Fields otaV2 = grantActive(1, kNonce1, 20);
  otaV2["ota_v"] = "2";
  const std::string spaced = " " + canon(grantOther(1, kNonce1, 20, "removed", true));
  const Bad bad[] = {
      {"unknown_field", canon(extra)},
      {"session_v", canon(sv2)},
      {"unknown_stateless_rule", canon(unknownRev)},
      {"ota_v_unsupported", canon(otaV2)},  // only ota_v 1 exists: a stored ota_v is 0 or 1
      {"noncanonical", spaced},
      {"empty", ""},
  };
  for (size_t i = 0; i < sizeof bad / sizeof bad[0]; ++i) {
    Msg x;
    build(&x, Channel::Grant, bad[i].bytes, false);
    check(x.parsed.error != OtaProtocol::Error::None, std::string("invalid/") + bad[i].id + "/codec",
          "the fixture is refused by the codec");
    const Bytes before = snap(t);
    check(t.onGrantChannel(x.m) == Disposition::Invalid, std::string("invalid/") + bad[i].id, "ignored");
    check(snap(t) == before, std::string("invalid/") + bad[i].id + "/unchanged", "nothing changes");
  }
  // A valid grant handed over as if from the cmd channel, and a null verdict.
  Msg x;
  build(&x, Channel::Grant, canon(grantOther(1, kNonce1, 20, "removed", true)), true);
  x.m.channel = Channel::Cmd;
  Bytes before = snap(t);
  check(t.onGrantChannel(x.m) == Disposition::Invalid && snap(t) == before, "invalid/channel", "grant channel only");
  x.m.channel = Channel::Grant;
  x.m.parsed = nullptr;
  check(t.onGrantChannel(x.m) == Disposition::Invalid && snap(t) == before, "invalid/null_parsed", "no verdict");
  // A valid baseline is not this component's: nothing changes.
  Fields b = head("baseline", 1, kNonce1);
  b["grant_rev"] = "12";
  b["baseline_id"] = q("bsl_1a2b3c4d5e6f708192a3b4c5d6e7f809");
  b["kind"] = q("automatic");
  b["node_generation"] = q(genHex(kGenSeed));
  b["generation_ordinal"] = n(kOrd);
  b["op_seq_floor"] = "4";
  b["expect_journal"] = q("absent");
  b["expect_slot"] = q("ota_0");
  b["expect_app_sha256"] = q("a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b");
  b["expect_image_len"] = "1055952";
  ignored(t, b, Disposition::NotSession, "invalid/baseline");
  check(t.state() == SState::Granted && t.session().grant.grant_rev == 12, "invalid/kept", "rev 12 still applied");
  check(t.counters().local_fault == 0 && t.counters().protocol_error == 0, "invalid/no_counts",
        "codec refusals are not protocol errors or faults");
}

// ---- journal and evidence fixtures (as test_ota_core.cpp) ----------------------------------

static const uint32_t kRunLen = 1055952;
static const int kRunSeed = 3;

static Record baseR(uint32_t seq) {
  Record r;
  std::memset(&r, 0, sizeof r);
  r.record_seq = seq;
  pat(r.assoc_generation, kGenSeed);
  r.assoc_ordinal = kOrd;
  r.assoc_grant_rev = 9;
  pat(r.baseline_id, 2);
  r.baseline_floor = 4;
  pat(r.last_running_sha256, kRunSeed);
  r.last_running_len = kRunLen;
  r.last_running_slot = 0;
  r.hw_op_seq = 4;
  pat(r.last_command_id, 90);
  r.last_op_seq = 4;
  r.last_outcome = OtaCodes::kOutcomeFailed;
  r.last_reason = OtaCodes::kReasonChecksumMismatch;
  return r;
}

struct FakeStore : JournalStore {
  Bytes val[2];
  int reads = 0, writes = 0;
  virtual ~FakeStore() {}
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    ++reads;
    const int i = std::strcmp(key, kKeyA) == 0 ? 0 : std::strcmp(key, kKeyB) == 0 ? 1 : -1;
    if (i < 0 || val[i].empty()) return ReadStatus::NotFound;
    if (val[i].size() > cap) return ReadStatus::Error;
    std::memcpy(buf, val[i].data(), val[i].size());
    *len = val[i].size();
    return ReadStatus::Ok;
  }
  bool writeBlob(const char*, const uint8_t*, size_t) override {
    ++writes;
    return false;
  }
};

static void fillIdle(FakeStore& s) {
  for (int i = 0; i < 2; ++i) {
    s.val[i].assign(kRecordSize, 0);
    if (encode(baseR(static_cast<uint32_t>(i + 1)), s.val[i].data()) != Check::Ok) setupFail("encode");
  }
}

// Active otadata entry: seq 1 (ota_0), valid; CRC from
// firmware/scripts/otadata.py (as test_ota_core.cpp).
static void putEntry(uint8_t out[32], uint32_t seq, uint32_t state, uint32_t crc) {
  std::memset(out, 0xFF, 32);
  for (int i = 0; i < 4; ++i) {
    out[i] = static_cast<uint8_t>(seq >> (8 * i));
    out[24 + i] = static_cast<uint8_t>(state >> (8 * i));
    out[28 + i] = static_cast<uint8_t>(crc >> (8 * i));
  }
}

// Executor::Absent is every production build (§0.5 item 9).
static NodeEvidence evidence(Executor ex) {
  NodeEvidence e;
  std::memset(&e, 0, sizeof e);
  e.running.slot = kRunningOta0;
  e.running.img_state = OtaCodes::kOtaValid;
  e.running.identity_known = true;
  pat(e.running.sha256, kRunSeed);
  e.running.len = kRunLen;
  e.otadata.read_ok = true;
  putEntry(e.otadata.entry[0], 1, 2 /* valid */, 0x4743989Au);
  std::memset(e.otadata.entry[1], 0xFF, 32);
  e.platform.firmware_target = "esp32";
  e.platform.inactive_slot_size = 0x140000;
  e.platform.nvs_free_entries = 300;
  e.platform.rng = Rng::RfBacked;
  e.platform.executor = ex;
  e.platform.fw_version = "0.4.0-alpha.2";
  e.platform.fw_build_hash = "a937489-dirty";
  return e;
}

static const char* kArtifact = "6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192";

static std::string otaWire() {
  const std::string cmd = "cmd_5a1b2c3d4e5f6071", gen = genHex(kGenSeed);
  OtaProtocol::OtaBinding b = {cmd.c_str(), gen.c_str(), 5, kArtifact, 1084704, "0.2.0", "4be1c7d", "esp32"};
  char fp[65];
  if (!OtaProtocol::fingerprint(b, fp)) setupFail("fingerprint");
  Fields f;
  f["cmd"] = q("ota");
  f["ota_v"] = "1";
  f["command_id"] = q(cmd);
  f["node_generation"] = q(gen);
  f["op_seq"] = "5";
  f["artifact_sha256"] = q(kArtifact);
  f["size"] = "1084704";
  f["url"] = q(std::string("http://nodegarden.local:8000/api/ota/artifacts/") + kArtifact + ".bin");
  f["target_version"] = q("0.2.0");
  f["target_build_hash"] = q("4be1c7d");
  f["firmware_target"] = q("esp32");
  f["fingerprint"] = q(fp);
  return canon(f);
}

static OtaRequest request() {
  OtaRequest r;
  std::memset(&r, 0, sizeof r);
  const Bytes cmd = unhexS("5a1b2c3d4e5f6071");
  std::memcpy(r.command_id, cmd.data(), 8);
  pat(r.node_generation, kGenSeed);
  r.op_seq = 5;
  const Bytes a = unhexS(kArtifact);
  std::memcpy(r.artifact_sha256, a.data(), 32);
  std::memcpy(r.url_artifact, a.data(), 32);
  r.size = 1084704;
  std::strcpy(r.firmware_target, "esp32");
  std::strcpy(r.target_version, "0.2.0");
  std::strcpy(r.target_build_hash, "4be1c7d");
  return r;
}

// ---- 9. the accepted authorizer over the tracker's session ---------------------------------

static void testAuthorizer() {
  FakeStore store;
  fillIdle(store);
  static Journal j;  // 7 KiB, as in production static storage
  loadJournal(store, &j);
  const NodeEvidence ev = evidence(Executor::Absent);
  const OtaRequest r = request();
  const Authorization fresh = authorizeOta(j, ev, Session(), r);
  check(fresh.action == Action::Ignore && fresh.reason == Refusal::NotGranted, "auth/zero_session",
        "a zero Session is never granted");

  Tracker t;
  begun(t);
  Authorization a = authorizeOta(j, ev, t.session(), r);
  check(a.action == Action::Ignore && a.reason == Refusal::NotGranted, "auth/disconnected", "DISCONNECTED: ignored");
  connect(t, kNonce1);
  a = authorizeOta(j, ev, t.session(), r);
  check(a.action == Action::Ignore && a.reason == Refusal::NotGranted, "auth/hello_wait", "HELLO_WAIT: ignored");

  feed(t, grantActive(1, kNonce1, 12));
  a = authorizeOta(j, ev, t.session(), r);
  check(a.action == Action::Reject && a.reason == Refusal::ExecutorAbsent, "auth/granted",
        "GRANTED at the association passes step 2 and stops at executor_absent");

  // C-5: a newer grant held in RAM (not yet adopted) silences the ota.
  feed(t, grantActive(1, kNonce1, 13, kGenSeed, kOrd + 1));
  a = authorizeOta(j, ev, t.session(), r);
  check(a.action == Action::Ignore && a.reason == Refusal::NotGranted, "auth/c5_ordinal",
        "a pending higher ordinal: ignored (C-5)");
  feed(t, grantActive(1, kNonce1, 14, kGen2Seed, kOrd + 1));
  a = authorizeOta(j, ev, t.session(), r);
  check(a.action == Action::Ignore && a.reason == Refusal::NotGranted, "auth/c5_generation",
        "a pending other generation: ignored (C-5)");
  // A later grant_rev back at the association grants again (§5.3 "nothing" row).
  feed(t, grantActive(1, kNonce1, 15));
  a = authorizeOta(j, ev, t.session(), r);
  check(a.action == Action::Reject && a.reason == Refusal::ExecutorAbsent, "auth/back_at_assoc",
        "the live grant equals the association again");

  const Session old = t.session();  // a copy taken in connection 1
  t.onDisconnected();
  a = authorizeOta(j, ev, t.session(), r);
  check(a.action == Action::Ignore && a.reason == Refusal::NotGranted, "auth/after_disconnect", "no authority");
  connect(t, kNonce2);
  a = authorizeOta(j, ev, t.session(), r);
  check(a.action == Action::Ignore && a.reason == Refusal::NotGranted, "auth/after_reconnect",
        "the previous connection's grant does not authorize");
  // Even a hand-made hybrid (old grant, new connection) is refused by the
  // authorizer: the grant names connection 1.
  Session hybrid = t.session();
  hybrid.grant = old.grant;
  a = authorizeOta(j, ev, hybrid, r);
  check(a.action == Action::Ignore && a.reason == Refusal::NotGranted, "auth/hybrid",
        "an old grant under a new connection is not current");
  check(!t.session().grant.applied, "auth/tracker_clean", "the tracker never exposes such a hybrid");
  check(store.writes == 0, "auth/no_write", "nothing was written");
}

// ---- 10. the accepted Core over the tracker's session --------------------------------------

struct NoNonce : OtaCore::NonceSource {
  int calls = 0;
  virtual ~NoNonce() {}
  bool draw(uint8_t*) override {
    ++calls;
    return false;
  }
};

static void testCore() {
  FakeStore store;
  fillIdle(store);
  NoNonce rng;
  OtaCore::Core core(store, rng);
  if (!core.begin()) setupFail("core begin");
  const int reads = store.reads;
  Msg x;
  build(&x, Channel::Cmd, otaWire(), true);
  check(OtaProtocol::verifyOtaFingerprint(x.parsed), "core/fixture", "a valid, fingerprinted ota");

  for (int exi = 0; exi < 2; ++exi) {
    const Executor ex = exi == 0 ? Executor::Absent : Executor::TestFake;
    const std::string pre = exi == 0 ? "core/absent/" : "core/test_fake/";
    const NodeEvidence ev = evidence(ex);
    Tracker t;
    begun(t);
    OtaCore::Outcome o = core.onOta(x.parsed, ev, t.session());
    check(o.stage == OtaCore::Stage::Gate && o.intent == OtaCore::Intent::None, pre + "disconnected", "gate");
    connect(t, kNonce1);
    feed(t, challengeMsg(1, kNonce1, kChal1));
    o = core.onOta(x.parsed, ev, t.session());
    check(o.stage == OtaCore::Stage::Gate && o.intent == OtaCore::Intent::None, pre + "hello_wait",
          "connectivity and a challenge open no gate");
    const char* nonGranting[] = {"fenced_regressed", "fenced_conflict", "quarantined"};
    for (uint32_t k = 0; k < 3; ++k) {
      feed(t, grantActive(1, kNonce1, 10 + k, kGenSeed, kOrd, nonGranting[k]));
      o = core.onOta(x.parsed, ev, t.session());
      check(o.stage == OtaCore::Stage::Gate, pre + nonGranting[k], "FENCED: gate");
    }
    feed(t, grantOther(1, kNonce1, 13, "removed", true));
    o = core.onOta(x.parsed, ev, t.session());
    check(o.stage == OtaCore::Stage::Gate, pre + "removed", "NOT_ASSOCIATED: gate");
    feed(t, grantActive(1, kNonce1, 14, kGenSeed, kOrd, "ok", false));
    o = core.onOta(x.parsed, ev, t.session());
    check(o.stage == OtaCore::Stage::Gate, pre + "no_ota_v", "GRANTED without ota_v: gate");
    feed(t, grantActive(1, kNonce1, 15, kGenSeed, kOrd + 1));
    o = core.onOta(x.parsed, ev, t.session());
    check(o.stage == OtaCore::Stage::Step2 && o.intent == OtaCore::Intent::None, pre + "c5",
          "pending adoption: step 2 ignores (C-5)");
    feed(t, grantActive(1, kNonce1, 16));
    o = core.onOta(x.parsed, ev, t.session());
    if (ex == Executor::Absent) {
      check(o.stage == OtaCore::Stage::Authorized && o.intent == OtaCore::Intent::Reject && o.reason != nullptr &&
                std::strcmp(o.reason, "executor_absent") == 0,
            pre + "granted", "production evidence: rejected / executor_absent, nothing persisted");
    } else {
      // A test executor reaches admission; the fake RNG draws nothing, so
      // no T01 is attempted (this file never exercises a write).
      check(o.stage == OtaCore::Stage::Nonce && !o.persisted, pre + "granted", "reaches the nonce, no write");
    }
    t.onDisconnected();
    o = core.onOta(x.parsed, ev, t.session());
    check(o.stage == OtaCore::Stage::Gate, pre + "after_disconnect", "gate closed by mqtt down");
    connect(t, kNonce2);
    o = core.onOta(x.parsed, ev, t.session());
    check(o.stage == OtaCore::Stage::Gate, pre + "after_reconnect", "no authority from connection 1");
    ignored(t, grantActive(1, kNonce1, 17), Disposition::SessionMismatch, pre + "late_old_grant");
    o = core.onOta(x.parsed, ev, t.session());
    check(o.stage == OtaCore::Stage::Gate, pre + "late_old_grant_gate", "a delayed old grant opens nothing");
  }
  check(store.writes == 0 && store.reads == reads, "core/no_store_access", "no read or write after begin()");
  check(rng.calls == 1, "core/one_nonce_attempt", "only the test-executor admission asked for a nonce");
}

// ---- 11. protocol error revokes the connection's authority (§4.5.2, C-6) ---------------------

// A `baseline` (§4.5.3) for an absent journal under the live connection,
// bound to the active grant rev 12 at the association: the accepted
// authorizeBaseline admits it (BaselineI1) while that grant is applied.
static BaselineRequest baselineFor(const Session& s, uint32_t rev) {
  BaselineRequest b;
  std::memset(&b, 0, sizeof b);
  std::memcpy(b.node_id, s.conn.node_id, 3);
  std::memcpy(b.boot_id, s.conn.boot_id, 16);
  b.conn_seq = s.conn.conn_seq;
  std::memcpy(b.session_nonce, s.conn.session_nonce, 16);
  b.grant_rev = rev;
  pat(b.baseline_id, 2);
  b.kind = BaselineKind::Automatic;
  pat(b.node_generation, kGenSeed);
  b.generation_ordinal = kOrd;
  b.op_seq_floor = 4;
  b.expect_journal = JournalState::Absent;
  b.expect_slot = kRunningOta0;
  pat(b.expect_app_sha256, kRunSeed);
  b.expect_image_len = kRunLen;
  return b;
}

static void expectOta(const Authorization& a, Action act, Refusal why, const std::string& id, const std::string& what) {
  check(a.action == act && a.reason == why, id,
        what + " (got " + actionName(a.action) + " / " + refusalName(a.reason) + ")");
}

static void testConflict() {
  FakeStore idle, absent;  // absent: no record, so a baseline is due
  fillIdle(idle);
  static Journal ji, ja;
  loadJournal(idle, &ji);
  loadJournal(absent, &ja);
  const NodeEvidence ev = evidence(Executor::TestFake);  // reaches AdmitT01 when authorized
  const OtaRequest r = request();

  // The critical reproducer.
  Tracker t;
  begun(t);
  connect(t, kNonce1);
  check(feed(t, grantActive(1, kNonce1, 12)) == Disposition::GrantApplied && t.state() == SState::Granted,
        "conflict/granted", "rev 12 active / ok: GRANTED");
  expectOta(authorizeOta(ji, ev, t.session(), r), Action::AdmitT01, Refusal::None, "conflict/before_ota",
            "positive control: GRANTED admits T01");
  expectOta(authorizeBaseline(ja, ev, t.session(), baselineFor(t.session(), 12)), Action::BaselineI1, Refusal::None,
            "conflict/before_baseline", "positive control: GRANTED admits the baseline");

  check(feed(t, grantOther(1, kNonce1, 12, "removed", true)) == Disposition::ProtocolError,
        "conflict/protocol_error", "rev 12 removed after rev 12 active: protocol error");
  check(t.counters().protocol_error == 1, "conflict/counted", "counted");
  check(t.state() == SState::Blocked && !OtaCore::granted(t.session()), "conflict/state",
        "BLOCKED, not GRANTED, and not FENCED / NOT_ASSOCIATED / DISCONNECTED");
  expectOta(authorizeOta(ji, ev, t.session(), r), Action::Ignore, Refusal::NotGranted, "conflict/ota",
            "no T01 after the conflict");
  expectOta(authorizeBaseline(ja, ev, t.session(), baselineFor(t.session(), 12)), Action::Ignore,
            Refusal::GrantMismatch, "conflict/baseline", "no baseline after the conflict");

  // Nothing recovers authority within the connection.
  ignored(t, grantActive(1, kNonce1, 13), Disposition::Blocked, "conflict/higher_rev");
  ignored(t, grantActive(1, kNonce1, 12), Disposition::Blocked, "conflict/original_again");
  ignored(t, grantOther(1, kNonce1, 12, "removed", true), Disposition::Blocked, "conflict/conflicting_again");
  ignored(t, grantActive(1, kNonce1, 11), Disposition::Blocked, "conflict/lower_rev");
  ignored(t, grantActive(1, kNonce1, 0x7FFFFFFF), Disposition::Blocked, "conflict/max_rev");
  ignored(t, grantActive(2, kNonce1, 13), Disposition::SessionMismatch, "conflict/other_conn_grant");
  expectOta(authorizeOta(ji, ev, t.session(), r), Action::Ignore, Refusal::NotGranted, "conflict/still_no_ota",
            "no later grant of the connection restores authority");
  expectOta(authorizeBaseline(ja, ev, t.session(), baselineFor(t.session(), 13)), Action::Ignore,
            Refusal::GrantMismatch, "conflict/still_no_baseline", "nor a baseline for the higher rev");
  check(t.counters().protocol_error == 1, "conflict/counted_once", "ignored grants count nothing more");
  // A challenge is still kept (§4.5.13) and changes no authority.
  check(feed(t, challengeMsg(1, kNonce1, kChal1)) == Disposition::ChallengeStored && t.state() == SState::Blocked,
        "conflict/challenge", "a challenge is kept, the connection stays BLOCKED");

  // A new connection with a fresh identity recovers normally.
  t.onDisconnected();
  check(t.state() == SState::Disconnected && emptySession(t.session()), "conflict/disconnect", "block cleared");
  check(connect(t, kNonce2) && t.state() == SState::HelloWait, "conflict/reconnect", "HELLO_WAIT, not BLOCKED");
  expectOta(authorizeOta(ji, ev, t.session(), r), Action::Ignore, Refusal::NotGranted, "conflict/reconnect_ota",
            "no authority before the new grant");
  check(feed(t, grantActive(2, kNonce2, 12)) == Disposition::GrantApplied && t.state() == SState::Granted,
        "conflict/regrant", "a valid grant of the new connection");
  expectOta(authorizeOta(ji, ev, t.session(), r), Action::AdmitT01, Refusal::None, "conflict/regrant_ota",
            "authority recovered in the new connection");
  expectOta(authorizeBaseline(ja, ev, t.session(), baselineFor(t.session(), 12)), Action::BaselineI1, Refusal::None,
            "conflict/regrant_baseline", "baseline authority recovered");

  {
    // Implicit reconnect (no disconnect callback) also clears the block.
    Tracker u;
    begun(u);
    connect(u, kNonce1);
    feed(u, grantActive(1, kNonce1, 12));
    feed(u, grantActive(1, kNonce1, 12, kGen2Seed));
    check(u.state() == SState::Blocked, "conflict/implicit_blocked", "blocked");
    check(connect(u, kNonce2) && u.state() == SState::HelloWait && feed(u, grantActive(2, kNonce2, 12)) ==
                                                                        Disposition::GrantApplied,
          "conflict/implicit_reconnect", "the next connection accepts grants");
    expectOta(authorizeOta(ji, ev, u.session(), r), Action::AdmitT01, Refusal::None, "conflict/implicit_ota",
              "authority in the new connection");
  }
  {
    // A refused reconnect after the conflict: no session, no block carried,
    // and the next good connect starts clean.
    Tracker u;
    begun(u);
    connect(u, kNonce1);
    feed(u, grantActive(1, kNonce1, 12));
    feed(u, grantOther(1, kNonce1, 12, "removed", false));
    check(u.state() == SState::Blocked, "conflict/refused_blocked", "blocked");
    check(connect(u, kNonce1) == false && u.state() == SState::Disconnected && emptySession(u.session()),
          "conflict/refused_reconnect", "a reused nonce is refused and leaves nothing");
    check(connect(u, kNonce2) && u.state() == SState::HelloWait, "conflict/after_refused", "clean HELLO_WAIT");
  }
  {
    // Wrong-connection conflicting grant: no block of the live connection.
    Tracker u;
    begun(u);
    connect(u, kNonce1);
    connect(u, kNonce2);  // conn_seq 2
    feed(u, grantActive(2, kNonce2, 12));
    ignored(u, grantOther(1, kNonce1, 12, "removed", true), Disposition::SessionMismatch, "conflict/wrong_conn_prev");
    Fields f = grantOther(2, kNonce2, 12, "removed", true);
    f["boot_id"] = q("9f2c4e1a7b3d5f6081a2b3c4d5e6f709");
    ignored(u, f, Disposition::SessionMismatch, "conflict/wrong_conn_boot");
    f = grantOther(2, kNonce2, 12, "removed", true);
    f["node_id"] = q("3c71be");
    ignored(u, f, Disposition::SessionMismatch, "conflict/wrong_conn_node");
    check(u.state() == SState::Granted && u.counters().protocol_error == 0, "conflict/wrong_conn_kept",
          "still GRANTED, nothing counted");
    expectOta(authorizeOta(ji, ev, u.session(), r), Action::AdmitT01, Refusal::None, "conflict/wrong_conn_ota",
              "authority intact");
    // Stale and duplicate grants do not poison either.
    ignored(u, grantOther(2, kNonce2, 11, "removed", true), Disposition::StaleGrant, "conflict/stale");
    ignored(u, grantActive(2, kNonce2, 12), Disposition::Duplicate, "conflict/duplicate");
    expectOta(authorizeOta(ji, ev, u.session(), r), Action::AdmitT01, Refusal::None, "conflict/stale_dup_ota",
              "authority intact after stale and duplicate grants");
    // Codec-invalid conflicting bytes are not a protocol error either.
    Fields bad = grantOther(2, kNonce2, 12, "removed", true);
    bad["zz"] = "1";
    Msg x;
    build(&x, Channel::Grant, canon(bad), false);
    check(u.onGrantChannel(x.m) == Disposition::Invalid && u.state() == SState::Granted, "conflict/codec_invalid",
          "a refused message blocks nothing");
  }
  {
    // Conflict while a newer grant is pending adoption (C-5).
    Tracker u;
    begun(u);
    connect(u, kNonce1);
    feed(u, grantActive(1, kNonce1, 12));
    feed(u, grantActive(1, kNonce1, 13, kGenSeed, kOrd + 1));  // pending: differs from the association
    expectOta(authorizeOta(ji, ev, u.session(), r), Action::Ignore, Refusal::NotGranted, "conflict/pending_c5",
              "pending adoption silences ota (C-5)");
    check(feed(u, grantActive(1, kNonce1, 13)) == Disposition::ProtocolError && u.state() == SState::Blocked &&
              !u.session().grant.applied,
          "conflict/pending_conflict", "rev 13 with another body: pending grant revoked too");
    ignored(u, grantActive(1, kNonce1, 14), Disposition::Blocked, "conflict/pending_back_at_assoc");
    expectOta(authorizeOta(ji, ev, u.session(), r), Action::Ignore, Refusal::NotGranted, "conflict/pending_ota",
              "a later grant back at the association does not restore authority");
  }

  // The Core reads the session it is given per call: authority ends at the
  // conflict, no nonce is drawn and nothing is written.
  {
    FakeStore store;
    fillIdle(store);
    NoNonce rng;
    OtaCore::Core core(store, rng);
    if (!core.begin()) setupFail("core begin");
    const int reads = store.reads;
    Msg x;
    build(&x, Channel::Cmd, otaWire(), true);
    Tracker u;
    begun(u);
    connect(u, kNonce1);
    feed(u, grantActive(1, kNonce1, 12));
    OtaCore::Outcome o = core.onOta(x.parsed, ev, u.session());
    check(o.stage == OtaCore::Stage::Nonce && rng.calls == 1, "conflict/core_before",
          "positive control: GRANTED reaches the nonce");
    feed(u, grantOther(1, kNonce1, 12, "removed", true));
    o = core.onOta(x.parsed, ev, u.session());
    check(o.stage == OtaCore::Stage::Gate && o.intent == OtaCore::Intent::None && rng.calls == 1,
          "conflict/core_after", "gate closed, no nonce drawn");
    feed(u, grantActive(1, kNonce1, 13));
    o = core.onOta(x.parsed, ev, u.session());
    check(o.stage == OtaCore::Stage::Gate && rng.calls == 1, "conflict/core_higher_rev", "still closed");
    connect(u, kNonce2);
    feed(u, grantActive(2, kNonce2, 12));
    o = core.onOta(x.parsed, ev, u.session());
    check(o.stage == OtaCore::Stage::Nonce && rng.calls == 2, "conflict/core_new_conn", "the new connection admits");
    check(store.writes == 0 && store.reads == reads && !o.persisted, "conflict/core_no_store",
          "no journal read or write after begin()");
  }
  check(idle.writes == 0 && absent.writes == 0, "conflict/no_write", "nothing was written");
}

// ---- 12. local identifier domains (§4.2.2, §4.2.3, D-13) --------------------------------------

static void testIdentifiers() {
  const Bytes node = unhexS(kNodeHex), boot = unhexS(kBootHex);
  const uint8_t zero[16] = {0};
  {
    Tracker t;
    check(!t.begin(node.data(), zero), "id/zero_boot_id", "an all-zero boot_id is refused");
    check(emptySession(t.session()) && std::memcmp(t.session().conn.boot_id, zero, 16) == 0 &&
              std::memcmp(t.session().conn.node_id, zero, 3) == 0,
          "id/zero_boot_id_nothing_set", "nothing is set");
    const Bytes n1 = unhexS(kNonce1);
    check(t.onConnected(n1.data()) == Connect::NotBegun && t.state() == SState::Disconnected,
          "id/zero_boot_id_no_session", "no session without a valid boot_id");
    uint8_t oneBit[16] = {0};
    oneBit[15] = 1;
    check(t.begin(node.data(), oneBit), "id/boot_id_one_bit", "any non-zero boot_id is accepted");
  }
  {
    Tracker t;
    begun(t);
    check(t.onConnected(zero) == Connect::InvalidNonce && t.state() == SState::Disconnected &&
              emptySession(t.session()),
          "id/zero_nonce", "an all-zero session_nonce is refused");
    check(connect(t, kNonce1) && t.session().conn.conn_seq == 1, "id/zero_nonce_no_seq",
          "a refused connect consumes no conn_seq");
    feed(t, grantActive(1, kNonce1, 12));
    check(OtaCore::granted(t.session()), "id/granted", "GRANTED");
    check(t.onConnected(zero) == Connect::InvalidNonce && t.state() == SState::Disconnected &&
              emptySession(t.session()) && !OtaCore::granted(t.session()),
          "id/zero_nonce_reconnect", "a refused reconnect clears the previous authority");
    const Bytes n1 = unhexS(kNonce1);
    check(t.onConnected(n1.data()) == Connect::NonceReused, "id/nonce_reused", "the previous nonce is refused");
    check(connect(t, kNonce2) && t.session().conn.conn_seq == 2 && !t.session().grant.applied,
          "id/after_refused", "the next good connect is clean, conn_seq 2");
  }
}

// ---- 13. conn_seq maximum and exhaustion (§4.3, §4.2.4) --------------------------------------

// The tracker's friend: sets the conn_seq counter so the limit is reachable.
namespace OtaSession {
struct TrackerTestProbe {
  static void setLastConnSeq(Tracker& t, uint32_t v) { t.last_conn_seq_ = v; }
};
}  // namespace OtaSession

static void testExhaustion() {
  Tracker t;
  begun(t);
  OtaSession::TrackerTestProbe::setLastConnSeq(t, 0x7FFFFFFE);
  check(connect(t, kNonce1) && t.session().conn.conn_seq == 0x7FFFFFFFu, "seq/max", "pos31 max is usable");
  check(feed(t, grantActive(0x7FFFFFFF, kNonce1, 12)) == Disposition::GrantApplied && OtaCore::granted(t.session()),
        "seq/max_granted", "a grant for conn_seq 2147483647");
  const Bytes n2 = unhexS(kNonce2), n3 = unhexS(kNonce3);
  check(t.onConnected(n2.data()) == Connect::Exhausted && t.state() == SState::Disconnected &&
            emptySession(t.session()) && !OtaCore::granted(t.session()),
        "seq/exhausted", "no conn_seq beyond pos31: refused, previous authority cleared");
  t.onDisconnected();
  check(t.onConnected(n3.data()) == Connect::Exhausted && t.state() == SState::Disconnected, "seq/sticky",
        "exhaustion holds for the rest of the boot");
  const uint8_t zero[16] = {0};
  check(t.onConnected(zero) == Connect::Exhausted, "seq/exhausted_first", "exhaustion is reported first");
  ignored(t, grantActive(0x7FFFFFFF, kNonce1, 13), Disposition::NotConnected, "seq/no_grant");
}

// ---- 14. BLOCKED and an already durable I1 (§5.9, §4.5.3, §5.5.4) -----------------------------

static void testBlockedLocalI2() {
  FakeStore absent;
  static Journal ja, jinit;
  loadJournal(absent, &ja);
  const NodeEvidence ev = evidence(Executor::Absent);

  Tracker t;
  begun(t);
  connect(t, kNonce1);
  feed(t, grantActive(1, kNonce1, 12));
  check(t.state() == SState::Granted, "i2/granted", "control: GRANTED");
  const BaselineRequest b = baselineFor(t.session(), 12);
  static Built i1;
  if (buildI1(ja, ev, t.session(), b, &i1).error != BuildError::None) setupFail("buildI1");

  // The I1 is durable on one key; the other holds nothing (S3: initializing).
  FakeStore init;
  init.val[0].assign(i1.image, i1.image + kRecordSize);
  loadJournal(init, &jinit);
  const Authorization local0 = authorizeLocalI2(jinit);
  check(local0.action == Action::CompleteI2 && local0.state == JournalState::Initializing, "i2/initializing",
        "control: the journal is initializing and the local I2 is due");
  expectOta(authorizeBaseline(jinit, ev, t.session(), b), Action::CompleteI2, Refusal::None, "i2/replay_granted",
            "control: GRANTED, a replay of the held decision completes I2");

  // C-6 on the same connection.
  check(feed(t, grantOther(1, kNonce1, 12, "removed", true)) == Disposition::ProtocolError &&
            t.state() == SState::Blocked && !t.session().grant.applied,
        "i2/blocked", "BLOCKED, grant revoked");

  // BLOCKED forbids new admissions ...
  expectOta(authorizeOta(jinit, ev, t.session(), request()), Action::Ignore, Refusal::NotGranted, "i2/no_ota",
            "no OTA admission while BLOCKED");
  expectOta(authorizeBaseline(ja, ev, t.session(), b), Action::Ignore, Refusal::GrantMismatch, "i2/no_new_i1",
            "no new baseline decision while BLOCKED");
  BaselineRequest other = b;
  pat(other.baseline_id, 7);
  expectOta(authorizeBaseline(jinit, ev, t.session(), other), Action::Ignore, Refusal::GrantMismatch,
            "i2/no_other_decision", "no other baseline decision for the initializing journal");
  static Built scratch;
  check(buildI1(ja, ev, t.session(), b, &scratch).error == BuildError::NotAuthorized, "i2/no_build",
        "buildI1 refuses while BLOCKED");

  // ... but not the completion of the durable I1.
  expectOta(authorizeBaseline(jinit, ev, t.session(), b), Action::CompleteI2, Refusal::None, "i2/replay_blocked",
            "BLOCKED: a replay of the held I1's decision still completes I2 (§4.5.3)");
  expectOta(authorizeLocalI2(jinit), Action::CompleteI2, Refusal::None, "i2/local_blocked",
            "BLOCKED: the local I2 (§5.5.4) is unaffected");

  // After the connection ends, the replay is another connection's decision;
  // the local I2 still completes.
  t.onDisconnected();
  expectOta(authorizeBaseline(jinit, ev, t.session(), b), Action::Ignore, Refusal::SessionMismatch,
            "i2/replay_after_disconnect", "the decision belongs to the ended connection");
  expectOta(authorizeLocalI2(jinit), Action::CompleteI2, Refusal::None, "i2/local_after_disconnect",
            "the local I2 needs no session");
  check(absent.writes == 0 && init.writes == 0, "i2/no_write", "nothing was written");
}

int main() {
  testInitial();
  testConnect();
  testChallenge();
  testVariants();
  testMismatch();
  testRevisions();
  testDisconnect();
  testInvalid();
  testAuthorizer();
  testCore();
  testConflict();
  testIdentifiers();
  testExhaustion();
  testBlockedLocalI2();
  std::printf("%d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
