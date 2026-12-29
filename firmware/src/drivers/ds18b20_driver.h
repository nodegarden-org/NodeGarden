#pragma once
// ============================================================================
//  DS18B20 one-wire temperature driver (factory-calibrated — no parameters).
//  Single-output: emits one measurement with id == device_id, unit "°C".
//  On a missing/failed sensor it emits an error measurement ("read_failed").
// ============================================================================
#include <DallasTemperature.h>
#include <OneWire.h>

#include "drivers/driver.h"

class Ds18b20Driver : public Driver {
 public:
    Ds18b20Driver(const String& deviceId, uint8_t pin);

    bool begin() override;
    void read(std::vector<Measurement>& out) override;
    const char* typeName() const override { return "ds18b20"; }

 private:
    String            deviceId_;
    uint8_t           pin_;
    OneWire           oneWire_;
    DallasTemperature dallas_;
};
