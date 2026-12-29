#pragma once
// ============================================================================
//  Calibration store — per-device pH/EC coefficients in NVS.
//
//  Stored as a single JSON blob in namespace "ng_cal" (avoids per-device NVS
//  key length limits). Loaded into RAM once at boot; the AnalogDriver queries
//  it on every read. save() writes NVS first and read-back-verifies before
//  committing to RAM, so NVS and RAM never diverge — a failed write leaves the
//  previous coefficients intact.
// ============================================================================
#include <Arduino.h>

namespace CalibrationStore {

struct Coeff {
    bool  calibrated;
    float slope;
    float offset;
};

void  begin();                          // load coefficients from NVS into RAM
Coeff get(const String& deviceId);      // {false,..} when the device has none
bool  save(const String& deviceId, float slope, float offset);  // persist + verify

}  // namespace CalibrationStore
