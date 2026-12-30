"""
Nodes — /api/nodes

Reads from SQLite Domain A (nodes, board_profiles) and Domain B
(node_runtime_state, node_config_state). Writes only hub-side
metadata (name, garden/system assignment).
"""

import logging
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .deps import get_calibration_sessions, get_db, get_influxdb
from ..db.influxdb import InfluxDBClient
from ..db.sqlite import SQLiteManager
from ..alerts.lifecycle import (
    NODE_MOVED,
    NODE_REMOVED,
    close_open_episodes_for_node_generation,
    emit_episode_closures,
    reconcile_node_scope,
)
from ..camera.ownership import (
    CLEANUP, RESTORE, RESTORED, STAGING, MediaBusy, MediaPurgeFailed,
    purge_node_camera_media, serialized_media,
)
from ..liveness.inventory import TelemetryUnavailableError
from ..ota.session import recompute_grant
from ..node_detail.registration import registration_id, require_registration
from ..node_detail.schemas import (
    MeasurementInventoryResponse,
    NodeAssessmentResponse,
    NodeSnapshot,
)
from ..node_detail.service import (
    build_measurement_inventory,
    build_node_assessment,
    build_node_snapshot,
)
from ..ws.events import (
    emit_alert_rule_removed,
    emit_node_provisioned,
    emit_node_removed,
    emit_node_updated,
)

router = APIRouter(prefix="/api/nodes", tags=["nodes"])
log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ExpectedIdentity(BaseModel):
    name: str | None
    garden_id: str | None
    system_id: str | None


class PatchNodeRequest(BaseModel):
    expected_registration_id: str | None = None
    expected_identity: ExpectedIdentity | None = None
    name: str | None = Field(default=None, max_length=100)
    garden_id: str | None = None
    system_id: str | None = None
    # Manual board identity, for nodes whose firmware never reported one.
    # Never accepted for a node that reported its own board.
    board_profile_id: str | None = None


# ── List ───────────────────────────────────────────────────────

@router.get("")
def list_nodes(
    garden_id: str | None = Query(None),
    system_id: str | None = Query(None),
    provisioning_state: str | None = Query(None),
    connectivity_status: str | None = Query(None),
    unassigned: bool | None = Query(None),
    db: SQLiteManager = Depends(get_db),
):
    """List all nodes with optional filters.

    Sort: provisioning_state priority, then name ASC (NULLs last).
    """
    conn = db.get_connection()

    where_clauses = ["n.removed_at IS NULL"]
    params: list = []

    if garden_id:
        where_clauses.append("n.garden_id = ?")
        params.append(garden_id)
    if system_id:
        where_clauses.append("n.system_id = ?")
        params.append(system_id)
    if provisioning_state:
        where_clauses.append("n.provisioning_state = ?")
        params.append(provisioning_state)
    if connectivity_status:
        where_clauses.append(
            "COALESCE(nrs.connectivity_status, 'unknown') = ?"
        )
        params.append(connectivity_status)
    if unassigned:
        where_clauses.append(
            "n.provisioning_state = 'provisioned' "
            "AND n.garden_id IS NOT NULL "
            "AND n.system_id IS NULL"
        )

    where = "WHERE " + " AND ".join(where_clauses) if where_clauses else ""

    rows = conn.execute(
        f"""
        SELECT
            n.node_id, n.registration_generation, n.name, n.garden_id, n.system_id,
            n.board_profile_id, n.provisioning_state,
            n.has_camera, n.has_microsd,
            bp.has_camera AS board_camera_capable,
            g.name AS garden_name,
            s.name AS system_name,
            bp.display_name AS board_display_name,
            COALESCE(nrs.connectivity_status, 'unknown')
                AS connectivity_status,
            nrs.last_seen_at, nrs.fw_version,
            nrs.power_policy, nrs.runtime_mode,
            COALESCE(ncs.sync_status, 'unknown') AS config_sync_status
        FROM nodes n
        LEFT JOIN gardens g ON n.garden_id = g.garden_id
        LEFT JOIN systems s ON n.system_id = s.system_id
        LEFT JOIN board_profiles bp
            ON n.board_profile_id = bp.board_profile_id
        LEFT JOIN node_runtime_state nrs ON n.node_id = nrs.node_id
        LEFT JOIN node_config_state ncs ON n.node_id = ncs.node_id
        {where}
        ORDER BY
            CASE n.provisioning_state
                WHEN 'discovered' THEN 0
                WHEN 'onboarding' THEN 1
                ELSE 2
            END,
            CASE WHEN n.name IS NULL THEN 1 ELSE 0 END,
            n.name ASC
        """,
        params,
    ).fetchall()

    return {
        "items": [
            {
                "node_id": r["node_id"],
                "registration_id": registration_id(r["registration_generation"]),
                "name": r["name"],
                "garden_id": r["garden_id"],
                "garden_name": r["garden_name"],
                "system_id": r["system_id"],
                "system_name": r["system_name"],
                "board_profile_id": r["board_profile_id"],
                "board_display_name": r["board_display_name"],
                "provisioning_state": r["provisioning_state"],
                "connectivity_status": r["connectivity_status"],
                "last_seen_at": r["last_seen_at"],
                "fw_version": r["fw_version"],
                "power_policy": r["power_policy"],
                "runtime_mode": r["runtime_mode"],
                "has_camera": bool(r["has_camera"]),
                # Design capability, from the board profile — the same fact
                # Node Detail projects. `has_camera` above is the legacy
                # discovery flag the firmware never publishes, so it reads
                # false on a genuine ESP32-CAM and is not capability truth.
                "camera_capable": (
                    bool(r["board_camera_capable"])
                    if r["board_camera_capable"] is not None else None
                ),
                "has_microsd": bool(r["has_microsd"]),
                "config_sync_status": r["config_sync_status"],
            }
            for r in rows
        ]
    }


# ── Detail ─────────────────────────────────────────────────────

def _error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": code, "message": message},
    )


@router.get("/{node_id}", response_model=NodeSnapshot)
def get_node(node_id: str, db: SQLiteManager = Depends(get_db)):
    """Stable Frozen Alpha node snapshot."""
    try:
        snapshot = build_node_snapshot(db.get_connection(), node_id)
    except LookupError:
        return _error(404, "node_not_found", "Node not found.")
    except sqlite3.Error:
        return _error(
            503,
            "node_detail_unavailable",
            "Node detail is temporarily unavailable.",
        )
    return snapshot.model_dump(mode="json")


@router.get(
    "/{node_id}/measurement-inventory",
    response_model=MeasurementInventoryResponse,
)
def get_measurement_inventory(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
    influxdb: InfluxDBClient = Depends(get_influxdb),
    calibration_sessions=Depends(get_calibration_sessions),
):
    try:
        return build_measurement_inventory(
            db.get_connection(), influxdb, calibration_sessions, node_id
        ).response
    except LookupError:
        return _error(404, "node_not_found", "Node not found.")
    except TelemetryUnavailableError:
        return _error(
            503,
            "telemetry_unavailable",
            "Telemetry storage is temporarily unavailable.",
        )


@router.get("/{node_id}/assessment", response_model=NodeAssessmentResponse)
def get_node_assessment(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
    influxdb: InfluxDBClient = Depends(get_influxdb),
    calibration_sessions=Depends(get_calibration_sessions),
):
    try:
        return build_node_assessment(
            db.get_connection(), influxdb, calibration_sessions, node_id
        )
    except LookupError:
        return _error(404, "node_not_found", "Node not found.")
    except TelemetryUnavailableError:
        return _error(
            503,
            "assessment_unavailable",
            "Node assessment is temporarily unavailable.",
        )
    except sqlite3.Error:
        return _error(
            503,
            "assessment_unavailable",
            "Node assessment is temporarily unavailable.",
        )


# ── Patch ──────────────────────────────────────────────────────

def checked_node_updates(conn, current, body: PatchNodeRequest):
    """Validate identity and placement in the caller's snapshot or transaction."""
    node_id = current["node_id"]
    require_registration(current, body.expected_registration_id)
    before = body.expected_identity
    if before is not None and (
        (before.name != current["name"] and
         before.name != (current["name"] or f"NodeGarden-{node_id}"))
        or before.garden_id != current["garden_id"]
        or before.system_id != current["system_id"]
    ):
        raise HTTPException(409, detail={
            "error": "identity_changed",
            "message": "The node's name or placement changed. Check the latest details.",
        })
    updates = {}

    if "name" in body.model_fields_set:
        if body.name is None:
            raise HTTPException(422, detail="name cannot be null")
        updates["name"] = body.name

    if "board_profile_id" in body.model_fields_set:
        # Board identity is a flash-time declaration. A node that reported
        # its own board is authoritative about it — manual selection is the
        # fallback for firmware too old to report, not an override.
        if body.board_profile_id is None:
            raise HTTPException(422, detail="board_profile_id cannot be null")
        if current["board_identity_source"] == "reported":
            raise HTTPException(
                409,
                detail="Node reported its own board profile; manual "
                       "selection cannot override a reported identity",
            )
        known = conn.execute(
            "SELECT 1 FROM board_profiles WHERE board_profile_id = ?",
            (body.board_profile_id,),
        ).fetchone()
        if not known:
            raise HTTPException(422, detail="Board profile not found")
        updates["board_profile_id"] = body.board_profile_id
        updates["board_identity_source"] = "manual"

    # Determine effective garden for system validation
    effective_garden = (
        body.garden_id
        if body.garden_id is not None
        else current["garden_id"]
    )

    if "garden_id" in body.model_fields_set:
        if body.garden_id is None:
            raise HTTPException(422, detail="garden_id cannot be null")
        # Validate garden exists
        g = conn.execute(
            "SELECT 1 FROM gardens WHERE garden_id = ?",
            (body.garden_id,),
        ).fetchone()
        if not g:
            raise HTTPException(422, detail="Garden not found")
        updates["garden_id"] = body.garden_id

        # Auto-clear system on garden change if no system_id in request
        if body.garden_id != current["garden_id"] and body.system_id is None:
            updates["system_id"] = None

    if "system_id" in body.model_fields_set and body.system_id is not None:
        # Validate system belongs to effective garden
        if not effective_garden:
            raise HTTPException(
                422, detail="Cannot assign system without a garden"
            )
        s = conn.execute(
            "SELECT 1 FROM systems "
            "WHERE system_id = ? AND garden_id = ?",
            (body.system_id, effective_garden),
        ).fetchone()
        if not s:
            raise HTTPException(
                422, detail="System does not belong to this garden"
            )
        updates["system_id"] = body.system_id
    elif (
        "system_id" not in updates
        and "system_id" in body.model_fields_set
    ):
        # Explicitly sent system_id: null → unassign
        updates["system_id"] = None

    updates = {
        field: value
        for field, value in updates.items()
        if current[field] != value
    }
    return updates


def write_node_updates(conn, current, updates, now):
    """Apply exactly the checked fields. Publish resulting events after commit."""
    node_id = current["node_id"]
    closures = []
    if updates:
        values_by_field = {**updates, "updated_at": now}
        set_clause = ", ".join(f"{k} = ?" for k in values_by_field)
        values = list(values_by_field.values())

        conn.execute(
            f"UPDATE nodes SET {set_clause} WHERE node_id = ?",
            values + [node_id],
        )

    if any(field in updates for field in ("garden_id", "system_id")):
        closures = reconcile_node_scope(
            conn,
            node_id,
            current["registration_generation"],
            topology_reason=NODE_MOVED,
            resolved_at=now,
        )
    return closures


@router.patch("/{node_id}")
def patch_node(
    node_id: str,
    body: PatchNodeRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    if not body.model_fields_set.intersection({"name", "garden_id", "system_id", "board_profile_id"}):
        raise HTTPException(422, detail="No valid fields to update")

    with db.transaction() as conn:
        current = conn.execute(
            "SELECT * FROM nodes WHERE node_id = ? AND removed_at IS NULL", (node_id,)
        ).fetchone()
        if not current:
            raise HTTPException(404)

        updates = checked_node_updates(conn, current, body)
        now = _now()
        closures = write_node_updates(conn, current, updates, now)

        # If garden_id was newly assigned (or re-confirmed), try to
        # finalize onboarding. No-op if other preconditions aren't met
        # (e.g. config still pending) or if node was already provisioned.
        promoted = False
        if "garden_id" in body.model_fields_set and body.garden_id is not None:
            from ..commands.finalize import try_finalize_onboarding
            promoted = try_finalize_onboarding(conn, node_id, now)

    return publish_node_updates(db, request, node_id, list(updates), closures, promoted, now)


def publish_node_updates(db, request, node_id, updated_fields, closures, promoted, now):
    # OTA F1-B (§5.2): the finalizer recomputed the grant in the transaction
    # above; the committed grant goes to the live session only now.
    ota_sessions = getattr(request.app.state, "ota_sessions", None)
    if ota_sessions is not None and promoted:
        ota_sessions.publish_live_grant(node_id)

    result = get_node(node_id, db)
    ws_manager = getattr(request.app.state, "ws_manager", None)
    emit_episode_closures(ws_manager, closures)
    if ws_manager is not None and promoted:
        emit_node_provisioned(ws_manager, {
            "node_id": node_id,
            "name": result["name"],
            "garden_id": result["garden_id"],
            "config_version": result["config"]["applied_version"],
            "provisioned_at": result["provisioned_at"],
        })
    if ws_manager is not None and updated_fields:
        emit_node_updated(ws_manager, {
            "node_id": node_id,
            "name": result["name"],
            "garden_id": result["garden_id"],
            "garden_name": result["garden_name"],
            "system_id": result["system_id"],
            "system_name": result["system_name"],
            "updated_fields": updated_fields,
            "updated_at": now,
        })
    return result


@router.get("/removal/media")
def removal_status(db: SQLiteManager = Depends(get_db)):
    """Report unfinished cleanup and the last failed removal per active node."""
    events = db.get_connection().execute(
        """SELECT e.event_code, e.node_id, e.generation_id, n.registration_generation,
                  n.removed_at
           FROM node_events e JOIN nodes n USING(node_id)
           WHERE e.category='camera' AND e.event_id GLOB 'ngrm_*'
             AND e.event_code IN (?,?,?,?)
           ORDER BY e.rowid DESC""", (STAGING, RESTORE, CLEANUP, RESTORED)
    ).fetchall()
    items = {}
    cleanup = 0
    for event in events:
        if event["event_code"] == CLEANUP:
            cleanup += 1
        elif not event["removed_at"] and event["generation_id"] == event["registration_generation"]:
            items.setdefault(event["node_id"], {
                "node_id": event["node_id"],
                "registration_id": registration_id(event["generation_id"]),
                "state": event["event_code"],
            })
    return {
        "items": list(items.values()),
        "cleanup_pending": cleanup,
        "recovery_pending": sum(event["event_code"] == RESTORE for event in events),
    }


# ── Delete ─────────────────────────────────────────────────────

@router.delete("/{node_id}", status_code=204)
def delete_node(
    node_id: str,
    request: Request,
    db: SQLiteManager = Depends(get_db),
    expected_registration_id: str | None = None,
):
    """End the registration only after reversible staging of its camera media."""
    with db.transaction() as conn:
        active = conn.execute(
            "SELECT node_id, registration_generation FROM nodes "
            "WHERE node_id = ? AND removed_at IS NULL", (node_id,),
        ).fetchone()
    if not active:
        raise HTTPException(404)
    require_registration(active, expected_registration_id)
    try:
        with serialized_media(wait=False):
            removal = purge_node_camera_media(db, node_id, active)
            try:
                node, closures, deleted_rules = _retire_node(db, node_id, active, removal)
            except Exception:
                if not removal.finish(False):
                    raise MediaPurgeFailed(RESTORE)
                raise
            try:
                pending_cleanup = not removal.finish(True)
            except sqlite3.Error:
                # The retirement committed. Its cleanup marker survives.
                log.exception("Camera media cleanup pending after node removal")
                pending_cleanup = True
    except MediaBusy as error:
        raise HTTPException(409, detail={
            "error": "media_busy",
            "message": "Camera media is busy. Check its status before trying again.",
        }) from error
    except MediaPurgeFailed as error:
        raise HTTPException(500, detail={
            "error": "storage_failed",
            "media_state": error.state,
            "message": (
                "Removal stopped. No camera media was permanently deleted by this attempt."
                if error.state == RESTORED else
                "Removal stopped. Some camera media still needs recovery. Do not retry."
            ),
        }) from error

    generation_id = node["registration_generation"]
    ota_sessions = getattr(request.app.state, "ota_sessions", None)
    if ota_sessions is not None:
        ota_sessions.publish_live_grant(node_id)

    # A new registration can already be serving requests after the commit.
    # Retire only the captures belonging to the generation just removed.
    calibration_sessions = getattr(request.app.state, "calibration_sessions", None)
    if calibration_sessions is not None:
        try:
            calibration_sessions.destroy(node_id, generation_id=generation_id)
        except Exception:
            log.exception("Calibration memory cleanup failed after removing %s", node_id)
    analog_scaling = getattr(request.app.state, "analog_scaling", None)
    if analog_scaling is not None:
        try:
            analog_scaling.clear_node(node_id, generation_id=generation_id)
        except Exception:
            log.exception("Analog scaling cleanup failed after removing %s", node_id)

    ws_manager = getattr(request.app.state, "ws_manager", None)
    emit_episode_closures(ws_manager, closures)
    if ws_manager is not None:
        try:
            for rule in deleted_rules:
                emit_alert_rule_removed(ws_manager, dict(rule))
            emit_node_removed(
                ws_manager,
                node_id,
                {
                    **({"registration_id": expected_registration_id}
                       if expected_registration_id is not None else {}),
                    "node_name": node["node_name"],
                    "garden_id": node["garden_id"],
                    "garden_name": node["garden_name"],
                    "system_id": node["system_id"],
                    "system_name": node["system_name"],
                },
            )
        except Exception:
            log.exception("node_removed emission failed after removing %s", node_id)

    if pending_cleanup:
        return JSONResponse(status_code=202, content={"media_state": CLEANUP})


def _retire_node(db, node_id, active, removal):
    with db.transaction() as conn:
        node = conn.execute(
            """
            SELECT n.node_id, n.name AS node_name,
                   n.registration_generation,
                   n.garden_id, g.name AS garden_name,
                   n.system_id, s.name AS system_name
            FROM nodes n
            LEFT JOIN gardens g ON n.garden_id = g.garden_id
            LEFT JOIN systems s ON n.system_id = s.system_id
            WHERE n.node_id = ? AND n.removed_at IS NULL
            """,
            (node_id,),
        ).fetchone()
        if not node:
            raise HTTPException(404)

        # The purge uses filesystem I/O outside the write transaction.
        # Never retire a replacement registration that appeared in between.
        if node["registration_generation"] != active["registration_generation"]:
            raise HTTPException(409, detail={
                "error": "registration_changed",
                "message": "The registration changed during removal. Check the current node.",
            })
        now = _now()
        generation_id = node["registration_generation"]

        closures = close_open_episodes_for_node_generation(
            conn, node_id, generation_id, NODE_REMOVED, resolved_at=now,
        )
        deleted_rules = conn.execute(
            "SELECT alert_rule_id, scope_type, scope_id FROM alert_rules "
            "WHERE scope_type = 'node' AND scope_id = ? "
            "ORDER BY alert_rule_id",
            (node_id,),
        ).fetchall()

        # Block and terminalize active work before the registry disappears.
        conn.execute(
            """
            UPDATE node_commands
            SET delivery_status = 'failed', failure_reason = 'node_removed',
                ack_deadline_at = NULL, next_attempt_at = NULL, terminal_at = ?
            WHERE node_id = ? AND generation_id = ?
              AND delivery_status IN ('pending', 'sent')
            """,
            (now, node_id, generation_id),
        )
        conn.execute(
            """
            UPDATE calibration_records
            SET status = CASE WHEN status = 'pending_apply'
                              THEN 'invalid' ELSE 'superseded' END
            WHERE node_id = ? AND calibration_id IN (
                SELECT calibration_id FROM calibration_record_lifecycles
                WHERE generation_id = ?
            )
              AND status IN ('pending_apply', 'active')
            """,
            (node_id, generation_id),
        )
        conn.execute(
            "DELETE FROM alert_rules WHERE scope_type = 'node' AND scope_id = ?",
            (node_id,),
        )
        conn.execute("DELETE FROM node_runtime_state WHERE node_id = ?", (node_id,))
        conn.execute("DELETE FROM node_config_state WHERE node_id = ?", (node_id,))
        conn.execute(
            """
            UPDATE node_lifecycle_history
            SET node_name = ?, garden_id = ?, garden_name = ?,
                system_id = ?, system_name = ?, removed_at = ?
            WHERE generation_id = ?
            """,
            (
                node["node_name"], node["garden_id"], node["garden_name"],
                node["system_id"], node["system_name"], now, generation_id,
            ),
        )
        changed = conn.execute(
            "UPDATE nodes SET removed_at = ?, updated_at = ?, "
            "name = NULL, garden_id = NULL, system_id = NULL, "
            "provisioning_state = 'discovered' "
            "WHERE node_id = ? AND removed_at IS NULL",
            (now, now, node_id),
        ).rowcount
        if not changed:
            raise HTTPException(404)
        # OTA F1-B (§5.2): the removal changes the registration, so the grant
        # is recomputed in this transaction and published after it.
        recompute_grant(conn, node_id)
        removal.commit(conn)
    return node, closures, deleted_rules
