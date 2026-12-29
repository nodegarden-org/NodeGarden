// Host test: durable OTA admission on the node (docs/OTA_DURABLE_ADMISSION.md).
//
// The real OtaCore::Core with the accepted router, codec, authorizer,
// builders, persistence coordinator, writer and selector, plus the new
// transaction records (journal_txn) and the Core's admission side, over a
// fake NVS store that can fail, tear and lose writes. Every wire message is
// built here, routed and parsed by the production codec, and every message
// the Core produces is parsed back by it. Expectations come from the
// contract (§4.5.4-§4.5.9, §5.3, §5.4, §5.5, §7.3, §7.5, §7.6, §8.1, §8.2,
// §9.3), not from the code under test.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_ota_admission.cpp
//       src/ota/ota_core.cpp src/ota/journal_txn.cpp src/ota/journal_persist.cpp
//       src/ota/journal_build.cpp src/ota/journal_authorize.cpp src/ota/ota_inbound.cpp
//       src/ota/ota_session.cpp src/ota/journal_state.cpp src/ota/journal_write.cpp
//       src/ota/journal_select.cpp src/ota/journal_record.cpp src/ota/protocol_v1.cpp
//       src/ota/canonical_json.cpp src/ota/sha256.cpp -o /tmp/t && /tmp/t
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "ota/codes.h"
#include "ota/journal_txn.h"
#include "ota/ota_core.h"
#include "ota/ota_inbound.h"
#include "ota/sha256.h"

using namespace OtaJournal;
using OtaCore::Core;
using OtaCore::Intent;
using OtaCore::Receipt;
using OtaCore::Step;
using OtaCore::StepEffect;
using OtaProtocol::Parsed;

typedef std::vector<uint8_t> Bytes;

static int failures = 0, checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    std::printf("FAIL %s: %s\n", id.c_str(), what.c_str());
  }
}

static void setupFail(const std::string& what) {
  std::printf("SETUP: %s\n", what.c_str());
  std::exit(2);
}

// ---- records and store ---------------------------------------------------------

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}

static const uint32_t kRunLen = 1055952;
static const int kRunSeed = 3, kGenSeed = 1, kGen2Seed = 5;
static const uint32_t kOrd = 3;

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
  return r;
}

static Bytes enc(const Record& r) {
  Bytes b(kRecordSize);
  if (encode(r, b.data()) != Check::Ok) setupFail("encode failed");
  return b;
}

enum class Fault { None, FailNoEffect, TornFail };

static int keyIndex(const char* key) {
  if (std::strcmp(key, kKeyA) == 0) return 0;
  if (std::strcmp(key, kKeyB) == 0) return 1;
  return -1;
}

struct FakeStore : JournalStore {
  bool present[2] = {false, false};
  Bytes val[2];
  std::vector<Fault> plan;  // fault of write #i from now on
  int writes = 0;
  virtual ~FakeStore() {}
  void put(int i, const Bytes& v) {
    present[i] = true;
    val[i] = v;
  }
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    const int i = keyIndex(key);
    if (i < 0 || !present[i]) return ReadStatus::NotFound;
    if (val[i].size() > cap) return ReadStatus::Error;
    std::memcpy(buf, val[i].data(), val[i].size());
    *len = val[i].size();
    return ReadStatus::Ok;
  }
  bool writeBlob(const char* key, const uint8_t* buf, size_t len) override {
    const int i = keyIndex(key);
    if (i < 0 || len != kRecordSize) return false;
    const Fault f = plan.empty() ? Fault::None : plan.front();
    if (!plan.empty()) plan.erase(plan.begin());
    ++writes;
    switch (f) {
      case Fault::None: put(i, Bytes(buf, buf + len)); return true;
      case Fault::FailNoEffect: return false;
      case Fault::TornFail: put(i, Bytes(kRecordSize, 0x5A)); return false;
    }
    return false;
  }
};

static void fBase(FakeStore& s) {
  s.put(0, enc(baseR(1)));
  s.put(1, enc(baseR(2)));
}

// ---- evidence and session ------------------------------------------------------

static void putEntry(uint8_t out[32], uint32_t seq, uint32_t state, uint32_t crc) {
  std::memset(out, 0xFF, 32);
  for (int i = 0; i < 4; ++i) {
    out[i] = static_cast<uint8_t>(seq >> (8 * i));
    out[24 + i] = static_cast<uint8_t>(state >> (8 * i));
    out[28 + i] = static_cast<uint8_t>(crc >> (8 * i));
  }
}

static NodeEvidence goodEv() {
  NodeEvidence e;
  std::memset(&e, 0, sizeof e);
  e.running.slot = kRunningOta0;
  e.running.img_state = OtaCodes::kOtaValid;
  e.running.identity_known = true;
  pat(e.running.sha256, kRunSeed);
  e.running.len = kRunLen;
  e.otadata.read_ok = true;
  putEntry(e.otadata.entry[0], 1, 2 /* raw VALID */, 0x4743989Au /* crc(seq 1) */);
  std::memset(e.otadata.entry[1], 0xFF, 32);
  e.platform.firmware_target = "esp32";
  e.platform.inactive_slot_size = 0x140000;
  e.platform.nvs_free_entries = 300;
  e.platform.rng = Rng::RfBacked;
  e.platform.executor = Executor::TestFake;
  e.platform.fw_version = "0.4.0-alpha.2";
  e.platform.fw_build_hash = "a937489-dirty";
  return e;
}

static Session session(int nonceSeed = 51, uint32_t conn = 2) {
  Session s;
  std::memset(&s, 0, sizeof s);
  s.conn.node_id[0] = 0x3c;
  s.conn.node_id[1] = 0x71;
  s.conn.node_id[2] = 0xbf;
  pat(s.conn.boot_id, 50);
  s.conn.conn_seq = conn;
  pat(s.conn.session_nonce, nonceSeed);
  s.grant.applied = true;
  std::memcpy(s.grant.boot_id, s.conn.boot_id, 16);
  s.grant.conn_seq = conn;
  std::memcpy(s.grant.session_nonce, s.conn.session_nonce, 16);
  s.grant.grant_rev = 12;
  s.grant.registration = Registration::Active;
  s.grant.authority = Authority::Ok;
  pat(s.grant.generation, kGenSeed);
  s.grant.ordinal = kOrd;
  s.grant.ota_v = 1;
  return s;
}

static Session disconnected() {
  Session s = session();
  s.conn.conn_seq = 0;
  std::memset(s.conn.session_nonce, 0, 16);
  std::memset(&s.grant, 0, sizeof s.grant);
  return s;
}

// ---- wire --------------------------------------------------------------------------

static std::string hexOf(const uint8_t* b, size_t n) {
  static const char* kHex = "0123456789abcdef";
  std::string s;
  for (size_t i = 0; i < n; ++i) {
    s += kHex[b[i] >> 4];
    s += kHex[b[i] & 15];
  }
  return s;
}

static const char kSelf[] = "3c71bf";
static std::unique_ptr<Parsed> gParsed(new Parsed());

static const Parsed& routed(const char* topic, const std::string& msg) {
  const uint8_t* data = reinterpret_cast<const uint8_t*>(msg.data());
  const OtaInbound::Decision d = OtaInbound::route(topic, data, msg.size(), kSelf);
  if (d.route != OtaInbound::Route::V1) setupFail(std::string("not routed V1: ") + msg);
  OtaInbound::parseV1(d, data, msg.size(), kSelf, *gParsed);
  return *gParsed;
}
static const Parsed& cmd(const std::string& msg) { return routed("nodegarden/3c71bf/cmd", msg); }
static const Parsed& grantCh(const std::string& msg) { return routed("nodegarden/session/3c71bf/grant", msg); }

static std::string build(OtaProtocol::MessageBuilder& b) {
  char out[1024];
  const size_t n = b.write(out, sizeof out);
  if (n == 0) setupFail("builder");
  return std::string(out, n);
}

static uint8_t gCmd[8], gArt[32];
static const uint32_t kOpSeq = 5, kSize = 1084704;

static std::string otaMsg(uint32_t op_seq = kOpSeq, int cmdSeed = 60) {
  pat(gCmd, cmdSeed);
  pat(gArt, 62);
  uint8_t gen[16];
  pat(gen, kGenSeed);
  const std::string c = "cmd_" + hexOf(gCmd, 8), g = "gen_" + hexOf(gen, 16), a = hexOf(gArt, 32);
  const OtaProtocol::OtaBinding fb = {c.c_str(), g.c_str(), op_seq, a.c_str(), kSize,
                                      "0.4.0-alpha.3", "859c94d", "esp32"};
  char fp[65];
  OtaProtocol::fingerprint(fb, fp);
  const std::string url = "http://nodegarden.local:8000/api/ota/artifacts/" + a + ".bin";
  OtaProtocol::MessageBuilder b;
  b.addString("cmd", "ota");
  b.addUint("ota_v", 1);
  b.addString("command_id", c.c_str());
  b.addString("node_generation", g.c_str());
  b.addUint("op_seq", op_seq);
  b.addString("artifact_sha256", a.c_str());
  b.addUint("size", kSize);
  b.addString("url", url.c_str());
  b.addString("target_version", "0.4.0-alpha.3");
  b.addString("target_build_hash", "859c94d");
  b.addString("firmware_target", "esp32");
  b.addString("fingerprint", fp);
  return build(b);
}

static const Record& sel(const Core& c) {
  const Record* r = selectedRecord(c.journal());
  if (r == nullptr) setupFail("no selected record");
  return *r;
}

enum class Spoil { None, Nonce, Boot, Session, Command, Generation, OpSeq, Fingerprint };

static std::string authorizeMsg(const Record& r, bool authorized, Spoil spoil = Spoil::None,
                                uint32_t start_within_s = 60) {
  std::string nonce = hexOf(r.admission_nonce, 16), boot = hexOf(r.admit_boot_id, 16),
              sn = hexOf(r.session_nonce, 16), c = "cmd_" + hexOf(r.command_id, 8),
              g = "gen_" + hexOf(r.txn_generation, 16), fp = hexOf(r.fingerprint, 32);
  uint32_t op = r.op_seq;
  switch (spoil) {
    case Spoil::None: break;
    case Spoil::Nonce: nonce[0] = nonce[0] == 'a' ? 'b' : 'a'; break;
    case Spoil::Boot: boot[0] = boot[0] == 'a' ? 'b' : 'a'; break;
    case Spoil::Session: sn[0] = sn[0] == 'a' ? 'b' : 'a'; break;
    case Spoil::Command: c[5] = c[5] == 'a' ? 'b' : 'a'; break;
    case Spoil::Generation: g[5] = g[5] == 'a' ? 'b' : 'a'; break;
    case Spoil::OpSeq: op += 1; break;
    case Spoil::Fingerprint: fp[0] = fp[0] == 'a' ? 'b' : 'a'; break;
  }
  OtaProtocol::MessageBuilder b;
  b.addString("cmd", "ota_authorize");
  b.addUint("ota_v", 1);
  b.addString("decision", authorized ? "authorized" : "refused");
  b.addString("admission_nonce", nonce.c_str());
  b.addString("boot_id", boot.c_str());
  b.addString("session_nonce", sn.c_str());
  b.addString("command_id", c.c_str());
  b.addString("node_generation", g.c_str());
  b.addUint("op_seq", op);
  b.addString("fingerprint", fp.c_str());
  if (authorized) {
    b.addString("admission_id", "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7");
    b.addUint("start_within_s", start_within_s);
    b.addUint("install_within_s", 780);
  } else {
    b.addString("reason", "gate_closed");
  }
  return build(b);
}

static std::string receiptMsg(const Record& r, int slot, const char* disposition, bool final,
                              bool wrongDigest = false, uint32_t need = 1) {
  std::string d = hexOf(r.slots[slot].payload_sha256, 32);
  if (wrongDigest) d[0] = d[0] == 'a' ? 'b' : 'a';
  const std::string c = "cmd_" + hexOf(r.command_id, 8), g = "gen_" + hexOf(r.txn_generation, 16);
  OtaProtocol::MessageBuilder b;
  b.addString("cmd", "ota_receipt");
  b.addUint("ota_v", 1);
  b.addString("command_id", c.c_str());
  b.addString("node_generation", g.c_str());
  b.addUint("event_seq", static_cast<uint32_t>(slot + 1));
  b.addString("payload_sha256", d.c_str());
  b.addString("disposition", disposition);
  b.addBool("final", final);
  if (!final) b.addUintArray("need", &need, 1);
  return build(b);
}

// ---- world ---------------------------------------------------------------------------

struct FakeRng : OtaCore::NonceSource {
  int draws = 0;
  virtual ~FakeRng() {}
  bool draw(uint8_t out[16]) override {
    ++draws;
    for (int i = 0; i < 16; ++i) out[i] = static_cast<uint8_t>(((70 + draws + i) % 255) + 1);
    return true;
  }
};

// The owner's authority check (§8.4): `live` false models a Wi-Fi loss the
// event task counted while the Core was working; `after` calls first.
struct FakeAuthority : OtaCore::AuthorityProbe {
  bool live = true;
  int calls = 0, after = -1;  // after >= 0: false from call number `after` on
  virtual ~FakeAuthority() {}
  bool current(const Session&) override {
    const int n = calls++;
    return live && (after < 0 || n < after);
  }
};

struct World {
  FakeStore st;
  FakeRng rng;
  FakeAuthority auth;
  std::unique_ptr<Core> core;
  Session s = session();
  NodeEvidence ev = goodEv();
  Step boot = {StepEffect::None, nullptr, nullptr};
  explicit World(void (*fill)(FakeStore&) = fBase) {
    fill(st);
    restart();
  }
  // A reboot: a new Core over the same store (the boot rows run in begin()),
  // then the first connection's setBoot with this boot's recovery evidence
  // (`ev` as it is now).
  void restart(int bootSeed = 50) {
    core.reset(new Core(st, rng));
    core->bindAuthority(&auth);
    core->begin(&boot);
    uint8_t b[16];
    pat(b, bootSeed);
    core->setBoot(b, ev.running, ev.otadata);
    pat(s.conn.boot_id, bootSeed);
    std::memcpy(s.grant.boot_id, s.conn.boot_id, 16);
  }
  OtaCore::Outcome admit(uint32_t now = 1000) { return core->onOta(cmd(otaMsg()), ev, s, now); }
};

// The codec's verdict on bytes the Core produced (status channel).
static bool parsesAs(const char* data, size_t n, OtaProtocol::Kind k) {
  Parsed p;
  return n > 0 && OtaProtocol::parse(OtaProtocol::Channel::Status, data, n, p) == OtaProtocol::Error::None &&
         p.kind == k;
}

static std::string field(const char* data, size_t n, const char* path) {
  Parsed p;
  if (OtaProtocol::parse(OtaProtocol::Channel::Status, data, n, p) != OtaProtocol::Error::None) return "?";
  const char* s;
  size_t len;
  uint64_t v;
  if (p.getString(path, s, len)) return std::string(s, len);
  if (p.getUint(path, v)) return std::to_string(v);
  return "";
}

// A fresh Journal loaded from the store: what the next boot would select.
static bool reloadSelects(FakeStore& st, uint8_t phase) {
  std::unique_ptr<Journal> j(new Journal());
  loadJournal(st, j.get());
  const Record* r = selectedRecord(*j);
  return r != nullptr && r->phase == phase;
}

// ---- tests -----------------------------------------------------------------------------

static void testAdmissionRequest() {
  World w;
  const OtaCore::Outcome o = w.admit(1000);
  check(o.intent == Intent::SendAdmissionRequest, "AR-1", "a valid ota in GRANTED writes T01");
  check(reloadSelects(w.st, OtaCodes::kPhaseAdmitRequested), "AR-1", "T01 is durable before any send");
  check(w.core->admissionRequestDue(w.s, 1000), "AR-2", "the first request is due at once");
  char out[800];
  Parsed scratch;
  const size_t n = w.core->admissionRequest(out, sizeof out, scratch);
  check(parsesAs(out, n, OtaProtocol::Kind::AdmissionRequest), "AR-3", "admission_request parses (codec)");
  const Record& r = sel(*w.core);
  check(field(out, n, "admission_nonce") == hexOf(r.admission_nonce, 16), "AR-3", "nonce from the record");
  check(field(out, n, "session_nonce") == hexOf(w.s.conn.session_nonce, 16), "AR-3", "this connection");
  check(field(out, n, "source_app_sha256") == hexOf(w.ev.running.sha256, 32), "AR-3", "source = H(R)");
  check(field(out, n, "dest_slot") == "ota_1" && field(out, n, "source_slot") == "ota_0", "AR-3", "slots");
  w.core->admissionRequestSent(1000);
  check(!w.core->admissionRequestDue(w.s, 14999), "AR-4", "no resend before 15 s");
  check(w.core->admissionRequestDue(w.s, 16000), "AR-4", "resend after 15 s");
  // A duplicate ota: a replay, no write, one resend now (§4.5.11).
  const int writes = w.st.writes;
  w.core->admissionRequestSent(16000);
  const OtaCore::Outcome dup = w.admit(17000);
  check(dup.intent == Intent::Replay && w.st.writes == writes, "AR-5", "duplicate ota: replay, no NVS write");
  w.core->replayRequested(17000);
  check(w.core->admissionRequestDue(w.s, 17000), "AR-5", "the replay resends at once");
  char again[800];
  check(w.core->admissionRequest(again, sizeof again, scratch) == n && std::memcmp(again, out, n) == 0, "AR-5",
        "identical bytes on every resend");
  w.core->admissionRequestSent(17000);
  check(!w.core->admissionRequestDue(w.s, 61000), "AR-6", "never after admission_wait_s from the first send");
  // Never in another connection (§4.5.5).
  check(!w.core->admissionRequestDue(session(77, 3), 20000), "AR-7", "never resent after a reconnect");
}

static void testExecutorAbsent() {
  World w;
  w.ev.platform.executor = Executor::Absent;
  const OtaCore::Outcome o = w.admit();
  check(o.intent == Intent::Reject && o.reason && std::strcmp(o.reason, "executor_absent") == 0, "EX-1",
        "production executor absent: rejected / executor_absent");
  check(w.st.writes == 0 && w.rng.draws == 0, "EX-1", "no nonce, no write");
  check(!w.core->admissionRequestDue(w.s, 1000) && w.core->eventDue(w.s, 1000) < 0, "EX-2",
        "nothing to send but the stateless reply");
}

static void admittedAndSent(World& w, uint32_t now = 1000) {
  if (w.admit(now).intent != Intent::SendAdmissionRequest) setupFail("T01");
  w.core->admissionRequestSent(now);
}

static void testAuthorized() {
  World w;
  admittedAndSent(w);
  const Record r1 = sel(*w.core);
  const Step st = w.core->onAuthorize(cmd(authorizeMsg(r1, true)), w.s, 5000);
  check(st.effect == StepEffect::Written && std::strcmp(st.row, "T02") == 0, "AU-1", "authorized -> T02");
  const Record& r = sel(*w.core);
  check(r.phase == OtaCodes::kPhaseAuthorized && r.slots[0].kind == OtaCodes::kKindAccepted, "AU-1",
        "AUTHORIZED with slot 1 accepted");
  check(reloadSelects(w.st, OtaCodes::kPhaseAuthorized), "AU-1", "durable: a reload selects AUTHORIZED");
  check(w.core->eventDue(w.s, 5000) == 0, "AU-2", "slot 1 is due after the write");
  char out[800];
  Parsed scratch;
  const size_t n = w.core->eventBytes(0, out, sizeof out, scratch);
  uint8_t d[32];
  OtaProtocol::Sha256 h;
  h.update(out, n);
  h.finish(d);
  check(parsesAs(out, n, OtaProtocol::Kind::Accepted), "AU-3", "accepted parses");
  check(std::memcmp(d, r.slots[0].payload_sha256, 32) == 0, "AU-3", "payload identity: digest frozen in the write");
  check(field(out, n, "admission_id") == "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7", "AU-3", "admission_id");
  check(field(out, n, "boot_id") == hexOf(r.admit_boot_id, 16), "AU-3", "boot = admitting boot");
  // Duplicate / late responses: ignored, no write (§4.5.6, §4.5.11).
  const int writes = w.st.writes;
  w.core->onAuthorize(cmd(authorizeMsg(r1, true)), w.s, 5100);
  w.core->onAuthorize(cmd(authorizeMsg(r1, false)), w.s, 5200);
  check(w.st.writes == writes, "AU-4", "a duplicate authorization or a late refusal writes nothing");
  check(w.core->counters().authorize_ignored == 2, "AU-4", "both counted");
}

static void testAuthorizeGuards() {
  const Spoil spoils[] = {Spoil::Nonce, Spoil::Boot, Spoil::Session, Spoil::Command,
                          Spoil::Generation, Spoil::OpSeq, Spoil::Fingerprint};
  for (Spoil sp : spoils) {
    World w;
    admittedAndSent(w);
    const Record r = sel(*w.core);
    const int writes = w.st.writes;
    w.core->onAuthorize(cmd(authorizeMsg(r, true, sp)), w.s, 5000);
    check(w.st.writes == writes && sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested,
          "AG-" + std::to_string(static_cast<int>(sp)), "an echo that differs from the record is ignored");
  }
  {  // Another connection (a reconnect between request and answer).
    World w;
    admittedAndSent(w);
    const Record r = sel(*w.core);
    const int writes = w.st.writes;
    w.core->onAuthorize(cmd(authorizeMsg(r, true)), session(77, 3), 5000);
    check(w.st.writes == writes, "AG-conn", "an authorization in another connection is ignored");
  }
  {  // After admission_wait_s from the first request.
    World w;
    admittedAndSent(w, 1000);
    const Record r = sel(*w.core);
    w.core->onAuthorize(cmd(authorizeMsg(r, true)), w.s, 61000);
    check(sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested, "AG-late", "a late authorization is ignored");
  }
  {  // C-5: a newer grant held in RAM (not adopted) silences the answer.
    World w;
    admittedAndSent(w);
    const Record r = sel(*w.core);
    Session newer = w.s;
    pat(newer.grant.generation, kGen2Seed);
    newer.grant.ordinal = kOrd + 1;
    w.core->onAuthorize(cmd(authorizeMsg(r, true)), newer, 5000);
    check(sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested, "AG-C5", "pending newer grant: ignored");
  }
  {  // Not GRANTED (C-6 BLOCKED: no applied grant).
    World w;
    admittedAndSent(w);
    const Record r = sel(*w.core);
    Session blocked = w.s;
    std::memset(&blocked.grant, 0, sizeof blocked.grant);
    w.core->onAuthorize(cmd(authorizeMsg(r, true)), blocked, 5000);
    check(sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested, "AG-C6", "BLOCKED: no T02");
  }
  {  // A request never sent cannot be answered.
    World w;
    w.admit(1000);
    const Record r = sel(*w.core);
    w.core->onAuthorize(cmd(authorizeMsg(r, true)), w.s, 2000);
    check(sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested, "AG-unsent", "no answer to an unsent request");
  }
}

static void finalReceipt(World& w, int slot, bool protocol = false) {
  const Receipt rc = w.core->onReceipt(cmd(receiptMsg(sel(*w.core), slot, protocol ? "conflict" : "applied", true)), w.s);
  if (rc.kind != Receipt::Final) setupFail("receipt not final");
  std::memcpy(w.s.receipts.command_id, rc.command_id, 8);
  w.s.receipts.final_mask = static_cast<uint8_t>(w.s.receipts.final_mask | 1u << rc.slot);
  if (rc.protocol) w.s.receipts.protocol_mask = static_cast<uint8_t>(w.s.receipts.protocol_mask | 1u << rc.slot);
}

static void testRefusedAndRetired() {
  World w;
  admittedAndSent(w);
  const Record r1 = sel(*w.core);
  const Step st = w.core->onAuthorize(cmd(authorizeMsg(r1, false)), w.s, 5000);
  check(st.effect == StepEffect::Written && std::strcmp(st.row, "T03") == 0, "RF-1", "refused -> T03");
  const Record& r = sel(*w.core);
  check(r.phase == OtaCodes::kPhaseDoneFailed && r.slots[2].kind == OtaCodes::kKindFailed &&
            r.slots[2].reason == OtaCodes::kReasonNotAuthorized && r.slots[0].kind == OtaCodes::kKindEmpty,
        "RF-1", "DONE_FAILED, E3fa, not_authorized");
  check(w.core->eventDue(w.s, 5000) == 2, "RF-2", "slot 3 due");
  char out[800];
  Parsed scratch;
  const size_t n = w.core->eventBytes(2, out, sizeof out, scratch);
  check(parsesAs(out, n, OtaProtocol::Kind::Failed) && field(out, n, "phase") == "admission" &&
            field(out, n, "bytes") == "0" && field(out, n, "admission_id").empty(),
        "RF-2", "failed / admission / bytes 0 / no admission_id");
  w.core->eventSent(2, 5000);
  check(w.core->eventDue(w.s, 10000) < 0 && w.core->eventDue(w.s, 20001) == 2, "RF-3", "stop-and-wait resend 15 s");
  w.core->eventSent(2, 20001);
  check(w.core->eventDue(w.s, 20001 + 29999) < 0 && w.core->eventDue(w.s, 20001 + 30000) == 2, "RF-3",
        "backoff doubles");
  // A receipt for another digest: ignored and counted; no retirement.
  const Receipt bad = w.core->onReceipt(cmd(receiptMsg(r, 2, "applied", true, true)), w.s);
  check(bad.kind == Receipt::Ignored && w.core->counters().receipt_ignored == 1, "RC-1", "wrong digest ignored");
  check(w.core->service(w.s, 21000).effect == StepEffect::None, "RC-1", "no retirement without a final receipt");
  // A staged receipt never retires.
  const Receipt staged = w.core->onReceipt(cmd(receiptMsg(r, 2, "awaiting_predecessor", false)), w.s);
  check(staged.kind == Receipt::Staged, "RC-2", "staged");
  check(w.core->service(w.s, 21000).effect == StepEffect::None, "RC-2", "a staged receipt never retires");
  const int writes = w.st.writes;
  finalReceipt(w, 2);
  check(w.core->eventDue(w.s, 21000) < 0, "RC-3", "final: nothing left to send");
  const Step ret = w.core->service(w.s, 21000);
  check(ret.effect == StepEffect::Written && std::strcmp(ret.row, "T11") == 0 && w.st.writes == writes + 1,
        "RT-1", "T11 once every present slot is final");
  const Record& t = sel(*w.core);
  check(t.phase == OtaCodes::kPhaseNone && t.last_outcome == OtaCodes::kOutcomeFailed &&
            t.last_reason == OtaCodes::kReasonNotAuthorized && t.hw_op_seq == kOpSeq &&
            std::memcmp(t.last_command_id, r1.command_id, 8) == 0 && t.last_running_slot == 0 &&
            std::memcmp(t.last_running_sha256, r1.source_sha256, 32) == 0,
        "RT-1", "tombstone = slot 3; mark kept; last_running = the source");
  check(reloadSelects(w.st, OtaCodes::kPhaseNone), "RT-1", "retirement durable");
  // A staged receipt after the final one / after retirement: ignored.
  check(w.core->onReceipt(cmd(receiptMsg(r1, 2, "awaiting_predecessor", false)), w.s).kind == Receipt::Ignored,
        "RC-4", "after retirement every receipt is ignored");
  // The same operation again: stale (mark kept, §4.5.4 step 5).
  const OtaCore::Outcome again = w.admit(30000);
  check(again.intent == Intent::Reject && std::strcmp(again.reason, "stale_operation") == 0, "RT-2",
        "the retired op_seq is stale");
}

// E3fp (slots 1 and 3): retirement waits for EVERY present slot (§7.6).
static void testRetireNeedsEverySlot() {
  World w;
  admittedAndSent(w);
  w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5000);
  w.core->service(w.s, 65000);  // T05
  finalReceipt(w, 2);
  check(w.core->service(w.s, 66000).effect == StepEffect::None && sel(*w.core).phase == OtaCodes::kPhaseDoneFailed,
        "RT-4", "slot 3 final, slot 1 not: no retirement");
  check(w.core->eventDue(w.s, 66000) == 0, "RT-4", "slot 1 still due");
  finalReceipt(w, 0);
  check(w.core->service(w.s, 67000).effect == StepEffect::Written && sel(*w.core).phase == OtaCodes::kPhaseNone,
        "RT-4", "both final: T11");
}

static void testProtocolErrorReceipt() {
  World w;
  admittedAndSent(w);
  w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), false)), w.s, 5000);
  finalReceipt(w, 2, true);
  w.core->service(w.s, 6000);
  check((sel(*w.core).life_flags & kLifeProtocolError) != 0, "RT-3",
        "a conflict / rejected_protocol final sets protocol_error at retirement");
}

static void testInterruptions() {
  {  // Disconnect while ADMIT_REQUESTED (T03).
    World w;
    admittedAndSent(w);
    const Step st = w.core->service(disconnected(), 2000);
    check(st.effect == StepEffect::Written && std::strcmp(st.why, "admission_interrupted") == 0, "IN-1",
          "disconnect -> T03 admission_interrupted");
    check(sel(*w.core).slots[2].reason == OtaCodes::kReasonAdmissionInterrupted, "IN-1", "reason stored");
  }
  {  // Reconnect (another nonce).
    World w;
    admittedAndSent(w);
    check(w.core->service(session(77, 3), 2000).effect == StepEffect::Written, "IN-2", "reconnect -> T03");
  }
  {  // Timeout (§8.2: admission_wait_s from the first send).
    World w;
    admittedAndSent(w, 1000);
    check(w.core->service(w.s, 60999).effect == StepEffect::None, "IN-3", "no timeout before 60 s");
    const Step st = w.core->service(w.s, 61000);
    check(st.effect == StepEffect::Written && std::strcmp(st.why, "admission_timeout") == 0, "IN-3",
          "T03 admission_timeout");
  }
  {  // Never sent (publication kept failing): bounded from the T01 write.
    World w;
    w.admit(1000);
    check(w.core->service(w.s, 61000).effect == StepEffect::Written, "IN-4", "unsent request ends too");
  }
  {  // Reboot while ADMIT_REQUESTED: R-A1, event boot = the new boot.
    World w;
    admittedAndSent(w);
    w.restart(90);
    check(sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested, "IN-5", "begin() alone writes nothing (no boot id)");
    const Step st = w.core->service(w.s, 500);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, "R-A1") == 0, "IN-5", "R-A1");
    uint8_t b[16];
    pat(b, 90);
    check(std::memcmp(sel(*w.core).slots[2].event_boot_id, b, 16) == 0, "IN-5",
          "the failure's boot is the boot that determined it");
  }
  {  // T05: AUTHORIZED, no executor start within start_within_s.
    World w;
    admittedAndSent(w);
    w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true, Spoil::None, 60)), w.s, 5000);
    check(w.core->service(w.s, 64999).effect == StepEffect::None, "IN-6", "no T05 before start_within_s");
    const Step st = w.core->service(w.s, 65000);
    const Record& r = sel(*w.core);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, "T05") == 0 &&
              r.slots[2].reason == OtaCodes::kReasonInstallTimeout && r.slots[2].aux8 == OtaCodes::kFailedDownload &&
              (r.slots[2].flags & kSlotBytesKnown) != 0 && r.slots[2].aux32 == 0 &&
              r.slots[0].kind == OtaCodes::kKindAccepted,
          "IN-6", "T05 install_timeout / download / bytes 0, slot 1 kept (E3fp)");
    char out[800];
    Parsed scratch;
    const size_t n = w.core->eventBytes(2, out, sizeof out, scratch);
    check(field(out, n, "admission_id") == "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7", "IN-6", "post-phase failed");
    check(w.core->eventDue(w.s, 65000) == 0, "IN-6", "stop-and-wait: slot 1 first");
  }
  {  // Reboot while AUTHORIZED: R-A2, bytes unknown (omitted).
    World w;
    admittedAndSent(w);
    w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5000);
    w.restart(91);
    const Step st = w.core->service(w.s, 100);
    const Record& r = sel(*w.core);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, "R-A2") == 0 &&
              r.slots[2].reason == OtaCodes::kReasonInterrupted && (r.slots[2].flags & kSlotBytesKnown) == 0,
          "IN-7", "R-A2 interrupted, bytes unknown");
    char out[800];
    Parsed scratch;
    const size_t n = w.core->eventBytes(2, out, sizeof out, scratch);
    check(n > 0 && field(out, n, "bytes").empty(), "IN-7", "bytes omitted");
  }
}

static void testGenerationRules() {
  {  // o > oa in idle: adoption.
    World w;
    Session g = w.s;
    pat(g.grant.generation, kGen2Seed);
    g.grant.ordinal = kOrd + 1;
    g.grant.grant_rev = 20;
    const Step st = w.core->onGrant(g, w.ev.running, 1000);
    const Record& r = sel(*w.core);
    check(st.effect == StepEffect::Written && r.assoc_ordinal == kOrd + 1 && r.assoc_grant_rev == 20, "GN-1",
          "T16 adoption");
    const int writes = w.st.writes;
    w.core->onGrant(g, w.ev.running, 1000);
    check(w.st.writes == writes, "GN-1", "the same grant again: no write");
  }
  {  // §5.4: adoption in ADMIT_REQUESTED ends the transaction in the same write.
    World w;
    admittedAndSent(w);
    const int writes = w.st.writes;
    Session g = w.s;
    pat(g.grant.generation, kGen2Seed);
    g.grant.ordinal = kOrd + 1;
    w.core->onGrant(g, w.ev.running, 1000);
    const Record& r = sel(*w.core);
    check(w.st.writes == writes + 1 && r.phase == OtaCodes::kPhaseDoneFailed &&
              r.slots[2].reason == OtaCodes::kReasonGenerationReplaced && r.assoc_ordinal == kOrd + 1 &&
              r.txn_ordinal == kOrd,
          "GN-2", "one write: association + DONE_FAILED generation_replaced; txn generation kept");
    char out[800];
    Parsed scratch;
    const size_t n = w.core->eventBytes(2, out, sizeof out, scratch);
    uint8_t gen1[16];
    pat(gen1, kGenSeed);
    check(field(out, n, "node_generation") == "gen_" + hexOf(gen1, 16), "GN-2",
          "the event names the transaction's generation (never relabelled)");
  }
  {  // o == oa, g != ga: conflict fence, written once.
    World w;
    Session g = w.s;
    pat(g.grant.generation, kGen2Seed);
    check(w.core->onGrant(g, w.ev.running, 1000).effect == StepEffect::Written &&
              (sel(*w.core).life_flags & kLifeFenceConflict) != 0,
          "GN-3", "conflict fence");
    const int writes = w.st.writes;
    w.core->onGrant(g, w.ev.running, 1000);
    check(w.st.writes == writes, "GN-3", "written once");
    check(w.admit().intent == Intent::None && w.st.writes == writes, "GN-3", "a fenced node admits nothing");
  }
  {  // o < oa: regression fence.
    World w;
    Session g = w.s;
    g.grant.ordinal = kOrd - 1;
    w.core->onGrant(g, w.ev.running, 1000);
    check((sel(*w.core).life_flags & kLifeFenceRegression) != 0, "GN-4", "regression fence");
  }
  {  // Not active/ok: no association change.
    World w;
    Session g = w.s;
    pat(g.grant.generation, kGen2Seed);
    g.grant.ordinal = kOrd + 1;
    g.grant.authority = Authority::Quarantined;
    w.core->onGrant(g, w.ev.running, 1000);
    check(w.st.writes == 0, "GN-5", "quarantined grant: nothing written");
  }
  {  // Journal not idle/active (external_change): RAM verdict only.
    World w;
    NodeEvidence other = w.ev;
    other.running.slot = kRunningOta1;
    Session g = w.s;
    g.grant.ordinal = kOrd - 1;
    w.core->onGrant(g, other.running, 1000);
    check(w.st.writes == 0 && w.core->ramFence(g) == 1, "GN-6", "RAM-only fence verdict (§5.3 first row)");
    check(w.core->ramFence(session(77, 3)) == 0, "GN-6", "cleared for another connection");
  }
}

static void testWriteFaults() {
  {  // T02 not written (DEFINITE): §8.1 T02 "§7.7 · restart" -> §7.7, not a restart.
    World w;
    admittedAndSent(w);  // first send at 1000
    w.st.plan = {Fault::FailNoEffect};
    const Step st = w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5000);
    check(st.effect == StepEffect::NotWritten && !w.core->halted() &&
              sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested && sel(*w.core).slots[0].kind == OtaCodes::kKindEmpty,
          "WF-1", "T02 DEFINITE: no restart, no erase, no accepted; ADMIT_REQUESTED stays");
    check(w.core->eventDue(w.s, 5000) < 0 && !w.core->admissionRequestDue(w.s, 20000), "WF-1",
          "nothing published, no further admission_request");
    const int writes = w.st.writes;
    const Step again = w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5001);
    check(again.effect == StepEffect::None && w.st.writes == writes, "WF-1",
          "a repeated authorization is not taken (no second T02)");
    check(w.core->service(w.s, 60999).effect == StepEffect::None && w.st.writes == writes, "WF-1",
          "nothing before the window's end");
    const Step t03 = w.core->service(w.s, 61000);
    const Record& r = sel(*w.core);
    check(t03.effect == StepEffect::Written && std::strcmp(t03.row, "T03") == 0 &&
              r.phase == OtaCodes::kPhaseDoneFailed && r.slots[2].reason == OtaCodes::kReasonJournalWriteFailed &&
              r.slots[2].aux8 == OtaCodes::kFailedAdmission,
          "WF-1", "window end: T03 journal_write_failed, phase admission");
  }
  {  // WF-1b: the window also ends by a disconnect; the reason stays journal_write_failed.
    World w;
    admittedAndSent(w);
    w.st.plan = {Fault::FailNoEffect};
    w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5000);
    const Step st = w.core->service(disconnected(), 6000);
    check(st.effect == StepEffect::Written && sel(*w.core).slots[2].reason == OtaCodes::kReasonJournalWriteFailed,
          "WF-1b", "disconnect after T02 DEFINITE: T03 journal_write_failed");
  }
  {  // WF-1c: that T03 fails too: retried after the wait with the same reason.
    World w;
    admittedAndSent(w);
    w.st.plan = {Fault::FailNoEffect, Fault::FailNoEffect};
    w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5000);
    check(w.core->service(w.s, 61000).effect == StepEffect::NotWritten && !w.core->halted(), "WF-1c",
          "T03 DEFINITE: no restart (hello reports)");
    const int writes = w.st.writes;
    for (uint32_t t = 61001; t < 76000; t += 997) w.core->service(w.s, t);
    check(w.st.writes == writes, "WF-1c", "no write before the retry wait");
    const Step st = w.core->service(w.s, 76000);
    check(st.effect == StepEffect::Written && sel(*w.core).slots[2].reason == OtaCodes::kReasonJournalWriteFailed,
          "WF-1c", "retried once due, the decided reason kept");
  }
  {  // WF-1d: T03 not_authorized DEFINITE: same reason retried (not admission_interrupted).
    World w;
    admittedAndSent(w);
    w.st.plan = {Fault::FailNoEffect};
    check(w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), false)), w.s, 5000).effect == StepEffect::NotWritten &&
              !w.core->halted() && !w.core->admissionRequestDue(w.s, 30000),
          "WF-1d", "refused, T03 DEFINITE: stays, no more requests");
    check(w.core->service(w.s, 19999).effect == StepEffect::None, "WF-1d", "waits");
    check(w.core->service(w.s, 20000).effect == StepEffect::Written &&
              sel(*w.core).slots[2].reason == OtaCodes::kReasonNotAuthorized,
          "WF-1d", "retried as not_authorized");
  }
  {  // T02 torn (UNCERTAIN): restart; the next boot recovers through R-D1.
    World w;
    admittedAndSent(w);
    w.st.plan = {Fault::TornFail};
    const Step st = w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5000);
    check(st.effect == StepEffect::Restart, "WF-2", "T02 UNCERTAIN: restart");
    w.restart(93);
    check(w.boot.effect == StepEffect::Written && std::strcmp(w.boot.row, "R-D1") == 0, "WF-2",
          "degraded survivor with a transaction: R-D1 at boot");
    const Record& r = sel(*w.core);
    check(r.phase == OtaCodes::kPhaseUnresolved && r.entry_phase == OtaCodes::kPhaseAdmitRequested &&
              r.unres_reason == OtaCodes::kUnresJournalDegraded,
          "WF-2", "UNRESOLVED / journal_degraded, entry ADMIT_REQUESTED");
    const int writes = w.st.writes;
    check(w.admit().intent == Intent::Replay && w.st.writes == writes, "WF-2",
          "the same command while UNRESOLVED: a replay (§4.5.4 step 4), no write");
    const OtaCore::Outcome other = w.core->onOta(cmd(otaMsg(6, 61)), w.ev, w.s, 100);
    check(other.intent == Intent::Reject && std::strcmp(other.reason, "ota_in_progress") == 0 &&
              w.st.writes == writes,
          "WF-2", "another command while UNRESOLVED: ota_in_progress");
  }
  {  // T11 not written: §8.1 "stay; retry" without a new receipt, bounded.
    World w;
    admittedAndSent(w);
    w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), false)), w.s, 5000);
    finalReceipt(w, 2);
    w.st.plan = {Fault::FailNoEffect, Fault::FailNoEffect};
    check(w.core->service(w.s, 6000).effect == StepEffect::NotWritten, "WF-3", "T11 DEFINITE: stays");
    const int writes = w.st.writes;
    for (uint32_t t = 6001; t < 21000; t += 499) w.core->service(w.s, t);
    check(w.st.writes == writes, "WF-3", "no write loop within the wait");
    check(w.core->service(w.s, 21000).effect == StepEffect::NotWritten && w.st.writes == writes + 1, "WF-3",
          "one retry when due (fails again)");
    check(w.core->service(w.s, 50999).effect == StepEffect::None, "WF-3", "the wait doubled");
    const Step st = w.core->service(w.s, 51000);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, "T11") == 0 &&
              sel(*w.core).phase == OtaCodes::kPhaseNone,
          "WF-3", "recovered storage: retired, no new receipt needed");
    const int done = w.st.writes;
    w.core->service(w.s, 400000);
    check(w.st.writes == done, "WF-3", "idempotent: nothing after the retirement");
  }
  {  // WF-3b: a restart while T11 waits: the next boot retires after its receipts.
    World w;
    admittedAndSent(w);
    w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), false)), w.s, 5000);
    finalReceipt(w, 2);
    w.st.plan = {Fault::FailNoEffect};
    w.core->service(w.s, 6000);
    w.restart(95);
    std::memset(&w.s.receipts, 0, sizeof w.s.receipts);  // the receipt RAM is gone
    check(w.core->service(w.s, 10).effect == StepEffect::None, "WF-3b", "no receipt this boot yet: stays");
    finalReceipt(w, 2);  // the Hub replays its stored final receipt for the republished event
    check(w.core->service(w.s, 20).effect == StepEffect::Written && sel(*w.core).phase == OtaCodes::kPhaseNone,
          "WF-3b", "retired in the next boot");
  }
  {  // WF-3c: repeated failure: the wait doubles to kRetryMaxMs and stays there.
    World w;
    admittedAndSent(w);
    w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), false)), w.s, 5000);
    finalReceipt(w, 2);
    w.st.plan.assign(9, Fault::FailNoEffect);
    std::vector<uint32_t> at;
    for (uint32_t t = 6000; t <= 6000 + 1700000; t += 1000) {
      const int before = w.st.writes;
      w.core->service(w.s, t);
      if (w.st.writes != before) at.push_back(t - 6000);
    }
    const uint32_t want[] = {0, 15000, 45000, 105000, 225000, 465000, 765000, 1065000, 1365000, 1665000};
    bool ok = at.size() == sizeof want / sizeof want[0];
    for (size_t i = 0; ok && i < at.size(); ++i) ok = at[i] == want[i];
    check(ok && sel(*w.core).phase == OtaCodes::kPhaseNone, "WF-3c",
          "attempts at 0, +15 s, +30 s, ... capped at +300 s; the tenth (storage healthy) retires");
  }
  {  // WF-5: T05 DEFINITE: no restart; AUTHORIZED and the timer kept; retried.
    World w;
    admittedAndSent(w);
    w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true, Spoil::None, 60)), w.s, 5000);
    w.st.plan = {Fault::FailNoEffect};
    check(w.core->service(w.s, 65000).effect == StepEffect::NotWritten && !w.core->halted() &&
              sel(*w.core).phase == OtaCodes::kPhaseAuthorized,
          "WF-5", "T05 DEFINITE: stays AUTHORIZED (hello reports)");
    check(w.core->service(w.s, 79999).effect == StepEffect::None, "WF-5", "waits");
    const Step st = w.core->service(w.s, 80000);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, "T05") == 0 &&
              sel(*w.core).slots[2].reason == OtaCodes::kReasonInstallTimeout,
          "WF-5", "T05 retried");
  }
  {  // WF-6: R-A1 / R-A2 DEFINITE: no restart; retried.
    World w;
    admittedAndSent(w);
    w.restart(96);
    w.st.plan = {Fault::FailNoEffect};
    const Step st = w.core->service(w.s, 500);
    check(st.effect == StepEffect::NotWritten && std::strcmp(st.row, "R-A1") == 0 && !w.core->halted(), "WF-6",
          "R-A1 DEFINITE: stays");
    check(w.core->service(w.s, 15500).effect == StepEffect::Written &&
              sel(*w.core).slots[2].reason == OtaCodes::kReasonAdmissionInterrupted,
          "WF-6", "R-A1 retried");
    World v;
    admittedAndSent(v);
    v.core->onAuthorize(cmd(authorizeMsg(sel(*v.core), true)), v.s, 5000);
    v.restart(97);
    v.st.plan = {Fault::FailNoEffect};
    check(v.core->service(v.s, 500).effect == StepEffect::NotWritten && !v.core->halted(), "WF-6",
          "R-A2 DEFINITE: stays");
    check(v.core->service(v.s, 15500).effect == StepEffect::Written &&
              sel(*v.core).phase == OtaCodes::kPhaseDoneFailed &&
              sel(*v.core).slots[2].reason == OtaCodes::kReasonInterrupted,
          "WF-6", "R-A2 retried");
  }
  {  // T01 not written: journal_write_failed, nothing to send.
    World w;
    w.st.plan = {Fault::FailNoEffect};
    const OtaCore::Outcome o = w.admit();
    check(o.intent == Intent::Reject && std::strcmp(o.reason, "journal_write_failed") == 0 &&
              !w.core->admissionRequestDue(w.s, 1000),
          "WF-4", "T01 DEFINITE: rejected / journal_write_failed, no request");
  }
}

static std::string baselineMsg(const Session& s, const char* expect, uint32_t ordinal, const char* kind);
static void fAbsent(FakeStore&);

// The acceptance review's probe-fences.cpp, made permanent: a stored fence
// stays effective for request retransmission, T02, a new `ota` and a same-
// association grant at a higher grant_rev; only o > oa clears it (§5.1).
static void testStickyFences() {
  for (int conflict = 0; conflict < 2; ++conflict) {
    const std::string id = conflict ? "SF-conflict" : "SF-regression";
    World w;
    admittedAndSent(w);
    Session bad = w.s;
    if (conflict) pat(bad.grant.generation, kGen2Seed);
    else bad.grant.ordinal = kOrd - 1;
    bad.grant.grant_rev = 13;
    check(w.core->onGrant(bad, w.ev.running, 2000).effect == StepEffect::Written, id, "fence written");
    const uint16_t flag = conflict ? kLifeFenceConflict : kLifeFenceRegression;
    Session orig = w.s;
    orig.grant.grant_rev = 14;  // the stored association again, a higher revision
    const int writes = w.st.writes;
    w.core->onGrant(orig, w.ev.running, 2500);
    check(w.st.writes == writes && (sel(*w.core).life_flags & flag) != 0, id,
          "a same-association grant at a higher grant_rev neither writes nor clears the fence");
    w.core->replayRequested(4000);
    check(!w.core->admissionRequestDue(orig, 4000), id, "no admission_request retransmission");
    const Step t02 = w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), orig, 4500);
    check(t02.effect != StepEffect::Written && sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested &&
              w.st.writes == writes,
          id, "no T02 under a fence");
    const OtaCore::Outcome other = w.core->onOta(cmd(otaMsg(6, 61)), w.ev, orig, 4600);
    check(other.intent == Intent::None && w.st.writes == writes, id, "a new `ota` is ignored (step 2)");
    const Step t03 = w.core->service(orig, 61000);
    check(t03.effect == StepEffect::Written && sel(*w.core).slots[2].reason == OtaCodes::kReasonAdmissionTimeout, id,
          "the admission still ends locally (T03 needs no new authority)");
    Session up = w.s;
    pat(up.grant.generation, kGen2Seed + 1);
    up.grant.ordinal = kOrd + 1;
    up.grant.grant_rev = 15;
    check(w.core->onGrant(up, w.ev.running, 62000).effect == StepEffect::Written &&
              (sel(*w.core).life_flags & (kLifeFenceRegression | kLifeFenceConflict)) == 0,
          id, "a strictly higher ordinal adopts and clears the fence");
  }
  {  // Idle: a fenced node answers nothing to a same-association grant's `ota`.
    World w;
    Session bad = w.s;
    bad.grant.ordinal = kOrd - 1;
    w.core->onGrant(bad, w.ev.running, 1000);
    Session orig = w.s;
    orig.grant.grant_rev = 14;
    w.core->onGrant(orig, w.ev.running, 1100);
    const int writes = w.st.writes;
    check(w.core->onOta(cmd(otaMsg()), w.ev, orig, 1200).intent == Intent::None && w.st.writes == writes, "SF-idle",
          "no T01 while a fence is stored");
  }
}

// §5.3 / §8.1 T16 DEFINITE: "RAM verdict kept; retried at the next grant".
static void testHeldVerdict() {
  {  // probe-fences.cpp failed_fence: the verdict survives a failed write.
    World w;
    admittedAndSent(w);
    Session bad = w.s;
    bad.grant.ordinal = kOrd - 1;
    bad.grant.grant_rev = 13;
    w.st.plan = {Fault::FailNoEffect};
    check(w.core->onGrant(bad, w.ev.running, 2000).effect == StepEffect::NotWritten && w.core->ramFence(bad) == 1,
          "HV-1", "fence write DEFINITE: RAM verdict regressed");
    check(w.core->ramFence(session(77, 3)) == 1, "HV-1", "held for the boot, not only this connection");
    Session orig = w.s;
    orig.grant.grant_rev = 14;
    check(!w.core->admissionRequestDue(orig, 2100) &&
              w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), orig, 2200).effect != StepEffect::Written,
          "HV-1", "no request, no T02 under the held verdict");
    w.st.plan = {Fault::FailNoEffect};
    check(w.core->onGrant(orig, w.ev.running, 2300).effect == StepEffect::NotWritten && w.core->ramFence(orig) == 1,
          "HV-2", "a same-association grant retries the held fence (fails again): still held");
    const Step st = w.core->onGrant(orig, w.ev.running, 2400);
    check(st.effect == StepEffect::Written && (sel(*w.core).life_flags & kLifeFenceRegression) != 0 &&
              sel(*w.core).fence_ordinal == kOrd - 1,
          "HV-2", "the next grant writes the held fence, never clears it");
  }
  {  // Idle node: a held fence refuses a new `ota` under the stored association.
    World w;
    Session bad = w.s;
    pat(bad.grant.generation, kGen2Seed);
    w.st.plan = {Fault::FailNoEffect};
    w.core->onGrant(bad, w.ev.running, 1000);
    Session orig = w.s;
    orig.grant.grant_rev = 14;
    const OtaCore::Outcome o = w.core->onOta(cmd(otaMsg()), w.ev, orig, 1100);
    check(o.intent == Intent::None && w.st.writes == 1 && w.core->ramFence(orig) == 2, "HV-3",
          "conflict held in RAM: the `ota` is ignored, nothing written");
  }
  {  // Retried by service() after the wait, in the same connection, no new grant.
    World w;
    Session bad = w.s;
    bad.grant.ordinal = kOrd - 1;
    w.st.plan = {Fault::FailNoEffect};
    w.core->onGrant(bad, w.ev.running, 1000);
    check(w.core->service(bad, 15999).effect == StepEffect::None && w.st.writes == 1, "HV-4", "waits");
    const Step st = w.core->service(bad, 16000);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, "T16") == 0 &&
              (sel(*w.core).life_flags & kLifeFenceRegression) != 0 && w.core->ramFence(bad) == 0,
          "HV-4", "service retries the fence write; the stored fence replaces the RAM verdict");
  }
  {  // An adoption (re-anchor) whose write failed: retried without a disconnect.
    World w;
    Session g = w.s;
    pat(g.grant.generation, kGen2Seed);
    g.grant.ordinal = kOrd + 1;
    g.grant.grant_rev = 20;
    w.st.plan = {Fault::FailNoEffect};
    check(w.core->onGrant(g, w.ev.running, 1000).effect == StepEffect::NotWritten, "HV-5", "adoption DEFINITE");
    check(w.core->onOta(cmd(otaMsg()), w.ev, g, 1100).intent == Intent::None && w.st.writes == 1, "HV-5",
          "C-5: nothing admitted before the association is written");
    const Step st = w.core->service(g, 16000);
    check(st.effect == StepEffect::Written && sel(*w.core).assoc_ordinal == kOrd + 1 &&
              sel(*w.core).assoc_grant_rev == 20,
          "HV-5", "the adoption is retried by service and written");
    const int writes = w.st.writes;
    w.core->service(g, 500000);
    w.core->onGrant(g, w.ev.running, 500001);
    check(w.st.writes == writes, "HV-5", "idempotent afterwards");
  }
  {  // HV-7: a RAM-only verdict (otadata unread at setBoot: R-U) refuses an
     // open admission of this boot like a stored fence.
    World w;
    w.ev.otadata.read_ok = false;
    w.restart();
    w.ev = goodEv();  // read later in the boot: T01 is possible
    admittedAndSent(w);
    Session bad = w.s;
    pat(bad.grant.generation, kGen2Seed);
    const int writes = w.st.writes;
    check(w.core->onGrant(bad, w.ev.running, 2000).effect == StepEffect::None && w.core->ramFence(bad) == 2 &&
              w.st.writes == writes,
          "HV-7", "R-U: the conflict is held in RAM only");
    Session orig = w.s;
    orig.grant.grant_rev = 14;
    w.core->onGrant(orig, w.ev.running, 2100);  // same connection: the verdict stays
    check(w.core->ramFence(orig) == 2 && !w.core->admissionRequestDue(orig, 2200) &&
              w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), orig, 2300).effect != StepEffect::Written,
          "HV-7", "no request and no T02 while the RAM verdict holds");
  }
  {  // HV-8: a held ADOPTION (o > oa, write failed twice) refuses execution
     // even under a grant that names the stored association again.
    World w;
    admittedAndSent(w);
    Session up = w.s;
    pat(up.grant.generation, kGen2Seed);
    up.grant.ordinal = kOrd + 1;
    w.st.plan = {Fault::FailNoEffect, Fault::FailNoEffect};
    w.core->onGrant(up, w.ev.running, 2000);
    Session orig = w.s;
    orig.grant.grant_rev = 14;
    check(w.core->onGrant(orig, w.ev.running, 2100).effect == StepEffect::NotWritten &&
              sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested,
          "HV-8", "the held adoption is retried (fails again)");
    check(!w.core->admissionRequestDue(orig, 2200) &&
              w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), orig, 2300).effect != StepEffect::Written,
          "HV-8", "no request and no T02 while the adoption is held");
  }
  {  // A later adopting grant replaces a held fence (o > oa clears fences).
    World w;
    Session bad = w.s;
    bad.grant.ordinal = kOrd - 1;
    w.st.plan = {Fault::FailNoEffect};
    w.core->onGrant(bad, w.ev.running, 1000);
    Session up = w.s;
    pat(up.grant.generation, kGen2Seed);
    up.grant.ordinal = kOrd + 1;
    check(w.core->onGrant(up, w.ev.running, 1100).effect == StepEffect::Written &&
              sel(*w.core).assoc_ordinal == kOrd + 1 && w.core->ramFence(up) == 0 &&
              (sel(*w.core).life_flags & kLifeFenceRegression) == 0,
          "HV-6", "adoption written, no fence");
  }
}

// §9.3: R-U precedes R-A1 / R-A2 (probe-fences.cpp R_U, made permanent).
static void testRecoveryUnread() {
  struct Case {
    const char* id;
    bool authorized, identity, otadata;
  };
  const Case cases[] = {{"RU-1", false, false, false}, {"RU-2", true, false, false}, {"RU-3", false, false, true},
                        {"RU-4", false, true, false},  {"RU-5", true, true, false}};
  for (const Case& c : cases) {
    World w;
    admittedAndSent(w);
    if (c.authorized) w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5000);
    const uint8_t phase = sel(*w.core).phase;
    const int writes = w.st.writes;
    w.ev.running.identity_known = c.identity;
    w.ev.otadata.read_ok = c.otadata;
    w.restart(90);
    w.core->onGrant(w.s, w.ev.running, 100);
    Session up = w.s;
    pat(up.grant.generation, kGen2Seed);
    up.grant.ordinal = kOrd + 1;
    w.core->onGrant(up, w.ev.running, 150);
    for (uint32_t t = 100; t < 700000; t += 50000) w.core->service(w.s, t);
    check(w.st.writes == writes && sel(*w.core).phase == phase && !w.core->halted(), c.id,
          "R-U: no recovery write and no association write this boot");
    w.ev = goodEv();
    w.restart(91);
    const Step st = w.core->service(w.s, 100);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, c.authorized ? "R-A2" : "R-A1") == 0, c.id,
          "the next boot with evidence recovers");
  }
}

// §8.4: authority re-checked after evidence collection, right before the write.
static void testAuthorityRecheck() {
  {
    World w;
    w.auth.live = false;
    const OtaCore::Outcome o = w.admit();
    check(o.stage == OtaCore::Stage::Revoked && o.intent == Intent::None && w.st.writes == 0 &&
              !w.core->admissionRequestDue(w.s, 1000),
          "AR-1", "loss during evidence collection: no T01, nothing sent");
    w.auth.live = true;
    check(w.admit(2000).intent == Intent::SendAdmissionRequest, "AR-1", "a later input under live authority admits");
  }
  {
    World w;
    admittedAndSent(w);
    const int writes = w.st.writes;
    w.auth.live = false;
    const Step st = w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), true)), w.s, 5000);
    check(st.effect == StepEffect::None && w.st.writes == writes && sel(*w.core).phase == OtaCodes::kPhaseAdmitRequested,
          "AR-2", "loss before T02: no T02");
    check(w.core->service(disconnected(), 6000).effect == StepEffect::Written &&
              sel(*w.core).slots[2].reason == OtaCodes::kReasonAdmissionInterrupted,
          "AR-2", "the window ends with T03 admission_interrupted");
  }
  {
    World w;
    Session g = w.s;
    pat(g.grant.generation, kGen2Seed);
    g.grant.ordinal = kOrd + 1;
    w.auth.live = false;
    check(w.core->onGrant(g, w.ev.running, 1000).effect == StepEffect::None && w.st.writes == 0, "AR-3",
          "loss before T16: no association write");
  }
  {
    World w(fAbsent);
    Session s = w.s;
    pat(s.grant.generation, kGen2Seed);
    s.grant.ordinal = kOrd + 1;
    w.auth.live = false;
    check(w.core->onBaseline(grantCh(baselineMsg(s, "absent", kOrd + 1, "automatic")), w.ev, s).effect ==
                  StepEffect::None &&
              w.st.writes == 0,
          "AR-4", "loss before a baseline: nothing written");
  }
  {  // A loss after the final check cannot be excluded: T01 is durable, and
     // the dead connection ends the window at the next service().
    World w;
    w.auth.after = 1;
    check(w.admit().intent == Intent::SendAdmissionRequest, "AR-5", "check passed, then the loss");
    check(!w.core->admissionRequestDue(disconnected(), 1001) &&
              w.core->service(disconnected(), 1002).effect == StepEffect::Written &&
              sel(*w.core).slots[2].reason == OtaCodes::kReasonAdmissionInterrupted,
          "AR-5", "nothing sent; T03 admission_interrupted");
  }
}

static void testEventIdentity() {
  World w;
  admittedAndSent(w);
  w.core->onAuthorize(cmd(authorizeMsg(sel(*w.core), false)), w.s, 5000);
  // The record in the store is changed behind the Core's back: a fresh Core
  // loads a slot whose digest does not match its re-serialised bytes.
  int k = -1;
  for (int i = 0; i < 2; ++i) {
    Record r;
    if (w.st.present[i] && decode(w.st.val[i].data(), w.st.val[i].size(), &r).cls == Class::Valid1 &&
        r.phase == OtaCodes::kPhaseDoneFailed)
      k = i;
  }
  if (k < 0) setupFail("no terminal record");
  Record r;
  decode(w.st.val[k].data(), w.st.val[k].size(), &r);
  r.slots[2].payload_sha256[0] ^= 1;
  w.st.val[k] = enc(r);
  w.restart(94);
  char out[800];
  Parsed scratch;
  check(w.core->eventBytes(2, out, sizeof out, scratch) == 0 && w.core->counters().event_encoding_mismatch == 1,
        "EI-1", "a stored event that does not reproduce its digest is never published");
}

static std::string baselineMsg(const Session& s, const char* expect, uint32_t ordinal = kOrd + 1,
                               const char* kind = "automatic") {
  uint8_t gen[16], bsl[16];
  pat(gen, kGen2Seed);
  pat(bsl, 33);
  const std::string node = hexOf(s.conn.node_id, 3), boot = hexOf(s.conn.boot_id, 16),
                    nonce = hexOf(s.conn.session_nonce, 16), g = "gen_" + hexOf(gen, 16),
                    b = "bsl_" + hexOf(bsl, 16);
  uint8_t run[32];
  pat(run, kRunSeed);
  const std::string sha = hexOf(run, 32);
  OtaProtocol::MessageBuilder m;
  m.addString("msg", "baseline");
  m.addUint("session_v", 1);
  m.addString("node_id", node.c_str());
  m.addString("boot_id", boot.c_str());
  m.addUint("conn_seq", s.conn.conn_seq);
  m.addString("session_nonce", nonce.c_str());
  m.addUint("grant_rev", s.grant.grant_rev);
  m.addString("baseline_id", b.c_str());
  m.addString("kind", kind);
  m.addString("node_generation", g.c_str());
  m.addUint("generation_ordinal", ordinal);
  m.addUint("op_seq_floor", 7);
  m.addString("expect_journal", expect);
  m.addString("expect_slot", "ota_0");
  m.addString("expect_app_sha256", sha.c_str());
  m.addUint("expect_image_len", kRunLen);
  return build(m);
}

static void fAbsent(FakeStore&) {}

static void testBaseline() {
  {
    World w(fAbsent);
    Session s = w.s;
    pat(s.grant.generation, kGen2Seed);
    s.grant.ordinal = kOrd + 1;
    const Step st = w.core->onBaseline(grantCh(baselineMsg(s, "absent")), w.ev, s);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, "T13") == 0, "BL-1", "automatic baseline");
    const Record& r = sel(*w.core);
    check(r.phase == OtaCodes::kPhaseNone && r.assoc_ordinal == kOrd + 1 && r.hw_op_seq == 7 &&
              r.record_seq == 2 && (r.life_flags & kLifeInitIncomplete) == 0,
          "BL-1", "I1 then I2: idle, association and floor from the decision");
    const int writes = w.st.writes;
    w.core->onBaseline(grantCh(baselineMsg(s, "absent")), w.ev, s);
    check(w.st.writes == writes, "BL-2", "a replayed decision writes nothing");
  }
  {  // I2 fails: initializing; the next boot completes it (R-I).
    World w(fAbsent);
    Session s = w.s;
    pat(s.grant.generation, kGen2Seed);
    s.grant.ordinal = kOrd + 1;
    w.st.plan = {Fault::None, Fault::FailNoEffect};
    const Step st = w.core->onBaseline(grantCh(baselineMsg(s, "absent")), w.ev, s);
    check(st.effect == StepEffect::Written && w.core->journal().sel.state == State::Initializing, "BL-3",
          "I1 durable, I2 not: initializing (hello refresh)");
    w.restart(95);
    check(w.boot.effect == StepEffect::Written && std::strcmp(w.boot.row, "R-I") == 0 &&
              sel(*w.core).phase == OtaCodes::kPhaseNone,
          "BL-3", "R-I at the next boot");
  }
  {  // C-6 BLOCKED: no new baseline decision (no applied grant).
    World w(fAbsent);
    Session s = w.s;
    pat(s.grant.generation, kGen2Seed);
    s.grant.ordinal = kOrd + 1;
    const std::string msg = baselineMsg(s, "absent");
    std::memset(&s.grant, 0, sizeof s.grant);
    w.core->onBaseline(grantCh(msg), w.ev, s);
    check(w.st.writes == 0, "BL-4", "BLOCKED: no baseline (T13) written");
  }
  {  // BLOCKED may still complete a durable I1 (C-6): replay of the held decision.
    World w(fAbsent);
    Session s = w.s;
    pat(s.grant.generation, kGen2Seed);
    s.grant.ordinal = kOrd + 1;
    const std::string msg = baselineMsg(s, "absent");
    w.st.plan = {Fault::None, Fault::FailNoEffect};
    w.core->onBaseline(grantCh(msg), w.ev, s);
    Session blocked = s;
    std::memset(&blocked.grant, 0, sizeof blocked.grant);
    const Step st = w.core->onBaseline(grantCh(msg), w.ev, blocked);
    check(st.effect == StepEffect::Written && std::strcmp(st.row, "T15") == 0 &&
              sel(*w.core).phase == OtaCodes::kPhaseNone,
          "BL-5", "BLOCKED: the held I1 is completed (I2)");
  }
  {  // Missing hardware evidence: identity unknown refuses.
    World w(fAbsent);
    Session s = w.s;
    pat(s.grant.generation, kGen2Seed);
    s.grant.ordinal = kOrd + 1;
    NodeEvidence ev = w.ev;
    ev.running.identity_known = false;
    w.core->onBaseline(grantCh(baselineMsg(s, "absent")), ev, s);
    check(w.st.writes == 0, "BL-6", "no H(R): no baseline");
    ev = w.ev;
    ev.otadata.read_ok = false;
    w.core->onBaseline(grantCh(baselineMsg(s, "absent")), ev, s);
    check(w.st.writes == 0, "BL-6", "otadata unreadable: no baseline");
  }
}

static void testMissingEvidence() {
  struct Case {
    const char* id;
    void (*spoil)(NodeEvidence*);
    const char* reason;
  };
  const Case cases[] = {
      {"ME-1", [](NodeEvidence* e) { e->running.identity_known = false; }, "identity_unavailable"},
      {"ME-2", [](NodeEvidence* e) { e->otadata.read_ok = false; }, "otadata_precondition"},
      {"ME-3", [](NodeEvidence* e) { e->platform.rng = Rng::NotRfBacked; }, "rng_unavailable"},
      {"ME-4", [](NodeEvidence* e) { e->platform.nvs_free_entries = 0; }, "storage_insufficient"},
      // A running image not valid is a positive D5 condition: external_change,
      // refused at step 6 before step 7's running_image_unconfirmed.
      {"ME-5", [](NodeEvidence* e) { e->running.img_state = OtaCodes::kOtaPendingVerify; }, "journal_not_ready"},
      {"ME-7", [](NodeEvidence* e) { e->running.slot = kRunningSlotUnknown; }, "journal_not_ready"},
      {"ME-6", [](NodeEvidence* e) { e->platform.inactive_slot_size = 0; }, "image_too_large"},
  };
  for (const Case& c : cases) {
    World w;
    c.spoil(&w.ev);
    const OtaCore::Outcome o = w.admit();
    check(o.intent == Intent::Reject && o.reason && std::strcmp(o.reason, c.reason) == 0 && w.st.writes == 0, c.id,
          std::string("missing evidence refuses: ") + c.reason);
  }
}

int main() {
  testAdmissionRequest();
  testExecutorAbsent();
  testAuthorized();
  testAuthorizeGuards();
  testRefusedAndRetired();
  testProtocolErrorReceipt();
  testRetireNeedsEverySlot();
  testInterruptions();
  testGenerationRules();
  testWriteFaults();
  testStickyFences();
  testHeldVerdict();
  testRecoveryUnread();
  testAuthorityRecheck();
  testEventIdentity();
  testBaseline();
  testMissingEvidence();
  std::printf("ota admission: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
