// Host test: NGJ1 journal record codec (src/ota/journal_record.cpp, §7.2,
// §7.4 per-key classes, §7.5 V1-V15).
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_journal_record.cpp
//       src/ota/journal_record.cpp -o /tmp/t && /tmp/t
//
// 1. CRC-32 known answer; the partitions.csv offsets the codec assumes.
// 2. Golden vectors (test/vectors/ngj1_records.txt, generated independently
//    by test/journal_record_vectors.py with struct + zlib): every one decodes
//    to its expected class and check; every valid one is rebuilt here field
//    by field and must encode to exactly those bytes, and decode -> encode
//    must reproduce them.
// 3. Every phase and event set, slot counts 0-3, UNRESOLVED from every entry
//    phase, snapshot shapes and boundary values: valid, round-trip exact.
// 4. One mutation per rule clause, each rejected with its rule, by decode
//    and by encode (which then zeroes its output); the failed phase/reason
//    table and the dest/confirmed img_state bytes exhaustively.
// 5. Every reserved byte; every single-bit flip without a resealed CRC;
//    every truncation and some oversizes; `out` untouched unless Valid1.
// 6. The R-01 envelope and §5.5.4 mark evidence: fixed- versus tail-CRC
//    contrasts, every framed length 16-800 of schemas 0, 1, 2 and 255 with
//    and without a right CRC, mark presence separate from Valid1, and every
//    length 0-1024 in an exact-size heap allocation (ASan catches any read
//    outside it).
//
// Exit status: 0 all checks passed, 1 a check failed, 2 the vectors could not
// be read.
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "ota/codes.h"
#include "ota/journal_record.h"

using namespace OtaJournal;
using OtaJournal::testonly::serializeUnchecked;
using namespace OtaCodes;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    if (failures <= 60) std::printf("FAIL %-44s %s\n", id.c_str(), what.c_str());
  }
}

typedef std::vector<uint8_t> Bytes;

// ---- record builders (mirror journal_record_vectors.py) ------------------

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
static void acc(Record& r) { ev(r.slots[0], kKindAccepted, kAdmitSeed); }
static void ins(Record& r) { ev(r.slots[1], kKindInstalled, kAdmitSeed); }
static void conf(Record& r) {
  ev(r.slots[2], kKindConfirmed, kTrialSeed);
  r.slots[2].aux8 = kOtaValid;
  r.slots[2].reset_reason = 3;  // sw
}
static void rolledBack(Record& r) {
  ev(r.slots[2], kKindRolledBack, 21);
  r.slots[2].reason = kRollbackTrialReset;
  r.slots[2].aux8 = kOtaAborted;
}
static void failedAdmission(Record& r) {
  ev(r.slots[2], kKindFailed, kAdmitSeed);
  r.slots[2].flags = kSlotBytesKnown;
  r.slots[2].aux8 = kFailedAdmission;
  r.slots[2].reason = kReasonNotAuthorized;
}
static void failedVerify(Record& r) {
  ev(r.slots[2], kKindFailed, 22);
  r.slots[2].flags = kSlotBytesKnown;
  r.slots[2].aux8 = kFailedVerify;
  r.slots[2].reason = kReasonChecksumMismatch;
  r.slots[2].aux32 = 1100000;
}

// A transaction in `phase` with the transaction fields of the Python txn()
// and no slots; snapshot: first USB boot (sector 0 {1, valid}, sector 1
// blank), source ota_0, dest ota_1, pred_sector 1, pred_seq 2.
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

// A valid record of `phase`, slots as the phase requires (DONE_FAILED: E3fp).
static void valid(Record& r, uint8_t phase) {
  txn(r, phase);
  if (phase >= kPhaseAuthorized) acc(r);
  if (phase >= kPhaseSelected && phase != kPhaseDoneFailed) ins(r);
  if (phase == kPhaseTrial || phase == kPhaseConfirmed || phase == kPhaseDoneRolledBack) pat(r.trial_boot_id, kTrialSeed);
  if (phase == kPhaseConfirmed) conf(r);
  if (phase == kPhaseDoneRolledBack) rolledBack(r);
  if (phase == kPhaseDoneFailed) {
    pat(r.admission_id, 12);
    failedVerify(r);
  }
}

// The golden valid vectors, built here without the vector bytes.
static bool buildGolden(const std::string& name, Record& r) {
  if (name == "idle_i1") {
    idle(r);
    r.record_seq = 1;
    r.life_flags = kLifeInitIncomplete;
    r.hw_op_seq = 0;
    r.baseline_floor = 0;
  } else if (name == "idle_tombstone_fenced") {
    idle(r);
    r.life_flags = kLifeFenceRegression | kLifeProtocolError;
    pat(r.fence_generation, 30);
    r.fence_ordinal = 7;
    r.last_running_slot = 1;
    r.hw_op_seq = 6;
    pat(r.last_command_id, 10);
    r.last_op_seq = 6;
    r.last_outcome = kOutcomeFailed;
    r.last_reason = kReasonChecksumMismatch;
  } else if (name == "admit_requested_e0") {
    valid(r, kPhaseAdmitRequested);
  } else if (name == "authorized_e1") {
    valid(r, kPhaseAuthorized);
  } else if (name == "trial_e2") {
    valid(r, kPhaseTrial);
  } else if (name == "confirmed_e3c_t16") {
    valid(r, kPhaseConfirmed);
    pat(r.assoc_generation, 50);
    r.assoc_ordinal = 4;
  } else if (name == "done_rolled_back_e3r") {
    valid(r, kPhaseDoneRolledBack);
  } else if (name == "done_failed_e3fa") {
    txn(r, kPhaseDoneFailed);
    failedAdmission(r);
  } else if (name == "done_failed_e3fp") {
    valid(r, kPhaseDoneFailed);
  } else if (name == "unresolved_rd1") {
    valid(r, kPhaseDoneRolledBack);
    r.phase = kPhaseUnresolved;
    r.entry_phase = kPhaseDoneRolledBack;
    r.unres_reason = kUnresJournalDegraded;
  } else if (name == "seq_reuse_admit") {
    valid(r, kPhaseAdmitRequested);
    r.snap_seq1 = 2;
    r.snap_state1 = kOtaAborted;
    r.snap_flags = kSnapIntact0 | kSnapIntact1 | kSnapPredSector;
    r.pred_seq = 2;
  } else if (name == "boundary_max") {
    valid(r, kPhaseAdmitRequested);
    r.record_seq = 0xFFFFFFFE;
    r.assoc_ordinal = r.txn_ordinal = 0xFFFFFFFF;
    r.hw_op_seq = r.op_seq = r.baseline_floor = r.artifact_size = 0xFFFFFFFF;
    std::memset(r.target_version, 'V', 32);
    std::memset(r.target_build_hash, 'b', 40);
    std::memset(r.source_version, '9', 32);
    std::memset(r.source_build_hash, 'x', 40);
    r.source_slot.subtype = kSubtypeOta1;
    r.source_slot.offset = kOta1Offset;
    r.dest_slot.subtype = kSubtypeOta0;
    r.dest_slot.offset = kOta0Offset;
    r.snap_seq0 = 0xFFFFFFFD;
    r.snap_state0 = kOtaAborted;
    r.snap_seq1 = 0xFFFFFFFE;
    r.snap_state1 = kOtaValid;
    r.snap_flags = kSnapIntact0 | kSnapIntact1;
    r.pred_seq = 0xFFFFFFFF;
  } else {
    return false;
  }
  return true;
}

static bool unhex(const std::string& s, Bytes& out) {
  if (s.size() % 2) return false;
  out.clear();
  for (size_t i = 0; i < s.size(); i += 2) {
    unsigned v;
    if (std::sscanf(s.c_str() + i, "%2x", &v) != 1) return false;
    out.push_back(static_cast<uint8_t>(v));
  }
  return true;
}

static void reseal(uint8_t* b) {
  const uint32_t c = crc32(b, 748);
  for (int k = 0; k < 4; ++k) b[748 + k] = static_cast<uint8_t>(c >> (8 * k));
}

// decode(serializeUnchecked(r)) is VALID1 and every byte survives Record and back.
static void expectValid(const Record& r, const std::string& id) {
  static uint8_t bytes[kRecordSize], again[kRecordSize], viaEncode[kRecordSize];
  static Record back;
  serializeUnchecked(r, bytes);
  const Decoded d = decode(bytes, kRecordSize, &back);
  check(d.cls == Class::Valid1, id, std::string("expected valid1, got ") + className(d.cls) + "/" + checkName(d.check));
  const MarkEvidence m = survivingMark(bytes, kRecordSize);
  check(m.present && m.mark == r.hw_op_seq, id, "valid1 mark evidence");
  serializeUnchecked(back, again);
  check(std::memcmp(bytes, again, kRecordSize) == 0, id, "decode -> serializeUnchecked changed bytes");
  std::memset(viaEncode, 0xAA, sizeof viaEncode);
  check(encode(back, viaEncode) == Check::Ok && std::memcmp(bytes, viaEncode, kRecordSize) == 0, id,
        "encode differs from serializeUnchecked or refused");
}

// serializeUnchecked(r) is INVALID1 with `expect` and leaves `out` untouched,
// yet its CRC-protected mark is evidence; encode refuses it and zeroes.
static void expectInvalid(const Record& r, Check expect, const std::string& id) {
  static uint8_t bytes[kRecordSize], out[kRecordSize];
  static Record sentinel, rec;
  serializeUnchecked(r, bytes);
  std::memset(&sentinel, 0x5A, sizeof sentinel);
  rec = sentinel;
  const Decoded d = decode(bytes, kRecordSize, &rec);
  check(d.cls == Class::Invalid1 && d.check == expect, id,
        std::string("expected invalid1/") + checkName(expect) + ", got " + className(d.cls) + "/" + checkName(d.check));
  check(std::memcmp(&rec, &sentinel, sizeof rec) == 0, id, "invalid1 filled out");
  const MarkEvidence m = survivingMark(bytes, kRecordSize);
  check(m.present && m.mark == r.hw_op_seq, id, "invalid1 mark evidence");
  std::memset(out, 0xAA, sizeof out);
  const Check c = encode(r, out);
  bool zero = true;
  for (size_t i = 0; i < kRecordSize; ++i) zero = zero && out[i] == 0;
  check(c == expect && zero, id, std::string("encode returned ") + checkName(c) + (zero ? "" : ", output not zeroed"));
}

// ---- 1. CRC and partition table ----------------------------------------

static void testCrcAndLayout() {
  const char* kat = "123456789";
  check(crc32(reinterpret_cast<const uint8_t*>(kat), 9) == 0xCBF43926u, "crc32_known_answer", "CRC-32/IEEE check value");
  check(crc32(nullptr, 0) == 0, "crc32_empty", "CRC of nothing is 0");
  check(kRecordSize == 752, "record_size", "752 bytes");

  // The slot8 offsets must be those of partitions.csv (app0 ota_0, app1 ota_1).
  std::ifstream f("partitions.csv");
  std::string line;
  unsigned long off0 = 0, off1 = 0;
  while (std::getline(f, line)) {
    char name[16], type[16], sub[16];
    unsigned long off;
    if (std::sscanf(line.c_str(), " %15[^, ] , %15[^, ] , %15[^, ] , %lx", name, type, sub, &off) != 4) continue;
    if (std::string(type) == "app" && std::string(sub) == "ota_0") off0 = off;
    if (std::string(type) == "app" && std::string(sub) == "ota_1") off1 = off;
  }
  check(off0 == kOta0Offset && off1 == kOta1Offset, "partition_table", "kOta0Offset/kOta1Offset match partitions.csv");
}

// ---- 2. golden vectors -------------------------------------------------

static bool testVectors() {
  std::ifstream f("test/vectors/ngj1_records.txt");
  if (!f) {
    std::printf("cannot read test/vectors/ngj1_records.txt\n");
    return false;
  }
  std::string line;
  int n = 0, nValid = 0;
  static Record r, built;
  static uint8_t enc[kRecordSize];
  while (std::getline(f, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::istringstream in(line);
    std::string name, cls, chk, mark, h;
    Bytes b;
    if (!(in >> name >> cls >> chk >> mark >> h) || !unhex(h, b)) {
      std::printf("bad vector line: %.60s\n", line.c_str());
      return false;
    }
    ++n;
    std::memset(&r, 0, sizeof r);
    const Decoded d = decode(b.empty() ? nullptr : b.data(), b.size(), &r);
    check(cls == className(d.cls) && chk == checkName(d.check), "vector:" + name,
          "expected " + cls + "/" + chk + ", got " + className(d.cls) + "/" + checkName(d.check));
    const MarkEvidence m = survivingMark(b.empty() ? nullptr : b.data(), b.size());
    const std::string gotMark = m.present ? std::to_string(m.mark) : "-";
    check(gotMark == mark && (m.present || m.mark == 0), "vector_mark:" + name, "expected mark " + mark + ", got " + gotMark);
    if (cls != "valid1") continue;
    ++nValid;
    // decode -> encode reproduces the golden bytes
    check(encode(r, enc) == Check::Ok && b.size() == kRecordSize && std::memcmp(enc, b.data(), kRecordSize) == 0,
          "vector_roundtrip:" + name, "decode -> encode differs from golden bytes");
    // the record built field by field here encodes to the golden bytes
    if (!buildGolden(name, built)) {
      check(false, "vector_build:" + name, "no C++ builder for this valid vector");
      continue;
    }
    const Check c = encode(built, enc);
    const bool same = c == Check::Ok && std::memcmp(enc, b.data(), kRecordSize) == 0;
    check(same, "vector_exact:" + name, std::string("encode ") + checkName(c) + ", bytes " + (same ? "equal" : "differ"));
    if (!same && c == Check::Ok)
      for (size_t i = 0; i < kRecordSize; ++i)
        if (enc[i] != b[i]) {
          std::printf("     first difference at offset %zu: %02x != %02x\n", i, enc[i], b[i]);
          break;
        }
  }
  check(n == 45 && nValid == 12, "vector_count", "45 vectors, 12 valid");
  return true;
}

// ---- 3. valid shapes ---------------------------------------------------

static void testValidShapes() {
  static Record r;
  idle(r);
  expectValid(r, "idle_no_tombstone");
  idle(r);
  r.record_seq = 1;  // record_seq 1 without init_incomplete
  expectValid(r, "idle_seq1_no_init");
  idle(r);
  r.life_flags = kLifeFenceConflict;
  pat(r.fence_generation, 31);
  r.fence_ordinal = 1;
  expectValid(r, "idle_fence_conflict");
  const uint8_t outcomes[] = {kOutcomeFailed, kOutcomeRolledBack, kOutcomeConfirmed, kOutcomeUnresolved,
                              kOutcomeOperatorCleared};
  const uint8_t reasons[] = {kReasonSwitchRejected, kRollbackUnspecified, 0, kUnresUnclassified, 0};
  for (int i = 0; i < 5; ++i) {
    idle(r);
    pat(r.last_command_id, 10);
    r.last_op_seq = 4;  // = hw_op_seq
    r.last_outcome = outcomes[i];
    r.last_reason = reasons[i];
    expectValid(r, "idle_tombstone_outcome_" + std::to_string(outcomes[i]));
  }

  for (uint8_t p = kPhaseAdmitRequested; p <= kPhaseDoneRolledBack; ++p) {
    valid(r, p);
    expectValid(r, "phase_" + std::to_string(p));
    // UNRESOLVED from this entry phase with the same slots; V13 does not
    // require a trial boot for UNRESOLVED, so try both.
    for (int reason = kUnresJournalDegraded; reason <= kUnresolvedReasonMax; ++reason) {
      valid(r, p);
      r.phase = kPhaseUnresolved;
      r.entry_phase = p;
      r.unres_reason = static_cast<uint8_t>(reason);
      expectValid(r, "unresolved_from_" + std::to_string(p) + "_r" + std::to_string(reason));
    }
    valid(r, p);
    r.phase = kPhaseUnresolved;
    r.entry_phase = p;
    r.unres_reason = kUnresUnclassified;
    std::memset(r.trial_boot_id, 0, 16);
    expectValid(r, "unresolved_from_" + std::to_string(p) + "_no_trial");
  }
  valid(r, kPhaseVerified);  // E1 also for VERIFIED
  expectValid(r, "verified_e1");
  valid(r, kPhaseSelected);
  expectValid(r, "selected_e2");

  // E3fa (one slot) with every admission reason; E3fp per failed phase/reason.
  const uint8_t admissionReasons[] = {1, 2, 3, 4, 5};
  for (uint8_t reason : admissionReasons) {
    txn(r, kPhaseDoneFailed);
    failedAdmission(r);
    r.slots[2].reason = reason;
    expectValid(r, "e3fa_reason_" + std::to_string(reason));
  }
  struct PR {
    uint8_t phase, reason;
  };
  const PR fp[] = {{kFailedDownload, kReasonHttpError},          {kFailedDownload, kReasonInterrupted},
                   {kFailedDownload, kReasonJournalWriteFailed}, {kFailedVerify, kReasonOtadataChanged},
                   {kFailedVerify, kReasonInstallTimeout},       {kFailedSwitch, kReasonInterruptedBeforeSwitch},
                   {kFailedSwitch, kReasonSwitchRejected},       {kFailedSwitch, kReasonGenerationReplaced}};
  for (const PR& x : fp) {
    valid(r, kPhaseDoneFailed);
    r.slots[2].aux8 = x.phase;
    r.slots[2].reason = x.reason;
    expectValid(r, "e3fp_" + std::to_string(x.phase) + "_" + std::to_string(x.reason));
  }
  valid(r, kPhaseDoneFailed);
  r.slots[2].flags = 0;  // bytes unknown
  r.slots[2].aux32 = 0;
  expectValid(r, "e3fp_bytes_unknown");
  valid(r, kPhaseDoneFailed);
  r.slots[2].aux32 = 0;  // bytes_known with 0 bytes
  expectValid(r, "e3fp_bytes_zero");

  // every img/dest state and reset reason the slot tables allow
  for (uint8_t rr = 1; rr <= kResetReasonMax; ++rr) {
    valid(r, kPhaseConfirmed);
    r.slots[2].reset_reason = rr;
    expectValid(r, "confirmed_reset_" + std::to_string(rr));
  }
  const uint8_t dest[] = {kOtaPendingVerify, kOtaInvalid, kOtaAborted, kDestNotIntact};
  for (uint8_t s : dest)
    for (uint8_t reason = 1; reason <= kRollbackReasonMax; ++reason) {
      valid(r, kPhaseDoneRolledBack);
      r.slots[2].aux8 = s;
      r.slots[2].reason = reason;
      expectValid(r, "rolled_back_" + std::to_string(s) + "_" + std::to_string(reason));
    }

  // V8 boundaries
  valid(r, kPhaseAuthorized);
  r.txn_ordinal = 1;  // < assoc_ordinal, other generation (T16)
  pat(r.txn_generation, 77);
  expectValid(r, "txn_ordinal_below_assoc_other_gen");
  valid(r, kPhaseAuthorized);
  r.op_seq = r.hw_op_seq;
  r.artifact_size = 1;
  label(r.target_version, "1");
  label(r.target_build_hash, "x");
  expectValid(r, "minimal_values");

  // Snapshot shapes (B-3, B-5)
  valid(r, kPhaseAdmitRequested);  // tie: both selectable seq 1 -> sector 0
  r.snap_seq1 = 1;
  r.snap_state1 = kOtaNew;
  r.snap_flags = kSnapIntact0 | kSnapIntact1 | kSnapPredSector;
  expectValid(r, "snapshot_tie_sector0");
  valid(r, kPhaseAdmitRequested);  // active in sector 1: seq 3 (ota_0) -> pred sector 0, seq 4
  r.snap_seq0 = 2;
  r.snap_state0 = kOtaValid;
  r.snap_seq1 = 3;
  r.snap_state1 = kOtaValid;
  r.snap_flags = kSnapIntact0 | kSnapIntact1;
  r.pred_seq = 4;
  expectValid(r, "snapshot_active_sector1");
  valid(r, kPhaseAdmitRequested);  // sector 1 CRC-bad but not blank (garbage)
  r.snap_flags = kSnapIntact0 | kSnapPredSector;
  expectValid(r, "snapshot_sector1_garbage");
  valid(r, kPhaseAdmitRequested);  // source ota_1 seq 2 in sector 0 -> pred sector 1, seq 3
  r.source_slot.subtype = kSubtypeOta1;
  r.source_slot.offset = kOta1Offset;
  r.dest_slot.subtype = kSubtypeOta0;
  r.dest_slot.offset = kOta0Offset;
  r.snap_seq0 = 2;
  r.snap_state0 = kOtaValid;
  r.pred_seq = 3;
  expectValid(r, "snapshot_source_ota1");
  for (uint8_t other = kOtaNew; other <= kOtaOther; ++other) {  // inactive sector in any state, lower seq
    valid(r, kPhaseAdmitRequested);
    r.snap_seq0 = 5;
    r.snap_state0 = kOtaValid;
    r.snap_seq1 = 4;
    r.snap_state1 = other;
    r.snap_flags = kSnapIntact0 | kSnapIntact1 | kSnapPredSector;
    r.pred_seq = 6;
    expectValid(r, "snapshot_other_state_" + std::to_string(other));
  }
}

// ---- 4. one mutation per rule clause -------------------------------------

typedef void (*Mut)(Record&);
struct Case {
  const char* name;
  uint8_t base;  // 0xFF: idle(), else valid(phase)
  Check expect;
  Mut mut;
};

static const uint8_t kIdle = 0xFF;

static const Case kCases[] = {
    // V1 codes and labels
    {"v1_life_flag_bit4", kIdle, Check::V1Code, [](Record& r) { r.life_flags = 0x10; }},
    {"v1_life_flag_bit15", kIdle, Check::V1Code, [](Record& r) { r.life_flags = 0x8000; }},
    {"v1_last_running_slot_2", kIdle, Check::V1Code, [](Record& r) { r.last_running_slot = 2; }},
    {"v1_outcome_6", kIdle, Check::V1Code,
     [](Record& r) { r.last_outcome = 6; r.last_op_seq = 1; }},
    {"v1_failed_outcome_reason_20", kIdle, Check::V1Code,
     [](Record& r) { r.last_outcome = kOutcomeFailed; r.last_reason = 20; r.last_op_seq = 1; }},
    {"v1_failed_outcome_reason_0", kIdle, Check::V1Code,
     [](Record& r) { r.last_outcome = kOutcomeFailed; r.last_op_seq = 1; }},
    {"v1_rolled_back_outcome_reason_6", kIdle, Check::V1Code,
     [](Record& r) { r.last_outcome = kOutcomeRolledBack; r.last_reason = 6; r.last_op_seq = 1; }},
    {"v1_unresolved_outcome_reason_7", kIdle, Check::V1Code,
     [](Record& r) { r.last_outcome = kOutcomeUnresolved; r.last_reason = 7; r.last_op_seq = 1; }},
    {"v1_confirmed_outcome_with_reason", kIdle, Check::V1Code,
     [](Record& r) { r.last_outcome = kOutcomeConfirmed; r.last_reason = 1; r.last_op_seq = 1; }},
    {"v1_cleared_outcome_with_reason", kIdle, Check::V1Code,
     [](Record& r) { r.last_outcome = kOutcomeOperatorCleared; r.last_reason = 1; r.last_op_seq = 1; }},
    {"v1_phase_10", kPhaseTrial, Check::V1Code, [](Record& r) { r.phase = 10; }},
    {"v1_entry_phase_10", kPhaseTrial, Check::V1Code, [](Record& r) { r.entry_phase = 10; }},
    {"v1_unres_reason_7", kPhaseTrial, Check::V1Code,
     [](Record& r) { r.phase = kPhaseUnresolved; r.entry_phase = kPhaseTrial; r.unres_reason = 7; }},
    {"v1_snap_state_8", kPhaseAuthorized, Check::V1Code, [](Record& r) { r.snap_state0 = 8; }},
    {"v1_snap_flag_bit5", kPhaseAuthorized, Check::V1Code, [](Record& r) { r.snap_flags |= 0x20; }},
    {"v1_slot_kind_6", kPhaseTrial, Check::V1Code, [](Record& r) { r.slots[2].kind = 6; }},
    {"v1_slot_flag_bit1", kPhaseDoneFailed, Check::V1Code, [](Record& r) { r.slots[2].flags |= 2; }},
    {"v1_failed_phase_0", kPhaseDoneFailed, Check::V1Code, [](Record& r) { r.slots[2].aux8 = 0; }},
    {"v1_failed_phase_5", kPhaseDoneFailed, Check::V1Code, [](Record& r) { r.slots[2].aux8 = 5; }},
    {"v1_failed_reason_0", kPhaseDoneFailed, Check::V1Code, [](Record& r) { r.slots[2].reason = 0; }},
    {"v1_failed_reason_20", kPhaseDoneFailed, Check::V1Code, [](Record& r) { r.slots[2].reason = 20; }},
    {"v1_confirmed_img_state_0", kPhaseConfirmed, Check::V1Code, [](Record& r) { r.slots[2].aux8 = 0; }},
    {"v1_confirmed_img_state_10", kPhaseConfirmed, Check::V1Code, [](Record& r) { r.slots[2].aux8 = 10; }},
    {"v1_confirmed_reset_0", kPhaseConfirmed, Check::V1Code, [](Record& r) { r.slots[2].reset_reason = 0; }},
    {"v1_confirmed_reset_12", kPhaseConfirmed, Check::V1Code, [](Record& r) { r.slots[2].reset_reason = 12; }},
    {"v1_rollback_reason_0", kPhaseDoneRolledBack, Check::V1Code, [](Record& r) { r.slots[2].reason = 0; }},
    {"v1_rollback_reason_6", kPhaseDoneRolledBack, Check::V1Code, [](Record& r) { r.slots[2].reason = 6; }},
    {"v1_dest_img_state_valid", kPhaseDoneRolledBack, Check::V1Code, [](Record& r) { r.slots[2].aux8 = kOtaValid; }},
    {"v1_dest_img_state_new", kPhaseDoneRolledBack, Check::V1Code, [](Record& r) { r.slots[2].aux8 = kOtaNew; }},
    {"v1_dest_img_state_no_entry", kPhaseDoneRolledBack, Check::V1Code, [](Record& r) { r.slots[2].aux8 = 8; }},
    {"v1_label_non_ascii", kPhaseAuthorized, Check::V1Label, [](Record& r) { r.target_version[1] = 0x80; }},
    {"v1_label_byte_after_nul", kPhaseAuthorized, Check::V1Label, [](Record& r) { r.source_build_hash[39] = 'x'; }},
    {"v1_label_idle_nonzero", kIdle, Check::V1Label, [](Record& r) { r.target_build_hash[1] = 'x'; }},
    // V2
    {"v2_baseline_absent", kIdle, Check::V2, [](Record& r) { std::memset(r.baseline_id, 0, 16); }},
    {"v2_assoc_generation_absent", kIdle, Check::V2, [](Record& r) { std::memset(r.assoc_generation, 0, 16); }},
    {"v2_assoc_ordinal_0", kIdle, Check::V2, [](Record& r) { r.assoc_ordinal = 0; }},
    // V3
    {"v3_hw_op_seq_below_floor", kIdle, Check::V3, [](Record& r) { r.baseline_floor = 5; }},
    // V4
    {"v4_two_fence_flags", kIdle, Check::V4,
     [](Record& r) {
       r.life_flags = kLifeFenceRegression | kLifeFenceConflict;
       pat(r.fence_generation, 30);
       r.fence_ordinal = 1;
     }},
    {"v4_flag_without_fields", kIdle, Check::V4, [](Record& r) { r.life_flags = kLifeFenceConflict; }},
    {"v4_flag_without_ordinal", kIdle, Check::V4,
     [](Record& r) { r.life_flags = kLifeFenceRegression; pat(r.fence_generation, 30); }},
    {"v4_flag_without_generation", kIdle, Check::V4,
     [](Record& r) { r.life_flags = kLifeFenceRegression; r.fence_ordinal = 2; }},
    {"v4_generation_without_flag", kIdle, Check::V4, [](Record& r) { pat(r.fence_generation, 30); }},
    {"v4_ordinal_without_flag", kIdle, Check::V4, [](Record& r) { r.fence_ordinal = 2; }},
    // V5
    {"v5_init_incomplete_seq2", kIdle, Check::V5, [](Record& r) { r.life_flags = kLifeInitIncomplete; }},
    {"v5_init_incomplete_with_txn", kPhaseAdmitRequested, Check::V5,
     [](Record& r) { r.life_flags = kLifeInitIncomplete; r.record_seq = 1; }},
    // V6
    {"v6_none_with_command", kIdle, Check::V6, [](Record& r) { pat(r.last_command_id, 10); }},
    {"v6_none_with_op_seq", kIdle, Check::V6, [](Record& r) { r.last_op_seq = 1; }},
    {"v6_none_with_reason", kIdle, Check::V6, [](Record& r) { r.last_reason = 1; }},
    {"v6_outcome_without_fields", kIdle, Check::V6, [](Record& r) { r.last_outcome = kOutcomeConfirmed; }},
    {"v6_last_op_seq_above_mark", kIdle, Check::V6,
     [](Record& r) { r.last_outcome = kOutcomeConfirmed; pat(r.last_command_id, 10); r.last_op_seq = 5; }},
    // V7 (idle / NONE contradictions)
    {"v7_none_with_entry_phase", kIdle, Check::V7, [](Record& r) { r.entry_phase = kPhaseTrial; }},
    {"v7_none_with_unres_reason", kIdle, Check::V7, [](Record& r) { r.unres_reason = 1; }},
    {"v7_none_with_command", kIdle, Check::V7, [](Record& r) { pat(r.command_id, 10); }},
    {"v7_none_with_admission", kIdle, Check::V7, [](Record& r) { pat(r.admission_id, 12); }},
    {"v7_none_with_snapshot", kIdle, Check::V7, [](Record& r) { r.snap_flags = kSnapBlank1; }},
    {"v7_none_with_pred_seq", kIdle, Check::V7, [](Record& r) { r.pred_seq = 2; }},
    {"v7_none_with_trial_boot", kIdle, Check::V7, [](Record& r) { pat(r.trial_boot_id, kTrialSeed); }},
    {"v7_none_with_slot1", kIdle, Check::V7, [](Record& r) { acc(r); }},
    {"v7_none_with_slot3_failed", kIdle, Check::V7, [](Record& r) { failedAdmission(r); }},
    {"v7_none_with_source_slot", kIdle, Check::V7, [](Record& r) { r.source_slot.subtype = kSubtypeOta0; }},
    // V8
    {"v8_txn_generation_absent", kPhaseAuthorized, Check::V8, [](Record& r) { std::memset(r.txn_generation, 0, 16); }},
    {"v8_txn_ordinal_0", kPhaseAuthorized, Check::V8, [](Record& r) { r.txn_ordinal = 0; }},
    {"v8_txn_ordinal_above_assoc", kPhaseAuthorized, Check::V8, [](Record& r) { r.txn_ordinal = 4; }},
    {"v8_equal_ordinal_other_generation", kPhaseAuthorized, Check::V8, [](Record& r) { pat(r.txn_generation, 77); }},
    {"v8_command_absent", kPhaseAuthorized, Check::V8, [](Record& r) { std::memset(r.command_id, 0, 8); }},
    {"v8_admission_nonce_absent", kPhaseAuthorized, Check::V8, [](Record& r) { std::memset(r.admission_nonce, 0, 16); }},
    {"v8_session_nonce_absent", kPhaseAuthorized, Check::V8, [](Record& r) { std::memset(r.session_nonce, 0, 16); }},
    {"v8_admit_boot_absent", kPhaseAdmitRequested, Check::V8, [](Record& r) { std::memset(r.admit_boot_id, 0, 16); }},
    {"v8_op_seq_0", kPhaseAuthorized, Check::V8, [](Record& r) { r.op_seq = 0; }},
    {"v8_op_seq_above_mark", kPhaseAuthorized, Check::V8, [](Record& r) { r.op_seq = 6; }},
    {"v8_artifact_size_0", kPhaseAdmitRequested, Check::V8, [](Record& r) { r.artifact_size = 0; }},
    {"v8_target_version_empty", kPhaseAuthorized, Check::V8, [](Record& r) { std::memset(r.target_version, 0, 32); }},
    {"v8_target_build_empty", kPhaseAuthorized, Check::V8, [](Record& r) { std::memset(r.target_build_hash, 0, 40); }},
    {"v8_source_version_empty", kPhaseAuthorized, Check::V8, [](Record& r) { std::memset(r.source_version, 0, 32); }},
    {"v8_source_build_empty", kPhaseAuthorized, Check::V8, [](Record& r) { std::memset(r.source_build_hash, 0, 40); }},
    {"v8_same_slots", kPhaseAuthorized, Check::V8, [](Record& r) { r.dest_slot = r.source_slot; }},
    {"v8_unknown_subtype", kPhaseAuthorized, Check::V8, [](Record& r) { r.dest_slot.subtype = 0x12; }},
    {"v8_factory_subtype", kPhaseAuthorized, Check::V8,
     [](Record& r) { r.source_slot.subtype = 0x00; r.source_slot.offset = kOta0Offset; }},
    {"v8_offset_mismatch", kPhaseAuthorized, Check::V8, [](Record& r) { r.dest_slot.offset = kOta0Offset; }},
    {"v8_offset_off_by_one", kPhaseAuthorized, Check::V8, [](Record& r) { r.source_slot.offset = kOta0Offset + 1; }},
    {"v8_slots_absent", kPhaseAuthorized, Check::V8,
     [](Record& r) { std::memset(&r.source_slot, 0, sizeof r.source_slot); }},
    // V9 (event-slot occupancy)
    {"v9_installed_in_slot1", kPhaseAuthorized, Check::V9,
     [](Record& r) { r.slots[0].kind = kKindInstalled; }},
    {"v9_accepted_in_slot2", kPhaseSelected, Check::V9, [](Record& r) { r.slots[1].kind = kKindAccepted; }},
    {"v9_confirmed_in_slot2", kPhaseSelected, Check::V9,
     [](Record& r) { conf(r); r.slots[1] = r.slots[2]; std::memset(&r.slots[2], 0, sizeof r.slots[2]); }},
    {"v9_failed_in_slot1", kPhaseAuthorized, Check::V9,
     [](Record& r) { failedAdmission(r); r.slots[0] = r.slots[2]; std::memset(&r.slots[2], 0, sizeof r.slots[2]); }},
    {"v9_installed_without_accepted", kPhaseSelected, Check::V9,
     [](Record& r) { std::memset(&r.slots[0], 0, sizeof r.slots[0]); }},
    {"v9_failed_after_installed", kPhaseSelected, Check::V9,
     [](Record& r) { failedVerify(r); r.phase = kPhaseDoneFailed; }},
    {"v9_confirmed_without_installed", kPhaseAuthorized, Check::V9, [](Record& r) { conf(r); }},
    {"v9_empty_slot2_with_payload", kPhaseAuthorized, Check::V9, [](Record& r) { r.slots[1].payload_sha256[0] = 1; }},
    {"v9_empty_slot3_with_boot", kPhaseSelected, Check::V9, [](Record& r) { r.slots[2].event_boot_id[0] = 1; }},
    {"v9_empty_slot1_with_reason", kPhaseAdmitRequested, Check::V9, [](Record& r) { r.slots[0].reason = 1; }},
    // V10
    {"v10_slot1_without_admission", kPhaseAuthorized, Check::V10,
     [](Record& r) { std::memset(r.admission_id, 0, 16); }},
    {"v10_admission_without_slot1", kPhaseAdmitRequested, Check::V10, [](Record& r) { pat(r.admission_id, 12); }},
    {"v10_e3fa_with_admission", kPhaseDoneFailed, Check::V10,
     [](Record& r) { std::memset(&r.slots[0], 0, sizeof r.slots[0]); r.slots[2].aux8 = kFailedAdmission; }},
    // V11
    {"v11_admit_requested_e1", kPhaseAuthorized, Check::V11, [](Record& r) { r.phase = kPhaseAdmitRequested; }},
    {"v11_authorized_e2", kPhaseSelected, Check::V11, [](Record& r) { r.phase = kPhaseAuthorized; }},
    {"v11_verified_e0", kPhaseAdmitRequested, Check::V11, [](Record& r) { r.phase = kPhaseVerified; }},
    {"v11_trial_e1", kPhaseVerified, Check::V11,
     [](Record& r) { r.phase = kPhaseTrial; pat(r.trial_boot_id, kTrialSeed); }},
    {"v11_confirmed_e3r", kPhaseDoneRolledBack, Check::V11, [](Record& r) { r.phase = kPhaseConfirmed; }},
    {"v11_rolled_back_e3c", kPhaseConfirmed, Check::V11, [](Record& r) { r.phase = kPhaseDoneRolledBack; }},
    {"v11_done_failed_e2", kPhaseSelected, Check::V11, [](Record& r) { r.phase = kPhaseDoneFailed; }},
    {"v11_confirmed_e2", kPhaseTrial, Check::V11, [](Record& r) { r.phase = kPhaseConfirmed; }},
    {"v11_unresolved_entry_set_mismatch", kPhaseSelected, Check::V11,
     [](Record& r) { r.phase = kPhaseUnresolved; r.entry_phase = kPhaseAuthorized; r.unres_reason = 1; }},
    // V12
    {"v12_entry_phase_not_unresolved", kPhaseTrial, Check::V12, [](Record& r) { r.entry_phase = kPhaseTrial; }},
    {"v12_unres_reason_not_unresolved", kPhaseTrial, Check::V12, [](Record& r) { r.unres_reason = 1; }},
    {"v12_unresolved_without_entry", kPhaseTrial, Check::V12,
     [](Record& r) { r.phase = kPhaseUnresolved; r.unres_reason = 1; }},
    {"v12_unresolved_without_reason", kPhaseTrial, Check::V12,
     [](Record& r) { r.phase = kPhaseUnresolved; r.entry_phase = kPhaseTrial; }},
    {"v12_unresolved_from_unresolved", kPhaseTrial, Check::V12,
     [](Record& r) { r.phase = kPhaseUnresolved; r.entry_phase = kPhaseUnresolved; r.unres_reason = 1; }},
    // V13
    {"v13_trial_without_trial_boot", kPhaseTrial, Check::V13, [](Record& r) { std::memset(r.trial_boot_id, 0, 16); }},
    {"v13_confirmed_without_trial_boot", kPhaseConfirmed, Check::V13,
     [](Record& r) { std::memset(r.trial_boot_id, 0, 16); }},
    {"v13_trial_boot_in_selected", kPhaseSelected, Check::V13, [](Record& r) { pat(r.trial_boot_id, kTrialSeed); }},
    {"v13_trial_boot_in_admit_requested", kPhaseAdmitRequested, Check::V13,
     [](Record& r) { pat(r.trial_boot_id, kTrialSeed); }},
    {"v13_trial_boot_in_done_failed", kPhaseDoneFailed, Check::V13, [](Record& r) { pat(r.trial_boot_id, kTrialSeed); }},
    // V14 (slot facts)
    {"v14_accepted_other_boot", kPhaseAuthorized, Check::V14, [](Record& r) { r.slots[0].event_boot_id[3] ^= 1; }},
    {"v14_installed_other_boot", kPhaseSelected, Check::V14, [](Record& r) { r.slots[1].event_boot_id[0] ^= 1; }},
    {"v14_accepted_with_flags", kPhaseAuthorized, Check::V14, [](Record& r) { r.slots[0].flags = 1; }},
    {"v14_accepted_with_reason", kPhaseAuthorized, Check::V14, [](Record& r) { r.slots[0].reason = 1; }},
    {"v14_accepted_with_aux8", kPhaseAuthorized, Check::V14, [](Record& r) { r.slots[0].aux8 = 1; }},
    {"v14_installed_with_aux32", kPhaseSelected, Check::V14, [](Record& r) { r.slots[1].aux32 = 1; }},
    {"v14_installed_with_reset", kPhaseSelected, Check::V14, [](Record& r) { r.slots[1].reset_reason = 1; }},
    {"v14_failed_reason_wrong_phase", kPhaseDoneFailed, Check::V14,
     [](Record& r) { r.slots[2].aux8 = kFailedDownload; }},  // checksum_mismatch is verify-only
    {"v14_failed_switch_http", kPhaseDoneFailed, Check::V14,
     [](Record& r) { r.slots[2].aux8 = kFailedSwitch; r.slots[2].reason = kReasonHttpError; }},
    {"v14_failed_admission_after_accepted", kPhaseDoneFailed, Check::V14,
     [](Record& r) { r.slots[2].aux8 = kFailedAdmission; r.slots[2].reason = 1; r.slots[2].aux32 = 0; }},
    {"v14_failed_verify_without_accepted", kPhaseDoneFailed, Check::V14,
     [](Record& r) { std::memset(&r.slots[0], 0, sizeof r.slots[0]); std::memset(r.admission_id, 0, 16); }},
    {"v14_admission_bytes_unknown", kPhaseDoneFailed, Check::V14,
     [](Record& r) {
       std::memset(&r.slots[0], 0, sizeof r.slots[0]);
       std::memset(r.admission_id, 0, 16);
       failedAdmission(r);
       r.slots[2].flags = 0;
     }},
    {"v14_admission_bytes_nonzero", kPhaseDoneFailed, Check::V14,
     [](Record& r) {
       std::memset(&r.slots[0], 0, sizeof r.slots[0]);
       std::memset(r.admission_id, 0, 16);
       failedAdmission(r);
       r.slots[2].aux32 = 1;
     }},
    {"v14_bytes_above_artifact", kPhaseDoneFailed, Check::V14, [](Record& r) { r.slots[2].aux32 = 1100001; }},
    {"v14_bytes_without_bytes_known", kPhaseDoneFailed, Check::V14, [](Record& r) { r.slots[2].flags = 0; }},
    {"v14_failed_with_reset", kPhaseDoneFailed, Check::V14, [](Record& r) { r.slots[2].reset_reason = 1; }},
    {"v14_failed_boot_absent", kPhaseDoneFailed, Check::V14,
     [](Record& r) { std::memset(r.slots[2].event_boot_id, 0, 16); }},
    {"v14_confirmed_not_valid", kPhaseConfirmed, Check::V14, [](Record& r) { r.slots[2].aux8 = kOtaPendingVerify; }},
    {"v14_confirmed_on_admit_boot", kPhaseConfirmed, Check::V14, [](Record& r) { pat(r.slots[2].event_boot_id, kAdmitSeed); }},
    {"v14_confirmed_with_reason", kPhaseConfirmed, Check::V14, [](Record& r) { r.slots[2].reason = 1; }},
    {"v14_confirmed_with_bytes_known", kPhaseConfirmed, Check::V14, [](Record& r) { r.slots[2].flags = 1; }},
    {"v14_confirmed_with_aux32", kPhaseConfirmed, Check::V14, [](Record& r) { r.slots[2].aux32 = 1; }},
    {"v14_confirmed_boot_absent", kPhaseConfirmed, Check::V14,
     [](Record& r) { std::memset(r.slots[2].event_boot_id, 0, 16); }},
    {"v14_rolled_back_with_flags", kPhaseDoneRolledBack, Check::V14, [](Record& r) { r.slots[2].flags = 1; }},
    {"v14_rolled_back_with_aux32", kPhaseDoneRolledBack, Check::V14, [](Record& r) { r.slots[2].aux32 = 1; }},
    {"v14_rolled_back_with_reset", kPhaseDoneRolledBack, Check::V14, [](Record& r) { r.slots[2].reset_reason = 1; }},
    {"v14_rolled_back_boot_absent", kPhaseDoneRolledBack, Check::V14,
     [](Record& r) { std::memset(r.slots[2].event_boot_id, 0, 16); }},
    // V15a
    {"v15a_record_seq_0", kIdle, Check::V15a, [](Record& r) { r.record_seq = 0; }},
    {"v15a_record_seq_max_plus_1", kPhaseTrial, Check::V15a, [](Record& r) { r.record_seq = 0xFFFFFFFF; }},
    // V15b (snapshot, transaction only)
    {"v15b_snapshot_all_zero", kPhaseAuthorized, Check::V15b,
     [](Record& r) { r.snap_seq0 = r.snap_seq1 = r.pred_seq = 0; r.snap_state0 = r.snap_state1 = r.snap_flags = 0; }},
    {"v15b_not_intact_with_seq", kPhaseAuthorized, Check::V15b, [](Record& r) { r.snap_seq1 = 2; }},
    {"v15b_not_intact_with_state", kPhaseAuthorized, Check::V15b, [](Record& r) { r.snap_state1 = kOtaAborted; }},
    {"v15b_intact_state_0", kPhaseAuthorized, Check::V15b,
     [](Record& r) { r.snap_flags |= kSnapIntact1; r.snap_flags &= ~kSnapBlank1; r.snap_seq1 = 0; }},
    {"v15b_intact_seq_ffffffff", kPhaseAuthorized, Check::V15b,
     [](Record& r) {
       r.snap_flags = kSnapIntact0 | kSnapIntact1 | kSnapPredSector;
       r.snap_seq1 = 0xFFFFFFFF;
       r.snap_state1 = kOtaAborted;
     }},
    {"v15b_blank_and_intact", kPhaseAuthorized, Check::V15b,
     [](Record& r) { r.snap_flags |= kSnapIntact1; r.snap_seq1 = 0; r.snap_state1 = kOtaAborted; }},
    {"v15b_active_in_dest_slot", kPhaseAuthorized, Check::V15b, [](Record& r) { r.snap_seq0 = 2; r.pred_seq = 3; }},
    {"v15b_active_not_valid", kPhaseAuthorized, Check::V15b, [](Record& r) { r.snap_state0 = kOtaPendingVerify; }},
    {"v15b_active_new", kPhaseAuthorized, Check::V15b, [](Record& r) { r.snap_state0 = kOtaNew; }},
    {"v15b_no_selectable", kPhaseAuthorized, Check::V15b, [](Record& r) { r.snap_state0 = kOtaInvalid; }},
    {"v15b_pred_sector_not_other_of_active", kPhaseAuthorized, Check::V15b,
     [](Record& r) {  // sector 1 {3 valid} is higher: active is ota_0 in sector 1, so pred sector must be 0
       r.snap_seq1 = 3;
       r.snap_state1 = kOtaValid;
       r.snap_flags = kSnapIntact0 | kSnapIntact1 | kSnapPredSector;
       r.pred_seq = 4;
     }},
    {"v15b_pred_sector_wrong", kPhaseAuthorized, Check::V15b, [](Record& r) { r.snap_flags &= ~kSnapPredSector; }},
    {"v15b_pred_seq_plus_1", kPhaseAuthorized, Check::V15b, [](Record& r) { r.pred_seq = 3; }},
    {"v15b_pred_seq_minus_1", kPhaseAuthorized, Check::V15b, [](Record& r) { r.pred_seq = 1; }},
    {"v15b_pred_seq_plus_2", kPhaseAuthorized, Check::V15b, [](Record& r) { r.pred_seq = 4; }},
    {"v15b_unresolved_snapshot_zero", kPhaseTrial, Check::V15b,
     [](Record& r) {
       r.phase = kPhaseUnresolved;
       r.entry_phase = kPhaseTrial;
       r.unres_reason = 1;
       r.snap_seq0 = r.pred_seq = 0;
       r.snap_state0 = r.snap_flags = 0;
     }},
};

static void testRuleCases() {
  static Record r;
  int perRule[32] = {0};
  for (const Case& c : kCases) {
    if (c.base == kIdle)
      idle(r);
    else
      valid(r, c.base);
    c.mut(r);
    expectInvalid(r, c.expect, c.name);
    ++perRule[static_cast<int>(c.expect)];
  }
  // every V rule has at least one rejected case
  for (int k = static_cast<int>(Check::V1Reserved); k <= static_cast<int>(Check::V15b); ++k)
    check(perRule[k] > 0 || k == static_cast<int>(Check::V1Reserved), std::string("coverage_") + checkName(Check(k)),
          "no negative case");
}

// ---- 5. reserved bytes, bit flips, truncation, `out` ownership -----------

static void testBytes() {
  // §7.2 reserved bytes, transcribed from the contract table (not the codec).
  static const size_t kRes[][2] = {{5, 1},   {12, 4},  {18, 2},  {121, 11}, {150, 2}, {155, 1}, {393, 3},
                                   {401, 3}, {531, 1}, {548, 4}, {577, 7},  {641, 7}, {705, 7}, {744, 4}};
  static Record r;
  static uint8_t b[kRecordSize], m[kRecordSize];
  const uint8_t bases[] = {kIdle, kPhaseConfirmed};
  int reservedCount = 0;
  for (uint8_t base : bases) {
    if (base == kIdle)
      idle(r);
    else
      valid(r, base);
    serializeUnchecked(r, b);
    for (const auto& span : kRes)
      for (size_t i = span[0]; i < span[0] + span[1]; ++i) {
        std::memcpy(m, b, kRecordSize);
        m[i] = 0x01;
        reseal(m);
        const Decoded d = decode(m, kRecordSize, nullptr);
        // in an idle record the txn area is checked by V7 too, but V1 is first
        check(d.cls == Class::Invalid1 && d.check == Check::V1Reserved, "reserved_" + std::to_string(i),
              std::string("got ") + className(d.cls) + "/" + checkName(d.check));
        ++reservedCount;
      }
  }
  check(reservedCount == 2 * 57, "reserved_count", "57 reserved bytes per record");

  // every single-bit flip without resealing: magic -> magic, rec_len ->
  // length, anything else -> crc
  valid(r, kPhaseDoneRolledBack);
  serializeUnchecked(r, b);
  for (size_t i = 0; i < kRecordSize; ++i)
    for (int bit = 0; bit < 8; ++bit) {
      std::memcpy(m, b, kRecordSize);
      m[i] ^= static_cast<uint8_t>(1u << bit);
      const Decoded d = decode(m, kRecordSize, nullptr);
      const Check want = i < 4 ? Check::Magic : (i == 6 || i == 7) ? Check::Length : Check::Crc;
      if (d.cls != Class::Bad || d.check != want) {
        check(false, "bitflip_" + std::to_string(i) + "_" + std::to_string(bit),
              std::string("got ") + className(d.cls) + "/" + checkName(d.check));
      } else {
        ++checks;
      }
    }

  // truncation and oversize, in a larger buffer so nothing reads outside
  static uint8_t big[2048];
  std::memset(big, 0, sizeof big);
  std::memcpy(big, b, kRecordSize);
  for (size_t len = 0; len < kRecordSize; ++len) {
    const Decoded d = decode(big, len, nullptr);
    const Check want = len < 16 ? Check::Short : Check::Length;
    if (d.cls != Class::Bad || d.check != want)
      check(false, "truncated_" + std::to_string(len), std::string("got ") + className(d.cls) + "/" + checkName(d.check));
    else
      ++checks;
  }
  for (size_t len = kRecordSize + 1; len <= sizeof big; len += 13) {
    const Decoded d = decode(big, len, nullptr);
    check(d.cls == Class::Bad && d.check == Check::Length, "oversized_" + std::to_string(len), "expected bad/length");
  }
  check(decode(nullptr, 0, nullptr).check == Check::Short, "null_empty", "null buffer is short");

  // CRC computed over a wrong range must fail: CRC right only over 0..747
  std::memcpy(m, b, kRecordSize);
  const uint32_t wrong = crc32(m, kRecordSize);  // over the CRC field too
  for (int k = 0; k < 4; ++k) m[748 + k] = static_cast<uint8_t>(wrong >> (8 * k));
  check(decode(m, kRecordSize, nullptr).check == Check::Crc, "crc_wrong_range", "CRC over 0..751 rejected");

  // `out` is written only for 752-byte schema-1 records with a right CRC
  static Record sentinel, out;
  std::memset(&sentinel, 0x5A, sizeof sentinel);
  std::memcpy(m, b, kRecordSize);
  m[4] = 2;
  reseal(m);
  out = sentinel;
  check(decode(m, kRecordSize, &out).cls == Class::Future && std::memcmp(&out, &sentinel, sizeof out) == 0,
        "out_untouched_future", "future record must not fill out");
  m[4] = 0;
  reseal(m);
  out = sentinel;
  check(decode(m, kRecordSize, &out).cls == Class::Past && std::memcmp(&out, &sentinel, sizeof out) == 0,
        "out_untouched_past", "past record must not fill out");
  out = sentinel;
  check(decode(b, 751, &out).cls == Class::Bad && std::memcmp(&out, &sentinel, sizeof out) == 0, "out_untouched_bad",
        "bad record must not fill out");
  // an INVALID1 record does not fill out; its mark is evidence (§5.5.4)
  valid(r, kPhaseTrial);
  r.hw_op_seq = 41;
  r.op_seq = 41;
  std::memset(r.trial_boot_id, 0, 16);  // V13
  serializeUnchecked(r, m);
  out = sentinel;
  const Decoded d = decode(m, kRecordSize, &out);
  const MarkEvidence ev = survivingMark(m, kRecordSize);
  check(d.cls == Class::Invalid1 && d.check == Check::V13 && std::memcmp(&out, &sentinel, sizeof out) == 0,
        "invalid1_out_untouched", "invalid1 must not fill out");
  check(ev.present && ev.mark == 41, "invalid1_mark_evidence", "invalid1 exposes its CRC-protected mark");

  // deterministic: same record, same bytes, whatever the buffer held
  static uint8_t e1[kRecordSize], e2[kRecordSize];
  valid(r, kPhaseConfirmed);
  std::memset(e1, 0x00, sizeof e1);
  std::memset(e2, 0xFF, sizeof e2);
  check(encode(r, e1) == Check::Ok && encode(r, e2) == Check::Ok && std::memcmp(e1, e2, kRecordSize) == 0,
        "deterministic", "two encodes differ");
}

// §4.2.3 "which failed reason belongs to which phase", transcribed by token
// position (failed_reason 1..19), and §7.2.1 dest_img_state: every value of
// the byte is accepted exactly when the contract permits it.
static void testCodeMatrices() {
  static const char* kPermitted[5] = {
      "",
      "1 2 3 4 5",                         // admission
      "6 7 8 9 10 4 5",                    // download
      "11 12 13 14 15 16 17 9 4 5",        // verify
      "9 4 18 19",                         // switch
  };
  static Record r;
  for (int phase = 1; phase <= 4; ++phase)
    for (int reason = 1; reason <= 19; ++reason) {
      bool allowed = false;
      std::istringstream in(kPermitted[phase]);
      int v;
      while (in >> v) allowed = allowed || v == reason;
      if (phase == kFailedAdmission) {
        txn(r, kPhaseDoneFailed);
        failedAdmission(r);
      } else {
        valid(r, kPhaseDoneFailed);
        r.slots[2].aux8 = static_cast<uint8_t>(phase);
      }
      r.slots[2].reason = static_cast<uint8_t>(reason);
      const std::string id = "failed_matrix_" + std::to_string(phase) + "_" + std::to_string(reason);
      if (allowed)
        expectValid(r, id);
      else
        expectInvalid(r, Check::V14, id);
    }
  for (int s = 0; s < 256; ++s) {
    valid(r, kPhaseDoneRolledBack);
    r.slots[2].aux8 = static_cast<uint8_t>(s);
    const std::string id = "dest_img_state_" + std::to_string(s);
    if (s == 2 || s == 4 || s == 5 || s == 10)
      expectValid(r, id);
    else
      expectInvalid(r, Check::V1Code, id);
  }
  for (int s = 0; s < 256; ++s) {  // confirmed: a known img_state, and it must be valid
    valid(r, kPhaseConfirmed);
    r.slots[2].aux8 = static_cast<uint8_t>(s);
    const std::string id = "confirmed_img_state_" + std::to_string(s);
    if (s == 3)
      expectValid(r, id);
    else
      expectInvalid(r, s >= 1 && s <= 9 ? Check::V14 : Check::V1Code, id);
  }
}

// Unconstrained fields carry arbitrary values through unchanged.
static void testRoundTripValues() {
  static Record r;
  uint32_t x = 0x12345678u;
  for (int round = 0; round < 200; ++round) {
    valid(r, static_cast<uint8_t>(kPhaseAdmitRequested + round % 8));
    uint8_t* fields[] = {r.last_running_sha256, r.fingerprint, r.artifact_sha256, r.source_sha256,
                         r.slots[0].payload_sha256, r.slots[1].payload_sha256, r.slots[2].payload_sha256};
    for (int k = 0; k < 7; ++k) {
      uint8_t* f = fields[k];
      if (k >= 4 && r.slots[k - 4].kind == kKindEmpty) continue;  // an empty slot stays zero (V9)
      for (int i = 0; i < 32; ++i) {
        x = x * 1664525u + 1013904223u;
        f[i] = static_cast<uint8_t>(x >> 24);
      }
    }
    x = x * 1664525u + 1013904223u;
    r.assoc_grant_rev = x;
    r.last_running_len = x ^ 0xA5A5A5A5u;
    r.source_len = ~x;
    r.last_running_slot = x & 1;
    expectValid(r, "roundtrip_values_" + std::to_string(round));
  }
}

// ---- 6. R-01 envelope and §5.5.4 mark evidence ---------------------------

static void sealTail(Bytes& b) {
  const uint32_t c = crc32(b.data(), b.size() - 4);
  for (int k = 0; k < 4; ++k) b[b.size() - 4 + k] = static_cast<uint8_t>(c >> (8 * k));
}

// A framed n-byte blob (n >= 16): header, mark at 132 if it fits, tail CRC.
static Bytes framed(uint8_t schema, size_t n, uint32_t mark) {
  Bytes b(n, 0);
  b[0] = 'N', b[1] = 'G', b[2] = 'J', b[3] = '1';
  b[4] = schema;
  b[6] = static_cast<uint8_t>(n), b[7] = static_cast<uint8_t>(n >> 8);
  for (size_t k = 0; k < 4 && 132 + k < n; ++k) b[132 + k] = static_cast<uint8_t>(mark >> (8 * k));
  sealTail(b);
  return b;
}

static std::string got(const Decoded& d, const MarkEvidence& m) {
  return std::string(className(d.cls)) + "/" + checkName(d.check) + " mark " +
         (m.present ? std::to_string(m.mark) : "-");
}

// Decodes a copy of b held in an exactly sized heap allocation.
static void probeExact(const Bytes& b, Decoded& d, MarkEvidence& m, Record* out) {
  uint8_t* heap = new uint8_t[b.size()];
  if (!b.empty()) std::memcpy(heap, b.data(), b.size());
  d = decode(heap, b.size(), out);
  m = survivingMark(heap, b.size());
  delete[] heap;
}

static void testEnvelope() {
  static Record r, out, sentinel;
  std::memset(&sentinel, 0x5A, sizeof sentinel);
  Decoded d;
  MarkEvidence m;
  const uint32_t kMark = 0xA1B2C3D4u;

  // 1/9. exactly 752 bytes, valid CRC: Valid1 as before, out filled, mark
  valid(r, kPhaseConfirmed);
  r.hw_op_seq = r.op_seq = 77;
  Bytes rec(kRecordSize);
  check(encode(r, rec.data()) == Check::Ok, "env_752_encode", "encode");
  const Bytes validRec(rec);
  out = sentinel;
  probeExact(rec, d, m, &out);
  check(d.cls == Class::Valid1 && d.check == Check::Ok && m.present && m.mark == 77 && out.hw_op_seq == 77,
        "env_752_valid1", got(d, m));

  // 2. 760 bytes, rec_len 760, right §7.2 CRC at 748 over 0-747, wrong tail
  Bytes fixed(rec);
  fixed.resize(760, 0);
  fixed[6] = 760 & 0xFF, fixed[7] = 760 >> 8;
  reseal(fixed.data());
  out = sentinel;
  probeExact(fixed, d, m, &out);
  check(d.cls == Class::Bad && d.check == Check::Crc && !m.present && m.mark == 0 &&
            std::memcmp(&out, &sentinel, sizeof out) == 0,
        "env_760_fixed_crc_only", got(d, m));

  // 3. 760 bytes, wrong CRC at 748, right tail CRC: Invalid1/Size, mark kept
  Bytes tail(fixed);
  std::memcpy(tail.data() + 748, "BAD!", 4);
  sealTail(tail);
  out = sentinel;
  probeExact(tail, d, m, &out);
  check(d.cls == Class::Invalid1 && d.check == Check::Size && m.present && m.mark == 77 &&
            std::memcmp(&out, &sentinel, sizeof out) == 0,
        "env_760_tail_crc", got(d, m));

  // 4/5. short framed schema-1 blobs: the mark only when 132-135 are all
  // before the CRC trailer, i.e. length >= 140
  probeExact(framed(1, 140, kMark), d, m, nullptr);
  check(d.cls == Class::Invalid1 && d.check == Check::Size && m.present && m.mark == kMark, "env_140_mark", got(d, m));
  for (size_t n = 16; n < 140; ++n) {
    probeExact(framed(1, n, kMark), d, m, nullptr);
    check(d.cls == Class::Invalid1 && d.check == Check::Size && !m.present && m.mark == 0,
          "env_short_no_mark_" + std::to_string(n), got(d, m));
  }

  // 6. wrong declared length: Bad/Length, no mark, at every length near 140
  for (size_t n = 136; n <= 144; ++n) {
    Bytes b = framed(1, n, kMark);
    b[6] = static_cast<uint8_t>(n + 1);
    sealTail(b);
    probeExact(b, d, m, nullptr);
    check(d.cls == Class::Bad && d.check == Check::Length && !m.present, "env_rec_len_" + std::to_string(n), got(d, m));
  }

  // 7/8. every framed length of schemas 0, 1, 2, 255: right CRC classifies by
  // schema; any wrong CRC byte is Bad/Crc and never yields a mark
  const uint8_t schemas[] = {0, 1, 2, 255};
  for (uint8_t schema : schemas)
    for (size_t n = 16; n <= 800; ++n) {
      Bytes b = framed(schema, n, kMark);
      const std::string id = "env_s" + std::to_string(schema) + "_" + std::to_string(n);
      out = sentinel;
      const Decoded dd = decode(b.data(), n, &out);
      const MarkEvidence mm = survivingMark(b.data(), n);
      const Class want = schema > 1 ? Class::Future : schema < 1 ? Class::Past : Class::Invalid1;
      // a 752-byte all-zero schema-1 body fails V-rules; other lengths: Size
      const bool okCheck = schema != 1 ? dd.check == Check::Ok
                                       : n == kRecordSize ? (dd.check != Check::Ok && dd.check != Check::Size)
                                                          : dd.check == Check::Size;
      const bool wantMark = schema == 1 && n >= 140;
      bool ok = dd.cls == want && okCheck && mm.present == wantMark && mm.mark == (wantMark ? kMark : 0) &&
                std::memcmp(&out, &sentinel, sizeof out) == 0;
      for (size_t k = 0; ok && k < 4; ++k) {
        Bytes bad(b);
        bad[n - 4 + k] ^= 0x10;
        const Decoded db = decode(bad.data(), n, &out);
        const MarkEvidence mb = survivingMark(bad.data(), n);
        ok = db.cls == Class::Bad && db.check == Check::Crc && !mb.present && mb.mark == 0;
      }
      if (ok) {
        Bytes bad(b);
        bad[n / 2] ^= 0x01;  // a covered body byte (n / 2 >= 8)
        ok = decode(bad.data(), n, nullptr).check == Check::Crc && !survivingMark(bad.data(), n).present;
      }
      if (!ok)
        check(false, id, got(dd, mm));
      else
        ++checks;
    }

  // mark presence is not Valid1: a 752-byte Invalid1 has one, Future none
  valid(r, kPhaseTrial);
  r.hw_op_seq = r.op_seq = 9;
  r.last_running_slot = 7;  // V1Code
  serializeUnchecked(r, rec.data());
  d = decode(rec.data(), kRecordSize, nullptr);
  m = survivingMark(rec.data(), kRecordSize);
  check(d.cls == Class::Invalid1 && m.present && m.mark == 9, "env_mark_without_valid1", got(d, m));
  rec[4] = 2;
  reseal(rec.data());
  d = decode(rec.data(), kRecordSize, nullptr);
  m = survivingMark(rec.data(), kRecordSize);
  check(d.cls == Class::Future && !m.present && m.mark == 0, "env_future_no_mark", got(d, m));
  check(!survivingMark(nullptr, 0).present && !survivingMark(nullptr, 200).present, "env_null_no_mark", "null");

  // 10. every length 0-1024 in an exact-size allocation, framed with the
  // right rec_len (so decode reads the whole blob) or not, schema 1 or 2
  for (size_t n = 0; n <= 1024; ++n)
    for (int variant = 0; variant < 3; ++variant) {
      Bytes b(n, static_cast<uint8_t>(0xC3 ^ n));
      if (n >= 16 && n <= 0xFFFF && variant < 2) b = framed(variant == 0 ? 1 : 2, n, kMark);
      if (n == kRecordSize && variant == 0) b = validRec;
      probeExact(b, d, m, &out);
      ++checks;
    }
}

int main() {
  testCrcAndLayout();
  if (!testVectors()) return 2;
  testValidShapes();
  testRuleCases();
  testCodeMatrices();
  testBytes();
  testRoundTripValues();
  testEnvelope();
  std::printf("journal record: %d checks, %d failures, %zu rule cases\n", checks, failures,
              sizeof(kCases) / sizeof(kCases[0]));
  return failures == 0 ? 0 : 1;
}
