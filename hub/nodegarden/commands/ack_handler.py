"""
Command acknowledgment handler.

Processes messages on nodegarden/{node_id}/status which carry
command acknowledgments from nodes. Updates command records
and config sync state in SQLite.

Ack payload format:
  {"cmd": "config", "status": "applied", "config_version": N}
  {"cmd": "find", "status": "applied"}
  {"cmd": "config", "status": "rejected", "reason": "..."}
"""

import json
import logging
from datetime import datetime, timezone

from .service import bound_calibration
from ..db.sqlite import SQLiteManager
from ..flash.recovery import blocked_by_failed_reinstall
from ..lifecycle import accepts_generation, active_registration
from ..ingestion.sqlite_writer import (
    contains_runtime_facts,
    update_runtime_state_with_changes,
)
from ..ota import operations as ota_ops
from ..ws.events import (
    emit_command_status_changed,
    emit_config_sync_changed,
    emit_node_runtime_changed,
)

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AckHandler:
    """Handles command acknowledgments from MQTT status messages.

    Registered as an MQTT message handler alongside the
    ingestion processor. Filters for status topics only.
    """

    def __init__(self, db: SQLiteManager, ws_manager=None, liveness_service=None,
                 ota_events=None, ota_sessions=None, ota_admission=None):
        self._db = db
        self._ws = ws_manager
        self._liveness = liveness_service
        # OtaEventPublisher (nodegarden/ota/notifications.py), or None.
        self._ota_events = ota_events
        # OTA F1-B SessionHandler (nodegarden/ota/session.py), or None: a
        # finalization below recomputes the grant in the ack transaction and
        # the committed grant is published to the live session afterwards.
        self._ota_sessions = ota_sessions
        # OTA F1-B AdmissionService (nodegarden/ota/admission.py), or None:
        # every v1 status message (`cmd: ota` with `ota_v`) goes there whole,
        # before the legacy generation filter, since an event of a replaced
        # generation must still reach the ledger as `superseded` (§10.1.3 L4).
        self._ota_admission = ota_admission

    def handle_message(self, client, userdata, message) -> None:
        """Top-level MQTT handler for ack messages."""
        try:
            self._process(message.topic, message.payload)
        except Exception:
            log.exception(
                "Error processing ack (topic=%s)", message.topic
            )

    def _process(self, topic: str, raw_payload: bytes) -> None:
        """Parse and route status messages."""
        parts = topic.split("/")

        # Match: nodegarden/{node_id}/status (3 segments)
        # or: nodegarden/unprovisioned/{node_id}/status (4 segments)
        if len(parts) == 3 and parts[2] == "status":
            node_id = parts[1]
        elif (
            len(parts) == 4
            and parts[1] == "unprovisioned"
            and parts[3] == "status"
        ):
            node_id = parts[2]
        else:
            return  # Not a status topic

        try:
            payload = json.loads(raw_payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return

        if not isinstance(payload, dict):
            return

        cmd_type = payload.get("cmd")
        status = payload.get("status")
        if cmd_type == "ota" and "ota_v" in payload:
            # v1 (§4.5.5-§4.5.8): never the H3-B event path. Only the
            # provisioned status topic carries it; elsewhere it is dropped.
            if self._ota_admission is not None and len(parts) == 3:
                self._ota_admission.handle_status(node_id, bytes(raw_payload))
            return
        is_ack = bool(cmd_type and status)
        is_runtime_status = not cmd_type and contains_runtime_facts(payload)
        if not is_ack and not is_runtime_status:
            return

        conn = self._db.get_connection()
        node = active_registration(conn, node_id)
        if not accepts_generation(node, payload):
            log.warning("Rejected stale or uncorrelated status for %s", node_id)
            return

        if is_ack and cmd_type == "ota":
            # OTA has its own phases; the generic ack path below (where
            # 'started' is terminal) is never used for it.
            if not self._handle_ota_event(node_id, status, payload):
                return
        elif is_ack and not self._handle_ack(node_id, cmd_type, status, payload):
            return

        received_at = _now()
        runtime_update = update_runtime_state_with_changes(
            conn, node_id, payload, received_at,
            node["registration_generation"],
            allow_ip=False,
        )
        if not runtime_update.node_exists:
            return

        if self._ws and runtime_update.runtime_event_changes:
            emit_node_runtime_changed(
                self._ws, node_id, runtime_update.runtime_event_changes
            )

        if self._liveness is not None:
            self._liveness.evaluate_node(node_id)

        if is_runtime_status:
            self._observe_ota_health(node_id, payload, received_at)

    # Dispositions of a correlated OTA event: the message belongs to this
    # node's operation, so its runtime facts are processed as for any ack.
    _OTA_CORRELATED = frozenset({
        "applied", "duplicate", "out_of_order", "ignored_terminal",
        "rejected_evidence", "progress",
    })

    def _handle_ota_event(self, node_id: str, status: str,
                          payload: dict) -> bool:
        """Route one ``cmd:"ota"`` status message to the OTA operation.

        Correlation is the operation's own (command id, node, generation —
        strictly, without the legacy lenient branch) and does not depend on
        the transport row's state, so a legitimate late event is applied even
        when the transport went back to 'pending' after an ack timeout.
        """
        event = ota_ops.NODE_EVENT_ALIASES.get(status, status)
        detail = {k: v for k, v in payload.items()
                  if k not in ("cmd", "status", "command_id", "node_generation")}
        result = ota_ops.record_node_event(
            self._db, node_id=node_id, command_id=payload.get("command_id"),
            node_generation=payload.get("node_generation"), event=event,
            detail=detail, now=_now())
        if result.disposition not in self._OTA_CORRELATED:
            log.debug("Uncorrelated OTA event %r for %s (%s)",
                      status, node_id, result.disposition)
            return False
        if result.disposition == "applied":
            log.info("OTA %s: %s -> %s on %r", result.operation_id,
                     result.from_state, result.to_state, event)
            if self._ota_events is not None:
                try:
                    self._ota_events.flush()
                except Exception:
                    log.exception("OTA notifications failed")
        return True

    def _observe_ota_health(self, node_id: str, payload: dict,
                            received_at: str) -> None:
        try:
            ota_ops.observe_telemetry(self._db, node_id, payload, received_at)
        except Exception:
            log.exception("OTA health observation failed for %s", node_id)

    def _handle_ack(
        self,
        node_id: str,
        cmd_type: str,
        status: str,
        payload: dict,
    ) -> bool:
        """Process a single command ack."""
        now = _now()
        command_id = payload.get("command_id")
        if not isinstance(command_id, str) or not command_id:
            log.debug(
                "Uncorrelated ack for %s/%s — ignoring",
                node_id, cmd_type,
            )
            return False
        if status not in (
            "applied", "rejected", "started", "already_current", "captured"
        ):
            log.warning("Invalid ack status %r for command %s", status, command_id)
            return False
        if cmd_type == "camera_capture":
            capture_id = payload.get("capture_id")
            if status not in ("captured", "rejected"):
                log.warning(
                    "Invalid camera capture ack status %r for command %s",
                    status, command_id,
                )
                return False
            if status == "captured" and (
                not isinstance(capture_id, str) or not capture_id
            ):
                log.warning("Captured ack has no capture_id for %s", command_id)
                return False
        elif status == "captured":
            log.warning(
                "Captured ack used for non-camera command %s", command_id
            )
            return False

        ack_status = status
        ack_reason = payload.get("reason")
        ack_payload = {
            k: v for k, v in payload.items()
            if k not in ("cmd", "status", "reason", "command_id")
        } or None
        delivery_status = "failed" if ack_status == "rejected" else "completed"
        config_event = None
        finalized = False

        with self._db.transaction() as conn:
            cmd_row = conn.execute(
                """
                SELECT * FROM node_commands
                WHERE command_id = ? AND node_id = ? AND cmd_type = ?
                  AND generation_id = (
                      SELECT registration_generation FROM nodes
                      WHERE node_id = ? AND removed_at IS NULL
                  )
                """,
                (command_id, node_id, cmd_type, node_id),
            ).fetchone()
            if not cmd_row:
                log.debug("Ack for unknown command %s — ignoring", command_id)
                return False
            if cmd_row["delivery_status"] in (
                "completed", "failed", "expired", "superseded"
            ):
                # QoS redelivery of the same terminal ack is idempotent.  A
                # conflicting late ack never rewrites history.
                return True
            if cmd_row["delivery_status"] != "sent":
                log.debug("Ack for unsent command %s — ignoring", command_id)
                return False

            if blocked_by_failed_reinstall(conn, cmd_row):
                return False

            if cmd_type == "config":
                # Current firmware echoes version on application, but not on
                # rejection. Do not promote a different revision on an ACK
                # for a setup command, even if its command id was echoed.
                version = payload.get("config_version")
                if conn.execute(
                    "SELECT 1 FROM onboarding_requests WHERE command_id=?", (command_id,),
                ).fetchone() and (
                    status not in ("applied", "rejected")
                    or ((status == "applied" or "config_version" in payload)
                        and (type(version) is not int or version != cmd_row["config_version"]))
                    or payload.get("node_generation") != cmd_row["generation_id"]
                    or not conn.execute(
                        """SELECT 1 FROM node_config_state
                           WHERE node_id=? AND generation_id=? AND desired_config_version=?""",
                        (node_id, cmd_row["generation_id"], cmd_row["config_version"]),
                    ).fetchone()
                ):
                    return False

            if cmd_type == "calibrate_save":
                calibration = bound_calibration(conn, cmd_row)
                if (calibration is None or status not in ("applied", "rejected")
                        or payload.get("device", calibration["device_id"]) != calibration["device_id"]
                        or payload.get("node_generation", cmd_row["generation_id"]) != cmd_row["generation_id"]):
                    log.warning("Uncorrelated calibration ACK for %s", command_id)
                    return False

            changed = conn.execute(
                """
                UPDATE node_commands SET
                    delivery_status = ?, ack_status = ?, ack_reason = ?,
                    ack_payload_json = ?, acked_at = ?, terminal_at = ?,
                    ack_deadline_at = NULL, next_attempt_at = NULL,
                    failure_reason = ?
                WHERE command_id = ? AND delivery_status = 'sent'
                """,
                (
                    delivery_status,
                    ack_status,
                    ack_reason if ack_status == "rejected" else None,
                    json.dumps(ack_payload) if ack_payload else None,
                    now,
                    now,
                    ack_reason if ack_status == "rejected" else None,
                    command_id,
                ),
            ).rowcount
            if not changed:
                return False

            if cmd_type == "config":
                config_event, finalized = self._handle_config_ack(
                    conn, node_id, cmd_row, ack_status, ack_reason, now
                )
            elif cmd_type == "calibrate_save" and calibration["status"] == "pending_apply":
                # A late ACK may close its own command after invalidation.
                # Only its still-pending record can change calibration state.
                self._handle_calibrate_save_ack(conn, calibration, cmd_row, ack_status)

        log.info(
            "Command %s acked: %s/%s (cmd_type=%s)",
            command_id, delivery_status, ack_status, cmd_type,
        )

        if finalized and self._ota_sessions is not None:
            self._ota_sessions.publish_live_grant(node_id)

        # WS notification
        if self._ws:
            emit_command_status_changed(self._ws, node_id, {
                "command_id": command_id,
                "cmd_type": cmd_type,
                "delivery_status": delivery_status,
                "ack_status": ack_status,
                "ack_reason": ack_reason,
                "acked_at": now,
                "terminal_at": now,
            })
            if config_event:
                emit_config_sync_changed(self._ws, node_id, config_event)
        return True

    def _handle_config_ack(
        self,
        conn,
        node_id: str,
        cmd_row,
        ack_status: str,
        ack_reason: str | None,
        now: str,
    ) -> tuple[dict | None, bool]:
        """Update config sync state after config ack.

        Returns (config_event, finalized): ``finalized`` when this ack
        promoted the node, whose OTA grant was then recomputed in ``conn``.
        """
        config_version = cmd_row["config_version"]
        finalized = False

        state = conn.execute(
            "SELECT * FROM node_config_state WHERE node_id = ?", (node_id,)
        ).fetchone()
        if not state:
            return None, finalized

        is_current_desired = state["desired_config_version"] == config_version
        if ack_status == "applied":
            sync_status = "in_sync" if is_current_desired else state["sync_status"]
            conn.execute(
                """
                UPDATE node_config_state SET
                    last_applied_config_version = ?,
                    sync_status = ?,
                    confirmation_source = 'cmd_ack',
                    updated_at = ?
                WHERE node_id = ?
                """,
                (config_version, sync_status, now, node_id),
            )

            # Promote to 'provisioned' if all preconditions are met.
            # No-op if garden_id is not yet assigned — the PATCH endpoint
            # will pick it up later.
            from .finalize import try_finalize_onboarding
            finalized = try_finalize_onboarding(conn, node_id, now, self._ws)
            if not finalized:
                from ..alerts.evidence import reconcile_applied
                reconcile_applied(conn, node_id)

            # A node being repaired keeps its garden, so the promotion above
            # lands it straight back on 'provisioned'. Closing the recovery
            # here — on the ack, under the generation the ack was matched in —
            # means the hub only ever calls a node recovered once the node
            # itself has confirmed the configuration.
            if is_current_desired:
                from ..flash.recovery import resolve_recovery
                resolve_recovery(
                    conn, node_id, cmd_row["generation_id"], now=now)

        elif ack_status == "rejected" and is_current_desired:
            conn.execute(
                """
                UPDATE node_config_state SET
                    last_rejected_config_version = ?,
                    sync_status = 'rejected',
                    updated_at = ?
                WHERE node_id = ?
                """,
                (config_version, now, node_id),
            )

        ncs = conn.execute(
            "SELECT * FROM node_config_state WHERE node_id = ?", (node_id,)
        ).fetchone()
        if not ncs:
            return None, finalized
        return {
            "desired_version": ncs["desired_config_version"],
            "sent_version": ncs["last_sent_config_version"],
            "applied_version": ncs["last_applied_config_version"],
            "rejected_version": ncs["last_rejected_config_version"],
            "reject_reason": (
                ack_reason
                if ack_status == "rejected" and is_current_desired
                else None
            ),
            "sync_status": ncs["sync_status"],
            "confirmation_source": ncs["confirmation_source"],
        }, finalized

    @staticmethod
    def _handle_calibrate_save_ack(conn, record, command, status: str) -> None:
        """The binding, pending check and both writes share the ACK transaction."""
        if status == "applied":
            # The unique active slot also covers a reinstall's exact source
            # record. Its successor belongs to the new generation.
            conn.execute(
                """
                UPDATE calibration_records SET status = 'superseded'
                WHERE node_id = ? AND device_id = ? AND status = 'active'
                  AND (calibration_id = ? OR calibration_id IN (
                      SELECT calibration_id FROM calibration_record_lifecycles
                      WHERE generation_id = ?
                  ))
                """,
                (command["node_id"], record["device_id"],
                 record["restored_from_calibration_id"], command["generation_id"]),
            )
        changed = conn.execute(
            """UPDATE calibration_records SET status = ?
               WHERE calibration_id = ? AND status = 'pending_apply'""",
            ("active" if status == "applied" else "invalid", record["calibration_id"]),
        ).rowcount
        if changed != 1:
            raise RuntimeError("Calibration changed during ACK transaction")
