#pragma once
// ===========================================================================
//  GENERATED FILE — DO NOT EDIT BY HAND.
//
//  Produced by scripts/render_camera_board_profile.py from the canonical board
//  catalog in hub/nodegarden/boards/catalog.py, which is the ONE place
//  integrated-camera pin truth is written down.
//
//  hub/tests/test_camera_board_authority.py re-renders this file and fails
//  when the checked-in text differs, so an edit here is reverted by the
//  next test run rather than quietly becoming a second authority.
//
//  These are INTEGRATED signals: factory wiring inside the camera module,
//  between the ESP32 and the image sensor. They are NOT header pins, they
//  are never planner candidates, and no user ever wires them.
//
//  Reference mapping source:
//    framework-arduinoespressif32 3.20017.241212+sha.dcc1105b,
//    libraries/ESP32/examples/Camera/CameraWebServer/camera_pins.h
//    (CAMERA_MODEL_AI_THINKER)
// ===========================================================================

#include <stdint.h>

namespace CameraBoard {

// A signal this module does not wire (the AI-Thinker ties RESET
// internally). Distinct from GPIO0, which is a real pin.
constexpr int8_t PIN_UNUSED = -1;

// esp_camera_config order. d0 is the sensor's least significant data bit
// (Espressif's Y2); d7 is Y9. The Y-numbering is translated once, in the
// catalog, so nothing downstream has to remember the offset.
struct Pins {
    int8_t pwdn;
    int8_t reset;
    int8_t xclk;
    int8_t siod;
    int8_t sioc;
    int8_t d7;
    int8_t d6;
    int8_t d5;
    int8_t d4;
    int8_t d3;
    int8_t d2;
    int8_t d1;
    int8_t d0;
    int8_t vsync;
    int8_t href;
    int8_t pclk;
};

// One board's integrated camera. `supported` false means this board design
// hosts no camera at all — a static design fact, never a runtime state.
struct Profile {
    const char* boardProfileId;
    bool        supported;
    const char* driverFamily;   // nullptr when unsupported
    const char* sensor;         // nullptr when unsupported
    bool        requiresPsram;
    Pins        pins;
    int8_t      flashLedGpio;   // PIN_UNUSED when the board has none
};

constexpr Profile PROFILES[] = {
    {"bp_devkit30", false, nullptr, nullptr, false,
     {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1}, -1},
    {"bp_devkit38", false, nullptr, nullptr, false,
     {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1}, -1},
    {"bp_firebeetle", false, nullptr, nullptr, false,
     {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1}, -1},
    {"bp_esp32cam", true, "esp32_ov2640", "OV2640", true,
     {32, -1, 0, 26, 27, 35, 34, 39, 36, 21, 19, 18, 5, 25, 23, 22}, 4},
};

constexpr unsigned PROFILE_COUNT = sizeof(PROFILES) / sizeof(PROFILES[0]);

}  // namespace CameraBoard
