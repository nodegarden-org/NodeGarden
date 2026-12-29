"""Provisioned Runtime Status stays disjoint from discovery/reinstall truth."""

from __future__ import annotations

import json

import pytest

from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion.runtime_status_handler import RuntimeStatusHandler
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.discovery_handler import DiscoveryHandler


NOW = "2026-08-18T12:00:00Z"
NODE = "ca4e12"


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
def db(tmp_path):
    path = str(tmp_path / "runtime-status.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    conn = manager.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    DiscoveryHandler(manager)._process(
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
        (NOW, NODE),
    )
    return manager


def generation(db):
    return db.get_connection().execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (NODE,)
    ).fetchone()[0]


def status_payload(generation_id, *, ip="192.168.8.42", state="ready",
                   sensor="OV2640", failure_code=None):
    return {
        "node_generation": generation_id,
        "ip": ip,
        "camera": {
            "state": state,
            "sensor": sensor,
            "failure_code": failure_code,
        },
    }


def publish(handler, payload, node_id=NODE):
    handler._process(
        f"nodegarden/{node_id}/runtime_status",
        json.dumps(payload).encode(),
    )


def runtime(db):
    return dict(db.get_connection().execute(
        "SELECT * FROM node_runtime_state WHERE node_id=?", (NODE,)
    ).fetchone())


def test_valid_runtime_status_updates_facts_contact_and_no_generation(db):
    before_generation = generation(db)
    liveness = RecordingLiveness()
    publish(RuntimeStatusHandler(db, liveness_service=liveness),
            status_payload(before_generation))

    row = runtime(db)
    assert generation(db) == before_generation
    assert row["generation_id"] == before_generation
    assert row["ip"] == "192.168.8.42"
    assert row["camera_state"] == "ready"
    assert row["camera_sensor"] == "OV2640"
    assert row["camera_failure_code"] is None
    assert row["runtime_status_observed_at"] == row["last_seen_at"]
    assert liveness.nodes == [NODE]


def test_stale_runtime_status_cannot_mutate_current_truth(db):
    current = generation(db)
    handler = RuntimeStatusHandler(db)
    publish(handler, status_payload(current))
    before = runtime(db)

    publish(handler, status_payload(
        "gen_stale", ip="192.168.8.99", state="failed",
        failure_code="sensor_not_detected",
    ))

    assert runtime(db) == before
    assert generation(db) == current


def test_unknown_node_runtime_status_never_creates_registration(db):
    count = db.get_connection().execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
    publish(
        RuntimeStatusHandler(db),
        status_payload("gen_unknown"),
        node_id="ffffff",
    )
    assert db.get_connection().execute("SELECT COUNT(*) FROM nodes").fetchone()[0] == count


def test_runtime_status_does_not_bypass_provisioning(db):
    conn = db.get_connection()
    conn.execute(
        "UPDATE nodes SET provisioning_state='onboarding', provisioned_at=NULL "
        "WHERE node_id=?", (NODE,),
    )
    before = runtime(db)
    publish(RuntimeStatusHandler(db), status_payload(generation(db)))
    assert runtime(db) == before


def test_hardware_info_keeps_reinstall_semantics_after_runtime_status(db):
    current = generation(db)
    publish(RuntimeStatusHandler(db), status_payload(current))

    DiscoveryHandler(db)._process(
        f"nodegarden/unprovisioned/{NODE}/hardware_info",
        b'{"board_profile_id":"bp_esp32cam","camera_module":true}',
    )

    node = db.get_connection().execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)
    ).fetchone()
    assert node["registration_generation"] != current
    assert node["provisioning_state"] != "provisioned"


def test_camera_state_event_emits_only_on_normalized_change(db):
    ws = RecordingWS()
    handler = RuntimeStatusHandler(db, ws_manager=ws)
    current = generation(db)
    publish(handler, status_payload(current))
    publish(handler, status_payload(current))
    publish(handler, status_payload(
        current, state="failed", failure_code="sensor_not_detected"
    ))
    publish(handler, status_payload(
        current, state="failed", failure_code="sensor_not_detected"
    ))
    publish(handler, status_payload(current))

    camera_events = [item for item in ws.events if item[1] == "camera_state_changed"]
    assert [item[2]["camera_state"] for item in camera_events] == [
        "ready", "failed", "ready"
    ]
    assert all(item[2]["node_generation"] == current for item in camera_events)


@pytest.mark.parametrize("unsafe", [
    "not-an-ip", "0.0.0.0", "127.0.0.1", "169.254.1.2",
    "224.0.0.1", "255.255.255.255", "2001:db8::1", "8.8.8.8",
])
def test_unsafe_runtime_address_rejects_whole_message(db, unsafe):
    before = runtime(db)
    publish(RuntimeStatusHandler(db), status_payload(generation(db), ip=unsafe))
    assert runtime(db) == before


def test_ip_change_is_accepted_but_event_ip_cannot_overwrite_it(db):
    current = generation(db)
    handler = RuntimeStatusHandler(db)
    publish(handler, status_payload(current, ip="192.168.8.41"))
    publish(handler, status_payload(current, ip="10.8.0.42"))
    assert runtime(db)["ip"] == "10.8.0.42"

    from nodegarden.camera.notification_handler import CameraNotificationHandler

    class Fetcher:
        def handle_camera_notification_for_generation(self, *args):
            pass

    CameraNotificationHandler(db, Fetcher())._process(
        f"nodegarden/{NODE}/camera",
        json.dumps({
            "node_generation": current,
            "capture_id": "0badf00d:1",
            "snapshot_resolution": "svga",
            "ip": "192.168.8.250",
        }).encode(),
    )
    assert runtime(db)["ip"] == "10.8.0.42"


def test_node_snapshot_separates_capability_config_and_runtime(db):
    from nodegarden.node_detail.service import build_node_snapshot

    conn = db.get_connection()
    current = generation(db)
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
        (NODE, json.dumps(config), NOW),
    )
    conn.execute(
        "UPDATE node_config_state SET desired_config_version=1, "
        "last_applied_config_version=1, sync_status='in_sync', "
        "confirmation_source='cmd_ack', updated_at=?, generation_id=? "
        "WHERE node_id=?",
        (NOW, current, NODE),
    )
    publish(
        RuntimeStatusHandler(db),
        status_payload(
            current,
            state="failed",
            failure_code="sensor_not_detected",
        ),
    )

    snapshot = build_node_snapshot(conn, NODE)
    assert snapshot.camera_capable is True
    assert snapshot.camera_configured is True
    assert snapshot.camera_state == "failed"
    assert snapshot.camera_sensor == "OV2640"
    assert snapshot.camera_failure_code == "sensor_not_detected"
    assert snapshot.camera_observed_at is not None
    assert snapshot.runtime_status_observed_at is not None
