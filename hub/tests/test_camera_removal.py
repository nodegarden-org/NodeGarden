"""Use only disposable, locally generated media and the actual HTTP routes."""

import os
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException

from nodegarden.api import nodes
from nodegarden.camera import ownership
from nodegarden.camera.api import delete_snapshot, get_snapshot_image
from nodegarden.camera.retention import RetentionPruner
from nodegarden.settings.api import get_media_storage
from nodegarden.startup import run_startup_reconciliation
from test_camera_generation_lineage import (
    NODE, _announce, camera_db, seed_snapshot, seed_timelapse,
)
from test_journal_api import ASGITestClient


NODE_URL = f"/api/nodes/{NODE}"
STATUS = "/api/nodes/removal/media"


@pytest.fixture
def client(camera_db):
    app = FastAPI()
    app.include_router(nodes.router)
    app.dependency_overrides[nodes.get_db] = lambda: camera_db.db
    with ASGITestClient(app) as client:
        yield client


@pytest.fixture
def media(camera_db):
    db, gen = camera_db.db, camera_db.generation
    conn = db.get_connection()
    first = seed_snapshot(camera_db, gen, "a")
    second = seed_snapshot(camera_db, gen, "b")
    clip = seed_timelapse(camera_db, gen, "video")
    conn.execute("INSERT INTO timelapse_snapshot_leases VALUES ('video','a',0)")
    conn.execute("""INSERT INTO nodes (node_id, garden_id, provisioning_state, discovered_at,
                 created_at, updated_at) SELECT 'other', garden_id, provisioning_state, discovered_at,
                 created_at, updated_at FROM nodes WHERE node_id=?""", (NODE,))
    other = ownership.current_generation(conn, "other")
    untouched = seed_snapshot(camera_db, other, "untouched", node_id="other")
    original = {f.path: f.path.read_bytes() for f in (first, second, clip, untouched)}
    node = conn.execute("SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    reg = nodes.get_node(NODE, db)["registration_id"]
    return SimpleNamespace(
        db=db, node=node, conn=conn, first=first, second=second, clip=clip,
        other=untouched, original=original, registration=reg, generation=gen,
        url=f"{NODE_URL}?expected_registration_id={reg}",
        request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())),
    )


def restart(m):
    root = str(m.first.path.parent)
    run_startup_reconciliation(m.db, root, root)


def assert_inventory(m, frames, clips, leases):
    assert m.conn.execute("SELECT count(*) FROM camera_snapshots WHERE node_id=?", (NODE,)).fetchone()[0] == frames
    assert m.conn.execute("SELECT count(*) FROM timelapse_assets WHERE node_id=?", (NODE,)).fetchone()[0] == clips
    assert m.conn.execute("SELECT count(*) FROM timelapse_snapshot_leases").fetchone()[0] == leases
    assert m.conn.execute("SELECT count(*) FROM camera_snapshots WHERE node_id='other'").fetchone()[0] == 1
    assert m.other.path.read_bytes() == m.original[m.other.path]
    assert m.conn.execute("PRAGMA foreign_key_check").fetchall() == []


def originals_intact(m):
    assert ownership.current_generation(m.conn, NODE) == m.generation
    assert_inventory(m, 2, 1, 1)
    assert {p: p.read_bytes() for p in m.original} == m.original
    assert not list(m.first.path.parent.glob("*.ngrm_*"))


def fail_unlink(monkeypatch, predicate):
    unlink = os.unlink

    def fail(path, *args, **kwargs):
        if predicate(str(path)):
            raise OSError("simulated storage failure")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", fail)


@pytest.mark.parametrize("failure", ["clip", "first", "second"])
def test_refused_unlink_restores_before_and_after_a_move_then_retries(media, client, monkeypatch, failure):
    m = media
    with monkeypatch.context() as patch:
        fail_unlink(patch, lambda p: p == str(getattr(m, failure).path))
        response = client.delete(m.url)
    assert response.status_code == 500
    assert response.json()["detail"]["media_state"] == ownership.RESTORED
    originals_intact(m)
    restart(m)
    assert client.get(NODE_URL).json()["registration_id"] == m.registration
    assert client.get(STATUS).json()["items"] == [
        {"node_id": NODE, "registration_id": m.registration, "state": ownership.RESTORED},
    ]
    assert client.delete(m.url).status_code == 204
    assert client.delete(m.url).status_code == 404
    assert client.get(STATUS).json()["items"] == []
    assert_inventory(m, 0, 0, 0)
    assert list(m.first.path.parent.iterdir()) == [m.other.path]


def test_rollback_on_registry_write_failure(media, monkeypatch):
    m = media

    def interrupted(*args):
        raise sqlite3.OperationalError("simulated transaction failure")

    monkeypatch.setattr(nodes, "recompute_grant", interrupted)
    with pytest.raises(sqlite3.OperationalError):
        nodes.delete_node(NODE, m.request, m.db, m.registration)
    originals_intact(m)


def test_recovery_rolls_back_interrupted_stage_and_protects_conflicting_path(media, client):
    m = media
    ownership.purge_node_camera_media(m.db, NODE, m.node)
    m.first.path.write_bytes(b"different file")
    restart(m)
    assert m.first.path.read_bytes() == b"different file"
    assert client.get(STATUS).json()["recovery_pending"] == 1
    assert client.delete(m.url).status_code == 409
    with pytest.raises(HTTPException) as exc:
        delete_snapshot(NODE, "a", m.db)
    assert exc.value.status_code == 409
    # The unrelated frame is still inside its own retention window.
    m.conn.execute("UPDATE camera_snapshots SET captured_at=datetime('now') WHERE node_id='other'")
    RetentionPruner(m.db).prune_once()
    assert_inventory(m, 2, 1, 1)
    m.first.path.unlink()
    restart(m)
    restart(m)
    originals_intact(m)


def test_cleanup_failure_keeps_bytes_counted_and_restarts_only_on_old_lineage(media, client, monkeypatch, camera_db):
    m = media
    with monkeypatch.context() as patch:
        fail_unlink(patch, lambda p: p.startswith(f"{m.second.path}.ngrm_"))
        response = client.delete(m.url)
    assert response.status_code == 202
    assert response.json() == {"media_state": ownership.CLEANUP}
    assert client.get(NODE_URL).status_code == 404
    assert client.get(STATUS).json()["cleanup_pending"] == 1
    assert_inventory(m, 1, 0, 0)
    assert get_media_storage(m.db)["total_media_bytes"] == m.second.size + m.other.size
    _announce(m.db)
    current = ownership.current_generation(m.conn, NODE)
    assert current != m.generation
    new = seed_snapshot(camera_db, current, "after")
    assert get_snapshot_image(NODE, "after", m.db).path == str(new.path)
    assert client.delete(m.url).status_code == 409
    restart(m)
    restart(m)
    assert_inventory(m, 1, 0, 0)
    assert new.path.is_file()
    assert not list(new.path.parent.glob("*.ngrm_*"))
    assert client.get(STATUS).json() == {"cleanup_pending": 0, "recovery_pending": 0, "items": []}


def test_missing_media_keeps_its_record_on_failure_then_clears(media, client, monkeypatch):
    m = media
    m.first.path.unlink()
    with monkeypatch.context() as patch:
        fail_unlink(patch, lambda p: p == str(m.second.path))
        assert client.delete(m.url).status_code == 500
    assert not m.first.path.exists()
    assert m.second.path.is_file() and m.clip.path.is_file()
    assert_inventory(m, 2, 1, 1)
    assert client.delete(m.url).status_code == 204
    assert_inventory(m, 0, 0, 0)


def test_recheck_inventory_before_retirement(media, client, camera_db, monkeypatch):
    m = media
    original = ownership.MediaRemoval.stage

    def add_frame(self):
        original(self)
        seed_snapshot(camera_db, m.generation, "new")

    with monkeypatch.context() as patch:
        patch.setattr(ownership.MediaRemoval, "stage", add_frame)
        assert client.delete(m.url).status_code == 409
    assert_inventory(m, 3, 1, 1)
    assert all(p.read_bytes() == data for p, data in m.original.items())
    assert client.delete(m.url).status_code == 204


@pytest.mark.parametrize("status", ["pending_fetch", "rendering", "shared_path"])
def test_busy_writer_or_ambiguous_path_stops_before_staging(media, client, status):
    m = media
    if status == "pending_fetch":
        m.conn.execute("UPDATE camera_snapshots SET fetch_status='pending_fetch' WHERE snapshot_id='a'")
    elif status == "rendering":
        m.conn.execute("UPDATE timelapse_assets SET render_status='rendering'")
    else:
        m.conn.execute("UPDATE camera_snapshots SET file_path=? WHERE snapshot_id='a'", (str(m.other.path),))
    assert client.delete(m.url).status_code == 409
    originals_intact(m)


def test_concurrent_removal_cannot_queue_a_second_destructive_request(media, client):
    m = media
    with ownership.serialized_media():
        assert client.delete(m.url).status_code == 409
    originals_intact(m)


def test_unsupported_links_leave_original_media_available(media, client, monkeypatch):
    def unsupported(*args, **kwargs):
        raise OSError("hard links unavailable")

    m = media
    with monkeypatch.context() as patch:
        patch.setattr(os, "link", unsupported)
        result = client.delete(m.url)
    assert result.status_code == 500
    assert result.json()["detail"]["media_state"] == ownership.RESTORED
    originals_intact(m)


def test_interruption_after_commit_resumes_cleanup_only(media, client):
    m = media
    removal = ownership.purge_node_camera_media(m.db, NODE, m.node)
    nodes._retire_node(m.db, NODE, m.node, removal)
    assert client.get(NODE_URL).status_code == 404
    assert client.get(STATUS).json()["cleanup_pending"] == 1
    restart(m)
    assert_inventory(m, 0, 0, 0)
    assert list(m.first.path.parent.iterdir()) == [m.other.path]


@pytest.mark.parametrize("missing", [True, False])
def test_reserved_name_collision_never_takes_ownership_of_another_file(media, client, monkeypatch, missing):
    m = media
    token = "7" * 32
    collision = m.second.path.with_name(f"{m.second.path.name}.ngrm_{token}")
    collision.write_bytes(b"unrelated")
    if missing:
        m.second.path.unlink()
    with monkeypatch.context() as patch:
        patch.setattr(ownership.secrets, "token_hex", lambda size: token)
        assert client.delete(m.url).status_code == 500
    restart(m)
    assert_inventory(m, 2, 1, 1)
    assert m.first.path.is_file() and m.clip.path.is_file()
    assert m.second.path.exists() != missing
    assert collision.read_bytes() == b"unrelated"
    assert client.get(STATUS).json()["items"] == []


def test_missing_both_names_cannot_confirm_restoration(media, client):
    m = media
    plan = ownership.purge_node_camera_media(m.db, NODE, m.node)
    staged = m.second.path.with_name(f"{m.second.path.name}.{plan.event_id}")
    staged.unlink()
    restart(m)
    assert client.get(STATUS).json()["recovery_pending"] == 1
    assert_inventory(m, 2, 1, 1)
    assert client.delete(m.url).status_code == 409
    staged.write_bytes(m.original[m.second.path])
    restart(m)
    originals_intact(m)


def test_missing_directory_after_move_preserves_marker_until_storage_returns(media, client):
    m = media
    ownership.purge_node_camera_media(m.db, NODE, m.node)
    original = m.first.path.parent
    elsewhere = original.rename(original.with_name("disconnected"))
    restart(m)
    assert client.get(STATUS).json()["recovery_pending"] == 1
    elsewhere.rename(original)
    restart(m)
    originals_intact(m)


def test_directory_sync_error_before_commit_rolls_back(media, client, monkeypatch):
    m = media
    sync, calls = os.fsync, []

    def fail_second(fd):
        calls.append(fd)
        if len(calls) == 2:
            raise OSError("directory sync failed")
        sync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail_second)
        assert client.delete(m.url).status_code == 500
    originals_intact(m)
