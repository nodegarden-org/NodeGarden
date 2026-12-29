// Session/grant lifecycle, step 2A. See ota_session_link.h.
#include "ota/ota_session_link.h"

#include <cstring>

namespace OtaSession {

namespace {

bool allZero(const uint8_t* a, size_t n) {
  for (size_t i = 0; i < n; ++i)
    if (a[i] != 0) return false;
  return true;
}

int nibble(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;  // §4.2.3 node_id is lowercase
}

}  // namespace

const unsigned Link::kMaxDraws;

Link::Link(Tracker& t)
    : t_(t), rng_(nullptr), node_id_(), armed_(false), booted_(false), stopped_(false), last_(Connect::NotBegun) {}

bool Link::arm(const char* node_id, IdSource* rng) {
  if (armed_ || node_id == nullptr || rng == nullptr || std::strlen(node_id) != 6) return false;
  uint8_t id[3];
  for (size_t i = 0; i < 3; ++i) {
    const int hi = nibble(node_id[2 * i]), lo = nibble(node_id[2 * i + 1]);
    if (hi < 0 || lo < 0) return false;
    id[i] = static_cast<uint8_t>(hi << 4 | lo);
  }
  std::memcpy(node_id_, id, 3);
  rng_ = rng;
  armed_ = true;
  return true;
}

// Every refusal first drops whatever the previous connection held.
LinkEvent Link::refuse(LinkEvent e) {
  t_.onDisconnected();
  return e;
}

bool Link::drawNonZero(uint8_t out[16]) {
  for (unsigned i = 0; i < kMaxDraws; ++i) {
    rng_->fill(out, 16);
    if (!allZero(out, 16)) return true;  // §4.2.2: an all-zero draw is drawn again
  }
  return false;
}

LinkEvent Link::onConnected() {
  if (stopped_) return refuse(LinkEvent::Exhausted);  // §4.2.4: no OTA for the rest of the boot
  if (!armed_) return refuse(LinkEvent::NotArmed);
  if (!rng_->rfBacked()) return refuse(LinkEvent::RngUnavailable);  // D-13: never draw otherwise

  uint8_t id[16];
  if (!booted_) {
    if (!drawNonZero(id)) return refuse(LinkEvent::RngFailed);
    booted_ = t_.begin(node_id_, id);
    if (!booted_) return refuse(LinkEvent::Refused);
  }
  for (unsigned i = 0; i < kMaxDraws; ++i) {
    rng_->fill(id, 16);
    if (allZero(id, 16)) continue;  // §4.2.2: drawn again
    last_ = t_.onConnected(id);     // clears the previous connection first
    if (last_ == Connect::Connected) return LinkEvent::Connected;
    if (last_ == Connect::Exhausted) {
      stopped_ = true;
      return LinkEvent::Exhausted;
    }
    if (last_ != Connect::NonceReused) return LinkEvent::Refused;
    // the previous connection's nonce: drawn again
  }
  return refuse(LinkEvent::RngFailed);
}

void Link::onDisconnected() { t_.onDisconnected(); }

const char* linkEventName(LinkEvent e) {
  switch (e) {
    case LinkEvent::Connected: return "connected";
    case LinkEvent::NotArmed: return "not_armed";
    case LinkEvent::RngUnavailable: return "rng_unavailable";
    case LinkEvent::RngFailed: return "rng_failed";
    case LinkEvent::Refused: return "refused";
    case LinkEvent::Exhausted: return "exhausted";
  }
  return "?";
}

}  // namespace OtaSession
