// Host test: operation and baseline authorization
// (src/ota/journal_authorize.cpp, §4.5.4 steps 2 and 4-9, §4.5.3, §5.5.3,
// T13-T15, C-3, C-4, §7.3 blocked, A-4) over journals read through a fake
// store by the accepted loader, with platform, otadata and session evidence
// given as fixtures.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_journal_authorize.cpp
//       src/ota/journal_authorize.cpp src/ota/journal_state.cpp
//       src/ota/journal_write.cpp src/ota/journal_select.cpp
//       src/ota/journal_record.cpp -o /tmp/t && /tmp/t
//
// Expectations are written from the contract, not taken from the code under
// test; the otadata CRCs come from firmware/scripts/otadata.py seq_crc.
// 1. otadata entries (B-3): CRC, blank, state codes, active entry, slot.
// 2. ota admission: one fully authorized fixture, then a near miss for
//    every step-2 condition and every reject reason, each boundary on both
//    sides, and every journal state.
// 3. baseline acceptance: an authorized fixture for every baseline state
//    (automatic and operator), then a near miss for every §5.5.3 clause,
//    held baseline_id, C-3, C-4 and pending receipts.
// 4. local I2 (T15 / R-I) and the replayed decision while initializing.
// 5. Gates that never authorize: Via::Invariant, blocked, S1 / S2, and a
//    coarse writer gate that would write where authorization refuses.
// 6. A sweep: no write authorization from any journal under unknown,
//    pending_verify or positive-mismatch evidence where the contract
//    forbids it.
// 7. Review regressions: an intact seq 0 selects ota_1 (pinned IDF), and
//    a newer grant pending adoption silences every ota (C-5).
// Every call checks that no input changed (the API takes no port, so it
// cannot write).
//
// Exit status: 0 all checks passed, 1 a check failed.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "ota/codes.h"
#include "ota/journal_authorize.h"
#include "ota/journal_record.h"
#include "ota/journal_select.h"
#include "ota/journal_state.h"
#include "ota/journal_write.h"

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

// ---- record builders (as test_journal_state.cpp) --------------------------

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
static const int kRunSeed = 3;    // last_running_sha256
static const int kGenSeed = 1;    // assoc_generation
static const int kBslSeed = 2;    // baseline_id of idle()
static const uint32_t kOrd = 3;   // assoc_ordinal

static void idle(Record& r) {
  std::memset(&r, 0, sizeof r);
  r.record_seq = 2;
  pat(r.assoc_generation, kGenSeed);
  r.assoc_ordinal = kOrd;
  r.assoc_grant_rev = 9;
  pat(r.baseline_id, kBslSeed);
  r.baseline_floor = 4;
  pat(r.last_running_sha256, kRunSeed);
  r.last_running_len = kRunLen;
  r.last_running_slot = 0;
  r.hw_op_seq = 4;
}

static void ev(EventSlot& s, uint8_t kind, int bootSeed) {
  std::memset(&s, 0, sizeof s);
  s.kind = kind;
  pat(s.event_boot_id, bootSeed);
  pat(s.payload_sha256, 40 + kind);
}
static const int kAdmitSeed = 15, kTrialSeed = 20, kCmdSeed = 10, kFpSeed = 11;

static void txn(Record& r, uint8_t phase) {
  idle(r);
  r.hw_op_seq = 5;
  r.phase = phase;
  pat(r.txn_generation, kGenSeed);
  r.txn_ordinal = kOrd;
  pat(r.command_id, kCmdSeed);
  r.op_seq = 5;
  pat(r.fingerprint, kFpSeed);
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
  if (phase >= kPhaseAuthorized) ev(r.slots[0], kKindAccepted, kAdmitSeed);
  if (phase >= kPhaseSelected && phase != kPhaseDoneFailed) ev(r.slots[1], kKindInstalled, kAdmitSeed);
  if (phase == kPhaseTrial || phase == kPhaseConfirmed || phase == kPhaseDoneRolledBack) pat(r.trial_boot_id, kTrialSeed);
  if (phase == kPhaseConfirmed) {
    ev(r.slots[2], kKindConfirmed, kTrialSeed);
    r.slots[2].aux8 = kOtaValid;
    r.slots[2].reset_reason = 3;
  }
  r.record_seq = seq;
  return r;
}

static Record idleR(uint32_t seq, uint32_t hw = 4) {
  Record r;
  idle(r);
  r.record_seq = seq;
  r.hw_op_seq = hw;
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

static const int kI1Seed = 31;  // baseline_id of the held I1
static Record i1A() {
  Record r = idleR(0, 4);
  pat(r.baseline_id, kI1Seed);
  return i1Of(r);
}
static Record i1B() {
  Record r = idleR(0, 7);
  pat(r.baseline_id, 30);
  return i1Of(r);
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

static void putLe32(Bytes& b, size_t at, uint32_t v) {
  for (int i = 0; i < 4; ++i) b[at + i] = static_cast<uint8_t>(v >> (8 * i));
}

static Bytes future() {
  Bytes b = enc(idleR(5));
  b[4] = 2;
  putLe32(b, kRecordSize - 4, crc32(b.data(), kRecordSize - 4));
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

// ---- fake store and journals ------------------------------------------------

static int keyIndex(const char* key) {
  if (std::strcmp(key, kKeyA) == 0) return 0;
  if (std::strcmp(key, kKeyB) == 0) return 1;
  return -1;
}

struct FakeStore : JournalStore {
  bool present[2] = {false, false};
  Bytes val[2];
  bool readErr[2] = {false, false};
  int writes = 0;

  virtual ~FakeStore() {}
  void put(int i, const Bytes& v) {
    present[i] = true;
    val[i] = v;
  }
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    const int i = keyIndex(key);
    if (i < 0) return ReadStatus::NotFound;
    std::memset(buf, 0xEE, cap);
    if (readErr[i]) return ReadStatus::Error;
    if (!present[i]) return ReadStatus::NotFound;
    if (val[i].size() > cap) return ReadStatus::Error;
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

struct JCase {
  const char* name;
  void (*fill)(FakeStore&);
  JournalState state;  // expected under good evidence (§7.4)
};

static void fIdle(FakeStore& s) { s.put(0, enc(idleR(1))); s.put(1, enc(idleR(2))); }
static void fAbsent(FakeStore&) {}
static void fCorrupt(FakeStore& s) { s.put(0, kBad); s.put(1, kBad); }
static void fConflict(FakeStore& s) { s.put(0, enc(idleR(2, 4))); s.put(1, enc(idleR(2, 5))); }
static void fInconsistent(FakeStore& s) { s.put(0, invalid1(6, 3)); s.put(1, enc(idleR(2))); }
static void fTwoI1(FakeStore& s) { s.put(0, enc(i1A())); s.put(1, enc(i1B())); }
static void fReadError(FakeStore& s) { s.put(1, enc(idleR(2))); s.readErr[0] = true; }
static void fUnreadable(FakeStore& s) { s.put(0, future()); s.put(1, enc(idleR(2))); }
static void fDegradedIdle(FakeStore& s) { s.put(0, enc(idleR(2))); }
static void fDegradedTxn(FakeStore& s) { s.put(0, enc(valid(kPhaseAuthorized, 2))); }
static void fDegradedUnres(FakeStore& s) {
  s.put(0, enc(unresolvedOf(valid(kPhaseAuthorized, 2), kUnresJournalDegraded)));
}
static void fInit(FakeStore& s) {
  Record old = idleR(5);
  pat(old.baseline_id, 40);
  s.put(0, enc(i1A()));
  s.put(1, enc(old));
}
static void fAdmit(FakeStore& s) { s.put(0, enc(idleR(1))); s.put(1, enc(valid(kPhaseAdmitRequested, 2))); }
static void fAuthorized(FakeStore& s) { s.put(0, enc(idleR(1))); s.put(1, enc(valid(kPhaseAuthorized, 2))); }
static void fTrial(FakeStore& s) { s.put(0, enc(idleR(1))); s.put(1, enc(valid(kPhaseTrial, 2))); }
static void fConfirmed(FakeStore& s) { s.put(0, enc(idleR(1))); s.put(1, enc(valid(kPhaseConfirmed, 2))); }
static void fUnresolved(FakeStore& s) {
  s.put(0, enc(idleR(1)));
  s.put(1, enc(unresolvedOf(valid(kPhaseAuthorized, 2), kUnresSwitchAmbiguous)));
}
static void fProto(FakeStore& s) {
  Record r = idleR(2);
  r.life_flags = kLifeProtocolError;
  s.put(0, enc(idleR(1)));
  s.put(1, enc(r));
}
static void fExhausted(FakeStore& s) { s.put(0, enc(idleR(0xFFFFFFE1u))); s.put(1, enc(idleR(0xFFFFFFE2u))); }
static void fence(FakeStore& s, uint16_t flag) {
  Record r = idleR(2);
  r.life_flags = flag;
  pat(r.fence_generation, 70);
  r.fence_ordinal = 2;
  s.put(0, enc(idleR(1)));
  s.put(1, enc(r));
}
static void fFenceReg(FakeStore& s) { fence(s, kLifeFenceRegression); }
static void fFenceCon(FakeStore& s) { fence(s, kLifeFenceConflict); }
// Last baseline measured ota_1 (for the otadata seq boundary on slot 1).
static void fIdleSlot1(FakeStore& s) {
  Record a = idleR(1), b = idleR(2);
  a.last_running_slot = 1;
  b.last_running_slot = 1;
  s.put(0, enc(a));
  s.put(1, enc(b));
}

static const JCase kJournals[] = {
    {"idle", fIdle, JournalState::Idle},
    {"absent", fAbsent, JournalState::Absent},
    {"corrupt", fCorrupt, JournalState::Corrupt},
    {"conflict", fConflict, JournalState::Conflict},
    {"inconsistent", fInconsistent, JournalState::Inconsistent},
    {"two_i1", fTwoI1, JournalState::Inconsistent},
    {"read_error", fReadError, JournalState::ReadError},
    {"unreadable", fUnreadable, JournalState::Unreadable},
    {"degraded_idle", fDegradedIdle, JournalState::Degraded},
    {"degraded_txn", fDegradedTxn, JournalState::Degraded},
    {"degraded_unres", fDegradedUnres, JournalState::Degraded},
    {"initializing", fInit, JournalState::Initializing},
    {"admit_requested", fAdmit, JournalState::Active},
    {"authorized", fAuthorized, JournalState::Active},
    {"trial", fTrial, JournalState::Active},
    {"confirmed", fConfirmed, JournalState::Active},
    {"unresolved", fUnresolved, JournalState::Unresolved},
    {"protocol_error", fProto, JournalState::ProtocolError},
    {"exhausted", fExhausted, JournalState::Exhausted},
    {"fence_regressed", fFenceReg, JournalState::Idle},
    {"fence_conflict", fFenceCon, JournalState::Idle},
};

static JournalPtr load(void (*fill)(FakeStore&)) {
  FakeStore s;
  fill(s);
  JournalPtr j(new Journal());
  loadJournal(s, j.get());
  return j;
}

static JournalPtr loadNamed(const char* name) {
  for (size_t i = 0; i < sizeof kJournals / sizeof kJournals[0]; ++i) {
    if (std::strcmp(kJournals[i].name, name) == 0) return load(kJournals[i].fill);
  }
  std::printf("SETUP: no journal %s\n", name);
  std::exit(2);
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
    {1, 0x4743989Au},          {2, 0x55F63774u},          {3, 0xED4A5011u},          {4, 0x709D68A8u},
    {5, 0xC8210FCDu},          {0xFFFFFFEFu, 0x715D8883u}, {0xFFFFFFF0u, 0x7927CF4Au}, {0xFFFFFFF1u, 0xC19BA82Fu},
    {0xFFFFFFF2u, 0xD32E07C1u}, {0, 0xFFFFFFFFu},
};
static uint32_t crcOf(uint32_t seq) {
  for (size_t i = 0; i < sizeof kCrc / sizeof kCrc[0]; ++i) {
    if (kCrc[i].seq == seq) return kCrc[i].crc;
  }
  std::printf("SETUP: no crc for %u\n", seq);
  std::exit(2);
}

// esp_ota_img_states_t raw values.
static const uint32_t kRawNew = 0, kRawPending = 1, kRawValid = 2, kRawInvalid = 3, kRawAborted = 4,
                      kRawUndefined = 0xFFFFFFFFu;

static const uint32_t kSlotSize = 0x140000;  // partitions.csv app0 / app1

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

static const uint32_t kArtSize = 1084704;

static OtaRequest goodOta() {
  OtaRequest r;
  std::memset(&r, 0, sizeof r);
  pat(r.command_id, 60);
  pat(r.node_generation, kGenSeed);
  r.op_seq = 5;
  pat(r.fingerprint, 61);
  pat(r.artifact_sha256, 62);
  r.size = kArtSize;
  std::strcpy(r.firmware_target, "esp32");
  pat(r.url_artifact, 62);
  return r;
}

static BaselineRequest goodBaseline(JournalState from, BaselineKind kind) {
  BaselineRequest b;
  std::memset(&b, 0, sizeof b);
  const Session s = goodSession();
  std::memcpy(b.node_id, s.conn.node_id, 3);
  std::memcpy(b.boot_id, s.conn.boot_id, 16);
  b.conn_seq = s.conn.conn_seq;
  std::memcpy(b.session_nonce, s.conn.session_nonce, 16);
  b.grant_rev = 12;
  pat(b.baseline_id, 80);
  b.kind = kind;
  pat(b.node_generation, kGenSeed);
  b.generation_ordinal = kOrd;
  b.op_seq_floor = 4;
  b.expect_journal = from;
  b.expect_slot = kRunningOta0;
  pat(b.expect_app_sha256, kRunSeed);
  b.expect_image_len = kRunLen;
  return b;
}

// ---- calls with purity checks -----------------------------------------------

template <typename T>
static bool same(const T& a, const T& b) {
  return std::memcmp(&a, &b, sizeof(T)) == 0;
}

static void checkShape(const Authorization& a, const std::string& id) {
  const bool write = a.action == Action::AdmitT01 || a.action == Action::BaselineI1 || a.action == Action::CompleteI2;
  check(authorizesWrite(a) == write, id, "authorizesWrite");
  const bool none = write || a.action == Action::Replay || a.action == Action::AlreadyCurrent;
  check((a.reason == Refusal::None) == none, id, "reason None iff not refused");
  check((refusalToken(a.reason) != nullptr) == (a.action == Action::Reject), id, "wire token iff Reject");
}

static Authorization callOta(const Journal& j, const NodeEvidence& e, const Session& s, const OtaRequest& r,
                             const std::string& id) {
  JournalPtr j0(new Journal());
  std::memcpy(j0.get(), &j, sizeof j);
  const NodeEvidence e0 = e;
  const Session s0 = s;
  const OtaRequest r0 = r;
  const Authorization a = authorizeOta(j, e, s, r);
  check(std::memcmp(j0.get(), &j, sizeof j) == 0 && same(e0, e) && same(s0, s) && same(r0, r), id,
        "inputs unchanged");
  checkShape(a, id);
  // The dispatcher's step 3 relies on this: Ignore means step 2 (or a
  // common refusal before it) did not hold; nothing after step 2 ignores.
  check(a.action != Action::Ignore || a.reason == Refusal::Invariant || a.reason == Refusal::Blocked ||
            a.reason == Refusal::NotGranted,
        id, "Ignore only before step 3");
  return a;
}

static Authorization callBsl(const Journal& j, const NodeEvidence& e, const Session& s, const BaselineRequest& b,
                             const std::string& id) {
  JournalPtr j0(new Journal());
  std::memcpy(j0.get(), &j, sizeof j);
  const NodeEvidence e0 = e;
  const Session s0 = s;
  const BaselineRequest b0 = b;
  const Authorization a = authorizeBaseline(j, e, s, b);
  check(std::memcmp(j0.get(), &j, sizeof j) == 0 && same(e0, e) && same(s0, s) && same(b0, b), id,
        "inputs unchanged");
  checkShape(a, id);
  check(a.action == Action::Ignore || a.action == Action::BaselineI1 || a.action == Action::CompleteI2, id,
        "a baseline is never answered");
  return a;
}

static Authorization callI2(const Journal& j, const std::string& id) {
  JournalPtr j0(new Journal());
  std::memcpy(j0.get(), &j, sizeof j);
  const Authorization a = authorizeLocalI2(j);
  check(std::memcmp(j0.get(), &j, sizeof j) == 0, id, "journal unchanged");
  checkShape(a, id);
  return a;
}

static void expect(const Authorization& a, Action act, Refusal why, const std::string& id) {
  check(a.action == act && a.reason == why, id,
        std::string("got ") + actionName(a.action) + "/" + refusalName(a.reason) + ", want " + actionName(act) + "/" +
            refusalName(why));
}

// ---- 1. otadata entries -----------------------------------------------------

static void testOtadata() {
  uint8_t raw[32];
  for (size_t i = 0; i < sizeof kCrc / sizeof kCrc[0]; ++i) {
    if (kCrc[i].seq == 0) continue;
    putEntry(raw, kCrc[i].seq, kRawValid, kCrc[i].crc);
    const OtadataEntry e = decodeOtadataEntry(raw);
    check(e.intact && !e.blank && e.seq == kCrc[i].seq && e.state == kOtaValid, "otadata/crc_" + std::to_string(i),
          "intact");
    putEntry(raw, kCrc[i].seq, kRawValid, kCrc[i].crc ^ 1u);
    const OtadataEntry bad = decodeOtadataEntry(raw);
    check(!bad.intact && bad.seq == 0 && bad.state == 0, "otadata/crc_wrong_" + std::to_string(i), "not intact");
  }
  std::memset(raw, 0xFF, 32);
  OtadataEntry e = decodeOtadataEntry(raw);
  check(e.blank && !e.intact && e.seq == 0 && e.state == 0, "otadata/blank", "blank, not intact");
  // seq 0xFFFFFFFF is never intact, even with its correct CRC (0x2144DF1C).
  putEntry(raw, 0xFFFFFFFFu, kRawValid, 0x2144DF1Cu);
  check(!decodeOtadataEntry(raw).intact, "otadata/seq_ffffffff", "not intact");
  putEntry(raw, 0xFFFFFFFFu, kRawValid, 0);
  check(!decodeOtadataEntry(raw).intact, "otadata/seq_ffffffff_crc0", "not intact");
  putEntry(raw, 1, kRawValid, crcOf(1));
  raw[5] = 0;  // the label is not covered by the CRC
  check(decodeOtadataEntry(raw).intact && !decodeOtadataEntry(raw).blank, "otadata/label", "intact, not blank");

  struct St {
    uint32_t raw;
    uint8_t code;
  } st[] = {{kRawNew, kOtaNew},         {kRawPending, kOtaPendingVerify}, {kRawValid, kOtaValid},
            {kRawInvalid, kOtaInvalid}, {kRawAborted, kOtaAborted},       {kRawUndefined, kOtaUndefined},
            {5, kOtaOther},             {0x100, kOtaOther}};
  for (size_t i = 0; i < sizeof st / sizeof st[0]; ++i) {
    putEntry(raw, 2, st[i].raw, crcOf(2));
    check(decodeOtadataEntry(raw).state == st[i].code, "otadata/state_" + std::to_string(i), "state code");
  }

  struct Act {
    const char* name;
    uint32_t s0, st0, s1, st1;
    bool blank0, blank1, badCrc0, read;
    bool present;
    uint8_t sector, slot;
    uint32_t seq;
  } acts[] = {
      {"only0", 1, kRawValid, 0, 0, false, true, false, true, true, 0, kRunningOta0, 1},
      {"only1", 0, 0, 2, kRawValid, true, false, false, true, true, 1, kRunningOta1, 2},
      {"higher1", 1, kRawValid, 2, kRawNew, false, false, false, true, true, 1, kRunningOta1, 2},
      {"higher0", 3, kRawValid, 2, kRawValid, false, false, false, true, true, 0, kRunningOta0, 3},
      {"tie_sector0", 2, kRawValid, 2, kRawPending, false, false, false, true, true, 0, kRunningOta1, 2},
      {"aborted_skipped", 1, kRawValid, 2, kRawAborted, false, false, false, true, true, 0, kRunningOta0, 1},
      {"invalid_skipped", 3, kRawInvalid, 2, kRawValid, false, false, false, true, true, 1, kRunningOta1, 2},
      {"bad_crc_skipped", 3, kRawValid, 2, kRawValid, false, false, true, true, true, 1, kRunningOta1, 2},
      {"none_selectable", 1, kRawAborted, 2, kRawInvalid, false, false, false, true, false, 0, kRunningSlotUnknown, 0},
      {"both_blank", 0, 0, 0, 0, true, true, false, true, false, 0, kRunningSlotUnknown, 0},
      {"read_failed", 1, kRawValid, 0, 0, false, true, false, false, false, 0, kRunningSlotUnknown, 0},
      {"seq0", 0, kRawValid, 0, 0, false, true, false, true, true, 0, kRunningOta1, 0},  // IDF: (0 - 1) % 2
      {"seq_fff0", 0xFFFFFFF0u, kRawValid, 0, 0, false, true, false, true, true, 0, kRunningOta1, 0xFFFFFFF0u},
      {"seq_fff1", 0xFFFFFFF1u, kRawValid, 0, 0, false, true, false, true, true, 0, kRunningOta0, 0xFFFFFFF1u},
  };
  for (size_t i = 0; i < sizeof acts / sizeof acts[0]; ++i) {
    const Act& t = acts[i];
    OtadataEvidence o;
    std::memset(&o, 0, sizeof o);
    o.read_ok = t.read;
    if (t.blank0) std::memset(o.entry[0], 0xFF, 32);
    else putEntry(o.entry[0], t.s0, t.st0, crcOf(t.s0) ^ (t.badCrc0 ? 1u : 0u));
    if (t.blank1) std::memset(o.entry[1], 0xFF, 32);
    else putEntry(o.entry[1], t.s1, t.st1, crcOf(t.s1));
    const OtadataActive a = activeOtadata(o);
    const std::string id = std::string("otadata/active_") + t.name;
    check(a.present == t.present, id, "present");
    check(a.slot == t.slot, id, "slot");
    if (t.present) check(a.sector == t.sector && a.seq == t.seq, id, "sector / seq");
  }
}

// ---- 2. ota admission -------------------------------------------------------

struct OtaMiss {
  const char* name;
  void (*mut)(NodeEvidence&, Session&, OtaRequest&);
  Action act;
  Refusal why;
};

#define M(body) [](NodeEvidence & e, Session & s, OtaRequest & r) { (void)e; (void)s; (void)r; body; }

static const OtaMiss kOtaMisses[] = {
    // the authorized fixture and harmless variants
    {"good", M({}), Action::AdmitT01, Refusal::None},
    {"executor_ready", M(e.platform.executor = Executor::Ready), Action::AdmitT01, Refusal::None},
    {"op_seq_far", M(r.op_seq = 2147483647u), Action::AdmitT01, Refusal::None},
    {"size_equal_slot", M(r.size = kSlotSize), Action::AdmitT01, Refusal::None},
    {"nvs_230", M(e.platform.nvs_free_entries = 230), Action::AdmitT01, Refusal::None},
    {"same_sha_other_len", M(pat(r.artifact_sha256, kRunSeed); pat(r.url_artifact, kRunSeed)), Action::AdmitT01,
     Refusal::None},
    {"seq_fffffff_ef", M(putEntry(e.otadata.entry[0], 0xFFFFFFEFu, kRawValid, crcOf(0xFFFFFFEFu))), Action::AdmitT01,
     Refusal::None},
    {"active_sector1", M(putEntry(e.otadata.entry[0], 1, kRawAborted, crcOf(1));
                         putEntry(e.otadata.entry[1], 3, kRawValid, crcOf(3))),
     Action::AdmitT01, Refusal::None},
    // step 2: ignored
    {"no_grant", M(s.grant.applied = false), Action::Ignore, Refusal::NotGranted},
    {"grant_old_conn", M(s.grant.conn_seq = 1), Action::Ignore, Refusal::NotGranted},
    {"grant_other_nonce", M(s.grant.session_nonce[0] ^= 1), Action::Ignore, Refusal::NotGranted},
    {"grant_other_boot", M(s.grant.boot_id[15] ^= 1), Action::Ignore, Refusal::NotGranted},
    {"conn_reconnected", M(s.conn.conn_seq = 3; pat(s.conn.session_nonce, 52)), Action::Ignore, Refusal::NotGranted},
    {"reg_removed", M(s.grant.registration = Registration::Removed), Action::Ignore, Refusal::NotGranted},
    {"reg_unknown", M(s.grant.registration = Registration::Unknown), Action::Ignore, Refusal::NotGranted},
    {"reg_recovery", M(s.grant.registration = Registration::RecoveryPending), Action::Ignore, Refusal::NotGranted},
    {"auth_regressed", M(s.grant.authority = Authority::FencedRegressed), Action::Ignore, Refusal::NotGranted},
    {"auth_conflict", M(s.grant.authority = Authority::FencedConflict), Action::Ignore, Refusal::NotGranted},
    {"auth_quarantined", M(s.grant.authority = Authority::Quarantined), Action::Ignore, Refusal::NotGranted},
    {"ota_v_absent", M(s.grant.ota_v = 0), Action::Ignore, Refusal::NotGranted},
    {"ota_v_2", M(s.grant.ota_v = 2), Action::Ignore, Refusal::NotGranted},
    {"grant_higher_ordinal", M(s.grant.ordinal = kOrd + 1; pat(s.grant.generation, 9)), Action::Ignore,
     Refusal::NotGranted},
    {"grant_higher_ordinal_same_gen", M(s.grant.ordinal = kOrd + 1), Action::Ignore, Refusal::NotGranted},
    {"grant_lower_ordinal", M(s.grant.ordinal = kOrd - 1), Action::Ignore, Refusal::NotGranted},
    {"grant_conflict_gen", M(pat(s.grant.generation, 9)), Action::Ignore, Refusal::NotGranted},
    {"ota_other_gen", M(pat(r.node_generation, 9)), Action::Ignore, Refusal::NotGranted},
    {"ota_grant_gen_not_assoc", M(pat(r.node_generation, 9); pat(s.grant.generation, 9); s.grant.ordinal = kOrd + 1),
     Action::Ignore, Refusal::NotGranted},
    // step 5
    {"op_seq_equal_mark", M(r.op_seq = 4), Action::Reject, Refusal::StaleOperation},
    {"op_seq_below_mark", M(r.op_seq = 1), Action::Reject, Refusal::StaleOperation},
    // step 6 (C-4 and D5)
    {"slot_unknown", M(e.running.slot = kRunningSlotUnknown), Action::Reject, Refusal::JournalNotReady},
    {"slot_2", M(e.running.slot = 2), Action::Reject, Refusal::JournalNotReady},
    {"slot_unknown_identity_unknown", M(e.running.slot = kRunningSlotUnknown; e.running.identity_known = false),
     Action::Reject, Refusal::JournalNotReady},
    {"slot_mismatch", M(e.running.slot = kRunningOta1), Action::Reject, Refusal::JournalNotReady},
    {"identity_mismatch", M(e.running.sha256[0] ^= 1), Action::Reject, Refusal::JournalNotReady},
    {"len_mismatch", M(e.running.len += 1), Action::Reject, Refusal::JournalNotReady},
    {"pending_verify", M(e.running.img_state = kOtaPendingVerify), Action::Reject, Refusal::JournalNotReady},
    {"img_error", M(e.running.img_state = kImgError), Action::Reject, Refusal::JournalNotReady},
    {"img_no_entry", M(e.running.img_state = kImgNoEntry), Action::Reject, Refusal::JournalNotReady},
    // step 7
    {"target_other", M(std::strcpy(r.firmware_target, "esp32s3")), Action::Reject, Refusal::TargetMismatch},
    {"target_prefix", M(std::strcpy(r.firmware_target, "esp3")), Action::Reject, Refusal::TargetMismatch},
    {"target_unterminated", M(std::memset(r.firmware_target, 'e', sizeof r.firmware_target)), Action::Reject,
     Refusal::TargetMismatch},
    {"build_target_null", M(e.platform.firmware_target = nullptr), Action::Reject, Refusal::TargetMismatch},
    {"size_slot_plus_1", M(r.size = kSlotSize + 1), Action::Reject, Refusal::ImageTooLarge},
    {"slot_size_unknown", M(e.platform.inactive_slot_size = 0), Action::Reject, Refusal::ImageTooLarge},
    {"url_other_artifact", M(r.url_artifact[31] ^= 1), Action::Reject, Refusal::UrlInvalid},
    {"executor_absent", M(e.platform.executor = Executor::Absent), Action::Reject, Refusal::ExecutorAbsent},
    // step 8
    {"already_current", M(pat(r.artifact_sha256, kRunSeed); pat(r.url_artifact, kRunSeed); r.size = kRunLen),
     Action::AlreadyCurrent, Refusal::None},
    // step 9
    {"nvs_229", M(e.platform.nvs_free_entries = 229), Action::Reject, Refusal::StorageInsufficient},
    {"nvs_stats_failed", M(e.platform.nvs_free_entries = 0), Action::Reject, Refusal::StorageInsufficient},
    {"rng_not_rf", M(e.platform.rng = Rng::NotRfBacked), Action::Reject, Refusal::RngUnavailable},
    {"identity_unknown", M(e.running.identity_known = false), Action::Reject, Refusal::IdentityUnavailable},
    {"identity_unknown_matching_artifact",
     M(e.running.identity_known = false; pat(r.artifact_sha256, kRunSeed); pat(r.url_artifact, kRunSeed);
       r.size = kRunLen),
     Action::Reject, Refusal::IdentityUnavailable},
    {"otadata_read_failed", M(e.otadata.read_ok = false), Action::Reject, Refusal::OtadataPrecondition},
    {"otadata_blank", M(std::memset(e.otadata.entry[0], 0xFF, 32)), Action::Reject, Refusal::OtadataPrecondition},
    {"otadata_bad_crc", M(e.otadata.entry[0][28] ^= 1), Action::Reject, Refusal::OtadataPrecondition},
    {"otadata_other_slot", M(putEntry(e.otadata.entry[0], 2, kRawValid, crcOf(2))), Action::Reject,
     Refusal::OtadataPrecondition},
    {"otadata_pending", M(putEntry(e.otadata.entry[0], 1, kRawPending, crcOf(1))), Action::Reject,
     Refusal::OtadataPrecondition},
    {"otadata_new", M(putEntry(e.otadata.entry[0], 1, kRawNew, crcOf(1))), Action::Reject,
     Refusal::OtadataPrecondition},
    {"otadata_undefined", M(putEntry(e.otadata.entry[0], 1, kRawUndefined, crcOf(1))), Action::Reject,
     Refusal::OtadataPrecondition},
    {"otadata_aborted", M(putEntry(e.otadata.entry[0], 1, kRawAborted, crcOf(1))), Action::Reject,
     Refusal::OtadataPrecondition},
    {"otadata_newer_other_slot", M(putEntry(e.otadata.entry[1], 2, kRawValid, crcOf(2))), Action::Reject,
     Refusal::OtadataPrecondition},
    {"otadata_seq_fff1", M(putEntry(e.otadata.entry[0], 0xFFFFFFF1u, kRawValid, crcOf(0xFFFFFFF1u))), Action::Reject,
     Refusal::OtadataPrecondition},
    // seq 0 selects ota_1; the fixture runs ota_0
    {"otadata_seq0_other_slot", M(putEntry(e.otadata.entry[0], 0, kRawValid, crcOf(0))), Action::Reject,
     Refusal::OtadataPrecondition},
    // precedence between steps
    {"stale_and_not_ready", M(r.op_seq = 4; e.running.slot = kRunningSlotUnknown), Action::Reject,
     Refusal::StaleOperation},
    {"not_ready_and_target", M(e.running.slot = kRunningOta1; std::strcpy(r.firmware_target, "x")), Action::Reject,
     Refusal::JournalNotReady},
    {"target_and_size", M(std::strcpy(r.firmware_target, "x"); r.size = kSlotSize + 1), Action::Reject,
     Refusal::TargetMismatch},
    {"size_and_url", M(r.size = kSlotSize + 1; r.url_artifact[0] ^= 1), Action::Reject, Refusal::ImageTooLarge},
    {"url_and_executor", M(r.url_artifact[0] ^= 1; e.platform.executor = Executor::Absent), Action::Reject,
     Refusal::UrlInvalid},
    {"executor_and_current",
     M(e.platform.executor = Executor::Absent; pat(r.artifact_sha256, kRunSeed); pat(r.url_artifact, kRunSeed);
       r.size = kRunLen),
     Action::Reject, Refusal::ExecutorAbsent},
    {"current_and_storage",
     M(pat(r.artifact_sha256, kRunSeed); pat(r.url_artifact, kRunSeed); r.size = kRunLen;
       e.platform.nvs_free_entries = 0),
     Action::AlreadyCurrent, Refusal::None},
    {"storage_and_rng", M(e.platform.nvs_free_entries = 0; e.platform.rng = Rng::NotRfBacked), Action::Reject,
     Refusal::StorageInsufficient},
    {"rng_and_identity", M(e.platform.rng = Rng::NotRfBacked; e.running.identity_known = false), Action::Reject,
     Refusal::RngUnavailable},
    {"identity_and_otadata", M(e.running.identity_known = false; e.otadata.read_ok = false), Action::Reject,
     Refusal::IdentityUnavailable},
    {"not_granted_and_stale", M(s.grant.applied = false; r.op_seq = 1), Action::Ignore, Refusal::NotGranted},
};
#undef M

struct OtaState {
  const char* journal;
  void (*mut)(NodeEvidence&, Session&, OtaRequest&);
  Action act;
  Refusal why;
};

static void opSeq6(NodeEvidence&, Session&, OtaRequest& r) { r.op_seq = 6; }
static void noMut(NodeEvidence&, Session&, OtaRequest&) {}
static void sameTxn(NodeEvidence&, Session&, OtaRequest& r) {
  pat(r.command_id, kCmdSeed);
  pat(r.fingerprint, kFpSeed);
  r.op_seq = 5;
}
static void sameCmdOtherFp(NodeEvidence&, Session&, OtaRequest& r) {
  pat(r.command_id, kCmdSeed);
  r.op_seq = 5;
}
static void slot1(NodeEvidence& e, Session&, OtaRequest&) {
  e.running.slot = kRunningOta1;
  putEntry(e.otadata.entry[0], 0xFFFFFFF0u, kRawValid, crcOf(0xFFFFFFF0u));
}
static void slot1Fff2(NodeEvidence& e, Session&, OtaRequest&) {
  e.running.slot = kRunningOta1;
  putEntry(e.otadata.entry[0], 0xFFFFFFF2u, kRawValid, crcOf(0xFFFFFFF2u));
}
static void tombstoneCmd(NodeEvidence&, Session&, OtaRequest& r) {
  r.op_seq = 4;  // the retired op_seq (T01 raised the mark to it)
}

static const OtaState kOtaStates[] = {
    {"idle", noMut, Action::AdmitT01, Refusal::None},
    // no association (no selected record): step 2
    {"absent", noMut, Action::Ignore, Refusal::NotGranted},
    {"corrupt", noMut, Action::Ignore, Refusal::NotGranted},
    {"conflict", noMut, Action::Ignore, Refusal::NotGranted},
    {"inconsistent", noMut, Action::Ignore, Refusal::NotGranted},
    {"two_i1", noMut, Action::Ignore, Refusal::NotGranted},
    {"unreadable", noMut, Action::Ignore, Refusal::NotGranted},
    // S1 blocks the boot at load
    {"read_error", noMut, Action::Ignore, Refusal::Blocked},
    // recorded fences: step 2
    {"fence_regressed", noMut, Action::Ignore, Refusal::NotGranted},
    {"fence_conflict", noMut, Action::Ignore, Refusal::NotGranted},
    // a record, not idle: step 6
    {"degraded_idle", noMut, Action::Reject, Refusal::JournalNotReady},
    {"initializing", noMut, Action::Reject, Refusal::JournalNotReady},
    {"protocol_error", noMut, Action::Reject, Refusal::JournalNotReady},
    {"exhausted", noMut, Action::Reject, Refusal::JournalNotReady},
    {"degraded_txn", opSeq6, Action::Reject, Refusal::OtaInProgress},
    {"degraded_unres", opSeq6, Action::Reject, Refusal::OtaInProgress},
    {"admit_requested", opSeq6, Action::Reject, Refusal::OtaInProgress},
    {"authorized", opSeq6, Action::Reject, Refusal::OtaInProgress},
    {"trial", opSeq6, Action::Reject, Refusal::OtaInProgress},
    {"confirmed", opSeq6, Action::Reject, Refusal::OtaInProgress},
    {"unresolved", opSeq6, Action::Reject, Refusal::OtaInProgress},
    // a new op_seq of 5 is not above the transaction's mark
    {"admit_requested", noMut, Action::Reject, Refusal::StaleOperation},
    // step 4: the active transaction's command_id
    {"admit_requested", sameTxn, Action::Replay, Refusal::None},
    {"trial", sameTxn, Action::Replay, Refusal::None},
    {"confirmed", sameTxn, Action::Replay, Refusal::None},
    {"unresolved", sameTxn, Action::Replay, Refusal::None},
    {"admit_requested", sameCmdOtherFp, Action::Reject, Refusal::FingerprintConflict},
    {"confirmed", sameCmdOtherFp, Action::Reject, Refusal::FingerprintConflict},
    // an idle record's id is no active transaction: a reused op_seq is stale
    {"idle", tombstoneCmd, Action::Reject, Refusal::StaleOperation},
};

static void testOta() {
  for (size_t i = 0; i < sizeof kOtaMisses / sizeof kOtaMisses[0]; ++i) {
    const OtaMiss& m = kOtaMisses[i];
    JournalPtr j = loadNamed("idle");
    NodeEvidence e = goodEv();
    Session s = goodSession();
    OtaRequest r = goodOta();
    m.mut(e, s, r);
    const std::string id = std::string("ota/") + m.name;
    const Authorization a = callOta(*j, e, s, r, id);
    expect(a, m.act, m.why, id);
  }
  for (size_t i = 0; i < sizeof kOtaStates / sizeof kOtaStates[0]; ++i) {
    const OtaState& t = kOtaStates[i];
    JournalPtr j = loadNamed(t.journal);
    NodeEvidence e = goodEv();
    Session s = goodSession();
    OtaRequest r = goodOta();
    t.mut(e, s, r);
    const std::string id = std::string("ota_state/") + t.journal + "_" + std::to_string(i);
    expect(callOta(*j, e, s, r, id), t.act, t.why, id);
  }
  // The otadata seq boundary on slot 1: 0xFFFFFFF0 admits, 0xFFFFFFF2 does not.
  {
    JournalPtr j = load(fIdleSlot1);
    NodeEvidence e = goodEv();
    Session s = goodSession();
    OtaRequest r = goodOta();
    slot1(e, s, r);
    expect(callOta(*j, e, s, r, "ota/seq_fff0_slot1"), Action::AdmitT01, Refusal::None, "ota/seq_fff0_slot1");
    e = goodEv();
    slot1Fff2(e, s, r);
    expect(callOta(*j, e, s, r, "ota/seq_fff2_slot1"), Action::Reject, Refusal::OtadataPrecondition,
           "ota/seq_fff2_slot1");
  }
  // The decision reports the state it was taken on.
  {
    JournalPtr j = loadNamed("idle");
    const Authorization a = callOta(*j, goodEv(), goodSession(), goodOta(), "ota/state_reported");
    check(a.state == JournalState::Idle && a.via == Via::D6, "ota/state_reported", "idle via D6");
    NodeEvidence e = goodEv();
    e.running.slot = kRunningOta1;
    const Authorization b = callOta(*j, e, goodSession(), goodOta(), "ota/state_reported_ext");
    check(b.state == JournalState::ExternalChange && b.via == Via::D5, "ota/state_reported_ext", "external_change");
  }
}

// ---- 3. baseline acceptance -------------------------------------------------

struct BslOk {
  const char* journal;
  JournalState from;
  BaselineKind kind;
  void (*ev)(NodeEvidence&, Session&);
};

static void noEv(NodeEvidence&, Session&) {}
// external_change by a positively different identity; the baseline expects
// what is observed now.
static void otherIdentity(NodeEvidence& e, Session&) { pat(e.running.sha256, 7); }
// unresolved / degraded UNRESOLVED survivor: slot 1 (accepted) final.
static void slot0Final(NodeEvidence&, Session& s) {
  pat(s.receipts.command_id, kCmdSeed);
  s.receipts.final_mask = 1;
}

static const BslOk kBslOk[] = {
    {"absent", JournalState::Absent, BaselineKind::Automatic, noEv},
    {"degraded_idle", JournalState::Degraded, BaselineKind::Automatic, noEv},
    {"degraded_unres", JournalState::Degraded, BaselineKind::Automatic, slot0Final},
    {"unresolved", JournalState::Unresolved, BaselineKind::Automatic, slot0Final},
    {"exhausted", JournalState::Exhausted, BaselineKind::Automatic, noEv},
    {"corrupt", JournalState::Corrupt, BaselineKind::Operator, noEv},
    {"conflict", JournalState::Conflict, BaselineKind::Operator, noEv},
    {"inconsistent", JournalState::Inconsistent, BaselineKind::Operator, noEv},
    {"protocol_error", JournalState::ProtocolError, BaselineKind::Operator, noEv},
};

static BaselineRequest baselineFor(const NodeEvidence& e, JournalState from, BaselineKind kind) {
  BaselineRequest b = goodBaseline(from, kind);
  std::memcpy(b.expect_app_sha256, e.running.sha256, 32);
  return b;
}

static void testBaselineStates() {
  for (size_t i = 0; i < sizeof kBslOk / sizeof kBslOk[0]; ++i) {
    const BslOk& t = kBslOk[i];
    JournalPtr j = loadNamed(t.journal);
    NodeEvidence e = goodEv();
    Session s = goodSession();
    t.ev(e, s);
    const std::string id = std::string("bsl_state/") + t.journal;
    const BaselineRequest b = baselineFor(e, t.from, t.kind);
    const Authorization a = callBsl(*j, e, s, b, id);
    expect(a, Action::BaselineI1, Refusal::None, id);
    check(a.state == t.from, id, "state");
    // Near miss: the other kind.
    BaselineRequest k = b;
    k.kind = t.kind == BaselineKind::Automatic ? BaselineKind::Operator : BaselineKind::Automatic;
    expect(callBsl(*j, e, s, k, id + "_other_kind"), Action::Ignore, Refusal::KindMismatch, id + "_other_kind");
    // Near miss: another expected state.
    BaselineRequest x = b;
    x.expect_journal = t.from == JournalState::Absent ? JournalState::Corrupt : JournalState::Absent;
    expect(callBsl(*j, e, s, x, id + "_other_from"), Action::Ignore, Refusal::JournalMismatch, id + "_other_from");
    // Near miss: unknown identity (C-4).
    NodeEvidence u = e;
    u.running.identity_known = false;
    const JournalState su = deriveState(*j, u.running).state;
    expect(callBsl(*j, u, s, b, id + "_identity_unknown"), Action::Ignore, Refusal::RunningUnavailable,
           id + "_identity_unknown");
    check(su == t.from, id + "_identity_unknown", "selection states ignore running evidence");
  }
  // external_change (positive identity difference): automatic.
  {
    JournalPtr j = loadNamed("idle");
    NodeEvidence e = goodEv();
    Session s = goodSession();
    otherIdentity(e, s);
    const BaselineRequest b = baselineFor(e, JournalState::ExternalChange, BaselineKind::Automatic);
    expect(callBsl(*j, e, s, b, "bsl_state/external_change"), Action::BaselineI1, Refusal::None,
           "bsl_state/external_change");
    BaselineRequest k = b;
    k.kind = BaselineKind::Operator;
    expect(callBsl(*j, e, s, k, "bsl_state/external_change_operator"), Action::Ignore, Refusal::KindMismatch,
           "bsl_state/external_change_operator");
    // Positive slot difference: the baseline expects ota_1, observed.
    NodeEvidence e1 = goodEv();
    e1.running.slot = kRunningOta1;
    putEntry(e1.otadata.entry[0], 1, kRawValid, crcOf(1));
    putEntry(e1.otadata.entry[1], 2, kRawValid, crcOf(2));
    BaselineRequest b1 = baselineFor(e1, JournalState::ExternalChange, BaselineKind::Automatic);
    b1.expect_slot = kRunningOta1;
    expect(callBsl(*j, e1, s, b1, "bsl_state/external_change_slot1"), Action::BaselineI1, Refusal::None,
           "bsl_state/external_change_slot1");
    // The same positive slot difference with the identity unavailable.
    NodeEvidence e2 = e1;
    e2.running.identity_known = false;
    expect(callBsl(*j, e2, s, b1, "bsl_state/external_change_slot1_identity_unknown"), Action::Ignore,
           Refusal::RunningUnavailable, "bsl_state/external_change_slot1_identity_unknown");
    // Positive identity difference with the slot unavailable.
    NodeEvidence e3 = e;
    e3.running.slot = kRunningSlotUnknown;
    expect(callBsl(*j, e3, s, b, "bsl_state/external_change_slot_unknown"), Action::Ignore,
           Refusal::RunningUnavailable, "bsl_state/external_change_slot_unknown");
    // Positive img_state difference (pending_verify): external_change, never
    // a baseline, and no confirmation path exists here.
    NodeEvidence e4 = goodEv();
    e4.running.img_state = kOtaPendingVerify;
    const Authorization p = callBsl(*j, e4, s, baselineFor(e4, JournalState::ExternalChange, BaselineKind::Automatic),
                                    "bsl_state/pending_verify");
    expect(p, Action::Ignore, Refusal::ImageNotValid, "bsl_state/pending_verify");
    check(p.state == JournalState::ExternalChange, "bsl_state/pending_verify", "external_change");
    NodeEvidence e5 = goodEv();
    e5.running.img_state = kImgError;
    expect(callBsl(*j, e5, s, baselineFor(e5, JournalState::ExternalChange, BaselineKind::Automatic),
                   "bsl_state/img_error"),
           Action::Ignore, Refusal::ImageNotValid, "bsl_state/img_error");
    NodeEvidence e6 = goodEv();
    e6.running.img_state = kImgNoEntry;
    expect(callBsl(*j, e6, s, baselineFor(e6, JournalState::ExternalChange, BaselineKind::Automatic),
                   "bsl_state/img_no_entry"),
           Action::Ignore, Refusal::ImageNotValid, "bsl_state/img_no_entry");
  }
  // States no baseline leaves.
  struct No {
    const char* journal;
    JournalState from;
    BaselineKind kind;
    Refusal why;
  } no[] = {
      {"idle", JournalState::Idle, BaselineKind::Automatic, Refusal::NotBaselineState},
      {"idle", JournalState::ExternalChange, BaselineKind::Automatic, Refusal::JournalMismatch},
      {"admit_requested", JournalState::Active, BaselineKind::Automatic, Refusal::NotBaselineState},
      {"confirmed", JournalState::Active, BaselineKind::Operator, Refusal::NotBaselineState},
      {"degraded_txn", JournalState::Degraded, BaselineKind::Automatic, Refusal::NotBaselineState},
      {"unreadable", JournalState::Unreadable, BaselineKind::Operator, Refusal::NotBaselineState},
      {"unreadable", JournalState::Corrupt, BaselineKind::Operator, Refusal::JournalMismatch},
      {"read_error", JournalState::ReadError, BaselineKind::Operator, Refusal::Blocked},
      {"two_i1", JournalState::Inconsistent, BaselineKind::Operator, Refusal::UsbOnly},
      {"two_i1", JournalState::Inconsistent, BaselineKind::Automatic, Refusal::UsbOnly},
      {"initializing", JournalState::Initializing, BaselineKind::Automatic, Refusal::NotBaselineState},
      {"initializing", JournalState::Absent, BaselineKind::Automatic, Refusal::JournalMismatch},
      {"fence_regressed", JournalState::Idle, BaselineKind::Operator, Refusal::NotBaselineState},
  };
  for (size_t i = 0; i < sizeof no / sizeof no[0]; ++i) {
    JournalPtr j = loadNamed(no[i].journal);
    const NodeEvidence e = goodEv();
    const Session s = goodSession();
    const std::string id = std::string("bsl_no/") + no[i].journal + "_" + std::to_string(i);
    expect(callBsl(*j, e, s, baselineFor(e, no[i].from, no[i].kind), id), Action::Ignore, no[i].why, id);
  }
  // C-4: unknown-only evidence leaves the record idle; no baseline from it.
  {
    JournalPtr j = loadNamed("idle");
    NodeEvidence e = goodEv();
    e.running.identity_known = false;
    const Session s = goodSession();
    expect(callBsl(*j, e, s, baselineFor(e, JournalState::ExternalChange, BaselineKind::Automatic), "c4/identity"),
           Action::Ignore, Refusal::JournalMismatch, "c4/identity");
    expect(callBsl(*j, e, s, baselineFor(e, JournalState::Idle, BaselineKind::Automatic), "c4/identity_idle"),
           Action::Ignore, Refusal::NotBaselineState, "c4/identity_idle");
    NodeEvidence f = goodEv();
    f.running.slot = kRunningSlotUnknown;
    expect(callBsl(*j, f, s, baselineFor(f, JournalState::ExternalChange, BaselineKind::Automatic), "c4/slot"),
           Action::Ignore, Refusal::JournalMismatch, "c4/slot");
  }
}

struct BslMiss {
  const char* name;
  void (*mut)(NodeEvidence&, Session&, BaselineRequest&);
  Refusal why;
};

#define B(body) [](NodeEvidence & e, Session & s, BaselineRequest & b) { (void)e; (void)s; (void)b; body; }

// Near misses on the authorized `absent` automatic baseline, plus the
// association clauses on `external_change` (a selected record) below.
static const BslMiss kBslMisses[] = {
    {"session_nonce", B(b.session_nonce[0] ^= 1), Refusal::SessionMismatch},
    {"session_conn_seq", B(b.conn_seq = 1), Refusal::SessionMismatch},
    {"session_boot", B(b.boot_id[3] ^= 1), Refusal::SessionMismatch},
    {"session_node", B(b.node_id[2] ^= 1), Refusal::SessionMismatch},
    {"reconnected", B(s.conn.conn_seq = 3), Refusal::SessionMismatch},
    {"no_grant", B(s.grant.applied = false), Refusal::GrantMismatch},
    {"grant_rev_stale", B(b.grant_rev = 11), Refusal::GrantMismatch},
    {"grant_rev_ahead", B(b.grant_rev = 13), Refusal::GrantMismatch},
    {"grant_other_conn", B(s.grant.conn_seq = 1), Refusal::GrantMismatch},
    {"grant_other_nonce", B(s.grant.session_nonce[2] ^= 1), Refusal::GrantMismatch},
    {"grant_removed", B(s.grant.registration = Registration::Removed), Refusal::GrantMismatch},
    {"grant_recovery", B(s.grant.registration = Registration::RecoveryPending), Refusal::GrantMismatch},
    {"grant_fenced", B(s.grant.authority = Authority::FencedRegressed), Refusal::GrantMismatch},
    {"grant_quarantined", B(s.grant.authority = Authority::Quarantined), Refusal::GrantMismatch},
    {"generation_not_grant", B(pat(b.node_generation, 9)), Refusal::GrantMismatch},
    {"ordinal_not_grant", B(b.generation_ordinal = kOrd + 1), Refusal::GrantMismatch},
    {"slot_unknown", B(e.running.slot = kRunningSlotUnknown), Refusal::RunningUnavailable},
    {"slot_2", B(e.running.slot = 2), Refusal::RunningUnavailable},
    {"identity_unknown", B(e.running.identity_known = false), Refusal::RunningUnavailable},
    {"slot_mismatch", B(b.expect_slot = kRunningOta1), Refusal::RunningMismatch},
    {"expect_slot_invalid", B(b.expect_slot = kRunningSlotUnknown), Refusal::RunningMismatch},
    {"sha_mismatch", B(b.expect_app_sha256[31] ^= 1), Refusal::RunningMismatch},
    {"len_mismatch", B(b.expect_image_len += 1), Refusal::RunningMismatch},
    {"mismatch_and_unknown", B(b.expect_slot = kRunningOta1; e.running.identity_known = false),
     Refusal::RunningMismatch},
    {"identity_mismatch_slot_unknown", B(b.expect_image_len += 1; e.running.slot = kRunningSlotUnknown),
     Refusal::RunningMismatch},
    {"img_pending", B(e.running.img_state = kOtaPendingVerify), Refusal::ImageNotValid},
    {"img_error", B(e.running.img_state = kImgError), Refusal::ImageNotValid},
    {"img_no_entry", B(e.running.img_state = kImgNoEntry), Refusal::ImageNotValid},
    {"img_new", B(e.running.img_state = kOtaNew), Refusal::ImageNotValid},
    {"otadata_read_failed", B(e.otadata.read_ok = false), Refusal::OtadataNotValid},
    {"otadata_blank", B(std::memset(e.otadata.entry[0], 0xFF, 32)), Refusal::OtadataNotValid},
    {"otadata_bad_crc", B(e.otadata.entry[0][30] ^= 1), Refusal::OtadataNotValid},
    {"otadata_other_slot", B(putEntry(e.otadata.entry[0], 2, kRawValid, crcOf(2))), Refusal::OtadataNotValid},
    {"otadata_pending", B(putEntry(e.otadata.entry[0], 1, kRawPending, crcOf(1))), Refusal::OtadataNotValid},
    {"otadata_newer_new", B(putEntry(e.otadata.entry[1], 2, kRawNew, crcOf(2))), Refusal::OtadataNotValid},
    // precedence
    {"session_and_grant", B(b.conn_seq = 1; s.grant.applied = false), Refusal::SessionMismatch},
    {"grant_and_state", B(b.grant_rev = 11; b.expect_journal = JournalState::Corrupt), Refusal::GrantMismatch},
    {"state_and_kind", B(b.expect_journal = JournalState::Corrupt; b.kind = BaselineKind::Operator),
     Refusal::JournalMismatch},
    {"kind_and_running", B(b.kind = BaselineKind::Operator; b.expect_slot = kRunningOta1), Refusal::KindMismatch},
    {"running_and_img", B(e.running.identity_known = false; e.running.img_state = kImgError),
     Refusal::RunningUnavailable},
    {"img_and_otadata", B(e.running.img_state = kImgError; e.otadata.read_ok = false), Refusal::ImageNotValid},
};

static void testBaselineMisses() {
  {
    JournalPtr j = loadNamed("absent");
    const BaselineRequest b0 = goodBaseline(JournalState::Absent, BaselineKind::Automatic);
    expect(callBsl(*j, goodEv(), goodSession(), b0, "bsl/good"), Action::BaselineI1, Refusal::None, "bsl/good");
    for (size_t i = 0; i < sizeof kBslMisses / sizeof kBslMisses[0]; ++i) {
      NodeEvidence e = goodEv();
      Session s = goodSession();
      BaselineRequest b = b0;
      kBslMisses[i].mut(e, s, b);
      const std::string id = std::string("bsl/") + kBslMisses[i].name;
      expect(callBsl(*j, e, s, b, id), Action::Ignore, kBslMisses[i].why, id);
    }
  }
  // Association (§5.5.3): never lowered. external_change holds (gen 1, ord 3).
  {
    JournalPtr j = loadNamed("idle");
    NodeEvidence e = goodEv();
    pat(e.running.sha256, 7);
    struct As {
      const char* name;
      int gen;
      uint32_t ord;
      Action act;
      Refusal why;
    } as[] = {
        {"equal", kGenSeed, kOrd, Action::BaselineI1, Refusal::None},
        {"higher", 9, kOrd + 1, Action::BaselineI1, Refusal::None},
        {"lower", 9, kOrd - 1, Action::Ignore, Refusal::AssociationLower},
        {"lower_same_gen", kGenSeed, kOrd - 1, Action::Ignore, Refusal::AssociationLower},
        {"equal_other_gen", 9, kOrd, Action::Ignore, Refusal::AssociationLower},
    };
    for (size_t i = 0; i < sizeof as / sizeof as[0]; ++i) {
      Session s = goodSession();
      pat(s.grant.generation, as[i].gen);
      s.grant.ordinal = as[i].ord;
      BaselineRequest b = baselineFor(e, JournalState::ExternalChange, BaselineKind::Automatic);
      pat(b.node_generation, as[i].gen);
      b.generation_ordinal = as[i].ord;
      const std::string id = std::string("bsl_assoc/") + as[i].name;
      expect(callBsl(*j, e, s, b, id), as[i].act, as[i].why, id);
    }
    // Without a selected record there is no association to lower.
    JournalPtr a = loadNamed("absent");
    Session s = goodSession();
    s.grant.ordinal = 1;
    BaselineRequest b = goodBaseline(JournalState::Absent, BaselineKind::Automatic);
    b.generation_ordinal = 1;
    expect(callBsl(*a, goodEv(), s, b, "bsl_assoc/absent_low"), Action::BaselineI1, Refusal::None,
           "bsl_assoc/absent_low");
  }
  // Duplicate baseline_id (§4.5.3): a held id writes nothing.
  {
    JournalPtr j = loadNamed("idle");
    NodeEvidence e = goodEv();
    pat(e.running.sha256, 7);
    const Session s = goodSession();
    BaselineRequest b = baselineFor(e, JournalState::ExternalChange, BaselineKind::Automatic);
    pat(b.baseline_id, kBslSeed);
    expect(callBsl(*j, e, s, b, "dup/held_by_record"), Action::Ignore, Refusal::BaselineHeld, "dup/held_by_record");
    b.baseline_id[15] ^= 1;
    expect(callBsl(*j, e, s, b, "dup/one_bit_off"), Action::BaselineI1, Refusal::None, "dup/one_bit_off");
    // A held id with otherwise invalid evidence is still only a duplicate.
    BaselineRequest c = goodBaseline(JournalState::Corrupt, BaselineKind::Operator);
    pat(c.baseline_id, kBslSeed);
    expect(callBsl(*j, e, s, c, "dup/held_any_context"), Action::Ignore, Refusal::BaselineHeld,
           "dup/held_any_context");
    // A stale session's decision is ignored first.
    BaselineRequest d = b;
    pat(d.baseline_id, kBslSeed);
    d.conn_seq = 1;
    expect(callBsl(*j, e, s, d, "dup/stale_session"), Action::Ignore, Refusal::SessionMismatch, "dup/stale_session");
    // Held by the unselected, older key (degraded: the survivor; conflict:
    // either copy) counts too.
    JournalPtr c2 = loadNamed("conflict");
    BaselineRequest f = goodBaseline(JournalState::Conflict, BaselineKind::Operator);
    pat(f.baseline_id, kBslSeed);
    expect(callBsl(*c2, goodEv(), s, f, "dup/conflict_copy"), Action::Ignore, Refusal::BaselineHeld,
           "dup/conflict_copy");
    // two_i1: the held I1 ids are duplicates, a fresh one is C-3.
    JournalPtr t = loadNamed("two_i1");
    BaselineRequest g = goodBaseline(JournalState::Inconsistent, BaselineKind::Operator);
    expect(callBsl(*t, goodEv(), s, g, "dup/two_i1_fresh"), Action::Ignore, Refusal::UsbOnly, "dup/two_i1_fresh");
    pat(g.baseline_id, 30);
    expect(callBsl(*t, goodEv(), s, g, "dup/two_i1_held"), Action::Ignore, Refusal::BaselineHeld, "dup/two_i1_held");
  }
  // Pending receipts (§5.5.3): every present slot final this boot.
  {
    JournalPtr j = loadNamed("unresolved");
    const NodeEvidence e = goodEv();
    const BaselineRequest b = baselineFor(e, JournalState::Unresolved, BaselineKind::Automatic);
    struct Rc {
      const char* name;
      int cmd;
      uint8_t mask;
      Action act;
      Refusal why;
    } rc[] = {
        {"none", kCmdSeed, 0, Action::Ignore, Refusal::PendingReceipts},
        {"final", kCmdSeed, 1, Action::BaselineI1, Refusal::None},
        {"final_extra_bits", kCmdSeed, 7, Action::BaselineI1, Refusal::None},
        {"other_slots", kCmdSeed, 6, Action::Ignore, Refusal::PendingReceipts},
        {"other_command", 99, 1, Action::Ignore, Refusal::PendingReceipts},
    };
    for (size_t i = 0; i < sizeof rc / sizeof rc[0]; ++i) {
      Session s = goodSession();
      pat(s.receipts.command_id, rc[i].cmd);
      s.receipts.final_mask = rc[i].mask;
      const std::string id = std::string("receipts/") + rc[i].name;
      expect(callBsl(*j, e, s, b, id), rc[i].act, rc[i].why, id);
    }
    // A trial-phase UNRESOLVED needs slots 1 and 2.
    FakeStore st;
    st.put(0, enc(idleR(1)));
    st.put(1, enc(unresolvedOf(valid(kPhaseTrial, 2), kUnresIdentityMismatch)));
    JournalPtr k(new Journal());
    loadJournal(st, k.get());
    Session s = goodSession();
    pat(s.receipts.command_id, kCmdSeed);
    s.receipts.final_mask = 1;
    expect(callBsl(*k, e, s, b, "receipts/trial_slot2_pending"), Action::Ignore, Refusal::PendingReceipts,
           "receipts/trial_slot2_pending");
    s.receipts.final_mask = 3;
    expect(callBsl(*k, e, s, b, "receipts/trial_final"), Action::BaselineI1, Refusal::None, "receipts/trial_final");
    // Degraded UNRESOLVED survivor without receipts.
    JournalPtr dj = loadNamed("degraded_unres");
    expect(callBsl(*dj, e, goodSession(), baselineFor(e, JournalState::Degraded, BaselineKind::Automatic),
                   "receipts/degraded_unres_none"),
           Action::Ignore, Refusal::PendingReceipts, "receipts/degraded_unres_none");
  }
}
#undef B

// ---- 4. local I2 -------------------------------------------------------------

static void testI2() {
  for (size_t i = 0; i < sizeof kJournals / sizeof kJournals[0]; ++i) {
    JournalPtr j = load(kJournals[i].fill);
    const std::string id = std::string("i2/") + kJournals[i].name;
    const Authorization a = callI2(*j, id);
    if (kJournals[i].state == JournalState::Initializing) {
      expect(a, Action::CompleteI2, Refusal::None, id);
    } else if (kJournals[i].state == JournalState::ReadError) {
      expect(a, Action::Ignore, Refusal::Blocked, id);
    } else {
      expect(a, Action::Ignore, Refusal::NotInitializing, id);
    }
  }
  // initializing over a BAD or missing other key.
  {
    FakeStore s;
    s.put(0, enc(i1A()));
    s.put(1, kBad);
    JournalPtr j(new Journal());
    loadJournal(s, j.get());
    expect(callI2(*j, "i2/init_over_bad"), Action::CompleteI2, Refusal::None, "i2/init_over_bad");
    FakeStore m;
    m.put(1, enc(i1A()));
    JournalPtr k(new Journal());
    loadJournal(m, k.get());
    expect(callI2(*k, "i2/init_over_missing"), Action::CompleteI2, Refusal::None, "i2/init_over_missing");
  }
  // The replayed decision: the held I1's id completes I2, in this session only.
  {
    JournalPtr j = loadNamed("initializing");
    const NodeEvidence e = goodEv();
    const Session s = goodSession();
    BaselineRequest b = goodBaseline(JournalState::Absent, BaselineKind::Automatic);
    pat(b.baseline_id, kI1Seed);
    expect(callBsl(*j, e, s, b, "i2/replay"), Action::CompleteI2, Refusal::None, "i2/replay");
    // The I2 path needs no running evidence or grant.
    NodeEvidence u = e;
    u.running.slot = kRunningSlotUnknown;
    u.running.identity_known = false;
    u.otadata.read_ok = false;
    Session g = s;
    g.grant.applied = false;
    expect(callBsl(*j, u, g, b, "i2/replay_no_evidence"), Action::CompleteI2, Refusal::None, "i2/replay_no_evidence");
    BaselineRequest st = b;
    st.session_nonce[0] ^= 1;
    expect(callBsl(*j, e, s, st, "i2/replay_stale_session"), Action::Ignore, Refusal::SessionMismatch,
           "i2/replay_stale_session");
    // Another decision while initializing never starts a new I1.
    BaselineRequest o = goodBaseline(JournalState::Absent, BaselineKind::Automatic);
    expect(callBsl(*j, e, s, o, "i2/other_decision"), Action::Ignore, Refusal::JournalMismatch,
           "i2/other_decision");
    BaselineRequest oi = goodBaseline(JournalState::Initializing, BaselineKind::Automatic);
    expect(callBsl(*j, e, s, oi, "i2/other_decision_initializing"), Action::Ignore, Refusal::NotBaselineState,
           "i2/other_decision_initializing");
    // The older copy's id is a duplicate, not a replay of the held I1.
    BaselineRequest old = b;
    pat(old.baseline_id, 40);
    expect(callBsl(*j, e, s, old, "i2/older_copy_id"), Action::Ignore, Refusal::BaselineHeld, "i2/older_copy_id");
    // An ota while initializing is not admitted.
    expect(callOta(*j, e, s, goodOta(), "i2/ota"), Action::Reject, Refusal::JournalNotReady, "i2/ota");
    // A held I1 id outside initializing is only a duplicate (two_i1 above).
  }
}

// ---- 5. gates that never authorize ------------------------------------------

static void testNever() {
  // Via::Invariant: a selection naming no VALID1 holder (A-4, as
  // test_journal_state.cpp's bends).
  {
    JournalPtr j = loadNamed("idle");
    j->sel.holder = Holder::None;  // S5 with no holder
    const NodeEvidence e = goodEv();
    const Session s = goodSession();
    check(deriveState(*j, e.running).via == Via::Invariant, "invariant/setup", "Via::Invariant");
    expect(callOta(*j, e, s, goodOta(), "invariant/ota"), Action::Ignore, Refusal::Invariant, "invariant/ota");
    expect(callBsl(*j, e, s, goodBaseline(JournalState::Inconsistent, BaselineKind::Operator), "invariant/operator"),
           Action::Ignore, Refusal::Invariant, "invariant/operator");
    BaselineRequest h = goodBaseline(JournalState::Inconsistent, BaselineKind::Operator);
    pat(h.baseline_id, kBslSeed);
    expect(callBsl(*j, e, s, h, "invariant/held_id"), Action::Ignore, Refusal::Invariant, "invariant/held_id");
    expect(callI2(*j, "invariant/i2"), Action::Ignore, Refusal::Invariant, "invariant/i2");
    JournalPtr k = loadNamed("initializing");
    k->key[0].cls = KeyClass::Bad;  // the I1 holder no longer VALID1
    expect(callI2(*k, "invariant/i2_initializing"), Action::Ignore, Refusal::Invariant, "invariant/i2_initializing");
    BaselineRequest r = goodBaseline(JournalState::Absent, BaselineKind::Automatic);
    pat(r.baseline_id, kI1Seed);
    expect(callBsl(*k, e, s, r, "invariant/replay"), Action::Ignore, Refusal::Invariant, "invariant/replay");
    JournalPtr a = loadNamed("absent");
    a->sel.holder = Holder::A;  // absent with a holder
    expect(callBsl(*a, e, s, goodBaseline(JournalState::Absent, BaselineKind::Automatic), "invariant/absent_holder"),
           Action::Ignore, Refusal::Invariant, "invariant/absent_holder");
  }
  // Blocked after an UNCERTAIN write (§7.3): nothing, whatever else holds.
  {
    const NodeEvidence e = goodEv();
    const Session s = goodSession();
    JournalPtr j = loadNamed("idle");
    j->blocked = true;
    expect(callOta(*j, e, s, goodOta(), "blocked/ota"), Action::Ignore, Refusal::Blocked, "blocked/ota");
    OtaRequest cur = goodOta();
    pat(cur.artifact_sha256, kRunSeed);
    pat(cur.url_artifact, kRunSeed);
    cur.size = kRunLen;
    expect(callOta(*j, e, s, cur, "blocked/already_current"), Action::Ignore, Refusal::Blocked,
           "blocked/already_current");
    JournalPtr a = loadNamed("absent");
    a->blocked = true;
    expect(callBsl(*a, e, s, goodBaseline(JournalState::Absent, BaselineKind::Automatic), "blocked/baseline"),
           Action::Ignore, Refusal::Blocked, "blocked/baseline");
    JournalPtr i = loadNamed("initializing");
    i->blocked = true;
    expect(callI2(*i, "blocked/i2"), Action::Ignore, Refusal::Blocked, "blocked/i2");
    BaselineRequest r = goodBaseline(JournalState::Absent, BaselineKind::Automatic);
    pat(r.baseline_id, kI1Seed);
    expect(callBsl(*i, e, s, r, "blocked/replay"), Action::Ignore, Refusal::Blocked, "blocked/replay");
    JournalPtr t = loadNamed("admit_requested");
    t->blocked = true;
    OtaRequest dup = goodOta();
    pat(dup.command_id, kCmdSeed);
    pat(dup.fingerprint, kFpSeed);
    expect(callOta(*t, e, s, dup, "blocked/replay_ota"), Action::Ignore, Refusal::Blocked, "blocked/replay_ota");
  }
  // A coarse writer gate allowing a write does not imply authorization: the
  // writer admits I1 from idle (and so from idle with unknown evidence) and
  // a transition from any normal record.
  {
    const Session s = goodSession();
    NodeEvidence e = goodEv();
    e.running.identity_known = false;  // C-4: idle, not ready
    JournalPtr j = loadNamed("idle");
    const BaselineRequest b = goodBaseline(JournalState::Idle, BaselineKind::Automatic);
    expect(callBsl(*j, e, s, b, "gate/i1_from_idle"), Action::Ignore, Refusal::NotBaselineState, "gate/i1_from_idle");
    FakeStore st;
    fIdle(st);
    JournalPtr w(new Journal());
    loadJournal(st, w.get());
    Record r = idleR(0, 4);
    pat(r.baseline_id, 80);
    const WriteResult wr = writeBaselineI1(st, w.get(), r);
    check(wr.outcome == Durability::Durable, "gate/i1_from_idle", "the writer's gate would write I1");
    // writeTransition from idle with no grant.
    Session ng = s;
    ng.grant.applied = false;
    expect(callOta(*j, goodEv(), ng, goodOta(), "gate/t01_no_grant"), Action::Ignore, Refusal::NotGranted,
           "gate/t01_no_grant");
    FakeStore st2;
    fIdle(st2);
    JournalPtr w2(new Journal());
    loadJournal(st2, w2.get());
    Record t = valid(kPhaseAdmitRequested, 0);
    const WriteResult wt = writeTransition(st2, w2.get(), t);
    check(wt.outcome == Durability::Durable, "gate/t01_no_grant", "the writer's gate would write T01");
    // C-3: the writer refuses with LocalRecovery, authorization with UsbOnly.
    FakeStore st3;
    fTwoI1(st3);
    JournalPtr w3(new Journal());
    loadJournal(st3, w3.get());
    const WriteResult w3r = writeBaselineI1(st3, w3.get(), r);
    check(w3r.basis == Basis::LocalRecovery && st3.writes == 0, "gate/two_i1", "writer LocalRecovery");
    expect(callBsl(*w3, goodEv(), s, goodBaseline(JournalState::Inconsistent, BaselineKind::Operator), "gate/two_i1"),
           Action::Ignore, Refusal::UsbOnly, "gate/two_i1");
  }
}

// ---- 6. sweep ----------------------------------------------------------------

typedef void (*EvMut)(NodeEvidence&);
static void evGood(NodeEvidence&) {}
static void evSlotUnknown(NodeEvidence& e) { e.running.slot = kRunningSlotUnknown; }
static void evIdUnknown(NodeEvidence& e) { e.running.identity_known = false; }
static void evAllUnknown(NodeEvidence& e) {
  e.running.slot = kRunningSlotUnknown;
  e.running.identity_known = false;
}
static void evPending(NodeEvidence& e) { e.running.img_state = kOtaPendingVerify; }
static void evSlot1(NodeEvidence& e) { e.running.slot = kRunningOta1; }
static void evOtadataFail(NodeEvidence& e) { e.otadata.read_ok = false; }

static void testSweep() {
  const struct {
    const char* name;
    EvMut f;
  } evs[] = {{"good", evGood},       {"slot_unknown", evSlotUnknown}, {"id_unknown", evIdUnknown},
             {"all_unknown", evAllUnknown}, {"pending", evPending},  {"slot1", evSlot1},
             {"otadata_fail", evOtadataFail}};
  const JournalState froms[] = {JournalState::Absent,       JournalState::Degraded,    JournalState::ExternalChange,
                                JournalState::Unresolved,   JournalState::Exhausted,   JournalState::Corrupt,
                                JournalState::Conflict,     JournalState::Inconsistent, JournalState::ProtocolError,
                                JournalState::Idle,         JournalState::Active,      JournalState::Initializing,
                                JournalState::Unreadable,   JournalState::ReadError};
  int admits = 0, baselines = 0;
  for (size_t ji = 0; ji < sizeof kJournals / sizeof kJournals[0]; ++ji) {
    JournalPtr j = load(kJournals[ji].fill);
    for (size_t ei = 0; ei < sizeof evs / sizeof evs[0]; ++ei) {
      NodeEvidence e = goodEv();
      evs[ei].f(e);
      Session s = goodSession();
      pat(s.receipts.command_id, kCmdSeed);
      s.receipts.final_mask = 7;
      const DerivedState d = deriveState(*j, e.running);
      const std::string base = std::string("sweep/") + kJournals[ji].name + "/" + evs[ei].name;
      const Authorization a = callOta(*j, e, s, goodOta(), base + "/ota");
      if (a.action == Action::AdmitT01) {
        ++admits;
        check(d.state == JournalState::Idle && d.external == 0 && !j->blocked && evs[ei].f == evGood, base,
              "admission only from idle with complete matching evidence");
      }
      for (size_t fi = 0; fi < sizeof froms / sizeof froms[0]; ++fi) {
        for (int k = 0; k < 2; ++k) {
          const BaselineKind kind = k == 0 ? BaselineKind::Automatic : BaselineKind::Operator;
          const Authorization b = callBsl(*j, e, s, baselineFor(e, froms[fi], kind), base + "/bsl");
          if (b.action == Action::CompleteI2) check(false, base, "a fresh id never completes I2");
          if (b.action != Action::BaselineI1) continue;
          ++baselines;
          const bool known = e.running.slot <= kRunningOta1 && e.running.identity_known;
          check(known && e.running.img_state == kOtaValid && e.otadata.read_ok, base,
                "a baseline only on complete positive evidence");
          check(d.state == froms[fi] && d.state != JournalState::Idle && d.state != JournalState::Active &&
                    d.state != JournalState::Initializing && d.state != JournalState::ReadError &&
                    d.state != JournalState::Unreadable,
                base, "a baseline only from a baseline_from state");
          check(std::strcmp(kJournals[ji].name, "two_i1") != 0 && std::strcmp(kJournals[ji].name, "degraded_txn") != 0,
                base, "never two I1 records or a degraded transaction");
        }
      }
    }
  }
  // The fixtures do authorize: 1 admission (idle, good) and, under good
  // evidence, one baseline per baseline state.
  check(admits == 1, "sweep/admits", "exactly one admission, got " + std::to_string(admits));
  check(baselines > 0, "sweep/baselines", "some baselines");
}

static void testTokens() {
  const Refusal wire[] = {Refusal::FingerprintConflict, Refusal::StaleOperation,      Refusal::OtaInProgress,
                          Refusal::JournalNotReady,     Refusal::TargetMismatch,      Refusal::ImageTooLarge,
                          Refusal::UrlInvalid,          Refusal::RunningImageUnconfirmed, Refusal::ExecutorAbsent,
                          Refusal::StorageInsufficient, Refusal::RecordSeqReserve,    Refusal::RngUnavailable,
                          Refusal::IdentityUnavailable, Refusal::OtadataPrecondition};
  // §4.2.3 reject_reason, as written in the contract.
  const char* tok[] = {"fingerprint_conflict", "stale_operation",   "ota_in_progress",
                       "journal_not_ready",    "target_mismatch",   "image_too_large",
                       "url_invalid",          "running_image_unconfirmed", "executor_absent",
                       "storage_insufficient", "record_seq_reserve", "rng_unavailable",
                       "identity_unavailable", "otadata_precondition"};
  for (size_t i = 0; i < sizeof wire / sizeof wire[0]; ++i) {
    const char* t = refusalToken(wire[i]);
    check(t != nullptr && std::strcmp(t, tok[i]) == 0, std::string("token/") + tok[i], "reject_reason token");
  }
  const Refusal internal[] = {Refusal::None,          Refusal::Invariant,        Refusal::Blocked,
                              Refusal::NotGranted,    Refusal::SessionMismatch,  Refusal::BaselineHeld,
                              Refusal::GrantMismatch, Refusal::AssociationLower, Refusal::JournalMismatch,
                              Refusal::NotBaselineState, Refusal::KindMismatch,  Refusal::UsbOnly,
                              Refusal::RunningMismatch, Refusal::RunningUnavailable, Refusal::ImageNotValid,
                              Refusal::OtadataNotValid, Refusal::PendingReceipts, Refusal::NotInitializing};
  for (size_t i = 0; i < sizeof internal / sizeof internal[0]; ++i) {
    check(refusalToken(internal[i]) == nullptr && std::strcmp(refusalName(internal[i]), "?") != 0,
          std::string("token/internal_") + refusalName(internal[i]), "no wire token, named");
  }
}

// ---- 7. review regressions: seq 0 (F1) and a pending newer grant (C-5) -----

static OtadataEvidence oneEntry(int sector, uint32_t seq, uint32_t state, uint32_t crc) {
  OtadataEvidence o;
  std::memset(&o, 0xFF, sizeof o);
  o.read_ok = true;
  putEntry(o.entry[sector], seq, state, crc);
  return o;
}

// Running ota_1 under an intact seq-0 entry in sector 0, sector 1 erased.
static NodeEvidence seq0Ev() {
  NodeEvidence e = goodEv();
  e.running.slot = kRunningOta1;
  e.otadata = oneEntry(0, 0, kRawValid, 0xFFFFFFFFu);
  return e;
}

static void testSeqZero() {
  // Case 1: pinned IDF slot = (seq - 1) % app_count in uint32, so 0 -> ota_1.
  // CRC(0) = 0xFFFFFFFF follows from four zero bytes, independent of crcOf.
  for (int sector = 0; sector < 2; ++sector) {
    const OtadataActive a = activeOtadata(oneEntry(sector, 0, kRawValid, 0xFFFFFFFFu));
    const std::string id = "seq0/raw_sector" + std::to_string(sector);
    check(a.present && a.sector == sector && a.seq == 0 && a.state == kOtaValid, id, "selected, valid");
    check(a.slot == kRunningOta1, id, "selects ota_1");
  }
  // Case 6: positive sequences map as before.
  const uint32_t seqs[] = {1, 2, 3, 4, 5, 0xFFFFFFEFu, 0xFFFFFFF0u, 0xFFFFFFF1u, 0xFFFFFFF2u};
  for (size_t i = 0; i < sizeof seqs / sizeof seqs[0]; ++i) {
    const OtadataActive a = activeOtadata(oneEntry(0, seqs[i], kRawValid, crcOf(seqs[i])));
    const uint8_t want = (seqs[i] & 1u) != 0 ? kRunningOta0 : kRunningOta1;
    check(a.present && a.slot == want, "seq0/positive_" + std::to_string(seqs[i]), "odd -> ota_0, even -> ota_1");
  }
  // seq 1 beats seq 0; equal seq 0 in both sectors: sector 0.
  {
    OtadataEvidence o = oneEntry(1, 1, kRawValid, crcOf(1));
    putEntry(o.entry[0], 0, kRawValid, 0xFFFFFFFFu);
    const OtadataActive a = activeOtadata(o);
    check(a.present && a.sector == 1 && a.seq == 1 && a.slot == kRunningOta0, "seq0/seq1_wins", "seq 1, ota_0");
    putEntry(o.entry[1], 0, kRawPending, 0xFFFFFFFFu);
    const OtadataActive t = activeOtadata(o);
    check(t.present && t.sector == 0 && t.state == kOtaValid && t.slot == kRunningOta1, "seq0/tie", "sector 0");
  }
  // Case 7: intact seq 0 is not the erased entry. All 0xFF is blank and not
  // intact; seq 0xFFFFFFFF is never intact; boot_app0.bin's sector 1
  // {0, UNDEFINED, 0xFFFFFFFF} is intact and selectable but not valid.
  {
    uint8_t raw[32];
    std::memset(raw, 0xFF, 32);
    const OtadataEntry erased = decodeOtadataEntry(raw);
    check(erased.blank && !erased.intact, "seq0/erased", "blank, not intact");
    putEntry(raw, 0, kRawUndefined, 0xFFFFFFFFu);
    const OtadataEntry z = decodeOtadataEntry(raw);
    check(!z.blank && z.intact && z.seq == 0 && z.state == kOtaUndefined, "seq0/boot_app0_sector1", "intact seq 0");
    putEntry(raw, 0xFFFFFFFFu, kRawValid, 0xFFFFFFFFu);
    check(!decodeOtadataEntry(raw).intact, "seq0/seq_max_crc_ffffffff", "not intact");
    check(!activeOtadata(oneEntry(0, 0xFFFFFFFFu, kRawValid, 0xFFFFFFFFu)).present, "seq0/seq_max_active",
          "nothing present");
    // The shipped boot_app0.bin pair: seq 1 UNDEFINED wins, ota_0, not valid.
    OtadataEvidence b = oneEntry(0, 1, kRawUndefined, 0x4743989Au);
    putEntry(b.entry[1], 0, kRawUndefined, 0xFFFFFFFFu);
    const OtadataActive a = activeOtadata(b);
    check(a.present && a.sector == 0 && a.seq == 1 && a.slot == kRunningOta0 && a.state == kOtaUndefined,
          "seq0/boot_app0_pair", "seq 1 undefined, ota_0");
  }

  // Case 2: ordinary admission on ota_1 under seq 0.
  {
    JournalPtr j = load(fIdleSlot1);
    expect(callOta(*j, seq0Ev(), goodSession(), goodOta(), "seq0/ota"), Action::AdmitT01, Refusal::None, "seq0/ota");
  }
  // Case 3: automatic baselines on ota_1 under seq 0 (absent, and
  // external_change by a positive slot difference).
  {
    const NodeEvidence e = seq0Ev();
    const Session s = goodSession();
    const JournalState from[] = {JournalState::Absent, JournalState::ExternalChange};
    const char* jn[] = {"absent", "idle"};
    for (int i = 0; i < 2; ++i) {
      JournalPtr j = loadNamed(jn[i]);
      BaselineRequest b = baselineFor(e, from[i], BaselineKind::Automatic);
      b.expect_slot = kRunningOta1;
      const std::string id = std::string("seq0/baseline_") + jn[i];
      const Authorization a = callBsl(*j, e, s, b, id);
      expect(a, Action::BaselineI1, Refusal::None, id);
      check(a.state == from[i], id, "state");
    }
  }
  // Case 4: the same entry while running ota_0 is a slot mismatch.
  {
    NodeEvidence e = seq0Ev();
    e.running.slot = kRunningOta0;
    JournalPtr j = loadNamed("idle");
    expect(callOta(*j, e, goodSession(), goodOta(), "seq0/ota_running_ota0"), Action::Reject,
           Refusal::OtadataPrecondition, "seq0/ota_running_ota0");
    JournalPtr a = loadNamed("absent");
    expect(callBsl(*a, e, goodSession(), baselineFor(e, JournalState::Absent, BaselineKind::Automatic),
                   "seq0/baseline_running_ota0"),
           Action::Ignore, Refusal::OtadataNotValid, "seq0/baseline_running_ota0");
  }
  // Case 5: seq 0 with a damaged CRC, or not valid, is refused.
  {
    struct Bad {
      const char* name;
      uint32_t state, crc;
    } bad[] = {{"crc", kRawValid, 0xFFFFFFFEu},     {"crc_zero", kRawValid, 0},
               {"invalid", kRawInvalid, 0xFFFFFFFFu}, {"aborted", kRawAborted, 0xFFFFFFFFu},
               {"new", kRawNew, 0xFFFFFFFFu},         {"pending", kRawPending, 0xFFFFFFFFu},
               {"undefined", kRawUndefined, 0xFFFFFFFFu}};
    const Session s = goodSession();
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; ++i) {
      NodeEvidence e = seq0Ev();
      e.otadata = oneEntry(0, 0, bad[i].state, bad[i].crc);
      const std::string id = std::string("seq0/bad_") + bad[i].name;
      JournalPtr j = load(fIdleSlot1);
      expect(callOta(*j, e, s, goodOta(), id + "_ota"), Action::Reject, Refusal::OtadataPrecondition, id + "_ota");
      JournalPtr a = loadNamed("absent");
      BaselineRequest b = baselineFor(e, JournalState::Absent, BaselineKind::Automatic);
      b.expect_slot = kRunningOta1;
      expect(callBsl(*a, e, s, b, id + "_baseline"), Action::Ignore, Refusal::OtadataNotValid, id + "_baseline");
    }
  }
}

static JournalPtr loadPair(const Record& a, const Record& b) {
  FakeStore f;
  f.put(0, enc(a));
  f.put(1, enc(b));
  JournalPtr j(new Journal());
  loadJournal(f, j.get());
  return j;
}

static const int kGen2Seed = 99;

// A live, newer (higher revision and ordinal, other generation) grant,
// accepted in this connection but not yet adopted (§5.3).
static Session pendingG2() {
  Session s = goodSession();
  s.grant.grant_rev += 1;
  s.grant.ordinal = kOrd + 1;
  pat(s.grant.generation, kGen2Seed);
  return s;
}

static void testPendingGrant() {
  const char* txns[] = {"admit_requested", "trial", "confirmed", "unresolved"};
  for (size_t i = 0; i < sizeof txns / sizeof txns[0]; ++i) {
    JournalPtr j = loadNamed(txns[i]);
    const NodeEvidence e = goodEv();
    OtaRequest dup = goodOta();
    NodeEvidence e0 = e;
    Session s0 = goodSession();
    sameTxn(e0, s0, dup);
    const std::string id = std::string("c5/") + txns[i];
    // Same association: the ordinary replay, also after a same-(g, o) grant
    // replacement.
    expect(callOta(*j, e, goodSession(), dup, id + "_same_assoc"), Action::Replay, Refusal::None, id + "_same_assoc");
    Session rev = goodSession();
    rev.grant.grant_rev += 1;
    expect(callOta(*j, e, rev, dup, id + "_same_assoc_rev"), Action::Replay, Refusal::None, id + "_same_assoc_rev");
    // G2 pending in RAM: the delayed G1 duplicate is ignored, writes nothing.
    const Session g2 = pendingG2();
    const Authorization a = callOta(*j, e, g2, dup, id + "_pending_dup");
    expect(a, Action::Ignore, Refusal::NotGranted, id + "_pending_dup");
    check(!authorizesWrite(a), id + "_pending_dup", "no write");
    // Nor a conflicting fingerprint, a new G1 operation, or the request
    // relabelled to G2: no reply, no T01 under either association.
    OtaRequest conflict = dup;
    conflict.fingerprint[0] ^= 1;
    expect(callOta(*j, e, g2, conflict, id + "_pending_conflict"), Action::Ignore, Refusal::NotGranted,
           id + "_pending_conflict");
    OtaRequest g1new = goodOta();
    g1new.op_seq = 6;
    expect(callOta(*j, e, g2, g1new, id + "_pending_g1_new"), Action::Ignore, Refusal::NotGranted,
           id + "_pending_g1_new");
    OtaRequest relabel = dup;
    pat(relabel.node_generation, kGen2Seed);
    expect(callOta(*j, e, g2, relabel, id + "_pending_relabel"), Action::Ignore, Refusal::NotGranted,
           id + "_pending_relabel");
  }
  // Idle with G2 pending: no T01 under either generation.
  {
    JournalPtr j = loadNamed("idle");
    OtaRequest r = goodOta();
    expect(callOta(*j, goodEv(), pendingG2(), r, "c5/idle_pending_g1"), Action::Ignore, Refusal::NotGranted,
           "c5/idle_pending_g1");
    pat(r.node_generation, kGen2Seed);
    expect(callOta(*j, goodEv(), pendingG2(), r, "c5/idle_pending_g2"), Action::Ignore, Refusal::NotGranted,
           "c5/idle_pending_g2");
  }
  // After T16 is DURABLE the ordinary rules apply: the transaction keeps
  // txn_generation G1, the association is G2.
  {
    Record t = valid(kPhaseTrial, 2);
    pat(t.assoc_generation, kGen2Seed);
    t.assoc_ordinal = kOrd + 1;
    t.assoc_grant_rev = pendingG2().grant.grant_rev;
    JournalPtr j = loadPair(idleR(1), t);
    const Session g2 = pendingG2();
    OtaRequest dup = goodOta();
    NodeEvidence e0 = goodEv();
    Session s0 = g2;
    sameTxn(e0, s0, dup);
    const Authorization a = callOta(*j, goodEv(), g2, dup, "c5/adopted_g1_dup");
    check(a.state == JournalState::Active, "c5/adopted_g1_dup", "active");
    expect(a, Action::Ignore, Refusal::NotGranted, "c5/adopted_g1_dup");  // node_generation != association
    OtaRequest n = goodOta();
    pat(n.node_generation, kGen2Seed);
    n.op_seq = 6;
    expect(callOta(*j, goodEv(), g2, n, "c5/adopted_g2_new"), Action::Reject, Refusal::OtaInProgress,
           "c5/adopted_g2_new");
    Record idle2 = idleR(3);
    pat(idle2.assoc_generation, kGen2Seed);
    idle2.assoc_ordinal = kOrd + 1;
    idle2.assoc_grant_rev = t.assoc_grant_rev;
    JournalPtr k = loadPair(idleR(2), idle2);
    expect(callOta(*k, goodEv(), g2, n, "c5/adopted_idle_g2"), Action::AdmitT01, Refusal::None, "c5/adopted_idle_g2");
  }
}

int main() {
  testOtadata();
  testOta();
  testBaselineStates();
  testBaselineMisses();
  testI2();
  testNever();
  testSweep();
  testTokens();
  testSeqZero();
  testPendingGrant();
  std::printf("journal_authorize: %d checks, %d failures\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
