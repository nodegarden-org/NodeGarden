import json
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from nodegarden.api.data import get_latest_readings
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed


def iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeInflux:
    def __init__(self, readings):
        self.readings = readings

    @staticmethod
    def measurement_ref(name):
        return f'"nodegarden"."autogen"."{name}"'

    def query(self, _query):
        series = []
        for reading in self.readings:
            series.append(
                {
                    "tags": {
                        "node_id": "n1",
                        "measurement_id": reading["measurement_id"],
                        "unit": reading["unit"],
                    },
                    "columns": ["time", "value", "raw", "uncalibrated"],
                    "values": [[reading["time"], reading["value"], None, False]],
                }
            )
        return {"results": [{"series": series}]}


class CalibrationSessions:
    def get(self, node_id):
        return SimpleNamespace(device_id="air_1") if node_id == "n1" else None


def seeded_db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    now = "2026-08-01T00:00:00Z"
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)", (now, now)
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
               node_id, last_seen_at, connectivity_status, runtime_mode,
               created_at, updated_at
           ) VALUES ('n1', ?, 'online', 'continuous', ?, ?)""",
        (iso(datetime.now(timezone.utc)), now, now),
    )
    config = {
        "power_policy": "wired",
        "devices": {
            "soil_1": {"type": "analog_soil"},
            "air_1": {"type": "bme280"},
            "light_1": {"type": "bh1750"},
            "water_temp_1": {"type": "ds18b20"},
        },
        "intervals": {
            "soil_1": 60,
            "air_1": 60,
            "light_1": 60,
            "water_temp_1": 60,
        },
        "camera": None,
    }
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES ('n1', 1, ?, 'onboarding', ?)",
        (json.dumps(config), now),
    )
    conn.execute(
        """INSERT INTO node_config_state (
               node_id, desired_config_version, last_applied_config_version,
               sync_status, confirmation_source, created_at, updated_at
           ) VALUES ('n1', 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
        (now, now),
    )
    return db


def test_latest_response_uses_shared_calculation_for_all_measurement_states(tmp_path):
    db = seeded_db(tmp_path)
    now = datetime.now(timezone.utc)
    readings = [
        {"measurement_id": "soil_1", "unit": "%", "value": 45, "time": iso(now - timedelta(seconds=10))},
        {"measurement_id": "air_temp_1", "unit": "°C", "value": 22, "time": iso(now - timedelta(seconds=1000))},
        {"measurement_id": "light_1", "unit": "lux", "value": 500, "time": iso(now - timedelta(seconds=1000))},
        {"measurement_id": "water_temp_1", "unit": "°C", "value": 18, "time": iso(now - timedelta(seconds=10))},
    ]
    error_time = iso(now)
    db.get_connection().execute(
        """INSERT INTO node_events (
               event_id, node_id, category, severity, event_code, message,
               occurred_at, created_at
           ) VALUES (?, 'n1', 'sensor', 'warning', 'read_failed',
                     'Sensor read failed: soil_1 (read_failed)', ?, ?)""",
        (f"evt_{secrets.token_hex(8)}", error_time, error_time),
    )

    response = get_latest_readings(
        node_id="n1",
        garden_id=None,
        system_id=None,
        db=db,
        influxdb=FakeInflux(readings),
        calibration_sessions=CalibrationSessions(),
    )

    states = {item["measurement_id"]: item["state"] for item in response["items"]}
    assert states == {
        "soil_1": "failed",
        "air_temp_1": "unknown",
        "light_1": "stale",
        "water_temp_1": "ok",
    }
