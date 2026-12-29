// Host test: pure T01 / I1 record construction (src/ota/journal_build.cpp,
// §8.1 T01 and T13/T14, §5.5.4, §9.2 B-3/B-5, C-3, C-4, C-5) over journals
// read through a fake store by the accepted loader, with platform, otadata
// and session evidence given as fixtures.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_journal_build.cpp
//       src/ota/journal_build.cpp src/ota/journal_authorize.cpp
//       src/ota/journal_state.cpp src/ota/journal_write.cpp
//       src/ota/journal_select.cpp src/ota/journal_record.cpp
//       src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp
//       -o /tmp/t && /tmp/t
//
// Expectations come from the contract, not from the code under test.
// 1. Golden records (test/vectors/ngj1_build.txt, journal_build_vectors.py:
//    struct + zlib layout, the Hub's fingerprint, literal B-3/B-5 values):
//    the builder's bytes must equal them, its record must equal the decoded
//    golden field for field, a few fields are asserted again by hand, and
//    the accepted writer must persist exactly those bytes (T01 -> active;
//    I1 -> initializing -> completeI2 -> idle, then the decision is held).
// 2. T01 near misses: every builder check and a representative refusal of
//    each authorizer gate (C-4, C-5, step 3/5/7/8/9, blocked), each with the
//    output zeroed.
// 3. T01 boundaries: record_seq, otadata seq, labels, nonce.
// 4. I1 field rules: retirement outcomes, marks and floor, flags, fences,
//    exhaustion, measured running identity.
// 5. I1 near misses: held baseline_id, C-3, C-4, C-5, initializing replay,
//    every acceptance clause.
// 6. No stale permission: an authorization taken before a change never
//    lets the builder build after it.
// 7. A sweep over every journal state: a build succeeds iff the authorizer
//    returns the write action; every success is VALID1; every failure
//    leaves the output zero.
// Every call checks that no input changed; the API takes no port.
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
#include "ota/journal_record.h"
#include "ota/journal_select.h"
#include "ota/journal_state.h"
#include "ota/journal_write.h"
#include "ota/protocol_v1.h"

using namespace OtaJournal;
using OtaJournal::testonly::serializeUnchecked;
using namespace OtaCodes;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    if (failures <= 80) std::printf("FAIL %-48s %s\n", id.c_str(), what.c_str());
  }
}

typedef std::vector<uint8_t> Bytes;

// The API: const inputs, a caller-owned output, no JournalStore.
static_assert(std::is_same<decltype(&buildT01), BuildResult (*)(const Journal&, const NodeEvidence&, const Session&,
                                                                 const OtaRequest&, const uint8_t*, Built*)>::value,
              "buildT01 signature");
static_assert(std::is_same<decltype(&buildI1), BuildResult (*)(const Journal&, const NodeEvidence&, const Session&,
                                                                const BaselineRequest&, Built*)>::value,
              "buildI1 signature");

// ---- record fixtures (as test_journal_authorize.cpp) -----------------------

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
static const int kGen2Seed = 5;  // a newer generation (ordinal 4)
static const uint32_t kOrd = 3;

static void idle(Record& r) {
  std::memset(&r, 0, sizeof r);
  r.record_seq = 2;
  pat(r.assoc_generation, kGenSeed);
  r.assoc_ordinal = kOrd;
  r.assoc_grant_rev = 9;
  pat(r.baseline_id, 2);
  r.baseline_floor = 4;
  pat(r.last_running_sha256, kRunSeed);
  r.last_running_len = kRunLen;
  r.last_running_slot = 0;
  r.hw_op_seq = 4;
}

static Record idleR(uint32_t seq, uint32_t hw = 4) {
  Record r;
  idle(r);
  r.record_seq = seq;
  r.hw_op_seq = hw;
  return r;
}

// journal_build_vectors.py TOMB.
static void tomb(Record& r) {
  pat(r.last_command_id, 90);
  r.last_op_seq = 4;
  r.last_outcome = kOutcomeFailed;
  r.last_reason = kReasonChecksumMismatch;
}

static Record baseR(uint32_t seq, uint8_t lastSlot = 0) {
  Record r = idleR(seq);
  tomb(r);
  r.last_running_slot = lastSlot;
  return r;
}

static void ev(EventSlot& s, uint8_t kind, int bootSeed) {
  std::memset(&s, 0, sizeof s);
  s.kind = kind;
  pat(s.event_boot_id, bootSeed);
  pat(s.payload_sha256, 40 + kind);
}
static const int kAdmitSeed = 15, kTrialSeed = 20, kCmdSeed = 10;

static void txn(Record& r, uint8_t phase) {
  idle(r);
  r.hw_op_seq = 5;
  r.phase = phase;
  pat(r.txn_generation, kGenSeed);
  r.txn_ordinal = kOrd;
  pat(r.command_id, kCmdSeed);
  r.op_seq = 5;
  pat(r.fingerprint, 11);
  pat(r.admission_nonce, 13);
  pat(r.session_nonce, 14);
  pat(r.admit_boot_id, kAdmitSeed);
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
  if (phase >= kPhaseAuthorized && phase != kPhaseDoneFailed) pat(r.admission_id, 12);
}

static Record valid(uint8_t phase, uint32_t seq) {
  Record r;
  txn(r, phase);
  if (phase >= kPhaseAuthorized && phase != kPhaseDoneFailed) ev(r.slots[0], kKindAccepted, kAdmitSeed);
  if (phase >= kPhaseSelected && phase != kPhaseDoneFailed) ev(r.slots[1], kKindInstalled, kAdmitSeed);
  if (phase == kPhaseTrial || phase == kPhaseConfirmed || phase == kPhaseDoneRolledBack) pat(r.trial_boot_id, kTrialSeed);
  if (phase == kPhaseConfirmed) {
    ev(r.slots[2], kKindConfirmed, kTrialSeed);
    r.slots[2].aux8 = kOtaValid;
    r.slots[2].reset_reason = 3;
  }
  if (phase == kPhaseDoneRolledBack) {
    ev(r.slots[2], kKindRolledBack, 21);
    r.slots[2].reason = kRollbackTrialReset;
    r.slots[2].aux8 = kOtaAborted;
  }
  if (phase == kPhaseDoneFailed) {  // E3fa: failed in phase admission
    ev(r.slots[2], kKindFailed, kAdmitSeed);
    r.slots[2].flags = kSlotBytesKnown;
    r.slots[2].aux8 = kFailedAdmission;
    r.slots[2].reason = kReasonAdmissionInterrupted;
  }
  r.record_seq = seq;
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

static Bytes raw(const Record& r) {
  Bytes b(kRecordSize);
  serializeUnchecked(r, b.data());
  return b;
}

static Bytes invalid1(uint32_t mark, uint32_t seq) {  // V2: baseline_id 0
  Record r = idleR(seq, mark);
  std::memset(r.baseline_id, 0, sizeof r.baseline_id);
  return raw(r);
}

static const Bytes kBad(12, 0x33);

// ---- fake store and journals ------------------------------------------------

static int keyIndex(const char* key) {
  if (std::strcmp(key, kKeyA) == 0) return 0;
  if (std::strcmp(key, kKeyB) == 0) return 1;
  return -1;
}

struct FakeStore : JournalStore {
  bool present[2] = {false, false};
  Bytes val[2];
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
    std::memset(buf, 0xEE, cap);
    if (!val[i].empty()) std::memcpy(buf, val[i].data(), val[i].size());
    *len = val[i].size();
    return ReadStatus::Ok;
  }
  bool writeBlob(const char* key, const uint8_t* buf, size_t len) override {
    const int i = keyIndex(key);
    if (i < 0) return false;
    ++writes;
    put(i, Bytes(buf, buf + len));
    return true;
  }
};

typedef std::unique_ptr<Journal> JournalPtr;
typedef void (*Fill)(FakeStore&);

static JournalPtr loadStore(FakeStore& s) {
  JournalPtr j(new Journal());
  loadJournal(s, j.get());
  return j;
}
static JournalPtr load(Fill fill) {
  FakeStore s;
  fill(s);
  return loadStore(s);
}

// ---- evidence fixtures ------------------------------------------------------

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
static const uint32_t kSlotSize = 0x140000;

static NodeEvidence goodEv() {
  NodeEvidence e;
  std::memset(&e, 0, sizeof e);
  e.running.slot = kRunningOta0;
  e.running.img_state = kOtaValid;
  e.running.identity_known = true;
  pat(e.running.sha256, kRunSeed);
  e.running.len = kRunLen;
  e.otadata.read_ok = true;
  putEntry(e.otadata.entry[0], 1, kRawValid, crcOf(1));  // ota_0, valid
  std::memset(e.otadata.entry[1], 0xFF, 32);              // blank
  e.platform.firmware_target = "esp32";
  e.platform.inactive_slot_size = kSlotSize;
  e.platform.nvs_free_entries = 300;
  e.platform.rng = Rng::RfBacked;
  e.platform.executor = Executor::TestFake;
  e.platform.fw_version = "0.4.0-alpha.2";
  e.platform.fw_build_hash = "a937489-dirty";
  return e;
}

// Running ota_1 under otadata {e0} / {e1}.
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

// The session after a grant to generation 2 (ordinal 4, grant_rev 13).
static Session newerSession() {
  Session s = goodSession();
  pat(s.grant.generation, kGen2Seed);
  s.grant.ordinal = 4;
  s.grant.grant_rev = 13;
  return s;
}

static void receipts(Session& s, uint8_t mask) {
  pat(s.receipts.command_id, kCmdSeed);
  s.receipts.final_mask = mask;
}

static const uint32_t kArtSize = 1084704;

// ---- golden vectors ---------------------------------------------------------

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

static OtaRequest goodOta() {
  OtaRequest r;
  std::memset(&r, 0, sizeof r);
  pat(r.command_id, 60);
  pat(r.node_generation, kGenSeed);
  r.op_seq = 5;
  std::memcpy(r.fingerprint, gFp, 32);
  pat(r.artifact_sha256, 62);
  r.size = kArtSize;
  std::strcpy(r.firmware_target, "esp32");
  pat(r.url_artifact, 62);
  std::strcpy(r.target_version, "0.4.0-alpha.3");
  std::strcpy(r.target_build_hash, "859c94d");
  return r;
}

// Re-signs `r` with the accepted fingerprint() (for label boundaries whose
// fingerprint is not in the golden file).
static void resign(OtaRequest& r) {
  char cmd[21] = "cmd_", gen[37] = "gen_", art[65], fp[65];
  static const char* kHex = "0123456789abcdef";
  for (int i = 0; i < 8; ++i) {
    cmd[4 + 2 * i] = kHex[r.command_id[i] >> 4];
    cmd[5 + 2 * i] = kHex[r.command_id[i] & 15];
  }
  cmd[20] = 0;
  for (int i = 0; i < 16; ++i) {
    gen[4 + 2 * i] = kHex[r.node_generation[i] >> 4];
    gen[5 + 2 * i] = kHex[r.node_generation[i] & 15];
  }
  gen[36] = 0;
  for (int i = 0; i < 32; ++i) {
    art[2 * i] = kHex[r.artifact_sha256[i] >> 4];
    art[2 * i + 1] = kHex[r.artifact_sha256[i] & 15];
  }
  art[64] = 0;
  const OtaProtocol::OtaBinding b = {cmd, gen, r.op_seq, art, r.size, r.target_version, r.target_build_hash,
                                     r.firmware_target};
  if (!OtaProtocol::fingerprint(b, fp)) std::exit(2);
  const Bytes v = unhex(fp);
  std::memcpy(r.fingerprint, v.data(), 32);
}

static void nonce(uint8_t out[16]) {
  for (int i = 0; i < 16; ++i) out[i] = static_cast<uint8_t>(((70 + i) % 255) + 1);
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

// ---- calls with purity checks -----------------------------------------------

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

// Copies made with memcpy, so padding is compared too.
template <typename T>
static std::unique_ptr<T> snap(const T& v) {
  std::unique_ptr<T> c(new T());
  std::memcpy(c.get(), &v, sizeof(T));
  return c;
}

// Output shape: success = encode(rec) == image and VALID1; failure = all zero.
static void checkOut(const BuildResult& res, const Built& out, const std::string& id) {
  if (res.error == BuildError::None) {
    Bytes b(kRecordSize);
    check(encode(out.rec, b.data()) == Check::Ok && std::memcmp(b.data(), out.image, kRecordSize) == 0, id,
          "image = encode(rec)");
    Record back;
    const Decoded d = decode(out.image, kRecordSize, &back);
    check(d.cls == Class::Valid1, id, "image is VALID1");
    check(res.check == Check::Ok, id, "check Ok");
  } else {
    check(allZero(&out, sizeof out), id, "output zeroed on refusal");
  }
}

static BuildResult callT01(const Journal& j, const NodeEvidence& e, const Session& s, const OtaRequest& r,
                           const uint8_t n[16], Built* out, const std::string& id) {
  auto j0 = snap(j);
  auto e0 = snap(e);
  auto s0 = snap(s);
  auto r0 = snap(r);
  uint8_t n0[16];
  std::memcpy(n0, n, 16);
  std::memset(out, 0xAB, sizeof *out);
  const BuildResult res = buildT01(j, e, s, r, n, out);
  check(sameBytes(j, *j0) && sameBytes(e, *e0) && sameBytes(s, *s0) && sameBytes(r, *r0) &&
            std::memcmp(n, n0, 16) == 0,
        id, "inputs unchanged");
  // The builder re-derives exactly what the authorizer says for these inputs.
  const Authorization a = authorizeOta(j, e, s, r);
  check(sameBytes(a, res.auth), id, "auth = authorizeOta(inputs)");
  check((res.error == BuildError::NotAuthorized) == (a.action != Action::AdmitT01), id,
        "NotAuthorized iff not AdmitT01");
  checkOut(res, *out, id);
  return res;
}

static BuildResult callI1(const Journal& j, const NodeEvidence& e, const Session& s, const BaselineRequest& b,
                          Built* out, const std::string& id) {
  auto j0 = snap(j);
  auto e0 = snap(e);
  auto s0 = snap(s);
  auto b0 = snap(b);
  std::memset(out, 0xAB, sizeof *out);
  const BuildResult res = buildI1(j, e, s, b, out);
  check(sameBytes(j, *j0) && sameBytes(e, *e0) && sameBytes(s, *s0) && sameBytes(b, *b0), id, "inputs unchanged");
  const Authorization a = authorizeBaseline(j, e, s, b);
  check(sameBytes(a, res.auth), id, "auth = authorizeBaseline(inputs)");
  check((res.error == BuildError::NotAuthorized) == (a.action != Action::BaselineI1), id,
        "NotAuthorized iff not BaselineI1");
  check(res.error == BuildError::None || res.error == BuildError::NotAuthorized, id, "I1 fails only unauthorized");
  checkOut(res, *out, id);
  return res;
}

// The builder's record equals the decoded golden record in every field.
static void checkGolden(const Built& out, const char* name) {
  const Bytes& g = golden(name);
  const std::string id = std::string("golden/") + name;
  check(std::memcmp(out.image, g.data(), kRecordSize) == 0, id, "bytes = golden");
  if (std::memcmp(out.image, g.data(), kRecordSize) != 0) {
    for (size_t i = 0; i < kRecordSize; ++i) {
      if (out.image[i] != g[i]) {
        std::printf("     first difference at byte %zu: got %02x want %02x\n", i, out.image[i], g[i]);
        break;
      }
    }
  }
  Record gr;
  const Decoded d = decode(g.data(), kRecordSize, &gr);
  check(d.cls == Class::Valid1, id, "golden is VALID1");
  check(raw(out.rec) == raw(gr), id, "fields = decoded golden");
}

static uint32_t le32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | static_cast<uint32_t>(p[1]) << 8 | static_cast<uint32_t>(p[2]) << 16 |
         static_cast<uint32_t>(p[3]) << 24;
}

// ---- 1a. T01 goldens ---------------------------------------------------------

struct T01Case {
  const char* name;
  Fill fill;
  NodeEvidence (*evidence)();
  uint8_t src, dst;  // slot8 subtypes
  uint32_t seq0, seq1, pred;
  uint8_t st0, st1, flags;
};

static void fBase(FakeStore& s) { s.put(0, enc(baseR(1))); s.put(1, enc(baseR(2))); }
static void fBase1(FakeStore& s) { s.put(0, enc(baseR(1, 1))); s.put(1, enc(baseR(2, 1))); }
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
    {"t01_first_usb", fBase, evFirstUsb, kSubtypeOta0, kSubtypeOta1, 1, 0, 2, kOtaValid, 0,
     kSnapIntact0 | kSnapBlank1 | kSnapPredSector},
    {"t01_after_update", fBase1, evAfterUpdate, kSubtypeOta1, kSubtypeOta0, 1, 2, 3, kOtaValid, kOtaValid,
     kSnapIntact0 | kSnapIntact1},
    {"t01_rollback_reuse", fBase, evRollback, kSubtypeOta0, kSubtypeOta1, 1, 2, 2, kOtaValid, kOtaAborted,
     kSnapIntact0 | kSnapIntact1 | kSnapPredSector},
    {"t01_sector0_garbage", fBase1, evGarbage0, kSubtypeOta1, kSubtypeOta0, 0, 2, 3, 0, kOtaValid, kSnapIntact1},
    {"t01_sector0_blank", fBase1, evBlank0, kSubtypeOta1, kSubtypeOta0, 0, 2, 3, 0, kOtaValid,
     kSnapIntact1 | kSnapBlank0},
    {"t01_seq_max", fBase1, evSeqMax, kSubtypeOta1, kSubtypeOta0, 0xFFFFFFEFu, 0xFFFFFFF0u, 0xFFFFFFF1u, kOtaValid,
     kOtaValid, kSnapIntact0 | kSnapIntact1},
};

static void testT01Goldens() {
  static Built out;
  uint8_t n[16];
  nonce(n);
  for (const T01Case& t : kT01) {
    const std::string id = std::string("t01/") + t.name;
    JournalPtr j = load(t.fill);
    const NodeEvidence e = t.evidence();
    const Session s = goodSession();
    const OtaRequest r = goodOta();
    const BuildResult res = callT01(*j, e, s, r, n, &out, id);
    check(res.error == BuildError::None, id, std::string("built: ") + buildErrorName(res.error) + "/" +
                                                 refusalName(res.auth.reason));
    if (res.error != BuildError::None) continue;
    checkGolden(out, t.name);
    // By hand, from the contract (§7.2 offsets).
    const uint8_t* b = out.image;
    check(le32(b + 8) == 3, id, "record_seq = current + 1");
    check(b[152] == kPhaseAdmitRequested && b[153] == 0 && b[154] == 0, id, "phase ADMIT_REQUESTED");
    check(le32(b + 132) == 5 && le32(b + 184) == 5, id, "hw_op_seq = op_seq = 5");
    check(std::memcmp(b + 156, b + 20, 16) == 0 && le32(b + 172) == le32(b + 36), id, "txn = association");
    check(std::memcmp(b + 188, gFp, 32) == 0, id, "fingerprint = received");
    check(std::memcmp(b + 252, s.conn.session_nonce, 16) == 0 && std::memcmp(b + 268, s.conn.boot_id, 16) == 0, id,
          "session nonce and admit boot");
    check(std::memcmp(b + 236, n, 16) == 0, id, "admission_nonce = supplied");
    check(allZero(b + 220, 16) && allZero(b + 552, 192) && allZero(b + 532, 16), id, "E0, no admission, no trial");
    check(b[392] == t.src && b[400] == t.dst, id, "source / dest slots");
    check(le32(b + 396) == (t.src == kSubtypeOta0 ? 0x10000u : 0x150000u) &&
              le32(b + 404) == (t.dst == kSubtypeOta0 ? 0x10000u : 0x150000u),
          id, "slot offsets");
    check(le32(b + 516) == t.seq0 && le32(b + 520) == t.seq1 && le32(b + 524) == t.pred, id, "snapshot seq / pred");
    check(b[528] == t.st0 && b[529] == t.st1 && b[530] == t.flags, id, "snapshot states / flags");
    check(le32(b + 144) == 4 && b[148] == kOutcomeFailed && b[149] == kReasonChecksumMismatch, id, "tombstone kept");
    check(std::memcmp(b + 444, "0.4.0-alpha.2\0", 14) == 0 && std::memcmp(b + 476, "a937489-dirty\0", 14) == 0, id,
          "source labels = this build");

    // The accepted writer persists exactly these bytes (W1-W4).
    FakeStore st;
    t.fill(st);
    JournalPtr w = loadStore(st);
    const WriteResult wr = writeTransition(st, w.get(), out.rec);
    check(wr.outcome == Durability::Durable && wr.target == Holder::A, id, "writeTransition DURABLE over jrnl_a");
    check(st.val[0] == Bytes(out.image, out.image + kRecordSize), id, "persisted = image");
    const DerivedState d = deriveState(*w, e.running);
    check(d.state == JournalState::Active && d.phase == kPhaseAdmitRequested, id, "then active ADMIT_REQUESTED");
    // A duplicate of the same ota is now a replay, never a second T01.
    const BuildResult again = callT01(*w, e, s, r, n, &out, id + "/again");
    check(again.error == BuildError::NotAuthorized && again.auth.action == Action::Replay, id, "duplicate replays");
  }
}

// ---- 1b. I1 goldens ----------------------------------------------------------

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
static void fDegradedFlags(FakeStore& s) {
  s.put(0, enc(flagged(2, kLifeProtocolError | kLifeFenceRegression, 72, 2, 9)));
}
static void fCorrupt(FakeStore& s) { s.put(0, kBad); s.put(1, kBad); }
static void fInconsistent(FakeStore& s) { s.put(0, invalid1(6, 3)); s.put(1, enc(baseR(2))); }
static void fProtoFence(FakeStore& s) {
  s.put(0, enc(idleR(1)));
  s.put(1, enc(flagged(2, kLifeProtocolError | kLifeFenceConflict, 71, 3, 4)));
}

struct I1Case {
  const char* name;
  Fill fill;
  JournalState from;
  BaselineKind kind;
  int bsl, gen;
  uint32_t ord, rev, floor;
  uint8_t receipts;
  // expected, by hand
  uint32_t hw;
  uint16_t flags;
  uint8_t outcome, reason;
};

static const I1Case kI1[] = {
    {"i1_auto_absent", fAbsent, JournalState::Absent, BaselineKind::Automatic, 80, kGenSeed, 3, 12, 4, 0, 4,
     kLifeInitIncomplete, kOutcomeNone, 0},
    {"i1_auto_unresolved", fUnresolved, JournalState::Unresolved, BaselineKind::Automatic, 81, kGen2Seed, 4, 13, 4,
     0x1, 5, kLifeInitIncomplete, kOutcomeUnresolved, kUnresSwitchAmbiguous},
    {"i1_auto_retire_rolled_back", fDegradedRolledBack, JournalState::Degraded, BaselineKind::Automatic, 86, kGenSeed,
     3, 12, 4, 0x7, 5, kLifeInitIncomplete, kOutcomeRolledBack, kRollbackTrialReset},
    {"i1_auto_degraded_flags", fDegradedFlags, JournalState::Degraded, BaselineKind::Automatic, 84, kGenSeed, 3, 12,
     4, 0, 9, kLifeInitIncomplete | kLifeProtocolError | kLifeFenceRegression, kOutcomeFailed,
     kReasonChecksumMismatch},
    {"i1_operator_corrupt", fCorrupt, JournalState::Corrupt, BaselineKind::Operator, 82, kGenSeed, 3, 12, 7, 0, 7,
     kLifeInitIncomplete, kOutcomeNone, 0},
    {"i1_operator_inconsistent", fInconsistent, JournalState::Inconsistent, BaselineKind::Operator, 83, kGenSeed, 3,
     12, 4, 0, 6, kLifeInitIncomplete, kOutcomeNone, 0},
    {"i1_operator_protocol_error", fProtoFence, JournalState::ProtocolError, BaselineKind::Operator, 85, kGen2Seed, 4,
     13, 4, 0, 4, kLifeInitIncomplete, kOutcomeFailed, kReasonChecksumMismatch},
};

static Session sessionFor(const I1Case& t) {
  Session s = t.ord == 4 ? newerSession() : goodSession();
  receipts(s, t.receipts);
  return s;
}

static void testI1Goldens() {
  static Built out;
  for (const I1Case& t : kI1) {
    const std::string id = std::string("i1/") + t.name;
    JournalPtr j = load(t.fill);
    const NodeEvidence e = goodEv();
    const Session s = sessionFor(t);
    const BaselineRequest b = decisionFor(t.from, t.kind, t.bsl, t.gen, t.ord, t.rev, t.floor);
    const BuildResult res = callI1(*j, e, s, b, &out, id);
    check(res.error == BuildError::None, id, std::string("built: ") + refusalName(res.auth.reason));
    if (res.error != BuildError::None) continue;
    checkGolden(out, t.name);
    const uint8_t* g = out.image;
    check(le32(g + 8) == 1, id, "record_seq 1");
    check((g[16] | g[17] << 8) == t.flags, id, "life_flags");
    check(std::memcmp(g + 20, b.node_generation, 16) == 0 && le32(g + 36) == t.ord && le32(g + 40) == t.rev, id,
          "association = decision");
    check(std::memcmp(g + 44, b.baseline_id, 16) == 0 && le32(g + 60) == t.floor, id, "baseline id / floor");
    check(le32(g + 132) == t.hw, id, "hw_op_seq = max(floor, marks)");
    check(g[148] == t.outcome && g[149] == t.reason, id, "tombstone outcome / reason");
    check(std::memcmp(g + 84, e.running.sha256, 32) == 0 && le32(g + 116) == kRunLen && g[120] == 0, id,
          "last_running = measured");
    check(allZero(g + 152, kRecordSize - 4 - 152), id, "phase NONE, transaction and outbox zero");

    // The accepted writer: I1 DURABLE as initializing, then I2, then idle.
    FakeStore st;
    t.fill(st);
    JournalPtr w = loadStore(st);
    const WriteResult w1 = writeBaselineI1(st, w.get(), out.rec);
    check(w1.outcome == Durability::Durable, id, std::string("I1 DURABLE: ") + basisName(w1.basis));
    check(w1.target != Holder::None && st.val[w1.target == Holder::B ? 1 : 0] == Bytes(out.image, out.image + kRecordSize),
          id, "persisted I1 = image");
    check(w->sel.state == State::Initializing, id, "initializing");
    const WriteResult w2 = completeI2(st, w.get());
    check(w2.outcome == Durability::Durable, id, "I2 DURABLE");
    const DerivedState d = deriveState(*w, e.running);
    const bool protoKept = (t.flags & kLifeProtocolError) != 0;
    check(d.state == (protoKept ? JournalState::ProtocolError : JournalState::Idle), id, "then idle (or protocol_error)");
    // The same decision is now held: nothing more is built.
    const BuildResult again = callI1(*w, e, s, b, &out, id + "/again");
    check(again.error == BuildError::NotAuthorized && again.auth.reason == Refusal::BaselineHeld, id,
          "held decision builds nothing");
  }
}

// ---- 2. T01 near misses ------------------------------------------------------

struct T01Miss {
  const char* name;
  void (*mut)(JournalPtr&, NodeEvidence&, Session&, OtaRequest&, uint8_t*);
  BuildError error;
  Refusal reason;  // when NotAuthorized
};

#define TM(body) [](JournalPtr & j, NodeEvidence & e, Session & s, OtaRequest & r, uint8_t * n) { \
  (void)j; (void)e; (void)s; (void)r; (void)n; body; }

static const char k33[] = "a12345678901234567890123456789012";                  // 33 chars
static const char k41[] = "b1234567890123456789012345678901234567890";          // 41 chars

static const T01Miss kT01Miss[] = {
    // C-5: a newer grant awaits adoption; no T01 under either association.
    {"c5_newer_grant", TM(s = newerSession()), BuildError::NotAuthorized, Refusal::NotGranted},
    {"c5_newer_grant_new_gen_ota", TM(s = newerSession(); pat(r.node_generation, kGen2Seed)),
     BuildError::NotAuthorized, Refusal::NotGranted},
    {"grant_other_connection", TM(s.grant.conn_seq = 1), BuildError::NotAuthorized, Refusal::NotGranted},
    {"grant_quarantined", TM(s.grant.authority = Authority::Quarantined), BuildError::NotAuthorized,
     Refusal::NotGranted},
    // C-4: unknown running evidence is not a match.
    {"c4_slot_unknown", TM(e.running.slot = kRunningSlotUnknown), BuildError::NotAuthorized,
     Refusal::JournalNotReady},
    {"c4_identity_unknown", TM(e.running.identity_known = false), BuildError::NotAuthorized,
     Refusal::IdentityUnavailable},
    {"running_other_identity", TM(e.running.sha256[0] ^= 1), BuildError::NotAuthorized, Refusal::JournalNotReady},
    {"running_pending_verify", TM(e.running.img_state = kOtaPendingVerify), BuildError::NotAuthorized,
     Refusal::JournalNotReady},
    {"stale_op_seq", TM(r.op_seq = 4; resign(r)), BuildError::NotAuthorized, Refusal::StaleOperation},
    {"already_current", TM(std::memcpy(e.running.sha256, r.artifact_sha256, 32); e.running.len = r.size;
                           j = load([](FakeStore& st) {
                             Record a = baseR(1), b = baseR(2);
                             pat(a.last_running_sha256, 62);
                             pat(b.last_running_sha256, 62);
                             a.last_running_len = b.last_running_len = kArtSize;
                             st.put(0, enc(a));
                             st.put(1, enc(b));
                           })),
     BuildError::NotAuthorized, Refusal::None},
    {"rng_not_rf", TM(e.platform.rng = Rng::NotRfBacked), BuildError::NotAuthorized, Refusal::RngUnavailable},
    {"otadata_unread", TM(e.otadata.read_ok = false), BuildError::NotAuthorized, Refusal::OtadataPrecondition},
    {"otadata_active_other_slot", TM(putEntry(e.otadata.entry[1], 2, kRawValid, crcOf(2))), BuildError::NotAuthorized,
     Refusal::OtadataPrecondition},
    {"storage", TM(e.platform.nvs_free_entries = 229), BuildError::NotAuthorized, Refusal::StorageInsufficient},
    {"blocked", TM(j->blocked = true), BuildError::NotAuthorized, Refusal::Blocked},
    {"target_mismatch", TM(std::strcpy(r.firmware_target, "esp32s3"); resign(r)), BuildError::NotAuthorized,
     Refusal::TargetMismatch},
    // Step 3 over the stored fields.
    {"fp_op_seq", TM(r.op_seq = 6), BuildError::Fingerprint, Refusal::None},
    {"fp_size", TM(r.size = kArtSize + 1), BuildError::Fingerprint, Refusal::None},
    {"fp_artifact", TM(r.artifact_sha256[31] ^= 1; r.url_artifact[31] ^= 1), BuildError::Fingerprint, Refusal::None},
    {"fp_command", TM(r.command_id[7] ^= 1), BuildError::Fingerprint, Refusal::None},
    {"fp_target_version", TM(std::strcpy(r.target_version, "0.4.0-alpha.4")), BuildError::Fingerprint,
     Refusal::None},
    {"fp_target_build", TM(std::strcpy(r.target_build_hash, "859c94e")), BuildError::Fingerprint, Refusal::None},
    {"fp_byte", TM(r.fingerprint[0] ^= 0x80), BuildError::Fingerprint, Refusal::None},
    {"fp_last_byte", TM(r.fingerprint[31] ^= 1), BuildError::Fingerprint, Refusal::None},
    // Labels (checked before the fingerprint).
    {"label_target_empty", TM(r.target_version[0] = 0), BuildError::Label, Refusal::None},
    {"label_target_first_dot", TM(std::strcpy(r.target_version, ".4.0")), BuildError::Label, Refusal::None},
    {"label_target_space", TM(std::strcpy(r.target_version, "0.4 0")), BuildError::Label, Refusal::None},
    {"label_target_unterminated", TM(std::memset(r.target_version, 'a', sizeof r.target_version)), BuildError::Label,
     Refusal::None},
    {"label_build_slash", TM(std::strcpy(r.target_build_hash, "859c/4d")), BuildError::Label, Refusal::None},
    {"label_build_unterminated", TM(std::memset(r.target_build_hash, 'b', sizeof r.target_build_hash)),
     BuildError::Label, Refusal::None},
    {"label_src_version_null", TM(e.platform.fw_version = nullptr), BuildError::Label, Refusal::None},
    {"label_src_build_null", TM(e.platform.fw_build_hash = nullptr), BuildError::Label, Refusal::None},
    {"label_src_version_33", TM(e.platform.fw_version = k33), BuildError::Label, Refusal::None},
    {"label_src_build_41", TM(e.platform.fw_build_hash = k41), BuildError::Label, Refusal::None},
    {"label_src_version_empty", TM(e.platform.fw_version = ""), BuildError::Label, Refusal::None},
    {"label_src_high_bit", TM(e.platform.fw_build_hash = "a9\xe9"), BuildError::Label, Refusal::None},
    // Randomness.
    {"nonce_zero", TM(std::memset(n, 0, 16)), BuildError::Nonce, Refusal::None},
    // W1: a value outside its wire domain that the authorizer does not
    // judge (size 0, not pos31) is refused by encode() (V8 artifact_size).
    {"encode_size_zero", TM(r.size = 0; resign(r)), BuildError::Encode, Refusal::None},
};

static void testT01Misses() {
  static Built out;
  for (const T01Miss& m : kT01Miss) {
    const std::string id = std::string("t01_miss/") + m.name;
    JournalPtr j = load(fBase);
    NodeEvidence e = goodEv();
    Session s = goodSession();
    OtaRequest r = goodOta();
    uint8_t n[16];
    nonce(n);
    m.mut(j, e, s, r, n);
    const BuildResult res = callT01(*j, e, s, r, n, &out, id);
    check(res.error == m.error, id, std::string("error ") + buildErrorName(res.error));
    if (m.error == BuildError::NotAuthorized) {
      check(res.auth.reason == m.reason, id, std::string("reason ") + refusalName(res.auth.reason));
    } else {
      check(res.auth.action == Action::AdmitT01, id, "authorized, refused by the builder");
    }
    check(res.check == (m.error == BuildError::Encode ? Check::V8 : Check::Ok), id, "encode check");
  }
}

// ---- 3. T01 boundaries -------------------------------------------------------

static Record seqR(uint32_t seq) { return baseR(seq); }

static void testT01Boundaries() {
  static Built out;
  uint8_t n[16];
  nonce(n);
  const Session s = goodSession();
  const OtaRequest r = goodOta();

  // record_seq: an idle record at 0xFFFFFFE0 admits (T01 at 0xFFFFFFE1);
  // above it the journal is exhausted (§4.2.4).
  {
    FakeStore st;
    st.put(0, enc(seqR(0xFFFFFFDFu)));
    st.put(1, enc(seqR(0xFFFFFFE0u)));
    JournalPtr j = loadStore(st);
    const BuildResult res = callT01(*j, goodEv(), s, r, n, &out, "t01_seq/ffffffe0");
    check(res.error == BuildError::None && out.rec.record_seq == 0xFFFFFFE1u, "t01_seq/ffffffe0",
          "T01 at 0xFFFFFFE1");
    const WriteResult w = writeTransition(st, j.get(), out.rec);
    check(w.outcome == Durability::Durable && le32(st.val[0].data() + 8) == 0xFFFFFFE1u, "t01_seq/ffffffe0",
          "writer agrees on record_seq");
  }
  {
    FakeStore st;
    st.put(0, enc(seqR(0xFFFFFFE0u)));
    st.put(1, enc(seqR(0xFFFFFFE1u)));
    JournalPtr j = loadStore(st);
    const BuildResult res = callT01(*j, goodEv(), s, r, n, &out, "t01_seq/ffffffe1");
    check(res.error == BuildError::NotAuthorized && res.auth.state == JournalState::Exhausted, "t01_seq/ffffffe1",
          "exhausted refuses");
  }
  // otadata seq: 0xFFFFFFF0 admits (golden t01_seq_max); 0xFFFFFFF1 does not.
  {
    JournalPtr j = load(fBase);
    const NodeEvidence e = goodEv();
    NodeEvidence hi = e;
    putEntry(hi.otadata.entry[0], 0xFFFFFFF1u, kRawValid, crcOf(0xFFFFFFF1u));  // ota_0
    const BuildResult res = callT01(*j, hi, s, r, n, &out, "t01_otaseq/fffffff1");
    check(res.error == BuildError::NotAuthorized && res.auth.reason == Refusal::OtadataPrecondition,
          "t01_otaseq/fffffff1", "refused");
  }
  // op_seq: hw_op_seq + 1 is the smallest admitted; the mark becomes it.
  {
    JournalPtr j = load(fBase);
    OtaRequest big = r;
    big.op_seq = 0x7FFFFFFF;  // pos31 maximum
    resign(big);
    const BuildResult res = callT01(*j, goodEv(), s, big, n, &out, "t01_op/max");
    check(res.error == BuildError::None && out.rec.hw_op_seq == 0x7FFFFFFFu && out.rec.op_seq == 0x7FFFFFFFu,
          "t01_op/max", "mark = op_seq");
  }
  // Labels at their maximum length are stored exactly, NUL-free.
  {
    JournalPtr j = load(fBase);
    NodeEvidence e = goodEv();
    e.platform.fw_version = "v234567890123456789012345678901_";  // 32
    e.platform.fw_build_hash = "B23456789012345678901234567890123456789+";  // 40
    OtaRequest lr = r;
    std::strcpy(lr.target_version, "T2345678901234567890123456789012");
    std::strcpy(lr.target_build_hash, "b234567890123456789012345678901234567-.9");
    resign(lr);
    const BuildResult res = callT01(*j, e, s, lr, n, &out, "t01_label/max");
    check(res.error == BuildError::None, "t01_label/max", buildErrorName(res.error));
    check(std::memcmp(out.image + 320, lr.target_version, 32) == 0 &&
              std::memcmp(out.image + 352, lr.target_build_hash, 40) == 0 &&
              std::memcmp(out.image + 444, e.platform.fw_version, 32) == 0 &&
              std::memcmp(out.image + 476, e.platform.fw_build_hash, 40) == 0,
          "t01_label/max", "labels stored at full length");
    // One character more is refused for each.
    OtaRequest l33 = lr;
    std::memset(l33.target_version, 'T', 33);  // no NUL in 33 bytes
    check(callT01(*j, e, s, l33, n, &out, "t01_label/target33").error == BuildError::Label, "t01_label/target33",
          "refused");
    OtaRequest l41 = lr;
    std::memset(l41.target_build_hash, 'b', 41);
    check(callT01(*j, e, s, l41, n, &out, "t01_label/build41").error == BuildError::Label, "t01_label/build41",
          "refused");
  }
  // A one-bit nonce is a nonce; it is stored as given.
  {
    JournalPtr j = load(fBase);
    uint8_t one[16] = {0};
    one[15] = 0x01;
    const BuildResult res = callT01(*j, goodEv(), s, r, one, &out, "t01_nonce/one_bit");
    check(res.error == BuildError::None && std::memcmp(out.rec.admission_nonce, one, 16) == 0, "t01_nonce/one_bit",
          "stored");
  }
}

// ---- 4. I1 field rules -------------------------------------------------------

static BuildResult buildOn(Fill fill, const NodeEvidence& e, const Session& s, const BaselineRequest& b, Built* out,
                           const std::string& id) {
  JournalPtr j = load(fill);
  return callI1(*j, e, s, b, out, id);
}

static void fDegradedFailed(FakeStore& s) {
  s.put(0, enc(unresolvedOf(valid(kPhaseDoneFailed, 2), kUnresJournalDegraded)));
}
static void fDegradedConfirmed(FakeStore& s) {
  s.put(0, enc(unresolvedOf(valid(kPhaseConfirmed, 2), kUnresJournalDegraded)));
}
static void fProtoUnresolved(FakeStore& s) {  // representable: flag + UNRESOLVED without slot 3
  Record r = unresolvedOf(valid(kPhaseAuthorized, 2), kUnresUnclassified);
  r.life_flags = kLifeProtocolError;
  s.put(0, enc(idleR(1)));
  s.put(1, enc(r));
}
static void fProtoRolledBack(FakeStore& s) {
  Record r = unresolvedOf(valid(kPhaseDoneRolledBack, 2), kUnresJournalDegraded);
  r.life_flags = kLifeProtocolError;
  s.put(0, enc(idleR(1)));
  s.put(1, enc(r));
}
static void fExhausted(FakeStore& s) { s.put(0, enc(baseR(0xFFFFFFE1u))); s.put(1, enc(baseR(0xFFFFFFE2u))); }
static void fDegradedHigh(FakeStore& s) { s.put(0, enc(idleR(2, 9))); }
static void fDegradedLow(FakeStore& s) {
  Record r = idleR(2, 3);
  r.baseline_floor = 2;
  s.put(0, enc(r));
  s.put(1, kBad);
}
static void fExternal(FakeStore& s) {  // last baseline measured ota_0 / another identity
  Record a = baseR(1, 0), b = baseR(2, 0);
  pat(a.last_running_sha256, 99);
  pat(b.last_running_sha256, 99);
  s.put(0, enc(a));
  s.put(1, enc(b));
}
static void fDegradedConflictFence(FakeStore& s) { s.put(0, enc(flagged(2, kLifeFenceConflict, 73, 3, 4))); }
static void fFutureMark(FakeStore& s) {  // Invalid1/Size blob of 200 B with mark 11 + VALID1
  Bytes b(200, 0);
  std::memcpy(b.data(), "NGJ1", 4);
  b[4] = 1;
  b[6] = 200;
  b[132] = 11;
  const uint32_t c = crc32(b.data(), 196);
  for (int i = 0; i < 4; ++i) b[196 + i] = static_cast<uint8_t>(c >> (8 * i));
  s.put(0, b);
  s.put(1, enc(idleR(2)));
}

static void testI1Rules() {
  static Built out;
  const NodeEvidence e = goodEv();
  struct Rule {
    const char* name;
    Fill fill;
    JournalState from;
    BaselineKind kind;
    uint8_t receipts;
    uint32_t floor;
    uint32_t hw;
    uint8_t outcome, reason;
    uint16_t flags;
  };
  const Rule rules[] = {
      // retirement: slot 3 kind or unresolved (automatic) / operator_cleared (operator)
      {"retire_failed", fDegradedFailed, JournalState::Degraded, BaselineKind::Automatic, 0x4, 4, 5, kOutcomeFailed,
       kReasonAdmissionInterrupted, kLifeInitIncomplete},
      {"retire_confirmed", fDegradedConfirmed, JournalState::Degraded, BaselineKind::Automatic, 0x7, 4, 5,
       kOutcomeConfirmed, 0, kLifeInitIncomplete},
      {"retire_operator_cleared", fProtoUnresolved, JournalState::ProtocolError, BaselineKind::Operator, 0x1, 4, 5,
       kOutcomeOperatorCleared, 0, kLifeInitIncomplete},
      {"retire_operator_slot3", fProtoRolledBack, JournalState::ProtocolError, BaselineKind::Operator, 0x7, 4, 5,
       kOutcomeRolledBack, kRollbackTrialReset, kLifeInitIncomplete},
      // marks: max(floor, every surviving mark)
      {"mark_survivor_above_floor", fDegradedHigh, JournalState::Degraded, BaselineKind::Automatic, 0, 4, 9,
       kOutcomeNone, 0, kLifeInitIncomplete},
      {"mark_floor_above_survivor", fDegradedLow, JournalState::Degraded, BaselineKind::Automatic, 0, 8, 8,
       kOutcomeNone, 0, kLifeInitIncomplete},
      {"mark_short_invalid1", fFutureMark, JournalState::Inconsistent, BaselineKind::Operator, 0, 4, 11, kOutcomeNone,
       0, kLifeInitIncomplete},
      // exhausted: record_seq restarts at 1, tombstone kept
      {"exhausted", fExhausted, JournalState::Exhausted, BaselineKind::Automatic, 0, 4, 4, kOutcomeFailed,
       kReasonChecksumMismatch, kLifeInitIncomplete},
      // fences: kept at the same ordinal
      {"fence_conflict_same_ordinal", fDegradedConflictFence, JournalState::Degraded, BaselineKind::Automatic, 0, 4,
       4, kOutcomeFailed, kReasonChecksumMismatch, kLifeInitIncomplete | kLifeFenceConflict},
  };
  for (const Rule& t : rules) {
    const std::string id = std::string("i1_rule/") + t.name;
    Session s = goodSession();
    receipts(s, t.receipts);
    const BaselineRequest b = decisionFor(t.from, t.kind, 87, kGenSeed, 3, 12, t.floor);
    const BuildResult res = buildOn(t.fill, e, s, b, &out, id);
    check(res.error == BuildError::None, id, std::string("built: ") + refusalName(res.auth.reason));
    if (res.error != BuildError::None) continue;
    check(out.rec.record_seq == 1, id, "record_seq 1");
    check(out.rec.hw_op_seq == t.hw, id, "hw_op_seq " + std::to_string(out.rec.hw_op_seq));
    check(out.rec.last_outcome == t.outcome && out.rec.last_reason == t.reason, id, "tombstone");
    check(out.rec.life_flags == t.flags, id, "life_flags");
    if (std::strncmp(t.name, "retire", 6) == 0) {
      uint8_t cmd[8];
      pat(cmd, kCmdSeed);
      check(std::memcmp(out.rec.last_command_id, cmd, 8) == 0 && out.rec.last_op_seq == 5, id,
            "retired command / op_seq");
    }
  }
  // external_change: last_running_* become the measured slot and identity.
  {
    NodeEvidence e1 = slot1Ev(1, kRawValid, crcOf(1), 2, kRawValid);
    pat(e1.running.sha256, 42);
    e1.running.len = 999;
    Session s = goodSession();
    BaselineRequest b = decisionFor(JournalState::ExternalChange, BaselineKind::Automatic, 88, kGenSeed, 3, 12, 4);
    b.expect_slot = kRunningOta1;
    pat(b.expect_app_sha256, 42);
    b.expect_image_len = 999;
    JournalPtr j = load(fExternal);
    // The record says ota_0 / identity 99; the running image is ota_1 / 42.
    const BuildResult res = callI1(*j, e1, s, b, &out, "i1_rule/external_measured");
    check(res.error == BuildError::None && out.rec.last_running_slot == 1 && out.rec.last_running_len == 999 &&
              std::memcmp(out.rec.last_running_sha256, e1.running.sha256, 32) == 0,
          "i1_rule/external_measured", "measured identity");
  }
  // A strictly higher ordinal clears a fence (golden i1_operator_protocol_error);
  // an automatic one to a higher ordinal too.
  {
    Session s = newerSession();
    const BaselineRequest b = decisionFor(JournalState::Degraded, BaselineKind::Automatic, 89, kGen2Seed, 4, 13, 4);
    const BuildResult res = buildOn(fDegradedConflictFence, e, s, b, &out, "i1_rule/fence_higher_ordinal");
    check(res.error == BuildError::None && out.rec.life_flags == kLifeInitIncomplete &&
              allZero(out.rec.fence_generation, 16) && out.rec.fence_ordinal == 0 && out.rec.assoc_ordinal == 4,
          "i1_rule/fence_higher_ordinal", "fence cleared, association 4");
  }
}

// ---- 5. I1 near misses -------------------------------------------------------

static void fTwoI1(FakeStore& s) {
  Record a = i1Of(idleR(0, 4)), b = i1Of(idleR(0, 7));
  pat(a.baseline_id, 31);
  pat(b.baseline_id, 30);
  s.put(0, enc(a));
  s.put(1, enc(b));
}
static void fInit(FakeStore& s) {
  Record i = i1Of(idleR(0, 4)), old = idleR(5);
  pat(i.baseline_id, 31);
  pat(old.baseline_id, 40);
  s.put(0, enc(i));
  s.put(1, enc(old));
}
static void fHeldOnSurvivor(FakeStore& s) {  // degraded survivor already holds baseline 80
  Record r = idleR(2);
  pat(r.baseline_id, 80);
  s.put(0, enc(r));
}
static void fDegradedTxn(FakeStore& s) { s.put(0, enc(valid(kPhaseAuthorized, 2))); }
static void fActive(FakeStore& s) { s.put(0, enc(idleR(1))); s.put(1, enc(valid(kPhaseAuthorized, 2))); }
static void fIdle(FakeStore& s) { s.put(0, enc(idleR(1))); s.put(1, enc(idleR(2))); }

struct I1Miss {
  const char* name;
  Fill fill;
  JournalState from;
  BaselineKind kind;
  void (*mut)(NodeEvidence&, Session&, BaselineRequest&);
  Refusal reason;
  Action action;
};

#define IM(body) [](NodeEvidence & e, Session & s, BaselineRequest & b) { (void)e; (void)s; (void)b; body; }

static const I1Miss kI1Miss[] = {
    {"held_on_survivor", fHeldOnSurvivor, JournalState::Degraded, BaselineKind::Automatic, IM(),
     Refusal::BaselineHeld, Action::Ignore},
    {"c3_two_i1", fTwoI1, JournalState::Inconsistent, BaselineKind::Operator, IM(), Refusal::UsbOnly, Action::Ignore},
    {"c3_two_i1_automatic", fTwoI1, JournalState::Inconsistent, BaselineKind::Automatic, IM(), Refusal::UsbOnly,
     Action::Ignore},
    {"initializing_replay", fInit, JournalState::Initializing, BaselineKind::Automatic, IM(pat(b.baseline_id, 31)),
     Refusal::None, Action::CompleteI2},
    {"initializing_other_decision", fInit, JournalState::Initializing, BaselineKind::Automatic, IM(),
     Refusal::NotBaselineState, Action::Ignore},
    {"c4_slot_unknown", fAbsent, JournalState::Absent, BaselineKind::Automatic,
     IM(e.running.slot = kRunningSlotUnknown), Refusal::RunningUnavailable, Action::Ignore},
    {"c4_identity_unknown", fAbsent, JournalState::Absent, BaselineKind::Automatic,
     IM(e.running.identity_known = false), Refusal::RunningUnavailable, Action::Ignore},
    {"c4_idle_slot_unknown", fIdle, JournalState::Idle, BaselineKind::Automatic,
     IM(e.running.slot = kRunningSlotUnknown), Refusal::NotBaselineState, Action::Ignore},
    {"running_slot_mismatch", fAbsent, JournalState::Absent, BaselineKind::Automatic, IM(b.expect_slot = kRunningOta1),
     Refusal::RunningMismatch, Action::Ignore},
    {"running_len_mismatch", fAbsent, JournalState::Absent, BaselineKind::Automatic, IM(b.expect_image_len += 1),
     Refusal::RunningMismatch, Action::Ignore},
    {"image_pending", fAbsent, JournalState::Absent, BaselineKind::Automatic,
     IM(e.running.img_state = kOtaPendingVerify), Refusal::ImageNotValid, Action::Ignore},
    {"otadata_unread", fAbsent, JournalState::Absent, BaselineKind::Automatic, IM(e.otadata.read_ok = false),
     Refusal::OtadataNotValid, Action::Ignore},
    // C-5: with a newer grant applied, a decision under the old association
    // is not this connection's grant; the new one is (see i1_auto_unresolved).
    {"c5_old_association", fUnresolved, JournalState::Unresolved, BaselineKind::Automatic,
     IM(s = newerSession(); receipts(s, 1); b.grant_rev = 13), Refusal::GrantMismatch, Action::Ignore},
    {"grant_rev_stale", fAbsent, JournalState::Absent, BaselineKind::Automatic, IM(b.grant_rev = 11),
     Refusal::GrantMismatch, Action::Ignore},
    {"association_lower", fIdle, JournalState::ExternalChange, BaselineKind::Automatic,
     IM(s.grant.ordinal = 2; b.generation_ordinal = 2; e.running.sha256[0] ^= 1; b.expect_app_sha256[0] ^= 1),
     Refusal::AssociationLower, Action::Ignore},
    {"association_same_ordinal_other_gen", fIdle, JournalState::ExternalChange, BaselineKind::Automatic,
     IM(pat(s.grant.generation, 9); pat(b.node_generation, 9); e.running.sha256[0] ^= 1;
        b.expect_app_sha256[0] ^= 1),
     Refusal::AssociationLower, Action::Ignore},
    {"expect_journal", fAbsent, JournalState::Degraded, BaselineKind::Automatic, IM(), Refusal::JournalMismatch,
     Action::Ignore},
    {"kind_operator_for_absent", fAbsent, JournalState::Absent, BaselineKind::Operator, IM(), Refusal::KindMismatch,
     Action::Ignore},
    {"kind_automatic_for_corrupt", fCorrupt, JournalState::Corrupt, BaselineKind::Automatic, IM(),
     Refusal::KindMismatch, Action::Ignore},
    {"degraded_txn_needs_rd1", fDegradedTxn, JournalState::Degraded, BaselineKind::Automatic, IM(receipts(s, 1)),
     Refusal::NotBaselineState, Action::Ignore},
    {"active", fActive, JournalState::Active, BaselineKind::Automatic, IM(receipts(s, 1)), Refusal::NotBaselineState,
     Action::Ignore},
    {"pending_receipts", fUnresolved, JournalState::Unresolved, BaselineKind::Automatic,
     IM(s = newerSession(); b.grant_rev = 13; pat(b.node_generation, kGen2Seed); b.generation_ordinal = 4),
     Refusal::PendingReceipts, Action::Ignore},
    {"session_other_nonce", fAbsent, JournalState::Absent, BaselineKind::Automatic, IM(b.session_nonce[0] ^= 1),
     Refusal::SessionMismatch, Action::Ignore},
};

static void testI1Misses() {
  static Built out;
  for (const I1Miss& m : kI1Miss) {
    const std::string id = std::string("i1_miss/") + m.name;
    JournalPtr j = load(m.fill);
    NodeEvidence e = goodEv();
    Session s = goodSession();
    BaselineRequest b = decisionFor(m.from, m.kind, 80, kGenSeed, 3, 12, 4);
    m.mut(e, s, b);
    const BuildResult res = callI1(*j, e, s, b, &out, id);
    check(res.error == BuildError::NotAuthorized, id, std::string("error ") + buildErrorName(res.error));
    check(res.auth.reason == m.reason && res.auth.action == m.action, id,
          std::string("auth ") + actionName(res.auth.action) + "/" + refusalName(res.auth.reason));
  }
  // Blocked journals build nothing (§7.3).
  {
    JournalPtr j = load(fAbsent);
    j->blocked = true;
    const BuildResult res =
        callI1(*j, goodEv(), goodSession(), decisionFor(JournalState::Absent, BaselineKind::Automatic, 80, 1, 3, 12, 4),
               &out, "i1_miss/blocked");
    check(res.auth.reason == Refusal::Blocked, "i1_miss/blocked", "blocked");
  }
}

// ---- 6. no stale permission --------------------------------------------------

static void testNoStalePermission() {
  static Built out;
  uint8_t n[16];
  nonce(n);
  // T01: authorized now; then the journal advances (a T01 was written). The
  // same inputs against the new journal build nothing new.
  {
    FakeStore st;
    fBase(st);
    JournalPtr j = loadStore(st);
    const NodeEvidence e = goodEv();
    const Session s = goodSession();
    const OtaRequest r = goodOta();
    const Authorization before = authorizeOta(*j, e, s, r);
    check(before.action == Action::AdmitT01, "stale/t01", "authorized before");
    // Another ota (op_seq 6) is admitted first.
    OtaRequest other = r;
    other.op_seq = 6;
    other.command_id[0] ^= 1;
    resign(other);
    check(callT01(*j, e, s, other, n, &out, "stale/t01_other").error == BuildError::None, "stale/t01", "other built");
    check(writeTransition(st, j.get(), out.rec).outcome == Durability::Durable, "stale/t01", "other written");
    const BuildResult res = callT01(*j, e, s, r, n, &out, "stale/t01_after");
    check(res.error == BuildError::NotAuthorized && res.auth.reason == Refusal::StaleOperation, "stale/t01",
          "earlier authorization does not carry over");
    // Grant change after authorization (C-5): nothing is built.
    JournalPtr j2 = load(fBase);
    const BuildResult res2 = callT01(*j2, e, newerSession(), r, n, &out, "stale/t01_grant");
    check(res2.auth.reason == Refusal::NotGranted, "stale/t01", "a newer grant silences");
    // A disconnect: the grant was for the previous connection.
    Session s3 = goodSession();
    s3.conn.conn_seq = 3;
    pat(s3.conn.session_nonce, 52);
    const BuildResult res3 = callT01(*j2, e, s3, r, n, &out, "stale/t01_reconnect");
    check(res3.auth.reason == Refusal::NotGranted, "stale/t01", "a new connection without its grant");
  }
  // I1: authorized now; then the running observation changes.
  {
    JournalPtr j = load(fAbsent);
    const Session s = goodSession();
    const BaselineRequest b = decisionFor(JournalState::Absent, BaselineKind::Automatic, 80, kGenSeed, 3, 12, 4);
    check(authorizeBaseline(*j, goodEv(), s, b).action == Action::BaselineI1, "stale/i1", "authorized before");
    NodeEvidence later = goodEv();
    later.running.img_state = kOtaPendingVerify;
    check(callI1(*j, later, s, b, &out, "stale/i1_after").auth.reason == Refusal::ImageNotValid, "stale/i1",
          "a changed observation refuses");
    Session s2 = s;
    s2.grant.grant_rev = 13;
    check(callI1(*j, goodEv(), s2, b, &out, "stale/i1_grant").auth.reason == Refusal::GrantMismatch, "stale/i1",
          "a new grant_rev refuses");
  }
}

// ---- 7. sweep ----------------------------------------------------------------

static void testSweep() {
  static Built out;
  uint8_t n[16];
  nonce(n);
  const Fill fills[] = {fBase,          fBase1,        fAbsent,       fUnresolved, fDegradedRolledBack, fDegradedFlags,
                        fCorrupt,       fInconsistent, fProtoFence,   fDegradedFailed, fDegradedConfirmed,
                        fProtoUnresolved, fProtoRolledBack, fExhausted, fDegradedHigh, fDegradedLow, fExternal,
                        fDegradedConflictFence, fFutureMark, fTwoI1, fInit, fHeldOnSurvivor, fDegradedTxn, fActive,
                        fIdle};
  const JournalState states[] = {JournalState::Absent,        JournalState::Initializing, JournalState::Idle,
                                 JournalState::Active,        JournalState::Unresolved,   JournalState::Degraded,
                                 JournalState::ExternalChange, JournalState::Exhausted,   JournalState::ProtocolError,
                                 JournalState::Corrupt,       JournalState::Conflict,     JournalState::Inconsistent};
  NodeEvidence evs[4] = {goodEv(), goodEv(), goodEv(), goodEv()};
  evs[1].running.slot = kRunningSlotUnknown;
  evs[2].running.identity_known = false;
  evs[3].running.img_state = kOtaPendingVerify;
  int built = 0;
  for (size_t f = 0; f < sizeof fills / sizeof fills[0]; ++f) {
    for (int k = 0; k < 4; ++k) {
      JournalPtr j = load(fills[f]);
      Session s = goodSession();
      receipts(s, 0x7);
      const std::string id = "sweep/" + std::to_string(f) + "/" + std::to_string(k);
      const BuildResult t = callT01(*j, evs[k], s, goodOta(), n, &out, id + "/t01");
      built += t.error == BuildError::None;
      if (k != 0) check(t.error != BuildError::None, id, "no T01 under incomplete or pending evidence");
      for (JournalState st : states) {
        for (int kind = 0; kind < 2; ++kind) {
          const BaselineRequest b = decisionFor(st, kind ? BaselineKind::Operator : BaselineKind::Automatic, 80,
                                                kGenSeed, 3, 12, 4);
          const BuildResult r = callI1(*j, evs[k], s, b, &out, id + "/i1");
          built += r.error == BuildError::None;
          if (k != 0) check(r.error != BuildError::None, id, "no I1 under incomplete or pending evidence");
          if (r.error == BuildError::None) {
            check(out.rec.record_seq == 1 && (out.rec.life_flags & kLifeInitIncomplete) != 0 &&
                      out.rec.phase == kPhaseNone,
                  id, "I1 shape");
            check(!(st == JournalState::Inconsistent && fills[f] == fTwoI1), id, "never from two I1 (C-3)");
          }
        }
      }
    }
  }
  check(built > 0, "sweep", "some builds succeed");
  std::printf("sweep: %d successful builds\n", built);
}

int main() {
  loadGolden();
  testT01Goldens();
  testI1Goldens();
  testT01Misses();
  testT01Boundaries();
  testI1Rules();
  testI1Misses();
  testNoStalePermission();
  testSweep();
  std::printf("\n%d checks, %d failures\n", checks, failures);
  if (failures == 0) std::printf("ALL TESTS PASSED (0 failures)\n");
  return failures == 0 ? 0 : 1;
}
