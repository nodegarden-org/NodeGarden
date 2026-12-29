#include "config/config_validate.h"

#include <vector>

#include "core/board_profile.h"

namespace {
ConfigValidate::Result fail(const char* reason) { return {false, reason}; }
ConfigValidate::Result pass() { return {true, ""}; }
}  // namespace

ConfigValidate::Result ConfigValidate::validate(JsonDocument& doc,
                                                uint32_t currentVersion) {
    // --- config_version: present, non-zero, strictly newer than current ---
    // Contract: config_version is a monotonically increasing uint32 (the hub
    // uses a Unix-epoch timestamp; any strictly increasing value is valid).
    if (!doc["config_version"].is<uint32_t>()) return fail("missing_config_version");
    uint32_t version = doc["config_version"].as<uint32_t>();
    if (version == 0) return fail("invalid_config_version");
    if (currentVersion != 0 && version <= currentVersion)
        return fail("config_version_not_newer");

    // --- power_policy ---
    String policy = String((const char*)(doc["power_policy"] | ""));
    if (policy != "wired" && policy != "battery" && policy != "backup")
        return fail("invalid_power_policy");

    // --- devices + camera presence; collect pins for collision checks ---
    JsonObject devices = doc["devices"].as<JsonObject>();
    bool hasCamera = doc["camera"].is<JsonObject>();
    std::vector<int> pins;
    size_t deviceCount = 0;

    for (JsonPair kv : devices) {
        deviceCount++;
        JsonObject d = kv.value().as<JsonObject>();
        if (d.isNull()) return fail("device_not_object");
        String type = String((const char*)(d["type"] | ""));
        if (type.length() == 0) return fail("device_missing_type");
        // PIR needs an interrupt/event driver. The scheduler intentionally has
        // no polling fallback, so accepting it would create a silent device.
        if (type == "pir") return fail("unsupported_device_type");

        // I2C devices use the board's fixed I2C pins -> no per-device pin
        // (the hub sends pin:null for them). Identify by TYPE, not a bus field.
        bool isI2c = (type == "bme280" || type == "bmp280" || type == "bh1750" ||
                      type == "generic_i2c");
        if (!isI2c) {
            if (!d["pin"].is<int>()) return fail("device_missing_pin");
            int pin = d["pin"].as<int>();
            for (int existing : pins)
                if (existing == pin) return fail("duplicate_pin");
            pins.push_back(pin);

            // Board-profile pin capability (safety net behind the hub's check):
            // analog devices need ADC1 (ADC2 is corrupted while WiFi is on);
            // everything else (ds18b20, float_switch, ...) needs a pin that
            // can drive a digital line.
            bool isAnalog = (type == "analog_ph" || type == "analog_ec" ||
                             type == "analog_soil" || type == "generic_analog");
            if (isAnalog) {
                if (!BoardProfile::isAdc1(pin)) return fail("analog_pin_not_adc1");
            } else {
                if (!BoardProfile::canDigital(pin)) return fail("pin_not_digital_capable");
            }

            // Config-parametrised analog types MAY carry a scaling "params"
            // object. Absent params are valid: the device runs unscaled and
            // publishes raw evidence until scaling is applied. Present params
            // must be complete — a half-filled anchor set would silently
            // degrade into a wrong scale.
            bool scalable = (type == "analog_soil" || type == "generic_analog");
            if (scalable && d["params"].is<JsonObject>()) {
                JsonObject p = d["params"].as<JsonObject>();
                if (p.size() > 0) {
                    if (!p["v_min"].is<float>() || !p["v_max"].is<float>() ||
                        !p["out_min"].is<float>() || !p["out_max"].is<float>() ||
                        String((const char*)(p["unit"] | "")).length() == 0)
                        return fail("invalid_params");
                }
            }
        }
    }
    if (deviceCount == 0 && !hasCamera) return fail("no_devices_or_camera");

    // --- intervals: 1:1 with devices ---
    JsonObject intervals = doc["intervals"].as<JsonObject>();
    if (deviceCount > 0 && intervals.isNull()) return fail("missing_intervals");
    for (JsonPair kv : devices) {
        if (!intervals[kv.key().c_str()].is<int>())
            return fail("device_without_interval");
    }
    for (JsonPair kv : intervals) {
        if (!devices[kv.key().c_str()].is<JsonObject>())
            return fail("interval_without_device");
    }

    // --- power signals + battery curve ---
    JsonObject powerIo  = doc["power_io"].as<JsonObject>();
    bool needsBattery   = (policy == "battery" || policy == "backup");

    if (needsBattery) {
        if (powerIo.isNull()) return fail("missing_power_io");
        if (!powerIo["battery_adc_pin"].is<int>())
            return fail("missing_battery_adc_pin");
        if (!BoardProfile::isAdc1(powerIo["battery_adc_pin"].as<int>()))
            return fail("battery_adc_pin_not_adc1");

        JsonVariant divV = powerIo["battery_voltage_divider"];
        if (divV.isNull()) return fail("missing_voltage_divider");
        if (divV.as<float>() <= 0.0f) return fail("invalid_voltage_divider");

        JsonArray curve = doc["battery_curve"].as<JsonArray>();
        if (curve.isNull()) return fail("missing_battery_curve");
        if (curve.size() != 7) return fail("battery_curve_not_7_points");

        float prevV = 1e9f, prevP = 1e9f;
        for (JsonVariant ptv : curve) {
            JsonArray pt = ptv.as<JsonArray>();
            if (pt.isNull() || pt.size() != 2) return fail("battery_curve_bad_point");
            float v   = pt[0].as<float>();
            float pct = pt[1].as<float>();
            if (v >= prevV) return fail("battery_curve_voltage_not_descending");
            if (pct > prevP) return fail("battery_curve_percent_not_descending");
            prevV = v;
            prevP = pct;
        }
    }
    if (policy == "backup") {
        if (!powerIo["usb_detect_pin"].is<int>())
            return fail("missing_usb_detect_pin");
        if (!BoardProfile::isAdc1(powerIo["usb_detect_pin"].as<int>()))
            return fail("usb_detect_pin_not_adc1");
    }

    // --- power_io pins must not collide with device pins ---
    if (!powerIo.isNull()) {
        const char* keys[] = {"battery_adc_pin", "usb_detect_pin"};
        for (const char* k : keys) {
            if (powerIo[k].is<int>()) {
                int pin = powerIo[k].as<int>();
                for (int existing : pins)
                    if (existing == pin) return fail("power_io_pin_collision");
            }
        }
    }

    // Camera only on camera-capable boards (board profile). Resolution/PSRAM
    // gating stays a hub concern (the hub knows the discovered PSRAM size).
    if (hasCamera && !BoardProfile::hasCamera())
        return fail("camera_not_supported_on_board");

    return pass();
}
