"""
Camera notification handler.

Processes MQTT messages on nodegarden/{node_id}/camera.
Triggers image fetch and updates node liveness for
camera-only nodes.

Registered as an MQTT message handler alongside
the ingestion processor and ack handler.
"""

import json
import logging
from datetime import datetime, timezone

from ..db.sqlite import SQLiteManager
from ..lifecycle import accepts_generation, active_registration
from ..ingestion.sqlite_writer import update_runtime_state_with_changes
from ..ws.events import emit_node_runtime_changed
from .event import normalize_camera_event
from .image_fetcher import ImageFetcher

log = logging.getLogger(__name__)


class CameraNotificationHandler:
    """Handles camera notification messages from MQTT."""

    def __init__(
        self,
        db: SQLiteManager,
        fetcher: ImageFetcher,
        liveness_service=None,
        ws_manager=None,
        now_fn=None,
    ):
        self._db = db
        self._fetcher = fetcher
        self._liveness = liveness_service
        self._ws = ws_manager
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    def handle_message(self, client, userdata, message) -> None:
        """Top-level MQTT handler — filters for camera topics."""
        try:
            self._process(message.topic, message.payload)
        except Exception:
            log.exception(
                "Error processing camera notification (topic=%s)",
                message.topic,
            )

    def _process(self, topic: str, raw_payload: bytes) -> None:
        parts = topic.split("/")

        # Match: nodegarden/{node_id}/camera (3 segments)
        if len(parts) != 3 or parts[2] != "camera":
            return

        node_id = parts[1]
        if node_id == "unprovisioned":
            return

        try:
            payload = json.loads(raw_payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return

        received_at = self._now_fn()
        payload = normalize_camera_event(payload, received_at)
        if payload is None:
            log.warning("Rejected malformed Camera event for %s", node_id)
            return

        # Only a valid current-generation event is contact evidence.
        now = received_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        conn = self._db.get_connection()
        node = active_registration(conn, node_id)
        if not accepts_generation(node, payload):
            log.warning("Rejected camera notification outside active generation for %s", node_id)
            return
        runtime_update = update_runtime_state_with_changes(
            conn,
            node_id,
            payload,
            now,
            node["registration_generation"],
            allow_ip=False,
        )
        if self._ws and runtime_update.runtime_event_changes:
            emit_node_runtime_changed(
                self._ws, node_id, runtime_update.runtime_event_changes
            )
        if self._liveness is not None:
            self._liveness.evaluate_node(node_id)

        # Trigger image fetch
        generation_handler = getattr(
            self._fetcher, "handle_camera_notification_for_generation", None
        )
        if generation_handler is not None:
            generation_handler(node_id, payload, node["registration_generation"])
        else:
            self._fetcher.handle_camera_notification(node_id, payload)
        log.debug("Camera notification from %s — fetch triggered", node_id)
