#pragma once
// ============================================================================
//  JumpGuard — per-channel plausibility check for stationary sensors.
//
//  Rejects an implausible step between consecutive reads (an I2C glitch that
//  passed the range guard). The baseline updates only with accepted values, so
//  a discarded glitch never poisons future comparisons. The driver owns the
//  consecutive-reject counter and re-baselines after N jumps, so a genuine step
//  change is not rejected forever. Call clear() whenever the sensor is lost /
//  reinitialised so the next good read re-baselines cleanly.
// ============================================================================
#include <math.h>

struct JumpGuard {
    float maxDelta;
    float prev = 0;
    bool  has  = false;

    explicit JumpGuard(float d) : maxDelta(d) {}

    bool jumped(float v) const { return has && fabsf(v - prev) > maxDelta; }
    void set(float v)          { prev = v; has = true; }
    void clear()               { has = false; }
};
