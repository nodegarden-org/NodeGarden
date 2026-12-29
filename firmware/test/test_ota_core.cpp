// Host test: OTA core, first integration path (src/ota/ota_core.cpp):
// a complete `ota` on nodegarden/{id}/cmd, routed (OtaInbound) and checked
// by the accepted codec, through the §5.9 gate, step 1, authorizeOta
// (steps 2, 4-9), step 3 (verifyOtaFingerprint), a fresh admission_nonce
// and persistT01 to one Outcome. The router, codec, authorizer, builder,
// coordinator, writer and selector are the accepted ones; the store and
// the nonce source are fakes.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh
// (src/ota/journal_persist.cpp and src/ota/ota_core.cpp are compiled in
// here, see "Seam"):
//   g++ -std=c++17 -Wall -Wextra -I src test/test_ota_core.cpp
//       src/ota/ota_inbound.cpp src/ota/journal_build.cpp
//       src/ota/journal_authorize.cpp src/ota/journal_state.cpp
//       src/ota/journal_write.cpp src/ota/journal_select.cpp
//       src/ota/journal_record.cpp src/ota/protocol_v1.cpp
//       src/ota/canonical_json.cpp src/ota/sha256.cpp -o /tmp/t && /tmp/t
//
// Expectations come from the contract (§5.9, §4.5.4, §4.5.8, §4.5.11,
// §5.3 C-5, §7.3, §7.7, §8.1 T01, §8.2), not from the code under test:
//  1. a valid request in GRANTED is persisted as the exact golden T01
//     bytes, a fresh reload selects it, and only then is admission_request
//     intended; a duplicate is a replay without a write;
//  2. order: outside GRANTED nothing is answered, not even a schema error;
//     step 1; a silent step 2 wins over a bad fingerprint, a bad
//     fingerprint wins over every later result; no nonce is drawn and
//     nothing is read or written before steps 1-9 admit;
//  3. every refusal of steps 4-9 maps to its token without a write;
//  4. every persistT01 effect maps to one disposition: a failed write is
//     journal_write_failed, a W1 failure a counted local `inconsistent`
//     (journal and hello state unchanged), a local fault a counted
//     diagnostic, UNCERTAIN / Invariant a restart that halts the core;
//  5. nothing is carried from one input to the next (session, evidence,
//     journal and request are taken fresh), and a re-entrant call is
//     refused.
// Every call is checked for: reply token iff Reject; no store access and
// no nonce unless persistT01 ran; admission_request only with the record
// DURABLE and selected after a fresh reload; diagnostics counted exactly;
// inputs unchanged; journal and store agree.
//
// Seam (test only; production has no hook): the coordinator and the core
// are compiled into this file, with the coordinator's writeTransition and
// the core's persistT01 routed through stubs. By default they call the
// accepted functions. A test can make the writer return a W1Invalid or
// hand it a different valid record (a post-DURABLE disagreement), or make
// persistT01 return a given result to reach every Effect value.
//
// Exit status: 0 all checks passed, 1 a check failed, 2 setup failed.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <memory>
#include <sstream>
#include <string>
#include <type_traits>
#include <vector>

#include "ota/canonical_json.h"
#include "ota/codes.h"
#include "ota/journal_authorize.h"
#include "ota/journal_build.h"
#include "ota/journal_persist.h"
#include "ota/journal_record.h"
#include "ota/journal_select.h"
#include "ota/journal_state.h"
#include "ota/journal_write.h"
#include "ota/ota_core.h"
#include "ota/ota_inbound.h"
#include "ota/protocol_v1.h"

namespace OtaJournal {
WriteResult seamWriteTransition(JournalStore& port, Journal* j, const Record& next);
PersistResult seamPersistT01(JournalStore& port, Journal* j, const NodeEvidence& ev, const Session& s,
                             const OtaRequest& r, const uint8_t admission_nonce[16], Built* scratch);
}  // namespace OtaJournal
#define writeTransition seamWriteTransition
#include "ota/journal_persist.cpp"
#undef writeTransition
#define persistT01 seamPersistT01
#include "ota/ota_core.cpp"
#undef persistT01

using namespace OtaJournal;
using OtaCodes::kOtaPendingVerify;
using OtaCodes::kOtaValid;
using OtaCodes::kOutcomeFailed;
using OtaCodes::kPhaseAdmitRequested;
using OtaCodes::kReasonChecksumMismatch;
using OtaCore::Core;
using OtaCore::Diagnostic;
using OtaCore::Intent;
using OtaCore::Outcome;
using OtaCore::Stage;
using OtaProtocol::Parsed;

static_assert(!std::is_copy_constructible<Core>::value, "one Journal owner");
static_assert(!std::is_move_constructible<Core>::value, "owner stays at a stable address");

typedef std::vector<uint8_t> Bytes;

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
  std::printf("SETUP: %s\n", what.c_str());
  std::exit(2);
}

// ---- seam ---------------------------------------------------------------------

enum class WriterMode { Real, Force, Substitute };
static WriterMode gWriter = WriterMode::Real;
static WriteResult gWriterForced;
static int gWriterCalls = 0;
static bool gPersistForce = false;
static PersistResult gPersistForced;
static int gPersistCalls = 0;

static void seamReset() {
  gWriter = WriterMode::Real;
  gWriterForced = {Durability::DefiniteNotWritten, Basis::Refused, Check::Ok, Holder::None};
  gWriterCalls = 0;
  gPersistForce = false;
  std::memset(&gPersistForced, 0, sizeof gPersistForced);
  gPersistCalls = 0;
}

namespace OtaJournal {
WriteResult seamWriteTransition(JournalStore& port, Journal* j, const Record& next) {
  ++gWriterCalls;
  if (gWriter == WriterMode::Force) return gWriterForced;
  if (gWriter == WriterMode::Real) return writeTransition(port, j, next);
  Record other = next;  // a valid record, but not the one built
  other.admission_nonce[0] ^= 1;
  return writeTransition(port, j, other);
}
PersistResult seamPersistT01(JournalStore& port, Journal* j, const NodeEvidence& ev, const Session& s,
                             const OtaRequest& r, const uint8_t admission_nonce[16], Built* scratch) {
  ++gPersistCalls;
  if (gPersistForce) return gPersistForced;
  return persistT01(port, j, ev, s, r, admission_nonce, scratch);
}
}  // namespace OtaJournal

// ---- records and store (as test_journal_persist.cpp) --------------------------

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}

static const uint32_t kRunLen = 1055952;
static const int kRunSeed = 3;
static const int kGenSeed = 1;
static const int kGen2Seed = 5;
static const uint32_t kOrd = 3;

static Record baseR(uint32_t seq, uint8_t lastSlot = 0) {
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
  r.last_running_slot = lastSlot;
  r.hw_op_seq = 4;
  pat(r.last_command_id, 90);
  r.last_op_seq = 4;
  r.last_outcome = kOutcomeFailed;
  r.last_reason = kReasonChecksumMismatch;
  return r;
}

static Bytes enc(const Record& r) {
  Bytes b(kRecordSize);
  if (encode(r, b.data()) != Check::Ok) setupFail("encode failed");
  return b;
}

enum class Fault { None, FailNoEffect, TornFail, FailLoseOther };
static const Bytes kTorn(kRecordSize, 0x5A);

static int keyIndex(const char* key) {
  if (std::strcmp(key, kKeyA) == 0) return 0;
  if (std::strcmp(key, kKeyB) == 0) return 1;
  return -1;
}

struct FakeStore : JournalStore {
  Core* boot_core = nullptr;
  bool boot_reenter = false, boot_refused = false;
  bool present[2] = {false, false};
  Bytes val[2];
  std::vector<Fault> plan;  // fault of write #i since arm(); None beyond
  int reads = 0, writes = 0, foreign = 0;
  std::string ops;  // 'R' / 'W' per call since arm()

  virtual ~FakeStore() {}
  void put(int i, const Bytes& v) {
    present[i] = true;
    val[i] = v;
  }
  void arm() {
    reads = writes = 0;
    ops.clear();
  }
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    if (boot_reenter) {
      boot_reenter = false;
      boot_refused = !boot_core->begin();
    }
    const int i = keyIndex(key);
    if (i < 0) {
      ++foreign;
      return ReadStatus::NotFound;
    }
    ops += 'R';
    ++reads;
    std::memset(buf, 0xEE, cap);
    if (!present[i]) return ReadStatus::NotFound;
    if (val[i].size() > cap) return ReadStatus::Error;
    std::memcpy(buf, val[i].data(), val[i].size());
    *len = val[i].size();
    return ReadStatus::Ok;
  }
  bool writeBlob(const char* key, const uint8_t* buf, size_t len) override {
    const int i = keyIndex(key);
    if (i < 0 || len != kRecordSize) {
      ++foreign;
      return false;
    }
    ops += 'W';
    const Fault f = writes < static_cast<int>(plan.size()) ? plan[writes] : Fault::None;
    ++writes;
    const Bytes v(buf, buf + len);
    switch (f) {
      case Fault::None: put(i, v); return true;
      case Fault::FailNoEffect: return false;
      case Fault::TornFail: put(i, kTorn); return false;
      case Fault::FailLoseOther:
        put(i, v);
        present[1 - i] = false;
        val[1 - i].clear();
        return false;
    }
    return false;
  }
};

typedef void (*Fill)(FakeStore&);
static void fBase(FakeStore& s) { s.put(0, enc(baseR(1))); s.put(1, enc(baseR(2))); }
static void fBase1(FakeStore& s) { s.put(0, enc(baseR(1, 1))); s.put(1, enc(baseR(2, 1))); }

// ---- evidence and sessions ---------------------------------------------------

static void putEntry(uint8_t out[32], uint32_t seq, uint32_t state, uint32_t crc) {
  std::memset(out, 0xFF, 32);
  for (int i = 0; i < 4; ++i) {
    out[i] = static_cast<uint8_t>(seq >> (8 * i));
    out[24 + i] = static_cast<uint8_t>(state >> (8 * i));
    out[28 + i] = static_cast<uint8_t>(crc >> (8 * i));
  }
}

// esp_rom_crc32_le(UINT32_MAX, &seq, 4), from firmware/scripts/otadata.py.
struct SeqCrc {
  uint32_t seq, crc;
};
static const SeqCrc kCrc[] = {
    {1, 0x4743989Au},          {2, 0x55F63774u},          {3, 0xED4A5011u},
    {0xFFFFFFEFu, 0x715D8883u}, {0xFFFFFFF0u, 0x7927CF4Au}, {0xFFFFFFF1u, 0xC19BA82Fu},
};
static uint32_t crcOf(uint32_t seq) {
  for (size_t i = 0; i < sizeof kCrc / sizeof kCrc[0]; ++i) {
    if (kCrc[i].seq == seq) return kCrc[i].crc;
  }
  setupFail("no crc");
  return 0;
}

static const uint32_t kRawValid = 2, kRawAborted = 4;

static NodeEvidence goodEv() {
  NodeEvidence e;
  std::memset(&e, 0, sizeof e);
  e.running.slot = kRunningOta0;
  e.running.img_state = kOtaValid;
  e.running.identity_known = true;
  pat(e.running.sha256, kRunSeed);
  e.running.len = kRunLen;
  e.otadata.read_ok = true;
  putEntry(e.otadata.entry[0], 1, kRawValid, crcOf(1));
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

static NodeEvidence slot1Ev(uint32_t seq0, uint32_t st0, uint32_t crc0, uint32_t seq1, uint32_t st1) {
  NodeEvidence e = goodEv();
  e.running.slot = kRunningOta1;
  putEntry(e.otadata.entry[0], seq0, st0, crc0);
  putEntry(e.otadata.entry[1], seq1, st1, crcOf(seq1));
  return e;
}
static NodeEvidence evFirstUsb() { return goodEv(); }
static NodeEvidence evAfterUpdate() { return slot1Ev(1, kRawValid, crcOf(1), 2, kRawValid); }
static NodeEvidence evRollback() {
  NodeEvidence e = goodEv();
  putEntry(e.otadata.entry[1], 2, kRawAborted, crcOf(2));
  return e;
}
static NodeEvidence evGarbage0() { return slot1Ev(7, kRawValid, 0x12345678u, 2, kRawValid); }
static NodeEvidence evBlank0() {
  NodeEvidence e = slot1Ev(1, kRawValid, crcOf(1), 2, kRawValid);
  std::memset(e.otadata.entry[0], 0xFF, 32);
  return e;
}
static NodeEvidence evSeqMax() { return slot1Ev(0xFFFFFFEFu, kRawValid, crcOf(0xFFFFFFEFu), 0xFFFFFFF0u, kRawValid); }

static Session goodSession() {
  Session s;
  std::memset(&s, 0, sizeof s);
  s.conn.node_id[0] = 0x3c;
  s.conn.node_id[1] = 0x71;
  s.conn.node_id[2] = 0xbf;
  pat(s.conn.boot_id, 50);
  s.conn.conn_seq = 2;
  pat(s.conn.session_nonce, 51);
  s.grant.applied = true;
  std::memcpy(s.grant.boot_id, s.conn.boot_id, 16);
  s.grant.conn_seq = 2;
  std::memcpy(s.grant.session_nonce, s.conn.session_nonce, 16);
  s.grant.grant_rev = 12;
  s.grant.registration = Registration::Active;
  s.grant.authority = Authority::Ok;
  pat(s.grant.generation, kGenSeed);
  s.grant.ordinal = kOrd;
  s.grant.ota_v = 1;
  return s;
}

// A grant to generation 2 (ordinal 4), applied in this connection and held
// in RAM: the journal's association is still generation 1 (C-5).
static Session newerSession() {
  Session s = goodSession();
  pat(s.grant.generation, kGen2Seed);
  s.grant.ordinal = 4;
  s.grant.grant_rev = 13;
  return s;
}

// A reconnect: a new connection; the grant applied is the old connection's.
static Session reconnected() {
  Session s = goodSession();
  s.conn.conn_seq = 3;
  pat(s.conn.session_nonce, 52);
  return s;
}

// The same grant applied again in the new connection.
static Session regranted() {
  Session s = reconnected();
  s.grant.conn_seq = 3;
  std::memcpy(s.grant.session_nonce, s.conn.session_nonce, 16);
  return s;
}

// ---- golden records ------------------------------------------------------------

static std::map<std::string, Bytes> gGolden;
static uint8_t gFp[32];

static Bytes unhexS(const std::string& h) {
  Bytes b(h.size() / 2);
  for (size_t i = 0; i < b.size(); ++i) b[i] = static_cast<uint8_t>(std::stoul(h.substr(2 * i, 2), nullptr, 16));
  return b;
}

static void loadGolden() {
  std::ifstream f("test/vectors/ngj1_build.txt");
  if (!f) setupFail("cannot read test/vectors/ngj1_build.txt (run from firmware/)");
  std::string line;
  while (std::getline(f, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::istringstream in(line);
    std::string name, h;
    in >> name >> h;
    const Bytes b = unhexS(h);
    if (name == "fp") {
      if (b.size() != 32) setupFail("fp");
      std::memcpy(gFp, b.data(), 32);
    } else {
      if (b.size() != kRecordSize) setupFail("golden size");
      gGolden[name] = b;
    }
  }
}

static const Bytes& golden(const char* name) {
  auto it = gGolden.find(name);
  if (it == gGolden.end()) setupFail(std::string("no golden ") + name);
  return it->second;
}

// A valid `ota` from the golden protocol vectors' ota_authorize (not this
// slice's message, so NotOta).
static std::string vectorPayload(const char* vid) {
  std::ifstream f("test/vectors/ota_protocol_v1.txt");
  std::string line;
  bool in = false;
  while (std::getline(f, line)) {
    if (!line.empty() && line[0] == '[') in = line == std::string("[") + vid + "]";
    if (in && line.compare(0, 10, "payload = ") == 0) return line.substr(10);
  }
  setupFail(std::string("no vector ") + vid);
  return "";
}

// ---- wire messages ---------------------------------------------------------------

static std::string hexOf(const uint8_t* b, size_t n) {
  static const char* kHex = "0123456789abcdef";
  std::string s;
  for (size_t i = 0; i < n; ++i) {
    s += kHex[b[i] >> 4];
    s += kHex[b[i] & 15];
  }
  return s;
}

// The fields of one `ota` (§4.5.4), and how to spoil it.
struct Ota {
  uint8_t command_id[8];
  uint8_t node_generation[16];
  uint32_t op_seq;
  uint8_t artifact_sha256[32];
  uint32_t size;
  uint8_t url_artifact[32];
  std::string host;
  std::string target_version, target_build_hash, firmware_target;
  // Spoilers
  std::string fp;           // the fingerprint sent; empty: the fields' own
  std::string command_str;  // command_id sent as is
  uint32_t ota_v;
  bool unknown_member;
  bool space;               // non-canonical
  bool no_op_seq;
};

static Ota goodOta() {
  Ota o;
  pat(o.command_id, 60);
  pat(o.node_generation, kGenSeed);
  o.op_seq = 5;
  pat(o.artifact_sha256, 62);
  o.size = 1084704;
  pat(o.url_artifact, 62);
  o.host = "nodegarden.local:8000";
  o.target_version = "0.4.0-alpha.3";
  o.target_build_hash = "859c94d";
  o.firmware_target = "esp32";
  o.ota_v = 1;
  o.unknown_member = o.space = o.no_op_seq = false;
  return o;
}

static std::string fingerprintOf(const Ota& o) {
  const std::string cmd = "cmd_" + hexOf(o.command_id, 8), gen = "gen_" + hexOf(o.node_generation, 16),
                    art = hexOf(o.artifact_sha256, 32);
  const OtaProtocol::OtaBinding b = {cmd.c_str(),           gen.c_str(), o.op_seq, art.c_str(), o.size,
                                     o.target_version.c_str(), o.target_build_hash.c_str(),
                                     o.firmware_target.c_str()};
  char fp[65];
  if (!OtaProtocol::fingerprint(b, fp)) setupFail("fingerprint");
  return fp;
}

static std::string wire(const Ota& o) {
  const std::string cmd = o.command_str.empty() ? "cmd_" + hexOf(o.command_id, 8) : o.command_str;
  const std::string gen = "gen_" + hexOf(o.node_generation, 16), art = hexOf(o.artifact_sha256, 32);
  const std::string url = "http://" + o.host + "/api/ota/artifacts/" + hexOf(o.url_artifact, 32) + ".bin";
  const std::string fp = o.fp.empty() ? fingerprintOf(o) : o.fp;
  OtaProtocol::MessageBuilder b;
  b.addString("cmd", "ota");
  b.addUint("ota_v", o.ota_v);
  b.addString("command_id", cmd.c_str());
  b.addString("node_generation", gen.c_str());
  if (!o.no_op_seq) b.addUint("op_seq", o.op_seq);
  b.addString("artifact_sha256", art.c_str());
  b.addUint("size", o.size);
  b.addString("url", url.c_str());
  b.addString("target_version", o.target_version.c_str());
  b.addString("target_build_hash", o.target_build_hash.c_str());
  b.addString("firmware_target", o.firmware_target.c_str());
  b.addString("fingerprint", fp.c_str());
  if (o.unknown_member) b.addUint("zz_extra", 1);
  char out[1024];
  const size_t n = b.write(out, sizeof out);
  if (n == 0) setupFail("wire: builder");
  std::string s(out, n);
  if (o.space) s.insert(1, " ");
  return s;
}

static const char kSelf[] = "3c71bf";
static const char kCmdTopic[] = "nodegarden/3c71bf/cmd";

// As the MQTT sink does: route, then the codec, into the static Parsed.
static std::unique_ptr<Parsed> gParsed(new Parsed());
static const Parsed& parsed(const std::string& msg) {
  const uint8_t* data = reinterpret_cast<const uint8_t*>(msg.data());
  const OtaInbound::Decision d = OtaInbound::route(kCmdTopic, data, msg.size(), kSelf);
  if (d.route != OtaInbound::Route::V1) setupFail("not routed V1: " + msg);
  OtaInbound::parseV1(d, data, msg.size(), kSelf, *gParsed);
  return *gParsed;
}

// ---- world -----------------------------------------------------------------------

static void nonceBytes(uint8_t out[16], int seed = 70) {
  for (int i = 0; i < 16; ++i) out[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}

struct FakeRng : OtaCore::NonceSource {
  enum Mode { Ok, Fail, Zero, Reenter, ChangeInputs } mode = Ok;
  int draws = 0;
  // Reenter: the call made from inside draw().
  Core* core = nullptr;
  const Parsed* p = nullptr;
  const NodeEvidence* ev = nullptr;
  const Session* s = nullptr;
  bool reentered = false;
  bool begin_refused = false;
  NodeEvidence* mutable_ev = nullptr;
  Session* mutable_session = nullptr;
  char* mutable_version = nullptr;
  Outcome inner;
  virtual ~FakeRng() {}
  bool draw(uint8_t out[16]) override {
    ++draws;
    switch (mode) {
      case Ok: nonceBytes(out); return true;
      case Fail: return false;
      case Zero: std::memset(out, 0, 16); return true;
      case ChangeInputs:
        mutable_ev->platform.executor = Executor::Absent;
        mutable_ev->running.identity_known = false;
        mutable_session->grant.applied = false;
        mutable_version[0] = '!';
        nonceBytes(out);
        return true;
      case Reenter:  // once: a core that admits re-entry must not recurse here
        if (reentered) {
          nonceBytes(out);
          return true;
        }
        reentered = true;
        begin_refused = !core->begin();
        inner = core->onOta(*p, *ev, *s);
        nonceBytes(out);
        return true;
    }
    return false;
  }
};

struct World {
  FakeStore st;
  FakeRng rng;
  std::unique_ptr<Core> core;
  explicit World(Fill fill) {
    seamReset();
    fill(st);
    core.reset(new Core(st, rng));  // as static storage: off the stack
    core->begin();
  }
};

template <typename T>
static bool sameBytes(const T& a, const T& b) {
  return std::memcmp(&a, &b, sizeof(T)) == 0;
}

static std::unique_ptr<Journal> reload(FakeStore& st) {
  std::unique_ptr<Journal> j(new Journal());
  FakeStore copy = st;
  loadJournal(copy, j.get());
  return j;
}

static bool echoIs(const Outcome& o, const Ota& q) {
  return o.echoed && std::memcmp(o.echo.command_id, q.command_id, 8) == 0 &&
         std::memcmp(o.echo.node_generation, q.node_generation, 16) == 0 && o.echo.op_seq == q.op_seq;
}

static bool reasonIs(const Outcome& o, const char* r) {
  return o.intent == Intent::Reject && o.reason != nullptr && std::strcmp(o.reason, r) == 0;
}

// One input, with the checks every call must pass.
static Outcome call(World& w, const std::string& msg, const NodeEvidence& e, const Session& s,
                    const std::string& id) {
  const Parsed& p = parsed(msg);
  std::unique_ptr<Journal> j0(new Journal(w.core->journal()));
  const NodeEvidence e0 = e;
  const Session s0 = s;
  const OtaCore::Counters n0 = w.core->counters();
  const bool halted0 = w.core->halted();
  const int draws0 = w.rng.draws, persist0 = gPersistCalls;
  const DerivedState d0 = deriveState(*j0, e.running);
  w.st.arm();
  const Outcome o = w.core->onOta(p, e, s);
  const Journal& j = w.core->journal();
  const OtaCore::Counters n = w.core->counters();

  check((o.intent == Intent::Reject) == (o.reason != nullptr), id, "a reply token iff Reject");
  check(o.persisted == (o.stage == Stage::Persist) && o.persisted == (gPersistCalls == persist0 + 1) &&
            gPersistCalls <= persist0 + 1,
        id, "persistT01 at most once, iff stage Persist");
  check(o.persisted || (w.st.ops.empty() && sameBytes(j, *j0)), id,
        "no store access and the journal untouched unless persistT01 ran");
  check(w.st.foreign == 0, id, "no foreign key");
  const int drew = (o.stage == Stage::Nonce || o.stage == Stage::Persist) ? 1 : 0;
  check(w.rng.draws == draws0 + drew, id, "a nonce is drawn once, and only for an admitted T01");
  check(n.local_fault == n0.local_fault + (o.diag == Diagnostic::LocalFault ? 1u : 0u) &&
            n.inconsistent == n0.inconsistent + (o.diag == Diagnostic::Inconsistent ? 1u : 0u),
        id, "each diagnostic counted once");
  check(sameBytes(e, e0) && sameBytes(s, s0), id, "inputs unchanged");
  check((o.intent == Intent::Restart) == (w.core->halted() && !halted0), id, "Restart iff the core halts now");
  if (halted0) check(o.stage == Stage::Halted && o.intent == Intent::None, id, "halted: nothing processed");
  if (o.intent == Intent::Reject || o.intent == Intent::Replay || o.intent == Intent::AlreadyCurrent ||
      o.intent == Intent::SendAdmissionRequest)
    check(o.echoed, id, "a reply has its echo");
  if (o.diag != Diagnostic::None) check(o.intent == Intent::None, id, "a diagnostic is never a reply");
  if (o.diag == Diagnostic::Inconsistent) {
    const DerivedState d = deriveState(j, e.running);
    check(w.st.writes == 0 && !j.blocked && sameBytes(j.sel, j0->sel) && d.state == d0.state, id,
          "inconsistent: nothing written, selection and hello state as before");
  }
  if (o.intent == Intent::SendAdmissionRequest) {
    const PersistResult& r = o.persist;
    const std::unique_ptr<Journal> f = reload(w.st);
    const DerivedState d = deriveState(*f, e.running);
    check(o.persisted && r.progress == Progress::Durable && r.record.outcome == Durability::Durable, id,
          "admission_request only after DURABLE");
    if (!gPersistForce)  // a forced result wrote nothing
      check(f->sel.state == State::Selected && f->sel.holder == r.record.target &&
                d.state == JournalState::Active && d.phase == kPhaseAdmitRequested,
            id, "fresh reload: ADMIT_REQUESTED selected (active)");
    check(sameBytes(f->key[0].rec, j.key[0].rec) && sameBytes(f->key[1].rec, j.key[1].rec), id,
          "fresh reload = the core's journal");
  }
  if (!w.core->halted()) {
    const std::unique_ptr<Journal> f = reload(w.st);
    check(f->sel.rule == j.sel.rule && f->sel.state == j.sel.state && f->sel.holder == j.sel.holder && !j.blocked,
          id, "journal and store agree");
  }
  return o;
}

static void expect(const Outcome& o, Stage st, Intent in, Diagnostic dg, const std::string& id) {
  check(o.stage == st, id,
        std::string("stage ") + OtaCore::stageName(o.stage) + ", want " + OtaCore::stageName(st));
  check(o.intent == in, id,
        std::string("intent ") + OtaCore::intentName(o.intent) + ", want " + OtaCore::intentName(in));
  check(o.diag == dg, id,
        std::string("diag ") + OtaCore::diagnosticName(o.diag) + ", want " + OtaCore::diagnosticName(dg));
}

static void silent(const Outcome& o, Stage st, const std::string& id) { expect(o, st, Intent::None, Diagnostic::None, id); }

static void rejected(const Outcome& o, Stage st, const char* reason, const Ota& q, const std::string& id) {
  expect(o, st, Intent::Reject, Diagnostic::None, id);
  check(reasonIs(o, reason), id, std::string("reason ") + (o.reason ? o.reason : "(null)") + ", want " + reason);
  check(echoIs(o, q), id, "echo = the request's command_id, node_generation, op_seq");
}

static std::string badFp(const Ota& q) {
  std::string f = fingerprintOf(q);
  f[0] = f[0] == '0' ? '1' : '0';
  return f;
}

// ---- 1. the admitted path ----------------------------------------------------------

struct T01Case {
  const char* name;
  Fill fill;
  NodeEvidence (*evidence)();
};
static const T01Case kT01[] = {
    {"t01_first_usb", fBase, evFirstUsb},        {"t01_after_update", fBase1, evAfterUpdate},
    {"t01_rollback_reuse", fBase, evRollback},   {"t01_sector0_garbage", fBase1, evGarbage0},
    {"t01_sector0_blank", fBase1, evBlank0},     {"t01_seq_max", fBase1, evSeqMax},
};

static void testAdmitted() {
  const Ota q = goodOta();
  if (fingerprintOf(q) != hexOf(gFp, 32)) setupFail("the golden fp is not the wire fields' fingerprint");
  for (const T01Case& t : kT01) {
    const std::string id = std::string("admit/") + t.name;
    World w(t.fill);
    const NodeEvidence e = t.evidence();
    const Session s = goodSession();
    const Bytes other = w.st.val[1];
    const std::string msg = wire(q);
    const Outcome o = call(w, msg, e, s, id);
    expect(o, Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None, id);
    check(o.auth.action == Action::AdmitT01 && o.persist.effect == Effect::SendAdmissionRequest, id,
          "admitted, then DURABLE");
    check(echoIs(o, q), id, "echo");
    check(w.st.ops == "WR" && w.st.val[0] == golden(t.name) && w.st.val[1] == other, id,
          "one write: the golden T01 bytes over jrnl_a; jrnl_b untouched");
    check(w.rng.draws == 1, id, "one nonce");
    // A duplicate in the same connection: a replay, no write, no nonce.
    const Outcome d = call(w, msg, e, s, id + "/duplicate");
    expect(d, Stage::Authorized, Intent::Replay, Diagnostic::None, id + "/duplicate");
    check(w.st.ops.empty() && w.rng.draws == 1, id + "/duplicate", "no store access, no nonce");
    // Another operation is refused against the journal as it is now.
    Ota q2 = goodOta();
    pat(q2.command_id, 61);
    q2.op_seq = 6;
    rejected(call(w, wire(q2), e, s, id + "/next"), Stage::Authorized, "ota_in_progress", q2, id + "/next");
  }
}

// ---- 2. §5.9 gate and step 1 --------------------------------------------------------

static void testGate() {
  const NodeEvidence e = goodEv();
  const Ota q = goodOta();
  Ota schema = goodOta();
  schema.unknown_member = true;
  struct G {
    const char* name;
    void (*spoil)(Session&);
  };
  static const G kG[] = {
      {"no_grant", [](Session& s) { s.grant.applied = false; }},
      {"ota_v_0", [](Session& s) { s.grant.ota_v = 0; }},
      {"ota_v_2", [](Session& s) { s.grant.ota_v = 2; }},
      {"removed", [](Session& s) { s.grant.registration = Registration::Removed; }},
      {"recovery_pending", [](Session& s) { s.grant.registration = Registration::RecoveryPending; }},
      {"fenced", [](Session& s) { s.grant.authority = Authority::FencedConflict; }},
      {"quarantined", [](Session& s) { s.grant.authority = Authority::Quarantined; }},
      {"old_connection", [](Session& s) { s = reconnected(); }},
      {"other_boot", [](Session& s) { s.grant.boot_id[0] ^= 1; }},
      {"other_conn_seq", [](Session& s) { s.grant.conn_seq = 1; }},
      {"other_nonce", [](Session& s) { s.grant.session_nonce[15] ^= 1; }},
  };
  for (const G& g : kG) {
    const std::string id = std::string("gate/") + g.name;
    World w(fBase);
    Session s = goodSession();
    g.spoil(s);
    silent(call(w, wire(q), e, s, id + "/valid"), Stage::Gate, id + "/valid");
    silent(call(w, wire(schema), e, s, id + "/schema"), Stage::Gate, id + "/schema");
    Ota bad = goodOta();
    bad.fp = badFp(bad);
    silent(call(w, wire(bad), e, s, id + "/fingerprint"), Stage::Gate, id + "/fingerprint");
    check(w.rng.draws == 0 && w.st.reads == 0, id, "nothing read, no nonce");
  }
  {  // The gate passes: the same valid message is admitted.
    World w(fBase);
    expect(call(w, wire(q), e, goodSession(), "gate/granted"), Stage::Persist, Intent::SendAdmissionRequest,
           Diagnostic::None, "gate/granted");
  }
}

static void testSchema() {
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  struct C {
    const char* name;
    void (*spoil)(Ota&);
    bool answered;  // command_id, node_generation and op_seq parse: protocol_invalid
  };
  static const C kC[] = {
      {"unknown_member", [](Ota& o) { o.unknown_member = true; }, true},
      {"ota_v_2", [](Ota& o) { o.ota_v = 2; }, true},
      {"bad_url_host", [](Ota& o) { o.host = "Nodegarden.local"; }, true},
      {"bad_target", [](Ota& o) { o.firmware_target = "ESP32"; }, true},
      {"bad_fingerprint_domain", [](Ota& o) { o.fp = "XYZ"; }, true},
      {"size_zero", [](Ota& o) { o.size = 0; }, true},
      {"command_id_upper", [](Ota& o) { o.command_str = "cmd_5A1B2C3D4E5F6071"; }, false},
      {"command_id_zero", [](Ota& o) { o.command_str = "cmd_0000000000000000"; }, false},
      {"no_op_seq", [](Ota& o) { o.no_op_seq = true; }, false},
      {"op_seq_zero", [](Ota& o) { o.op_seq = 0; }, false},
      {"non_canonical", [](Ota& o) { o.space = true; }, false},
  };
  for (const C& c : kC) {
    const std::string id = std::string("schema/") + c.name;
    World w(fBase);
    Ota q = goodOta();
    c.spoil(q);
    const std::string msg = wire(q);
    const Parsed& p = parsed(msg);
    check(p.error != OtaProtocol::Error::None, id, "SETUP: the codec refuses it");
    const Outcome o = call(w, msg, e, s, id);
    if (c.answered)
      rejected(o, Stage::Schema, "protocol_invalid", q, id);
    else
      silent(o, Stage::Schema, id);
    check(w.rng.draws == 0 && w.st.reads == 0 && !w.core->halted(), id, "nothing read, no nonce, nothing latched");
  }
  {  // A valid v1 message that is not `ota` (ota_authorize): not this slice.
    World w(fBase);
    const std::string msg = vectorPayload("doc.ota_authorize.refused");
    check(parsed(msg).error == OtaProtocol::Error::None, "schema/not_ota", "SETUP: a valid ota_authorize");
    silent(call(w, msg, e, s, "schema/not_ota"), Stage::NotOta, "schema/not_ota");
    // A failed ota_authorize is not answered with protocol_invalid here
    // (T02 is a later slice; `rejected` answers an `ota`).
    std::string bad = msg;
    bad.insert(bad.size() - 1, ",\"zz_extra\":1");
    const Parsed& p = parsed(bad);
    check(p.error != OtaProtocol::Error::None && p.kind == OtaProtocol::Kind::OtaAuthorize, "schema/not_ota_invalid",
          "SETUP: an invalid ota_authorize");
    silent(call(w, bad, e, s, "schema/not_ota_invalid"), Stage::Schema, "schema/not_ota_invalid");
  }
}

// ---- 3. step 2 before step 3, step 3 before steps 4-9 ----------------------------------

static void testOrder() {
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  {  // Step 2 fails (the request's generation is not the association):
     // silent, whatever the fingerprint.
    World w(fBase);
    Ota q = goodOta();
    pat(q.node_generation, kGen2Seed);
    silent(call(w, wire(q), e, s, "order/step2"), Stage::Step2, "order/step2");
    q.fp = badFp(q);
    const Outcome o = call(w, wire(q), e, s, "order/step2_bad_fp");
    silent(o, Stage::Step2, "order/step2_bad_fp");
    check(o.auth.action == Action::Ignore && o.auth.reason == Refusal::NotGranted, "order/step2_bad_fp",
          "ignored at step 2 (not fingerprint_invalid)");
  }
  {  // C-5: a newer grant awaits adoption: silent, bad fingerprint or not.
    World w(fBase);
    Ota q = goodOta();
    silent(call(w, wire(q), e, newerSession(), "order/c5"), Stage::Step2, "order/c5");
    q.fp = badFp(q);
    silent(call(w, wire(q), e, newerSession(), "order/c5_bad_fp"), Stage::Step2, "order/c5_bad_fp");
  }
  // Step 2 holds: a bad fingerprint replaces every later result.
  struct F {
    const char* name;
    void (*spoil)(Ota&, NodeEvidence&);
  };
  static const F kF[] = {
      {"admissible", [](Ota&, NodeEvidence&) {}},
      {"stale", [](Ota& o, NodeEvidence&) { o.op_seq = 4; }},
      {"executor_absent", [](Ota&, NodeEvidence& v) { v.platform.executor = Executor::Absent; }},
      {"target", [](Ota& o, NodeEvidence&) { o.firmware_target = "esp32s3"; }},
      {"rng", [](Ota&, NodeEvidence& v) { v.platform.rng = Rng::NotRfBacked; }},
      {"already_current", [](Ota& o, NodeEvidence&) {
         pat(o.artifact_sha256, kRunSeed);
         pat(o.url_artifact, kRunSeed);
         o.size = kRunLen;
       }},
  };
  for (const F& f : kF) {
    const std::string id = std::string("order/bad_fp/") + f.name;
    World w(fBase);
    Ota q = goodOta();
    NodeEvidence v = e;
    f.spoil(q, v);
    q.fp = badFp(q);
    const Outcome o = call(w, wire(q), v, s, id);
    rejected(o, Stage::Fingerprint, "fingerprint_invalid", q, id);
    check(o.auth.action != Action::Ignore && w.rng.draws == 0 && w.st.ops.empty(), id,
          "step 2 held; no nonce, no store access");
  }
  {  // A fingerprint valid for other fields (target_version) is invalid here.
    World w(fBase);
    Ota q = goodOta(), other = goodOta();
    other.target_version = "0.4.0-alpha.4";
    q.fp = fingerprintOf(other);
    rejected(call(w, wire(q), e, s, "order/fp_of_other"), Stage::Fingerprint, "fingerprint_invalid", q,
             "order/fp_of_other");
  }
  {  // The url host is not bound (§4.3): another host admits the same request.
    World w(fBase);
    Ota q = goodOta();
    q.host = "192.168.1.20:8000";
    expect(call(w, wire(q), e, s, "order/other_host"), Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None,
           "order/other_host");
    check(w.st.val[0] == golden("t01_first_usb"), "order/other_host", "the golden T01 bytes");
  }
}

// ---- 4. steps 4-9 ---------------------------------------------------------------------

static void testRefusals() {
  const Session s = goodSession();
  struct R {
    const char* name;
    void (*spoil)(Ota&, NodeEvidence&);
    const char* reason;  // null: already_current
  };
  static const R kR[] = {
      {"stale_equal", [](Ota& o, NodeEvidence&) { o.op_seq = 4; }, "stale_operation"},
      {"stale_below", [](Ota& o, NodeEvidence&) { o.op_seq = 1; }, "stale_operation"},
      {"c4_slot_unknown", [](Ota&, NodeEvidence& v) { v.running.slot = kRunningSlotUnknown; }, "journal_not_ready"},
      {"external_change", [](Ota&, NodeEvidence& v) { v.running.sha256[0] ^= 1; }, "journal_not_ready"},
      {"target", [](Ota& o, NodeEvidence&) { o.firmware_target = "esp32s3"; }, "target_mismatch"},
      {"too_large", [](Ota& o, NodeEvidence&) { o.size = 0x140001; }, "image_too_large"},
      {"url", [](Ota& o, NodeEvidence&) { pat(o.url_artifact, 63); }, "url_invalid"},
      {"unconfirmed", [](Ota&, NodeEvidence& v) { v.running.img_state = kOtaPendingVerify; }, "journal_not_ready"},
      {"executor_absent", [](Ota&, NodeEvidence& v) { v.platform.executor = Executor::Absent; }, "executor_absent"},
      {"storage", [](Ota&, NodeEvidence& v) { v.platform.nvs_free_entries = 0; }, "storage_insufficient"},
      {"rng", [](Ota&, NodeEvidence& v) { v.platform.rng = Rng::NotRfBacked; }, "rng_unavailable"},
      {"c4_identity_unknown", [](Ota&, NodeEvidence& v) { v.running.identity_known = false; }, "identity_unavailable"},
      {"otadata_unread", [](Ota&, NodeEvidence& v) { v.otadata.read_ok = false; }, "otadata_precondition"},
      {"otadata_blank", [](Ota&, NodeEvidence& v) { std::memset(v.otadata.entry, 0xFF, sizeof v.otadata.entry); },
       "otadata_precondition"},
      {"otadata_bad_crc", [](Ota&, NodeEvidence& v) { v.otadata.entry[0][28] ^= 1; }, "otadata_precondition"},
      {"otadata_other_slot", [](Ota&, NodeEvidence& v) { putEntry(v.otadata.entry[1], 2, kRawValid, crcOf(2)); },
       "otadata_precondition"},
      {"already_current", [](Ota& o, NodeEvidence&) {
         pat(o.artifact_sha256, kRunSeed);
         pat(o.url_artifact, kRunSeed);
         o.size = kRunLen;
       }, nullptr},
  };
  for (const R& c : kR) {
    const std::string id = std::string("refuse/") + c.name;
    World w(fBase);
    Ota q = goodOta();
    NodeEvidence v = goodEv();
    c.spoil(q, v);
    const Outcome o = call(w, wire(q), v, s, id);
    if (c.reason != nullptr) {
      rejected(o, Stage::Authorized, c.reason, q, id);
    } else {
      expect(o, Stage::Authorized, Intent::AlreadyCurrent, Diagnostic::None, id);
      check(echoIs(o, q), id, "echo");
    }
    check(w.rng.draws == 0 && w.st.ops.empty(), id, "no nonce, no store access");
  }
  {  // Same command_id, different fields: fingerprint_conflict; the exact
     // duplicate: a replay. Neither writes.
    World w(fBase);
    const NodeEvidence e = goodEv();
    expect(call(w, wire(goodOta()), e, s, "refuse/conflict/admit"), Stage::Persist, Intent::SendAdmissionRequest,
           Diagnostic::None, "refuse/conflict/admit");
    Ota q = goodOta();
    q.target_version = "0.4.0-alpha.4";
    rejected(call(w, wire(q), e, s, "refuse/conflict"), Stage::Authorized, "fingerprint_conflict", q,
             "refuse/conflict");
    expect(call(w, wire(goodOta()), e, s, "refuse/replay"), Stage::Authorized, Intent::Replay, Diagnostic::None,
           "refuse/replay");
    check(w.st.ops.empty() && w.rng.draws == 1, "refuse/replay", "no write, no second nonce");
  }
}

// ---- 5. persistT01 dispositions -------------------------------------------------------

static void testPersistReal() {
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  const Ota q = goodOta();
  const std::string msg = wire(q);
  {  // The nonce source fails: a local fault, no write; nothing latched.
    const std::string id = "persist/nonce_fail";
    World w(fBase);
    w.rng.mode = FakeRng::Fail;
    const Outcome o = call(w, msg, e, s, id);
    expect(o, Stage::Nonce, Intent::None, Diagnostic::LocalFault, id);
    check(!o.persisted && w.st.ops.empty() && w.core->counters().local_fault == 1, id, "no write, counted");
    w.rng.mode = FakeRng::Ok;
    expect(call(w, msg, e, s, id + "/then"), Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None,
           id + "/then");
  }
  {  // An all-zero nonce: the builder refuses (LocalFault), not
     // rng_unavailable, not journal_write_failed.
    const std::string id = "persist/nonce_zero";
    World w(fBase);
    w.rng.mode = FakeRng::Zero;
    const Outcome o = call(w, msg, e, s, id);
    expect(o, Stage::Persist, Intent::None, Diagnostic::LocalFault, id);
    check(o.persist.build == BuildError::Nonce && !o.persist.record_written && w.st.ops.empty(), id,
          "builder Nonce, no write");
    w.rng.mode = FakeRng::Ok;
    expect(call(w, msg, e, s, id + "/then"), Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None,
           id + "/then");
  }
  {  // W5: definitely not written: journal_write_failed; then admitted.
    const std::string id = "persist/w5";
    World w(fBase);
    const Bytes a = w.st.val[0], b = w.st.val[1];
    w.st.plan = {Fault::FailNoEffect};
    const Outcome o = call(w, msg, e, s, id);
    rejected(o, Stage::Persist, "journal_write_failed", q, id);
    check(o.persist.progress == Progress::NotWritten && o.persist.record.basis == Basis::W5, id, "W5 DNW");
    check(w.st.val[0] == a && w.st.val[1] == b && !w.core->halted(), id, "store as before, not halted");
    w.st.plan.clear();
    expect(call(w, msg, e, s, id + "/then"), Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None,
           id + "/then");
    check(w.st.val[0] == golden("t01_first_usb"), id + "/then", "golden bytes");
  }
  struct U {
    const char* name;
    Fault f;
  };
  static const U kU[] = {{"torn", Fault::TornFail}, {"lose_other", Fault::FailLoseOther}};
  for (const U& u : kU) {  // UNCERTAIN: restart; nothing more this boot.
    const std::string id = std::string("persist/uncertain_") + u.name;
    World w(fBase);
    w.st.plan = {u.f};
    const Outcome o = call(w, msg, e, s, id);
    expect(o, Stage::Persist, Intent::Restart, Diagnostic::None, id);
    check(o.persist.progress == Progress::Uncertain && w.core->halted() && w.core->journal().blocked, id,
          "uncertain: halted, journal blocked");
    check(w.core->storageRestartOnly(), id + "/pb7", "an UNCERTAIN T01 is a storage restart (PB-7)");
    w.st.plan.clear();
    Ota schema = goodOta();
    schema.unknown_member = true;
    silent(call(w, msg, e, s, id + "/after"), Stage::Halted, id + "/after");
    silent(call(w, wire(schema), e, s, id + "/after_schema"), Stage::Halted, id + "/after_schema");
    check(w.st.ops.empty() && w.rng.draws == 1, id + "/after", "no store access, no nonce");
  }
  {  // Defensive: DURABLE, but not the record built (the writer handed
     // another valid record): Invariant -> restart, halted.
    const std::string id = "persist/invariant";
    World w(fBase);
    gWriter = WriterMode::Substitute;
    const Outcome o = call(w, msg, e, s, id);
    expect(o, Stage::Persist, Intent::Restart, Diagnostic::None, id);
    check(o.persist.progress == Progress::Invariant && o.persist.record.outcome == Durability::Durable &&
              w.core->halted() && w.core->journal().blocked,
          id, "Invariant: never admission_request; halted, blocked");
    check(!w.core->storageRestartOnly(), id + "/pb7", "an invariant restart is never a storage restart (PB-7)");
    gWriter = WriterMode::Real;
    silent(call(w, msg, e, s, id + "/after"), Stage::Halted, id + "/after");
    check(w.st.ops.empty(), id + "/after", "no store access");
  }
  {  // The writer's W1 refuses: a counted local `inconsistent`, nothing sent,
     // the journal and hello's state unchanged; the next message admitted.
    const std::string id = "persist/w1";
    World w(fBase);
    gWriter = WriterMode::Force;
    gWriterForced = {Durability::DefiniteNotWritten, Basis::W1Invalid, Check::V1Reserved, Holder::A};
    const Outcome o = call(w, msg, e, s, id);
    expect(o, Stage::Persist, Intent::None, Diagnostic::Inconsistent, id);
    check(o.persist.effect == Effect::ReportInconsistent && w.core->counters().inconsistent == 1 &&
              w.core->counters().local_fault == 0,
          id, "ReportInconsistent: counted once");
    check(deriveState(w.core->journal(), e.running).state == JournalState::Idle && !w.core->halted(), id,
          "hello state still idle (not inconsistent); not halted");
    gWriter = WriterMode::Real;
    expect(call(w, msg, e, s, id + "/then"), Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None,
           id + "/then");
  }
}

// Every Effect value, forced at the persistT01 seam (no store access).
static void testEffects() {
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  const std::string msg = wire(goodOta());
  struct M {
    const char* name;
    Effect effect;
    Progress progress;
    Action action;
    Refusal reason;
    Stage stage;
    Intent intent;
    Diagnostic diag;
    const char* token;
  };
  static const M kM[] = {
      {"send", Effect::SendAdmissionRequest, Progress::Durable, Action::AdmitT01, Refusal::None, Stage::Persist,
       Intent::SendAdmissionRequest, Diagnostic::None, nullptr},
      {"send_not_durable", Effect::SendAdmissionRequest, Progress::NotWritten, Action::AdmitT01, Refusal::None,
       Stage::Persist, Intent::Restart, Diagnostic::None, nullptr},
      {"journal_write_failed", Effect::RejectJournalWriteFailed, Progress::NotWritten, Action::AdmitT01,
       Refusal::None, Stage::Persist, Intent::Reject, Diagnostic::None, "journal_write_failed"},
      {"fingerprint_invalid", Effect::RejectFingerprintInvalid, Progress::Refused, Action::AdmitT01, Refusal::None,
       Stage::Persist, Intent::Reject, Diagnostic::None, "fingerprint_invalid"},
      {"local_fault", Effect::LocalFault, Progress::Refused, Action::AdmitT01, Refusal::None, Stage::Persist,
       Intent::None, Diagnostic::LocalFault, nullptr},
      {"inconsistent", Effect::ReportInconsistent, Progress::WriteRefused, Action::AdmitT01, Refusal::None,
       Stage::Persist, Intent::None, Diagnostic::Inconsistent, nullptr},
      {"restart_uncertain", Effect::Restart, Progress::Uncertain, Action::AdmitT01, Refusal::None, Stage::Persist,
       Intent::Restart, Diagnostic::None, nullptr},
      {"restart_invariant", Effect::Restart, Progress::Invariant, Action::AdmitT01, Refusal::None, Stage::Persist,
       Intent::Restart, Diagnostic::None, nullptr},
      {"refresh_hello", Effect::RefreshHello, Progress::Durable, Action::AdmitT01, Refusal::None, Stage::Persist,
       Intent::Restart, Diagnostic::None, nullptr},
      // Effect::None: the builder's own decision is answered, never dropped.
      {"none_reject", Effect::None, Progress::Refused, Action::Reject, Refusal::StaleOperation, Stage::Persist,
       Intent::Reject, Diagnostic::None, "stale_operation"},
      {"none_replay", Effect::None, Progress::Refused, Action::Replay, Refusal::None, Stage::Persist, Intent::Replay,
       Diagnostic::None, nullptr},
      {"none_already_current", Effect::None, Progress::Refused, Action::AlreadyCurrent, Refusal::None, Stage::Persist,
       Intent::AlreadyCurrent, Diagnostic::None, nullptr},
      {"none_ignore", Effect::None, Progress::Refused, Action::Ignore, Refusal::NotGranted, Stage::Persist,
       Intent::None, Diagnostic::None, nullptr},
      {"none_reject_no_token", Effect::None, Progress::Refused, Action::Reject, Refusal::Blocked, Stage::Persist,
       Intent::None, Diagnostic::LocalFault, nullptr},
      {"none_admitted", Effect::None, Progress::Refused, Action::AdmitT01, Refusal::None, Stage::Persist,
       Intent::Restart, Diagnostic::None, nullptr},
  };
  for (const M& m : kM) {
    const std::string id = std::string("effect/") + m.name;
    World w(fBase);
    gPersistForce = true;
    std::memset(&gPersistForced, 0, sizeof gPersistForced);
    gPersistForced.effect = m.effect;
    gPersistForced.progress = m.progress;
    gPersistForced.auth.action = m.action;
    gPersistForced.auth.reason = m.reason;
    if (m.progress == Progress::Durable) gPersistForced.record.outcome = Durability::Durable;
    const Outcome o = call(w, msg, e, s, id);
    expect(o, m.stage, m.intent, m.diag, id);
    if (m.token != nullptr) check(reasonIs(o, m.token), id, std::string("token ") + m.token);
    check(gPersistCalls == 1 && w.rng.draws == 1 && w.st.ops.empty(), id, "persistT01 once, one nonce");
    if (m.intent == Intent::Restart) {
      silent(call(w, msg, e, s, id + "/after"), Stage::Halted, id + "/after");
      check(gPersistCalls == 1, id + "/after", "no further persistT01");
    }
  }
}

// ---- 6. nothing carried over; no re-entry ---------------------------------------------------

static void testFresh() {
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  const Ota q = goodOta();
  const std::string msg = wire(q);
  {  // Evidence changes between messages are seen by the next one.
    const std::string id = "fresh/evidence";
    World w(fBase);
    NodeEvidence v = e;
    v.platform.executor = Executor::Absent;
    rejected(call(w, msg, v, s, id + "/absent"), Stage::Authorized, "executor_absent", q, id + "/absent");
    v.platform.executor = Executor::TestFake;
    v.running.identity_known = false;
    rejected(call(w, msg, v, s, id + "/identity"), Stage::Authorized, "identity_unavailable", q, id + "/identity");
    expect(call(w, msg, e, s, id + "/complete"), Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None,
           id + "/complete");
  }
  {  // A bad request leaves nothing behind: the next one is admitted as
     // the exact golden record.
    const std::string id = "fresh/request";
    World w(fBase);
    Ota bad = goodOta();
    pat(bad.artifact_sha256, 70);
    bad.op_seq = 9;
    bad.fp = badFp(bad);
    rejected(call(w, wire(bad), e, s, id + "/bad"), Stage::Fingerprint, "fingerprint_invalid", bad, id + "/bad");
    Ota schema = goodOta();
    schema.unknown_member = true;
    pat(schema.command_id, 77);
    rejected(call(w, wire(schema), e, s, id + "/schema"), Stage::Schema, "protocol_invalid", schema, id + "/schema");
    expect(call(w, msg, e, s, id + "/good"), Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None,
           id + "/good");
    check(w.st.val[0] == golden("t01_first_usb"), id + "/good", "the golden T01 bytes");
  }
  {  // Reconnect: the old grant no longer counts; the same grant applied in
     // the new connection does, against the journal as it now is.
    const std::string id = "fresh/reconnect";
    World w(fBase);
    expect(call(w, msg, e, s, id + "/admit"), Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None,
           id + "/admit");
    silent(call(w, msg, e, reconnected(), id + "/old_grant"), Stage::Gate, id + "/old_grant");
    const Outcome r = call(w, msg, e, regranted(), id + "/regranted");
    check(r.intent == Intent::Replay && w.st.ops.empty(), id + "/regranted", "a duplicate: no write");
    silent(call(w, msg, e, newerSession(), id + "/c5"), Stage::Step2, id + "/c5");
  }
  {  // A call made from inside a port (the nonce source) is refused; the
     // outer call completes.
    const std::string id = "fresh/reentry";
    World w(fBase);
    std::unique_ptr<Parsed> other(new Parsed());
    *other = parsed(msg);
    w.rng.mode = FakeRng::Reenter;
    w.rng.core = w.core.get();
    w.rng.p = other.get();
    w.rng.ev = &e;
    w.rng.s = &s;
    w.st.arm();
    const Outcome o = w.core->onOta(parsed(msg), e, s);
    check(w.rng.reentered && w.rng.inner.stage == Stage::Busy && w.rng.inner.intent == Intent::None &&
              w.rng.inner.diag == Diagnostic::LocalFault && !w.rng.inner.persisted,
          id, "inner call: Busy, nothing done");
    check(w.rng.begin_refused, id, "reentrant begin cannot reload the Journal");
    check(w.rng.draws == 1 && gPersistCalls == 1 && w.core->counters().local_fault == 1, id,
          "one nonce, one persistT01; the refused re-entry counted");
    expect(o, Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None, id + "/outer");
    check(w.st.ops == "WR" && w.st.val[0] == golden("t01_first_usb"), id + "/outer", "the golden T01 bytes");
    w.rng.mode = FakeRng::Ok;
    expect(call(w, msg, e, s, id + "/after"), Stage::Authorized, Intent::Replay, Diagnostic::None, id + "/after");
  }
  {  // Port code cannot change the active operation through caller aliases.
    const std::string id = "fresh/private_snapshots";
    World w(fBase);
    NodeEvidence v = e;
    Session live = s;
    char version[] = "0.4.0-alpha.2";
    v.platform.fw_version = version;
    w.rng.mode = FakeRng::ChangeInputs;
    w.rng.mutable_ev = &v;
    w.rng.mutable_session = &live;
    w.rng.mutable_version = version;
    w.st.arm();
    const Outcome o = w.core->onOta(parsed(msg), v, live);
    expect(o, Stage::Persist, Intent::SendAdmissionRequest, Diagnostic::None, id);
    check(w.st.ops == "WR" && w.st.val[0] == golden("t01_first_usb"), id,
          "T01 uses the verified operation's original evidence, labels and session");
    w.rng.mode = FakeRng::Ok;
    silent(call(w, msg, v, live, id + "/next"), Stage::Gate, id + "/next");
  }
}

static void testLifetime() {
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  const std::string msg = wire(goodOta());
  FakeStore st;
  fBase(st);
  FakeRng rng;
  std::unique_ptr<Core> c(new Core(st, rng));
  expect(c->onOta(parsed(msg), e, s), Stage::Uninitialized, Intent::None, Diagnostic::LocalFault,
         "lifetime/before_begin");
  check(st.ops.empty() && rng.draws == 0, "lifetime/before_begin", "no ports called");
  st.boot_core = c.get();
  st.boot_reenter = true;
  check(c->begin() && st.boot_refused && st.ops == "RR", "lifetime/begin", "one load; reentry refused");
  st.arm();
  check(!c->begin() && st.ops.empty(), "lifetime/twice", "no second load");
  st.plan = {Fault::TornFail};
  expect(c->onOta(parsed(msg), e, s), Stage::Persist, Intent::Restart, Diagnostic::None, "lifetime/uncertain");
  st.arm();
  check(!c->begin() && c->halted() && c->journal().blocked && st.ops.empty(), "lifetime/restart",
        "begin cannot reload or bypass this boot's stop");
  silent(c->onOta(parsed(msg), e, s), Stage::Halted, "lifetime/after");
}

int main() {
  loadGolden();
  std::printf("sizeof: Core %u, Journal %u, Built %u, OtaRequest %u, Outcome %u, PersistResult %u\n",
              static_cast<unsigned>(sizeof(Core)), static_cast<unsigned>(sizeof(Journal)),
              static_cast<unsigned>(sizeof(Built)), static_cast<unsigned>(sizeof(OtaRequest)),
              static_cast<unsigned>(sizeof(Outcome)), static_cast<unsigned>(sizeof(PersistResult)));
  testAdmitted();
  testGate();
  testSchema();
  testOrder();
  testRefusals();
  testPersistReal();
  testEffects();
  testFresh();
  testLifetime();
  std::printf("%d checks, %d failed\n", checks, failures);
  return failures ? 1 : 0;
}
