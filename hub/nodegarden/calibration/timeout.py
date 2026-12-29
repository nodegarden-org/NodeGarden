"""Backend-owned calibration timeout warning producer."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Callable

from ..db.sqlite import SQLiteManager
from ..lifecycle import current_generation
from ..ws.events import emit_calibration_timeout_warning
from .session import SessionManager, TIMEOUT_WARNING_SECONDS

log = logging.getLogger(__name__)


class CalibrationTimeoutService:
    """Mark and emit each active session's timeout warning exactly once."""

    def __init__(
        self,
        db: SQLiteManager,
        sessions: SessionManager,
        ws_manager=None,
        *,
        interval_seconds: int = 1,
        now_fn: Callable[[], float] = time.time,
    ):
        self._db = db
        self._sessions = sessions
        self._ws = ws_manager
        self._interval = interval_seconds
        self._now_fn = now_fn
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run,
            name="calibration-timeout",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=min(self._interval + 1, 5))

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.evaluate()
            except Exception:
                log.exception("Calibration timeout evaluation failed")

    def _timeout_seconds(self) -> int:
        row = self._db.get_connection().execute(
            "SELECT value_json FROM hub_settings "
            "WHERE setting_key = 'calibration_timeout_seconds'"
        ).fetchone()
        if row:
            try:
                value = json.loads(row["value_json"])
                if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                    return value
            except (json.JSONDecodeError, TypeError):
                pass
        return TIMEOUT_WARNING_SECONDS

    def evaluate(self) -> list[dict]:
        timeout_seconds = self._timeout_seconds()
        warnings = []
        for session, elapsed in self._sessions.mark_timeout_warnings(
            now_epoch=self._now_fn(), timeout_seconds=timeout_seconds
        ):
            if (
                session.generation_id is not None
                and current_generation(
                    self._db.get_connection(), session.node_id
                ) != session.generation_id
            ):
                self._sessions.destroy(session.node_id)
                continue
            payload = {
                "node_id": session.node_id,
                "session_id": session.session_id,
                "elapsed_seconds": elapsed,
                "message": (
                    "Probe has not stabilized within "
                    f"{timeout_seconds} seconds"
                ),
            }
            warnings.append(payload)
            if self._ws is not None:
                emit_calibration_timeout_warning(
                    self._ws, session.node_id, payload
                )
        return warnings
