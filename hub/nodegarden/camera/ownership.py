"""Reversible media removal across a logical node's reinstall lineage.

The registration transaction decides which direction to recover. Before it
commits, undo the file moves. Afterwards, only dispose of the staged names.
The camera event supplies an operation ID and the decision across restarts.
The media rows remain the sole inventory of paths until cleanup succeeds.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sqlite3
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock

from ..db.sqlite import SQLiteManager
from ..lifecycle import current_generation, generation_lineage, lineage_sql_filter

log = logging.getLogger(__name__)

# In the single Hub process, serialize filesystem mutations with retention
# and manual deletion. No SQLite writer is held while touching the filesystem.
_media_lock = Lock()
STAGING = "media_removal_started"
CLEANUP = "media_cleanup_pending"
RESTORE = "media_restore_pending"
RESTORED = "media_removal_cancelled"


class MediaPurgeFailed(RuntimeError):
    def __init__(self, state: str):
        super().__init__("camera media could not be removed from storage")
        self.state = state


class MediaBusy(RuntimeError):
    pass


@contextmanager
def serialized_media(*, wait=True):
    if not _media_lock.acquire(blocking=wait):
        raise MediaBusy()
    try:
        yield
    finally:
        _media_lock.release()


def pending_generations(conn):
    """A reassociated board must not inherit a previous node's cleanup."""
    rows = conn.execute(
        "SELECT node_id, generation_id AS registration_generation FROM node_events "
        "WHERE category='camera' AND event_id GLOB 'ngrm_*' "
        "AND event_code IN (?,?,?)", (STAGING, RESTORE, CLEANUP),
    )
    return {gen for row in rows for gen in generation_lineage(conn, row)}


def _inventory(conn, node):
    clause, lineage = lineage_sql_filter(conn, node)
    where = f"WHERE node_id=? AND {clause}"
    args = [node["node_id"], *lineage]
    return conn.execute(
        f"SELECT 'clip' AS kind, timelapse_id AS id, render_status AS status, file_path "
        f"FROM timelapse_assets {where} UNION ALL "
        f"SELECT 'frame', snapshot_id, fetch_status, file_path "
        f"FROM camera_snapshots {where} ORDER BY kind, id",
        [*args, *args],
    ).fetchall()


def _move(source, target):
    # Same-directory hard links need no copy and never overwrite a file.
    # An interruption between link and unlink leaves two names for one inode.
    os.link(source, target, follow_symlinks=False)
    os.unlink(source)


def _regular_file(path):
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise OSError("not a regular camera asset")
    return True


def _restore(original, staged):
    if _regular_file(staged):
        try:
            os.link(staged, original, follow_symlinks=False)
        except FileExistsError:
            if not _regular_file(original) or not os.path.samefile(original, staged):
                raise  # Never replace a new or unrelated file.
        os.unlink(staged)


@dataclass
class MediaRemoval:
    db: SQLiteManager
    node: sqlite3.Row
    event_id: str
    rows: list[sqlite3.Row]
    missing: int = 0

    def paths(self):
        for row in self.rows:
            if row["status"] in ("stored", "completed"):
                path = row["file_path"]
                yield path, f"{path}.{self.event_id}"

    def sync_directories(self):
        for parent in {os.path.dirname(path) for path, _ in self.paths()}:
            fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def prepare(self):
        # Check *all* destinations before recording ownership of any of
        # them. In particular, never recover an unrelated pre-existing file.
        self.sync_directories()
        for original, staged in self.paths():
            if _regular_file(staged):
                raise FileExistsError(staged)
            if not _regular_file(original):
                self.missing += 1

    def stage(self):
        absent = 0
        for original, staged in self.paths():
            if _regular_file(original):
                _move(original, staged)
            else:
                absent += 1
        if absent != self.missing:
            raise OSError("camera media changed during removal")
        self.sync_directories()

    def commit(self, conn):
        # A new frame or changed asset invalidates the preflight. Active
        # writers get to finish and the owner can make a fresh decision.
        if self.rows != _inventory(conn, self.node):
            raise MediaBusy()
        if self.rows:
            updated = conn.execute(
                "UPDATE node_events SET event_code=?, message=? WHERE event_id=? AND event_code=?",
                (CLEANUP, "Registration ended. Camera media cleanup is pending.", self.event_id, STAGING),
            )
            if not updated.rowcount:
                raise MediaBusy()

    def finish(self, committed):
        """Idempotent after an interrupted move, rollback or disposal."""
        if not self.rows and not self.event_id:
            return True
        failed = False
        absent = 0
        done = []
        for row in self.rows:
            if row["status"] in ("stored", "completed"):
                path = row["file_path"]
                staged = f"{path}.{self.event_id}"
                try:
                    if committed:
                        if _regular_file(staged):
                            os.unlink(staged)
                    else:
                        _restore(path, staged)
                        if not _regular_file(path):
                            absent += 1
                except OSError:
                    failed = True
                    continue
            done.append(row)
        if not committed and absent != self.missing:
            failed = True
        try:
            self.sync_directories()
        except OSError:
            # Keep the rows and the marker until durable names can be verified.
            failed = True
            done.clear()
        with self.db.transaction() as conn:
            if committed:
                # Only completed renders can be in a removal plan. Release
                # leftover leases before deleting the corresponding frames.
                conn.executemany(
                    "DELETE FROM timelapse_snapshot_leases WHERE timelapse_id=?",
                    [(r["id"],) for r in self.rows if r["kind"] == "clip"],
                )
                conn.executemany(
                    "DELETE FROM timelapse_assets WHERE timelapse_id=?",
                    [(r["id"],) for r in done if r["kind"] == "clip"],
                )
                conn.executemany(
                    "DELETE FROM camera_snapshots WHERE snapshot_id=?",
                    [(r["id"],) for r in done if r["kind"] == "frame"],
                )
                if not failed:
                    conn.execute("DELETE FROM node_events WHERE event_id=?", (self.event_id,))
            else:
                conn.execute(
                    "UPDATE node_events SET event_code=?, message=? WHERE event_id=?",
                    (RESTORE if failed else RESTORED,
                     "Camera media restoration needs attention." if failed else
                     "Removal stopped before any camera media was permanently deleted.",
                     self.event_id),
                )
        return not failed


def purge_node_camera_media(db, node_id: str, node) -> MediaRemoval:
    """Stage only this registration's media. The caller owns the final commit."""
    with db.transaction() as conn:
        if current_generation(conn, node_id) != node["registration_generation"]:
            raise MediaBusy()
        if pending_generations(conn).intersection(generation_lineage(conn, node)):
            raise MediaBusy()
        rows = _inventory(conn, node)
        if any(r["status"] in ("pending_fetch", "pending", "rendering") for r in rows):
            raise MediaBusy()
        # One path must never be owned by two rows. An inconsistent
        # historical database is safer to leave intact for review.
        paths = {os.path.abspath(row["file_path"]) for row in rows if row["file_path"]}
        if paths:
            all_paths = conn.execute(
                "SELECT file_path FROM camera_snapshots WHERE file_path IS NOT NULL "
                "UNION ALL SELECT file_path FROM timelapse_assets WHERE file_path IS NOT NULL"
            )
            if sum(os.path.abspath(row[0]) in paths for row in all_paths) != len(paths):
                raise MediaBusy()

    if not rows:
        return MediaRemoval(db, node, "", rows)
    event_id = "ngrm_" + secrets.token_hex(16)
    removal = MediaRemoval(db, node, event_id, rows)
    try:
        removal.prepare()
    except OSError as exc:
        raise MediaPurgeFailed(RESTORED) from exc

    with db.transaction() as conn:
        if current_generation(conn, node_id) != node["registration_generation"] or rows != _inventory(conn, node):
            raise MediaBusy()
        conn.execute(
            """INSERT INTO node_events (event_id, node_id, generation_id,
               category, severity, event_code, message, details_json, occurred_at, created_at)
               VALUES (?,?,?,'camera','warning',?,'Preparing camera media removal.',?,
                       strftime('%Y-%m-%dT%H:%M:%SZ'),strftime('%Y-%m-%dT%H:%M:%SZ'))""",
            (event_id, node_id, node["registration_generation"], STAGING,
             json.dumps({"missing_before": removal.missing})),
        )
    try:
        removal.stage()
    except OSError as exc:
        restored = removal.finish(False)
        raise MediaPurgeFailed(RESTORED if restored else RESTORE) from exc
    return removal


def reconcile_removals(db):
    """Recover at startup or before retention, using only recorded media paths."""
    conn = db.get_connection()
    events = conn.execute(
        "SELECT event_id, event_code, details_json, node_id, generation_id AS registration_generation "
        "FROM node_events WHERE category='camera' AND event_id GLOB 'ngrm_*' "
        "AND event_code IN (?,?,?)", (STAGING, RESTORE, CLEANUP),
    ).fetchall()
    for event in events:
        if not re.fullmatch(r"ngrm_[0-9a-f]{32}", event["event_id"]):
            continue
        missing = json.loads(event["details_json"])["missing_before"]
        removal = MediaRemoval(db, event, event["event_id"], _inventory(conn, event), missing)
        if not removal.finish(event["event_code"] == CLEANUP):
            log.warning("Camera removal still needs storage recovery")
