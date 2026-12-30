"""
Media retention pruner.

A single housekeeping thread that enforces storage retention so a
24/7 hub with a camera does not silently fill its SD card. Runs once
shortly after startup, then on a fixed interval (default daily).

Prunes:
  - camera_snapshots: 'stored' rows older than snapshot_retention_days
    → delete the file, set fetch_status = 'pruned' (matches the manual
    delete_snapshot path).
  - timelapse_assets: 'completed' rows older than timelapse_retention_days
    → delete the file, delete the row.

Deliberately generation-blind, and correct for it. Retention asks how OLD a
frame is, never which generation captured it. Camera media belongs to the
logical node across its whole reinstall lineage, so a node that was reflashed
mid-season keeps its earlier frames on exactly the deadline they already had:
a reinstall neither prunes media, nor resets its age, nor lengthens or
shortens its window. captured_at and created_at remain the only clocks.

Retention is also not deletion. Removing a node destroys that node's media
outright (camera/ownership.py); reassociation transfers nothing and deletes
nothing. This thread only enforces the age window.

Retention windows come from hub_settings, with code-level defaults so
existing databases (no seeded timelapse setting) still prune sensibly.
Snapshots are the real storage hog (~10 MB/day/camera); timelapse MP4s
are tiny, so their window defaults high (tidiness, not space).

Runs on its own daemon thread with its own thread-local SQLite
connection (WAL = safe).
"""

import logging
import os
import threading
from datetime import datetime, timedelta, timezone

from ..db.sqlite import SQLiteManager
from .ownership import pending_generations, reconcile_removals, serialized_media

log = logging.getLogger(__name__)

DEFAULT_SNAPSHOT_RETENTION_DAYS = 90
DEFAULT_TIMELAPSE_RETENTION_DAYS = 365
DEFAULT_INTERVAL_SECONDS = 24 * 3600
_STARTUP_DELAY_SECONDS = 60  # let the app settle before first prune


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class RetentionPruner:
    def __init__(
        self,
        db: SQLiteManager,
        interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
        startup_delay_seconds: int = _STARTUP_DELAY_SECONDS,
    ):
        self._db = db
        self._interval = interval_seconds
        self._startup_delay = startup_delay_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="retention-pruner", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        # Wait out the startup delay (interruptible).
        if self._stop.wait(self._startup_delay):
            return
        while not self._stop.is_set():
            try:
                self.prune_once()
            except Exception:
                log.exception("Retention prune failed")
            if self._stop.wait(self._interval):
                break

    def _get_setting_int(self, conn, key: str, default: int) -> int:
        import json
        row = conn.execute(
            "SELECT value_json FROM hub_settings WHERE setting_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return default
        try:
            val = json.loads(row["value_json"])
            return int(val) if val is not None else default
        except (ValueError, TypeError):
            return default

    @serialized_media()
    def prune_once(self) -> dict:
        """Run one prune pass. Returns counts. Safe to call directly (tests)."""
        reconcile_removals(self._db)
        conn = self._db.get_connection()
        snap_days = self._get_setting_int(
            conn, "snapshot_retention_days", DEFAULT_SNAPSHOT_RETENTION_DAYS
        )
        tl_days = self._get_setting_int(
            conn, "timelapse_retention_days", DEFAULT_TIMELAPSE_RETENTION_DAYS
        )
        now = _now()
        snap_cutoff = _iso(now - timedelta(days=snap_days))
        tl_cutoff = _iso(now - timedelta(days=tl_days))

        reserved = pending_generations(conn)
        pruned_snaps = self._prune_snapshots(conn, snap_cutoff, reserved)
        pruned_tls = self._prune_timelapses(conn, tl_cutoff, reserved)

        if pruned_snaps or pruned_tls:
            log.info(
                "Retention prune: %d snapshot(s), %d timelapse(s)",
                pruned_snaps, pruned_tls,
            )
        return {"snapshots": pruned_snaps, "timelapses": pruned_tls}

    def _prune_snapshots(self, conn, cutoff: str, reserved) -> int:
        rows = conn.execute(
            """
            SELECT snapshot_id, file_path, generation_id FROM camera_snapshots
            WHERE fetch_status = 'stored' AND captured_at < ?
              AND NOT EXISTS (
                  SELECT 1 FROM timelapse_snapshot_leases l
                  WHERE l.snapshot_id=camera_snapshots.snapshot_id
              )
            """,
            (cutoff,),
        ).fetchall()
        count = 0
        for row in rows:
            if row["generation_id"] in reserved:
                continue
            # Claim the prune under a write transaction. Admission either
            # leased first (this update changes nothing), or observes pruned
            # and cannot select the frame. File I/O happens after the claim.
            with self._db.transaction() as tx:
                changed = tx.execute(
                    """
                    UPDATE camera_snapshots SET fetch_status='pruned'
                    WHERE snapshot_id=? AND fetch_status='stored'
                      AND NOT EXISTS (
                          SELECT 1 FROM timelapse_snapshot_leases l
                          WHERE l.snapshot_id=camera_snapshots.snapshot_id
                      )
                    """,
                    (row["snapshot_id"],),
                ).rowcount
            if not changed:
                continue
            if row["file_path"]:
                try:
                    os.unlink(row["file_path"])
                except FileNotFoundError:
                    pass  # absent file and pruned metadata agree
                except OSError:
                    # A file that still occupies storage is not pruned. Restore
                    # the row so a later retention pass can retry honestly.
                    with self._db.transaction() as tx:
                        tx.execute(
                            "UPDATE camera_snapshots SET fetch_status='stored' "
                            "WHERE snapshot_id=? AND fetch_status='pruned'",
                            (row["snapshot_id"],),
                        )
                    continue
            count += 1
        return count

    def _prune_timelapses(self, conn, cutoff: str, reserved) -> int:
        rows = conn.execute(
            """
            SELECT timelapse_id, file_path, generation_id FROM timelapse_assets
            WHERE render_status = 'completed' AND created_at < ?
            """,
            (cutoff,),
        ).fetchall()
        count = 0
        for row in rows:
            if row["generation_id"] in reserved:
                continue
            if row["file_path"]:
                try:
                    os.unlink(row["file_path"])
                except FileNotFoundError:
                    pass
                except OSError:
                    # Keep the completed row authoritative while its media is
                    # still present; the next retention pass retries.
                    continue
            conn.execute(
                "DELETE FROM timelapse_assets WHERE timelapse_id = ?",
                (row["timelapse_id"],),
            )
            count += 1
        return count
