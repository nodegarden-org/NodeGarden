#pragma once
// ============================================================================
//  Analog scaling — linear map of a raw ADC count against RAW ADC anchors.
//
//  v_min / v_max are raw ADC counts (0..4095), NOT voltage. No raw->voltage
//  conversion happens anywhere. The map is:
//
//      t     = (raw - v_min) / (v_max - v_min)
//      value = out_min + t * (out_max - out_min)
//      value = clamp(value, output range)
//
//  Inverted ranges are supported (v_min > v_max, or out_min > out_max) — e.g.
//  capacitive soil where wet = low raw = 100 %, dry = high raw = 0 %.
//
//  Pure (no Arduino deps) so it can be unit-tested on the host — see
//  test/test_analog_scale.cpp.
// ============================================================================
#include <math.h>

inline float scaleAnalog(int raw, float vMin, float vMax, float outMin, float outMax) {
    float value;
    if (fabsf(vMax - vMin) < 1e-6f) {
        value = outMin;  // degenerate anchor range guard (v_min == v_max)
    } else {
        float t = ((float)raw - vMin) / (vMax - vMin);
        value   = outMin + t * (outMax - outMin);
    }
    // Clamp to the configured output range (handles inverted ranges too).
    float lo = fminf(outMin, outMax);
    float hi = fmaxf(outMin, outMax);
    return fminf(fmaxf(value, lo), hi);
}
