"""Canonical interpretation state for a measurement.

A raw ADC count is valid hardware evidence. It is NOT a semantic measurement.
This module is the single place that decides which of the three canonical
states a measurement is in, so no frontend consumer has to re-derive it:

    READY                 semantic value is available and meaningful
    CALIBRATION_REQUIRED  analog_ph / analog_ec with no usable calibration
    SCALING_REQUIRED      analog_soil / generic_analog with no scaling params

Authority model (Hub Obligation): durable Hub truth (the applied config and the
active calibration record) decides what SHOULD be interpretable; the node's
own ``uncalibrated`` / ``unscaled`` flags on the latest reading are runtime
evidence that cross-checks it. READY requires BOTH to agree — if the node is
still publishing raw-only evidence, no amount of Hub bookkeeping makes that
reading a pH value.

``uncalibrated`` and ``unscaled`` are deliberately not merged: a missing
calibration coefficient and a missing scaling anchor are different user tasks
with different UI, so collapsing them would erase the distinction.
"""

from __future__ import annotations

from typing import Mapping

READY = "READY"
CALIBRATION_REQUIRED = "CALIBRATION_REQUIRED"
SCALING_REQUIRED = "SCALING_REQUIRED"

INTERPRETATION_STATES = (READY, CALIBRATION_REQUIRED, SCALING_REQUIRED)

# Types whose semantic value comes from a two-point calibration record.
CALIBRATED_TYPES = frozenset({"analog_ph", "analog_ec"})
# Types whose semantic value comes from config scaling params.
SCALED_TYPES = frozenset({"analog_soil", "generic_analog"})

# The complete anchor set a scaled analog device needs.
SCALING_PARAM_KEYS = ("v_min", "v_max", "out_min", "out_max", "unit")


def has_scaling_params(params: object) -> bool:
    """True when a device's params carry a complete, usable scaling anchor set."""
    if not isinstance(params, Mapping):
        return False
    for key in ("v_min", "v_max", "out_min", "out_max"):
        value = params.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
    unit = params.get("unit")
    if not isinstance(unit, str) or not unit.strip():
        return False
    return True


def requires_interpretation(device_type: str) -> bool:
    """True for device types that can be in a non-READY interpretation state."""
    return device_type in CALIBRATED_TYPES or device_type in SCALED_TYPES


def derive_interpretation_state(
    device_type: str,
    *,
    scaling_params_present: bool = False,
    has_active_calibration: bool = False,
    reported_uncalibrated: bool = False,
    reported_unscaled: bool = False,
) -> str:
    """Return the canonical interpretation state for one measurement.

    ``scaling_params_present`` and ``has_active_calibration`` are durable Hub
    truth. ``reported_uncalibrated`` / ``reported_unscaled`` come from the
    node's latest reading — they can only ever downgrade READY, never grant it.
    """
    if device_type in CALIBRATED_TYPES:
        if not has_active_calibration or reported_uncalibrated:
            return CALIBRATION_REQUIRED
        return READY
    if device_type in SCALED_TYPES:
        if not scaling_params_present or reported_unscaled:
            return SCALING_REQUIRED
        return READY
    return READY


def semantically_assessable(interpretation_state: str) -> bool:
    """Whether alerts / health may treat this measurement's value as meaning.

    Raw evidence proves the hardware is producing a signal. It does not prove
    that the signal is 6.1 pH. Only READY measurements may be evaluated.
    """
    return interpretation_state == READY
