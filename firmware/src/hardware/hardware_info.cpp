#include "hardware/hardware_info.h"

#include <ArduinoJson.h>
#include <WiFi.h>
#include <Wire.h>
#include <esp_system.h>

#include "camera/camera_capability.h"
#include "camera/camera_runtime.h"
#include "config.h"
#include "core/board_profile.h"
#include "core/logging.h"
#include "core/node_identity.h"

namespace {
constexpr uint8_t BOSCH_ADDR_LOW  = 0x76;
constexpr uint8_t BOSCH_ADDR_HIGH = 0x77;
constexpr uint8_t CHIP_ID_REG     = 0xD0;
constexpr uint8_t BME280_CHIP_ID  = 0x60;
constexpr uint8_t BMP280_CHIP_ID  = 0x58;

bool readRegister(uint8_t address, uint8_t reg, uint8_t& value) {
    Wire.beginTransmission(address);
    Wire.write(reg);
    if (Wire.endTransmission(false) != 0) return false;

    if (Wire.requestFrom(address, static_cast<uint8_t>(1)) != 1) return false;
    value = Wire.read();
    return true;
}

bool contains(JsonArray devices, const char* type) {
    for (JsonVariant device : devices) {
        if (device.is<const char*>() && String(device.as<const char*>()) == type)
            return true;
    }
    return false;
}

void addDiscovered(JsonArray devices, const char* type) {
    if (!contains(devices, type)) devices.add(type);
}

void scanI2c(JsonArray devices) {
    const uint8_t sda = BoardProfile::i2cSda();
    const uint8_t scl = BoardProfile::i2cScl();
    Wire.begin(sda, scl);
    LOG_I("I2C scan: begin SDA=%u SCL=%u", (unsigned)sda, (unsigned)scl);

    bool ack76 = false;
    bool ack77 = false;
    unsigned ackCount = 0;

    for (uint8_t address = 1; address < 0x7f; ++address) {
        Wire.beginTransmission(address);
        if (Wire.endTransmission() != 0) continue;

        ++ackCount;
        LOG_I("I2C scan: 0x%02X ACK", (unsigned)address);
        if (address == BOSCH_ADDR_LOW)  ack76 = true;
        if (address == BOSCH_ADDR_HIGH) ack77 = true;

        if (address != BOSCH_ADDR_LOW && address != BOSCH_ADDR_HIGH) continue;

        uint8_t chipId = 0;
        if (!readRegister(address, CHIP_ID_REG, chipId)) {
            LOG_W("I2C scan: 0x%02X chip-id read failed", (unsigned)address);
        } else if (chipId == BME280_CHIP_ID) {
            LOG_I("I2C scan: 0x%02X chip-id=0x%02X BME280",
                  (unsigned)address, (unsigned)chipId);
            addDiscovered(devices, "bme280");
        } else if (chipId == BMP280_CHIP_ID) {
            LOG_I("I2C scan: 0x%02X chip-id=0x%02X BMP280",
                  (unsigned)address, (unsigned)chipId);
            addDiscovered(devices, "bmp280");
        } else {
            LOG_W("I2C scan: 0x%02X chip-id=0x%02X unknown",
                  (unsigned)address, (unsigned)chipId);
        }
    }

    LOG_I("I2C scan: 0x76 %s, 0x77 %s, total ACK=%u",
          ack76 ? "ACK" : "no ACK", ack77 ? "ACK" : "no ACK", ackCount);
}
}  // namespace

String HardwareInfo::topic() {
    return String(NG_TOPIC_ROOT) + "/unprovisioned/" + NodeIdentity::nodeId() +
           "/hardware_info";
}

String HardwareInfo::buildJson() {
    JsonDocument doc;  // ArduinoJson v7

    // A repeated announcement is not a reflash. Keep this id across MQTT
    // reconnects, never across a reboot. It conveys no registration authority.
    static char discoveryId[17] = {};
    if (!discoveryId[0]) {
        snprintf(discoveryId, sizeof discoveryId, "%08x%08x",
                 (unsigned)esp_random(), (unsigned)esp_random());
    }
    doc["discovery_id"]  = discoveryId;
    doc["node_id"]       = NodeIdentity::nodeId();
    // Board IDENTITY: the profile this node was flashed with, straight from
    // NVS. The hub trusts this or records the board as unknown — it must not
    // guess from the chip-level facts below, which describe the silicon, not
    // the carrier board it is soldered to.
    doc["board_profile_id"] = BoardProfile::configuredId();
    doc["ip"]            = WiFi.localIP().toString();
    doc["fw_version"]    = FW_VERSION;
    doc["fw_build_hash"] = FW_BUILD_HASH;
    doc["chip_model"]    = ESP.getChipModel();      // e.g. "ESP32-D0WDQ6"
    doc["flash_size"]    = ESP.getFlashChipSize();  // bytes, e.g. 4194304
    doc["psram_size"]    = ESP.getPsramSize();      // 0 on a bare DevKit

    // Runtime camera truth: ready / failed / not_supported, plus the sensor and
    // a stable failure code. Deliberately part of THIS message rather than a
    // new discovery channel — the hub already consumes hardware_info, and a
    // second channel would be a second answer to "what hardware is present".
    //
    // psram_size above is not repeated inside it: one fact, one home.
    Camera::fillCapability(doc["camera"].to<JsonObject>(),
                           CameraRuntime::service());

    JsonObject discovered = doc["discovered"].to<JsonObject>();
    JsonArray i2c = discovered["i2c"].to<JsonArray>();
    scanI2c(i2c);
    JsonObject onewire = discovered["onewire"].to<JsonObject>();
    onewire["ds18b20"].to<JsonArray>();             // []

    if (doc.overflowed()) return String();
    String out;
    serializeJson(doc, out);
    if (out.length() != measureJson(doc)) return String();
    return out;
}
