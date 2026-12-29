// NGJ1 A/B journal write protocol W1-W5 (F1-B2B): durably write one record
// over the key W2 names and classify the result DURABLE,
// DEFINITE_NOT_WRITTEN or UNCERTAIN exactly as W4/W5 do.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §7.3 (W1-W5,
// caller rules), §7.4 (S1-S11 and what each state permits), §5.5.1 and
// §5.5.4 (baseline states, I1/I2, surviving marks), §8.1 T12-T15 and §9.3
// R-I, R-D1, R-D2.
//
// What this decides: which write the journal state permits (the gate below),
// the target key, record_seq, encode() (V1-V15), one nvs_set_blob +
// nvs_commit, the W4 read-back and the W5 re-read and selection.
// What it does not: whether a transition is legal (§8.1), the content of the
// record, derived states that need running-image evidence (idle versus
// external_change), sessions, Hub decisions, publication, or any dependent
// step. Those belong to the caller (F1-B2C); a result only says whether the
// record is durable. Nothing here retries: one call is one attempt.
//
// Gate. Nothing is written unless the matching entry allows it:
//   * blocked (S1 at a load this boot, or an UNCERTAIN result): nothing.
//   * read_error (S1), unreadable (S2): nothing.
//   * writeTransition: a normally selected record (S3 with I2, S5, S6).
//   * writeDegradedUnresolved (R-D1, the only write from a degraded
//     survivor with a transaction): S9 with Next::RD1, and the record is the
//     survivor with phase UNRESOLVED, entry_phase = the survivor's phase,
//     unres_reason journal_degraded, and no other byte changed except
//     record_seq (T12: only bytes 152-154 and record_seq change).
//   * writeBaselineI1 (T13/T14): absent, corrupt, conflict, inconsistent;
//     degraded with Next::AwaitBaseline (R-D2); or a normally selected record
//     that is not `active` (§7.4 derived rows 1-3). R.hw_op_seq must be at
//     least every surviving mark (§5.5.4). Never from inconsistent with
//     both keys VALID1 init_incomplete (C-3: local/USB recovery only;
//     Basis::LocalRecovery).
//   * completeI2 (T15, R-I): initializing (S3, Next::CompleteI2) only; the
//     record is built here, as the exact I2 image S3 compares against.
//
// Targets (W2, §5.5.4): the key not holding the selected record (degraded:
// the missing or bad key; initializing: the key without the I1 record);
// S6 (both keys hold it): jrnl_a. A baseline over a state with no holder:
// the missing key, else the bad one, else an INVALID1/PAST one, else the
// older VALID1; a tie (absent, both bad, conflict, ...): jrnl_a.
//
// Memory: nothing allocates and nothing is static. A Journal (~7.4 KB) is
// caller-owned, long-lived storage; never put it on the 8 KiB loop-task
// stack. The functions use a small constant amount of stack.
#pragma once

#include <cstddef>
#include <cstdint>

#include "ota/journal_record.h"
#include "ota/journal_select.h"

namespace OtaJournal {

// Journal port: the read-only port plus one write.
class JournalStore : public JournalReader {
 public:
  // nvs_set_blob(key, buf, len), then nvs_commit. true iff both returned
  // ESP_OK. On false the key may hold the old value, the new one, or
  // anything else (ESP_ERR_NVS_REMOVE_FAILED: written although an error).
  virtual bool writeBlob(const char* key, const uint8_t* buf, size_t len) = 0;

 protected:
  ~JournalStore() {}
};

// ESP-IDF adapter (journal_nvs_esp_write.cpp, ESP32 builds only). Reads as
// EspNvsJournalReader; writes with nvs_open(kNamespace, NVS_READWRITE),
// nvs_set_blob, nvs_commit and nvs_close, and refuses any key other than
// jrnl_a / jrnl_b and any length other than 752.
class EspNvsJournalStore : public JournalStore {
 public:
  ReadStatus readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) override;
  bool writeBlob(const char* key, const uint8_t* buf, size_t len) override;
};

// The journal as last read or written, and the scratch the writer needs.
// Start it zeroed (static storage) at boot; loadJournal never clears
// `blocked`, so only a reboot does.
struct Journal {
  KeyRead key[2];  // [0] jrnl_a, [1] jrnl_b
  Selection sel;   // selectRecord(key[0], key[1])
  bool blocked;    // no further write this boot
  // scratch
  SelectScratch select;
  Record rec;                  // the record being encoded
  uint8_t image[kRecordSize];  // its encode() bytes, written in W3
  KeyRead reread;              // W4 / W5 reads
};

// Reads both keys and selects (§7.4), once per boot. S1 blocks writes for
// the rest of the boot ("nothing written this boot").
void loadJournal(JournalReader& port, Journal* j);

enum class Durability : uint8_t {
  Durable,             // perform the dependent step
  DefiniteNotWritten,  // the previous record stays selected; no dependent step
  Uncertain,           // no dependent step, no publication; restart (§7.3)
};

// What decided the outcome.
enum class Basis : uint8_t {
  Refused,        // the gate refused the write; nothing written
  LocalRecovery,  // refused, nothing written: two I1 records (§7.4 S4, C-3);
                  // only a local/USB recovery leaves this state
  W1Seq,          // W1: the current record_seq is >= 0xFFFFFFFE
  W1Invalid,      // W1: encode() failed (programming error; report `inconsistent`)
  W4,             // W4: the target read back byte for byte, the new record selected
  W5,             // W5: decided by re-reading and selecting both keys
};

struct WriteResult {
  Durability outcome;
  Basis basis;
  Check check;    // encode()'s check for W1Invalid, else Ok
  Holder target;  // the W2 key (A or B); None when the gate refused first
};

// After any result, j->key and j->sel describe the journal as last read or
// written (unchanged when nothing was written). UNCERTAIN sets j->blocked.

// A transition from a normally selected record (§8.1 T01-T12, T16, §9.3
// rows, T11), built by the caller. record_seq is set here (current + 1).
WriteResult writeTransition(JournalStore& port, Journal* j, const Record& next);

// R-D1 over a degraded survivor with a transaction (§9.3), built by the
// caller. record_seq is set here (survivor + 1).
WriteResult writeDegradedUnresolved(JournalStore& port, Journal* j, const Record& next);

// I1 of a baseline (§5.5.4): R from the caller; record_seq 1 and
// init_incomplete are set here. DURABLE (W4 or W5) only when the journal is
// then `initializing` on the I1 key. The caller must not replay a baseline
// whose baseline_id the journal already holds (§4.5.3).
WriteResult writeBaselineI1(JournalStore& port, Journal* j, const Record& r);

// I2 (§5.5.4, T15): the held I1 record with record_seq + 1 and
// init_incomplete clear, over the other key.
WriteResult completeI2(JournalStore& port, Journal* j);

const char* durabilityName(Durability d);
const char* basisName(Basis b);

}  // namespace OtaJournal
