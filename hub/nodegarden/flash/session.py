"""Flash sessions, and the lock that keeps two of them off one cable.

WHAT A SESSION IS
-----------------
One attempt to flash one node through one USB port. It carries the stage it
reached, a real percentage while writing, a bounded tail of esptool's own
output, and — once it ends — a classified failure or a success.

THE PORT LOCK
-------------
Two esptool processes on one serial port do not produce two flashes; they
produce a corrupted chip and two tools blaming each other. So a port admits at
most one active session, and a second request is refused with a structured 409
rather than being allowed to interleave.

The lock is held by the session, and released exactly once, when the session
reaches a terminal state. Every exit path goes through `finish()` — success,
classified failure, worker exception, timeout — so there is no path that ends a
flash and leaves the cable claimed. A port with no active session is free by
construction, because "active" is the same fact the lock is derived from.

Different ports may run concurrently: they are independent devices, and the
plan, the artifacts and the worker are all per-session state.

LIFETIME
--------
This store is process-local and deliberately so — Alpha does not promise a
flash that survives a hub restart (see §46 of the flash contract, and
`restart_notice`). Terminal sessions are kept briefly so the UI can still show
a result after a page refresh, then evicted; active sessions are never evicted,
because evicting one would drop the port lock out from under a running esptool.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timezone

from .errors import FlashFailure
from .node_identity import matches_reinstall
from .progress import (
    STAGE_COMPLETED,
    STAGE_FAILED,
    STAGE_PREPARING,
    STAGE_SEQUENCE,
    TERMINAL_STAGES,
    stage_measures_progress,
)

# How long a finished session stays readable. Long enough to survive a reload
# and a distracted user; short enough that a long-running hub does not
# accumulate them.
TERMINAL_TTL_SECONDS = 30 * 60

# Hard ceiling on retained terminal sessions, independent of the TTL, so a
# burst of failed flashes cannot grow the store without bound.
MAX_TERMINAL_SESSIONS = 20

# Lines of esptool output kept per session for the Technical details
# disclosure. Bounded because a misbehaving device can talk forever.
MAX_LOG_LINES = 200


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class PortBusyError(RuntimeError):
    """That port already has a flash running.

    Carries the holding session so the caller can tell the user which flash is
    in the way rather than just refusing.
    """

    def __init__(self, port: str, session_id: str):
        super().__init__(f"A flash is already running on {port}.")
        self.port = port
        self.session_id = session_id


class FlashSession:
    """One flash attempt. Mutated by its worker, read by the API."""

    def __init__(self, session_id: str, port: str, *,
                 board_profile_id: str, firmware_target: str,
                 firmware_version: str | None = None,
                 firmware_build_hash: str | None = None,
                 total_bytes: int = 0,
                 node_id: str | None = None,
                 intent: str = "install"):
        self.session_id = session_id
        self.port = port
        self.board_profile_id = board_profile_id
        self.firmware_target = firmware_target
        self.firmware_version = firmware_version
        self.firmware_build_hash = firmware_build_hash
        self.total_bytes = total_bytes
        # For a reinstall the hub already knows which node this is; for a new
        # board it does not, and says so rather than guessing.
        self.node_id = node_id
        self.intent = intent

        self.status = "running"
        self.stage = STAGE_PREPARING
        # The furthest phase actually entered. `stage` becomes 'completed' or
        # 'failed' at the end, which loses where a failure happened — and
        # "how far did it get" is exactly what someone reading a failed flash
        # needs, both to understand it and to know whether the chip was
        # erased.
        self.reached_stage = STAGE_PREPARING
        self.written_bytes = 0
        self.failure: FlashFailure | None = None
        self.chip: str | None = None
        self.mac: str | None = None
        # node_id derived from the MAC read during the handshake, so the wait
        # afterwards can watch for that specific node instead of any node.
        self.detected_node_id: str | None = None
        self.erase_completed = False
        self.started_at = _now()
        self.finished_at: str | None = None
        self._started_monotonic = time.monotonic()
        self._finished_monotonic: float | None = None
        self._log: deque[str] = deque(maxlen=MAX_LOG_LINES)
        self._lock = threading.Lock()

    @property
    def verified_reinstall(self) -> bool:
        return self.intent == "reinstall" and matches_reinstall(self.node_id, self.mac)

    # -- mutation ----------------------------------------------

    def set_stage(self, stage: str) -> None:
        with self._lock:
            if self.status != "running":
                return
            self.stage = stage
            if stage in STAGE_SEQUENCE:
                self.reached_stage = stage

    def set_progress(self, written_bytes: int, total_bytes: int | None = None) -> None:
        with self._lock:
            if total_bytes:
                self.total_bytes = total_bytes
            # Only ever forward: a retry inside esptool must not look like the
            # flash going backwards.
            self.written_bytes = max(self.written_bytes, int(written_bytes))

    def append_log(self, line: str) -> None:
        text = (line or "").replace("\r", " ").strip()
        if not text:
            return
        with self._lock:
            self._log.append(text)

    def finish_ok(self) -> None:
        with self._lock:
            if self.status != "running":
                return
            self.status = "completed"
            self.stage = STAGE_COMPLETED
            if self.total_bytes:
                self.written_bytes = self.total_bytes
            self.finished_at = _now()
            self._finished_monotonic = time.monotonic()

    def finish_failed(self, failure: FlashFailure) -> None:
        with self._lock:
            if self.status != "running":
                return
            self.status = "failed"
            self.stage = STAGE_FAILED
            self.failure = failure
            self.finished_at = _now()
            self._finished_monotonic = time.monotonic()

    # -- reading -----------------------------------------------

    @property
    def is_terminal(self) -> bool:
        return self.status in ("completed", "failed")

    @property
    def elapsed_seconds(self) -> float:
        end = self._finished_monotonic or time.monotonic()
        return round(end - self._started_monotonic, 1)

    @property
    def progress_percent(self) -> float | None:
        """A number only where one was actually measured.

        Writing reports counted bytes. Completion reports 100 because the flash
        is genuinely done, not because a bar was interpolated to the end.
        Everything else reports nothing at all.
        """
        if self.status == "completed":
            return 100.0
        if not stage_measures_progress(self.stage) or not self.total_bytes:
            return None
        from .progress import overall_write_percent
        return overall_write_percent(self.written_bytes, self.total_bytes)

    def technical_log(self) -> list[str]:
        with self._lock:
            return list(self._log)

    def public(self) -> dict:
        document = {
            "session_id": self.session_id,
            "port": self.port,
            "status": self.status,
            "stage": self.stage,
            "reached_stage": self.reached_stage,
            "progress_percent": self.progress_percent,
            "elapsed_seconds": self.elapsed_seconds,
            "board_profile_id": self.board_profile_id,
            "firmware_target": self.firmware_target,
            "firmware_version": self.firmware_version,
            "firmware_build_hash": self.firmware_build_hash,
            "intent": self.intent,
            "node_id": self.node_id,
            "detected_node_id": self.detected_node_id,
            "chip": self.chip,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "technical_log": self.technical_log(),
            "error": self.failure.public() if self.failure else None,
        }
        return document


class FlashSessionStore:
    """The hub's flash sessions, and the per-port exclusivity they imply."""

    def __init__(self, *, ttl_seconds: int = TERMINAL_TTL_SECONDS,
                 max_terminal: int = MAX_TERMINAL_SESSIONS):
        self._sessions: dict[str, FlashSession] = {}
        self._ports: dict[str, str] = {}  # port -> session_id holding it
        self._lock = threading.RLock()
        self._ttl = ttl_seconds
        self._max_terminal = max_terminal

    def create(self, session: FlashSession) -> FlashSession:
        """Register a session, claiming its port.

        Raises PortBusyError if that port already has an active flash. The
        check and the claim happen under one lock, so two simultaneous
        requests cannot both find the port free.
        """
        with self._lock:
            self._evict_locked()
            holder = self._ports.get(session.port)
            if holder is not None:
                existing = self._sessions.get(holder)
                if existing is not None and not existing.is_terminal:
                    raise PortBusyError(session.port, holder)
                # A terminal holder never keeps a port; clear the stale claim.
                self._ports.pop(session.port, None)

            self._sessions[session.session_id] = session
            self._ports[session.port] = session.session_id
            return session

    def get(self, session_id: str) -> FlashSession | None:
        with self._lock:
            self._evict_locked()
            return self._sessions.get(session_id)

    def release(self, session_id: str) -> None:
        """Give up the port held by a session, if it still holds one.

        Called from the worker's `finally`, so every way a flash can end —
        success, failure, timeout, an exception nobody predicted — frees the
        cable.
        """
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return
            if self._ports.get(session.port) == session_id:
                del self._ports[session.port]

    def active_session_for_port(self, port: str) -> FlashSession | None:
        with self._lock:
            holder = self._ports.get(port)
            if holder is None:
                return None
            session = self._sessions.get(holder)
            if session is None or session.is_terminal:
                return None
            return session

    def active_ports(self) -> list[str]:
        with self._lock:
            return sorted(
                port for port, sid in self._ports.items()
                if (s := self._sessions.get(sid)) is not None and not s.is_terminal
            )

    def all_sessions(self) -> list[FlashSession]:
        with self._lock:
            self._evict_locked()
            return list(self._sessions.values())

    # -- retention ---------------------------------------------

    def _evict_locked(self) -> None:
        """Drop old terminal sessions. Active ones are never touched."""
        now = time.monotonic()
        terminal = [
            s for s in self._sessions.values()
            if s.is_terminal and s._finished_monotonic is not None
        ]

        expired = {
            s.session_id for s in terminal
            if now - (s._finished_monotonic or now) > self._ttl
        }

        # Independently of age, keep only the newest N finished sessions.
        surplus = sorted(
            (s for s in terminal if s.session_id not in expired),
            key=lambda s: s._finished_monotonic or 0.0,
        )
        overflow = len(surplus) - self._max_terminal
        if overflow > 0:
            expired.update(s.session_id for s in surplus[:overflow])

        for session_id in expired:
            session = self._sessions.pop(session_id, None)
            if session is not None and self._ports.get(session.port) == session_id:
                del self._ports[session.port]


__all__ = [
    "FlashSession",
    "FlashSessionStore",
    "PortBusyError",
    "TERMINAL_STAGES",
    "MAX_LOG_LINES",
    "TERMINAL_TTL_SECONDS",
    "MAX_TERMINAL_SESSIONS",
]
