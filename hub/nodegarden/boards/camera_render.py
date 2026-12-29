"""Render the firmware's integrated-camera profile table from the catalog.

The firmware needs sixteen GPIO numbers it cannot ask the hub for: they are
required before the camera can be initialised, which happens before the node
has talked to anything. That is the same problem `board_profile.cpp`'s I2C
mirror solves, and it has the same failure mode — a second hand-maintained
copy that silently disagrees.

The I2C mirror is small enough to be written by hand and bound by a test. A
camera bus is sixteen numbers whose only source is one branch of an Espressif
example header, so it is GENERATED instead: this module renders the whole C++
table, `scripts/render_camera_board_profile.py` writes it, and
`hub/tests/test_camera_board_authority.py` fails when the checked-in file no
longer matches what the catalog would produce.

There is therefore exactly one place to edit AI-Thinker camera pin truth —
`nodegarden/boards/catalog.py` — and the firmware cannot drift from it without
a red test.

Regenerate with:  python scripts/render_camera_board_profile.py
"""

from __future__ import annotations

from .catalog import BOARD_PROFILES, CAMERA_PIN_UNUSED, CAMERA_SIGNALS

# Where the generated header is written, relative to the repository root.
FIRMWARE_HEADER = "firmware/src/core/camera_board_profile.h"

GENERATOR = "scripts/render_camera_board_profile.py"


def _pin_initialiser(entry) -> str:
    """The C++ aggregate initialiser for one board's camera pin map."""
    if entry is None:
        return "{" + ", ".join([str(CAMERA_PIN_UNUSED)] * len(CAMERA_SIGNALS)) + "}"
    pins = entry["pin_map"]
    return "{" + ", ".join(str(pins[signal]) for signal in CAMERA_SIGNALS) + "}"


def _cstr(value) -> str:
    if value is None:
        return "nullptr"
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _row(profile) -> str:
    entry = profile.get("camera")
    supported = "true" if entry else "false"
    driver = _cstr(entry["driver_family"]) if entry else "nullptr"
    sensor = _cstr(entry["sensor"]) if entry else "nullptr"
    psram = "true" if (entry and entry["requires_psram"]) else "false"
    led = entry["flash_led_gpio"] if entry else None
    led_gpio = CAMERA_PIN_UNUSED if led is None else led
    return (
        f'    {{{_cstr(profile["board_profile_id"])}, {supported}, {driver}, '
        f"{sensor}, {psram},\n"
        f"     {_pin_initialiser(entry)}, {led_gpio}}},"
    )


def render() -> str:
    """The complete generated firmware header."""
    sources = sorted(
        {
            profile["camera"]["source"]
            for profile in BOARD_PROFILES
            if profile.get("camera")
        }
    )

    lines = [
        "#pragma once",
        "// ===========================================================================",
        "//  GENERATED FILE — DO NOT EDIT BY HAND.",
        "//",
        f"//  Produced by {GENERATOR} from the canonical board",
        "//  catalog in hub/nodegarden/boards/catalog.py, which is the ONE place",
        "//  integrated-camera pin truth is written down.",
        "//",
        "//  hub/tests/test_camera_board_authority.py re-renders this file and fails",
        "//  when the checked-in text differs, so an edit here is reverted by the",
        "//  next test run rather than quietly becoming a second authority.",
        "//",
        "//  These are INTEGRATED signals: factory wiring inside the camera module,",
        "//  between the ESP32 and the image sensor. They are NOT header pins, they",
        "//  are never planner candidates, and no user ever wires them.",
        "//",
        "//  Reference mapping source:",
    ]
    for source in sources:
        for chunk in _wrap(source, width=72):
            lines.append(f"//    {chunk}")
    lines += [
        "// ===========================================================================",
        "",
        "#include <stdint.h>",
        "",
        "namespace CameraBoard {",
        "",
        "// A signal this module does not wire (the AI-Thinker ties RESET",
        "// internally). Distinct from GPIO0, which is a real pin.",
        f"constexpr int8_t PIN_UNUSED = {CAMERA_PIN_UNUSED};",
        "",
        "// esp_camera_config order. d0 is the sensor's least significant data bit",
        "// (Espressif's Y2); d7 is Y9. The Y-numbering is translated once, in the",
        "// catalog, so nothing downstream has to remember the offset.",
        "struct Pins {",
    ]
    lines += [f"    int8_t {signal};" for signal in CAMERA_SIGNALS]
    lines += [
        "};",
        "",
        "// One board's integrated camera. `supported` false means this board design",
        "// hosts no camera at all — a static design fact, never a runtime state.",
        "struct Profile {",
        "    const char* boardProfileId;",
        "    bool        supported;",
        "    const char* driverFamily;   // nullptr when unsupported",
        "    const char* sensor;         // nullptr when unsupported",
        "    bool        requiresPsram;",
        "    Pins        pins;",
        "    int8_t      flashLedGpio;   // PIN_UNUSED when the board has none",
        "};",
        "",
        "constexpr Profile PROFILES[] = {",
    ]
    lines += [_row(profile) for profile in BOARD_PROFILES]
    lines += [
        "};",
        "",
        "constexpr unsigned PROFILE_COUNT = sizeof(PROFILES) / sizeof(PROFILES[0]);",
        "",
        "}  // namespace CameraBoard",
        "",
    ]
    return "\n".join(lines)


def _wrap(text: str, *, width: int):
    words = text.split()
    line: list[str] = []
    for word in words:
        if line and len(" ".join([*line, word])) > width:
            yield " ".join(line)
            line = [word]
        else:
            line.append(word)
    if line:
        yield " ".join(line)
