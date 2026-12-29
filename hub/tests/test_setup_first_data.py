"""First evidence has to match the accepted registration and a readable resource."""

from datetime import datetime
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from nodegarden.camera.api import get_snapshot_image, router as camera_router
from nodegarden.camera.image_fetcher import ImageFetcher
from nodegarden.camera.notification_handler import CameraNotificationHandler
from nodegarden.ingestion.processor import IngestionProcessor
from nodegarden.node_detail.registration import registration_id
from nodegarden.onboarding.config_validator import derive_measurement_metadata
from test_camera_generation_lineage import reinstall, seed_snapshot
from test_camera_ingestion_pass2 import (
    NODE, CameraFixture, RecordingWS, accept_status, camera_db, event, synthetic_jpeg,
)
from test_living_configuration import _http
from test_measurement_inventory import CalibrationSessions, FakeInflux
from test_setup_apply import SENSOR, ack, deliver, hub, post, read, request
from test_wiring_plan_api import SOIL, visual


@pytest.mark.parametrize("raw, fraction", [(False, 0), (False, 0.125), (True, 0.5)])
def test_sensor_evidence_matches_applied_channel_registration_and_inventory(hub, raw, fraction):
    db = hub.state.db
    post(hub, request(hub, sensor=visual("soil", SOIL) if raw else None))
    packet = deliver(db, SENSOR)
    ack(db, SENSOR, packet)
    detail = read(hub)
    assert detail["confirmed"]
    device_id, device = next(iter(detail["applied_config"]["devices"].items()))
    channel = derive_measurement_metadata(device_id, device["type"], device.get("params"))[0]
    measurement = channel["measurement_id"]
    topic = f"nodegarden/{SENSOR}/{measurement}"
    generation = packet["node_generation"]
    ws = RecordingWS()
    influx = Mock(spec=FakeInflux())
    influx.measurement_ref = FakeInflux.measurement_ref
    influx.write_points = Mock()
    processor = IngestionProcessor(db, influx, ws)
    ts = 1798185603 + fraction
    data = {"raw": 2032, "unscaled": True} if raw else {"value": 22.5, "unit": channel["unit"]}

    def ingest(token, **payload):
        processor._process(topic, json.dumps({
            "node_generation": token, "ts": ts, "runtime_mode": "continuous", **payload,
        }).encode())

    ingest("gen_old", **data)
    ingest(generation, error="sensor_not_found")
    influx.write_points.assert_not_called()
    assert [e for _, e, _ in ws.events if e.startswith("sensor_")] == ["sensor_error"]

    ingest(generation, **data)
    line, = influx.write_points.call_args.args
    assert f"measurement_id={measurement}" in line and f"registration_generation={generation}" in line
    persisted = int(line.rsplit(" ", 1)[-1])
    assert persisted == int(ts * 1_000_000_000)
    assert ("raw=2032i" in line and "value=" not in line) if raw else "value=22.5" in line
    reading, = [p for c, e, p in ws.events if c == f"data:{SENSOR}" and e == "sensor_reading"]
    assert reading["registration_id"] == detail["registration_id"] == registration_id(generation)
    assert generation not in json.dumps(reading)
    assert reading["measurement_id"] == measurement
    assert reading["node_id"] == SENSOR and reading["time"] == "2026-12-25T08:00:03Z"
    # Compare the persisted nanoseconds, including the writer's float conversion.
    stamp = "2026-12-25T08:00:03Z"
    if fraction:
        stamp = f"2026-12-25T08:00:03.{persisted % 1_000_000_000:09d}Z"
        assert reading["reading_time"] == stamp
    else:
        assert "reading_time" not in reading

    # Read the same point via the public inventory and a local Influx reply.
    influx.query.return_value = {"results": [{"series": [{
        "tags": {"node_id": SENSOR, "measurement_id": measurement, "unit": data.get("unit", "")},
        "columns": ["time", "value", "raw", "uncalibrated", "unscaled", "runtime_mode"],
        "values": [[stamp, data.get("value"), data.get("raw"), False, raw, "continuous"]],
    }]}]}
    hub.state.influxdb = influx
    hub.state.calibration_sessions = CalibrationSessions()
    code, inventory = _http(hub, f"/api/nodes/{SENSOR}/measurement-inventory")
    assert code == 200, inventory
    assert inventory["registration_id"] == reading["registration_id"]
    assert inventory["applied_version"] == detail["applied_version"]
    item, = [i for i in inventory["items"] if i["measurement_id"] == measurement]
    assert item["has_reported"]
    assert datetime.fromisoformat(item["latest"]["timestamp"]) == datetime.fromisoformat(stamp)
    assert item["latest"]["value"] == reading["value"] == data.get("value")
    assert item["latest"]["raw"] == reading["raw"] == data.get("raw")
    assert item["latest"]["unscaled"] == reading["unscaled"] == raw


def listed(camera_db, generation=None):
    app = FastAPI()
    app.state.db = camera_db.db
    app.include_router(camera_router)
    url = f"/api/nodes/{NODE}/camera/snapshots?fetch_status=stored"
    if generation:
        url += f"&registration_id={registration_id(generation)}"
    return _http(app, url)


def test_camera_filtered_read_excludes_pre_reinstall_history(camera_db):
    old = camera_db.generation
    seed_snapshot(camera_db, old, "old")
    current = reinstall(camera_db)
    code, stale = listed(camera_db, old)
    assert code == 409 and stale["detail"]["error"] == "registration_changed"
    assert listed(camera_db, current) == (200, {"items": [], "has_more": False})
    code, history = listed(camera_db)
    assert code == 200 and history["items"][0]["before_last_reinstall"]
    seed_snapshot(camera_db, current, "new")
    assert {i["snapshot_id"] for i in listed(camera_db)[1]["items"]} == {"old", "new"}
    result, = listed(camera_db, current)[1]["items"]
    assert result["snapshot_id"] == "new" and not result["before_last_reinstall"]


def test_camera_only_current_stored_frame_emits_correlatable_evidence(camera_db):
    accept_status(camera_db)
    generation = camera_db.generation
    ws = RecordingWS()
    capture_id = "0badf00d:1"
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register(capture_id)
        fetcher = ImageFetcher(
            camera_db.db, None, str(camera_db.snapshots), ws, camera_port=port,
            address_validator=lambda _: host, retry_delays=(0.0,),
        )
        try:
            handler = CameraNotificationHandler(camera_db.db, fetcher)
            for token in ("gen_old", generation):
                message = event(token, capture_id)
                handler._process(f"nodegarden/{NODE}/camera", json.dumps(message).encode())
        finally:
            fetcher.shutdown()
    payload, = [p for c, e, p in ws.events if c == f"camera:{NODE}" and e == "snapshot_available"]
    assert payload["registration_id"] == registration_id(generation)
    code, result = listed(camera_db, generation)
    assert code == 200
    item, = result["items"]
    assert item["snapshot_id"] == payload["snapshot_id"] and item["fetch_status"] == "stored"
    assert item["capture_id"] == capture_id
    image = get_snapshot_image(NODE, item["snapshot_id"], db=camera_db.db)
    assert Path(image.path).read_bytes() == synthetic_jpeg(capture_id)
