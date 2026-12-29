"""OTA operation notifications over the existing WebSocket channels.

State changes happen in many places — the service, the delivery engine, the
ack handler and SQLite triggers (removal, reinstall, transport expiry). All
of them record exactly one ``applied`` event per state change in
``ota_operation_events`` (migration 018), so that log is the single source
for notifications: this publisher walks every applied state-changing event
(plus each operation's creation) in log order and remembers, in memory, how
far it got. Replays, duplicates and late events are stored with another
disposition and never notify.

These are best-effort refresh hints, not exactly-once or durable delivery.
The cursor is process-local and nothing records what a client received: a
failed broadcast, a disconnect, a crash or a restart can lose one (a
restarted hub starts after the last stored event and never re-announces
history), and two publishers over one database would each emit it; each
event also goes to two channels. The HTTP API and SQLite are authoritative:
a client refetches after a notification and after every (re)connection.

This is not a new event subsystem: it projects an existing table onto the
existing ``commands:{node_id}`` and ``nodes`` channels.
"""

from __future__ import annotations

import logging
import threading

from ..ws.events import emit_ota_operation_changed
from .operations import STATE_SEMANTICS

log = logging.getLogger(__name__)

_BATCH = 500


class OtaEventPublisher:
    def __init__(self, db, ws_manager):
        self._db = db
        self._ws = ws_manager
        self._lock = threading.Lock()
        self._cursor = self._last_event_id()

    def _last_event_id(self) -> int | None:
        try:
            return self._db.get_connection().execute(
                "SELECT COALESCE(MAX(event_id), 0) FROM ota_operation_events"
            ).fetchone()[0]
        except Exception:       # noqa: BLE001 — never stops the hub starting
            log.exception("OTA notifications: event log unreadable")
            return None

    def flush(self) -> int:
        """Emit everything new since the last flush. Returns how many."""
        if self._ws is None:
            return 0
        with self._lock:
            if self._cursor is None:
                self._cursor = self._last_event_id()
                return 0
            rows = self._db.get_connection().execute(
                """SELECT e.event_id, e.operation_id, e.event, e.source,
                          e.from_state, e.to_state, e.recorded_at, o.node_id
                     FROM ota_operation_events e
                     JOIN ota_operations o ON o.operation_id = e.operation_id
                    WHERE e.event_id > ? AND e.disposition = 'applied'
                      AND (e.from_state <> e.to_state OR e.event = 'created')
                    ORDER BY e.event_id LIMIT ?""",
                (self._cursor, _BATCH),
            ).fetchall()
            for row in rows:
                state_class, installation, _ = STATE_SEMANTICS[row["to_state"]]
                emit_ota_operation_changed(self._ws, row["node_id"], {
                    "operation_id": row["operation_id"],
                    "event": row["event"],
                    "source": row["source"],
                    "from_state": row["from_state"],
                    "state": row["to_state"],
                    "state_class": state_class,
                    "installation_outcome": installation,
                    "recorded_at": row["recorded_at"],
                })
                self._cursor = row["event_id"]
            return len(rows)
