#pragma once
// ============================================================================
//  Generic analog driver — config-parametrised ADC sensors.
//
//  Serves generic_analog and analog_soil (genuinely analog-output sensors).
//  ultrasonic is NOT here — HC-SR04-style sensors are trigger/echo timing, not
//  analog voltage, and need their own driver. Single-output, includes raw.
//
//  Scaling maps the raw ADC count directly against RAW ADC anchors — there is
//  NO raw->voltage conversion. v_min/v_max are raw ADC counts (0..4095):
//
//    t     = (raw - v_min)/(v_max - v_min)
//    value = out_min + t*(out_max - out_min)
//    value = clamp(value, output range)
//
//  Parameters come from the device's "params" object in the config push:
//    { "v_min", "v_max", "out_min", "out_max", "unit" }   // v_min/v_max = raw counts
//  Field names are fixed by the hub contract; only the semantics are raw ADC.
//  See analog_scale.h (pure, host-tested) for the map.
//
//  UNSCALED MODE: params are optional. A device configured without them is a
//  legitimate, running device — it reads the ADC and publishes `raw` with
//  `unscaled: true` and no `value`/`unit`. Scaling is applied later from Node
//  Detail, which pushes a new config revision carrying the params. Inventing a
//  default 0..4095 -> 0..100 scale would fabricate a semantic reading, so the
//  unscaled constructor deliberately holds no anchors at all.
// ============================================================================
#include "drivers/driver.h"

class GenericAnalogDriver : public Driver {
 public:
    // Scaled: full params present.
    GenericAnalogDriver(const String& deviceId, uint8_t pin, const String& type,
                        float vMin, float vMax, float outMin, float outMax,
                        const String& unit);
    // Unscaled: raw evidence only, until scaling params arrive.
    GenericAnalogDriver(const String& deviceId, uint8_t pin, const String& type);

    bool begin() override;
    void read(std::vector<Measurement>& out) override;
    const char* typeName() const override { return type_.c_str(); }

 private:
    String  deviceId_;
    String  type_;
    String  unit_;
    uint8_t pin_;
    bool    scaled_;
    float   vMin_, vMax_, outMin_, outMax_;
};
