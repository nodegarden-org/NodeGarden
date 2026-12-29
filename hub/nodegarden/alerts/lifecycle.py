"""Small transaction-friendly helpers for Alert Episode closure.

Database changes happen inside the caller's transaction. Returned payloads are
emitted only after that transaction commits, so WebSocket remains a freshness
signal for durable state. Administrative closures never enqueue notifications.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Iterable

from ..ws.events import emit_alert_resolved


PHYSICAL_RECOVERY = "measurement_recovered"
MANUAL = "manual"
RULE_DISABLED = "rule_disabled"
RULE_CHANGED = "rule_changed"
RULE_DELETED = "rule_deleted"
NODE_REMOVED = "node_removed"
NODE_MOVED = "node_moved"
NODE_GENERATION_CHANGED = "node_generation_changed"
TOPOLOGY_CHANGED = "topology_changed"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _closure_payload(row, reason: str, resolved_at: str) -> dict:
    return {
        "alert_event_id": row["alert_event_id"],
        "alert_rule_id": row["alert_rule_id"],
        "node_id": row["node_id"],
        "measurement_id": row["measurement_id"],
        "resolution_source": "auto",
        "closure_reason": reason,
        "resolved_at": resolved_at,
        "title": row["title"],
    }


def close_open_episodes(
    conn,
    *,
    where_sql: str,
    params: Iterable = (),
    reason: str,
    resolved_at: str | None = None,
) -> list[dict]:
    """Close matching OPEN episodes and return post-commit WS payloads."""
    closed_at = resolved_at or now_iso()
    rows = conn.execute(
        f"""
        SELECT alert_event_id, alert_rule_id, node_id, measurement_id, title
        FROM alert_events
        WHERE lifecycle_status = 'open' AND ({where_sql})
        ORDER BY alert_event_id
        """,
        tuple(params),
    ).fetchall()
    if not rows:
        return []

    conn.executemany(
        """
        UPDATE alert_events
        SET lifecycle_status = 'resolved',
            resolution_source = 'auto',
            closure_reason = ?,
            resolved_at = ?
        WHERE alert_event_id = ? AND lifecycle_status = 'open'
        """,
        [(reason, closed_at, row["alert_event_id"]) for row in rows],
    )
    return [_closure_payload(row, reason, closed_at) for row in rows]


def close_open_episodes_for_rule(
    conn,
    rule_id: str,
    reason: str,
    *,
    resolved_at: str | None = None,
) -> list[dict]:
    return close_open_episodes(
        conn,
        where_sql="alert_rule_id = ?",
        params=(rule_id,),
        reason=reason,
        resolved_at=resolved_at,
    )


def close_open_episodes_for_rules(
    conn,
    rule_ids: Iterable[str],
    reason: str,
    *,
    resolved_at: str | None = None,
) -> list[dict]:
    ids = tuple(rule_ids)
    if not ids:
        return []
    placeholders = ", ".join("?" for _ in ids)
    return close_open_episodes(
        conn,
        where_sql=f"alert_rule_id IN ({placeholders})",
        params=ids,
        reason=reason,
        resolved_at=resolved_at,
    )


def close_open_episodes_for_node_generation(
    conn,
    node_id: str,
    generation_id: str | None,
    reason: str,
    *,
    resolved_at: str | None = None,
) -> list[dict]:
    return close_open_episodes(
        conn,
        where_sql=(
            "node_id = ? AND COALESCE(generation_id, '') = COALESCE(?, '')"
        ),
        params=(node_id, generation_id),
        reason=reason,
        resolved_at=resolved_at,
    )


def event_to_dict(row) -> dict:
    return {
        "alert_event_id": row["alert_event_id"],
        "alert_rule_id": row["alert_rule_id"],
        "rule_name": row["rule_name"] if "rule_name" in row.keys() else None,
        "node_id": row["node_id"],
        "node_name": row["node_name"] if "node_name" in row.keys() else None,
        "measurement_id": row["measurement_id"],
        "alert_type": row["alert_type"],
        "severity": row["severity"],
        "title": row["title"],
        "trigger_value": row["trigger_value"],
        "threshold_context": (
            json.loads(row["threshold_context_json"])
            if row["threshold_context_json"] else None
        ),
        "lifecycle_status": row["lifecycle_status"],
        "resolution_source": row["resolution_source"],
        "closure_reason": row["closure_reason"],
        "triggered_at": row["triggered_at"],
        "last_triggered_at": row["last_triggered_at"],
        "resolved_at": row["resolved_at"],
        "created_at": row["created_at"],
    }


def scope_matches(rule, node_id, node) -> bool:
    """Shared scope test for applicable limits and episode reconciliation."""
    return (
        rule["scope_type"] == "global"
        or (rule["scope_type"] == "garden" and rule["scope_id"] == node["garden_id"])
        or (rule["scope_type"] == "system" and rule["scope_id"] == node["system_id"])
        or (rule["scope_type"] == "node" and rule["scope_id"] == node_id)
    )


def reconcile_node_scope(
    conn,
    node_id: str,
    generation_id: str | None,
    *,
    topology_reason: str,
    resolved_at: str | None = None,
) -> list[dict]:
    """Close OPEN episodes that can no longer match the Node's current scope."""
    node = conn.execute(
        "SELECT garden_id, system_id FROM nodes WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    if node is None:
        return close_open_episodes_for_node_generation(
            conn, node_id, generation_id, topology_reason,
            resolved_at=resolved_at,
        )

    rows = conn.execute(
        """
        SELECT ae.alert_event_id, ae.alert_rule_id, ae.node_id,
               ae.measurement_id, ae.title,
               ar.alert_rule_id AS live_rule_id, ar.enabled,
               ar.measurement_id AS rule_measurement_id,
               ar.scope_type, ar.scope_id
        FROM alert_events ae
        LEFT JOIN alert_rules ar ON ar.alert_rule_id = ae.alert_rule_id
        WHERE ae.lifecycle_status = 'open'
          AND ae.node_id = ?
          AND COALESCE(ae.generation_id, '') = COALESCE(?, '')
        ORDER BY ae.alert_event_id
        """,
        (node_id, generation_id),
    ).fetchall()

    grouped: dict[str, list[str]] = {}
    for row in rows:
        if row["live_rule_id"] is None:
            reason = RULE_DELETED
        elif not row["enabled"]:
            reason = RULE_DISABLED
        elif row["rule_measurement_id"] != row["measurement_id"]:
            reason = RULE_CHANGED
        else:
            if scope_matches(row, node_id, node):
                continue
            reason = topology_reason
        grouped.setdefault(reason, []).append(row["alert_event_id"])

    results: list[dict] = []
    for reason, event_ids in grouped.items():
        placeholders = ", ".join("?" for _ in event_ids)
        results.extend(close_open_episodes(
            conn,
            where_sql=f"alert_event_id IN ({placeholders})",
            params=event_ids,
            reason=reason,
            resolved_at=resolved_at,
        ))
    return results


def emit_episode_closures(ws_manager, closures: Iterable[dict]) -> None:
    if ws_manager is None:
        return
    for closure in closures:
        emit_alert_resolved(ws_manager, dict(closure))
