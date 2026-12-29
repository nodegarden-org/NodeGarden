import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from nodegarden.api.commands import list_commands
from nodegarden.api.data import (
    get_battery_history,
    get_diagnostics_history,
)
from nodegarden.api.history import (
    RAW_POINT_LIMIT,
    parse_history_window,
    query_diagnostics_history,
)
from nodegarden.calibration.session import SessionManager
from nodegarden.calibration.timeout import CalibrationTimeoutService
from nodegarden.camera.image_fetcher import ImageFetcher
from nodegarden.commands.service import create_command
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion.sqlite_writer import update_runtime_state_with_changes
from nodegarden.init import influxdb_bootstrap
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.node_detail.service import (
    build_measurement_inventory,
    build_node_assessment,
    build_node_snapshot,
)
from nodegarden.onboarding.api import list_node_events
from nodegarden.ws.events import (
    emit_battery_update,
    emit_calibration_sample,
    emit_calibration_stability,
    emit_diagnostics_update,
    emit_sensor_error,
    emit_sensor_reading,
    emit_snapshot_available,
    emit_timelapse_ready,
)
from test_node_detail_a1 import Sessions, add_node, config


NOW = datetime(2026, 8, 9, 12, 0, tzinfo=timezone.utc)
NOW_ISO = "2026-08-09T12:00:00Z"


class FakeInflux:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.queries = []

    @staticmethod
    def measurement_ref(name):
        policy = "rp_downsampled" if name.endswith(("_1h", "_15m")) else "rp_raw"
        return f'"nodegarden"."{policy}"."{name}"'

    def query(self, query):
        self.queries.append(query)
        return self.responses.pop(0) if self.responses else {"results": [{}]}


class WS:
    def __init__(self):
        self.events = []

    def broadcast_sync(self, channel, event, payload):
        self.events.append((channel, event, payload))


def influx_points(rows):
    columns = []
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    values = [[row.get(column) for column in columns] for row in rows]
    return {
        "results": [{"series": [{"columns": columns, "values": values}]}]
        if rows else [{}]
    }


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "a4.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    manager.get_connection().execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (NOW_ISO, NOW_ISO),
    )
    add_node(
        manager,
        applied_config=config({"ph_1": {"type": "analog_ph"}}),
        power_policy="battery",
        runtime_mode="continuous",
    )
    yield manager
    manager.close()


def diagnostics(db, influx, **overrides):
    params = {
        "node_id": "n1",
        "range": "24h",
        "start": None,
        "end": None,
        "resolution": "raw",
        "db": db,
        "influxdb": influx,
    }
    params.update(overrides)
    return get_diagnostics_history(**params)


def battery(db, influx, **overrides):
    params = {
        "node_id": "n1",
        "range": "24h",
        "start": None,
        "end": None,
        "resolution": "raw",
        "db": db,
        "influxdb": influx,
    }
    params.update(overrides)
    return get_battery_history(**params)


def test_diagnostics_raw_canonicalizes_full_partial_empty_and_custom_range(db):
    full = {
        "time": "2026-08-09T10:00:00Z",
        "rssi": -42,
        "heap_free": 142000,
        "heap_min": 98000,
        "i2c_resets": 1,
        "wifi_reconnects": 2,
        "mqtt_reconnects": 3,
        "watchdog_resets": 4,
    }
    partial = {"time": "2026-08-09T11:00:00Z", "heap_free": 120000}
    result = diagnostics(
        db,
        FakeInflux(influx_points([full, partial])),
        range=None,
        start="2026-08-09T10:00:00Z",
        end="2026-08-09T12:00:00Z",
    )

    assert result["range"] == {
        "start": "2026-08-09T10:00:00Z",
        "end": "2026-08-09T12:00:00Z",
    }
    assert result["source"] == "raw" and result["resolution"] == "raw"
    assert result["points"][0] == {"timestamp": full.pop("time"), **full}
    assert result["points"][1] == {
        "timestamp": "2026-08-09T11:00:00Z",
        "rssi": None,
        "heap_free": 120000,
        "heap_min": None,
        "i2c_resets": None,
        "wifi_reconnects": None,
        "mqtt_reconnects": None,
        "watchdog_resets": None,
    }
    assert diagnostics(db, FakeInflux({"results": [{}]}))["points"] == []


def test_battery_raw_preserves_every_sparse_combination_and_null(db):
    rows = [
        {"time": "2026-08-09T09:00:00Z", "voltage": 3.8},
        {"time": "2026-08-09T10:00:00Z", "percent": 65},
        {"time": "2026-08-09T11:00:00Z", "usb_present": False},
        {"time": "2026-08-09T11:30:00Z", "voltage": 3.7, "percent": 60},
    ]
    points = battery(db, FakeInflux(influx_points(rows)))["points"]
    assert points[0]["battery_voltage"] == 3.8
    assert points[0]["battery_percent"] is None and points[0]["usb_present"] is None
    assert points[1]["battery_voltage"] is None and points[1]["battery_percent"] == 65
    assert points[2]["usb_present"] is False and points[2]["battery_voltage"] is None
    assert points[3]["battery_voltage"] == 3.7 and points[3]["usb_present"] is None
    assert battery(db, FakeInflux({"results": [{}]}))["points"] == []


def test_downsampled_gauges_counters_usb_and_partial_aggregate(db):
    diag_rows = [
        {
            "time": "2026-08-09T09:00:00Z",
            "mean_rssi": -50,
            "min_rssi": -60,
            "max_rssi": -40,
            "mean_heap_free": 100000,
            "min_heap_free": 90000,
            "max_heap_free": 110000,
            "i2c_resets": 15,
        },
        {
            "time": "2026-08-09T10:00:00Z",
            "mean_rssi": -55,
            "i2c_resets": 2,
        },
    ]
    result = diagnostics(
        db, FakeInflux(influx_points(diag_rows)), range="7d", resolution="1h"
    )
    first, reset = result["points"]
    assert result["source"] == "downsampled"
    assert first["rssi"] == {"mean": -50, "min": -60, "max": -40}
    assert first["heap_free"] == {"mean": 100000, "min": 90000, "max": 110000}
    assert first["heap_min"] is None
    assert first["i2c_resets"] == 15
    assert reset["rssi"] == {"mean": -55, "min": None, "max": None}
    assert reset["i2c_resets"] == 2
    assert not any("delta" in key for point in result["points"] for key in point)

    battery_row = {
        "time": "2026-08-09T09:00:00Z",
        "mean_voltage": 3.75,
        "min_voltage": 3.7,
        "max_voltage": 3.8,
        "min_percent": 60,
        "max_percent": 65,
        "usb_present": True,
    }
    point = battery(
        db, FakeInflux(influx_points([battery_row])), range="7d", resolution="1h"
    )["points"][0]
    assert point["battery_voltage"] == {"mean": 3.75, "min": 3.7, "max": 3.8}
    assert point["battery_percent"] == {"mean": None, "min": 60, "max": 65}
    assert point["usb_present"] is True


def test_auto_resolution_boundary_is_exactly_24_hours():
    at_boundary = parse_history_window(
        range_name=None,
        start="2026-08-08T12:00:00Z",
        end=NOW_ISO,
        resolution="auto",
    )
    over_boundary = parse_history_window(
        range_name=None,
        start="2026-08-08T11:59:59Z",
        end=NOW_ISO,
        resolution="auto",
    )
    assert at_boundary.resolution == "raw"
    assert over_boundary.resolution == "1h"
    assert parse_history_window(
        range_name="24h", start=None, end=None, resolution="auto", now=NOW
    ).resolution == "raw"
    assert parse_history_window(
        range_name="7d", start=None, end=None, resolution="auto", now=NOW
    ).resolution == "1h"


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"range_name": "bogus", "start": None, "end": None}, "invalid_range"),
        ({"range_name": None, "start": None, "end": None}, "invalid_range"),
        ({"range_name": "24h", "start": NOW_ISO, "end": None}, "invalid_range"),
        ({"range_name": None, "start": NOW_ISO, "end": None}, "invalid_time_range"),
        ({"range_name": None, "start": None, "end": NOW_ISO}, "invalid_time_range"),
        ({"range_name": None, "start": "bad", "end": NOW_ISO}, "invalid_time_range"),
        ({"range_name": None, "start": NOW_ISO, "end": NOW_ISO}, "invalid_time_range"),
    ],
)
def test_range_errors_are_stable(kwargs, code):
    with pytest.raises(HTTPException) as exc:
        parse_history_window(resolution="auto", **kwargs)
    assert exc.value.status_code == 422
    assert exc.value.detail["error"] == code


def test_invalid_resolution_missing_node_and_influx_failure_are_distinct(db):
    with pytest.raises(HTTPException) as invalid:
        parse_history_window(
            range_name="24h", start=None, end=None, resolution="15m"
        )
    assert invalid.value.detail["error"] == "invalid_resolution"

    missing = diagnostics(db, FakeInflux(), node_id="missing")
    assert missing.status_code == 404
    assert json.loads(missing.body)["error"] == "node_not_found"

    unavailable = diagnostics(db, FakeInflux(None))
    assert unavailable.status_code == 503
    assert json.loads(unavailable.body)["error"] == "telemetry_unavailable"

    validation = diagnostics(db, FakeInflux(), range="bogus")
    assert validation.status_code == 422
    assert json.loads(validation.body) == {
        "errors": [{
            "field": "range",
            "code": "invalid_range",
            "message": "range must be one of 1h, 6h, 12h, 24h, 7d, 30d, or 90d",
        }]
    }


@pytest.mark.parametrize(
    ("count", "rejected"),
    [(RAW_POINT_LIMIT - 1, False), (RAW_POINT_LIMIT, False), (RAW_POINT_LIMIT + 1, True)],
)
def test_raw_point_limit_is_enforced_without_truncation(count, rejected):
    result = influx_points([
        {"time": f"2026-08-09T10:00:{index % 60:02d}Z"}
        for index in range(count)
    ])
    influx = FakeInflux(result)
    window = parse_history_window(
        range_name=None,
        start="2026-08-09T10:00:00Z",
        end="2026-08-09T11:00:00Z",
        resolution="raw",
    )
    if rejected:
        with pytest.raises(HTTPException) as exc:
            query_diagnostics_history(influx, "n1", window)
        assert exc.value.detail["error"] == "raw_exceeds_limit"
    else:
        assert len(query_diagnostics_history(influx, "n1", window)) == count
    assert f"LIMIT {RAW_POINT_LIMIT + 1}" in influx.queries[0]


def test_a4_continuous_queries_are_forward_only_and_idempotent(monkeypatch):
    schema_queries = []
    monkeypatch.setattr(
        influxdb_bootstrap,
        "_influx_query_with_retry",
        lambda url, query: schema_queries.append(query) or {"results": [{}]},
    )
    monkeypatch.setattr(
        influxdb_bootstrap,
        "_influx_query",
        lambda url, query: schema_queries.append(query) or {"results": [{}]},
    )

    influxdb_bootstrap.bootstrap_influxdb("http://influx", "nodegarden")
    influxdb_bootstrap.bootstrap_influxdb("http://influx", "nodegarden")
    joined = "\n".join(schema_queries)

    assert joined.count('CREATE CONTINUOUS QUERY "cq_diagnostics_1h_a4"') == 2
    assert joined.count('CREATE CONTINUOUS QUERY "cq_battery_1h_a4"') == 2
    for field in ("rssi", "heap_free", "heap_min"):
        assert f'mean("{field}")' in joined
        assert f'min("{field}")' in joined
        assert f'max("{field}")' in joined
    for counter in (
        "i2c_resets", "wifi_reconnects", "mqtt_reconnects", "watchdog_resets"
    ):
        assert f'last("{counter}")' in joined
        assert f'mean("{counter}")' not in joined
    for field in ("voltage", "percent"):
        assert f'mean("{field}")' in joined
        assert f'min("{field}")' in joined
        assert f'max("{field}")' in joined
    assert 'last("usb_present")' in joined
    assert "DROP CONTINUOUS QUERY" not in joined


def test_technical_event_wire_uses_frozen_shape_and_cursor(db):
    conn = db.get_connection()
    for index, category in enumerate(("connectivity", "sensor", "lifecycle")):
        conn.execute(
            """
            INSERT INTO node_events (
                event_id, node_id, category, severity, event_code, message,
                details_json, occurred_at, created_at
            ) VALUES (?, 'n1', ?, 'warning', ?, 'message', ?, ?, ?)
            """,
            (
                f"evt_{index}", category, f"code_{index}",
                json.dumps({"index": index}),
                f"2026-08-09T10:0{index}:00Z", NOW_ISO,
            ),
        )

    result = list_node_events(
        "n1", category=None, severity=None, since=None, limit=2,
        before_occurred_at=None, before_event_id=None, db=db,
    )
    assert result["has_more"] is True and result["next_cursor"] is not None
    assert set(result["items"][0]) >= {
        "node_id", "event_id", "category", "severity", "code", "message",
        "occurred_at", "details",
    }
    assert "event_code" not in result["items"][0]


def test_realtime_data_matrix_preserves_identity_and_sparse_facts():
    ws = WS()
    emit_sensor_reading(
        ws, "n1", "ph_1", 6.2, "pH", 2048, False, False, "continuous", NOW_ISO
    )
    emit_sensor_error(ws, "n1", "ph_1", "read_failed", NOW_ISO)
    emit_diagnostics_update(ws, "n1", {"heap_free": 100}, None, NOW_ISO, rssi_provided=False)
    emit_battery_update(ws, "n1", {"battery": {"percent": 65}}, NOW_ISO)

    assert [event for _, event, _ in ws.events] == [
        "sensor_reading", "sensor_error", "diagnostics_update", "battery_update"
    ]
    assert all(channel == "data:n1" for channel, _, _ in ws.events)
    assert all(payload["node_id"] == "n1" for _, _, payload in ws.events)
    assert "rssi" not in ws.events[2][2]
    assert "voltage" not in ws.events[3][2]
    assert "usb_present" not in ws.events[3][2]


def test_camera_and_calibration_event_names_channels_and_identity_are_canonical():
    ws = WS()
    emit_snapshot_available(ws, "n1", {"snapshot_id": "snap_1"})
    emit_timelapse_ready(ws, "n1", {
        "timelapse_id": "tl_1", "render_status": "completed"
    })
    emit_calibration_sample(ws, "n1", {
        "session_id": "sess_1", "device_id": "ph_1", "raw": 2000
    })
    emit_calibration_stability(ws, "n1", {"is_stable": True})

    assert [(channel, event) for channel, event, _ in ws.events] == [
        ("camera:n1", "snapshot_available"),
        ("camera:n1", "timelapse_ready"),
        ("calibration:n1", "calibration_sample"),
        ("calibration:n1", "calibration_stability"),
    ]
    assert all(payload["node_id"] == "n1" for _, _, payload in ws.events)


def test_snapshot_fetch_failure_is_persisted_before_canonical_event(db, tmp_path):
    ws = WS()
    fetcher = ImageFetcher(db, None, str(tmp_path / "snapshots"), ws)
    generation = db.get_connection().execute(
        "SELECT registration_generation FROM nodes WHERE node_id='n1'"
    ).fetchone()[0]
    fetcher._fetch_and_store("n1", {
        "capture_id": "0badf00d:1",
        "snapshot_resolution": "svga",
        "captured_at": "2026-08-09T12:00:00Z",
    }, generation)

    row = db.get_connection().execute(
        "SELECT * FROM camera_snapshots WHERE node_id = 'n1'"
    ).fetchone()
    assert row["fetch_status"] == "fetch_failed"
    assert row["last_error"] == "runtime_ip_unavailable"
    assert ws.events == [(
        "camera:n1",
        "snapshot_fetch_failed",
        {
            "node_id": "n1",
            "snapshot_id": row["snapshot_id"],
            "capture_id": "0badf00d:1",
            "node_generation": generation,
            "error": "runtime_ip_unavailable",
            "retry_count": 0,
            "captured_at": row["captured_at"],
        },
    )]


def test_calibration_timeout_is_backend_owned_one_shot_and_rest_visible(db):
    sessions = SessionManager()
    session = sessions.create("n1", "ph_1", "analog_ph", "cmd_1")
    session._started_at_epoch = 1000
    ws = WS()
    service = CalibrationTimeoutService(
        db, sessions, ws, now_fn=lambda: 1300
    )

    warning = service.evaluate()
    assert warning[0]["session_id"] == session.session_id
    assert warning[0]["elapsed_seconds"] == 300
    assert session.to_dict()["timeout_warning"] is True
    assert sessions.get("n1") is session
    assert ws.events[0][0:2] == (
        "calibration:n1", "calibration_timeout_warning"
    )
    assert service.evaluate() == []
    assert len(ws.events) == 1


class ReconciliationInflux:
    @staticmethod
    def measurement_ref(name):
        return f'"nodegarden"."rp_raw"."{name}"'

    def query(self, query):
        if 'LAST("uncalibrated")' in query:
            return {
                "results": [{"series": [{
                    "tags": {"node_id": "n1", "measurement_id": "ph_1", "unit": "pH"},
                    "columns": ["time", "value", "raw", "uncalibrated", "runtime_mode"],
                    "values": [[NOW_ISO, 6.2, 2048, False, "continuous"]],
                }]}]
            }
        return influx_points([{
            "time": NOW_ISO, "rssi": -48, "heap_free": 99000,
            "i2c_resets": 3,
        }])


def test_missed_events_reconcile_snapshot_inventory_assessment_command_and_history(db):
    conn = db.get_connection()
    update_runtime_state_with_changes(conn, "n1", {
        "rssi": -48,
        "battery": {"percent": 64},
        "diagnostics": {"heap_free": 99000, "i2c_resets": 3},
    }, NOW_ISO)
    create_command(
        conn, "n1", "calibrate", payload={"device": "ph_1"}, created_at=NOW
    )
    influx = ReconciliationInflux()

    snapshot = build_node_snapshot(conn, "n1")
    inventory = build_measurement_inventory(
        conn, influx, Sessions(), "n1", generated_at=NOW
    ).response
    assessment = build_node_assessment(
        conn, influx, Sessions(), "n1", generated_at=NOW
    )
    commands = list_commands(
        "n1", cmd_type=None, delivery_status=None, limit=50,
        before_created_at=None, before_command_id=None, db=db,
    )
    history = diagnostics(
        db, influx, range=None, start="2026-08-09T11:00:00Z", end=NOW_ISO
    )

    assert snapshot.last_rssi == -48
    assert inventory.node_id == "n1" and inventory.items[0].measurement_id == "ph_1"
    assert inventory.items[0].has_reported and inventory.items[0].latest.value == 6.2
    assert assessment.node_id == "n1"
    assert commands["items"][0]["delivery_status"] == "pending"
    assert history["points"][0]["heap_free"] == 99000
