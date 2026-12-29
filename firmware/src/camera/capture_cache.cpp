#include "camera/capture_cache.h"

#include <string.h>

#include "camera/camera_alloc.h"
#include "core/logging.h"

Camera::CaptureCache::~CaptureCache() { clear(); }

void Camera::CaptureCache::clear() {
    if (data_ != nullptr) cameraFree(data_);
    data_       = nullptr;
    length_     = 0;
    captureId_  = "";
    storedAtMs_ = 0;
    served_     = false;
}

bool Camera::CaptureCache::store(const String& captureId, const uint8_t* data,
                                 size_t length, Resolution resolution,
                                 uint32_t nowMs) {
    clear();

    if (data == nullptr || length == 0) {
        LOG_W("cam: refusing to cache an empty frame");
        return false;
    }
    if (length > CACHE_MAX_BYTES) {
        LOG_W("cam: frame of %u bytes exceeds the %u byte cache bound",
              (unsigned)length, (unsigned)CACHE_MAX_BYTES);
        return false;
    }

    uint8_t* copy = static_cast<uint8_t*>(cameraAlloc(length));
    if (copy == nullptr) {
        LOG_E("cam: could not allocate %u bytes to cache a capture",
              (unsigned)length);
        return false;
    }
    memcpy(copy, data, length);

    data_       = copy;
    length_     = length;
    captureId_  = captureId;
    resolution_ = resolution;
    storedAtMs_ = nowMs;
    served_     = false;
    everStored_ = true;
    return true;
}

bool Camera::CaptureCache::occupied(uint32_t nowMs) const {
    if (data_ == nullptr) return false;
    if (served_) return false;
    // Wrap-safe elapsed comparison, same idiom the measurement scheduler uses:
    // millis() rolls over roughly every 49 days and a node is expected to
    // outlive that.
    return (uint32_t)(nowMs - storedAtMs_) < CACHE_TTL_MS;
}

Camera::CaptureLookup Camera::CaptureCache::lookup(const String& captureId,
                                                   uint32_t nowMs) const {
    if (data_ == nullptr)
        return everStored_ ? CaptureLookup::UnknownId : CaptureLookup::Empty;
    if (captureId != captureId_) return CaptureLookup::UnknownId;
    if ((uint32_t)(nowMs - storedAtMs_) >= CACHE_TTL_MS)
        return CaptureLookup::Expired;
    return CaptureLookup::Found;
}

void Camera::CaptureCache::markServed() { served_ = true; }
