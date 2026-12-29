import json
from datetime import datetime, timezone

from nodegarden.camera.notification_handler import CameraNotificationHandler
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion.processor import IngestionProcessor
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.liveness.service import LivenessService


def create_db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    now = "2026-08-01T00:00:00Z"
    db.get_connection().execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)", (now, now)
    )
    return db


def add_offline_node(db, node_id, config):
    conn = db.get_connection()
    old = "2026-01-01T00:00:00Z"
    conn.execute(
        """INSERT INTO nodes (
               node_id, name, garden_id, provisioning_state,
               discovered_at, created_at, updated_at
           ) VALUES (?, ?, 'g1', 'provisioned', ?, ?, ?)""",
        (node_id, node_id, old, old, old),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (
               node_id, last_seen_at, connectivity_status, offline_since,
               created_at, updated_at
           ) VALUES (?, ?, 'offline', ?, ?, ?)""",
        (node_id, old, old, old, old),
    )
    if config is not None:
        conn.execute(
            "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
            (node_id, json.dumps(config), old),
        )
        conn.execute(
            """INSERT INTO node_config_state (
                   node_id, desired_config_version, last_applied_config_version,
                   sync_status, confirmation_source, created_at, updated_at
               ) VALUES (?, 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
            (node_id, old, old),
        )


def device_config():
    return {
        "power_policy": "wired",
        "devices": {"soil_1": {"type": "analog_soil"}},
        "intervals": {"soil_1": 60},
        "camera": None,
    }


def status(db, node_id):
    return db.get_connection().execute(
        "SELECT * FROM node_runtime_state WHERE node_id = ?", (node_id,)
    ).fetchone()


class FakeInflux:
    def __init__(self):
        self.lines = []

    def write_points(self, line):
        self.lines.append(line)


class Message:
    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = json.dumps(payload).encode()


def test_buffered_measurement_uses_receive_time_for_node_and_payload_time_for_reading(tmp_path):
    db = create_db(tmp_path)
    add_offline_node(db, "measurement_node", device_config())
    influx = FakeInflux()
    liveness = LivenessService(db)
    processor = IngestionProcessor(
        db, influx, liveness_service=liveness
    )

    processor._process(
        "nodegarden/measurement_node/soil_1",
        json.dumps({"value": 42, "unit": "%", "ts": 1577836800}).encode(),
    )

    row = status(db, "measurement_node")
    assert row["connectivity_status"] == "online"
    assert row["offline_since"] is None
    assert datetime.fromisoformat(row["last_seen_at"].replace("Z", "+00:00")).year >= 2026
    assert influx.lines[0].endswith(" 1577836800000000000")


def test_uncorrelated_command_ack_cannot_mutate_liveness(tmp_path):
    db = create_db(tmp_path)
    add_offline_node(db, "ack_node", device_config())
    handler = AckHandler(db, liveness_service=LivenessService(db))

    handler._process(
        "nodegarden/ack_node/status",
        json.dumps({"cmd": "find", "status": "applied"}).encode(),
    )

    row = status(db, "ack_node")
    assert row["connectivity_status"] == "offline"
    assert row["offline_since"] is not None


def test_bare_safe_mode_status_updates_mode_and_liveness(tmp_path):
    db = create_db(tmp_path)
    add_offline_node(db, "safe_node", None)
    handler = AckHandler(db, liveness_service=LivenessService(db))

    handler._process(
        "nodegarden/safe_node/status",
        json.dumps({"runtime_mode": "safe_mode", "diagnostics": {"watchdog_resets": 6}}).encode(),
    )

    row = status(db, "safe_node")
    assert row["runtime_mode"] == "safe_mode"
    assert row["diag_watchdog_resets"] == 6
    assert row["connectivity_status"] == "online"


def test_camera_notification_is_proof_of_life(tmp_path):
    db = create_db(tmp_path)
    camera_config = {
        "power_policy": "wired",
        "devices": {},
        "intervals": {},
        "camera": {"snapshot_interval": 300},
    }
    add_offline_node(db, "camera_node", camera_config)

    class Fetcher:
        def __init__(self):
            self.calls = []

        def handle_camera_notification(self, node_id, payload):
            self.calls.append((node_id, payload))

    fetcher = Fetcher()
    handler = CameraNotificationHandler(
        db, fetcher, liveness_service=LivenessService(db)
    )
    db.get_connection().execute(
        "UPDATE node_runtime_state SET ip='192.0.2.20' "
        "WHERE node_id='camera_node'"
    )
    generation = db.get_connection().execute(
        "SELECT registration_generation FROM nodes WHERE node_id='camera_node'"
    ).fetchone()[0]
    handler._process(
        "nodegarden/camera_node/camera",
        json.dumps({
            "ip": "192.0.2.10",
            "node_generation": generation,
            "capture_id": "0badf00d:1",
            "snapshot_resolution": "svga",
            "ts": 1787054400,
        }).encode(),
    )

    row = status(db, "camera_node")
    assert row["connectivity_status"] == "online"
    assert row["ip"] == "192.0.2.20"
    assert len(fetcher.calls) == 1
    fetched_node, fetched = fetcher.calls[0]
    assert fetched_node == "camera_node"
    assert fetched["node_generation"] == generation
    assert fetched["capture_id"] == "0badf00d:1"
    assert fetched["snapshot_resolution"] == "svga"
    assert "ip" not in fetched


def test_runtime_status_payload_is_proof_of_life(tmp_path):
    db = create_db(tmp_path)
    add_offline_node(db, "status_node", device_config())
    AckHandler(db, liveness_service=LivenessService(db))._process(
        "nodegarden/status_node/status",
        json.dumps({"runtime_mode": "continuous"}).encode(),
    )

    row = status(db, "status_node")
    assert row["last_seen_at"] != "2026-01-01T00:00:00Z"
    assert row["runtime_mode"] == "continuous"
    assert row["runtime_mode_observed_at"] == row["last_seen_at"]
    assert row["connectivity_status"] == "online"
