// Host test: the derived journal state (src/ota/journal_state.cpp, §7.4
// "Derived states", §5.5.1, §4.5.1, §5.5.6, §9.4) over journals read through
// a fake store by the accepted loader (loadJournal, S1-S11), with running
// evidence given as fixtures.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_journal_state.cpp
//       src/ota/journal_state.cpp src/ota/journal_write.cpp
//       src/ota/journal_select.cpp src/ota/journal_record.cpp -o /tmp/t && /tmp/t
//
// Expectations are written from the contract tables, not taken from the
// code under test:
// 1. Tokens: the §4.2.3 `journal_state` set, in order.
// 2. Cases: every S1-S11 outcome and every derived row D1-D6 (S3 with I2,
//    S5, S6), each with the exact state, rule, holder, resolution, phase,
//    problem and §4.5.1 mark; then the same journals under ten other
//    running observations: only the D5/D6 cases may change, to
//    external_change on a positive condition, or to idle without a permit
//    on unknown-only evidence (§7.4 C-4), with the exact evidence bits.
// 3. D5 field by field: slot, identity (hash, length, not computed),
//    img_state (every code), and combinations; the same journal is idle or
//    external_change depending on the observation alone.
// 4. Precedence boundaries: protocol_error over UNRESOLVED / transaction /
//    exhaustion; exhaustion at 0xFFFFFFE0 / 0xFFFFFFE1 / 0xFFFFFFFE and only
//    when idle; exhaustion over external_change.
// 5. Implications: permits_operation (idle with complete evidence only, not
//    after an UNCERTAIN write), local safety for a pending_verify image in
//    every state.
// 6. Writer cross-check: writeBaselineI1 returns LocalRecovery exactly for
//    Resolution::UsbOnly (C-3), and its gate admits I1 exactly where the
//    evaluator names a baseline (or idle, which the gate cannot tell from
//    external_change).
// 7. Invariant: a Journal whose selection names no VALID1 holder reports
//    inconsistent with Resolution::None (A-4); deriveState never changes
//    the Journal.
// 8. A-1 / A-4 regressions, one named check each, every output field, both
//    inputs checked unchanged.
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
    if (failures <= 80) std::printf("FAIL %-44s %s\n", id.c_str(), what.c_str());
  }
}

typedef std::vector<uint8_t> Bytes;

// ---- record builders (as test_journal_write.cpp) --------------------------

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
static const int kRunSeed = 3;  // last_running_sha256 = pat(.., 3)

static void idle(Record& r) {
  std::memset(&r, 0, sizeof r);
  r.record_seq = 2;
  pat(r.assoc_generation, 1);
  r.assoc_ordinal = 3;
  r.assoc_grant_rev = 9;
  pat(r.baseline_id, 2);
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

static Record protoOf(Record r) {
  r.life_flags = static_cast<uint16_t>(r.life_flags | kLifeProtocolError);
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

static Record i1A() { return i1Of(idleR(0, 4)); }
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

// A blob whose CRC-covered bytes carry a valid-looking idle record that
// a single flipped byte makes BAD.
static Bytes torn(const Record& r) {
  Bytes b = enc(r);
  b[200] ^= 0x5A;
  return b;
}

static const Bytes kBad(12, 0x33);  // BAD (Short)

// ---- fake store -------------------------------------------------------------

static int keyIndex(const char* key) {
  if (std::strcmp(key, kKeyA) == 0) return 0;
  if (std::strcmp(key, kKeyB) == 0) return 1;
  return -1;
}

// Reads like test_journal_write.cpp's FakeStore without faults; writes are
// stored (used only by the writer cross-check, section 6).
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

static JournalPtr boot(FakeStore& s) {
  JournalPtr j(new Journal());  // zeroed, as static storage at boot
  loadJournal(s, j.get());
  return j;
}

// ---- running evidence fixtures ---------------------------------------------

// What a node running the image idle() expects would observe.
static RunningEvidence goodRun() {
  RunningEvidence r;
  std::memset(&r, 0, sizeof r);
  r.slot = kRunningOta0;
  r.img_state = kOtaValid;
  r.identity_known = true;
  pat(r.sha256, kRunSeed);
  r.len = kRunLen;
  return r;
}

// §7.4 C-4, written here rather than taken from the header: mismatches and
// a non-valid img_state are positive D5 conditions; unknown bits only mark
// evidence unavailable.
static const uint8_t kPositive = kExtSlotMismatch | kExtIdentityMismatch | kExtNotValid;

struct RunCase {
  const char* name;
  RunningEvidence (*make)();
  uint8_t ext;  // expected D5 evidence bits against idle()
};

static const RunCase kRuns[] = {
    {"good", goodRun, 0},
    {"slot1",
     [] {
       RunningEvidence r = goodRun();
       r.slot = kRunningOta1;
       return r;
     },
     kExtSlotMismatch},
    {"no_identity",
     [] {
       RunningEvidence r = goodRun();
       r.identity_known = false;  // the buffer still holds the expected hash
       return r;
     },
     kExtIdentityUnknown},
    {"pending",
     [] {
       RunningEvidence r = goodRun();
       r.img_state = kOtaPendingVerify;
       return r;
     },
     kExtNotValid},
    {"img_error",
     [] {
       RunningEvidence r = goodRun();
       r.img_state = kImgError;
       return r;
     },
     kExtNotValid},
    {"all_wrong",
     [] {
       RunningEvidence r = goodRun();
       r.slot = kRunningSlotUnknown;
       r.identity_known = false;
       r.img_state = kOtaPendingVerify;
       return r;
     },
     kExtSlotUnknown | kExtIdentityUnknown | kExtNotValid},
    {"no_slot",
     [] {
       RunningEvidence r = goodRun();
       r.slot = kRunningSlotUnknown;
       return r;
     },
     kExtSlotUnknown},
    {"nothing_known",
     [] {
       RunningEvidence r = goodRun();
       r.slot = kRunningSlotUnknown;
       r.identity_known = false;
       return r;
     },
     kExtSlotUnknown | kExtIdentityUnknown},
    {"sha_no_slot",
     [] {
       RunningEvidence r = goodRun();
       r.slot = kRunningSlotUnknown;
       r.sha256[0] ^= 0x01;
       return r;
     },
     kExtSlotUnknown | kExtIdentityMismatch},
    {"slot1_no_identity",
     [] {
       RunningEvidence r = goodRun();
       r.slot = kRunningOta1;
       r.identity_known = false;
       return r;
     },
     kExtSlotMismatch | kExtIdentityUnknown},
    {"error_no_identity",
     [] {
       RunningEvidence r = goodRun();
       r.img_state = kImgError;
       r.identity_known = false;
       return r;
     },
     kExtNotValid | kExtIdentityUnknown},
};

// ---- expectations -----------------------------------------------------------

static const char* holderName(Holder h) {
  switch (h) {
    case Holder::None: return "none";
    case Holder::A: return "A";
    case Holder::B: return "B";
    case Holder::Both: return "both";
  }
  return "?";
}

static std::string markStr(const MarkEvidence& m) { return m.present ? std::to_string(m.mark) : std::string("-"); }

static std::string dStr(const DerivedState& d) {
  return std::string(journalStateToken(d.state)) + "/" + viaName(d.via) + "/" + ruleName(d.rule) + "/" + holderName(d.holder) +
         "/" + resolutionName(d.resolution) + "/ph" + std::to_string(d.phase) + "/pr" + std::to_string(d.problem) + "/m" +
         markStr(d.mark) + "/x" + std::to_string(d.external) + "/" + (d.permits_operation ? "permit" : "no-permit") + "/" +
         localSafetyName(d.safety);
}

static const MarkEvidence kNoMark = {false, 0};
static MarkEvidence M(uint32_t m) {
  MarkEvidence e = {true, m};
  return e;
}

struct Expect {
  JournalState state;
  Via via;
  Rule rule;
  Holder holder;
  Resolution res;
  uint8_t phase;
  uint8_t problem;
  MarkEvidence mark;
};

static std::string eStr(const Expect& e) {
  return std::string(journalStateToken(e.state)) + "/" + viaName(e.via) + "/" + ruleName(e.rule) + "/" + holderName(e.holder) +
         "/" + resolutionName(e.res) + "/ph" + std::to_string(e.phase) + "/pr" + std::to_string(e.problem) + "/m" +
         markStr(e.mark);
}

static bool matches(const DerivedState& d, const Expect& e) {
  return d.state == e.state && d.via == e.via && d.rule == e.rule && d.holder == e.holder && d.resolution == e.res &&
         d.phase == e.phase && d.problem == e.problem && d.mark.present == e.mark.present && d.mark.mark == e.mark.mark;
}

static void expectD(const std::string& id, const DerivedState& d, const Expect& e) {
  check(matches(d, e), id, "derived " + dStr(d) + ", expected " + eStr(e));
}

// ---- 1. tokens ----------------------------------------------------------------

static void testTokens() {
  // §4.2.3 `journal_state`, in order.
  static const char* const kContract[] = {"absent",          "initializing", "idle",      "active",       "unresolved",
                                          "degraded",        "external_change", "exhausted", "protocol_error", "corrupt",
                                          "conflict",        "inconsistent", "unreadable", "read_error"};
  const int n = static_cast<int>(sizeof kContract / sizeof kContract[0]);
  check(n == 14, "token/count", "contract list has 14 tokens");
  for (int i = 0; i < n; ++i) {
    const char* t = journalStateToken(static_cast<JournalState>(i));
    check(std::strcmp(t, kContract[i]) == 0, "token/" + std::to_string(i), std::string("token ") + t + ", expected " + kContract[i]);
  }
  check(std::strcmp(journalStateToken(static_cast<JournalState>(n)), "?") == 0, "token/out_of_range", "no 15th token");
}

// ---- 2. the cases ---------------------------------------------------------------

struct Case {
  const char* name;
  void (*setup)(FakeStore&);
  Expect e;     // under goodRun()
  bool d5;      // a D5/D6 case: the running evidence decides idle versus external_change
};

#define X(st, via, rule, h, res, ph, pr, mark) \
  { JournalState::st, Via::via, Rule::rule, Holder::h, Resolution::res, ph, pr, mark }

static const Case kCases[] = {
    // D6 / D5: normally selected idle records.
    {"s5_b_idle", [](FakeStore& s) { s.put(0, enc(idleR(4))); s.put(1, enc(idleR(5))); },
     X(Idle, D6, S5, B, None, 0, 0, M(4)), true},
    {"s5_a_idle", [](FakeStore& s) { s.put(0, enc(idleR(8, 6))); s.put(1, enc(idleR(7))); },
     X(Idle, D6, S5, A, None, 0, 0, M(6)), true},
    {"s6_idle", [](FakeStore& s) { s.put(0, enc(idleR(5))); s.put(1, enc(idleR(5))); },
     X(Idle, D6, S6, Both, None, 0, 0, M(4)), true},
    {"s3_i2_complete", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, enc(i2Of(i1A()))); },
     X(Idle, D6, S3, B, None, 0, 0, M(4)), true},
    {"s3_i2_complete_b", [](FakeStore& s) { s.put(1, enc(i1B())); s.put(0, enc(i2Of(i1B()))); },
     X(Idle, D6, S3, A, None, 0, 0, M(7)), true},
    {"idle_seq_reserve", [](FakeStore& s) { s.put(0, enc(idleR(0xFFFFFFE0u))); s.put(1, enc(idleR(0xFFFFFFDFu))); },
     X(Idle, D6, S5, A, None, 0, 0, M(4)), true},
    // D3: any other transaction, terminal phases included.
    {"active_admit", [](FakeStore& s) { s.put(0, enc(valid(kPhaseAdmitRequested, 7))); s.put(1, enc(idleR(6))); },
     X(Active, D3, S5, A, None, kPhaseAdmitRequested, 0, M(5)), false},
    {"active_authorized", [](FakeStore& s) { s.put(0, enc(valid(kPhaseAuthorized, 7))); s.put(1, enc(idleR(6))); },
     X(Active, D3, S5, A, None, kPhaseAuthorized, 0, M(5)), false},
    {"active_verified", [](FakeStore& s) { s.put(1, enc(valid(kPhaseVerified, 7))); s.put(0, enc(valid(kPhaseAuthorized, 6))); },
     X(Active, D3, S5, B, None, kPhaseVerified, 0, M(5)), false},
    {"active_selected", [](FakeStore& s) { s.put(0, enc(valid(kPhaseSelected, 7))); s.put(1, enc(valid(kPhaseVerified, 6))); },
     X(Active, D3, S5, A, None, kPhaseSelected, 0, M(5)), false},
    {"active_trial", [](FakeStore& s) { s.put(0, enc(valid(kPhaseTrial, 7))); s.put(1, enc(valid(kPhaseTrial, 7))); },
     X(Active, D3, S6, Both, None, kPhaseTrial, 0, M(5)), false},
    {"terminal_confirmed", [](FakeStore& s) { s.put(0, enc(valid(kPhaseConfirmed, 7))); s.put(1, enc(valid(kPhaseTrial, 6))); },
     X(Active, D3, S5, A, None, kPhaseConfirmed, 0, M(5)), false},
    {"terminal_failed", [](FakeStore& s) { s.put(0, enc(valid(kPhaseDoneFailed, 7))); s.put(1, enc(idleR(6))); },
     X(Active, D3, S5, A, None, kPhaseDoneFailed, 0, M(5)), false},
    {"terminal_rolled_back", [](FakeStore& s) { s.put(0, enc(valid(kPhaseDoneRolledBack, 7))); s.put(1, enc(valid(kPhaseTrial, 6))); },
     X(Active, D3, S5, A, None, kPhaseDoneRolledBack, 0, M(5)), false},
    // A transaction is never `exhausted` (§7.4 D4 is idle only).
    {"active_seq_high", [](FakeStore& s) { s.put(0, enc(valid(kPhaseAuthorized, 0xFFFFFFFEu))); s.put(1, enc(valid(kPhaseAdmitRequested, 0xFFFFFFFDu))); },
     X(Active, D3, S5, A, None, kPhaseAuthorized, 0, M(5)), false},
    // D2: UNRESOLVED, with journal.problem.
    {"unresolved", [](FakeStore& s) { s.put(0, enc(unresolvedOf(valid(kPhaseAuthorized, 9), kUnresUnclassified))); s.put(1, enc(idleR(8))); },
     X(Unresolved, D2, S5, A, Automatic, kPhaseUnresolved, kUnresUnclassified, M(5)), false},
    {"unresolved_terminal", [](FakeStore& s) { s.put(1, enc(unresolvedOf(valid(kPhaseDoneRolledBack, 9), kUnresJournalDegraded))); s.put(0, enc(valid(kPhaseDoneRolledBack, 8))); },
     X(Unresolved, D2, S5, B, Automatic, kPhaseUnresolved, kUnresJournalDegraded, M(5)), false},
    {"unresolved_seq_high", [](FakeStore& s) { s.put(0, enc(unresolvedOf(valid(kPhaseSelected, 0xFFFFFFFEu), kUnresIdentityMismatch))); s.put(1, enc(valid(kPhaseSelected, 0xFFFFFFFDu))); },
     X(Unresolved, D2, S5, A, Automatic, kPhaseUnresolved, kUnresIdentityMismatch, M(5)), false},
    // D1: the protocol_error flag first.
    {"proto_idle", [](FakeStore& s) { s.put(0, enc(protoOf(idleR(5)))); s.put(1, enc(idleR(4))); },
     X(ProtocolError, D1, S5, A, Operator, 0, 0, M(4)), false},
    {"proto_txn", [](FakeStore& s) { s.put(0, enc(protoOf(valid(kPhaseAuthorized, 3)))); s.put(1, enc(idleR(2))); },
     X(ProtocolError, D1, S5, A, Operator, kPhaseAuthorized, 0, M(5)), false},
    {"proto_unresolved", [](FakeStore& s) { s.put(0, enc(protoOf(unresolvedOf(valid(kPhaseAuthorized, 9), kUnresUnclassified)))); s.put(1, enc(idleR(8))); },
     X(ProtocolError, D1, S5, A, Operator, kPhaseUnresolved, 0, M(5)), false},
    {"proto_exhausted", [](FakeStore& s) { s.put(0, enc(protoOf(idleR(0xFFFFFFFEu)))); s.put(1, enc(idleR(0xFFFFFFFDu))); },
     X(ProtocolError, D1, S5, A, Operator, 0, 0, M(4)), false},
    // D4: exhaustion, before D5.
    {"exhausted_e1", [](FakeStore& s) { s.put(0, enc(idleR(0xFFFFFFE1u))); s.put(1, enc(idleR(0xFFFFFFE0u))); },
     X(Exhausted, D4, S5, A, Automatic, 0, 0, M(4)), false},
    {"exhausted_max", [](FakeStore& s) { s.put(1, enc(idleR(0xFFFFFFFEu, 9))); s.put(0, enc(idleR(0xFFFFFFFDu))); },
     X(Exhausted, D4, S5, B, Automatic, 0, 0, M(9)), false},
    {"exhausted_s6", [](FakeStore& s) { s.put(0, enc(idleR(0xFFFFFFF0u))); s.put(1, enc(idleR(0xFFFFFFF0u))); },
     X(Exhausted, D4, S6, Both, Automatic, 0, 0, M(4)), false},
    // S9: a degraded survivor stays a lower bound, whatever it holds.
    {"deg_idle", [](FakeStore& s) { s.put(0, enc(idleR(5))); },
     X(Degraded, Selection, S9, A, Automatic, 0, 0, M(4)), false},
    {"deg_idle_bad", [](FakeStore& s) { s.put(1, enc(idleR(5))); s.put(0, torn(idleR(6))); },
     X(Degraded, Selection, S9, B, Automatic, 0, 0, M(4)), false},
    {"deg_rd1_terminal", [](FakeStore& s) { s.put(0, enc(valid(kPhaseDoneRolledBack, 6))); },
     X(Degraded, Selection, S9, A, RD1First, kPhaseDoneRolledBack, 0, M(5)), false},
    {"deg_rd1_trial", [](FakeStore& s) { s.put(0, kBad); s.put(1, enc(valid(kPhaseTrial, 3))); },
     X(Degraded, Selection, S9, B, RD1First, kPhaseTrial, 0, M(5)), false},
    {"deg_unresolved", [](FakeStore& s) { s.put(1, enc(unresolvedOf(valid(kPhaseSelected, 4), kUnresUnclassified))); },
     X(Degraded, Selection, S9, B, Automatic, kPhaseUnresolved, 0, M(5)), false},
    {"deg_proto", [](FakeStore& s) { s.put(0, enc(protoOf(idleR(5)))); },
     X(Degraded, Selection, S9, A, Automatic, 0, 0, M(4)), false},
    {"deg_exhausted", [](FakeStore& s) { s.put(0, enc(idleR(0xFFFFFFFEu))); },
     X(Degraded, Selection, S9, A, Automatic, 0, 0, M(4)), false},
    // S3 initializing: the node completes I2 itself.
    {"init_missing", [](FakeStore& s) { s.put(0, enc(i1A())); },
     X(Initializing, Selection, S3, A, Local, 0, 0, M(4)), false},
    {"init_over_old", [](FakeStore& s) { s.put(1, enc(i1B())); s.put(0, enc(idleR(40, 6))); },
     X(Initializing, Selection, S3, B, Local, 0, 0, M(7)), false},
    {"init_over_bad", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, kBad); },
     X(Initializing, Selection, S3, A, Local, 0, 0, M(4)), false},
    // S10, S11, S7.
    {"absent", [](FakeStore&) {},
     X(Absent, Selection, S10, None, Automatic, 0, 0, kNoMark), false},
    {"corrupt_bad_bad", [](FakeStore& s) { s.put(0, kBad); s.put(1, torn(idleR(5))); },
     X(Corrupt, Selection, S11, None, Operator, 0, 0, kNoMark), false},
    {"corrupt_bad_missing", [](FakeStore& s) { s.put(1, kBad); },
     X(Corrupt, Selection, S11, None, Operator, 0, 0, kNoMark), false},
    {"conflict", [](FakeStore& s) { s.put(0, enc(idleR(5, 4))); s.put(1, enc(idleR(5, 6))); },
     X(Conflict, Selection, S7, None, Operator, 0, 0, M(6)), false},
    // S4 / S8 inconsistent; C-3 only for two VALID1 I1 records.
    {"s8", [](FakeStore& s) { s.put(0, enc(idleR(3, 4))); s.put(1, enc(idleR(9, 7))); },
     X(Inconsistent, Selection, S8, None, Operator, 0, 0, M(7)), false},
    {"s4_invalid1_higher", [](FakeStore& s) { s.put(0, enc(idleR(5))); s.put(1, invalid1(50, 6)); },
     X(Inconsistent, Selection, S4, None, Operator, 0, 0, M(50)), false},
    {"s4_invalid1_alone", [](FakeStore& s) { s.put(0, invalid1(9, 6)); },
     X(Inconsistent, Selection, S4, None, Operator, 0, 0, M(9)), false},
    {"s4_past_missing", [](FakeStore& s) { s.put(1, framed(0)); },
     X(Inconsistent, Selection, S4, None, Operator, 0, 0, kNoMark), false},
    {"s4_past_valid", [](FakeStore& s) { s.put(0, framed(0)); s.put(1, enc(idleR(5, 8))); },
     X(Inconsistent, Selection, S4, None, Operator, 0, 0, M(8)), false},
    // An INVALID1 copy with init_incomplete is not an I1 record: beside a
    // VALID1 I1 it is S3's "other key" (initializing, the I1's own mark);
    // otherwise legal S4 with an operator baseline, never C-3.
    {"init_over_invalid1_init", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, invalid1Init(9)); },
     X(Initializing, Selection, S3, A, Local, 0, 0, M(4)), false},
    {"s4_invalid1_init", [](FakeStore& s) { s.put(0, invalid1Init(40)); s.put(1, enc(idleR(5))); },
     X(Inconsistent, Selection, S4, None, Operator, 0, 0, M(40)), false},
    {"s4_two_invalid1_init", [](FakeStore& s) { s.put(0, invalid1Init(40)); s.put(1, invalid1Init(41)); },
     X(Inconsistent, Selection, S4, None, Operator, 0, 0, M(41)), false},
    {"c3_two_i1", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, enc(i1B())); },
     X(Inconsistent, Selection, S4, None, UsbOnly, 0, 0, M(7)), false},
    {"c3_two_i1_rev", [](FakeStore& s) { s.put(0, enc(i1B())); s.put(1, enc(i1A())); },
     X(Inconsistent, Selection, S4, None, UsbOnly, 0, 0, M(7)), false},
    {"c3_two_i1_same", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, enc(i1A())); },
     X(Inconsistent, Selection, S4, None, UsbOnly, 0, 0, M(4)), false},
    // S2, then S1 over everything.
    {"future_valid", [](FakeStore& s) { s.put(0, framed(2)); s.put(1, enc(idleR(5))); },
     X(Unreadable, Selection, S2, None, NotThisImage, 0, 0, kNoMark), false},
    {"future_i1", [](FakeStore& s) { s.put(0, enc(i1A())); s.put(1, framed(2)); },
     X(Unreadable, Selection, S2, None, NotThisImage, 0, 0, kNoMark), false},
    {"read_error_valid", [](FakeStore& s) { s.readErr[0] = true; s.put(1, enc(idleR(5))); },
     X(ReadError, Selection, S1, None, RetryNextBoot, 0, 0, kNoMark), false},
    {"read_error_future", [](FakeStore& s) { s.put(0, framed(2)); s.readErr[1] = true; },
     X(ReadError, Selection, S1, None, RetryNextBoot, 0, 0, kNoMark), false},
    {"read_error_both", [](FakeStore& s) { s.readErr[0] = true; s.readErr[1] = true; },
     X(ReadError, Selection, S1, None, RetryNextBoot, 0, 0, kNoMark), false},
};

static void testCases() {
  for (const Case& c : kCases) {
    FakeStore s;
    c.setup(s);
    JournalPtr j = boot(s);
    for (const RunCase& rc : kRuns) {
      const RunningEvidence run = rc.make();
      const DerivedState d = deriveState(*j, run);
      const std::string id = std::string("case/") + c.name + "/" + rc.name;
      Expect e = c.e;
      // Only D5/D6 cases see the evidence. A positive condition turns idle
      // into external_change; unknown-only evidence leaves idle (C-4).
      const uint8_t ext = c.d5 ? rc.ext : 0;
      if ((ext & kPositive) != 0) {
        e.state = JournalState::ExternalChange;
        e.via = Via::D5;
        e.res = Resolution::Automatic;
      }
      expectD(id, d, e);
      check(d.external == ext, id + "/ext", "cause bits " + std::to_string(d.external) + ", expected " + std::to_string(ext));
      const bool permit = e.state == JournalState::Idle && ext == 0;
      check(d.permits_operation == permit, id + "/permit", dStr(d));
      const LocalSafety ls = run.img_state != kOtaPendingVerify    ? LocalSafety::NotPending
                             : e.state == JournalState::Active ? LocalSafety::Recovery
                                                               : LocalSafety::NoConfirm;
      check(d.safety == ls, id + "/safety", std::string("safety ") + localSafetyName(d.safety) + ", expected " + localSafetyName(ls));
      check(recordSelected(d) == (e.holder != Holder::None), id + "/assoc", "assoc presence");
    }
  }
}

// ---- 3. D5 field by field ------------------------------------------------------

// external_change iff a positive bit; idle otherwise, permitting only with
// no bit at all (C-4).
static void expectIdleOrExt(const std::string& id, const Journal& j, const RunningEvidence& run, uint8_t ext) {
  const DerivedState d = deriveState(j, run);
  const bool idleNow = (ext & kPositive) == 0;
  check(d.state == (idleNow ? JournalState::Idle : JournalState::ExternalChange) && d.via == (idleNow ? Via::D6 : Via::D5) &&
            d.external == ext && d.permits_operation == (ext == 0) &&
            d.resolution == (idleNow ? Resolution::None : Resolution::Automatic),
        id, dStr(d) + ", expected evidence bits " + std::to_string(ext));
}

static void testD5() {
  FakeStore s;
  s.put(0, enc(idleR(4)));
  s.put(1, enc(idleR(5)));
  JournalPtr j = boot(s);

  // Slot.
  for (int v = 0; v < 256; ++v) {
    RunningEvidence r = goodRun();
    r.slot = static_cast<uint8_t>(v);
    const uint8_t ext = v == 0 ? 0 : v == 1 ? kExtSlotMismatch : kExtSlotUnknown;
    expectIdleOrExt("d5/slot/" + std::to_string(v), *j, r, ext);
  }
  // img_state: only `valid` counts; every other code, and out-of-range ones.
  for (int v = 0; v < 256; ++v) {
    RunningEvidence r = goodRun();
    r.img_state = static_cast<uint8_t>(v);
    expectIdleOrExt("d5/img/" + std::to_string(v), *j, r, v == kOtaValid ? 0 : kExtNotValid);
  }
  // Identity: each hash byte, the length either way, not computed.
  for (int i = 0; i < 32; ++i) {
    RunningEvidence r = goodRun();
    r.sha256[i] ^= 0x01;
    expectIdleOrExt("d5/sha/" + std::to_string(i), *j, r, kExtIdentityMismatch);
  }
  {
    RunningEvidence r = goodRun();
    r.len = kRunLen + 1;
    expectIdleOrExt("d5/len_plus", *j, r, kExtIdentityMismatch);
    r.len = kRunLen - 1;
    expectIdleOrExt("d5/len_minus", *j, r, kExtIdentityMismatch);
    r.len = 0;
    expectIdleOrExt("d5/len_zero", *j, r, kExtIdentityMismatch);
  }
  {
    // Not computed: not a difference, and never a match either, even though
    // the buffer and length hold exactly what the journal expects.
    RunningEvidence r = goodRun();
    r.identity_known = false;
    expectIdleOrExt("d5/identity_unknown", *j, r, kExtIdentityUnknown);
    std::memset(r.sha256, 0, sizeof r.sha256);
    r.len = 0;
    expectIdleOrExt("d5/identity_unknown_zero", *j, r, kExtIdentityUnknown);
  }
  {
    // Every combination of the five causes.
    for (int m = 0; m < 32; ++m) {
      RunningEvidence r = goodRun();
      uint8_t ext = 0;
      if (m & 1) { r.slot = kRunningOta1; ext |= kExtSlotMismatch; }
      if (m & 2) { r.slot = kRunningSlotUnknown; ext = static_cast<uint8_t>((ext & ~kExtSlotMismatch) | kExtSlotUnknown); }
      if (m & 4) { r.sha256[31] ^= 0x80; ext |= kExtIdentityMismatch; }
      if (m & 8) { r.identity_known = false; ext = static_cast<uint8_t>((ext & ~kExtIdentityMismatch) | kExtIdentityUnknown); }
      if (m & 16) { r.img_state = kOtaNew; ext |= kExtNotValid; }
      expectIdleOrExt("d5/combo/" + std::to_string(m), *j, r, ext);
    }
  }

  // A record expecting ota_1: the slot comparison follows last_running_slot.
  {
    Record a = idleR(4), b = idleR(5);
    a.last_running_slot = b.last_running_slot = 1;
    FakeStore s1;
    s1.put(0, enc(a));
    s1.put(1, enc(b));
    JournalPtr j1 = boot(s1);
    RunningEvidence r = goodRun();
    expectIdleOrExt("d5/slot1_expected/run0", *j1, r, kExtSlotMismatch);
    r.slot = kRunningOta1;
    expectIdleOrExt("d5/slot1_expected/run1", *j1, r, 0);
  }
  // The comparison is against the selected record, not the other copy.
  {
    Record older = idleR(4), newer = idleR(5);
    pat(newer.last_running_sha256, 77);
    FakeStore s2;
    s2.put(0, enc(older));
    s2.put(1, enc(newer));
    JournalPtr j2 = boot(s2);
    expectIdleOrExt("d5/held_record/older_identity", *j2, goodRun(), kExtIdentityMismatch);
    RunningEvidence r = goodRun();
    pat(r.sha256, 77);
    expectIdleOrExt("d5/held_record/newer_identity", *j2, r, 0);
  }
  // Journal state alone is insufficient: one journal, two observations.
  {
    RunningEvidence other = goodRun();
    pat(other.sha256, 99);
    const DerivedState a = deriveState(*j, goodRun());
    const DerivedState b = deriveState(*j, other);
    check(a.state == JournalState::Idle && b.state == JournalState::ExternalChange, "d5/journal_alone",
          dStr(a) + " vs " + dStr(b));
  }
}

// ---- 4. precedence boundaries -------------------------------------------------

static void testPrecedence() {
  // Exhaustion beats external_change; the running evidence is not consulted.
  {
    FakeStore s;
    s.put(0, enc(idleR(0xFFFFFFE1u)));
    s.put(1, enc(idleR(0xFFFFFFE0u)));
    JournalPtr j = boot(s);
    RunningEvidence r = goodRun();
    r.slot = kRunningOta1;
    r.img_state = kOtaPendingVerify;
    const DerivedState d = deriveState(*j, r);
    check(d.state == JournalState::Exhausted && d.via == Via::D4 && d.external == 0, "prec/exhausted_over_external", dStr(d));
  }
  // The threshold sits exactly at kRecordSeqReserve = 0xFFFFFFE0 (§4.2.4).
  check(kRecordSeqReserve == 0xFFFFFFE0u, "prec/reserve_constant", "0xFFFFFFE0");
  for (uint32_t seq = 0xFFFFFFDEu; seq != 0xFFFFFFFFu; ++seq) {
    FakeStore s;
    s.put(0, enc(idleR(seq)));
    s.put(1, enc(idleR(seq - 1)));
    JournalPtr j = boot(s);
    const DerivedState d = deriveState(*j, goodRun());
    const JournalState want = seq > 0xFFFFFFE0u ? JournalState::Exhausted : JournalState::Idle;
    char id[48];
    std::snprintf(id, sizeof id, "prec/seq/%08x", static_cast<unsigned>(seq));
    check(d.state == want && d.rule == Rule::S5, id, dStr(d));
  }
  // Every phase under the protocol_error flag is protocol_error; without it,
  // UNRESOLVED is unresolved and every other phase active.
  for (uint8_t ph = kPhaseAdmitRequested; ph <= kPhaseDoneRolledBack; ++ph) {
    for (int flag = 0; flag < 2; ++flag) {
      for (int unres = 0; unres < 2; ++unres) {
        Record r = valid(ph, 9);
        if (unres) r = unresolvedOf(r, kUnresSwitchAmbiguous);
        if (flag) r = protoOf(r);
        FakeStore s;
        s.put(0, enc(r));
        s.put(1, enc(idleR(8)));
        JournalPtr j = boot(s);
        const DerivedState d = deriveState(*j, goodRun());
        const JournalState want = flag ? JournalState::ProtocolError : unres ? JournalState::Unresolved : JournalState::Active;
        const std::string id = "prec/phase/" + std::to_string(ph) + (flag ? "/proto" : "") + (unres ? "/unres" : "");
        check(d.state == want && d.phase == (unres ? static_cast<uint8_t>(kPhaseUnresolved) : ph) &&
                  d.problem == (want == JournalState::Unresolved ? kUnresSwitchAmbiguous : 0),
              id, dStr(d));
      }
    }
  }
}

// ---- 5. implications ------------------------------------------------------------

static void testImplications() {
  // An UNCERTAIN write this boot (the writer's latch) withdraws the permit,
  // and nothing else.
  FakeStore s;
  s.put(0, enc(idleR(4)));
  s.put(1, enc(idleR(5)));
  JournalPtr j = boot(s);
  const DerivedState before = deriveState(*j, goodRun());
  j->blocked = true;
  const DerivedState after = deriveState(*j, goodRun());
  check(before.permits_operation && !after.permits_operation && after.state == JournalState::Idle, "impl/blocked", dStr(after));
  // With unknown evidence too, and the latch is not lifted by complete evidence.
  RunningEvidence noId = goodRun();
  noId.identity_known = false;
  const DerivedState both = deriveState(*j, noId);
  check(!both.permits_operation && both.state == JournalState::Idle && both.external == kExtIdentityUnknown,
        "impl/blocked_and_unknown", dStr(both));
  j->blocked = false;
  check(!deriveState(*j, noId).permits_operation && deriveState(*j, goodRun()).permits_operation, "impl/unblocked",
        "only complete evidence permits");
  j->blocked = true;

  // S1 latches the writer at load; read_error never permits anyway.
  FakeStore e;
  e.readErr[1] = true;
  e.put(0, enc(idleR(5)));
  JournalPtr je = boot(e);
  const DerivedState de = deriveState(*je, goodRun());
  check(je->blocked && !de.permits_operation && de.state == JournalState::ReadError, "impl/read_error_latched", dStr(de));

  // Local safety with a pending_verify image: active defers to recovery,
  // every other state never confirms (covered per case in section 2; here
  // the codes that are not pending_verify).
  for (int v = 0; v < 256; ++v) {
    RunningEvidence r = goodRun();
    r.img_state = static_cast<uint8_t>(v);
    const DerivedState d = deriveState(*j, r);
    const LocalSafety want = v == kOtaPendingVerify ? LocalSafety::NoConfirm : LocalSafety::NotPending;
    check(d.safety == want, "impl/safety_idle/" + std::to_string(v), dStr(d));
  }
}

// ---- 6. writer cross-check --------------------------------------------------------

static void testWriterCrossCheck() {
  for (const Case& c : kCases) {
    FakeStore s;
    c.setup(s);
    JournalPtr j = boot(s);
    const DerivedState d = deriveState(*j, goodRun());
    Record r = idleR(0, 1000);  // a baseline R above every mark
    pat(r.baseline_id, 61);
    const int writesBefore = s.writes;
    const WriteResult w = writeBaselineI1(s, j.get(), r);
    const std::string id = std::string("writer/") + c.name;
    const bool usb = d.resolution == Resolution::UsbOnly;
    check((w.basis == Basis::LocalRecovery) == usb, id + "/local_recovery",
          std::string("basis ") + basisName(w.basis) + ", resolution " + resolutionName(d.resolution));
    if (usb) check(s.writes == writesBefore, id + "/no_nvs_call", "C-3: nothing written");
    // The gate admits I1 exactly where §5.5.1 names a baseline, and from
    // idle, which it cannot tell from external_change (F1-B2C-B refuses it).
    const bool named = d.resolution == Resolution::Automatic || d.resolution == Resolution::Operator;
    const bool gateAdmits = w.basis != Basis::Refused && w.basis != Basis::LocalRecovery;
    check(gateAdmits == (named || d.state == JournalState::Idle), id + "/gate",
          std::string("basis ") + basisName(w.basis) + " for " + dStr(d));
  }
}

// ---- 7. invariant and purity --------------------------------------------------------

// Inconsistent reports the maximum surviving mark (§4.5.1).
static bool sameMarkMax(const DerivedState& d, const Journal& j) {
  return d.mark.present == j.sel.maxMark.present && d.mark.mark == j.sel.maxMark.mark;
}

static void testInvariantAndPurity() {
  // deriveState reads the Journal and changes nothing; equal inputs give
  // equal results.
  for (const Case& c : kCases) {
    FakeStore s;
    c.setup(s);
    JournalPtr j = boot(s);
    std::unique_ptr<Journal> copy(new Journal(*j));
    const DerivedState a = deriveState(*j, goodRun());
    const DerivedState b = deriveState(*j, goodRun());
    check(std::memcmp(copy.get(), j.get(), sizeof(Journal)) == 0, std::string("pure/") + c.name, "Journal unchanged");
    check(std::memcmp(&a, &b, sizeof a) == 0, std::string("det/") + c.name, "same result twice");
  }

  // A selection that names a key which is not VALID1, or a holder for a
  // state that has none: inconsistent, no record, no permit.
  struct Bend {
    const char* name;
    void (*bend)(Journal&);
  };
  static const Bend kBends[] = {
      {"holder_a_missing", [](Journal& j) { j.key[0].cls = KeyClass::Missing; }},
      {"holder_a_invalid1", [](Journal& j) { j.key[0].cls = KeyClass::Invalid1; }},
      {"holder_both_b_bad", [](Journal& j) { j.sel.holder = Holder::Both; j.key[0].cls = KeyClass::Bad; }},
      {"holder_b_missing", [](Journal& j) { j.sel.holder = Holder::B; j.key[1].cls = KeyClass::Missing; }},
      {"selected_no_holder", [](Journal& j) { j.sel.holder = Holder::None; }},
      {"absent_with_holder", [](Journal& j) { j.sel.state = State::Absent; }},
      {"conflict_with_holder", [](Journal& j) { j.sel.state = State::Conflict; }},
      {"absent_with_missing_holder", [](Journal& j) { j.sel.state = State::Absent; j.key[0].cls = KeyClass::Missing; }},
      {"corrupt_with_bad_holder", [](Journal& j) { j.sel.state = State::Corrupt; j.sel.holder = Holder::B; j.key[1].cls = KeyClass::Bad; }},
  };
  for (const Bend& bd : kBends) {
    // Held record A has mark 4, the other copy 9: the held mark (4) and the
    // maximum (9) differ, so the reported mark shows which rule applied.
    FakeStore s;
    s.put(0, enc(idleR(5, 4)));
    s.put(1, enc(idleR(4, 9)));
    JournalPtr j = boot(s);
    check(j->sel.state == State::Selected && j->sel.holder == Holder::A && j->sel.reportMark.mark == 4 && j->sel.maxMark.mark == 9,
          std::string("invariant/") + bd.name + "/setup", "S5 on A, marks 4 / 9");
    bd.bend(*j);
    const DerivedState d = deriveState(*j, goodRun());
    // Every field (A-4): a programming error, not an S4/S8 journal, so no
    // resolution at all and nothing a later layer could act on.
    check(d.state == JournalState::Inconsistent && d.via == Via::Invariant && d.rule == j->sel.rule &&
              d.holder == Holder::None && d.resolution == Resolution::None && d.phase == 0 && d.problem == 0 &&
              d.external == 0 && !d.permits_operation && d.safety == LocalSafety::NotPending && sameMarkMax(d, *j) &&
              !recordSelected(d),
          std::string("invariant/") + bd.name, dStr(d));
    RunningEvidence pend = goodRun();
    pend.img_state = kOtaPendingVerify;
    const DerivedState dp = deriveState(*j, pend);
    check(dp.state == JournalState::Inconsistent && dp.resolution == Resolution::None && !dp.permits_operation &&
              dp.safety == LocalSafety::NoConfirm,
          std::string("invariant/") + bd.name + "/pending", dStr(dp));
    j->blocked = true;
    check(deriveState(*j, goodRun()).resolution == Resolution::None, std::string("invariant/") + bd.name + "/blocked",
          "still no resolution");
  }
}

// ---- 8. A-1 / A-4 regressions (§7.4 C-4) --------------------------------------

static void expectFull(const std::string& id, const DerivedState& d, const Expect& e, uint8_t ext, bool permit,
                       LocalSafety ls) {
  check(matches(d, e) && d.external == ext && d.permits_operation == permit && d.safety == ls &&
            recordSelected(d) == (e.holder != Holder::None),
        id, "derived " + dStr(d) + ", expected " + eStr(e) + "/x" + std::to_string(ext) + "/" +
                (permit ? "permit" : "no-permit") + "/" + localSafetyName(ls));
}

// deriveState(j, run) with both inputs checked unchanged afterwards.
static DerivedState derivePure(const std::string& id, const Journal& j, const RunningEvidence& run) {
  std::unique_ptr<Journal> jc(new Journal(j));
  const RunningEvidence rc = run;
  const DerivedState d = deriveState(j, run);
  check(std::memcmp(jc.get(), &j, sizeof(Journal)) == 0 && std::memcmp(&rc, &run, sizeof run) == 0, id + "/pure",
        "Journal and RunningEvidence unchanged");
  return d;
}

static const Case* findCase(const char* name) {
  for (const Case& c : kCases)
    if (std::strcmp(c.name, name) == 0) return &c;
  return nullptr;
}

static void testA1A4() {
  FakeStore s;
  s.put(0, enc(idleR(4)));
  s.put(1, enc(idleR(5)));
  JournalPtr j = boot(s);  // S5, held by B, mark 4, expects ota_0 / pat(3) / kRunLen
  const Expect idleE = X(Idle, D6, S5, B, None, 0, 0, M(4));
  const Expect extE = X(ExternalChange, D5, S5, B, Automatic, 0, 0, M(4));
  const LocalSafety np = LocalSafety::NotPending;

  RunningEvidence r = goodRun();
  expectFull("a1/1_known_match", derivePure("a1/1", *j, r), idleE, 0, true, np);

  // 2, 8: identity not computed while the buffer and length equal the stored
  // identity: no positive evidence either way.
  r = goodRun();
  r.identity_known = false;
  expectFull("a1/2_identity_unknown", derivePure("a1/2", *j, r), idleE, kExtIdentityUnknown, false, np);
  std::memset(r.sha256, 0xEE, sizeof r.sha256);
  r.len = 7;
  expectFull("a1/8_identity_unknown_other_buffer", derivePure("a1/8", *j, r), idleE, kExtIdentityUnknown, false, np);

  r = goodRun();
  r.slot = kRunningSlotUnknown;
  expectFull("a1/3_slot_unknown", derivePure("a1/3", *j, r), idleE, kExtSlotUnknown, false, np);
  r.slot = 2;  // not an OTA slot: unavailable, not a difference
  expectFull("a1/3_slot_not_ota", derivePure("a1/3b", *j, r), idleE, kExtSlotUnknown, false, np);

  r = goodRun();
  r.slot = kRunningSlotUnknown;
  r.identity_known = false;
  expectFull("a1/4_both_unknown", derivePure("a1/4", *j, r), idleE, kExtSlotUnknown | kExtIdentityUnknown, false, np);

  // 5-7: a positive condition wins over unknown evidence; both are reported.
  r = goodRun();
  r.slot = kRunningSlotUnknown;
  r.sha256[17] ^= 0x10;
  expectFull("a1/5_sha_mismatch_slot_unknown", derivePure("a1/5", *j, r), extE, kExtSlotUnknown | kExtIdentityMismatch,
             false, np);
  r = goodRun();
  r.slot = kRunningSlotUnknown;
  r.len = kRunLen + 4;
  expectFull("a1/5_len_mismatch_slot_unknown", derivePure("a1/5b", *j, r), extE, kExtSlotUnknown | kExtIdentityMismatch,
             false, np);
  r = goodRun();
  r.slot = kRunningOta1;
  r.identity_known = false;
  expectFull("a1/6_slot_mismatch_identity_unknown", derivePure("a1/6", *j, r), extE,
             kExtSlotMismatch | kExtIdentityUnknown, false, np);
  const uint8_t kNotValid[] = {kOtaNew, kOtaInvalid, kOtaAborted, kOtaUndefined, kOtaOther, kImgNoEntry, kImgError};
  for (uint8_t v : kNotValid) {
    r = goodRun();
    r.img_state = v;
    r.identity_known = false;
    expectFull("a1/7_img_" + std::to_string(v) + "_identity_unknown", derivePure("a1/7", *j, r), extE,
               kExtNotValid | kExtIdentityUnknown, false, np);
    r.slot = kRunningSlotUnknown;
    expectFull("a1/7_img_" + std::to_string(v) + "_nothing_known", derivePure("a1/7b", *j, r), extE,
               kExtNotValid | kExtIdentityUnknown | kExtSlotUnknown, false, np);
  }
  r = goodRun();
  r.img_state = kOtaPendingVerify;
  r.identity_known = false;
  expectFull("a1/7_pending_identity_unknown", derivePure("a1/7c", *j, r), extE, kExtNotValid | kExtIdentityUnknown, false,
             LocalSafety::NoConfirm);

  // 9: the latch stays authoritative over complete evidence.
  j->blocked = true;
  expectFull("a1/9_blocked_known_match", derivePure("a1/9", *j, goodRun()), idleE, 0, false, np);
  j->blocked = false;

  // 10, 11: unknown-only evidence changes nothing outside D5/D6 (no bits,
  // same state and resolution), for D1-D4 and the selection rows.
  RunningEvidence none = goodRun();
  none.slot = kRunningSlotUnknown;
  none.identity_known = false;
  static const char* const kOthers[] = {"exhausted_e1", "exhausted_max", "active_admit", "terminal_confirmed",
                                        "unresolved",   "proto_idle",    "proto_exhausted", "read_error_valid",
                                        "future_valid", "init_missing",  "s4_invalid1_higher", "c3_two_i1",
                                        "deg_idle",     "deg_rd1_trial", "absent",       "corrupt_bad_bad"};
  for (const char* name : kOthers) {
    const Case* c = findCase(name);
    check(c != nullptr, std::string("a1/10_11/") + name + "/exists", "case present");
    if (c == nullptr) continue;
    FakeStore cs;
    c->setup(cs);
    JournalPtr cj = boot(cs);
    expectFull(std::string("a1/10_11/") + name, derivePure(name, *cj, none), c->e, 0, false, np);
  }

  // 12, 13: the review's reproduction, S5 idle with the holder dropped: every
  // output field, and resolution None (not an operator baseline).
  {
    FakeStore bs;
    bs.put(0, enc(idleR(4)));
    bs.put(1, enc(idleR(5)));
    JournalPtr bj = boot(bs);
    bj->sel.holder = Holder::None;
    const Expect invE = X(Inconsistent, Invariant, S5, None, None, 0, 0, M(4));  // maxMark of 4 / 4
    expectFull("a4/12_selected_no_holder", derivePure("a4/12", *bj, goodRun()), invE, 0, false, np);
    expectFull("a4/12_selected_no_holder_unknown", derivePure("a4/12b", *bj, none), invE, 0, false, np);
  }
}

int main() {
  testTokens();
  testCases();
  testD5();
  testPrecedence();
  testImplications();
  testWriterCrossCheck();
  testInvariantAndPurity();
  testA1A4();
  std::printf("journal_state: %d checks, %d failures\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
