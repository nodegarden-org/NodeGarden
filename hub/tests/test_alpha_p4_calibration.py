"""D-9. Replay pH session, inventory and persisted record responses, no transport.

From hub: PYTHONPATH=. python tests/test_alpha_p4_calibration.py --write
"""
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).parent))
from nodegarden.calibration import api
from nodegarden.calibration.session import SessionManager
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.node_detail.service import build_measurement_inventory
from test_alpha_p4_configuration_fixtures import MANAGE, SEEDS, _database, seed_node
from test_node_detail_a1 import FakeInflux

FILE = MANAGE / "calibration-hub.json"
NODE = "90723C"
DEVICE = "ph_1"
NOW = "2026-12-13T10:40:00Z"
OLD = "2026-11-12T09:00:00Z"


def seed(db, n, mode):
    # Alternate, validated manual installations for blocked and dual-device cases.
    if mode in ("multiple", "blocked"):
        n = dict(n, channels=[c for c in n["channels"] if c["id"] == DEVICE])
        if mode == "multiple":
            n["channels"].append(dict(n["channels"][0], id="ph_2", instanceKey="analog_ph#2"))
        else:
            n.update(power="battery")
    if mode == "multiple":
        from test_alpha_p4_configuration_fixtures import payload
        body, keys = payload(n)
        body["devices"]["ph_2"]["pin"] = 35
        with patch("test_alpha_p4_configuration_fixtures.payload", return_value=(body, keys)):
            return seed_node(db, n)
    return seed_node(db, n)


def inventory(db, manager, nid=NODE, *, readings=False):
    resp = build_measurement_inventory(
        db.get_connection(), FakeInflux([]), manager, nid,
        generated_at=datetime.fromisoformat(NOW),
    ).response.model_dump(mode="json")
    if readings:
        return {item["device_id"]: {k: item[k] for k in ("state", "active_calibration", "calibration_workflow")}
                for item in resp["items"]}
    return {d["device_id"]: d["calibration"] for d in resp["device_actions"]}


def ack(db, cmd, outcome):
    conn = db.get_connection()
    row = conn.execute("SELECT c.*,n.provisioning_state FROM node_commands c JOIN nodes n "
                       "USING(node_id) WHERE command_id=?", (cmd,)).fetchone()
    DeliveryEngine(db, Mock())._deliver_one(conn, row)
    assert AckHandler(db)._handle_ack(NODE, row["cmd_type"], outcome, {"command_id": cmd})


def run(db, outcome, *, device=DEVICE, other='ph_2', values=(4, 7), previous_values=(4, 10)):
    mgr = SessionManager()
    def start():
        response = api.start_session(NODE, api.StartSessionRequest(device_id=device), db, mgr)
        ack(db, response.pop("command")["command_id"], "applied")
        return response

    def feed(values, at):
        for i, raw in enumerate(values):
            mgr.add_sample(NODE, device, raw, at + i)
        return dict(read=api.get_active_session(NODE, db, mgr), samples=values)

    def capture(value):
        return api.add_reference_point(NODE, mgr.get(NODE).session_id,
                                       api.ReferencePointRequest(reference_value=value), db, mgr)

    def save():
        return api.save_calibration(NODE, mgr.get(NODE).session_id, db, mgr)

    with patch.object(api, "_now", return_value=OLD), patch("nodegarden.calibration.session._now_iso", return_value=OLD):
        start()
        feed([3000] * 6, 0)
        capture(previous_values[0])
        feed([1100] * 6, 20)
        capture(previous_values[1])
        previous = save()
        ack(db, previous["command"]["command_id"], "applied")

    old_id = previous["calibration_id"]
    data = dict(old=api.get_calibration(NODE, old_id, db))
    assert data["old"]["status"] == "active"
    data["start"] = start()
    sid = data["start"]["session_id"]
    streaming = inventory(db, mgr, readings=True)
    data["during"] = streaming[device]
    assert streaming[device]["calibration_workflow"] == dict(
        state="calibrating", session_id=sid, candidate_calibration_id=None)
    assert streaming[device]["state"] == "unknown"
    assert streaming[device]["active_calibration"]["calibration_id"] == old_id
    assert streaming[other]["calibration_workflow"] is None
    data["other"] = inventory(db, mgr)[other]
    with pytest.raises(HTTPException) as err:
        api.start_session(NODE, api.StartSessionRequest(device_id=other), db, mgr)
    assert err.value.status_code == 409
    data["settling"] = feed([2490, 2450, 2360, 2310, 2290, 2250], 0)
    assert not data["settling"]["read"]["stability"]["is_stable"]
    with pytest.raises(HTTPException) as err:
        capture(values[0])
    assert err.value.status_code == 409
    sess = mgr.get(NODE)
    mgr.mark_timeout_warnings(now_epoch=sess._started_at_epoch + 301, timeout_seconds=300)
    data["warning"] = api.get_active_session(NODE, db, mgr)
    sess.timeout_warning = False  # continue the separate normal, pre-warning branch
    assert data["warning"]["timeout_warning"]
    data["stable"] = feed([2250, 2251, 2249, 2251, 2249, 2250], 20)
    data["one"] = capture(values[0])
    assert data["one"]["stability"]["is_stable"]  # capture does not reset the window
    with pytest.raises(HTTPException) as err:
        capture(values[0])
    assert err.value.status_code == 422
    data["close"] = feed([2250, 2251, 2249, 2251, 2249, 2250], 40)
    with pytest.raises(HTTPException) as err:
        capture(values[1])
    assert err.value.status_code == 422
    data["refusal"] = err.value.detail
    assert len(sess.reference_points) == 1
    data["moving"] = feed([2200, 1950, 1640, 1440, 1310, 1300], 60)
    data["ready"] = feed([1300, 1301, 1299, 1300, 1301, 1299], 80)
    data["two"] = capture(values[1])
    saved = save()
    cid = saved["calibration_id"]
    assert mgr.get(NODE) is None
    data["candidate"] = api.get_calibration(NODE, cid, db)
    assert data["candidate"]["status"] == "pending_apply"
    data["waiting"] = inventory(db, mgr, readings=True)[device]
    assert data["waiting"]["calibration_workflow"] == dict(
        state="pending_apply", session_id=sid, candidate_calibration_id=cid)
    assert data["waiting"]["active_calibration"]["calibration_id"] == old_id
    data["pending"] = inventory(db, mgr)[device]
    data["saved"] = saved
    assert api.get_calibration(NODE, old_id, db)["status"] == "active"
    if outcome == "invalidated":
        api.invalidate_calibration(NODE, cid, db)
    else:
        ack(db, saved["command"]["command_id"], outcome)
    data["after"] = inventory(db, mgr, readings=True)[device]
    assert data["after"]["calibration_workflow"] is None
    assert data["after"]["active_calibration"]["calibration_id"] == (cid if outcome == "applied" else old_id)
    data["record"] = api.get_calibration(NODE, cid, db)
    assert data["record"]["status"] == ("active" if outcome == "applied" else "invalid")
    assert api.get_calibration(NODE, old_id, db)["status"] == ("superseded" if outcome == "applied" else "active")
    again = start()
    result = api.abort_session(NODE, again["session_id"], db, mgr)
    assert mgr.get(NODE) is None and result["status"] == "aborted"
    data["abort"] = result["status"]
    # Replace random IDs only. The reference rebinds every identity for each operation.
    encoded = json.dumps(data)
    for key, value in [(sid, "session"), (old_id, "previous"), (cid, "candidate"),
                       (saved["command"]["command_id"], "command"),
                       (data["old"]["session_context"]["session_id"], "prior-session")]:
        encoded = encoded.replace(key, value)
    return json.loads(encoded)


def generate(outcome="applied"):
    source = json.loads(SEEDS.read_text())
    household = next(x for x in source["seeds"] if x["id"] == "household")
    result = {}
    for mode in ["normal", "blocked", "multiple"]:
        with tempfile.TemporaryDirectory() as tmp:
            db = _database(Path(tmp), household, source["generated_at"])
            n = next(x for x in household["nodes"] if x["nodeId"] == NODE)
            profile = seed(db, n, mode)
            result[mode] = dict(actions=inventory(db, SessionManager()))
            if mode != "normal":
                result[mode]["profile"] = profile
            if mode == "multiple":
                with patch.object(api, "_now", return_value=NOW), patch("nodegarden.calibration.session._now_iso", return_value=NOW):
                    result["trace"] = run(db, outcome)
            db.close()
    if outcome == "applied":
        rejected = generate("rejected")["trace"]
        result["trace"]["rejected"] = rejected["record"]
        result["trace"]["retained"] = rejected["after"]
    return result


def test_ph_fixture():
    assert json.loads(FILE.read_text()) == generate()


@pytest.mark.parametrize("outcome", ["rejected", "invalidated"])
def test_invalid_candidate_keeps_active(outcome):
    assert generate(outcome)["trace"]["record"]["status"] == "invalid"


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    FILE.write_text(json.dumps(generate(), indent=2, sort_keys=True) + "\n")
