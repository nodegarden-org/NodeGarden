"""Pure node-liveness and measurement-freshness calculation."""

from __future__ import annotations

from datetime import datetime, timezone
from math import inf
from typing import Iterable, Mapping

from ..onboarding.config_validator import derive_measurement_ids


SAFE_MODE_STATUS_INTERVAL_SECONDS = 300.0
OFFLINE_THRESHOLD_MULTIPLE = 3.0

Timestamp = datetime | str | int | float | None


def _timestamp(value: Timestamp) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, bool):
        return None
    elif isinstance(value, (int, float)):
        result = datetime.fromtimestamp(value, tz=timezone.utc)
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if result.tzinfo is None:
        return result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _age_seconds(now: datetime, value: Timestamp) -> float:
    parsed = _timestamp(value)
    if parsed is None:
        return inf
    return max(0.0, (now - parsed).total_seconds())


def _positive_interval(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    interval = float(value)
    return interval if interval > 0 else None


def calculate_liveness(
    *,
    node_state: Mapping[str, object],
    applied_config: Mapping[str, object] | None,
    now: Timestamp,
    settings: Mapping[str, object],
    latest_measurement_times: Mapping[str, Timestamp] | None = None,
    latest_error_times: Mapping[str, Timestamp] | None = None,
    calibrating_device_ids: Iterable[str] = (),
) -> dict:
    """Return node connectivity and every configured measurement's state.

    This function deliberately has no database, clock, or I/O access. Callers
    assemble its inputs and persist or present the returned result.
    """
    now_dt = _timestamp(now)
    if now_dt is None:
        raise ValueError("now must be a valid timestamp")

    config = applied_config or {}
    devices = config.get("devices")
    intervals = config.get("intervals")
    devices = devices if isinstance(devices, Mapping) else {}
    intervals = intervals if isinstance(intervals, Mapping) else {}
    latest_measurement_times = latest_measurement_times or {}
    latest_error_times = latest_error_times or {}
    calibrating = set(calibrating_device_ids)

    multiplier = float(settings.get("multiplier", 2))
    grace = float(settings.get("offline_grace_seconds", 120))
    power_policy = config.get("power_policy", node_state.get("power_policy"))
    mode_factor = 2.0 if power_policy in ("battery", "backup") else 1.0

    def threshold(base_interval: float, factor: float = mode_factor) -> float:
        return multiplier * (base_interval * factor) + grace

    # These timestamps answer different questions by contract:
    # - node_state.last_seen_at is hub receive time: is the node reaching us?
    # - latest_measurement_times values are measurement timestamps: is the
    #   value currently displayed still current?
    cadence_thresholds: list[float] = []
    measurement_states: dict[str, str] = {}
    first_readings: dict[str, str] = {}
    confirmed_at = _timestamp(node_state.get("applied_confirmed_at"))
    measurement_thresholds: dict[str, float | None] = {}
    safe_mode = node_state.get("runtime_mode") == "safe_mode"

    for device_id, raw_device in devices.items():
        if not isinstance(device_id, str) or not isinstance(raw_device, Mapping):
            continue
        device_type = raw_device.get("type")
        if not isinstance(device_type, str):
            continue
        measurement_ids = derive_measurement_ids(device_id, device_type) or []
        interval = _positive_interval(intervals.get(device_id))
        measurement_threshold = threshold(interval) if interval is not None else None
        if measurement_threshold is not None:
            cadence_thresholds.append(measurement_threshold)

        for measurement_id in measurement_ids:
            measurement_thresholds[measurement_id] = measurement_threshold
            if safe_mode or device_id in calibrating:
                measurement_states[measurement_id] = "unknown"
                continue

            reading_at = _timestamp(latest_measurement_times.get(measurement_id))
            error_at = _timestamp(latest_error_times.get(measurement_id))
            if error_at is not None and (reading_at is None or error_at > reading_at):
                measurement_states[measurement_id] = "failed"
            elif measurement_threshold is None:
                measurement_states[measurement_id] = "unknown"
            elif _age_seconds(now_dt, reading_at) <= measurement_threshold:
                measurement_states[measurement_id] = "ok"
            else:
                measurement_states[measurement_id] = "stale"
                # Keep the technical state for missing readings. Only a known
                # application time can establish the first reporting window.
                if (
                    measurement_id not in latest_measurement_times
                    and confirmed_at is not None
                    and confirmed_at <= now_dt
                ):
                    age = _age_seconds(now_dt, confirmed_at)
                    first_readings[measurement_id] = (
                        "waiting" if age <= measurement_threshold else "overdue"
                    )

    camera = config.get("camera")
    if isinstance(camera, Mapping):
        camera_interval = _positive_interval(camera.get("snapshot_interval"))
        if camera_interval is not None:
            cadence_thresholds.append(threshold(camera_interval))

    if safe_mode:
        cadence_thresholds.append(
            threshold(SAFE_MODE_STATUS_INTERVAL_SECONDS, factor=1.0)
        )

    node_threshold = max(cadence_thresholds) if cadence_thresholds else None
    if node_threshold is None:
        connectivity_status = "unknown"
    else:
        node_age = _age_seconds(now_dt, node_state.get("last_seen_at"))
        if node_age <= node_threshold:
            connectivity_status = "online"
        elif node_age >= OFFLINE_THRESHOLD_MULTIPLE * node_threshold:
            connectivity_status = "offline"
        else:
            connectivity_status = "stale"

    return {
        "connectivity_status": connectivity_status,
        "node_threshold_seconds": node_threshold,
        "measurement_states": measurement_states,
        "first_readings": first_readings,
        "measurement_thresholds_seconds": measurement_thresholds,
    }
