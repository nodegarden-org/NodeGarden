// Host unit test for the raw-vs-semantic measurement payload contract.
// Run:  g++ -I src/runtime test/test_measurement_payload.cpp -o /tmp/t && /tmp/t
//
// Proves a raw ADC count is never published under a semantic unit as `value`,
// and that absence of interpretation is expressed by omitting `value`.
#include <cstdio>

#include "measurement_payload.h"

static int failures = 0;

static void check(const char* name, bool got, bool want) {
    bool ok = got == want;
    std::printf("%-52s got=%-5s want=%-5s %s\n", name, got ? "true" : "false",
                want ? "true" : "false", ok ? "OK" : "FAIL");
    if (!ok) failures++;
}

int main() {
    // ---- Calibrated pH: a real semantic reading -----------------------------
    {
        auto s = measurementPayloadShape(/*ok=*/true, /*hasValue=*/true,
                                         /*hasRaw=*/true, /*hasUnit=*/true,
                                         /*uncalibrated=*/false, /*unscaled=*/false);
        check("calibrated pH   -> value present",        s.includeValue, true);
        check("calibrated pH   -> unit present",         s.includeUnit, true);
        check("calibrated pH   -> raw still present",    s.includeRaw, true);
        check("calibrated pH   -> no uncalibrated flag", s.includeUncalibrated, false);
        check("calibrated pH   -> no unscaled flag",     s.includeUnscaled, false);
    }

    // ---- Uncalibrated pH/EC: raw evidence, NO semantic value ---------------
    {
        auto s = measurementPayloadShape(true, /*hasValue=*/false, true, true,
                                         /*uncalibrated=*/true, false);
        check("uncalibrated pH -> value OMITTED",        s.includeValue, false);
        check("uncalibrated pH -> raw present",          s.includeRaw, true);
        check("uncalibrated pH -> unit present",         s.includeUnit, true);
        check("uncalibrated pH -> uncalibrated flag",    s.includeUncalibrated, true);
        check("uncalibrated pH -> not unscaled",         s.includeUnscaled, false);
    }

    // ---- Unscaled soil/generic analog: raw evidence, no unit to claim -------
    {
        auto s = measurementPayloadShape(true, /*hasValue=*/false, true,
                                         /*hasUnit=*/false, false, /*unscaled=*/true);
        check("unscaled soil   -> value OMITTED",        s.includeValue, false);
        check("unscaled soil   -> raw present",          s.includeRaw, true);
        check("unscaled soil   -> unit OMITTED",         s.includeUnit, false);
        check("unscaled soil   -> unscaled flag",        s.includeUnscaled, true);
        check("unscaled soil   -> not uncalibrated",     s.includeUncalibrated, false);
    }

    // ---- Scaled soil: semantic percentage ----------------------------------
    {
        auto s = measurementPayloadShape(true, true, true, true, false, false);
        check("scaled soil     -> value present",        s.includeValue, true);
        check("scaled soil     -> unscaled flag gone",   s.includeUnscaled, false);
    }

    // ---- Read failure: error payload only ----------------------------------
    {
        auto s = measurementPayloadShape(/*ok=*/false, true, true, true, true, true);
        check("read failure    -> error only",           s.includeError, true);
        check("read failure    -> no value",             s.includeValue, false);
        check("read failure    -> no raw",               s.includeRaw, false);
        check("read failure    -> no unscaled flag",     s.includeUnscaled, false);
    }

    std::printf("\n%s (%d failure%s)\n", failures ? "TESTS FAILED" : "ALL TESTS PASSED",
                failures, failures == 1 ? "" : "s");
    return failures ? 1 : 0;
}
