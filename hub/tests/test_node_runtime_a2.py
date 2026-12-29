import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from nodegarden.commands.ack_handler import AckHandler
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion.processor import IngestionProcessor
from nodegarden.ingestion.sqlite_writer import update_runtime_state_with_changes
from nodegarden.init import migrate
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.node_detail.service import (
    build_node_assessment,
    build_node_snapshot,
)
from nodegarden.runtime.schedule import derive_expected_contact_schedule
from test_node_detail_a1 import FakeInflux, Sessions, add_node, config


T1 = "2026-08-09T10:00:00Z"
T2 = "2026-08-09T10:05:00Z"


class FakeWebSockets:
    def __init__(self):
        self.events = []

    def broadcast_sync(self, channel, event, payload):
        self.events.append((channel, event, payload))


class SinkInflux:
    def __init__(self):
        self.lines = []

    def write_points(self, line):
        self.lines.append(line)


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    now = "2026-08-01T00:00:00Z"
    manager.get_connection().execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (now, now),
    )
    return manager


def runtime_row(db, node_id="n1"):
    return db.get_connection().execute(
        "SELECT * FROM node_runtime_state WHERE node_id = ?", (node_id,)
    ).fetchone()


def test_migration_004_upgrades_existing_runtime_rows(monkeypatch, tmp_path):
    source = Path(migrate.__file__).parent / "migrations"
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for version in ("001", "002", "003"):
        shutil.copy(next(source.glob(f"{version}_*.sql")), migrations)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", migrations)
    db_path = str(tmp_path / "upgrade.db")
    migrate.run_migrations(db_path)

    manager = SQLiteManager(db_path)
    conn = manager.get_connection()
    now = "2026-08-01T00:00:00Z"
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (now, now),
    )
    conn.execute(
        """INSERT INTO nodes (
               node_id, name, garden_id, provisioning_state,
               discovered_at, created_at, updated_at
           ) VALUES ('n1', 'Node', 'g1', 'provisioned', ?, ?, ?)""",
        (now, now, now),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (
               node_id, connectivity_status, ip, runtime_mode,
               battery_voltage, battery_percent, created_at, updated_at
           ) VALUES ('n1', 'online', '192.0.2.5', 'continuous',
                     3.8, 40, ?, ?)""",
        (now, now),
    )
    manager.close()

    shutil.copy(next(source.glob("004_*.sql")), migrations)
    migrate.run_migrations(db_path)
    migrate.run_migrations(db_path)
    upgraded = SQLiteManager(db_path)
    conn = upgraded.get_connection()
    row = conn.execute(
        "SELECT * FROM node_runtime_state WHERE node_id = 'n1'"
    ).fetchone()

    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 4
    assert row["ip"] == "192.0.2.5"
    assert row["runtime_mode"] == "continuous"
    assert row["battery_voltage"] == 3.8
    assert row["battery_percent"] == 40
    assert row["ip_observed_at"] is None
    assert row["runtime_mode_observed_at"] is None
    assert row["battery_percent_observed_at"] is None
    conn.execute(
        "UPDATE node_runtime_state SET battery_percent = NULL WHERE node_id = 'n1'"
    )
    assert conn.execute(
        "SELECT battery_voltage, battery_percent FROM node_runtime_state"
    ).fetchone()[:] == (3.8, None)


def test_sparse_runtime_facts_retain_values_and_own_observation_times(db):
    add_node(db, power_policy=None, runtime_mode=None)
    conn = db.get_connection()

    first = update_runtime_state_with_changes(conn, "n1", {
        "battery": {"voltage": 3.91, "percent": 74},
        "usb_present": True,
        "fw_version": "1.0.0",
        "fw_build_hash": "aaa111",
        "diagnostics": {"heap_free": 100_000, "heap_min": 90_000},
    }, T1)
    second = update_runtime_state_with_changes(conn, "n1", {
        "runtime_mode": "safe_mode",
        "diagnostics": {"watchdog_resets": 6},
    }, T2)
    row = runtime_row(db)

    assert first.node_exists and second.node_exists
    assert row["battery_percent"] == 74
    assert row["battery_percent_observed_at"] == T1
    assert row["battery_voltage_observed_at"] == T1
    assert row["usb_present"] == 1
    assert row["usb_present_observed_at"] == T1
    assert row["fw_version_observed_at"] == T1
    assert row["fw_build_hash_observed_at"] == T1
    assert row["diag_heap_free_observed_at"] == T1
    assert row["diag_heap_min_observed_at"] == T1
    assert row["diag_watchdog_resets_observed_at"] == T2
    assert row["runtime_mode_observed_at"] == T2


def test_each_new_sparse_fact_does_not_refresh_a_sibling(db):
    add_node(db, power_policy=None, runtime_mode=None)
    conn = db.get_connection()
    update_runtime_state_with_changes(conn, "n1", {
        "battery": {"percent": 50},
        "usb_present": False,
        "fw_build_hash": "build-a",
        "diagnostics": {"i2c_resets": 2, "mqtt_reconnects": 3},
    }, T1)
    update_runtime_state_with_changes(conn, "n1", {
        "battery": {"percent": 51},
        "fw_version": "2.0.0",
        "diagnostics": {"i2c_resets": 4},
    }, T2)
    row = runtime_row(db)

    assert row["battery_percent_observed_at"] == T2
    assert row["usb_present_observed_at"] == T1
    assert row["fw_version_observed_at"] == T2
    assert row["fw_build_hash_observed_at"] == T1
    assert row["diag_i2c_resets_observed_at"] == T2
    assert row["diag_mqtt_reconnects_observed_at"] == T1


def test_explicit_known_null_updates_only_its_fact(db):
    add_node(db, power_policy=None, runtime_mode=None)
    conn = db.get_connection()
    update_runtime_state_with_changes(conn, "n1", {
        "battery": {"voltage": 3.8, "percent": 40},
        "safe_mode_reason_code": "boot_loop",
    }, T1)
    update_runtime_state_with_changes(conn, "n1", {
        "battery": {"percent": None},
    }, T2)
    row = runtime_row(db)

    assert row["battery_percent"] is None
    assert row["battery_percent_observed_at"] == T2
    assert row["battery_voltage"] == 3.8
    assert row["battery_voltage_observed_at"] == T1
    assert row["safe_mode_reason_code"] == "boot_loop"
    assert row["safe_mode_reason_code_observed_at"] == T1


def test_invalid_fact_is_ignored_without_refreshing_or_nulling(db):
    add_node(db, power_policy=None, runtime_mode=None)
    conn = db.get_connection()
    update_runtime_state_with_changes(conn, "n1", {
        "rssi": -60,
        "battery": {"percent": 80},
    }, T1)
    update_runtime_state_with_changes(conn, "n1", {
        "rssi": "strong",
        "battery": {"percent": 101},
    }, T2)
    row = runtime_row(db)

    assert row["last_rssi"] == -60
    assert row["last_rssi_observed_at"] == T1
    assert row["battery_percent"] == 80
    assert row["battery_percent_observed_at"] == T1


def test_snapshot_projects_field_exact_runtime_observations(db):
    add_node(db, power_policy=None, runtime_mode=None)
    update_runtime_state_with_changes(db.get_connection(), "n1", {
        "ip": "192.0.2.20",
        "rssi": -67,
        "fw_version": "2.1.0",
        "fw_build_hash": "abc123",
        "power_policy": "battery",
        "runtime_mode": "safe_mode",
        "usb_present": None,
        "battery": {"voltage": 3.7, "percent": None},
        "safe_mode_reason_code": None,
        "safe_mode_entered_at": "2026-08-09T09:59:00Z",
        "diagnostics": {"heap_free": None, "i2c_resets": 2},
    }, T1)

    snapshot = build_node_snapshot(db.get_connection(), "n1")
    assert snapshot.ip == "192.0.2.20"
    assert snapshot.ip_observed_at.isoformat() == "2026-08-09T10:00:00+00:00"
    assert snapshot.fw_version_observed_at == snapshot.fw_build_hash_observed_at
    assert snapshot.usb_present is None
    assert snapshot.usb_present_observed_at is not None
    assert snapshot.battery_percent is None
    assert snapshot.battery_percent_observed_at is not None
    assert snapshot.safe_mode_reason_code is None
    assert snapshot.safe_mode_reason_code_observed_at is not None
    assert snapshot.safe_mode_entered_at.isoformat() == "2026-08-09T09:59:00+00:00"
    assert snapshot.safe_mode_entered_at_observed_at is not None
    assert snapshot.diagnostics.heap_free is None
    assert snapshot.diagnostics.heap_free_observed_at is not None
    assert snapshot.diagnostics.i2c_resets == 2


def test_sleep_truth_has_no_battery_or_power_policy_alias():
    continuous = derive_expected_contact_schedule(
        power_policy="wired", runtime_mode="continuous", sleep_phase="awake"
    )
    battery = derive_expected_contact_schedule(
        power_policy="battery", runtime_mode=None, sleep_phase=None
    )

    assert continuous.sleep_schedule == "not_expected"
    assert continuous.sleep_phase == "awake"
    assert continuous.expected_contact_interval_seconds is None
    assert continuous.next_expected_contact_at is None
    assert battery.sleep_schedule == "unknown"
    assert battery.sleep_phase == "unknown"
    assert battery.expected_contact_interval_seconds is None
    assert battery.next_expected_contact_at is None


def test_supported_scheduler_requires_nominal_interval_and_anchor():
    expected = derive_expected_contact_schedule(
        power_policy="battery",
        runtime_mode="sleep_cycle",
        sleep_phase="sleeping",
        periodic_scheduler_supported=True,
        nominal_interval_seconds=300,
        contact_anchor_at=T1,
    )
    no_anchor = derive_expected_contact_schedule(
        power_policy="battery",
        runtime_mode="sleep_cycle",
        sleep_phase="awake",
        periodic_scheduler_supported=True,
        nominal_interval_seconds=300,
    )

    assert expected.sleep_schedule == "expected"
    assert expected.sleep_phase == "sleeping"
    assert expected.expected_contact_interval_seconds == 300
    assert expected.next_expected_contact_at.isoformat() == (
        "2026-08-09T10:05:00+00:00"
    )
    assert no_anchor.expected_contact_interval_seconds == 300
    assert no_anchor.next_expected_contact_at is None


def test_assessment_battery_without_scheduler_remains_unknown(db):
    add_node(
        db,
        applied_config=config(
            {"soil_1": {"type": "analog_soil"}},
            power_policy="battery",
            intervals={"soil_1": 900},
        ),
        power_policy="battery",
        runtime_mode=None,
    )
    update_runtime_state_with_changes(
        db.get_connection(), "n1", {"sleep_phase": "awake"}, T1
    )
    result = build_node_assessment(
        db.get_connection(), FakeInflux(), Sessions(), "n1"
    )

    assert result.freshness.sleep_schedule == "unknown"
    assert result.freshness.sleep_phase == "unknown"
    assert result.freshness.expected_contact_interval_seconds is None
    assert result.freshness.next_expected_contact_at is None


def test_runtime_unknown_does_not_reduce_trust_with_fresh_reading(db):
    add_node(
        db,
        applied_config=config({"soil_1": {"type": "analog_soil"}}),
        power_policy=None,
        runtime_mode=None,
    )
    result = build_node_assessment(
        db.get_connection(),
        FakeInflux([{"measurement_id": "soil_1", "value": 50}]),
        Sessions(),
        "n1",
        generated_at=datetime(2026, 8, 9, 12, 0, tzinfo=timezone.utc),
    )

    assert result.freshness.sleep_schedule == "unknown"
    assert result.freshness.sleep_phase == "unknown"
    assert result.trust.status == "reliable"


@pytest.mark.parametrize(
    ("connectivity", "expected_trust"),
    [("online", "reliable"), ("stale", "attention"), ("offline", "unreliable")],
)
def test_unsupported_battery_sleep_phase_does_not_override_connectivity(
    db, connectivity, expected_trust
):
    add_node(
        db,
        applied_config=config({"soil_1": {"type": "analog_soil"}}),
        connectivity=connectivity,
        power_policy="battery",
        runtime_mode="sleep_cycle",
    )
    update_runtime_state_with_changes(
        db.get_connection(), "n1", {"sleep_phase": "sleeping"}, T1
    )
    result = build_node_assessment(
        db.get_connection(),
        FakeInflux([{"measurement_id": "soil_1", "value": 50}]),
        Sessions(),
        "n1",
        generated_at=datetime(2026, 8, 9, 12, 0, tzinfo=timezone.utc),
    )

    assert result.freshness.sleep_schedule == "unknown"
    assert result.freshness.sleep_phase == "unknown"
    assert result.freshness.connectivity_status == connectivity
    assert result.trust.status == expected_trust


def test_reported_safe_mode_is_unreliable_without_inferred_reason(db):
    add_node(
        db,
        applied_config=config({"soil_1": {"type": "analog_soil"}}),
        power_policy="wired",
        runtime_mode="continuous",
    )
    update_runtime_state_with_changes(db.get_connection(), "n1", {
        "runtime_mode": "safe_mode",
        "safe_mode_reason_code": None,
        "safe_mode_entered_at": T1,
        "diagnostics": {"watchdog_resets": 9},
    }, T1)
    result = build_node_assessment(
        db.get_connection(),
        FakeInflux([{"measurement_id": "soil_1", "value": 50}]),
        Sessions(),
        "n1",
        generated_at=datetime(2026, 8, 9, 12, 0, tzinfo=timezone.utc),
    )
    snapshot = build_node_snapshot(db.get_connection(), "n1")

    assert result.trust.status == "unreliable"
    assert result.trust.primary_reason.code == "safe_mode"
    assert result.completeness.status == "incomplete"
    assert snapshot.safe_mode_reason_code is None
    assert snapshot.safe_mode_entered_at is not None


def test_runtime_transition_emits_once_and_safe_mode_exit_reconciles(db):
    add_node(db, power_policy="wired", runtime_mode="continuous")
    ws = FakeWebSockets()
    handler = AckHandler(db, ws_manager=ws)
    safe = {
        "runtime_mode": "safe_mode",
        "safe_mode_reason_code": None,
        "safe_mode_entered_at": T1,
    }
    handler._process("nodegarden/n1/status", json.dumps(safe).encode())
    handler._process("nodegarden/n1/status", json.dumps(safe).encode())
    handler._process("nodegarden/n1/status", json.dumps({
        "runtime_mode": "continuous",
        "safe_mode_reason_code": None,
        "safe_mode_entered_at": None,
    }).encode())

    runtime_events = [event for event in ws.events if event[1] == "node_runtime_changed"]
    assert len(runtime_events) == 2
    assert all(event[0] == "nodes" for event in runtime_events)
    assert runtime_events[0][2]["runtime_mode"] == "safe_mode"
    assert runtime_events[1][2]["runtime_mode"] == "continuous"
    row = runtime_row(db)
    assert row["safe_mode_reason_code"] is None
    assert row["safe_mode_entered_at"] is None
    lifecycle = db.get_connection().execute(
        "SELECT event_code FROM node_events ORDER BY occurred_at, event_id"
    ).fetchall()
    assert sorted(item["event_code"] for item in lifecycle) == [
        "safe_mode_entered", "safe_mode_exited"
    ]


def test_diagnostics_and_battery_stay_sparse_on_data_channel(db):
    add_node(db, power_policy=None, runtime_mode=None)
    ws = FakeWebSockets()
    processor = IngestionProcessor(db, SinkInflux(), ws_manager=ws)
    processor._process("nodegarden/n1/soil_1", json.dumps({
        "rssi": -70,
        "diagnostics": {"heap_free": 99_000},
        "battery": {"percent": 70},
    }).encode())

    assert [event[1] for event in ws.events] == [
        "diagnostics_update", "battery_update"
    ]
    assert all(event[0] == "data:n1" for event in ws.events)
    assert "heap_min" not in ws.events[0][2]
    assert "voltage" not in ws.events[1][2]
    assert "node_runtime_changed" not in [event[1] for event in ws.events]
