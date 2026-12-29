#pragma once
// ============================================================================
//  Capture cache — one completed, immutable capture, held until the hub has
//  fetched it or a bounded expiry passes.
//
//  WHY A COPY AND NOT THE FRAMEBUFFER
//  ----------------------------------
//  The obvious implementation is to keep the esp_camera framebuffer borrowed
//  until the hub collects it. That means holding a pool buffer across an MQTT
//  round trip, a hub thread start, a TCP connect and up to three 15-second
//  fetch attempts — during which the camera cannot take another frame and a
//  hub that never comes back wedges the node until reboot. So a capture is
//  copied into cache memory and the framebuffer is returned immediately.
//
//  WHY ONE SLOT
//  ------------
//  The hub asks for one frame at a time and stores one row per capture. A
//  queue would mean the node accumulating JPEGs whenever the hub is slow or
//  offline — unbounded memory growth on the device least able to absorb it.
//  One slot plus coalescing (see CameraService) bounds memory by construction:
//  the worst case is one cached JPEG, always.
//
//  RETENTION
//  ---------
//  The hub's current fetch policy is three immediate attempts at a 15 s
//  timeout (hub/nodegarden/camera/image_fetcher.py), so a worst case fetch
//  window is ~45 s from the notification. CACHE_TTL_MS is set well above that
//  so a retrying hub never races the cache, and low enough that a hub which
//  never returns does not pin the slot for long.
// ============================================================================
#include <stddef.h>
#include <stdint.h>

#include <Arduino.h>

#include "camera/camera_types.h"

namespace Camera {

// How long an announced capture stays retrievable. Covers the hub's 3 x 15 s
// retry window with room for scheduling delay on both sides.
constexpr uint32_t CACHE_TTL_MS = 120000;  // 2 minutes

// Refuse to cache a frame larger than this. An OV2640 UXGA JPEG is well under
// it; anything above means the sensor is producing garbage, and copying it
// would exhaust memory rather than report a fault.
constexpr size_t CACHE_MAX_BYTES = 512 * 1024;

class CaptureCache {
  public:
    ~CaptureCache();

    CaptureCache() = default;
    CaptureCache(const CaptureCache&)            = delete;
    CaptureCache& operator=(const CaptureCache&) = delete;

    // Take ownership of a copy of `data`. Replaces whatever was held. Returns
    // false (and keeps the slot empty) if the bytes are implausible or the
    // allocation fails — a failed store must not leave a half-written frame
    // that the hub could fetch.
    bool store(const String& captureId, const uint8_t* data, size_t length,
               Resolution resolution, uint32_t nowMs);

    // Is a capture held, announced and still inside its TTL?
    bool occupied(uint32_t nowMs) const;

    // Has anything ever been stored in this boot? Distinguishes "ready but no
    // frame yet" (404) from "expired" for the plain diagnostic endpoint.
    bool everStored() const { return everStored_; }

    // The held capture's id, or "" when the slot is empty.
    const String& captureId() const { return captureId_; }
    Resolution    resolution() const { return resolution_; }
    const uint8_t* data() const { return data_; }
    size_t         length() const { return length_; }

    // Look up by id. Only an EXACT id match ever yields Found: returning a
    // newer frame for an older id is precisely the silent substitution this
    // whole mechanism exists to prevent.
    CaptureLookup lookup(const String& captureId, uint32_t nowMs) const;

    // Record that the held capture was served successfully. The slot becomes
    // reusable at once rather than waiting out its TTL, so a prompt hub gets
    // the next scheduled frame on time.
    void markServed();
    bool served() const { return served_; }

    void clear();

  private:
    uint8_t*   data_       = nullptr;
    size_t     length_     = 0;
    String     captureId_;
    Resolution resolution_ = Resolution::Svga;
    uint32_t   storedAtMs_ = 0;
    bool       served_     = false;
    bool       everStored_ = false;
};

}  // namespace Camera
