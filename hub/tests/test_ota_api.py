"""OTA H3-B3: the /api/ota routes, status projection, notifications, retention.

Driven over a real loopback socket by Uvicorn against a real migrated
SQLite database and a real FirmwareStore, like the H1/H3-A route tests.

Tests that need a legacy-capable gate
replace ``get_ota_gate`` through ``dependency_overrides`` on an app they
build themselves; ``test_production_routing_cannot_reach_a_test_gate`` shows
the hub's own app never does. Operations driven past ``queued`` use the
synthetic F1 events of the H3-B1 fixtures — not firmware.
"""

from __future__ import annotations

import errno
import json
import os
import threading
from types import SimpleNamespace

import pytest

from nodegarden.api.deps import get_db
from nodegarden.commands.service import create_command
from nodegarden.node_detail.actions import evaluate_node_actions
from nodegarden.node_detail.service import build_node_snapshot
from nodegarden.ota import firmware_store as fwstore
from nodegarden.ota import operations as ops
from nodegarden.ota.api import MAX_UPDATE_NODES, get_ota_gate, router
from nodegarden.ota.firmware_store import FirmwareStore
from nodegarden.ota.notifications import OtaEventPublisher
from nodegarden.ota.operations import OtaGate
from ota_operation_fixtures import (
    OPEN_GATE,
    TARGET_BUILD,
    TARGET_VERSION,
    add_node,
    at,
    confirmed_detail,
    database,
    drive,
    event,
    generation,
    health,
    op,
)
from test_ota_artifact_store import _RouteClient, _write_generation
from test_ota_artifact_store_blockers import _corrupt, _current_manifest


def _firmware(seed: int, size: int = 4096) -> bytes:
    body = bytes(((i * 7 + seed * 131) % 251) + 1 for i in range(size - 1))
    return b"\xe9" + body


FW_A = _firmware(1)
FW_B = _firmware(2, 5000)
LEGACY_NODE_FIELDS = {
    "node_id", "name", "fw_version", "fw_build_hash", "is_current",
    "connectivity_status", "power_policy", "battery_percent", "ota_eligible",
    "ota_blocked_reason", "pending_ota",
}


class RecordingWS:
    def __init__(self):
        self.calls = []

    def broadcast_sync(self, channel, event_name, payload):
        self.calls.append((channel, event_name, payload))

    def ota(self, channel_prefix="commands:"):
        return [(c, p) for c, e, p in self.calls
                if e == "ota_operation_changed" and c.startswith(channel_prefix)]


@pytest.fixture
def api(tmp_path):
    fastapi = pytest.importorskip("fastapi", reason="route tests need FastAPI")
    pytest.importorskip("uvicorn", reason="route tests need Uvicorn")
    db = database(tmp_path)
    add_node(db)
    store = FirmwareStore(str(tmp_path / "fw"))
    ws = RecordingWS()
    app = fastapi.FastAPI()
    app.include_router(router)
    app.state.firmware_store = store
    app.state.ota_events = OtaEventPublisher(db, ws)
    app.dependency_overrides[get_db] = lambda: db
    http = _RouteClient(app)
    try:
        yield SimpleNamespace(http=http, db=db, store=store, ws=ws, app=app,
                              base=tmp_path / "fw")
    finally:
        http.close()


def open_gate(a, gate=OPEN_GATE):
    """Test-only: the dependency override the production app never sets."""
    a.app.dependency_overrides[get_ota_gate] = lambda: gate
    return a


def post(a, **body):
    r = a.http.request("POST", "/api/ota/update", body=json.dumps(body),
                       headers={"Content-Type": "application/json"})
    return r


def status(a) -> dict:
    r = a.http.get("/api/ota")
    assert r.status_code == 200, r.content[:300]
    return r.json()


def node_status(a, node_id="n1") -> dict:
    return next(n for n in status(a)["nodes"] if n["node_id"] == node_id)


def counts(db) -> dict:
    conn = db.get_connection()
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("node_commands", "ota_operations",
                      "ota_operation_events", "ota_requests")}


# ── Status: firmware states and backward compatibility ─────────

def _store_state(a, state):
    if state == "absent":
        return
    a.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    if state == "failed":           # an uninterpretable current record
        _corrupt(_current_manifest(a.store), "missing_version")
        a.store.migrate()
    elif state == "degraded":       # the same bytes under another identity
        _write_generation(a.base, FW_A, "9.9.9", "other")
        a.store.migrate()


@pytest.mark.parametrize("state, firmware_state, integrity, store_state", [
    ("absent", "absent", "not_applicable", "ok"),
    ("available", "available", "not_established", "ok"),
    ("failed", "unavailable", "not_applicable", "failed"),
    ("degraded", "unavailable", "not_applicable", "degraded"),
])
def test_status_shape_for_every_firmware_state(api, state, firmware_state,
                                               integrity, store_state):
    _store_state(api, state)
    body = status(api)
    assert body["current_firmware_state"] == firmware_state
    assert (body["current_firmware"] is None) == (firmware_state != "available")
    assert body["current_firmware_integrity"] == integrity
    if state != "absent":
        assert body["artifact_store"]["state"] == store_state
    assert body["ota_support"] == {"enabled": True, "reason_code": None}
    [node] = body["nodes"]
    assert LEGACY_NODE_FIELDS <= set(node)
    assert node["ota_eligible"] is False
    assert node["ota_blocked_reason"] == "node_ota_unsupported"
    assert node["ota_capability"] == {"capable": False,
                                      "reason_code": "node_ota_unsupported",
                                      "protocol_v": None, "executor": None}
    assert node["ota_eligibility"] == {
        "eligible": False,
        "reason_codes": ["node_ota_unsupported"]}
    assert node["pending_ota"] is None and node["held_commands"] == []
    # P6 read side: no operation, no session, no fence, nothing to recover.
    assert node["latest_terminal_ota"] is None and node["ota_session"] is None
    assert node["ota_authority"] == {"fenced": False, "fence": None}
    assert node["ota_recovery"] == {"reanchor": {
        "available": False, "reason_code": "not_fenced"}}
    assert "progress" not in json.dumps(body)


def test_status_distinguishes_incapable_from_capable_but_ineligible(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    open_gate(api, OtaGate(lambda: True, lambda conn, node: False))
    node = node_status(api)
    assert node["ota_capability"]["capable"] is False
    assert node["ota_eligibility"]["reason_codes"] == ["node_ota_unsupported"]

    open_gate(api)
    api.db.get_connection().execute(
        "UPDATE node_runtime_state SET power_policy = 'battery' "
        "WHERE node_id = 'n1'")
    node = node_status(api)
    assert node["ota_capability"] == {"capable": True, "reason_code": None,
                                      "protocol_v": None, "executor": None}
    assert node["ota_eligibility"] == {
        "eligible": False, "reason_codes": ["power_policy_not_eligible"]}
    assert node["ota_blocked_reason"] == "power_policy_not_eligible"

    api.db.get_connection().execute(
        "UPDATE node_runtime_state SET power_policy = 'wired' "
        "WHERE node_id = 'n1'")
    node = node_status(api)
    assert node["ota_eligible"] is True and node["ota_blocked_reason"] is None
    assert status(api)["ota_support"]["enabled"] is True


# ── B3.2 The production gate ───────────────────────────────────

def test_closed_gate_update_writes_nothing(api):
    open_gate(api, OtaGate(lambda: False, lambda conn, node: False))
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    before = counts(api.db)
    r = post(api, node_ids=["n1", "ghost", "n1"], request_key="req-1",
             artifact_sha256=api.store.current().sha256)
    assert r.status_code == 202
    body = r.json()
    assert [(x["node_id"], x["status"], x["reason_code"])
            for x in body["results"]] == [
        ("n1", "rejected", "firmware_not_supported"),
        ("ghost", "rejected", "node_not_found")]
    assert body["ota_support"]["enabled"] is False
    assert counts(api.db) == before == {
        "node_commands": 0, "ota_operations": 0, "ota_operation_events": 0,
        "ota_requests": 0}
    assert api.ws.calls == []
    # The route refuses before touching the store: even an artifact this hub
    # does not hold is answered with the gate, not looked up or hashed.
    r = post(api, node_ids=["n1"], artifact_sha256="c" * 64)
    assert r.status_code == 202
    assert r.json()["results"][0]["reason_code"] == "firmware_not_supported"
    assert counts(api.db) == before


@pytest.mark.parametrize("setup, body, code, error", [
    ("absent", {"node_ids": ["n1"]}, 409, "no_firmware"),
    ("failed", {"node_ids": ["n1"]}, 409, "firmware_unavailable"),
    ("available", {"node_ids": []}, 422, "invalid_request"),
    ("available", {"node_ids": [""]}, 422, "invalid_request"),
    ("available", {"node_ids": [f"n{i}" for i in range(MAX_UPDATE_NODES + 1)]},
     422, "invalid_request"),
    ("available", {"node_ids": ["n1"], "artifact_sha256": "A" * 64}, 422,
     "invalid_artifact"),
    ("available", {"node_ids": ["n1"], "artifact_sha256": "a" * 64 + "\n"},
     422, "invalid_artifact"),
    ("available", {"node_ids": ["n1"], "request_key": "a b"}, 422,
     "invalid_request_key"),
])
def test_update_request_errors(api, setup, body, code, error):
    _store_state(api, setup)
    before = counts(api.db)
    r = post(api, **body)
    assert r.status_code == code, r.content
    assert r.json()["detail"]["error"] == error
    assert counts(api.db) == before


def test_production_routing_cannot_reach_a_test_gate():
    """The hub's own app sets no override, and the route's gate dependency is
    the production gate. Nothing configures it."""
    pytest.importorskip("fastapi", reason="needs FastAPI")
    from nodegarden.main import app as production_app
    import pathlib

    assert production_app.dependency_overrides == {}
    assert get_ota_gate() is ops.PRODUCTION_GATE
    assert get_ota_gate().global_enabled()
    package = pathlib.Path(ops.__file__).resolve().parents[1]
    for path in package.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "dependency_overrides[" not in text, path
        assert "dependency_overrides.update" not in text, path
        assert "OPEN_GATE" not in text, path
    import inspect
    from nodegarden.ota.api import get_ota_status, trigger_update
    for route in (get_ota_status, trigger_update):
        gate = inspect.signature(route).parameters["gate"].default
        assert gate.dependency is get_ota_gate, route


# ── B3.3 Creation, idempotency, batches ────────────────────────

def test_creation_returns_a_bounded_operation_summary(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    open_gate(api)
    r = post(api, node_ids=["n1"], request_key="req-1")
    assert r.status_code == 202
    [result] = r.json()["results"]
    assert result["status"] == "created"
    summary = result["operation"]
    assert summary["operation_id"] == result["operation_id"]
    assert (summary["state"], summary["state_class"],
            summary["installation_outcome"]) == ("queued", "active", "pending")
    assert summary["artifact_sha256"] == api.store.current().sha256
    assert summary["delivery_status"] == "pending"     # transport only
    node = node_status(api)
    assert node["pending_ota"]["operation_id"] == result["operation_id"]
    assert node["pending_ota"]["delivery_status"] == "pending"
    assert node["ota_eligibility"]["reason_codes"] == ["ota_in_progress"]


def test_the_same_key_replays_and_other_parameters_conflict(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    add_node(api.db, "n2")
    open_gate(api)
    first = post(api, node_ids=["n1"], request_key="k").json()["results"][0]
    again = post(api, node_ids=["n1"], request_key="k").json()["results"][0]
    assert again["status"] == "replayed"
    assert again["operation_id"] == first["operation_id"]
    before = counts(api.db)
    for body in ({"node_ids": ["n1", "n2"]}, {"node_ids": ["n2"]}):
        r = post(api, request_key="k", **body)
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "idempotency_conflict"
    sha_b = api.store.store(FW_B, "0.3.0", "def5678")["sha256"]
    r = post(api, node_ids=["n1"], request_key="k", artifact_sha256=sha_b)
    assert r.status_code == 409
    assert counts(api.db) == before
    # The key is checked before the artifact is opened: a conflicting reuse
    # is the same 409 even when the artifact it names is not on this hub.
    r = post(api, node_ids=["n1"], request_key="k", artifact_sha256="c" * 64)
    assert (r.status_code, r.json()["detail"]["error"]) == (
        409, "idempotency_conflict")
    # Without a key a second request is refused, never superseding.
    again = post(api, node_ids=["n1"]).json()["results"][0]
    assert (again["status"], again["reason_code"], again["operation_id"]) == (
        "rejected", "ota_in_progress", first["operation_id"])


def test_a_partial_batch_is_deterministic_and_safe_to_retry(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    add_node(api.db, "n2", power="battery")
    open_gate(api)
    batch = ["n1", "n2", "ghost"]

    def run():
        r = post(api, node_ids=batch, request_key="batch-1")
        assert r.status_code == 202
        return [(x["node_id"], x["status"], x["reason_code"])
                for x in r.json()["results"]]

    assert run() == [("n1", "created", None),
                     ("n2", "rejected", "power_policy_not_eligible"),
                     ("ghost", "rejected", "node_not_found")]
    assert run() == [("n1", "replayed", None),
                     ("n2", "rejected", "power_policy_not_eligible"),
                     ("ghost", "rejected", "node_not_found")]
    api.db.get_connection().execute(
        "UPDATE node_runtime_state SET power_policy = 'wired' "
        "WHERE node_id = 'n2'")
    assert run() == [("n1", "replayed", None), ("n2", "created", None),
                     ("ghost", "rejected", "node_not_found")]
    assert counts(api.db)["ota_operations"] == 2
    assert run()[1] == ("n2", "replayed", None)


def test_recover_request_is_read_only_and_never_adopts_a_competing_operation(api):
    open_gate(api)
    first = api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)["sha256"]
    other = api.store.store(FW_B, TARGET_VERSION, "def5678")["sha256"]
    add_node(api.db, "n2")
    add_node(api.db, "n3", power="battery")
    add_node(api.db, "n4", fw=(TARGET_VERSION, TARGET_BUILD))
    competing = post(api, node_ids=["n2"], artifact_sha256=other,
                     request_key="competing").json()["results"][0]
    body = dict(node_ids=["n2", "n1", "n4", "n3"], artifact_sha256=first,
                request_key="batch")
    refused, created, current, blocked = post(api, **body).json()["results"]
    assert refused["status"] == "rejected"
    assert refused["operation_id"] == competing["operation_id"]
    assert current["status"] == "already_current"
    assert blocked["reason_code"] == "power_policy_not_eligible"
    api.db.get_connection().execute(
        "UPDATE node_runtime_state SET power_policy='wired' WHERE node_id='n3'")
    before = counts(api.db)
    events = list(api.ws.calls)
    # Reload after a lost response, even when the refused target is now ready.
    for _ in range(2):
        response = api.http.get("/api/ota/requests/batch")
        assert response.status_code == 200
        receipt = response.json()
        assert receipt == dict(request_key="batch", artifact_sha256=first,
                               node_ids=sorted(body["node_ids"]),
                               operations=[{"node_id": "n1",
                                            "operation_id": created["operation_id"]}])
    assert api.http.get("/api/ota/requests/missing").status_code == 404
    assert counts(api.db) == before and api.ws.calls == events
    # Only an explicit POST can reassess and add the newly eligible target.
    retry = post(api, **body).json()["results"]
    assert [r["status"] for r in retry] == [
        "rejected", "replayed", "already_current", "created"]
    assert retry[1]["operation_id"] == created["operation_id"]
    receipt["operations"].append({"node_id": "n3", "operation_id": retry[3]["operation_id"]})
    assert api.http.get("/api/ota/requests/batch").json() == receipt
    assert counts(api.db)["ota_operations"] == before["ota_operations"] + 1


def test_concurrent_duplicate_requests_create_one_operation(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    open_gate(api)
    barrier = threading.Barrier(4)
    results = []

    def racer():
        barrier.wait()
        r = post(api, node_ids=["n1"], request_key="race")
        results.append(r.json()["results"][0])

    threads = [threading.Thread(target=racer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(r["status"] for r in results) == [
        "created", "replayed", "replayed", "replayed"]
    assert len({r["operation_id"] for r in results}) == 1
    assert counts(api.db)["ota_operations"] == 1
    assert counts(api.db)["node_commands"] == 1


def test_generation_and_capability_are_rechecked_at_creation(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    open_gate(api)
    first = post(api, node_ids=["n1"], request_key="k").json()["results"][0]
    api.db.get_connection().execute(
        "UPDATE nodes SET registration_generation = 'gen_next' "
        "WHERE node_id = 'n1'")
    assert op(api.db, first["operation_id"])["state"] == "cancelled"
    again = post(api, node_ids=["n1"], request_key="k").json()["results"][0]
    assert (again["status"], again["reason_code"]) == (
        "rejected", "idempotency_conflict")
    open_gate(api, OtaGate(lambda: True, lambda conn, node: False))
    before = counts(api.db)
    other = post(api, node_ids=["n1"]).json()["results"][0]
    assert (other["status"], other["reason_code"]) == (
        "rejected", "node_ota_unsupported")
    assert counts(api.db) == before


def test_already_current_is_a_no_op(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    api.db.get_connection().execute(
        "UPDATE node_runtime_state SET fw_version = ?, fw_build_hash = ? "
        "WHERE node_id = 'n1'", (TARGET_VERSION, TARGET_BUILD))
    open_gate(api)
    [result] = post(api, node_ids=["n1"]).json()["results"]
    assert (result["status"], result["operation"]) == ("already_current", None)
    assert counts(api.db)["ota_operations"] == 0


def test_an_explicit_artifact_must_exist_and_verify(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    open_gate(api)
    r = post(api, node_ids=["n1"], artifact_sha256="c" * 64)
    assert (r.status_code, r.json()["detail"]["error"]) == (
        404, "artifact_not_found")
    sha = api.store.current().sha256
    path = api.store.get_artifact(sha).binary_path
    import os
    os.chmod(path, 0o644)
    with open(path, "r+b") as handle:
        handle.seek(10)
        handle.write(b"\x00")
    r = post(api, node_ids=["n1"], artifact_sha256=sha)
    assert (r.status_code, r.json()["detail"]["error"]) == (
        500, "firmware_integrity_failed")
    assert counts(api.db)["ota_operations"] == 0


def test_an_unreadable_artifact_is_a_503_never_a_404(api, monkeypatch):
    """A storage error is "not now", not "no such artifact" (Codex D1)."""
    sha = api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)["sha256"]
    open_gate(api)
    binary = api.store.get_artifact(sha).binary_path
    real_open = os.open

    def eio(path, flags, *args, **kwargs):
        if os.fspath(path) == binary:
            raise OSError(errno.EIO, "Input/output error")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(fwstore.os, "open", eio)
    before = counts(api.db)
    r = post(api, node_ids=["n1"], artifact_sha256=sha)
    assert (r.status_code, r.json()["detail"]["error"]) == (
        503, "artifact_unreadable")
    assert counts(api.db) == before
    monkeypatch.setattr(fwstore.os, "open", real_open)
    r = post(api, node_ids=["n1"], artifact_sha256=sha)
    assert (r.status_code, r.json()["results"][0]["status"]) == (
        202, "created")


def _competing_key(a, artifact):
    """Another request commits key 'k' for node n2 (a different node set)."""
    ops.create_operation(a.db, node_id="n2", artifact=artifact,
                         request_key="k", request_node_ids=["n2"],
                         gate=OPEN_GATE)


def _operations_of(db, node_id):
    return db.get_connection().execute(
        "SELECT COUNT(*) FROM ota_operations WHERE node_id = ?",
        (node_id,)).fetchone()[0]


def test_a_key_committed_after_the_lookup_is_a_request_level_409(
        api, monkeypatch):
    """Codex D6: the conflict found inside the creation transaction is the
    request's, never a per-node rejection under 202."""
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    add_node(api.db, "n2")
    open_gate(api)
    real_bind = ops.bind_artifact

    def bind_then_compete(store, sha256):
        binding = real_bind(store, sha256)      # after the route's lookup
        _competing_key(api, binding)
        return binding

    monkeypatch.setattr(ops, "bind_artifact", bind_then_compete)
    r = post(api, node_ids=["n1"], request_key="k")
    assert (r.status_code, r.json()["detail"]["error"]) == (
        409, "idempotency_conflict")
    assert _operations_of(api.db, "n1") == 0
    assert _operations_of(api.db, "n2") == 1     # the competitor's own


def test_a_conflict_found_mid_batch_is_still_the_requests(api, monkeypatch):
    """Found after an earlier node's no-op result: still 409 for the whole
    request — the key's stored digest is immutable, so a request that sees
    another one has created nothing."""
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    add_node(api.db, "n2")
    open_gate(api)
    real_create = ops.create_operation
    competed = []

    def create_then_compete(db, **kwargs):
        try:
            return real_create(db, **kwargs)
        finally:
            if not competed:
                competed.append(kwargs["node_id"])
                _competing_key(api, kwargs["artifact"])

    monkeypatch.setattr(ops, "create_operation", create_then_compete)
    r = post(api, node_ids=["ghost", "n1"], request_key="k")
    assert competed == ["ghost"]                 # node_not_found: a no-op
    assert (r.status_code, r.json()["detail"]["error"]) == (
        409, "idempotency_conflict")
    assert _operations_of(api.db, "n1") == 0


def test_concurrent_conflicting_keys_one_creates_the_other_is_409(
        api, monkeypatch):
    """Both requests pass the route's lookup before either commits."""
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    add_node(api.db, "n2")
    open_gate(api)
    barrier = threading.Barrier(2, timeout=10)
    real_bind = ops.bind_artifact

    def both_past_the_lookup(store, sha256):
        binding = real_bind(store, sha256)
        barrier.wait()
        return binding

    monkeypatch.setattr(ops, "bind_artifact", both_past_the_lookup)
    responses = []

    def racer(node_id):
        responses.append(post(api, node_ids=[node_id], request_key="k"))

    threads = [threading.Thread(target=racer, args=(n,)) for n in ("n1", "n2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(r.status_code for r in responses) == [202, 409]
    winner = next(r for r in responses if r.status_code == 202)
    loser = next(r for r in responses if r.status_code == 409)
    assert winner.json()["results"][0]["status"] == "created"
    assert loser.json()["detail"]["error"] == "idempotency_conflict"
    assert counts(api.db)["ota_operations"] == 1


# ── B3.3 Operation detail ──────────────────────────────────────

DETAIL_KEYS = {
    "operation_id", "node_id", "node_generation", "command_id", "request_key",
    "protocol", "artifact", "target_policy", "from_firmware", "state", "state_class",
    "installation_outcome", "explanation", "outcome", "unknown_reason",
    "transport", "timestamps", "evidence", "events", "events_truncated",
}


@pytest.mark.parametrize("state", ops.STATES)
def test_operation_detail_for_every_state(api, state):
    oid = drive(api.db, state)
    r = api.http.get(f"/api/ota/operations/{oid}")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == DETAIL_KEYS
    state_class, installation, explanation = ops.STATE_SEMANTICS[state]
    assert (body["state"], body["state_class"], body["installation_outcome"],
            body["explanation"]) == (state, state_class, installation,
                                     explanation)
    assert body["outcome"]["class"] == ops.outcome_class(op(api.db, oid))
    assert body["artifact"]["download_path"] == \
        f"/api/ota/artifacts/{body['artifact']['sha256']}.bin"
    assert body["target_policy"]["verified_property_of_binary"] is False
    assert "never an installation result" in body["transport"]["note"]
    for entry in body["events"]:
        assert set(entry) == {"seq", "recorded_at", "source", "event",
                              "disposition", "from_state", "to_state"}
    if state == "abandoned":
        assert body["outcome"]["class"] == "administrative_closure"
        assert body["installation_outcome"] == "unknown"
        assert "does not establish an installation outcome" in \
            body["explanation"]
    if state == "unknown":
        assert (body["state_class"], body["outcome"]["class"]) == (
            "unresolved", None)
    if state == "succeeded":
        assert body["outcome"]["class"] == "verified_success"
        assert body["evidence"]["health_observations"] >= \
            body["evidence"]["health_observations_required"]


def test_operation_detail_never_echoes_node_payloads(api):
    oid = drive(api.db, "downloading")
    event(api.db, oid, "installed", {"boot_id": "boot-1",
                                     "extra": "secret-looking-value"})
    text = api.http.get(f"/api/ota/operations/{oid}").content.decode()
    assert "secret-looking-value" not in text
    assert "detail_json" not in text


def test_operation_detail_event_list_is_bounded(api):
    oid = drive(api.db, "downloading")
    for _ in range(70):
        event(api.db, oid, "accepted")       # duplicates, capped at 64 stored
    body = api.http.get(f"/api/ota/operations/{oid}").json()
    assert len(body["events"]) == ops.DETAIL_EVENT_LIMIT
    assert body["events_truncated"] is True
    assert body["evidence"]["events_dropped"] > 0


@pytest.mark.parametrize("path", [
    "/api/ota/operations/ota_" + "0" * 32,
    "/api/ota/operations/nope",
    "/api/ota/operations/ota_" + "A" * 32,
])
def test_an_unknown_operation_is_404(api, path):
    r = api.http.get(path)
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "operation_not_found"


# ── B3.4 Status projection, holds ──────────────────────────────

def test_pending_ota_follows_the_operation_not_the_command_queue(api):
    add_node(api.db, "n2")
    add_node(api.db, "n3")
    # unknown first: driving it runs a reconcile that would move the others.
    unknown = drive(api.db, "unknown", "n2")
    active = drive(api.db, "downloading", "n1")
    abandoned = drive(api.db, "abandoned", "n3")
    nodes = {n["node_id"]: n for n in status(api)["nodes"]}
    assert nodes["n1"]["pending_ota"]["operation_id"] == active
    assert (nodes["n1"]["pending_ota"]["state_class"],
            nodes["n1"]["pending_ota"]["delivery_status"]) == (
        "active", "completed")              # transport done, install not
    assert nodes["n1"]["pending_ota"]["installation_outcome"] == "pending"
    pending_unknown = nodes["n2"]["pending_ota"]
    assert pending_unknown["operation_id"] == unknown
    assert (pending_unknown["state"], pending_unknown["state_class"]) == (
        "unknown", "unresolved")
    assert "only node evidence" in pending_unknown["explanation"]
    # Abandoned is terminal: the node is released, the evidence stays.
    assert nodes["n3"]["pending_ota"] is None
    assert op(api.db, abandoned)["state"] == "abandoned"


def test_held_commands_and_the_config_action_say_why(api):
    drive(api.db, "downloading")
    conn = api.db.get_connection()
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
               payload_json, origin, created_at)
           VALUES ('n1', 1, '{}', 'onboarding', ?)""", (at(0),))
    config = create_command(conn, "n1", "config", config_version=1)
    calibrate = create_command(conn, "n1", "calibrate", payload={"device": "p"})
    create_command(conn, "n1", "camera_capture", payload={})
    held = node_status(api)["held_commands"]
    assert {(h["command_id"], h["cmd_type"], h["hold_reason"]) for h in held} \
        == {(config["command_id"], "config", "ota_unresolved"),
            (calibrate["command_id"], "calibrate", "ota_unresolved")}
    conn.execute("UPDATE node_commands SET delivery_status = 'failed', "
                 "failure_reason = 'x', terminal_at = ? WHERE command_id = ?",
                 (at(1), config["command_id"]))
    actions = evaluate_node_actions(conn, build_node_snapshot(conn, "n1"), {})
    assert (actions.config_push.availability,
            actions.config_push.reason_code) == (
        "queued_until_contact", "ota_unresolved")


def test_without_an_operation_the_config_action_is_unchanged(api):
    conn = api.db.get_connection()
    actions = evaluate_node_actions(conn, build_node_snapshot(conn, "n1"), {})
    assert actions.config_push.reason_code != "ota_unresolved"
    drive(api.db, "declined")              # terminal: no hold
    actions = evaluate_node_actions(conn, build_node_snapshot(conn, "n1"), {})
    assert actions.config_push.reason_code != "ota_unresolved"
    assert node_status(api)["held_commands"] == []


# ── B3.4 Notifications ─────────────────────────────────────────

def _transitions(ws, oid, prefix="commands:"):
    return [(p["event"], p["from_state"], p["state"]) for c, p in ws.ota(prefix)
            if p["operation_id"] == oid]


def test_every_state_change_is_announced_exactly_once(tmp_path):
    db = database(tmp_path)
    add_node(db)
    ws = RecordingWS()
    publisher = OtaEventPublisher(db, ws)
    oid = drive(db, "succeeded")
    assert publisher.flush() == 6
    assert _transitions(ws, oid) == [
        ("created", "queued", "queued"),
        ("dispatch_attempted", "queued", "dispatched"),
        ("accepted", "dispatched", "downloading"),
        ("installed", "downloading", "installed"),
        ("confirmed", "installed", "verifying"),
        ("verified", "verifying", "succeeded"),
    ]
    assert _transitions(ws, oid, "nodes") == _transitions(ws, oid)
    # Replays, late and terminal-replay events announce nothing.
    for name in ("accepted", "installed", "rolled_back"):
        event(db, oid, name, {"boot_id": "boot-2"})
    health(db, oid, at(200))
    assert publisher.flush() == 0
    assert publisher.flush() == 0
    terminal = [t for t in _transitions(ws, oid) if t[2] in ops.TERMINAL_STATES]
    assert terminal == [("verified", "verifying", "succeeded")]


def test_trigger_driven_changes_are_announced_too(tmp_path):
    db = database(tmp_path)
    add_node(db)
    ws = RecordingWS()
    publisher = OtaEventPublisher(db, ws)
    oid = drive(db, "downloading")
    publisher.flush()
    db.get_connection().execute(
        "UPDATE nodes SET registration_generation = 'gen_next' "
        "WHERE node_id = 'n1'")
    assert publisher.flush() == 1
    assert _transitions(ws, oid)[-1] == (
        "generation_replaced", "downloading", "abandoned")
    payload = ws.ota()[-1][1]
    assert payload["installation_outcome"] == "unknown"
    assert set(payload) == {"node_id", "operation_id", "event", "source",
                            "from_state", "state", "state_class",
                            "installation_outcome", "recorded_at"}


def test_a_restarted_publisher_never_repeats_history(tmp_path):
    db = database(tmp_path)
    add_node(db)
    oid = drive(db, "declined")
    first = RecordingWS()
    OtaEventPublisher(db, first).flush()
    assert first.calls == []                 # history before it started
    later = RecordingWS()
    restarted = OtaEventPublisher(db, later)
    event(db, oid, "accepted")               # late: ignored_terminal
    assert restarted.flush() == 0 and later.calls == []


def test_the_api_announces_a_created_operation(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    open_gate(api)
    oid = post(api, node_ids=["n1"]).json()["results"][0]["operation_id"]
    assert _transitions(api.ws, oid) == [("created", "queued", "queued")]
    post(api, node_ids=["n1"])               # refused: announces nothing
    assert len(_transitions(api.ws, oid)) == 1


def test_a_broken_websocket_never_breaks_creation(api):
    class Broken:
        def broadcast_sync(self, *a):
            raise RuntimeError("socket gone")

    api.app.state.ota_events = OtaEventPublisher(api.db, Broken())
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    open_gate(api)
    r = post(api, node_ids=["n1"])
    assert r.status_code == 202
    assert r.json()["results"][0]["status"] == "created"


# ── B3.6 Retention report ──────────────────────────────────────

def test_the_retention_report_is_read_only(api):
    api.store.store(FW_A, TARGET_VERSION, TARGET_BUILD)
    sha = api.store.current().sha256
    add_node(api.db, "n2")
    unknown = drive(api.db, "unknown", "n1")
    finished = drive(api.db, "declined", "n2")
    files_before = sorted(p.name for p in (api.base / "artifacts").iterdir())
    r = api.http.get("/api/ota/retention")
    assert r.status_code == 200
    body = r.json()
    assert body["policy"] == "report_only"
    assert body["garbage_collection"] == "disabled"
    retained = {e["artifact_sha256"]: e for e in body["retained"]}
    assert [o["operation_id"] for o in retained[op(api.db, unknown)[
        "artifact_sha256"]]["operations"]] == [unknown]
    # The fixtures bind a synthetic SHA the store does not hold: reported.
    assert op(api.db, unknown)["artifact_sha256"] in body["missing_retained"]
    assert sorted(p.name for p in (api.base / "artifacts").iterdir()) == \
        files_before
    assert sha in files_before
    assert op(api.db, finished)["state"] == "declined"
