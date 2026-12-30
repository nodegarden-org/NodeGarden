"""
Command delivery engine.

Background task that picks up pending commands from SQLite
and publishes them via MQTT. Runs as an asyncio task started
during FastAPI lifespan.

Delivery rules (from api_endpoints.md):
- Wired nodes: publish immediately when pending
- Battery nodes: consent-based (TODO Phase 1b)
- Queue prioritization for batch delivery
- Config/OTA always last (restart expected)
- image_ack bypasses queue entirely
"""

import asyncio
import json
import logging
import threading
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

from ..db.sqlite import SQLiteManager
from ..flash.recovery import blocked_by_failed_reinstall, calibration_replay_ready
from ..lifecycle import active_registration
from ..mqtt.client import MQTTClient
from ..ota import admission as ota_admission
from ..ota import operations as ota_ops
from ..ota import protocol as ota_protocol
from ..ota.policy import DEFAULT_POLICY as OTA_DEFAULT_POLICY
from ..ws.events import emit_command_status_changed, emit_config_sync_changed
from .service import (
    ACK_TIMEOUT_SECONDS,
    FIRMWARE_SUPPORTED_COMMANDS,
    UNPROVISIONED_STATES,
    iso,
    retry_backoff,
    utc_now,
)

log = logging.getLogger(__name__)

# Delivery poll interval (seconds)
POLL_INTERVAL = 2

# Command priority (lower = delivered first)
_PRIORITY = {
    "find": 1,
    "camera_capture": 2,
    "on_demand": 3,
    "calibrate": 4,
    "calibrate_save": 5,
    "calibrate_abort": 6,
    "sleep": 7,
    "config": 8,
    "ota": 9,
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_mqtt_payload(
    cmd_type: str,
    payload_json: str | None,
    config_version: int | None,
    config_body: str | None,
    ntp_sync_interval: int | None,
    node_generation: str | None = None,
) -> dict:
    """Build the MQTT command payload for a command.

    The hub wraps the canonical body with delivery envelope
    fields (cmd, config_version, ntp_sync_interval).
    """
    if cmd_type == "config" and config_body:
        body = json.loads(config_body)
        envelope = {"cmd": "config", "config_version": config_version}
        if ntp_sync_interval is not None:
            envelope["ntp_sync_interval"] = ntp_sync_interval
        envelope.update(body)
        if node_generation:
            envelope["node_generation"] = node_generation
        return envelope

    if payload_json:
        payload = json.loads(payload_json)
        payload["cmd"] = cmd_type
        if node_generation:
            payload["node_generation"] = node_generation
        return payload

    result = {"cmd": cmd_type}
    if node_generation:
        result["node_generation"] = node_generation
    return result


def _resolve_topic(node_id: str, provisioning_state: str,
                   config_confirmed: bool = False) -> str:
    """Determine the MQTT cmd topic for a node.

    A node still in onboarding whose configuration of the current
    registration is confirmed (``_config_confirmed``) has left the
    unprovisioned topic: it subscribes to its permanent one, and the Hub must
    not send to the unprovisioned topic any more (ARCHITECTURE_HAPPY_PATH.md,
    "Provisioning confirmation fallback"; issue #48, R4e).
    """
    if provisioning_state in UNPROVISIONED_STATES and not config_confirmed:
        return f"nodegarden/unprovisioned/{node_id}/cmd"
    return f"nodegarden/{node_id}/cmd"


def _config_confirmed(conn, node_id: str) -> bool:
    """A configuration of the node's current registration generation was
    confirmed applied (an applied ACK, or the node's own live hello): the
    node provisioned itself and left the unprovisioned command topic. The
    config state is generation-scoped (a reassociation or a reinstall
    recovery starts it empty), so an earlier lifecycle never counts."""
    return conn.execute(
        """SELECT 1 FROM node_config_state ncs JOIN nodes n USING (node_id)
            WHERE ncs.node_id = ? AND ncs.generation_id = n.registration_generation
              AND ncs.last_applied_config_version IS NOT NULL""",
        (node_id,),
    ).fetchone() is not None


class DeliveryEngine:
    """Background command delivery engine.

    Polls SQLite for pending commands and delivers them via MQTT.
    """

    def __init__(
        self,
        db: SQLiteManager,
        mqtt: MQTTClient,
        ws_manager=None,
        firmware_store=None,
        hub_base_url: str = "http://nodegarden.local:8000",
        *,
        ota_gate=None,
        ota_policy=None,
        hub_started_at: datetime | None = None,
        ota_events=None,
    ):
        self._db = db
        self._mqtt = mqtt
        self._ws = ws_manager
        self._firmware_store = firmware_store
        self._hub_base_url = hub_base_url.rstrip("/")
        # OTA operations (H3-B2). The production gate is the only default;
        # nothing in the hub passes another one.
        self._ota_gate = ota_gate or ota_ops.PRODUCTION_GATE
        self._ota_policy = ota_policy or OTA_DEFAULT_POLICY
        # When this hub process began listening. OTA deadlines past dispatch
        # are deferred for the policy's grace after it (set by start()).
        self._hub_started_at = hub_started_at
        # OtaEventPublisher (nodegarden/ota/notifications.py), or None.
        self._ota_events = ota_events
        self._running = False
        self._task: asyncio.Task | None = None
        self._delivery_lock = threading.Lock()

    async def start(self) -> None:
        """Start the delivery loop as a background task."""
        if self._hub_started_at is None:
            self._hub_started_at = utc_now()
        self._running = True
        self._task = asyncio.create_task(self._delivery_loop())
        log.info("Command delivery engine started")

    async def stop(self) -> None:
        """Stop the delivery loop."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        log.info("Command delivery engine stopped")

    async def _delivery_loop(self) -> None:
        """Main polling loop."""
        while self._running:
            try:
                self._deliver_pending()
            except Exception:
                log.exception("Error in delivery loop")
            await asyncio.sleep(POLL_INTERVAL)

    def _deliver_pending(self) -> None:
        """Expire/time out commands, then deliver contact-eligible intents."""
        if not self._delivery_lock.acquire(blocking=False):
            return
        try:
            self._deliver_pending_locked()
        finally:
            self._flush_ota_events()
            self._delivery_lock.release()

    def _flush_ota_events(self) -> None:
        """Announce OTA state changes recorded since the last tick — by this
        engine, the ack handler, the API or a lifecycle trigger alike."""
        if self._ota_events is None:
            return
        try:
            self._ota_events.flush()
        except Exception:
            log.exception("OTA notifications failed")

    def _deliver_pending_locked(self) -> None:
        conn = self._db.get_connection()
        self._fail_unsupported(conn)
        self._reconcile_timeouts(conn)
        self._reconcile_ota()

        # Get all pending commands with node info
        rows = conn.execute(
            """
            SELECT nc.*, n.provisioning_state,
                   COALESCE(nrs.power_policy, 'wired') AS power_policy,
                   COALESCE(nrs.connectivity_status, 'unknown')
                       AS connectivity_status
            FROM node_commands nc
            JOIN nodes n ON nc.node_id = n.node_id
            LEFT JOIN node_runtime_state nrs ON nc.node_id = nrs.node_id
            WHERE nc.delivery_status = 'pending'
              AND n.removed_at IS NULL
              AND (nc.generation_id = n.registration_generation
                   OR (n.generation_required = 0 AND nc.generation_id IS NULL))
              AND (nc.expires_at IS NULL OR nc.expires_at > ?)
              AND (nc.next_attempt_at IS NULL OR nc.next_attempt_at <= ?)
            ORDER BY nc.node_id, nc.created_at ASC
            """,
            (_now(), _now()),
        ).fetchall()

        if not rows:
            return

        # Group by node_id and sort by priority
        by_node: dict[str, list] = {}
        for row in rows:
            by_node.setdefault(row["node_id"], []).append(row)

        for node_id, commands in by_node.items():
            # Sort by priority
            commands.sort(
                key=lambda c: _PRIORITY.get(c["cmd_type"], 99)
            )

            # Contact, not power policy, is the delivery gate.  Battery and
            # backup nodes can receive their durable queue while online.
            if commands[0]["connectivity_status"] != "online":
                continue
            if not self._mqtt.is_connected:
                continue

            # While this node has an unresolved OTA operation, commands that
            # would change what it runs or persists wait (they stay pending
            # and keep their own expiry). Without one — always, in production
            # today — nothing here changes.
            ota_hold = ota_ops.unresolved_operation(conn, node_id) is not None
            for cmd_row in commands:
                if ota_hold and \
                        cmd_row["cmd_type"] in ota_ops.OTA_CONFLICTING_COMMANDS:
                    continue
                if not calibration_replay_ready(conn, cmd_row):
                    continue
                self._deliver_one(conn, cmd_row)

    def _fail_unsupported(self, conn) -> None:
        placeholders = ",".join("?" for _ in FIRMWARE_SUPPORTED_COMMANDS)
        rows = conn.execute(
            f"""
            SELECT command_id, node_id, cmd_type FROM node_commands
            WHERE delivery_status IN ('pending', 'sent')
              AND cmd_type NOT IN ({placeholders})
            """,
            tuple(sorted(FIRMWARE_SUPPORTED_COMMANDS)),
        ).fetchall()
        now = _now()
        for row in rows:
            changed = conn.execute(
                """
                UPDATE node_commands SET delivery_status = 'failed',
                    failure_reason = 'firmware_not_supported', terminal_at = ?,
                    ack_deadline_at = NULL, next_attempt_at = NULL
                WHERE command_id = ? AND delivery_status IN ('pending', 'sent')
                """,
                (now, row["command_id"]),
            ).rowcount
            if changed and self._ws:
                emit_command_status_changed(self._ws, row["node_id"], {
                    "command_id": row["command_id"],
                    "cmd_type": row["cmd_type"],
                    "delivery_status": "failed",
                    "ack_status": None,
                    "failure_reason": "firmware_not_supported",
                    "terminal_at": now,
                })

    def _reconcile_timeouts(self, conn) -> None:
        """Apply overall expiry and ack timeout/retry transitions."""
        now = _now()
        # An expired OTA transport decides its operation's outcome (expired
        # or unknown). Right after a restart the hub may still receive the
        # evidence it missed, so OTA expiry waits for the same grace as the
        # OTA phase deadlines. Other commands are unaffected.
        ota_clause = " AND cmd_type <> 'ota'" if self._ota_grace_active() else ""
        expired = conn.execute(
            f"""
            SELECT command_id, node_id, cmd_type FROM node_commands
            WHERE delivery_status IN ('pending', 'sent')
              AND expires_at IS NOT NULL AND expires_at <= ?{ota_clause}
            """,
            (now,),
        ).fetchall()
        for row in expired:
            changed = conn.execute(
                """
                UPDATE node_commands
                SET delivery_status = 'expired', failure_reason = 'command_expired',
                    ack_deadline_at = NULL, next_attempt_at = NULL, terminal_at = ?
                WHERE command_id = ? AND delivery_status IN ('pending', 'sent')
                """,
                (now, row["command_id"]),
            ).rowcount
            if changed and self._ws:
                emit_command_status_changed(self._ws, row["node_id"], {
                    "command_id": row["command_id"],
                    "cmd_type": row["cmd_type"],
                    "delivery_status": "expired",
                    "ack_status": None,
                    "failure_reason": "command_expired",
                    "terminal_at": now,
                })

        timed_out = conn.execute(
            """
            SELECT command_id, node_id, cmd_type, delivery_attempts
            FROM node_commands
            WHERE delivery_status = 'sent'
              AND ack_deadline_at IS NOT NULL AND ack_deadline_at <= ?
              AND (expires_at IS NULL OR expires_at > ?)
            """,
            (now, now),
        ).fetchall()
        for row in timed_out:
            next_at = iso(
                utc_now() + timedelta(
                    seconds=retry_backoff(row["delivery_attempts"])
                )
            )
            changed = conn.execute(
                """
                UPDATE node_commands
                SET delivery_status = 'pending', failure_reason = 'ack_timeout',
                    ack_deadline_at = NULL, next_attempt_at = ?
                WHERE command_id = ? AND delivery_status = 'sent'
                """,
                (next_at, row["command_id"]),
            ).rowcount
            if changed and self._ws:
                emit_command_status_changed(self._ws, row["node_id"], {
                    "command_id": row["command_id"],
                    "cmd_type": row["cmd_type"],
                    "delivery_status": "pending",
                    "ack_status": None,
                    "failure_reason": "ack_timeout",
                    "next_attempt_at": next_at,
                })

    # ── OTA operations (H3-B2) ─────────────────────────────────

    def _ota_grace_active(self) -> bool:
        if self._hub_started_at is None:
            return False
        grace = timedelta(seconds=self._ota_policy.post_restart_grace_seconds)
        return utc_now() < self._hub_started_at + grace

    def _reconcile_ota(self) -> None:
        """Apply OTA phase deadlines. Isolated: a failure here is logged and
        never stops the delivery of any other command."""
        try:
            changes = ota_ops.reconcile_deadlines(
                self._db, now=utc_now(), hub_started_at=self._hub_started_at,
                policy=self._ota_policy)
        except Exception:
            log.exception("OTA deadline reconciliation failed")
            return
        for change in changes:
            log.info("OTA operation %s: %s -> %s (deadline)",
                     change["operation_id"], change["from_state"],
                     change["to_state"])

    def _prepare_ota(self, conn, cmd_row) -> dict | None:
        """The payload for one OTA transport row, or None to not send now.

        In order: the row must belong to a queued or dispatched operation;
        both OTA gates must be open for the node; no other command of the
        node may be awaiting its ack; the bound artifact must verify. Only
        then is the dispatch intent committed — before the publish, so a
        crash anywhere after this point leaves an operation that can no
        longer be called safely expired. The intent transaction and the
        final check both refuse a transport whose dispatch TTL has passed
        by then (verification can take that long).
        """
        command_id = cmd_row["command_id"]
        node_id = cmd_row["node_id"]
        operation = conn.execute(
            "SELECT * FROM ota_operations WHERE command_id = ?", (command_id,)
        ).fetchone()
        if operation is None:
            # No bound artifact exists for this row; it can never be sent.
            now = _now()
            changed = conn.execute(
                """UPDATE node_commands SET delivery_status = 'failed',
                       failure_reason = 'ota_operation_missing',
                       terminal_at = ?, ack_deadline_at = NULL,
                       next_attempt_at = NULL
                   WHERE command_id = ? AND delivery_status = 'pending'""",
                (now, command_id),
            ).rowcount
            if changed and self._ws:
                emit_command_status_changed(self._ws, node_id, {
                    "command_id": command_id, "cmd_type": "ota",
                    "delivery_status": "failed", "ack_status": None,
                    "failure_reason": "ota_operation_missing",
                    "terminal_at": now,
                })
            return None
        if operation["state"] not in ("queued", "dispatched"):
            return None
        node = active_registration(conn, node_id)
        # A v1 operation goes through the operation-relative gate on the live
        # session (§4.4 (4), §6.7); a legacy one keeps the node-only gate.
        v1 = operation["protocol_v"] == 1
        if node is None or not self._ota_gate.global_enabled():
            return None
        if v1 and not ota_admission.ota_dispatch_eligible(
                conn, node, operation, self._ota_gate, utc_now()):
            return None
        if not v1 and not self._ota_gate.node_capable(conn, node):
            return None
        in_flight = conn.execute(
            "SELECT 1 FROM node_commands WHERE node_id = ? "
            "AND delivery_status = 'sent' AND cmd_type <> 'ota' LIMIT 1",
            (node_id,),
        ).fetchone()
        if in_flight is not None:
            return None     # the reboot waits for answers already owed

        problem = ota_ops.verify_bound_artifact(self._firmware_store, operation)
        if problem == ota_ops.ARTIFACT_NOT_NOW:
            log.warning("OTA %s: artifact cannot be verified now; holding",
                        operation["operation_id"])
            return None
        if problem is not None:
            if ota_ops.fail_before_dispatch(
                    self._db, operation["operation_id"], problem,
                    now=utc_now(), policy=self._ota_policy):
                log.error("OTA %s failed before dispatch: %s",
                          operation["operation_id"], problem)
            else:
                # Possibly sent already: no redelivery of an artifact the hub
                # cannot vouch for, and no failure claim — the deadline turns
                # the silence into 'unknown'.
                log.error("OTA %s not redelivered: %s",
                          operation["operation_id"], problem)
            return None

        if not ota_ops.mark_dispatch_attempt(
                self._db, operation["operation_id"], now=utc_now(),
                gate=self._ota_gate, policy=self._ota_policy):
            return None
        # B3.5: a removal, re-registration or the dispatch TTL may have
        # landed since the intent committed. Read-only and no transaction
        # held: the publish that follows is a network call.
        if not ota_ops.still_dispatchable(conn, operation["operation_id"],
                                          now=utc_now()):
            log.warning("OTA %s: no longer dispatchable after intent; "
                        "not published", operation["operation_id"])
            return None
        if v1:
            # A new grant or hello can also land after the intent commits.
            if not ota_admission.ota_dispatch_eligible(
                    conn, node, operation, self._ota_gate, utc_now()):
                return None
            return ota_admission.v1_command(operation, self._hub_base_url)
        return ota_ops.delivery_payload(operation, self._hub_base_url)

    def _deliver_one(self, conn, cmd_row) -> None:
        """Deliver a single command via MQTT."""
        if blocked_by_failed_reinstall(conn, cmd_row):
            return
        node_id = cmd_row["node_id"]
        command_id = cmd_row["command_id"]
        cmd_type = cmd_row["cmd_type"]

        # For config commands, fetch the config body
        config_body = None
        ntp_sync_interval = None

        if cmd_type == "config" and cmd_row["config_version"]:
            rev = conn.execute(
                "SELECT payload_json FROM node_config_revisions "
                "WHERE node_id = ? AND config_version = ?",
                (node_id, cmd_row["config_version"]),
            ).fetchone()
            config_body = rev["payload_json"] if rev else None

            # Inject NTP sync interval from hub_settings
            ntp_row = conn.execute(
                "SELECT value_json FROM hub_settings "
                "WHERE setting_key = 'ntp_sync_interval_wired'"
            ).fetchone()
            if ntp_row:
                ntp_sync_interval = json.loads(ntp_row["value_json"])

        # OTA commands are built from their operation alone: the artifact is
        # bound at creation and never re-resolved (no "current" firmware).
        if cmd_type == "ota":
            mqtt_payload = self._prepare_ota(conn, cmd_row)
            if mqtt_payload is None:
                return
        else:
            # Build MQTT payload for non-OTA commands
            mqtt_payload = _build_mqtt_payload(
                cmd_type,
                cmd_row["payload_json"],
                cmd_row["config_version"],
                config_body,
                ntp_sync_interval,
                cmd_row["generation_id"],
            )

        # Every firmware ack echoes this stable identifier.  It is the only
        # correlation key accepted by the Hub.
        mqtt_payload["command_id"] = command_id
        mqtt_payload["node_generation"] = cmd_row["generation_id"]

        # Resolve topic
        topic = _resolve_topic(node_id, cmd_row["provisioning_state"],
                               cmd_row["provisioning_state"] in UNPROVISIONED_STATES
                               and _config_confirmed(conn, node_id))

        # A v1 `ota` is sent in its canonical form (§4.2.1), checked by the
        # codec: a node refuses anything else. The same bytes on every
        # redelivery (§6.7).
        if cmd_type == "ota" and mqtt_payload.get("ota_v") == 1:
            try:
                body = ota_protocol.encode("cmd", mqtt_payload).decode("ascii")
            except ota_protocol.ProtocolError:
                log.exception("OTA command %s does not encode as v1; not sent", command_id)
                return
        else:
            body = json.dumps(mqtt_payload)

        # A first-setup command with zero attempts may be explicitly replaced
        # after expiry. Persist its first attempt *before* MQTT, so a crash
        # across publish can never masquerade as an undelivered setup.
        reserved = cmd_type == "config" and not cmd_row["delivery_attempts"] and conn.execute(
            "SELECT 1 FROM onboarding_requests WHERE command_id=? LIMIT 1", (command_id,),
        ).fetchone() is not None
        if reserved and not conn.execute(
            """UPDATE node_commands SET delivery_attempts = 1
               WHERE command_id = ? AND delivery_status = 'pending'
                 AND delivery_attempts = 0 AND expires_at > ?""",
            (command_id, _now()),
        ).rowcount:
            return

        # Publish
        try:
            self._mqtt.publish(
                topic,
                body,
                qos=1,
            )
        except Exception:
            log.exception(
                "MQTT publish failed for command %s", command_id
            )
            attempts = cmd_row["delivery_attempts"] + 1
            next_at = iso(
                utc_now() + timedelta(seconds=retry_backoff(attempts))
            )
            conn.execute(
                """
                UPDATE node_commands
                SET delivery_attempts = ?, failure_reason = 'delivery_attempt_failed',
                    next_attempt_at = ?
                WHERE command_id = ? AND delivery_status = 'pending'
                """,
                (attempts, next_at, command_id),
            )
            return

        # Update status → sent
        now_dt = utc_now()
        now = iso(now_dt)
        if cmd_row["expects_ack"]:
            status = "sent"
            ack_deadline = iso(now_dt + timedelta(seconds=ACK_TIMEOUT_SECONDS))
            terminal_at = None
        else:
            status = "completed"
            ack_deadline = None
            terminal_at = now
        # Once the MQTT thread can see "sent", it can commit an ACK.
        # Publish first, then expose both config writes together so a
        # fast ACK cannot be overwritten by a late pending_ack update.
        with (self._db.transaction() if cmd_type == "config" else nullcontext(conn)) as writer:
            changed = writer.execute(
                """
                UPDATE node_commands SET
                    delivery_status = ?, last_sent_at = ?, ack_deadline_at = ?,
                    next_attempt_at = NULL, failure_reason = NULL,
                    delivery_attempts = delivery_attempts + ?, terminal_at = ?
                WHERE command_id = ? AND delivery_status = 'pending'
                """,
                (status, now, ack_deadline, int(not reserved), terminal_at, command_id),
            ).rowcount
            if not changed:
                return

            if cmd_type == "config":
                writer.execute(
                    """
                    UPDATE node_config_state SET
                        last_sent_config_version = ?,
                        sync_status = 'pending_ack',
                        updated_at = ?
                    WHERE node_id = ?
                    """,
                    (cmd_row["config_version"], now, node_id),
                )

        log.info(
            "Delivered %s to %s (command_id=%s)",
            cmd_type, node_id, command_id,
        )

        # WS notification
        if self._ws:
            emit_command_status_changed(self._ws, node_id, {
                "command_id": command_id,
                "cmd_type": cmd_type,
                "delivery_status": status,
                "ack_status": None,
                "last_sent_at": now,
                "terminal_at": terminal_at,
            })
            if cmd_type == "config":
                state = conn.execute(
                    "SELECT * FROM node_config_state WHERE node_id = ?",
                    (node_id,),
                ).fetchone()
                if state:
                    emit_config_sync_changed(self._ws, node_id, {
                        "desired_version": state["desired_config_version"],
                        "sent_version": state["last_sent_config_version"],
                        "applied_version": state["last_applied_config_version"],
                        "rejected_version": state["last_rejected_config_version"],
                        "reject_reason": None,
                        "sync_status": state["sync_status"],
                        "confirmation_source": state["confirmation_source"],
                    })
