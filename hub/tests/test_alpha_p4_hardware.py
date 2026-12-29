"""D-9. Real, stored applied revisions and planner previews for P4.3b.
Regenerate from hub with PYTHONPATH=. python tests/test_alpha_p4_hardware.py --write
"""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parent))

from nodegarden.wiring.model import plan_fingerprint
from nodegarden.wiring.planner import plan_standard
from nodegarden.wiring.errors import PlannerRefusal
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.node_detail.service import build_node_snapshot
from nodegarden.onboarding.api import ConfigBody, get_config_state, get_revision, push_config, validate_config
from test_alpha_p4_configuration_fixtures import MANAGE, SEEDS, _database, actions, add_node, payload
from wiring_stress_support import (
    BH1750, BME280, DS18B20, EC_BNC, EC_BUDGET, FLOAT, PH, SOIL, reference, visual,
)

FILE = MANAGE / "hardware-hub.json"


def device(recipe, key=None, interval=30):
    builder = reference if recipe == BME280 else visual
    return {**builder(key or recipe + "#1", recipe),
            "operational_settings": {"interval_seconds": interval}}


# Separate planner-backed installations. These are explicit original
# purchases/claims, never inferred from the manual payload's device type.
SOIL1 = device(SOIL)
SOIL2 = device(SOIL, SOIL + "#2")
WATER = device(DS18B20, "ds18b20#1")
PROBE = device(PH, "analog_ph#1")
LEVEL = device(FLOAT, "float_switch#1")
LIGHT = device(BH1750)
AIR = device(BME280)
EC = device(EC_BNC, "analog_ec#1")
BED = [device(SOIL, interval=45), LIGHT]
TANK = [WATER, PROBE, LEVEL]
CASES = {
    "90723C": (TANK, [
        [WATER, PROBE], [WATER, LEVEL], [PROBE, LEVEL], [WATER], [LEVEL], [PROBE],
        TANK + [LIGHT], TANK + [SOIL1], TANK + [AIR],
        TANK + [device(EC_BUDGET)], TANK + [device(EC_BNC)],
        [WATER, PROBE, SOIL1], [WATER, PROBE, LIGHT],
    ]),
    "4F21A0": (BED, [[SOIL1], [LIGHT], BED + [SOIL2], [SOIL1, SOIL2],
                      BED + [device(DS18B20)], BED + [AIR]]),
    "41D0A3": ([AIR], [[AIR, SOIL1], [AIR, LIGHT], [AIR, device(DS18B20)],
                        [AIR, device(PH)], [AIR, SOIL1, SOIL2]]),
    "3A11F0": ([EC], [[device(EC_BUDGET)], [EC, device(PH)], [EC, SOIL1]]),
}


def config(devices, **extra):
    return ConfigBody(wiring_request={"devices": devices, "preserve_existing": True}, **extra)


def install(db, n, devices):
    nid = n["nodeId"]
    add_node(db, nid, name=n["name"], board_profile_id=n["board"],
             connectivity=n["connectivity"], garden_id=n["gardenId"],
             system_id=n["systemId"], power_policy=n["power"], config=payload(n)[0])
    conn = db.get_connection()
    conn.execute("UPDATE nodes SET board_identity_source='reported' WHERE node_id=?", (nid,))
    with patch("nodegarden.onboarding.api.time") as clock:
        clock.time.return_value = 3
        answer = push_config(nid, config(devices), db)
    assert answer.status_code == 201, answer.body
    cid = json.loads(answer.body)["command"]["command_id"]
    cmd = conn.execute("SELECT c.*,n.provisioning_state FROM node_commands c JOIN nodes n USING(node_id) WHERE command_id=?", (cid,)).fetchone()
    DeliveryEngine(db, Mock())._deliver_one(conn, cmd)
    assert AckHandler(db)._handle_ack(nid, "config", "applied", {"command_id": cid})
    state = get_config_state(nid, db)
    assert state["applied_version"] == 3 and state["sync_status"] == "in_sync", state
    rev = get_revision(nid, state["applied_version"], db)
    assert rev["body"] == state["desired_config"]
    rev.pop("created_at")
    # The P3 session represents the first registration by ordinal 1.
    generation = conn.execute("SELECT registration_generation FROM nodes WHERE node_id=?", (nid,)).fetchone()[0]
    assert generation and cmd["generation_id"] == generation
    rev["generation"] = 1
    assert not build_node_snapshot(conn, nid).calibrations
    assert not conn.execute("SELECT 1 FROM calibration_records WHERE node_id=?", (nid,)).fetchone()
    return rev


def generate():
    source = json.loads(SEEDS.read_text())
    nodes = {}
    for seed in source["seeds"]:
        if seed["id"] not in ("household", "small"):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            db = _database(Path(tmp), seed, source["generated_at"])
            for n in seed["nodes"]:
                nid = n["nodeId"]
                if nid not in CASES:
                    continue
                original, proposals = CASES[nid]
                rev = install(db, n, original)
                variants = [(n["board"], "reported")]
                if n["board"] == "bp_devkit30":
                    variants.append(("bp_devkit38", "manual"))
                previews = {}
                nodes[nid] = dict(revision=rev, actions=actions(db, nid), previews=previews)
                for board, source_kind in variants:
                    db.get_connection().execute("UPDATE nodes SET board_profile_id=?, board_identity_source=? WHERE node_id=?", (board, source_kind, nid))
                    for i, requests in enumerate([original, *proposals]):
                        response = validate_config(nid, config(requests), db)
                        entry = dict(request=requests, board_profile_id=board, board_identity_source=source_kind,
                                     discovered={"i2c": [], "onewire": {}})
                        if hasattr(response, "status_code"):
                            assert response.status_code == 422
                            response = dict(valid=False, **json.loads(response.body))
                        if response["valid"]:
                            entry["plan"] = response["wiring_plan"]
                        else:
                            entry["refusal"] = {"errors": response["errors"]}
                        previews[f"{nid}-{board}-{i}"] = entry
                # Bind subsequent edits only where the same recorded answer
                # holds with the newly installed plan as preservation input.
                for entry in previews.values():
                    entry["bases"] = [rev["wiring_plan"]["plan_fingerprint"]]
                    if "plan" not in entry:
                        continue
                    for prior in previews.values():
                        previous = prior.get("plan")
                        if not previous or previous["plan_fingerprint"] in entry["bases"]:
                            continue
                        try:
                            result = plan_standard(
                                node_id=nid, board_profile_id=entry["board_profile_id"],
                                board_identity_source=entry["board_identity_source"],
                                requests=entry["request"], previous_plan=previous,
                                discovered=entry["discovered"])
                        except PlannerRefusal:
                            continue
                        if plan_fingerprint(result) == entry["plan"]["plan_fingerprint"]:
                            entry["bases"].append(previous["plan_fingerprint"])
            db.close()
    return nodes


def test_hardware_edits_bind_the_review_and_respect_payload_idempotency(tmp_path):
    source = json.loads(SEEDS.read_text())
    seed = next(s for s in source["seeds"] if s["id"] == "household")
    db = _database(tmp_path, seed, source["generated_at"])
    nid = "3A11F0"
    n = next(n for n in seed["nodes"] if n["nodeId"] == nid)
    before = install(db, n, [EC])
    replacement = [device(EC_BUDGET)]
    proposed = validate_config(nid, config(replacement), db)["wiring_plan"]
    assert proposed["plan_fingerprint"] != before["wiring_plan"]["plan_fingerprint"]
    response = push_config(nid, config(replacement,
        expected_plan_fingerprint=before["wiring_plan"]["plan_fingerprint"]), db)
    assert response.status_code == 409
    assert json.loads(response.body)["detail"]["error"] == "wiring_plan_changed"
    # A recipe change alone may still serialize to the SAME runtime payload.
    same = push_config(nid, config(replacement, expected_plan_fingerprint=proposed["plan_fingerprint"]), db)
    assert same == get_config_state(nid, db)
    assert same["desired_version"] == same["applied_version"] == 3
    assert get_revision(nid, 3, db)["wiring_plan"] == before["wiring_plan"]
    assert db.get_connection().execute("SELECT COUNT(*) FROM node_commands").fetchone()[0] == 1
    different = push_config(nid, config([device(EC_BUDGET, interval=60)],
        expected_plan_fingerprint=proposed["plan_fingerprint"]), db)
    assert different.status_code == 201
    assert get_config_state(nid, db)["applied_version"] == 3
    db.close()


def test_stored_revisions_and_hardware_previews():
    assert json.loads(FILE.read_text()) == generate()


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    FILE.write_text(json.dumps(generate(), sort_keys=True, indent=1) + "\n")
