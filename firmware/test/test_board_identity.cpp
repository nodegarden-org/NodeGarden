// Host unit test for board IDENTITY vs board BEHAVIOUR.
// Run:  g++ -std=c++17 -I test/shim -I include -I src
//           test/test_board_identity.cpp src/core/board_profile.cpp -o /tmp/t && /tmp/t
//
// This compiles the REAL src/core/board_profile.cpp — not a mirror of it — so
// the behaviour under test is the behaviour that ships.
//
// The board a node is flashed with is a declaration, not a measurement: it is
// written to NVS at flash time and reported back to the hub in hardware_info,
// which is the only way the hub can know which carrier board the ESP32 is
// soldered to. Two values must therefore stay separate:
//
//   configuredId() — the exact NVS string, reported to the hub. Must survive
//                    verbatim, including an id this build does not recognise,
//                    because a fallback here would make the hub record a board
//                    the node does not have (BOARD-BUG-005).
//   id()           — the profile driving pins at runtime, which DOES fall back
//                    so I2C stays defined on an unrecognised board.

#include <cstdio>
#include <cstring>

#include "core/board_profile.h"

static int failures = 0;

static void check(const char* name, bool ok) {
    std::printf("%-62s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) failures++;
}

static void checkStr(const char* name, const char* got, const char* want) {
    bool ok = std::strcmp(got, want) == 0;
    std::printf("%-62s %s\n", name, ok ? "OK" : "FAIL");
    if (!ok) {
        std::printf("    got=%s want=%s\n", got, want);
        failures++;
    }
}

int main() {
    // Every profile the hub can flash must round-trip byte for byte. These are
    // the ids seeded in board_profiles; a rename on either side breaks here.
    const char* kFlashableIds[] = {
        "bp_devkit30", "bp_devkit38", "bp_firebeetle", "bp_esp32cam",
    };
    for (const char* flashed : kFlashableIds) {
        BoardProfile::begin(flashed);
        checkStr("flashed id is reported verbatim", BoardProfile::configuredId(), flashed);
        checkStr("flashed id also resolves the runtime profile",
                 BoardProfile::id(), flashed);
    }

    // The identity the hub receives must be the profile it flashed, never the
    // 30-pin DevKit default that every unmatched lookup used to collapse into.
    BoardProfile::begin("bp_firebeetle");
    check("FireBeetle does not report as the DevKit default",
          std::strcmp(BoardProfile::configuredId(), "bp_devkit30") != 0);
    check("FireBeetle keeps its own I2C pins",
          BoardProfile::i2cSda() == 21 && BoardProfile::i2cScl() == 22);

    // ESP32-CAM identity comes from the flash-time declaration alone. The hub
    // used to infer it from a camera_module field the firmware never sends.
    BoardProfile::begin("bp_esp32cam");
    checkStr("ESP32-CAM identity is declared, not sniffed",
             BoardProfile::configuredId(), "bp_esp32cam");
    check("ESP32-CAM uses its own I2C pins",
          BoardProfile::i2cSda() == 14 && BoardProfile::i2cScl() == 15);

    // A board added to the hub after this firmware was built: identity stays
    // honest so the hub can log the mismatch, while pins fall back so the node
    // still boots and can be reflashed.
    BoardProfile::begin("bp_from_a_newer_hub");
    checkStr("unrecognised id is reported, not laundered",
             BoardProfile::configuredId(), "bp_from_a_newer_hub");
    checkStr("unrecognised id still yields a usable runtime profile",
             BoardProfile::id(), "bp_devkit30");

    // Unprovisioned NVS: nothing to declare, and nothing invented.
    BoardProfile::begin("");
    checkStr("empty NVS declaration stays empty", BoardProfile::configuredId(), "");

    std::printf("\n%s (%d failure%s)\n",
                failures ? "TESTS FAILED" : "ALL TESTS PASSED",
                failures, failures == 1 ? "" : "s");
    return failures ? 1 : 0;
}
