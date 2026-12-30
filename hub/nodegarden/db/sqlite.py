"""
SQLite connection management.

Provides thread-safe connections with WAL mode, foreign keys,
and busy_timeout. Each connection is configured identically.

Concurrency model (from HUB_FAILURE_HANDLING.md):
- WAL mode: multiple concurrent readers, one writer at a time
- busy_timeout=5000: writer retries for 5s before SQLITE_BUSY
- No external I/O inside transactions (MQTT, InfluxDB, HTTP)
"""

import logging
import sqlite3
import threading
from contextlib import contextmanager
from typing import Generator

log = logging.getLogger(__name__)


@contextmanager
def read_snapshot(conn: sqlite3.Connection) -> Generator[sqlite3.Connection, None, None]:
    """Keep correlated SELECTs on a single WAL snapshot without a writer lock."""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN")
    try:
        yield conn
    finally:
        conn.execute("ROLLBACK")


class SQLiteManager:
    """Manages SQLite connections for the hub application.

    Thread-safe: each thread gets its own connection via
    thread-local storage. Connections are lazily created
    and reused within the same thread.
    """

    def __init__(self, db_path: str, busy_timeout_ms: int = 5000):
        self._db_path = db_path
        self._busy_timeout_ms = busy_timeout_ms
        self._local = threading.local()
        self._lock = threading.Lock()
        self._closed = False

    def _create_connection(self) -> sqlite3.Connection:
        """Create a new connection with standard pragmas."""
        conn = sqlite3.connect(
            self._db_path,
            isolation_level=None,  # Manual transaction control
            check_same_thread=False,
        )
        conn.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms}")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        return conn

    def get_connection(self) -> sqlite3.Connection:
        """Get a connection for the current thread.

        Creates one if it doesn't exist yet. Reuses across calls
        within the same thread.
        """
        if self._closed:
            raise RuntimeError("SQLiteManager is closed")

        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._create_connection()
            self._local.conn = conn
        return conn

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Context manager for a SQLite transaction.

        BEGIN IMMEDIATE on enter, COMMIT on success, ROLLBACK on
        exception. Uses the thread-local connection.
        """
        conn = self.get_connection()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    @contextmanager
    def read(self) -> Generator[sqlite3.Connection, None, None]:
        """Context manager for read-only access.

        No explicit transaction — SQLite WAL mode gives snapshot
        isolation for individual reads automatically.
        """
        yield self.get_connection()

    def snapshot(self):
        return read_snapshot(self.get_connection())

    def check_health(self) -> bool:
        """Quick health check — can we read from the database?"""
        try:
            conn = self.get_connection()
            conn.execute("SELECT 1 FROM schema_version LIMIT 1")
            return True
        except Exception as e:
            log.warning("SQLite health check failed: %s", e)
            return False

    def close(self) -> None:
        """Close all connections. Called during shutdown."""
        self._closed = True
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None
