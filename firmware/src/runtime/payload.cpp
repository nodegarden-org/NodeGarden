#include "runtime/payload.h"

#include <ArduinoJson.h>
#include <WiFi.h>

#include "config.h"
#include "runtime/diagnostics.h"
#include "runtime/measurement_payload.h"

namespace {
const char* runtimeModeFor() {
    // The current firmware has no Deep Sleep/Wake scheduler. It runs the same
    // continuous loop for every configured power policy, so reporting
    // battery=sleep_cycle would be an intent alias rather than runtime truth.
    return "continuous";
}
}  // namespace

String Payload::build(const Measurement& m, const String& powerPolicy,
                      uint32_t ts, bool timeRelative,
                      const String& nodeGeneration) {
    JsonDocument doc;

    const MeasurementPayloadShape shape = measurementPayloadShape(
        m.ok, m.hasValue, m.hasRaw, m.unit.length() > 0,
        m.uncalibrated, m.unscaled);

    if (shape.includeError) {
        doc["error"] = m.error.length() ? m.error : String("read_failed");
    } else {
        // No semantic value -> the "value" key is absent entirely. The hub
        // stores raw as evidence and marks the measurement uninterpretable.
        if (shape.includeValue)        doc["value"] = m.value;
        if (shape.includeUnit)         doc["unit"]  = m.unit;
        if (shape.includeRaw)          doc["raw"]   = m.raw;
        if (shape.includeUncalibrated) doc["uncalibrated"] = true;
        if (shape.includeUnscaled)     doc["unscaled"]     = true;
    }

    // Absolute Unix seconds once NTP synced; otherwise seconds-since-boot with
    // time_relative:true so the hub anchors on its receive time.
    doc["ts"] = ts;
    if (timeRelative) doc["time_relative"] = true;

    doc["ip"]           = WiFi.localIP().toString();
    doc["power_policy"] = powerPolicy;
    doc["runtime_mode"] = runtimeModeFor();
    doc["sleep_phase"]  = powerPolicy == "wired" ? "awake" : nullptr;
    doc["fw_version"]   = FW_VERSION;
    doc["fw_build_hash"] = FW_BUILD_HASH;
    doc["rssi"]         = WiFi.RSSI();
    if (!nodeGeneration.isEmpty()) doc["node_generation"] = nodeGeneration;

    Diagnostics::fill(doc["diagnostics"].to<JsonObject>());

    String out;
    serializeJson(doc, out);
    return out;
}

String Payload::buildCalibration(int raw, const String& powerPolicy,
                                 uint32_t ts, bool timeRelative,
                                 const String& nodeGeneration) {
    JsonDocument doc;
    doc["raw"]          = raw;
    doc["calibrating"]  = true;
    doc["ts"]           = ts;
    if (timeRelative) doc["time_relative"] = true;
    doc["power_policy"] = powerPolicy;
    doc["runtime_mode"] = runtimeModeFor();
    doc["sleep_phase"]  = powerPolicy == "wired" ? "awake" : nullptr;
    doc["fw_version"]   = FW_VERSION;
    doc["fw_build_hash"] = FW_BUILD_HASH;
    doc["rssi"]         = WiFi.RSSI();
    if (!nodeGeneration.isEmpty()) doc["node_generation"] = nodeGeneration;
    // No value/unit, no ip, no diagnostics — temporary calibration variant.

    String out;
    serializeJson(doc, out);
    return out;
}
