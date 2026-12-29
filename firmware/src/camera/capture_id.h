#pragma once
// ============================================================================
//  Capture identity — the correlation token that makes "fetch THAT frame"
//  possible.
//
//  Without it the hub's only option is `GET /capture` meaning "whatever you
//  have now", so a periodic capture that lands between the notification and
//  the fetch gets stored under the earlier notification's timestamp. The frame
//  is real, the record is wrong, and nothing anywhere reports a problem.
//
//  SHAPE: <boot_id>:<counter>, e.g. "8f3a1c7d:12".
//
//  Deliberately NOT timestamp-based. A node publishes captures long before NTP
//  syncs, and two boots inside the same second are ordinary after a reboot
//  loop — a wall-clock id would collide exactly when the node is least stable.
//  Instead the boot id is drawn once from the hardware RNG and the counter is
//  a plain monotonic uint32, so uniqueness within a boot is arithmetic and
//  distinctness across boots is 32 bits of entropy.
//
//  The alphabet is [0-9a-f:] only, which makes an id safe as a URL query
//  value, as MQTT JSON, and — after the hub's own sanitisation — as part of a
//  filename, without any escaping anywhere.
// ============================================================================
#include <stdint.h>

#include <Arduino.h>

namespace Camera {

// Longest possible id: 8 hex + ':' + 10 digits. Bounded so it can live in
// fixed storage rather than a heap string that fragments over months of
// uptime.
constexpr size_t CAPTURE_ID_MAX = 8 + 1 + 10;

class CaptureIdGenerator {
  public:
    // `bootId` is the per-boot namespace, normally a hardware random value.
    // Taking it as a parameter keeps this class deterministic and testable —
    // and lets a test prove that two boots really do produce different ids.
    void begin(uint32_t bootId);

    // The next id in this boot's sequence. First call yields counter 1;
    // counter 0 is never issued, so "no capture yet" cannot be confused with
    // "the first capture".
    String next();

    // The boot namespace currently in force, as it appears in an id.
    String bootScope() const;

    uint32_t issued() const { return counter_; }

    // Whether a string could be an id THIS generator issued in THIS boot.
    // Purely syntactic: it answers "is this request malformed" (HTTP 400)
    // separately from "I do not have that frame" (HTTP 404), which are
    // different answers to the caller and must not be merged.
    bool wellFormed(const String& candidate) const;

  private:
    uint32_t bootId_  = 0;
    uint32_t counter_ = 0;
};

}  // namespace Camera
