"""
Alert evaluator.

Runs inside the MQTT ingestion pipeline. Every incoming
measurement is checked against all matching enabled rules.

Per-rule isolation: each rule evaluation is wrapped in its
own exception handler. A failing rule is logged (rate-limited)
and skipped; other rules and subsequent measurements continue
processing normally.

Event identity: (alert_rule_id, node_id, measurement_id).
At most one open event per combination.
"""

import json
import logging
import secrets
import sqlite3
import time
from datetime import datetime, timezone

from ..db.sqlite import SQLiteManager
from ..liveness.inventory import load_applied_measurement_expectations
from ..ws.events import (
    emit_alert_resolved, emit_alert_retriggered, emit_alert_triggered,
    emit_threshold_evidence_changed,
)
from .evidence import compatible_output, confirmed_normal, superseded, suppressed
from .lifecycle import (
    PHYSICAL_RECOVERY,
    TOPOLOGY_CHANGED,
    close_open_episodes,
    emit_episode_closures,
    reconcile_node_scope,
)

log = logging.getLogger(__name__)

# Rate-limit log entries per rule (one per 5 minutes)
_LOG_RATE_LIMIT_SECONDS = 300
_last_log_per_rule: dict[str, float] = {}


def _rate_limited_log(rule_id: str, msg: str, *args) -> None:
    now = time.time()
    last = _last_log_per_rule.get(rule_id, 0)
    if now - last >= _LOG_RATE_LIMIT_SECONDS:
        log.warning(msg, *args)
        _last_log_per_rule[rule_id] = now


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Threshold evaluation ───────────────────────────────────────

def evaluate_threshold(value: float, rule: sqlite3.Row) -> bool:
    """Return True if value breaches the rule's threshold."""
    op = rule["operator"]
    tv = rule["threshold_value"]
    tmin = rule["threshold_min"]
    tmax = rule["threshold_max"]

    if op == "lt":
        return value < tv
    if op == "lte":
        return value <= tv
    if op == "gt":
        return value > tv
    if op == "gte":
        return value >= tv
    if op == "eq":
        return value == tv
    if op == "neq":
        return value != tv
    if op == "outside_range":
        return value < tmin or value > tmax
    if op == "inside_range":
        return tmin <= value <= tmax
    return False


def _retrigger(conn, episode, value: float, ts_iso: str, unit: str | None) -> dict | None:
    """Preserve the latest breach when buffered samples arrive out of order."""
    if datetime.fromisoformat(ts_iso) < datetime.fromisoformat(episode["last_triggered_at"]):
        return
    conn.execute(
        """UPDATE alert_events SET last_triggered_at = ?, trigger_value = ?,
                  unit_snapshot = CASE WHEN unit_snapshot = ? THEN unit_snapshot END
           WHERE alert_event_id = ?""",
        (ts_iso, value, unit, episode["alert_event_id"]),
    )
    return {
        "kind": "retriggered",
        "payload": {
            key: episode[key] for key in ("alert_event_id", "node_id", "measurement_id")
        },
    }


def _opening_snapshot(conn, node_id, measurement_id, ts_iso, unit, receipt_time):
    """Evidence is optional. Never infer a buffered sample's source from newer facts."""
    empty = (None,) * 8
    if receipt_time:
        return empty
    context = conn.execute(
        """
        SELECT n.name, n.garden_id,
               CASE WHEN julianday(g.updated_at) <= julianday(:stamp) THEN g.name END,
               s.system_id,
               CASE WHEN julianday(s.updated_at) <= julianday(:stamp) THEN s.name END
        FROM nodes n
        LEFT JOIN gardens g ON g.garden_id = n.garden_id
        LEFT JOIN systems s ON s.system_id = n.system_id AND s.garden_id = n.garden_id
        WHERE n.node_id = :node AND julianday(n.updated_at) <= julianday(:stamp)
        """,
        {"stamp": ts_iso, "node": node_id},
    ).fetchone()
    if not context:
        return empty
    location = tuple(context)
    if unit:
        try:
            applied = load_applied_measurement_expectations(conn, [node_id])
            context = applied["contexts"].get(node_id)
            state = context["node_state"] if context else {}
            confirmed = state.get("applied_confirmed_at")
            if (state.get("sync_status") == "in_sync" and confirmed
                    and datetime.fromisoformat(confirmed) < datetime.fromisoformat(ts_iso)):
                for output in applied["expected_measurements"]:
                    if output["measurement_id"] == measurement_id and output["unit"] == unit:
                        return (*location, state["last_applied_config_version"], output["device_id"], unit)
        except (ValueError, TypeError, sqlite3.Error):
            # A damaged optional config must not suppress the underlying alert.
            pass
    return (*location, None, None, None)


def _build_threshold_context(rule: sqlite3.Row) -> dict:
    """Frozen snapshot of rule threshold at trigger time."""
    ctx = {"operator": rule["operator"]}
    if rule["threshold_value"] is not None:
        ctx["threshold_value"] = rule["threshold_value"]
    if rule["threshold_min"] is not None:
        ctx["threshold_min"] = rule["threshold_min"]
    if rule["threshold_max"] is not None:
        ctx["threshold_max"] = rule["threshold_max"]
    return ctx


def _build_title(rule: sqlite3.Row, value: float) -> str:
    """Human-readable alert title."""
    op = rule["operator"]
    name = rule["name"]
    measurement_id = rule["measurement_id"]

    if op in ("lt", "lte"):
        return f"{measurement_id} below {rule['threshold_value']}"
    if op in ("gt", "gte"):
        return f"{measurement_id} above {rule['threshold_value']}"
    if op == "outside_range":
        return f"{measurement_id} out of range [{rule['threshold_min']}, {rule['threshold_max']}]"
    if op == "inside_range":
        return f"{measurement_id} in range [{rule['threshold_min']}, {rule['threshold_max']}]"
    return name


# ── Evaluator class ────────────────────────────────────────────

class AlertEvaluator:
    """Evaluates alert rules against incoming sensor measurements.

    Called from the ingestion pipeline after a measurement
    payload has been classified and written. Runs on the MQTT
    thread — must be non-blocking and exception-safe.
    """

    def __init__(self, db: SQLiteManager, ws_manager=None, notifier=None):
        self._db = db
        self._ws = ws_manager
        self._notifier = notifier

    def evaluate_measurement(
        self,
        node_id: str,
        measurement_id: str,
        value: float,
        ts_iso: str,
        *,
        generation_id: str | None = None,
        receipt_time: bool = False,
        unit: str | None = None,
    ) -> None:
        """Top-level entry — wraps everything in try/except."""
        try:
            self._evaluate(
                node_id, measurement_id, value, ts_iso, generation_id, receipt_time,
                unit if isinstance(unit, str) else None,
            )
        except Exception:
            log.exception(
                "Unhandled error in alert evaluation (node=%s, measurement=%s)",
                node_id, measurement_id,
            )

    def _evaluate(
        self,
        node_id: str,
        measurement_id: str,
        value: float,
        ts_iso: str,
        generation_id: str | None,
        receipt_time: bool,
        unit: str | None,
    ) -> None:
        conn = self._db.get_connection()

        # Resolve candidate ids without holding a write transaction. Every
        # candidate is re-read under BEGIN IMMEDIATE before evaluation so a
        # concurrent Rule/topology mutation cannot create from stale config.
        node = conn.execute(
            "SELECT garden_id, system_id, registration_generation FROM nodes "
            "WHERE node_id = ? AND removed_at IS NULL",
            (node_id,),
        ).fetchone()
        # Registration can change during Influx I/O or between rule writes.
        if node is None or generation_id not in (None, node["registration_generation"]):
            return
        generation_id = node["registration_generation"]
        garden_id = node["garden_id"]
        system_id = node["system_id"]

        # Find all enabled rules matching this measurement + scope
        # Scope stacking: global, garden, system, and node rules
        # can all apply simultaneously.
        rule_ids = [row["alert_rule_id"] for row in conn.execute(
            """
            SELECT alert_rule_id FROM alert_rules
            WHERE enabled = 1
              AND measurement_id = ?
              AND (
                  scope_type = 'global'
                  OR (scope_type = 'garden' AND scope_id = ?)
                  OR (scope_type = 'system' AND scope_id = ?)
                  OR (scope_type = 'node'   AND scope_id = ?)
              )
            """,
            (measurement_id, garden_id, system_id, node_id),
        ).fetchall()]

        for rule_id in rule_ids:
            try:
                outcome = None
                with self._db.transaction() as txn:
                    current_node = txn.execute(
                        "SELECT garden_id, system_id, registration_generation "
                        "FROM nodes WHERE node_id = ? AND removed_at IS NULL "
                        "AND registration_generation = ?",
                        (node_id, generation_id),
                    ).fetchone()
                    if current_node is None:
                        return
                    rule = txn.execute(
                        """
                        SELECT * FROM alert_rules
                        WHERE alert_rule_id = ? AND enabled = 1
                          AND measurement_id = ?
                          AND (
                              scope_type = 'global'
                              OR (scope_type = 'garden' AND scope_id = ?)
                              OR (scope_type = 'system' AND scope_id = ?)
                              OR (scope_type = 'node' AND scope_id = ?)
                          )
                        """,
                        (
                            rule_id, measurement_id,
                            current_node["garden_id"],
                            current_node["system_id"], node_id,
                        ),
                    ).fetchone()
                    if rule is None:
                        continue
                    outcome = self._evaluate_rule(
                        txn, rule, node_id, measurement_id, value, ts_iso,
                        current_node["registration_generation"], receipt_time, unit,
                    )
                self._publish_outcome(outcome)
            except Exception as e:
                _rate_limited_log(
                    rule_id,
                    "Alert rule %s evaluation failed for %s/%s: %s",
                    rule_id, node_id, measurement_id, e,
                )

        # Defensive reconciliation for direct SQL/legacy writers. Product API
        # mutations close these episodes immediately, without waiting for a
        # Reading. No administrative closure produces an all-clear message.
        closures = []
        with self._db.transaction() as txn:
            current_node = txn.execute(
                "SELECT registration_generation FROM nodes "
                "WHERE node_id = ? AND removed_at IS NULL",
                (node_id,),
            ).fetchone()
            if current_node and current_node["registration_generation"] == generation_id:
                closures = reconcile_node_scope(
                    txn, node_id, generation_id,
                    topology_reason=TOPOLOGY_CHANGED,
                )
        emit_episode_closures(self._ws, closures)

    def _evaluate_rule(
        self,
        conn: sqlite3.Connection,
        rule: sqlite3.Row,
        node_id: str,
        measurement_id: str,
        value: float,
        ts_iso: str,
        generation_id: str | None,
        receipt_time: bool,
        unit: str | None,
    ) -> dict | None:
        """Evaluate one rule. Either create/update an event or resolve."""
        rule_id = rule["alert_rule_id"]
        key = (node_id, generation_id, measurement_id, rule_id)
        is_breach = evaluate_threshold(value, rule)

        # Find existing open event for this (rule, node, measurement)
        open_event = conn.execute(
            """
            SELECT * FROM alert_events
            WHERE alert_rule_id = ? AND node_id = ?
                AND measurement_id = ? AND lifecycle_status = 'open'
                AND COALESCE(generation_id, '') = COALESCE(?, '')
            """,
            (rule_id, node_id, measurement_id, generation_id),
        ).fetchone()

        if is_breach:
            # A buffered payload still tells us its unit, but cannot bind
            # historical episode evidence to the current configuration.
            snapshot_unit = None if receipt_time else unit
            if open_event:
                return _retrigger(conn, open_event, value, ts_iso, snapshot_unit)
            else:
                # Cooldown check: most recent event for this combo
                latest = conn.execute(
                    """
                    SELECT last_triggered_at, resolved_at, closure_reason FROM alert_events
                    WHERE alert_rule_id = ? AND node_id = ?
                        AND measurement_id = ?
                        AND generation_id IS ?
                    ORDER BY last_triggered_at DESC LIMIT 1
                    """,
                    (rule_id, node_id, measurement_id, generation_id),
                ).fetchone()

                # A tie cannot reopen an episode. Inside cooldown it is
                # still conflicting evidence, just like a tie after a marker.
                tied_recovery = False
                if latest and latest["closure_reason"] == PHYSICAL_RECOVERY:
                    observed = datetime.fromisoformat(ts_iso)
                    recovery = datetime.fromisoformat(latest["resolved_at"])
                    if observed < recovery:
                        return None
                    tied_recovery = observed == recovery
                cooldown = rule["cooldown_seconds"]
                if latest and cooldown:
                    try:
                        last_dt = datetime.fromisoformat(
                            latest["last_triggered_at"].replace("Z", "+00:00")
                        )
                        now_dt = datetime.fromisoformat(
                            ts_iso.replace("Z", "+00:00")
                        )
                        elapsed = (now_dt - last_dt).total_seconds()
                    except (ValueError, TypeError):
                        pass
                    else:
                        if elapsed < cooldown:
                            return suppressed(conn, key, ts_iso, value, receipt_time, unit)

                if tied_recovery or (latest and superseded(conn, key, ts_iso, unit)):
                    return None

                # Create new event
                event_id = f"ae_{secrets.token_hex(8)}"
                ctx = _build_threshold_context(rule)
                title = _build_title(rule, value)
                now = _now()
                snapshot = _opening_snapshot(conn, node_id, measurement_id, ts_iso, unit, receipt_time)

                try:
                    conn.execute(
                        """
                        INSERT INTO alert_events (
                            alert_event_id, alert_rule_id, node_id,
                            measurement_id, alert_type, severity, title,
                            rule_name_snapshot,
                            trigger_value, threshold_context_json,
                            lifecycle_status, triggered_at,
                            last_triggered_at, created_at, generation_id, opening_value,
                            node_name_snapshot, garden_id_snapshot, garden_name_snapshot,
                            system_id_snapshot, system_name_snapshot,
                            applied_version_snapshot, device_id_snapshot, unit_snapshot
                        ) VALUES (?, ?, ?, ?, 'threshold_breach', ?, ?, ?, ?,
                                  ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            event_id, rule_id, node_id, measurement_id,
                            rule["severity"], title, rule["name"], value,
                            json.dumps(ctx), ts_iso, ts_iso, now,
                            generation_id, value, *snapshot,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    # The partial expression index is the final invariant
                    # guard. Only its collision is converted into a re-trigger;
                    # unrelated integrity failures remain visible.
                    if "idx_alert_events_one_open" not in str(exc):
                        raise
                    winner = conn.execute(
                        """
                        SELECT alert_event_id, last_triggered_at, node_id, measurement_id
                        FROM alert_events
                        WHERE alert_rule_id = ? AND node_id = ?
                          AND measurement_id = ?
                          AND COALESCE(generation_id, '') = COALESCE(?, '')
                          AND lifecycle_status = 'open'
                        """,
                        (rule_id, node_id, measurement_id, generation_id),
                    ).fetchone()
                    if winner is None:
                        raise
                    return _retrigger(conn, winner, value, ts_iso, snapshot_unit)

                log.info(
                    "Alert triggered: %s on %s/%s (value=%s, severity=%s)",
                    rule["name"], node_id, measurement_id, value,
                    rule["severity"],
                )

                return {
                    "kind": "triggered",
                    "payload": {
                        "alert_event_id": event_id,
                        "alert_rule_id": rule_id,
                        "rule_name": rule["name"],
                        "node_id": node_id,
                        "measurement_id": measurement_id,
                        "severity": rule["severity"],
                        "title": title,
                        "trigger_value": value,
                        "triggered_at": ts_iso,
                        "notify": bool(rule["notify"]),
                    },
                }

        else:
            # Receipt bounds a breach from above. It cannot prove that a
            # buffered normal sample was taken after that breach.
            if receipt_time:
                return None
            if not open_event:
                return confirmed_normal(conn, key, ts_iso, rule["cooldown_seconds"], unit)
            if datetime.fromisoformat(ts_iso) > datetime.fromisoformat(
                open_event["last_triggered_at"]
            ):
                if not compatible_output(conn, key, unit, open_event["unit_snapshot"]):
                    return None
                closures = close_open_episodes(
                    conn,
                    where_sql="alert_event_id = ?",
                    params=(open_event["alert_event_id"],),
                    reason=PHYSICAL_RECOVERY,
                    resolved_at=ts_iso,
                )
                if closures:
                    return {
                        "kind": "resolved",
                        "payload": closures[0],
                        "notify": bool(rule["notify"]),
                    }
        return None

    def _publish_outcome(self, outcome: dict | None) -> None:
        """Publish only after the database transaction has committed."""
        if outcome is None:
            return
        kind = outcome["kind"]
        payload = outcome["payload"]
        if kind == "threshold_evidence_changed":
            if self._ws:
                emit_threshold_evidence_changed(self._ws, payload)
            return
        if kind == "retriggered":
            if self._ws:
                emit_alert_retriggered(self._ws, payload)
            return
        if kind == "triggered":
            if self._ws:
                emit_alert_triggered(self._ws, payload)
            if self._notifier:
                self._notifier.notify("triggered", {
                    "node_id": payload["node_id"],
                    "measurement_id": payload["measurement_id"],
                    "severity": payload["severity"],
                    "title": payload["title"],
                    "rule_name": payload["rule_name"],
                    "trigger_value": payload["trigger_value"],
                    "triggered_at": payload["triggered_at"],
                    "notify": payload["notify"],
                })
            return

        log.info(
            "Alert resolved: %s (reason=%s)",
            payload["alert_event_id"], payload["closure_reason"],
        )
        if self._ws:
            emit_alert_resolved(self._ws, payload)
        if self._notifier and outcome.get("notify"):
            self._notifier.notify("resolved", {
                "node_id": payload["node_id"],
                "measurement_id": payload["measurement_id"],
                "title": payload["title"],
                "resolved_at": payload["resolved_at"],
                "closure_reason": payload["closure_reason"],
                "notify": True,
            })
