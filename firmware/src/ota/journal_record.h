// NGJ1 journal record codec (F1-B1C): the fixed 752-byte, little-endian
// record `NGJ1` schema 1 and its semantic validator V1-V15.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §7.2 (layout),
// §7.2.1 and codes.h (codes), §7.4 per-key classes, §7.5 (event sets, V1-V15
// with the C-2 scope), §1.1 B-3/B-5 and §9.2 (snapshot, prediction).
//
// Every field is written and read explicitly at its contract offset; the C++
// struct below is a convenience, never the persisted layout. Reserved bytes
// are not represented: encode writes 0, and a record with a non-zero
// reserved byte is INVALID1 (V1), so a VALID1 record and its Record convert
// both ways without loss.
//
// Envelope (closed-Alpha v1 format decision, F1-B1C R-01): every NGJ1 blob
// is framed as magic "NGJ1" at 0, schema at 4, rec_len (u16 LE) at 6 equal
// to the blob length, and a CRC-32 trailer in its last four bytes over all
// bytes before it. Only that framing is common to all schemas; nothing else
// of the schema-1 layout is assumed for another schema. A blob that fails
// the framing or the CRC is BAD; a framed one with schema > 1 / < 1 is
// FUTURE / PAST and is not interpreted further. Schema 1 is a record only at
// exactly 752 bytes (CRC at 748 over 0-747); a framed schema-1 blob of any
// other length is INVALID1/Size, never VALID1.
//
// Surviving mark (§5.5.4): survivingMark() is separate from classification.
// It reports the mark (hw_op_seq, bytes 132-135) of a framed, CRC-correct
// schema-1 blob of any length whose CRC-covered bytes include all of
// 132-135 (length >= 140), and explicit absence otherwise. Mark evidence
// says nothing about the record's validity.
//
// Not here (F1-B2 and later): NVS reads and writes, the W1-W5 write protocol,
// key selection S1-S11, derived journal states (§7.4), transition rules
// (§8.1, R-D1, T16, retirement), recovery and event publication. Decoding
// never infers an outcome and changes nothing.
//
// Memory: nothing allocates and nothing is static. A Record (~700 B) and the
// 752-byte buffer are owned by the caller; keep them off the 8 KiB loop-task
// stack. The functions themselves use a small constant amount of stack.
#pragma once

#include <cstddef>
#include <cstdint>

namespace OtaJournal {

const size_t kRecordSize = 752;   // §7.2 rec_len
const size_t kMinBlobSize = 16;   // §7.4: shorter is BAD
const uint8_t kSchema = 1;
const uint32_t kRecordSeqMax = 0xFFFFFFFEu;  // V15a

// partitions.csv app0/app1 offsets; slot8 must name one of these (V8).
const uint32_t kOta0Offset = 0x10000u;
const uint32_t kOta1Offset = 0x150000u;

// §7.2 life_flags / snap_flags / slot_flags bits.
const uint16_t kLifeInitIncomplete = 1u << 0;
const uint16_t kLifeFenceRegression = 1u << 1;
const uint16_t kLifeFenceConflict = 1u << 2;
const uint16_t kLifeProtocolError = 1u << 3;
const uint8_t kSnapIntact0 = 1u << 0;
const uint8_t kSnapIntact1 = 1u << 1;
const uint8_t kSnapBlank0 = 1u << 2;
const uint8_t kSnapBlank1 = 1u << 3;
const uint8_t kSnapPredSector = 1u << 4;  // set: pred_sector = 1
const uint8_t kSlotBytesKnown = 1u << 0;

// slot8.
struct PartSlot {
  uint8_t subtype;  // OtaCodes::kSubtypeOta0 / kSubtypeOta1
  uint32_t offset;
};

// One 64-byte outbox slot. Slot i (0-based) carries event_seq i + 1.
struct EventSlot {
  uint8_t kind;          // OtaCodes::SlotKind
  uint8_t flags;         // kSlotBytesKnown
  uint8_t reason;        // failed: FailedReason; rolled_back: RollbackReason
  uint8_t aux8;          // failed: FailedPhase; confirmed: img_state; rolled_back: dest_img_state
  uint32_t aux32;        // failed with bytes_known: bytes; else 0
  uint8_t event_boot_id[16];
  uint8_t reset_reason;  // confirmed: ResetReason
  uint8_t payload_sha256[32];
};

// Every non-reserved field of §7.2, in layout order. All-zero id = absent.
// Labels are the raw NUL-padded bytes (lbl32 / lbl40), not C strings.
struct Record {
  // header (magic, schema, rec_len are constants)
  uint32_t record_seq;
  // lifecycle
  uint16_t life_flags;
  uint8_t assoc_generation[16];
  uint32_t assoc_ordinal;
  uint32_t assoc_grant_rev;
  uint8_t baseline_id[16];
  uint32_t baseline_floor;
  uint8_t fence_generation[16];
  uint32_t fence_ordinal;
  uint8_t last_running_sha256[32];
  uint32_t last_running_len;
  uint8_t last_running_slot;  // 0 = ota_0, 1 = ota_1
  // mark and tombstone
  uint32_t hw_op_seq;
  uint8_t last_command_id[8];
  uint32_t last_op_seq;
  uint8_t last_outcome;  // OtaCodes::Outcome
  uint8_t last_reason;
  // transaction (phase NONE: all zero)
  uint8_t phase;  // OtaCodes::Phase
  uint8_t entry_phase;
  uint8_t unres_reason;
  uint8_t txn_generation[16];
  uint32_t txn_ordinal;
  uint8_t command_id[8];
  uint32_t op_seq;
  uint8_t fingerprint[32];
  uint8_t admission_id[16];
  uint8_t admission_nonce[16];
  uint8_t session_nonce[16];
  uint8_t admit_boot_id[16];
  uint8_t artifact_sha256[32];
  uint32_t artifact_size;
  uint8_t target_version[32];
  uint8_t target_build_hash[40];
  PartSlot source_slot;
  PartSlot dest_slot;
  uint8_t source_sha256[32];
  uint32_t source_len;
  uint8_t source_version[32];
  uint8_t source_build_hash[40];
  uint32_t snap_seq0;
  uint32_t snap_seq1;
  uint32_t pred_seq;
  uint8_t snap_state0;  // OtaCodes::OtadataState; 0 if not CRC-intact
  uint8_t snap_state1;
  uint8_t snap_flags;
  uint8_t trial_boot_id[16];
  // outbox
  EventSlot slots[3];
};

// §7.4 per-key classes that bytes alone decide. MISSING and READ_ERROR are
// NVS results and belong to the caller (F1-B2).
enum class Class : uint8_t { Bad, Future, Past, Invalid1, Valid1 };

// The first failed check: why BAD, or which rule made a record INVALID1.
enum class Check : uint8_t {
  Ok,
  // BAD (§7.4)
  Short,   // length < 16
  Magic,   // magic != "NGJ1"
  Length,  // rec_len != blob length
  Crc,     // CRC-32 of the blob wrong
  // schema 1, framing and CRC right, but not 752 bytes
  Size,
  // V1-V15 (§7.5)
  V1Reserved,  // a reserved byte is non-zero
  V1Label,     // label not ASCII with canonical NUL padding
  V1Code,      // unknown code or flag bit
  V2,
  V3,
  V4,
  V5,
  V6,
  V7,
  V8,
  V9,
  V10,
  V11,
  V12,
  V13,
  V14,
  V15a,
  V15b,
};

const char* className(Class c);
const char* checkName(Check c);

// CRC-32 (IEEE 802.3: reflected, polynomial 0xEDB88320, init 0xFFFFFFFF,
// final xor 0xFFFFFFFF).
uint32_t crc32(const uint8_t* data, size_t len);

// V1-V15 on a 752-byte schema-1 record (header and CRC are not checked).
// Returns Check::Ok or the first failed rule.
Check validate(const uint8_t rec[kRecordSize]);

// W1: write r as a 752-byte record and run V1-V15 on the bytes. On Ok, `out`
// holds the record to persist. On any failure (a programming error, §7.3 W1)
// `out` is zeroed and must not be written. The only way to produce bytes for
// persistence. `out` has room for 752 bytes and does not overlap r.
Check encode(const Record& r, uint8_t out[kRecordSize]);

struct Decoded {
  Class cls;
  Check check;  // Ok for Valid1 / Future / Past
};

// Classifies the blob [buf, buf + len) (§7.4, envelope above) and validates
// a schema-1 one. `out` is filled iff the result is Valid1; otherwise it is
// left untouched. Callers trust a record only on cls == Valid1. Reads only
// inside [buf, buf + len); buf may be null when len is 0.
Decoded decode(const uint8_t* buf, size_t len, Record* out);

struct MarkEvidence {
  bool present;   // false: no CRC-protected schema-1 mark in this blob
  uint32_t mark;  // hw_op_seq; 0 when absent
};

// §5.5.4 surviving-mark evidence of the blob [buf, buf + len), independent
// of its class (see the envelope note above): present for any Valid1, any
// 752-byte Invalid1 and an Invalid1/Size blob of length >= 140; absent for
// Bad, Future, Past and shorter blobs. Reads only inside [buf, buf + len).
MarkEvidence survivingMark(const uint8_t* buf, size_t len);

namespace testonly {
// Writes r with its CRC WITHOUT validating it, for building invalid test
// records. Production code persists only encode() output.
void serializeUnchecked(const Record& r, uint8_t out[kRecordSize]);
}  // namespace testonly

}  // namespace OtaJournal
