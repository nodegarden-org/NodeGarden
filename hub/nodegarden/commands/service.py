"""Canonical command lifecycle helpers.

This module owns command creation defaults, public projection, retry
availability, and the set of command types the current firmware actually
implements.  HTTP acceptance, MQTT delivery, and device acknowledgement are
deliberately separate facts.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone


ACK_TIMEOUT_SECONDS = 30
RETRY_BACKOFF_SECONDS = (5, 15, 30, 60, 300)

# Overall expiry is intentionally action-specific.  Config is durable for a
# week so an offline/sleeping node can reconnect; calibration is tied to a
# short-lived operator workflow.  Fire-and-forget image acknowledgements keep
# their existing one-minute boundary.
COMMAND_TTL_SECONDS = {
    "config": 7 * 24 * 60 * 60,
    "calibrate": 30 * 60,
    "calibrate_save": 30 * 60,
    "calibrate_abort": 30 * 60,
    "camera_capture": 10 * 60,
    "image_ack": 60,
}

FIRMWARE_SUPPORTED_COMMANDS = frozenset({
    "config", "calibrate", "calibrate_save", "calibrate_abort",
    "camera_capture", "ota",
})
USER_RETRYABLE_COMMANDS = frozenset({
    "config", "calibrate", "calibrate_save", "calibrate_abort"
})
ACTIVE_STATUSES = ("pending", "sent")
TERMINAL_STATUSES = ("completed", "failed", "expired", "superseded")

# Provisioning states in which a node still listens on the unprovisioned
# command topic.  Delivery routing and the restart expectation below both
# depend on this distinction, so they share one definition.
UNPROVISIONED_STATES = ("discovered", "onboarding")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def command_id() -> str:
    return f"cmd_{secrets.token_hex(8)}"


def expiry_for(cmd_type: str, *, now: datetime | None = None) -> str | None:
    ttl = COMMAND_TTL_SECONDS.get(cmd_type)
    if ttl is None:
        return None
    return iso((now or utc_now()) + timedelta(seconds=ttl))


def retry_backoff(delivery_attempts: int) -> int:
    index = max(0, min(delivery_attempts - 1, len(RETRY_BACKOFF_SECONDS) - 1))
    return RETRY_BACKOFF_SECONDS[index]


def config_restart_expected(provisioning_state: str) -> bool:
    """Whether a config command for this node makes the firmware reboot.

    The firmware branches on the topic the config arrived on
    (``firmware/src/config/config_handler.cpp``): a first config on the
    unprovisioned topic is applied in place — it commits to NVS, builds the
    scheduler and acks ``restart=false`` — while a reconfiguration on the
    provisioned topic acks ``restart=true`` and reboots once the ack has
    flushed.  Delivery picks the topic from the same states, so the
    expectation is derived from them rather than assumed per command type.
    """
    return provisioning_state not in UNPROVISIONED_STATES


def create_command(
    conn,
    node_id: str,
    cmd_type: str,
    *,
    payload: dict | None = None,
    calibration_id: str | None = None,
    config_version: int | None = None,
    origin: str = "user",
    expects_ack: bool = True,
    restart_expected: bool = False,
    retry_of_command_id: str | None = None,
    created_at: datetime | None = None,
) -> object:
    """Persist a new command intent and return its row."""
    now_dt = created_at or utc_now()
    if cmd_type == "calibrate_save":
        if not conn.in_transaction:
            raise ValueError("Calibration saves require an atomic record and command")
        if retry_of_command_id:
            # The retry endpoint has checked the exact pending record under
            # this same writer lock. Retain both command identities for audit.
            original = conn.execute(
                "SELECT calibration_id FROM calibration_save_commands WHERE command_id = ?",
                (retry_of_command_id,),
            ).fetchone()
            calibration_id = original[0] if original else None
        if not calibration_id:
            raise ValueError("Missing calibration record for save")
    cmd_id = command_id()
    node = conn.execute(
        "SELECT registration_generation FROM nodes "
        "WHERE node_id = ? AND removed_at IS NULL",
        (node_id,),
    ).fetchone()
    if node is None:
        raise LookupError(node_id)
    conn.execute(
        """
        INSERT INTO node_commands (
            command_id, node_id, cmd_type, payload_json, config_version,
            origin, expects_ack, restart_expected, delivery_status,
            retry_of_command_id, created_at, expires_at, generation_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
        """,
        (
            cmd_id,
            node_id,
            cmd_type,
            json.dumps(payload) if payload is not None else None,
            config_version,
            origin,
            1 if expects_ack else 0,
            1 if restart_expected else 0,
            retry_of_command_id,
            iso(now_dt),
            expiry_for(cmd_type, now=now_dt),
            node["registration_generation"],
        ),
    )
    if cmd_type == "calibrate_save":
        conn.execute(
            "INSERT INTO calibration_save_commands (command_id, calibration_id) VALUES (?, ?)",
            (cmd_id, calibration_id),
        )
    return conn.execute(
        "SELECT * FROM node_commands WHERE command_id = ?", (cmd_id,)
    ).fetchone()


def connectivity_for(conn, node_id: str) -> str:
    row = conn.execute(
        "SELECT connectivity_status FROM node_runtime_state WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    return row["connectivity_status"] if row else "unknown"


def availability(availability: str, reason_code=None, reason_message=None) -> dict:
    return {
        "availability": availability,
        "reason_code": reason_code,
        "reason_message": reason_message,
    }


def bound_calibration(conn, command):
    """Resolve exactly one save record. Never match a command by device alone."""
    record = conn.execute(
        """
        SELECT c.* FROM calibration_save_commands b
        JOIN calibration_records c USING (calibration_id)
        JOIN calibration_record_lifecycles l USING (calibration_id)
        WHERE b.command_id = ? AND c.node_id = ? AND l.generation_id = ?
        """,
        (command["command_id"], command["node_id"], command["generation_id"]),
    ).fetchone()
    if record is None:
        return None
    payload = json.loads(command["payload_json"] or "null")
    if (not isinstance(payload, dict) or payload.get("device") != record["device_id"]
            or payload.get("slope") != record["slope"] or payload.get("offset") != record["offset"]):
        return None
    return record


def retry_availability(conn, row) -> dict:
    status = row["delivery_status"]
    if row["cmd_type"] not in USER_RETRYABLE_COMMANDS:
        reason = (
            "firmware_not_supported"
            if row["cmd_type"] not in FIRMWARE_SUPPORTED_COMMANDS
            else "not_retryable"
        )
        return availability("blocked", reason, "This command cannot be retried.")
    if status in ACTIVE_STATUSES:
        return availability("blocked", "already_active", "This command is still active.")
    if status in ("completed", "superseded"):
        return availability("blocked", "not_retryable", "This command is terminal and successful or superseded.")
    if status not in ("failed", "expired"):
        return availability("blocked", "not_retryable", "This command cannot be retried.")
    if row["cmd_type"] == "config" and conn.execute(
        "SELECT 1 FROM onboarding_requests WHERE command_id=?", (row["command_id"],),
    ).fetchone():
        # Transport retries keep the original command. A manual retry here
        # would invent an unbound setup and could even resend a superseded
        # revision, bypassing registration, metadata and planner checks.
        return availability("blocked", "not_retryable", "Review the setup before changing it.")
    if row["cmd_type"] == "calibrate_save":
        record = bound_calibration(conn, row)
        if record is None or record["status"] != "pending_apply":
            return availability("blocked", "not_retryable", "This command cannot be retried.")
        if conn.execute(
            """SELECT 1 FROM calibration_save_commands b
               JOIN node_commands c USING (command_id)
               WHERE b.calibration_id = ? AND c.delivery_status IN ('pending','sent')""",
            (record["calibration_id"],),
        ).fetchone():
            return availability("blocked", "already_active", "This command is still active.")
    if connectivity_for(conn, row["node_id"]) == "online":
        return availability("immediate")
    return availability(
        "queued_until_contact",
        "node_offline",
        "Queued until this node makes contact.",
    )


def command_to_dict(conn, row) -> dict:
    return {
        "command_id": row["command_id"],
        "node_id": row["node_id"],
        "cmd_type": row["cmd_type"],
        "delivery_status": row["delivery_status"],
        "ack_status": row["ack_status"],
        "ack_reason": row["ack_reason"],
        "origin": row["origin"],
        "expects_ack": bool(row["expects_ack"]),
        "restart_expected": bool(row["restart_expected"]),
        "config_version": row["config_version"],
        "retry_count": row["retry_count"],
        "retry_of_command_id": row["retry_of_command_id"],
        "delivery_attempts": row["delivery_attempts"],
        "failure_reason": row["failure_reason"],
        "created_at": row["created_at"],
        "last_sent_at": row["last_sent_at"],
        "acked_at": row["acked_at"],
        "terminal_at": row["terminal_at"],
        "expires_at": row["expires_at"],
        "retry": retry_availability(conn, row),
    }
