"""Scoped editing, same-node replacement, revision and command correlation."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
import json
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException
import pytest

from nodegarden.analog_scaling.session import AnalogScalingManager
from nodegarden.api import commands, nodes
from nodegarden.calibration.session import SessionManager
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.onboarding import api as cfg
from nodegarden.wiring import api as wiring
import test_alpha_p4_configuration_fixtures as data
import test_alpha_p4_hardware as hardware

TANK = "90723C"
BED = "4F21A0"
CAMERA = "C4A012"
EC = "3A11F0"
WRONG = "0" * 64


def _db(tmp_path, *ids):
    source = json.loads(data.SEEDS.read_text())
    seed = next(s for s in source["seeds"] if s["id"] == "household")
    db = data._database(tmp_path, seed, source["generated_at"])
    for n in seed["nodes"]:
        nid = n["nodeId"]
        if nid not in ids:
            continue
        if nid == CAMERA:
            body, keys = data.payload(n)
            body["camera"].update(snapshot_resolution="uxga", snapshot_interval=720, storage_mode="both")
            with patch.object(data, "payload", return_value=(body, keys)):
                data.seed_node(db, n)
            db.get_connection().execute(
                "UPDATE nodes SET has_camera=1, psram_size=4194304 WHERE node_id=?", (CAMERA,))
        else:
            hardware.install(db, n, hardware.CASES[nid][0])
    return db


@pytest.fixture
def db(tmp_path):
    return _db(tmp_path, TANK)


def _detail(db, node=TANK):
    return cfg.get_config_state(node, db, detail=True)


def _body(db, node=TANK, section="intervals", devices=None):
    read = _detail(db, node)
    body = deepcopy(read["applied_config"])
    body["edit"] = {k: read[k] for k in ("registration_id", "applied_version", "desired_version")}
    body["edit"]["section"] = section
    if section == "hardware":
        snapshot = nodes.get_node(node, db)
        body["edit"].update({k: snapshot[k] for k in (
            "board_profile_id", "board_identity_source", "garden_id", "system_id")})
        proposal = hardware.config(devices)
        body.update(devices={}, intervals={}, wiring_request=proposal.wiring_request)
        body["expected_plan_fingerprint"] = wiring.preview_wiring_plan(
            node, proposal.wiring_request, db)["plan_fingerprint"]
    elif section == "intervals":
        body["intervals"] = dict.fromkeys(body["devices"], 75)
    return body


def _submit(db, body, node=TANK):
    response = cfg.push_config(node, cfg.ConfigBody(**body), db)
    assert response.status_code == 201, response.body
    return json.loads(response.body)


def _ack(db, submitted, node=TANK, status="applied"):
    conn = db.get_connection()
    cid = submitted["command"]["command_id"]
    command = conn.execute(
        "SELECT c.*,n.provisioning_state FROM node_commands c JOIN nodes n USING(node_id) "
        "WHERE command_id=?", (cid,)).fetchone()
    DeliveryEngine(db, Mock())._deliver_one(conn, command)
    assert AckHandler(db)._handle_ack(node, "config", status, {"command_id": cid, "reason": "test"})


def _request(**extras):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**extras)))


def test_detail_is_opt_in_registration_scoped_and_does_not_return_credentials(db):
    state = cfg.get_config_state(TANK, db)
    assert "registration_id" not in state
    detail = _detail(db)
    assert detail["registration_id"] == nodes.get_node(TANK, db)["registration_id"]
    assert detail["command"]["config_version"] == detail["applied_version"] == 3
    assert detail["command"]["ack_status"] == "applied"
    assert "payload" not in detail["command"]
    conn = db.get_connection()
    secret = deepcopy(detail["applied_config"])
    secret["devices"]["ph_1"]["params"] = {"password": "private"}
    conn.execute("UPDATE node_config_revisions SET payload_json=? WHERE node_id=? AND config_version=3",
                 (json.dumps(secret), TANK))
    changed = _detail(db)
    assert changed["desired_config"] is changed["applied_config"] is None
    assert "private" not in json.dumps(changed)


def test_one_section_new_revision_does_not_change_applied_or_wiring_until_ack(db):
    full_plan = wiring.get_current_wiring_plan(TANK, db, detail=True)
    assert full_plan["registration_id"] == _detail(db)["registration_id"]
    assert datetime.fromisoformat(full_plan["generated_at"]).tzinfo
    old = full_plan["wiring_plan"]
    body = _body(db)
    check = cfg.validate_config(TANK, cfg.ConfigBody(**body), db)
    assert check["valid"] and "edit" not in check["normalized"]
    result = _submit(db, body)
    read = _detail(db)
    assert read["registration_id"] == result["registration_id"]
    assert read["command"]["command_id"] == result["command"]["command_id"]
    assert read["command"]["delivery_status"] == "pending"
    assert read["desired_config"] == check["normalized"]
    assert read["desired_config"]["intervals"] != read["applied_config"]["intervals"]
    assert wiring.get_current_wiring_plan(TANK, db)["wiring_plan"] == old
    _ack(db, result)
    read = _detail(db)
    assert read["applied_config"] == read["desired_config"]
    installed = wiring.get_current_wiring_plan(TANK, db)
    assert installed["config_version"] == result["desired_version"]
    assert installed["wiring_plan"] == {**old, "config_intervals": body["intervals"]}


@pytest.mark.parametrize("change", ["registration_id", "applied_version", "desired_version",
                                    "different_field", "missing_interval", "non_integer", "repeat"])
def test_reject_stale_or_lossy_edits_before_creation(db, change):
    body = _body(db)
    before = _detail(db)
    if change == "different_field":
        body["sbm_enabled"] = True
    elif change == "missing_interval":
        body["intervals"].pop("ph_1")
    elif change == "non_integer":
        body["intervals"]["ph_1"] = 15.5
    elif change == "repeat":
        body["intervals"] = before["applied_config"]["intervals"]
    else:
        body["edit"][change] = WRONG if change == "registration_id" else 2
    for call in cfg.validate_config, cfg.push_config:
        with pytest.raises(HTTPException) as exc:
            call(TANK, cfg.ConfigBody(**body), db)
        assert exc.value.status_code in (409, 422)
    assert _detail(db) == before


def test_parallel_submissions_claim_exactly_one_version(db):
    base = _body(db)
    barrier = Barrier(2)

    def attempt(interval):
        body = {**base, "intervals": dict.fromkeys(base["intervals"], interval)}
        barrier.wait(timeout=5)
        try:
            return _submit(db, body)["desired_version"]
        except HTTPException as exc:
            assert exc.status_code == 409
            return None
        finally:
            db.get_connection().close()

    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(attempt, (45, 50)))
    assert answers.count(None) == 1
    assert _detail(db)["desired_version"] in answers


@pytest.mark.parametrize("status", ["expired", "rejected"])
def test_confirmed_revision_retained_after_negative_result(db, status):
    initial = _detail(db)
    result = _submit(db, _body(db))
    if status == "expired":
        conn = db.get_connection()
        conn.execute("UPDATE node_commands SET expires_at='2000-01-01' WHERE command_id=?",
                     (result["command"]["command_id"],))
        DeliveryEngine(db, Mock())._reconcile_timeouts(conn)
    else:
        _ack(db, result, status="rejected")
    current = _detail(db)
    assert current["applied_config"] == initial["applied_config"]
    assert current["command"]["delivery_status"] == ("failed" if status == "rejected" else "expired")
    body = _body(db)
    body["intervals"]["ph_1"] = 300
    _submit(db, body)


def test_guarded_metadata_checks_original_placement_and_registration_before_patch(db):
    initial = nodes.get_node(TANK, db)
    identity = {k: initial[k] for k in ("name", "garden_id", "system_id")}
    update = dict(name="New", expected_identity=identity, system_id=None)
    with pytest.raises(HTTPException) as exc:
        nodes.patch_node(TANK, nodes.PatchNodeRequest(**update, expected_registration_id=WRONG),
                         _request(), db)
    assert exc.value.status_code == 409
    body = nodes.PatchNodeRequest(**update, expected_registration_id=initial["registration_id"])
    changed = nodes.patch_node(TANK, body, _request(), db)
    assert changed["name"] == "New" and changed["system_id"] is None
    with pytest.raises(HTTPException) as exc:
        nodes.patch_node(TANK, body, _request(), db)
    assert exc.value.detail["error"] == "identity_changed"
    assert _detail(db)["desired_version"] == 3


def test_wrong_registration_delete_does_not_purge_media_or_end_current_node(db):
    with patch.object(nodes, "purge_node_camera_media") as purge, pytest.raises(HTTPException) as exc:
        nodes.delete_node(TANK, _request(), db, WRONG)
    assert exc.value.status_code == 409
    purge.assert_not_called()
    assert _detail(db)["applied_version"] == 3


def test_removal_rechecks_generation_after_purge(db):
    expected = _detail(db)["registration_id"]
    purge = nodes.purge_node_camera_media

    def change_registration(*args):
        staged = purge(*args)
        db.get_connection().execute(
            "UPDATE nodes SET registration_generation='new-test' WHERE node_id=?", (TANK,))
        return staged

    with patch.object(nodes, "purge_node_camera_media", side_effect=change_registration):
        with pytest.raises(HTTPException) as exc:
            nodes.delete_node(TANK, _request(), db, expected)
    assert exc.value.status_code == 409
    assert db.get_connection().execute(
        "SELECT removed_at FROM nodes WHERE node_id=?", (TANK,)).fetchone()[0] is None


def test_guarded_removal_emits_only_public_identity_for_the_retired_registration(db):
    expected = _detail(db)["registration_id"]
    ws = Mock()
    nodes.delete_node(TANK, _request(ws_manager=ws), db, expected)
    event = ws.broadcast_sync.call_args.args
    assert event[:2] == ("nodes", "node_removed")
    assert event[2]["registration_id"] == expected
    assert "registration_generation" not in event[2]


def test_removal_cleanup_cannot_discard_captures_on_a_later_registration(db):
    expected = _detail(db)["registration_id"]
    calibration, scaling = SessionManager(), AnalogScalingManager()

    def after_commit(node_id):
        calibration.create(node_id, "ph_1", "analog_ph", "test", "new")
        scaling.capture(node_id, "soil_1", "dry", 400, "2026-01-01", "new")

    request = _request(calibration_sessions=calibration, analog_scaling=scaling,
                       ota_sessions=SimpleNamespace(publish_live_grant=after_commit))
    nodes.delete_node(TANK, request, db, expected)
    assert calibration.get(TANK).generation_id == "new"
    assert scaling.get(TANK, "soil_1", "new")["dry"]["raw"] == 400


def test_camera_edit_preserves_legacy_custom_values_and_validates_actual_change(tmp_path):
    db = _db(tmp_path, CAMERA)
    body = _body(db, CAMERA, "camera")
    before = _detail(db, CAMERA)["applied_config"]
    body["camera"].update(storage_mode="hub", stream_resolution="qvga")
    result = _submit(db, body, CAMERA)
    assert result["desired_config"]["camera"]["snapshot_interval"] == 720
    assert result["desired_config"]["camera"]["snapshot_resolution"] == "uxga"
    assert _detail(db, CAMERA)["applied_config"] == before


def test_hardware_cannot_replace_calibrated_probe_even_if_device_id_reused(tmp_path):
    db = _db(tmp_path, EC)
    db.get_connection().execute(
        """INSERT INTO calibration_records(calibration_id,node_id,device_id,sensor_class,
              slope,offset,status,calibrated_at,created_at)
           VALUES ('active',?,'ec_1','analog_ec',1,0,'active','2026-12-15','2026-12-15')""",
        (EC,))
    replacement = [hardware.device(hardware.EC_BUDGET, interval=60)]
    body = _body(db, EC, "hardware", replacement)
    with pytest.raises(HTTPException) as exc:
        _submit(db, body, EC)
    assert exc.value.detail["error"] == "interpretation_conflict"


def test_hardware_needs_unchanged_metadata_reviewed_plan_and_idle_calibration(db):
    body = _body(db, TANK, "hardware", hardware.TANK + [hardware.LIGHT])
    changed = deepcopy(body)
    changed["edit"]["system_id"] = "elsewhere"
    with pytest.raises(HTTPException) as exc:
        _submit(db, changed)
    assert exc.value.detail["error"] == "hardware_changed"
    with pytest.raises(HTTPException) as exc:
        cfg.push_config(TANK, cfg.ConfigBody(**body), db, _request(calibration_sessions=Mock()))
    assert exc.value.detail["error"] == "calibration_active"
    changed["edit"] = body["edit"]
    changed["expected_plan_fingerprint"] = WRONG
    assert cfg.push_config(TANK, cfg.ConfigBody(**changed), db).status_code == 409
    result = _submit(db, body)
    assert result["wiring_plan"]["plan_fingerprint"] == body["expected_plan_fingerprint"]


@pytest.mark.parametrize("invalid", ["planner_version", "config_intervals", "corrupt"])
def test_unsupported_wiring_prevents_reconstruction(db, invalid):
    body = _body(db, TANK, "hardware", hardware.TANK + [hardware.LIGHT])
    original = _detail(db)
    conn = db.get_connection()
    row = conn.execute("SELECT wiring_plan_json FROM node_config_revisions "
                       "WHERE node_id=? AND config_version=3", (TANK,)).fetchone()
    plan = json.loads(row[0])
    plan[invalid] = 123
    conn.execute("UPDATE node_config_revisions SET wiring_plan_json=? "
                 "WHERE node_id=? AND config_version=3",
                 ("{" if invalid == "corrupt" else json.dumps(plan), TANK))
    for call in cfg.validate_config, cfg.push_config:
        with pytest.raises(HTTPException) as exc:
            call(TANK, cfg.ConfigBody(**body), db)
        assert exc.value.detail["error"] == "hardware_changed"
    assert _detail(db) == original


def test_unresolved_ota_prevents_rewiring_even_with_reviewed_plan(db):
    body = _body(db, TANK, "hardware", hardware.TANK + [hardware.LIGHT])
    original = _detail(db)
    with patch("nodegarden.ota.operations.unresolved_operation", return_value=object()):
        with pytest.raises(HTTPException) as exc:
            _submit(db, body)
    assert exc.value.detail["error"] == "ota_unresolved"
    assert _detail(db) == original


def test_preview_and_edit_preserve_existing_range_only_for_same_physical_sensor(tmp_path):
    db = _db(tmp_path, BED)
    body = _body(db, BED, "scaling")
    body["edit"]["device_id"] = "soil_1"
    params = {"v_min": 100, "v_max": 2500, "out_min": 100, "out_max": 0, "unit": "%"}
    body["devices"]["soil_1"]["params"] = params
    with pytest.raises(HTTPException) as exc:
        _submit(db, body, BED)
    assert exc.value.status_code == 422
    result = json.loads(cfg.push_scaling(BED, cfg.ConfigBody(**body), db, _request()).body)
    _ack(db, result, BED)
    edit = _body(db, BED, "hardware", hardware.BED + [hardware.SOIL2])
    expected = _submit(db, edit, BED)
    assert expected["desired_config"]["devices"]["soil_1"]["params"] == params
    assert expected["wiring_plan"]["plan_fingerprint"] == edit["expected_plan_fingerprint"]


def _http(app, path, method="GET", body=None):
    """Exercise FastAPI parsing and dependencies via ASGI, with no network."""
    path, _, query = path.partition("?")
    messages = []

    async def receive():
        return {"type": "http.request", "body": json.dumps(body).encode() if body else b""}

    async def send(message):
        messages.append(message)

    asyncio.run(app({
        "type": "http", "http_version": "1.1", "method": method, "path": path,
        "query_string": query.encode(), "headers": [(b"content-type", b"application/json")],
        "server": ("test.invalid", 80), "scheme": "http",
    }, receive, send))
    raw = b"".join(m.get("body", b"") for m in messages)
    return messages[0]["status"], json.loads(raw) if raw else None


def test_http_configuration_guard_and_live_diagnostic_routes(db):
    app = FastAPI()
    app.state.db = db
    for router in (cfg.router, nodes.router, commands.router, wiring.router):
        app.include_router(router)
    path = "/api/nodes/" + TANK
    read = _http(app, path + "/config?detail=true")
    assert read == (200, _detail(db))
    rid = read[1]["registration_id"]
    assert _http(app, path + "/wiring-plan/current?detail=true")[1]["registration_id"] == rid
    for action in ("find", "sleep", "on-demand"):
        url = path + "/commands/" + action + "?expected_registration_id="
        assert _http(app, url + WRONG, "POST")[0] == 409
        assert _http(app, url + rid, "POST")[1]["detail"]["error"] == "firmware_not_supported"
    assert _http(app, path + "?expected_registration_id=" + WRONG, "DELETE")[0] == 409
    body = _body(db)
    assert _http(app, path + "/config/validate", "POST", body)[1]["valid"]
    status, submitted = _http(app, path + "/config", "POST", body)
    assert status == 201 and submitted["registration_id"] == rid
    assert _http(app, path + "/config", "POST", body)[0] == 409
    command = submitted["command"]["command_id"]
    assert _http(app, path + "/commands/" + command + "/retry?expected_registration_id=" + WRONG, "POST")[0] == 409
    assert _http(app, path + "?expected_registration_id=" + rid, "DELETE") == (204, None)
    assert _http(app, path + "/config?detail=true")[0] == 404
