"""Wired Camera Pass 4 manual-command and Timelapse qualification."""

from __future__ import annotations

import json
import hashlib
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "tools" / "nodesim"))

from nodesim.camera_fixture import CameraFixture, synthetic_jpeg  # noqa: E402

from nodegarden.camera.api import (  # noqa: E402
    TimelapseRequest,
    create_timelapse,
    delete_snapshot,
)
from nodegarden.camera.retention import RetentionPruner  # noqa: E402
from nodegarden.camera.timelapse import TimelapseFailure, TimelapseRenderer  # noqa: E402
from nodegarden.camera.event import normalize_camera_event  # noqa: E402
from nodegarden.camera.image_fetcher import ImageFetcher  # noqa: E402
from nodegarden.commands.ack_handler import AckHandler  # noqa: E402
from nodegarden.ingestion.runtime_status_handler import RuntimeStatusHandler  # noqa: E402
from nodegarden.onboarding.discovery_handler import DiscoveryHandler  # noqa: E402
from nodegarden.startup import run_startup_reconciliation  # noqa: E402
from test_camera_ingestion_pass2 import (  # noqa: E402
    NODE,
    accept_status,
    camera_db,
    event,
    request_manual_snapshot,
    status_payload,
)


UTC = timezone.utc


def _add_corpus(camera_db, count: int, *, same_second: bool = False):
    conn = camera_db.db.get_connection()
    base = datetime(2026, 1, 1, tzinfo=UTC)
    directory = camera_db.tmp_path / f"corpus-{count}"
    directory.mkdir(exist_ok=True)
    facts = []
    # Reverse insertion and filename order deliberately. Canonical time + ID,
    # never filesystem or insertion order, must define the render.
    for index in reversed(range(count)):
        snapshot_id = f"snap_{index:06d}"
        capture_id = f"0badf00d:{index + 1}"
        captured = base + timedelta(seconds=index // 2 if same_second else index)
        path = directory / f"frame-{count - index:06d}.jpg"
        data = synthetic_jpeg(capture_id)
        path.write_bytes(data)
        stamp = captured.strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            """
            INSERT INTO camera_snapshots (
                snapshot_id,node_id,trigger_type,fetch_status,file_path,file_size,
                resolution,mime_type,sha256,captured_at,stored_at,created_at,
                generation_id,capture_id
            ) VALUES (?,?,?,'stored',?,?,'svga','image/jpeg','test',?,?,?,?,?)
            """,
            (
                snapshot_id, NODE, "manual" if index % 2 else "scheduled",
                str(path), len(data), stamp, stamp, stamp,
                camera_db.generation, capture_id,
            ),
        )
        facts.append((captured, snapshot_id, path))
    return SimpleNamespace(
        start=base - timedelta(seconds=1),
        end=base + timedelta(seconds=count + 1),
        expected=[item[1] for item in sorted(facts, key=lambda item: (item[0], item[1]))],
        paths=[item[2] for item in facts],
    )


class HoldingRenderer:
    def __init__(self):
        self.started = []

    def start_render(self, *args):
        self.started.append(args)


def _request(corpus):
    return TimelapseRequest(start=corpus.start, end=corpus.end)


def _wait_terminal(camera_db, timelapse_id: str, timeout: float = 120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = camera_db.db.get_connection().execute(
            "SELECT * FROM timelapse_assets WHERE timelapse_id=?",
            (timelapse_id,),
        ).fetchone()
        if row and row["render_status"] in ("completed", "failed"):
            return row
        time.sleep(0.02)
    raise TimeoutError(timelapse_id)


def test_manual_ack_captured_is_not_snapshot_saved(camera_db):
    accept_status(camera_db)
    command = request_manual_snapshot(NODE, db=camera_db.db)
    conn = camera_db.db.get_connection()
    conn.execute(
        "UPDATE node_commands SET delivery_status='sent',last_sent_at=?,"
        "delivery_attempts=1 WHERE command_id=?",
        ("2026-08-19T12:00:00Z", command["command_id"]),
    )
    assert AckHandler(camera_db.db)._handle_ack(
        NODE,
        "camera_capture",
        "captured",
        {
            "command_id": command["command_id"],
            "capture_id": "0badf00d:77",
            "node_generation": camera_db.generation,
        },
    )
    row = conn.execute(
        "SELECT * FROM node_commands WHERE command_id=?", (command["command_id"],)
    ).fetchone()
    assert row["delivery_status"] == "completed" and row["ack_status"] == "captured"
    assert json.loads(row["ack_payload_json"])["capture_id"] == "0badf00d:77"
    assert conn.execute("SELECT COUNT(*) FROM camera_snapshots").fetchone()[0] == 0


def test_manual_ack_requires_captured_status_and_capture_identity(camera_db):
    accept_status(camera_db)
    conn = camera_db.db.get_connection()
    handler = AckHandler(camera_db.db)

    for status, payload in (
        ("applied", {}),
        ("captured", {}),
        ("captured", {"capture_id": ""}),
    ):
        command = request_manual_snapshot(NODE, db=camera_db.db)
        conn.execute(
            "UPDATE node_commands SET delivery_status='sent',last_sent_at=?,"
            "delivery_attempts=1 WHERE command_id=?",
            ("2026-08-19T12:00:00Z", command["command_id"]),
        )
        assert not handler._handle_ack(
            NODE,
            "camera_capture",
            status,
            {"command_id": command["command_id"], **payload},
        )
        conn.execute(
            "UPDATE node_commands SET delivery_status='failed',"
            "failure_reason='test_cleanup',terminal_at=? WHERE command_id=?",
            ("2026-08-19T12:01:00Z", command["command_id"]),
        )


class LocalImageFetcher(ImageFetcher):
    fetches = 0

    def _fetch_once(self, conn, node_id, generation_id, capture_id, final_path):
        del conn, node_id, generation_id
        self.fetches += 1
        data = synthetic_jpeg(capture_id)
        Path(final_path).parent.mkdir(parents=True, exist_ok=True)
        partial = f"{final_path}.test.partial"
        Path(partial).write_bytes(data)
        return len(data), hashlib.sha256(data).hexdigest(), partial


def _camera_payload(camera_db, capture_id: str, trigger="scheduled"):
    return normalize_camera_event(
        {
            "node_generation": camera_db.generation,
            "capture_id": capture_id,
            "snapshot_resolution": "svga",
            "trigger_type": trigger,
            "ts": 1767225600,
        },
        datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_duplicate_event_storm_is_one_fetch_row_file_and_trigger(camera_db):
    accept_status(camera_db)
    fetcher = LocalImageFetcher(
        camera_db.db, None, str(camera_db.snapshots), retry_delays=(0.0,)
    )
    payload = _camera_payload(camera_db, "0badf00d:1", "manual")
    for _ in range(500):
        fetcher._fetch_and_store(NODE, payload, camera_db.generation)
    row = camera_db.db.get_connection().execute(
        "SELECT * FROM camera_snapshots"
    ).fetchone()
    assert fetcher.fetches == 1
    assert row["trigger_type"] == "manual" and row["fetch_status"] == "stored"
    assert len(list(camera_db.snapshots.rglob("*.jpg"))) == 1
    fetcher.shutdown()


def test_five_hundred_unique_snapshots_have_exact_storage_and_no_temp_leak(camera_db):
    accept_status(camera_db)
    fetcher = LocalImageFetcher(
        camera_db.db, None, str(camera_db.snapshots), retry_delays=(0.0,)
    )
    for index in range(500):
        fetcher._fetch_and_store(
            NODE,
            _camera_payload(camera_db, f"0badf00d:{index + 1}"),
            camera_db.generation,
        )
    conn = camera_db.db.get_connection()
    row = conn.execute(
        "SELECT COUNT(*) count, SUM(file_size) bytes FROM camera_snapshots "
        "WHERE fetch_status='stored'"
    ).fetchone()
    files = list(camera_db.snapshots.rglob("*.jpg"))
    assert row["count"] == fetcher.fetches == len(files) == 500
    assert row["bytes"] == sum(path.stat().st_size for path in files)
    assert not list(camera_db.snapshots.rglob("*.partial"))
    fetcher.shutdown()


def test_timelapse_admission_is_atomic_and_sources_are_canonically_ordered(camera_db):
    corpus = _add_corpus(camera_db, 10, same_second=True)
    renderer = HoldingRenderer()
    created = create_timelapse(NODE, _request(corpus), db=camera_db.db, renderer=renderer)
    leases = camera_db.db.get_connection().execute(
        "SELECT snapshot_id FROM timelapse_snapshot_leases "
        "WHERE timelapse_id=? ORDER BY ordinal",
        (created["timelapse_id"],),
    ).fetchall()
    assert [row["snapshot_id"] for row in leases] == corpus.expected
    with pytest.raises(Exception) as busy:
        create_timelapse(NODE, _request(corpus), db=camera_db.db, renderer=renderer)
    assert getattr(busy.value, "status_code", None) == 409
    assert busy.value.detail["error"] == "timelapse_busy"
    assert len(renderer.started) == 1


def test_retention_and_manual_delete_refuse_a_leased_source(camera_db):
    corpus = _add_corpus(camera_db, 10)
    renderer = HoldingRenderer()
    created = create_timelapse(NODE, _request(corpus), db=camera_db.db, renderer=renderer)
    conn = camera_db.db.get_connection()
    conn.execute(
        "UPDATE camera_snapshots SET captured_at='2000-01-01T00:00:00Z'"
    )
    assert RetentionPruner(camera_db.db).prune_once()["snapshots"] == 0
    with pytest.raises(Exception) as leased:
        delete_snapshot(NODE, corpus.expected[0], db=camera_db.db)
    assert getattr(leased.value, "status_code", None) == 409
    assert leased.value.detail["error"] == "snapshot_in_use"
    assert all(path.exists() for path in corpus.paths)

    conn.execute(
        "UPDATE timelapse_assets SET render_status='failed',failure_code='ffmpeg_failed' "
        "WHERE timelapse_id=?", (created["timelapse_id"],)
    )
    conn.execute(
        "DELETE FROM timelapse_snapshot_leases WHERE timelapse_id=?",
        (created["timelapse_id"],),
    )
    assert RetentionPruner(camera_db.db).prune_once()["snapshots"] == 10


@pytest.mark.parametrize("count", [10, 100, 500])
def test_synthetic_corpus_renders_valid_atomic_mp4(camera_db, count):
    corpus = _add_corpus(camera_db, count, same_second=True)
    conn = camera_db.db.get_connection()
    conn.execute(
        "UPDATE hub_settings SET value_json='\"640x480\"' "
        "WHERE setting_key='timelapse_resolution'"
    )
    conn.execute(
        "UPDATE hub_settings SET value_json='24' WHERE setting_key='timelapse_fps'"
    )
    renderer = TimelapseRenderer(
        camera_db.db, str(camera_db.tmp_path / "timelapses")
    )
    created = create_timelapse(NODE, _request(corpus), db=camera_db.db, renderer=renderer)
    row = _wait_terminal(camera_db, created["timelapse_id"])
    assert row["render_status"] == "completed", row["failure_code"]
    assert row["snapshot_count"] == count
    output = Path(row["file_path"])
    assert output.exists() and output.stat().st_size == row["file_size"]
    assert output.read_bytes()[4:8] == b"ftyp"
    assert not list(output.parent.glob("*.tmp"))
    assert conn.execute(
        "SELECT COUNT(*) FROM timelapse_snapshot_leases WHERE timelapse_id=?",
        (created["timelapse_id"],),
    ).fetchone()[0] == 0

    probe = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(output),
        ],
        check=True, capture_output=True, text=True, timeout=30,
    )
    duration = float(probe.stdout.strip())
    assert abs(duration - count / 24) < 0.6


def test_missing_and_invalid_leased_sources_fail_without_final_mp4(camera_db):
    for code, mutate in [
        ("source_missing", lambda path: path.unlink()),
        ("source_invalid", lambda path: path.write_bytes(b"<html>no</html>")),
    ]:
        corpus = _add_corpus(camera_db, 2)
        renderer = HoldingRenderer()
        created = create_timelapse(NODE, _request(corpus), db=camera_db.db, renderer=renderer)
        mutate(corpus.paths[0])
        actual = TimelapseRenderer(camera_db.db, str(camera_db.tmp_path / "tl-fail"))
        actual._render(
            created["timelapse_id"], NODE,
            created["time_range_start"], created["time_range_end"],
            camera_db.generation,
        )
        row = camera_db.db.get_connection().execute(
            "SELECT * FROM timelapse_assets WHERE timelapse_id=?",
            (created["timelapse_id"],),
        ).fetchone()
        assert row["render_status"] == "failed" and row["failure_code"] == code
        assert row["file_path"] is None and row["file_size"] is None
        # Make the next iteration's corpus identities legal again.
        camera_db.db.get_connection().execute("DELETE FROM camera_snapshots")


def test_startup_terminalizes_pending_and_releases_render_leases(camera_db):
    corpus = _add_corpus(camera_db, 10)
    renderer = HoldingRenderer()
    created = create_timelapse(NODE, _request(corpus), db=camera_db.db, renderer=renderer)
    run_startup_reconciliation(
        camera_db.db,
        str(camera_db.tmp_path / "snapshots"),
        str(camera_db.tmp_path / "timelapses"),
    )
    conn = camera_db.db.get_connection()
    row = conn.execute(
        "SELECT render_status,failure_code FROM timelapse_assets WHERE timelapse_id=?",
        (created["timelapse_id"],),
    ).fetchone()
    assert dict(row) == {"render_status": "failed", "failure_code": "hub_restarted"}
    assert conn.execute(
        "SELECT COUNT(*) FROM timelapse_snapshot_leases WHERE timelapse_id=?",
        (created["timelapse_id"],),
    ).fetchone()[0] == 0


def test_timeout_terminates_then_kills_and_reaps_ffmpeg(tmp_path):
    class StuckProcess:
        returncode = None

        def __init__(self):
            self.terminated = self.killed = self.reaped = False

        def communicate(self, timeout):
            raise subprocess.TimeoutExpired("ffmpeg", timeout)

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            if not self.killed:
                raise subprocess.TimeoutExpired("ffmpeg", timeout)
            self.reaped = True
            return -9

        def kill(self):
            self.killed = True

    process = StuckProcess()
    renderer = TimelapseRenderer(
        SimpleNamespace(), str(tmp_path), process_factory=lambda *a, **k: process
    )
    image = tmp_path / "frame.jpg"
    image.write_bytes(synthetic_jpeg("0badf00d:1"))
    rows = [{"file_path": str(image)}] * 2
    with pytest.raises(TimelapseFailure) as failed:
        renderer._run_ffmpeg(rows, 24, "640x480", str(tmp_path / "list.tmp"), str(tmp_path / "out.tmp"))
    assert failed.value.code == "ffmpeg_failed"
    assert process.terminated and process.killed and process.reaped


# ---------------------------------------------------------------------------
# Multi-node ingestion over real sockets
# ---------------------------------------------------------------------------

def _register_camera_node(camera_db, node_id: str) -> str:
    """A second, third, fourth provisioned Camera node on the same Hub."""
    conn = camera_db.db.get_connection()
    now = "2026-08-18T12:00:00Z"
    DiscoveryHandler(camera_db.db)._process(
        f"nodegarden/unprovisioned/{node_id}/hardware_info",
        json.dumps({
            "board_profile_id": "bp_esp32cam",
            "chip_model": "ESP32",
            "psram_size": 4 * 1024 * 1024,
            "ip": "192.168.8.10",
        }).encode(),
    )
    conn.execute(
        "UPDATE nodes SET name=?, garden_id='g1', provisioning_state='provisioned', "
        "provisioned_at=?, generation_required=1 WHERE node_id=?",
        (f"Camera {node_id}", now, node_id),
    )
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (node_id,)
    ).fetchone()[0]
    config = {
        "power_policy": "wired", "devices": {}, "intervals": {},
        "camera": {
            "snapshot_interval": 300, "snapshot_resolution": "svga",
            "stream_resolution": "vga", "storage_mode": "hub",
        },
    }
    conn.execute(
        "INSERT INTO node_config_revisions "
        "(node_id, config_version, payload_json, origin, created_at) "
        "VALUES (?, 1, ?, 'onboarding', ?)",
        (node_id, json.dumps(config), now),
    )
    conn.execute(
        "UPDATE node_config_state SET desired_config_version=1, "
        "last_applied_config_version=1, sync_status='in_sync', "
        "confirmation_source='cmd_ack', updated_at=?, generation_id=? "
        "WHERE node_id=?",
        (now, generation, node_id),
    )
    RuntimeStatusHandler(camera_db.db)._process(
        f"nodegarden/{node_id}/runtime_status",
        json.dumps(status_payload(generation)).encode(),
    )
    return generation


def test_four_camera_nodes_ingest_concurrently_over_real_sockets(camera_db):
    """Four Cameras, one Hub, real HTTP — everyone finishes, nothing leaks.

    The Pass-2 admission test proves the worker bound with a blocking fake.
    This proves the same bound survives real sockets, real JPEG bytes and real
    per-node serialization: 4 nodes x 5 captures each, all fetched, all stored
    exactly once, with no temp file and no held admission afterwards.

    This says nothing about fleet scale. Four nodes is four nodes.
    """
    accept_status(camera_db)
    nodes = {NODE: camera_db.generation}
    for node_id in ("cam_b", "cam_c", "cam_d"):
        nodes[node_id] = _register_camera_node(camera_db, node_id)

    per_node = 5
    with CameraFixture() as fixture:
        host, port = fixture.address
        expected = {}
        # Deterministic, collision-free identities: a hash-derived id would
        # make this suite flaky across interpreter runs.
        for node_index, node_id in enumerate(nodes):
            for index in range(per_node):
                capture_id = f"0badf00d:{node_index * 1000 + index + 1}"
                fixture.register(capture_id)
                expected.setdefault(node_id, []).append(capture_id)

        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots),
            camera_port=port, address_validator=lambda _a: host,
            retry_delays=(0.0,), max_workers=4,
        )
        try:
            for index in range(per_node):
                for node_id, generation in nodes.items():
                    capture_id = expected[node_id][index]
                    # Retry admission rather than dropping: a refused
                    # notification is the bound working, not a lost capture.
                    deadline = time.monotonic() + 30
                    while not fetcher.handle_camera_notification_for_generation(
                        node_id, event(generation, capture_id), generation
                    ):
                        assert time.monotonic() < deadline, "admission never freed"
                        time.sleep(0.01)
        finally:
            fetcher.shutdown()

    conn = camera_db.db.get_connection()
    for node_id in nodes:
        rows = conn.execute(
            "SELECT capture_id, fetch_status FROM camera_snapshots WHERE node_id=?",
            (node_id,),
        ).fetchall()
        stored = [row["capture_id"] for row in rows if row["fetch_status"] == "stored"]
        assert sorted(stored) == sorted(expected[node_id]), (
            f"{node_id} did not make full progress"
        )

    total = conn.execute(
        "SELECT COUNT(*) FROM camera_snapshots WHERE fetch_status='stored'"
    ).fetchone()[0]
    assert total == len(nodes) * per_node
    # Every capture was fetched exactly once, from the node that owned it.
    for node_id, capture_ids in expected.items():
        for capture_id in capture_ids:
            assert fixture.request_count(capture_id) == 1

    files = list(Path(camera_db.snapshots).rglob("*"))
    assert not [f for f in files if f.suffix in (".partial", ".tmp")]
    assert len([f for f in files if f.is_file()]) == len(nodes) * per_node
