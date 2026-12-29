"""Canonical board reference data — the single authority for pin truth.

Every pin fact NodeGarden acts on originates here. Documentation tables, test
fixtures and the firmware mirror are all bound back to this file rather than
restating it, because the previous arrangement (prose in one doc, a pin_map in
the seed, a hand-copied fixture in the tests, a PROFILES[] in the firmware)
disagreed with itself in four places at once.

A profile describes ONE concrete reference layout, not "any board with this
many pins". Clones exist and their silkscreens vary; the guide's answer to
that is "your board may look slightly different — match the printed labels",
which only works if the profile commits to a specific reference.

Sources, per the truth hierarchy (manufacturer > Espressif > bench > repo):

  bp_devkit30   DOIT ESP32 DEVKIT V1, 30-pin. Header set cross-checked
                against the published DOIT V1 pinout; GPIO0 and the SPI-flash
                pins are not broken out on this variant.
  bp_devkit38   Espressif ESP32-DevKitC V4. Header tables J2/J3 from the
                Espressif esp-dev-kits user guide — this variant DOES break
                out GPIO0 and all six SPI-flash pins.
  bp_firebeetle DFRobot FireBeetle 2 ESP32-E (DFR0654). Pin table from the
                DFRobot wiki (wiki.dfrobot.com/dfr0654). Note it exposes 20
                GPIOs and does NOT bring out GPIO5/16/17/27/32/33.
  bp_esp32cam   AI-Thinker ESP32-CAM. Header set and the camera/PSRAM/SD pin
                sharing from the module's published pin notes.

  ADC channel assignments throughout: ESP32 datasheet/TRM. ADC1 is
  GPIO32-39, ADC2 is GPIO0/2/4/12-15/25-27. DFRobot's per-pin ADC column
  agrees channel-for-channel, which is a useful independent check.
"""

from __future__ import annotations

from .model import (
    CONDITIONAL,
    HARD,
    PRO_WARNING,
    STANDARD_EXCLUSION,
    restriction,
)

# Which compiled artifacts the chip needs in order to boot at all — a separate
# fact from the runtime hardware a profile describes. Stated per profile below
# rather than defaulted: a profile whose target has never been stated must fail
# the flash path loudly rather than inherit 'esp32' and brick a board from a
# different MCU family. See migration 007.
FIRMWARE_TARGET_ESP32 = "esp32"


# ── Reusable restrictions ──────────────────────────────────────

# GPIO6-11 wire the SPI flash the ESP32 is executing from. Not "discouraged" —
# touching them halts the chip.
SPI_FLASH = restriction(
    "spi_flash", HARD,
    "Wired to the SPI flash the chip executes from; using it halts the node",
)

# GPIO12 (MTDI) is sampled at reset to pick the flash voltage. A sensor
# holding it high at power-on can leave the board unable to boot at all, which
# is why it is excluded rather than merely flagged.
STRAPPING_MTDI = restriction(
    "strapping_pin", STANDARD_EXCLUSION,
    "Sampled at reset to select flash voltage; an attached sensor can stop "
    "the board booting",
)

# GPIO0 selects download mode at reset and usually carries the BOOT button.
STRAPPING_BOOT = restriction(
    "strapping_pin", STANDARD_EXCLUSION,
    "Selects download mode at reset; holding it low prevents normal boot",
)

UART0_CONSOLE = restriction(
    "uart0_console", STANDARD_EXCLUSION,
    "UART0 — the USB serial console used for flashing and logs",
)


def i2c_bus_pin(signal):
    return restriction(
        "i2c_bus", STANDARD_EXCLUSION,
        f"Reserved for the board's shared I2C bus ({signal})",
    )


def microsd_shared(signal):
    return restriction(
        "microsd_shared", CONDITIONAL,
        f"Shared with the on-board microSD slot ({signal})",
        condition={"fact": "has_microsd", "equals": True},
    )


def camera_bus(signal):
    return restriction(
        "camera_bus", HARD,
        f"Wired to the camera module ({signal})",
        condition=None,
    )


# ── Pin construction ───────────────────────────────────────────

def pin(gpio, label, *, adc=None, adc_channel=None, analog_in=None,
        digital_in=True, digital_out=True, internal_pull=None,
        strapping=False, restrictions=(), note=None):
    """One physically exposed header pin.

    analog_in defaults to "the silicon has an ADC channel here". It is a
    PHYSICAL fact and stays true for ADC2 pins even though Standard Mode will
    not offer them — that distinction is the whole point of the model.

    internal_pull says whether the pad has internal pull resistors at all. On
    the ESP32 that tracks the output driver exactly — GPIO34-39 have neither —
    so it defaults to digital_out rather than being restated per pin. It is a
    separate fact because a passive dry contact is unreadable without it, and
    "can this pin drive a line" is not the question that answers.
    """
    return {
        "gpio": gpio,
        "label": label,
        "adc": adc,
        "adc_channel": adc_channel,
        "analog_in": bool(adc) if analog_in is None else analog_in,
        "digital_in": digital_in,
        "digital_out": digital_out,
        "internal_pull": digital_out if internal_pull is None else internal_pull,
        "strapping": strapping,
        "note": note,
        "restrictions": list(restrictions),
    }


def input_only(gpio, label, *, adc, adc_channel, note=None, restrictions=()):
    """GPIO34-39: ADC-capable inputs with no output driver and no pulls."""
    return pin(gpio, label, adc=adc, adc_channel=adc_channel,
               digital_in=True, digital_out=False, internal_pull=False,
               note=note, restrictions=restrictions)


# ── Integrated camera hardware ─────────────────────────────────
#
# A board's INTEGRATED CAMERA BUS is not the same kind of fact as its exposed
# header pins, and conflating the two is how a camera signal ends up offered
# to a user as a free GPIO. Two rules keep them apart:
#
#   EXPOSED GPIO           a pin on the header. Lives in ``pins``. The planner
#                          may allocate it, the API ships it, React draws it.
#   INTEGRATED CAMERA BUS  factory wiring between the ESP32 and the sensor,
#                          inside the module. Lives HERE, and nowhere else.
#
# The camera bus is therefore deliberately absent from ``pins``,
# ``preferred_resources`` and the seeded ``board_profiles`` row: nothing
# downstream of this file may allocate, display or edit these numbers. The one
# legitimate consumer is the firmware, which reaches them through the
# generated header (scripts/render_camera_board_profile.py) rather than by
# restating them.
#
# Where a camera signal happens to ALSO surface on the header — GPIO0/XCLK on
# the AI-Thinker — the exposed pin carries its own HARD ``camera_bus``
# restriction above. That is the pin being unavailable, which is a different
# statement from the bus mapping below, and both must be true.

CAMERA_DRIVER_ESP32_OV2640 = "esp32_ov2640"

# The signals an esp32-camera parallel DVP sensor needs, in the order the
# generated firmware structure lays them out. ``reset`` is genuinely optional
# on some modules (the AI-Thinker ties it internally) and is expressed as
# CAMERA_PIN_UNUSED rather than by omission, so a missing signal and a signal
# nobody has established stay distinguishable.
CAMERA_PIN_UNUSED = -1

CAMERA_SIGNALS = (
    "pwdn", "reset", "xclk", "siod", "sioc",
    "d7", "d6", "d5", "d4", "d3", "d2", "d1", "d0",
    "vsync", "href", "pclk",
)


def camera(*, driver_family, sensor, requires_psram, pin_map,
           flash_led_gpio=None, source):
    """One board's integrated camera bus.

    ``source`` is not decoration: these sixteen numbers cannot be read off a
    silkscreen or measured from the hub, so the file they were established
    from is the only thing that makes them auditable later.
    """
    missing = [signal for signal in CAMERA_SIGNALS if signal not in pin_map]
    if missing:
        raise ValueError(f"camera pin_map is missing signals: {missing}")
    unknown = [signal for signal in pin_map if signal not in CAMERA_SIGNALS]
    if unknown:
        raise ValueError(f"camera pin_map has unknown signals: {unknown}")
    return {
        "driver_family": driver_family,
        "sensor": sensor,
        "requires_psram": requires_psram,
        "pin_map": {signal: pin_map[signal] for signal in CAMERA_SIGNALS},
        "flash_led_gpio": flash_led_gpio,
        "source": source,
    }


# AI-Thinker ESP32-CAM camera bus.
#
# SOURCE, verbatim from the pinned toolchain rather than from memory or from a
# web page: the CAMERA_MODEL_AI_THINKER branch of
#
#   framework-arduinoespressif32 3.20017.241212+sha.dcc1105b
#   libraries/ESP32/examples/Camera/CameraWebServer/camera_pins.h
#
# which is the mapping Espressif ships with the exact Arduino core this
# firmware links against. Espressif's Y2..Y9 naming is the sensor's D0..D7 in
# esp_camera_config order (Y2 is the least significant bit), so Y9 -> d7 and
# Y2 -> d0; the translation is done once, here.
#
# Copying it into NodeGarden makes THIS the authority. The example file is a
# provenance record, not a runtime dependency — nothing in the firmware or the
# hub reads it again.
_ESP32CAM_CAMERA = camera(
    driver_family=CAMERA_DRIVER_ESP32_OV2640,
    sensor="OV2640",
    # Closed-Alpha policy, not a silicon fact: the reference camera is only
    # supported with PSRAM, and a module without it must fail honestly rather
    # than fall back to a resolution nobody qualified.
    requires_psram=True,
    pin_map={
        "pwdn": 32,
        "reset": CAMERA_PIN_UNUSED,   # tied internally on this module
        "xclk": 0,
        "siod": 26,
        "sioc": 27,
        "d7": 35,   # Y9
        "d6": 34,   # Y8
        "d5": 39,   # Y7
        "d4": 36,   # Y6
        "d3": 21,   # Y5
        "d2": 19,   # Y4
        "d1": 18,   # Y3
        "d0": 5,    # Y2
        "vsync": 25,
        "href": 23,
        "pclk": 22,
    },
    # GPIO4, the bright white flash LED. Exposed on the header too, which is
    # why the header pin carries its own note; the camera does not drive it in
    # Alpha and it is recorded so a later feature does not have to guess.
    flash_led_gpio=4,
    source=(
        "framework-arduinoespressif32 3.20017.241212+sha.dcc1105b, "
        "libraries/ESP32/examples/Camera/CameraWebServer/camera_pins.h "
        "(CAMERA_MODEL_AI_THINKER)"
    ),
)


# ── Standard-planning eligibility ──────────────────────────────
#
# Whether the Standard WiringPlanner may plan for this board at all. A board
# fact, deliberately: the alternative is `if board_profile_id == "bp_esp32cam"`
# somewhere inside the planner, which is a board decision written down in the
# wrong file and invisible to anyone reading the profile.

def standard_planning(enabled, reason=None, note=None):
    if not enabled and not reason:
        raise ValueError("a board excluded from Standard planning needs a reason")
    return {"enabled": enabled, "reason": reason, "note": note}


PLANNABLE = standard_planning(True)


def as_map(pins):
    return {str(entry["gpio"]): entry for entry in pins}


# GPIO36/39 are SENSOR_VP/SENSOR_VN. Espressif's documented behaviour: when
# any RTC peripheral (SAR ADC1/ADC2/AMP) powers on, both inputs are pulled low
# for ~80 ns. ESP-IDF's workaround is adc_power_acquire(), which costs ~1 mA
# permanently. That is a real reason to prefer other ADC1 pins for a slow
# analog probe — it is NOT a reason to call the pins unusable, so they stay
# available and simply rank last.
SENSOR_VP_VN_NOTE = (
    "SENSOR_VP/VN: briefly pulled low when RTC/ADC peripherals power on "
    "(~80 ns). Fine for slow probes, but prefer D34/D35 when free."
)


# ── ESP32 DevKit, 30-pin (DOIT ESP32 DEVKIT V1) ────────────────
#
# 25 GPIOs across two 15-pin headers. GPIO0 and GPIO6-11 are NOT broken out on
# this variant — the single most important difference from the 38-pin board,
# and the reason the two profiles can no longer share one pin map.

_DEVKIT30_PINS = [
    pin(1,  "TX0", restrictions=[UART0_CONSOLE]),
    pin(2,  "D2",  adc="adc2", adc_channel="ADC2_CH2", strapping=True,
        note="Drives the on-board blue LED on most DOIT V1 boards"),
    pin(3,  "RX0", restrictions=[UART0_CONSOLE]),
    pin(4,  "D4",  adc="adc2", adc_channel="ADC2_CH0"),
    pin(5,  "D5",  strapping=True),
    pin(12, "D12", adc="adc2", adc_channel="ADC2_CH5", strapping=True,
        restrictions=[STRAPPING_MTDI]),
    pin(13, "D13", adc="adc2", adc_channel="ADC2_CH4"),
    pin(14, "D14", adc="adc2", adc_channel="ADC2_CH6"),
    pin(15, "D15", adc="adc2", adc_channel="ADC2_CH3", strapping=True),
    pin(16, "RX2"),
    pin(17, "TX2"),
    pin(18, "D18"),
    pin(19, "D19"),
    pin(21, "D21", restrictions=[i2c_bus_pin("SDA")]),
    pin(22, "D22", restrictions=[i2c_bus_pin("SCL")]),
    pin(23, "D23"),
    pin(25, "D25", adc="adc2", adc_channel="ADC2_CH8"),
    pin(26, "D26", adc="adc2", adc_channel="ADC2_CH9"),
    pin(27, "D27", adc="adc2", adc_channel="ADC2_CH7"),
    pin(32, "D32", adc="adc1", adc_channel="ADC1_CH4"),
    pin(33, "D33", adc="adc1", adc_channel="ADC1_CH5"),
    input_only(34, "D34", adc="adc1", adc_channel="ADC1_CH6"),
    input_only(35, "D35", adc="adc1", adc_channel="ADC1_CH7"),
    input_only(36, "VP",  adc="adc1", adc_channel="ADC1_CH0",
               note=SENSOR_VP_VN_NOTE),
    input_only(39, "VN",  adc="adc1", adc_channel="ADC1_CH3",
               note=SENSOR_VP_VN_NOTE),
]

_DEVKIT30_RAILS = [
    {"rail": "3v3", "labels": ["3V3"], "nominal_v": 3.3, "pin_count": 1},
    {"rail": "5v", "labels": ["VIN"], "nominal_v": 5.0, "pin_count": 1,
     "note": "USB input rail; some DOIT V1 clones silkscreen this as 5V"},
    {"rail": "gnd", "labels": ["GND"], "nominal_v": 0.0, "pin_count": 2,
     "note": "One per header; electrically identical, use whichever is nearer"},
]

# Ordered by how willingly Standard Mode should spend the resource.
#   D34/D35 first  — dedicated ADC1 inputs, nothing else wants them.
#   D32/D33 next   — ADC1 too, but output-capable, so worth keeping free
#                    for anything that needs to drive a pin.
#   VP/VN last     — ADC1, but see SENSOR_VP_VN_NOTE.
_DEVKIT_PREFERRED = {
    "analog": [34, 35, 32, 33, 36, 39],
    "onewire": [4],
    "digital": [13, 14, 15],
}


# ── ESP32 DevKit, 38-pin (Espressif ESP32-DevKitC V4) ──────────
#
# Everything the 30-pin exposes, PLUS GPIO0 and all six SPI-flash pins. The
# flash pins are the reason "physically exposed" and "usable" had to become
# separate facts: they are right there on the header and they are lethal.
#
# Note the label collision that makes printed labels load-bearing: "D2" on
# this board is GPIO9 (SD_DATA2), while GPIO2 is printed "IO2".

_DEVKIT38_PINS = [
    pin(0,  "IO0", adc="adc2", adc_channel="ADC2_CH1", strapping=True,
        restrictions=[STRAPPING_BOOT]),
    pin(1,  "TX0", restrictions=[UART0_CONSOLE]),
    pin(2,  "IO2", adc="adc2", adc_channel="ADC2_CH2", strapping=True),
    pin(3,  "RX0", restrictions=[UART0_CONSOLE]),
    pin(4,  "IO4", adc="adc2", adc_channel="ADC2_CH0"),
    pin(5,  "IO5", strapping=True),
    pin(6,  "CLK", restrictions=[SPI_FLASH]),
    pin(7,  "D0",  restrictions=[SPI_FLASH]),
    pin(8,  "D1",  restrictions=[SPI_FLASH]),
    pin(9,  "D2",  restrictions=[SPI_FLASH]),
    pin(10, "D3",  restrictions=[SPI_FLASH]),
    pin(11, "CMD", restrictions=[SPI_FLASH]),
    pin(12, "IO12", adc="adc2", adc_channel="ADC2_CH5", strapping=True,
        restrictions=[STRAPPING_MTDI]),
    pin(13, "IO13", adc="adc2", adc_channel="ADC2_CH4"),
    pin(14, "IO14", adc="adc2", adc_channel="ADC2_CH6"),
    pin(15, "IO15", adc="adc2", adc_channel="ADC2_CH3", strapping=True),
    pin(16, "IO16"),
    pin(17, "IO17"),
    pin(18, "IO18"),
    pin(19, "IO19"),
    pin(21, "IO21", restrictions=[i2c_bus_pin("SDA")]),
    pin(22, "IO22", restrictions=[i2c_bus_pin("SCL")]),
    pin(23, "IO23"),
    pin(25, "IO25", adc="adc2", adc_channel="ADC2_CH8"),
    pin(26, "IO26", adc="adc2", adc_channel="ADC2_CH9"),
    pin(27, "IO27", adc="adc2", adc_channel="ADC2_CH7"),
    pin(32, "IO32", adc="adc1", adc_channel="ADC1_CH4"),
    pin(33, "IO33", adc="adc1", adc_channel="ADC1_CH5"),
    input_only(34, "IO34", adc="adc1", adc_channel="ADC1_CH6"),
    input_only(35, "IO35", adc="adc1", adc_channel="ADC1_CH7"),
    input_only(36, "VP",   adc="adc1", adc_channel="ADC1_CH0",
               note=SENSOR_VP_VN_NOTE),
    input_only(39, "VN",   adc="adc1", adc_channel="ADC1_CH3",
               note=SENSOR_VP_VN_NOTE),
]

_DEVKIT38_RAILS = [
    {"rail": "3v3", "labels": ["3V3"], "nominal_v": 3.3, "pin_count": 1},
    {"rail": "5v", "labels": ["5V"], "nominal_v": 5.0, "pin_count": 1},
    {"rail": "gnd", "labels": ["GND"], "nominal_v": 0.0, "pin_count": 3,
     "note": "Electrically identical; use whichever is nearer"},
]


# ── DFRobot FireBeetle 2 ESP32-E (DFR0654) ─────────────────────
#
# 20 GPIOs. Materially different from a DevKit and previously modelled as if
# it were one: the board does NOT bring out GPIO32 or GPIO33, so the old
# profile offered two pins that do not exist on the header — and the old
# standard pinout wired EC to one of them.
#
# Dual silkscreen throughout ("34/A2"); the A-label is what a user reads.

_FIREBEETLE_PINS = [
    pin(0,  "D5",  adc="adc2", adc_channel="ADC2_CH1", strapping=True,
        restrictions=[STRAPPING_BOOT]),
    pin(1,  "TXD", restrictions=[UART0_CONSOLE]),
    pin(2,  "D9",  adc="adc2", adc_channel="ADC2_CH2", strapping=True,
        note="Drives the on-board LED"),
    pin(3,  "RXD", restrictions=[UART0_CONSOLE]),
    pin(4,  "D12", adc="adc2", adc_channel="ADC2_CH0"),
    pin(12, "D13", adc="adc2", adc_channel="ADC2_CH5", strapping=True,
        restrictions=[STRAPPING_MTDI]),
    pin(13, "D7",  adc="adc2", adc_channel="ADC2_CH4"),
    pin(14, "D6",  adc="adc2", adc_channel="ADC2_CH6"),
    pin(15, "A4",  adc="adc2", adc_channel="ADC2_CH3", strapping=True,
        note="Printed as an analog pin, but it is an ADC2 channel — unusable "
             "for analog while Wi-Fi is on. A0-A3 are the ADC1 pins."),
    pin(18, "SCK"),
    pin(19, "MISO"),
    pin(21, "SDA", restrictions=[i2c_bus_pin("SDA")]),
    pin(22, "SCL", restrictions=[i2c_bus_pin("SCL")]),
    pin(23, "MOSI"),
    pin(25, "D2",  adc="adc2", adc_channel="ADC2_CH8", note="DAC_1"),
    pin(26, "D3",  adc="adc2", adc_channel="ADC2_CH9", note="DAC_2"),
    input_only(34, "A2", adc="adc1", adc_channel="ADC1_CH6"),
    input_only(35, "A3", adc="adc1", adc_channel="ADC1_CH7"),
    input_only(36, "A0", adc="adc1", adc_channel="ADC1_CH0",
               note=SENSOR_VP_VN_NOTE),
    input_only(39, "A1", adc="adc1", adc_channel="ADC1_CH3",
               note=SENSOR_VP_VN_NOTE),
]

_FIREBEETLE_RAILS = [
    {"rail": "3v3", "labels": ["3V3"], "nominal_v": 3.3, "pin_count": 1},
    {"rail": "5v", "labels": ["VCC"], "nominal_v": 4.7, "pin_count": 1,
     "note": "DFRobot documents ~4.7 V here on USB power, not a regulated 5 V"},
    {"rail": "gnd", "labels": ["GND"], "nominal_v": 0.0, "pin_count": 2},
]

# Only four ADC1 pins exist on this board, all input-only. A2/A3 first for the
# same reason D34/D35 lead on the DevKit; A0/A1 are SENSOR_VP/VN.
_FIREBEETLE_PREFERRED = {
    "analog": [34, 35, 36, 39],
    "onewire": [4],
    "digital": [13, 14, 25, 26],
}


# ── AI-Thinker ESP32-CAM ───────────────────────────────────────
#
# Ten header GPIOs, and almost every one of them is already spoken for. This
# profile exists to be honest about that rather than to be plannable: see the
# ESP32-CAM section of the board docs. It is NOT Standard-planner qualified
# for Alpha, which is why its preferred resource lists are empty.
#
# The old profile listed GPIO16 as a free digital pin. On this module GPIO16
# is the PSRAM chip select — the memory the camera needs for anything above a
# postage stamp.

_ESP32CAM_PINS = [
    pin(0,  "IO0", adc="adc2", adc_channel="ADC2_CH1", strapping=True,
        restrictions=[camera_bus("XCLK"), STRAPPING_BOOT]),
    pin(1,  "U0T", restrictions=[UART0_CONSOLE]),
    pin(3,  "U0R", restrictions=[UART0_CONSOLE]),
    pin(2,  "IO2", adc="adc2", adc_channel="ADC2_CH2", strapping=True,
        restrictions=[microsd_shared("HS_DATA0")]),
    pin(4,  "IO4", adc="adc2", adc_channel="ADC2_CH0",
        note="Also drives the bright white flash LED",
        restrictions=[microsd_shared("HS_DATA1")]),
    pin(12, "IO12", adc="adc2", adc_channel="ADC2_CH5", strapping=True,
        restrictions=[STRAPPING_MTDI, microsd_shared("HS_DATA2")]),
    pin(13, "IO13", adc="adc2", adc_channel="ADC2_CH4",
        restrictions=[microsd_shared("HS_DATA3")]),
    pin(14, "IO14", adc="adc2", adc_channel="ADC2_CH6",
        restrictions=[i2c_bus_pin("SDA"), microsd_shared("HS_CLK")]),
    pin(15, "IO15", adc="adc2", adc_channel="ADC2_CH3", strapping=True,
        restrictions=[i2c_bus_pin("SCL"), microsd_shared("HS_CMD")]),
    pin(16, "IO16",
        note="PSRAM chip select on modules fitted with PSRAM",
        restrictions=[restriction(
            "psram", CONDITIONAL,
            "Wired to the PSRAM chip select; the camera needs that memory",
            condition={"fact": "has_psram", "equals": True},
        )]),
]

_ESP32CAM_RAILS = [
    {"rail": "3v3", "labels": ["3V3"], "nominal_v": 3.3, "pin_count": 1},
    {"rail": "5v", "labels": ["5V"], "nominal_v": 5.0, "pin_count": 1,
     "note": "Recommended supply; the on-board regulator feeds the module"},
    {"rail": "gnd", "labels": ["GND"], "nominal_v": 0.0, "pin_count": 3},
]

_ESP32CAM_PREFERRED = {"analog": [], "onewire": [], "digital": []}


# ── Profiles ───────────────────────────────────────────────────

BOARD_PROFILES = [
    {
        "board_profile_id": "bp_devkit30",
        "firmware_target": FIRMWARE_TARGET_ESP32,
        "profile_key": "esp32_devkit_30pin",
        "display_name": "ESP32 DevKit 30-pin",
        "reference_layout": "DOIT ESP32 DEVKIT V1 (30-pin)",
        "pins": _DEVKIT30_PINS,
        "i2c_sda_pin": 21,
        "i2c_scl_pin": 22,
        "power_rails": _DEVKIT30_RAILS,
        "preferred_resources": _DEVKIT_PREFERRED,
        "standard_planning": PLANNABLE,
        "power_defaults": {
            "battery_adc_pin": None,
            "battery_voltage_divider": None,
            "usb_detect_pin": None,
        },
        "deep_sleep_current_ua": 10,
        "has_camera": 0,
        "camera": None,
    },
    {
        "board_profile_id": "bp_devkit38",
        "firmware_target": FIRMWARE_TARGET_ESP32,
        "profile_key": "esp32_devkit_38pin",
        "display_name": "ESP32 DevKit 38-pin",
        "reference_layout": "Espressif ESP32-DevKitC V4 (38-pin)",
        "pins": _DEVKIT38_PINS,
        "i2c_sda_pin": 21,
        "i2c_scl_pin": 22,
        "power_rails": _DEVKIT38_RAILS,
        "preferred_resources": _DEVKIT_PREFERRED,
        "standard_planning": PLANNABLE,
        "power_defaults": {
            "battery_adc_pin": None,
            "battery_voltage_divider": None,
            "usb_detect_pin": None,
        },
        "deep_sleep_current_ua": 10,
        "has_camera": 0,
        "camera": None,
    },
    {
        "board_profile_id": "bp_firebeetle",
        "firmware_target": FIRMWARE_TARGET_ESP32,
        "profile_key": "dfrobot_firebeetle2_esp32e",
        "display_name": "DFRobot FireBeetle 2 ESP32-E",
        "reference_layout": "DFRobot FireBeetle 2 ESP32-E (DFR0654)",
        "pins": _FIREBEETLE_PINS,
        "i2c_sda_pin": 21,
        "i2c_scl_pin": 22,
        "power_rails": _FIREBEETLE_RAILS,
        "preferred_resources": _FIREBEETLE_PREFERRED,
        "standard_planning": PLANNABLE,
        # The on-board battery divider pin/ratio is unresolved: repository
        # sources disagree (GPIO36 vs GPIO34) and DFRobot's pin table does not
        # state it. Left null rather than guessed — Battery is post-Alpha and
        # a wrong divider silently reports the wrong charge level.
        "power_defaults": {
            "battery_adc_pin": None,
            "battery_voltage_divider": None,
            "usb_detect_pin": None,
        },
        "deep_sleep_current_ua": 10,
        "has_camera": 0,
        "camera": None,
    },
    {
        "board_profile_id": "bp_esp32cam",
        "firmware_target": FIRMWARE_TARGET_ESP32,
        "profile_key": "esp32_cam_aithinker",
        "display_name": "ESP32-CAM AI-Thinker",
        "reference_layout": "AI-Thinker ESP32-CAM",
        "pins": _ESP32CAM_PINS,
        "i2c_sda_pin": 14,
        "i2c_scl_pin": 15,
        "power_rails": _ESP32CAM_RAILS,
        "preferred_resources": _ESP32CAM_PREFERRED,
        # Ten header GPIOs, and the camera, the SD slot, the console and the
        # strapping pins have claims on almost all of them. There is no honest
        # Standard sensor plan to produce here, and producing one anyway would
        # mean handing out a pin the camera needs.
        "standard_planning": standard_planning(
            False,
            reason="board_resources_reserved",
            note=(
                "The camera bus, microSD slot and console occupy nearly every "
                "exposed GPIO. NodeGarden does not plan sensors on this board "
                "in Standard Mode."
            ),
        ),
        "power_defaults": {
            "battery_adc_pin": None,
            "battery_voltage_divider": None,
            "usb_detect_pin": None,
        },
        "deep_sleep_current_ua": None,
        "has_camera": 1,
        # Static design capability: this board CAN host the reference camera.
        # It says nothing about whether a sensor is fitted or initialises —
        # that is runtime truth the node reports, and the two must not be
        # collapsed into one boolean.
        "camera": _ESP32CAM_CAMERA,
    },
]


def profile(board_profile_id):
    for entry in BOARD_PROFILES:
        if entry["board_profile_id"] == board_profile_id:
            return entry
    raise KeyError(board_profile_id)


def pin_map(board_profile_id):
    return as_map(profile(board_profile_id)["pins"])


def camera_profile(board_profile_id):
    """This board's integrated camera bus, or None if it hosts no camera."""
    return profile(board_profile_id).get("camera")


def camera_bus_gpios(board_profile_id):
    """Every GPIO the integrated camera bus occupies, flash LED excluded.

    CAMERA_PIN_UNUSED entries are not pins and are dropped. Used by the
    authority tests to prove these numbers never reach the planner.
    """
    entry = camera_profile(board_profile_id)
    if entry is None:
        return set()
    return {
        gpio for gpio in entry["pin_map"].values()
        if gpio != CAMERA_PIN_UNUSED
    }
