"""Periodic persistence of node connectivity transitions."""

from __future__ import annotations

import json
import logging
import secrets
import threading
from datetime import datetime, timezone
from typing import Callable

from ..db.sqlite import SQLiteManager
from ..ws.events import emit_node_connectivity_changed
from .calculation import calculate_liveness

log = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 30


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_liveness_settings(conn) -> dict:
    rows = conn.execute(
        "SELECT setting_key, value_json FROM hub_settings "
        "WHERE setting_key IN ('multiplier', 'offline_grace_seconds')"
    ).fetchall()
    settings = {"multiplier": 2, "offline_grace_seconds": 120}
    for row in rows:
        try:
            settings[row["setting_key"]] = json.loads(row["value_json"])
        except (json.JSONDecodeError, TypeError):
            pass
    return settings


def load_node_contexts(conn, node_ids: list[str]) -> dict[str, dict]:
    if not node_ids:
        return {}
    placeholders = ",".join("?" for _ in node_ids)
    rows = conn.execute(
        f"""
        SELECT
            n.node_id, n.name, n.garden_id, n.system_id, n.registration_generation,
            nrs.last_seen_at,
            nrs.connectivity_status,
            nrs.power_policy,
            nrs.runtime_mode,
            ncs.node_id AS config_state_node_id,
            ncs.sync_status,
            ncs.last_applied_config_version,
            -- A newer desired revision can change ncs.updated_at independently
            -- of the applied one. Only in_sync still identifies a confirmation.
            COALESCE((
                SELECT MIN(COALESCE(c.acked_at, c.terminal_at))
                FROM node_commands c
                WHERE c.node_id = n.node_id
                  AND c.generation_id = n.registration_generation
                  AND c.cmd_type = 'config'
                  AND c.config_version = ncs.last_applied_config_version
                  AND (c.ack_status = 'applied'
                       OR c.failure_reason = 'confirmed_by_node')
            ), CASE WHEN ncs.sync_status = 'in_sync' THEN ncs.updated_at END)
                AS applied_confirmed_at,
            ncr.config_version AS applied_config_version,
            ncrl.generation_id AS applied_revision_generation,
            ncr.payload_json
        FROM nodes n
        LEFT JOIN node_runtime_state nrs
          ON nrs.node_id = n.node_id
         AND nrs.generation_id = n.registration_generation
        LEFT JOIN node_config_state ncs
          ON ncs.node_id = n.node_id
         AND ncs.generation_id = n.registration_generation
        LEFT JOIN node_config_revisions ncr
          ON ncr.node_id = ncs.node_id
         AND ncr.config_version = ncs.last_applied_config_version
        LEFT JOIN node_config_revision_lifecycles ncrl
          ON ncrl.node_id = ncr.node_id
         AND ncrl.config_version = ncr.config_version
         AND ncrl.generation_id = n.registration_generation
        WHERE n.provisioning_state = 'provisioned'
          AND n.removed_at IS NULL
          AND n.node_id IN ({placeholders})
        """,
        node_ids,
    ).fetchall()
    contexts = {}
    for row in rows:
        config = None
        config_loaded = False
        try:
            parsed = (
                json.loads(row["payload_json"])
                if row["payload_json"]
                and row["applied_revision_generation"] is not None
                else None
            )
            if isinstance(parsed, dict):
                config = parsed
                config_loaded = True
        except (json.JSONDecodeError, TypeError):
            pass
        contexts[row["node_id"]] = {
            "node_state": dict(row),
            "config_state": (
                {
                    "sync_status": row["sync_status"],
                    "last_applied_config_version": (
                        row["last_applied_config_version"]
                    ),
                }
                if row["config_state_node_id"] is not None
                else None
            ),
            "applied_config": config,
            "applied_revision_present": (
                row["applied_config_version"] is not None
                and row["applied_revision_generation"] is not None
            ),
            "applied_config_loaded": (
                config_loaded and row["applied_revision_generation"] is not None
            ),
        }
    return contexts


def load_latest_error_times(conn, node_ids: list[str]) -> dict[str, dict[str, str]]:
    """Return the latest sensor-error timestamp per node and measurement."""
    facts = load_latest_sensor_errors(conn, node_ids)
    return {
        node_id: {
            measurement_id: fact["occurred_at"]
            for measurement_id, fact in by_measurement.items()
        }
        for node_id, by_measurement in facts.items()
    }


def load_latest_sensor_errors(conn, node_ids: list[str]) -> dict[str, dict[str, dict]]:
    """Return one current-generation sensor-error fact per measurement.

    Measurement identity was historically encoded either in ``details_json``
    or in the stable ``Sensor read failed: <id> (...)`` message.  Resolve that
    identity in SQL and rank before fetching so callers never scan an
    unbounded technical-event history in Python.
    """
    if not node_ids:
        return {}
    placeholders = ",".join("?" for _ in node_ids)
    rows = conn.execute(
        f"""
        WITH identified AS (
            SELECT
                e.node_id,
                e.event_code,
                e.message,
                e.occurred_at,
                e.event_id,
                COALESCE(
                    CASE
                        WHEN json_valid(e.details_json)
                         AND json_type(
                             e.details_json, '$.measurement_id'
                         ) = 'text'
                        THEN json_extract(e.details_json, '$.measurement_id')
                    END,
                    CASE
                        WHEN e.message LIKE 'Sensor read failed: % (%)'
                        THEN substr(
                            e.message,
                            length('Sensor read failed: ') + 1,
                            instr(
                                substr(
                                    e.message,
                                    length('Sensor read failed: ') + 1
                                ),
                                ' ('
                            ) - 1
                        )
                    END
                ) AS measurement_id
            FROM node_events e
            JOIN nodes n ON n.node_id = e.node_id
            WHERE e.category = 'sensor' AND e.node_id IN ({placeholders})
              AND n.removed_at IS NULL
              AND e.generation_id = n.registration_generation
        ), ranked AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY node_id, measurement_id
                ORDER BY occurred_at DESC, event_id DESC
            ) AS row_number
            FROM identified
            WHERE measurement_id IS NOT NULL AND measurement_id != ''
        )
        SELECT node_id, measurement_id, event_code, message, occurred_at
        FROM ranked
        WHERE row_number = 1
        ORDER BY node_id, measurement_id
        """,
        node_ids,
    ).fetchall()
    result: dict[str, dict[str, dict]] = {}
    for row in rows:
        measurement_id = row["measurement_id"]
        message = row["message"] or ""
        by_measurement = result.setdefault(row["node_id"], {})
        by_measurement[measurement_id] = {
            "code": row["event_code"],
            "message": message or "The sensor could not be read.",
            "occurred_at": row["occurred_at"],
        }
    return result


class LivenessService:
    """Evaluate provisioned nodes and persist only real status changes.

    The first pass after process startup converges stored state silently. Nodes
    may have crossed thresholds while the hub was down, so emitting transitions
    at boot would create an event storm with misleading occurrence times.
    """

    def __init__(
        self,
        db: SQLiteManager,
        *,
        interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
        now_fn: Callable[[], datetime] = _utcnow,
        transition_handler: Callable[[dict], None] | None = None,
        ws_manager=None,
    ):
        self._db = db
        self._interval = interval_seconds
        self._now_fn = now_fn
        self._transition_handler = transition_handler
        self._ws = ws_manager
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self.evaluate_all(emit_transitions=False)
        self._thread = threading.Thread(
            target=self._run, name="liveness-evaluator", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=min(self._interval + 1, 5))

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.evaluate_all()
            except Exception:
                log.exception("Periodic liveness evaluation failed")

    def evaluate_all(self, *, emit_transitions: bool = True) -> list[dict]:
        conn = self._db.get_connection()
        node_ids = [
            row["node_id"]
            for row in conn.execute(
                "SELECT node_id FROM nodes "
                "WHERE provisioning_state = 'provisioned' AND removed_at IS NULL"
            ).fetchall()
        ]
        transitions = []
        now = self._now_fn()
        for node_id in node_ids:
            transition = self.evaluate_node(
                node_id, now=now, emit_transition=emit_transitions
            )
            if transition is not None:
                transitions.append(transition)
        return transitions

    def evaluate_node(
        self,
        node_id: str,
        *,
        now: datetime | None = None,
        emit_transition: bool = True,
    ) -> dict | None:
        """Evaluate one provisioned node and return its persisted transition."""
        conn = self._db.get_connection()
        context = load_node_contexts(conn, [node_id]).get(node_id)
        if context is None:
            return None

        settings = load_liveness_settings(conn)
        node_state = context["node_state"]

        evaluated_at = now or self._now_fn()
        result = calculate_liveness(
            node_state=node_state,
            applied_config=context["applied_config"],
            now=evaluated_at,
            settings=settings,
        )
        old_status = node_state["connectivity_status"]
        new_status = result["connectivity_status"]
        if new_status == old_status:
            return None

        occurred_at = _iso(evaluated_at)
        offline_since = occurred_at if new_status == "offline" else None
        transition = {
            "node_id": node_id,
            "previous_status": old_status,
            "connectivity_status": new_status,
            "offline_since": offline_since,
            "occurred_at": occurred_at,
            "node_threshold_seconds": result["node_threshold_seconds"],
        }
        with self._db.transaction() as tx:
            cursor = tx.execute(
                """
                UPDATE node_runtime_state
                SET connectivity_status = ?, offline_since = ?, updated_at = ?
                WHERE node_id = ? AND connectivity_status = ?
                """,
                (new_status, offline_since, occurred_at, node_id, old_status),
            )
            if cursor.rowcount == 0:
                return None
            if emit_transition:
                self._insert_event(tx, transition)

        if emit_transition:
            if self._ws is not None:
                emit_node_connectivity_changed(self._ws, transition)
            if self._transition_handler is not None:
                self._transition_handler(transition)
        return transition

    @staticmethod
    def _insert_event(conn, transition: dict) -> None:
        new_status = transition["connectivity_status"]
        severity = {
            "online": "info",
            "stale": "warning",
            "offline": "error",
            "unknown": "info",
        }[new_status]
        conn.execute(
            """
            INSERT INTO node_events (
                event_id, node_id, category, severity, event_code,
                message, details_json, occurred_at, created_at
            ) VALUES (?, ?, 'connectivity', ?, ?, ?, ?, ?, ?)
            """,
            (
                f"evt_{secrets.token_hex(8)}",
                transition["node_id"],
                severity,
                f"node_connectivity_{new_status}",
                "Node connectivity changed from "
                f"{transition['previous_status']} to {new_status}",
                json.dumps(
                    {
                        "previous_status": transition["previous_status"],
                        "connectivity_status": new_status,
                        "node_threshold_seconds": transition["node_threshold_seconds"],
                    },
                    separators=(",", ":"),
                ),
                transition["occurred_at"],
                transition["occurred_at"],
            ),
        )
