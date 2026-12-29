// Host test: journal persistence orchestration (src/ota/journal_persist.cpp,
// §8.1 T01 and T13-T15, §7.3 W1-W5 caller rules, §7.7, §5.5.4, §9.3 R-I,
// C-3, C-4, C-5) over the accepted authorizer, builders and writer, with a
// fake store that can fail, tear or lose writes and fail reads.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh
// (src/ota/journal_persist.cpp is compiled in here, see "Seam"):
//   g++ -std=c++17 -Wall -Wextra -I src test/test_journal_persist.cpp
//       src/ota/journal_build.cpp
//       src/ota/journal_authorize.cpp src/ota/journal_state.cpp
//       src/ota/journal_write.cpp src/ota/journal_select.cpp
//       src/ota/journal_record.cpp src/ota/protocol_v1.cpp
//       src/ota/canonical_json.cpp src/ota/sha256.cpp -o /tmp/t && /tmp/t
//
// Expectations come from the contract, not from the code under test.
// 1. T01 and baseline success: the exact golden bytes (test/vectors/
//    ngj1_build.txt) and their I2 image are persisted, the journal selects
//    them, a reload from the store selects the same, and only then is the
//    dependent effect returned; a duplicate writes nothing.
// 2. Writer results (W3/W4/W5): failed, landed-despite-error, unchanged,
//    torn, lost-other-key and failed-read outcomes for T01, I1 and I2,
//    mapped to the §7.3 / §7.7 caller rule; I1 DURABLE never implies I2.
// 3. UNCERTAIN latch: no dependent step, no reply, Restart, and every
//    later call this boot writes nothing.
// 4. Refusals: blocked, read_error, invariant, C-3, C-4, C-5, held
//    baseline_id, session mismatch, builder refusals; none writes.
// 5. Stale context: a reconnect, a new grant, new observations, new
//    receipts or an intervening write withdraw a permission observed
//    earlier; nothing an earlier call left behind can be written.
// 6. Exceptional results: local input faults (LocalFault), W1 semantic
//    failures of a built record or a writer W1Invalid (ReportInconsistent,
//    never journal_write_failed, nothing written, journal unchanged, I1
//    still held), and a builder / writer disagreement after DURABLE
//    (Invariant: blocked, Restart).
// Every call is checked for effect discipline (an effect only after the
// write it depends on was DURABLE; W1 failures always reported
// `inconsistent`), input purity, scratch zeroing, no store access but the
// writer's, and journal / store agreement after a reload.
//
// Seam (test only; production has no hook): the coordinator source is
// compiled into this file with its writer calls and buildI1 routed through
// the stubs below. By default they are the accepted functions. A test can
// make one return a given result without store access (a W1Invalid, which
// the accepted builders make unreachable), or hand the writer a record
// other than the one built (a disagreement the post-DURABLE check catches).
// The coordinator's encode of the expected I2 image is routed the same way,
// so its W1 failure can follow a real DURABLE I1 (unreachable otherwise:
// a valid I1 always has a valid I2 image).
//
// Exit status: 0 all checks passed, 1 a check failed.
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

#include "ota/codes.h"
#include "ota/journal_authorize.h"
#include "ota/journal_build.h"
#include "ota/journal_persist.h"
#include "ota/journal_record.h"
#include "ota/journal_select.h"
#include "ota/journal_state.h"
#include "ota/journal_write.h"

namespace OtaJournal {
WriteResult seamWriteTransition(JournalStore& port, Journal* j, const Record& next);
WriteResult seamWriteBaselineI1(JournalStore& port, Journal* j, const Record& r);
WriteResult seamCompleteI2(JournalStore& port, Journal* j);
BuildResult seamBuildI1(const Journal& j, const NodeEvidence& ev, const Session& s, const BaselineRequest& b,
                        Built* out);
Check seamEncode(const Record& r, uint8_t* out);
}  // namespace OtaJournal
#define writeTransition seamWriteTransition
#define writeBaselineI1 seamWriteBaselineI1
#define completeI2 seamCompleteI2
#define buildI1 seamBuildI1
#define encode seamEncode
#include "ota/journal_persist.cpp"
#undef writeTransition
#undef writeBaselineI1
#undef completeI2
#undef buildI1
#undef encode

using namespace OtaJournal;
using OtaJournal::testonly::serializeUnchecked;
using namespace OtaCodes;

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

// The API takes no Authorization, Record or Built as input (only scratch).
static_assert(std::is_same<decltype(&persistT01),
                           PersistResult (*)(JournalStore&, Journal*, const NodeEvidence&, const Session&,
                                             const OtaRequest&, const uint8_t*, Built*)>::value,
              "persistT01 signature");
static_assert(std::is_same<decltype(&persistBaseline),
                           PersistResult (*)(JournalStore&, Journal*, const NodeEvidence&, const Session&,
                                             const BaselineRequest&, Built*)>::value,
              "persistBaseline signature");
static_assert(std::is_same<decltype(&persistLocalI2), PersistResult (*)(JournalStore&, Journal*, Built*)>::value,
              "persistLocalI2 signature");

// ---- seam ---------------------------------------------------------------------

enum class SeamMode { Real, Force, Substitute };
struct Seam {
  SeamMode mode;
  WriteResult forced;  // Force: the result, with no store access (buildI1: Encode with forced.check;
                       // encode: forced.check, nothing encoded)
  int calls;
};
enum { kSeamT01, kSeamI1, kSeamI2, kSeamBuildI1, kSeamEncode, kSeams };
static Seam gSeam[kSeams];

static void seamReset() {
  for (Seam& x : gSeam) {
    x.mode = SeamMode::Real;
    x.forced = {Durability::DefiniteNotWritten, Basis::Refused, Check::Ok, Holder::None};
    x.calls = 0;
  }
}
static void seamForce(int i, Basis b, Check c, Holder h = Holder::None) {
  gSeam[i].mode = SeamMode::Force;
  gSeam[i].forced = {Durability::DefiniteNotWritten, b, c, h};
}
static const Seam& seamCall(int i) {
  ++gSeam[i].calls;
  return gSeam[i];
}

namespace OtaJournal {
WriteResult seamWriteTransition(JournalStore& port, Journal* j, const Record& next) {
  const Seam& x = seamCall(kSeamT01);
  if (x.mode == SeamMode::Force) return x.forced;
  if (x.mode == SeamMode::Real) return writeTransition(port, j, next);
  Record other = next;  // a valid record, but not the one built
  other.admission_nonce[0] ^= 1;
  return writeTransition(port, j, other);
}
WriteResult seamWriteBaselineI1(JournalStore& port, Journal* j, const Record& r) {
  const Seam& x = seamCall(kSeamI1);
  if (x.mode == SeamMode::Force) return x.forced;
  if (x.mode == SeamMode::Real) return writeBaselineI1(port, j, r);
  Record other = r;
  other.baseline_id[0] ^= 1;
  return writeBaselineI1(port, j, other);
}
WriteResult seamCompleteI2(JournalStore& port, Journal* j) {
  const Seam& x = seamCall(kSeamI2);
  return x.mode == SeamMode::Force ? x.forced : completeI2(port, j);
}
BuildResult seamBuildI1(const Journal& j, const NodeEvidence& ev, const Session& s, const BaselineRequest& b,
                        Built* out) {
  const Seam& x = seamCall(kSeamBuildI1);
  BuildResult r = buildI1(j, ev, s, b, out);
  if (x.mode != SeamMode::Force || r.error != BuildError::None) return r;
  std::memset(out, 0, sizeof *out);  // as the builder leaves a refusal
  r.error = BuildError::Encode;
  r.check = x.forced.check;
  return r;
}
// The coordinator's own encode (the expected I2 image); the accepted
// builders and writer call the real encode.
Check seamEncode(const Record& r, uint8_t* out) {
  const Seam& x = seamCall(kSeamEncode);
  return x.mode == SeamMode::Force ? x.forced.check : encode(r, out);
}
}  // namespace OtaJournal

// ---- records (as test_journal_build.cpp) ------------------------------------

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}
template <size_t N>
static void label(uint8_t (&dst)[N], const char* s) {
  std::memset(dst, 0, N);
  std::memcpy(dst, s, std::strlen(s));
}

static const uint32_t kRunLen = 1055952;
static const int kRunSeed = 3;
static const int kGenSeed = 1;
static const int kGen2Seed = 5;
static const uint32_t kOrd = 3;

static Record idleR(uint32_t seq, uint32_t hw = 4) {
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
  r.hw_op_seq = hw;
  return r;
}

static Record baseR(uint32_t seq, uint8_t lastSlot = 0) {
  Record r = idleR(seq);
  pat(r.last_command_id, 90);
  r.last_op_seq = 4;
  r.last_outcome = kOutcomeFailed;
  r.last_reason = kReasonChecksumMismatch;
  r.last_running_slot = lastSlot;
  return r;
}

static void ev(EventSlot& s, uint8_t kind, int bootSeed) {
  std::memset(&s, 0, sizeof s);
  s.kind = kind;
  pat(s.event_boot_id, bootSeed);
  pat(s.payload_sha256, 40 + kind);
}

static Record valid(uint8_t phase, uint32_t seq) {
  Record r = idleR(seq, 5);
  r.phase = phase;
  pat(r.txn_generation, kGenSeed);
  r.txn_ordinal = kOrd;
  pat(r.command_id, 10);
  r.op_seq = 5;
  pat(r.fingerprint, 11);
  pat(r.admission_nonce, 13);
  pat(r.session_nonce, 14);
  pat(r.admit_boot_id, 15);
  pat(r.artifact_sha256, 16);
  r.artifact_size = 1100000;
  label(r.target_version, "0.4.0-alpha.3");
  label(r.target_build_hash, "859c94d");
  r.source_slot.subtype = kSubtypeOta0;
  r.source_slot.offset = kOta0Offset;
  r.dest_slot.subtype = kSubtypeOta1;
  r.dest_slot.offset = kOta1Offset;
  pat(r.source_sha256, kRunSeed);
  r.source_len = kRunLen;
  label(r.source_version, "0.4.0-alpha.2");
  label(r.source_build_hash, "a937489-dirty");
  r.snap_seq0 = 1;
  r.snap_state0 = kOtaValid;
  r.snap_flags = kSnapIntact0 | kSnapBlank1 | kSnapPredSector;
  r.pred_seq = 2;
  if (phase >= kPhaseAuthorized && phase != kPhaseDoneFailed) {
    pat(r.admission_id, 12);
    ev(r.slots[0], kKindAccepted, 15);
  }
  if (phase >= kPhaseSelected && phase != kPhaseDoneFailed) ev(r.slots[1], kKindInstalled, 15);
  if (phase == kPhaseTrial || phase == kPhaseConfirmed || phase == kPhaseDoneRolledBack) pat(r.trial_boot_id, 20);
  if (phase == kPhaseDoneRolledBack) {
    ev(r.slots[2], kKindRolledBack, 21);
    r.slots[2].reason = kRollbackTrialReset;
    r.slots[2].aux8 = kOtaAborted;
  }
  return r;
}

static Record unresolvedOf(Record r, uint8_t reason) {
  r.entry_phase = r.phase;
  r.phase = kPhaseUnresolved;
  r.unres_reason = reason;
  return r;
}

static Record i1Of(Record r) {
  r.record_seq = 1;
  r.life_flags = static_cast<uint16_t>(r.life_flags | kLifeInitIncomplete);
  return r;
}

static Bytes enc(const Record& r) {
  Bytes b(kRecordSize);
  const Check c = encode(r, b.data());
  if (c != Check::Ok) {
    std::printf("SETUP: encode failed (%s)\n", checkName(c));
    std::exit(2);
  }
  return b;
}

static Bytes invalid1(uint32_t mark, uint32_t seq) {  // V2: baseline_id 0
  Record r = idleR(seq, mark);
  std::memset(r.baseline_id, 0, sizeof r.baseline_id);
  Bytes b(kRecordSize);
  serializeUnchecked(r, b.data());
  return b;
}

static const Bytes kBad(12, 0x33);

// ---- fake store -------------------------------------------------------------

enum class Fault {
  None,            // stored, true
  FailNoEffect,    // nothing stored, false
  FailWithEffect,  // stored, false (REMOVE_FAILED, or a commit error after the set)
  OkNoEffect,      // nothing stored, true
  TornFail,        // kTorn stored, false
  TornOk,          // kTorn stored, true
  FailLoseOther,   // stored, the OTHER key disappears, false
};

static const Bytes kTorn(kRecordSize, 0x5A);  // BAD (magic)

static int keyIndex(const char* key) {
  if (std::strcmp(key, kKeyA) == 0) return 0;
  if (std::strcmp(key, kKeyB) == 0) return 1;
  return -1;
}

struct FakeStore : JournalStore {
  bool present[2] = {false, false};
  Bytes val[2];
  bool readErr[2] = {false, false};  // every read of the key fails
  std::vector<Fault> plan;           // fault of write #i since arm(); None beyond
  std::vector<int> failRead;         // read calls (since arm()) that fail
  int reads = 0, writes = 0, foreign = 0;
  std::string ops;  // 'R' / 'W' per call since arm()

  virtual ~FakeStore() {}
  void put(int i, const Bytes& v) {
    present[i] = true;
    val[i] = v;
  }
  void erase(int i) {
    present[i] = false;
    val[i].clear();
  }
  void arm() {
    reads = writes = 0;
    ops.clear();
  }
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    const int i = keyIndex(key);
    if (i < 0) {
      ++foreign;
      return ReadStatus::NotFound;
    }
    ops += 'R';
    const int call = reads++;
    std::memset(buf, 0xEE, cap);
    for (int f : failRead) {
      if (f == call) return ReadStatus::Error;
    }
    if (readErr[i]) return ReadStatus::Error;
    if (!present[i]) return ReadStatus::NotFound;
    if (val[i].size() > cap) return ReadStatus::Error;
    if (!val[i].empty()) std::memcpy(buf, val[i].data(), val[i].size());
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
      case Fault::FailWithEffect: put(i, v); return false;
      case Fault::OkNoEffect: return true;
      case Fault::TornFail: put(i, kTorn); return false;
      case Fault::TornOk: put(i, kTorn); return true;
      case Fault::FailLoseOther:
        put(i, v);
        erase(1 - i);
        return false;
    }
    return false;
  }
};

typedef std::unique_ptr<Journal> JournalPtr;
typedef void (*Fill)(FakeStore&);

static JournalPtr boot(FakeStore& s) {
  JournalPtr j(new Journal());  // zeroed, as static storage at boot
  loadJournal(s, j.get());
  return j;
}

// ---- evidence, session, requests -------------------------------------------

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
  std::printf("SETUP: no crc for %u\n", seq);
  std::exit(2);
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

// A grant to generation 2 (ordinal 4, grant_rev 13), held in RAM.
static Session newerSession() {
  Session s = goodSession();
  pat(s.grant.generation, kGen2Seed);
  s.grant.ordinal = 4;
  s.grant.grant_rev = 13;
  return s;
}

// The same node after a reconnect: a new connection, no grant applied in it.
static Session reconnected() {
  Session s = goodSession();
  s.conn.conn_seq = 3;
  pat(s.conn.session_nonce, 52);
  return s;
}

static void receipts(Session& s, uint8_t mask) {
  pat(s.receipts.command_id, 10);
  s.receipts.final_mask = mask;
}

static std::map<std::string, Bytes> gGolden;
static uint8_t gFp[32];

static Bytes unhex(const std::string& h) {
  Bytes b(h.size() / 2);
  for (size_t i = 0; i < b.size(); ++i) b[i] = static_cast<uint8_t>(std::stoul(h.substr(2 * i, 2), nullptr, 16));
  return b;
}

static void loadGolden() {
  std::ifstream f("test/vectors/ngj1_build.txt");
  if (!f) {
    std::printf("cannot read test/vectors/ngj1_build.txt (run from firmware/)\n");
    std::exit(2);
  }
  std::string line;
  while (std::getline(f, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::istringstream in(line);
    std::string name, h;
    in >> name >> h;
    const Bytes b = unhex(h);
    if (name == "fp") {
      if (b.size() != 32) std::exit(2);
      std::memcpy(gFp, b.data(), 32);
    } else {
      if (b.size() != kRecordSize) std::exit(2);
      gGolden[name] = b;
    }
  }
}

static const Bytes& golden(const char* name) {
  auto it = gGolden.find(name);
  if (it == gGolden.end()) {
    std::printf("SETUP: no golden %s\n", name);
    std::exit(2);
  }
  return it->second;
}

// The I2 image of an I1 (§5.5.4): same content, record_seq + 1, flag clear.
static Bytes i2Of(const Bytes& i1) {
  Record r;
  if (decode(i1.data(), kRecordSize, &r).cls != Class::Valid1) std::exit(2);
  r.record_seq += 1;
  r.life_flags = static_cast<uint16_t>(r.life_flags & ~kLifeInitIncomplete);
  return enc(r);
}

static OtaRequest goodOta() {
  OtaRequest r;
  std::memset(&r, 0, sizeof r);
  pat(r.command_id, 60);
  pat(r.node_generation, kGenSeed);
  r.op_seq = 5;
  std::memcpy(r.fingerprint, gFp, 32);
  pat(r.artifact_sha256, 62);
  r.size = 1084704;
  std::strcpy(r.firmware_target, "esp32");
  pat(r.url_artifact, 62);
  std::strcpy(r.target_version, "0.4.0-alpha.3");
  std::strcpy(r.target_build_hash, "859c94d");
  return r;
}

static void nonce(uint8_t out[16], int seed = 70) {
  for (int i = 0; i < 16; ++i) out[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}

static BaselineRequest decisionFor(JournalState from, BaselineKind kind, int bsl, int gen, uint32_t ord, uint32_t rev,
                                   uint32_t floor) {
  BaselineRequest b;
  std::memset(&b, 0, sizeof b);
  const Session s = goodSession();
  std::memcpy(b.node_id, s.conn.node_id, 3);
  std::memcpy(b.boot_id, s.conn.boot_id, 16);
  b.conn_seq = s.conn.conn_seq;
  std::memcpy(b.session_nonce, s.conn.session_nonce, 16);
  b.grant_rev = rev;
  pat(b.baseline_id, bsl);
  b.kind = kind;
  pat(b.node_generation, gen);
  b.generation_ordinal = ord;
  b.op_seq_floor = floor;
  b.expect_journal = from;
  b.expect_slot = kRunningOta0;
  pat(b.expect_app_sha256, kRunSeed);
  b.expect_image_len = kRunLen;
  return b;
}

// ---- journals ---------------------------------------------------------------

static void fBase(FakeStore& s) { s.put(0, enc(baseR(1))); s.put(1, enc(baseR(2))); }
static void fBase1(FakeStore& s) { s.put(0, enc(baseR(1, 1))); s.put(1, enc(baseR(2, 1))); }
static void fAbsent(FakeStore&) {}
static void fUnresolved(FakeStore& s) {
  s.put(0, enc(idleR(1)));
  s.put(1, enc(unresolvedOf(valid(kPhaseAuthorized, 2), kUnresSwitchAmbiguous)));
}
static void fDegradedRolledBack(FakeStore& s) {
  s.put(0, enc(unresolvedOf(valid(kPhaseDoneRolledBack, 2), kUnresJournalDegraded)));
}
static Record flagged(uint32_t seq, uint16_t flags, int fenceSeed, uint32_t fenceOrd, uint32_t hw) {
  Record r = baseR(seq);
  r.life_flags = flags;
  pat(r.fence_generation, fenceSeed);
  r.fence_ordinal = fenceOrd;
  r.hw_op_seq = hw;
  return r;
}
static void fDegradedFlags(FakeStore& s) { s.put(0, enc(flagged(2, kLifeProtocolError | kLifeFenceRegression, 72, 2, 9))); }
static void fCorrupt(FakeStore& s) { s.put(0, kBad); s.put(1, kBad); }
static void fInconsistent(FakeStore& s) { s.put(0, invalid1(6, 3)); s.put(1, enc(baseR(2))); }
static void fProtoFence(FakeStore& s) {
  s.put(0, enc(idleR(1)));
  s.put(1, enc(flagged(2, kLifeProtocolError | kLifeFenceConflict, 71, 3, 4)));
}
// C-3: both keys VALID1 init_incomplete (S4).
static void fTwoI1(FakeStore& s) {
  Record b = i1Of(baseR(1));
  pat(b.baseline_id, 3);
  s.put(0, enc(i1Of(baseR(1))));
  s.put(1, enc(b));
}
// initializing: an I1 (baseline_id pat 2) on jrnl_a over an older record.
static void fInitializing(FakeStore& s) {
  s.put(0, enc(i1Of(baseR(1))));
  s.put(1, enc(idleR(7)));
}

// ---- calls with discipline checks --------------------------------------------

template <typename T>
static bool sameBytes(const T& a, const T& b) {
  return std::memcmp(&a, &b, sizeof(T)) == 0;
}
static bool allZero(const void* p, size_t n) {
  const uint8_t* b = static_cast<const uint8_t*>(p);
  for (size_t i = 0; i < n; ++i) {
    if (b[i] != 0) return false;
  }
  return true;
}
template <typename T>
static std::unique_ptr<T> snap(const T& v) {
  std::unique_ptr<T> c(new T());
  std::memcpy(c.get(), &v, sizeof(T));
  return c;
}

static bool sameKey(const KeyRead& x, const KeyRead& y) {
  return x.cls == y.cls && x.len == y.len && std::memcmp(x.blob, y.blob, kRecordSize) == 0;
}
static bool sameSel(const Selection& x, const Selection& y) {
  return x.rule == y.rule && x.state == y.state && x.holder == y.holder && x.next == y.next &&
         x.maxMark.present == y.maxMark.present && x.maxMark.mark == y.maxMark.mark;
}

enum class Kind { T01, Baseline, LocalI2 };

// A world: a store, the journal loaded from it, and the scratch.
struct World {
  FakeStore st;
  JournalPtr j;
  std::unique_ptr<Built> scratch{new Built()};
  explicit World(Fill fill) {
    seamReset();
    fill(st);
    j = boot(st);
  }
};

// A write attempt that reached the store (W3): basis W4 or W5. A refusal
// before W3 (gate, W1, C-3) touches nothing.
static int stored(bool attempted, const WriteResult& w) {
  return attempted && (w.basis == Basis::W4 || w.basis == Basis::W5) ? 1 : 0;
}

// What a dispatcher that follows nothing but `effect` does: the wire reply
// it sends (null: none) and whether it reports the record `inconsistent`.
struct Consumed {
  const char* reply;
  bool inconsistent;
};
static Consumed consume(const PersistResult& r) {
  switch (r.effect) {
    case Effect::SendAdmissionRequest: return {"admission_request", false};
    case Effect::RejectJournalWriteFailed: return {"journal_write_failed", false};
    case Effect::RejectFingerprintInvalid: return {"fingerprint_invalid", false};
    case Effect::RefreshHello: return {"hello", false};
    case Effect::ReportInconsistent: return {nullptr, true};
    case Effect::None:
    case Effect::Restart:
    case Effect::LocalFault: return {nullptr, false};
  }
  return {"?", false};
}

// Checks every result against the caller rules, whatever the case.
static void discipline(Kind k, const PersistResult& r, World& w, const Journal& before, const std::string& id) {
  const bool wrote = w.st.writes > 0;
  check(allZero(w.scratch.get(), sizeof(Built)), id, "scratch zeroed");
  check(w.st.foreign == 0, id, "only jrnl_a / jrnl_b, 752 B");
  check(w.st.ops.empty() || w.st.ops[0] == 'W', id, "no store access before the write (no reload)");
  check(w.st.writes == stored(r.record_written, r.record) + stored(r.i2_written, r.i2), id,
        "one store write per write that reached W3");
  if (k == Kind::T01) check(!r.i2_written, id, "T01 never writes I2");
  if (k == Kind::LocalI2) check(!r.record_written, id, "local I2 writes no I1");
  if (r.record_written && r.record.outcome != Durability::Durable) check(!r.i2_written, id, "no I2 without a DURABLE I1");
  // §7.3 W1: a record built here that failed the validator is reported
  // `inconsistent`, never as a failed write, and changes nothing.
  const bool w1 = r.build == BuildError::Encode || r.check != Check::Ok ||
                  (r.record_written && r.record.basis == Basis::W1Invalid) ||
                  (r.i2_written && r.i2.basis == Basis::W1Invalid);
  const Consumed c = consume(r);
  check(w1 == (r.effect == Effect::ReportInconsistent), id, "W1 failure <-> report inconsistent");
  check(w1 == c.inconsistent, id, "consumer: inconsistent reported iff W1 failed");
  if (w1) {
    check(c.reply == nullptr, id, "W1: no wire reply (not journal_write_failed)");
    check(!w.j->blocked, id, "W1: not blocked");
    check(w.j->sel.state == State::Initializing || sameSel(w.j->sel, before.sel), id,
          "W1: selection as before, or the held I1");
  }
  if (c.reply != nullptr && std::strcmp(c.reply, "journal_write_failed") == 0)
    check(k == Kind::T01 && r.record_written && r.record.outcome == Durability::DefiniteNotWritten &&
              r.record.basis != Basis::W1Invalid,
          id, "journal_write_failed only for a T01 write that did not happen");
  if (r.effect == Effect::LocalFault)
    check(k == Kind::T01 && (r.build == BuildError::Label || r.build == BuildError::Nonce), id,
          "local fault: T01 label / nonce only");
  switch (r.progress) {
    case Progress::Refused:
      check(!wrote && !r.record_written && !r.i2_written, id, "refused: nothing written");
      check(sameBytes(*w.j, before), id, "refused: journal unchanged");
      check(r.effect == Effect::None || r.effect == Effect::RejectFingerprintInvalid || r.effect == Effect::LocalFault ||
                r.effect == Effect::ReportInconsistent,
            id, "refused: no dependent effect");
      if (r.effect == Effect::RejectFingerprintInvalid)
        check(k == Kind::T01 && r.build == BuildError::Fingerprint, id, "fingerprint_invalid for a T01 build refusal");
      break;
    case Progress::Durable:
      if (k == Kind::T01) {
        check(r.effect == Effect::SendAdmissionRequest && r.record.outcome == Durability::Durable, id,
              "T01 DURABLE -> admission_request");
      } else {
        check(r.effect == Effect::RefreshHello && r.i2_written && r.i2.outcome == Durability::Durable, id,
              "I2 DURABLE -> refresh hello");
        if (r.record_written) check(r.record.outcome == Durability::Durable, id, "I2 after a DURABLE I1");
      }
      check(!w.j->blocked, id, "durable: not blocked");
      break;
    case Progress::Initializing:
      check(k == Kind::Baseline && r.record.outcome == Durability::Durable &&
                (r.i2_written ? r.i2.outcome == Durability::DefiniteNotWritten : r.check != Check::Ok),
            id, "initializing: I1 DURABLE, I2 not written");
      check(r.effect == (w1 ? Effect::ReportInconsistent : Effect::None), id, "initializing: no dependent effect");
      check(w.j->sel.state == State::Initializing, id, "initializing: selected as such");
      break;
    case Progress::NotWritten:
    case Progress::WriteRefused: {
      const WriteResult& last = r.i2_written ? r.i2 : r.record;
      check(last.outcome == Durability::DefiniteNotWritten, id, "not written: DEFINITE_NOT_WRITTEN");
      check((r.progress == Progress::NotWritten) == (last.basis == Basis::W5), id, "storage failure iff W5");
      const Effect want = last.basis == Basis::W1Invalid ? Effect::ReportInconsistent
                          : k == Kind::T01               ? Effect::RejectJournalWriteFailed
                                                         : Effect::None;
      check(r.effect == want, id, "not written: journal_write_failed for T01 only, W1Invalid inconsistent");
      check(!w.j->blocked, id, "not written: not blocked");
      check(sameSel(w.j->sel, before.sel), id, "not written: previous selection stays");
      break;
    }
    case Progress::Uncertain:
      check(r.effect == Effect::Restart && w.j->blocked, id, "uncertain: restart, blocked");
      check((r.i2_written ? r.i2 : r.record).outcome == Durability::Uncertain, id, "uncertain: from the writer");
      break;
    case Progress::Invariant: check(r.effect == Effect::Restart && w.j->blocked, id, "invariant: restart, blocked"); break;
  }
  // Journal and store agree: a fresh boot, with reads reliable again, reads
  // what the journal holds. Not where the journal holds a failed read
  // (READ_ERROR records the failed observation, not the bytes); a read
  // that failed and was read again (W4 -> W5) is compared.
  const bool readError = w.j->key[0].cls == KeyClass::ReadError || w.j->key[1].cls == KeyClass::ReadError;
  w.st.failRead.clear();
  FakeStore again = w.st;
  again.readErr[0] = again.readErr[1] = false;
  JournalPtr fresh = boot(again);
  if (!readError) {
    check(sameKey(fresh->key[0], w.j->key[0]) && sameKey(fresh->key[1], w.j->key[1]), id, "keys = store after reload");
    check(sameSel(fresh->sel, w.j->sel), id, "selection = store after reload");
  }
}

static PersistResult doT01(World& w, const NodeEvidence& e, const Session& s, const OtaRequest& q, const uint8_t n[16],
                           const std::string& id) {
  auto j0 = snap(*w.j);
  auto e0 = snap(e);
  auto s0 = snap(s);
  auto q0 = snap(q);
  std::memset(w.scratch.get(), 0xAB, sizeof(Built));  // whatever was there before
  w.st.arm();
  const PersistResult r = persistT01(w.st, w.j.get(), e, s, q, n, w.scratch.get());
  check(sameBytes(e, *e0) && sameBytes(s, *s0) && sameBytes(q, *q0), id, "inputs unchanged");
  // The decision reported is the one these inputs give now.
  check(sameBytes(r.auth, authorizeOta(*j0, e, s, q)), id, "auth = authorizeOta(inputs)");
  discipline(Kind::T01, r, w, *j0, id);
  return r;
}

static PersistResult doBaseline(World& w, const NodeEvidence& e, const Session& s, const BaselineRequest& b,
                                const std::string& id) {
  auto j0 = snap(*w.j);
  auto e0 = snap(e);
  auto s0 = snap(s);
  auto b0 = snap(b);
  std::memset(w.scratch.get(), 0xAB, sizeof(Built));
  w.st.arm();
  const PersistResult r = persistBaseline(w.st, w.j.get(), e, s, b, w.scratch.get());
  check(sameBytes(e, *e0) && sameBytes(s, *s0) && sameBytes(b, *b0), id, "inputs unchanged");
  check(sameBytes(r.auth, authorizeBaseline(*j0, e, s, b)), id, "auth = authorizeBaseline(inputs)");
  discipline(Kind::Baseline, r, w, *j0, id);
  return r;
}

static PersistResult doLocal(World& w, const std::string& id) {
  auto j0 = snap(*w.j);
  std::memset(w.scratch.get(), 0xAB, sizeof(Built));
  w.st.arm();
  const PersistResult r = persistLocalI2(w.st, w.j.get(), w.scratch.get());
  check(sameBytes(r.auth, authorizeLocalI2(*j0)), id, "auth = authorizeLocalI2(journal)");
  discipline(Kind::LocalI2, r, w, *j0, id);
  return r;
}

static std::string what(const PersistResult& r) {
  return std::string(progressName(r.progress)) + "/" + effectName(r.effect) + " auth " + actionName(r.auth.action) +
         "/" + refusalName(r.auth.reason) + " build " + buildErrorName(r.build) + " w " +
         durabilityName(r.record.outcome) + "/" + basisName(r.record.basis) + " i2 " + durabilityName(r.i2.outcome) +
         "/" + basisName(r.i2.basis);
}

static void expect(const PersistResult& r, Progress o, Effect e, const std::string& id) {
  check(r.progress == o && r.effect == e, id, std::string("want ") + progressName(o) + "/" + effectName(e) + ", got " + what(r));
}

static Bytes keyBytes(const FakeStore& s, Holder h) { return s.val[h == Holder::B ? 1 : 0]; }

// ---- 1. success with exact bytes ---------------------------------------------

struct T01Case {
  const char* name;
  Fill fill;
  NodeEvidence (*evidence)();
};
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

static const T01Case kT01[] = {
    {"t01_first_usb", fBase, evFirstUsb},        {"t01_after_update", fBase1, evAfterUpdate},
    {"t01_rollback_reuse", fBase, evRollback},   {"t01_sector0_garbage", fBase1, evGarbage0},
    {"t01_sector0_blank", fBase1, evBlank0},     {"t01_seq_max", fBase1, evSeqMax},
};

static void testT01Durable() {
  uint8_t n[16];
  nonce(n);
  for (const T01Case& t : kT01) {
    const std::string id = std::string("t01/") + t.name;
    World w(t.fill);
    const NodeEvidence e = t.evidence();
    const Session s = goodSession();
    const OtaRequest q = goodOta();
    const Bytes other = w.st.val[1];
    const PersistResult r = doT01(w, e, s, q, n, id);
    expect(r, Progress::Durable, Effect::SendAdmissionRequest, id);
    check(r.auth.action == Action::AdmitT01 && r.build == BuildError::None, id, "admitted and built");
    check(r.record.basis == Basis::W4 && r.record.target == Holder::A, id, "W4 over jrnl_a (not the holder)");
    check(w.st.ops == "WR", id, "one write, one read-back");
    check(w.st.val[0] == golden(t.name), id, "persisted = golden T01 bytes");
    check(w.st.val[1] == other, id, "the previous record untouched");
    check(w.j->sel.rule == Rule::S5 && w.j->sel.holder == Holder::A, id, "S5, held by the new key");
    check(w.j->key[0].rec.record_seq == 3, id, "record_seq = 2 + 1 (no double increment)");
    const DerivedState d = deriveState(*w.j, e.running);
    check(d.state == JournalState::Active && d.phase == kPhaseAdmitRequested && !d.permits_operation, id,
          "active ADMIT_REQUESTED");
    // A fresh boot selects the same record.
    JournalPtr fresh = boot(w.st);
    check(deriveState(*fresh, e.running).state == JournalState::Active && fresh->key[0].rec.record_seq == 3, id,
          "reload: active");
    // The same ota again: a replay, never a second T01.
    const PersistResult again = doT01(w, e, s, q, n, id + "/again");
    expect(again, Progress::Refused, Effect::None, id + "/again");
    check(again.auth.action == Action::Replay, id, "duplicate replays, nothing written");
  }
}

struct I1Case {
  const char* name;
  Fill fill;
  JournalState from;
  BaselineKind kind;
  int bsl, gen;
  uint32_t ord, rev, floor;
  uint8_t receipts;
  JournalState after;
};

static const I1Case kI1[] = {
    {"i1_auto_absent", fAbsent, JournalState::Absent, BaselineKind::Automatic, 80, kGenSeed, 3, 12, 4, 0,
     JournalState::Idle},
    {"i1_auto_unresolved", fUnresolved, JournalState::Unresolved, BaselineKind::Automatic, 81, kGen2Seed, 4, 13, 4,
     0x1, JournalState::Idle},
    {"i1_auto_retire_rolled_back", fDegradedRolledBack, JournalState::Degraded, BaselineKind::Automatic, 86, kGenSeed,
     3, 12, 4, 0x7, JournalState::Idle},
    {"i1_auto_degraded_flags", fDegradedFlags, JournalState::Degraded, BaselineKind::Automatic, 84, kGenSeed, 3, 12,
     4, 0, JournalState::ProtocolError},
    {"i1_operator_corrupt", fCorrupt, JournalState::Corrupt, BaselineKind::Operator, 82, kGenSeed, 3, 12, 7, 0,
     JournalState::Idle},
    {"i1_operator_inconsistent", fInconsistent, JournalState::Inconsistent, BaselineKind::Operator, 83, kGenSeed, 3,
     12, 4, 0, JournalState::Idle},
    {"i1_operator_protocol_error", fProtoFence, JournalState::ProtocolError, BaselineKind::Operator, 85, kGen2Seed, 4,
     13, 4, 0, JournalState::Idle},
};

static Session sessionFor(const I1Case& t) {
  Session s = t.ord == 4 ? newerSession() : goodSession();
  receipts(s, t.receipts);
  return s;
}
static BaselineRequest decisionOf(const I1Case& t) {
  return decisionFor(t.from, t.kind, t.bsl, t.gen, t.ord, t.rev, t.floor);
}

static void testBaselineDurable() {
  for (const I1Case& t : kI1) {
    const std::string id = std::string("baseline/") + t.name;
    World w(t.fill);
    const NodeEvidence e = goodEv();
    const Session s = sessionFor(t);
    const BaselineRequest b = decisionOf(t);
    const PersistResult r = doBaseline(w, e, s, b, id);
    expect(r, Progress::Durable, Effect::RefreshHello, id);
    check(r.auth.action == Action::BaselineI1 && r.record_written && r.i2_written, id, "I1 then I2");
    check(r.record.basis == Basis::W4 && r.i2.basis == Basis::W4, id, "both by W4");
    check(r.record.target != Holder::None && r.i2.target != r.record.target && r.i2.target != Holder::None, id,
          "I2 over the other key");
    check(w.st.ops == "WRWR", id, "I1 write + read-back, then I2 write + read-back");
    check(keyBytes(w.st, r.record.target) == golden(t.name), id, "I1 key = golden I1 bytes");
    check(keyBytes(w.st, r.i2.target) == i2Of(golden(t.name)), id, "I2 key = its exact I2 image");
    check(w.j->sel.rule == Rule::S3 && w.j->sel.state == State::Selected && w.j->sel.holder == r.i2.target, id,
          "S3 with I2: normal, held by I2");
    check(deriveState(*w.j, e.running).state == t.after, id, "then idle (protocol_error kept by an automatic one)");
    // The same decision again: held, nothing written.
    const PersistResult again = doBaseline(w, e, s, b, id + "/again");
    expect(again, Progress::Refused, Effect::None, id + "/again");
    check(again.auth.reason == Refusal::BaselineHeld, id, "held baseline_id");
    // Nor does a boot write anything: not initializing.
    const PersistResult boot2 = doLocal(w, id + "/boot");
    expect(boot2, Progress::Refused, Effect::None, id + "/boot");
    check(boot2.auth.reason == Refusal::NotInitializing, id, "local I2 only while initializing");
  }
}

// ---- 2. writer results ---------------------------------------------------------

struct FaultCase {
  const char* name;
  std::vector<Fault> plan;
  std::vector<int> failRead;
  Progress want;
  Basis basis;
};

static void testT01Faults() {
  // reads after a W3 success: 0 = W4, 1/2 = W5 A/B; after a W3 error: 0/1 = W5 A/B.
  const FaultCase cases[] = {
      {"w3_fail_no_effect", {Fault::FailNoEffect}, {}, Progress::NotWritten, Basis::W5},
      {"w3_fail_with_effect", {Fault::FailWithEffect}, {}, Progress::Durable, Basis::W5},
      {"w3_ok_no_effect", {Fault::OkNoEffect}, {}, Progress::NotWritten, Basis::W5},
      {"w4_torn", {Fault::TornOk}, {}, Progress::Uncertain, Basis::W5},
      {"w3_fail_torn", {Fault::TornFail}, {}, Progress::Uncertain, Basis::W5},
      {"w3_fail_lose_other", {Fault::FailLoseOther}, {}, Progress::Uncertain, Basis::W5},
      {"w4_read_fails", {}, {0}, Progress::Durable, Basis::W5},
      {"w4_w5_target_read_fails", {}, {0, 1}, Progress::Uncertain, Basis::W5},
      {"w5_other_read_fails", {Fault::FailNoEffect}, {1}, Progress::Uncertain, Basis::W5},
  };
  uint8_t n[16];
  nonce(n);
  for (const FaultCase& c : cases) {
    const std::string id = std::string("t01-fault/") + c.name;
    World w(fBase);
    const Bytes a0 = w.st.val[0], b0 = w.st.val[1];
    w.st.plan = c.plan;
    w.st.failRead = c.failRead;
    const NodeEvidence e = goodEv();
    const Session s = goodSession();
    const OtaRequest q = goodOta();
    const PersistResult r = doT01(w, e, s, q, n, id);
    const Effect want = c.want == Progress::Durable      ? Effect::SendAdmissionRequest
                        : c.want == Progress::Uncertain  ? Effect::Restart
                                                        : Effect::RejectJournalWriteFailed;
    expect(r, c.want, want, id);
    check(r.record.basis == c.basis, id, std::string("basis ") + basisName(r.record.basis));
    if (c.want == Progress::Durable) check(w.st.val[0] == golden("t01_first_usb"), id, "landed: golden bytes");
    if (!c.failRead.empty() && c.want == Progress::Durable) {
      // A failed W4 read recovered by W5: the journal holds the bytes, as a fresh boot reads them.
      JournalPtr fresh = boot(w.st);
      check(w.j->key[0].cls == KeyClass::Valid1 && sameKey(fresh->key[0], w.j->key[0]) &&
                sameKey(fresh->key[1], w.j->key[1]) && sameSel(fresh->sel, w.j->sel),
            id, "W4 read failed, W5 recovered: journal = fresh reload");
    }
    if (c.want == Progress::NotWritten) {
      check(w.st.val[0] == a0 && w.st.val[1] == b0, id, "not written: store as before");
      check(deriveState(*w.j, e.running).state == JournalState::Idle, id, "still idle");
      // A transient failure: a later ota (fresh nonce) is admitted normally.
      uint8_t n2[16];
      nonce(n2, 90);
      w.st.plan.clear();
      const PersistResult later = doT01(w, e, s, q, n2, id + "/later");
      expect(later, Progress::Durable, Effect::SendAdmissionRequest, id + "/later");
    }
    if (c.want == Progress::Uncertain) {
      // Sticky: nothing more this boot, whatever is asked.
      w.st.plan.clear();
      const PersistResult t2 = doT01(w, e, s, q, n, id + "/then-t01");
      expect(t2, Progress::Refused, Effect::None, id + "/then-t01");
      check(t2.auth.reason == Refusal::Blocked, id, "then T01 blocked");
      const PersistResult b2 = doBaseline(w, e, s, decisionFor(JournalState::Absent, BaselineKind::Automatic, 80,
                                                                  kGenSeed, 3, 12, 4),
                                          id + "/then-baseline");
      expect(b2, Progress::Refused, Effect::None, id + "/then-baseline");
      check(b2.auth.reason == Refusal::Blocked, id, "then baseline blocked");
      const PersistResult l2 = doLocal(w, id + "/then-i2");
      expect(l2, Progress::Refused, Effect::None, id + "/then-i2");
      check(l2.auth.reason == Refusal::Blocked, id, "then local I2 blocked");
    }
  }
}

static void testBaselineFaults() {
  const I1Case& t = kI1[0];  // absent: I1 over jrnl_a, I2 over jrnl_b
  const NodeEvidence e = goodEv();
  const Session s = sessionFor(t);
  const BaselineRequest b = decisionOf(t);
  const Bytes i1 = golden(t.name), i2 = i2Of(i1);
  struct C {
    const char* name;
    std::vector<Fault> plan;
    std::vector<int> failRead;
    Progress want;
    Durability w1, w2;  // w2 only when I2 was attempted
    bool i2;
  };
  const C cases[] = {
      {"i1_fail_no_effect", {Fault::FailNoEffect}, {}, Progress::NotWritten, Durability::DefiniteNotWritten,
       Durability::DefiniteNotWritten, false},
      {"i1_torn", {Fault::TornOk}, {}, Progress::Uncertain, Durability::Uncertain, Durability::DefiniteNotWritten,
       false},
      {"i1_w5_durable", {Fault::FailWithEffect}, {}, Progress::Durable, Durability::Durable, Durability::Durable, true},
      {"i2_fail_no_effect", {Fault::None, Fault::FailNoEffect}, {}, Progress::Initializing, Durability::Durable,
       Durability::DefiniteNotWritten, true},
      {"i2_ok_no_effect", {Fault::None, Fault::OkNoEffect}, {}, Progress::Initializing, Durability::Durable,
       Durability::DefiniteNotWritten, true},
      {"i2_torn", {Fault::None, Fault::TornFail}, {}, Progress::Uncertain, Durability::Durable, Durability::Uncertain,
       true},
      {"i2_lose_other", {Fault::None, Fault::FailLoseOther}, {}, Progress::Uncertain, Durability::Durable,
       Durability::Uncertain, true},
      {"i2_w4_read_fails", {}, {1}, Progress::Durable, Durability::Durable, Durability::Durable, true},
      // I2 W3 error, then the W5 read of jrnl_a (I1) fails: S1.
      {"i2_w5_read_fails", {Fault::None, Fault::FailNoEffect}, {1}, Progress::Uncertain, Durability::Durable,
       Durability::Uncertain, true},
  };
  for (const C& c : cases) {
    const std::string id = std::string("baseline-fault/") + c.name;
    World w(t.fill);
    w.st.plan = c.plan;
    w.st.failRead = c.failRead;
    const PersistResult r = doBaseline(w, e, s, b, id);
    const Effect want = c.want == Progress::Durable ? Effect::RefreshHello
                        : c.want == Progress::Uncertain ? Effect::Restart
                                                       : Effect::None;
    expect(r, c.want, want, id);
    check(r.record.outcome == c.w1 && r.i2_written == c.i2 && (!c.i2 || r.i2.outcome == c.w2), id,
          "write results: " + what(r));
    if (c.want == Progress::Durable) check(w.st.val[0] == i1 && w.st.val[1] == i2, id, "I1 and I2 exact bytes");
    if (c.want == Progress::NotWritten) {
      check(!w.st.present[0] && !w.st.present[1], id, "absent as before");
      check(deriveState(*w.j, e.running).state == JournalState::Absent, id, "still absent: retry I1 later");
    }
    if (c.want == Progress::Initializing) {
      check(w.st.val[0] == i1 && !w.st.present[1], id, "I1 durable, no I2");
      check(deriveState(*w.j, e.running).state == JournalState::Initializing, id, "initializing, not idle");
      // A same-session replay of the decision completes I2 (no new I1).
      {
        World x(t.fill);
        x.st = w.st;
        x.st.plan.clear();
        x.j = boot(x.st);  // as left (same content); I1 durability is not I2
        x.st.arm();
        const PersistResult rp = doBaseline(x, e, s, b, id + "/replay");
        expect(rp, Progress::Durable, Effect::RefreshHello, id + "/replay");
        check(rp.auth.action == Action::CompleteI2 && !rp.record_written && rp.i2_written, id, "replay: I2 only");
        check(x.st.val[0] == i1 && x.st.val[1] == i2, id, "replay: exact I2");
      }
      // The next boot completes I2 locally, with no decision.
      {
        FakeStore next = w.st;
        next.plan.clear();
        World y(fAbsent);
        y.st = next;
        y.j = boot(y.st);
        const PersistResult rl = doLocal(y, id + "/next-boot");
        expect(rl, Progress::Durable, Effect::RefreshHello, id + "/next-boot");
        check(y.st.val[0] == i1 && y.st.val[1] == i2, id, "next boot: exact I2");
        check(deriveState(*y.j, e.running).state == JournalState::Idle, id, "next boot: idle");
      }
      // A local I2 that fails again: nothing changes, no effect.
      {
        World z(fAbsent);
        z.st = w.st;
        z.st.plan = {Fault::FailNoEffect};
        z.j = boot(z.st);
        const PersistResult rf = doLocal(z, id + "/next-boot-fails");
        expect(rf, Progress::NotWritten, Effect::None, id + "/next-boot-fails");
        check(z.j->sel.state == State::Initializing, id, "still initializing");
      }
    }
    if (c.want == Progress::Uncertain) {
      w.st.plan.clear();
      const PersistResult l2 = doLocal(w, id + "/then-i2");
      expect(l2, Progress::Refused, Effect::None, id + "/then-i2");
      check(l2.auth.reason == Refusal::Blocked, id, "no I2 after UNCERTAIN this boot");
      const PersistResult b2 = doBaseline(w, e, s, b, id + "/then-replay");
      expect(b2, Progress::Refused, Effect::None, id + "/then-replay");
    }
  }
}

// ---- 3/4. refusals ---------------------------------------------------------------

static void testRefusals() {
  uint8_t n[16];
  nonce(n);
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  const OtaRequest q = goodOta();
  const BaselineRequest absentB = decisionFor(JournalState::Absent, BaselineKind::Automatic, 80, kGenSeed, 3, 12, 4);

  {  // S1 at load: blocked for the boot.
    const std::string id = "refuse/read_error";
    World w(fBase);
    w.st.readErr[1] = true;
    w.j = boot(w.st);
    check(w.j->blocked, id, "S1 blocks");
    const PersistResult r = doT01(w, e, s, q, n, id + "/t01");
    expect(r, Progress::Refused, Effect::None, id + "/t01");
    check(r.auth.reason == Refusal::Blocked, id, "t01 blocked");
    const PersistResult l = doLocal(w, id + "/i2");
    check(l.auth.reason == Refusal::Blocked && l.progress == Progress::Refused, id, "i2 blocked");
  }
  {  // Via::Invariant: a selection that names a key without a record (an
     // in-memory error, so the journal no longer matches the store).
    const std::string id = "refuse/invariant";
    World w(fBase);
    w.j->key[1].cls = KeyClass::Missing;
    w.st.arm();
    const PersistResult r = persistT01(w.st, w.j.get(), e, s, q, n, w.scratch.get());
    expect(r, Progress::Refused, Effect::None, id);
    check(r.auth.reason == Refusal::Invariant && w.st.ops.empty(), id, "invariant refuses, no store access");
    const PersistResult b = persistBaseline(w.st, w.j.get(), e, s, absentB, w.scratch.get());
    check(b.progress == Progress::Refused && b.auth.reason == Refusal::Invariant && w.st.ops.empty(), id,
          "baseline refuses");
    check(allZero(w.scratch.get(), sizeof(Built)), id, "scratch zeroed");
  }
  {  // C-3: two VALID1 I1 records.
    const std::string id = "refuse/c3_two_i1";
    World w(fTwoI1);
    const BaselineRequest b = decisionFor(JournalState::Inconsistent, BaselineKind::Operator, 83, kGenSeed, 3, 12, 4);
    const PersistResult r = doBaseline(w, e, s, b, id);
    expect(r, Progress::Refused, Effect::None, id);
    check(r.auth.reason == Refusal::UsbOnly, id, "USB only");
    const PersistResult l = doLocal(w, id + "/boot");
    check(l.progress == Progress::Refused && l.auth.reason == Refusal::NotInitializing, id, "no local I2 (S4)");
    // Replaying either held I1's decision is no way out either.
    BaselineRequest held = b;
    pat(held.baseline_id, 2);
    const PersistResult h = doBaseline(w, e, s, held, id + "/held");
    check(h.progress == Progress::Refused && h.auth.reason == Refusal::BaselineHeld, id, "held I1 not completed");
  }
  {  // C-4: unknown evidence admits nothing.
    const std::string id = "refuse/c4";
    World w(fBase);
    NodeEvidence noSlot = e;
    noSlot.running.slot = kRunningSlotUnknown;
    const PersistResult r1 = doT01(w, noSlot, s, q, n, id + "/slot");
    check(r1.progress == Progress::Refused && r1.auth.reason == Refusal::JournalNotReady, id, "slot unknown");
    NodeEvidence noId = e;
    noId.running.identity_known = false;
    const PersistResult r2 = doT01(w, noId, s, q, n, id + "/identity");
    check(r2.progress == Progress::Refused && r2.auth.reason == Refusal::IdentityUnavailable, id, "identity unknown");
    World a(fAbsent);
    const PersistResult r3 = doBaseline(a, noId, s, absentB, id + "/baseline");
    check(r3.progress == Progress::Refused && r3.auth.reason == Refusal::RunningUnavailable, id, "baseline: unknown");
  }
  {  // C-5: a newer grant pending adoption silences every ota.
    const std::string id = "refuse/c5";
    World w(fBase);
    const Session g2 = newerSession();
    const PersistResult r = doT01(w, e, g2, q, n, id);
    expect(r, Progress::Refused, Effect::None, id);
    check(r.auth.action == Action::Ignore && r.auth.reason == Refusal::NotGranted, id, "ignored");
    // Even the duplicate of an active transaction: not replayed, nothing written.
    const PersistResult first = doT01(w, e, s, q, n, id + "/admit");
    check(first.progress == Progress::Durable, id, "admitted under G1");
    const PersistResult dup = doT01(w, e, g2, q, n, id + "/dup");
    check(dup.progress == Progress::Refused && dup.auth.action == Action::Ignore, id, "duplicate ignored under G2");
    // A G1 baseline decision applied after G2: grant mismatch.
    World a(fAbsent);
    const PersistResult b = doBaseline(a, e, g2, absentB, id + "/baseline");
    check(b.progress == Progress::Refused && b.auth.reason == Refusal::GrantMismatch, id, "old decision refused");
  }
  {  // Held I1: only its own decision, in this session, completes I2.
    const std::string id = "refuse/held_i1";
    const BaselineRequest held = decisionFor(JournalState::Initializing, BaselineKind::Automatic, 2, kGenSeed, 3, 12, 4);
    World other(fInitializing);
    const PersistResult o = doBaseline(other, e, s, absentB, id + "/other-decision");
    check(o.progress == Progress::Refused && o.auth.reason == Refusal::JournalMismatch, id, "another decision refused");
    World recon(fInitializing);
    const PersistResult rc = doBaseline(recon, e, reconnected(), held, id + "/reconnected");
    check(rc.progress == Progress::Refused && rc.auth.reason == Refusal::SessionMismatch, id, "other session refused");
    World ok(fInitializing);
    const PersistResult r = doBaseline(ok, e, s, held, id + "/replay");
    expect(r, Progress::Durable, Effect::RefreshHello, id + "/replay");
    check(r.auth.action == Action::CompleteI2 && !r.record_written, id, "replay: I2 only");
    check(ok.st.val[1] == i2Of(enc(i1Of(baseR(1)))), id, "I2 over the other key, exact image");
  }
  {  // T01 builder refusals after every step held: none is a failed write.
    const std::string id = "refuse/t01_build";
    World w(fBase);
    OtaRequest badFp = q;
    badFp.fingerprint[0] ^= 1;
    const PersistResult f = doT01(w, e, s, badFp, n, id + "/fingerprint");
    expect(f, Progress::Refused, Effect::RejectFingerprintInvalid, id + "/fingerprint");
    check(f.auth.action == Action::AdmitT01 && f.build == BuildError::Fingerprint, id, "step 3 over stored fields");
    // A. A local (source) label outside its domain: a local fault.
    NodeEvidence badLabel = e;
    badLabel.platform.fw_version = "-bad";
    const PersistResult l = doT01(w, badLabel, s, q, n, id + "/label");
    expect(l, Progress::Refused, Effect::LocalFault, id + "/label");
    check(l.auth.action == Action::AdmitT01 && l.build == BuildError::Label && w.st.ops.empty(), id,
          "label: no store access");
    // B. An all-zero nonce: a local fault, not rng_unavailable (the RNG is RF-backed).
    uint8_t zero[16] = {0};
    const PersistResult z = doT01(w, e, s, q, zero, id + "/nonce");
    expect(z, Progress::Refused, Effect::LocalFault, id + "/nonce");
    check(z.auth.action == Action::AdmitT01 && z.auth.reason == Refusal::None && z.build == BuildError::Nonce &&
              w.st.ops.empty(),
          id, "zero nonce: no store access, no rng_unavailable");
    // C. A record that fails the validator: a zero local boot id (mirrored in
    // the grant, so the connection still matches) gives a T01 failing V8.
    Session zeroBoot = s;
    std::memset(zeroBoot.conn.boot_id, 0, 16);
    std::memset(zeroBoot.grant.boot_id, 0, 16);
    const PersistResult v = doT01(w, e, zeroBoot, q, n, id + "/encode");
    expect(v, Progress::Refused, Effect::ReportInconsistent, id + "/encode");
    check(v.auth.action == Action::AdmitT01 && v.build == BuildError::Encode && v.check == Check::V8 &&
              !v.record_written && w.st.ops.empty(),
          id, "encode: V8, no write attempted, no store access");
    // None of them latches: the next good ota is admitted.
    const PersistResult ok = doT01(w, e, s, q, n, id + "/then");
    expect(ok, Progress::Durable, Effect::SendAdmissionRequest, id + "/then");
  }
  {  // Rejected otas: the fresh decision is returned, nothing written or sent.
    const std::string id = "refuse/t01_reject";
    World w(fBase);
    OtaRequest stale = q;
    stale.op_seq = 4;
    const PersistResult r = doT01(w, e, s, stale, n, id);
    expect(r, Progress::Refused, Effect::None, id);
    check(r.auth.action == Action::Reject && r.auth.reason == Refusal::StaleOperation, id, "stale_operation");
  }
}

// ---- 6. exceptional results ---------------------------------------------------

static const Check kW1Check = Check::V1Reserved;

static void testW1Invalid() {
  uint8_t n[16];
  nonce(n);
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  const OtaRequest q = goodOta();
  const I1Case& t = kI1[0];  // absent: I1 over jrnl_a, I2 over jrnl_b
  const BaselineRequest b = decisionOf(t);
  const Bytes i1 = golden(t.name), i2 = i2Of(i1);

  {  // D/E. T01: the writer's W1 refuses; inconsistent, not journal_write_failed.
    const std::string id = "w1/t01";
    World w(fBase);
    const Bytes a0 = w.st.val[0], b0 = w.st.val[1];
    seamForce(kSeamT01, Basis::W1Invalid, kW1Check, Holder::A);
    const PersistResult r = doT01(w, e, s, q, n, id);
    expect(r, Progress::WriteRefused, Effect::ReportInconsistent, id);
    check(r.record_written && r.record.basis == Basis::W1Invalid && r.record.check == kW1Check, id,
          "writer result kept: W1Invalid, V1Reserved");
    check(gSeam[kSeamT01].calls == 1 && w.st.ops.empty() && w.st.val[0] == a0 && w.st.val[1] == b0, id,
          "I: no store access, store as before");
    check(deriveState(*w.j, e.running).state == JournalState::Idle, id, "still idle");
    // Precedence is W1Invalid's only: another refusal before W3 stays a failed write.
    World x(fBase);
    seamForce(kSeamT01, Basis::W1Seq, Check::Ok, Holder::A);
    expect(doT01(x, e, s, q, n, id + "/w1seq"), Progress::WriteRefused, Effect::RejectJournalWriteFailed,
           id + "/w1seq");
    // Nothing latched: with the writer back, the ota is admitted.
    seamReset();
    expect(doT01(w, e, s, q, n, id + "/then"), Progress::Durable, Effect::SendAdmissionRequest, id + "/then");
  }
  {  // E. Baseline I1: the writer's W1 refuses; no I2.
    const std::string id = "w1/i1";
    World w(t.fill);
    seamForce(kSeamI1, Basis::W1Invalid, kW1Check, Holder::A);
    const PersistResult r = doBaseline(w, e, sessionFor(t), b, id);
    expect(r, Progress::WriteRefused, Effect::ReportInconsistent, id);
    check(r.record.basis == Basis::W1Invalid && r.record.check == kW1Check && !r.i2_written, id, "W1Invalid, no I2");
    check(gSeam[kSeamI2].calls == 0 && w.st.ops.empty() && !w.st.present[0] && !w.st.present[1], id,
          "I: no store access, still absent");
  }
  {  // C. Baseline: the builder's own W1 refuses (unreachable with valid inputs).
    const std::string id = "w1/i1_build";
    World w(t.fill);
    seamForce(kSeamBuildI1, Basis::Refused, kW1Check);
    const PersistResult r = doBaseline(w, e, sessionFor(t), b, id);
    expect(r, Progress::Refused, Effect::ReportInconsistent, id);
    check(r.build == BuildError::Encode && r.check == kW1Check && !r.record_written && w.st.ops.empty(), id,
          "encode: no write attempted");
  }
  {  // F. I1 DURABLE, then the writer's W1 refuses I2: I1 held, inconsistent reported.
    const std::string id = "w1/i2_after_i1";
    World w(t.fill);
    seamForce(kSeamI2, Basis::W1Invalid, kW1Check, Holder::B);
    const PersistResult r = doBaseline(w, e, sessionFor(t), b, id);
    expect(r, Progress::Initializing, Effect::ReportInconsistent, id);
    check(r.record.outcome == Durability::Durable && r.i2_written && r.i2.basis == Basis::W1Invalid &&
              r.i2.check == kW1Check,
          id, "I1 DURABLE, I2 W1Invalid");
    check(w.st.ops == "WR" && w.st.val[0] == i1 && !w.st.present[1], id, "I: I1 written and read back only");
    check(!w.j->blocked && deriveState(*w.j, e.running).state == JournalState::Initializing, id,
          "physically initializing, not blocked, not S4");
    // The held I1 still completes: at the next boot, with the writer back.
    World y(fAbsent);
    y.st = w.st;
    y.j = boot(y.st);
    const PersistResult l = doLocal(y, id + "/next-boot");
    expect(l, Progress::Durable, Effect::RefreshHello, id + "/next-boot");
    check(y.st.val[0] == i1 && y.st.val[1] == i2, id, "next boot: exact I2");
  }
  {  // E. Local I2 (R-I): the writer's W1 refuses.
    const std::string id = "w1/local_i2";
    World w(fInitializing);
    seamForce(kSeamI2, Basis::W1Invalid, kW1Check, Holder::B);
    const PersistResult r = doLocal(w, id);
    expect(r, Progress::WriteRefused, Effect::ReportInconsistent, id);
    check(r.i2.basis == Basis::W1Invalid && w.st.ops.empty() && w.j->sel.state == State::Initializing, id,
          "no store access, still initializing");
    // A same-session replay of the held decision may try again (once per replay).
    seamReset();
    const BaselineRequest held = decisionFor(JournalState::Initializing, BaselineKind::Automatic, 2, kGenSeed, 3, 12, 4);
    expect(doBaseline(w, e, s, held, id + "/replay"), Progress::Durable, Effect::RefreshHello, id + "/replay");
  }
  {  // The expected I2 image fails W1 (a journal no longer matching its own
     // selection, set up in RAM): nothing written, inconsistent reported.
    const std::string id = "w1/i2_image";
    World w(fInitializing);
    std::memset(w.j->key[0].rec.baseline_id, 0, 16);  // V2 once encoded
    auto j0 = snap(*w.j);
    w.st.arm();
    const PersistResult r = persistLocalI2(w.st, w.j.get(), w.scratch.get());
    expect(r, Progress::Refused, Effect::ReportInconsistent, id);
    check(r.check == Check::V2 && !r.i2_written && gSeam[kSeamI2].calls == 0 && w.st.ops.empty(), id,
          "V2, the writer not called, no store access");
    check(sameBytes(*w.j, *j0) && !w.j->blocked, id, "journal unchanged, not blocked");
    check(allZero(w.scratch.get(), sizeof(Built)), id, "scratch zeroed");
  }
  {  // A real DURABLE I1, then the expected I2 image fails W1: I1 held
     // (Initializing), inconsistent reported, no I2 write, no RefreshHello;
     // a later legitimate replay completes the exact I2.
    const std::string id = "w1/i2_image_after_i1";
    World w(t.fill);
    seamForce(kSeamEncode, Basis::Refused, Check::V2);
    const PersistResult r = doBaseline(w, e, sessionFor(t), b, id);
    expect(r, Progress::Initializing, Effect::ReportInconsistent, id);
    check(r.record_written && r.record.outcome == Durability::Durable && r.check == Check::V2 && !r.i2_written, id,
          "I1 DURABLE, expected image V2, I2 not attempted");
    check(gSeam[kSeamEncode].calls == 1 && gSeam[kSeamI2].calls == 0, id, "the writer's I2 never called");
    check(w.st.ops == "WR" && w.st.val[0] == i1 && !w.st.present[1], id, "I1 written and read back only");
    check(!w.j->blocked && w.j->sel.state == State::Initializing &&
              deriveState(*w.j, e.running).state == JournalState::Initializing,
          id, "physically initializing, not blocked, not S4");
    check(allZero(w.scratch.get(), sizeof(Built)), id, "scratch zeroed");
    seamReset();
    const PersistResult rp = doBaseline(w, e, sessionFor(t), b, id + "/replay");
    expect(rp, Progress::Durable, Effect::RefreshHello, id + "/replay");
    check(rp.auth.action == Action::CompleteI2 && !rp.record_written && w.st.ops == "WR" && w.st.val[0] == i1 &&
              w.st.val[1] == i2,
          id + "/replay", "replay: the exact I2 only");
  }
}

// H. A builder / writer disagreement after DURABLE: Invariant, never the
// dependent step; blocked for the boot; a fresh boot reads what is stored.
static void testInvariant() {
  uint8_t n[16];
  nonce(n);
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  const OtaRequest q = goodOta();
  {
    const std::string id = "invariant/t01";
    World w(fBase);
    gSeam[kSeamT01].mode = SeamMode::Substitute;
    const PersistResult r = doT01(w, e, s, q, n, id);
    expect(r, Progress::Invariant, Effect::Restart, id);
    check(r.record.outcome == Durability::Durable && w.j->blocked, id, "writer DURABLE kept, blocked");
    seamReset();
    const PersistResult t2 = doT01(w, e, s, q, n, id + "/then-t01");
    check(t2.progress == Progress::Refused && t2.auth.reason == Refusal::Blocked && w.st.writes == 0, id,
          "then T01 blocked, nothing written");
    const PersistResult l2 = doLocal(w, id + "/then-i2");
    check(l2.progress == Progress::Refused && l2.auth.reason == Refusal::Blocked && w.st.writes == 0, id,
          "then local I2 blocked");
    JournalPtr fresh = boot(w.st);
    const DerivedState d = deriveState(*fresh, e.running);
    check(!fresh->blocked && d.state == JournalState::Active && d.phase == kPhaseAdmitRequested, id,
          "fresh boot: the stored record, active");
  }
  {
    const std::string id = "invariant/i1";
    const I1Case& t = kI1[0];
    World w(t.fill);
    gSeam[kSeamI1].mode = SeamMode::Substitute;
    const PersistResult r = doBaseline(w, e, sessionFor(t), decisionOf(t), id);
    expect(r, Progress::Invariant, Effect::Restart, id);
    check(r.record.outcome == Durability::Durable && !r.i2_written && w.j->blocked, id, "no I2, blocked");
  }
}

// ---- 5. stale context ---------------------------------------------------------

static void testStaleContext() {
  uint8_t n[16];
  nonce(n);
  const NodeEvidence e = goodEv();
  const Session s = goodSession();
  const OtaRequest q = goodOta();
  struct C {
    const char* name;
    NodeEvidence ev;
    Session s;
    Refusal why;
  };
  NodeEvidence pending = e;
  pending.running.img_state = kOtaPendingVerify;
  NodeEvidence moved = e;
  moved.running.slot = kRunningOta1;
  NodeEvidence noOtadata = e;
  noOtadata.otadata.read_ok = false;
  Session noGrant = s;
  noGrant.grant.applied = false;
  const C cases[] = {
      {"reconnect", e, reconnected(), Refusal::NotGranted},
      {"grant_replaced", e, newerSession(), Refusal::NotGranted},
      {"grant_withdrawn", e, noGrant, Refusal::NotGranted},
      {"running_pending", pending, s, Refusal::JournalNotReady},
      {"running_moved", moved, s, Refusal::JournalNotReady},
      {"otadata_unread", noOtadata, s, Refusal::OtadataPrecondition},
  };
  for (const C& c : cases) {
    const std::string id = std::string("stale/") + c.name;
    World w(fBase);
    // Observed earlier: admitted.
    check(authorizeOta(*w.j, e, s, q).action == Action::AdmitT01, id, "earlier: AdmitT01");
    // Applied now: the context changed, and the earlier permission is gone.
    const PersistResult r = doT01(w, c.ev, c.s, q, n, id);
    check(r.progress == Progress::Refused && r.auth.reason == c.why, id, "refused now: " + what(r));
  }
  {  // An intervening write: the earlier admission of another ota is void.
    const std::string id = "stale/intervening_t01";
    World w(fBase);
    OtaRequest other = q;
    pat(other.command_id, 61);
    other.op_seq = 6;
    other.fingerprint[0] ^= 1;  // never reaches step 3: not admitted
    check(authorizeOta(*w.j, e, s, other).action == Action::AdmitT01, id, "earlier: the other was admissible");
    check(doT01(w, e, s, q, n, id + "/first").progress == Progress::Durable, id, "first T01 durable");
    const PersistResult r = doT01(w, e, s, other, n, id);
    check(r.progress == Progress::Refused && r.auth.reason == Refusal::OtaInProgress, id, "then ota_in_progress");
  }
  {  // A baseline decision whose evidence changed since it was taken.
    const std::string id = "stale/baseline";
    const BaselineRequest b = decisionFor(JournalState::Absent, BaselineKind::Automatic, 80, kGenSeed, 3, 12, 4);
    World w(fAbsent);
    check(authorizeBaseline(*w.j, e, s, b).action == Action::BaselineI1, id, "earlier: BaselineI1");
    NodeEvidence moved2 = e;
    moved2.running.slot = kRunningOta1;
    const PersistResult r1 = doBaseline(w, moved2, s, b, id + "/moved");
    check(r1.progress == Progress::Refused && r1.auth.reason == Refusal::RunningMismatch, id, "running moved");
    const PersistResult r2 = doBaseline(w, e, reconnected(), b, id + "/reconnect");
    check(r2.progress == Progress::Refused && r2.auth.reason == Refusal::SessionMismatch, id, "reconnected");
    // Receipts: an unresolved transaction with a slot lacking its final receipt.
    World u(fUnresolved);
    const BaselineRequest bu = decisionFor(JournalState::Unresolved, BaselineKind::Automatic, 81, kGen2Seed, 4, 13, 4);
    Session g2 = newerSession();
    receipts(g2, 0x1);
    check(authorizeBaseline(*u.j, e, g2, bu).action == Action::BaselineI1, id, "earlier: receipts final");
    g2.receipts.final_mask = 0;  // disconnect cleared them
    const PersistResult r3 = doBaseline(u, e, g2, bu, id + "/receipts");
    check(r3.progress == Progress::Refused && r3.auth.reason == Refusal::PendingReceipts, id, "receipts gone");
  }
  {  // A Built left over (never an input): a refused call writes nothing of it.
    const std::string id = "stale/leftover_built";
    World w(fBase);
    check(doT01(w, e, s, q, n, id + "/admit").progress == Progress::Durable, id, "admitted");
    // The scratch now holds a well-formed record of another transaction...
    World src(fBase);
    OtaRequest other = q;
    pat(other.command_id, 61);
    uint8_t n2[16];
    nonce(n2, 90);
    const BuildResult br = buildT01(*src.j, e, s, other, n2, w.scratch.get());
    check(br.error == BuildError::Fingerprint, id, "setup: unsigned other request");
    std::memcpy(w.scratch->image, golden("t01_after_update").data(), kRecordSize);
    w.st.arm();
    const PersistResult r = persistT01(w.st, w.j.get(), e, s, other, n2, w.scratch.get());
    check(r.progress == Progress::Refused && w.st.writes == 0, id, "nothing written");
    check(allZero(w.scratch.get(), sizeof(Built)), id, "scratch zeroed");
  }
}

int main() {
  loadGolden();
  testT01Durable();
  testBaselineDurable();
  testT01Faults();
  testBaselineFaults();
  testRefusals();
  testW1Invalid();
  testInvariant();
  testStaleContext();
  std::printf("%d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
