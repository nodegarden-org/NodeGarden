import json
import shutil
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.analog_scaling.session import AnalogScalingManager
from nodegarden.api.nodes import delete_node
from nodegarden.calibration.session import SessionManager
from nodegarden.camera.image_fetcher import ImageFetcher
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.service import create_command
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion.processor import IngestionProcessor
from nodegarden.ingestion.sqlite_writer import update_runtime_state_with_changes
from nodegarden.init import influxdb_bootstrap, migrate
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.liveness.inventory import build_expected_measurement_inventory
from nodegarden.onboarding.discovery_handler import DiscoveryHandler


NOW = "2026-08-09T12:00:00Z"


class RecordingWS:
    def __init__(self, db=None):
        self.db = db
        self.calls = []
        self.active_at_emit = None

    def broadcast_sync(self, channel, event, payload):
        if event == "node_removed" and self.db is not None:
            self.active_at_emit = self.db.get_connection().execute(
                "SELECT 1 FROM nodes WHERE node_id = ? AND removed_at IS NULL",
                (payload["node_id"],),
            ).fetchone() is not None
        self.calls.append((channel, event, payload))


class Influx:
    def __init__(self, result=None):
        self.lines = []
        self.queries = []
        self.result = result or {"results": [{}]}

    def measurement_ref(self, name):
        return f'"db"."rp"."{name}"'

    def write_points(self, line):
        self.lines.append(line)
        return True

    def query(self, query):
        self.queries.append(query)
        return self.result


def database(tmp_path):
    path = str(tmp_path / "a5.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def add_node(db, node_id="hw1"):
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Reservoir', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        "INSERT INTO systems VALUES ('s1', 'g1', 'Hydro Loop', ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, system_id, provisioning_state,
            discovered_at, provisioned_at, created_at, updated_at
        ) VALUES (?, 'Reservoir Sensor', 'g1', 's1', 'provisioned', ?, ?, ?, ?)
        """,
        (node_id, NOW, NOW, NOW, NOW),
    )
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id = ?", (node_id,)
    ).fetchone()
    generation = node["registration_generation"]
    conn.execute(
        """INSERT INTO node_runtime_state (
            node_id, last_seen_at, connectivity_status, created_at, updated_at
        ) VALUES (?, ?, 'online', ?, ?)""",
        (node_id, NOW, NOW, NOW),
    )
    config = {
        "power_policy": "wired",
        "devices": {"ph_1": {"type": "analog_ph"}},
        "intervals": {"ph_1": 60},
        "camera": None,
    }
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
        (node_id, json.dumps(config), NOW),
    )
    conn.execute(
        """INSERT INTO node_config_state (
            node_id, desired_config_version, last_sent_config_version,
            last_applied_config_version, sync_status, confirmation_source,
            created_at, updated_at
        ) VALUES (?, 1, 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
        (node_id, NOW, NOW),
    )
    return generation


def request(ws=None, sessions=None, scaling=None):
    state = SimpleNamespace()
    if ws is not None:
        state.ws_manager = ws
    if sessions is not None:
        state.calibration_sessions = sessions
    if scaling is not None:
        state.analog_scaling = scaling
    return SimpleNamespace(app=SimpleNamespace(state=state))


def add_retained_evidence(db, tmp_path, generation):
    conn = db.get_connection()
    pending = create_command(conn, "hw1", "config", config_version=1)
    completed = create_command(
        conn, "hw1", "calibrate", payload={"device": "ph_1"}
    )
    conn.execute(
        """UPDATE node_commands SET delivery_status='completed',
           ack_status='started', last_sent_at=?, acked_at=?, terminal_at=?
           WHERE command_id=?""",
        (NOW, NOW, NOW, completed["command_id"]),
    )
    conn.execute(
        """INSERT INTO calibration_records
           (calibration_id, node_id, device_id, sensor_class, slope, offset, status, calibrated_at, created_at) VALUES
           ('cal_active','hw1','ph_1','analog_ph',1.0,0.0,'active',?,?)""",
        (NOW, NOW),
    )
    conn.execute(
        """INSERT INTO calibration_records
           (calibration_id, node_id, device_id, sensor_class, slope, offset, status, calibrated_at, created_at) VALUES
           ('cal_pending','hw1','ec_1','analog_ec',1.0,0.0,'pending_apply',?,?)""",
        (NOW, NOW),
    )
    conn.execute(
        "INSERT INTO calibration_sample_sets VALUES "
        "('ss1','cal_pending','[]','{}',?)",
        (NOW,),
    )
    for rule_id, scope_type, scope_id, enabled in (
        ("direct_on", "node", "hw1", 1),
        ("direct_off", "node", "hw1", 0),
        ("garden_rule", "garden", "g1", 1),
        ("system_rule", "system", "s1", 1),
        ("global_rule", "global", None, 1),
    ):
        conn.execute(
            """INSERT INTO alert_rules (
                alert_rule_id,name,measurement_id,severity,operator,
                threshold_value,scope_type,scope_id,enabled,created_at,updated_at
            ) VALUES (?,?,'ph_1','warning','gt',7.5,?,?,?, ?, ?)""",
            (rule_id, rule_id, scope_type, scope_id, enabled, NOW, NOW),
        )
    conn.execute(
        """INSERT INTO alert_events (
            alert_event_id,alert_rule_id,node_id,measurement_id,alert_type,
            severity,title,trigger_value,lifecycle_status,triggered_at,
            last_triggered_at,created_at
        ) VALUES ('ae1','direct_on','hw1','ph_1','threshold','warning',
                  'pH high',8.0,'open',?,?,?)""",
        (NOW, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO node_events (
            event_id,node_id,category,severity,event_code,message,
            occurred_at,created_at
        ) VALUES ('evt1','hw1','connectivity','info','online','Online',?,?)""",
        (NOW, NOW),
    )
    image = tmp_path / "snapshot.jpg"
    video = tmp_path / "timelapse.mp4"
    image.write_bytes(b"jpeg")
    video.write_bytes(b"video")
    conn.execute(
        """INSERT INTO camera_snapshots (
            snapshot_id,node_id,trigger_type,fetch_status,file_path,file_size,
            mime_type,captured_at,stored_at,created_at
        ) VALUES ('snap1','hw1','scheduled','stored',?,4,'image/jpeg',?,?,?)""",
        (str(image), NOW, NOW, NOW),
    )
    conn.execute(
        """INSERT INTO timelapse_assets (
            timelapse_id,node_id,garden_id,time_range_start,time_range_end,
            file_path,file_size,render_status,created_at,updated_at
        ) VALUES ('tl1','hw1','g1','2026-08-09T10:00:00Z',
                  '2026-08-09T11:00:00Z',?,5,'completed',?,?)""",
        (str(video), NOW, NOW),
    )
    conn.execute(
        """INSERT INTO journal_entries (
            entry_id,client_request_id,request_fingerprint,subtype,title,
            effective_date,time_precision,timezone,scope_type,scope_id_snapshot,
            garden_id_snapshot,garden_name_snapshot,node_id_snapshot,
            node_name_snapshot,node_generation_snapshot,created_at,updated_at
        ) VALUES ('je1','req1','fp1','note','Evidence','2026-08-09','date',
                  'UTC','node','hw1','g1','Reservoir','hw1',
                  'Reservoir Sensor',?,?,?)""",
        (generation, NOW, NOW),
    )
    return pending["command_id"], completed["command_id"], image, video


def test_golden_remove_retains_history_and_cleans_active_ownership(tmp_path):
    """Removal keeps the grow's evidence and destroys only the Camera media.

    The two halves are deliberately asymmetrical. Readings, journal entries,
    alert episodes, commands and calibration sample sets are the record of a
    grow and keep their existing retention. Camera snapshots and timelapses
    are the bulk of what a hub stores and are the reason people delete a node,
    so they go — and because nothing can reach them once the registration
    ends, leaving them behind would be the silent orphan the storage
    invariant forbids.
    """
    db = database(tmp_path)
    generation = add_node(db)
    pending_id, completed_id, image, video = add_retained_evidence(
        db, tmp_path, generation
    )
    conn = db.get_connection()
    sent = create_command(conn, "hw1", "ota", payload={"version": "1.2.3"})
    conn.execute(
        "UPDATE node_commands SET delivery_status='sent',last_sent_at=? "
        "WHERE command_id=?", (NOW, sent["command_id"]),
    )
    failed = create_command(conn, "hw1", "find", payload={})
    conn.execute(
        "UPDATE node_commands SET delivery_status='failed',failure_reason='timeout',"
        "terminal_at=? WHERE command_id=?", (NOW, failed["command_id"]),
    )
    retry = create_command(
        conn, "hw1", "find", payload={},
        retry_of_command_id=failed["command_id"],
    )
    superseded = create_command(conn, "hw1", "on_demand", payload={})
    conn.execute(
        "UPDATE node_commands SET delivery_status='superseded',terminal_at=? "
        "WHERE command_id=?", (NOW, superseded["command_id"]),
    )
    sleep_intent = create_command(conn, "hw1", "sleep", payload={})
    sessions = SessionManager()
    sessions.create("hw1", "ph_1", "analog_ph", "session_cmd", generation)
    scaling = AnalogScalingManager()
    scaling.capture("hw1", "ph_1", "dry", 100, NOW, generation)
    ws = RecordingWS(db)

    delete_node("hw1", request(ws, sessions, scaling), db)
    conn = db.get_connection()

    assert conn.execute(
        "SELECT 1 FROM nodes WHERE node_id='hw1' AND removed_at IS NULL"
    ).fetchone() is None
    assert conn.execute(
        "SELECT COUNT(*) FROM node_runtime_state WHERE node_id='hw1'"
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM node_config_state WHERE node_id='hw1'"
    ).fetchone()[0] == 0
    pending = conn.execute(
        "SELECT delivery_status,failure_reason FROM node_commands WHERE command_id=?",
        (pending_id,),
    ).fetchone()
    assert tuple(pending) == ("failed", "node_removed")
    assert conn.execute(
        "SELECT delivery_status FROM node_commands WHERE command_id=?",
        (completed_id,),
    ).fetchone()[0] == "completed"
    assert conn.execute(
        "SELECT delivery_status FROM node_commands WHERE command_id=?",
        (sent["command_id"],),
    ).fetchone()[0] == "failed"
    assert conn.execute(
        "SELECT delivery_status,retry_of_command_id FROM node_commands "
        "WHERE command_id=?", (retry["command_id"],),
    ).fetchone()[:] == ("failed", failed["command_id"])
    assert conn.execute(
        "SELECT delivery_status FROM node_commands WHERE command_id=?",
        (failed["command_id"],),
    ).fetchone()[0] == "failed"
    assert conn.execute(
        "SELECT delivery_status FROM node_commands WHERE command_id=?",
        (superseded["command_id"],),
    ).fetchone()[0] == "superseded"
    assert conn.execute(
        "SELECT delivery_status FROM node_commands WHERE command_id=?",
        (sleep_intent["command_id"],),
    ).fetchone()[0] == "failed"
    assert conn.execute(
        "SELECT status FROM calibration_records WHERE calibration_id='cal_pending'"
    ).fetchone()[0] == "invalid"
    assert conn.execute(
        "SELECT COUNT(*) FROM calibration_sample_sets"
    ).fetchone()[0] == 1
    assert {
        row[0] for row in conn.execute("SELECT alert_rule_id FROM alert_rules")
    } == {"garden_rule", "system_rule", "global_rule"}
    event = conn.execute(
        "SELECT alert_rule_id,generation_id FROM alert_events WHERE alert_event_id='ae1'"
    ).fetchone()
    assert event[0] is None and event[1] == generation
    assert conn.execute("SELECT COUNT(*) FROM node_events").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0] == 1
    # Camera media is the one history a deletion takes with it, files and all.
    assert conn.execute("SELECT COUNT(*) FROM camera_snapshots").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM timelapse_assets").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM timelapse_snapshot_leases"
    ).fetchone()[0] == 0
    assert not image.exists() and not video.exists()
    assert not sessions.has_active("hw1")
    assert scaling.get("hw1", "ph_1", generation) is None
    assert ws.active_at_emit is False
    assert ws.calls[-1][1] == "node_removed"
    history = conn.execute(
        "SELECT node_name,garden_name,removed_at FROM node_lifecycle_history "
        "WHERE generation_id=?", (generation,)
    ).fetchone()
    assert history[0:2] == ("Reservoir Sensor", "Reservoir")
    assert history[2] is not None


def test_golden_reassociation_rejects_g1_ack_and_ingress(tmp_path):
    db = database(tmp_path)
    g1 = add_node(db)
    pending = create_command(
        db.get_connection(), "hw1", "config", config_version=1
    )
    db.get_connection().execute(
        "UPDATE node_commands SET delivery_status='sent',last_sent_at=? "
        "WHERE command_id=?", (NOW, pending["command_id"]),
    )
    delete_node("hw1", request(), db)

    DiscoveryHandler(db)._process(
        "nodegarden/unprovisioned/hw1/hardware_info",
        json.dumps({"chip_model": "ESP32", "camera_module": False}).encode(),
    )
    conn = db.get_connection()
    active = conn.execute(
        "SELECT * FROM nodes WHERE node_id='hw1' AND removed_at IS NULL"
    ).fetchone()
    g2 = active["registration_generation"]
    assert g2 != g1
    assert active["generation_required"] == 1
    before = dict(conn.execute(
        "SELECT * FROM node_config_state WHERE node_id='hw1'"
    ).fetchone())

    AckHandler(db)._process(
        "nodegarden/hw1/status",
        json.dumps({
            "cmd": "config", "command_id": pending["command_id"],
            "status": "applied", "config_version": 1,
            "node_generation": g1,
        }).encode(),
    )
    assert dict(conn.execute(
        "SELECT * FROM node_config_state WHERE node_id='hw1'"
    ).fetchone()) == before

    influx = Influx()
    processor = IngestionProcessor(db, influx)
    base_payload = {"value": 6.8, "unit": "pH", "ts": 1786276800}
    processor._process(
        "nodegarden/hw1/ph_1",
        json.dumps({**base_payload, "node_generation": g1}).encode(),
    )
    assert influx.lines == []
    processor._process(
        "nodegarden/hw1/ph_1",
        json.dumps({**base_payload, "node_generation": g2}).encode(),
    )
    assert len(influx.lines) == 1
    assert f"registration_generation={g2}" in influx.lines[0]
    assert f"registration_generation={g1}" not in influx.lines[0]


@pytest.mark.parametrize("boundary", ["influx", "rule_write", "sensor_error"])
def test_ingress_cannot_transfer_inflight_evidence_to_replacement(tmp_path, monkeypatch, boundary):
    db = database(tmp_path)
    g1 = add_node(db)
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO alert_rules (
            alert_rule_id, name, measurement_id, severity, operator,
            threshold_value, scope_type, enabled, notify, created_at, updated_at
        ) VALUES ('upper', 'High pH', 'ph_1', 'critical', 'gt', 7.5,
                  'global', 1, 0, ?, ?)""", (NOW, NOW)
    )

    def replace_registration(*_args):
        delete_node("hw1", request(), db)
        DiscoveryHandler(db)._process(
            "nodegarden/unprovisioned/hw1/hardware_info", b'{"chip_model":"ESP32"}'
        )
        conn.execute(
            "UPDATE nodes SET garden_id='g1', provisioning_state='provisioned' "
            "WHERE node_id='hw1'"
        )

    influx = Influx()
    liveness = None
    payload = {"value": 8.1, "unit": "pH"}
    if boundary == "influx":
        influx.write_points = replace_registration
    elif boundary == "sensor_error":
        payload = {"error": "read_failed"}
        liveness = SimpleNamespace(evaluate_node=replace_registration)
    else:
        transaction = db.transaction

        def replace_before_first_write():
            monkeypatch.setattr(db, "transaction", transaction)
            replace_registration()
            return transaction()

        monkeypatch.setattr(db, "transaction", replace_before_first_write)

    def send(processor, generation):
        processor._process(
            "nodegarden/hw1/ph_1",
            json.dumps({**payload, "node_generation": generation, "ts": 1786276800}).encode(),
        )

    send(IngestionProcessor(db, influx, alert_evaluator=AlertEvaluator(db),
                            liveness_service=liveness), g1)
    g2 = conn.execute("SELECT registration_generation FROM nodes WHERE node_id='hw1'").fetchone()[0]
    assert g1 != g2
    errors = "SELECT generation_id FROM node_events WHERE category='sensor'"
    alerts = "SELECT generation_id FROM alert_events"
    assert conn.execute(errors).fetchall() == []
    assert conn.execute(alerts).fetchall() == []

    send(IngestionProcessor(db, Influx(), alert_evaluator=AlertEvaluator(db)), g2)
    query = errors if boundary == "sensor_error" else alerts
    assert [row[0] for row in conn.execute(query)] == [g2]


def test_g2_inventory_query_cannot_inherit_g1_latest_reading(tmp_path):
    db = database(tmp_path)
    add_node(db)
    delete_node("hw1", request(), db)
    DiscoveryHandler(db)._process(
        "nodegarden/unprovisioned/hw1/hardware_info", b'{"chip_model":"ESP32"}'
    )
    conn = db.get_connection()
    conn.execute(
        "UPDATE nodes SET name='G2 Sensor',garden_id='g1',"
        "provisioning_state='provisioned',provisioned_at=?,updated_at=? "
        "WHERE node_id='hw1'", (NOW, NOW),
    )
    g2 = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='hw1'"
    ).fetchone()[0]
    config = {
        "power_policy": "wired",
        "devices": {"ph_1": {"type": "analog_ph"}},
        "intervals": {"ph_1": 60}, "camera": None,
    }
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES ('hw1',2,?,'onboarding',?)",
        (json.dumps(config), NOW),
    )
    conn.execute(
        """UPDATE node_config_state SET desired_config_version=2,
           last_sent_config_version=2,last_applied_config_version=2,
           sync_status='in_sync',confirmation_source='cmd_ack',updated_at=?
           WHERE node_id='hw1'""", (NOW,),
    )
    influx = Influx()
    inventory = build_expected_measurement_inventory(
        conn, influx, node_ids=["hw1"]
    )
    assert inventory["items"][0]["has_reported"] is False
    query = influx.queries[0]
    assert f'"registration_generation" = \'{g2}\'' in query
    assert '"registration_generation" = \'\'' not in query


def test_stale_runtime_writer_and_camera_callback_cannot_touch_g2(tmp_path):
    db = database(tmp_path)
    g1 = add_node(db)
    delete_node("hw1", request(), db)
    DiscoveryHandler(db)._process(
        "nodegarden/unprovisioned/hw1/hardware_info",
        b'{"chip_model":"ESP32","camera_module":true}',
    )
    conn = db.get_connection()
    g2 = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='hw1'"
    ).fetchone()[0]
    before = dict(conn.execute(
        "SELECT * FROM node_runtime_state WHERE node_id='hw1'"
    ).fetchone())

    stale = update_runtime_state_with_changes(
        conn,
        "hw1",
        {"runtime_mode": "safe_mode", "fw_version": "g1-late"},
        NOW,
        g1,
    )
    assert stale.node_exists is False
    assert dict(conn.execute(
        "SELECT * FROM node_runtime_state WHERE node_id='hw1'"
    ).fetchone()) == before
    assert conn.execute(
        "SELECT COUNT(*) FROM node_events WHERE generation_id=?", (g2,)
    ).fetchone()[0] == 0

    fetcher = ImageFetcher(db, None, str(tmp_path / "new_snapshots"))
    fetcher._fetch_and_store(
        "hw1", {"ip": "127.0.0.1", "ts": 1786276800}, g1
    )
    assert conn.execute(
        "SELECT COUNT(*) FROM camera_snapshots WHERE generation_id=?", (g2,)
    ).fetchone()[0] == 0
    assert not (tmp_path / "new_snapshots").exists()


def test_remove_transaction_failure_emits_nothing(tmp_path):
    class FailingDB:
        @contextmanager
        def transaction(self):
            raise RuntimeError("write failed")
            yield

    ws = RecordingWS()
    with pytest.raises(RuntimeError, match="write failed"):
        delete_node("hw1", request(ws), FailingDB())
    assert ws.calls == []


def test_post_commit_cleanup_and_event_failures_do_not_undo_remove(tmp_path):
    class FailingCleanup:
        def destroy(self, node_id):
            raise RuntimeError("session cleanup failed")

        def clear_node(self, node_id):
            raise RuntimeError("scaling cleanup failed")

    class FailingWS:
        def broadcast_sync(self, channel, event, payload):
            raise RuntimeError("event failed")

    db = database(tmp_path)
    add_node(db)
    cleanup = FailingCleanup()
    delete_node("hw1", request(FailingWS(), cleanup, cleanup), db)

    assert db.get_connection().execute(
        "SELECT removed_at FROM nodes WHERE node_id='hw1'"
    ).fetchone()[0] is not None


def test_migration_assigns_stable_generation_once(tmp_path):
    db = database(tmp_path)
    first = add_node(db)
    db.close()
    run_migrations(str(tmp_path / "a5.db"))
    reopened = SQLiteManager(str(tmp_path / "a5.db"))
    row = reopened.get_connection().execute(
        "SELECT registration_generation FROM nodes WHERE node_id='hw1'"
    ).fetchone()
    assert row[0] == first
    assert reopened.get_connection().execute(
        "SELECT COUNT(*) FROM node_lifecycle_history WHERE node_id='hw1'"
    ).fetchone()[0] == 1


def test_migration_upgrades_a4_rows_without_losing_history(tmp_path, monkeypatch):
    source_dir = migrate.MIGRATIONS_DIR
    a4_dir = tmp_path / "a4_migrations"
    a4_dir.mkdir()
    for migration_file in sorted(source_dir.glob("00[1-5]_*.sql")):
        shutil.copy2(migration_file, a4_dir / migration_file.name)

    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", a4_dir)
    db_path = str(tmp_path / "upgrade.db")
    migrate.run_migrations(db_path)
    # No run_seed here: seed.py writes today's board_profiles columns, which an
    # A4 schema does not have yet. This test is about migration 006 upgrading
    # existing node rows, and needs no reference data to do it.
    db = SQLiteManager(db_path)
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Reservoir', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, provisioning_state,
            discovered_at, provisioned_at, created_at, updated_at
        ) VALUES ('hw1', 'Reservoir Sensor', 'g1', 'provisioned', ?, ?, ?, ?)
        """,
        (NOW, NOW, NOW, NOW),
    )
    config = json.dumps({
        "power_policy": "wired",
        "devices": {"ph_1": {"type": "analog_ph"}},
        "intervals": {"ph_1": 60},
        "camera": None,
    })
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES ('hw1', 1, ?, 'onboarding', ?)",
        (config, NOW),
    )
    conn.execute(
        """
        INSERT INTO node_commands (
            command_id, node_id, cmd_type, config_version, created_at
        ) VALUES ('cmd1', 'hw1', 'config', 1, ?)
        """,
        (NOW,),
    )
    db.close()

    shutil.copy2(
        source_dir / "006_node_lifecycle_integrity.sql",
        a4_dir / "006_node_lifecycle_integrity.sql",
    )
    migrate.run_migrations(db_path)
    upgraded = SQLiteManager(db_path)
    conn = upgraded.get_connection()
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='hw1'"
    ).fetchone()[0]

    assert generation
    assert conn.execute(
        "SELECT generation_id FROM node_commands WHERE command_id='cmd1'"
    ).fetchone()[0] == generation
    assert conn.execute(
        "SELECT generation_id FROM node_config_revision_lifecycles "
        "WHERE node_id='hw1' AND config_version=1"
    ).fetchone()[0] == generation
    assert conn.execute(
        "SELECT node_name FROM node_lifecycle_history WHERE generation_id=?",
        (generation,),
    ).fetchone()[0] == "Reservoir Sensor"
    assert conn.execute(
        "SELECT COUNT(*) FROM node_commands WHERE command_id='cmd1'"
    ).fetchone()[0] == 1


def test_influx_bootstrap_separates_legacy_and_generation_aggregates(monkeypatch):
    queries = []
    monkeypatch.setattr(
        influxdb_bootstrap,
        "_influx_query_with_retry",
        lambda url, query: queries.append(query) or {"results": [{}]},
    )

    def fake_query(url, query):
        queries.append(query)
        if query == "SHOW CONTINUOUS QUERIES":
            return {
                "results": [{"series": [{
                    "name": "nodegarden",
                    "columns": ["name", "query"],
                    "values": [
                        ["cq_sensor_15m", "old"],
                        ["cq_diagnostics_1h_a4", "old"],
                        ["cq_battery_1h_a4", "old"],
                    ],
                }]}]
            }
        return {"results": [{}]}

    monkeypatch.setattr(influxdb_bootstrap, "_influx_query", fake_query)
    influxdb_bootstrap.bootstrap_influxdb("http://influx", "nodegarden")
    joined = "\n".join(queries)

    assert joined.count("DROP CONTINUOUS QUERY") == 3
    assert joined.count('WHERE "registration_generation" = \'\'') == 3
    assert joined.count('WHERE "registration_generation" != \'\'') == 3
    assert 'GROUP BY time(15m), "node_id", "measurement_id", "unit",' in joined
    assert '"power_policy", "registration_generation"' in joined
