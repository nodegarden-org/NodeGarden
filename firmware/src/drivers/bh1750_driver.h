#pragma once
// ============================================================================
//  BH1750 driver — I2C ambient light sensor, single-output, factory-calibrated.
//
//  Single-output: device_id == measurement_id (e.g. "lux_1" -> "lux_1"), unit
//  lux. No raw field (I2C device). I2C pins come from the board profile.
// ============================================================================
#include <BH1750.h>

#include "drivers/driver.h"

class Bh1750Driver : public Driver {
 public:
    explicit Bh1750Driver(const String& deviceId);

    bool begin() override;
    void read(std::vector<Measurement>& out) override;
    const char* typeName() const override { return "bh1750"; }

 private:
    bool ensure();  // (re)initialise the sensor; true if present

    String deviceId_;
    BH1750 sensor_;
    uint8_t addr_ = 0x23;  // resolved I2C address (0x23/0x5C)
    bool   ok_ = false;
};
