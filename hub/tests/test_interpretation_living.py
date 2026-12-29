"""Revision-bound calibration and analog ranges on disposable databases only."""
import json
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

from nodegarden.analog_scaling import api as ranges
from nodegarden.analog_scaling.session import AnalogScalingManager
from nodegarden.calibration import api
from nodegarden.node_detail.registration import registration_id

sys.path.insert(0, str(Path(__file__).parent))
import test_alpha_p4_calibration as cal
import test_alpha_p4_configuration_fixtures as cfg


@pytest.fixture
def installation(tmp_path):
    data = json.loads(cfg.SEEDS.read_text())
    seed = next(x for x in data["seeds"] if x["id"] == "household")
    db = cfg._database(tmp_path, seed, data["generated_at"])
    try:
        yield db, {n["nodeId"]: n for n in seed["nodes"]}
    finally:
        db.close()


def binding(db, node):
    generation = db.get_connection().execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (node,)
    ).fetchone()[0]
    return dict(expected_registration_id=registration_id(generation), expected_applied_version=3)


def refused(action, code=409):
    with pytest.raises(HTTPException) as e:
        action()
    assert e.value.status_code == code, e.value


@pytest.mark.parametrize("source,device,refs,ack", [
    (cal.NODE, "ph_1", [4, 7], "applied"),
    ("5C02B7", "ec_1", [1413, 2760], "rejected"),
])
def test_each_reference_requires_its_own_current_window(installation, source, device, refs, ack):
    db, nodes = installation
    node = cal.NODE
    cfg.seed_node(db, dict(nodes[source], nodeId=node))
    target = binding(db, node)
    sessions = cal.SessionManager()

    def start(**kw):
        return api.start_session(node, api.StartSessionRequest(device_id=device, **(target | kw)), db, sessions)

    refused(lambda: start(expected_registration_id="previous"))
    refused(lambda: start(expected_applied_version=1))
    opened = start()
    sid = opened["session_id"]
    cal.ack(db, opened["command"]["command_id"], "applied")
    refused(start)

    def read():
        return api.get_active_session(node, db, sessions, evidence=True)

    def capture(index, window):
        body = api.ReferencePointRequest(reference_value=refs[index], expected_window=window, expected_point=index)
        return api.add_reference_point(node, sid, body, db, sessions)

    with patch.object(api, "time") as clock:
        clock.time.return_value = 6
        sessions.add_sample(node, "other", 3000, 1)
        sessions.add_sample(node, device, 3000, 2, "other-registration")
        assert not read()["signal_samples"]
        for t in range(1, 7):
            sessions.add_sample(node, device, 2150, t)
        first = read()
        assert first["signal_samples"] == [2150]*6
        assert first["stable_window"] == 1 and first["valid_for_ms"] == 6000
        refused(lambda: capture(1, 1))
        clock.time.return_value = 13
        refused(lambda: capture(0, 1))
        assert read()["stable_window"] is None
        for index, raw in enumerate((2150, 1220)):
            for t in range(20+index*20, 26+index*20):
                clock.time.return_value = t
                sessions.add_sample(node, device, raw, t)
            stable = read()
            refused(lambda: capture(index, 1))
            point = capture(index, stable["stable_window"])
            assert point["reference_points"][index]["reference_value"] == refs[index]
            assert not read()["signal_samples"] and not read()["stable_window"]
            refused(lambda: capture(index, stable["stable_window"]))

    result = api.save_calibration(node, sid, db, sessions)
    refused(lambda: api.save_calibration(node, sid, db, sessions), 404)
    cid = result["calibration_id"]
    record = api.get_calibration(node, cid, db)
    assert record["status"] == "pending_apply"
    assert record["session_context"]["applied_version"] == 3
    assert record["session_context"]["session_id"] == sid
    cal.ack(db, result["command"]["command_id"], ack)
    final = api.get_calibration(node, cid, db)
    assert final["status"] == ("active" if ack == "applied" else "invalid")


@pytest.mark.parametrize("device,kind,unit,outputs", [
    ("soil_1", "analog_soil", "%", (0,100)),
    ("analog_1", "generic_analog", "cm", (-10.25,80)),
])
def test_range_binds_timestamp_and_anchor_pair(installation, device, kind, unit, outputs):
    db, nodes = installation
    node = "4F21A0"
    body, _ = cfg.payload(nodes[node])
    body.update(devices={device: dict(type=kind, pin=34, rom=None)}, intervals={device: 30})
    with patch.object(cfg, "payload", return_value=(body, {kind+"#1": device})):
        cfg.seed_node(db, nodes[node])
    target = binding(db, node)
    request = Mock()
    request.app.state.analog_scaling = AnalogScalingManager()
    request.app.state.calibration_sessions = cal.SessionManager()

    def evidence():
        return ranges.get_scaling_session(node, device, request, db, evidence=True)

    for index, (key, raw) in enumerate((("dry",3200),("wet",1200))):
        stamp = f"2026-12-13T10:4{index}:00Z"
        captured = datetime.fromisoformat(stamp).replace(second=2)
        with patch.object(ranges, "datetime", wraps=datetime) as clock, patch(
            "nodegarden.analog_scaling.session._now_iso", return_value=captured.isoformat()
        ), patch.object(ranges, "_get_latest_raw", return_value=dict(raw=raw, time=stamp)):
            clock.now.return_value = captured
            assert evidence()["latest"] == dict(raw=raw, reading_time=stamp, age_seconds=2)

            def capture(**kw):
                params = dict(point=key, expected_reading_time=stamp, expected_raw=raw, **target)
                return ranges.capture_anchor(node, device, ranges.CaptureRequest(**(params|kw)), request, db)
            refused(lambda: capture(expected_raw=raw+1))
            refused(lambda: capture(expected_registration_id="previous"))
            capture()
            if not index:
                refused(lambda: capture(point="wet"))
            status = evidence()

    def apply(**kw):
        params = dict(unit=unit, out_dry=outputs[0], out_wet=outputs[1], expected_anchors=status["anchors"], **target)
        return ranges.apply_scaling(node, device, ranges.ApplyRequest(**(params|kw)), request, db)

    refused(lambda: apply(expected_anchors={}))
    refused(lambda: apply(expected_applied_version=1))
    refused(lambda: apply(out_wet=outputs[0]), 422)
    result = apply()
    push = result["config_push"]
    assert push["registration_id"] == target["expected_registration_id"]
    assert push["command"]["command_id"] and push["desired_version"] > 3 and push["applied_version"] == 3
    assert push["desired_config"]["devices"][device]["params"] == dict(
        v_min=1200, v_max=3200, out_min=outputs[1], out_max=outputs[0], unit=unit)
    refused(apply)
