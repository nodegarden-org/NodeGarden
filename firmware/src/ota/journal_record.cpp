// NGJ1 journal record codec (F1-B1C). See journal_record.h.
#include "journal_record.h"

#include <cstring>

#include "codes.h"

namespace OtaJournal {

using namespace OtaCodes;

namespace {

// ---- §7.2 layout --------------------------------------------------------
// Each offset is the previous offset plus the previous size; the asserts
// below check the chain, so the table adds up to exactly 752 bytes.

const size_t kOffMagic = 0;             // 4
const size_t kOffSchema = 4;            // 1
const size_t kOffRes5 = 5;              // 1
const size_t kOffRecLen = 6;            // 2
const size_t kOffRecordSeq = 8;         // 4
const size_t kOffRes12 = 12;            // 4
const size_t kOffLifeFlags = 16;        // 2
const size_t kOffRes18 = 18;            // 2
const size_t kOffAssocGen = 20;         // 16
const size_t kOffAssocOrd = 36;         // 4
const size_t kOffAssocRev = 40;         // 4
const size_t kOffBaselineId = 44;       // 16
const size_t kOffBaselineFloor = 60;    // 4
const size_t kOffFenceGen = 64;         // 16
const size_t kOffFenceOrd = 80;         // 4
const size_t kOffLastRunSha = 84;       // 32
const size_t kOffLastRunLen = 116;      // 4
const size_t kOffLastRunSlot = 120;     // 1
const size_t kOffRes121 = 121;          // 11
const size_t kOffHwOpSeq = 132;         // 4
const size_t kOffLastCmd = 136;         // 8
const size_t kOffLastOpSeq = 144;       // 4
const size_t kOffLastOutcome = 148;     // 1
const size_t kOffLastReason = 149;      // 1
const size_t kOffRes150 = 150;          // 2
const size_t kOffPhase = 152;           // 1
const size_t kOffEntryPhase = 153;      // 1
const size_t kOffUnresReason = 154;     // 1
const size_t kOffRes155 = 155;          // 1
const size_t kOffTxnGen = 156;          // 16
const size_t kOffTxnOrd = 172;          // 4
const size_t kOffCommandId = 176;       // 8
const size_t kOffOpSeq = 184;           // 4
const size_t kOffFingerprint = 188;     // 32
const size_t kOffAdmissionId = 220;     // 16
const size_t kOffAdmissionNonce = 236;  // 16
const size_t kOffSessionNonce = 252;    // 16
const size_t kOffAdmitBoot = 268;       // 16
const size_t kOffArtifactSha = 284;     // 32
const size_t kOffArtifactSize = 316;    // 4
const size_t kOffTargetVersion = 320;   // 32
const size_t kOffTargetBuild = 352;     // 40
const size_t kOffSourceSlot = 392;      // 8
const size_t kOffDestSlot = 400;        // 8
const size_t kOffSourceSha = 408;       // 32
const size_t kOffSourceLen = 440;       // 4
const size_t kOffSourceVersion = 444;   // 32
const size_t kOffSourceBuild = 476;     // 40
const size_t kOffSnapSeq0 = 516;        // 4
const size_t kOffSnapSeq1 = 520;        // 4
const size_t kOffPredSeq = 524;         // 4
const size_t kOffSnapState0 = 528;      // 1
const size_t kOffSnapState1 = 529;      // 1
const size_t kOffSnapFlags = 530;       // 1
const size_t kOffRes531 = 531;          // 1
const size_t kOffTrialBoot = 532;       // 16
const size_t kOffRes548 = 548;          // 4
const size_t kOffSlot1 = 552;           // 64
const size_t kOffSlot2 = 616;           // 64
const size_t kOffSlot3 = 680;           // 64
const size_t kOffRes744 = 744;          // 4
const size_t kOffCrc = 748;             // 4
const size_t kSlotSize = 64;

static_assert(kOffRes5 == kOffSchema + 1 && kOffRecLen == kOffRes5 + 1 && kOffRecordSeq == kOffRecLen + 2 &&
                  kOffRes12 == kOffRecordSeq + 4 && kOffLifeFlags == kOffRes12 + 4,
              "header");
static_assert(kOffRes18 == kOffLifeFlags + 2 && kOffAssocGen == kOffRes18 + 2 && kOffAssocOrd == kOffAssocGen + 16 &&
                  kOffAssocRev == kOffAssocOrd + 4 && kOffBaselineId == kOffAssocRev + 4 &&
                  kOffBaselineFloor == kOffBaselineId + 16 && kOffFenceGen == kOffBaselineFloor + 4 &&
                  kOffFenceOrd == kOffFenceGen + 16 && kOffLastRunSha == kOffFenceOrd + 4 &&
                  kOffLastRunLen == kOffLastRunSha + 32 && kOffLastRunSlot == kOffLastRunLen + 4 &&
                  kOffRes121 == kOffLastRunSlot + 1 && kOffHwOpSeq == kOffRes121 + 11,
              "lifecycle");
static_assert(kOffLastCmd == kOffHwOpSeq + 4 && kOffLastOpSeq == kOffLastCmd + 8 &&
                  kOffLastOutcome == kOffLastOpSeq + 4 && kOffLastReason == kOffLastOutcome + 1 &&
                  kOffRes150 == kOffLastReason + 1 && kOffPhase == kOffRes150 + 2,
              "mark");
static_assert(kOffEntryPhase == kOffPhase + 1 && kOffUnresReason == kOffEntryPhase + 1 &&
                  kOffRes155 == kOffUnresReason + 1 && kOffTxnGen == kOffRes155 + 1 && kOffTxnOrd == kOffTxnGen + 16 &&
                  kOffCommandId == kOffTxnOrd + 4 && kOffOpSeq == kOffCommandId + 8 &&
                  kOffFingerprint == kOffOpSeq + 4 && kOffAdmissionId == kOffFingerprint + 32 &&
                  kOffAdmissionNonce == kOffAdmissionId + 16 && kOffSessionNonce == kOffAdmissionNonce + 16 &&
                  kOffAdmitBoot == kOffSessionNonce + 16 && kOffArtifactSha == kOffAdmitBoot + 16 &&
                  kOffArtifactSize == kOffArtifactSha + 32 && kOffTargetVersion == kOffArtifactSize + 4 &&
                  kOffTargetBuild == kOffTargetVersion + 32 && kOffSourceSlot == kOffTargetBuild + 40,
              "txn identity");
static_assert(kOffDestSlot == kOffSourceSlot + 8 && kOffSourceSha == kOffDestSlot + 8 &&
                  kOffSourceLen == kOffSourceSha + 32 && kOffSourceVersion == kOffSourceLen + 4 &&
                  kOffSourceBuild == kOffSourceVersion + 32 && kOffSnapSeq0 == kOffSourceBuild + 40 &&
                  kOffSnapSeq1 == kOffSnapSeq0 + 4 && kOffPredSeq == kOffSnapSeq1 + 4 &&
                  kOffSnapState0 == kOffPredSeq + 4 && kOffSnapState1 == kOffSnapState0 + 1 &&
                  kOffSnapFlags == kOffSnapState1 + 1 && kOffRes531 == kOffSnapFlags + 1 &&
                  kOffTrialBoot == kOffRes531 + 1 && kOffRes548 == kOffTrialBoot + 16 && kOffSlot1 == kOffRes548 + 4,
              "txn source and snapshot");
static_assert(kOffSlot2 == kOffSlot1 + kSlotSize && kOffSlot3 == kOffSlot2 + kSlotSize &&
                  kOffRes744 == kOffSlot3 + kSlotSize && kOffCrc == kOffRes744 + 4 && kRecordSize == kOffCrc + 4,
              "outbox and trailer: 752 bytes");

// Outbox slot (64 B), offsets relative to the slot.
const size_t kSlKind = 0, kSlFlags = 1, kSlReason = 2, kSlAux8 = 3, kSlAux32 = 4, kSlBoot = 8, kSlReset = 24,
             kSlRes25 = 25, kSlPayload = 32;
static_assert(kSlBoot == kSlAux32 + 4 && kSlReset == kSlBoot + 16 && kSlRes25 == kSlReset + 1 &&
                  kSlPayload == kSlRes25 + 7 && kSlotSize == kSlPayload + 32,
              "slot: 64 bytes");

// Transaction area zeroed by phase NONE (V7).
const size_t kTxnBegin = 152, kTxnEnd = 744;

// ---- little-endian field access at compile-time-checked offsets ----------

template <size_t Off>
inline uint8_t get8(const uint8_t* b) {
  static_assert(Off + 1 <= kRecordSize, "field outside the record");
  return b[Off];
}
template <size_t Off>
inline uint16_t get16(const uint8_t* b) {
  static_assert(Off + 2 <= kRecordSize, "field outside the record");
  return static_cast<uint16_t>(b[Off] | (b[Off + 1] << 8));
}
template <size_t Off>
inline uint32_t get32(const uint8_t* b) {
  static_assert(Off + 4 <= kRecordSize, "field outside the record");
  return static_cast<uint32_t>(b[Off]) | (static_cast<uint32_t>(b[Off + 1]) << 8) |
         (static_cast<uint32_t>(b[Off + 2]) << 16) | (static_cast<uint32_t>(b[Off + 3]) << 24);
}
template <size_t Off, size_t N>
inline void getBytes(const uint8_t* b, uint8_t (&dst)[N]) {
  static_assert(Off + N <= kRecordSize, "field outside the record");
  std::memcpy(dst, b + Off, N);
}
template <size_t Off>
inline void put8(uint8_t* b, uint8_t v) {
  static_assert(Off + 1 <= kRecordSize, "field outside the record");
  b[Off] = v;
}
template <size_t Off>
inline void put16(uint8_t* b, uint16_t v) {
  static_assert(Off + 2 <= kRecordSize, "field outside the record");
  b[Off] = static_cast<uint8_t>(v);
  b[Off + 1] = static_cast<uint8_t>(v >> 8);
}
template <size_t Off>
inline void put32(uint8_t* b, uint32_t v) {
  static_assert(Off + 4 <= kRecordSize, "field outside the record");
  b[Off] = static_cast<uint8_t>(v);
  b[Off + 1] = static_cast<uint8_t>(v >> 8);
  b[Off + 2] = static_cast<uint8_t>(v >> 16);
  b[Off + 3] = static_cast<uint8_t>(v >> 24);
}
template <size_t Off, size_t N>
inline void putBytes(uint8_t* b, const uint8_t (&src)[N]) {
  static_assert(Off + N <= kRecordSize, "field outside the record");
  std::memcpy(b + Off, src, N);
}

// Runtime-length access, used only on spans already checked by the caller.
inline uint32_t le32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}

bool allZero(const uint8_t* p, size_t n) {
  for (size_t i = 0; i < n; ++i)
    if (p[i] != 0) return false;
  return true;
}
bool sameBytes(const uint8_t* a, const uint8_t* b, size_t n) { return std::memcmp(a, b, n) == 0; }

template <size_t Base>
void putSlot(uint8_t* b, const EventSlot& s) {
  put8<Base + kSlKind>(b, s.kind);
  put8<Base + kSlFlags>(b, s.flags);
  put8<Base + kSlReason>(b, s.reason);
  put8<Base + kSlAux8>(b, s.aux8);
  put32<Base + kSlAux32>(b, s.aux32);
  putBytes<Base + kSlBoot>(b, s.event_boot_id);
  put8<Base + kSlReset>(b, s.reset_reason);
  putBytes<Base + kSlPayload>(b, s.payload_sha256);
}
template <size_t Base>
void getSlot(const uint8_t* b, EventSlot& s) {
  s.kind = get8<Base + kSlKind>(b);
  s.flags = get8<Base + kSlFlags>(b);
  s.reason = get8<Base + kSlReason>(b);
  s.aux8 = get8<Base + kSlAux8>(b);
  s.aux32 = get32<Base + kSlAux32>(b);
  getBytes<Base + kSlBoot>(b, s.event_boot_id);
  s.reset_reason = get8<Base + kSlReset>(b);
  getBytes<Base + kSlPayload>(b, s.payload_sha256);
}
template <size_t Off>
void putPart(uint8_t* b, const PartSlot& p) {
  put8<Off>(b, p.subtype);
  put32<Off + 4>(b, p.offset);
}
template <size_t Off>
void getPart(const uint8_t* b, PartSlot& p) {
  p.subtype = get8<Off>(b);
  p.offset = get32<Off + 4>(b);
}

void parse(const uint8_t* b, Record& r) {
  r.record_seq = get32<kOffRecordSeq>(b);
  r.life_flags = get16<kOffLifeFlags>(b);
  getBytes<kOffAssocGen>(b, r.assoc_generation);
  r.assoc_ordinal = get32<kOffAssocOrd>(b);
  r.assoc_grant_rev = get32<kOffAssocRev>(b);
  getBytes<kOffBaselineId>(b, r.baseline_id);
  r.baseline_floor = get32<kOffBaselineFloor>(b);
  getBytes<kOffFenceGen>(b, r.fence_generation);
  r.fence_ordinal = get32<kOffFenceOrd>(b);
  getBytes<kOffLastRunSha>(b, r.last_running_sha256);
  r.last_running_len = get32<kOffLastRunLen>(b);
  r.last_running_slot = get8<kOffLastRunSlot>(b);
  r.hw_op_seq = get32<kOffHwOpSeq>(b);
  getBytes<kOffLastCmd>(b, r.last_command_id);
  r.last_op_seq = get32<kOffLastOpSeq>(b);
  r.last_outcome = get8<kOffLastOutcome>(b);
  r.last_reason = get8<kOffLastReason>(b);
  r.phase = get8<kOffPhase>(b);
  r.entry_phase = get8<kOffEntryPhase>(b);
  r.unres_reason = get8<kOffUnresReason>(b);
  getBytes<kOffTxnGen>(b, r.txn_generation);
  r.txn_ordinal = get32<kOffTxnOrd>(b);
  getBytes<kOffCommandId>(b, r.command_id);
  r.op_seq = get32<kOffOpSeq>(b);
  getBytes<kOffFingerprint>(b, r.fingerprint);
  getBytes<kOffAdmissionId>(b, r.admission_id);
  getBytes<kOffAdmissionNonce>(b, r.admission_nonce);
  getBytes<kOffSessionNonce>(b, r.session_nonce);
  getBytes<kOffAdmitBoot>(b, r.admit_boot_id);
  getBytes<kOffArtifactSha>(b, r.artifact_sha256);
  r.artifact_size = get32<kOffArtifactSize>(b);
  getBytes<kOffTargetVersion>(b, r.target_version);
  getBytes<kOffTargetBuild>(b, r.target_build_hash);
  getPart<kOffSourceSlot>(b, r.source_slot);
  getPart<kOffDestSlot>(b, r.dest_slot);
  getBytes<kOffSourceSha>(b, r.source_sha256);
  r.source_len = get32<kOffSourceLen>(b);
  getBytes<kOffSourceVersion>(b, r.source_version);
  getBytes<kOffSourceBuild>(b, r.source_build_hash);
  r.snap_seq0 = get32<kOffSnapSeq0>(b);
  r.snap_seq1 = get32<kOffSnapSeq1>(b);
  r.pred_seq = get32<kOffPredSeq>(b);
  r.snap_state0 = get8<kOffSnapState0>(b);
  r.snap_state1 = get8<kOffSnapState1>(b);
  r.snap_flags = get8<kOffSnapFlags>(b);
  getBytes<kOffTrialBoot>(b, r.trial_boot_id);
  getSlot<kOffSlot1>(b, r.slots[0]);
  getSlot<kOffSlot2>(b, r.slots[1]);
  getSlot<kOffSlot3>(b, r.slots[2]);
}

// ---- V1-V15 helpers ---------------------------------------------------------

struct Span {
  size_t off, len;
};

// Every byte §7.2 declares reserved (= 0), including slot8 and slot padding.
const Span kReserved[] = {
    {kOffRes5, 1},         {kOffRes12, 4},          {kOffRes18, 2},          {kOffRes121, 11},
    {kOffRes150, 2},       {kOffRes155, 1},         {kOffSourceSlot + 1, 3}, {kOffDestSlot + 1, 3},
    {kOffRes531, 1},       {kOffRes548, 4},         {kOffSlot1 + kSlRes25, 7}, {kOffSlot2 + kSlRes25, 7},
    {kOffSlot3 + kSlRes25, 7}, {kOffRes744, 4},
};
const Span kLabels[] = {
    {kOffTargetVersion, 32}, {kOffTargetBuild, 40}, {kOffSourceVersion, 32}, {kOffSourceBuild, 40}};

// lbl32 / lbl40: ASCII, NUL-padded, every byte after the first NUL is NUL.
bool labelCanonical(const uint8_t* p, size_t n) {
  size_t i = 0;
  while (i < n && p[i] != 0) {
    if (p[i] > 0x7F) return false;
    ++i;
  }
  return allZero(p + i, n - i);
}
bool labelEmpty(const uint8_t* p) { return p[0] == 0; }

// Is `code` a known non-zero value of the table the outcome / kind selects?
bool knownReasonForOutcome(uint8_t outcome, uint8_t reason) {
  switch (outcome) {
    case kOutcomeFailed: return reason >= 1 && reason <= kFailedReasonMax;
    case kOutcomeRolledBack: return reason >= 1 && reason <= kRollbackReasonMax;
    case kOutcomeUnresolved: return reason >= 1 && reason <= kUnresolvedReasonMax;
    case kOutcomeNone: return true;  // must be 0: V6
    default: return reason == 0;     // confirmed, operator_cleared carry no reason
  }
}
bool isDestImgState(uint8_t v) {
  return v == kOtaPendingVerify || v == kOtaInvalid || v == kOtaAborted || v == kDestNotIntact;
}

// §4.2.3: which failed reasons belong to which failed phase (bit = code).
uint32_t failedReasonsOf(uint8_t phase) {
#define NGJ_R(x) (1ul << (x))
  switch (phase) {
    case kFailedAdmission:
      return NGJ_R(kReasonNotAuthorized) | NGJ_R(kReasonAdmissionTimeout) | NGJ_R(kReasonAdmissionInterrupted) |
             NGJ_R(kReasonGenerationReplaced) | NGJ_R(kReasonJournalWriteFailed);
    case kFailedDownload:
      return NGJ_R(kReasonHttpError) | NGJ_R(kReasonShortBody) | NGJ_R(kReasonWriteFailed) |
             NGJ_R(kReasonInstallTimeout) | NGJ_R(kReasonInterrupted) | NGJ_R(kReasonGenerationReplaced) |
             NGJ_R(kReasonJournalWriteFailed);
    case kFailedVerify:
      return NGJ_R(kReasonChecksumMismatch) | NGJ_R(kReasonImageInvalid) | NGJ_R(kReasonReadbackMismatch) |
             NGJ_R(kReasonNoncanonicalImage) | NGJ_R(kReasonTargetLabelMismatch) |
             NGJ_R(kReasonIncompatibleTargetProtocol) | NGJ_R(kReasonOtadataChanged) |
             NGJ_R(kReasonInstallTimeout) | NGJ_R(kReasonGenerationReplaced) | NGJ_R(kReasonJournalWriteFailed);
    case kFailedSwitch:
      return NGJ_R(kReasonInstallTimeout) | NGJ_R(kReasonGenerationReplaced) |
             NGJ_R(kReasonInterruptedBeforeSwitch) | NGJ_R(kReasonSwitchRejected);
    default: return 0;
  }
#undef NGJ_R
}

// A slot read straight from the record bytes.
struct SlotView {
  const uint8_t* p;
  uint8_t kind() const { return p[kSlKind]; }
  uint8_t flags() const { return p[kSlFlags]; }
  uint8_t reason() const { return p[kSlReason]; }
  uint8_t aux8() const { return p[kSlAux8]; }
  uint32_t aux32() const { return le32(p + kSlAux32); }
  const uint8_t* boot() const { return p + kSlBoot; }
  uint8_t reset() const { return p[kSlReset]; }
};

// V1, code part, for the fields an occupied slot's kind defines.
bool slotCodesKnown(const SlotView& s) {
  if (s.kind() > kKindRolledBack) return false;
  if ((s.flags() & ~kSlotBytesKnown) != 0) return false;
  switch (s.kind()) {
    case kKindFailed:
      return s.aux8() >= 1 && s.aux8() <= kFailedPhaseMax && s.reason() >= 1 && s.reason() <= kFailedReasonMax;
    case kKindConfirmed:
      return s.aux8() >= 1 && s.aux8() <= kImgMax && s.reset() >= 1 && s.reset() <= kResetReasonMax;
    case kKindRolledBack: return s.reason() >= 1 && s.reason() <= kRollbackReasonMax && isDestImgState(s.aux8());
    default: return true;
  }
}

// §7.5 event sets.
enum EventSet { kE0, kE1, kE2, kE3c, kE3r, kE3fa, kE3fp, kENone };

EventSet eventSetOf(uint8_t k1, uint8_t k2, uint8_t k3) {
  if (k1 == kKindEmpty && k2 == kKindEmpty && k3 == kKindEmpty) return kE0;
  if (k1 == kKindAccepted && k2 == kKindEmpty && k3 == kKindEmpty) return kE1;
  if (k1 == kKindAccepted && k2 == kKindInstalled && k3 == kKindEmpty) return kE2;
  if (k1 == kKindAccepted && k2 == kKindInstalled && k3 == kKindConfirmed) return kE3c;
  if (k1 == kKindAccepted && k2 == kKindInstalled && k3 == kKindRolledBack) return kE3r;
  if (k1 == kKindEmpty && k2 == kKindEmpty && k3 == kKindFailed) return kE3fa;
  if (k1 == kKindAccepted && k2 == kKindEmpty && k3 == kKindFailed) return kE3fp;
  return kENone;
}

// §7.5 phase -> permitted sets (NONE: E0).
bool setPermitted(uint8_t phase, EventSet set) {
  switch (phase) {
    case kPhaseNone:
    case kPhaseAdmitRequested: return set == kE0;
    case kPhaseAuthorized:
    case kPhaseVerified: return set == kE1;
    case kPhaseSelected:
    case kPhaseTrial: return set == kE2;
    case kPhaseConfirmed: return set == kE3c;
    case kPhaseDoneRolledBack: return set == kE3r;
    case kPhaseDoneFailed: return set == kE3fa || set == kE3fp;
    default: return false;
  }
}

bool validPart(const uint8_t* p) {
  const uint32_t off = le32(p + 4);
  return (p[0] == kSubtypeOta0 && off == kOta0Offset) || (p[0] == kSubtypeOta1 && off == kOta1Offset);
}

// V15b. Sector k of the snapshot; B-3 definitions.
struct Sector {
  bool intact, blank;
  uint32_t seq;
  uint8_t state;
  bool selectable() const { return intact && state != kOtaInvalid && state != kOtaAborted; }
};

bool snapshotValid(const uint8_t* b) {
  const uint8_t f = get8<kOffSnapFlags>(b);
  const Sector s[2] = {
      {(f & kSnapIntact0) != 0, (f & kSnapBlank0) != 0, get32<kOffSnapSeq0>(b), get8<kOffSnapState0>(b)},
      {(f & kSnapIntact1) != 0, (f & kSnapBlank1) != 0, get32<kOffSnapSeq1>(b), get8<kOffSnapState1>(b)},
  };
  // Canonical: not CRC-intact stores seq 0 and state 0. CRC-intact means
  // seq != 0xFFFFFFFF with a known state; a blank sector (all 0xFF) is
  // therefore never CRC-intact.
  for (int k = 0; k < 2; ++k) {
    if (!s[k].intact && (s[k].seq != 0 || s[k].state != 0)) return false;
    if (s[k].intact && (s[k].seq == 0xFFFFFFFFu || s[k].state == 0 || s[k].blank)) return false;
  }
  // Active entry: the selectable one with the higher seq, sector 0 on a tie.
  int active;
  if (s[0].selectable() && s[1].selectable())
    active = s[1].seq > s[0].seq ? 1 : 0;
  else if (s[0].selectable())
    active = 0;
  else if (s[1].selectable())
    active = 1;
  else
    return false;  // includes the all-zero (missing) snapshot
  const uint32_t a = s[active].seq;
  const uint32_t sourceIndex = get8<kOffSourceSlot>(b) - kSubtypeOta0;
  const uint32_t destIndex = get8<kOffDestSlot>(b) - kSubtypeOta0;
  if ((a - 1u) % 2u != sourceIndex || s[active].state != kOtaValid) return false;
  const int predSector = (f & kSnapPredSector) ? 1 : 0;
  if (predSector != 1 - active) return false;
  // B-5: the smallest new = (dest + 1) % 2 + 2i with new >= seq.
  const uint64_t base = (destIndex + 1u) % 2u;
  const uint64_t predicted = a <= base ? base : base + 2u * ((static_cast<uint64_t>(a) - base + 1u) / 2u);
  return predicted == get32<kOffPredSeq>(b);
}

}  // namespace

const char* className(Class c) {
  switch (c) {
    case Class::Bad: return "bad";
    case Class::Future: return "future";
    case Class::Past: return "past";
    case Class::Invalid1: return "invalid1";
    case Class::Valid1: return "valid1";
  }
  return "?";
}

const char* checkName(Check c) {
  switch (c) {
    case Check::Ok: return "ok";
    case Check::Short: return "short";
    case Check::Magic: return "magic";
    case Check::Length: return "length";
    case Check::Crc: return "crc";
    case Check::Size: return "size";
    case Check::V1Reserved: return "V1_reserved";
    case Check::V1Label: return "V1_label";
    case Check::V1Code: return "V1_code";
    case Check::V2: return "V2";
    case Check::V3: return "V3";
    case Check::V4: return "V4";
    case Check::V5: return "V5";
    case Check::V6: return "V6";
    case Check::V7: return "V7";
    case Check::V8: return "V8";
    case Check::V9: return "V9";
    case Check::V10: return "V10";
    case Check::V11: return "V11";
    case Check::V12: return "V12";
    case Check::V13: return "V13";
    case Check::V14: return "V14";
    case Check::V15a: return "V15a";
    case Check::V15b: return "V15b";
  }
  return "?";
}

uint32_t crc32(const uint8_t* data, size_t len) {
  uint32_t c = 0xFFFFFFFFu;
  for (size_t i = 0; i < len; ++i) {
    c ^= data[i];
    for (int k = 0; k < 8; ++k) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
  }
  return c ^ 0xFFFFFFFFu;
}

// Unchecked: encode() validates its output; only tests call it directly.
static void serializeRecord(const Record& r, uint8_t out[kRecordSize]) {
  uint8_t* b = out;
  std::memset(b, 0, kRecordSize);
  b[kOffMagic] = 'N';
  b[kOffMagic + 1] = 'G';
  b[kOffMagic + 2] = 'J';
  b[kOffMagic + 3] = '1';
  put8<kOffSchema>(b, kSchema);
  put16<kOffRecLen>(b, static_cast<uint16_t>(kRecordSize));
  put32<kOffRecordSeq>(b, r.record_seq);
  put16<kOffLifeFlags>(b, r.life_flags);
  putBytes<kOffAssocGen>(b, r.assoc_generation);
  put32<kOffAssocOrd>(b, r.assoc_ordinal);
  put32<kOffAssocRev>(b, r.assoc_grant_rev);
  putBytes<kOffBaselineId>(b, r.baseline_id);
  put32<kOffBaselineFloor>(b, r.baseline_floor);
  putBytes<kOffFenceGen>(b, r.fence_generation);
  put32<kOffFenceOrd>(b, r.fence_ordinal);
  putBytes<kOffLastRunSha>(b, r.last_running_sha256);
  put32<kOffLastRunLen>(b, r.last_running_len);
  put8<kOffLastRunSlot>(b, r.last_running_slot);
  put32<kOffHwOpSeq>(b, r.hw_op_seq);
  putBytes<kOffLastCmd>(b, r.last_command_id);
  put32<kOffLastOpSeq>(b, r.last_op_seq);
  put8<kOffLastOutcome>(b, r.last_outcome);
  put8<kOffLastReason>(b, r.last_reason);
  put8<kOffPhase>(b, r.phase);
  put8<kOffEntryPhase>(b, r.entry_phase);
  put8<kOffUnresReason>(b, r.unres_reason);
  putBytes<kOffTxnGen>(b, r.txn_generation);
  put32<kOffTxnOrd>(b, r.txn_ordinal);
  putBytes<kOffCommandId>(b, r.command_id);
  put32<kOffOpSeq>(b, r.op_seq);
  putBytes<kOffFingerprint>(b, r.fingerprint);
  putBytes<kOffAdmissionId>(b, r.admission_id);
  putBytes<kOffAdmissionNonce>(b, r.admission_nonce);
  putBytes<kOffSessionNonce>(b, r.session_nonce);
  putBytes<kOffAdmitBoot>(b, r.admit_boot_id);
  putBytes<kOffArtifactSha>(b, r.artifact_sha256);
  put32<kOffArtifactSize>(b, r.artifact_size);
  putBytes<kOffTargetVersion>(b, r.target_version);
  putBytes<kOffTargetBuild>(b, r.target_build_hash);
  putPart<kOffSourceSlot>(b, r.source_slot);
  putPart<kOffDestSlot>(b, r.dest_slot);
  putBytes<kOffSourceSha>(b, r.source_sha256);
  put32<kOffSourceLen>(b, r.source_len);
  putBytes<kOffSourceVersion>(b, r.source_version);
  putBytes<kOffSourceBuild>(b, r.source_build_hash);
  put32<kOffSnapSeq0>(b, r.snap_seq0);
  put32<kOffSnapSeq1>(b, r.snap_seq1);
  put32<kOffPredSeq>(b, r.pred_seq);
  put8<kOffSnapState0>(b, r.snap_state0);
  put8<kOffSnapState1>(b, r.snap_state1);
  put8<kOffSnapFlags>(b, r.snap_flags);
  putBytes<kOffTrialBoot>(b, r.trial_boot_id);
  putSlot<kOffSlot1>(b, r.slots[0]);
  putSlot<kOffSlot2>(b, r.slots[1]);
  putSlot<kOffSlot3>(b, r.slots[2]);
  put32<kOffCrc>(b, crc32(b, kOffCrc));
}

Check validate(const uint8_t rec[kRecordSize]) {
  const uint8_t* b = rec;
  const SlotView slot[3] = {{b + kOffSlot1}, {b + kOffSlot2}, {b + kOffSlot3}};
  const uint8_t phase = get8<kOffPhase>(b);
  const bool txn = phase != kPhaseNone;
  const uint16_t life = get16<kOffLifeFlags>(b);
  const uint8_t outcome = get8<kOffLastOutcome>(b);
  const uint8_t* admitBoot = b + kOffAdmitBoot;

  // V1: reserved bytes, label padding, known codes.
  for (size_t i = 0; i < sizeof(kReserved) / sizeof(kReserved[0]); ++i)
    if (!allZero(b + kReserved[i].off, kReserved[i].len)) return Check::V1Reserved;
  for (size_t i = 0; i < sizeof(kLabels) / sizeof(kLabels[0]); ++i)
    if (!labelCanonical(b + kLabels[i].off, kLabels[i].len)) return Check::V1Label;
  if ((life & ~(kLifeInitIncomplete | kLifeFenceRegression | kLifeFenceConflict | kLifeProtocolError)) != 0 ||
      get8<kOffLastRunSlot>(b) > 1 || outcome > kOutcomeOperatorCleared ||
      !knownReasonForOutcome(outcome, get8<kOffLastReason>(b)) || phase > kPhaseUnresolved ||
      get8<kOffEntryPhase>(b) > kPhaseUnresolved || get8<kOffUnresReason>(b) > kUnresolvedReasonMax ||
      get8<kOffSnapState0>(b) > kOtaOther || get8<kOffSnapState1>(b) > kOtaOther ||
      (get8<kOffSnapFlags>(b) & ~(kSnapIntact0 | kSnapIntact1 | kSnapBlank0 | kSnapBlank1 | kSnapPredSector)) != 0)
    return Check::V1Code;
  for (int i = 0; i < 3; ++i)
    if (!slotCodesKnown(slot[i])) return Check::V1Code;

  // V2.
  if (allZero(b + kOffBaselineId, 16) || allZero(b + kOffAssocGen, 16) || get32<kOffAssocOrd>(b) < 1)
    return Check::V2;

  // V3.
  const uint32_t hwOpSeq = get32<kOffHwOpSeq>(b);
  if (hwOpSeq < get32<kOffBaselineFloor>(b)) return Check::V3;

  // V4: at most one fence flag; fence fields non-zero <=> a fence flag.
  const bool fReg = (life & kLifeFenceRegression) != 0, fCon = (life & kLifeFenceConflict) != 0;
  if (fReg && fCon) return Check::V4;
  const bool fenceGen = !allZero(b + kOffFenceGen, 16), fenceOrd = get32<kOffFenceOrd>(b) != 0;
  if ((fReg || fCon) ? !(fenceGen && fenceOrd) : (fenceGen || fenceOrd)) return Check::V4;

  // V5.
  if ((life & kLifeInitIncomplete) != 0 && (txn || get32<kOffRecordSeq>(b) != 1)) return Check::V5;

  // V6: last_outcome = 0 <=> the other tombstone fields are all 0.
  const uint32_t lastOpSeq = get32<kOffLastOpSeq>(b);
  const bool tombZero = allZero(b + kOffLastCmd, 8) && lastOpSeq == 0 && get8<kOffLastReason>(b) == 0;
  if ((outcome == kOutcomeNone) != tombZero || lastOpSeq > hwOpSeq) return Check::V6;

  // V7: phase NONE <=> bytes 152-743 all zero.
  if (!txn && !allZero(b + kTxnBegin, kTxnEnd - kTxnBegin)) return Check::V7;

  // V8 (transaction only).
  if (txn) {
    const uint32_t txnOrd = get32<kOffTxnOrd>(b), assocOrd = get32<kOffAssocOrd>(b), opSeq = get32<kOffOpSeq>(b);
    if (allZero(b + kOffTxnGen, 16) || txnOrd < 1 || txnOrd > assocOrd ||
        (txnOrd == assocOrd && !sameBytes(b + kOffTxnGen, b + kOffAssocGen, 16)) || allZero(b + kOffCommandId, 8) ||
        allZero(b + kOffAdmissionNonce, 16) || allZero(b + kOffSessionNonce, 16) || allZero(admitBoot, 16) ||
        opSeq < 1 || opSeq > hwOpSeq || get32<kOffArtifactSize>(b) < 1)
      return Check::V8;
    for (size_t i = 0; i < sizeof(kLabels) / sizeof(kLabels[0]); ++i)
      if (labelEmpty(b + kLabels[i].off)) return Check::V8;
    if (!validPart(b + kOffSourceSlot) || !validPart(b + kOffDestSlot) ||
        get8<kOffSourceSlot>(b) == get8<kOffDestSlot>(b))
      return Check::V8;
  }

  // V9: kinds in their slot, one of E0..E3fp; an empty slot holds nothing.
  for (int i = 0; i < 3; ++i)
    if (slot[i].kind() == kKindEmpty && !allZero(slot[i].p, kSlotSize)) return Check::V9;
  const EventSet set = eventSetOf(slot[0].kind(), slot[1].kind(), slot[2].kind());
  if (set == kENone) return Check::V9;

  // V10: admission_id != 0 <=> slot 1 present.
  if (allZero(b + kOffAdmissionId, 16) != (slot[0].kind() == kKindEmpty)) return Check::V10;

  // V12 (before V11, which reads entry_phase for UNRESOLVED).
  const uint8_t entry = get8<kOffEntryPhase>(b);
  const bool unres = phase == kPhaseUnresolved;
  if ((entry != 0) != unres || (get8<kOffUnresReason>(b) != 0) != unres) return Check::V12;
  if (unres && (entry < kPhaseAdmitRequested || entry > kPhaseDoneRolledBack)) return Check::V12;

  // V11.
  if (!setPermitted(unres ? entry : phase, set)) return Check::V11;

  // V13.
  const bool trialBoot = !allZero(b + kOffTrialBoot, 16);
  if ((phase == kPhaseTrial || phase == kPhaseConfirmed) && !trialBoot) return Check::V13;
  if (trialBoot && phase != kPhaseTrial && phase != kPhaseConfirmed && phase != kPhaseDoneRolledBack &&
      phase != kPhaseUnresolved)
    return Check::V13;

  // V14: facts of occupied slots. Facts a kind does not define are 0.
  for (int i = 0; i < 3; ++i) {
    const SlotView& s = slot[i];
    if (s.kind() == kKindEmpty) continue;
    if (allZero(s.boot(), 16)) return Check::V14;
    switch (s.kind()) {
      case kKindAccepted:
      case kKindInstalled:
        if (!sameBytes(s.boot(), admitBoot, 16) || s.flags() != 0 || s.reason() != 0 || s.aux8() != 0 ||
            s.aux32() != 0 || s.reset() != 0)
          return Check::V14;
        break;
      case kKindFailed: {
        const bool known = (s.flags() & kSlotBytesKnown) != 0;
        const bool admission = s.aux8() == kFailedAdmission;
        if ((failedReasonsOf(s.aux8()) & (1ul << s.reason())) == 0) return Check::V14;
        if (admission != (slot[0].kind() == kKindEmpty)) return Check::V14;
        if (admission && !(known && s.aux32() == 0)) return Check::V14;
        if (known ? s.aux32() > get32<kOffArtifactSize>(b) : s.aux32() != 0) return Check::V14;
        if (s.reset() != 0) return Check::V14;
        break;
      }
      case kKindConfirmed:
        if (s.aux8() != kOtaValid || sameBytes(s.boot(), admitBoot, 16) || s.flags() != 0 || s.reason() != 0 ||
            s.aux32() != 0)
          return Check::V14;
        break;
      case kKindRolledBack:
        if (s.flags() != 0 || s.aux32() != 0 || s.reset() != 0) return Check::V14;
        break;
    }
  }

  // V15a.
  const uint32_t seq = get32<kOffRecordSeq>(b);
  if (seq < 1 || seq > kRecordSeqMax) return Check::V15a;

  // V15b (transaction only).
  if (txn && !snapshotValid(b)) return Check::V15b;

  return Check::Ok;
}

namespace testonly {
void serializeUnchecked(const Record& r, uint8_t out[kRecordSize]) { serializeRecord(r, out); }
}  // namespace testonly

Check encode(const Record& r, uint8_t out[kRecordSize]) {
  serializeRecord(r, out);
  const Check c = validate(out);
  if (c != Check::Ok) std::memset(out, 0, kRecordSize);
  return c;
}

// The common NGJ1 envelope (journal_record.h): Short, Magic, Length or Crc
// for a BAD blob, else Ok. Reads only header bytes 0-7 and [0, len).
static Check checkEnvelope(const uint8_t* buf, size_t len) {
  if (buf == nullptr || len < kMinBlobSize) return Check::Short;
  if (buf[0] != 'N' || buf[1] != 'G' || buf[2] != 'J' || buf[3] != '1') return Check::Magic;
  const size_t recLen = static_cast<size_t>(buf[kOffRecLen] | (buf[kOffRecLen + 1] << 8));
  if (recLen != len) return Check::Length;
  // CRC-32 trailer over all bytes before it: for schema 1 at 752 bytes,
  // exactly §7.2's CRC at 748 over 0-747.
  if (crc32(buf, len - 4) != le32(buf + len - 4)) return Check::Crc;
  return Check::Ok;
}

Decoded decode(const uint8_t* buf, size_t len, Record* out) {
  Decoded d = {Class::Bad, checkEnvelope(buf, len)};
  if (d.check != Check::Ok) return d;
  const uint8_t schema = buf[kOffSchema];
  if (schema > kSchema) {
    d.cls = Class::Future;
    return d;
  }
  if (schema < kSchema) {
    d.cls = Class::Past;
    return d;
  }
  d.cls = Class::Invalid1;
  if (len != kRecordSize) {
    d.check = Check::Size;
    return d;
  }
  d.check = validate(buf);
  if (d.check != Check::Ok) return d;
  d.cls = Class::Valid1;
  if (out != nullptr) parse(buf, *out);
  return d;
}

MarkEvidence survivingMark(const uint8_t* buf, size_t len) {
  MarkEvidence m = {false, 0};
  if (checkEnvelope(buf, len) != Check::Ok || buf[kOffSchema] != kSchema) return m;
  // the mark must lie wholly inside the CRC-covered bytes [0, len - 4)
  if (len - 4 < kOffHwOpSeq + 4) return m;
  m.present = true;
  m.mark = le32(buf + kOffHwOpSeq);
  return m;
}

}  // namespace OtaJournal
