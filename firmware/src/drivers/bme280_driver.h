#pragma once
// ============================================================================
//  BME280 driver — I2C, multi-output, factory-calibrated.
//
//  One device read emits THREE measurements. Per the architecture, the
//  measurement ids are the fixed channel names plus the device's instance
//  index: device "air_1" / "bme280_1" (index 1) -> air_temp_1, humidity_1,
//  pressure_1. Units: °C, %RH, hPa.
//
//  >> Contract to verify against the hub: the hub must expect exactly these
//     derived measurement ids for the configured BME280 device.
// ============================================================================
#include <Adafruit_BME280.h>

#include "config.h"
#include "drivers/driver.h"
#include "drivers/jump_guard.h"

class Bme280Driver : public Driver {
 public:
    explicit Bme280Driver(const String& deviceId);

    bool begin() override;
    void read(std::vector<Measurement>& out) override;
    const char* typeName() const override { return "bme280"; }

 private:
    bool ensure();  // (re)initialise the sensor; true if present

    String          idx_;   // instance index, e.g. "1"
    Adafruit_BME280 bme_;
    uint8_t         addr_ = 0x76;  // resolved I2C address (0x76/0x77)
    bool            ok_ = false;

    JumpGuard tG_{NG_JUMP_MAX_TEMP_C};
    JumpGuard hG_{NG_JUMP_MAX_HUM_PCT};
    JumpGuard pG_{NG_JUMP_MAX_PRESS_HPA};
    int       jumpRejects_ = 0;
};
