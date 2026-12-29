#pragma once
// ============================================================================
//  Driver layer — base interface + measurement model.
//
//  A driver reads hardware and emits one or more Measurements. Single-output
//  devices (ds18b20, analog_ph, ...) emit one; multi-output devices (bme280)
//  emit several. The scheduler publishes one MQTT message per Measurement.
// ============================================================================
#include <Arduino.h>
#include <vector>

// A raw ADC count is valid hardware evidence, but it is NOT a semantic
// measurement. `hasValue` is the node's statement about interpretation:
//   hasValue=true   -> `value` is a real reading in `unit`
//   hasValue=false  -> no semantic value exists; only `raw` is evidence
// `uncalibrated` (no calibration coefficients) and `unscaled` (no scaling
// params) say WHY interpretation is unavailable. They are distinct on purpose.
struct Measurement {
    String measurementId;          // e.g. "water_temp_1" (== device_id for single-output)
    bool   ok           = true;    // false -> emit an error payload
    bool   hasValue     = true;    // false -> semantic value unavailable
    float  value        = 0.0f;
    String unit;                   // "°C", "pH", ... empty when none is known
    bool   hasRaw       = false;   // ADC-based devices only
    int    raw          = 0;
    bool   uncalibrated = false;   // pH/EC before first calibration
    bool   unscaled     = false;   // soil/generic analog before scaling params
    String error;                  // set when !ok, e.g. "read_failed"
};

class Driver {
 public:
    virtual ~Driver() {}
    virtual bool begin() = 0;                              // init hardware
    virtual void read(std::vector<Measurement>& out) = 0;  // emit measurements
    virtual const char* typeName() const = 0;
};
