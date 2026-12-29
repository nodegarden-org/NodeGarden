#pragma once
// ============================================================================
//  Measurement payload builder.
//
//  Builds the per-measurement MQTT JSON per the hub contract. Status fields
//  (ip, power_policy, runtime_mode, sleep_phase, fw_version, fw_build_hash,
//  rssi, diagnostics) are
//  piggybacked on every reading — there is no separate heartbeat.
//
//  Step 6a: ts uses the time_relative mechanism (seconds since boot, hub
//  anchors to receive time) because NTP isn't built yet. Diagnostics counters
//  are zeroed for now (enriched in the normal-operation step). raw/battery/
//  usb_present are added by their respective device/power steps.
// ============================================================================
#include <Arduino.h>

#include "drivers/driver.h"

namespace Payload {

// ts is grabbed once per read cycle by the scheduler; timeRelative is true
// until NTP has synced (ts then carries seconds-since-boot).
String build(const Measurement& m, const String& powerPolicy,
             uint32_t ts, bool timeRelative, const String& nodeGeneration = "");

// Calibration-stream variant: raw + status fields only (no value/unit/
// diagnostics). Published ~1/s for the device currently being calibrated.
String buildCalibration(int raw, const String& powerPolicy,
                        uint32_t ts, bool timeRelative,
                        const String& nodeGeneration = "");

}  // namespace Payload
