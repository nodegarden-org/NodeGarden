// Cross-boot storage-restart budget. See restart_budget.h.
#include "ota/restart_budget.h"

#include <cstddef>
#include <cstring>

#include "ota/codes.h"
#include "ota/journal_authorize.h"
#include "ota/journal_record.h"

namespace OtaRestartBudget {

namespace {

const uint32_t kMagic = 0x4E475232u;  // "NGR2": discard the old four-byte tag format

uint32_t checksum(const Cell& c) {
  static_assert(offsetof(Cell, check) == 48, "RTC budget must have no padding before its CRC");
  return OtaJournal::crc32(reinterpret_cast<const uint8_t*>(&c), offsetof(Cell, check));
}

bool valid(const Cell& c) { return c.magic == kMagic && c.used <= kMax && c.check == checksum(c); }

bool known(const OtaJournal::RunningEvidence& run) {
  return run.identity_known && run.len != 0 &&
         (run.slot == OtaJournal::kRunningOta0 || run.slot == OtaJournal::kRunningOta1);
}

bool sameImage(const Cell& c, const OtaJournal::RunningEvidence& run) {
  return known(run) && c.slot == run.slot && c.len == run.len &&
         std::memcmp(c.image, run.sha256, sizeof c.image) == 0;
}

void store(Cell* c, uint32_t n) {
  c->used = n;
  c->check = checksum(*c);
}

}  // namespace

void boot(Cell* c, bool software_reset, const OtaJournal::RunningEvidence& run) {
  if (c == nullptr) return;
  if (software_reset && valid(*c) && sameImage(*c, run)) return;
  *c = Cell{};
  if (!known(run)) return;  // no binding for this boot, even if a later read succeeds
  c->magic = kMagic;
  c->slot = run.slot;
  c->len = run.len;
  std::memcpy(c->image, run.sha256, sizeof c->image);
  store(c, 0);
}

bool eligible(const Cell& c, const OtaJournal::RunningEvidence& run, const OtaJournal::OtadataEvidence& raw) {
  if (!valid(c) || !sameImage(c, run) || run.img_state != OtaCodes::kOtaValid || !raw.read_ok) return false;
  // Inspect both sectors. Picking the newest selectable entry can hide a
  // second entry for the running slot, even an INVALID or ABORTED one.
  bool found = false;
  for (const auto& bytes : raw.entry) {
    const OtaJournal::OtadataEntry e = OtaJournal::decodeOtadataEntry(bytes);
    if (e.blank) continue;
    if (!e.intact) return false;
    if ((e.seq - 1u) % 2u == run.slot) {
      if (found || e.state != OtaCodes::kOtaValid) return false;
      found = true;
    } else if (e.state != OtaCodes::kOtaValid && e.state != OtaCodes::kOtaInvalid &&
               e.state != OtaCodes::kOtaAborted) {
      return false;
    }
  }
  return found;
}

uint32_t used(const Cell& c) { return valid(c) ? c.used : 0; }

bool take(Cell* c) {
  if (c == nullptr || !valid(*c)) return true;  // no reliable count: §7.3 as written
  const uint32_t n = c->used;
  if (n >= kMax) return false;
  store(c, n + 1);
  return true;
}

void clear(Cell* c) {
  if (c != nullptr && valid(*c)) store(c, 0);
}

}  // namespace OtaRestartBudget
