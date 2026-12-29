#pragma once
// ============================================================================
//  I2C utilities — shared presence check for hot-plug-safe drivers.
//
//  A driver that keeps an initialised sensor cached (ok_) must verify the
//  device still ACKs on the bus before trusting a read; otherwise a pulled
//  sensor yields stale/garbage register values instead of a clear failure.
// ============================================================================
#include <Wire.h>

namespace I2CUtil {

// True if a device ACKs at this 7-bit address (sensor physically present).
inline bool present(uint8_t addr) {
    Wire.beginTransmission(addr);
    return Wire.endTransmission() == 0;
}

}  // namespace I2CUtil
