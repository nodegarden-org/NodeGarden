"""The Alpha sensor recipe catalog — canonical product/hardware truth.

Every hardware fact NodeGarden acts on for sensors originates here: what a
measurement can be implemented with, what the module's terminals are called,
what supply it needs, what external parts it requires, what NodeGarden can and
cannot detect, and what the user has to do before a reading means anything.

Read model.py first for the semantics. The short version:

  - A recipe is a COMPATIBILITY CLASS, not a product. Clones and no-name
    boards are inside the class; the manufacturer entries under
    ``reference_hardware`` are the evidence NodeGarden qualified against.
  - SUPPORT LEVEL, QUALIFICATION and DETECTION are three separate facts.
  - Usage constraints belong to one recipe; compatibility constraints are
    relationships between recipes.

What is deliberately NOT here
-----------------------------
No GPIO numbers. A recipe states the resource class it needs (an ADC input, a
digital input with a pull-up, the shared I2C bus) and the future WiringPlanner
matches that against BoardProfile. A recipe that named a pin would be board
truth wearing a sensor's name, which is the layering the BoardProfile pass
just finished removing.

No measurement ranges that were never qualified. See the budget EC recipe: the
honest value for an unqualified range is None with the qualification state
saying so, not a plausible-looking span nobody measured.
"""

from __future__ import annotations

from .interpretation import interpretation_for
from .model import (
    ADC_INPUT,
    ANALOG,
    AUTO_DETECTED,
    BIND_ADC_INPUT,
    BIND_DIGITAL_INPUT,
    BIND_GROUND,
    BIND_I2C_SCL,
    BIND_I2C_SDA,
    BIND_MODULE_LOCAL,
    BIND_NOT_CONNECTED,
    BIND_ONEWIRE_DATA,
    BIND_SUPPLY,
    BLOCKED,
    BUS_CLOCK,
    BUS_DATA,
    BUS_PRESENCE,
    CUSTOM,
    DETECTED_ONLY,
    DIGITAL,
    DIGITAL_INPUT,
    DOCUMENTED_EXAMPLE,
    EXACT_REFERENCE,
    EXCLUSIVE,
    GROUND,
    GROUND_TERMINAL,
    I2C,
    I2C_BUS,
    IDENTIFIED,
    NOT_APPLICABLE,
    ONEWIRE,
    ONEWIRE_BUS,
    PENDING_REFERENCE_QUALIFICATION,
    POWER,
    PRO,
    QUALIFIED,
    RAIL_3V3,
    SHARED,
    SIGNAL,
    STANDARD,
    SUPPLY,
    UNDETECTABLE,
    UNUSED,
    ADDRESS_SELECT,
    VERIFIED_REFERENCE,
    VISUAL_MATCH,
    compatibility_constraint,
    config_defaults,
    external_part,
    identification,
    part_net,
    part_terminal,
    provided,
    reference_hardware,
    resource,
    terminal,
    usage_constraint,
)

# ── Compatibility categories ───────────────────────────────────
#
# A tag names what a recipe DOES to the water, not what it measures. Any
# recipe that drives an excitation signal into the solution carries this one,
# and therefore inherits the pH conflict without being named anywhere.
CONDUCTIVITY_EXCITATION = "conductivity_excitation"
HIGH_IMPEDANCE_POTENTIOMETRIC = "high_impedance_potentiometric"

# The one real Alpha compatibility constraint. An EC probe works by pushing an
# AC excitation current through the solution; a pH electrode is a
# high-impedance voltage source in that same solution. On a shared ground with
# both probes in one reservoir, the excitation couples into the pH signal and
# the pH reading moves with the EC drive rather than with the water. Isolation
# hardware solves it; NodeGarden has none, so Standard Mode does not plan the
# combination and says why.
_PH_EC_CONFLICT = compatibility_constraint(
    CONDUCTIVITY_EXCITATION,
    BLOCKED,
    "shared_water_interference",
    note=(
        "Conductivity excitation couples into a high-impedance pH electrode "
        "sharing the same solution and ground. NodeGarden has no isolation "
        "hardware, so Standard Mode does not plan both on one node."
    ),
)

# Supply and ground are needed by every powered module and say the same thing
# every time. Named once so a rail change is one edit, not nine.
_SUPPLY_3V3 = resource(SUPPLY, sharing=SHARED, rail=RAIL_3V3)
_GROUND = resource(GROUND, sharing=SHARED)


def recipe(
    *,
    recipe_id,
    recipe_version,
    display_name,
    beginner_label,
    support_level,
    device_type,
    provides,
    compatibility_class_name,
    interface,
    supply_rail,
    terminals=(),
    external_parts=(),
    identification_hints=None,
    resource_requirements=(),
    device_config_defaults=None,
    i2c_addresses=(),
    detection,
    detection_reported,
    detection_note=None,
    reference_hardware_list=(),
    qualification,
    measurement_range=None,
    range_qualification=NOT_APPLICABLE,
    usage_constraints=(),
    compatibility_tags=(),
    compatibility_constraints=(),
    match_methods,
    notes=None,
):
    """Build one recipe. Field order here is the field order everywhere."""
    return {
        # identity
        "recipe_id": recipe_id,
        "recipe_version": recipe_version,
        "display_name": display_name,
        "beginner_label": beginner_label,
        "support_level": support_level,
        # mapping
        "device_type": device_type,
        "provides": list(provides),
        # physical
        "compatibility_class_name": compatibility_class_name,
        "interface": interface,
        "supply_rail": supply_rail,
        "terminals": list(terminals),
        "external_parts": list(external_parts),
        "identification": identification_hints,
        # planner
        "resource_requirements": list(resource_requirements),
        # What the firmware is told, as distinct from what the board must be
        # able to do. See model.config_defaults — the float switch is the case
        # that forced the two apart.
        "config_defaults": device_config_defaults or config_defaults(),
        # Ordered: the FIRST entry is the address the module answers at when
        # its address-select terminal is left alone, which is what Standard
        # Mode always does. The planner uses that for collision detection and
        # never straps a different one — see the I2C section of
        # docs/WIRING_PLANNER.md.
        "i2c_addresses": list(i2c_addresses),
        # detection
        "detection": detection,
        "detection_reported": detection_reported,
        "detection_note": detection_note,
        # lifecycle — resolved from the shared registry, never authored here,
        # so three EC recipes cannot grow three different calibration stories.
        "interpretation": interpretation_for(device_type),
        # qualification
        "reference_hardware": list(reference_hardware_list),
        "qualification": qualification,
        "measurement_range": measurement_range,
        "range_qualification": range_qualification,
        # usage / compatibility
        "usage_constraints": list(usage_constraints),
        "compatibility_tags": list(compatibility_tags),
        "compatibility_constraints": list(compatibility_constraints),
        # match
        "match_methods": list(match_methods),
        "notes": notes,
    }


# ── 1. BME280 climate ──────────────────────────────────────────
#
# One physical device, three measurements. There is deliberately no
# "BME280 temperature recipe" — the module reports all three whether or not
# the user asked, and modelling that as three recipes would let a plan
# allocate the same chip twice.

_BME280 = recipe(
    recipe_id="air_bme280_compatible",
    recipe_version=1,
    display_name="BME280 climate sensor",
    beginner_label="Air climate sensor",
    support_level=STANDARD,
    device_type="bme280",
    provides=[
        provided("air_temperature", "air_temp"),
        provided("humidity", "humidity"),
        provided("air_pressure", "pressure"),
    ],
    compatibility_class_name="BME280 I2C breakout",
    interface=I2C,
    supply_rail=RAIL_3V3,
    terminals=[
        terminal("VCC", POWER, binding=BIND_SUPPLY, alt_labels=["VIN", "3V3"]),
        terminal("GND", GROUND_TERMINAL, binding=BIND_GROUND),
        terminal("SCL", BUS_CLOCK, binding=BIND_I2C_SCL, alt_labels=["SCK"]),
        terminal("SDA", BUS_DATA, binding=BIND_I2C_SDA, alt_labels=["SDI"]),
        # Present on the four-pin breakouts' bigger siblings. Standard Mode
        # leaves them alone, but the user can see them, so the guide has to
        # account for them rather than pretend the module has four pads.
        terminal("SDO", ADDRESS_SELECT, binding=BIND_NOT_CONNECTED,
                 binding_reason="standard_default", required=False,
                 note="Selects 0x76 vs 0x77. Leave unconnected in Standard Mode."),
        terminal("CSB", UNUSED, binding=BIND_NOT_CONNECTED,
                 binding_reason="standard_default", required=False,
                 note="Selects SPI mode when pulled low. Leave unconnected for I2C."),
    ],
    identification_hints=identification(
        visual_profile="small_i2c_breakout_4pin",
        form_factor="Postage-stamp breakout, metal sensor can in one corner",
        connectors=["0.1in header, 4 or 6 pins"],
        terminal_patterns=["VCC GND SCL SDA"],
        recognition=(
            "A small blue or purple board with a tiny square metal can and a "
            "header labelled VCC GND SCL SDA."
        ),
    ),
    resource_requirements=[
        resource(I2C_BUS, sharing=SHARED),
        _SUPPLY_3V3,
        _GROUND,
    ],
    i2c_addresses=["0x76", "0x77"],
    detection=IDENTIFIED,
    detection_reported=True,
    detection_note="Chip ID 0x60 read over I2C during discovery.",
    reference_hardware_list=[
        reference_hardware("Bosch Sensortec", "BME280", VERIFIED_REFERENCE,
                           note="The sensor die itself; breakouts vary."),
    ],
    qualification=QUALIFIED,
    usage_constraints=[
        usage_constraint(
            "condensing_humidity_not_supported",
            "Keep the module out of spray and standing condensation; the "
            "humidity element does not recover well from being wetted.",
        ),
    ],
    match_methods=[AUTO_DETECTED, EXACT_REFERENCE, VISUAL_MATCH, CUSTOM],
)


# ── 2. BMP280 ──────────────────────────────────────────────────
#
# DETECTED_ONLY, and the distinction matters physically: a BMP280 looks almost
# exactly like a BME280 and shares its addresses, but has no humidity element.
# Standard Mode never proposes it — proposing it would mean recommending that
# someone buy the sensor that does less. When discovery positively identifies
# one, NodeGarden honours it and seeds exactly the two outputs it has.

_BMP280 = recipe(
    recipe_id="air_bmp280_detected",
    recipe_version=1,
    display_name="BMP280 pressure/temperature sensor",
    beginner_label="Air temperature and pressure sensor",
    support_level=DETECTED_ONLY,
    device_type="bmp280",
    provides=[
        provided("air_temperature", "air_temp"),
        provided("air_pressure", "pressure"),
    ],
    compatibility_class_name="BMP280 I2C breakout",
    interface=I2C,
    supply_rail=RAIL_3V3,
    terminals=[
        terminal("VCC", POWER, binding=BIND_SUPPLY, alt_labels=["VIN", "3V3"]),
        terminal("GND", GROUND_TERMINAL, binding=BIND_GROUND),
        terminal("SCL", BUS_CLOCK, binding=BIND_I2C_SCL, alt_labels=["SCK"]),
        terminal("SDA", BUS_DATA, binding=BIND_I2C_SDA, alt_labels=["SDI"]),
    ],
    identification_hints=identification(
        visual_profile="small_i2c_breakout_4pin",
        form_factor="Visually near-identical to a BME280 breakout",
        connectors=["0.1in header, 4 or 6 pins"],
        terminal_patterns=["VCC GND SCL SDA"],
        recognition=(
            "Indistinguishable from a BME280 by eye. NodeGarden tells them "
            "apart by chip ID, not by looking."
        ),
    ),
    resource_requirements=[
        resource(I2C_BUS, sharing=SHARED),
        _SUPPLY_3V3,
        _GROUND,
    ],
    i2c_addresses=["0x76", "0x77"],
    detection=IDENTIFIED,
    detection_reported=True,
    detection_note="Chip ID 0x58 read over I2C during discovery.",
    reference_hardware_list=[
        reference_hardware("Bosch Sensortec", "BMP280", VERIFIED_REFERENCE),
    ],
    qualification=QUALIFIED,
    usage_constraints=[
        usage_constraint(
            "no_humidity_output",
            "This sensor has no humidity element. If humidity is wanted, the "
            "hardware has to be a BME280 — no configuration adds it.",
        ),
    ],
    match_methods=[AUTO_DETECTED, EXACT_REFERENCE, CUSTOM],
    notes=(
        "Shares 0x76/0x77 with the BME280, so the two cannot sit on one bus "
        "at the same address."
    ),
)


# ── 3. DS18B20, waterproof 3-wire ──────────────────────────────
#
# The strongest case in the catalog for a wiring guide existing at all: the
# 4.7k pull-up is REQUIRED, the firmware opens a bare OneWire and does not
# substitute for it, and a user who omits it gets read failures with nothing
# on screen explaining why. It is an external_part, not a note.

_DS18B20 = recipe(
    recipe_id="water_temp_ds18b20_3wire",
    recipe_version=1,
    display_name="DS18B20 waterproof temperature probe",
    beginner_label="Waterproof temperature probe",
    support_level=STANDARD,
    device_type="ds18b20",
    provides=[provided("water_temperature")],
    compatibility_class_name="Waterproof DS18B20 probe, three-wire",
    interface=ONEWIRE,
    supply_rail=RAIL_3V3,
    terminals=[
        terminal("VDD", POWER, binding=BIND_SUPPLY, alt_labels=["RED", "VCC"],
                 note="Usually the red wire."),
        terminal("GND", GROUND_TERMINAL, binding=BIND_GROUND,
                 alt_labels=["BLACK", "BLUE"],
                 note="Usually black, sometimes blue."),
        terminal("DQ", SIGNAL, binding=BIND_ONEWIRE_DATA,
                 alt_labels=["DATA", "YELLOW", "WHITE"],
                 note="Usually yellow, sometimes white."),
    ],
    external_parts=[
        external_part(
            "pullup_4k7",
            "4.7 kΩ resistor",
            placement=(
                "Between the probe's data wire (DQ) and the 3V3 rail. Without "
                "it the bus never reaches a valid idle level and every read "
                "fails."
            ),
            between=(part_terminal("DQ"), part_net(RAIL_3V3)),
        ),
    ],
    identification_hints=identification(
        visual_profile="stainless_probe_3wire",
        form_factor="Stainless steel tube on a cable, three wires",
        connectors=["Bare wires or a 3-pin header"],
        terminal_patterns=["red / black / yellow"],
        recognition=(
            "A metal bullet-shaped probe on a cable with exactly three wires. "
            "A two-wire probe is a different, unsupported part."
        ),
    ),
    resource_requirements=[
        # Exclusive on purpose: multidrop is a OneWire feature the runtime does
        # not honour. The driver reads index 0 of whatever answers, so a second
        # probe on the same pin silently returns the first probe's temperature.
        resource(ONEWIRE_BUS, sharing=EXCLUSIVE,
                 note="One probe per pin until ROM addressing is honoured."),
        _SUPPLY_3V3,
        _GROUND,
    ],
    detection=BUS_PRESENCE,
    detection_reported=False,
    detection_note=(
        "OneWire ROM enumeration is physically possible but discovery does "
        "not perform it — the reported ds18b20 array is always empty."
    ),
    reference_hardware_list=[
        reference_hardware("Maxim/Analog Devices", "DS18B20", VERIFIED_REFERENCE,
                           note="The sensor die; probe assemblies are generic."),
    ],
    qualification=QUALIFIED,
    usage_constraints=[
        usage_constraint(
            "three_wire_only",
            "Three-wire only. Parasite power (two-wire) is not supported.",
        ),
        usage_constraint(
            "one_probe_per_pin",
            "One probe per pin. NodeGarden does not address multiple probes on "
            "a shared bus yet, and a second probe would read as the first.",
        ),
        usage_constraint(
            "cable_entry_must_stay_dry",
            "The stainless tube is sealed; the cable entry into the reservoir "
            "lid is not. Route the cable so water cannot track down it.",
        ),
    ],
    match_methods=[EXACT_REFERENCE, VISUAL_MATCH, CUSTOM],
)


# ── 4. pH — Gravity-V2-compatible analog chain ─────────────────
#
# The recipe describes a CHAIN, not a naked electrode:
#
#     pH electrode  ->  conditioning/interface board  ->  node ADC
#
# The electrode alone cannot reach an ADC: it is a high-impedance source in
# the tens of millivolts, and the interface board is what makes it a signal a
# 3V3 ADC can read. Modelling the electrode alone would describe hardware that
# cannot work.
#
# Lab vs industrial probe is NOT a separate recipe. Same board, same
# connector, same node-side wiring, same calibration contract — the difference
# is how long the probe survives continuous immersion, which is a usage
# constraint.

_PH = recipe(
    recipe_id="ph_gravity_v2_compatible",
    recipe_version=1,
    display_name="Analog pH probe and interface board",
    beginner_label="pH probe",
    support_level=STANDARD,
    device_type="analog_ph",
    provides=[provided("ph")],
    compatibility_class_name="BNC pH electrode with analog interface board",
    interface=ANALOG,
    supply_rail=RAIL_3V3,
    terminals=[
        terminal("-", GROUND_TERMINAL, binding=BIND_GROUND,
                 alt_labels=["G", "GND"],
                 note="Ground on the 3-pin signal connector."),
        terminal("+", POWER, binding=BIND_SUPPLY, alt_labels=["V", "VCC"],
                 note="Supply on the 3-pin signal connector."),
        terminal("A", SIGNAL, binding=BIND_ADC_INPUT,
                 alt_labels=["S", "PO", "OUT"],
                 note="Analog output to the node's ADC pin."),
        # Not "unconnected": the electrode goes here. A guide that called this
        # a spare pad would be telling the user to leave the probe off.
        terminal("BNC", SIGNAL, binding=BIND_MODULE_LOCAL,
                 binding_reason="electrode_attachment", required=False,
                 note="The electrode screws onto the board here, not onto the node."),
    ],
    identification_hints=identification(
        visual_profile="small_bnc_analog_ph_board",
        form_factor="Small interface board with a BNC socket on one edge",
        connectors=["BNC socket", "3-pin signal connector"],
        terminal_patterns=["- + A", "G V S"],
        recognition=(
            "A small board with a silver BNC screw connector for the probe "
            "and a three-wire lead to the node. The glass bulb probe plugs "
            "into the BNC, never into the board's header."
        ),
    ),
    resource_requirements=[
        resource(ADC_INPUT, note="ADC1 only; ADC2 is unusable while Wi-Fi is up."),
        _SUPPLY_3V3,
        _GROUND,
    ],
    detection=UNDETECTABLE,
    detection_reported=False,
    detection_note=(
        "An analog voltage carries no identity. Nothing NodeGarden can read "
        "distinguishes a pH board from any other analog source."
    ),
    reference_hardware_list=[
        reference_hardware("DFRobot", "Gravity analog pH V2", VERIFIED_REFERENCE,
                           note="The interface board this class is qualified against."),
    ],
    qualification=QUALIFIED,
    usage_constraints=[
        usage_constraint(
            "long_term_immersion_recommendation",
            "For permanent reservoir monitoring, use an industrial probe rated "
            "for continuous immersion. A lab probe wires identically and "
            "calibrates identically, but is built for intermittent use and "
            "degrades if left in solution.",
        ),
        usage_constraint(
            "probe_must_not_dry_out",
            "Store the electrode wet. A pH bulb that dries out may never "
            "calibrate correctly again.",
        ),
    ],
    compatibility_tags=[HIGH_IMPEDANCE_POTENTIOMETRIC],
    compatibility_constraints=[_PH_EC_CONFLICT],
    match_methods=[EXACT_REFERENCE, VISUAL_MATCH, CUSTOM],
)


# ── 5. Budget TDS-style analog conductivity ────────────────────
#
# A major NodeGarden hobby path, and the one most likely to be got wrong by
# copying vendor firmware.
#
# What the vendor libraries do:  raw -> voltage -> TDS ppm -> ÷ conversion
#                                factor -> "EC"
# What NodeGarden does:          raw -> two-point linear calibration -> EC
#
# The vendor chain multiplies an unqualified constant (the 0.5/0.64/0.7 ppm
# factor, which is a different number per vendor and per solution) by an
# uncalibrated curve. Calibrating the raw signal directly against a known EC
# skips both. The output is EC because it was calibrated against EC — not
# because a ppm number was divided by something.
#
# The user very often already owns a handheld EC meter. That meter IS a valid
# reference source, and the wizard says so in one line rather than asking
# where the number came from.

_EC_BUDGET = recipe(
    recipe_id="ec_budget_tds_analog_compatible",
    recipe_version=1,
    display_name="Budget analog conductivity probe",
    beginner_label="EC probe (budget)",
    support_level=STANDARD,
    device_type="analog_ec",
    provides=[provided("ec")],
    compatibility_class_name="Budget TDS-style analog conductivity module",
    interface=ANALOG,
    supply_rail=RAIL_3V3,
    terminals=[
        terminal("GND", GROUND_TERMINAL, binding=BIND_GROUND,
                 alt_labels=["-", "G"]),
        terminal("VCC", POWER, binding=BIND_SUPPLY, alt_labels=["+", "V"]),
        terminal("AOUT", SIGNAL, binding=BIND_ADC_INPUT,
                 alt_labels=["A", "S", "OUT", "TDS"],
                 note="Analog output to the node's ADC pin."),
        terminal("PROBE", SIGNAL, binding=BIND_MODULE_LOCAL,
                 binding_reason="probe_attachment", required=False,
                 note="The two-pin probe lead plugs into the board here."),
    ],
    identification_hints=identification(
        visual_profile="small_analog_conductivity_board",
        form_factor="Small analog board with a separate two-electrode probe",
        connectors=["3-pin signal connector", "2-pin or XH probe socket"],
        terminal_patterns=["GND VCC AOUT", "- + A"],
        recognition=(
            "A small board with a three-wire lead to the node and a separate "
            "probe on a cable ending in two parallel metal pins inside a "
            "plastic sleeve. Often sold as a 'TDS meter' — it measures "
            "conductivity regardless of the label."
        ),
    ),
    resource_requirements=[
        resource(ADC_INPUT, note="ADC1 only; ADC2 is unusable while Wi-Fi is up."),
        _SUPPLY_3V3,
        _GROUND,
    ],
    detection=UNDETECTABLE,
    detection_reported=False,
    detection_note="Analog output; no identity to read.",
    # No verified reference product. The class is real and widely sold, but
    # NodeGarden has not qualified a specific board against a reference
    # solution, and naming one would imply it had.
    reference_hardware_list=[],
    qualification=QUALIFIED,
    # DELIBERATELY None. No suitable range has been qualified in-repo. A
    # banded span of "good" and "warning" values would be invented numbers
    # presented as hardware truth, and they would look entirely credible on
    # screen. The architecture carries the field; a later hardware
    # qualification pass fills it.
    measurement_range=None,
    range_qualification=PENDING_REFERENCE_QUALIFICATION,
    usage_constraints=[
        usage_constraint(
            "budget_grade",
            "Hobby-grade hardware. Good enough to watch a reservoir trend day "
            "to day; not a laboratory instrument.",
        ),
        usage_constraint(
            "estimated_uncompensated",
            "Readings are uncompensated for temperature. Conductivity moves "
            "roughly 2% per °C, so calibrate at the temperature the probe "
            "actually works at and compare readings taken at similar "
            "temperatures.",
        ),
        usage_constraint(
            "continuous_monitoring_intent",
            "Intended for continuous in-reservoir monitoring rather than "
            "spot checks.",
        ),
    ],
    compatibility_tags=[CONDUCTIVITY_EXCITATION],
    # No exact_reference: the class has no qualified reference product, so
    # "I own the reference one" is a question with no answer. Offering it
    # would put a button in the Hardware Step that can only ever end in a
    # planner refusal, which is worse than not offering it.
    match_methods=[VISUAL_MATCH, CUSTOM],
    notes=(
        "Calibration maps raw ADC straight to EC. No TDS ppm value and no "
        "vendor conversion factor exists anywhere in the chain."
    ),
)


# ── 6. Analog BNC K=1 EC ───────────────────────────────────────

_EC_BNC_K1 = recipe(
    recipe_id="ec_bnc_k1_analog_compatible",
    recipe_version=1,
    display_name="BNC K=1 analog EC probe",
    beginner_label="EC probe (BNC)",
    support_level=STANDARD,
    device_type="analog_ec",
    provides=[provided("ec")],
    compatibility_class_name="K=1 conductivity electrode with analog interface board",
    interface=ANALOG,
    supply_rail=RAIL_3V3,
    terminals=[
        terminal("-", GROUND_TERMINAL, binding=BIND_GROUND,
                 alt_labels=["G", "GND"]),
        terminal("+", POWER, binding=BIND_SUPPLY, alt_labels=["V", "VCC"]),
        terminal("A", SIGNAL, binding=BIND_ADC_INPUT,
                 alt_labels=["S", "PO", "OUT"],
                 note="Analog output to the node's ADC pin."),
        terminal("BNC", SIGNAL, binding=BIND_MODULE_LOCAL,
                 binding_reason="electrode_attachment", required=False,
                 note="The K=1 electrode screws onto the board here."),
    ],
    identification_hints=identification(
        visual_profile="small_bnc_analog_ec_board",
        form_factor="Small interface board with a BNC socket, like the pH board",
        connectors=["BNC socket", "3-pin signal connector"],
        terminal_patterns=["- + A"],
        recognition=(
            "Looks much like the pH interface board — a BNC socket and a "
            "three-wire lead — but the probe is a conductivity cell, usually "
            "a plastic or glass tube with rings or plates inside, not a "
            "glass bulb."
        ),
    ),
    resource_requirements=[
        resource(ADC_INPUT, note="ADC1 only; ADC2 is unusable while Wi-Fi is up."),
        _SUPPLY_3V3,
        _GROUND,
    ],
    detection=UNDETECTABLE,
    detection_reported=False,
    detection_note="Analog output; no identity to read.",
    reference_hardware_list=[
        reference_hardware("DFRobot", "Gravity analog EC (DFR0300-class, K=1)",
                           VERIFIED_REFERENCE),
    ],
    qualification=QUALIFIED,
    measurement_range=None,
    range_qualification=PENDING_REFERENCE_QUALIFICATION,
    usage_constraints=[
        usage_constraint(
            "long_term_immersion_not_recommended",
            "Lab-grade cell. It is accurate, but it is not built to sit in a "
            "nutrient reservoir permanently — expect drift and fouling if it "
            "is left immersed.",
        ),
        usage_constraint(
            "estimated_uncompensated",
            "Readings are uncompensated for temperature. Calibrate at the "
            "temperature the probe actually works at.",
        ),
    ],
    compatibility_tags=[CONDUCTIVITY_EXCITATION],
    match_methods=[EXACT_REFERENCE, VISUAL_MATCH, CUSTOM],
)


# ── 7. Industrial EC — an honest empty slot ────────────────────
#
# The architecture must be able to carry a continuous-immersion industrial EC
# chain, because that is what a permanent hydroponic install actually wants
# and neither Standard EC recipe above is built for it. What does not exist is
# a qualified reference: nothing in this repository establishes a specific
# industrial probe/transmitter chain that works on a 3V3 ADC.
#
# So the slot is PRO and explicitly unqualified. It is NOT given plausible
# terminals, a supply rail or a resource contract — inventing those would make
# an unqualified slot look plannable, which is the exact failure this entry
# exists to avoid. A narrow-range industrial product must not be dressed up as
# the general answer to hydroponic EC either.

_EC_INDUSTRIAL = recipe(
    recipe_id="ec_industrial_continuous_unqualified",
    recipe_version=1,
    display_name="Industrial continuous EC chain",
    beginner_label="EC probe (industrial)",
    support_level=PRO,
    device_type="analog_ec",
    provides=[provided("ec")],
    compatibility_class_name="Industrial continuous-immersion conductivity chain",
    interface=ANALOG,
    # Unresolved on purpose: industrial transmitters commonly want 12-24 V and
    # emit 4-20 mA, which needs conditioning NodeGarden has not specified.
    supply_rail=None,
    terminals=[],
    resource_requirements=[],
    detection=UNDETECTABLE,
    detection_reported=False,
    reference_hardware_list=[],
    qualification=PENDING_REFERENCE_QUALIFICATION,
    measurement_range=None,
    range_qualification=PENDING_REFERENCE_QUALIFICATION,
    usage_constraints=[
        usage_constraint(
            "pending_hardware_qualification",
            "Industrial continuous EC reference hardware is pending "
            "qualification. NodeGarden does not yet name a probe, transmitter "
            "or signal-conditioning chain for this class.",
        ),
    ],
    compatibility_tags=[CONDUCTIVITY_EXCITATION],
    match_methods=[CUSTOM],
    notes=(
        "Architectural slot only. Standard Mode must not offer this, and no "
        "wiring guidance exists for it."
    ),
)


# ── 8. BH1750 light ────────────────────────────────────────────

_BH1750 = recipe(
    recipe_id="light_bh1750_compatible",
    recipe_version=1,
    display_name="BH1750 ambient light sensor",
    beginner_label="Light sensor",
    support_level=STANDARD,
    device_type="bh1750",
    provides=[provided("light")],
    compatibility_class_name="BH1750 I2C light breakout",
    interface=I2C,
    supply_rail=RAIL_3V3,
    terminals=[
        terminal("VCC", POWER, binding=BIND_SUPPLY, alt_labels=["VIN", "3V3"]),
        terminal("GND", GROUND_TERMINAL, binding=BIND_GROUND),
        terminal("SCL", BUS_CLOCK, binding=BIND_I2C_SCL),
        terminal("SDA", BUS_DATA, binding=BIND_I2C_SDA),
        terminal("ADDR", ADDRESS_SELECT, binding=BIND_NOT_CONNECTED,
                 binding_reason="standard_default", required=False,
                 note="Leave unconnected in Standard Mode; the module then "
                      "answers at 0x23."),
    ],
    identification_hints=identification(
        visual_profile="small_i2c_light_breakout",
        form_factor="Small breakout with a clear/white square sensor package",
        connectors=["0.1in header, 5 pins"],
        terminal_patterns=["VCC GND SCL SDA ADDR"],
        recognition=(
            "A small board with a clear square sensor window and a five-pin "
            "header whose last pin is labelled ADDR."
        ),
    ),
    resource_requirements=[
        resource(I2C_BUS, sharing=SHARED),
        _SUPPLY_3V3,
        _GROUND,
    ],
    i2c_addresses=["0x23", "0x5C"],
    detection=BUS_PRESENCE,
    detection_reported=False,
    detection_note=(
        "The module ACKs on the I2C scan, but discovery only chip-IDs the "
        "Bosch addresses and drops every other ACK, so a BH1750 is never "
        "reported as found."
    ),
    reference_hardware_list=[
        reference_hardware("ROHM", "BH1750FVI", VERIFIED_REFERENCE),
        reference_hardware("Generic", "GY-302 breakout", DOCUMENTED_EXAMPLE),
    ],
    qualification=QUALIFIED,
    usage_constraints=[
        usage_constraint(
            "sensor_window_must_stay_clean",
            "Dust or condensation on the sensor window reads as less light. "
            "Mount it where it can be wiped.",
        ),
    ],
    match_methods=[EXACT_REFERENCE, VISUAL_MATCH, CUSTOM],
)


# ── 9. Capacitive soil moisture, v1.2-style ────────────────────
#
# Capacitive only. Resistive two-prong sensors are Pro/custom: they corrode
# measurably within weeks of continuous use, and recommending one in Standard
# Mode would be recommending a sensor that degrades while it works.

_SOIL = recipe(
    recipe_id="soil_capacitive_v12_compatible",
    recipe_version=1,
    display_name="Capacitive soil moisture sensor",
    beginner_label="Soil moisture sensor",
    support_level=STANDARD,
    device_type="analog_soil",
    provides=[provided("soil_moisture")],
    compatibility_class_name="Capacitive soil moisture probe, v1.2-style",
    interface=ANALOG,
    supply_rail=RAIL_3V3,
    terminals=[
        terminal("VCC", POWER, binding=BIND_SUPPLY, alt_labels=["+", "V"]),
        terminal("GND", GROUND_TERMINAL, binding=BIND_GROUND,
                 alt_labels=["-", "G"]),
        terminal("AOUT", SIGNAL, binding=BIND_ADC_INPUT,
                 alt_labels=["A", "SIG", "OUT"],
                 note="Analog output to the node's ADC pin."),
    ],
    identification_hints=identification(
        visual_profile="capacitive_soil_pcb_v12",
        form_factor="Long single-piece PCB blade, ~10 cm, no exposed prongs",
        connectors=["3-pin connector at the wide top end"],
        terminal_patterns=["VCC GND AOUT"],
        recognition=(
            "One long circuit board with a pointed end and no metal prongs, "
            "usually printed with a version marking near the top. A sensor "
            "with two separate metal spikes is a resistive sensor — a "
            "different, unsupported part."
        ),
    ),
    resource_requirements=[
        resource(ADC_INPUT, note="ADC1 only; ADC2 is unusable while Wi-Fi is up."),
        _SUPPLY_3V3,
        _GROUND,
    ],
    detection=UNDETECTABLE,
    detection_reported=False,
    detection_note="Analog output; no identity to read.",
    reference_hardware_list=[
        reference_hardware("DFRobot", "SEN0193 capacitive soil moisture",
                           VERIFIED_REFERENCE),
    ],
    qualification=QUALIFIED,
    # No raw voltage range is encoded. Dry and wet raw counts vary by board
    # revision, supply rail and soil type — which is precisely why the sensor
    # is SCALING_REQUIRED and the user captures both anchors on their own
    # hardware instead of inheriting someone else's numbers.
    measurement_range=None,
    range_qualification=PENDING_REFERENCE_QUALIFICATION,
    usage_constraints=[
        usage_constraint(
            "electronics_must_remain_dry",
            "Only the lower blade goes into the soil. The top section with the "
            "connector and components must stay above the surface and dry.",
        ),
        usage_constraint(
            "capacitive_only",
            "Capacitive sensors only. Resistive two-prong probes corrode in "
            "continuous use and are Pro/custom, not Standard.",
        ),
    ],
    match_methods=[EXACT_REFERENCE, VISUAL_MATCH, CUSTOM],
)


# ── 10. Two-wire float switch ──────────────────────────────────
#
# A passive reed contact: two wires, no supply, no polarity. The node's
# internal pull-up is what makes it readable, so the pull-up is a resource
# requirement rather than a config detail a user could get wrong.
#
# Lifecycle is READY under the canonical mounting assumption. The alternative
# — asking "is it upside down?" during onboarding — adds a question with a
# 50/50 answer at the moment the user has least information. Reversed logic
# belongs in Node Detail configuration, later, when the switch is installed
# and its behaviour is observable.

_FLOAT = recipe(
    recipe_id="level_float_switch_2wire",
    recipe_version=1,
    display_name="Water level switch",
    beginner_label="Low-water switch",
    support_level=STANDARD,
    device_type="float_switch",
    provides=[provided("water_level_switch")],
    compatibility_class_name="Two-wire passive reed float switch",
    interface=DIGITAL,
    # No supply rail: a passive contact is not powered. The 3V3 the pull-up
    # references comes from inside the ESP32, not from a header pin.
    supply_rail=None,
    terminals=[
        terminal("W1", SIGNAL, binding=BIND_DIGITAL_INPUT,
                 alt_labels=["either wire"],
                 note="Polarity-free: a dry contact has no + or -."),
        terminal("W2", GROUND_TERMINAL, binding=BIND_GROUND,
                 alt_labels=["either wire"],
                 note="Whichever wire is not on the input pin goes to GND."),
    ],
    identification_hints=identification(
        visual_profile="float_switch_2wire",
        form_factor="Threaded or clip-in body with a sliding float collar",
        connectors=["Two bare wires"],
        terminal_patterns=["two wires, unmarked"],
        recognition=(
            "A small plastic body with a ring or ball that slides up and down "
            "a short stem, and exactly two wires with no markings."
        ),
    ),
    resource_requirements=[
        resource(
            DIGITAL_INPUT,
            # A BOARD requirement: this rules GPIO34-39 out entirely, because
            # those pins have no pull resistors at all.
            params={"requires_internal_pull_up": True},
            note=(
                "Needs the ESP32's internal pull-up. A passive contact drives "
                "nothing; without the pull-up the pin floats and reports noise."
            ),
        ),
        _GROUND,
    ],
    # A DRIVER setting, and the reason the two are now separate fields.
    # ``pull: up`` is what the firmware must be told; the pin's ability to do
    # it is the requirement above. ``inverted: false`` is neither more nor less
    # possible on any board — treating it as a resource fact would have let a
    # config default participate in pin selection.
    device_config_defaults=config_defaults(
        params={"pull": "up", "inverted": False},
    ),
    detection=UNDETECTABLE,
    detection_reported=False,
    detection_note="A passive contact announces nothing.",
    reference_hardware_list=[
        reference_hardware("Generic", "Two-wire reed float switch",
                           DOCUMENTED_EXAMPLE,
                           note="No branded reference; the class is uniform."),
    ],
    qualification=QUALIFIED,
    usage_constraints=[
        usage_constraint(
            "guided_mounting_orientation",
            "Mount it the way the guide shows. NodeGarden reads the contact "
            "the canonical way round; an inverted mounting reports the "
            "opposite state and is corrected in Node Detail, not here.",
        ),
        usage_constraint(
            "switch_not_continuous_level",
            "This reports two states — above or below the float. It is not a "
            "continuous reservoir level and cannot report how full the tank is.",
        ),
    ],
    match_methods=[EXACT_REFERENCE, VISUAL_MATCH, CUSTOM],
)


# ── Catalog ────────────────────────────────────────────────────

SENSOR_RECIPES = [
    _BME280,
    _BMP280,
    _DS18B20,
    _PH,
    _EC_BUDGET,
    _EC_BNC_K1,
    _EC_INDUSTRIAL,
    _BH1750,
    _SOIL,
    _FLOAT,
]


def recipe_by_id(recipe_id):
    for entry in SENSOR_RECIPES:
        if entry["recipe_id"] == recipe_id:
            return entry
    raise KeyError(recipe_id)


def recipes_for_measurement(measurement):
    """Every recipe that can deliver this measurement, catalog order.

    The mapping lives here and only here: a frontend that rebuilt it would be
    a second authority on which hardware answers which question.
    """
    return [
        entry for entry in SENSOR_RECIPES
        if any(p["measurement"] == measurement for p in entry["provides"])
    ]


def recipes_for_device_type(device_type):
    return [entry for entry in SENSOR_RECIPES
            if entry["device_type"] == device_type]


def standard_recipes():
    return [entry for entry in SENSOR_RECIPES
            if entry["support_level"] == STANDARD]
