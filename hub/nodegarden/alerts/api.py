"""
Alerts — /api/alerts

Rules CRUD and event visibility. Alert evaluation happens
in the ingestion pipeline (not via API).
"""

import secrets
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..api.deps import get_db
from ..api.journal import read_attention_window
from ..db.sqlite import SQLiteManager
from ..liveness.inventory import load_applied_measurement_expectations
from .attention import attention_revision, verified_measurements
from .lifecycle import (
    event_to_dict,
    MANUAL,
    RULE_CHANGED,
    RULE_DELETED,
    RULE_DISABLED,
    close_open_episodes_for_rule,
    emit_episode_closures,
)
from ..ws.events import (
    emit_alert_resolved,
    emit_alert_rule_created,
    emit_alert_rule_removed,
    emit_alert_rule_updated,
)

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_SINGLE_VALUE_OPS = {"lt", "lte", "gt", "gte", "eq", "neq"}
_RANGE_OPS = {"outside_range", "inside_range"}
_ALL_OPS = _SINGLE_VALUE_OPS | _RANGE_OPS
_SEVERITIES = {"info", "warning", "error", "critical"}
_SCOPE_TYPES = {"global", "garden", "system", "node"}
_CONDITION_FIELDS = {
    "measurement_id",
    "operator",
    "threshold_value",
    "threshold_min",
    "threshold_max",
}


# ── Request models ─────────────────────────────────────────────

class CreateRuleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    measurement_id: str = Field(min_length=1, max_length=100)
    operator: str
    threshold_value: float | None = None
    threshold_min: float | None = None
    threshold_max: float | None = None
    severity: str = "warning"
    scope_type: str
    scope_id: str | None = None
    enabled: bool = True
    notify: bool = True
    cooldown_seconds: int | None = None


class ExpectedCondition(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    measurement_id: str = Field(min_length=1, max_length=100, pattern=r"\S")
    operator: str
    threshold_value: float | None
    threshold_min: float | None
    threshold_max: float | None


class PatchRuleRequest(BaseModel):
    expected_condition: ExpectedCondition | None = None
    name: str | None = None
    measurement_id: str | None = None
    operator: str | None = None
    threshold_value: float | None = None
    threshold_min: float | None = None
    threshold_max: float | None = None
    severity: str | None = None
    scope_type: str | None = None
    scope_id: str | None = None
    enabled: bool | None = None
    notify: bool | None = None
    cooldown_seconds: int | None = None


class RuleImpactPreviewRequest(BaseModel):
    scope_type: Literal["global", "garden", "system", "node"]
    scope_id: str | None = None
    measurement_id: str = Field(min_length=1, max_length=100)

    @field_validator("measurement_id")
    @classmethod
    def measurement_id_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("measurement_id must not be blank")
        return value


class RuleImpactPreviewResponse(BaseModel):
    total_provisioned_nodes: int = Field(ge=0)
    matched_node_count: int = Field(ge=0)
    unknown_config_node_count: int = Field(ge=0)


def _validate_threshold_fields(
    operator: str,
    threshold_value: float | None,
    threshold_min: float | None,
    threshold_max: float | None,
) -> None:
    if operator in _SINGLE_VALUE_OPS:
        if threshold_value is None:
            raise HTTPException(
                422, detail=f"operator '{operator}' requires threshold_value"
            )
        if threshold_min is not None or threshold_max is not None:
            raise HTTPException(
                422, detail=f"operator '{operator}' must not set threshold_min/max"
            )
    elif operator in _RANGE_OPS:
        if threshold_min is None or threshold_max is None:
            raise HTTPException(
                422, detail=f"operator '{operator}' requires threshold_min + threshold_max"
            )
        if threshold_min >= threshold_max:
            raise HTTPException(
                422, detail="threshold_min must be strictly less than threshold_max"
            )
        if threshold_value is not None:
            raise HTTPException(
                422, detail=f"operator '{operator}' must not set threshold_value"
            )
    else:
        raise HTTPException(422, detail=f"Invalid operator: {operator}")


def _validate_scope(
    conn, scope_type: str, scope_id: str | None
) -> None:
    if scope_type not in _SCOPE_TYPES:
        raise HTTPException(422, detail=f"Invalid scope_type: {scope_type}")
    if scope_type == "global":
        if scope_id is not None:
            raise HTTPException(
                422, detail="scope_type='global' must have scope_id=null"
            )
        return
    if scope_id is None:
        raise HTTPException(
            422, detail=f"scope_type='{scope_type}' requires scope_id"
        )
    # Validate existence
    table_map = {"garden": "gardens", "system": "systems", "node": "nodes"}
    id_col = {"garden": "garden_id", "system": "system_id", "node": "node_id"}
    table = table_map[scope_type]
    col = id_col[scope_type]
    row = conn.execute(
        f"SELECT 1 FROM {table} WHERE {col} = ?", (scope_id,)
    ).fetchone()
    if not row:
        raise HTTPException(
            422, detail=f"scope_id '{scope_id}' not found in {table}"
        )


def _rule_to_dict(row) -> dict:
    return {
        "alert_rule_id": row["alert_rule_id"],
        "name": row["name"],
        "measurement_id": row["measurement_id"],
        "operator": row["operator"],
        "threshold_value": row["threshold_value"],
        "threshold_min": row["threshold_min"],
        "threshold_max": row["threshold_max"],
        "severity": row["severity"],
        "scope_type": row["scope_type"],
        "scope_id": row["scope_id"],
        "scope_name": row["scope_name"] if "scope_name" in row.keys() else None,
        "enabled": bool(row["enabled"]),
        "notify": bool(row["notify"]),
        "cooldown_seconds": row["cooldown_seconds"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _fetch_rule_with_scope_name(conn, rule_id: str):
    """Fetch rule + JOIN to resolve scope_name."""
    return conn.execute(
        """
        SELECT ar.*,
            CASE ar.scope_type
                WHEN 'garden' THEN g.name
                WHEN 'system' THEN s.name
                WHEN 'node'   THEN n.name
                ELSE NULL
            END AS scope_name
        FROM alert_rules ar
        LEFT JOIN gardens g ON ar.scope_type='garden' AND ar.scope_id=g.garden_id
        LEFT JOIN systems s ON ar.scope_type='system' AND ar.scope_id=s.system_id
        LEFT JOIN nodes   n ON ar.scope_type='node'   AND ar.scope_id=n.node_id
        WHERE ar.alert_rule_id = ?
        """,
        (rule_id,),
    ).fetchone()


def _rule_event_payload(rule: dict) -> dict:
    return {
        "alert_rule_id": rule["alert_rule_id"],
        "scope_type": rule["scope_type"],
        "scope_id": rule["scope_id"],
    }


def _scope_node_ids(conn, scope_type: str, scope_id: str | None) -> list[str]:
    where = ""
    params: tuple = ()
    if scope_type == "garden":
        where = "AND garden_id = ?"
        params = (scope_id,)
    elif scope_type == "system":
        where = "AND system_id = ?"
        params = (scope_id,)
    elif scope_type == "node":
        where = "AND node_id = ?"
        params = (scope_id,)
    return [
        row["node_id"]
        for row in conn.execute(
            "SELECT node_id FROM nodes "
            "WHERE provisioning_state = 'provisioned' AND removed_at IS NULL "
            f"{where} ORDER BY node_id",
            params,
        ).fetchall()
    ]


# ── Rules ──────────────────────────────────────────────────────

@router.get("/rules")
def list_rules(
    scope_type: str | None = Query(None),
    scope_id: str | None = Query(None),
    measurement_id: str | None = Query(None),
    enabled: bool | None = Query(None),
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()

    where = []
    params: list = []
    if scope_type:
        where.append("ar.scope_type = ?")
        params.append(scope_type)
    if scope_id:
        where.append("ar.scope_id = ?")
        params.append(scope_id)
    if measurement_id:
        where.append("ar.measurement_id = ?")
        params.append(measurement_id)
    if enabled is not None:
        where.append("ar.enabled = ?")
        params.append(1 if enabled else 0)

    where_str = "WHERE " + " AND ".join(where) if where else ""

    rows = conn.execute(
        f"""
        SELECT ar.*,
            CASE ar.scope_type
                WHEN 'garden' THEN g.name
                WHEN 'system' THEN s.name
                WHEN 'node'   THEN n.name
                ELSE NULL
            END AS scope_name
        FROM alert_rules ar
        LEFT JOIN gardens g ON ar.scope_type='garden' AND ar.scope_id=g.garden_id
        LEFT JOIN systems s ON ar.scope_type='system' AND ar.scope_id=s.system_id
        LEFT JOIN nodes   n ON ar.scope_type='node'   AND ar.scope_id=n.node_id
        {where_str}
        ORDER BY
            CASE ar.scope_type
                WHEN 'global' THEN 0 WHEN 'garden' THEN 1
                WHEN 'system' THEN 2 WHEN 'node'   THEN 3
            END,
            ar.name ASC
        """,
        params,
    ).fetchall()

    return {"items": [_rule_to_dict(r) for r in rows]}


@router.get("/rule-measurements")
def rule_measurements(
    response: Response,
    scope_type: Literal["global", "garden", "system", "node"],
    scope_id: str | None = None,
    db: SQLiteManager = Depends(get_db),
):
    """Applied outputs in preview scope. Preserve ambiguous units across nodes."""
    response.headers["Cache-Control"] = "no-store"
    with db.snapshot() as conn:
        _validate_scope(conn, scope_type, scope_id)
        node_ids = _scope_node_ids(conn, scope_type, scope_id)
        applied = load_applied_measurement_expectations(conn, node_ids)
    return {
        "items": [
            {
                "node_id": item["node_id"],
                "node_name": applied["contexts"][item["node_id"]]["node_state"]["name"],
                "measurement_id": item["measurement_id"],
                "display_name": item["display_name"],
                "semantic_type": item["semantic_type"],
                "unit": item["unit"],
            }
            for item in applied["expected_measurements"]
        ],
        "unknown_config_node_count": sum(
            not fact["applied_config_loaded"] for fact in applied["node_coverage"]
        ),
    }


@router.post(
    "/rules/impact-preview",
    response_model=RuleImpactPreviewResponse,
)
def preview_rule_impact(
    body: RuleImpactPreviewRequest,
    db: SQLiteManager = Depends(get_db),
):
    """Count Applied-Config coverage for a prospective Rule."""
    conn = db.get_connection()
    _validate_scope(conn, body.scope_type, body.scope_id)
    node_ids = _scope_node_ids(conn, body.scope_type, body.scope_id)
    applied = load_applied_measurement_expectations(conn, node_ids)

    matched_node_ids = {
        item["node_id"]
        for item in applied["expected_measurements"]
        if item["measurement_id"] == body.measurement_id
    }
    unknown_node_ids = {
        fact["node_id"]
        for fact in applied["node_coverage"]
        if not fact["applied_config_loaded"]
    }
    return {
        "total_provisioned_nodes": len(node_ids),
        "matched_node_count": len(matched_node_ids),
        "unknown_config_node_count": len(unknown_node_ids),
    }


@router.get("/rules/{alert_rule_id}")
def get_rule(alert_rule_id: str, db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    row = _fetch_rule_with_scope_name(conn, alert_rule_id)
    if not row:
        raise HTTPException(404)
    return _rule_to_dict(row)


@router.post("/rules", status_code=201)
def create_rule(
    body: CreateRuleRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    if body.severity not in _SEVERITIES:
        raise HTTPException(422, detail=f"Invalid severity: {body.severity}")

    _validate_threshold_fields(
        body.operator, body.threshold_value,
        body.threshold_min, body.threshold_max,
    )

    if body.cooldown_seconds is not None and body.cooldown_seconds <= 0:
        raise HTTPException(422, detail="cooldown_seconds must be > 0")

    rule_id = f"ar_{secrets.token_hex(8)}"
    now = _now()

    with db.transaction() as conn:
        _validate_scope(conn, body.scope_type, body.scope_id)

        conn.execute(
            """
            INSERT INTO alert_rules (
                alert_rule_id, name, measurement_id,
                operator, threshold_value, threshold_min, threshold_max,
                severity, scope_type, scope_id,
                enabled, notify, cooldown_seconds,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rule_id, body.name, body.measurement_id,
                body.operator, body.threshold_value,
                body.threshold_min, body.threshold_max,
                body.severity, body.scope_type, body.scope_id,
                1 if body.enabled else 0,
                1 if body.notify else 0,
                body.cooldown_seconds,
                now, now,
            ),
        )

    conn = db.get_connection()
    result = _rule_to_dict(_fetch_rule_with_scope_name(conn, rule_id))
    ws_manager = getattr(request.app.state, "ws_manager", None)
    if ws_manager is not None:
        emit_alert_rule_created(ws_manager, _rule_event_payload(result))
    return result


@router.patch("/rules/{alert_rule_id}")
def patch_rule(
    alert_rule_id: str,
    body: PatchRuleRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    updates = body.model_dump(exclude_unset=True)
    expected = updates.pop("expected_condition", None)
    if not updates:
        raise HTTPException(422, detail="Empty body")
    if "scope_type" in updates or "scope_id" in updates:
        raise HTTPException(
            422,
            detail=(
                "Persisted rule scope is immutable; create a replacement "
                "rule and delete the old rule"
            ),
        )

    edits_condition = bool(_CONDITION_FIELDS.intersection(updates))
    if edits_condition:
        if expected is None:
            raise HTTPException(422, detail="Condition edits require expected_condition")
        _validate_threshold_fields(
            expected["operator"], expected["threshold_value"],
            expected["threshold_min"], expected["threshold_max"],
        )

    closures = []
    with db.transaction() as conn:
        current = conn.execute(
            "SELECT * FROM alert_rules WHERE alert_rule_id = ?",
            (alert_rule_id,),
        ).fetchone()
        if not current:
            raise HTTPException(404)

        # Compare before merging a partial edit with a possibly different rule.
        if edits_condition and any(expected[k] != current[k] for k in _CONDITION_FIELDS):
            raise HTTPException(409, detail="Rule condition changed")

        # Compute effective field values for validation
        eff = {k: current[k] for k in current.keys()}
        eff.update(updates)

        if "severity" in updates and eff["severity"] not in _SEVERITIES:
            raise HTTPException(422, detail=f"Invalid severity: {eff['severity']}")

        if any(k in updates for k in ("operator", "threshold_value", "threshold_min", "threshold_max")):
            _validate_threshold_fields(
                eff["operator"], eff["threshold_value"],
                eff["threshold_min"], eff["threshold_max"],
            )

        if updates.get("cooldown_seconds") is not None and updates["cooldown_seconds"] <= 0:
            raise HTTPException(422, detail="cooldown_seconds must be > 0")

        condition_changed = any(
            field in updates and updates[field] != current[field]
            for field in _CONDITION_FIELDS
        )
        disabling = (
            bool(current["enabled"])
            and "enabled" in updates
            and not updates["enabled"]
        )

        # Close under the old monitoring definition, in the same transaction
        # as the Rule mutation. Disable takes precedence when both occur.
        if disabling:
            closures = close_open_episodes_for_rule(
                conn, alert_rule_id, RULE_DISABLED,
            )
        elif condition_changed:
            closures = close_open_episodes_for_rule(
                conn, alert_rule_id, RULE_CHANGED,
            )

        # Normalize booleans for SQLite
        for bk in ("enabled", "notify"):
            if bk in updates:
                updates[bk] = 1 if updates[bk] else 0

        updates["updated_at"] = _now()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values())

        conn.execute(
            f"UPDATE alert_rules SET {set_clause} WHERE alert_rule_id = ?",
            values + [alert_rule_id],
        )

    conn = db.get_connection()
    result = _rule_to_dict(
        _fetch_rule_with_scope_name(conn, alert_rule_id)
    )
    ws_manager = getattr(request.app.state, "ws_manager", None)
    emit_episode_closures(ws_manager, closures)
    if ws_manager is not None:
        emit_alert_rule_updated(ws_manager, _rule_event_payload(result))
    return result


@router.delete("/rules/{alert_rule_id}", status_code=204)
def delete_rule(
    alert_rule_id: str,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    closures = []
    with db.transaction() as conn:
        rule = conn.execute(
            "SELECT alert_rule_id, scope_type, scope_id "
            "FROM alert_rules WHERE alert_rule_id = ?",
            (alert_rule_id,),
        ).fetchone()
        if not rule:
            raise HTTPException(404)
        closures = close_open_episodes_for_rule(
            conn, alert_rule_id, RULE_DELETED,
        )
        cursor = conn.execute(
            "DELETE FROM alert_rules WHERE alert_rule_id = ?",
            (alert_rule_id,),
        )
        if cursor.rowcount == 0:
            raise HTTPException(404)

    ws_manager = getattr(request.app.state, "ws_manager", None)
    emit_episode_closures(ws_manager, closures)
    if ws_manager is not None:
        emit_alert_rule_removed(
            ws_manager,
            _rule_event_payload(dict(rule)),
        )


# ── Events ─────────────────────────────────────────────────────

@router.get("/attention")
def attention(
    request: Request, response: Response, db: SQLiteManager = Depends(get_db)
):
    """Read-only global bell. Keep the existing trigger cursor unchanged."""
    response.headers["Cache-Control"] = "no-store"
    with db.snapshot() as conn:
        window = read_attention_window(request, conn)
        window["attention_revision"] = attention_revision(conn)
        window["verified_measurements"] = verified_measurements(
            conn, window["active"]["items"] + window["recent"]["items"]
        )
        return window


@router.get("/events")
def list_events(
    node_id: str | None = Query(None),
    garden_id: str | None = Query(None),
    system_id: str | None = Query(None),
    lifecycle_status: str | None = Query(None),
    severity: str | None = Query(None),
    alert_rule_id: str | None = Query(None),
    measurement_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    before_triggered_at: str | None = Query(None),
    before_alert_event_id: str | None = Query(None),
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    where = []
    params: list = []

    if node_id:
        where.append("ae.node_id = ?")
        params.append(node_id)
    if garden_id:
        where.append("COALESCE(lh.garden_id, n.garden_id) = ?")
        params.append(garden_id)
    if system_id:
        where.append("COALESCE(lh.system_id, n.system_id) = ?")
        params.append(system_id)
    if lifecycle_status:
        where.append("ae.lifecycle_status = ?")
        params.append(lifecycle_status)
    if severity:
        where.append("ae.severity = ?")
        params.append(severity)
    if alert_rule_id:
        where.append("ae.alert_rule_id = ?")
        params.append(alert_rule_id)
    if measurement_id:
        where.append("ae.measurement_id = ?")
        params.append(measurement_id)
    if before_triggered_at and before_alert_event_id:
        where.append(
            "(ae.triggered_at < ? OR "
            "(ae.triggered_at = ? AND ae.alert_event_id < ?))"
        )
        params.extend([
            before_triggered_at, before_triggered_at, before_alert_event_id
        ])

    where_str = "WHERE " + " AND ".join(where) if where else ""

    rows = conn.execute(
        f"""
        SELECT ae.*, COALESCE(ar.name, ae.rule_name_snapshot) AS rule_name,
               COALESCE(lh.node_name, n.name) AS node_name
        FROM alert_events ae
        LEFT JOIN alert_rules ar ON ae.alert_rule_id = ar.alert_rule_id
        LEFT JOIN nodes n ON ae.node_id = n.node_id
        LEFT JOIN node_lifecycle_history lh
          ON lh.generation_id = ae.generation_id
        {where_str}
        ORDER BY ae.triggered_at DESC, ae.alert_event_id DESC
        LIMIT ?
        """,
        params + [limit + 1],
    ).fetchall()

    has_more = len(rows) > limit
    items = [event_to_dict(r) for r in rows[:limit]]

    result = {"items": items, "has_more": has_more}
    if has_more and items:
        last = items[-1]
        result["next_cursor"] = {
            "before_triggered_at": last["triggered_at"],
            "before_alert_event_id": last["alert_event_id"],
        }
    return result


@router.get("/events/{alert_event_id}")
def get_event(
    alert_event_id: str, db: SQLiteManager = Depends(get_db)
):
    conn = db.get_connection()
    row = conn.execute(
        """
        SELECT ae.*, COALESCE(ar.name, ae.rule_name_snapshot) AS rule_name,
               COALESCE(lh.node_name, n.name) AS node_name
        FROM alert_events ae
        LEFT JOIN alert_rules ar ON ae.alert_rule_id = ar.alert_rule_id
        LEFT JOIN nodes n ON ae.node_id = n.node_id
        LEFT JOIN node_lifecycle_history lh
          ON lh.generation_id = ae.generation_id
        WHERE ae.alert_event_id = ?
        """,
        (alert_event_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return event_to_dict(row)


@router.post("/events/{alert_event_id}/resolve")
def resolve_event(
    alert_event_id: str,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT lifecycle_status FROM alert_events WHERE alert_event_id = ?",
            (alert_event_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404)
        if row["lifecycle_status"] != "open":
            raise HTTPException(
                409, detail=f"Event is already {row['lifecycle_status']}"
            )

        now = _now()
        conn.execute(
            """
            UPDATE alert_events SET
                lifecycle_status = 'resolved',
                resolution_source = 'user',
                closure_reason = ?,
                resolved_at = ?
            WHERE alert_event_id = ?
            """,
            (MANUAL, now, alert_event_id),
        )

    event = get_event(alert_event_id, db)
    ws_manager = getattr(request.app.state, "ws_manager", None)
    if ws_manager is not None:
        emit_alert_resolved(ws_manager, {
            "alert_event_id": event["alert_event_id"],
            "alert_rule_id": event["alert_rule_id"],
            "node_id": event["node_id"],
            "measurement_id": event["measurement_id"],
            "resolution_source": event["resolution_source"],
            "closure_reason": event["closure_reason"],
            "resolved_at": event["resolved_at"],
        })
    return event
