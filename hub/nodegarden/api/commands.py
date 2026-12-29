"""
Commands — /api/nodes/{node_id}/commands

Command visibility, retry, and operative commands.
Domain-specific command creation (config, calibrate, OTA)
lives in their respective API groups — commands appear here
as records with delivery tracking.

Delivery principle: API writes intent to SQLite. Backend
pipeline handles MQTT publish, ack tracking, and retry.
The API never publishes MQTT directly.
"""

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from ..api.deps import get_db
from ..db.sqlite import SQLiteManager
from ..node_detail.registration import require_registration
from ..commands.service import (
    ACTIVE_STATUSES,
    TERMINAL_STATUSES,
    command_to_dict,
    create_command,
    retry_availability,
)

router = APIRouter(prefix="/api/nodes/{node_id}/commands", tags=["commands"])


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_node(conn, node_id: str):
    """Validate node exists, return row."""
    row = conn.execute(
        "SELECT node_id, provisioning_state, registration_generation "
        "FROM nodes WHERE node_id = ? AND removed_at IS NULL",
        (node_id,),
    ).fetchone()
    if not row:
        raise HTTPException(
            404,
            detail={"error": "node_not_found", "message": "Node not found."},
        )
    return row


def _command_detail(conn, row) -> dict:
    """Build full command detail with payload."""
    d = command_to_dict(conn, row)

    # Resolve payload
    if row["cmd_type"] == "config" and row["config_version"]:
        rev = conn.execute(
            "SELECT payload_json FROM node_config_revisions "
            "WHERE node_id = ? AND config_version = ?",
            (row["node_id"], row["config_version"]),
        ).fetchone()
        d["payload"] = json.loads(rev["payload_json"]) if rev else None
    else:
        d["payload"] = (
            json.loads(row["payload_json"]) if row["payload_json"] else None
        )

    d["ack_payload"] = (
        json.loads(row["ack_payload_json"]) if row["ack_payload_json"] else None
    )
    return d


# ── List ───────────────────────────────────────────────────────

@router.get("")
def list_commands(
    node_id: str,
    cmd_type: str | None = Query(None),
    delivery_status: str | None = Query(None),
    active: bool | None = Query(
        None,
        description=(
            "True returns only commands the hub is still working on "
            "(pending or sent); false returns only terminal ones. Active is "
            "two statuses, so it cannot be expressed with delivery_status."
        ),
    ),
    limit: int = Query(50, ge=1, le=200),
    before_created_at: str | None = Query(None),
    before_command_id: str | None = Query(None),
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    _require_node(conn, node_id)

    node = _require_node(conn, node_id)
    where = ["nc.node_id = ?", "nc.generation_id = ?"]
    params: list = [node_id, node["registration_generation"]]

    if cmd_type:
        where.append("nc.cmd_type = ?")
        params.append(cmd_type)
    if delivery_status:
        where.append("nc.delivery_status = ?")
        params.append(delivery_status)
    if active is not None:
        statuses = ACTIVE_STATUSES if active else TERMINAL_STATUSES
        where.append(
            f"nc.delivery_status IN ({','.join('?' for _ in statuses)})"
        )
        params.extend(statuses)

    # Cursor pagination
    if before_created_at and before_command_id:
        where.append(
            "(nc.created_at < ? OR "
            "(nc.created_at = ? AND nc.command_id < ?))"
        )
        params.extend([before_created_at, before_created_at, before_command_id])

    where_str = " AND ".join(where)

    rows = conn.execute(
        f"""
        SELECT * FROM node_commands nc
        WHERE {where_str}
        ORDER BY nc.created_at DESC, nc.command_id DESC
        LIMIT ?
        """,
        params + [limit + 1],
    ).fetchall()

    has_more = len(rows) > limit
    items = [command_to_dict(conn, r) for r in rows[:limit]]

    result = {"items": items, "has_more": has_more}
    if has_more and items:
        last = items[-1]
        result["next_cursor"] = {
            "before_created_at": last["created_at"],
            "before_command_id": last["command_id"],
        }

    return result


# ── Detail ─────────────────────────────────────────────────────

@router.get("/{command_id}")
def get_command(
    node_id: str,
    command_id: str,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    row = conn.execute(
        "SELECT * FROM node_commands WHERE command_id = ? AND node_id = ? "
        "AND generation_id = ?",
        (command_id, node_id, node["registration_generation"]),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return _command_detail(conn, row)


# ── Retry ──────────────────────────────────────────────────────

@router.post("/{command_id}/retry")
def retry_command(
    node_id: str,
    command_id: str,
    db: SQLiteManager = Depends(get_db),
    expected_registration_id: str | None = None,
):
    with db.transaction() as conn:
        node = _require_node(conn, node_id)
        require_registration(node, expected_registration_id)
        row = conn.execute(
            "SELECT * FROM node_commands WHERE command_id = ? AND node_id = ? "
            "AND generation_id = ?",
            (command_id, node_id, node["registration_generation"]),
        ).fetchone()
        if not row:
            raise HTTPException(404)

        allowed = retry_availability(conn, row)
        if allowed["availability"] == "blocked":
            raise HTTPException(
                409,
                detail={
                    "error": allowed["reason_code"],
                    "message": allowed["reason_message"],
                },
            )
        payload = json.loads(row["payload_json"]) if row["payload_json"] else None
        new_row = create_command(
            conn,
            node_id,
            row["cmd_type"],
            payload=payload,
            config_version=row["config_version"],
            origin=row["origin"],
            expects_ack=bool(row["expects_ack"]),
            restart_expected=bool(row["restart_expected"]),
            retry_of_command_id=command_id,
        )
        conn.execute(
            "UPDATE node_commands SET retry_count = ? WHERE command_id = ?",
            (row["retry_count"] + 1, new_row["command_id"]),
        )
        if row["cmd_type"] == "config":
            conn.execute(
                """
                UPDATE node_config_state
                SET sync_status = 'pending_delivery', updated_at = ?
                WHERE node_id = ?
                """,
                (_now(), node_id),
            )

    conn = db.get_connection()
    created = conn.execute(
        "SELECT * FROM node_commands WHERE command_id = ?", (new_row["command_id"],)
    ).fetchone()
    return _command_detail(conn, created)


def _firmware_unsupported(action: str):
    raise HTTPException(
        422,
        detail={
            "error": "firmware_not_supported",
            "message": f"The current firmware does not support {action}.",
        },
    )


@router.post("/find", status_code=422)
def create_find(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
    expected_registration_id: str | None = None,
):
    conn = db.get_connection()
    require_registration(_require_node(conn, node_id), expected_registration_id)
    _firmware_unsupported("Find")


@router.post("/on-demand", status_code=422)
def create_on_demand(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
    expected_registration_id: str | None = None,
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    require_registration(node, expected_registration_id)
    if node["provisioning_state"] != "provisioned":
        raise HTTPException(
            409,
            detail={"error": "command_conflict", "message": "Node not provisioned."},
        )
    _firmware_unsupported("Keep awake")


@router.post("/sleep", status_code=422)
def create_sleep(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
    expected_registration_id: str | None = None,
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    require_registration(node, expected_registration_id)
    if node["provisioning_state"] != "provisioned":
        raise HTTPException(
            409,
            detail={"error": "command_conflict", "message": "Node not provisioned."},
        )
    _firmware_unsupported("Sleep")
