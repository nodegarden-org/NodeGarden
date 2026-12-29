// Host test: the NGJ1 A/B journal write protocol W1-W5 (src/ota/journal_write.cpp,
// §7.3) over a fake journal store, then a reboot (a fresh Journal read from
// the same store) after every write and every cut.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_journal_write.cpp
//       src/ota/journal_write.cpp src/ota/journal_select.cpp
//       src/ota/journal_record.cpp -o /tmp/t && /tmp/t
//
// The fake store models what the pinned SDK guarantees and no more: a write
// call either took effect or did not, whatever it returned (IDF 4.4.7
// nvs_set_blob writes flash itself, nvs_commit only checks the handle, and
// ESP_ERR_NVS_REMOVE_FAILED means "written although an error"), and a cut
// leaves the target key old, new, BAD (torn) or missing. Physical NVS
// power-loss and GC behaviour is not modelled (F1-E).
//
// Expectations are written from the contract tables, not taken from the
// code under test:
// 1. Gate: 30 journal states x 4 write kinds; allowed -> the W2 target,
//    refused -> nothing written, store and view unchanged (two I1 records:
//    Basis::LocalRecovery, C-3).
// 2. Normal path (W4): the exact committed bytes (record_seq, I1/I2 image),
//    one write to the target only, the in-RAM view equal to a reboot, and
//    the reboot selection (S5 / S3 initializing / S3 normal).
// 3. Faults (W3/W4/W5): failed write with and without effect, torn and
//    missing results, write reported OK but not stored or corrupted,
//    read-back and re-read errors, the other key changing; then the latch.
//    Then the baseline postcondition (C-3): two I1 records refused before
//    any NVS call; legal inconsistent states still baseline; a fresh R over
//    an old I2 completes; a replayed R (forbidden caller input) is never
//    DURABLE.
// 4. Cuts: every allowed write with the target left old, new, BAD or missing,
//    then the reboot selection.
// 5. W1 (record_seq bound, encode failures), R-D1 shape, baseline marks,
//    sequences (absent -> I1 -> I2 -> transition) and the S1 latch.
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
#include "ota/journal_record.h"
#include "ota/journal_select.h"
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
    if (failures <= 80) std::printf("FAIL %-44s %s\n", id.c_str(), what.c_str());
  }
}

typedef std::vector<uint8_t> Bytes;

// ---- record builders (as test_journal_select.cpp) -----------------------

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

static Record i2Of(Record r) {
  r.record_seq += 1;
  r.life_flags = static_cast<uint16_t>(r.life_flags & ~kLifeInitIncomplete);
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

static void putLe32(Bytes& b, size_t at, uint32_t v) {
  for (int i = 0; i < 4; ++i) b[at + i] = static_cast<uint8_t>(v >> (8 * i));
}

static Bytes framed(uint8_t schema) {  // FUTURE (2) / PAST (0)
  Bytes b = enc(idleR(5));
  b[4] = schema;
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

static Bytes invalid1Init(uint32_t mark) {  // an I1 that fails V2 (baseline_id 0)
  Record r = i1Of(idleR(0, mark));
  std::memset(r.baseline_id, 0, sizeof r.baseline_id);
  Bytes b(kRecordSize);
  serializeUnchecked(r, b.data());
  return b;
}

static const Bytes kSetupBad(12, 0x33);  // BAD (Short); differs from every torn result below

// ---- fake store -----------------------------------------------------------

enum class Fault {
  None,            // stored, true
  FailNoEffect,    // nothing stored, false
  FailWithEffect,  // stored, false (REMOVE_FAILED, or a commit error after the set)
  FailStore,       // `stored` (or missing) is left, false
  OkNoEffect,      // nothing stored, true
  OkStore,         // `stored` (or missing) is left, true
  FailTouchOther,  // nothing stored, the OTHER key disappears, false
  FailLoseOther,   // stored, the OTHER key disappears, false
};

static int keyIndex(const char* key) {
  if (std::strcmp(key, kKeyA) == 0) return 0;
  if (std::strcmp(key, kKeyB) == 0) return 1;
  return -1;
}

struct Snap {
  bool present[2];
  Bytes val[2];
  bool operator==(const Snap& o) const {
    return present[0] == o.present[0] && present[1] == o.present[1] && val[0] == o.val[0] && val[1] == o.val[1];
  }
};

struct FakeStore : JournalStore {
  bool present[2] = {false, false};
  Bytes val[2];
  bool readErr[2] = {false, false};
  int failRead[2] = {-1, -1};  // readBlob calls (counted from arm()) that fail
  int readCalls = 0;
  Fault fault = Fault::None;
  Bytes stored;
  bool storedMissing = false;
  int writes = 0, writeKey = -1, foreign = 0;
  size_t writeLen = 0;

  virtual ~FakeStore() {}
  void put(int i, const Bytes& v) {
    present[i] = true;
    val[i] = v;
  }
  void erase(int i) {
    present[i] = false;
    val[i].clear();
  }
  void leave(int i) {
    if (storedMissing) erase(i);
    else put(i, stored);
  }
  void arm() {
    readCalls = 0;
    writes = 0;
    writeKey = -1;
  }
  Snap snap() const {
    Snap s = {{present[0], present[1]}, {val[0], val[1]}};
    return s;
  }

  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override {
    const int i = keyIndex(key);
    if (i < 0) {
      ++foreign;
      return ReadStatus::NotFound;
    }
    const int call = readCalls++;
    std::memset(buf, 0xEE, cap);  // what a port leaves behind is readKey's to discard
    if (readErr[i] || call == failRead[0] || call == failRead[1]) return ReadStatus::Error;
    if (!present[i]) return ReadStatus::NotFound;
    if (val[i].size() > cap) return ReadStatus::Error;
    if (!val[i].empty()) std::memcpy(buf, val[i].data(), val[i].size());
    *len = val[i].size();
    return ReadStatus::Ok;
  }

  bool writeBlob(const char* key, const uint8_t* buf, size_t len) override {
    const int i = keyIndex(key);
    if (i < 0) {
      ++foreign;
      return false;
    }
    ++writes;
    writeKey = i;
    writeLen = len;
    const Bytes v(buf, buf + len);
    switch (fault) {
      case Fault::None: put(i, v); return true;
      case Fault::FailNoEffect: return false;
      case Fault::FailWithEffect: put(i, v); return false;
      case Fault::FailStore: leave(i); return false;
      case Fault::OkNoEffect: return true;
      case Fault::OkStore: leave(i); return true;
      case Fault::FailTouchOther: erase(1 - i); return false;
      case Fault::FailLoseOther:
        put(i, v);
        erase(1 - i);
        return false;
    }
    return false;
  }
};

// ---- helpers --------------------------------------------------------------

typedef std::unique_ptr<Journal> JournalPtr;

static JournalPtr boot(FakeStore& s) {
  JournalPtr j(new Journal());  // zeroed, as static storage at boot
  loadJournal(s, j.get());
  return j;
}

static bool sameMark(const MarkEvidence& x, const MarkEvidence& y) { return x.present == y.present && x.mark == y.mark; }

static bool sameSel(const Selection& x, const Selection& y) {
  return x.rule == y.rule && x.state == y.state && x.holder == y.holder && x.next == y.next &&
         sameMark(x.reportMark, y.reportMark) && sameMark(x.maxMark, y.maxMark);
}

static bool sameView(const Journal& x, const Journal& y) {
  for (int k = 0; k < 2; ++k) {
    const KeyRead& a = x.key[k];
    const KeyRead& b = y.key[k];
    if (a.cls != b.cls || a.check != b.check || a.len != b.len || std::memcmp(a.blob, b.blob, kRecordSize) != 0 ||
        !sameMark(a.mark, b.mark))
      return false;
  }
  return sameSel(x.sel, y.sel);
}

static const char* holderName(Holder h) {
  switch (h) {
    case Holder::None: return "none";
    case Holder::A: return "A";
    case Holder::B: return "B";
    case Holder::Both: return "both";
  }
  return "?";
}

static int hIndex(Holder h) { return h == Holder::B ? 1 : 0; }

static std::string selStr(const Selection& s) {
  return std::string(ruleName(s.rule)) + "/" + stateName(s.state) + "/" + holderName(s.holder) + "/" + nextName(s.next);
}

struct Expect {
  Rule rule;
  State state;
  Holder holder;
};

static void expectSel(const std::string& id, const Selection& s, const Expect& e) {
  check(s.rule == e.rule && s.state == e.state && s.holder == e.holder, id,
        "selection " + selStr(s) + ", expected " + ruleName(e.rule) + "/" + stateName(e.state) + "/" + holderName(e.holder));
}

static std::string resStr(const WriteResult& r) {
  return std::string(durabilityName(r.outcome)) + "/" + basisName(r.basis) + "/" + holderName(r.target) + "/" + checkName(r.check);
}

static void expectRes(const std::string& id, const WriteResult& r, Durability o, Basis b) {
  check(r.outcome == o && r.basis == b, id, "result " + resStr(r) + ", expected " + durabilityName(o) + "/" + basisName(b));
}

// ---- the journal states -----------------------------------------------------

enum Kind { kT, kRd1, kI1, kI2, kKinds };
static const char* const kKindName[kKinds] = {"transition", "rd1", "i1", "i2"};

struct Case {
  const char* name;
  void (*setup)(FakeStore&);
  Expect sel;
  Holder target[kKinds];  // None: refused
  Expect cutBad, cutMissing;  // reboot after a cut leaving the target BAD / missing
};

static Record i1A() { return i1Of(idleR(0, 4)); }
static Record i1B() {
  Record r = idleR(0, 7);
  pat(r.baseline_id, 30);
  return i1Of(r);
}
static Record protoErr() {
  Record r = valid(kPhaseAuthorized, 3);
  r.life_flags = kLifeProtocolError;
  return r;
}

static const Holder N = Holder::None, A = Holder::A, B = Holder::B;
#define E(r, s, h) \
  { Rule::r, State::s, Holder::h }

static const Case kCases[] = {
    {"s5_b", [](FakeStore& s) { s.put(0, enc(idleR(4))); s.put(1, enc(idleR(5))); },
     E(S5, Selected, B), {A, N, A, N}, E(S9, Degraded, B), E(S9, Degraded, B)},
    {"s5_a_active", [](FakeStore& s) { s.put(0, enc(valid(kPhaseAuthorized, 7))); s.put(1, enc(idleR(6))); },
     E(S5, Selected, A), {B, N, N, N}, E(S9, Degraded, A), E(S9, Degraded, A)},
    {"s6", [](FakeStore& s) { s.put(0, enc(idleR(5))); s.put(1, enc(idleR(5))); },
     E(S6, Selected, Both), {A, N, A, N}, E(S9, Degraded, B), E(S9, Degraded, B)},
    {"s3_normal", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, enc(i2Of(i1A()))); },
     E(S3, Selected, B), {A, N, A, N}, E(S9, Degraded, B), E(S9, Degraded, B)},
    {"sel_unresolved",
     [](FakeStore& s) { s.put(0, enc(unresolvedOf(valid(kPhaseAuthorized, 9), kUnresUnclassified))); s.put(1, enc(idleR(8))); },
     E(S5, Selected, A), {B, N, B, N}, E(S9, Degraded, A), E(S9, Degraded, A)},
    {"sel_protocol_error", [](FakeStore& s) { s.put(0, enc(protoErr())); s.put(1, enc(idleR(2))); },
     E(S5, Selected, A), {B, N, B, N}, E(S9, Degraded, A), E(S9, Degraded, A)},
    {"deg_rd1", [](FakeStore& s) { s.put(0, enc(valid(kPhaseDoneRolledBack, 6))); },
     E(S9, Degraded, A), {N, B, N, N}, E(S9, Degraded, A), E(S9, Degraded, A)},
    {"deg_rd1_b", [](FakeStore& s) { s.put(0, kSetupBad); s.put(1, enc(valid(kPhaseTrial, 3))); },
     E(S9, Degraded, B), {N, A, N, N}, E(S9, Degraded, B), E(S9, Degraded, B)},
    {"deg_idle", [](FakeStore& s) { s.put(0, enc(idleR(5))); },
     E(S9, Degraded, A), {N, N, B, N}, E(S9, Degraded, A), E(S9, Degraded, A)},
    {"deg_unresolved", [](FakeStore& s) { s.put(1, enc(unresolvedOf(valid(kPhaseSelected, 4), kUnresUnclassified))); },
     E(S9, Degraded, B), {N, N, A, N}, E(S9, Degraded, B), E(S9, Degraded, B)},
    {"absent", [](FakeStore&) {},
     E(S10, Absent, None), {N, N, A, N}, E(S11, Corrupt, None), E(S10, Absent, None)},
    {"corrupt_bad_bad", [](FakeStore& s) { s.put(0, kSetupBad); s.put(1, Bytes(20, 0x44)); },
     E(S11, Corrupt, None), {N, N, A, N}, E(S11, Corrupt, None), E(S11, Corrupt, None)},
    {"corrupt_bad_missing", [](FakeStore& s) { s.put(0, kSetupBad); },
     E(S11, Corrupt, None), {N, N, B, N}, E(S11, Corrupt, None), E(S11, Corrupt, None)},
    {"conflict", [](FakeStore& s) { s.put(0, enc(idleR(5, 4))); s.put(1, enc(idleR(5, 6))); },
     E(S7, Conflict, None), {N, N, A, N}, E(S9, Degraded, B), E(S9, Degraded, B)},
    {"s8_a_older", [](FakeStore& s) { s.put(0, enc(idleR(3))); s.put(1, enc(idleR(9))); },
     E(S8, Inconsistent, None), {N, N, A, N}, E(S9, Degraded, B), E(S9, Degraded, B)},
    {"s8_b_older", [](FakeStore& s) { s.put(0, enc(idleR(9))); s.put(1, enc(idleR(3))); },
     E(S8, Inconsistent, None), {N, N, B, N}, E(S9, Degraded, A), E(S9, Degraded, A)},
    {"s4_invalid1", [](FakeStore& s) { s.put(0, enc(idleR(5))); s.put(1, invalid1(50, 6)); },
     E(S4, Inconsistent, None), {N, N, B, N}, E(S9, Degraded, A), E(S9, Degraded, A)},
    {"s4_past_missing", [](FakeStore& s) { s.put(1, framed(0)); },
     E(S4, Inconsistent, None), {N, N, A, N}, E(S4, Inconsistent, None), E(S4, Inconsistent, None)},
    // Two VALID1 I1 records (C-3): no write at all; I1 refused as LocalRecovery.
    {"s4_both_init", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, enc(i1B())); },
     E(S4, Inconsistent, None), {N, N, N, N}, E(S4, Inconsistent, None), E(S4, Inconsistent, None)},
    {"s4_both_init_rev", [](FakeStore& s) { s.put(0, enc(i1B())); s.put(1, enc(i1A())); },
     E(S4, Inconsistent, None), {N, N, N, N}, E(S4, Inconsistent, None), E(S4, Inconsistent, None)},
    {"s4_both_init_same", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, enc(i1A())); },
     E(S4, Inconsistent, None), {N, N, N, N}, E(S4, Inconsistent, None), E(S4, Inconsistent, None)},
    // An INVALID1 copy with init_incomplete is not an I1 record: legal S4.
    {"s4_invalid1_init", [](FakeStore& s) { s.put(0, invalid1Init(40)); s.put(1, enc(idleR(5))); },
     E(S4, Inconsistent, None), {N, N, A, N}, E(S9, Degraded, B), E(S9, Degraded, B)},
    {"s4_two_invalid1_init", [](FakeStore& s) { s.put(0, invalid1Init(40)); s.put(1, invalid1Init(41)); },
     E(S4, Inconsistent, None), {N, N, A, N}, E(S4, Inconsistent, None), E(S4, Inconsistent, None)},
    {"init_missing", [](FakeStore& s) { s.put(0, enc(i1A())); },
     E(S3, Initializing, A), {N, N, N, B}, E(S3, Initializing, A), E(S3, Initializing, A)},
    {"init_bad", [](FakeStore& s) { s.put(0, kSetupBad); s.put(1, enc(i1A())); },
     E(S3, Initializing, B), {N, N, N, A}, E(S3, Initializing, B), E(S3, Initializing, B)},
    {"init_old", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, enc(idleR(9))); },
     E(S3, Initializing, A), {N, N, N, B}, E(S3, Initializing, A), E(S3, Initializing, A)},
    {"init_invalid1", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, invalid1(9, 3)); },
     E(S3, Initializing, A), {N, N, N, B}, E(S3, Initializing, A), E(S3, Initializing, A)},
    {"read_error", [](FakeStore& s) { s.put(0, enc(idleR(4))); s.readErr[0] = true; s.put(1, enc(idleR(5))); },
     E(S1, ReadError, None), {N, N, N, N}, E(S1, ReadError, None), E(S1, ReadError, None)},
    {"future", [](FakeStore& s) { s.put(0, framed(2)); s.put(1, enc(idleR(5))); },
     E(S2, Unreadable, None), {N, N, N, N}, E(S2, Unreadable, None), E(S2, Unreadable, None)},
    {"future_init", [](FakeStore& s) { s.put(0, framed(2)); s.put(1, enc(i1A())); },
     E(S2, Unreadable, None), {N, N, N, N}, E(S2, Unreadable, None), E(S2, Unreadable, None)},
};
static const size_t kNumCases = sizeof kCases / sizeof kCases[0];

// The baseline record R (§5.5.4) a caller would build: new baseline_id,
// hw_op_seq above every mark used in the states above.
static Record baselineR() {
  Record r = idleR(0, 200);
  pat(r.baseline_id, 77);
  r.baseline_floor = 150;
  return r;
}

// The record a caller would hand to `kind` in journal j (any valid record
// will do where the gate must refuse).
static Record callerRecord(Kind kind, const Journal& j) {
  const bool holds = j.sel.holder != Holder::None;
  const Record cur = holds ? j.key[hIndex(j.sel.holder)].rec : idleR(5);
  if (kind == kI1) return baselineR();
  // The held record wrapped as R-D1 asks, whatever its phase: an idle or
  // UNRESOLVED survivor must be refused by the gate, not by encode().
  if (kind == kRd1) return unresolvedOf(holds ? cur : valid(kPhaseSelected, 5), kUnresJournalDegraded);
  Record next = cur;
  next.assoc_grant_rev += 1;  // a diagnostic field: any valid change will do
  next.record_seq = 777;      // ignored: the writer sets record_seq
  return next;
}

static WriteResult run(Kind kind, FakeStore& s, Journal* j, const Record& r) {
  switch (kind) {
    case kT: return writeTransition(s, j, r);
    case kRd1: return writeDegradedUnresolved(s, j, r);
    case kI1: return writeBaselineI1(s, j, r);
    case kI2:
    case kKinds: break;
  }
  return completeI2(s, j);
}

// The bytes the contract says `kind` commits (§7.3 W1, §5.5.4 I1/I2).
static Bytes expectedBytes(Kind kind, const Journal& before, const Record& r) {
  if (kind == kI1) return enc(i1Of(r));
  const Record& cur = before.key[hIndex(before.sel.holder)].rec;
  if (kind == kI2) return enc(i2Of(cur));
  Record n = r;
  n.record_seq = cur.record_seq + 1;
  return enc(n);
}

// Reboot selection after the record is durable.
static Expect durableSel(Kind kind, Holder target) {
  if (kind == kI1) {
    Expect e = {Rule::S3, State::Initializing, target};
    return e;
  }
  Expect e = {kind == kI2 ? Rule::S3 : Rule::S5, State::Selected, target};
  return e;
}

// ---- 1 + 2: gate and normal path -------------------------------------------

static void testGateAndNormal() {
  for (size_t ci = 0; ci < kNumCases; ++ci) {
    const Case& c = kCases[ci];
    {
      FakeStore s;
      c.setup(s);
      JournalPtr j = boot(s);
      expectSel(std::string("setup/") + c.name, j->sel, c.sel);
      check(j->blocked == (c.sel.rule == Rule::S1), std::string("setup/") + c.name, "blocked iff S1");
    }
    for (int k = 0; k < kKinds; ++k) {
      const Kind kind = static_cast<Kind>(k);
      const std::string id = std::string(c.name) + "/" + kKindName[k];
      FakeStore s;
      c.setup(s);
      JournalPtr j = boot(s);
      const JournalPtr before(new Journal(*j));
      const Snap s0 = s.snap();
      const Record r = callerRecord(kind, *j);
      s.arm();
      const WriteResult res = run(kind, s, j.get(), r);
      check(s.foreign == 0, id, "only jrnl_a / jrnl_b are touched");
      const Holder t = c.target[k];
      if (t == Holder::None) {
        // Two I1 records (C-3): the baseline gets its own reason, never retried
        // on the other key; everything else is a plain refusal.
        const bool twoI1 = kind == kI1 && std::strncmp(c.name, "s4_both_init", 12) == 0;
        expectRes(id, res, Durability::DefiniteNotWritten, twoI1 ? Basis::LocalRecovery : Basis::Refused);
        check(res.target == Holder::None, id, "refused before W2: no target");
        check(s.writes == 0 && s.readCalls == 0, id, "refused: no write, no read");
        check(s.snap() == s0, id, "refused: store unchanged");
        check(sameView(*j, *before) && j->blocked == before->blocked, id, "refused: view unchanged");
        continue;
      }
      expectRes(id, res, Durability::Durable, Basis::W4);
      check(res.target == t, id, std::string("target ") + holderName(res.target) + ", expected " + holderName(t));
      check(s.writes == 1 && s.writeKey == hIndex(t) && s.writeLen == kRecordSize, id, "one 752-byte write, to the target");
      check(s.readCalls == 1, id, "W4 reads the target once");
      const int ti = hIndex(t);
      check(s.present[1 - ti] == s0.present[1 - ti] && s.val[1 - ti] == s0.val[1 - ti], id, "the other key is unchanged");
      check(s.present[ti] && s.val[ti] == expectedBytes(kind, *before, r), id, "committed bytes = the contract's record");
      JournalPtr rb = boot(s);
      check(sameView(*j, *rb), id, "view after the write = view after a reboot");
      expectSel(id + "/reboot", rb->sel, durableSel(kind, t));
      check(!j->blocked, id, "not blocked");
    }
  }
}

// ---- 3: faults -------------------------------------------------------------

struct Torn {
  const char* name;
  bool missing;
  Bytes (*make)(const Bytes& image);
};
static const Torn kTorn[] = {
    {"short", false, [](const Bytes&) { return Bytes(10, 0x5a); }},
    {"empty", false, [](const Bytes&) { return Bytes(); }},
    {"half", false, [](const Bytes& n) { return Bytes(n.begin(), n.begin() + 400); }},
    {"751", false, [](const Bytes& n) { return Bytes(n.begin(), n.begin() + 751); }},
    {"crc", false, [](const Bytes& n) { Bytes b = n; b[300] ^= 0x10; return b; }},
    {"missing", true, [](const Bytes&) { return Bytes(); }},
};

// Every write kind every state allows, with every fault.
static void testFaults() {
  for (size_t ci = 0; ci < kNumCases; ++ci) {
    const Case& c = kCases[ci];
    for (int k = 0; k < kKinds; ++k) {
      if (c.target[k] == Holder::None) continue;
      const Kind kind = static_cast<Kind>(k);
      const Holder t = c.target[k];
      const int ti = hIndex(t);
      const std::string base = std::string(c.name) + "/" + kKindName[k] + "/";

      // One run with a fault; returns the store, the journal and the result.
      struct Run {
        FakeStore s;
        JournalPtr j, before;
        Snap s0;
        Bytes image;
        WriteResult res;
      };
      auto go = [&](Fault f, const Torn* torn, int fr0, int fr1) {
        std::unique_ptr<Run> x(new Run());
        c.setup(x->s);
        x->j = boot(x->s);
        x->before.reset(new Journal(*x->j));
        x->s0 = x->s.snap();
        const Record r = callerRecord(kind, *x->j);
        x->image = expectedBytes(kind, *x->j, r);
        x->s.fault = f;
        if (torn) {
          x->s.stored = torn->make(x->image);
          x->s.storedMissing = torn->missing;
        }
        x->s.arm();
        x->s.failRead[0] = fr0;
        x->s.failRead[1] = fr1;
        x->res = run(kind, x->s, x->j.get(), r);
        x->s.failRead[0] = x->s.failRead[1] = -1;
        return x;
      };
      auto afterUncertain = [&](const std::string& id, Run& x) {
        check(x.j->blocked, id, "UNCERTAIN blocks this boot");
        const Snap held = x.s.snap();
        for (int k2 = 0; k2 < kKinds; ++k2) {
          x.s.arm();
          x.s.fault = Fault::None;
          const WriteResult again = run(static_cast<Kind>(k2), x.s, x.j.get(), callerRecord(static_cast<Kind>(k2), *x.j));
          check(again.outcome == Durability::DefiniteNotWritten && again.basis == Basis::Refused && x.s.writes == 0, id,
                std::string("after UNCERTAIN ") + kKindName[k2] + " is refused");
        }
        check(x.s.snap() == held, id, "after UNCERTAIN nothing more is written");
      };

      {  // W3 error, nothing written: W5 sees both keys unchanged.
        const std::string id = base + "fail_no_effect";
        std::unique_ptr<Run> x = go(Fault::FailNoEffect, nullptr, -1, -1);
        expectRes(id, x->res, Durability::DefiniteNotWritten, Basis::W5);
        check(x->s.readCalls == 2, id, "W4 skipped, W5 reads both keys");
        check(x->s.snap() == x->s0, id, "store unchanged");
        check(sameView(*x->j, *x->before) && !x->j->blocked, id, "previous selection kept, not blocked");
        JournalPtr rb = boot(x->s);
        check(sameSel(rb->sel, x->before->sel), id, "reboot: the previous selection");
      }
      {  // W3 error although written (REMOVE_FAILED; commit error after the set).
        const std::string id = base + "fail_with_effect";
        std::unique_ptr<Run> x = go(Fault::FailWithEffect, nullptr, -1, -1);
        expectRes(id, x->res, Durability::Durable, Basis::W5);
        check(x->s.val[ti] == x->image, id, "the new record is committed");
        JournalPtr rb = boot(x->s);
        check(sameView(*x->j, *rb), id, "view = reboot");
        expectSel(id + "/reboot", rb->sel, durableSel(kind, t));
      }
      for (const Torn& tn : kTorn) {  // W3 error, the target torn or erased.
        for (int okv = 0; okv < 2; ++okv) {
          const std::string id = base + (okv ? "ok_" : "fail_") + "torn_" + tn.name;
          std::unique_ptr<Run> x = go(okv ? Fault::OkStore : Fault::FailStore, &tn, -1, -1);
          const bool unchanged = tn.missing && !x->s0.present[ti];
          check(x->s.readCalls == (okv ? 3 : 2), id, okv ? "W4 then W5 (both keys)" : "W5 reads both keys");
          if (unchanged) {
            expectRes(id, x->res, Durability::DefiniteNotWritten, Basis::W5);
            check(!x->j->blocked, id, "not blocked");
          } else {
            expectRes(id, x->res, Durability::Uncertain, Basis::W5);
            afterUncertain(id, *x);
          }
          JournalPtr rb = boot(x->s);
          check(sameView(*x->j, *rb), id, "view = reboot");
          expectSel(id + "/reboot", rb->sel, tn.missing ? c.cutMissing : c.cutBad);
        }
      }
      {  // W3 reported OK, nothing stored: W4 differs, W5 unchanged.
        const std::string id = base + "ok_no_effect";
        std::unique_ptr<Run> x = go(Fault::OkNoEffect, nullptr, -1, -1);
        expectRes(id, x->res, Durability::DefiniteNotWritten, Basis::W5);
        check(x->s.readCalls == 3, id, "W4 then W5");
        check(x->s.snap() == x->s0 && sameView(*x->j, *x->before), id, "unchanged");
      }
      {  // W4 read error, W5 reads the new record.
        const std::string id = base + "w4_read_error";
        std::unique_ptr<Run> x = go(Fault::None, nullptr, 0, -1);
        expectRes(id, x->res, Durability::Durable, Basis::W5);
        JournalPtr rb = boot(x->s);
        check(sameView(*x->j, *rb), id, "view = reboot");
        expectSel(id + "/reboot", rb->sel, durableSel(kind, t));
      }
      {  // W4 and the W5 read of the target fail: S1, nothing proven.
        const std::string id = base + "w4_w5_read_error";
        std::unique_ptr<Run> x = go(Fault::None, nullptr, 0, 1 + ti);
        expectRes(id, x->res, Durability::Uncertain, Basis::W5);
        check(x->j->sel.rule == Rule::S1, id, "W5 selection S1");
        afterUncertain(id, *x);
      }
      {  // W3 error and the W5 read of the other key fails: S1.
        const std::string id = base + "w5_other_read_error";
        std::unique_ptr<Run> x = go(Fault::FailNoEffect, nullptr, 1 - ti, -1);
        expectRes(id, x->res, Durability::Uncertain, Basis::W5);
        afterUncertain(id, *x);
      }
      {  // W3 error and the W5 read of the target fails: S1.
        const std::string id = base + "w5_target_read_error";
        std::unique_ptr<Run> x = go(Fault::FailNoEffect, nullptr, ti, -1);
        expectRes(id, x->res, Durability::Uncertain, Basis::W5);
        afterUncertain(id, *x);
      }
      {  // The other key changed although never written: not "unchanged".
        const std::string id = base + "other_key_changed";
        std::unique_ptr<Run> x = go(Fault::FailTouchOther, nullptr, -1, -1);
        if (x->s0.present[1 - ti]) {
          expectRes(id, x->res, Durability::Uncertain, Basis::W5);
          afterUncertain(id, *x);
        } else {
          expectRes(id, x->res, Durability::DefiniteNotWritten, Basis::W5);
        }
      }
      {  // Written, but the other key is gone: the new record survives only as a
         // degraded copy (not selected normally) unless it is an I1 (S3).
        const std::string id = base + "written_other_lost";
        std::unique_ptr<Run> x = go(Fault::FailLoseOther, nullptr, -1, -1);
        const bool selected = kind == kI1 || !x->s0.present[1 - ti];
        expectRes(id, x->res, selected ? Durability::Durable : Durability::Uncertain, Basis::W5);
        if (!selected) {
          check(x->j->sel.state == State::Degraded && x->j->sel.holder == t, id, "the new record is only a degraded survivor");
          afterUncertain(id, *x);
        }
      }
    }
  }
}

// ---- 3b: baseline postcondition, two I1 records, replay (C-3) -------------

// The R of a different, fresh Hub decision: a baseline_id no record above holds.
static Record freshR(int id) {
  Record r = baselineR();
  pat(r.baseline_id, id);
  return r;
}

// Two VALID1 I1 records (§7.4 S4, C-3), both orders and identical copies:
// a fresh operator baseline is refused before any NVS call, distinguishably,
// without a target, a latch or a retry on the other key.
static void testTwoI1() {
  struct TwoCase {
    const char* name;
    Record a, b;
  };
  const TwoCase cases[] = {{"x_y", i1A(), i1B()}, {"y_x", i1B(), i1A()}, {"x_x", i1A(), i1A()}};
  for (const TwoCase& tc : cases) {
    const std::string id = std::string("two_i1/") + tc.name;
    FakeStore s;
    s.put(0, enc(tc.a));
    s.put(1, enc(tc.b));
    JournalPtr j = boot(s);
    expectSel(id + "/setup", j->sel, E(S4, Inconsistent, None));
    const JournalPtr before(new Journal(*j));
    const Snap s0 = s.snap();
    Record low = freshR(91);
    low.hw_op_seq = 0;  // below every mark: the two-I1 reason still comes first
    low.baseline_floor = 0;
    const Record zs[] = {freshR(90), low, freshR(90)};  // the third: an immediate retry
    for (const Record& z : zs) {
      for (int f = 0; f < 2; ++f) {  // also with a store that would fail with effect
        s.fault = f ? Fault::FailWithEffect : Fault::None;
        s.arm();
        const WriteResult res = writeBaselineI1(s, j.get(), z);
        expectRes(id, res, Durability::DefiniteNotWritten, Basis::LocalRecovery);
        check(res.target == Holder::None && res.check == Check::Ok, id, "no target, no check");
        check(s.writes == 0 && s.readCalls == 0, id, "no set_blob, no commit, no read");
        check(s.snap() == s0 && sameView(*j, *before), id, "store and view unchanged");
        check(!j->blocked, id, "not latched");
      }
    }
    s.fault = Fault::None;
    s.arm();
    check(completeI2(s, j.get()).basis == Basis::Refused, id, "no I2 from either I1");
    check(writeTransition(s, j.get(), j->key[0].rec).basis == Basis::Refused, id, "no transition");
    check(writeDegradedUnresolved(s, j.get(), unresolvedOf(valid(kPhaseSelected, 5), kUnresJournalDegraded)).basis ==
              Basis::Refused,
          id, "no R-D1");
    check(s.writes == 0 && s.snap() == s0, id, "nothing written by any entry point");
    JournalPtr rb = boot(s);
    expectSel(id + "/reboot", rb->sel, E(S4, Inconsistent, None));
  }
}

// Legal S4 / S8 states keep their operator baseline: I1 leaves initializing
// on the I1 key and I2 completes it, normally.
static void testLegalInconsistent() {
  for (size_t ci = 0; ci < kNumCases; ++ci) {
    const Case& c = kCases[ci];
    if (c.sel.state != State::Inconsistent || c.target[kI1] == Holder::None) continue;
    const std::string id = std::string("legal_s4/") + c.name;
    const Holder t = c.target[kI1];
    const Holder o = t == Holder::A ? Holder::B : Holder::A;
    const Record r = freshR(92);
    FakeStore s;
    c.setup(s);
    JournalPtr j = boot(s);
    expectRes(id + "/i1", writeBaselineI1(s, j.get(), r), Durability::Durable, Basis::W4);
    expectSel(id + "/i1", j->sel, durableSel(kI1, t));
    expectRes(id + "/i2", completeI2(s, j.get()), Durability::Durable, Basis::W4);
    expectSel(id + "/i2", j->sel, durableSel(kI2, o));
    check(s.val[hIndex(t)] == enc(i1Of(r)) && s.val[hIndex(o)] == enc(i2Of(i1Of(r))), id, "I1(R), then I2(R)");
    JournalPtr rb = boot(s);
    check(sameView(*j, *rb), id, "view = reboot");
  }
}

// A fresh baseline (new baseline_id) over a key holding an old I2: the I1
// is selected (initializing), DURABLE by W4 or W5, and I2 completes it.
// Also absent -> I1 -> I2 with a fresh R.
static void testFreshBaseline() {
  const Record old = freshR(60);
  const Record r = freshR(61);
  for (int viaW5 = 0; viaW5 < 2; ++viaW5) {
    const std::string id = viaW5 ? "fresh_over_i2/w5" : "fresh_over_i2/w4";
    FakeStore s;
    s.put(1, enc(i2Of(i1Of(old))));
    JournalPtr j = boot(s);
    expectSel(id + "/setup", j->sel, E(S9, Degraded, B));
    if (viaW5) s.fault = Fault::FailWithEffect;
    expectRes(id, writeBaselineI1(s, j.get(), r), Durability::Durable, viaW5 ? Basis::W5 : Basis::W4);
    expectSel(id, j->sel, E(S3, Initializing, A));
    s.fault = Fault::None;
    expectRes(id + "/i2", completeI2(s, j.get()), Durability::Durable, Basis::W4);
    expectSel(id + "/i2", j->sel, E(S3, Selected, B));
    check(s.val[0] == enc(i1Of(r)) && s.val[1] == enc(i2Of(i1Of(r))), id, "jrnl_a = I1(R), jrnl_b = I2(R)");
  }
  FakeStore s;
  JournalPtr j = boot(s);
  expectRes("fresh_absent/i1", writeBaselineI1(s, j.get(), r), Durability::Durable, Basis::W4);
  expectSel("fresh_absent/i1", j->sel, E(S3, Initializing, A));
  expectRes("fresh_absent/i2", completeI2(s, j.get()), Durability::Durable, Basis::W4);
  expectSel("fresh_absent/i2", j->sel, E(S3, Selected, B));
}

// W4 needs the exact bytes, not just "a record is selected at the target":
// write reported OK, but the target holds another VALID1 record that the
// selector would pick there.
static void testW4ExactBytes() {
  {
    const std::string id = "w4_bytes/transition";
    FakeStore s;
    s.put(0, enc(idleR(4)));
    s.put(1, enc(idleR(5)));
    JournalPtr j = boot(s);
    Record next = j->key[1].rec;
    next.assoc_grant_rev += 1;
    s.fault = Fault::OkStore;
    s.stored = enc(idleR(6));  // seq 6 at jrnl_a, not the image
    const WriteResult res = writeTransition(s, j.get(), next);
    expectRes(id, res, Durability::Uncertain, Basis::W5);
    expectSel(id, j->sel, E(S5, Selected, A));
    check(j->blocked, id, "UNCERTAIN blocks this boot");
  }
  {
    const std::string id = "w4_bytes/i1";
    FakeStore s;
    JournalPtr j = boot(s);
    s.fault = Fault::OkStore;
    s.stored = enc(i1Of(freshR(93)));  // an I1, but of another R
    const WriteResult res = writeBaselineI1(s, j.get(), freshR(94));
    expectRes(id, res, Durability::Uncertain, Basis::W5);
    expectSel(id, j->sel, E(S3, Initializing, A));
    check(j->blocked, id, "UNCERTAIN blocks this boot");
  }
}

// FORBIDDEN CALLER INPUT, not a legal baseline: R with the baseline_id the
// journal already holds. §4.5.3 says such a node writes nothing (or, while
// initializing, completes I2); F1-B2C rejects the duplicate before calling the
// writer. The test only pins what the low-level writer does if called anyway:
// it never reports DURABLE where the I1 is not the selected record.
static void testForbiddenReplay() {
  const Record r = baselineR();
  // Over its own old I2 (degraded): the I1's I2 image equals jrnl_b, so S3
  // selects jrnl_b normally, not the I1. Byte-equal W4 is not enough.
  for (int viaW5 = 0; viaW5 < 2; ++viaW5) {
    const std::string id = viaW5 ? "forbidden_replay/over_i2/w5" : "forbidden_replay/over_i2/w4";
    FakeStore s;
    s.put(1, enc(i2Of(i1Of(r))));
    JournalPtr j = boot(s);
    expectSel(id + "/setup", j->sel, E(S9, Degraded, B));
    if (viaW5) s.fault = Fault::FailWithEffect;
    s.arm();
    const WriteResult res = writeBaselineI1(s, j.get(), r);
    check(s.val[0] == enc(i1Of(r)), id, "I1 committed to jrnl_a");
    expectRes(id, res, Durability::Uncertain, Basis::W5);
    check(s.readCalls == (viaW5 ? 2 : 3), id, viaW5 ? "W5 reads both keys" : "W4, then W5 reads both keys");
    expectSel(id, j->sel, E(S3, Selected, B));
    check(j->blocked, id, "UNCERTAIN blocks this boot");
    JournalPtr rb = boot(s);
    check(sameView(*j, *rb), id, "view = reboot");
  }
  // Over the completed pair (I1(R), I2(R)): the identical I1 bytes again.
  {
    const std::string id = "forbidden_replay/over_pair";
    FakeStore s;
    s.put(0, enc(i1Of(r)));
    s.put(1, enc(i2Of(i1Of(r))));
    JournalPtr j = boot(s);
    expectSel(id + "/setup", j->sel, E(S3, Selected, B));
    const Snap s0 = s.snap();
    const WriteResult res = writeBaselineI1(s, j.get(), r);
    expectRes(id, res, Durability::DefiniteNotWritten, Basis::W5);
    check(s.snap() == s0 && !j->blocked, id, "both keys as before, not blocked");
    expectSel(id, j->sel, E(S3, Selected, B));
  }
}

// ---- 4: cuts ---------------------------------------------------------------

// A cut is a write that never returns: the target holds the old value, the
// new one, a torn one or nothing. The next boot must select what the
// contract names (§5.5.4: old state or the key BAD; never the old record over
// the new one).
static void testCuts() {
  for (size_t ci = 0; ci < kNumCases; ++ci) {
    const Case& c = kCases[ci];
    for (int k = 0; k < kKinds; ++k) {
      if (c.target[k] == Holder::None) continue;
      const Kind kind = static_cast<Kind>(k);
      const int ti = hIndex(c.target[k]);
      FakeStore s0;
      c.setup(s0);
      JournalPtr j0 = boot(s0);
      const Bytes image = expectedBytes(kind, *j0, callerRecord(kind, *j0));
      for (int cut = 0; cut < 2 + static_cast<int>(sizeof kTorn / sizeof kTorn[0]); ++cut) {
        FakeStore s;
        c.setup(s);
        std::string what;
        Expect e;
        if (cut == 0) {
          what = "old";
          e = c.sel;
        } else if (cut == 1) {
          what = "new";
          s.put(ti, image);
          e = durableSel(kind, c.target[k]);
        } else {
          const Torn& tn = kTorn[cut - 2];
          what = std::string("torn_") + tn.name;
          if (tn.missing) s.erase(ti);
          else s.put(ti, tn.make(image));
          e = tn.missing ? c.cutMissing : c.cutBad;
        }
        const std::string id = std::string(c.name) + "/" + kKindName[k] + "/cut_" + what;
        JournalPtr rb = boot(s);
        expectSel(id, rb->sel, e);
        if (cut != 0)
          check(rb->sel.rule != Rule::S1 && rb->sel.rule != Rule::S2 && rb->sel.rule != Rule::S7 && rb->sel.rule != Rule::S8, id,
                "a written or torn target never yields read_error, unreadable, conflict or S8");
        // Never the old record over the new one.
        if (cut == 1) check(rb->sel.holder == c.target[k], id, "the new record wins");
      }
    }
  }
}

// ---- 5: W1, R-D1 shape, marks, sequences, latch ----------------------------

static void testW1() {
  // record_seq bound (W1): current >= 0xFFFFFFFE refuses.
  {
    FakeStore s;
    s.put(0, enc(idleR(kRecordSeqMax - 1)));
    s.put(1, enc(idleR(kRecordSeqMax)));
    JournalPtr j = boot(s);
    const Snap s0 = s.snap();
    s.arm();
    const WriteResult r = writeTransition(s, j.get(), j->key[1].rec);
    expectRes("w1/seq_max", r, Durability::DefiniteNotWritten, Basis::W1Seq);
    check(s.writes == 0 && s.snap() == s0, "w1/seq_max", "nothing written");
  }
  {
    FakeStore s;
    s.put(0, enc(idleR(kRecordSeqMax - 2)));
    s.put(1, enc(idleR(kRecordSeqMax - 1)));
    JournalPtr j = boot(s);
    const WriteResult r = writeTransition(s, j.get(), j->key[1].rec);
    expectRes("w1/seq_last", r, Durability::Durable, Basis::W4);
    check(j->key[0].rec.record_seq == kRecordSeqMax, "w1/seq_last", "0xFFFFFFFE is written");
  }
  {
    FakeStore s;
    s.put(0, enc(valid(kPhaseDoneFailed, kRecordSeqMax)));
    JournalPtr j = boot(s);
    s.arm();
    const WriteResult r = writeDegradedUnresolved(s, j.get(), unresolvedOf(j->key[0].rec, kUnresJournalDegraded));
    expectRes("w1/seq_max_rd1", r, Durability::DefiniteNotWritten, Basis::W1Seq);
    check(s.writes == 0, "w1/seq_max_rd1", "nothing written");
  }
  // encode() failures: no write, the check named.
  struct Bad {
    const char* name;
    Kind kind;
    void (*edit)(Record&);
    Check check;
  };
  const Bad bads[] = {
      {"baseline_id_zero", kT, [](Record& r) { std::memset(r.baseline_id, 0, 16); }, Check::V2},
      {"init_flag_on_transition", kT, [](Record& r) { r.life_flags = kLifeInitIncomplete; }, Check::V5},
      {"mark_below_floor", kT, [](Record& r) { r.hw_op_seq = 1; }, Check::V3},
      {"i1_with_transaction", kI1, [](Record& r) { r = valid(kPhaseAdmitRequested, 0); r.hw_op_seq = 200; }, Check::V5},
      {"i1_reserved_label", kI1, [](Record& r) { r.target_version[0] = 'x'; }, Check::V7},
  };
  for (const Bad& b : bads) {
    FakeStore s;
    s.put(0, enc(idleR(4)));
    s.put(1, enc(idleR(5)));
    JournalPtr j = boot(s);
    const JournalPtr before(new Journal(*j));
    const Snap s0 = s.snap();
    Record r = b.kind == kI1 ? baselineR() : j->key[1].rec;
    b.edit(r);
    s.arm();
    const WriteResult res = run(b.kind, s, j.get(), r);
    const std::string id = std::string("w1/") + b.name;
    expectRes(id, res, Durability::DefiniteNotWritten, Basis::W1Invalid);
    check(res.check == b.check, id, std::string("check ") + checkName(res.check) + ", expected " + checkName(b.check));
    check(s.writes == 0 && s.readCalls == 0 && s.snap() == s0 && sameView(*j, *before) && !j->blocked, id,
          "nothing written, view unchanged, not blocked");
  }
}

static void testRd1Shape() {
  struct Shape {
    const char* name;
    uint8_t phase;
    void (*edit)(Record&, const Record& survivor);
    bool allowed;
  };
  const Shape shapes[] = {
      {"exact", kPhaseTrial, [](Record&, const Record&) {}, true},
      {"not_unresolved", kPhaseTrial, [](Record& r, const Record& s) { r = s; }, false},
      {"entry_phase_other", kPhaseTrial, [](Record& r, const Record&) { r.entry_phase = kPhaseSelected; }, false},
      {"reason_other", kPhaseTrial, [](Record& r, const Record&) { r.unres_reason = kUnresSwitchAmbiguous; }, false},
      {"slot_changed", kPhaseDoneRolledBack, [](Record& r, const Record&) { r.slots[2].reason = kRollbackFallbackBoot; }, false},
      {"slot_payload_changed", kPhaseTrial, [](Record& r, const Record&) { r.slots[1].payload_sha256[0] ^= 1; }, false},
      {"txn_field_changed", kPhaseTrial, [](Record& r, const Record&) { r.artifact_size -= 1; }, false},
      {"mark_changed", kPhaseTrial, [](Record& r, const Record&) { r.hw_op_seq += 1; }, false},
      {"assoc_changed", kPhaseTrial, [](Record& r, const Record&) { r.assoc_grant_rev += 1; }, false},
      {"tombstone_changed", kPhaseTrial, [](Record& r, const Record&) { r.last_running_len += 1; }, false},
  };
  for (const Shape& sh : shapes) {
    const std::string id = std::string("rd1/") + sh.name;
    FakeStore s;
    s.put(1, enc(valid(sh.phase, 12)));
    JournalPtr j = boot(s);
    check(j->sel.rule == Rule::S9 && j->sel.next == Next::RD1, id, "setup S9 R-D1");
    const Record survivor = j->key[1].rec;
    Record r = unresolvedOf(survivor, kUnresJournalDegraded);
    sh.edit(r, survivor);
    const Snap s0 = s.snap();
    s.arm();
    const WriteResult res = writeDegradedUnresolved(s, j.get(), r);
    if (sh.allowed) {
      expectRes(id, res, Durability::Durable, Basis::W4);
      Record want = unresolvedOf(survivor, kUnresJournalDegraded);
      want.record_seq = 13;
      check(s.val[0] == enc(want), id, "the survivor wrapped in UNRESOLVED, record_seq + 1");
      JournalPtr rb = boot(s);
      check(rb->sel.rule == Rule::S5 && rb->sel.holder == Holder::A && rb->key[0].rec.phase == kPhaseUnresolved, id,
            "reboot: S5 on the UNRESOLVED record");
    } else {
      check(res.outcome == Durability::DefiniteNotWritten && (res.basis == Basis::Refused || res.basis == Basis::W1Invalid), id,
            "refused: " + resStr(res));
      check(s.writes == 0 && s.snap() == s0, id, "nothing written");
    }
  }
}

static void testBaselineMarks() {
  // The maximum surviving mark includes an INVALID1 copy (§5.5.4).
  for (uint32_t hw = 48; hw <= 51; ++hw) {
    const std::string id = "marks/invalid1_50/hw" + std::to_string(hw);
    FakeStore s;
    s.put(0, enc(idleR(5)));
    s.put(1, invalid1(50, 6));
    JournalPtr j = boot(s);
    Record r = baselineR();
    r.hw_op_seq = hw;
    r.baseline_floor = 4;
    s.arm();
    const WriteResult res = writeBaselineI1(s, j.get(), r);
    if (hw >= 50) {
      expectRes(id, res, Durability::Durable, Basis::W4);
    } else {
      expectRes(id, res, Durability::DefiniteNotWritten, Basis::Refused);
      check(s.writes == 0, id, "nothing written");
    }
  }
  // A degraded survivor's mark.
  for (uint32_t hw = 8; hw <= 10; ++hw) {
    const std::string id = "marks/survivor_9/hw" + std::to_string(hw);
    FakeStore s;
    s.put(0, enc(idleR(5, 9)));
    JournalPtr j = boot(s);
    Record r = baselineR();
    r.hw_op_seq = hw;
    r.baseline_floor = 4;
    s.arm();
    const WriteResult res = writeBaselineI1(s, j.get(), r);
    check(hw >= 9 ? res.outcome == Durability::Durable : (res.basis == Basis::Refused && s.writes == 0), id, resStr(res));
  }
  // Caller-supplied record_seq and init_incomplete do not matter for I1.
  {
    FakeStore s;
    JournalPtr j = boot(s);
    Record r = baselineR();
    r.record_seq = 55;
    r.life_flags = kLifeInitIncomplete;
    const WriteResult res = writeBaselineI1(s, j.get(), r);
    expectRes("i1/caller_seq_ignored", res, Durability::Durable, Basis::W4);
    check(s.val[0] == enc(i1Of(baselineR())), "i1/caller_seq_ignored", "record_seq 1, init_incomplete set");
  }
}

static void testSequences() {
  // absent -> I1 -> I2 -> transition, each step checked after a reboot.
  FakeStore s;
  JournalPtr j = boot(s);
  const Record r = baselineR();
  expectRes("seq/i1", writeBaselineI1(s, j.get(), r), Durability::Durable, Basis::W4);
  expectSel("seq/i1", j->sel, E(S3, Initializing, A));
  expectRes("seq/i2", completeI2(s, j.get()), Durability::Durable, Basis::W4);
  expectSel("seq/i2", j->sel, E(S3, Selected, B));
  check(s.val[0] == enc(i1Of(r)) && s.val[1] == enc(i2Of(i1Of(r))), "seq/i2", "jrnl_a = I1, jrnl_b = I2 image");
  {
    JournalPtr rb = boot(s);
    check(sameView(*j, *rb), "seq/i2", "view = reboot");
    check(rb->sel.next == Next::Derive && rb->sel.reportMark.mark == 200, "seq/i2", "normal, mark 200");
  }
  Record t = j->key[1].rec;
  t.assoc_grant_rev = 11;
  expectRes("seq/t1", writeTransition(s, j.get(), t), Durability::Durable, Basis::W4);
  expectSel("seq/t1", j->sel, E(S5, Selected, A));
  check(j->key[0].rec.record_seq == 3, "seq/t1", "record_seq 3 over the I1 key");
  t = j->key[0].rec;
  t.assoc_grant_rev = 12;
  expectRes("seq/t2", writeTransition(s, j.get(), t), Durability::Durable, Basis::W4);
  expectSel("seq/t2", j->sel, E(S5, Selected, B));
  check(j->key[1].rec.record_seq == 4, "seq/t2", "record_seq 4 over jrnl_b");
  check(completeI2(s, j.get()).basis == Basis::Refused, "seq/i2_again", "no I2 from a normal record");

  // I1, cut before I2 (reboot): initializing, then I2 completes locally.
  FakeStore s2;
  JournalPtr j2 = boot(s2);
  writeBaselineI1(s2, j2.get(), r);
  JournalPtr rb2 = boot(s2);
  expectSel("seq/cut_after_i1", rb2->sel, E(S3, Initializing, A));
  check(writeBaselineI1(s2, rb2.get(), r).basis == Basis::Refused, "seq/cut_after_i1", "initializing refuses a new I1");
  check(writeTransition(s2, rb2.get(), rb2->key[0].rec).basis == Basis::Refused, "seq/cut_after_i1", "and a transition");
  expectRes("seq/i2_next_boot", completeI2(s2, rb2.get()), Durability::Durable, Basis::W4);
  expectSel("seq/i2_next_boot", rb2->sel, E(S3, Selected, B));
}

static void testLatch() {
  // S1 at load blocks the boot, even if a later load reads cleanly.
  FakeStore s;
  s.put(0, enc(idleR(4)));
  s.put(1, enc(idleR(5)));
  s.readErr[1] = true;
  JournalPtr j = boot(s);
  check(j->blocked && j->sel.rule == Rule::S1, "latch/s1", "S1 blocks");
  s.readErr[1] = false;
  loadJournal(s, j.get());
  check(j->sel.rule == Rule::S5 && j->blocked, "latch/s1_reload", "a clean reload in the same boot stays blocked");
  s.arm();
  for (int k = 0; k < kKinds; ++k) {
    const WriteResult r = run(static_cast<Kind>(k), s, j.get(), callerRecord(static_cast<Kind>(k), *j));
    check(r.basis == Basis::Refused, std::string("latch/s1_reload/") + kKindName[k], "refused");
  }
  check(s.writes == 0, "latch/s1_reload", "nothing written");
  JournalPtr next = boot(s);  // the next boot
  check(!next->blocked, "latch/next_boot", "a new boot is not blocked");
  expectRes("latch/next_boot", writeTransition(s, next.get(), next->key[1].rec), Durability::Durable, Basis::W4);
}

int main() {
  testGateAndNormal();
  testFaults();
  testCuts();
  testTwoI1();
  testLegalInconsistent();
  testFreshBaseline();
  testW4ExactBytes();
  testForbiddenReplay();
  testW1();
  testRd1Shape();
  testBaselineMarks();
  testSequences();
  testLatch();
  std::printf("journal write W1-W5: %d checks, %d failed (sizeof Journal %zu)\n", checks, failures, sizeof(Journal));
  return failures == 0 ? 0 : 1;
}
