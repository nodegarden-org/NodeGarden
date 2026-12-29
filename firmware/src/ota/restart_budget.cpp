// Cross-boot storage-restart budget. See restart_budget.h.
#include "ota/restart_budget.h"

namespace OtaRestartBudget {

namespace {

const uint32_t kMagic = 0x4E475242u;  // "NGRB"

bool valid(const Cell& c) { return c.magic == kMagic && c.check == ~(c.magic ^ c.used ^ c.image) && c.used <= kMax; }

void store(Cell* c, uint32_t n, uint32_t image) {
  c->magic = kMagic;
  c->used = n;
  c->image = image;
  c->check = ~(kMagic ^ n ^ image);
}

}  // namespace

void boot(Cell* c, bool software_reset, uint32_t image) {
  if (c == nullptr) return;
  store(c, software_reset && valid(*c) && c->image == image ? c->used : 0, image);
}

uint32_t used(const Cell& c) { return valid(c) ? c.used : 0; }

bool take(Cell* c) {
  if (c == nullptr) return true;  // no Cell bound: §7.3 as written
  const uint32_t n = used(*c);
  if (n >= kMax) return false;
  store(c, n + 1, c->image);
  return true;
}

void clear(Cell* c) {
  if (c != nullptr) store(c, 0, c->image);
}

}  // namespace OtaRestartBudget
