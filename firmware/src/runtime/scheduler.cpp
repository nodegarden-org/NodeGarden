#include "runtime/scheduler.h"

#include <ArduinoJson.h>
#include <memory>
#include <vector>

#include "config/config_identity.h"
#include "core/logging.h"
#include "core/node_identity.h"
#include "drivers/driver.h"
#include "drivers/ds18b20_driver.h"
#include "drivers/analog_driver.h"
#include "drivers/generic_analog_driver.h"
#include "drivers/generic_digital_driver.h"
#include "drivers/bme280_driver.h"
#include "drivers/bmp280_driver.h"
#include "drivers/bh1750_driver.h"
#include "net/mqtt_client.h"
#include "runtime/payload.h"
#include "runtime/time_sync.h"
#include "runtime/publish_buffer.h"

namespace {
struct Entry {
    String                  deviceId;
    std::unique_ptr<Driver> driver;
    uint32_t                intervalMs;
    uint32_t                nextDueMs;
};

std::vector<Entry> s_entries;
String             s_powerPolicy   = "wired";
String             s_nodeGeneration = "";
bool               s_built         = false;
String             s_calibratingId = "";  // "" = no calibration active

std::unique_ptr<Driver> makeDriver(const String& id, JsonObject dev) {
    String type = String((const char*)(dev["type"] | ""));

    // I2C / multi-output (no per-device pin).
    if (type == "bme280") {
        return std::unique_ptr<Driver>(new Bme280Driver(id));
    }
    if (type == "bmp280") {
        return std::unique_ptr<Driver>(new Bmp280Driver(id));
    }
    if (type == "bh1750") {
        return std::unique_ptr<Driver>(new Bh1750Driver(id));
    }

    // Pin-based device types.
    int pin = dev["pin"] | -1;

    if (type == "ds18b20") {
        if (pin < 0) { LOG_W("sched: %s ds18b20 missing pin", id.c_str()); return nullptr; }
        return std::unique_ptr<Driver>(new Ds18b20Driver(id, (uint8_t)pin));
    }

    // Polled digital inputs (float switch, leak, door contact). pir excluded —
    // transient motion needs an event path, not polling.
    if (type == "generic_digital" || type == "float_switch") {
        if (pin < 0) { LOG_W("sched: %s %s missing pin", id.c_str(), type.c_str()); return nullptr; }
        uint8_t pm  = INPUT;
        bool    inv = false;
        JsonObject params = dev["params"].as<JsonObject>();
        if (!params.isNull()) {
            String pull = String((const char*)(params["pull"] | "none"));
            pm  = (pull == "up") ? INPUT_PULLUP : (pull == "down") ? INPUT_PULLDOWN : INPUT;
            inv = params["inverted"] | false;
        }
        return std::unique_ptr<Driver>(new GenericDigitalDriver(id, (uint8_t)pin, type, pm, inv));
    }
    if (type == "analog_ph") {
        if (pin < 0) { LOG_W("sched: %s analog_ph missing pin", id.c_str()); return nullptr; }
        return std::unique_ptr<Driver>(new AnalogDriver(id, (uint8_t)pin, "ph"));
    }
    if (type == "analog_ec") {
        if (pin < 0) { LOG_W("sched: %s analog_ec missing pin", id.c_str()); return nullptr; }
        return std::unique_ptr<Driver>(new AnalogDriver(id, (uint8_t)pin, "ec"));
    }

    // Config-parametrised analog (linear voltage -> output map from "params").
    // NOTE: ultrasonic is intentionally NOT here — common ultrasonic sensors
    // (HC-SR04) are trigger/echo timing, not analog voltage, and need their own
    // driver + type. Only genuinely analog-output sensors belong here.
    if (type == "generic_analog" || type == "analog_soil") {
        if (pin < 0) { LOG_W("sched: %s %s missing pin", id.c_str(), type.c_str()); return nullptr; }
        // Params are OPTIONAL. Without them the device still runs and publishes
        // raw ADC evidence marked `unscaled` — scaling is a post-provision task
        // in Node Detail. Skipping the device (or inventing default anchors)
        // would either hide working hardware or fabricate a semantic value.
        JsonObject params = dev["params"].as<JsonObject>();
        bool complete = !params.isNull()
            && params["v_min"].is<float>()   && params["v_max"].is<float>()
            && params["out_min"].is<float>() && params["out_max"].is<float>()
            && String((const char*)(params["unit"] | "")).length() > 0;
        if (!complete) {
            LOG_I("sched: %s %s has no scaling params -> unscaled raw evidence",
                  id.c_str(), type.c_str());
            return std::unique_ptr<Driver>(new GenericAnalogDriver(id, (uint8_t)pin, type));
        }
        float  vMin   = params["v_min"].as<float>();
        float  vMax   = params["v_max"].as<float>();
        float  outMin = params["out_min"].as<float>();
        float  outMax = params["out_max"].as<float>();
        String unit   = String((const char*)(params["unit"] | ""));
        return std::unique_ptr<Driver>(
            new GenericAnalogDriver(id, (uint8_t)pin, type, vMin, vMax, outMin, outMax, unit));
    }

    LOG_W("sched: device %s type '%s' not supported yet", id.c_str(), type.c_str());
    return nullptr;
}
}  // namespace

bool Scheduler::begin(JsonDocument& doc) {
    s_entries.clear();
    s_built = false;

    s_powerPolicy = String((const char*)(doc["power_policy"] | "wired"));
    // The document's raw generation (the Hub's accepts_generation judges
    // it), but never a C-string truncation of a longer value (R4 F5).
    s_nodeGeneration = "";
    ConfigIdentity::fullString(doc["node_generation"], &s_nodeGeneration);

    JsonObject devices   = doc["devices"].as<JsonObject>();
    JsonObject intervals = doc["intervals"].as<JsonObject>();
    const uint32_t now   = millis();

    // Every configured device must become a runtime entry (R4c F3): a device
    // whose driver cannot be constructed (a type this firmware does not
    // implement, e.g. a historical generic_i2c, or a missing pin) is skipped
    // so the others still run, but the configuration was not applied
    // completely and begin() says so (appReady() false). Whether the sensor
    // then answers is a reading, not part of this: drv->begin() is not judged.
    size_t skipped = 0;
    for (JsonPair kv : devices) {
        String id = kv.key().c_str();
        auto drv  = makeDriver(id, kv.value().as<JsonObject>());
        if (!drv) {
            ++skipped;
            continue;
        }
        drv->begin();

        uint32_t sec = intervals[id.c_str()] | 30;
        Entry e;
        e.deviceId   = id;
        e.driver     = std::move(drv);
        e.intervalMs = sec * 1000UL;
        e.nextDueMs  = now;  // read immediately on first tick
        s_entries.push_back(std::move(e));
        LOG_I("sched: device %s every %us", id.c_str(), (unsigned)sec);
    }

    s_built = true;
    LOG_I("sched: built %u device(s), power_policy=%s",
          (unsigned)s_entries.size(), s_powerPolicy.c_str());
    if (skipped != 0) {
        LOG_E("sched: %u configured device(s) have no runtime entry; configuration not applied completely",
              (unsigned)skipped);
        return false;
    }
    return true;
}

bool Scheduler::built() { return s_built; }

bool Scheduler::isCalibratable(const String& deviceId) {
    for (auto& e : s_entries) {
        if (e.deviceId == deviceId) {
            String t = e.driver->typeName();
            return t == "analog_ph" || t == "analog_ec";
        }
    }
    return false;
}

String Scheduler::calibratingDevice() { return s_calibratingId; }

void Scheduler::startCalibration(const String& deviceId) {
    s_calibratingId = deviceId;
    for (auto& e : s_entries)
        if (e.deviceId == deviceId) e.nextDueMs = millis();  // stream right away
    LOG_I("cal: %s -> calibration mode (raw stream ~1/s)", deviceId.c_str());
}

void Scheduler::stopCalibration() {
    for (auto& e : s_entries)
        if (e.deviceId == s_calibratingId) e.nextDueMs = millis();  // resume now
    LOG_I("cal: %s -> normal schedule", s_calibratingId.c_str());
    s_calibratingId = "";
}

void Scheduler::tick() {
    if (!s_built) return;
    const uint32_t now = millis();

    // Grab the cycle timestamp once: all measurements read in this pass share
    // it (same ts + node_id = same cycle, for hub-side correlation).
    const bool     synced   = TimeSync::synced();
    const uint32_t cycleTs  = synced ? TimeSync::nowEpoch()
                                     : TimeSync::secondsSinceBoot();
    const bool     relative = !synced;

    for (auto& e : s_entries) {
        const bool calibrating = !s_calibratingId.isEmpty() && e.deviceId == s_calibratingId;
        const uint32_t interval = calibrating ? 1000UL : e.intervalMs;
        if ((int32_t)(now - e.nextDueMs) < 0) continue;  // not due (wrap-safe)

        std::vector<Measurement> out;
        e.driver->read(out);

        if (calibrating) {
            // Stream raw only, live (never buffered — calibration needs a live
            // hub session). value/unit/diagnostics are omitted.
            if (NgMqtt::connected() && !out.empty()) {
                String topic = "nodegarden/" + NodeIdentity::nodeId() + "/" + e.deviceId;
                String payload = Payload::buildCalibration(out[0].raw, s_powerPolicy,
                                                            cycleTs, relative,
                                                            s_nodeGeneration);
                NgMqtt::publish(topic, payload);
            }
        } else {
            for (auto& m : out) {
                String topic   = "nodegarden/" + NodeIdentity::nodeId() + "/" + m.measurementId;
                String payload = Payload::build(
                    m, s_powerPolicy, cycleTs, relative, s_nodeGeneration
                );
                if (NgMqtt::connected()) NgMqtt::publish(topic, payload);
                else                     PublishBuffer::push(topic, payload);
            }
        }
        e.nextDueMs = now + interval;
    }
}
