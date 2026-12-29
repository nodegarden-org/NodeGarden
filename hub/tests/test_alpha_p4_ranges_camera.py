"""D-9 replay of EC, range anchors and camera revisions. Temporary databases only."""
import copy
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).parent))
import test_alpha_p4_calibration as cal
import test_alpha_p4_configuration_fixtures as cfg
from nodegarden.analog_scaling import api
from nodegarden.analog_scaling.session import AnalogScalingManager

FILE = cfg.MANAGE / "ranges-camera.json"
BED, CAMERA = "4F21A0", "C4A012"


def ec_run(db, node, outcome):
    # Exercise both actions on one registration, including the other-device lock.
    cfg.seed_node(db, dict(node, nodeId=cal.NODE))
    with patch.object(cal.api, "_now", return_value=cal.NOW), patch(
        "nodegarden.calibration.session._now_iso", return_value=cal.NOW
    ):
        return cal.run(db, outcome, device="ec_1", other="ph_1",
                       values=(1413, 2760), previous_values=(1200, 3000))


def scale(db, profile, pair, device):
    request = Mock()
    request.app.state.analog_scaling = AnalogScalingManager()
    records = []
    for index, point in enumerate(("dry", "wet")):
        time = f"2026-12-13T10:4{index}:00Z"
        now = datetime.fromisoformat(time)
        with patch.object(api, "datetime", wraps=datetime) as clock, patch(
            "nodegarden.analog_scaling.session._now_iso", return_value=now.replace(second=2).isoformat()
        ):
            clock.now.return_value = now.replace(second=2)
            body = api.CaptureRequest(point=point)
            def capture():
                return api.capture_anchor(BED, device, body, request, db)
            for raw, error in [(None, "no_raw"), (dict(raw=2, time=cal.OLD), "stale_reading")]:
                with patch.object(api, "_get_latest_raw", return_value=raw), pytest.raises(HTTPException) as e:
                    capture()
                assert e.value.detail["error"] == error
            with patch.object(api, "_get_latest_raw", return_value=dict(raw=pair[index], time=time)):
                result = capture()
            records.append(dict(response=result, status=api.get_scaling_session(BED, device, request, db)))
    options = dict(unit="cm", out_dry=-10.25, out_wet=80) if device == "analog_1" else {}
    def apply():
        return api.apply_scaling(BED, device, api.ApplyRequest(**options), request, db)
    if pair[0] == pair[1]:
        with pytest.raises(HTTPException) as e:
            apply()
        assert e.value.detail["error"] == "raw_equality"
        return dict(records=records, refusal=e.value.detail)
    result = apply()
    push = result["config_push"]
    assert push["desired_version"] == 4, (device, push)
    with pytest.raises(HTTPException) as e:
        apply()
    assert e.value.detail["error"] == "config_not_in_sync"
    revision = cfg.get_revision(BED, 4, db)["body"]
    expected = copy.deepcopy(profile["body"])
    expected["devices"][device]["params"] = result["params"]
    assert expected == revision
    return dict(profile=profile, records=records, params=result["params"],
                refusal=e.value.detail, sync=push["sync_status"])


@patch("nodegarden.onboarding.api.time")
def generate(clock):
    clock.time.return_value = 4
    data = json.loads(cfg.SEEDS.read_text())
    seed = next(x for x in data["seeds"] if x["id"] == "household")
    nodes = {n["nodeId"]: n for n in seed["nodes"]}
    hardware = json.loads((cfg.MANAGE / "hardware-hub.json").read_text())
    answers = {"maxAge": api.DEFAULT_MAX_AGE_SECONDS}
    for case in ("applied", "rejected", "soil", "increasing", "equal", "generic",
                 "scaled", "camera", "legacy", "queued"):
        with tempfile.TemporaryDirectory() as tmp:
            db = cfg._database(Path(tmp), seed, data["generated_at"])
            try:
                if case in ("applied", "rejected"):
                    trace = ec_run(db, nodes["5C02B7"], case)
                    if case == "applied":
                        answers["ec"] = dict(trace=trace, actions={})
                        for nid in ["5C02B7", "3A11F0"]:
                            cfg.seed_node(db, nodes[nid])
                            answers["ec"]["actions"][nid] = cal.inventory(db, cal.SessionManager(), nid)["ec_1"]
                    else:
                        answers["ec"]["trace"].update(rejected=trace["record"], retained=trace["after"])
                    continue
                if case in ("camera", "legacy", "queued"):
                    n = dict(nodes[CAMERA], connectivity="offline" if case == "queued" else "online")
                    body, keys = cfg.payload(n)
                    if case == "legacy":
                        body["camera"].update(snapshot_resolution="uxga", snapshot_interval=720, storage_mode="both")
                    with patch.object(cfg, "payload", return_value=(body, keys)):
                        profile = cfg.seed_node(db, n)
                    conn = db.get_connection()
                    conn.execute("UPDATE nodes SET has_camera=1, psram_size=4194304 WHERE node_id=?", (CAMERA,))
                    profile["actions"] = cfg.actions(db, CAMERA)
                    wanted = copy.deepcopy(body)
                    wanted["camera"].update(snapshot_interval=900, storage_mode="hub")
                    response = cfg.push_config(CAMERA, cfg.ConfigBody(**wanted), db)
                    assert response.status_code == 201
                    assert cfg.get_revision(CAMERA, 4, db)["body"] == wanted
                    answers[case] = dict(profile=profile, requested=wanted["camera"])
                    continue
                body = copy.deepcopy(hardware[BED]["revision"]["body"])
                keys = {d["instance_key"]: d["device_id"] for d in hardware[BED]["revision"]["wiring_plan"]["devices"]}
                device = "soil_1"
                if case in ("generic", "scaled"):
                    device = "analog_1"
                    keys = {"generic_analog#1": device}
                    body.update(devices={device: dict(type="generic_analog", pin=34, rom=None)}, intervals={device: 30})
                    if case == "scaled":
                        body["devices"][device]["params"] = dict(v_min=600, v_max=3300, out_min=5, out_max=85, unit="cm")
                with patch.object(cfg, "payload", return_value=(body, keys)):
                    profile = cfg.seed_node(db, nodes[BED])
                pair = (3200, 1200) if case == "soil" else (1200, 1200 if case == "equal" else 3200)
                answers[case] = scale(db, profile, pair, device)
            finally:
                db.close()
    return answers


def test_ranges_camera_wire_answers():
    assert json.loads(FILE.read_text()) == generate()


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    FILE.write_text(json.dumps(generate(), sort_keys=True, indent=2) + "\n")
