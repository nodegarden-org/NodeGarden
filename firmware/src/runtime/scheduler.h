#pragma once
// ============================================================================
//  Scheduler — owns the configured drivers and reads them on their intervals.
//
//  Built from the stored config (devices + intervals + power_policy). Each
//  tick reads every device that is due and publishes one MQTT message per
//  emitted measurement. All devices are read once immediately on build.
//
//  Step 6a supports the ds18b20 driver; other device types are skipped with a
//  warning and arrive in Step 7.
// ============================================================================
#include <Arduino.h>
#include <ArduinoJson.h>

namespace Scheduler {

// Instantiate the drivers from the stored config document (the caller's one
// parse of it, main.cpp). True when EVERY configured device became a runtime
// entry (R4c F3); a device without a constructible driver is skipped (the
// others still run, built() is true) and begin() returns false.
bool begin(JsonDocument& doc);
void tick();                            // read due devices + publish (MQTT must be up)
bool built();

// --- Calibration (Step 9) — at most one device calibrates at a time ---
bool   isCalibratable(const String& deviceId);   // exists AND analog_ph/analog_ec
String calibratingDevice();                       // "" when none active
void   startCalibration(const String& deviceId);  // suspend normal schedule, stream raw ~1/s
void   stopCalibration();                          // resume normal schedule (immediately due)

}  // namespace Scheduler
