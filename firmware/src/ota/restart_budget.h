// Cross-boot bound on journal-storage restarts of a positively safe source
// (docs/OTA_POST_BOOT_RECOVERY.md, PB-7; architecture §7.3 caller rule).
//
// §7.3 answers an UNCERTAIN journal write with "stop OTA work,
// esp_restart(); recovery decides". On an image that is pending_verify that
// restart is what recovers it (the bootloader aborts the entry). On a
// running image positively established as VALID by both the API and raw entries,
// a flash that answers every write UNCERTAIN turns the same rule into a
// reboot storm: each boot meets the same fault (R-D1 in begin(), or the
// first recovery row) and restarts again, and the restart proves nothing
// new. The owner therefore allows at most kMax such restarts in a row; the
// next one is not performed: OTA stays stopped for that boot (the Core is
// halted: no write, no event, no consequential OTA step, nothing confirmed
// or rolled back) and the device keeps operating otherwise. The journal
// bytes are left exactly as found; a later boot retries recovery from them.
//
// Eligibility is the owner's and narrow (net/mqtt_client.cpp): only a
// restart the Core attributes to an UNCERTAIN journal write alone
// (Core::storageRestartOnly()), on a running image that an observation
// taken at the decision verifies against the boot identity and a unique
// VALID running-slot entry (eligible). Every other restart (a pending or
// not-positively-known image, an invariant or fail-closed halt, any restart
// after set_boot / mark-valid / mark-invalid, the T08 of a pending trial,
// the activation boundary, the session link) is never counted and never
// held.
//
// The count cannot live in the journal (that is the storage that fails). It
// lives in a Cell the owner keeps in RTC memory that is not initialised at
// boot (RTC_NOINIT_ATTR). The Cell is a restart budget only, never OTA
// evidence: a missing, garbled or foreign Cell reads as "nothing used".
// boot() keeps a count only across a software reset (the esp_restart() the
// budget counts) of the same running image; any other reset (power-on,
// brownout, watchdog, panic, external) or another image starts from zero,
// so neither stale RTC contents after a short power cut nor an earlier
// image's count is honoured.
//
// Cleared when a boot of this image runs kSettleMs with no OTA restart
// request (storage served that boot), so occasional single faults far apart
// never accumulate into a hold.
#pragma once

#include <cstdint>

namespace OtaJournal {
struct RunningEvidence;
struct OtadataEvidence;
}  // namespace OtaJournal

namespace OtaRestartBudget {

struct Cell {
  uint32_t magic;
  uint32_t used;
  uint32_t slot;
  uint32_t len;
  uint8_t image[32];  // full H(R)
  uint32_t check;     // CRC32 of all preceding fields
};

const uint32_t kMax = 3;
const uint32_t kSettleMs = 600000;

// Bind once per boot. An unknown image disables budgeting for this boot.
void boot(Cell* c, bool software_reset, const OtaJournal::RunningEvidence& run);
// Only call take() after a fresh observation passes this stricter PB-7 check.
bool eligible(const Cell& c, const OtaJournal::RunningEvidence& run, const OtaJournal::OtadataEvidence& raw);
// One more storage restart is allowed: count it and return true. False: the
// budget is spent (the Cell is left as is).
bool take(Cell* c);
// The restarts counted so far (0 for an invalid Cell).
uint32_t used(const Cell& c);
// Forget every counted restart.
void clear(Cell* c);

}  // namespace OtaRestartBudget
