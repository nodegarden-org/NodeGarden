#include "camera/capture_id.h"

#include <stdio.h>

namespace {
// Eight lower-case hex digits, zero padded, so every boot scope is the same
// width and string comparison is enough.
String hex8(uint32_t value) {
    char buf[9];
    snprintf(buf, sizeof(buf), "%08x", (unsigned)value);
    return String(buf);
}
}  // namespace

void Camera::CaptureIdGenerator::begin(uint32_t bootId) {
    bootId_  = bootId;
    counter_ = 0;
}

String Camera::CaptureIdGenerator::bootScope() const { return hex8(bootId_); }

String Camera::CaptureIdGenerator::next() {
    ++counter_;
    if (counter_ == 0) counter_ = 1;  // wrap would reissue a live id
    char buf[16];
    snprintf(buf, sizeof(buf), "%u", (unsigned)counter_);
    return hex8(bootId_) + ":" + String(buf);
}

bool Camera::CaptureIdGenerator::wellFormed(const String& candidate) const {
    // <8 hex>:<1..10 digits>, nothing else. Rejecting on shape rather than on
    // lookup is what lets `/capture?capture_id=../../etc/passwd` be answered
    // 400 without ever touching the cache.
    if (candidate.length() < 10 || candidate.length() > CAPTURE_ID_MAX)
        return false;

    for (int i = 0; i < 8; i++) {
        const char c = candidate[i];
        const bool hex = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
        if (!hex) return false;
    }
    if (candidate[8] != ':') return false;

    for (unsigned i = 9; i < candidate.length(); i++) {
        const char c = candidate[i];
        if (c < '0' || c > '9') return false;
    }
    // A leading zero would let "0001" and "1" name the same capture through
    // two different strings. The generator never emits one, so a padded
    // counter is malformed rather than merely unknown.
    if (candidate.length() > 10 && candidate[9] == '0') return false;
    return true;
}
