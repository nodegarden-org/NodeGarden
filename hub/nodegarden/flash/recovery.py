"""Putting a node back together after its flash was erased.

THE BUG THIS EXISTS FOR
-----------------------
Reflashing a node wipes ng_cfg, so the node boots with no configuration,
subscribes to `nodegarden/unprovisioned/<id>/cmd` and announces itself. The hub
went on recording it as provisioned / in_sync and went on addressing it on
`nodegarden/<id>/cmd`, which nothing was listening to. The node was stranded:
online, healthy, invisible to every command the hub could send.

WHAT COUNTS AS EVIDENCE
-----------------------
Not "a hardware_info arrived". A provisioned node clears its retained
hardware_info the moment it is configured (config_handler.cpp) and only
republishes while `!isProvisioned()`, so the signal that matters is narrower
and unambiguous:

    a node this hub records as provisioned
    announces a non-empty hardware_info
    on the unprovisioned namespace
    from a new discovery boot (when the firmware supplies discovery_id)

The discovery handler filters same-boot refreshes and delayed replays before
calling this recovery path. Older firmware has no such marker.

That is the node stating, in the protocol, that it has no configuration and is
listening on the unprovisioned channel. A duplicate announcement from a healthy
provisioned node cannot produce it, because a healthy provisioned node does not
publish there at all.

`reinstall_expected_at` — set when the hub itself flashed the node — is context
for the UI and for the log. It is deliberately *not* part of the trigger: a
node reflashed over Web Serial, from a downloaded package, or from a laptop
across the room has to recover exactly as reliably.

WHY A NEW GENERATION
--------------------
Because a generation is the thing that makes stale traffic fail closed. Both
guards already exist and both are pinned to the *current* generation: acks are
rejected unless the payload echoes it (lifecycle.accepts_generation) and are
matched against commands only within it (commands/ack_handler.py), while
delivery only ever picks up commands whose generation still matches
(commands/delivery.py). Opening a new generation therefore strands every
pre-erase command and ack by construction, with no new comparison to get wrong.

Keeping the same generation would have kept history simple and left exactly
that hole open, so the generation changes and history is taught to follow the
lineage instead — see migration 015 and lifecycle.generation_lineage.

WHAT THE USER SEES
------------------
The same node. Same node_id, same name, same garden, same system, same
readings. The generation is internal bookkeeping and is never presented as a
new device.

WHAT IS ACTUALLY RESTORABLE
---------------------------
Everything the node needs, as it happens — which is why this module replays
rather than asks:

    devices, intervals, wiring plan   node_config_revisions.payload_json
    analog scaling (v_min/v_max/...)  inside that same payload, as device params
    pH / EC coefficients             calibration_records.slope/offset

All of it is hub-side canonical, so all of it goes back through the normal
command lifecycle: a new revision with origin='recovery', a config command, an
ack. Nothing bypasses config revision, command, ack, generation or plan
authority, and nothing is invented — when a fact is genuinely absent, the
recovery row says so instead of guessing.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from ..commands.service import config_restart_expected, create_command
from ..lifecycle import new_generation_id

log = logging.getLogger(__name__)

# How a generation began. Mirrors migration 015.
CONTINUITY_INITIAL = "initial"
CONTINUITY_REINSTALL = "reinstall"
CONTINUITY_REASSOCIATION = "reassociation"

# States in which the hub believes the node is configured. A node announcing
# itself unprovisioned from one of these is the recovery signal.
_CONFIGURED_STATES = ("provisioned",)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def note_reinstall_intent(db, node_id: str) -> None:
    """Record that this hub is about to reflash a node it already knows.

    Context only. Recovery does not depend on it; it exists so the flash page
    can say "reinstalling <name>" and so an operator reading the log can tell a
    deliberate reflash from a node that lost its config some other way.
    """
    try:
        conn = db.get_connection()
        conn.execute(
            "UPDATE nodes SET reinstall_expected_at = ?, updated_at = ? "
            "WHERE node_id = ? AND removed_at IS NULL",
            (_now(), _now(), node_id),
        )
        conn.commit()
    except Exception:  # noqa: BLE001 — never fail a flash over bookkeeping
        log.exception("Could not record reinstall intent for %s", node_id)


def is_recovery_announcement(node_row) -> bool:
    """Whether this node re-announcing unprovisioned means it was erased.

    Called with the node as the hub currently records it, from the discovery
    handler's unprovisioned-namespace path. The caller has already established
    that the payload is a non-empty hardware_info on that namespace; what is
    left to decide is whether the hub thought this node was configured.
    """
    if node_row is None:
        return False
    if node_row["removed_at"] is not None:
        # Removed hardware coming back is reassociation, a different intent
        # with its own branch: the user asked for a clean slate.
        return False
    return node_row["provisioning_state"] in _CONFIGURED_STATES


def blocked_by_failed_reinstall(conn, command) -> bool:
    """After rollback the old registration is still provisioned, but its
    sync is unknown. Neither redelivery nor an ACK may revive erased state.
    A successful retry starts as discovered under a new generation.
    """
    if command["cmd_type"] not in ("config", "calibrate_save"):
        return False
    return conn.execute(
        """SELECT 1 FROM nodes n JOIN node_config_state s USING(node_id)
           WHERE n.node_id=? AND n.provisioning_state='provisioned'
             AND n.registration_generation=s.generation_id
             AND s.generation_id=? AND s.sync_status='unknown'""",
        (command["node_id"], command["generation_id"]),
    ).fetchone() is not None


def calibration_replay_ready(conn, command) -> bool:
    """Firmware accepts one probe at a time, on the provisioned topic only.
    Resume from persisted ACKs even if the hub restarted between steps.
    """
    if command["origin"] != "system" or command["cmd_type"] not in ("calibrate", "calibrate_save"):
        return True
    step = conn.execute(
        """SELECT CASE WHEN start.ack_status='started'
                         AND json_extract(start.ack_payload_json, '$.device')=c.device_id
                       THEN b.command_id ELSE start.command_id END
           FROM calibration_records c
           JOIN calibration_record_lifecycles l USING(calibration_id)
           JOIN calibration_save_commands b USING(calibration_id)
           JOIN node_config_state s ON s.node_id=c.node_id AND s.generation_id=l.generation_id
           JOIN node_commands start ON start.node_id=c.node_id AND start.generation_id=l.generation_id
               AND start.origin='system' AND start.cmd_type='calibrate'
               AND json_extract(start.payload_json, '$.device')=c.device_id
           WHERE c.node_id=? AND l.generation_id=? AND s.sync_status='in_sync'
             AND c.restored_from_calibration_id IS NOT NULL AND c.status='pending_apply'
           ORDER BY c.rowid LIMIT 1""",
        (command["node_id"], command["generation_id"]),
    ).fetchone()
    return step is not None and step[0] == command["command_id"]


def open_recovery_generation(txn, node_row, payload: dict, *,
                             board_profile_id, board_identity_source,
                             now: str) -> str:
    """Start a new generation for the same logical node.

    Everything the user put there by hand — name, garden, system — is carried
    across untouched. The board identity comes from this announcement, because
    the node has just told us what it is; a payload that omits it leaves the
    previous declaration standing rather than demoting it.

    Returns the new generation id.
    """
    node_id = node_row["node_id"]
    previous_generation = node_row["registration_generation"]
    generation_id = new_generation_id()

    ordinal = txn.execute(
        "SELECT COALESCE(MAX(generation_number), 0) + 1 "
        "FROM node_lifecycle_history WHERE node_id = ?", (node_id,),
    ).fetchone()[0]

    identity_sql, identity_params = "", ()
    if board_identity_source == "reported":
        identity_sql = ", board_profile_id = ?, board_identity_source = 'reported'"
        identity_params = (board_profile_id,)

    # provisioning_state returns to 'discovered': the node genuinely has no
    # config. name / garden_id / system_id are deliberately absent from this
    # UPDATE — this is a repair, not a reassociation.
    txn.execute(
        f"""UPDATE nodes SET provisioning_state = 'discovered',
            chip_model = ?, psram_size = ?, flash_size = ?,
            has_camera = ?, has_microsd = ?,
            discovered_hardware_json = ?, discovered_at = ?,
            provisioned_at = NULL, updated_at = ?,
            registration_generation = ?, generation_required = 1
            {identity_sql}
            WHERE node_id = ? AND removed_at IS NULL""",
        (payload.get("chip_model"), payload.get("psram_size"),
         payload.get("flash_size"),
         int(bool(payload.get("camera_module", False))),
         int(payload.get("microsd") not in (None, False, 0)),
         json.dumps(payload), now, now, generation_id)
        + identity_params + (node_id,),
    )

    txn.execute(
        """INSERT INTO node_lifecycle_history (
            generation_id, node_id, generation_number, node_name,
            garden_id, system_id, board_profile_id, hardware_json,
            discovered_at, created_at, continuity)
        SELECT ?, ?, ?, n.name, n.garden_id, n.system_id, n.board_profile_id,
               ?, ?, ?, ?
        FROM nodes n WHERE n.node_id = ?""",
        (generation_id, node_id, ordinal, json.dumps(payload), now, now,
         CONTINUITY_REINSTALL, node_id),
    )

    # Fresh runtime and config state for the new generation. The old rows
    # belong to the old lifecycle and stay with it.
    txn.execute(
        """INSERT OR REPLACE INTO node_runtime_state (
            node_id, connectivity_status, created_at, updated_at, generation_id)
        VALUES (?, 'online', ?, ?, ?)""",
        (node_id, now, now, generation_id))
    txn.execute(
        """INSERT OR REPLACE INTO node_config_state (
            node_id, sync_status, created_at, updated_at, generation_id)
        VALUES (?, 'unknown', ?, ?, ?)""",
        (node_id, now, now, generation_id))

    txn.execute(
        """INSERT INTO node_recovery_state (
            node_id, generation_id, previous_generation_id, detected_at)
        VALUES (?, ?, ?, ?)""",
        (node_id, generation_id, previous_generation, now))

    log.info(
        "Node %s re-announced unprovisioned while recorded as provisioned — "
        "opening recovery generation %s (was %s); name, garden and history "
        "are preserved", node_id, generation_id, previous_generation)
    return generation_id


# ── Restoration ────────────────────────────────────────────────

def _last_known_config(txn, node_id: str, previous_generation: str | None):
    """The configuration the node was last actually running.

    Prefers what the node acknowledged over what the hub merely wanted: a
    desired-but-never-applied revision was never proven to work on this
    hardware, and replaying it as part of a repair would quietly turn a
    recovery into an unreviewed change.
    """
    if previous_generation is None:
        return None
    row = txn.execute(
        """
        SELECT r.config_version, r.payload_json, r.wiring_plan_json
        FROM node_config_state s
        JOIN node_config_revisions r
          ON r.node_id = s.node_id
         AND r.config_version = s.last_applied_config_version
        JOIN node_config_revision_lifecycles l
          ON l.node_id = r.node_id AND l.config_version = r.config_version
        WHERE s.node_id = ? AND l.generation_id = ?
        """,
        (node_id, previous_generation),
    ).fetchone()
    if row is not None:
        return row

    # Nothing was ever acknowledged under that generation. Fall back to the
    # newest revision it owned, which is still hub-side truth the user entered.
    return txn.execute(
        """
        SELECT r.config_version, r.payload_json, r.wiring_plan_json
        FROM node_config_revisions r
        JOIN node_config_revision_lifecycles l
          ON l.node_id = r.node_id AND l.config_version = r.config_version
        WHERE r.node_id = ? AND l.generation_id = ?
        ORDER BY r.config_version DESC LIMIT 1
        """,
        (node_id, previous_generation),
    ).fetchone()


def supersede_pre_reinstall_commands(txn, node_id: str,
                                    previous_generation: str | None,
                                    *, now: str) -> int:
    """Retire commands the erase made undeliverable.

    A command created before the erase belongs to the previous generation, so
    delivery will never pick it up again and an ack can never be correlated to
    it. Leaving it 'pending' forever would be a lie in the command log — and,
    concretely, `idx_commands_one_active_config` allows one active config
    command per node regardless of generation, so a stranded one would block
    the recovery from creating the config that repairs the node.

    Superseding is the honest terminal state for "this was overtaken by
    events". It is deliberately scoped to the previous generation: nothing
    belonging to the recovered lifecycle is touched.
    """
    if previous_generation is None:
        return 0
    return txn.execute(
        """UPDATE node_commands
              SET delivery_status = 'superseded', terminal_at = ?,
                  failure_reason = 'superseded_by_firmware_reinstall'
            WHERE node_id = ? AND generation_id = ?
              AND delivery_status IN ('pending', 'sent')""",
        (now, node_id, previous_generation),
    ).rowcount


def _next_config_version(txn, node_id: str) -> int:
    import time
    version = int(time.time())
    row = txn.execute(
        "SELECT MAX(config_version) FROM node_config_revisions WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    if row and row[0] and row[0] >= version:
        version = row[0] + 1
    return version


def restore_configuration(txn, node_id: str, generation_id: str,
                          previous_generation: str | None, *,
                          now: str) -> dict:
    """Replay the node's configuration into the new generation.

    Writes a new revision with origin='recovery' and a config command for it,
    through the ordinary command lifecycle — the node applies it, acks it, and
    the hub marks it in_sync exactly as it would for any other config. The
    payload is copied verbatim, including each device's analog scaling params,
    because those *are* the configuration.

    Returns a summary of what was and was not restorable.
    """
    summary = {
        "config_restored": False,
        "restored_config_version": None,
        "command_id": None,
        "scaling_required": False,
    }

    previous = _last_known_config(txn, node_id, previous_generation)
    if previous is None:
        # Nothing to replay. A node that was provisioned but owns no revision
        # is not something to invent one for — the user is sent back through
        # setup instead.
        log.info("Node %s has no replayable configuration to recover", node_id)
        summary["scaling_required"] = True
        return summary

    config_version = _next_config_version(txn, node_id)
    txn.execute(
        """INSERT INTO node_config_revisions (
            node_id, config_version, payload_json, wiring_plan_json,
            origin, created_at)
        VALUES (?, ?, ?, ?, 'recovery', ?)""",
        (node_id, config_version, previous["payload_json"],
         previous["wiring_plan_json"], now),
    )
    txn.execute(
        """UPDATE node_config_state
           SET desired_config_version = ?, sync_status = 'pending_delivery',
               updated_at = ?
         WHERE node_id = ?""",
        (config_version, now, node_id),
    )

    # 'discovered' is the state a recovered node is in, so this resolves to the
    # unprovisioned topic and restart_expected=False — the same first-config
    # semantics as any newly discovered node, which is exactly what the node
    # is now running.
    command = create_command(
        txn, node_id, "config",
        config_version=config_version,
        origin="system",
        restart_expected=config_restart_expected("discovered"),
        created_at=datetime.now(timezone.utc),
    )

    summary["config_restored"] = True
    summary["restored_config_version"] = config_version
    summary["command_id"] = command["command_id"]
    log.info("Node %s: replaying configuration as revision %d (command %s)",
             node_id, config_version, command["command_id"])
    return summary


def restore_calibrations(txn, node_id: str, previous_generation: str | None,
                         *, now: str) -> dict:
    """Put pH/EC coefficients back on a node whose ng_cal was erased.

    The coefficients are hub-side canonical — slope and offset live in
    calibration_records — so this is a replay, not a re-measurement: a new
    record in the new generation carrying the same numbers, pushed with the
    ordinary calibrate_save command the node already implements.

    A new record rather than the old one because calibration_record_lifecycles
    binds records to generations; the old row could never be promoted under
    the new one.
    """
    import secrets

    summary = {"restored_devices": [], "calibration_required": False}
    if previous_generation is None:
        return summary

    # The pending slot is unique per node and probe across generations.
    # Retire unconfirmed saves even if there is no confirmed value to replay.
    txn.execute(
        """UPDATE calibration_records SET status = 'invalid'
           WHERE node_id = ? AND status = 'pending_apply'
             AND calibration_id IN (
                 SELECT calibration_id FROM calibration_record_lifecycles
                 WHERE generation_id = ?
             )""",
        (node_id, previous_generation),
    )

    active = txn.execute(
        """
        SELECT c.calibration_id, c.device_id, c.sensor_class,
               c.slope, c.offset
        FROM calibration_records c
        JOIN calibration_record_lifecycles l
          ON l.calibration_id = c.calibration_id
        WHERE c.node_id = ? AND l.generation_id = ? AND c.status = 'active'
        """,
        (node_id, previous_generation),
    ).fetchall()

    if not active:
        return summary

    for record in active:
        restored_id = f"cal_{secrets.token_hex(8)}"
        # The AFTER INSERT trigger binds this to the node's current
        # generation, which is the recovery generation by the time we get here.
        txn.execute(
            """INSERT INTO calibration_records (
                calibration_id, node_id, device_id, sensor_class,
                slope, offset, status, calibrated_at, created_at,
                restored_from_calibration_id)
            VALUES (?, ?, ?, ?, ?, ?, 'pending_apply', ?, ?, ?)""",
            (restored_id, node_id, record["device_id"], record["sensor_class"],
             record["slope"], record["offset"], now, now,
             record["calibration_id"]),
        )
        # The firmware only saves coefficients for its currently started probe.
        create_command(txn, node_id, "calibrate", payload={"device": record["device_id"]},
                       origin="system")
        create_command(
            txn, node_id, "calibrate_save", calibration_id=restored_id,
            payload={"device": record["device_id"],
                     "slope": record["slope"],
                     "offset": record["offset"]},
            origin="system",
            created_at=datetime.now(timezone.utc),
        )
        summary["restored_devices"].append(record["device_id"])

    log.info("Node %s: replaying calibration for %s",
             node_id, ", ".join(summary["restored_devices"]))
    return summary


def run_recovery(txn, node_id: str, generation_id: str,
                 previous_generation: str | None, *, now: str) -> dict:
    """Restore everything the hub can, and record what it could not."""
    # Before anything new is queued: the erase made every in-flight command
    # undeliverable, and one of them would otherwise hold the single-active-
    # config slot and block the repair.
    superseded = supersede_pre_reinstall_commands(
        txn, node_id, previous_generation, now=now)
    if superseded:
        log.info("Node %s: superseded %d command(s) stranded by the reinstall",
                 node_id, superseded)

    config = restore_configuration(
        txn, node_id, generation_id, previous_generation, now=now)
    calibration = restore_calibrations(
        txn, node_id, previous_generation, now=now)

    txn.execute(
        """UPDATE node_recovery_state
              SET config_restored = ?, restored_config_version = ?,
                  calibration_required = ?, scaling_required = ?
            WHERE node_id = ? AND generation_id = ?""",
        (1 if config["config_restored"] else 0,
         config["restored_config_version"],
         1 if calibration["calibration_required"] else 0,
         1 if config["scaling_required"] else 0,
         node_id, generation_id),
    )

    return {**config, **calibration, "superseded_commands": superseded}


def open_recovery_state(conn, node_id: str) -> dict | None:
    """The unresolved recovery for a node, if it has one."""
    row = conn.execute(
        """SELECT * FROM node_recovery_state
            WHERE node_id = ? AND resolved_at IS NULL
            ORDER BY detected_at DESC LIMIT 1""",
        (node_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "generation_id": row["generation_id"],
        "previous_generation_id": row["previous_generation_id"],
        "config_restored": bool(row["config_restored"]),
        "restored_config_version": row["restored_config_version"],
        "calibration_required": bool(row["calibration_required"]),
        "scaling_required": bool(row["scaling_required"]),
        "detected_at": row["detected_at"],
    }


def resolve_recovery(conn, node_id: str, generation_id: str, *,
                     now: str | None = None) -> None:
    """Close the recovery once the node has acknowledged its configuration."""
    conn.execute(
        """UPDATE node_recovery_state SET resolved_at = ?
            WHERE node_id = ? AND generation_id = ? AND resolved_at IS NULL""",
        (now or _now(), node_id, generation_id),
    )
    conn.execute(
        "UPDATE nodes SET reinstall_expected_at = NULL WHERE node_id = ?",
        (node_id,),
    )
