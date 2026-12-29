"""Dedicated provisioned Runtime Status MQTT ingestion."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from ..camera.network import UnsafeCameraAddress, normalize_camera_ipv4
from ..db.sqlite import SQLiteManager
from ..lifecycle import accepts_generation, active_registration
from ..ws.events import (
    emit_camera_state_changed,
    emit_node_runtime_changed,
)
from .sqlite_writer import update_runtime_state_with_changes


log = logging.getLogger(__name__)

CAMERA_STATES = {"not_supported", "ready", "failed"}
CAMERA_FAILURE_CODES = {
    "psram_required",
    "sensor_not_detected",
    "driver_init_failed",
    "unsupported_profile",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_runtime_status(payload: object) -> dict | None:
    """Validate and normalize the complete provisioned status shape."""
    if not isinstance(payload, dict):
        return None
    generation = payload.get("node_generation")
    camera = payload.get("camera")
    if not isinstance(generation, str) or not generation:
        return None
    if not isinstance(camera, dict):
        return None
    try:
        ip = normalize_camera_ipv4(payload.get("ip"))
    except UnsafeCameraAddress:
        return None

    state = camera.get("state")
    sensor = camera.get("sensor")
    failure = camera.get("failure_code")
    if state not in CAMERA_STATES:
        return None
    if sensor is not None and (
        not isinstance(sensor, str) or not sensor or len(sensor) > 64
    ):
        return None
    if failure is not None and failure not in CAMERA_FAILURE_CODES:
        return None
    if state == "ready" and (sensor is None or failure is not None):
        return None
    if state == "not_supported" and (sensor is not None or failure is not None):
        return None
    if state == "failed" and failure is None:
        return None

    return {
        "node_generation": generation,
        "ip": ip,
        "camera": {
            "state": state,
            "sensor": sensor,
            "failure_code": failure,
        },
    }


class RuntimeStatusHandler:
    """Accept current-generation status from provisioned active nodes only."""

    def __init__(self, db: SQLiteManager, ws_manager=None, liveness_service=None):
        self._db = db
        self._ws = ws_manager
        self._liveness = liveness_service

    def handle_message(self, client, userdata, message) -> None:
        try:
            self._process(message.topic, message.payload)
        except Exception:
            log.exception("Error processing Runtime Status (topic=%s)", message.topic)

    def _process(self, topic: str, raw_payload: bytes) -> None:
        parts = topic.split("/")
        if len(parts) != 3 or parts[0] != "nodegarden" or parts[2] != "runtime_status":
            return
        node_id = parts[1]
        if node_id == "unprovisioned":
            return
        try:
            raw = json.loads(raw_payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        payload = normalize_runtime_status(raw)
        if payload is None:
            log.warning("Rejected malformed Runtime Status for %s", node_id)
            return

        conn = self._db.get_connection()
        node = active_registration(conn, node_id)
        if (
            node is None
            or node["provisioning_state"] != "provisioned"
            or not accepts_generation(node, payload)
        ):
            log.warning("Rejected Runtime Status outside active provisioned generation for %s", node_id)
            return

        received_at = _now()
        update = update_runtime_state_with_changes(
            conn,
            node_id,
            payload,
            received_at,
            node["registration_generation"],
        )
        if not update.node_exists:
            return
        conn.execute(
            "UPDATE node_runtime_state SET runtime_status_observed_at = ? "
            "WHERE node_id = ? AND generation_id = ?",
            (received_at, node_id, node["registration_generation"]),
        )

        if self._ws and update.runtime_event_changes:
            emit_node_runtime_changed(self._ws, node_id, update.runtime_event_changes)
        if self._ws and "camera_state" in update.changed_fields:
            emit_camera_state_changed(
                self._ws,
                node_id,
                node["registration_generation"],
                payload["camera"]["state"],
            )
        if self._liveness is not None:
            self._liveness.evaluate_node(node_id)

        log.info(
            "Accepted Runtime Status for %s generation=%s camera=%s",
            node_id,
            node["registration_generation"],
            payload["camera"]["state"],
        )
