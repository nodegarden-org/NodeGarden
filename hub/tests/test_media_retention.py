"""Camera media retention: what gets pruned, what is deliberately spared.

Pruning deletes files off disk, so the boundaries matter in both directions:
too eager and a grower loses their timelapse source frames, too lazy and an
SD card fills. Snapshots are soft-deleted (row kept, marked pruned, file
removed); timelapse assets are hard-deleted.

Ported from the pre-pytest standalone script for Step 8. The script's
timelapse-render case is not ported — it needs Pillow to generate real
frames, which is not a hub dependency. The `timelapse_ready` event contract
itself is covered by test_node_history_realtime_a4.
"""

import json
import secrets
from datetime import datetime, timedelta, timezone

import pytest

from nodegarden.camera.retention import (
    DEFAULT_SNAPSHOT_RETENTION_DAYS,
    DEFAULT_TIMELAPSE_RETENTION_DAYS,
    RetentionPruner,
)
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed


NOW = datetime.now(timezone.utc)


def iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def media(tmp_path):
    """A hub with one camera node and empty snapshot/timelapse directories."""
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    created = iso(NOW)
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (created, created),
    )
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, provisioning_state,
           has_camera, discovered_at, created_at, updated_at)
           VALUES ('cam1', 'Cam', 'g1', 'provisioned', 1, ?, ?, ?)""",
        (created, created, created),
    )
    snapshots = tmp_path / "snapshots"
    timelapses = tmp_path / "timelapse"
    snapshots.mkdir()
    timelapses.mkdir()
    return SimpleMedia(db, snapshots, timelapses)


class SimpleMedia:
    def __init__(self, db, snapshot_dir, timelapse_dir):
        self.db = db
        self.snapshot_dir = snapshot_dir
        self.timelapse_dir = timelapse_dir

    def snapshot(self, age_days):
        path = self.snapshot_dir / f"s_{secrets.token_hex(4)}.jpg"
        path.write_bytes(b"\xff\xd8\xff" + b"0" * 100)
        stamp = iso(NOW - timedelta(days=age_days))
        snapshot_id = f"snap_{secrets.token_hex(5)}"
        self.db.get_connection().execute(
            """INSERT INTO camera_snapshots (snapshot_id, node_id,
               trigger_type, captured_at, fetch_status, file_path, file_size,
               stored_at, created_at)
               VALUES (?, 'cam1', 'scheduled', ?, 'stored', ?, ?, ?, ?)""",
            (snapshot_id, stamp, str(path), path.stat().st_size, stamp, stamp),
        )
        return snapshot_id, path

    def timelapse(self, age_days, render_status="completed"):
        stamp = iso(NOW - timedelta(days=age_days))
        end = iso(NOW - timedelta(days=age_days) + timedelta(hours=1))
        timelapse_id = f"tl_{secrets.token_hex(5)}"
        conn = self.db.get_connection()
        if render_status == "completed":
            path = self.timelapse_dir / f"t_{secrets.token_hex(4)}.mp4"
            path.write_bytes(b"0" * 200)
            conn.execute(
                """INSERT INTO timelapse_assets (timelapse_id, node_id,
                   time_range_start, time_range_end, render_status, file_path,
                   file_size, created_at, updated_at)
                   VALUES (?, 'cam1', ?, ?, 'completed', ?, ?, ?, ?)""",
                (timelapse_id, stamp, end, str(path), path.stat().st_size,
                 stamp, stamp),
            )
            return timelapse_id, path
        conn.execute(
            """INSERT INTO timelapse_assets (timelapse_id, node_id,
               time_range_start, time_range_end, render_status,
               created_at, updated_at) VALUES (?, 'cam1', ?, ?, ?, ?, ?)""",
            (timelapse_id, stamp, end, render_status, stamp, stamp),
        )
        return timelapse_id, None

    def set_retention(self, key, days):
        self.db.get_connection().execute(
            "UPDATE hub_settings SET value_json=? WHERE setting_key=?",
            (json.dumps(days), key),
        )

    def snapshot_status(self, snapshot_id):
        return self.db.get_connection().execute(
            "SELECT fetch_status FROM camera_snapshots WHERE snapshot_id=?",
            (snapshot_id,),
        ).fetchone()["fetch_status"]

    def timelapse_exists(self, timelapse_id):
        return self.db.get_connection().execute(
            "SELECT COUNT(*) c FROM timelapse_assets WHERE timelapse_id=?",
            (timelapse_id,),
        ).fetchone()["c"] == 1

    def prune(self):
        return RetentionPruner(self.db).prune_once()


# ── snapshots ──────────────────────────────────────────────────

def test_snapshot_past_retention_is_soft_deleted_and_its_file_removed(media):
    # The row survives so history stays coherent; only the bytes go.
    old_id, old_path = media.snapshot(100)

    assert media.prune()["snapshots"] == 1
    assert media.snapshot_status(old_id) == "pruned"
    assert not old_path.exists()


def test_snapshot_inside_retention_is_untouched(media):
    fresh_id, fresh_path = media.snapshot(10)

    media.prune()

    assert media.snapshot_status(fresh_id) == "stored"
    assert fresh_path.exists()


def test_snapshot_retention_boundary_follows_the_configured_window(media):
    media.set_retention("snapshot_retention_days", 5)
    recent_id, recent_path = media.snapshot(7)

    assert media.prune()["snapshots"] == 1
    assert media.snapshot_status(recent_id) == "pruned"
    assert not recent_path.exists()


# ── timelapses ─────────────────────────────────────────────────

def test_completed_timelapse_past_retention_is_hard_deleted(media):
    old_id, old_path = media.timelapse(400)

    assert media.prune()["timelapses"] == 1
    assert not media.timelapse_exists(old_id)
    assert not old_path.exists()


def test_completed_timelapse_inside_retention_is_untouched(media):
    fresh_id, fresh_path = media.timelapse(30)

    media.prune()

    assert media.timelapse_exists(fresh_id)
    assert fresh_path.exists()


def test_unrendered_timelapse_is_never_pruned_by_age(media):
    # Only completed assets own a file. A failed or pending row past the
    # cutoff is a record of an attempt, not disk pressure.
    failed_id, _ = media.timelapse(400, render_status="failed")

    assert media.prune()["timelapses"] == 0
    assert media.timelapse_exists(failed_id)


# ── run semantics ──────────────────────────────────────────────

def test_pruning_is_idempotent(media):
    media.snapshot(100)
    media.timelapse(400)

    assert media.prune() == {"snapshots": 1, "timelapses": 1}
    assert media.prune() == {"snapshots": 0, "timelapses": 0}


def test_pruning_reports_counts_per_media_type(media):
    media.snapshot(100)
    media.snapshot(100)
    media.snapshot(10)
    media.timelapse(400)
    media.timelapse(30)

    assert media.prune() == {"snapshots": 2, "timelapses": 1}


def test_snapshot_unlink_failure_keeps_storage_metadata_truthful(media, monkeypatch):
    snapshot_id, path = media.snapshot(100)
    monkeypatch.setattr(
        "nodegarden.camera.retention.os.unlink",
        lambda _path: (_ for _ in ()).throw(PermissionError("read only")),
    )

    assert media.prune()["snapshots"] == 0
    assert media.snapshot_status(snapshot_id) == "stored"
    assert path.exists()


def test_timelapse_unlink_failure_keeps_asset_for_retry(media, monkeypatch):
    timelapse_id, path = media.timelapse(400)
    monkeypatch.setattr(
        "nodegarden.camera.retention.os.unlink",
        lambda _path: (_ for _ in ()).throw(PermissionError("read only")),
    )

    assert media.prune()["timelapses"] == 0
    assert media.timelapse_exists(timelapse_id)
    assert path.exists()


# ── settings ───────────────────────────────────────────────────

def test_seed_provides_both_retention_settings(media):
    rows = dict(media.db.get_connection().execute(
        """SELECT setting_key, value_json FROM hub_settings
           WHERE setting_key IN ('snapshot_retention_days',
                                 'timelapse_retention_days')"""
    ).fetchall())

    assert json.loads(rows["snapshot_retention_days"]) == (
        DEFAULT_SNAPSHOT_RETENTION_DAYS)
    assert json.loads(rows["timelapse_retention_days"]) == (
        DEFAULT_TIMELAPSE_RETENTION_DAYS)


def test_missing_retention_setting_falls_back_to_the_code_default(media):
    # An older install without the row must not crash the pruner or prune
    # everything with a zero cutoff.
    media.db.get_connection().execute(
        "DELETE FROM hub_settings WHERE setting_key='timelapse_retention_days'")
    old_id, _ = media.timelapse(400)
    fresh_id, _ = media.timelapse(30)

    pruner = RetentionPruner(media.db)
    resolved = pruner._get_setting_int(
        media.db.get_connection(), "timelapse_retention_days",
        DEFAULT_TIMELAPSE_RETENTION_DAYS,
    )

    assert resolved == DEFAULT_TIMELAPSE_RETENTION_DAYS
    assert pruner.prune_once()["timelapses"] == 1
    assert not media.timelapse_exists(old_id)
    assert media.timelapse_exists(fresh_id)
