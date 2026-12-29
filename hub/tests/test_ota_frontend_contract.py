"""P7: the frontend OTA fixtures are the Hub's own responses.

Each scenario drives the real routes (``/api/ota``, ``/api/ota/update``,
``/api/ota/upload``, ``/api/ota/operations/{id}``) over the same worlds the
OTA tests use, and the committed fixtures in
``frontend/src/api/__fixtures__/ota-*.json`` must have exactly the shape of
those responses. A change to the Hub contract therefore fails here until the
fixtures — and the frontend that reads them — follow it.

Regenerate after an intended contract change with::

    python -c "import sys; sys.path[:0] = ['tests', '.']; \
import test_ota_frontend_contract as t; t.write_fixtures()"
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from nodegarden.api.deps import get_db
from nodegarden.ota import api
from nodegarden.ota.firmware_store import FirmwareStore
from ota_operation_fixtures import add_node, at, create, database, drive, ARTIFACT_B
from test_ota_admission import NODE, World
from test_ota_execution import BUILD, VERSION, candidate

FIXTURES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "api" / "__fixtures__"


def _route(tmp: Path, db):
    from test_ota_artifact_store import _RouteClient
    import fastapi
    app = fastapi.FastAPI()
    app.include_router(api.router)
    app.state.firmware_store = FirmwareStore(str(tmp / "fw"))
    app.dependency_overrides[get_db] = lambda: db
    app.state.settings = SimpleNamespace(hub_base_url="http://127.0.0.1:8000")
    return SimpleNamespace(http=_RouteClient(app), app=app)


def _live(w: World) -> World:
    from test_ota_product_integration import live_now
    return live_now(w)


def _name(db, node_id: str, name: str) -> None:
    db.get_connection().execute("UPDATE nodes SET name = ? WHERE node_id = ?", (name, node_id))


def _ok(response) -> dict:
    assert response.status_code in (200, 202), response.text
    return response.json()


def build_fixtures(tmp: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}

    # P5 release capability and compatible artifact through the production dependency.
    db = database(tmp / "prod")
    w = _live(World(db, executor="ready"))
    _name(db, NODE, "Tower Climate")
    route = _route(tmp / "prod", db)
    try:
        out["ota-upload-compatible"] = _ok(route.http.upload(candidate(), VERSION, BUILD))
        out["ota-status-production"] = _ok(route.http.get("/api/ota"))
        # Retain P7 coverage for a Hub reporting disabled support.
        closed = api.ota_ops.OtaGate(lambda: False, api.ota_ops.node_reports_ota_capability)
        route.app.dependency_overrides[api.get_ota_gate] = lambda: closed
        out["ota-status-closed-gate"] = _ok(route.http.get("/api/ota"))
        sha = out["ota-upload-compatible"]["sha256"]
        out["ota-update-closed-gate"] = _ok(route.http.request(
            "POST", "/api/ota/update", body=json.dumps({
                "node_ids": [NODE], "artifact_sha256": sha,
                "request_key": "ui-" + "0" * 32}).encode(),
            headers={"Content-Type": "application/json"}))
    finally:
        route.http.close()
    del w

    # Production fleet: an eligible v1 node beside legacy nodes with history.
    db = database(tmp / "on")
    w = _live(World(db, executor="ready"))
    _name(db, NODE, "Tower Climate")
    for node_id, name in (("n1", "Greenhouse"), ("n2", "Shed"), ("n3", "Porch"), ("n4", "Pump")):
        add_node(db, node_id)
        _name(db, node_id, name)
    drive(db, "rolled_back", "n1")
    create(db, "n1", artifact=ARTIFACT_B, now=at(3600))           # pending after a rollback
    drive(db, "unknown", "n2")
    drive(db, "succeeded", "n3")
    drive(db, "failed", "n4")
    route = _route(tmp / "on", db)
    try:
        out["ota-upload-usb-only"] = _ok(route.http.upload(b"\xe9" + bytes(4095), "0.1.9", "usb0001"))
        upload = _ok(route.http.upload(candidate(), VERSION, BUILD))
        out["ota-status-enabled"] = _ok(route.http.get("/api/ota"))
        body = json.dumps({"node_ids": [NODE, "n1", "n3"], "artifact_sha256": upload["sha256"],
                           "request_key": "ui-" + "1" * 32}).encode()
        post = lambda: route.http.request(  # noqa: E731
            "POST", "/api/ota/update", body=body, headers={"Content-Type": "application/json"})
        out["ota-update-partial"] = _ok(post())
        out["ota-update-replayed"] = _ok(post())
        created = out["ota-update-partial"]["results"][0]["operation_id"]
        out["ota-operation-detail"] = _ok(route.http.get(f"/api/ota/operations/{created}"))
        out["ota-status-after-request"] = _ok(route.http.get("/api/ota"))
    finally:
        route.http.close()
    del w

    # Fenced: recovery is available.
    db = database(tmp / "fenced")
    w = _live(World(db, executor="ready"))
    _name(db, NODE, "Tower Climate")
    conn = db.get_connection()
    conn.execute("UPDATE ota_node_authority SET fence = 'regressed', fence_evidence_json = ? "
                 "WHERE node_id = ?", (json.dumps({"fixture": "regressed"}), NODE))
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                 "created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, w.clock.iso()))
    route = _route(tmp / "fenced", db)
    try:
        _ok(route.http.upload(candidate(), VERSION, BUILD))
        out["ota-status-fenced"] = _ok(route.http.get("/api/ota"))
    finally:
        route.http.close()
    return out


def shape(value):
    """Keys and JSON types, recursively; list items merged into one shape."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        merged: dict | str | None = None
        for item in value:
            s = shape(item)
            merged = s if merged is None else (
                {**merged, **s} if isinstance(merged, dict) and isinstance(s, dict) else merged)
        return [merged] if merged is not None else []
    if value is None:
        return "null"
    return type(value).__name__


def write_fixtures(target: Path = FIXTURES) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        for name, body in build_fixtures(Path(tmp)).items():
            (Path(target) / f"{name}.json").write_text(json.dumps(body, indent=2, sort_keys=True) + "\n")


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    pytest.importorskip("fastapi", reason="route tests need FastAPI")
    pytest.importorskip("uvicorn", reason="route tests need Uvicorn")
    return build_fixtures(tmp_path_factory.mktemp("p7"))


def test_every_fixture_is_generated(generated):
    committed = {p.stem for p in FIXTURES.glob("ota-*.json")}
    assert committed == set(generated)


@pytest.mark.parametrize("name", [
    "ota-status-production", "ota-status-closed-gate", "ota-status-enabled", "ota-status-after-request",
    "ota-status-fenced", "ota-update-partial", "ota-update-replayed",
    "ota-update-closed-gate", "ota-operation-detail", "ota-upload-compatible",
    "ota-upload-usb-only"])
def test_fixture_has_the_hubs_shape(generated, name):
    committed = json.loads((FIXTURES / f"{name}.json").read_text())
    assert shape(committed) == shape(generated[name])


def test_the_scenarios_say_what_the_frontend_tests_rely_on(generated):
    prod = generated["ota-status-production"]
    assert prod["ota_support"] == {"enabled": True, "reason_code": None}
    assert prod["nodes"][0]["ota_eligible"] is True
    assert prod["nodes"][0]["ota_capability"]["executor"] == "ready"
    assert prod["current_firmware_ota_v1"] == {"compatible": True, "reason_code": None}
    assert [r["reason_code"] for r in generated["ota-update-closed-gate"]["results"]] == [
        "firmware_not_supported"]

    on = {n["node_id"]: n for n in generated["ota-status-enabled"]["nodes"]}
    assert on[NODE]["ota_eligible"] is True
    assert on["n1"]["pending_ota"]["state"] == "queued"
    assert on["n1"]["latest_terminal_ota"]["state"] == "rolled_back"
    assert on["n2"]["pending_ota"]["state"] == "unknown" and on["n2"]["latest_terminal_ota"] is None
    assert on["n3"]["latest_terminal_ota"]["state"] == "succeeded"
    assert on["n4"]["latest_terminal_ota"]["state"] == "failed"

    partial = [(r["node_id"], r["status"]) for r in generated["ota-update-partial"]["results"]]
    assert partial == [(NODE, "created"), ("n1", "rejected"), ("n3", "rejected")]
    replayed = generated["ota-update-replayed"]["results"][0]
    assert (replayed["status"], replayed["operation_id"]) == (
        "replayed", generated["ota-update-partial"]["results"][0]["operation_id"])

    assert generated["ota-upload-usb-only"]["ota_v1"]["compatible"] is False
    fenced = generated["ota-status-fenced"]["nodes"][0]
    assert fenced["ota_authority"] == {"fenced": True, "fence": "regressed"}
    assert fenced["ota_recovery"]["reanchor"] == {"available": True, "reason_code": None}
