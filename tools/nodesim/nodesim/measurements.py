"""Plausible, continuous simulated measurement generation."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from .contracts import ANALOG_TYPES, derive_measurement_ids


@dataclass(frozen=True)
class MeasurementSpec:
    unit: str
    low: float
    high: float
    start: float
    step: float


DEFAULT_SPECS = {
    "ph": MeasurementSpec("pH", 5.4, 7.4, 6.2, 0.025),
    "ec": MeasurementSpec("mS/cm", 0.4, 3.2, 1.6, 0.02),
    "soil": MeasurementSpec("%", 15.0, 95.0, 58.0, 0.4),
    "water_temp": MeasurementSpec("°C", 15.0, 30.0, 21.0, 0.06),
    "air_temp": MeasurementSpec("°C", 12.0, 36.0, 23.0, 0.08),
    "humidity": MeasurementSpec("%", 25.0, 95.0, 62.0, 0.25),
    "pressure": MeasurementSpec("hPa", 960.0, 1040.0, 1013.0, 0.2),
    "lux": MeasurementSpec("lx", 0.0, 80000.0, 12000.0, 180.0),
    "digital": MeasurementSpec("state", 0.0, 1.0, 0.0, 0.0),
    "generic": MeasurementSpec("value", 0.0, 100.0, 50.0, 0.3),
}


def _default_for(measurement_id: str, device: dict[str, Any]) -> MeasurementSpec:
    dev_type = device["type"]
    if measurement_id.startswith("air_temp_"):
        return DEFAULT_SPECS["air_temp"]
    if measurement_id.startswith("humidity_"):
        return DEFAULT_SPECS["humidity"]
    if measurement_id.startswith("pressure_"):
        return DEFAULT_SPECS["pressure"]
    if dev_type == "analog_ph":
        return DEFAULT_SPECS["ph"]
    if dev_type == "analog_ec":
        return DEFAULT_SPECS["ec"]
    if dev_type == "analog_soil":
        base = DEFAULT_SPECS["soil"]
    elif dev_type == "ds18b20":
        base = DEFAULT_SPECS["water_temp"]
    elif dev_type == "bh1750":
        base = DEFAULT_SPECS["lux"]
    elif dev_type in {"pir", "float_switch", "generic_digital"}:
        base = DEFAULT_SPECS["digital"]
    else:
        base = DEFAULT_SPECS["generic"]
    params = device.get("params") or {}
    if dev_type in {"analog_soil", "generic_analog"}:
        low = float(min(params["out_min"], params["out_max"]))
        high = float(max(params["out_min"], params["out_max"]))
        return MeasurementSpec(
            str(params["unit"]), low, high, (low + high) / 2,
            max((high - low) / 250, 0.001),
        )
    return base


class ValueGenerator:
    def __init__(self, rng: random.Random, overrides: dict[str, dict[str, Any]]):
        self._rng = rng
        self._overrides = overrides
        self._current: dict[str, float] = {}
        self._forced: dict[str, float] = {}

    def force_value(self, measurement_id: str, value: float) -> None:
        """Force the next reading, including values outside normal bounds."""
        self._forced[measurement_id] = float(value)

    def read_device(
        self, device_id: str, device: dict[str, Any]
    ) -> list[tuple[str, float, str, int | None]]:
        measurement_ids = derive_measurement_ids(device_id, device["type"])
        if measurement_ids is None:
            raise ValueError(f"invalid multi-output device id: {device_id}")
        return [self._next(mid, device) for mid in measurement_ids]

    def _next(
        self, measurement_id: str, device: dict[str, Any]
    ) -> tuple[str, float, str, int | None]:
        base = _default_for(measurement_id, device)
        override = self._overrides.get(measurement_id, {})
        low = float(override.get("min", base.low))
        high = float(override.get("max", base.high))
        start = float(override.get("start", base.start))
        step = float(override.get("step", base.step))
        current = self._current.get(measurement_id, start)
        if measurement_id in self._forced:
            value = self._forced.pop(measurement_id)
        elif base.unit == "state":
            value = current
        elif "drift_per_read" in override:
            drift = float(override["drift_per_read"])
            target = float(override.get("drift_target", high))
            direction = 1 if target >= current else -1
            value = current + direction * abs(drift)
            if (direction > 0 and value > target) or (direction < 0 and value < target):
                value = target
        else:
            value = min(high, max(low, current + self._rng.uniform(-step, step)))
        self._current[measurement_id] = value
        raw = None
        if device["type"] in ANALOG_TYPES:
            span = max(high - low, 1e-9)
            raw = round((value - low) / span * 4095)
            raw = min(4095, max(0, raw))
        return measurement_id, round(value, 3), str(override.get("unit", base.unit)), raw
