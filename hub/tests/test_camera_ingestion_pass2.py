"""Behavioural qualification for correlated, bounded Camera ingestion."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "nodesim"))

from nodesim.camera_fixture import CameraFixture, synthetic_jpeg  # noqa: E402
from nodesim.node import SimulatedNode  # noqa: E402
from nodesim.scenario import BrokerConfig, load_scenario  # noqa: E402

from nodegarden.camera.api import (  # noqa: E402
    TimelapseRequest,
    create_timelapse,
    request_manual_snapshot,
    router as camera_router,
)
from nodegarden.camera.event import normalize_camera_event  # noqa: E402
from nodegarden.camera.image_fetcher import (  # noqa: E402
    FetchFailure,
    ImageFetcher,
    MAX_JPEG_BYTES,
    validate_jpeg,
)
from nodegarden.camera.notification_handler import CameraNotificationHandler  # noqa: E402
from nodegarden.camera.retention import RetentionPruner  # noqa: E402
from nodegarden.startup import run_startup_reconciliation  # noqa: E402
from nodegarden.db.sqlite import SQLiteManager  # noqa: E402
from nodegarden.ingestion.runtime_status_handler import RuntimeStatusHandler  # noqa: E402
from nodegarden.init.migrate import run_migrations  # noqa: E402
from nodegarden.init.seed import run_seed  # noqa: E402
from nodegarden.onboarding.discovery_handler import DiscoveryHandler  # noqa: E402
from nodegarden.startup import run_startup_reconciliation  # noqa: E402
from test_journal_api import ASGITestClient  # noqa: E402


NOW = datetime(2026, 8, 18, 12, 0, tzinfo=timezone.utc)
NODE = "ca4e12"


class FakeMQTT:
    def __init__(self):
        self.published = []
        self.subscriptions = []
        self.on_connect = None
        self.on_message = None

    def username_pw_set(self, *args, **kwargs):
        pass

    def connect(self, *args, **kwargs):
        if self.on_connect:
            self.on_connect(self, None, None, 0)

    def loop_start(self):
        pass

    def subscribe(self, topic, qos=0):
        self.subscriptions.append((topic, qos))

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))
        return SimpleNamespace(rc=0)


class RecordingWS:
    def __init__(self):
        self.events = []

    def broadcast_sync(self, channel, event, payload):
        self.events.append((channel, event, payload))


class RecordingLiveness:
    def __init__(self):
        self.nodes = []

    def evaluate_node(self, node_id):
        self.nodes.append(node_id)


@pytest.fixture
def camera_db(tmp_path):
    db_path = str(tmp_path / "camera.db")
    run_migrations(db_path)
    run_seed(db_path)
    db = SQLiteManager(db_path)
    conn = db.get_connection()
    now = "2026-08-18T12:00:00Z"
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (now, now),
    )
    DiscoveryHandler(db)._process(
        f"nodegarden/unprovisioned/{NODE}/hardware_info",
        json.dumps({
            "board_profile_id": "bp_esp32cam",
            "chip_model": "ESP32",
            "camera_module": True,
            "psram_size": 4 * 1024 * 1024,
            "ip": "192.168.8.10",
        }).encode(),
    )
    conn.execute(
        "UPDATE nodes SET name='Camera', garden_id='g1', "
        "provisioning_state='provisioned', provisioned_at=?, "
        "generation_required=1 WHERE node_id=?",
        (now, NODE),
    )
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (NODE,)
    ).fetchone()[0]
    config = {
        "power_policy": "wired",
        "devices": {},
        "intervals": {},
        "camera": {
            "snapshot_interval": 300,
            "snapshot_resolution": "svga",
            "stream_resolution": "vga",
            "storage_mode": "hub",
        },
    }
    conn.execute(
        "INSERT INTO node_config_revisions "
        "(node_id, config_version, payload_json, origin, created_at) "
        "VALUES (?, 1, ?, 'onboarding', ?)",
        (NODE, json.dumps(config), now),
    )
    conn.execute(
        "UPDATE node_config_state SET desired_config_version=1, "
        "last_applied_config_version=1, sync_status='in_sync', "
        "confirmation_source='cmd_ack', updated_at=?, generation_id=? "
        "WHERE node_id=?",
        (now, generation, NODE),
    )
    return SimpleNamespace(
        db=db,
        generation=generation,
        snapshots=tmp_path / "snapshots",
        tmp_path=tmp_path,
    )


def status_payload(generation, ip="192.168.8.42", state="ready", failure=None):
    return {
        "node_generation": generation,
        "ip": ip,
        "camera": {
            "state": state,
            "sensor": None if state == "not_supported" else "OV2640",
            "failure_code": failure,
        },
    }


def accept_status(camera_db, **overrides):
    payload = status_payload(camera_db.generation, **overrides)
    RuntimeStatusHandler(camera_db.db)._process(
        f"nodegarden/{NODE}/runtime_status", json.dumps(payload).encode()
    )


def event(generation, capture_id="0badf00d:1", **extra):
    return {
        "node_generation": generation,
        "capture_id": capture_id,
        "snapshot_resolution": "svga",
        "ts": 1787054400,
        **extra,
    }


def snapshots(camera_db):
    return camera_db.db.get_connection().execute(
        "SELECT * FROM camera_snapshots ORDER BY created_at, snapshot_id"
    ).fetchall()


def test_camera_event_contract_is_strict_and_relative_time_uses_receive_time():
    valid = event("gen_current", time_relative=True, ts=12)
    normalized = normalize_camera_event(valid, NOW)
    assert normalized["captured_at"] == "2026-08-18T12:00:00Z"

    invalid = [
        {},
        event("", capture_id="0badf00d:1"),
        event("gen", capture_id="../../etc/passwd"),
        event("gen", capture_id="0badf00d:0"),
        event("gen", capture_id="0badf00d:01"),
        event("gen", capture_id="0badf00d:4294967296"),
        event("gen", snapshot_resolution="gif"),
        event("gen", ts="today"),
        event("gen", url="http://attacker/capture"),
        event("gen", path="/capture", port=1234),
        event("gen", trigger_type="alert"),
    ]
    assert all(normalize_camera_event(item, NOW) is None for item in invalid)


def test_manual_snapshot_is_a_current_generation_command_not_stored_success(camera_db):
    accept_status(camera_db)
    command = request_manual_snapshot(NODE, db=camera_db.db)
    assert command["cmd_type"] == "camera_capture"
    assert command["delivery_status"] == "pending"
    assert command["ack_status"] is None
    row = camera_db.db.get_connection().execute(
        "SELECT generation_id,payload_json FROM node_commands WHERE command_id=?",
        (command["command_id"],),
    ).fetchone()
    assert row["generation_id"] == camera_db.generation
    assert row["payload_json"] is None
    assert snapshots(camera_db) == [], "HTTP acceptance never fabricates media"

    with pytest.raises(Exception) as busy:
        request_manual_snapshot(NODE, db=camera_db.db)
    assert getattr(busy.value, "status_code", None) == 409
    assert busy.value.detail["error"] == "camera_busy"


def test_malformed_and_stale_events_are_not_contact_or_fetch_evidence(camera_db):
    class Fetcher:
        calls = []

        def handle_camera_notification_for_generation(self, *args):
            self.calls.append(args)

    liveness = RecordingLiveness()
    fetcher = Fetcher()
    handler = CameraNotificationHandler(
        camera_db.db, fetcher, liveness, now_fn=lambda: NOW
    )
    handler._process(
        f"nodegarden/{NODE}/camera",
        json.dumps(event(camera_db.generation, capture_id="bad")).encode(),
    )
    handler._process(
        f"nodegarden/{NODE}/camera",
        json.dumps(event("gen_stale")).encode(),
    )
    assert fetcher.calls == []
    assert liveness.nodes == []
    assert snapshots(camera_db) == []


def test_stale_generation_e2e_makes_no_http_contact_or_current_evidence(camera_db):
    accept_status(camera_db)
    before = dict(camera_db.db.get_connection().execute(
        "SELECT * FROM node_runtime_state WHERE node_id=?", (NODE,)
    ).fetchone())
    liveness = RecordingLiveness()
    ws = RecordingWS()
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register("0badf00d:30")
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots), ws,
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0,),
        )
        CameraNotificationHandler(
            camera_db.db, fetcher, liveness, ws, now_fn=lambda: NOW
        )._process(
            f"nodegarden/{NODE}/camera",
            json.dumps(event("gen_stale", "0badf00d:30")).encode(),
        )
        fetcher.shutdown()
    after = dict(camera_db.db.get_connection().execute(
        "SELECT * FROM node_runtime_state WHERE node_id=?", (NODE,)
    ).fetchone())
    assert fixture.request_count("0badf00d:30") == 0
    assert snapshots(camera_db) == []
    assert before == after
    assert liveness.nodes == [] and ws.events == []


@pytest.mark.parametrize("bad", [
    b"<html>not a jpeg</html>",
    b"\xff\xd8" + b"x" * 100 + b"\xff\xd9",
    synthetic_jpeg("0badf00d:1")[:-1],
    synthetic_jpeg("0badf00d:1") + b"trailing",
])
def test_jpeg_validation_rejects_corrupt_or_truncated_data(bad):
    with pytest.raises(FetchFailure, match="jpeg_invalid"):
        validate_jpeg(bad)


def test_nodesim_to_fixture_to_hub_to_rest_happy_path(camera_db):
    ws = RecordingWS()
    scenario = load_scenario(str(ROOT / "tools/nodesim/scenarios/camera.json"))
    scenario.nodes[0].node_generation = camera_db.generation
    mqtt = FakeMQTT()
    node = SimulatedNode(
        scenario.nodes[0], BrokerConfig(), mqtt_client=mqtt,
        clock=lambda: 1787054400,
    )

    with CameraFixture() as fixture:
        host, port = fixture.address
        capture_id = "0badf00d:1"
        fixture.register(capture_id)
        node.connect()
        runtime_message = next(
            item for item in mqtt.published if item[0].endswith("/runtime_status")
        )
        RuntimeStatusHandler(camera_db.db, ws)._process(
            runtime_message[0], runtime_message[1].encode()
        )
        node.emit_camera(capture_id)
        camera_message = [
            item for item in mqtt.published if item[0].endswith("/camera")
        ][-1]

        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots), ws,
            camera_port=port,
            address_validator=lambda accepted: host,
            retry_delays=(0.0,),
        )
        CameraNotificationHandler(
            camera_db.db, fetcher, now_fn=lambda: NOW
        )._process(camera_message[0], camera_message[1].encode())
        fetcher.shutdown()

    rows = snapshots(camera_db)
    assert len(rows) == 1
    row = rows[0]
    stored = Path(row["file_path"])
    data = stored.read_bytes()
    assert row["fetch_status"] == "stored"
    assert row["capture_id"] == capture_id
    assert row["generation_id"] == camera_db.generation
    assert row["file_size"] == len(data)
    assert row["sha256"] == hashlib.sha256(data).hexdigest()
    assert list(camera_db.snapshots.rglob("*.partial")) == []
    assert [item[1] for item in ws.events].count("snapshot_available") == 1

    @asynccontextmanager
    async def lifespan(app):
        app.state.db = camera_db.db
        yield

    app = FastAPI(lifespan=lifespan)
    app.include_router(camera_router)
    with ASGITestClient(app) as client:
        metadata = client.get(f"/api/nodes/{NODE}/camera/snapshots/{row['snapshot_id']}")
        assert metadata.status_code == 200
        assert metadata.json()["capture_id"] == capture_id
        assert metadata.json()["sha256"] == row["sha256"]
        with urlopen(
            f"http://127.0.0.1:{client.port}/api/nodes/{NODE}/camera/"
            f"snapshots/{row['snapshot_id']}/image",
            timeout=2,
        ) as response:
            assert response.headers.get_content_type() == "image/jpeg"
            assert response.read() == data


def test_duplicate_event_is_one_row_file_fetch_and_success_event(camera_db):
    accept_status(camera_db)
    ws = RecordingWS()
    capture_id = "0badf00d:2"
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register(capture_id)
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots), ws,
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0,),
        )
        handler = CameraNotificationHandler(camera_db.db, fetcher, now_fn=lambda: NOW)
        raw = json.dumps(event(camera_db.generation, capture_id)).encode()
        for _ in range(10):
            handler._process(f"nodegarden/{NODE}/camera", raw)
        fetcher.shutdown()
        # A late redelivery exercises the database uniqueness boundary too.
        fetcher2 = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots), ws,
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0,),
        )
        handler2 = CameraNotificationHandler(camera_db.db, fetcher2, now_fn=lambda: NOW)
        handler2._process(f"nodegarden/{NODE}/camera", raw)
        fetcher2.shutdown()

    assert len(snapshots(camera_db)) == 1
    assert len(list(camera_db.snapshots.rglob("*.jpg"))) == 1
    assert fixture.request_count(capture_id) == 1
    assert [item[1] for item in ws.events].count("snapshot_available") == 1


def test_runtime_ip_change_selects_new_persisted_target_and_ignores_event_ip(camera_db):
    with CameraFixture(host="0.0.0.0") as fixture:
        _host, port = fixture.address
        fixture.register("0badf00d:3")
        fixture.register("0badf00d:4")
        mapping = {"192.168.8.41": "127.0.0.1", "10.8.0.42": "127.0.0.2"}
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots),
            camera_port=port, address_validator=lambda accepted: mapping[accepted],
            retry_delays=(0.0,),
        )
        handler = CameraNotificationHandler(camera_db.db, fetcher, now_fn=lambda: NOW)
        accept_status(camera_db, ip="192.168.8.41")
        handler._process(
            f"nodegarden/{NODE}/camera",
            json.dumps(event(
                camera_db.generation, "0badf00d:3", ip="10.8.0.42"
            )).encode(),
        )
        fetcher.shutdown()

        fetcher2 = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots),
            camera_port=port, address_validator=lambda accepted: mapping[accepted],
            retry_delays=(0.0,),
        )
        handler2 = CameraNotificationHandler(camera_db.db, fetcher2, now_fn=lambda: NOW)
        accept_status(camera_db, ip="10.8.0.42")
        handler2._process(
            f"nodegarden/{NODE}/camera",
            json.dumps(event(
                camera_db.generation, "0badf00d:4", ip="192.168.8.41"
            )).encode(),
        )
        fetcher2.shutdown()

    assert fixture.request_targets == [
        ("0badf00d:3", "127.0.0.1"),
        ("0badf00d:4", "127.0.0.2"),
    ]


@pytest.mark.parametrize(("mode", "expected"), [
    ("wrong_capture_id", "capture_id_mismatch"),
    ("wrong_content_type", "content_type_invalid"),
    ("empty", "jpeg_invalid"),
    ("corrupt", "jpeg_invalid"),
    ("truncated", "jpeg_invalid"),
    ("oversized", "too_large"),
    ("http_500", "http_error"),
    ("redirect", "http_error"),
    ("partial", "connection_failed"),
])
def test_faults_have_stable_failure_taxonomy_and_no_final_file(
    camera_db, mode, expected,
):
    accept_status(camera_db)
    capture_id = "0badf00d:5"
    ws = RecordingWS()
    sleeps = []
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register(capture_id, mode)
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots), ws,
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0, 1.0, 3.0), sleeper=sleeps.append,
        )
        fetcher._fetch_and_store(
            NODE,
            normalize_camera_event(event(camera_db.generation, capture_id), NOW),
            camera_db.generation,
        )

    row = snapshots(camera_db)[0]
    assert row["fetch_status"] == "fetch_failed"
    assert row["last_error"] == expected
    assert list(camera_db.snapshots.rglob("*.jpg")) == []
    assert list(camera_db.snapshots.rglob("*.partial")) == []
    assert [item[1] for item in ws.events] == ["snapshot_fetch_failed"]
    transient = mode in {"http_500", "partial"}
    assert row["retry_count"] == (2 if transient else 0)
    assert sleeps == ([1.0, 3.0] if transient else [])


def test_same_second_captures_never_overwrite(camera_db):
    accept_status(camera_db)
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register("0badf00d:6")
        fixture.register("0badf00d:7")
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots),
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0,),
        )
        for capture_id in ("0badf00d:6", "0badf00d:7"):
            fetcher._fetch_and_store(
                NODE,
                normalize_camera_event(event(camera_db.generation, capture_id), NOW),
                camera_db.generation,
            )

    rows = snapshots(camera_db)
    assert len(rows) == 2
    assert len({row["file_path"] for row in rows}) == 2
    assert all(Path(row["file_path"]).exists() for row in rows)


def test_rename_and_db_finalization_failures_leave_no_final_media(camera_db):
    accept_status(camera_db)
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register("0badf00d:8")
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots),
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0,),
            replace=lambda _source, _target: (_ for _ in ()).throw(OSError("rename")),
        )
        fetcher._fetch_and_store(
            NODE,
            normalize_camera_event(event(camera_db.generation, "0badf00d:8"), NOW),
            camera_db.generation,
        )
    assert snapshots(camera_db)[0]["last_error"] == "storage_failed"
    assert list(camera_db.snapshots.rglob("*.*")) == []

    # A second isolated database proves failure after rename cleans the final.
    conn = camera_db.db.get_connection()
    conn.execute("DELETE FROM camera_snapshots")
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register("0badf00d:9")
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots),
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0,),
        )
        fetcher._mark_stored = lambda *args: (_ for _ in ()).throw(RuntimeError("db"))
        fetcher._fetch_and_store(
            NODE,
            normalize_camera_event(event(camera_db.generation, "0badf00d:9"), NOW),
            camera_db.generation,
        )
    assert snapshots(camera_db)[0]["last_error"] == "storage_failed"
    assert list(camera_db.snapshots.rglob("*.jpg")) == []


def test_worker_admission_is_zero_depth_bounded_and_recovers_after_exception(camera_db):
    accept_status(camera_db)
    started = threading.Event()
    release = threading.Event()

    class BlockingFetcher(ImageFetcher):
        calls = []

        def _fetch_and_store(self, node_id, payload, generation_id=None):
            self.calls.append((node_id, payload["capture_id"]))
            started.set()
            release.wait(timeout=2)
            if payload["capture_id"].endswith(":10"):
                raise RuntimeError("worker fault")

    fetcher = BlockingFetcher(
        camera_db.db, None, str(camera_db.snapshots), max_workers=1
    )
    first = event(camera_db.generation, "0badf00d:10")
    assert fetcher.handle_camera_notification_for_generation(
        NODE, first, camera_db.generation
    )
    assert started.wait(timeout=1)
    assert not fetcher.handle_camera_notification_for_generation(
        NODE, event(camera_db.generation, "0badf00d:11"), camera_db.generation
    )
    release.set()
    # shutdown waits for the throwing worker; finally must release admission.
    fetcher.shutdown()
    assert fetcher._active_by_node == {}

    second = BlockingFetcher(
        camera_db.db, None, str(camera_db.snapshots), max_workers=1
    )
    release.set()
    assert second.handle_camera_notification_for_generation(
        NODE, event(camera_db.generation, "0badf00d:11"), camera_db.generation
    )
    second.shutdown()


def test_different_nodes_run_concurrently_with_global_bound(camera_db):
    started = set()
    all_started = threading.Event()
    release = threading.Event()

    class BlockingFetcher(ImageFetcher):
        def _fetch_and_store(self, node_id, payload, generation_id=None):
            started.add(node_id)
            if len(started) == 4:
                all_started.set()
            release.wait(timeout=2)

    fetcher = BlockingFetcher(
        camera_db.db, None, str(camera_db.snapshots), max_workers=4
    )
    for index, node_id in enumerate(("node_a", "node_b", "node_c", "node_d"), 20):
        assert fetcher.handle_camera_notification_for_generation(
            node_id, event(camera_db.generation, f"0badf00d:{index}"),
            camera_db.generation,
        )
    assert all_started.wait(timeout=1)
    assert not fetcher.handle_camera_notification_for_generation(
        "node_e", event(camera_db.generation, "0badf00d:24"), camera_db.generation
    )
    release.set()
    fetcher.shutdown()
    assert started == {"node_a", "node_b", "node_c", "node_d"}


def test_unsafe_runtime_target_fails_before_http_contact(camera_db):
    accept_status(camera_db)
    camera_db.db.get_connection().execute(
        "UPDATE node_runtime_state SET ip='127.0.0.1' WHERE node_id=?", (NODE,)
    )
    fetcher = ImageFetcher(
        camera_db.db, None, str(camera_db.snapshots), retry_delays=(0.0,)
    )
    fetcher._fetch_and_store(
        NODE,
        normalize_camera_event(event(camera_db.generation, "0badf00d:23"), NOW),
        camera_db.generation,
    )
    assert snapshots(camera_db)[0]["last_error"] == "unsafe_target"


def test_actual_oversize_without_content_length_is_stream_bounded(camera_db):
    accept_status(camera_db)

    class Response:
        def __init__(self):
            self.headers = {
                "Content-Type": "image/jpeg",
                "X-NodeGarden-Capture-Id": "0badf00d:24",
            }
            self.remaining = MAX_JPEG_BYTES + 1
            self.read_sizes = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def getcode(self):
            return 200

        def read(self, size):
            self.read_sizes.append(size)
            count = min(size, self.remaining)
            self.remaining -= count
            return b"X" * count

    response = Response()

    class Opener:
        def open(self, request, timeout):
            return response

    fetcher = ImageFetcher(
        camera_db.db, None, str(camera_db.snapshots), opener=Opener(),
        retry_delays=(0.0,),
    )
    fetcher._fetch_and_store(
        NODE,
        normalize_camera_event(event(camera_db.generation, "0badf00d:24"), NOW),
        camera_db.generation,
    )
    assert snapshots(camera_db)[0]["last_error"] == "too_large"
    assert max(response.read_sizes) == 64 * 1024
    assert list(camera_db.snapshots.rglob("*.*")) == []


def test_declared_oversize_is_rejected_before_any_body_read(camera_db):
    accept_status(camera_db)

    class Response:
        headers = {
            "Content-Type": "image/jpeg",
            "X-NodeGarden-Capture-Id": "0badf00d:25",
            "Content-Length": str(MAX_JPEG_BYTES + 1),
        }

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def getcode(self):
            return 200

        def read(self, size):
            raise AssertionError("declared oversized body must not be read")

    class Opener:
        def open(self, request, timeout):
            return Response()

    fetcher = ImageFetcher(
        camera_db.db, None, str(camera_db.snapshots), opener=Opener(),
        retry_delays=(0.0,),
    )
    fetcher._fetch_and_store(
        NODE,
        normalize_camera_event(event(camera_db.generation, "0badf00d:25"), NOW),
        camera_db.generation,
    )
    assert snapshots(camera_db)[0]["last_error"] == "too_large"


def test_timeout_retries_with_fake_backoff_and_one_final_event(camera_db):
    accept_status(camera_db)
    sleeps = []
    ws = RecordingWS()
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register("0badf00d:26", "timeout")
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots), ws,
            camera_port=port, address_validator=lambda _accepted: host,
            fetch_timeout=0.01, retry_delays=(0.0, 1.0, 3.0),
            sleeper=sleeps.append,
        )
        fetcher._fetch_and_store(
            NODE,
            normalize_camera_event(event(camera_db.generation, "0badf00d:26"), NOW),
            camera_db.generation,
        )
    row = snapshots(camera_db)[0]
    assert row["last_error"] == "fetch_timeout"
    assert row["retry_count"] == 2
    assert sleeps == [1.0, 3.0]
    assert [item[1] for item in ws.events] == ["snapshot_fetch_failed"]


def test_startup_removes_only_owned_temp_suffixes(camera_db):
    snapshot_dir = camera_db.snapshots
    timelapse_dir = camera_db.tmp_path / "timelapses"
    snapshot_dir.mkdir()
    timelapse_dir.mkdir()
    partial = snapshot_dir / "capture.jpg.token.partial"
    temporary = timelapse_dir / "render.tmp"
    final = snapshot_dir / "keep.jpg"
    unrelated = snapshot_dir / "keep.part"
    for path in (partial, temporary, final, unrelated):
        path.write_bytes(b"owned")

    run_startup_reconciliation(
        camera_db.db, str(snapshot_dir), str(timelapse_dir)
    )
    assert not partial.exists() and not temporary.exists()
    assert final.exists() and unrelated.exists()


def test_hardened_snapshot_remains_retention_and_timelapse_input(camera_db):
    accept_status(camera_db)
    with CameraFixture() as fixture:
        host, port = fixture.address
        for capture_id in ("0badf00d:27", "0badf00d:28"):
            fixture.register(capture_id)
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots),
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0,),
        )
        for capture_id in ("0badf00d:27", "0badf00d:28"):
            fetcher._fetch_and_store(
                NODE,
                normalize_camera_event(event(camera_db.generation, capture_id), NOW),
                camera_db.generation,
            )

    class Renderer:
        calls = []

        def is_rendering(self, node_id):
            return False

        def start_render(self, *args):
            self.calls.append(args)

    renderer = Renderer()
    result = create_timelapse(
        NODE,
        TimelapseRequest(
            start="2026-08-18T11:59:00Z", end="2026-08-18T12:01:00Z"
        ),
        camera_db.db,
        renderer,
    )
    assert result["snapshot_count"] == 2
    assert renderer.calls[0][-1] == camera_db.generation

    first = snapshots(camera_db)[0]
    first_path = Path(first["file_path"])
    camera_db.db.get_connection().execute(
        "UPDATE camera_snapshots SET captured_at='2000-01-01T00:00:00Z' "
        "WHERE snapshot_id=?",
        (first["snapshot_id"],),
    )

    def fetch_status():
        return camera_db.db.get_connection().execute(
            "SELECT fetch_status FROM camera_snapshots WHERE snapshot_id=?",
            (first["snapshot_id"],),
        ).fetchone()["fetch_status"]

    # Pass 4: admission leases its sources, and retention does not delete a
    # frame a live render is still reading. Age alone no longer prunes.
    RetentionPruner(camera_db.db).prune_once()
    assert fetch_status() == "stored"
    assert first_path.exists()

    # The lease is held by a render, not forever. Terminalizing the job
    # releases it through the real reconciliation path, and the same
    # over-age frame then prunes normally.
    run_startup_reconciliation(
        camera_db.db,
        str(camera_db.snapshots),
        str(camera_db.tmp_path / "timelapses"),
    )
    RetentionPruner(camera_db.db).prune_once()
    assert fetch_status() == "pruned"
    assert not first_path.exists()


def test_node_deletion_during_fetch_cleans_media_and_cannot_announce(camera_db):
    accept_status(camera_db)
    ws = RecordingWS()
    conn = camera_db.db.get_connection()

    class RemovingFetcher(ImageFetcher):
        def _fetch_once(self, *args, **kwargs):
            result = super()._fetch_once(*args, **kwargs)
            conn.execute(
                "UPDATE nodes SET removed_at='2026-08-18T12:01:00Z' WHERE node_id=?",
                (NODE,),
            )
            return result

    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register("0badf00d:12")
        fetcher = RemovingFetcher(
            camera_db.db, None, str(camera_db.snapshots), ws,
            camera_port=port, address_validator=lambda _accepted: host,
            retry_delays=(0.0,),
        )
        fetcher._fetch_and_store(
            NODE,
            normalize_camera_event(event(camera_db.generation, "0badf00d:12"), NOW),
            camera_db.generation,
        )
    assert snapshots(camera_db)[0]["last_error"] == "registration_ended"
    assert list(camera_db.snapshots.rglob("*.jpg")) == []
    assert ws.events == []


def test_stored_history_is_readable_when_runtime_failed_and_legacy_flag_false(camera_db):
    accept_status(camera_db)
    conn = camera_db.db.get_connection()
    conn.execute("UPDATE nodes SET has_camera=0 WHERE node_id=?", (NODE,))
    accept_status(camera_db, state="failed", failure="sensor_not_detected")
    path = camera_db.snapshots / "history.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(synthetic_jpeg("0badf00d:13"))
    conn.execute(
        """INSERT INTO camera_snapshots (
            snapshot_id, node_id, trigger_type, fetch_status, file_path,
            file_size, mime_type, sha256, captured_at, stored_at, created_at,
            generation_id, capture_id
        ) VALUES ('snap_history', ?, 'scheduled', 'stored', ?, ?, 'image/jpeg',
                  'hash', ?, ?, ?, ?, '0badf00d:13')""",
        (
            NODE, str(path), path.stat().st_size,
            "2026-08-18T12:00:00Z", "2026-08-18T12:00:00Z",
            "2026-08-18T12:00:00Z", camera_db.generation,
        ),
    )
    # Route function is exercised through ASGI in the central test; this query
    # proves the historical gate does not consult current runtime/legacy flag.
    from nodegarden.camera.api import get_snapshot

    result = get_snapshot(NODE, "snap_history", camera_db.db)
    assert result["snapshot_id"] == "snap_history"
