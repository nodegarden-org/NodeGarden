"""Canonical firmware device_id allocation.

A device_id is runtime identity, not a label. It keys the config body, it keys
the intervals map, it is the stem measurement ids are derived from
(``air_1`` -> ``air_temp_1``, ``humidity_1``, ``pressure_1``), and history is
stored against the ids it produces. So it is allocated once, by the hub, and a
user never types one in Standard Mode.

One authority, and this is it
-----------------------------
The repository previously carried two naming schemes: the Standard checklist's
(``ph_1``, ``ec_1``, ``water_temp_1``, ``air_1``, from the legacy board pinout)
and the custom pin editor's (``lux_1``, ``bme280_1``, from a map in the
frontend). The first is the Standard convention and the one the planner keeps;
the second stays where it is, serving only the old custom-mode UI until that
screen is replaced.

Basenames are keyed by RUNTIME DEVICE TYPE, not by recipe. Three recipes
resolve to ``analog_ec`` and they all produce ``ec_1`` — which is correct: the
config, the measurement ids and the stored history know the device type, and
nothing downstream should change because the user owns a different EC board.
Which recipe it actually was lives in the WiringPlan, where it belongs.
"""

from __future__ import annotations

# Every runtime device type the config contract knows, with the stem its ids
# are built from. Keep in step with DEVICE_OUTPUTS in
# nodegarden.onboarding.config_validator — a test asserts the two agree, because
# a type with no basename here would silently fall back to its own name and
# produce a second convention by accident.
DEVICE_ID_BASENAMES = {
    "analog_ph": "ph",
    "analog_ec": "ec",
    "analog_soil": "soil",
    "generic_analog": "analog",
    "ds18b20": "water_temp",
    "float_switch": "level",
    "generic_digital": "digital",
    # Both Bosch parts answer the "air" question and both are multi-output, so
    # they share a stem. Their measurement ids stay distinct because the index
    # differs: air_1 -> humidity_1, air_2 (a BMP280) -> air_temp_2, pressure_2.
    "bme280": "air",
    "bmp280": "air",
    "bh1750": "light",
}


def basename_for(device_type: str) -> str:
    """The id stem for a runtime device type.

    Raises rather than guessing. A missing entry means a device type reached
    the planner that the naming convention has never been extended to cover,
    and inventing a stem on the spot is how a second convention starts.
    """
    try:
        return DEVICE_ID_BASENAMES[device_type]
    except KeyError:
        raise KeyError(f"no canonical device_id basename for {device_type!r}")


def _index_of(device_id: str, basename: str) -> int | None:
    prefix = f"{basename}_"
    if not device_id.startswith(prefix):
        return None
    tail = device_id[len(prefix):]
    return int(tail) if tail.isdigit() else None


def allocate_device_ids(requests, *, preserved=None) -> dict[str, str]:
    """Assign one device_id per physical instance.

    ``requests`` is an ordered sequence of ``(instance_key, device_type)``.
    The caller is responsible for having canonicalised that order — the
    planner sorts by instance_key so the same request set allocates the same
    ids no matter what order the client sent them in.

    ``preserved`` maps instance_key -> a device_id from an existing plan. A
    preserved id is honoured when it still matches the type's basename and
    nothing else has claimed it; that is what stops "add one sensor" from
    renaming every device that was already installed. Anything unusable is
    dropped silently rather than corrected, because a corrected id is a new id
    and the caller would not know.

    Returns instance_key -> device_id. Ids are unique by construction.
    """
    preserved = dict(preserved or {})
    assigned: dict[str, str] = {}
    taken: set[str] = set()

    # Pass one: honour still-valid previous ids, so an unchanged device keeps
    # the identity its history is stored against.
    for instance_key, device_type in requests:
        candidate = preserved.get(instance_key)
        if candidate is None or candidate in taken:
            continue
        if _index_of(candidate, basename_for(device_type)) is None:
            continue
        assigned[instance_key] = candidate
        taken.add(candidate)

    # Pass two: the lowest free index for everything else.
    for instance_key, device_type in requests:
        if instance_key in assigned:
            continue
        basename = basename_for(device_type)
        index = 1
        while f"{basename}_{index}" in taken:
            index += 1
        device_id = f"{basename}_{index}"
        assigned[instance_key] = device_id
        taken.add(device_id)

    return assigned
