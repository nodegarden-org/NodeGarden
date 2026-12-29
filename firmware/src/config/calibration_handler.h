#pragma once
// ============================================================================
//  Calibration handler — pH/EC calibration commands on the cmd topic.
//
//  Step 9a: calibrate (start), calibrate_abort (cancel). Drives the scheduler's
//  calibration mode (suspend target's schedule, stream raw ~1/s) and acks on
//  the status topic. calibrate_save (coefficient storage) arrives in Step 9b.
// ============================================================================
#include <Arduino.h>
#include <ArduinoJson.h>

namespace CalibrationHandler {

// Returns true if it handled the command (acked or rejected), false otherwise.
bool handle(const String& cmd, JsonDocument& doc, const String& statusTopic);

}  // namespace CalibrationHandler
