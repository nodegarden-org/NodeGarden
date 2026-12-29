"""Sensor error payloads must not become measurements.

Firmware publishes `{"error": "read_failed"}` on the same topic it would
publish a value on. Recording that as a datapoint would invent a reading the
sensor never took and quietly corrupt history, so the ingestion path has to
split the two: an event row, and nothing in the time-series store.

Ported from the pre-pytest standalone Step 1 end-to-end script.
"""

import json

from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion.processor import IngestionProcessor
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed


OLD = "2026-01-01T00:00:00Z"


class FakeInflux:
    def __init__(self):
        self.lines = []

    def write_points(self, line):
        self.lines.append(line)


def make_processor(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)", (OLD, OLD)
    )
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, provisioning_state,
           discovered_at, created_at, updated_at)
           VALUES ('n1', 'Node', 'g1', 'provisioned', ?, ?, ?)""",
        (OLD, OLD, OLD),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (node_id, connectivity_status,
           created_at, updated_at)
           VALUES ('n1', 'online', ?, ?)""",
        (OLD, OLD),
    )
    config = {
        "power_policy": "wired",
        "devices": {"soil_1": {"type": "analog_soil"}},
        "intervals": {"soil_1": 60},
        "camera": None,
    }
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES ('n1', 1, ?, 'onboarding', ?)",
        (json.dumps(config), OLD),
    )
    conn.execute(
        """INSERT INTO node_config_state (node_id, desired_config_version,
           last_applied_config_version, sync_status, confirmation_source,
           created_at, updated_at)
           VALUES ('n1', 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
        (OLD, OLD),
    )
    influx = FakeInflux()
    return db, influx, IngestionProcessor(db, influx)


def events(db):
    return db.get_connection().execute(
        "SELECT * FROM node_events WHERE node_id='n1'"
    ).fetchall()


def test_error_payload_writes_an_event_and_no_datapoint(tmp_path):
    db, influx, processor = make_processor(tmp_path)

    processor._process(
        "nodegarden/n1/soil_1",
        json.dumps({"error": "read_failed"}).encode(),
    )

    assert influx.lines == []
    rows = events(db)
    assert len(rows) == 1
    assert rows[0]["category"] == "sensor"
    assert rows[0]["event_code"] == "read_failed"


def test_value_payload_writes_a_datapoint(tmp_path):
    # Control for the case above: the same topic with a value must still
    # reach the time-series store.
    db, influx, processor = make_processor(tmp_path)

    processor._process(
        "nodegarden/n1/soil_1",
        json.dumps({"value": 42.0, "unit": "%"}).encode(),
    )

    assert len(influx.lines) == 1
    assert "soil_1" in influx.lines[0]
    assert events(db) == []
