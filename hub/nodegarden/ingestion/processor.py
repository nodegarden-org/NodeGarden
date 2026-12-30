"""
MQTT ingestion processor.

The main message handler registered on the MQTT client.
Processes incoming payloads through the 4-step pipeline
defined in influxdb_measurement_design.md:

  Step 1: Classify (error / calibration / measurement / bare status)
  Step 2: Route to primary destination
  Step 3: Write secondary data (diagnostics, battery)
  Step 4: Always update SQLite node_runtime_state

Error isolation (from HUB_FAILURE_HANDLING.md):
  Level 1: Envelope failure — bad topic/JSON → log, skip entire message
  Level 2: Partial payload failure — one bad field → skip that part,
           process the rest
  Level 3: Unknown node_id — log, skip (don't auto-create from telemetry)
"""

import json
import logging
import math
import time
from datetime import datetime, timezone
from enum import Enum

from ..db.influxdb import InfluxDBClient
from ..db.sqlite import SQLiteManager
from ..lifecycle import accepts_generation, active_registration
from .influx_writer import (
    _ts_nanoseconds,
    build_calibration_stream,
    build_node_battery,
    build_node_diagnostics,
    build_sensor_data,
)
from ..ota.operations import observe_telemetry as observe_ota_telemetry
from .router import ParsedTopic, TopicType, parse_topic
from .sqlite_writer import update_runtime_state_with_changes, write_error_event

log = logging.getLogger(__name__)


class PayloadType(Enum):
    ERROR = "error"
    CALIBRATION = "calibration"
    MEASUREMENT = "measurement"
    BARE_STATUS = "bare_status"


def _classify(payload: dict) -> PayloadType:
    """Classify payload into one of four types (mutually exclusive).

    A measurement payload may legitimately carry NO ``value``: an uncalibrated
    pH/EC probe or an unscaled analog device publishes ``raw`` as hardware
    evidence with no semantic reading attached. That is still a measurement —
    it must be stored and shown — so ``raw`` also qualifies.
    """
    if "error" in payload:
        return PayloadType.ERROR
    if payload.get("calibrating") is True:
        return PayloadType.CALIBRATION
    if "value" in payload or "raw" in payload:
        return PayloadType.MEASUREMENT
    return PayloadType.BARE_STATUS


def _semantic_value(payload: dict) -> float | None:
    """Return the payload's semantic value, or None when it has none."""
    value = payload.get("value")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _resolve_timestamp(payload: dict) -> tuple[int, str, bool]:
    """Return storage time, ISO time and whether both represent receipt only."""
    # Boot seconds have no boot identifier in measurement payloads. A node
    # registration survives reboots, so it cannot establish a common clock.
    receipt_time = payload.get("time_relative") is True or "ts" not in payload
    ts_unix = time.time() if receipt_time else float(payload["ts"])

    ts_ns = _ts_nanoseconds(ts_unix)
    ts_iso = datetime.fromtimestamp(ts_unix, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    return ts_ns, ts_iso, receipt_time


class IngestionProcessor:
    """Processes incoming MQTT measurement messages.

    Registered as a message handler on the MQTT client.
    Runs on the MQTT network thread — must be non-blocking.
    InfluxDB writes that fail are logged and dropped.
    SQLite writes that fail are logged and dropped.
    The ingestion loop must never crash.
    """

    def __init__(
        self,
        db: SQLiteManager,
        influxdb: InfluxDBClient,
        ws_manager=None,
        calibration_sessions=None,
        alert_evaluator=None,
        liveness_service=None,
    ):
        self._db = db
        self._influxdb = influxdb
        self._ws = ws_manager
        self._cal = calibration_sessions
        self._alerts = alert_evaluator
        self._liveness = liveness_service

    def handle_message(self, client, userdata, message) -> None:
        """Top-level MQTT message handler.

        Level 1 exception handler — catches everything so the
        MQTT loop never dies.
        """
        try:
            self._process(message.topic, message.payload)
        except Exception:
            log.exception(
                "Unhandled error in ingestion (topic=%s)", message.topic
            )

    def _process(self, topic: str, raw_payload: bytes) -> None:
        """Parse topic and payload, route through the pipeline."""

        # ── Level 1: Envelope validation ───────────────────────
        parsed = parse_topic(topic)
        if parsed is None:
            log.debug("Ignoring unrecognized topic: %s", topic)
            return

        # Only process measurement topics in this pipeline
        if parsed.topic_type != TopicType.MEASUREMENT:
            # Status, camera, discovery are handled by other
            # handlers (to be implemented in later steps)
            return

        # Parse JSON
        try:
            payload = json.loads(raw_payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            log.warning(
                "Invalid JSON from %s on %s: %s",
                parsed.node_id, topic, e,
            )
            return

        if not isinstance(payload, dict):
            log.warning(
                "Payload is not an object from %s on %s",
                parsed.node_id, topic,
            )
            return

        node_id = parsed.node_id
        measurement_id = parsed.measurement_id

        # ── Resolve timestamp ──────────────────────────────────
        received_at = datetime.now(timezone.utc)
        received_at_iso = received_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        ts_ns, ts_iso, receipt_time = _resolve_timestamp(payload)

        # ── Level 3: Check if node exists ──────────────────────
        #
        # We update runtime state (Step 4) first — if the node
        # doesn't exist, the UPDATE returns 0 rows and we skip.
        runtime_update = None
        try:
            conn = self._db.get_connection()
            node = active_registration(conn, node_id)
            if not accepts_generation(node, payload):
                log.warning(
                    "Rejected telemetry outside active generation for %s", node_id
                )
                return
            generation_id = node["registration_generation"]
            runtime_update = update_runtime_state_with_changes(
                conn,
                node_id,
                payload,
                received_at_iso,
                generation_id,
                allow_ip=False,
            )
            node_exists = runtime_update.node_exists
        except Exception:
            log.exception(
                "SQLite error updating runtime state for %s", node_id
            )
            # Lifecycle validation is unavailable, so fail closed: a removed
            # registration must never leak into retained telemetry.
            return

        if not node_exists:
            log.debug(
                "Unknown node_id %s on topic %s — skipping",
                node_id, topic,
            )
            return

        if runtime_update is not None and self._ws:
            changes = runtime_update.runtime_event_changes
            if changes:
                from ..ws.events import emit_node_runtime_changed
                emit_node_runtime_changed(self._ws, node_id, changes)

        if self._liveness is not None:
            self._liveness.evaluate_node(node_id)

        # OTA health evidence: only messages carrying the planned F1 boot_id
        # and uptime_s are considered (none today). Never blocks ingestion.
        try:
            observe_ota_telemetry(self._db, node_id, payload, received_at_iso)
        except Exception:
            log.exception("OTA health observation failed for %s", node_id)

        # ── Step 1: Classify ───────────────────────────────────
        payload_type = _classify(payload)

        # ── Step 2: Primary destination ────────────────────────
        self._write_primary(
            payload_type, node_id, measurement_id, payload, ts_ns, ts_iso,
            generation_id, receipt_time, received_at,
        )

        # ── Step 3: Secondary data ─────────────────────────────
        # (Not for calibration — calibration payloads have no
        # diagnostics or battery data)
        if payload_type != PayloadType.CALIBRATION:
            self._write_secondary(node_id, payload, ts_ns, ts_iso, generation_id)

    def _write_primary(
        self,
        payload_type: PayloadType,
        node_id: str,
        measurement_id: str,
        payload: dict,
        ts_ns: int,
        ts_iso: str,
        generation_id: str,
        receipt_time: bool,
        received_at: datetime,
    ) -> None:
        """Step 2: Route to primary destination + emit WS events."""

        if payload_type == PayloadType.MEASUREMENT:
            # JSON booleans are not numeric measurements, even though
            # float(False) would produce a plausible zero.
            if isinstance(payload.get("value"), bool):
                return
            # A sample cannot have been taken after it reached the Hub.
            # Treat it like a buffered sample for both storage and alerts.
            received_ns = _ts_nanoseconds(received_at.timestamp())
            if not receipt_time and ts_ns > received_ns:
                ts_ns = received_ns
                ts_iso = received_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                receipt_time = True

            # → InfluxDB sensor_data
            try:
                line = build_sensor_data(
                    node_id, measurement_id, payload, ts_ns, generation_id,
                    receipt_time=receipt_time,
                )
                if line:
                    self._influxdb.write_points(line)
            except Exception:
                log.exception(
                    "Failed to write sensor_data for %s/%s",
                    node_id, measurement_id,
                )

            semantic = _semantic_value(payload)

            # → WebSocket data:{node_id}
            if self._ws:
                from ..ws.events import emit_sensor_reading
                # Keep the established second-resolution event clock. A reading
                # can be matched to the inventory only at its storage time.
                seconds, fraction = divmod(ts_ns, 1_000_000_000)
                reading_time = None
                if fraction:
                    stamp = datetime.fromtimestamp(seconds, tz=timezone.utc)
                    reading_time = f"{stamp:%Y-%m-%dT%H:%M:%S}.{fraction:09d}Z"
                emit_sensor_reading(
                    self._ws, node_id, measurement_id,
                    semantic,
                    str(payload.get("unit", "")),
                    payload.get("raw"),
                    bool(payload.get("uncalibrated", False)),
                    bool(payload.get("unscaled", False)),
                    payload.get("runtime_mode"),
                    ts_iso, generation_id=generation_id, reading_time=reading_time,
                )

            # → Alert evaluator (after the WS event so UI gets reading first)
            #
            # GUARDRAIL: a payload with no semantic value carries raw ADC
            # evidence only. Feeding that to a threshold rule would compare an
            # ADC count against a pH/EC/% threshold and fire a false alert, so
            # uninterpreted readings never reach the evaluator.
            if (self._alerts and semantic is not None and math.isfinite(semantic)
                    and not payload.get("uncalibrated") and not payload.get("unscaled")):
                try:
                    self._alerts.evaluate_measurement(
                        node_id, measurement_id, semantic, ts_iso,
                        generation_id=generation_id, receipt_time=receipt_time,
                        unit=payload["unit"] if isinstance(payload.get("unit"), str) else "",
                    )
                except Exception:
                    log.exception(
                        "Alert evaluation crashed for %s/%s",
                        node_id, measurement_id,
                    )

        elif payload_type == PayloadType.ERROR:
            # → SQLite node_events
            try:
                conn = self._db.get_connection()
                if not write_error_event(
                    conn, node_id, measurement_id, payload, ts_iso, generation_id
                ):
                    return
            except Exception:
                log.exception(
                    "Failed to write error event for %s/%s",
                    node_id, measurement_id,
                )

            # → WebSocket data:{node_id}
            if self._ws:
                from ..ws.events import emit_sensor_error
                emit_sensor_error(
                    self._ws, node_id, measurement_id,
                    payload.get("error", "unknown"), ts_iso,
                )

        elif payload_type == PayloadType.CALIBRATION:
            # → InfluxDB calibration_stream
            try:
                line = build_calibration_stream(
                    node_id, measurement_id, payload, ts_ns, generation_id
                )
                if line:
                    self._influxdb.write_points(line)
            except Exception:
                log.exception(
                    "Failed to write calibration_stream for %s/%s",
                    node_id, measurement_id,
                )

            # → Session manager (stability detection + WS events)
            raw = payload.get("raw")
            if self._cal and raw is not None:
                ts_unix = ts_ns / 1_000_000_000
                sess, stability_changed = self._cal.add_sample(
                    node_id, measurement_id, int(raw), ts_unix, generation_id
                )
                if sess and self._ws:
                    from ..ws.events import (
                        emit_calibration_sample,
                        emit_calibration_stability,
                    )
                    emit_calibration_sample(self._ws, node_id, {
                        "node_id": node_id,
                        "session_id": sess.session_id,
                        "device_id": sess.device_id,
                        "raw": int(raw),
                        "time": ts_iso,
                    })
                    if stability_changed:
                        emit_calibration_stability(self._ws, node_id, {
                            "node_id": node_id,
                            "is_stable": sess.stability.is_stable,
                            "drift_percent": sess.stability.drift_percent,
                            "stable_since": sess.stability.stable_since,
                            "stable_mean": sess.stability.stable_mean,
                            "stable_stddev": sess.stability.stable_stddev,
                        })

        # BARE_STATUS has no primary InfluxDB write

    def _write_secondary(
        self,
        node_id: str,
        payload: dict,
        ts_ns: int,
        ts_iso: str,
        generation_id: str,
    ) -> None:
        """Step 3: Write diagnostics and battery data + WS events."""

        # Diagnostics
        diag = payload.get("diagnostics")
        if diag and isinstance(diag, dict):
            rssi = payload.get("rssi")
            try:
                line = build_node_diagnostics(
                    node_id, diag, rssi, ts_ns, generation_id
                )
                if line:
                    self._influxdb.write_points(line)
            except Exception:
                log.exception(
                    "Failed to write diagnostics for %s", node_id
                )

            if self._ws:
                from ..ws.events import emit_diagnostics_update
                emit_diagnostics_update(
                    self._ws, node_id, diag, rssi, ts_iso,
                    rssi_provided="rssi" in payload,
                )

        # Battery
        has_battery = "battery" in payload or "usb_present" in payload
        if has_battery:
            try:
                line = build_node_battery(node_id, payload, ts_ns, generation_id)
                if line:
                    self._influxdb.write_points(line)
            except Exception:
                log.exception(
                    "Failed to write battery data for %s", node_id
                )

            if self._ws:
                from ..ws.events import emit_battery_update
                emit_battery_update(
                    self._ws, node_id, payload, ts_iso
                )
