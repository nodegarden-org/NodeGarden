"""D-9. Record Node Detail answers for P4.3a using only temporary SQLite
databases and a mock transport. From hub: PYTHONPATH=. python
tests/test_alpha_p4_configuration_fixtures.py --write
"""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException, Request

sys.path.insert(0, str(Path(__file__).parent))

from nodegarden.api.nodes import PatchNodeRequest, get_node, patch_node
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.commands.service import command_to_dict
from nodegarden.node_detail.actions import _config_push, evaluate_node_actions
from nodegarden.node_detail.service import build_node_snapshot
from nodegarden.onboarding.api import (
    ConfigBody, get_config_state, get_revision, push_config, validate_config,
)
from nodegarden.onboarding.config_validator import normalize
from test_alpha_p4_reference_fixtures import MANAGE, SEEDS, _database, add_node

FIXTURE = MANAGE / "configuration-hub.json"
KEYS = ("config_push", "config_validate", "rename_node", "move_node")
# Test inputs only. Fleet's counting fixtures deliberately represent each
# output as a separate device. For configuration, seed physical devices.
PINS = {"ds18b20": 18, "analog_ph": 34, "analog_ec": 35,
        "analog_soil": 34, "float_switch": 19}


def payload(node):
    devices, intervals, keys = {}, {}, {}
    for channel in node["channels"]:
        key = channel["instanceKey"]
        if key in keys:
            continue
        kind = key.split("#")[0]
        kind = {"air_bme280_compatible": "bme280", "capacitive": "analog_soil",
                "capacitive_soil": "analog_soil"}.get(kind, kind)
        device = "air_1" if kind == "bme280" else channel["id"]
        keys[key] = device
        devices[device] = {"type": kind, "pin": PINS.get(kind)}
        intervals[device] = 300 if node["power"] == "battery" else 30
    if node["nodeId"] == "5C02B7":
        intervals["ec_1"] = 45
    body = normalize({
        "devices": devices, "intervals": intervals, "power_policy": node["power"],
        "power_io": {"battery_adc_pin": 32, "battery_voltage_divider": 2}
        if node["power"] == "battery" else None,
        "camera": {"snapshot_resolution": "svga", "stream_resolution": "vga",
                   "snapshot_interval": 300, "storage_mode": "hub"} if node["camera"] else None,
    })
    return body, keys


def actions(db, nid):
    conn = db.get_connection()
    result = evaluate_node_actions(conn, build_node_snapshot(conn, nid), None)
    return {k: getattr(result, k).model_dump() for k in KEYS}


def seed_node(db, n):
    nid = n["nodeId"]
    body, keys = payload(n)
    add_node(db, nid, name=n["name"], board_profile_id=n["board"],
             connectivity=n["connectivity"], garden_id=n["gardenId"],
             system_id=n["systemId"], power_policy=n["power"], config=body,
             sleep_phase="sleeping" if nid == "2B9D55" else "awake")
    conn = db.get_connection()
    # Match the existing installation's revision 3.
    conn.execute("""INSERT INTO node_config_revisions
        (node_id,config_version,payload_json,origin,created_at)
        SELECT node_id,3,payload_json,origin,created_at FROM node_config_revisions
        WHERE node_id=? AND config_version=1""", (nid,))
    conn.execute("""UPDATE node_config_state SET desired_config_version=3,
        last_sent_config_version=3,last_applied_config_version=3 WHERE node_id=?""", (nid,))
    if keys:
        valid = validate_config(nid, ConfigBody(**body), db)
        assert valid["valid"], (nid, valid["errors"])
    rev = get_revision(nid, 3, db)
    state = get_config_state(nid, db)
    assert rev["body"] == state.pop("desired_config")
    return dict(state=state, body=rev["body"], keys=keys, actions=actions(db, nid))


def lifecycle(db, nid, outcome):
    conn = db.get_connection()
    body = get_revision(nid, 3, db)["body"]
    body["intervals"] = dict.fromkeys(body["devices"], 60)
    with patch("nodegarden.onboarding.api.time") as clock:
        clock.time.return_value = 4
        answer = push_config(nid, ConfigBody(**body), db)
    assert answer.status_code == 201
    cid = json.loads(answer.body)["command"]["command_id"]

    def command():
        return conn.execute("""SELECT c.*,n.provisioning_state FROM node_commands c
            JOIN nodes n USING(node_id) WHERE command_id=?""", (cid,)).fetchone()

    def read():
        cmd = command_to_dict(conn, command())
        state = get_config_state(nid, db)
        assert cmd["config_version"] == state["desired_version"] == 4
        assert state.pop("desired_config")["intervals"] == body["intervals"]
        return dict(state=state, push=actions(db, nid)["config_push"],
                    command={k: cmd[k] for k in (
                        "cmd_type", "delivery_status", "ack_status",
                        "ack_reason", "failure_reason", "restart_expected")})

    result = {"pending": read()}
    duplicate = push_config(nid, ConfigBody(**body), db)
    assert duplicate == get_config_state(nid, db)
    engine = DeliveryEngine(db, Mock())
    if outcome == "expired":
        conn.execute("UPDATE node_commands SET expires_at='2000-01-01' WHERE command_id=?", (cid,))
        engine._reconcile_timeouts(conn)
    else:
        engine._deliver_one(conn, command())
        result["sent"] = read()
        assert AckHandler(db)._handle_ack(nid, "config", outcome, {
            "command_id": cid, "reason": "config_version_not_newer" if outcome == "rejected" else None,
        })
    result[outcome] = read()
    return result


def metadata(db, nid):
    request = Request({"type": "http", "app": FastAPI()})
    before = get_node(nid, db)
    try:
        patch_node(nid, PatchNodeRequest(garden_id="backyard", system_id="strawberry-tower"), request, db)
        raise AssertionError("cross-Garden assignment accepted")
    except HTTPException as exc:
        assert exc.status_code == 422
        refusal = exc.detail
    assert get_node(nid, db) == before
    after = patch_node(nid, PatchNodeRequest(name="Tank", garden_id="backyard",
                                             system_id="raised-bed"), request, db)
    assert after["config"] == before["config"]
    assert after == get_node(nid, db)
    assert not db.get_connection().execute("SELECT 1 FROM node_commands").fetchone()
    return {"refusal": refusal, "saved": {k: after[k] for k in
            ("node_id", "name", "garden_id", "system_id")}}


def generate():
    source = json.loads(SEEDS.read_text())
    profiles, installations, stages = [], {}, {}
    for seed in source["seeds"]:
        with tempfile.TemporaryDirectory() as tmp:
            db = _database(Path(tmp), seed, source["generated_at"])
            refs = installations[seed["id"]] = {}
            for n in seed["nodes"]:
                if n["provisioning"] != "provisioned":
                    continue
                profile = seed_node(db, n)
                if profile not in profiles:
                    profiles.append(profile)
                refs[n["nodeId"]] = profiles.index(profile)
            if seed["id"] == "household":
                patch_answer = metadata(db, "90723C")
                with patch("nodegarden.ota.operations.unresolved_operation", return_value={}):
                    conn = db.get_connection()
                    hold = _config_push(conn, build_node_snapshot(conn, "90723C")).model_dump()
                for nid, outcome in [("90723C", "applied"), ("90724A", "rejected"),
                                     ("3A11F0", "expired")]:
                    stages.update(lifecycle(db, nid, outcome))
            db.close()
    return dict(installations=installations, profiles=profiles, stages=stages, metadata=patch_answer, hold=hold)


def test_configuration_reference_answers():
    assert json.loads(FIXTURE.read_text()) == generate()


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    FIXTURE.write_text(json.dumps(generate(), indent=2) + "\n")
