"""Analog truth: raw evidence is never presented or evaluated as semantics.

Covers the whole chain for an uninterpreted analog measurement —
payload -> ingestion -> Influx line protocol -> latest-reading query ->
measurement inventory -> alerts / garden health.

Calibration coefficient hardening lives in test_calibration_hardening.py and
the unscaled provisioning path in test_unscaled_provisioning.py, both of which
reuse the fixtures defined here.
"""

import json
from datetime import datetime, timezone

from nodegarden.analog.interpretation import (
    CALIBRATION_REQUIRED,
    READY,
    SCALING_REQUIRED,
    derive_interpretation_state,
    has_scaling_params,
    semantically_assessable,
)
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion.influx_writer import build_sensor_data
from nodegarden.ingestion.processor import IngestionProcessor, _classify, PayloadType
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.liveness.inventory import build_expected_measurement_inventory
from nodegarden.node_detail.service import build_measurement_inventory


NOW = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)
CREATED = "2026-08-01T00:00:00Z"
NOW_ISO = "2026-08-01T12:00:00Z"

SCALED_SOIL_PARAMS = {
    "v_min": 200, "v_max": 2300, "out_min": 100, "out_max": 0, "unit": "%",
}


# ── Fixtures ───────────────────────────────────────────────────

class FakeInflux:
    """Returns rows shaped like the LAST("uncalibrated") anchored query."""

    def __init__(self, readings=()):
        self.readings = list(readings)
        self.queries = []
        self.written = []

    @staticmethod
    def measurement_ref(name):
        return f'"nodegarden"."rp_raw"."{name}"'

    def write_points(self, line):
        self.written.append(line)

    def query(self, query):
        self.queries.append(query)
        series = []
        for reading in self.readings:
            tags = {
                "node_id": reading["node_id"],
                "measurement_id": reading["measurement_id"],
            }
            if reading.get("unit") is not None:
                tags["unit"] = reading["unit"]
            series.append({
                "tags": tags,
                "columns": [
                    "time", "uncalibrated", "value", "raw", "unscaled",
                    "runtime_mode",
                ],
                "values": [[
                    reading.get("time", NOW_ISO),
                    reading.get("uncalibrated", False),
                    reading.get("value"),
                    reading.get("raw"),
                    reading.get("unscaled", False),
                    reading.get("runtime_mode", "continuous"),
                ]],
            })
        return {"results": [{"series": series}]}


class NoSessions:
    def get(self, _node_id):
        return None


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


def add_node(db, node_id, devices):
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
           ) VALUES (?, ?, 'online', 'continuous', ?, ?)""",
        (node_id, NOW_ISO, CREATED, CREATED),
    )
    config = {
        "power_policy": "wired",
        "devices": devices,
        "intervals": {device_id: 60 for device_id in devices},
        "camera": None,
    }
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
        (node_id, json.dumps(config), CREATED),
    )
    conn.execute(
        """INSERT INTO node_config_state (
               node_id, desired_config_version, last_applied_config_version,
               sync_status, confirmation_source, created_at, updated_at
           ) VALUES (?, 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
        (node_id, CREATED, CREATED),
    )


def add_active_calibration(db, node_id, device_id, sensor_class="analog_ph"):
    conn = db.get_connection()
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id = ?",
        (node_id,),
    ).fetchone()[0]
    conn.execute(
        """INSERT INTO calibration_records (
               calibration_id, node_id, device_id, sensor_class, slope, offset,
               status, calibrated_at, created_at
           ) VALUES ('cal_1', ?, ?, ?, 0.0035, -1.2, 'active', ?, ?)""",
        (node_id, device_id, sensor_class, CREATED, CREATED),
    )
    # The lifecycle row is inserted by a trigger in some paths; make sure it
    # exists and is scoped to the current registration generation.
    existing = conn.execute(
        "SELECT 1 FROM calibration_record_lifecycles WHERE calibration_id='cal_1'"
    ).fetchone()
    if existing is None:
        conn.execute(
            "INSERT INTO calibration_record_lifecycles "
            "(calibration_id, node_id, generation_id) VALUES ('cal_1', ?, ?)",
            (node_id, generation),
        )


# ── 1. Interpretation state derivation ─────────────────────────

def test_ph_without_calibration_is_calibration_required():
    assert derive_interpretation_state("analog_ph") == CALIBRATION_REQUIRED
    assert derive_interpretation_state(
        "analog_ec", has_active_calibration=True
    ) == READY


def test_node_reported_uncalibrated_overrides_hub_calibration_record():
    """Hub bookkeeping cannot make a raw-only reading into a pH value."""
    assert derive_interpretation_state(
        "analog_ph", has_active_calibration=True, reported_uncalibrated=True
    ) == CALIBRATION_REQUIRED


def test_soil_without_params_is_scaling_required():
    assert derive_interpretation_state("analog_soil") == SCALING_REQUIRED
    assert derive_interpretation_state(
        "analog_soil", scaling_params_present=True
    ) == READY
    assert derive_interpretation_state(
        "generic_analog", scaling_params_present=True, reported_unscaled=True
    ) == SCALING_REQUIRED


def test_non_analog_types_are_always_ready():
    for device_type in ("ds18b20", "bme280", "bh1750", "float_switch"):
        assert derive_interpretation_state(device_type) == READY


def test_has_scaling_params_requires_a_complete_usable_set():
    assert has_scaling_params(SCALED_SOIL_PARAMS) is True
    assert has_scaling_params(None) is False
    assert has_scaling_params({}) is False
    assert has_scaling_params({**SCALED_SOIL_PARAMS, "unit": "  "}) is False
    assert has_scaling_params({**SCALED_SOIL_PARAMS, "v_max": "2300"}) is False
    assert has_scaling_params({k: v for k, v in SCALED_SOIL_PARAMS.items()
                               if k != "out_max"}) is False


def test_only_ready_measurements_are_semantically_assessable():
    assert semantically_assessable(READY) is True
    assert semantically_assessable(CALIBRATION_REQUIRED) is False
    assert semantically_assessable(SCALING_REQUIRED) is False


# ── 2. Payload classification and line protocol ────────────────

def test_raw_only_payload_is_still_a_measurement():
    assert _classify({"raw": 1723, "uncalibrated": True}) is PayloadType.MEASUREMENT
    assert _classify({"raw": 2311, "unscaled": True}) is PayloadType.MEASUREMENT
    assert _classify({"value": 6.1, "unit": "pH"}) is PayloadType.MEASUREMENT
    assert _classify({"raw": 2000, "calibrating": True}) is PayloadType.CALIBRATION
    assert _classify({"rssi": -60}) is PayloadType.BARE_STATUS


def test_uncalibrated_point_stores_raw_and_no_value_field():
    line = build_sensor_data(
        "n1", "ph_1",
        {"raw": 1723, "unit": "pH", "uncalibrated": True,
         "runtime_mode": "continuous"},
        1_000_000,
    )
    tags, fields, _ = line.split(" ")

    assert "value=" not in fields
    assert "raw=1723i" in fields
    assert "uncalibrated=true" in fields
    assert "unscaled=false" in fields
    # The probe is still a pH probe; the unit tag survives without a value
    # being wrapped in it.
    assert "unit=pH" in tags


def test_unscaled_point_stores_raw_with_no_unit_tag_and_no_value():
    line = build_sensor_data(
        "n1", "soil_1", {"raw": 2311, "unscaled": True}, 1_000_000
    )
    tags, fields, _ = line.split(" ")

    assert "value=" not in fields
    assert "unit=" not in tags
    assert "raw=2311i" in fields
    assert "unscaled=true" in fields


def test_calibrated_point_stores_the_semantic_value():
    line = build_sensor_data(
        "n1", "ph_1", {"value": 6.12, "unit": "pH", "raw": 1723}, 1_000_000
    )
    _, fields, _ = line.split(" ")

    assert "value=6.12" in fields
    assert "raw=1723i" in fields
    assert "uncalibrated=false" in fields


def test_payload_with_neither_value_nor_raw_writes_nothing():
    assert build_sensor_data("n1", "x_1", {"unit": "pH"}, 1) is None


def test_latest_reading_query_anchors_on_a_field_present_on_every_point(tmp_path):
    """LAST("value") would skip past raw-only points and report a stale
    semantic reading — or nothing — as the latest."""
    db = make_db(tmp_path)
    add_node(db, "n1", {"ph_1": {"type": "analog_ph", "pin": 34}})
    influx = FakeInflux()

    build_expected_measurement_inventory(db.get_connection(), influx, now=NOW)

    assert 'LAST("uncalibrated")' in influx.queries[0]
    assert 'LAST("value")' not in influx.queries[0]


# ── 3. Pre-calibration truth through the inventory ─────────────

def test_uncalibrated_ph_exposes_raw_evidence_without_a_semantic_value(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {"ph_1": {"type": "analog_ph", "pin": 34}})
    influx = FakeInflux([{
        "node_id": "n1", "measurement_id": "ph_1", "unit": "pH",
        "value": None, "raw": 1723, "uncalibrated": True,
    }])

    response = build_measurement_inventory(
        db.get_connection(), influx, NoSessions(), "n1", generated_at=NOW
    ).response
    item = response.items[0]

    assert item.interpretation == "CALIBRATION_REQUIRED"
    assert item.semantically_assessable is False
    assert item.latest.value is None
    assert item.latest.raw == 1723
    assert item.latest.uncalibrated is True
    # The unit is still declared, but nothing numeric is presented in it.
    assert item.unit == "pH"


def test_active_calibration_and_a_calibrated_reading_make_ph_ready(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {"ph_1": {"type": "analog_ph", "pin": 34}})
    add_active_calibration(db, "n1", "ph_1")
    influx = FakeInflux([{
        "node_id": "n1", "measurement_id": "ph_1", "unit": "pH",
        "value": 6.12, "raw": 1723, "uncalibrated": False,
    }])

    item = build_measurement_inventory(
        db.get_connection(), influx, NoSessions(), "n1", generated_at=NOW
    ).response.items[0]

    assert item.interpretation == "READY"
    assert item.semantically_assessable is True
    assert item.latest.value == 6.12


def test_ph_with_no_reading_yet_is_still_calibration_required(tmp_path):
    """Before any telemetry there is no node evidence — durable Hub truth
    (no calibration record) has to carry the state on its own."""
    db = make_db(tmp_path)
    add_node(db, "n1", {"ph_1": {"type": "analog_ph", "pin": 34}})

    item = build_measurement_inventory(
        db.get_connection(), FakeInflux(), NoSessions(), "n1", generated_at=NOW
    ).response.items[0]

    assert item.interpretation == "CALIBRATION_REQUIRED"
    assert item.latest is None
    assert item.has_reported is False


# ── 4. Alert guardrail ─────────────────────────────────────────

class RecordingAlerts:
    def __init__(self):
        self.calls = []

    def evaluate_measurement(
        self, node_id, measurement_id, value, ts_iso, *, generation_id, receipt_time, unit
    ):
        assert receipt_time is False
        self.calls.append((node_id, measurement_id, value))


class RecordingWs:
    def __init__(self):
        self.events = []

    def broadcast_sync(self, channel, event, payload):
        self.events.append((channel, event, payload))


def ingest(db, influx, alerts, ws, node_id, measurement_id, payload):
    processor = IngestionProcessor(
        db, influx, ws_manager=ws, alert_evaluator=alerts
    )
    processor._process(
        f"nodegarden/{node_id}/{measurement_id}",
        json.dumps(payload).encode(),
    )


def test_uninterpreted_reading_never_reaches_the_alert_evaluator(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {"ph_1": {"type": "analog_ph", "pin": 34}})
    alerts, ws, influx = RecordingAlerts(), RecordingWs(), FakeInflux()

    ingest(db, influx, alerts, ws, "n1", "ph_1", {
        "raw": 1723, "unit": "pH", "uncalibrated": True, "ts": 1785000000,
    })

    assert alerts.calls == []
    reading = next(p for _, e, p in ws.events if e == "sensor_reading")
    assert reading["value"] is None
    assert reading["raw"] == 1723
    assert reading["uncalibrated"] is True


def test_unscaled_reading_never_reaches_the_alert_evaluator(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {"soil_1": {"type": "analog_soil", "pin": 34}})
    alerts, ws, influx = RecordingAlerts(), RecordingWs(), FakeInflux()

    ingest(db, influx, alerts, ws, "n1", "soil_1", {
        "raw": 2311, "unscaled": True, "ts": 1785000000,
    })

    assert alerts.calls == []
    reading = next(p for _, e, p in ws.events if e == "sensor_reading")
    assert reading["value"] is None
    assert reading["unscaled"] is True


def test_interpreted_reading_still_reaches_the_alert_evaluator(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {"ph_1": {"type": "analog_ph", "pin": 34}})
    alerts, ws, influx = RecordingAlerts(), RecordingWs(), FakeInflux()

    ingest(db, influx, alerts, ws, "n1", "ph_1", {
        "value": 6.12, "raw": 1723, "unit": "pH", "ts": 1785000000,
    })

    assert alerts.calls == [("n1", "ph_1", 6.12)]


# ── 5. Garden Health guardrail ─────────────────────────────────

def health_response(db, influx):
    from nodegarden.api.garden_health import compute_garden_health

    conn = db.get_connection()
    inventory = build_expected_measurement_inventory(
        conn, influx, NoSessions(), now=NOW
    )
    return compute_garden_health(
        conn, inventory["items"], inventory["node_coverage"]
    )


def test_uninterpreted_measurements_do_not_make_a_health_axis_green(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {"soil_1": {"type": "analog_soil", "pin": 34}})
    influx = FakeInflux([{
        "node_id": "n1", "measurement_id": "soil_1", "unit": None,
        "value": None, "raw": 2311, "unscaled": True,
    }])

    response = health_response(db, influx)

    # Reporting hardware, but nothing semantically assessable -> the axis is
    # honestly unavailable rather than a green claim built on an ADC count.
    assert response["health"]["status"] is None


def test_scaled_measurements_restore_a_green_health_axis(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {
        "soil_1": {"type": "analog_soil", "pin": 34, "params": SCALED_SOIL_PARAMS}
    })
    influx = FakeInflux([{
        "node_id": "n1", "measurement_id": "soil_1", "unit": "%",
        "value": 62.0, "raw": 1000,
    }])

    response = health_response(db, influx)

    assert response["health"]["status"] == "green"
