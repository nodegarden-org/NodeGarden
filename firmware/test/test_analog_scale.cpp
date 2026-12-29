// Host unit test for the raw-ADC-anchor analog scaling.
// Run:  g++ -I src/drivers test/test_analog_scale.cpp -o /tmp/t && /tmp/t
//
// Proves v_min/v_max are raw ADC counts (no voltage conversion).
#include <cstdio>
#include <cmath>

#include "analog_scale.h"

static int failures = 0;

static void check(const char* name, float got, float want, float tol) {
    bool ok = std::fabs(got - want) <= tol;
    std::printf("%-34s got=%8.3f  want=%8.3f  %s\n", name, got, want,
                ok ? "OK" : "FAIL");
    if (!ok) failures++;
}

int main() {
    // The analog_soil case: anchors 200(wet=100%) .. 2300(dry=0%).
    const float vMin = 200, vMax = 2300, outMin = 100, outMax = 0;

    check("raw=200  -> 100%", scaleAnalog(200,  vMin, vMax, outMin, outMax), 100.0f, 0.01f);
    check("raw=2300 -> 0%",   scaleAnalog(2300, vMin, vMax, outMin, outMax),   0.0f, 0.01f);
    check("raw=1720 -> ~27.6%", scaleAnalog(1720, vMin, vMax, outMin, outMax), 27.62f, 0.1f);
    check("raw=1250 -> 50%",  scaleAnalog(1250, vMin, vMax, outMin, outMax),  50.0f, 0.1f);

    // Clamping beyond the calibrated range.
    check("raw=50   -> clamp 100%", scaleAnalog(50,   vMin, vMax, outMin, outMax), 100.0f, 0.01f);
    check("raw=3000 -> clamp 0%",   scaleAnalog(3000, vMin, vMax, outMin, outMax),   0.0f, 0.01f);

    // Non-inverted TDS case: anchors 0..2300 -> 0..1000 ppm.
    check("tds raw=1098 -> ~477ppm", scaleAnalog(1098, 0, 2300, 0, 1000), 477.4f, 0.5f);

    // Degenerate anchors must not divide by zero.
    check("v_min==v_max -> out_min",  scaleAnalog(1000, 500, 500, 100, 0), 100.0f, 0.01f);

    std::printf("\n%s (%d failure%s)\n", failures ? "TESTS FAILED" : "ALL TESTS PASSED",
                failures, failures == 1 ? "" : "s");
    return failures ? 1 : 0;
}
