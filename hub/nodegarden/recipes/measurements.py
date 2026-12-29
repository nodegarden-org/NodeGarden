"""The measurement vocabulary — what a user says they want to measure.

This is the top of the authority chain:

    Measurement  ->  SensorRecipe  ->  BoardProfile  ->  (future) WiringPlanner

A measurement is a user intent stated in user language. It is deliberately not
a device type, not a driver, and not a unit: "pH" is what someone wants to
know, ``analog_ph`` is one runtime path that can answer it, and a Gravity-V2-
compatible interface board is one hardware class that implements that path.

Tiers exist because the onboarding question is "what do you want to measure?"
and a list of nine options is not a question. PRIMARY is what a hydroponics or
indoor-garden user reaches for first; SHOW_MORE is real, supported, and one
click away.

``semantic_type`` binds each measurement to the canonical output taxonomy in
``onboarding.config_validator.DEVICE_OUTPUTS``. That binding is tested, not
assumed: a measurement whose semantic type no runtime output produces is a
measurement NodeGarden cannot actually deliver, and the catalog should fail
rather than offer it.
"""

from __future__ import annotations

PRIMARY = "primary"
SHOW_MORE = "show_more"

TIERS = (PRIMARY, SHOW_MORE)


def measurement(key, label, tier, semantic_type, *, canonical_unit=None,
                note=None):
    """One thing a user can ask NodeGarden to measure.

    ``canonical_unit`` is the unit the measurement is stored and alerted in —
    None where the unit is not fixed by the measurement itself (soil moisture
    only has a unit once a scaling range exists; a switch has no unit at all).
    """
    if tier not in TIERS:
        raise ValueError(f"unknown measurement tier: {tier}")
    return {
        "measurement": key,
        "label": label,
        "tier": tier,
        "semantic_type": semantic_type,
        "canonical_unit": canonical_unit,
        "note": note,
    }


# Order is the order the future measurement step should offer them in.
MEASUREMENTS = [
    measurement("air_temperature", "Air temperature", PRIMARY, "temperature",
                canonical_unit="°C"),
    measurement("humidity", "Humidity", PRIMARY, "humidity",
                canonical_unit="%RH"),
    measurement("water_temperature", "Water temperature", PRIMARY,
                "temperature", canonical_unit="°C"),
    measurement("ph", "pH", PRIMARY, "acidity", canonical_unit="pH"),
    # µS/cm is the canonical EC unit everywhere: firmware, API, storage and
    # alert thresholds. People read mS/cm off a bottle, and that conversion
    # happens once, in the interpretation profile's reference control.
    measurement("ec", "EC", PRIMARY, "conductivity", canonical_unit="µS/cm"),
    measurement("light", "Light", PRIMARY, "illuminance", canonical_unit="lux"),

    measurement("air_pressure", "Air pressure", SHOW_MORE, "pressure",
                canonical_unit="hPa"),
    # Action-oriented wording: the thing a grower cares about is "the tank is
    # about to run dry", not "a level datum exists". The device label may still
    # read "Water level switch" — see the float switch recipe's display name.
    measurement("water_level_switch", "Low-water switch", SHOW_MORE, "state",
                note="A two-state switch, not a continuous reservoir level"),
    measurement("soil_moisture", "Soil moisture", SHOW_MORE, "moisture",
                note="Percentage only after a dry/wet range is set"),
]

MEASUREMENT_KEYS = tuple(entry["measurement"] for entry in MEASUREMENTS)


def measurement_by_key(key):
    for entry in MEASUREMENTS:
        if entry["measurement"] == key:
            return entry
    raise KeyError(key)
