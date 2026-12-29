#pragma once
// ============================================================================
//  Analog driver — ADC-based single-output sensors (analog_ph, analog_ec).
//
//  Single-output: emits one measurement, id == device_id, with a `raw` field.
//  User-calibrated types: value = raw * slope + offset (from a calibration
//  push). Before the first calibration there is NO semantic value: the payload
//  carries `raw` plus `uncalibrated: true` and omits `value` entirely. Raw ADC
//  is never published under the pH/µS/cm unit.
// ============================================================================
#include "drivers/driver.h"

class AnalogDriver : public Driver {
 public:
    // kind: "ph" or "ec" (sets the unit; calibration source is identical).
    AnalogDriver(const String& deviceId, uint8_t pin, const String& kind);

    bool begin() override;
    void read(std::vector<Measurement>& out) override;
    const char* typeName() const override { return kind_ == "ph" ? "analog_ph" : "analog_ec"; }

 private:
    String  deviceId_;
    uint8_t pin_;
    String  kind_;
    String  unit_;
};
