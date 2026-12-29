"""Closed Alpha Package 6: Hub product integration of OTA v1.

docs/OTA_HUB_PRODUCT_INTEGRATION.md. Covers: v1 eligibility from the same
authorities as creation (H-4) and the node-detail action (H-5); the read
side (H-8: latest operation, session, fence, recovery); artifact
compatibility at upload and binding (H-9) without touching the USB
contract; the hub URL check; the re-anchor route; and production activation.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from nodegarden.api.deps import get_db
from nodegarden.commands import service as command_service
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.node_detail.actions import _ota_update
from nodegarden.ota import admission as A
from nodegarden.ota import api
from nodegarden.ota import image_identity as II
from nodegarden.ota import operations as ops
from nodegarden.ota import protocol
from nodegarden.ota import session as S
from nodegarden.ota.firmware_store import FirmwareStore
from nodegarden.ota.operations import PRODUCTION_GATE
from ota_operation_fixtures import ARTIFACT_B, add_node, at, create, database, drive, transport
from test_ota_admission import ART, NODE, OkStore, World, count, recovery_hello
from test_ota_delivery_integration import MQTT
from test_ota_execution import BUILD, REC, VERSION, candidate, fwimage

@pytest.fixture
def db(tmp_path):
    return database(tmp_path)


def live_now(w):
    """Move the world to the real clock: the node-detail action and the API
    evaluate at the real time, as in production."""
    w.clock.t = datetime.now(timezone.utc).replace(microsecond=0)
    w.refresh()
    return w


def fence(conn, value, **extra):
    sets = ", ".join(["fence = ?", "fence_evidence_json = ?"] + [f"{k} = ?" for k in extra])
    conn.execute(f"UPDATE ota_node_authority SET {sets} WHERE node_id = ?",
                 (value, json.dumps({"test": value}), *extra.values(), NODE))


def creation_code(db, w, now=None, artifact=ART):
    conn = db.get_connection()
    try:
        ops.create_operation(db, node_id=NODE, artifact=artifact,
                             now=now or w.clock.iso(),
                             protocol_v=A.select_protocol(conn, NODE, PRODUCTION_GATE))
    except ops.OtaRefused as refused:
        return refused.code
    return None


def assess(db, w, now=None):
    return ops.assess_node(db.get_connection(), NODE, now=now or w.clock.iso())


@pytest.mark.parametrize("fleet", [False, True], ids=["single", "fleet"])
def test_production_route_creates_and_replays_bound_v1(db, route, tmp_path, fleet):
    w = live_now(World(db, executor="ready"))
    grant = db.get_connection().execute(
        "SELECT grant_body_json FROM ota_node_authority WHERE node_id = ?", (NODE,)).fetchone()[0]
    assert json.loads(grant)["registration"] == "active"
    node_ids = [NODE]
    if fleet:
        add_node(db, "legacy")
        node_ids.append("legacy")
    sha = route.http.upload(candidate(), VERSION, BUILD).json()["sha256"]
    body = {"node_ids": node_ids, "artifact_sha256": sha, "request_key": "activation"}

    def post():
        return route.http.request("POST", "/api/ota/update", body=json.dumps(body),
                                  headers={"Content-Type": "application/json"})

    assert "ota" in command_service.FIRMWARE_SUPPORTED_COMMANDS
    assert api.get_ota_gate() is PRODUCTION_GATE
    assert api.get_ota_gate not in route.app.dependency_overrides
    assert PRODUCTION_GATE.global_enabled()
    first = post()
    assert first.status_code == 202
    result, *others = first.json()["results"]
    assert result["status"] == "created"
    assert [(r["node_id"], r["reason_code"]) for r in others] == (
        [("legacy", "node_ota_unsupported")] if fleet else [])
    oid = result["operation_id"]
    detail = route.http.get(f"/api/ota/operations/{oid}").json()
    assert detail["state"] == "queued" and detail["protocol"]["protocol_v"] == 1
    assert detail["artifact"]["sha256"] == sha
    assert detail["evidence"]["dispatch_attempts"] == 0

    reopened = SQLiteManager(str(tmp_path / "ota.db"))
    route.app.dependency_overrides[get_db] = lambda: reopened
    other = route.http.upload(b"\xe9" + bytes(4095), "0.1.9", "usb0001").json()["sha256"]
    replay = post().json()["results"][0]
    assert (replay["status"], replay["operation_id"], replay["operation"]["artifact_sha256"]) == (
        "replayed", oid, sha)
    body["artifact_sha256"] = other
    conflict = post()
    assert (conflict.status_code, conflict.json()["detail"]["error"]) == (409, "idempotency_conflict")
    assert count(reopened, "ota_operations") == 1

    # Delivery and admission use their production defaults. MQTT records locally.
    mqtt = MQTT()
    delivery = DeliveryEngine(reopened, mqtt, firmware_store=route.store,
                              hub_base_url=route.app.state.settings.hub_base_url)
    conn = reopened.get_connection()
    conn.execute("UPDATE node_runtime_state SET connectivity_status = 'offline', offline_since = ? "
                 "WHERE node_id = ?", (w.clock.iso(), NODE))
    delivery._deliver_pending()
    assert mqtt.messages == [] and w.op(oid)["dispatch_attempted_at"] is None
    conn.execute("UPDATE node_runtime_state SET connectivity_status = 'online', offline_since = NULL "
                 "WHERE node_id = ?", (NODE,))
    delivery._deliver_pending()
    [(topic, command, qos)] = mqtt.messages
    assert topic == f"nodegarden/{NODE}/cmd" and qos == 1
    assert (command["ota_v"], command["artifact_sha256"], command["size"]) == (
        1, sha, len(candidate()))
    admission = A.AdmissionService(reopened, firmware_store=route.store)
    assert admission.on_status(NODE, w.request(w.op(oid))).outcome == "authorized"
    assert count(reopened, "ota_admissions") == 1


@pytest.mark.parametrize("stage", ["promotion", "refresh"])
@pytest.mark.parametrize("reported", ["absent", "test_fake"])
def test_contradictory_executor_blocks_new_operation(db, stage, reported):
    w = World(db, executor="ready", promotion_executor=reported if stage == "promotion" else None)
    if stage == "refresh":
        assert w.refresh(executor=reported).outcome == S.REFRESH
    conn = db.get_connection()
    live = A.live_session(conn, NODE)
    assert (live.row["executor"], live.hello["executor"]) == ("ready", reported)
    assert not assess(db, w)["eligibility"]["eligible"]
    assert A.select_protocol(conn, NODE, PRODUCTION_GATE) is None
    assert creation_code(db, w) == "node_ota_unsupported"
    with pytest.raises(ops.OtaRefused) as exc:
        w.create(gate=PRODUCTION_GATE)
    assert exc.value.code == "executor_not_accepted"
    assert not A.ota_may_continue(live, PRODUCTION_GATE)
    assert count(db, "ota_operations") == count(db, "node_commands") == 0


@pytest.mark.parametrize("change", ["recovery_pending", "node_fence", "absent", "test_fake"])
def test_changed_readiness_holds_queued_dispatch(db, change):
    w = live_now(World(db, executor="ready"))
    op = w.create(gate=PRODUCTION_GATE).operation
    if change == "recovery_pending":
        w.sessions.on_hello(NODE, recovery_hello(w))
    elif change == "node_fence":
        w.fence = "conflict"
        w.refresh()
    else:
        w.refresh(executor=change)
    authority = w.one("SELECT grant_body_json, fence FROM ota_node_authority")
    registration = json.loads(authority["grant_body_json"])["registration"]
    assert registration == ("recovery_pending" if change == "recovery_pending" else "active")
    assert authority["fence"] is None
    conn = db.get_connection()
    assert A.live_session(conn, NODE).hello["journal"]["state"] == "idle"
    node = w.one("SELECT * FROM nodes WHERE node_id = ?", NODE)
    assert not A.ota_dispatch_eligible(conn, node, op, PRODUCTION_GATE, w.clock.t)
    mqtt = MQTT()
    delivery = DeliveryEngine(db, mqtt, firmware_store=OkStore())
    delivery._deliver_pending()
    row = w.op(op["operation_id"])
    assert (row["state"], row["dispatch_attempts"], row["dispatch_attempted_at"]) == ("queued", 0, None)
    assert mqtt.messages == []
    assert transport(db, op["operation_id"])["delivery_status"] == "pending"
    w.fence = None
    w.refresh()
    delivery._deliver_pending()
    assert [cmd["command_id"] for _, cmd, _ in mqtt.messages] == [op["command_id"]]


@pytest.mark.parametrize("reported", ["absent", "test_fake"])
def test_contradictory_executor_refuses_fresh_admission(db, reported):
    w = World(db, executor="ready")
    op = w.create(gate=PRODUCTION_GATE).operation
    assert ops.mark_dispatch_attempt(db, op["operation_id"], now=w.clock.t)
    w.refresh(executor=reported)
    svc = A.AdmissionService(db, firmware_store=OkStore(), clock=w.clock)
    result = svc.on_status(NODE, w.request(op))
    assert result.outcome == "gate_closed"
    assert count(db, "ota_admissions") == 0


@pytest.mark.parametrize("boundary", ["artifact_check", "after_intent"])
def test_grant_change_during_dispatch_holds_publication(db, monkeypatch, boundary):
    w = live_now(World(db, executor="ready"))
    op = w.create(gate=PRODUCTION_GATE).operation
    method = "verify_bound_artifact" if boundary == "artifact_check" else "mark_dispatch_attempt"
    original = getattr(ops, method)

    def change_grant(*args, **kwargs):
        result = original(*args, **kwargs)
        w.sessions.on_hello(NODE, recovery_hello(w))
        return result

    monkeypatch.setattr(ops, method, change_grant)
    mqtt = MQTT()
    DeliveryEngine(db, mqtt, firmware_store=OkStore())._deliver_pending()
    row = w.op(op["operation_id"])
    expected = ("queued", 0) if boundary == "artifact_check" else ("dispatched", 1)
    assert (row["state"], row["dispatch_attempts"]) == expected
    assert transport(db, op["operation_id"])["delivery_status"] == "pending"
    assert mqtt.messages == []


# ── H-4 / H-5: one authority for eligibility, creation and the action ───────

def test_v1_eligible_node_is_assessed_created_and_offered_consistently(db):
    w = live_now(World(db, executor="ready"))
    a = assess(db, w)
    assert a["capability"] == {"capable": True, "reason_code": None,
                               "protocol_v": 1, "executor": "ready"}
    assert a["eligibility"] == {"eligible": True, "reason_codes": []}
    action = _ota_update(db.get_connection(), SimpleNamespace(node_id=NODE), None)
    assert (action.availability, action.reason_code) == ("immediate", None)
    assert creation_code(db, w) is None
    # Created: now the unresolved operation blocks, in both places alike.
    a = assess(db, w)
    assert a["eligibility"]["reason_codes"][0] == "ota_in_progress"
    assert creation_code(db, w) == "ota_in_progress"


@pytest.mark.parametrize("setup, first", [
    ("stale", "session_snapshot_stale"),
    ("authority_fenced", "authority_fenced"),
    ("journal_absent", "journal_not_ready"),
    ("unconfirmed", "running_image_unconfirmed"),
    ("absent", "node_ota_unsupported"),
    ("test_fake", "node_ota_unsupported"),
    ("association", "association_mismatch"),
    ("battery", "power_policy_not_eligible"),
    ("no_session", "node_ota_unsupported"),
])
def test_missing_stale_or_contradictory_evidence_is_never_eligible(db, setup, first):
    w = World(db, executor=setup if setup in ("absent", "test_fake") else "ready",
              state="absent" if setup == "journal_absent" else "idle",
              identity=setup != "unconfirmed")
    live_now(w)
    conn = db.get_connection()
    now = None
    if setup == "stale":
        now = (w.clock.t + A.SNAPSHOT_MAX_AGE + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif setup == "authority_fenced":
        fence(conn, "regressed")
    elif setup == "association":
        assoc = protocol.parse("hello", w.hello()).message["assoc"]
        w.refresh(assoc={**assoc, "generation_ordinal": w.ordinal + 1})
    elif setup == "battery":
        conn.execute("UPDATE node_runtime_state SET power_policy = 'battery' WHERE node_id = ?", (NODE,))
    elif setup == "no_session":
        conn.execute("UPDATE node_sessions SET state = 'superseded', superseded_at = ? "
                     "WHERE node_id = ?", (w.clock.iso(), NODE))
    a = assess(db, w, now)
    assert a["eligibility"]["eligible"] is False
    assert a["eligibility"]["reason_codes"][0] == first
    assert creation_code(db, w, now) == first
    action = _ota_update(conn, SimpleNamespace(node_id=NODE), None)
    if now is None:  # the action reads the real clock; the stale case is covered above
        assert (action.availability, action.reason_code) == ("blocked", first)
    assert count(db, "ota_operations") == 0


# ── H-8: lifecycle read side ────────────────────────────────────────────────

@pytest.mark.parametrize("state, outcome", [
    ("succeeded", "verified_success"), ("rolled_back", "node_reported_rollback"),
    ("failed", "node_reported_failure"), ("unknown", None)])
def test_terminal_outcome_and_pending_are_separate(db, state, outcome):
    add_node(db)
    oid = drive(db, state)
    conn = db.get_connection()
    terminal = ops.latest_terminal_operation_summary(conn, "n1")
    pending = ops.pending_operation_summary(conn, "n1")
    if state == "unknown":  # unresolved: pending, never a terminal outcome
        assert terminal is None and pending["operation_id"] == oid
        return
    assert pending is None
    assert terminal["operation_id"] == oid and terminal["state"] == state
    assert terminal["outcome_class"] == outcome and terminal["protocol_v"] is None
    assert ops.operation_detail(conn, oid)["protocol"] == {
        "protocol_v": None, "op_seq": None, "fingerprint": None}


def test_f1_rollback_then_queued_both_discoverable_after_reopen(tmp_path):
    db = database(tmp_path)
    add_node(db)
    first = drive(db, "rolled_back")
    second = create(db, artifact=ARTIFACT_B, now=at(3600)).operation["operation_id"]
    reopened = SQLiteManager(str(tmp_path / "ota.db")).get_connection()
    assert ops.pending_operation_summary(reopened, "n1")["operation_id"] == second
    terminal = ops.latest_terminal_operation_summary(reopened, "n1")
    assert (terminal["operation_id"], terminal["state"]) == (first, "rolled_back")


def test_f1_a_clock_moved_backward_does_not_reorder(db):
    add_node(db)
    first = drive(db, "rolled_back")                       # created at NOW
    # The Hub clock went back an hour: the next operation's created_at is
    # older than the first's. It expires, so both are terminal.
    second = create(db, artifact=ARTIFACT_B, now=at(-3600)).operation["operation_id"]
    ops.reconcile_deadlines(db, now=at(24 * 3600))
    conn = db.get_connection()
    assert ops.get_operation(conn, second)["state"] == "expired"
    assert ops.get_operation(conn, second)["created_at"] < ops.get_operation(conn, first)["created_at"]
    assert ops.latest_terminal_operation_summary(conn, "n1")["operation_id"] == second


def test_v1_operation_and_session_projection(db):
    w = World(db)
    created = w.create()
    conn = db.get_connection()
    latest = ops.pending_operation_summary(conn, NODE)
    assert latest["operation_id"] == created.operation["operation_id"]
    assert latest["protocol_v"] == 1 and latest["state"] == "queued"
    detail = ops.operation_detail(conn, latest["operation_id"])
    assert detail["protocol"]["protocol_v"] == 1 and detail["protocol"]["op_seq"] == 1
    assert len(detail["protocol"]["fingerprint"]) == 64
    state = A.node_ota_state(conn, NODE)
    assert state["session"]["executor"] == "test_fake"
    assert state["session"]["journal_state"] == "idle"
    assert state["session"]["running"]["img_state"] == "valid"
    assert state["authority"] == {"fenced": False, "fence": None}
    assert state["recovery"] == {"reanchor": {"available": False, "reason_code": "not_fenced"}}


# ── H-9: artifact compatibility ─────────────────────────────────────────────

VECTORS = {
    "valid": REC,
    "dv0": REC.replace("dv=1", "dv=0"),
    "other_target": REC.replace("target=esp32", "target=esp32s3"),
    "sets": REC.replace("ota=1", "ota=1,2"),
    "no_1": REC.replace("jr=1", "jr=2"),
    "unordered": REC.replace("jw=1", "jw=2,1"),
    "malformed": REC.replace("|dv=1|", "|dv=2|"),
    "twice": REC + "\0" + REC,
}


@pytest.mark.parametrize("name", sorted(VECTORS))
def test_hub_reader_matches_the_firmware_tooling(name):
    image = candidate(VECTORS[name])
    try:
        expected = fwimage.embedded_identity_v2(image)
    except fwimage.ImageError:
        expected = None
    assert II.identity_v2(image) == expected


@pytest.mark.parametrize("record, labels, code", [
    (REC, (VERSION, BUILD), None),
    (VECTORS["dv0"], (VERSION, BUILD), "artifact_dv_missing"),
    (VECTORS["other_target"], (VERSION, BUILD), "artifact_target_mismatch"),
    (VECTORS["no_1"], (VERSION, BUILD), "artifact_protocol_unsupported"),
    (VECTORS["malformed"], (VERSION, BUILD), "artifact_identity_missing"),
    (VECTORS["twice"], (VERSION, BUILD), "artifact_identity_missing"),
    (REC, ("0.5.1", BUILD), "artifact_identity_mismatch"),
    (REC, (VERSION, "fe1b2c4"), "artifact_identity_mismatch"),
])
def test_compatibility_reason_codes(record, labels, code):
    assert II.check(candidate(record), *labels)["reason_code"] == code


def test_ngfwid1_must_agree_where_present():
    image = candidate(REC)
    assert II.check(image + f"NGFWID1|{VERSION}|{BUILD}|\0".encode(), VERSION, BUILD)["compatible"]
    assert II.check(image + f"NGFWID1|{VERSION}|other|\0".encode(), VERSION, BUILD)[
        "reason_code"] == "artifact_identity_mismatch"


def test_size_and_magic():
    assert II.check(b"\0" * 64, VERSION, BUILD)["reason_code"] == "artifact_not_esp32_image"
    big = candidate(REC) + bytes(ops.DEFAULT_POLICY.app_slot_max_bytes)
    assert II.check(big, VERSION, BUILD)["reason_code"] == "artifact_too_large"


def test_binding_decides_on_the_stored_bytes_and_v1_creation_refuses(db, tmp_path):
    w = World(db, executor="ready")
    store = FirmwareStore(str(tmp_path / "fw"))
    good = store.store(candidate(), VERSION, BUILD)["sha256"]
    assert ops.bind_artifact(store, good).v1_incompatibility is None
    # A dv=0 image (labels right) stays a good store artifact for USB; it is
    # bound with its reason, and only a v1 creation refuses on it.
    dv0_version = "0.5.0-dv0"
    dv0 = store.store(candidate(VECTORS["dv0"].replace(VERSION, dv0_version)),
                      dv0_version, BUILD)["sha256"]
    assert ops.bind_artifact(store, dv0).v1_incompatibility == "artifact_dv_missing"
    w.clock.t = datetime.now(timezone.utc).replace(microsecond=0)  # the API creates at real time
    w.refresh()
    out = api.trigger_update(api.UpdateRequest(node_ids=[NODE], artifact_sha256=dv0),
                             db=db, store=store, gate=PRODUCTION_GATE, ota_events=None)
    assert [(r["status"], r["reason_code"]) for r in out["results"]] == [
        ("rejected", "artifact_dv_missing")]
    assert count(db, "ota_operations") == 0
    # An unchecked binding (not from bind_artifact) is refused for v1.
    unchecked = ops.ArtifactBinding(ART.sha256, ART.size, ART.version, ART.build_hash)
    assert creation_code(db, w, artifact=unchecked) == "artifact_not_checked"


@pytest.mark.parametrize("base, code", [
    ("http://192.168.1.50:80", None), ("http://nodegarden.local/", None),
    ("https://192.168.1.50", "hub_url_not_v1"), ("http://hub/prefix", "hub_url_not_v1"),
    ("http://Hub.Local", "hub_url_not_v1"), ("http://" + "h" * 90 + ".lan", "hub_url_not_v1"),
])
def test_v1_creation_refuses_a_hub_url_the_command_cannot_carry(db, base, code):
    w = World(db, executor="ready")
    try:
        ops.create_operation(db, node_id=NODE, artifact=ART, gate=PRODUCTION_GATE,
                             now=w.clock.iso(), protocol_v=1, hub_base_url=base)
        got = None
    except ops.OtaRefused as refused:
        got = refused.code
    assert got == code
    assert count(db, "ota_operations") == (1 if code is None else 0)


# ── Upload: early feedback, USB contract unchanged ──────────────────────────

@pytest.fixture
def route(tmp_path, db):
    fastapi = pytest.importorskip("fastapi", reason="route tests need FastAPI")
    pytest.importorskip("uvicorn", reason="route tests need Uvicorn")
    from test_ota_artifact_store import _RouteClient
    app = fastapi.FastAPI()
    app.include_router(api.router)
    app.state.settings = SimpleNamespace(hub_base_url="http://127.0.0.1:8000")
    app.state.firmware_store = FirmwareStore(str(tmp_path / "fw"))
    app.dependency_overrides[get_db] = lambda: db
    http = _RouteClient(app)
    try:
        yield SimpleNamespace(http=http, app=app, store=app.state.firmware_store)
    finally:
        http.close()


def test_upload_reports_v1_compatibility_and_never_refuses_on_it(route):
    r = route.http.upload(candidate(), VERSION, BUILD)
    assert r.status_code == 200
    assert r.json()["ota_v1"]["compatible"] is True
    assert r.json()["ota_v1"]["identity"]["dv"] == 1
    plain = b"\xe9" + bytes(4095)  # a valid store/USB firmware without NGFWID2
    r = route.http.upload(plain, "0.1.0", "859c94d")
    assert r.status_code == 200
    assert r.json()["ota_v1"] == {"compatible": False,
                                  "reason_code": "artifact_identity_missing",
                                  "identity": None}
    # It is current: exactly what the USB flash paths read, as before.
    current = route.store.describe_current()
    assert current["state"] == "available"
    assert current["firmware"]["sha256"] == r.json()["sha256"]


def test_status_previews_the_current_artifacts_v1_binding(route, monkeypatch):
    """P7: the status repeats the binding verdict for the current artifact,
    so the client can show it after a reload; nothing else changes."""
    def status():
        r = route.http.get("/api/ota")
        assert r.status_code == 200
        return r.json()

    assert status()["current_firmware_ota_v1"] is None          # nothing stored
    route.http.upload(candidate(), VERSION, BUILD)
    assert status()["current_firmware_ota_v1"] == {"compatible": True,
                                                   "reason_code": None}
    route.http.upload(b"\xe9" + bytes(4095), "0.1.0", "859c94d")
    body = status()
    assert body["current_firmware_ota_v1"] == {
        "compatible": False, "reason_code": "artifact_identity_missing"}
    assert body["ota_support"] == {"enabled": True, "reason_code": None}

    # A read that fails is reported and not kept: the next status reads again.
    real = ops.bind_artifact
    monkeypatch.setattr(ops, "bind_artifact", lambda store, sha: (_ for _ in ()).throw(
        ops.OtaRefused("artifact_unreadable", "busy")))
    assert status()["current_firmware_ota_v1"] == {
        "compatible": False, "reason_code": "artifact_unreadable"}
    monkeypatch.setattr(ops, "bind_artifact", real)
    assert status()["current_firmware_ota_v1"]["reason_code"] == \
        "artifact_identity_missing"


def test_status_preview_never_outlives_the_stored_bytes(route):
    """P7 F4: after a clean, compatible status read, the stored bytes change
    under an unchanged recorded identity. The next status must report the
    integrity failure, never the earlier verdict, and creation still refuses
    on the bytes."""
    from pathlib import Path
    r = route.http.upload(candidate(), VERSION, BUILD)
    sha = r.json()["sha256"]
    first = route.http.get("/api/ota").json()
    assert first["current_firmware_ota_v1"] == {"compatible": True, "reason_code": None}

    from test_ota_artifact_store import _make_writable
    path = Path(route.store._base_path) / "artifacts" / sha / "firmware.bin"
    _make_writable(path)
    data = bytearray(path.read_bytes())
    data[-1] ^= 0xFF                       # same size, same manifest
    path.write_bytes(bytes(data))

    body = route.http.get("/api/ota").json()
    assert body["current_firmware"]["sha256"] == sha     # identity unchanged
    assert body["current_firmware_ota_v1"] == {
        "compatible": False, "reason_code": "artifact_unavailable"}
    with pytest.raises(ops.OtaRefused) as refused:
        ops.bind_artifact(route.store, sha)
    assert refused.value.code == "artifact_unavailable"
    assert body["ota_support"]["enabled"] is True


# ── Recovery: the narrow re-anchor route ────────────────────────────────────

def test_reanchor_route_wraps_the_existing_reanchor(db, route):
    w = World(db)
    route.app.state.ota_sessions = w.sessions
    route.app.state.ota_events = None
    conn = db.get_connection()
    post = lambda node, body=b"": route.http.request(  # noqa: E731
        "POST", f"/api/ota/nodes/{node}/reanchor", body=body,
        headers={"Content-Type": "application/json"})

    r = post(NODE)
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "not_fenced")
    assert post("abcdef").status_code == 404
    fence(conn, "regressed")
    # Availability predicts the existing refusals, including this one.
    assert A.node_ota_state(conn, NODE)["recovery"]["reanchor"] == {
        "available": False, "reason_code": "no_configuration"}
    r = post(NODE)
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "no_configuration")
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                 "created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, w.clock.iso()))
    assert A.node_ota_state(conn, NODE)["recovery"]["reanchor"]["available"] is True
    before = conn.execute("SELECT registration_generation FROM nodes WHERE node_id = ?",
                          (NODE,)).fetchone()[0]
    w.sent.clear()
    # A caller-supplied operator is not identity: it is ignored.
    r = post(NODE, json.dumps({"operator": "mallory"}).encode())
    assert r.status_code == 200 and r.json()["reanchored"] is True
    assert conn.execute("SELECT fence FROM ota_node_authority WHERE node_id = ?",
                        (NODE,)).fetchone()[0] is None
    audit = conn.execute("SELECT operator, previous_fence FROM ota_reanchors").fetchone()
    assert tuple(audit) == ("lan_api", "regressed")
    assert conn.execute("SELECT registration_generation FROM nodes WHERE node_id = ?",
                        (NODE,)).fetchone()[0] == r.json()["generation"] != before
    config = conn.execute("SELECT cmd_type, config_version FROM node_commands WHERE command_id = ?",
                          (r.json()["config_command_id"],)).fetchone()
    assert tuple(config) == ("config", r.json()["config_version"])
    assert any(t.endswith("/grant") for t, _ in w.sent)  # the live grant
    assert post(NODE).json()["detail"]["error"] == "not_fenced"  # not repeatable
    assert count(db, "ota_operations") == 0


def test_reanchor_route_keeps_every_existing_refusal(db, route):
    w = World(db)
    route.app.state.ota_sessions = w.sessions
    conn = db.get_connection()
    fence(conn, "quarantined", live_session_id=None)
    r = route.http.request("POST", f"/api/ota/nodes/{NODE}/reanchor")
    assert (r.status_code, r.json()["detail"]["error"]) == (409, "no_live_session")
    assert A.node_ota_state(conn, NODE)["recovery"]["reanchor"] == {
        "available": False, "reason_code": "no_live_session"}
    assert conn.execute("SELECT COUNT(*) FROM ota_reanchors").fetchone()[0] == 0
    route.app.state.ota_sessions = None
    r = route.http.request("POST", f"/api/ota/nodes/{NODE}/reanchor")
    assert r.status_code == 503


# ── Review corrections F2-F4 ────────────────────────────────────────────────

def test_f2_recovery_pending_grant_is_not_ready(db):
    """Codex's counterexample: provisioned=false, no cfg, idle journal,
    matching association — accepted, and the grant says recovery_pending."""
    w = live_now(World(db, executor="ready"))
    msg = protocol.parse("hello", w.hello(provisioned=False)).message
    del msg["cfg"]
    w.sessions.on_hello(NODE, protocol.encode("hello", msg))
    conn = db.get_connection()
    assert A.live_session(conn, NODE).hello["journal"]["state"] == "idle"
    grant = json.loads(conn.execute("SELECT grant_body_json FROM ota_node_authority "
                                    "WHERE node_id = ?", (NODE,)).fetchone()[0])
    assert grant["registration"] == "recovery_pending"
    a = assess(db, w)
    assert a["eligibility"] == {"eligible": False, "reason_codes": ["grant_not_active"]}
    action = _ota_update(conn, SimpleNamespace(node_id=NODE), None)
    assert (action.availability, action.reason_code) == ("blocked", "grant_not_active")
    assert creation_code(db, w) == "grant_not_active"
    assert count(db, "ota_operations") == 0


def test_f3_op_seq_exhaustion_is_predicted(db):
    w = live_now(World(db, executor="ready"))
    conn = db.get_connection()
    conn.execute("UPDATE ota_node_authority SET op_seq_last = ? WHERE node_id = ?",
                 (A.OP_SEQ_MAX, NODE))
    assert assess(db, w)["eligibility"]["reason_codes"] == ["op_seq_exhausted"]
    action = _ota_update(conn, SimpleNamespace(node_id=NODE), None)
    assert (action.availability, action.reason_code) == ("blocked", "op_seq_exhausted")
    assert creation_code(db, w) == "op_seq_exhausted"
    assert count(db, "ota_operations") == 0


def test_f3_config_version_exhaustion_is_predicted(db):
    w = World(db)
    conn = db.get_connection()
    fence(conn, "regressed")
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                 "created_at) VALUES (?, ?, '{}', 'onboarding', ?)",
                 (NODE, S.CONFIG_VERSION_MAX, w.clock.iso()))
    assert A.node_ota_state(conn, NODE)["recovery"]["reanchor"] == {
        "available": False, "reason_code": "config_version_exhausted"}
    with pytest.raises(S.OtaActionRefused) as exc:
        w.sessions.reanchor(NODE, "lan_api")
    assert exc.value.code == "config_version_exhausted"


def test_f4_replay_is_resolved_before_the_url_check(db, tmp_path):
    w = live_now(World(db, executor="ready"))
    store = FirmwareStore(str(tmp_path / "fw"))
    sha = store.store(candidate(), VERSION, BUILD)["sha256"]

    def post(key, base):
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            settings=SimpleNamespace(hub_base_url=base))))
        body = api.UpdateRequest(node_ids=[NODE], artifact_sha256=sha, request_key=key)
        [result] = api.trigger_update(body, db=db, store=store, gate=PRODUCTION_GATE,
                                      ota_events=None, request=request)["results"]
        return result

    first = post("k1", "http://192.168.1.50:80")
    assert first["status"] == "created"
    again = post("k1", "https://192.168.1.50")          # the setting changed since
    assert (again["status"], again["operation_id"]) == ("replayed", first["operation_id"])
    fresh = post("k2", "https://192.168.1.50")
    assert (fresh["status"], fresh["reason_code"]) == ("rejected", "hub_url_not_v1")
    assert count(db, "ota_operations") == 1
