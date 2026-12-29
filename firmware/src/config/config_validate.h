#pragma once
// ============================================================================
//  Config validation (structural subset).
//
//  Runs entirely in RAM before any NVS write. On the FIRST failing check it
//  returns a reject reason that maps to the architecture's reject vocabulary.
//
//  Board-profile-dependent checks (pin ADC1/analog capability, I2C bus pins,
//  camera capability, PSRAM resolution limits, multi-probe DS18B20 ROM codes,
//  multi-output measurement_id collisions) are DEFERRED to the driver step,
//  where the board profile pin map first exists. They are marked TODO below.
// ============================================================================
#include <Arduino.h>
#include <ArduinoJson.h>

namespace ConfigValidate {

struct Result {
    bool   ok;
    String reason;  // empty when ok
};

// currentVersion = active config version (0 if none) for the monotonicity check.
Result validate(JsonDocument& doc, uint32_t currentVersion);

}  // namespace ConfigValidate
