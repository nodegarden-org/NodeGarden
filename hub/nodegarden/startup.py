"""
Startup reconciliation.

Runs once after every FastAPI start, before accepting traffic.
Inspects SQLite for orphaned states left by a previous unclean
shutdown and corrects them.

Four checks from HUB_FAILURE_HANDLING.md, in order:
1. Orphaned commands (sent but never acked)
2. Stale config sync (pending_delivery/pending_ack without a delivery vehicle)
3. Unconfirmed calibrations (left in pending_apply)
4. Orphaned media files (.tmp/.partial cleanup)
"""

import glob
import logging
import os
import sqlite3
from datetime import datetime, timezone

from .db.sqlite import SQLiteManager
from .commands.service import config_restart_expected, create_command

log = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _reconcile_orphaned_commands(conn: sqlite3.Connection) -> int:
    """Reset commands stuck in 'sent' state.

    - Expired commands → 'expired'
    - image_ack → 'expired' (60s deadline is always past after restart)
    - All others → 'pending' (pipeline re-delivers)

    An expired OTA transport is not expired here: its expiry decides what
    its operation's outcome is, and the hub was not listening while it was
    down. It goes back to pending like any other sent command — delivery
    never sends an expired row — and the delivery engine expires it once the
    post-restart grace has passed (see DeliveryEngine._reconcile_timeouts).
    """
    now = _now_iso()
    total = 0

    # Expired commands (deadline passed)
    cursor = conn.execute(
        """
        UPDATE node_commands
        SET delivery_status = 'expired', terminal_at = ?,
            failure_reason = 'command_expired', ack_deadline_at = NULL
        WHERE delivery_status = 'sent'
          AND expires_at IS NOT NULL
          AND expires_at < ?
          AND cmd_type <> 'ota'
        """,
        (now, now),
    )
    total += cursor.rowcount

    # image_ack — always expire after restart
    cursor = conn.execute(
        """
        UPDATE node_commands
        SET delivery_status = 'expired', terminal_at = ?,
            failure_reason = 'command_expired', ack_deadline_at = NULL
        WHERE delivery_status = 'sent'
          AND cmd_type = 'image_ack'
        """,
        (now,),
    )
    total += cursor.rowcount

    # All remaining sent commands → pending for re-delivery
    cursor = conn.execute(
        """
        UPDATE node_commands
        SET delivery_status = 'pending', ack_deadline_at = NULL,
            next_attempt_at = ?, failure_reason = 'startup_reconciliation'
        WHERE delivery_status = 'sent'
        """,
        (now,),
    )
    total += cursor.rowcount

    return total


def _reconcile_stale_config_sync(conn: sqlite3.Connection) -> int:
    """Fix pending config states without an active delivery command.

    If no active config command exists for the desired version,
    create one with origin='system' so the delivery pipeline
    has a vehicle to deliver. A terminal first-setup attempt is not a
    missing command. Its caller recovers that exact attempt, even on expiry.
    """
    rows = conn.execute(
        """
        SELECT ncs.node_id, ncs.desired_config_version, n.provisioning_state
        FROM node_config_state ncs
        JOIN nodes n ON n.node_id = ncs.node_id
        WHERE ncs.sync_status IN ('pending_delivery', 'pending_ack')
          AND NOT EXISTS (
              SELECT 1 FROM node_commands nc
              WHERE nc.node_id = ncs.node_id
                AND nc.cmd_type = 'config'
                AND nc.config_version = ncs.desired_config_version
                AND nc.delivery_status IN ('pending', 'sent')
          )
          AND NOT EXISTS (
              SELECT 1 FROM node_commands nc JOIN onboarding_requests r USING(command_id)
              WHERE nc.node_id = ncs.node_id
                AND nc.generation_id = ncs.generation_id
                AND nc.config_version = ncs.desired_config_version
          )
        """
    ).fetchall()

    now = _now_iso()
    for row in rows:
        node_id, config_version, provisioning_state = row[0], row[1], row[2]
        command = create_command(
            conn,
            node_id,
            "config",
            config_version=config_version,
            origin="system",
            restart_expected=config_restart_expected(provisioning_state),
            created_at=datetime.fromisoformat(now.replace("Z", "+00:00")),
        )
        cmd_id = command["command_id"]
        conn.execute(
            """
            UPDATE node_config_state
            SET sync_status = 'pending_delivery', updated_at = ?
            WHERE node_id = ?
            """,
            (now, node_id),
        )
        log.info(
            "Created recovery config command %s for node %s (v%d)",
            cmd_id, node_id, config_version,
        )

    return len(rows)


def _log_unconfirmed_calibrations(conn: sqlite3.Connection) -> int:
    """Log calibrations stuck in pending_apply.

    No automatic correction — the UI surfaces these. We just count
    and log for operator awareness.
    """
    row = conn.execute(
        """
        SELECT COUNT(*) FROM calibration_records
        WHERE status = 'pending_apply'
          AND NOT EXISTS (
              SELECT 1 FROM node_commands nc
              WHERE nc.node_id = calibration_records.node_id
                AND nc.cmd_type = 'calibrate_save'
                AND nc.delivery_status IN ('pending', 'sent')
          )
        """
    ).fetchone()
    return row[0] if row else 0


def _cleanup_orphaned_media(
    snapshot_path: str, timelapse_path: str, conn: sqlite3.Connection
) -> int:
    """Remove partial media files and reset stuck render statuses."""
    cleaned = 0

    # Delete only NodeGarden's own temp naming. Timelapse output/list temps
    # start with tl_; snapshot ingestion uses a unique .partial suffix.
    for directory, patterns in [
        (snapshot_path, ["**/*.partial"]),
        # This directory is exclusively NodeGarden's render workspace; .tmp is
        # its historical and current owned suffix (including pre-Pass-4 jobs).
        (timelapse_path, ["**/*.tmp"]),
    ]:
        if not os.path.isdir(directory):
            continue
        for pattern in patterns:
            for filepath in glob.glob(
                os.path.join(directory, pattern), recursive=True
            ):
                try:
                    os.unlink(filepath)
                    cleaned += 1
                    log.info("Removed orphaned file: %s", filepath)
                except OSError as e:
                    log.warning("Could not remove %s: %s", filepath, e)

    # A snapshot fetch cannot survive a Hub restart. Leaving it pending
    # would indefinitely block an otherwise safe removal.
    conn.execute(
        "UPDATE camera_snapshots SET fetch_status='fetch_failed', last_error='hub_restarted' "
        "WHERE fetch_status='pending_fetch'"
    )

    # Reset stuck renders
    now = _now_iso()
    cursor = conn.execute(
        """
        UPDATE timelapse_assets
        SET render_status = 'failed', failure_code = 'hub_restarted',
            file_path = NULL, file_size = NULL, updated_at = ?
        WHERE render_status IN ('pending', 'rendering')
        """,
        (now,),
    )
    if cursor.rowcount > 0:
        log.info(
            "Reset %d stuck timelapse render(s) to 'failed'",
            cursor.rowcount,
        )
        cleaned += cursor.rowcount

    # A previous process cannot still own a source. Terminalizing its job and
    # releasing the persisted lease are one startup reconciliation action.
    cursor = conn.execute(
        """
        DELETE FROM timelapse_snapshot_leases
        WHERE timelapse_id IN (
            SELECT timelapse_id FROM timelapse_assets
            WHERE render_status='failed' AND failure_code='hub_restarted'
        )
        """
    )
    cleaned += cursor.rowcount

    return cleaned


def _reconcile_stuck_onboarding(
    conn: sqlite3.Connection, now_iso: str
) -> int:
    """Promote nodes stuck in 'onboarding' whose preconditions are now met.

    Happens when a config-applied ack arrives before a garden was
    assigned (Issue 6). The ack handler's promotion is a no-op when
    garden_id is null; once garden_id is later set via PATCH, the
    next PATCH or the next restart should pick it up. This reconciler
    handles the restart case (and any other path where the node sat
    in 'onboarding' with all preconditions satisfied).

    The finalizer recomputes each promoted node's OTA grant in this same
    transaction. Nothing is published: this runs before the MQTT client
    exists, so the corrected grant is what every later hello answer (the
    node's refresh, a duplicate, a reconnect) carries.
    """
    from .commands.finalize import try_finalize_onboarding

    candidates = conn.execute(
        """
        SELECT n.node_id FROM nodes n
        LEFT JOIN node_config_state ncs ON n.node_id = ncs.node_id
        WHERE n.provisioning_state IN ('discovered', 'onboarding')
          AND n.removed_at IS NULL
          AND n.garden_id IS NOT NULL
          AND ncs.sync_status = 'in_sync'
          AND ncs.desired_config_version IS NOT NULL
          AND ncs.last_applied_config_version = ncs.desired_config_version
        """
    ).fetchall()

    promoted = 0
    for row in candidates:
        if try_finalize_onboarding(conn, row["node_id"], now_iso, None):
            promoted += 1
    return promoted


def run_startup_reconciliation(
    db: SQLiteManager,
    snapshot_path: str,
    timelapse_path: str,
) -> None:
    """Run all four reconciliation checks.

    Called once during FastAPI startup, before the MQTT client
    connects and before the API accepts requests.
    """
    from .camera.ownership import reconcile_removals

    log.info("Running startup reconciliation")
    reconcile_removals(db)
    now_iso = _now_iso()

    with db.transaction() as conn:
        # 1. Orphaned commands
        cmd_count = _reconcile_orphaned_commands(conn)
        if cmd_count:
            log.info("Reconciled %d orphaned command(s)", cmd_count)

        # 2. Stale config sync
        sync_count = _reconcile_stale_config_sync(conn)
        if sync_count:
            log.info("Reconciled %d stale config sync state(s)", sync_count)

        # 3. Stuck onboarding (Issue 6 — promote nodes whose preconditions
        #    became satisfied while we were offline)
        promoted = _reconcile_stuck_onboarding(conn, now_iso)
        if promoted:
            log.info("Promoted %d stuck onboarding node(s) to provisioned", promoted)

        # 4. Unconfirmed calibrations (log only)
        cal_count = _log_unconfirmed_calibrations(conn)
        if cal_count:
            log.warning(
                "%d unconfirmed calibration(s) in pending_apply — "
                "check the UI to resolve",
                cal_count,
            )

        # 5. Orphaned media
        media_count = _cleanup_orphaned_media(
            snapshot_path, timelapse_path, conn
        )
        if media_count:
            log.info("Cleaned up %d orphaned media item(s)", media_count)

    # 6. OTA operations. Only what is certain right after a restart: a queued
    #    operation whose dispatch TTL passed was never sent, so it expires.
    #    Every deadline past a dispatch waits for the delivery engine's
    #    post-restart grace. Isolated: OTA can never stop the hub starting.
    try:
        from .ota.operations import reconcile_deadlines
        changes = reconcile_deadlines(db, now=now_iso, hub_started_at=now_iso)
        if changes:
            log.info("Reconciled %d OTA operation deadline(s)", len(changes))
    except Exception:
        log.exception("OTA startup reconciliation failed")

    log.info("Startup reconciliation complete")
