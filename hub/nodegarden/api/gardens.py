"""
Gardens & Systems — /api/gardens

Pure CRUD against SQLite Domain A. No MQTT interaction.
Systems are always nested under a garden.
"""

import secrets
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .deps import get_db
from ..alerts.lifecycle import (
    RULE_DELETED,
    TOPOLOGY_CHANGED,
    close_open_episodes_for_rules,
    emit_episode_closures,
    reconcile_node_scope,
)
from ..db.sqlite import SQLiteManager
from ..ws.events import (
    emit_alert_rule_removed,
    emit_garden_created,
    emit_garden_removed,
    emit_garden_updated,
    emit_node_updated,
    emit_system_created,
    emit_system_removed,
    emit_system_updated,
)

router = APIRouter(prefix="/api/gardens", tags=["gardens"])


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _garden_id() -> str:
    return f"g_{secrets.token_hex(6)}"


def _system_id() -> str:
    return f"s_{secrets.token_hex(6)}"


# ── Request models ─────────────────────────────────────────────

# The Hub ships independently of the frontend. Tests check both local
# image sizes against these public IDs. Board illustrations are read-only.
GardenImage = Literal[
    "garden.home", "garden.balcony", "garden.terrace",
    "garden.greenhouse", "garden.vegetable-plot", "garden.windowsill",
    "garden.grow-tent", "garden.grow-rack", "garden.default",
]
SystemImage = Literal[
    "system.default",
    "system.ground-bed.neutral", "system.ground-bed.mixed",
    "system.ground-bed.strawberry", "system.ground-bed.lettuce",
    "system.ground-bed.tomato", "system.ground-bed.carrot",
    "system.raised-bed.neutral", "system.raised-bed.mixed",
    "system.raised-bed.herbs", "system.raised-bed.lettuce",
    "system.raised-bed.strawberry", "system.raised-bed.radish",
    "system.pot.neutral", "system.pot.chili",
    "system.pot.tomato", "system.pot.bell-pepper",
    "system.pot.strawberry", "system.pot.herbs",
    "system.planter-box.neutral", "system.planter-box.herbs",
    "system.planter-box.strawberry", "system.planter-box.lettuce",
    "system.planter-box.chili", "system.planter-box.radish",
    "system.grow-tower.neutral", "system.grow-tower.strawberry",
    "system.grow-tower.lettuce", "system.grow-tower.herbs",
    "system.grow-tower.pak-choi",
    "system.nft-channel.neutral", "system.nft-channel.lettuce",
    "system.nft-channel.basil", "system.nft-channel.strawberry",
    "system.nft-channel.pak-choi",
    "system.water-culture.neutral", "system.water-culture.pak-choi",
    "system.water-culture.lettuce", "system.water-culture.basil",
    "system.water-culture.strawberry",
    "system.dutch-buckets.neutral", "system.dutch-buckets.tomato",
    "system.dutch-buckets.bell-pepper", "system.dutch-buckets.cucumber",
    "system.dutch-buckets.chili", "system.dutch-buckets.eggplant",
]


class CreateGardenRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None


class PatchGardenRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    image_id: GardenImage | None = None


class GardenOrderRequest(BaseModel):
    order: list[str]


class CreateSystemRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class PatchSystemRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    image_id: SystemImage | None = None


# ── Helpers ────────────────────────────────────────────────────

_GARDENS = """
    SELECT g.*, i.image_id FROM gardens g
    LEFT JOIN object_images i USING (garden_id)
"""
_SYSTEMS = """
    SELECT s.system_id, s.name, s.created_at, s.updated_at, i.image_id
    FROM systems s LEFT JOIN object_images i USING (system_id)
"""


def _apply_patch(conn, kind: Literal["garden", "system"], current, requested: dict) -> list[str]:
    """Update only changed public model fields in the caller's transaction."""
    updates = {k: v for k, v in requested.items() if current[k] != v}
    if not updates:
        return []
    fields = list(updates)
    key = f"{kind}_id"
    object_id = current[key]
    if "image_id" in updates:
        image_id = updates.pop("image_id")
        if image_id is None:
            conn.execute(f"DELETE FROM object_images WHERE {key} = ?", (object_id,))
        else:
            conn.execute(
                f"INSERT INTO object_images ({key}, image_id) VALUES (?, ?) "
                f"ON CONFLICT({key}) DO UPDATE SET image_id = excluded.image_id",
                (object_id, image_id),
            )

    updates["updated_at"] = _now()
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(
        f"UPDATE {kind}s SET {set_clause} WHERE {key} = ?",
        [*updates.values(), object_id],
    )
    return fields


def _build_garden_response(conn, garden_row) -> dict:
    """Build a full garden object with systems and node counts."""
    gid = garden_row["garden_id"]

    systems = conn.execute(
        _SYSTEMS + " WHERE s.garden_id = ? ORDER BY s.name ASC",
        (gid,),
    ).fetchall()

    node_count = conn.execute(
        "SELECT COUNT(*) FROM nodes "
        "WHERE garden_id = ? AND provisioning_state = 'provisioned' "
        "AND removed_at IS NULL",
        (gid,),
    ).fetchone()[0]

    unassigned = conn.execute(
        "SELECT COUNT(*) FROM nodes "
        "WHERE garden_id = ? AND provisioning_state = 'provisioned' "
        "AND system_id IS NULL AND removed_at IS NULL",
        (gid,),
    ).fetchone()[0]

    return {
        "garden_id": gid,
        "name": garden_row["name"],
        "description": garden_row["description"],
        "image_id": garden_row["image_id"],
        "display_order": garden_row["display_order"],
        "created_at": garden_row["created_at"],
        "updated_at": garden_row["updated_at"],
        "systems": [dict(s) for s in systems],
        "node_count": node_count,
        "unassigned_node_count": unassigned,
    }


# ── Garden endpoints ───────────────────────────────────────────

@router.get("")
def list_gardens(db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    rows = conn.execute(
        _GARDENS + " ORDER BY display_order ASC, created_at ASC"
    ).fetchall()
    return {"items": [_build_garden_response(conn, r) for r in rows]}


@router.post("", status_code=201)
def create_garden(
    body: CreateGardenRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    now = _now()
    gid = _garden_id()

    with db.transaction() as conn:
        max_order = conn.execute(
            "SELECT COALESCE(MAX(display_order), -1) FROM gardens"
        ).fetchone()[0]

        conn.execute(
            """
            INSERT INTO gardens (garden_id, name, description,
                                 display_order, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (gid, body.name, body.description, max_order + 1, now, now),
        )

    conn = db.get_connection()
    row = conn.execute(
        _GARDENS + " WHERE g.garden_id = ?", (gid,)
    ).fetchone()
    result = _build_garden_response(conn, row)
    ws_manager = getattr(request.app.state, "ws_manager", None)
    if ws_manager is not None:
        emit_garden_created(ws_manager, {"garden_id": gid})
    return result


@router.get("/{garden_id}")
def get_garden(garden_id: str, db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    row = conn.execute(
        _GARDENS + " WHERE g.garden_id = ?", (garden_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404)

    resp = _build_garden_response(conn, row)

    # Detail view includes node list
    nodes = conn.execute(
        """
        SELECT n.node_id, n.name, n.system_id, n.provisioning_state,
               s.name AS system_name,
               COALESCE(nrs.connectivity_status, 'unknown')
                   AS connectivity_status
        FROM nodes n
        LEFT JOIN systems s ON n.system_id = s.system_id
        LEFT JOIN node_runtime_state nrs ON n.node_id = nrs.node_id
        WHERE n.garden_id = ? AND n.removed_at IS NULL
        ORDER BY CASE n.provisioning_state
            WHEN 'discovered' THEN 0 WHEN 'onboarding' THEN 1
            ELSE 2 END,
            n.name ASC NULLS LAST
        """,
        (garden_id,),
    ).fetchall()
    resp["nodes"] = [
        {
            "node_id": n["node_id"],
            "name": n["name"],
            "system_id": n["system_id"],
            "system_name": n["system_name"],
            "provisioning_state": n["provisioning_state"],
            "connectivity_status": n["connectivity_status"],
        }
        for n in nodes
    ]
    return resp


@router.patch("/{garden_id}")
def patch_garden(
    garden_id: str,
    body: PatchGardenRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    requested = body.model_dump(exclude_unset=True)
    if body.name is None:
        requested.pop("name", None)
    if not requested:
        raise HTTPException(422, detail="No valid fields to update")

    with db.transaction() as conn:
        current = conn.execute(
            _GARDENS + " WHERE g.garden_id = ?", (garden_id,)
        ).fetchone()
        if not current:
            raise HTTPException(404)
        updated_fields = _apply_patch(conn, "garden", current, requested)
        row = conn.execute(
            _GARDENS + " WHERE g.garden_id = ?", (garden_id,)
        ).fetchone()
        result = _build_garden_response(conn, row)

    ws_manager = getattr(request.app.state, "ws_manager", None)
    if ws_manager is not None and updated_fields:
        emit_garden_updated(ws_manager, {
            "garden_id": garden_id,
            "updated_fields": updated_fields,
        })
    return result


@router.delete("/{garden_id}", status_code=204)
def delete_garden(
    garden_id: str,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    closures = []
    deleted_rules = []
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT 1 FROM gardens WHERE garden_id = ?", (garden_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404)

        # Check for assigned nodes (ON DELETE RESTRICT)
        node_count = conn.execute(
            "SELECT COUNT(*) FROM nodes WHERE garden_id = ? AND removed_at IS NULL", (garden_id,)
        ).fetchone()[0]
        if node_count > 0:
            raise HTTPException(
                409,
                detail={
                    "error": "nodes_assigned",
                    "message": f"{node_count} node(s) still assigned. "
                    "Move or remove them first.",
                },
            )
        deleted_rules = conn.execute(
            """
            SELECT alert_rule_id, scope_type, scope_id
            FROM alert_rules
            WHERE (scope_type = 'garden' AND scope_id = ?)
               OR (scope_type = 'system' AND scope_id IN (
                    SELECT system_id FROM systems WHERE garden_id = ?
               ))
            ORDER BY alert_rule_id
            """,
            (garden_id, garden_id),
        ).fetchall()
        closures = close_open_episodes_for_rules(
            conn,
            [rule["alert_rule_id"] for rule in deleted_rules],
            RULE_DELETED,
        )
        if deleted_rules:
            conn.executemany(
                "DELETE FROM alert_rules WHERE alert_rule_id = ?",
                [(rule["alert_rule_id"],) for rule in deleted_rules],
            )
        conn.execute("DELETE FROM gardens WHERE garden_id = ?", (garden_id,))

    ws_manager = getattr(request.app.state, "ws_manager", None)
    emit_episode_closures(ws_manager, closures)
    if ws_manager is not None:
        for rule in deleted_rules:
            emit_alert_rule_removed(ws_manager, dict(rule))
        emit_garden_removed(ws_manager, {"garden_id": garden_id})


@router.put("/order")
def set_garden_order(
    body: GardenOrderRequest,
    db: SQLiteManager = Depends(get_db),
):
    now = _now()

    with db.transaction() as conn:
        existing = {
            r[0]
            for r in conn.execute("SELECT garden_id FROM gardens").fetchall()
        }
        requested = set(body.order)
        if existing != requested:
            raise HTTPException(
                400,
                detail={
                    "error": "incomplete_order",
                    "message": "Must include all garden IDs exactly once.",
                },
            )
        for i, gid in enumerate(body.order):
            conn.execute(
                "UPDATE gardens SET display_order = ?, updated_at = ? "
                "WHERE garden_id = ?",
                (i, now, gid),
            )

    return list_gardens(db)


# ── System endpoints ───────────────────────────────────────────

@router.post("/{garden_id}/systems", status_code=201)
def create_system(
    garden_id: str,
    body: CreateSystemRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    now = _now()
    sid = _system_id()

    with db.transaction() as conn:
        garden = conn.execute(
            "SELECT 1 FROM gardens WHERE garden_id = ?", (garden_id,)
        ).fetchone()
        if not garden:
            raise HTTPException(404)

        # Check uniqueness
        dup = conn.execute(
            "SELECT 1 FROM systems WHERE garden_id = ? AND name = ?",
            (garden_id, body.name),
        ).fetchone()
        if dup:
            raise HTTPException(
                409,
                detail={
                    "error": "duplicate_name",
                    "message": f"System '{body.name}' already exists in this garden.",
                },
            )

        conn.execute(
            """
            INSERT INTO systems (system_id, garden_id, name,
                                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sid, garden_id, body.name, now, now),
        )

        result = dict(conn.execute(
            _SYSTEMS + " WHERE s.system_id = ?", (sid,)
        ).fetchone())

    ws_manager = getattr(request.app.state, "ws_manager", None)
    if ws_manager is not None:
        emit_system_created(ws_manager, {
            "garden_id": garden_id,
            "system_id": sid,
        })
    return result


@router.patch("/{garden_id}/systems/{system_id}")
def patch_system(
    garden_id: str,
    system_id: str,
    body: PatchSystemRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    requested = body.model_dump(exclude_unset=True)
    if not requested or ("name" in requested and body.name is None):
        raise HTTPException(422, detail="Expected a system name or image_id")

    with db.transaction() as conn:
        row = conn.execute(
            _SYSTEMS + " WHERE s.system_id = ? AND s.garden_id = ?",
            (system_id, garden_id),
        ).fetchone()
        if not row:
            raise HTTPException(404)

        if "name" in requested and conn.execute(
            "SELECT 1 FROM systems WHERE garden_id = ? AND name = ? "
            "AND system_id != ?",
            (garden_id, body.name, system_id),
        ).fetchone():
            raise HTTPException(
                409,
                detail={
                    "error": "duplicate_name",
                    "message": f"System '{body.name}' already exists in this garden.",
                },
            )

        updated_fields = _apply_patch(conn, "system", row, requested)
        result = dict(conn.execute(
            _SYSTEMS + " WHERE s.system_id = ?", (system_id,)
        ).fetchone())

    ws_manager = getattr(request.app.state, "ws_manager", None)
    if ws_manager is not None and updated_fields:
        emit_system_updated(ws_manager, {
            "garden_id": garden_id,
            "system_id": system_id,
            "updated_fields": updated_fields,
        })
    return result


@router.delete("/{garden_id}/systems/{system_id}", status_code=204)
def delete_system(
    garden_id: str,
    system_id: str,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    now = _now()
    closures = []
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT 1 FROM systems WHERE system_id = ? AND garden_id = ?",
            (system_id, garden_id),
        ).fetchone()
        if not row:
            raise HTTPException(404)

        deleted_rules = conn.execute(
            "SELECT alert_rule_id, scope_type, scope_id FROM alert_rules "
            "WHERE scope_type = 'system' AND scope_id = ? "
            "ORDER BY alert_rule_id",
            (system_id,),
        ).fetchall()
        affected_nodes = conn.execute(
            """
            SELECT n.node_id, n.name, n.garden_id, g.name AS garden_name,
                   n.registration_generation
            FROM nodes n
            LEFT JOIN gardens g ON g.garden_id = n.garden_id
            WHERE n.system_id = ? AND n.removed_at IS NULL
            ORDER BY n.node_id
            """,
            (system_id,),
        ).fetchall()

        closures = close_open_episodes_for_rules(
            conn,
            [rule["alert_rule_id"] for rule in deleted_rules],
            RULE_DELETED,
            resolved_at=now,
        )

        conn.execute(
            "DELETE FROM alert_rules "
            "WHERE scope_type = 'system' AND scope_id = ?",
            (system_id,),
        )
        conn.execute("DELETE FROM systems WHERE system_id = ?", (system_id,))
        if affected_nodes:
            conn.executemany(
                "UPDATE nodes SET updated_at = ? WHERE node_id = ?",
                [(now, node["node_id"]) for node in affected_nodes],
            )
            for node in affected_nodes:
                closures.extend(reconcile_node_scope(
                    conn,
                    node["node_id"],
                    node["registration_generation"],
                    topology_reason=TOPOLOGY_CHANGED,
                    resolved_at=now,
                ))

    ws_manager = getattr(request.app.state, "ws_manager", None)
    emit_episode_closures(ws_manager, closures)
    if ws_manager is not None:
        for rule in deleted_rules:
            emit_alert_rule_removed(ws_manager, dict(rule))
        for node in affected_nodes:
            emit_node_updated(ws_manager, {
                "node_id": node["node_id"],
                "name": node["name"],
                "garden_id": node["garden_id"],
                "garden_name": node["garden_name"],
                "system_id": None,
                "system_name": None,
                "updated_fields": ["system_id"],
                "updated_at": now,
            })
        emit_system_removed(ws_manager, {
            "garden_id": garden_id,
            "system_id": system_id,
        })
