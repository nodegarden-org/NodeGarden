"""
SQLite writers for the ingestion pipeline.

Two responsibilities:
1. Update node_runtime_state on every payload (Step 4 — always)
2. Write node_events for ERROR payloads (Step 2 — primary)
"""

import json
import logging
import math
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from ipaddress import ip_address

log = logging.getLogger(__name__)

_INVALID = object()
_POWER_POLICIES = {"wired", "battery", "backup"}
_RUNTIME_MODES = {
    "continuous", "sleep_cycle", "conservation", "on_demand", "safe_mode"
}
_SLEEP_PHASES = {"awake", "sleeping"}
_SAFE_MODE_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_CAMERA_STATES = {"not_supported", "ready", "failed"}
_CAMERA_FAILURE_CODES = {
    "psram_required",
    "sensor_not_detected",
    "driver_init_failed",
    "unsupported_profile",
}

RUNTIME_EVENT_FIELDS = {
    "ip",
    "fw_version",
    "fw_build_hash",
    "power_policy",
    "runtime_mode",
    "sleep_phase",
    "safe_mode_reason_code",
    "safe_mode_entered_at",
    "camera_state",
    "camera_sensor",
    "camera_failure_code",
}

RUNTIME_PAYLOAD_FIELDS = {
    "ip",
    "rssi",
    "fw_version",
    "fw_build_hash",
    "power_policy",
    "runtime_mode",
    "sleep_phase",
    "safe_mode_reason_code",
    "safe_mode_entered_at",
    "usb_present",
    "battery",
    "diagnostics",
    "camera",
}


@dataclass(frozen=True)
class RuntimeStateUpdate:
    node_exists: bool
    changed_fields: dict[str, object]
    lifecycle_event: str | None = None

    @property
    def runtime_event_changes(self) -> dict[str, object]:
        return {
            key: value
            for key, value in self.changed_fields.items()
            if key in RUNTIME_EVENT_FIELDS
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def contains_runtime_facts(payload: dict) -> bool:
    return bool(RUNTIME_PAYLOAD_FIELDS.intersection(payload)) and bool(
        _extract_runtime_facts(payload)
    )


def _nullable_string(value: object, *, max_length: int = 128):
    if value is None:
        return None
    if isinstance(value, str) and len(value) <= max_length:
        return value
    return _INVALID


def _nullable_ip(value: object):
    if value is None:
        return None
    if not isinstance(value, str):
        return _INVALID
    try:
        return str(ip_address(value))
    except ValueError:
        return _INVALID


def _nullable_enum(value: object, allowed: set[str]):
    if value is None:
        return None
    return value if isinstance(value, str) and value in allowed else _INVALID


def _nullable_int(value: object, *, minimum: int, maximum: int | None = None):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return _INVALID
    if value < minimum or (maximum is not None and value > maximum):
        return _INVALID
    return value


def _nullable_number(value: object, *, minimum: float = 0):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _INVALID
    numeric = float(value)
    return numeric if math.isfinite(numeric) and numeric >= minimum else _INVALID


def _nullable_bool_storage(value: object):
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    return _INVALID


def _nullable_timestamp(value: object):
    if value is None:
        return None
    if not isinstance(value, str):
        return _INVALID
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return _INVALID
    if parsed.tzinfo is None:
        return _INVALID
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_mode_code(value: object):
    if value is None:
        return None
    if isinstance(value, str) and _SAFE_MODE_CODE.fullmatch(value):
        return value
    return _INVALID


def _add_fact(
    facts: dict[str, tuple[str, object]],
    column: str,
    public_name: str,
    raw_value: object,
    validator,
) -> None:
    value = validator(raw_value)
    if value is not _INVALID:
        facts[column] = (public_name, value)


def _extract_runtime_facts(payload: dict) -> dict[str, tuple[str, object]]:
    facts: dict[str, tuple[str, object]] = {}
    direct = (
        ("ip", "ip", "ip", _nullable_ip),
        (
            "rssi", "last_rssi", "last_rssi",
            lambda value: _nullable_int(value, minimum=-120, maximum=0),
        ),
        ("fw_version", "fw_version", "fw_version", _nullable_string),
        ("fw_build_hash", "fw_build_hash", "fw_build_hash", _nullable_string),
        (
            "power_policy", "power_policy", "power_policy",
            lambda value: _nullable_enum(value, _POWER_POLICIES),
        ),
        (
            "runtime_mode", "runtime_mode", "runtime_mode",
            lambda value: _nullable_enum(value, _RUNTIME_MODES),
        ),
        (
            "sleep_phase", "sleep_phase", "sleep_phase",
            lambda value: _nullable_enum(value, _SLEEP_PHASES),
        ),
        ("usb_present", "usb_present", "usb_present", _nullable_bool_storage),
        (
            "safe_mode_reason_code", "safe_mode_reason_code",
            "safe_mode_reason_code", _safe_mode_code,
        ),
        (
            "safe_mode_entered_at", "safe_mode_entered_at",
            "safe_mode_entered_at", _nullable_timestamp,
        ),
    )
    for payload_key, column, public_name, validator in direct:
        if payload_key in payload:
            _add_fact(
                facts, column, public_name, payload[payload_key], validator
            )

    battery = payload.get("battery")
    if isinstance(battery, dict):
        if "voltage" in battery:
            _add_fact(
                facts, "battery_voltage", "battery_voltage",
                battery["voltage"], _nullable_number,
            )
        if "percent" in battery:
            _add_fact(
                facts, "battery_percent", "battery_percent",
                battery["percent"],
                lambda value: _nullable_int(value, minimum=0, maximum=100),
            )

    diagnostics = payload.get("diagnostics")
    if isinstance(diagnostics, dict):
        for field, column in (
            ("i2c_resets", "diag_i2c_resets"),
            ("heap_free", "diag_heap_free"),
            ("heap_min", "diag_heap_min"),
            ("wifi_reconnects", "diag_wifi_reconnects"),
            ("mqtt_reconnects", "diag_mqtt_reconnects"),
            ("watchdog_resets", "diag_watchdog_resets"),
        ):
            if field in diagnostics:
                _add_fact(
                    facts, column, field, diagnostics[field],
                    lambda value: _nullable_int(value, minimum=0),
                )

    camera = payload.get("camera")
    if isinstance(camera, dict):
        if "state" in camera:
            _add_fact(
                facts, "camera_state", "camera_state", camera["state"],
                lambda value: _nullable_enum(value, _CAMERA_STATES),
            )
        if "sensor" in camera:
            _add_fact(
                facts, "camera_sensor", "camera_sensor", camera["sensor"],
                lambda value: _nullable_string(value, max_length=64),
            )
        if "failure_code" in camera:
            _add_fact(
                facts,
                "camera_failure_code",
                "camera_failure_code",
                camera["failure_code"],
                lambda value: _nullable_enum(value, _CAMERA_FAILURE_CODES),
            )
    return facts


def _write_safe_mode_lifecycle_event(
    conn: sqlite3.Connection,
    node_id: str,
    event_code: str,
    occurred_at: str,
    facts: dict[str, tuple[str, object]],
    generation_id: str | None = None,
) -> None:
    entering = event_code == "safe_mode_entered"
    details = {}
    if entering:
        if "safe_mode_reason_code" in facts:
            details["reason_code"] = facts["safe_mode_reason_code"][1]
        if "safe_mode_entered_at" in facts:
            details["entered_at"] = facts["safe_mode_entered_at"][1]
    conn.execute(
        """
        INSERT INTO node_events (
            event_id, node_id, category, severity, event_code, message,
            details_json, occurred_at, created_at, generation_id
        ) VALUES (?, ?, 'lifecycle', ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"evt_{secrets.token_hex(8)}",
            node_id,
            "warning" if entering else "info",
            event_code,
            "Node entered Safe Mode." if entering else "Node exited Safe Mode.",
            json.dumps(details, separators=(",", ":")) if details else None,
            occurred_at,
            _now_iso(),
            generation_id,
        ),
    )


def update_runtime_state_with_changes(
    conn: sqlite3.Connection,
    node_id: str,
    payload: dict,
    ts_iso: str,
    generation_id: str | None = None,
    *,
    allow_ip: bool = True,
) -> RuntimeStateUpdate:
    """Persist delivered valid facts and each fact's own observation time."""
    previous = conn.execute(
        "SELECT * FROM node_runtime_state WHERE node_id = ? "
        "AND (? IS NULL OR generation_id = ?)",
        (node_id, generation_id, generation_id),
    ).fetchone()
    if previous is None:
        return RuntimeStateUpdate(False, {})

    facts = _extract_runtime_facts(payload)
    if not allow_ip:
        facts.pop("ip", None)
    updates: dict[str, object] = {
        "last_seen_at": ts_iso,
        "updated_at": _now_iso(),
    }
    changed_fields = {}
    for column, (public_name, value) in facts.items():
        updates[column] = value
        updates[f"{column}_observed_at"] = ts_iso
        if previous[column] != value:
            changed_fields[public_name] = (
                bool(value) if column == "usb_present" and value is not None
                else value
            )

    set_clause = ", ".join(f"{column} = ?" for column in updates)
    conn.execute(
        f"UPDATE node_runtime_state SET {set_clause} WHERE node_id = ? "
        "AND (? IS NULL OR generation_id = ?)",
        [*updates.values(), node_id, generation_id, generation_id],
    )

    lifecycle_event = None
    if "runtime_mode" in facts:
        old_mode = previous["runtime_mode"]
        new_mode = facts["runtime_mode"][1]
        if old_mode != "safe_mode" and new_mode == "safe_mode":
            lifecycle_event = "safe_mode_entered"
        elif old_mode == "safe_mode" and new_mode not in (None, "safe_mode"):
            lifecycle_event = "safe_mode_exited"
        if lifecycle_event:
            _write_safe_mode_lifecycle_event(
                conn, node_id, lifecycle_event, ts_iso, facts, generation_id
            )

    return RuntimeStateUpdate(True, changed_fields, lifecycle_event)


def update_runtime_state(
    conn: sqlite3.Connection,
    node_id: str,
    payload: dict,
    ts_iso: str,
) -> bool:
    """Update node_runtime_state from an incoming payload.

    This runs on every accepted proof-of-life payload. It records hub receive
    time and payload metadata; the liveness service alone changes connectivity.

    Returns True if the node exists in SQLite, False if unknown.
    An unknown node_id is a Level 3 failure — logged and skipped.
    """
    return update_runtime_state_with_changes(
        conn, node_id, payload, ts_iso
    ).node_exists


def write_error_event(
    conn: sqlite3.Connection,
    node_id: str,
    measurement_id: str,
    payload: dict,
    ts_iso: str,
    generation_id: str,
) -> bool:
    """Record the sensor error only if its original registration is still active.

    Called for ERROR payloads (device read failures). These go to
    SQLite instead of InfluxDB because there's no numeric value.
    """
    event_id = f"evt_{secrets.token_hex(8)}"
    error_code = payload.get("error", "unknown_error")
    now = _now_iso()

    cursor = conn.execute(
        """
        INSERT INTO node_events (
            event_id, node_id, category, severity,
            event_code, message, details_json,
            occurred_at, created_at, generation_id
        )
        SELECT ?, node_id, 'sensor', 'warning', ?, ?, ?, ?, ?, registration_generation
        FROM nodes
        WHERE node_id = ? AND registration_generation = ? AND removed_at IS NULL
        """,
        (
            event_id,
            error_code,
            f"Sensor read failed: {measurement_id} ({error_code})",
            json.dumps(
                {"measurement_id": measurement_id, "error": error_code},
                separators=(",", ":"),
            ),
            ts_iso,
            now,
            node_id,
            generation_id,
        ),
    )
    return cursor.rowcount == 1
