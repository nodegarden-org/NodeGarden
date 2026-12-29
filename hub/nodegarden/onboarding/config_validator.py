"""Config validator and normalizer.

Validates and normalizes the canonical config body per Hub Obligation 4.9
and the frozen custom-types contract (CONTRACT_FREEZE_custom_types.md).

The hub is the AUTHORITATIVE validator. The node validates defensively
and rejects bad configs, but the hub must never build a config the node
would reject — these rules mirror the node's defensive checks.

Returns a list of error dicts. Empty list = valid.
"""

import json
import re
from dataclasses import dataclass
from typing import Mapping

from ..boards.model import standard_blockers

# ── Pin capability fallback (used only when no board pin_map given) ──
# ADC1 pins (ESP32) — safe with WiFi active.
ADC1_PINS = {32, 33, 34, 35, 36, 39}
# ADC2 pins — NOT usable for analog while WiFi active.
ADC2_PINS = {0, 2, 4, 12, 13, 14, 15, 25, 26, 27}

# ── Device type taxonomy (frozen contract) ──────────────────────────
ANALOG_TYPES = {"analog_ph", "analog_ec", "analog_soil", "generic_analog"}
DIGITAL_TYPES = {"ds18b20", "float_switch", "generic_digital"}
I2C_TYPES = {"bme280", "bmp280", "bh1750"}
KNOWN_TYPES = ANALOG_TYPES | DIGITAL_TYPES | I2C_TYPES

# Config-parametrised analog types. Their scaling params are OPTIONAL: a
# device may be provisioned before dry/wet (or low/high) anchors exist, in
# which case the node runs it unscaled and publishes raw evidence, and Node
# Detail resolves SCALING_REQUIRED later. Requiring anchors up front created a
# circular flow — you needed live raw readings to pick anchors, but could not
# get readings without anchors. Params that ARE supplied must still be complete
# and valid; no default anchors are ever fabricated.
ANALOG_SCALABLE = {"generic_analog", "analog_soil"}
# Digital types that accept an OPTIONAL params object.
PARAMS_OPTIONAL_DIGITAL = {"generic_digital", "float_switch"}

# Required keys inside an analog params object.
_ANALOG_PARAM_KEYS = {"v_min", "v_max", "out_min", "out_max", "unit"}
_PULL_VALUES = {"up", "down", "none"}

# ── Multi-output device → channel measurement_id prefixes ───────────
# Index is derived from the trailing integer of the device_id,
# independent of the device_id's prefix.
#   air_1 + type bmp280 → air_temp_1, pressure_1
@dataclass(frozen=True)
class OutputDefinition:
    id_prefix: str | None
    display_name: str
    unit: str | None
    semantic_type: str | None


# Identity, friendly metadata, units, semantic types and output order share
# this one registry. ``id_prefix=None`` means measurement_id == device_id.
DEVICE_OUTPUTS: dict[str, tuple[OutputDefinition, ...]] = {
    "analog_ph": (OutputDefinition(None, "pH", "pH", "acidity"),),
    "analog_ec": (
        OutputDefinition(
            None, "Electrical conductivity", "µS/cm", "conductivity"
        ),
    ),
    "analog_soil": (
        OutputDefinition(None, "Soil moisture", None, "moisture"),
    ),
    "generic_analog": (
        OutputDefinition(None, "Analog reading", None, None),
    ),
    "ds18b20": (
        OutputDefinition(None, "Water temperature", "°C", "temperature"),
    ),
    "bme280": (
        OutputDefinition("air_temp", "Air temperature", "°C", "temperature"),
        OutputDefinition("humidity", "Air humidity", "%RH", "humidity"),
        OutputDefinition("pressure", "Air pressure", "hPa", "pressure"),
    ),
    "bmp280": (
        OutputDefinition("air_temp", "Air temperature", "°C", "temperature"),
        OutputDefinition("pressure", "Air pressure", "hPa", "pressure"),
    ),
    "bh1750": (
        OutputDefinition(None, "Ambient light", "lux", "illuminance"),
    ),
    "float_switch": (
        OutputDefinition(None, "Water level", "state", "state"),
    ),
    "generic_digital": (
        OutputDefinition(None, "Digital state", "state", "state"),
    ),
}

# Kept as a compatibility view for existing callers/tests. OutputDefinition
# order above is the canonical order.
MULTI_OUTPUT = {
    device_type: [output.id_prefix for output in outputs]
    for device_type, outputs in DEVICE_OUTPUTS.items()
    if any(output.id_prefix is not None for output in outputs)
}

# PSRAM-gated camera resolutions.
HIGH_RES = {"uxga", "sxga", "wxga"}
CALIBRATABLE = {"analog_ph", "analog_ec"}

# The node schedules a device by converting its interval to milliseconds in a
# uint32 (`e.intervalMs = sec * 1000UL` in scheduler.cpp), so anything above
# this wraps and the device is then read far MORE often than configured —
# silently, and in a way no error would report.
#
# Derived from the firmware's arithmetic rather than chosen as a product
# policy: the hub does not have an opinion about the longest useful sampling
# interval, but it must not emit a config the node would misread.
MAX_INTERVAL = (2**32 - 1) // 1000


def _err(field, code, msg):
    return {"field": field, "code": code, "message": msg}


def _extract_index(device_id: str) -> str | None:
    """Extract the trailing integer from a device_id.

    'air_1' → '1', 'bmp280_2' → '2', 'sensor12' → '12', 'x' → None.
    """
    m = re.search(r"(\d+)$", device_id)
    return m.group(1) if m else None


def derive_measurement_ids(device_id: str, dev_type: str) -> list[str] | None:
    """Derive the measurement_ids a device emits.

    Single-output: [device_id].
    Multi-output (bme280/bmp280): one id per channel, indexed by the
    trailing integer of device_id.

    Returns None if a multi-output device_id has no trailing integer
    (caller must reject with 'multi_output_needs_index').
    """
    outputs = DEVICE_OUTPUTS.get(dev_type)
    if outputs is None:
        return []
    if dev_type in MULTI_OUTPUT:
        idx = _extract_index(device_id)
        if idx is None:
            return None
        return [f"{output.id_prefix}_{idx}" for output in outputs]
    return [device_id]


def derive_measurement_metadata(
    device_id: str,
    dev_type: str,
    params: Mapping[str, object] | None = None,
) -> list[dict] | None:
    """Return identity and public metadata from the canonical taxonomy."""
    outputs = DEVICE_OUTPUTS.get(dev_type)
    measurement_ids = derive_measurement_ids(device_id, dev_type)
    if outputs is None:
        return []
    if measurement_ids is None:
        return None

    # An unscaled analog device has no unit to claim yet — None is the truthful
    # answer, not a placeholder like "%" that would imply a moisture reading.
    dynamic_unit = None
    if dev_type in ANALOG_SCALABLE and isinstance(params, Mapping):
        candidate = params.get("unit")
        if isinstance(candidate, str) and candidate.strip():
            dynamic_unit = candidate.strip()

    return [
        {
            "measurement_id": measurement_id,
            "display_name": output.display_name,
            "unit": dynamic_unit if dev_type in ANALOG_SCALABLE else output.unit,
            "semantic_type": output.semantic_type,
            "relative_order": relative_order,
        }
        for relative_order, (measurement_id, output) in enumerate(
            zip(measurement_ids, outputs, strict=True)
        )
    ]


def normalize(config: dict) -> dict:
    """Return canonical field order. Device params pass through as-is;
    serialize_canonical sorts keys recursively for idempotency stability.
    """
    return {
        "power_policy": config.get("power_policy", "wired"),
        "sbm_enabled": config.get("sbm_enabled", False),
        "power_io": config.get("power_io"),
        "battery_curve": config.get("battery_curve"),
        "devices": config.get("devices", {}),
        "intervals": config.get("intervals", {}),
        "camera": config.get("camera"),
    }


def _validate_pin(dev_id, dev_type, pin, pin_map, errors, runtime_facts=None):
    """Validate a device's pin against the board's pin_map.

    Falls back to the hardcoded ADC1 list when pin_map is None.
    I2C devices use fixed SDA/SCL from the board profile — no user pin.

    The board profile now lists every physically exposed GPIO, including ones
    NodeGarden will not hand out, so "present in the map" no longer means
    "usable". Availability comes from the pin's restrictions; this is the
    Standard Mode reading of them, where any active restriction blocks. Pro
    Mode will reuse the same data and downgrade all but ``hard`` to warnings —
    see nodegarden.boards.model.
    """
    if dev_type in I2C_TYPES:
        return  # I2C pins are fixed, not user-assigned

    if pin is None:
        errors.append(_err(f"devices.{dev_id}.pin", "required",
                           f"{dev_type} requires a pin"))
        return

    is_analog = dev_type in ANALOG_TYPES
    is_digital = dev_type in DIGITAL_TYPES

    if pin_map is not None:
        entry = pin_map.get(str(pin))
        if entry is None:
            errors.append(_err(f"devices.{dev_id}.pin", "invalid_pin",
                               f"GPIO {pin} does not exist on this board"))
            return

        blockers = standard_blockers(entry, runtime_facts)
        if blockers:
            reason = blockers[0]
            label = entry.get("label")
            printed = f" ({label})" if label else ""
            errors.append(_err(
                f"devices.{dev_id}.pin", "pin_restricted",
                f"GPIO {pin}{printed} is not available: {reason['reason']}"))
            return

        adc = entry.get("adc")
        types = entry.get("types", [])

        if is_analog:
            if adc == "adc2":
                errors.append(_err(f"devices.{dev_id}.pin", "adc2_not_allowed",
                    f"GPIO {pin} is on ADC2, only ADC1 pins are allowed"))
            elif adc != "adc1":
                errors.append(_err(f"devices.{dev_id}.pin", "not_analog_capable",
                    f"GPIO {pin} is not analog-capable"))
        if is_digital:
            if "digital" not in types:
                errors.append(_err(f"devices.{dev_id}.pin", "not_digital_capable",
                    f"GPIO {pin} cannot be used as a digital pin"))
    else:
        # Fallback: only ADC1 list is known without a board profile.
        if is_analog and pin not in ADC1_PINS:
            errors.append(_err(f"devices.{dev_id}.pin", "adc1_required",
                f"GPIO {pin} not on ADC1, only ADC1 pins allowed"))
        # Digital fallback cannot be checked without pin_map — accept.


def _validate_params(dev_id, dev_type, params, errors):
    """Validate a device's params object.

    Analog config-parametrised types require full params.
    Digital types accept optional params (pull/inverted).
    """
    if dev_type in ANALOG_SCALABLE:
        if params is None or (isinstance(params, dict) and not params):
            # Unscaled provisioning: accepted. The device reads its ADC and
            # publishes raw evidence; Hub reports SCALING_REQUIRED until the
            # user sets the range from Node Detail.
            return
        if not isinstance(params, dict):
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "params must be an object"))
            return
        missing = _ANALOG_PARAM_KEYS - set(params.keys())
        if missing:
            errors.append(_err(f"devices.{dev_id}.params", "missing_params",
                f"Missing param(s): {', '.join(sorted(missing))}"))
            return
        v_min, v_max = params["v_min"], params["v_max"]
        out_min, out_max = params["out_min"], params["out_max"]
        unit = params["unit"]

        if not isinstance(v_min, (int, float)) or not isinstance(v_max, (int, float)):
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "v_min and v_max must be numbers"))
        elif not (v_min < v_max):
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "v_min must be strictly less than v_max"))

        if not isinstance(out_min, (int, float)) or not isinstance(out_max, (int, float)):
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "out_min and out_max must be numbers"))
        elif out_min == out_max:
            # Inverted scales (out_min > out_max) are allowed on purpose.
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "out_min must not equal out_max"))

        if not isinstance(unit, str) or not unit.strip():
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "unit must be a non-empty string"))

    elif dev_type in PARAMS_OPTIONAL_DIGITAL:
        if params is None:
            return
        if not isinstance(params, dict):
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "params must be an object"))
            return
        if "pull" in params and params["pull"] not in _PULL_VALUES:
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "pull must be one of up, down, none"))
        if "inverted" in params and not isinstance(params["inverted"], bool):
            errors.append(_err(f"devices.{dev_id}.params", "invalid_params",
                "inverted must be a boolean"))


def validate(config: dict, has_camera: bool = False, psram_size: int = 0,
             pin_map: dict | None = None,
             runtime_facts: dict | None = None) -> list[dict]:
    """Validate a canonical config body. Returns a list of error dicts.

    pin_map: parsed board_profiles.pin_map_json. When provided, pin
    compatibility is derived from it; otherwise the ADC1 fallback applies.

    runtime_facts: this node's discovered hardware (has_psram, has_microsd,
    has_camera). Refines conditional pin restrictions — the board says a pin
    is shared with the SD slot, these facts say whether a card is fitted.
    Unknown facts leave the restriction active, which is the safe reading.
    """
    errors = []
    pp = config.get("power_policy", "wired")
    pio = config.get("power_io") or {}
    devices = config.get("devices") or {}
    intervals = config.get("intervals") or {}
    camera = config.get("camera")
    is_battery = pp in ("battery", "backup")

    # ── Power policy ────────────────────────────────────────────
    if pp not in ("wired", "battery", "backup"):
        errors.append(_err("power_policy", "invalid", "Must be wired/battery/backup"))

    if pp in ("battery", "backup"):
        if not pio.get("battery_adc_pin") and pio.get("battery_adc_pin") != 0:
            errors.append(_err("power_io.battery_adc_pin", "required",
                "Required for battery/backup"))
        elif pio.get("battery_adc_pin") not in ADC1_PINS:
            errors.append(_err("power_io.battery_adc_pin", "adc1_required",
                f"Pin {pio.get('battery_adc_pin')} not on ADC1"))
        if not pio.get("battery_voltage_divider"):
            errors.append(_err("power_io.battery_voltage_divider", "required",
                "Required for battery/backup"))
    if pp == "backup":
        if not pio.get("usb_detect_pin") and pio.get("usb_detect_pin") != 0:
            errors.append(_err("power_io.usb_detect_pin", "required",
                "Required for backup"))

    # ── At least one device or camera ───────────────────────────
    if not devices and not camera:
        errors.append(_err("devices", "empty",
            "At least one device or camera required"))

    # ── Per-device validation ───────────────────────────────────
    used_pins = set()
    all_measurement_ids: list[tuple[str, str]] = []  # (measurement_id, dev_id)

    for dev_id, dev in devices.items():
        dev_type = dev.get("type", "")

        # Unknown type → hard reject, skip further checks for this device.
        if dev_type not in KNOWN_TYPES:
            errors.append(_err(f"devices.{dev_id}.type", "unknown_type",
                f"Unknown device type '{dev_type}'"))
            continue

        pin = dev.get("pin")
        params = dev.get("params")

        # Pin compatibility (skips I2C internally).
        _validate_pin(dev_id, dev_type, pin, pin_map, errors, runtime_facts)

        # Duplicate pin (non-I2C only; I2C has no user pin).
        if dev_type not in I2C_TYPES and pin is not None:
            if pin in used_pins:
                errors.append(_err(f"devices.{dev_id}.pin", "duplicate",
                    f"Pin {pin} already used by another device"))
            used_pins.add(pin)

        # Params.
        _validate_params(dev_id, dev_type, params, errors)

        # Measurement-id derivation + collision tracking.
        mids = derive_measurement_ids(dev_id, dev_type)
        if mids is None:
            errors.append(_err(f"devices.{dev_id}", "multi_output_needs_index",
                f"Multi-output type '{dev_type}' requires a trailing "
                f"integer in the device_id (e.g. air_1)"))
        else:
            for mid in mids:
                all_measurement_ids.append((mid, dev_id))

        # Every device needs a matching interval.
        if dev_id not in intervals:
            errors.append(_err(f"intervals.{dev_id}", "missing",
                f"No interval for device '{dev_id}'"))

    # ── Measurement-id collisions across expanded outputs ───────
    seen: dict[str, str] = {}
    for mid, dev_id in all_measurement_ids:
        if mid in seen:
            errors.append(_err(f"devices.{dev_id}", "measurement_id_collision",
                f"measurement_id '{mid}' already produced by "
                f"device '{seen[mid]}'"))
        else:
            seen[mid] = dev_id

    # ── Interval limits ─────────────────────────────────────────
    min_interval = 300 if is_battery else 5
    for dev_id, interval in intervals.items():
        if isinstance(interval, (int, float)) and interval < min_interval:
            errors.append(_err(f"intervals.{dev_id}", "too_low",
                f"Minimum {min_interval}s ({'battery' if is_battery else 'wired'})"))
        if isinstance(interval, (int, float)) and interval > MAX_INTERVAL:
            errors.append(_err(f"intervals.{dev_id}", "too_high",
                f"Maximum {MAX_INTERVAL}s"))

    # ── Camera ──────────────────────────────────────────────────
    if camera:
        if not has_camera:
            errors.append(_err("camera", "not_available", "Node has no camera"))
        sr = camera.get("snapshot_resolution", "")
        if sr in HIGH_RES and (not psram_size or psram_size == 0):
            errors.append(_err("camera.snapshot_resolution", "psram_required",
                f"Resolution '{sr}' requires PSRAM"))

    return errors


def serialize_canonical(config: dict) -> str:
    """JSON string for idempotency check. sort_keys recurses into params."""
    return json.dumps(normalize(config), sort_keys=True, separators=(",", ":"))
