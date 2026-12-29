// Host test: NGJ1 dual-journal read and selection (src/ota/journal_select.cpp,
// §7.4 per-key classes and S1-S11, §5.5.4 I2 image and surviving marks,
// §4.5.1 op_seq_mark, §9.3 R-D1/R-D2).
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_journal_select.cpp
//       src/ota/journal_select.cpp src/ota/journal_record.cpp -o /tmp/t && /tmp/t
//
// Every expectation below is written from the contract tables, not taken
// from the code under test:
// 1. Reading: each key class from a fake read-only store (NotFound, Error,
//    oversize, empty, BAD, FUTURE, PAST, INVALID1, INVALID1/Size, VALID1);
//    what a port leaves in the buffer on failure is discarded.
// 2. The class-pair matrix: 8 x 8 classes (I1 kept apart from VALID1), the
//    matching row and holder of every ordered pair, written out by hand.
// 3. Focused cases per row S1-S11, positive and negative, with state,
//    holder, next action, reported mark and maximum surviving mark.
// Every case also checks that selection leaves both KeyReads unchanged, that
// the store is unchanged, and that exactly jrnl_a then jrnl_b were read.
//
// Exit status: 0 all checks passed, 1 a check failed.
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "ota/codes.h"
#include "ota/journal_record.h"
#include "ota/journal_select.h"

using namespace OtaJournal;
using OtaJournal::testonly::serializeUnchecked;
using namespace OtaCodes;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    if (failures <= 60) std::printf("FAIL %-40s %s\n", id.c_str(), what.c_str());
  }
}

typedef std::vector<uint8_t> Bytes;

// ---- record builders (as test_journal_record.cpp) -----------------------

template <size_t N>
static void pat(uint8_t (&dst)[N], int seed) {
  for (size_t i = 0; i < N; ++i) dst[i] = static_cast<uint8_t>(((seed + i) % 255) + 1);
}
template <size_t N>
static void label(uint8_t (&dst)[N], const char* s) {
  std::memset(dst, 0, N);
  std::memcpy(dst, s, std::strlen(s));
}

static void idle(Record& r) {
  std::memset(&r, 0, sizeof r);
  r.record_seq = 2;
  pat(r.assoc_generation, 1);
  r.assoc_ordinal = 3;
  r.assoc_grant_rev = 9;
  pat(r.baseline_id, 2);
  r.baseline_floor = 4;
  pat(r.last_running_sha256, 3);
  r.last_running_len = 1055952;
  r.last_running_slot = 0;
  r.hw_op_seq = 4;
}

static void ev(EventSlot& s, uint8_t kind, int bootSeed) {
  std::memset(&s, 0, sizeof s);
  s.kind = kind;
  pat(s.event_boot_id, bootSeed);
  pat(s.payload_sha256, 40 + kind);
}
static const int kAdmitSeed = 15, kTrialSeed = 20;

static void txn(Record& r, uint8_t phase) {
  idle(r);
  r.hw_op_seq = 5;
  r.phase = phase;
  pat(r.txn_generation, 1);
  r.txn_ordinal = 3;
  pat(r.command_id, 10);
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
  pat(r.source_sha256, 3);
  r.source_len = 1055952;
  label(r.source_version, "0.4.0-alpha.2");
  label(r.source_build_hash, "a937489-dirty");
  r.snap_seq0 = 1;
  r.snap_state0 = kOtaValid;
  r.snap_flags = kSnapIntact0 | kSnapBlank1 | kSnapPredSector;
  r.pred_seq = 2;
  if (phase >= kPhaseAuthorized && phase != kPhaseDoneFailed) pat(r.admission_id, 12);
}

// A valid record of `phase` with the slots the phase requires.
static void valid(Record& r, uint8_t phase) {
  txn(r, phase);
  if (phase >= kPhaseAuthorized) ev(r.slots[0], kKindAccepted, kAdmitSeed);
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
  if (phase == kPhaseDoneFailed) {
    pat(r.admission_id, 12);
    ev(r.slots[2], kKindFailed, 22);
    r.slots[2].flags = kSlotBytesKnown;
    r.slots[2].aux8 = kFailedVerify;
    r.slots[2].reason = kReasonChecksumMismatch;
    r.slots[2].aux32 = 1100000;
  }
}

static Bytes enc(const Record& r, const std::string& id) {
  Bytes b(kRecordSize);
  check(encode(r, b.data()) == Check::Ok, id, "fixture record must encode");
  return b;
}

// VALID1, idle: record_seq, mark, and grant_rev to vary the bytes.
static Bytes v1(uint32_t seq, uint32_t mark, uint32_t grantRev = 9) {
  Record r;
  idle(r);
  r.record_seq = seq;
  r.hw_op_seq = mark;
  r.assoc_grant_rev = grantRev;
  return enc(r, "fixture v1");
}

// VALID1, idle, of another association generation and baseline.
static Bytes v1gen(uint32_t seq, uint32_t mark, int genSeed) {
  Record r;
  idle(r);
  r.record_seq = seq;
  r.hw_op_seq = mark;
  pat(r.assoc_generation, genSeed);
  pat(r.baseline_id, genSeed + 1);
  return enc(r, "fixture v1gen");
}

// VALID1 I1 record (§5.5.4): record_seq 1, init_incomplete.
static Record i1Record(uint32_t mark, uint32_t grantRev) {
  Record r;
  idle(r);
  r.record_seq = 1;
  r.life_flags = kLifeInitIncomplete;
  r.hw_op_seq = mark;
  r.assoc_grant_rev = grantRev;
  return r;
}

static void put32(Bytes& b, size_t off, uint32_t v) {
  for (int i = 0; i < 4; ++i) b[off + i] = static_cast<uint8_t>(v >> (8 * i));
}

// The I2 image of an I1 blob, patched byte-wise from the §7.2 layout
// (record_seq at 8, life_flags bit0 at 16, CRC at 748) without the Record
// path the code under test uses.
static Bytes i2Patched(const Bytes& i1) {
  Bytes b = i1;
  put32(b, 8, 2);
  b[16] = static_cast<uint8_t>(b[16] & ~1u);
  put32(b, 748, crc32(b.data(), 748));
  return b;
}

static Bytes txnBlob(uint8_t phase) {
  Record r;
  valid(r, phase);
  return enc(r, "fixture txn");
}

static Bytes unresolvedBlob() {
  Record r;
  valid(r, kPhaseAdmitRequested);
  r.phase = kPhaseUnresolved;
  r.entry_phase = kPhaseAdmitRequested;
  r.unres_reason = kUnresJournalDegraded;
  return enc(r, "fixture unresolved");
}

// INVALID1 (752 B, CRC right): baseline_id = 0 fails V2; mark 50.
static Bytes invalid1(uint32_t mark = 50) {
  Record r;
  idle(r);
  std::memset(r.baseline_id, 0, sizeof r.baseline_id);
  r.hw_op_seq = mark;
  Bytes b(kRecordSize);
  serializeUnchecked(r, b.data());
  return b;
}

// A framed blob (§7.4 envelope): NGJ1, schema, rec_len = len, the u32 at
// 132 = mark if it fits before the CRC, CRC-32 in the last four bytes.
static Bytes framed(uint8_t schema, size_t len, uint32_t mark) {
  Bytes b(len, 0);
  std::memcpy(b.data(), "NGJ1", 4);
  b[4] = schema;
  b[6] = static_cast<uint8_t>(len);
  b[7] = static_cast<uint8_t>(len >> 8);
  put32(b, 8, 1);
  if (len >= 140) put32(b, 132, mark);
  put32(b, len - 4, crc32(b.data(), len - 4));
  return b;
}

// BAD: a VALID1 record with mark 500 and one flipped bit (CRC wrong).
static Bytes badFlip() {
  Bytes b = v1(2, 500);
  b[200] ^= 0x10;
  return b;
}

// ---- fake read-only store ------------------------------------------------

struct Entry {
  enum Kind { Absent, Error, Present } kind;
  Bytes data;
};
static Entry absentE() { return Entry{Entry::Absent, Bytes()}; }
static Entry errorE() { return Entry{Entry::Error, Bytes()}; }
static Entry blobE(const Bytes& b) { return Entry{Entry::Present, b}; }

// Behaves as the port contract and the ESP adapter: a blob longer than cap
// is Error (ESP_ERR_NVS_INVALID_LENGTH). Scribbles over the buffer on
// failure and past the blob on success, so leftovers would show.
class FakeStore : public JournalReader {
 public:
  Entry a, b;
  std::vector<std::string> keysRead;

  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    keysRead.push_back(key);
    const Entry* e = std::strcmp(key, kKeyA) == 0 ? &a : std::strcmp(key, kKeyB) == 0 ? &b : nullptr;
    if (e == nullptr || e->kind == Entry::Error) {
      std::memset(buf, 0xA5, cap);
      return ReadStatus::Error;
    }
    if (e->kind == Entry::Absent) {
      std::memset(buf, 0x5A, cap);
      return ReadStatus::NotFound;
    }
    if (e->data.size() > cap) return ReadStatus::Error;
    std::memset(buf, 0xCC, cap);
    if (!e->data.empty()) std::memcpy(buf, e->data.data(), e->data.size());
    *len = e->data.size();
    return ReadStatus::Ok;
  }
};

// A port that claims more bytes than it was given room for.
class LyingPort : public JournalReader {
 public:
  ReadStatus readBlob(const char*, uint8_t* buf, size_t cap, size_t* len) override {
    std::memset(buf, 0, cap);
    *len = cap + 1;
    return ReadStatus::Ok;
  }
};

// Large objects live here, as they would in static storage on the node.
static KeyRead gA, gB, gSaveA, gSaveB;
static SelectScratch gScratch;

static bool zeroRecord(const Record& r) {
  const uint8_t* p = reinterpret_cast<const uint8_t*>(&r);
  for (size_t i = 0; i < sizeof r; ++i)
    if (p[i] != 0) return false;
  return true;
}

// ---- 1. reading and per-key classes --------------------------------------

static void expectKey(const std::string& id, const Entry& e, KeyClass cls, Check chk, bool markPresent,
                      uint32_t mark) {
  FakeStore st;
  st.a = e;
  readKey(st, kKeyA, &gA);
  check(st.keysRead.size() == 1 && st.keysRead[0] == kKeyA, id, "one read of jrnl_a");
  check(gA.cls == cls, id, std::string("class ") + keyClassName(gA.cls) + " want " + keyClassName(cls));
  check(gA.check == chk, id, std::string("check ") + checkName(gA.check) + " want " + checkName(chk));
  check(gA.mark.present == markPresent && gA.mark.mark == (markPresent ? mark : 0), id, "mark evidence");
  const bool read = e.kind == Entry::Present && e.data.size() <= kRecordSize;
  const size_t n = read ? e.data.size() : 0;
  check(gA.len == n, id, "len");
  check(n == 0 || std::memcmp(gA.blob, e.data.data(), n) == 0, id, "blob bytes as read");
  bool tailZero = true;
  for (size_t i = n; i < kRecordSize; ++i) tailZero = tailZero && gA.blob[i] == 0;
  check(tailZero, id, "blob beyond len (and on failure) is zero");
  if (cls == KeyClass::Valid1) {
    uint8_t again[kRecordSize];
    check(encode(gA.rec, again) == Check::Ok && std::memcmp(again, e.data.data(), kRecordSize) == 0, id,
          "rec re-encodes to the blob");
    check(gA.mark.present && gA.mark.mark == gA.rec.hw_op_seq, id, "VALID1 mark = rec.hw_op_seq");
  } else {
    check(zeroRecord(gA.rec), id, "rec all zero unless VALID1");
  }
}

static void testRead() {
  expectKey("read/missing", absentE(), KeyClass::Missing, Check::Ok, false, 0);
  expectKey("read/error", errorE(), KeyClass::ReadError, Check::Ok, false, 0);
  expectKey("read/oversize-801", blobE(Bytes(801, 0x11)), KeyClass::ReadError, Check::Ok, false, 0);
  expectKey("read/oversize-framed", blobE(framed(1, 800, 9)), KeyClass::ReadError, Check::Ok, false, 0);
  expectKey("read/empty", blobE(Bytes()), KeyClass::Bad, Check::Short, false, 0);
  expectKey("read/short", blobE(Bytes(3, 0x4E)), KeyClass::Bad, Check::Short, false, 0);
  Bytes magic = v1(2, 4);
  magic[0] = 'X';
  expectKey("read/bad-magic", blobE(magic), KeyClass::Bad, Check::Magic, false, 0);
  expectKey("read/bad-crc", blobE(badFlip()), KeyClass::Bad, Check::Crc, false, 0);
  expectKey("read/future", blobE(framed(2, kRecordSize, 99)), KeyClass::Future, Check::Ok, false, 0);
  expectKey("read/past", blobE(framed(0, kRecordSize, 88)), KeyClass::Past, Check::Ok, false, 0);
  expectKey("read/invalid1", blobE(invalid1(50)), KeyClass::Invalid1, Check::V2, true, 50);
  expectKey("read/invalid1-size200", blobE(framed(1, 200, 77)), KeyClass::Invalid1, Check::Size, true, 77);
  expectKey("read/invalid1-size100", blobE(framed(1, 100, 77)), KeyClass::Invalid1, Check::Size, false, 0);
  expectKey("read/valid1", blobE(v1(7, 11)), KeyClass::Valid1, Check::Ok, true, 11);
  expectKey("read/valid1-i1", blobE(enc(i1Record(4, 9), "i1")), KeyClass::Valid1, Check::Ok, true, 4);

  LyingPort liar;
  readKey(liar, kKeyB, &gB);
  check(gB.cls == KeyClass::ReadError && gB.len == 0, "read/port-len-over-cap", "Ok with len > cap is READ_ERROR");

  // Independent I2 image construction agrees with the Record path.
  Record i2 = i1Record(4, 9);
  i2.record_seq = 2;
  i2.life_flags = 0;
  check(i2Patched(enc(i1Record(4, 9), "i1")) == enc(i2, "i2"), "read/i2-image-fixture", "patched == encoded I2");
}

// ---- selection harness ---------------------------------------------------

struct Want {
  Rule rule;
  State state;
  Holder holder;
  Next next;
  int report;  // -1: absent, else the mark
  int max;     // -1: absent, else the mark
};

static const char* holderName(Holder h) {
  switch (h) {
    case Holder::None: return "none";
    case Holder::A: return "A";
    case Holder::B: return "B";
    case Holder::Both: return "both";
  }
  return "?";
}

static std::string markStr(const MarkEvidence& m) {
  return m.present ? std::to_string(m.mark) : std::string("absent");
}
static std::string markStr(int m) { return m < 0 ? std::string("absent") : std::to_string(m); }
static bool markIs(const MarkEvidence& m, int want) {
  return want < 0 ? (!m.present && m.mark == 0) : (m.present && m.mark == static_cast<uint32_t>(want));
}

// Reads both keys from a fresh store, selects, and checks the invariants
// every case shares. Returns the selection.
static Selection run(const std::string& id, const Entry& a, const Entry& b) {
  FakeStore st;
  st.a = a;
  st.b = b;
  readKey(st, kKeyA, &gA);
  readKey(st, kKeyB, &gB);
  std::memcpy(&gSaveA, &gA, sizeof gA);
  std::memcpy(&gSaveB, &gB, sizeof gB);
  const Selection s = selectRecord(gA, gB, &gScratch);
  check(std::memcmp(&gSaveA, &gA, sizeof gA) == 0 && std::memcmp(&gSaveB, &gB, sizeof gB) == 0, id,
        "selection leaves both KeyReads unchanged");
  check(st.keysRead.size() == 2 && st.keysRead[0] == kKeyA && st.keysRead[1] == kKeyB, id,
        "exactly jrnl_a, then jrnl_b, read");
  check(st.a.kind == a.kind && st.a.data == a.data && st.b.kind == b.kind && st.b.data == b.data, id,
        "store unchanged");
  return s;
}

static void expectSel(const std::string& id, const Entry& a, const Entry& b, const Want& w) {
  const Selection s = run(id, a, b);
  check(s.rule == w.rule, id, std::string("rule ") + ruleName(s.rule) + " want " + ruleName(w.rule));
  check(s.state == w.state, id, std::string("state ") + stateName(s.state) + " want " + stateName(w.state));
  check(s.holder == w.holder, id, std::string("holder ") + holderName(s.holder) + " want " + holderName(w.holder));
  check(s.next == w.next, id, std::string("next ") + nextName(s.next) + " want " + nextName(w.next));
  check(markIs(s.reportMark, w.report), id, "reportMark " + markStr(s.reportMark) + " want " + markStr(w.report));
  check(markIs(s.maxMark, w.max), id, "maxMark " + markStr(s.maxMark) + " want " + markStr(w.max));
  // A holder is a VALID1 key, and its record is the one reported.
  if (s.holder == Holder::A || s.holder == Holder::Both) check(gA.cls == KeyClass::Valid1, id, "holder A is VALID1");
  if (s.holder == Holder::B || s.holder == Holder::Both) check(gB.cls == KeyClass::Valid1, id, "holder B is VALID1");
}

// ---- 2. class-pair matrix ------------------------------------------------

static void testMatrix() {
  // Representatives: M missing, E read error, B bad (CRC), F future,
  // P past, I invalid1, V valid1 idle (seq 2), Vi I1 whose I2 image is not V.
  const char* names[8] = {"M", "E", "B", "F", "P", "I", "V", "Vi"};
  const Entry e[8] = {absentE(),
                      errorE(),
                      blobE(badFlip()),
                      blobE(framed(2, kRecordSize, 99)),
                      blobE(framed(0, kRecordSize, 88)),
                      blobE(invalid1(50)),
                      blobE(v1(2, 4)),
                      blobE(enc(i1Record(4, 10), "Vi"))};
  // Row = key A, column = key B. "rule/holder" from §7.4 S1-S11, first
  // matching row; holder: - none, A, B, AB both.
  const char* want[8][8] = {
      /* M  */ {"S10/-", "S1/-", "S11/-", "S2/-", "S4/-", "S4/-", "S9/B", "S3/B"},
      /* E  */ {"S1/-", "S1/-", "S1/-", "S1/-", "S1/-", "S1/-", "S1/-", "S1/-"},
      /* B  */ {"S11/-", "S1/-", "S11/-", "S2/-", "S4/-", "S4/-", "S9/B", "S3/B"},
      /* F  */ {"S2/-", "S1/-", "S2/-", "S2/-", "S2/-", "S2/-", "S2/-", "S2/-"},
      /* P  */ {"S4/-", "S1/-", "S4/-", "S2/-", "S4/-", "S4/-", "S4/-", "S3/B"},
      /* I  */ {"S4/-", "S1/-", "S4/-", "S2/-", "S4/-", "S4/-", "S4/-", "S3/B"},
      /* V  */ {"S9/A", "S1/-", "S9/A", "S2/-", "S4/-", "S4/-", "S6/AB", "S3/B"},
      /* Vi */ {"S3/A", "S1/-", "S3/A", "S2/-", "S3/A", "S3/A", "S3/A", "S4/-"},
  };
  for (int i = 0; i < 8; ++i) {
    for (int j = 0; j < 8; ++j) {
      const std::string id = std::string("matrix/") + names[i] + "+" + names[j];
      const Selection s = run(id, e[i], e[j]);
      const char* h = s.holder == Holder::None ? "-" : s.holder == Holder::A ? "A" : s.holder == Holder::B ? "B" : "AB";
      const std::string got = std::string(ruleName(s.rule)) + "/" + h;
      check(got == want[i][j], id, "got " + got + " want " + want[i][j]);
    }
  }
}

// ---- 3. focused cases per row --------------------------------------------

static void testS1() {
  const Want w = {Rule::S1, State::ReadError, Holder::None, Next::RetryNextBoot, -1, -1};
  expectSel("S1/E+V", errorE(), blobE(v1(2, 4)), w);
  expectSel("S1/V+E", blobE(v1(2, 4)), errorE(), w);
  expectSel("S1/E+E", errorE(), errorE(), w);
  expectSel("S1/E+M", errorE(), absentE(), w);  // read error is not missing
  expectSel("S1/E+F", errorE(), blobE(framed(2, kRecordSize, 99)), w);
  expectSel("S1/Vi+E", blobE(enc(i1Record(4, 9), "i1")), errorE(), w);
  expectSel("S1/E+I50", errorE(), blobE(invalid1(50)), w);  // the read copy's mark is not the maximum
  expectSel("S1/oversize+V", blobE(Bytes(900, 0)), blobE(v1(2, 4)), w);
  // negative: missing is not a read error
  expectSel("S1-neg/M+V", absentE(), blobE(v1(2, 4)),
            Want{Rule::S9, State::Degraded, Holder::B, Next::AwaitBaseline, 4, 4});
}

static void testS2() {
  const Bytes f = framed(2, kRecordSize, 99);
  expectSel("S2/F+V", blobE(f), blobE(v1(2, 4)), Want{Rule::S2, State::Unreadable, Holder::None, Next::NeverWrite, -1, 4});
  expectSel("S2/V+F", blobE(v1(2, 4)), blobE(f), Want{Rule::S2, State::Unreadable, Holder::None, Next::NeverWrite, -1, 4});
  expectSel("S2/F+Vi", blobE(f), blobE(enc(i1Record(4, 9), "i1")),
            Want{Rule::S2, State::Unreadable, Holder::None, Next::NeverWrite, -1, 4});
  expectSel("S2/F+I50", blobE(f), blobE(invalid1(50)),
            Want{Rule::S2, State::Unreadable, Holder::None, Next::NeverWrite, -1, 50});
  expectSel("S2/F+M", blobE(f), absentE(), Want{Rule::S2, State::Unreadable, Holder::None, Next::NeverWrite, -1, -1});
  expectSel("S2/F+F-short", blobE(f), blobE(framed(255, 16, 0)),
            Want{Rule::S2, State::Unreadable, Holder::None, Next::NeverWrite, -1, -1});
  // negative: PAST is not FUTURE
  expectSel("S2-neg/P+V", blobE(framed(0, kRecordSize, 88)), blobE(v1(2, 4)),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 4, 4});
}

static void testS3() {
  const Bytes i1 = enc(i1Record(4, 9), "i1");
  const Bytes i2 = i2Patched(i1);
  const Want normB = {Rule::S3, State::Selected, Holder::B, Next::Derive, 4, 4};
  const Want initA = {Rule::S3, State::Initializing, Holder::A, Next::CompleteI2, 4, 4};
  // I2 present: the I2 record, normal.
  expectSel("S3/I1+I2", blobE(i1), blobE(i2), normB);
  expectSel("S3/I2+I1", blobE(i2), blobE(i1), Want{Rule::S3, State::Selected, Holder::A, Next::Derive, 4, 4});
  // Otherwise initializing on the I1 record.
  expectSel("S3/I1+M", blobE(i1), absentE(), initA);
  expectSel("S3/M+I1", absentE(), blobE(i1), Want{Rule::S3, State::Initializing, Holder::B, Next::CompleteI2, 4, 4});
  expectSel("S3/I1+B", blobE(i1), blobE(badFlip()), initA);
  expectSel("S3/I1+P", blobE(i1), blobE(framed(0, kRecordSize, 88)), initA);
  // An I1 record outranks INVALID1 (S3 before S4); the mark reported is
  // the selected I1's, the maximum includes the INVALID1 copy.
  expectSel("S3/I1+I50", blobE(i1), blobE(invalid1(50)),
            Want{Rule::S3, State::Initializing, Holder::A, Next::CompleteI2, 4, 50});
  // An I1 record outranks an older record with a higher record_seq.
  expectSel("S3/I1+old-seq9", blobE(i1), blobE(v1(9, 7, 3)),
            Want{Rule::S3, State::Initializing, Holder::A, Next::CompleteI2, 4, 7});
  // Not the exact I2 image: one content byte, record_seq + 2, another I1's I2.
  Record near = i1Record(4, 9);
  near.record_seq = 2;
  near.life_flags = 0;
  near.assoc_grant_rev = 10;
  expectSel("S3-neg/I1+I2-content", blobE(i1), blobE(enc(near, "near")), initA);
  Record seq3 = i1Record(4, 9);
  seq3.record_seq = 3;
  seq3.life_flags = 0;
  expectSel("S3-neg/I1+I2-seq3", blobE(i1), blobE(enc(seq3, "seq3")), initA);
  Record marked = i1Record(4, 9);
  marked.record_seq = 2;
  marked.life_flags = 0;
  marked.hw_op_seq = 6;
  expectSel("S3-neg/I1+I2-mark", blobE(i1), blobE(enc(marked, "marked")),
            Want{Rule::S3, State::Initializing, Holder::A, Next::CompleteI2, 4, 6});
  expectSel("S3-neg/I1+other-I2", blobE(i1), blobE(i2Patched(enc(i1Record(4, 11), "i1b"))), initA);
  Record fenced = i1Record(4, 9);
  fenced.record_seq = 2;
  fenced.life_flags = kLifeFenceRegression;
  pat(fenced.fence_generation, 30);
  fenced.fence_ordinal = 2;
  expectSel("S3-neg/I1+I2-flags", blobE(i1), blobE(enc(fenced, "fenced")), initA);
  // negative: both I1 -> S4; I2 alone is no I1 -> S9.
  expectSel("S3-neg/I1+I1", blobE(i1), blobE(i1),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 4, 4});
  expectSel("S3-neg/I1+I1'", blobE(i1), blobE(enc(i1Record(6, 12), "i1c")),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 6, 6});
  expectSel("S3-neg/I2+M", blobE(i2), absentE(),
            Want{Rule::S9, State::Degraded, Holder::A, Next::AwaitBaseline, 4, 4});
  // An I1 with init_incomplete but record_seq 2 is INVALID1 (V5), not I1.
  Record v5 = i1Record(4, 9);
  v5.record_seq = 2;
  Bytes v5b(kRecordSize);
  serializeUnchecked(v5, v5b.data());
  expectSel("S3-neg/V5+V", blobE(v5b), blobE(v1(2, 4)),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 4, 4});
}

static void testS4() {
  const Want w50 = {Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 50, 50};
  expectSel("S4/I50+V", blobE(invalid1(50)), blobE(v1(2, 4)), w50);
  expectSel("S4/V+I50", blobE(v1(2, 4)), blobE(invalid1(50)), w50);
  expectSel("S4/I50+M", blobE(invalid1(50)), absentE(), w50);
  expectSel("S4/I50+B", blobE(invalid1(50)), blobE(badFlip()), w50);
  expectSel("S4/I3+V4", blobE(invalid1(3)), blobE(v1(2, 4)),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 4, 4});
  expectSel("S4/P+V", blobE(framed(0, kRecordSize, 88)), blobE(v1(2, 4)),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 4, 4});
  // No CRC-correct schema-1 copy: no mark.
  expectSel("S4/P+P", blobE(framed(0, kRecordSize, 88)), blobE(framed(0, 20, 0)),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, -1, -1});
  expectSel("S4/Isize200+B", blobE(framed(1, 200, 77)), blobE(badFlip()),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 77, 77});
  expectSel("S4/Isize100+M", blobE(framed(1, 100, 77)), absentE(),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, -1, -1});
  // negative: VALID1 + BAD is S9, not S4
  expectSel("S4-neg/V+B", blobE(v1(2, 4)), blobE(badFlip()),
            Want{Rule::S9, State::Degraded, Holder::A, Next::AwaitBaseline, 4, 4});
}

static void testS5toS8() {
  const Bytes v5 = v1(5, 10, 9), v6 = v1(6, 12, 10), v7 = v1(7, 14, 11);
  // S5
  expectSel("S5/5+6", blobE(v5), blobE(v6), Want{Rule::S5, State::Selected, Holder::B, Next::Derive, 12, 12});
  expectSel("S5/6+5", blobE(v6), blobE(v5), Want{Rule::S5, State::Selected, Holder::A, Next::Derive, 12, 12});
  // record_seq decides, not the mark; the maximum stays separate.
  expectSel("S5/6m10+5m12", blobE(v1(6, 10)), blobE(v1(5, 12)),
            Want{Rule::S5, State::Selected, Holder::A, Next::Derive, 10, 12});
  expectSel("S5/max-1+max", blobE(v1(0xFFFFFFFDu, 4)), blobE(v1(0xFFFFFFFEu, 4, 10)),
            Want{Rule::S5, State::Selected, Holder::B, Next::Derive, 4, 4});
  // S6 / S7
  expectSel("S6/5=5", blobE(v5), blobE(v5), Want{Rule::S6, State::Selected, Holder::Both, Next::Derive, 10, 10});
  expectSel("S7/5!=5", blobE(v5), blobE(v1(5, 10, 10)),
            Want{Rule::S7, State::Conflict, Holder::None, Next::OperatorBaseline, 10, 10});
  expectSel("S7/5m10!=5m12", blobE(v5), blobE(v1(5, 12, 9)),
            Want{Rule::S7, State::Conflict, Holder::None, Next::OperatorBaseline, 12, 12});
  // S8, including no wrap-around between 1 and 0xFFFFFFFE
  const Want s8 = {Rule::S8, State::Inconsistent, Holder::None, Next::OperatorBaseline, 14, 14};
  expectSel("S8/5+7", blobE(v5), blobE(v7), s8);
  expectSel("S8/7+5", blobE(v7), blobE(v5), s8);
  expectSel("S8/1+max", blobE(v1(1, 4)), blobE(v1(0xFFFFFFFEu, 4, 10)),
            Want{Rule::S8, State::Inconsistent, Holder::None, Next::OperatorBaseline, 4, 4});
  expectSel("S8/max+1", blobE(v1(0xFFFFFFFEu, 4, 10)), blobE(v1(1, 4)),
            Want{Rule::S8, State::Inconsistent, Holder::None, Next::OperatorBaseline, 4, 4});
  // Generations are no tie-breaker: S5-S8 compare record_seq and bytes only.
  const Bytes g2s6 = v1gen(6, 12, 50), g2s5 = v1gen(5, 10, 50), g2s2 = v1gen(2, 4, 50);
  expectSel("gen/S5-new-gen-higher", blobE(v5), blobE(g2s6),
            Want{Rule::S5, State::Selected, Holder::B, Next::Derive, 12, 12});
  expectSel("gen/S5-old-gen-higher", blobE(g2s5), blobE(v6),
            Want{Rule::S5, State::Selected, Holder::B, Next::Derive, 12, 12});
  expectSel("gen/S7-equal-seq", blobE(v5), blobE(g2s5),
            Want{Rule::S7, State::Conflict, Holder::None, Next::OperatorBaseline, 10, 10});
  // A fresh baseline's I2 (seq 2) beside an old seq 9 is S8, not "newest generation".
  expectSel("gen/S8-baseline-vs-old", blobE(g2s2), blobE(v1(9, 7, 3)),
            Want{Rule::S8, State::Inconsistent, Holder::None, Next::OperatorBaseline, 7, 7});
}

static void testS9() {
  expectSel("S9/V+M", blobE(v1(2, 4)), absentE(), Want{Rule::S9, State::Degraded, Holder::A, Next::AwaitBaseline, 4, 4});
  // BAD contributes no mark, even with a large value at 132.
  expectSel("S9/V+B", blobE(v1(2, 4)), blobE(badFlip()),
            Want{Rule::S9, State::Degraded, Holder::A, Next::AwaitBaseline, 4, 4});
  expectSel("S9/B+V", blobE(badFlip()), blobE(v1(2, 4)),
            Want{Rule::S9, State::Degraded, Holder::B, Next::AwaitBaseline, 4, 4});
  // A survivor with a transaction not in UNRESOLVED -> R-D1 (terminal included).
  const uint8_t phases[] = {kPhaseAdmitRequested, kPhaseAuthorized, kPhaseVerified, kPhaseSelected,
                            kPhaseTrial,          kPhaseConfirmed,  kPhaseDoneFailed, kPhaseDoneRolledBack};
  for (uint8_t p : phases) {
    const std::string id = "S9/txn-phase" + std::to_string(p);
    expectSel(id + "+M", blobE(txnBlob(p)), absentE(), Want{Rule::S9, State::Degraded, Holder::A, Next::RD1, 5, 5});
    expectSel(id + "+B", blobE(badFlip()), blobE(txnBlob(p)), Want{Rule::S9, State::Degraded, Holder::B, Next::RD1, 5, 5});
  }
  // UNRESOLVED survivor -> R-D2: await a baseline.
  expectSel("S9/unresolved+M", blobE(unresolvedBlob()), absentE(),
            Want{Rule::S9, State::Degraded, Holder::A, Next::AwaitBaseline, 5, 5});
  // negatives
  expectSel("S9-neg/V+I", blobE(v1(2, 4)), blobE(invalid1(50)),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, 50, 50});
  expectSel("S9-neg/V+E", blobE(v1(2, 4)), errorE(),
            Want{Rule::S1, State::ReadError, Holder::None, Next::RetryNextBoot, -1, -1});
}

static void testS10S11() {
  expectSel("S10/M+M", absentE(), absentE(), Want{Rule::S10, State::Absent, Holder::None, Next::AwaitBaseline, -1, -1});
  const Want corrupt = {Rule::S11, State::Corrupt, Holder::None, Next::OperatorBaseline, -1, -1};
  expectSel("S11/B+B", blobE(badFlip()), blobE(badFlip()), corrupt);
  expectSel("S11/B+M", blobE(badFlip()), absentE(), corrupt);
  expectSel("S11/M+B", absentE(), blobE(badFlip()), corrupt);
  expectSel("S11/short+magic", blobE(Bytes(3, 0)), blobE(Bytes(kRecordSize, 0)), corrupt);
  // A present empty blob is BAD, not MISSING.
  expectSel("S11/empty+M", blobE(Bytes()), absentE(), corrupt);
  // negatives
  expectSel("S10-neg/M+E", absentE(), errorE(), Want{Rule::S1, State::ReadError, Holder::None, Next::RetryNextBoot, -1, -1});
  expectSel("S11-neg/B+P", blobE(badFlip()), blobE(framed(0, kRecordSize, 88)),
            Want{Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline, -1, -1});
}

int main() {
  testRead();
  testMatrix();
  testS1();
  testS2();
  testS3();
  testS4();
  testS5toS8();
  testS9();
  testS10S11();
  std::printf("journal_select: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
