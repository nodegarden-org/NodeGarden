// NGJ1 dual-journal read and selection (F1-B2A): read the two journal keys
// through a read-only port, classify each (§7.4 per-key classes), and apply
// selection rows S1-S11 (§7.4) to the pair. Nothing here writes.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §7.1 (keys),
// §7.4 (classes, S1-S11), §5.5.4 (I2 image, surviving marks), §4.5.1
// (`journal.op_seq_mark`), §5.5.1 (who may resolve which state) and §9.3
// R-D1/R-D2 (what a degraded survivor needs).
//
// Authority:
//   * Bytes are judged only by the B1C codec: decode() for the class, and
//     survivingMark() for mark evidence. A record is trusted only as VALID1;
//     a CRC-correct INVALID1 contributes mark evidence and nothing else.
//   * MISSING is ESP_ERR_NVS_NOT_FOUND only; every other read failure is
//     READ_ERROR (the port's Error), never MISSING.
//   * Selection returns which key holds the authoritative record and the
//     action the contract requires next. It performs none of them: no
//     write, repair, baseline, R-D1, T16, publication, activation or
//     rollback (F1-B2B and later).
//
// Out of scope here: the derived states of a normally selected record
// (§7.4 "Derived states": idle, active, unresolved, protocol_error,
// exhausted, external_change). They need the running image's slot,
// identity and img_state, which S1-S11 do not; a normal selection is
// returned as State::Selected with Next::Derive for F1-B2B.
//
// Memory: nothing allocates and nothing is static. KeyRead (~1.5 KB each)
// and SelectScratch (~1.5 KB) are caller-owned; keep them off the 8 KiB
// loop-task stack. A Selection names a key, never a pointer, so it stays
// valid exactly as long as the caller's KeyReads do.
#pragma once

#include <cstddef>
#include <cstdint>

#include "ota/journal_record.h"

namespace OtaJournal {

// §7.1 (the ESP adapter opens kNamespace read-only).
extern const char kNamespace[];  // "ng_ota"
extern const char kKeyA[];       // "jrnl_a"
extern const char kKeyB[];       // "jrnl_b"

// The result of one blob read.
enum class ReadStatus : uint8_t {
  Ok,        // the blob was read in full
  NotFound,  // the key (or the namespace) does not exist
  Error,     // anything else, including a blob longer than the buffer
};

// Read-only journal port. It has no write operation on purpose.
class JournalReader {
 public:
  // Reads `key` into buf[0, cap). Ok: *len = the blob length, <= cap.
  // NotFound / Error: *len and buf are unspecified.
  virtual ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) = 0;

 protected:
  ~JournalReader() {}
};

// ESP-IDF adapter (journal_nvs_esp.cpp, ESP32 builds only): nvs_open
// (kNamespace, NVS_READONLY) + nvs_get_blob + nvs_close per read.
// ESP_ERR_NVS_NOT_FOUND from nvs_open -> NotFound; from nvs_get_blob ->
// NotFound only if an any-type walk of the namespace does not list the key
// (IDF 4.4.7 also says NOT_FOUND for a key stored under another type), else
// Error; any other error, including ESP_ERR_NVS_INVALID_LENGTH (blob longer
// than cap) -> Error.
class EspNvsJournalReader : public JournalReader {
 public:
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override;
};

// §7.4 per-key classes.
enum class KeyClass : uint8_t { Missing, ReadError, Bad, Future, Past, Invalid1, Valid1 };

// One key as read and classified. The fields are facts about that key only.
struct KeyRead {
  KeyClass cls;
  Check check;        // decode()'s check; Ok for Missing / ReadError
  MarkEvidence mark;  // survivingMark(); never present for Missing / ReadError
  uint16_t len;       // blob length when read (Bad .. Valid1), else 0
  uint8_t blob[kRecordSize];  // bytes [0, len) as read; the rest 0
  Record rec;         // decode()'s record iff cls == Valid1, else all 0
};

// Reads `key` through the port into *out and classifies it. Calls only
// port.readBlob, once. A port that reports Ok with *len > kRecordSize is
// treated as READ_ERROR.
void readKey(JournalReader& port, const char* key, KeyRead* out);

// The selection rows of §7.4, in precedence order.
enum class Rule : uint8_t { S1, S2, S3, S4, S5, S6, S7, S8, S9, S10, S11 };

// The journal state the matching row names. Selected = a normally selected
// record whose derived state (§7.4) is still to be computed.
enum class State : uint8_t {
  ReadError,     // S1  read_error
  Unreadable,    // S2  unreadable
  Initializing,  // S3  initializing
  Inconsistent,  // S4, S8  inconsistent
  Conflict,      // S7  conflict
  Degraded,      // S9  degraded
  Absent,        // S10 absent
  Corrupt,       // S11 corrupt
  Selected,      // S3 (I2 present), S5, S6: normal
};

// Which key holds the authoritative record. Both: S6, identical copies.
enum class Holder : uint8_t { None, A, B, Both };

// What the contract requires next. Selection performs none of it.
enum class Next : uint8_t {
  Derive,            // S3 (I2 present), S5, S6: derive the state (§7.4)
  RetryNextBoot,     // S1: nothing written this boot; read again next boot
  NeverWrite,        // S2: never write either key
  CompleteI2,        // S3: the only write is I2 over the other key (§5.5.4)
  OperatorBaseline,  // S4, S7, S8, S11: no write but an operator baseline (T14)
  RD1,               // S9, survivor with a transaction not in UNRESOLVED (R-D1)
  AwaitBaseline,     // S9 idle or UNRESOLVED survivor (R-D2), S10: only a baseline
};

struct Selection {
  Rule rule;
  State state;
  Holder holder;
  Next next;
  // §4.5.1 `journal.op_seq_mark`: the held record's mark (Selected,
  // Initializing, Degraded); the maximum surviving mark for Conflict and
  // Inconsistent; absent otherwise and whenever no copy has a mark.
  MarkEvidence reportMark;
  // §5.5.4 "every surviving mark": the maximum over both keys' mark
  // evidence, whatever the state. Absent if neither key has one, and in S1,
  // where an unread copy makes the maximum unknown. Evidence for a later
  // baseline only; it never selects a record.
  MarkEvidence maxMark;
};

// Scratch for S3's I2 image (a Record and its 752 bytes); caller-owned.
struct SelectScratch {
  Record rec;
  uint8_t image[kRecordSize];
};

// Applies S1-S11 (first matching row) to keys A and B. Reads a and b only;
// writes only *scratch. Total: every pair of classes matches one row.
Selection selectRecord(const KeyRead& a, const KeyRead& b, SelectScratch* scratch);

const char* keyClassName(KeyClass c);
const char* ruleName(Rule r);
const char* stateName(State s);
const char* nextName(Next n);

}  // namespace OtaJournal
