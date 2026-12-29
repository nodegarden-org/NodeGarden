#pragma once
// ============================================================================
//  Generic digital driver — polled digital inputs.
//
//  Serves generic_digital and float_switch (persistent-state sensors: float
//  switches, leak sensors, door contacts). Single-output, value 0/1, unit
//  "state", no raw (not ADC-based). Polled at the device interval.
//
//  pir is intentionally NOT served here — motion is transient and polling
//  misses it; PIR needs an interrupt/event path (a later step).
//
//  Optional "params": { "pull": "up"|"down"|"none", "inverted": bool }.
//  >> params shape is firmware-side; the hub must emit it and the architecture
//     should freeze it (see README).
// ============================================================================
#include "drivers/driver.h"

class GenericDigitalDriver : public Driver {
 public:
    GenericDigitalDriver(const String& deviceId, uint8_t pin, const String& type,
                         uint8_t pinMode, bool inverted);

    bool begin() override;
    void read(std::vector<Measurement>& out) override;
    const char* typeName() const override { return type_.c_str(); }

 private:
    String  deviceId_;
    String  type_;
    uint8_t pin_;
    uint8_t pinMode_;   // INPUT / INPUT_PULLUP / INPUT_PULLDOWN
    bool    inverted_;
};
