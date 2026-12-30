"""
WebSocket event emission helpers.

Called from the ingestion pipeline (MQTT thread -> broadcast_sync)
and REST handlers (async -> broadcast). Each function builds the
event payload and dispatches to the connection manager.

Channel/event naming follows api_endpoints.md WebSocket section.
"""

import logging

from ..node_detail.registration import registration_id
from .manager import ConnectionManager


log = logging.getLogger(__name__)


def _broadcast(
    ws: ConnectionManager,
    channel: str,
    event: str,
    payload: dict,
) -> None:
    """Best-effort post-commit event delivery.

    REST mutations are already committed when these helpers are called. A
    broken WebSocket adapter must therefore never turn a successful durable
    mutation into an HTTP failure.
    """
    try:
        ws.broadcast_sync(channel, event, payload)
    except Exception:
        log.exception(
            "Failed to emit %s on WebSocket channel %s", event, channel
        )


# -- data:{node_id} channel events --

def emit_sensor_reading(
    ws: ConnectionManager,
    node_id: str,
    measurement_id: str,
    value: float | None,
    unit: str,
    raw: int | None,
    uncalibrated: bool,
    unscaled: bool,
    runtime_mode: str | None,
    time_iso: str,
    generation_id: str | None = None,
    reading_time: str | None = None,
) -> None:
    """Broadcast one reading. ``value`` is None when no interpretation exists —
    the raw evidence still travels so Node Detail can show it honestly."""
    ws.broadcast_sync(f"data:{node_id}", "sensor_reading", {
        **({"registration_id": registration_id(generation_id)} if generation_id else {}),
        **({"reading_time": reading_time} if reading_time else {}),
        "node_id": node_id,
        "measurement_id": measurement_id,
        "value": value,
        "unit": unit,
        "raw": raw,
        "uncalibrated": uncalibrated,
        "unscaled": unscaled,
        "runtime_mode": runtime_mode,
        "time": time_iso,
    })


def emit_sensor_error(
    ws: ConnectionManager,
    node_id: str,
    measurement_id: str,
    error: str,
    time_iso: str,
) -> None:
    ws.broadcast_sync(f"data:{node_id}", "sensor_error", {
        "node_id": node_id,
        "measurement_id": measurement_id,
        "error": error,
        "time": time_iso,
    })


def emit_diagnostics_update(
    ws: ConnectionManager,
    node_id: str,
    diagnostics: dict,
    rssi: int | None,
    time_iso: str,
    *,
    rssi_provided: bool = True,
) -> None:
    payload = {
        "node_id": node_id,
        "time": time_iso,
    }
    for field in (
        "heap_free", "heap_min", "i2c_resets", "wifi_reconnects",
        "mqtt_reconnects", "watchdog_resets",
    ):
        if field in diagnostics:
            payload[field] = diagnostics[field]
    if rssi_provided:
        payload["rssi"] = rssi
    ws.broadcast_sync(f"data:{node_id}", "diagnostics_update", payload)


def emit_battery_update(
    ws: ConnectionManager,
    node_id: str,
    runtime_payload: dict,
    time_iso: str,
) -> None:
    payload = {
        "node_id": node_id,
        "time": time_iso,
    }
    battery = runtime_payload.get("battery")
    if isinstance(battery, dict):
        for field in ("voltage", "percent"):
            if field in battery:
                payload[field] = battery[field]
    if "usb_present" in runtime_payload:
        payload["usb_present"] = runtime_payload["usb_present"]
    ws.broadcast_sync(f"data:{node_id}", "battery_update", payload)


# -- nodes channel events --

def emit_node_discovered(ws: ConnectionManager, payload: dict) -> None:
    ws.broadcast_sync("nodes", "node_discovered", payload)

def emit_node_provisioned(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "nodes", "node_provisioned", payload)

def emit_node_updated(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "nodes", "node_updated", payload)

def emit_node_removed(
    ws: ConnectionManager,
    node_id: str,
    payload: dict | None = None,
) -> None:
    ws.broadcast_sync(
        "nodes",
        "node_removed",
        {"node_id": node_id, **(payload or {})},
    )

def emit_node_connectivity_changed(ws: ConnectionManager, payload: dict) -> None:
    ws.broadcast_sync("nodes", "node_connectivity_changed", payload)


def emit_node_runtime_changed(
    ws: ConnectionManager,
    node_id: str,
    changes: dict,
) -> None:
    _broadcast(ws, "nodes", "node_runtime_changed", {
        "node_id": node_id,
        "changed_fields": sorted(changes),
        **changes,
    })


def emit_firmware_artifact_changed(
    ws: ConnectionManager,
    payload: dict,
) -> None:
    """Announce that the Hub-wide canonical firmware artifact changed."""
    _broadcast(ws, "nodes", "firmware_artifact_changed", payload)


# -- alerts channel events --

def emit_alert_triggered(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "alerts", "alert_triggered", payload)


def emit_threshold_evidence_changed(ws: ConnectionManager, payload: dict) -> None:
    """Refresh the assessment after commit, without announcing an episode."""
    _broadcast(ws, "alerts", "threshold_evidence_changed", payload)


def emit_alert_retriggered(ws: ConnectionManager, payload: dict) -> None:
    """Invalidate retained evidence without announcing a new episode."""
    _broadcast(ws, "alerts", "alert_retriggered", payload)


def emit_alert_resolved(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "alerts", "alert_resolved", payload)


def emit_alert_rule_created(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "alerts", "alert_rule_created", payload)


def emit_alert_rule_updated(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "alerts", "alert_rule_updated", payload)


def emit_alert_rule_removed(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "alerts", "alert_rule_removed", payload)


# -- gardens channel events --

def emit_garden_created(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "gardens", "garden_created", payload)


def emit_garden_updated(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "gardens", "garden_updated", payload)


def emit_garden_removed(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "gardens", "garden_removed", payload)


def emit_system_created(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "gardens", "system_created", payload)


def emit_system_updated(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "gardens", "system_updated", payload)


def emit_system_removed(ws: ConnectionManager, payload: dict) -> None:
    _broadcast(ws, "gardens", "system_removed", payload)


# -- commands:{node_id} channel events --

def emit_command_status_changed(ws: ConnectionManager, node_id: str, payload: dict) -> None:
    event_payload = {"node_id": node_id, **payload}
    ws.broadcast_sync(
        f"commands:{node_id}", "command_status_changed", event_payload
    )

def emit_ota_operation_changed(
    ws: ConnectionManager, node_id: str, payload: dict,
) -> None:
    """One OTA operation changed state (or was created).

    Sent on the node's commands channel, where command status already lives,
    and mirrored on the global nodes channel like config sync, so a fleet
    view needs no per-node subscription. Best effort: the operation and its
    evidence are durable whether or not this reaches anyone.
    """
    event_payload = {"node_id": node_id, **payload}
    _broadcast(ws, f"commands:{node_id}", "ota_operation_changed",
               event_payload)
    _broadcast(ws, "nodes", "ota_operation_changed", event_payload)


def emit_config_sync_changed(ws: ConnectionManager, node_id: str, payload: dict) -> None:
    event_payload = {"node_id": node_id, **payload}
    ws.broadcast_sync(
        f"commands:{node_id}", "config_sync_changed", event_payload
    )
    # The Overview already subscribes to the global nodes channel. Mirroring
    # the same event there reconciles Applied Config inventory changes without
    # creating one commands subscription per provisioned node.
    ws.broadcast_sync("nodes", "config_sync_changed", event_payload)


# -- calibration:{node_id} channel events --

def emit_calibration_sample(ws: ConnectionManager, node_id: str, payload: dict) -> None:
    ws.broadcast_sync(
        f"calibration:{node_id}", "calibration_sample",
        {**payload, "node_id": node_id},
    )

def emit_calibration_stability(ws: ConnectionManager, node_id: str, payload: dict) -> None:
    ws.broadcast_sync(
        f"calibration:{node_id}", "calibration_stability",
        {**payload, "node_id": node_id},
    )


def emit_calibration_timeout_warning(
    ws: ConnectionManager, node_id: str, payload: dict
) -> None:
    ws.broadcast_sync(
        f"calibration:{node_id}", "calibration_timeout_warning",
        {**payload, "node_id": node_id},
    )


# -- camera:{node_id} channel events --

def emit_snapshot_available(ws: ConnectionManager, node_id: str, payload: dict) -> None:
    if payload.get("node_generation"):
        payload = {**payload, "registration_id": registration_id(payload["node_generation"])}
    ws.broadcast_sync(
        f"camera:{node_id}", "snapshot_available",
        {**payload, "node_id": node_id},
    )


def emit_snapshot_fetch_failed(
    ws: ConnectionManager, node_id: str, payload: dict
) -> None:
    ws.broadcast_sync(
        f"camera:{node_id}", "snapshot_fetch_failed",
        {**payload, "node_id": node_id},
    )


def emit_camera_state_changed(
    ws: ConnectionManager,
    node_id: str,
    node_generation: str,
    camera_state: str,
) -> None:
    ws.broadcast_sync(
        f"camera:{node_id}",
        "camera_state_changed",
        {
            "node_id": node_id,
            "node_generation": node_generation,
            "camera_state": camera_state,
        },
    )


def emit_timelapse_ready(ws: ConnectionManager, node_id: str, payload: dict) -> None:
    """Emitted when a timelapse render finishes (completed or failed).

    Lets the UI update live instead of polling the timelapse status.
    payload carries timelapse_id + render_status (+ file_size on success).
    """
    ws.broadcast_sync(
        f"camera:{node_id}", "timelapse_ready",
        {**payload, "node_id": node_id},
    )
