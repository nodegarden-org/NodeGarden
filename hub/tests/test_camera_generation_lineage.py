"""Camera media across generation boundaries.

THE QUESTION THIS SUITE ANSWERS
-------------------------------
Camera media is owned by a LOGICAL node, and a generation boundary means one
of two completely different things (migration 015). So the same table has to
answer two questions at once, and getting them mixed up breaks the product in
one direction or breaks safety in the other:

    reinstall       the node was repaired. Same plant, same pot, same person.
                    The pictures from before the repair are still theirs.
    reassociation   the board became a DIFFERENT logical node. The previous
                    node's pictures are not this one's, and never become this
                    one's.

The catch is that reassociation REUSES the node_id — a reassociated board is
the same row in `nodes` — so `node_id` alone is not ownership. Only the
generation lineage is. Every read below is therefore scoped by
lifecycle.generation_lineage, and these tests exist to prove that a widened
READ never became a widened WRITE:

    reads   list, detail, image, video, delete, storage, timelapse sources.
            Widened to the reinstall lineage. A repaired node keeps history.
    writes  ingestion, capture correlation, runtime truth, command delivery,
            render finalization. Pinned to the exact current generation. A
            stale pre-reinstall event still fails closed.

No ESP32 is involved. Temp DB, temp media, real production entry points.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "tools" / "nodesim"))

from nodesim.camera_fixture import synthetic_jpeg  # noqa: E402

from nodegarden.api.nodes import delete_node  # noqa: E402
from nodegarden.camera.api import (  # noqa: E402
    TimelapseRequest,
    create_timelapse,
    delete_snapshot,
    delete_timelapse,
    get_snapshot,
    get_snapshot_image,
    get_storage_summary,
    get_timelapse,
    get_timelapse_video,
    list_snapshots,
    list_timelapses,
)
from nodegarden.camera.ownership import purge_node_camera_media  # noqa: E402
from nodegarden.camera.retention import RetentionPruner  # noqa: E402
from nodegarden.camera.image_fetcher import ImageFetcher  # noqa: E402
from nodegarden.ingestion.runtime_status_handler import RuntimeStatusHandler  # noqa: E402
from nodegarden.lifecycle import generation_lineage, lineage_sql_filter  # noqa: E402
from nodegarden.onboarding.discovery_handler import DiscoveryHandler  # noqa: E402
from nodegarden.settings.api import get_media_storage  # noqa: E402
from test_camera_ingestion_pass2 import (  # noqa: E402
    NODE,
    camera_db,
    event,
    status_payload,
)

UTC = timezone.utc
BASE = datetime(2026, 8, 1, 9, 0, tzinfo=UTC)

HARDWARE = {
    "board_profile_id": "bp_esp32cam",
    "chip_model": "ESP32",
    "camera_module": True,
    "psram_size": 4 * 1024 * 1024,
    "ip": "192.168.8.10",
}


# ── Lifecycle events ───────────────────────────────────────────

def _announce(db, ws=None):
    DiscoveryHandler(db, ws)._process(
        f"nodegarden/unprovisioned/{NODE}/hardware_info",
        json.dumps(HARDWARE).encode(),
    )


def _current_generation(db) -> str:
    return db.get_connection().execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (NODE,)
    ).fetchone()[0]


def reinstall(camera_db) -> str:
    """The node comes back erased: same logical node, new generation."""
    _announce(camera_db.db)
    conn = camera_db.db.get_connection()
    generation = _current_generation(camera_db.db)
    continuity = conn.execute(
        "SELECT continuity FROM node_lifecycle_history WHERE generation_id=?",
        (generation,),
    ).fetchone()[0]
    assert continuity == "reinstall", (
        "this fixture must exercise the repair path, not reassociation")
    # A repaired node is provisioned again by its recovery; the tests below
    # care about media, so put it back into a state a person would see.
    conn.execute(
        "UPDATE nodes SET name='Camera', garden_id='g1', "
        "provisioning_state='provisioned' WHERE node_id=?", (NODE,))
    return generation


def reassociate(camera_db, *, through_delete=True) -> str:
    """The board is deliberately repurposed: a DIFFERENT logical node.

    Reassociation is only reachable through a removed registration — the
    discovery handler takes this branch when removed_at is set, and the
    recovery branch otherwise. So the production route runs Delete Node first,
    which by Decision D has already destroyed that node's media.

    `through_delete=False` ends the registration WITHOUT the product deletion,
    which is not a route a person can take today but is exactly the state a
    database upgraded from the previous contract is in: a removed node whose
    media was retained. It isolates the question this boundary must answer on
    its own — does reassociation itself inherit or destroy anything.
    """
    if through_delete:
        delete_node(NODE, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())),
                    camera_db.db)
    else:
        # Mirror exactly what ending a registration leaves behind, minus the
        # media purge: active per-generation state is gone, the row is not.
        with camera_db.db.transaction() as tx:
            tx.execute(
                "UPDATE nodes SET removed_at=?, name=NULL, garden_id=NULL, "
                "provisioning_state='discovered' WHERE node_id=?",
                ("2026-08-18T13:00:00Z", NODE),
            )
            tx.execute("DELETE FROM node_runtime_state WHERE node_id=?", (NODE,))
            tx.execute("DELETE FROM node_config_state WHERE node_id=?", (NODE,))
    _announce(camera_db.db)
    generation = _current_generation(camera_db.db)
    continuity = camera_db.db.get_connection().execute(
        "SELECT continuity FROM node_lifecycle_history WHERE generation_id=?",
        (generation,),
    ).fetchone()[0]
    assert continuity == "reassociation"
    return generation


# ── Media seeding ──────────────────────────────────────────────

def _media_dir(camera_db) -> Path:
    directory = camera_db.tmp_path / "media"
    directory.mkdir(exist_ok=True)
    return directory


def seed_snapshot(
    camera_db, generation, snapshot_id, *, minute=0, node_id=NODE,
    fetch_status="stored", trigger="scheduled",
):
    """One stored frame, on disk and in the table, owned by `generation`."""
    captured = (BASE + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = synthetic_jpeg(snapshot_id)
    path = _media_dir(camera_db) / f"{snapshot_id}.jpg"
    conn = camera_db.db.get_connection()
    if fetch_status == "stored":
        path.write_bytes(data)
        conn.execute(
            """INSERT INTO camera_snapshots (
                snapshot_id,node_id,trigger_type,fetch_status,file_path,file_size,
                resolution,mime_type,sha256,captured_at,stored_at,created_at,
                generation_id,capture_id
            ) VALUES (?,?,?,'stored',?,?,'svga','image/jpeg','test',?,?,?,?,?)""",
            (snapshot_id, node_id, trigger, str(path), len(data),
             captured, captured, captured, generation, f"cap:{snapshot_id}"),
        )
    else:
        conn.execute(
            """INSERT INTO camera_snapshots (
                snapshot_id,node_id,trigger_type,fetch_status,captured_at,
                created_at,generation_id,capture_id
            ) VALUES (?,?,?,?,?,?,?,?)""",
            (snapshot_id, node_id, trigger, fetch_status, captured, captured,
             generation, f"cap:{snapshot_id}"),
        )
    return SimpleNamespace(
        snapshot_id=snapshot_id, path=path, captured_at=captured,
        size=len(data) if fetch_status == "stored" else 0,
    )


def seed_timelapse(camera_db, generation, tl_id, *, node_id=NODE, minute=0):
    """One completed clip, on disk and in the table, owned by `generation`."""
    created = (BASE + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = _media_dir(camera_db) / f"{tl_id}.mp4"
    data = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
    path.write_bytes(data)
    camera_db.db.get_connection().execute(
        """INSERT INTO timelapse_assets (
            timelapse_id,node_id,time_range_start,time_range_end,file_path,
            file_size,render_status,snapshot_count,created_at,updated_at,
            generation_id
        ) VALUES (?,?,?,?,?,?,'completed',2,?,?,?)""",
        (tl_id, node_id, BASE.strftime("%Y-%m-%dT%H:%M:%SZ"),
         (BASE + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ"),
         str(path), len(data), created, created, generation),
    )
    return SimpleNamespace(timelapse_id=tl_id, path=path, size=len(data))


@pytest.fixture
def reinstalled(camera_db):
    """G1 with media, then a reinstall into G2. The core scenario.

    G1: two snapshots and one completed timelapse.
    G2: one snapshot, written after the repair.
    """
    g1 = camera_db.generation
    g1_snaps = [
        seed_snapshot(camera_db, g1, "snap_g1_a", minute=0),
        seed_snapshot(camera_db, g1, "snap_g1_b", minute=10),
    ]
    g1_tl = seed_timelapse(camera_db, g1, "tl_g1", minute=20)

    g2 = reinstall(camera_db)
    g2_snap = seed_snapshot(camera_db, g2, "snap_g2_a", minute=30)

    return SimpleNamespace(
        camera_db=camera_db, db=camera_db.db, g1=g1, g2=g2,
        g1_snaps=g1_snaps, g1_tl=g1_tl, g2_snap=g2_snap,
    )


# These endpoints are called as plain functions, so their Query()/Depends()
# defaults are sentinels rather than values. Passing every argument keeps the
# tests exercising the real production callables instead of a re-implementation.

def snapshots_of(db, node_id=NODE, *, limit=50, fetch_status=None, start=None,
                 end=None, trigger_type=None, before=None):
    return list_snapshots(
        node_id, start=start, end=end, fetch_status=fetch_status,
        trigger_type=trigger_type, limit=limit,
        before_captured_at=before[0] if before else None,
        before_snapshot_id=before[1] if before else None,
        db=db,
    )


def timelapses_of(db, node_id=NODE, *, render_status=None):
    return list_timelapses(node_id, render_status=render_status, db=db)


def _renderer():
    class Renderer:
        def __init__(self):
            self.started = []

        def start_render(self, tl_id, node_id, start, end, generation_id=None):
            self.started.append((tl_id, node_id, start, end, generation_id))

    return Renderer()


def _range(start_minute, end_minute):
    return TimelapseRequest(
        start=BASE + timedelta(minutes=start_minute),
        end=BASE + timedelta(minutes=end_minute),
    )


# ═══════════════════════════════════════════════════════════════
#  §23 — the reinstall lineage
# ═══════════════════════════════════════════════════════════════

def test_1_reinstall_keeps_one_logical_node(reinstalled):
    active = reinstalled.db.get_connection().execute(
        "SELECT COUNT(*) FROM nodes WHERE removed_at IS NULL").fetchone()[0]
    assert active == 1, "a repair does not create a second node"


def test_2_lineage_contains_both_generations(reinstalled):
    conn = reinstalled.db.get_connection()
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    assert generation_lineage(conn, node) == (reinstalled.g1, reinstalled.g2)

    clause, params = lineage_sql_filter(conn, node)
    assert clause == "generation_id IN (?, ?)", "parameterized, never spliced"
    assert params == [reinstalled.g1, reinstalled.g2]


def test_3_and_12_pre_reinstall_snapshots_stay_listed_in_order(reinstalled):
    result = snapshots_of(reinstalled.db)
    ids = [item["snapshot_id"] for item in result["items"]]
    assert ids == ["snap_g2_a", "snap_g1_b", "snap_g1_a"], (
        "both generations list together, newest capture first")
    assert result["has_more"] is False


def test_4_pre_reinstall_snapshot_detail_still_resolves(reinstalled):
    detail = get_snapshot(NODE, "snap_g1_a", db=reinstalled.db)
    assert detail["snapshot_id"] == "snap_g1_a"
    assert detail["before_last_reinstall"] is True


def test_5_pre_reinstall_snapshot_image_still_serves(reinstalled):
    response = get_snapshot_image(NODE, "snap_g1_a", db=reinstalled.db)
    assert response.status_code == 200
    assert response.path == str(reinstalled.g1_snaps[0].path)


def test_6_pre_reinstall_timelapse_stays_listed(reinstalled):
    items = timelapses_of(reinstalled.db)["items"]
    assert [item["timelapse_id"] for item in items] == ["tl_g1"]
    assert get_timelapse(NODE, "tl_g1", db=reinstalled.db)["render_status"] \
        == "completed"


def test_7_pre_reinstall_timelapse_video_still_serves(reinstalled):
    response = get_timelapse_video(NODE, "tl_g1", db=reinstalled.db)
    assert response.status_code == 200
    assert response.path == str(reinstalled.g1_tl.path)


def test_8_pre_reinstall_snapshot_is_deletable(reinstalled):
    delete_snapshot(NODE, "snap_g1_a", db=reinstalled.db)
    assert not reinstalled.g1_snaps[0].path.exists()
    assert reinstalled.db.get_connection().execute(
        "SELECT fetch_status FROM camera_snapshots WHERE snapshot_id='snap_g1_a'"
    ).fetchone()[0] == "pruned", "a historical frame deletes like any other"

    delete_timelapse(NODE, "tl_g1", db=reinstalled.db, renderer=_renderer())
    assert not reinstalled.g1_tl.path.exists()
    assert timelapses_of(reinstalled.db)["items"] == []


def test_9_and_10_node_and_hub_storage_agree_on_membership(reinstalled):
    summary = get_storage_summary(NODE, db=reinstalled.db)
    expected_snap_bytes = sum(s.size for s in reinstalled.g1_snaps) \
        + reinstalled.g2_snap.size

    assert summary["snapshot_count"] == 3, "both generations count"
    assert summary["snapshot_storage_bytes"] == expected_snap_bytes
    assert summary["timelapse_count"] == 1
    assert summary["timelapse_storage_bytes"] == reinstalled.g1_tl.size

    hub = get_media_storage(db=reinstalled.db)
    assert hub["snapshot_count"] == summary["snapshot_count"]
    assert hub["snapshot_storage_bytes"] == summary["snapshot_storage_bytes"]
    assert hub["timelapse_storage_bytes"] == summary["timelapse_storage_bytes"]
    assert hub["total_media_bytes"] == summary["total_storage_bytes"], (
        "one node's reachable media is the hub's whole media")


def test_11_new_generation_writes_normally(reinstalled):
    """G2 ingestion is unaffected by the widened read."""
    detail = get_snapshot(NODE, "snap_g2_a", db=reinstalled.db)
    assert detail["before_last_reinstall"] is False
    row = reinstalled.db.get_connection().execute(
        "SELECT generation_id FROM camera_snapshots WHERE snapshot_id=?",
        ("snap_g2_a",)).fetchone()[0]
    assert row == reinstalled.g2, "provenance is never rewritten"


def test_13_and_14_latest_snapshot_is_history_not_a_false_first_frame(camera_db):
    """G2 has no frame yet, so the newest retained one is G1's — and says so.

    The false state this replaces is `waiting_first_frame`, which would have
    claimed a node with 90 days of pictures had never taken one.
    """
    g1 = camera_db.generation
    historical = seed_snapshot(camera_db, g1, "snap_old", minute=0)
    reinstall(camera_db)

    items = snapshots_of(camera_db.db, limit=1)["items"]
    assert items, "a reinstalled node with retained media is not frameless"
    assert items[0]["snapshot_id"] == historical.snapshot_id
    assert items[0]["fetch_status"] == "stored"
    assert items[0]["before_last_reinstall"] is True, (
        "the retained image is qualified, never passed off as current")

    stored = snapshots_of(camera_db.db, fetch_status="stored", limit=1)
    assert stored["items"][0]["snapshot_id"] == historical.snapshot_id


def test_14b_a_node_with_no_media_anywhere_is_still_frameless(camera_db):
    reinstall(camera_db)
    assert snapshots_of(camera_db.db)["items"] == [], (
        "waiting_first_frame stays correct when nothing was ever captured")


def test_15_timelapse_may_span_the_reinstall(reinstalled):
    """The approved cross-generation render: G1 frames + G2 frames, one clip."""
    renderer = _renderer()
    created = create_timelapse(
        NODE, _range(-1, 40), db=reinstalled.db, renderer=renderer)

    assert created["snapshot_count"] == 3, (
        "a repair mid-grow must not truncate the clip")
    leased = reinstalled.db.get_connection().execute(
        """SELECT s.snapshot_id, s.generation_id
             FROM timelapse_snapshot_leases l
             JOIN camera_snapshots s ON s.snapshot_id=l.snapshot_id
            WHERE l.timelapse_id=? ORDER BY l.ordinal""",
        (created["timelapse_id"],)).fetchall()
    assert [row[0] for row in leased] == ["snap_g1_a", "snap_g1_b", "snap_g2_a"], (
        "sources stay in capture-time order across the boundary")
    assert {row[1] for row in leased} == {reinstalled.g1, reinstalled.g2}

    # The render itself belongs to the CURRENT generation, not to its sources.
    owner = reinstalled.db.get_connection().execute(
        "SELECT generation_id FROM timelapse_assets WHERE timelapse_id=?",
        (created["timelapse_id"],)).fetchone()[0]
    assert owner == reinstalled.g2
    assert renderer.started[0][4] == reinstalled.g2


def test_16_a_g1_only_range_still_renders_after_the_reinstall(reinstalled):
    """The case that used to fail closed: valid history, nothing from G2."""
    renderer = _renderer()
    created = create_timelapse(
        NODE, _range(-1, 15), db=reinstalled.db, renderer=renderer)
    assert created["snapshot_count"] == 2, (
        "two retained G1 frames meet the minimum without any G2 frame")


def test_17_render_finalization_stays_current_generation_safe(reinstalled):
    """Admission may look back; finalization may not."""
    from nodegarden.camera.timelapse import TimelapseRenderer

    renderer = TimelapseRenderer(reinstalled.db, str(_media_dir(reinstalled.camera_db)))
    created = create_timelapse(
        NODE, _range(-1, 40), db=reinstalled.db, renderer=_renderer())

    # The generation moves on underneath the job, exactly as a second repair
    # during a long render would.
    g3 = reinstall(reinstalled.camera_db)
    assert g3 != reinstalled.g2

    renderer._render(created["timelapse_id"], NODE, "", "", reinstalled.g2)

    row = reinstalled.db.get_connection().execute(
        "SELECT render_status, failure_code FROM timelapse_assets "
        "WHERE timelapse_id=?", (created["timelapse_id"],)).fetchone()
    assert row["render_status"] == "failed", (
        "a render admitted by a generation that no longer exists must not "
        "publish an asset")
    assert row["failure_code"] == "storage_failed"


def test_18_reinstall_itself_deletes_nothing(camera_db):
    g1 = camera_db.generation
    snap = seed_snapshot(camera_db, g1, "snap_keep", minute=0)
    tl = seed_timelapse(camera_db, g1, "tl_keep", minute=5)
    before = get_media_storage(db=camera_db.db)

    reinstall(camera_db)

    assert snap.path.exists() and tl.path.exists()
    after = get_media_storage(db=camera_db.db)
    assert after["total_media_bytes"] == before["total_media_bytes"]
    assert after["snapshot_count"] == before["snapshot_count"]


def test_19_reinstall_does_not_move_retention_deadlines(camera_db):
    """A repair is not a reason to keep or drop a frame a day differently."""
    g1 = camera_db.generation
    old = seed_snapshot(camera_db, g1, "snap_ancient", minute=0)
    conn = camera_db.db.get_connection()
    conn.execute(
        "UPDATE camera_snapshots SET captured_at=?, retention_until=? "
        "WHERE snapshot_id=?",
        ("2020-01-01T00:00:00Z", "2020-04-01T00:00:00Z", "snap_ancient"))
    deadline_before = conn.execute(
        "SELECT captured_at, retention_until FROM camera_snapshots "
        "WHERE snapshot_id=?", ("snap_ancient",)).fetchone()

    reinstall(camera_db)

    deadline_after = conn.execute(
        "SELECT captured_at, retention_until FROM camera_snapshots "
        "WHERE snapshot_id=?", ("snap_ancient",)).fetchone()
    assert tuple(deadline_after) == tuple(deadline_before), (
        "retention is keyed on capture time, which a reinstall does not touch")

    # And retention still sees it: generation-blind is correct here.
    pruned = RetentionPruner(camera_db.db).prune_once()
    assert pruned["snapshots"] == 1
    assert not old.path.exists()


# ═══════════════════════════════════════════════════════════════
#  §25 — reassociation is a hard boundary
# ═══════════════════════════════════════════════════════════════

@pytest.fixture
def reassociated(camera_db):
    """Logical node A with RETAINED media, then the board becomes node B.

    The registration is ended without the product deletion, so node A's media
    is still on disk when node B appears. That makes the ownership boundary
    itself testable rather than being masked by Decision D having already
    removed everything.
    """
    a_gen = camera_db.generation
    a_snaps = [
        seed_snapshot(camera_db, a_gen, "snap_a1", minute=0),
        seed_snapshot(camera_db, a_gen, "snap_a2", minute=5),
    ]
    a_tl = seed_timelapse(camera_db, a_gen, "tl_a", minute=10)

    b_gen = reassociate(camera_db, through_delete=False)
    camera_db.db.get_connection().execute(
        "UPDATE nodes SET name='New Node', garden_id='g1', "
        "provisioning_state='provisioned' WHERE node_id=?", (NODE,))
    return SimpleNamespace(
        camera_db=camera_db, db=camera_db.db, a_gen=a_gen, b_gen=b_gen,
        a_snaps=a_snaps, a_tl=a_tl,
    )


def test_reassociation_lineage_excludes_the_previous_logical_node(reassociated):
    conn = reassociated.db.get_connection()
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    assert generation_lineage(conn, node) == (reassociated.b_gen,), (
        "a repurposed board inherits nothing")


def test_reassociation_hides_previous_media_from_every_read(reassociated):
    assert snapshots_of(reassociated.db)["items"] == []
    assert timelapses_of(reassociated.db)["items"] == []

    for snapshot_id in ("snap_a1", "snap_a2"):
        with pytest.raises(HTTPException) as detail:
            get_snapshot(NODE, snapshot_id, db=reassociated.db)
        assert detail.value.status_code == 404
        with pytest.raises(HTTPException) as image:
            get_snapshot_image(NODE, snapshot_id, db=reassociated.db)
        assert image.value.status_code == 404

    with pytest.raises(HTTPException) as clip:
        get_timelapse(NODE, "tl_a", db=reassociated.db)
    assert clip.value.status_code == 404
    with pytest.raises(HTTPException) as video:
        get_timelapse_video(NODE, "tl_a", db=reassociated.db)
    assert video.value.status_code == 404


def test_reassociation_blocks_previous_media_from_timelapse_admission(reassociated):
    with pytest.raises(HTTPException) as error:
        create_timelapse(NODE, _range(-1, 30), db=reassociated.db,
                         renderer=_renderer())
    assert error.value.status_code == 409
    assert error.value.detail["error"] == "not_enough_frames", (
        "the previous logical node's frames are not sources for this one")


def test_reassociation_excludes_previous_media_from_node_storage(reassociated):
    summary = get_storage_summary(NODE, db=reassociated.db)
    assert summary["snapshot_count"] == 0
    assert summary["total_storage_bytes"] == 0


def test_reassociation_neither_deletes_nor_transfers_previous_media(reassociated):
    """Ownership stays explicit: the bytes are real, and still node A's."""
    assert all(snap.path.exists() for snap in reassociated.a_snaps)
    assert reassociated.a_tl.path.exists()

    hub = get_media_storage(db=reassociated.db)
    retained = sum(s.size for s in reassociated.a_snaps) + reassociated.a_tl.size
    assert hub["total_media_bytes"] == retained, (
        "hub-wide accounting stays truthful about bytes really on disk")

    owners = {
        row[0] for row in reassociated.db.get_connection().execute(
            "SELECT DISTINCT generation_id FROM camera_snapshots")
    }
    assert owners == {reassociated.a_gen}, (
        "no row was silently re-parented to the new logical node")


# ═══════════════════════════════════════════════════════════════
#  §26 — Delete Node destroys that node's Camera media
# ═══════════════════════════════════════════════════════════════

def test_delete_node_removes_camera_media_across_every_generation(camera_db):
    g1 = camera_db.generation
    g1_snaps = [
        seed_snapshot(camera_db, g1, "snap_d1", minute=0),
        seed_snapshot(camera_db, g1, "snap_d2", minute=5),
    ]
    g1_tl = seed_timelapse(camera_db, g1, "tl_d1", minute=8)
    g2 = reinstall(camera_db)
    g2_snap = seed_snapshot(camera_db, g2, "snap_d3", minute=10)
    g2_tl = seed_timelapse(camera_db, g2, "tl_d2", minute=12)

    # A live lease, to prove leases are cleaned rather than blocking the delete.
    camera_db.db.get_connection().execute(
        "INSERT INTO timelapse_snapshot_leases VALUES (?,?,0)",
        ("tl_d2", "snap_d3"))

    before = get_media_storage(db=camera_db.db)["total_media_bytes"]
    owned = sum(s.size for s in g1_snaps) + g2_snap.size + g1_tl.size + g2_tl.size
    assert before == owned

    delete_node(NODE, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())),
                camera_db.db)

    conn = camera_db.db.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM camera_snapshots").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM timelapse_assets").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM timelapse_snapshot_leases").fetchone()[0] == 0
    for media in (*g1_snaps, g2_snap, g1_tl, g2_tl):
        assert not media.path.exists(), f"{media} leaked a file"

    after = get_media_storage(db=camera_db.db)["total_media_bytes"]
    assert after == 0
    assert before - after == owned, "storage drops by exactly what was owned"


def test_delete_node_leaves_other_nodes_media_alone(camera_db):
    """The blast radius is one logical node."""
    conn = camera_db.db.get_connection()
    now = "2026-08-18T12:00:00Z"
    conn.execute(
        """INSERT INTO nodes (node_id,name,garden_id,provisioning_state,
            discovered_at,created_at,updated_at)
           VALUES ('other','Other','g1','provisioned',?,?,?)""",
        (now, now, now))
    other_gen = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='other'"
    ).fetchone()[0]
    mine = seed_snapshot(camera_db, camera_db.generation, "snap_mine")
    theirs = seed_snapshot(camera_db, other_gen, "snap_theirs", node_id="other")

    delete_node(NODE, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())),
                camera_db.db)

    assert not mine.path.exists()
    assert theirs.path.exists(), "another node's media is untouched"
    assert conn.execute(
        "SELECT COUNT(*) FROM camera_snapshots WHERE node_id='other'"
    ).fetchone()[0] == 1


def test_delete_node_does_not_reach_past_a_reassociation_boundary(reassociated):
    """Deleting node B must not destroy the previous logical node's media."""
    delete_node(NODE, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())),
                reassociated.db)

    assert all(snap.path.exists() for snap in reassociated.a_snaps), (
        "the previous logical node's media is not node B's to delete")
    assert reassociated.a_tl.path.exists()
    assert reassociated.db.get_connection().execute(
        "SELECT COUNT(*) FROM camera_snapshots").fetchone()[0] == 2


def test_production_delete_then_reassociate_leaves_nothing_behind(camera_db):
    """The real route: a person deletes the node, then repurposes the board.

    Decision D has already removed the media by the time the reassociation
    branch runs, so node B starts genuinely empty and no orphaned bytes
    survive. Reassociation still deletes nothing itself — there is simply
    nothing left for it to delete.
    """
    a_gen = camera_db.generation
    a_snap = seed_snapshot(camera_db, a_gen, "snap_gone", minute=0)
    a_tl = seed_timelapse(camera_db, a_gen, "tl_gone", minute=5)

    b_gen = reassociate(camera_db)
    assert b_gen != a_gen

    assert not a_snap.path.exists() and not a_tl.path.exists(), (
        "the explicit deletion removed the media, before any reassociation")
    assert get_media_storage(db=camera_db.db)["total_media_bytes"] == 0, (
        "no retained bytes survive the production sequence")
    conn = camera_db.db.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM camera_snapshots").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM timelapse_assets").fetchone()[0] == 0


def test_delete_node_refuses_when_storage_will_not_release_a_file(camera_db):
    """An unremovable file keeps its row, its bytes and the node itself."""
    snap = seed_snapshot(camera_db, camera_db.generation, "snap_stuck")
    node = camera_db.db.get_connection().execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()

    real_unlink = os.unlink

    def refuse(path, *args, **kwargs):
        if str(path) == str(snap.path):
            raise PermissionError("read-only media volume")
        return real_unlink(path, *args, **kwargs)

    import nodegarden.camera.ownership as ownership
    original = ownership.os.unlink
    ownership.os.unlink = refuse
    try:
        with pytest.raises(Exception) as error:
            purge_node_camera_media(camera_db.db, NODE, node)
        assert "could not be removed" in str(error.value)
    finally:
        ownership.os.unlink = original

    assert snap.path.exists(), "the file is still there, so its row must be too"
    assert camera_db.db.get_connection().execute(
        "SELECT COUNT(*) FROM camera_snapshots").fetchone()[0] == 1
    assert get_media_storage(db=camera_db.db)["total_media_bytes"] == snap.size, (
        "bytes still on disk are never understated")


def test_delete_node_via_api_reports_storage_failure_and_keeps_the_node(camera_db):
    snap = seed_snapshot(camera_db, camera_db.generation, "snap_stuck2")
    real_unlink = os.unlink

    def refuse(path, *args, **kwargs):
        if str(path) == str(snap.path):
            raise PermissionError("read-only media volume")
        return real_unlink(path, *args, **kwargs)

    import nodegarden.camera.ownership as ownership
    original = ownership.os.unlink
    ownership.os.unlink = refuse
    try:
        with pytest.raises(HTTPException) as error:
            delete_node(
                NODE,
                SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())),
                camera_db.db,
            )
    finally:
        ownership.os.unlink = original

    assert error.value.status_code == 500
    assert error.value.detail["error"] == "storage_failed"
    assert camera_db.db.get_connection().execute(
        "SELECT 1 FROM nodes WHERE node_id=? AND removed_at IS NULL", (NODE,)
    ).fetchone() is not None, "a half-deleted node is worse than none"


# ═══════════════════════════════════════════════════════════════
#  §27 — the storage accounting invariant
# ═══════════════════════════════════════════════════════════════

def _reachable_snapshot_ids(db, node_id=NODE):
    return {
        item["snapshot_id"]
        for item in snapshots_of(db, node_id, limit=200)["items"]
    }


def assert_invariant(db, node_id=NODE):
    """Every retained byte an active node owns is reachable AND accounted.

    The failure this guards against is silent retained bytes: media that
    occupies disk, appears in no product surface, and is eventually pruned
    without anyone ever having been able to see or delete it.
    """
    conn = db.get_connection()
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=? AND removed_at IS NULL",
        (node_id,)).fetchone()
    clause, params = lineage_sql_filter(conn, node)
    owned = conn.execute(
        f"SELECT snapshot_id, file_size, file_path FROM camera_snapshots "
        f"WHERE node_id=? AND fetch_status='stored' AND {clause}",
        [node_id, *params]).fetchall()

    reachable = _reachable_snapshot_ids(db, node_id)
    summary = get_storage_summary(node_id, db=db)

    for row in owned:
        assert row["snapshot_id"] in reachable, (
            f"{row['snapshot_id']} occupies disk but no list can show it")
        assert os.path.exists(row["file_path"])
        get_snapshot(node_id, row["snapshot_id"], db=db)
        get_snapshot_image(node_id, row["snapshot_id"], db=db)

    assert summary["snapshot_count"] == len(owned)
    assert summary["snapshot_storage_bytes"] == sum(r["file_size"] for r in owned)
    return summary


def test_accounting_invariant_holds_across_the_whole_lifecycle(camera_db):
    g1 = camera_db.generation
    seed_snapshot(camera_db, g1, "inv_1", minute=0)
    seed_snapshot(camera_db, g1, "inv_2", minute=5)
    assert_invariant(camera_db.db)

    # A repair must not hide a single byte.
    g2 = reinstall(camera_db)
    seed_snapshot(camera_db, g2, "inv_3", minute=10)
    summary = assert_invariant(camera_db.db)
    assert summary["snapshot_count"] == 3

    hub = get_media_storage(db=camera_db.db)
    assert hub["snapshot_storage_bytes"] == summary["snapshot_storage_bytes"], (
        "for a single active node, hub-wide and per-node membership are equal")


def test_accounting_stays_truthful_after_reassociation(reassociated):
    """The one place the two totals legitimately differ, stated explicitly."""
    summary = assert_invariant(reassociated.db)
    assert summary["total_storage_bytes"] == 0, (
        "node B owns nothing, and claims nothing")

    hub = get_media_storage(db=reassociated.db)
    retained = sum(s.size for s in reassociated.a_snaps) + reassociated.a_tl.size
    assert hub["total_media_bytes"] == retained, (
        "the previous logical node's bytes are real and stay counted hub-wide")

    orphaned = hub["total_media_bytes"] - summary["total_storage_bytes"]
    assert orphaned == retained, (
        "the difference is exactly the previous logical node's media — a "
        "documented lifecycle, not an accounting leak")


def test_multi_node_accounting_does_not_cross_nodes(camera_db):
    conn = camera_db.db.get_connection()
    now = "2026-08-18T12:00:00Z"
    conn.execute(
        """INSERT INTO nodes (node_id,name,garden_id,provisioning_state,
            discovered_at,created_at,updated_at)
           VALUES ('other','Other','g1','provisioned',?,?,?)""",
        (now, now, now))
    other_gen = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='other'"
    ).fetchone()[0]

    mine = seed_snapshot(camera_db, camera_db.generation, "acc_mine")
    theirs = seed_snapshot(camera_db, other_gen, "acc_theirs", node_id="other")

    assert get_storage_summary(NODE, db=camera_db.db)["snapshot_storage_bytes"] \
        == mine.size
    assert get_storage_summary("other", db=camera_db.db)["snapshot_storage_bytes"] \
        == theirs.size
    assert get_media_storage(db=camera_db.db)["snapshot_storage_bytes"] \
        == mine.size + theirs.size, "the hub total is the sum of its nodes"


# ═══════════════════════════════════════════════════════════════
#  §24 — stale-write fencing is UNCHANGED
# ═══════════════════════════════════════════════════════════════

def test_stale_g1_runtime_status_cannot_touch_g2(reinstalled):
    """The read widened; runtime truth did not."""
    conn = reinstalled.db.get_connection()
    RuntimeStatusHandler(reinstalled.db)._process(
        f"nodegarden/{NODE}/runtime_status",
        json.dumps(status_payload(reinstalled.g1, ip="10.9.9.9")).encode(),
    )
    row = conn.execute(
        "SELECT ip, generation_id FROM node_runtime_state WHERE node_id=?",
        (NODE,)).fetchone()
    assert row["ip"] != "10.9.9.9", (
        "a pre-reinstall status must never become current runtime truth")
    assert row["generation_id"] == reinstalled.g2


def test_stale_g1_camera_event_creates_nothing_and_makes_no_http_contact(reinstalled):
    """The strongest stale-write assertion: no row, no file, no socket."""
    contacted = []

    class NoContactFetcher(ImageFetcher):
        def _fetch_once(self, *args, **kwargs):  # pragma: no cover - must not run
            contacted.append(args)
            raise AssertionError("a stale generation must not be fetched from")

    from nodegarden.camera.notification_handler import CameraNotificationHandler

    fetcher = NoContactFetcher(
        reinstalled.db, None, str(_media_dir(reinstalled.camera_db))
    )
    handler = CameraNotificationHandler(reinstalled.db, fetcher)

    before = reinstalled.db.get_connection().execute(
        "SELECT COUNT(*) FROM camera_snapshots").fetchone()[0]
    handler._process(
        f"nodegarden/{NODE}/camera",
        json.dumps(event(reinstalled.g1, capture_id="stale:1")).encode(),
    )
    after = reinstalled.db.get_connection().execute(
        "SELECT COUNT(*) FROM camera_snapshots").fetchone()[0]

    assert after == before, "a stale event created evidence"
    assert contacted == [], "a stale event caused an HTTP fetch"
    assert reinstalled.db.get_connection().execute(
        "SELECT COUNT(*) FROM camera_snapshots WHERE capture_id='stale:1'"
    ).fetchone()[0] == 0


def test_old_runtime_ip_never_becomes_fetch_authority_under_g2(reinstalled):
    """The fetch address is looked up per generation, so G1's is unusable.

    Runtime state is replaced by the recovery, so there is no row under G1 to
    resolve. A fetch attempting to use the pre-reinstall address therefore
    fails closed rather than reaching whatever now answers on that IP.
    """
    from nodegarden.camera.image_fetcher import FetchFailure

    conn = reinstalled.db.get_connection()
    assert conn.execute(
        "SELECT COUNT(*) FROM node_runtime_state WHERE node_id=? AND generation_id=?",
        (NODE, reinstalled.g1),
    ).fetchone()[0] == 0, "the pre-reinstall runtime row is not current truth"

    fetcher = ImageFetcher(
        reinstalled.db, None, str(_media_dir(reinstalled.camera_db)))
    with pytest.raises(FetchFailure) as error:
        fetcher._fetch_once(conn, NODE, reinstalled.g1, "cap:1", "/tmp/never")
    assert error.value.category == "runtime_ip_unavailable"


def test_capture_identity_stays_scoped_to_its_generation(reinstalled):
    """(node_id, generation_id, capture_id) — unchanged by the widened read."""
    conn = reinstalled.db.get_connection()
    index = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND name='idx_camera_snapshots_capture_identity'")
    }
    assert index, "the capture identity index must still exist"

    # The same capture_id in two generations is two different captures.
    seed_snapshot(reinstalled.camera_db, reinstalled.g1, "dup_g1", minute=50)
    conn.execute(
        "UPDATE camera_snapshots SET capture_id='shared:1' "
        "WHERE snapshot_id='dup_g1'")
    seed_snapshot(reinstalled.camera_db, reinstalled.g2, "dup_g2", minute=51)
    conn.execute(
        "UPDATE camera_snapshots SET capture_id='shared:1' "
        "WHERE snapshot_id='dup_g2'")
    assert conn.execute(
        "SELECT COUNT(*) FROM camera_snapshots WHERE capture_id='shared:1'"
    ).fetchone()[0] == 2, "identity is per generation, not per node"


def test_stale_g1_manual_capture_command_is_not_executed_under_g2(reinstalled):
    """Command correlation stays pinned; only reads follow the lineage."""
    from nodegarden.commands.service import create_command

    conn = reinstalled.db.get_connection()
    with reinstalled.db.transaction() as tx:
        row = create_command(tx, NODE, "camera_capture")
    assert row["generation_id"] == reinstalled.g2, (
        "a new command belongs to the generation that is actually running")

    stale = conn.execute(
        "SELECT COUNT(*) FROM node_commands WHERE generation_id=? "
        "AND delivery_status IN ('pending','sent')", (reinstalled.g1,)
    ).fetchone()[0]
    assert stale == 0, "pre-reinstall commands do not survive as deliverable"

