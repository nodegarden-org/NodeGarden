"""First setup through the HTTP contract, migrations and real command lifecycle.

No broker, devices, production data or media. Delivery publishes to a test
double. Observation enters at the session handler's qualified hello boundary.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import sqlite3
from threading import Barrier
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from nodegarden.api import nodes
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.commands.finalize import confirm_config_observed
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init import migrate
from nodegarden.init.seed import run_seed
from nodegarden.onboarding import api
from nodegarden.onboarding.discovery_handler import DiscoveryHandler
from nodegarden.startup import run_startup_reconciliation
from nodegarden.wiring import api as wiring_api
from test_living_configuration import _http
from test_wiring_plan_api import BME280, detected, visual

SENSOR = "de1234"
CAMERA = "ca4e12"
KEY = "1234567890abcdef" * 2
NOW = "2026-12-25T08:00:02Z"
POWER = 1798185601000  # 08:00:01 UTC, between discovery and renewed contact
SETTINGS = dict(snapshot_interval=900, snapshot_resolution="svga",
                stream_resolution="vga", storage_mode="hub")


def announce(db, node, chips=("bme280",)):
    data = {
        "chip_model": "ESP32", "board_profile_id": "bp_esp32cam" if node == CAMERA else "bp_devkit30",
        "discovered": {"i2c": list(chips) if node == SENSOR else [], "onewire": {}},
        "psram_size": 4194304,
    }
    DiscoveryHandler(db)._process(f"nodegarden/unprovisioned/{node}/hardware_info",
                                  json.dumps(data).encode())


def installation(path):
    migrate.run_migrations(str(path))
    run_seed(str(path))
    db = SQLiteManager(str(path))
    conn = db.get_connection()
    for index in (1, 2):
        conn.execute("INSERT INTO gardens VALUES (?, 'Same', NULL, 0, ?, ?)", (f"g{index}", NOW, NOW))
        conn.execute("INSERT INTO systems VALUES (?, ?, 'Bed', ?, ?)", (f"s{index}", f"g{index}", NOW, NOW))
    for node in (SENSOR, CAMERA):
        announce(db, node)
    conn.execute("UPDATE nodes SET discovered_at='2026-12-25T08:00:00Z'")
    conn.execute("UPDATE node_runtime_state SET last_seen_at=?", (NOW,))
    return db


@pytest.fixture
def hub(tmp_path):
    app = FastAPI()
    app.state.db = installation(tmp_path / "setup.db")
    app.state.ws_manager = Mock()
    for router in (api.router, wiring_api.router, nodes.router):
        app.include_router(router)
    yield app
    app.state.db.close()


def read(hub, node=SENSOR, key=KEY, status=200):
    path = f"/api/nodes/{node}/config?detail=true"
    if key:
        path += f"&onboarding_request_id={key}"
    code, result = _http(hub, path)
    assert code == status, result
    return result


def request(hub, node=SENSOR, key=KEY, sensor=None):
    before = read(hub, node, None)
    setup = {
        **{k: before[k] for k in ("registration_id", "desired_version", "applied_version")},
        "request_id": key, "board_identity_source": "reported",
        "board_profile_id": "bp_esp32cam" if node == CAMERA else "bp_devkit30",
        "expected_identity": {k: before[k] for k in ("name", "garden_id", "system_id")},
        "name": "Seedling", "garden_id": "g2", "system_id": "s2",
        "power_marker": POWER if node == SENSOR else None,
    }
    if node == CAMERA:
        return dict(onboarding=setup, camera=SETTINGS.copy())
    wiring = {"devices": [sensor or detected("air", BME280)], "preserve_existing": False}
    status, plan = _http(hub, f"/api/nodes/{node}/wiring-plan", "POST", wiring)
    assert status == 200, plan
    return dict(onboarding=setup, wiring_request=wiring, expected_plan_fingerprint=plan["plan_fingerprint"])


def post(hub, body, node=SENSOR, *, validate=False, status=201):
    path = f"/api/nodes/{node}/config" + ("/validate" if validate else "")
    code, result = _http(hub, path, "POST", body)
    assert code == status, result
    return result


def rows(db):
    conn = db.get_connection()
    tables = ("nodes", "node_config_state", "node_config_revisions",
              "node_config_revision_lifecycles", "node_commands", "onboarding_requests", "gardens", "systems")
    return {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}


def deliver(db, node):
    conn = db.get_connection()
    transport = Mock()
    row = conn.execute("""SELECT c.*, n.provisioning_state FROM node_commands c JOIN nodes n USING(node_id)
                          WHERE node_id=? AND cmd_type='config' AND delivery_status='pending'""",
                       (node,)).fetchone()
    DeliveryEngine(db, transport)._deliver_one(conn, row)
    topic, raw = transport.publish.call_args.args
    assert topic == f"nodegarden/unprovisioned/{node}/cmd"
    assert "onboarding" not in raw and "request_id" not in raw and "Seedling" not in raw
    return json.loads(raw)


def ack(db, node, packet, **overrides):
    payload = {"cmd": "config", "status": "applied",
               **{k: packet[k] for k in ("node_generation", "command_id", "config_version")},
               **overrides}
    AckHandler(db)._process(f"nodegarden/unprovisioned/{node}/status", json.dumps(payload).encode())


def observed(db, packet, **overrides):
    cfg = {k: packet[k] for k in ("node_generation", "config_version")}
    with db.transaction() as conn:
        return confirm_config_observed(conn, SENSOR, {"provisioned": True, "cfg": {**cfg, **overrides}}, NOW)


def reopen(hub, tmp_path):
    hub.state.db.close()
    hub.state.db = SQLiteManager(str(tmp_path / "setup.db"))
    run_startup_reconciliation(hub.state.db, str(tmp_path / "snapshots"), str(tmp_path / "timelapses"))


@pytest.mark.parametrize("node", [SENSOR, CAMERA])
def test_confirmation_and_lost_response_after_completion_or_restart(hub, node, tmp_path):
    body = request(hub, node)
    db = hub.state.db
    listing = _http(hub, "/api/nodes/discovered")[1]
    rid = next(row["registration_id"] for row in listing["items"] if row["node_id"] == node)
    assert rid == body["onboarding"]["registration_id"]
    read(hub, node, status=404)
    before = rows(db)
    check = post(hub, body, node, validate=True, status=200)
    assert check["valid"] and "onboarding" not in check["normalized"]
    assert before == rows(db)
    created = post(hub, body, node)
    assert created == read(hub, node) == read(hub, node, None)
    assert not created["confirmed"]
    assert created["origin"] == "onboarding" and created["command"]["origin"] == "user"
    assert created["name"] == "Seedling" and created["garden_id"] == "g2" and created["system_id"] == "s2"
    assert created["desired_config"] == check["normalized"]
    assert "gen_" not in json.dumps(created)
    assert len(rows(db)["node_commands"]) == len(rows(db)["onboarding_requests"]) == 1
    assert post(hub, body, node, status=200) == created
    packet = deliver(db, node)
    assert packet["config_version"] == created["desired_version"]
    assert (packet.get("camera") == SETTINGS) == (node == CAMERA)
    assert not read(hub, node)["confirmed"]
    ack(db, node, packet)
    reopen(hub, tmp_path)
    result = read(hub, node)
    assert result["confirmed"] and result["provisioning_state"] == "provisioned"
    assert result["command"]["command_id"] == packet["command_id"]
    assert result["sync_status"] == "in_sync" and result["confirmation_source"] == "cmd_ack"
    assert result["applied_version"] == result["desired_version"] == packet["config_version"]
    assert result["applied_config"] == check["normalized"]
    before = rows(hub.state.db)
    assert post(hub, body, node, status=200) == result
    assert before == rows(hub.state.db)
    unchanged = request(hub, node, key="a" * 32)
    assert post(hub, unchanged, node, status=200)["confirmed"]
    assert read(hub, node, key="a" * 32)["command"] == result["command"]
    assert read(hub, node)["confirmed"]
    assert rows(hub.state.db)["node_commands"] == before["node_commands"]
    assert rows(hub.state.db)["node_config_revisions"] == before["node_config_revisions"]


@pytest.mark.parametrize("field,value,code", [
    ("registration_id", "wrong", 409), ("desired_version", 17, 409),
    ("applied_version", 12, 409), ("board_profile_id", "bp_devkit38", 409),
    ("board_identity_source", "manual", 409), ("board_identity_source", "unknown", 422),
    ("name", "   ", 422), ("garden_id", "absent", 422), ("system_id", "s1", 422),
    ("power_marker", None, 409), ("power_marker", POWER + 1000, 409),
    ("power_marker", POWER - 1001, 409), ("request_id", "x", 422),
])
def test_invalid_preflight_or_direct_submission_never_writes(hub, field, value, code):
    body = request(hub)
    body["onboarding"][field] = value
    before = rows(hub.state.db)
    for preflight in (True, False):
        post(hub, body, validate=preflight, status=code)
    assert before == rows(hub.state.db)
    hub.state.ws_manager.broadcast_sync.assert_not_called()


@pytest.mark.parametrize("case", ["identity", "board", "placement", "contact", "config_generation",
                                     "registration", "plan", "missing", "calibration", "ota"])
def test_changes_after_preflight_cannot_write_metadata_or_revision(hub, case, monkeypatch):
    db = hub.state.db
    body = request(hub)
    assert post(hub, body, validate=True, status=200)["valid"]
    conn = db.get_connection()
    if case == "identity":
        conn.execute("UPDATE nodes SET name='Elsewhere' WHERE node_id=?", (SENSOR,))
    elif case == "board":
        conn.execute("UPDATE nodes SET board_identity_source='manual' WHERE node_id=?", (SENSOR,))
    elif case == "placement":
        conn.execute("UPDATE systems SET garden_id='g1', name='Foreign' WHERE system_id='s2'")
    elif case == "contact":
        conn.execute("UPDATE node_runtime_state SET connectivity_status='offline', offline_since=?", (NOW,))
    elif case == "config_generation":
        conn.execute("UPDATE node_config_state SET generation_id='retired' WHERE node_id=?", (SENSOR,))
    elif case == "registration":
        conn.execute("UPDATE nodes SET registration_generation='new' WHERE node_id=?", (SENSOR,))
    elif case == "plan":
        body["expected_plan_fingerprint"] = "0" * 64
    elif case == "missing":
        body.pop("expected_plan_fingerprint")
    elif case == "calibration":
        hub.state.calibration_sessions = Mock()
        hub.state.calibration_sessions.has_active.return_value = True
    elif case == "ota":
        monkeypatch.setattr("nodegarden.ota.operations.unresolved_operation", lambda *_: object())
    before = rows(db)
    refusal = post(hub, body, status=422 if case == "placement" else 409)
    if case == "plan":
        assert refusal["detail"]["error"] == "wiring_plan_changed"
        assert refusal["detail"]["wiring_plan"]["node_id"] == SENSOR
    assert rows(db) == before
    read(hub, status=404)


@pytest.mark.parametrize("setting,value", [
    ("snapshot_interval", 60), ("snapshot_interval", 900.0), ("storage_mode", "both"),
    ("stream_resolution", "uxga"), ("snapshot_resolution", "unsupported"), ("extra", True),
])
def test_only_supported_camera_configuration(hub, setting, value):
    body = request(hub, CAMERA)
    body["camera"][setting] = value
    before = rows(hub.state.db)
    for preflight in (True, False):
        post(hub, body, CAMERA, status=422, validate=preflight)
    assert before == rows(hub.state.db)


def test_camera_needs_camera_profile_and_explicit_block_no_hybrid(hub):
    db = hub.state.db
    db.get_connection().execute("UPDATE nodes SET has_camera=1 WHERE node_id=?", (SENSOR,))
    before = rows(db)
    sensor = request(hub)
    sensor["camera"] = SETTINGS
    post(hub, sensor, status=422)
    manual = {"onboarding": {**sensor["onboarding"], "power_marker": None}, "camera": SETTINGS}
    post(hub, manual, status=422)
    camera = request(hub, CAMERA)
    post(hub, {**camera, "camera": None}, CAMERA, status=409)
    post(hub, {**camera, "intervals": {"air_1": 30}}, CAMERA, status=422)
    assert before == rows(db)


def test_chip_evidence_cannot_be_replaced_by_lookalike_or_contradiction(hub):
    body = request(hub, sensor=visual("air", BME280))
    post(hub, body, status=422)
    model = detected("air", BME280)
    model["match_provenance"] = {
        "match_method": "exact_reference",
        "reference": {"manufacturer": "Bosch Sensortec", "model": "BME280"},
    }
    exact = request(hub, sensor=model)
    assert post(hub, exact, validate=True, status=200)["valid"]
    announce(hub.state.db, SENSOR, ("bmp280",))
    before = rows(hub.state.db)
    refusal = post(hub, exact, status=422)
    assert refusal["errors"][0]["code"] == "invalid_match_provenance"
    assert rows(hub.state.db) == before


def test_partial_failure_rolls_back_binding_revision_metadata_and_command(hub):
    db = hub.state.db
    body = request(hub)
    db.get_connection().execute("""CREATE TRIGGER stop_binding BEFORE INSERT ON onboarding_requests
                                  BEGIN SELECT RAISE(ABORT,'bind failed'); END""")
    before = rows(db)
    with pytest.raises(sqlite3.IntegrityError, match="bind failed"):
        api.push_config(SENSOR, api.ConfigBody(**body), db)
    assert rows(db) == before
    read(hub, status=404)
    hub.state.ws_manager.broadcast_sync.assert_not_called()


@pytest.mark.parametrize("node", [SENSOR, CAMERA])
def test_same_key_binds_complete_content_not_just_plan(hub, node):
    body = request(hub, node)
    submitted = post(hub, body, node)
    before = rows(hub.state.db)
    edited = deepcopy(body)
    if node == SENSOR:
        edited["wiring_request"]["devices"][0]["operational_settings"] = {"interval_seconds": 900}
    else:
        edited["camera"]["snapshot_interval"] = 300
    for change in (edited, {**body, "onboarding": {**body["onboarding"], "name": "Other"}}):
        for validate in (True, False):
            result = post(hub, change, node, status=409, validate=validate)
            assert result["detail"]["error"] == "request_conflict"
    other = request(hub, node, key="c" * 32)
    conflict = post(hub, other, node, status=409)
    assert conflict["detail"]["error"] == "config_pending"
    assert conflict["detail"]["command_id"] == submitted["command"]["command_id"]
    assert rows(hub.state.db) == before


def test_racing_same_key_never_creates_a_second_command(hub):
    db = hub.state.db
    body = api.ConfigBody(**request(hub))
    start = Barrier(4)

    def push(_):
        start.wait(timeout=10)
        try:
            result = api.push_config(SENSOR, body, db)
            return result["command"] if isinstance(result, dict) else json.loads(result.body)["command"]
        finally:
            db.get_connection().close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        commands = list(pool.map(push, range(4)))
    assert len({c["command_id"] for c in commands}) == 1
    state = rows(db)
    assert len(state["node_commands"]) == len(state["onboarding_requests"]) == 1
    assert len(state["node_config_revisions"]) == 1


@pytest.mark.parametrize("terminal", ["sent", "uncertain", "expired"])
def test_qualified_observation_after_lost_ack_keeps_command_history(hub, tmp_path, terminal):
    db = hub.state.db
    body = request(hub)
    pushed = post(hub, body)
    assert not observed(db, {"node_generation": "wrong", "config_version": pushed["desired_version"]})
    packet = deliver(db, SENSOR)
    assert not observed(db, packet, config_version=packet["config_version"] + 1)
    assert not observed(db, packet, node_generation="other")
    if terminal == "uncertain":
        ack(db, SENSOR, packet, status="rejected", reason="nvs_write_uncertain")
        edited = request(hub, key="b" * 32)
        edited["wiring_request"]["devices"][0]["operational_settings"] = {"interval_seconds": 900}
        assert post(hub, edited, status=409)["detail"]["error"] == "config_unconfirmed"
    elif terminal == "expired":
        db.get_connection().execute("UPDATE node_commands SET expires_at='2020-01-01T00:00:00Z'")
        DeliveryEngine(db, Mock())._reconcile_timeouts(db.get_connection())
    before = read(hub)
    assert not before["confirmed"]
    assert observed(db, packet)
    reopen(hub, tmp_path)
    result = read(hub)
    assert result["confirmed"] and result["confirmation_source"] == "traffic_observed"
    assert result["command"]["command_id"] == packet["command_id"]
    if terminal == "sent":
        assert result["command"]["delivery_status"] == "superseded"
        assert result["command"]["failure_reason"] == "confirmed_by_node"
        assert result["command"]["ack_status"] is None
    else:
        assert result["command"] == before["command"]
    ack(hub.state.db, SENSOR, packet, status="rejected", reason="late")
    assert read(hub) == result
    assert post(hub, body, status=200) == result


def test_rejected_then_explicit_interval_edit_stale_ack_and_replacement(hub):
    db = hub.state.db
    first = request(hub)
    post(hub, first)
    packet = deliver(db, SENSOR)
    # The firmware sends a version on application and omits it on rejection.
    rejected = dict(cmd="config", status="rejected", reason="invalid_interval",
                    node_generation=packet["node_generation"], command_id=packet["command_id"])
    AckHandler(db)._process(f"nodegarden/unprovisioned/{SENSOR}/status", json.dumps(rejected).encode())
    assert read(hub)["command"]["ack_reason"] == "invalid_interval"
    assert read(hub)["command"]["retry"]["availability"] == "blocked"
    again = request(hub, key="b" * 32)
    repeated = post(hub, again, status=200)
    assert repeated["command"]["command_id"] == packet["command_id"]
    assert repeated["sync_status"] == "rejected" and not repeated["confirmed"]
    changed = request(hub, key="c" * 32)
    changed["wiring_request"]["devices"][0]["operational_settings"] = {"interval_seconds": 900}
    assert first["expected_plan_fingerprint"] == changed["expected_plan_fingerprint"]
    second = post(hub, changed)
    assert second["desired_version"] > packet["config_version"]
    assert list(second["desired_config"]["intervals"].values()) == [900]
    assert read(hub, status=409)["detail"]["error"] == "config_changed"
    assert post(hub, first, status=409)["detail"]["error"] == "config_changed"
    current = deliver(db, SENSOR)
    ack(db, SENSOR, packet)
    assert not read(hub, key="c" * 32)["confirmed"]
    ack(db, SENSOR, current)
    assert read(hub, key="c" * 32)["confirmed"]
    assert len(rows(db)["node_commands"]) == 2


def test_generic_supersession_is_not_positive_observation(hub):
    db = hub.state.db
    post(hub, request(hub))
    packet = deliver(db, SENSOR)
    assert observed(db, packet)
    assert read(hub)["confirmed"]
    db.get_connection().execute(
        "UPDATE node_commands SET failure_reason='other' WHERE command_id=?", (packet["command_id"],),
    )
    assert not read(hub)["confirmed"]


def test_restart_retries_sent_command_but_never_reopens_expired_attempt(hub, tmp_path):
    body = request(hub)
    post(hub, body)
    packet = deliver(hub.state.db, SENSOR)
    reopen(hub, tmp_path)
    still_active = read(hub)
    assert still_active["command"]["delivery_status"] == "pending"
    assert still_active["command"]["delivery_attempts"] == 1
    assert deliver(hub.state.db, SENSOR) == packet
    hub.state.db.get_connection().execute("UPDATE node_commands SET expires_at='2020-01-01T00:00:00Z'")
    reopen(hub, tmp_path)
    expired = read(hub)
    assert expired["command"]["delivery_status"] == "expired"
    assert expired["command"]["retry"]["availability"] == "blocked"
    assert not expired["confirmed"]
    assert post(hub, body, status=200) == expired
    assert len(rows(hub.state.db)["node_commands"]) == 1


def test_unsent_stale_incomplete_and_wrong_ack_no_success(hub):
    db = hub.state.db
    body = request(hub)
    created = post(hub, body)
    packet = dict(node_generation=db.get_connection().execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (SENSOR,),
    ).fetchone()[0], command_id=created["command"]["command_id"], config_version=created["desired_version"])
    ack(db, SENSOR, packet)
    assert not observed(db, packet)
    assert read(hub) == created
    packet = deliver(db, SENSOR)
    for wrong in ({"command_id": "other"}, {"node_generation": "other"}, {"node_generation": None},
                  {"status": "started"}, {"config_version": None},
                  {"config_version": packet["config_version"] + 1}):
        ack(db, SENSOR, packet, **wrong)
        state = read(hub)
        assert not state["confirmed"] and state["command"]["delivery_status"] == "sent"
    ack(db, SENSOR, packet)
    assert read(hub)["confirmed"]
    db.get_connection().execute(
        "UPDATE node_config_state SET confirmation_source=NULL, "
        "last_applied_config_version=NULL, sync_status='unknown'")
    assert not read(hub)["confirmed"]


def test_earlier_lifecycle_has_no_success_after_reinstall(hub):
    db = hub.state.db
    body = request(hub, CAMERA)
    before = post(hub, body, CAMERA)
    packet = deliver(db, CAMERA)
    ack(db, CAMERA, packet)
    assert read(hub, CAMERA)["confirmed"]
    announce(db, CAMERA)
    restored = read(hub, CAMERA, None)
    assert restored["registration_id"] != before["registration_id"]
    assert restored["origin"] == "recovery" and not restored["confirmed"]
    read(hub, CAMERA, status=404)
    post(hub, body, CAMERA, status=404)
    ack(db, CAMERA, packet)
    assert read(hub, CAMERA, None) == restored
    assert len(rows(db)["onboarding_requests"]) == 1


@pytest.mark.parametrize("mutation", ["board", "identity", "payload"])
def test_bound_target_cannot_be_replaced_even_after_ack(hub, mutation):
    db = hub.state.db
    body = request(hub, CAMERA)
    post(hub, body, CAMERA)
    packet = deliver(db, CAMERA)
    ack(db, CAMERA, packet)
    assert read(hub, CAMERA)["confirmed"]
    conn = db.get_connection()
    if mutation == "board":
        conn.execute("UPDATE nodes SET board_identity_source='manual'")
    elif mutation == "identity":
        conn.execute("UPDATE nodes SET name='Other'")
    else:
        payload = read(hub, CAMERA)["desired_config"]
        payload["camera"]["snapshot_interval"] = 600
        conn.execute("UPDATE node_config_revisions SET payload_json=?", (json.dumps(payload),))
    assert not read(hub, CAMERA, None)["confirmed"]
    assert read(hub, CAMERA, status=409)["detail"]["error"] == "config_changed"
    assert post(hub, body, CAMERA, status=409)["detail"]["error"] == "config_changed"


def test_provisioned_node_refuses_new_setup_or_move(hub):
    db = hub.state.db
    original = request(hub, CAMERA)
    post(hub, original, CAMERA)
    ack(db, CAMERA, deliver(db, CAMERA))
    before = rows(db)
    for change in ("name", "camera", "stale"):
        body = request(hub, CAMERA, key="a" * 32)
        if change == "name":
            body["onboarding"]["name"] = "Other"
        elif change == "camera":
            body["camera"]["snapshot_interval"] = 300
        else:
            body["onboarding"]["desired_version"] = None
        post(hub, body, CAMERA, status=409)
    assert rows(db) == before


def test_additive_upgrade_keeps_legacy_command_and_never_guesses_key(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    prior = [(version, p) for version, p in migrate._discover_migrations() if version <= 22]
    with monkeypatch.context() as m:
        m.setattr(migrate, "_discover_migrations", lambda: prior)
        db = installation(path)
        api.push_config(CAMERA, api.ConfigBody(camera=SETTINGS), db)
    conn = db.get_connection()
    saved = conn.execute("SELECT * FROM node_commands").fetchall()
    migrate.run_migrations(str(path))
    migrate.run_migrations(str(path))
    assert conn.execute("SELECT * FROM node_commands").fetchall() == saved
    assert not conn.execute("SELECT * FROM onboarding_requests").fetchall()
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    assert api.get_config_state(CAMERA, db, detail=True)["request_id"] is None
    db.close()


def test_camera_profile_must_have_an_integrated_camera_bus(hub):
    # A stale summary in SQLite does not give a DevKit a camera bus.
    db = hub.state.db
    db.get_connection().execute(
        """UPDATE board_profiles SET has_camera=1, standard_planning_json='{"enabled": false}'
           WHERE board_profile_id='bp_devkit30'""")
    setup = {**request(hub)["onboarding"], "power_marker": None}
    before = rows(db)
    post(hub, {"onboarding": setup, "camera": SETTINGS}, status=422)
    assert rows(db) == before


def test_stale_generation_cannot_promote_during_ack_observation_or_startup(hub, tmp_path):
    db = hub.state.db
    post(hub, request(hub))
    packet = deliver(db, SENSOR)
    conn = db.get_connection()
    conn.execute("UPDATE node_config_state SET generation_id='retired' WHERE node_id=?", (SENSOR,))
    ack(db, SENSOR, packet)
    assert not observed(db, packet)
    cmd, = rows(db)["node_commands"]
    assert cmd["delivery_status"] == "sent" and cmd["ack_status"] is None
    conn.execute("""UPDATE node_config_state SET last_applied_config_version=desired_config_version,
                    confirmation_source='cmd_ack', sync_status='in_sync' WHERE node_id=?""", (SENSOR,))
    reopen(hub, tmp_path)
    state = read(hub, key=None)
    assert state["provisioning_state"] == "onboarding" and not state["confirmed"]


def expire_setup(hub, node, monkeypatch):
    """Pass the real seven-day TTL without sleeping or publishing."""
    from datetime import datetime
    from nodegarden.commands import ack_handler, delivery
    db = hub.state.db
    expires = read(hub, node, None)["command"]["expires_at"]
    monkeypatch.setattr(delivery, "utc_now", lambda: datetime.fromisoformat(expires))
    monkeypatch.setattr(ack_handler, "_now", lambda: expires)
    monkeypatch.setattr(delivery, "_now", lambda: expires)
    monkeypatch.setattr(api, "_now", lambda: expires)
    DeliveryEngine(db, Mock())._reconcile_timeouts(db.get_connection())
    return read(hub, node, None)


def reviewed_retry(hub, node=SENSOR, key="b" * 32):
    body = request(hub, node, key)
    body["onboarding"]["retry_of_command_id"] = read(hub, node, None)["command"]["command_id"]
    return body


@pytest.mark.parametrize("node", [SENSOR, CAMERA])
def test_expired_before_first_publish_retry_preserves_revision_until_matching_ack(hub, node, tmp_path, monkeypatch):
    original = request(hub, node)
    first = post(hub, original, node)
    expired = expire_setup(hub, node, monkeypatch)
    assert expired["can_retry_setup"] and not expired["confirmed"]
    assert expired["command"]["delivery_status"] == "expired"
    assert expired["command"]["retry"]["availability"] == "blocked"
    assert post(hub, original, node, status=200) == expired
    # Even a new key without an explicit retry must not send anything.
    plain = post(hub, request(hub, node, key="a"*32), node, status=200)
    assert plain["command"] == expired["command"] and plain["can_retry_setup"]
    reopen(hub, tmp_path)
    db = hub.state.db
    before = rows(db)
    body = reviewed_retry(hub, node)
    assert post(hub, body, node, validate=True, status=200)["valid"]
    assert before == rows(db)
    pending = post(hub, body, node)
    cmd = pending["command"]
    assert not pending["can_retry_setup"] and not pending["confirmed"]
    assert pending["desired_version"] == first["desired_version"] == cmd["config_version"]
    assert pending["desired_config"] == first["desired_config"]
    assert cmd["command_id"] != cmd["retry_of_command_id"] == first["command"]["command_id"]
    assert cmd["delivery_status"] == "pending" and cmd["delivery_attempts"] == 0
    assert cmd["retry_count"] == 1 and cmd["expires_at"] > expired["command"]["expires_at"]
    assert read(hub, node, key="b"*32) == pending == post(hub, body, node, status=200)
    read(hub, node, status=409)
    assert rows(db)["node_config_revisions"] == before["node_config_revisions"]
    assert rows(db)["node_commands"][0] == before["node_commands"][0]
    packet = deliver(db, node)
    assert "retry_of_command_id" not in packet
    for wrong in ({"command_id": cmd["retry_of_command_id"]}, {"node_generation": "retired"},
                  {"config_version": cmd["config_version"] + 1}):
        ack(db, node, packet, **wrong)
        assert not read(hub, node, key="b"*32)["confirmed"]
    ack(db, node, packet)
    reopen(hub, tmp_path)
    confirmed = read(hub, node, key="b"*32)
    assert confirmed["confirmed"] and confirmed["confirmation_source"] == "cmd_ack"
    assert confirmed["command"]["delivery_attempts"] == 1
    assert post(hub, body, node, status=200) == confirmed
    assert len(rows(hub.state.db)["node_commands"]) == 2


@pytest.mark.parametrize("case", ["pending", "sent", "expired_sent", "publish_failed", "crash",
                                  "legacy", "superseded", "registration", "revision", "plan", "contact", "replaced"])
def test_setup_retry_preflight_and_submit_refuse_unsafe_or_replaced_commands(hub, monkeypatch, tmp_path, case):
    db = hub.state.db
    conn = db.get_connection()
    original = request(hub)
    post(hub, original)
    if case in ("sent", "expired_sent"):
        deliver(db, SENSOR)
    elif case in ("publish_failed", "crash"):
        transport = Mock()
        def interrupt_publish(*args, **kwargs):
            # A process crash would discard uncommitted changes.
            with sqlite3.connect(tmp_path / "setup.db") as observer:
                assert observer.execute("SELECT delivery_attempts FROM node_commands").fetchone()[0] == 1
            if case == "crash":
                raise SystemExit()
            raise RuntimeError()
        transport.publish.side_effect = interrupt_publish
        engine = DeliveryEngine(db, transport)
        if case == "crash":
            with pytest.raises(SystemExit):
                engine._deliver_pending()
        else:
            engine._deliver_pending()
        assert transport.publish.call_count == 1
        cmd = read(hub)["command"]
        assert cmd["delivery_attempts"] == 1 and not cmd["last_sent_at"]
    elif case == "legacy":
        conn.execute("UPDATE onboarding_requests SET target_digest=substr(target_digest,4)")
    if case not in ("pending", "sent"):
        expire_setup(hub, SENSOR, monkeypatch)
    body = reviewed_retry(hub)
    if case == "legacy":
        assert post(hub, original, status=200) == read(hub)
        assert not post(hub, request(hub, key="c"*32), status=200)["can_retry_setup"]
    elif case == "superseded":
        conn.execute("UPDATE node_commands SET delivery_status='superseded'")
    elif case == "registration":
        body["onboarding"]["registration_id"] = "another"
    elif case == "revision":
        body["onboarding"]["desired_version"] += 1
    elif case == "plan":
        body["expected_plan_fingerprint"] = "0" * 64
    elif case == "contact":
        conn.execute("UPDATE node_runtime_state SET connectivity_status='offline', offline_since=?", (NOW,))
    elif case == "replaced":
        body["onboarding"]["retry_of_command_id"] = "other"
    else:
        assert not read(hub)["can_retry_setup"]
    before = rows(db)
    for validate in (True, False):
        post(hub, body, status=409, validate=validate)
    assert rows(db) == before


def test_expired_setup_implicit_rename_cannot_discard_retry_evidence(hub, monkeypatch):
    post(hub, request(hub))
    expire_setup(hub, SENSOR, monkeypatch)
    body = request(hub, key="c" * 32)
    body["onboarding"]["name"] = "Renamed"
    before = rows(hub.state.db)
    for validate in (True, False):
        post(hub, body, status=409, validate=validate)
    assert rows(hub.state.db) == before
    assert read(hub)["can_retry_setup"]
    body["onboarding"]["retry_of_command_id"] = read(hub)["command"]["command_id"]
    assert post(hub, body)["name"] == "Renamed"


def test_changing_camera_interval_cannot_bypass_possible_delivery(hub, monkeypatch):
    post(hub, request(hub, CAMERA), CAMERA)
    deliver(hub.state.db, CAMERA)
    expire_setup(hub, CAMERA, monkeypatch)
    body = request(hub, CAMERA, key="c" * 32)
    body["camera"]["snapshot_interval"] = 600
    before = rows(hub.state.db)
    for validate in (True, False):
        post(hub, body, CAMERA, status=409, validate=validate)
    assert rows(hub.state.db) == before


def test_retry_double_submit_concurrency_and_stale_source(hub, monkeypatch):
    db = hub.state.db
    post(hub, request(hub))
    expire_setup(hub, SENSOR, monkeypatch)
    body = reviewed_retry(hub)
    start = Barrier(4)

    def submit(_):
        start.wait(timeout=10)
        try:
            result = api.push_config(SENSOR, api.ConfigBody(**body), db)
            detail = result if isinstance(result, dict) else json.loads(result.body)
            return detail["command"]["command_id"]
        finally:
            db.get_connection().close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(submit, range(4)))) == 1
    body["onboarding"]["request_id"] = "c"*32
    assert post(hub, body, status=409)["detail"]["error"] == "config_pending"
    expire_setup(hub, SENSOR, monkeypatch)
    assert post(hub, body, status=409)["detail"]["error"] == "config_changed"
    assert len(rows(db)["node_commands"]) == 2
    next_try = post(hub, reviewed_retry(hub, key="d"*32))
    assert next_try["command"]["retry_count"] == 2
    assert len(rows(db)["node_config_revisions"]) == 1


@pytest.mark.parametrize("node", [SENSOR, CAMERA])
@pytest.mark.parametrize("result", ["applied", "rejected"])
def test_setup_retry_fast_ack_survives_delivery_and_restart(hub, monkeypatch, tmp_path, node, result):
    db = hub.state.db
    conn = db.get_connection()
    post(hub, request(hub, node), node)
    expire_setup(hub, node, monkeypatch)
    retry = post(hub, reviewed_retry(hub, node), node)
    transport = Mock()
    replies = []

    def on_mqtt_thread(packet):
        other = db.get_connection()
        try:
            assert other is not conn
            ack(db, node, packet, status=result, reason="bad_args" if result == "rejected" else None)
        finally:
            other.close()

    # Schedule the reply at the second write. With separate autocommits
    # the ACK can finish first. Never wait while holding the writer lock.
    def at_sync_update(sql):
        if not replies and "UPDATE node_config_state" in sql and "pending_ack" in sql:
            packet = json.loads(transport.publish.call_args.args[1])
            replies.append(pool.submit(on_mqtt_thread, packet))
            if not conn.in_transaction:
                replies[0].result(timeout=5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        conn.set_trace_callback(at_sync_update)
        try:
            DeliveryEngine(db, transport)._deliver_pending()
        finally:
            conn.set_trace_callback(None)
        assert len(replies) == 1
        replies[0].result(timeout=5)

    transport.publish.assert_called_once()
    reopen(hub, tmp_path)
    state = read(hub, node, None)
    assert state["command"]["command_id"] == retry["command"]["command_id"]
    assert state["command"]["ack_status"] == result
    assert state["sync_status"] == ("in_sync" if result == "applied" else "rejected")
    assert state["confirmed"] == (result == "applied")


def test_setup_sync_write_failure_keeps_dispatch_evidence(hub, monkeypatch):
    db = hub.state.db
    conn = db.get_connection()
    post(hub, request(hub))
    conn.execute("""CREATE TEMP TRIGGER fail_sync BEFORE UPDATE OF sync_status ON node_config_state
                    WHEN NEW.sync_status = 'pending_ack'
                    BEGIN SELECT RAISE(ABORT, 'sync failed'); END""")
    transport = Mock()
    during_publish = []
    transport.publish.side_effect = lambda *args, **kwargs: during_publish.append(conn.in_transaction)
    with pytest.raises(sqlite3.IntegrityError, match="sync failed"):
        DeliveryEngine(db, transport)._deliver_pending()
    assert during_publish == [False]
    assert not conn.in_transaction
    detail = read(hub)
    assert detail["sync_status"] == "pending_delivery"
    assert detail["command"]["delivery_status"] == "pending"
    assert detail["command"]["delivery_attempts"] == 1
    assert not expire_setup(hub, SENSOR, monkeypatch)["can_retry_setup"]
