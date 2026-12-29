#pragma once
// ============================================================================
//  BMP280 driver — I2C, multi-output (temp + pressure), factory-calibrated.
//
//  Like BME280 but WITHOUT humidity (BMP280 has no humidity sensor) and with a
//  different chip id (0x58 vs BME280's 0x60 — which is why a BMP280 fails on the
//  bme280 driver). One read emits two measurements: air_temp_<idx>, pressure_<idx>.
//
//  >> bmp280 is a new device type: the hub must offer it as an I2C type and
//     expect exactly these two measurement ids (no humidity).
// ============================================================================
#include <Adafruit_BMP280.h>

#include "config.h"
#include "drivers/driver.h"
#include "drivers/jump_guard.h"

class Bmp280Driver : public Driver {
 public:
    explicit Bmp280Driver(const String& deviceId);

    bool begin() override;
    void read(std::vector<Measurement>& out) override;
    const char* typeName() const override { return "bmp280"; }

 private:
    bool ensure();

    String          idx_;   // instance index, e.g. "1"
    Adafruit_BMP280 bmp_;
    uint8_t         addr_ = 0x76;  // resolved I2C address (0x76/0x77)
    bool            ok_ = false;

    JumpGuard tG_{NG_JUMP_MAX_TEMP_C};
    JumpGuard pG_{NG_JUMP_MAX_PRESS_HPA};
    int       jumpRejects_ = 0;
};
