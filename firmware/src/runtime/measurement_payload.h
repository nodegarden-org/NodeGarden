#pragma once
// ============================================================================
//  Measurement payload shape — which fields a measurement payload carries.
//
//  This is the raw-vs-semantic contract in one place:
//
//    ok=false                  -> error payload, nothing else
//    hasValue=true             -> "value" (+ "unit") is a semantic reading
//    hasValue=false            -> NO "value" key at all; "raw" is the evidence
//                                 and uncalibrated/unscaled says why
//
//  A raw ADC count is never published under a semantic unit, and absence is
//  expressed by omitting the key — never by NaN, 0 or another sentinel.
//
//  Pure (no Arduino/ArduinoJson deps) so it can be unit-tested on the host —
//  see test/test_measurement_payload.cpp.
// ============================================================================

struct MeasurementPayloadShape {
    bool includeError        = false;
    bool includeValue        = false;
    bool includeUnit         = false;
    bool includeRaw          = false;
    bool includeUncalibrated = false;
    bool includeUnscaled     = false;
};

inline MeasurementPayloadShape measurementPayloadShape(
    bool ok, bool hasValue, bool hasRaw, bool hasUnit,
    bool uncalibrated, bool unscaled) {
    MeasurementPayloadShape shape;
    if (!ok) {
        shape.includeError = true;
        return shape;
    }
    shape.includeValue = hasValue;
    // A unit describes the semantic reading. It is still meaningful before
    // interpretation (a pH probe stays a pH probe), so it travels with the
    // evidence whenever the device knows one — but never wrapped around raw
    // as if it were the value.
    shape.includeUnit         = hasUnit;
    shape.includeRaw          = hasRaw;
    shape.includeUncalibrated = uncalibrated;
    shape.includeUnscaled     = unscaled;
    return shape;
}
