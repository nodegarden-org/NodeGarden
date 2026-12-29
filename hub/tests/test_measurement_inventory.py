import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.liveness.inventory import (
    TelemetryUnavailableError,
    build_expected_measurement_inventory,
)


NOW = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)
CREATED = "2026-08-01T00:00:00Z"


def iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeInflux:
    def __init__(self, readings=()):
        self.readings = list(readings)
        self.query_count = 0

    @staticmethod
    def measurement_ref(name):
        return f'"nodegarden"."rp_raw"."{name}"'

    def query(self, _query):
        self.query_count += 1
        series = []
        for reading in self.readings:
            series.append({
                "tags": {
                    "node_id": reading["node_id"],
                    "measurement_id": reading["measurement_id"],
                    "unit": reading.get("unit", "unit"),
                },
                "columns": ["time", "value", "raw", "uncalibrated"],
                "values": [[
                    reading["time"], reading.get("value", 1), None, False
                ]],
            })
        return {"results": [{"series": series}]}


class CalibrationSessions:
    def __init__(self, sessions=None):
        self.sessions = sessions or {}

    def get(self, node_id):
        device_id = self.sessions.get(node_id)
        return SimpleNamespace(device_id=device_id) if device_id else None


def make_db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    db.get_connection().execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (CREATED, CREATED),
    )
    return db


def add_node(db, node_id, applied_config, *, desired_config=None,
             runtime_mode="continuous"):
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO nodes (
               node_id, name, garden_id, provisioning_state,
               discovered_at, created_at, updated_at
           ) VALUES (?, ?, 'g1', 'provisioned', ?, ?, ?)""",
        (node_id, node_id, CREATED, CREATED, CREATED),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (
               node_id, last_seen_at, connectivity_status, runtime_mode,
               created_at, updated_at
           ) VALUES (?, ?, 'online', ?, ?, ?)""",
        (node_id, iso(NOW), runtime_mode, CREATED, CREATED),
    )
    if applied_config is None:
        return
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
        (node_id, json.dumps(applied_config), CREATED),
    )
    desired_version = 1
    sync_status = "in_sync"
    if desired_config is not None:
        desired_version = 2
        sync_status = "pending_delivery"
        conn.execute(
            "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 2, ?, 'user_edit', ?)",
            (node_id, json.dumps(desired_config), CREATED),
        )
    conn.execute(
        """INSERT INTO node_config_state (
               node_id, desired_config_version, last_applied_config_version,
               sync_status, confirmation_source, created_at, updated_at
           ) VALUES (?, ?, 1, ?, 'cmd_ack', ?, ?)""",
        (node_id, desired_version, sync_status, CREATED, CREATED),
    )


def add_invalid_applied_revision(db, node_id, payload="{invalid-json"):
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
        (node_id, payload, CREATED),
    )
    conn.execute(
        """INSERT INTO node_config_state (
               node_id, desired_config_version, last_applied_config_version,
               sync_status, confirmation_source, created_at, updated_at
           ) VALUES (?, 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
        (node_id, CREATED, CREATED),
    )


def config(devices, intervals=None):
    return {
        "power_policy": "wired",
        "devices": devices,
        "intervals": intervals if intervals is not None else {
            device_id: 60 for device_id in devices
        },
        "camera": None,
    }


def inventory_by_id(result):
    return {item["measurement_id"]: item for item in result["items"]}


def test_applied_version_wins_and_canonical_outputs_are_expanded(tmp_path):
    db = make_db(tmp_path)
    applied = config({
        "soil_1": {"type": "analog_soil"},
        "air_2": {"type": "bme280"},
        "barometer_3": {"type": "bmp280"},
    })
    desired = config({"desired_only_1": {"type": "bh1750"}})
    add_node(db, "n1", applied, desired_config=desired)

    result = build_expected_measurement_inventory(
        db.get_connection(), FakeInflux(), now=NOW
    )
    items = inventory_by_id(result)

    assert set(items) == {
        "soil_1",
        "air_temp_2", "humidity_2", "pressure_2",
        "air_temp_3", "pressure_3",
    }
    assert "desired_only_1" not in items
    assert items["soil_1"]["device_id"] == "soil_1"
    assert {items[mid]["device_id"] for mid in (
        "air_temp_2", "humidity_2", "pressure_2"
    )} == {"air_2"}


def test_never_reported_and_error_only_measurements_are_preserved(tmp_path):
    db = make_db(tmp_path)
    add_node(
        db,
        "n1",
        config(
            {
                "soil_1": {"type": "analog_soil"},
                "ec_1": {"type": "analog_ec"},
            }
        ),
    )
    db.get_connection().execute(
        """INSERT INTO node_events (
               event_id, node_id, category, severity, event_code, message,
               details_json, occurred_at, created_at
           ) VALUES ('evt_error', 'n1', 'sensor', 'warning', 'read_failed',
                     'Sensor read failed: ec_1 (read_failed)', ?, ?, ?)""",
        (json.dumps({"measurement_id": "ec_1"}), iso(NOW), iso(NOW)),
    )

    items = inventory_by_id(build_expected_measurement_inventory(
        db.get_connection(), FakeInflux(), now=NOW
    ))

    assert {key: items["soil_1"][key] for key in (
        "node_id", "device_id", "measurement_id", "state", "has_reported",
        "last_reported_at", "threshold_seconds",
    )} == {
        "node_id": "n1",
        "device_id": "soil_1",
        "measurement_id": "soil_1",
        "state": "stale",
        "has_reported": False,
        "last_reported_at": None,
        "threshold_seconds": 240.0,
    }
    assert items["soil_1"]["first_reading"] == "overdue"
    assert items["soil_1"]["latest"] is None
    assert items["ec_1"]["state"] == "failed"
    assert items["ec_1"]["first_reading"] is None
    assert items["ec_1"]["has_reported"] is False
    assert items["ec_1"]["last_reported_at"] is None


def test_stale_and_missing_interval_unknown_are_retained(tmp_path):
    db = make_db(tmp_path)
    add_node(
        db,
        "n1",
        config(
            {
                "light_1": {"type": "bh1750"},
                "water_temp_1": {"type": "ds18b20"},
            },
            intervals={"light_1": 60},
        ),
    )
    readings = [
        {
            "node_id": "n1",
            "measurement_id": "light_1",
            "time": iso(NOW - timedelta(seconds=241)),
        },
        {
            "node_id": "n1",
            "measurement_id": "water_temp_1",
            "time": iso(NOW),
        },
    ]

    items = inventory_by_id(build_expected_measurement_inventory(
        db.get_connection(), FakeInflux(readings), now=NOW
    ))

    assert items["light_1"]["state"] == "stale"
    assert items["light_1"]["has_reported"] is True
    assert items["water_temp_1"]["state"] == "unknown"
    assert items["water_temp_1"]["threshold_seconds"] is None


def test_calibration_and_safe_mode_make_expected_outputs_unknown(tmp_path):
    db = make_db(tmp_path)
    air_config = config({"air_1": {"type": "bme280"}})
    add_node(db, "calibrating", air_config)
    add_node(db, "safe", air_config, runtime_mode="safe_mode")
    readings = []
    for node_id in ("calibrating", "safe"):
        for measurement_id in ("air_temp_1", "humidity_1", "pressure_1"):
            readings.append({
                "node_id": node_id,
                "measurement_id": measurement_id,
                "time": iso(NOW),
            })

    result = build_expected_measurement_inventory(
        db.get_connection(),
        FakeInflux(readings),
        CalibrationSessions({"calibrating": "air_1"}),
        now=NOW,
    )
    states = {
        (item["node_id"], item["measurement_id"]): item["state"]
        for item in result["items"]
    }

    assert set(states.values()) == {"unknown"}
    assert len(states) == 6


def test_inventory_uses_one_influx_query_for_multiple_nodes(tmp_path):
    db = make_db(tmp_path)
    applied = config({"soil_1": {"type": "analog_soil"}})
    add_node(db, "n1", applied)
    add_node(db, "n2", applied)
    influx = FakeInflux()

    result = build_expected_measurement_inventory(
        db.get_connection(), influx, now=NOW
    )

    assert influx.query_count == 1
    assert {
        (item["node_id"], item["measurement_id"])
        for item in result["items"]
    } == {("n1", "soil_1"), ("n2", "soil_1")}


def test_node_coverage_distinguishes_loaded_missing_and_invalid_applied_config(
    tmp_path,
):
    db = make_db(tmp_path)
    add_node(db, "loaded", config({"soil_1": {"type": "analog_soil"}}))
    add_node(db, "missing", None)
    add_node(db, "invalid", None)
    add_invalid_applied_revision(db, "invalid")

    result = build_expected_measurement_inventory(
        db.get_connection(), FakeInflux(), now=NOW
    )
    coverage = {fact["node_id"]: fact for fact in result["node_coverage"]}

    assert {
        node_id: {
            "node_id": fact["node_id"],
            "applied_revision_present": fact["applied_revision_present"],
            "applied_config_loaded": fact["applied_config_loaded"],
        }
        for node_id, fact in coverage.items()
    } == {
        "loaded": {
            "node_id": "loaded",
            "applied_revision_present": True,
            "applied_config_loaded": True,
        },
        "missing": {
            "node_id": "missing",
            "applied_revision_present": False,
            "applied_config_loaded": False,
        },
        "invalid": {
            "node_id": "invalid",
            "applied_revision_present": True,
            "applied_config_loaded": False,
        },
    }


@pytest.mark.parametrize(("power", "seconds"), [("wired", 300), ("battery", 480)])
def test_first_deadline_tracks_applied_cadence_and_not_reconnect(tmp_path, power, seconds):
    db = make_db(tmp_path)
    conn = db.get_connection()
    applied = config({"air_1": {"type": "bme280"}})
    applied["power_policy"] = power
    mode = "sleep_cycle" if power == "battery" else "continuous"
    add_node(db, "n1", applied, runtime_mode=mode)
    conn.execute("UPDATE hub_settings SET value_json='3' WHERE setting_key='multiplier'")
    conn.execute("UPDATE node_config_state SET updated_at=?", (iso(NOW),))

    for age, expected in ((0, "waiting"), (seconds, "waiting"), (seconds + 1, "overdue")):
        now = NOW + timedelta(seconds=age)
        conn.execute("UPDATE node_runtime_state SET last_seen_at=?", (iso(now),))
        result = build_expected_measurement_inventory(conn, FakeInflux(), now=now)
        assert len(result["items"]) == 3
        for item in result["items"]:
            assert item["state"] == "stale"
            assert item["threshold_seconds"] == seconds
            assert item["first_reading"] == expected

    points = [
        {"node_id": "n1", "measurement_id": "pressure_1",
         "time": iso(NOW + timedelta(seconds=1)), "unit": "hPa", "value": 1013},
        {"node_id": "n1", "measurement_id": "pressure_1",
         "time": iso(NOW), "unit": "Pa", "value": 101300},
    ]
    items = inventory_by_id(build_expected_measurement_inventory(
        conn, FakeInflux(points), now=NOW + timedelta(seconds=seconds + 1)
    ))
    assert items["pressure_1"]["first_reading"] is None
    assert items["pressure_1"]["latest"]["value"] == 1013
    assert items["pressure_1"]["state"] == "ok"
    assert items["humidity_1"]["first_reading"] == "overdue"


@pytest.mark.parametrize("observed", [False, True])
def test_first_window_uses_matching_confirmation_during_config_drift(tmp_path, observed):
    db = make_db(tmp_path)
    conn = db.get_connection()
    applied = config({"light_1": {"type": "bh1750"}})
    add_node(db, "n1", applied, desired_config=config({"other": {"type": "bh1750"}}))
    conn.execute(
        "UPDATE node_config_state SET updated_at=?, confirmation_source=?",
        (iso(NOW), "traffic_observed" if observed else "cmd_ack"),
    )

    def window():
        result = build_expected_measurement_inventory(conn, FakeInflux(), now=NOW)
        return result["items"][0]["first_reading"]

    assert window() is None
    conn.execute(
        """INSERT INTO node_commands (
               command_id, node_id, cmd_type, config_version, delivery_status,
               ack_status, acked_at, failure_reason, terminal_at, last_sent_at, created_at
           ) VALUES ('cmd', 'n1', 'config', 1, ?, ?, ?, ?, ?, ?, ?)""",
        ("superseded" if observed else "completed", None if observed else "applied",
         None if observed else CREATED, "confirmed_by_node" if observed else None,
         CREATED, CREATED, CREATED),
    )
    assert window() == "overdue"
    conn.execute("UPDATE node_commands SET config_version=2")
    assert window() is None
    conn.execute("UPDATE node_commands SET config_version=1, generation_id='old'")
    assert window() is None


def test_unknown_or_exempt_first_window_and_registration_scoped_calibration(tmp_path):
    db = make_db(tmp_path)
    conn = db.get_connection()
    applied = config({"ph": {"type": "analog_ph"}})
    for node_id in ("active", "replaced", "invalid", "future"):
        add_node(db, node_id, applied)
    add_node(db, "safe", applied, runtime_mode="safe_mode")
    add_node(db, "no_interval", config(applied["devices"], intervals={}))
    conn.execute("UPDATE node_config_state SET updated_at='bad' WHERE node_id='invalid'")
    conn.execute("UPDATE node_config_state SET updated_at=? WHERE node_id='future'",
                 (iso(NOW + timedelta(seconds=1)),))
    sessions = {
        "active": SimpleNamespace(device_id="ph"),
        "replaced": SimpleNamespace(device_id="ph", generation_id="previous"),
    }
    result = build_expected_measurement_inventory(conn, FakeInflux(), sessions, now=NOW)
    assert set(result["calibration_sessions"]) == {"active"}
    assert {i["node_id"]: i["first_reading"] for i in result["items"]} == {
        "active": None, "replaced": "overdue", "safe": None,
        "invalid": None, "future": None, "no_interval": None,
    }


@pytest.mark.parametrize("devices", [
    "not a device map",
    {"unknown": {"type": "invalid"}},
    {"working": {"type": "bh1750"}, "air": {"type": "bme280"}},
    {"air_1": {"type": "bme280"}, "pressure_1": {"type": "bh1750"}},
])
def test_invalid_output_identity_cannot_look_like_complete_coverage(tmp_path, devices):
    db = make_db(tmp_path)
    add_node(db, "n1", {"devices": devices})
    result = build_expected_measurement_inventory(db.get_connection(), FakeInflux(), now=NOW)
    coverage = result["node_coverage"][0]
    assert coverage["applied_version"] == 1
    assert not coverage["applied_config_loaded"]
    assert not result["items"]


def test_registration_change_during_inventory_invalidates_query(tmp_path, monkeypatch):
    from nodegarden.liveness import inventory

    db = make_db(tmp_path)
    add_node(db, "n1", config({"light": {"type": "bh1750"}}))
    load = inventory.load_applied_measurement_expectations

    def replace_then_load(conn, node_ids):
        conn.execute("UPDATE nodes SET registration_generation='replacement'")
        return load(conn, node_ids)

    monkeypatch.setattr(inventory, "load_applied_measurement_expectations", replace_then_load)
    influx = FakeInflux()
    with pytest.raises(TelemetryUnavailableError, match="Registration changed"):
        build_expected_measurement_inventory(db.get_connection(), influx, now=NOW)
    assert influx.query_count == 0
