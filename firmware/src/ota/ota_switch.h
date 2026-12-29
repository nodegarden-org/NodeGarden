// otadata evidence at the switch (Firmware Execution): the T04 snapshot
// re-check, the T06 selection witness and the §9.2 classifier that T07 (and
// later the post-boot rows R-V/R-S/R-P/R-F) evaluate on a raw re-read.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §9.2 (sector
// definitions, switch-intent snapshot, classifier table, N(p)), §8.1 T04
// ("raw otadata equals the snapshot"), T06 ("a raw re-read shows sector
// pred_sector = {pred_seq, NEW} CRC-intact, with the other sector
// unchanged"), T07 (classify in the same boot; it does not use the extra
// knowledge that no bootloader ran since set_boot), §7.2 snapshot fields,
// §1.1 B-3 / B-5.
//
// The record stores each sector as decoded (B-3): CRC-intact flag, blank
// flag, seq and state code (0 / 0 when not intact). "Equal" therefore means
// equal in those four decoded values, for both sectors (T04) or for the
// other sector (T06, FOREIGN's Q != q).
//
// Pure: reads only the record and the raw entries; nothing here writes
// otadata or calls an ESP-IDF API.
#pragma once

#include <cstdint>

#include "ota/journal_authorize.h"
#include "ota/journal_record.h"

namespace OtaSwitch {

enum class Class : uint8_t { Unread, Foreign, Ambig, Sel, NoSel };

struct Verdict {
  Class cls;
  uint8_t state;  // Sel: the predicted sector's state code (OtaCodes::OtadataState); else 0
};

// T04: both sectors equal the record's snapshot (false when not read).
bool snapshotMatches(const OtaJournal::Record& r, const OtaJournal::OtadataEvidence& now);

// §9.2, evaluated in table order; the five classes partition every input.
Verdict classify(const OtaJournal::Record& r, const OtaJournal::OtadataEvidence& now);

// T06: Sel with state NEW (which implies the other sector unchanged).
bool selectedNew(const Verdict& v);

const char* className(Class c);

}  // namespace OtaSwitch
