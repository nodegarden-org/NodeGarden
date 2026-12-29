"""Hostile input against the WiringPlan and config endpoints.

One rule, and it is absolute: **no request shape produces a 500.**

A 500 is the hub saying "something went wrong inside me". For a planner that
is worse than it sounds — the client cannot tell whether a config revision was
created, whether a command was queued, or whether the node is about to be sent
something. Every rejection here has to be a structured 4xx a client can act on.

The shapes are deliberately unpleasant: wrong types where objects are expected,
nulls where lists are, unicode and control characters in identifiers, integers
far outside any range the schema contemplates, and payloads whose only purpose
is to be large. None of this is a network DoS test; it is a check that the
schema boundary exists and holds.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
from fastapi import FastAPI

from nodegarden.api.deps import get_db
from nodegarden.api.errors import install_error_handlers, json_safe
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import router as onboarding_router
from nodegarden.recipes.catalog import recipe_by_id
from nodegarden.wiring.api import router as wiring_router
from test_journal_api import ASGITestClient

CREATED = "2026-08-17T09:00:00Z"
SOIL = "soil_capacitive_v12_compatible"
BME280 = "air_bme280_compatible"
DS18B20 = "water_temp_ds18b20_3wire"
FLOAT = "level_float_switch_2wire"

DISCOVERED = {
    "board_profile_id": "bp_devkit30",
    "discovered": {"i2c": ["bme280"], "onewire": {"ds18b20": []}},
}


def visual(instance_key, recipe_id):
    recipe = recipe_by_id(recipe_id)
    return {
        "instance_key": instance_key,
        "recipe_id": recipe_id,
        "recipe_version": recipe["recipe_version"],
        "match_provenance": {
            "match_method": "visual_match",
            "visual_profile": recipe["identification"]["visual_profile"],
        },
    }


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "wiring-stress.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    conn = manager.get_connection()
    conn.execute(
        """INSERT INTO nodes (node_id, name, board_profile_id,
           board_identity_source, provisioning_state, has_camera, has_microsd,
           psram_size, discovered_hardware_json,
           discovered_at, created_at, updated_at, registration_generation)
           VALUES ('n1', 'Node', 'bp_devkit30', 'reported', 'discovered',
                   0, 0, 0, ?, ?, ?, ?, 'g-1')""",
        (json.dumps(DISCOVERED), CREATED, CREATED, CREATED),
    )
    conn.execute(
        """INSERT INTO node_config_state (node_id, sync_status,
           created_at, updated_at, generation_id)
           VALUES ('n1', 'unknown', ?, ?, 'g-1')""",
        (CREATED, CREATED),
    )
    conn.commit()
    return manager


@pytest.fixture
def client(db):
    app = install_error_handlers(FastAPI())
    app.include_router(wiring_router)
    app.include_router(onboarding_router)
    app.dependency_overrides[get_db] = lambda: db
    with ASGITestClient(app) as test_client:
        yield test_client


def test_the_shipped_app_installs_the_same_error_handlers():
    """This module builds its own app, so the guarantee it proves is only
    worth anything if the real one is assembled the same way."""
    source = (Path(__file__).parents[1]
              / "nodegarden/main.py").read_text(encoding="utf-8")
    assert "install_error_handlers(app)" in source


# ═══════════════════════════════════════════════════════════════
# The hostile corpus
# ═══════════════════════════════════════════════════════════════
#
# Each entry is (label, body). The label names the shape so a failure says
# which one broke rather than printing a wall of JSON.

LONG = "x" * 8192
CONTROL = "soil\x00\x01\x02\r\n\t"

MALFORMED_BODIES = [
    ("devices missing", {}),
    ("devices null", {"devices": None}),
    ("devices a string", {"devices": "soil"}),
    ("devices an int", {"devices": 7}),
    ("devices an object", {"devices": {"a": 1}}),
    ("devices a nested list", {"devices": [[visual("s", SOIL)]]}),
    ("device is a string", {"devices": ["soil"]}),
    ("device is null", {"devices": [None]}),
    ("device is an int", {"devices": [1]}),
    ("device is an empty object", {"devices": [{}]}),
    ("instance_key missing",
     {"devices": [{k: v for k, v in visual("s", SOIL).items()
                   if k != "instance_key"}]}),
    ("instance_key null", {"devices": [{**visual("s", SOIL),
                                        "instance_key": None}]}),
    ("instance_key an int", {"devices": [{**visual("s", SOIL),
                                          "instance_key": 5}]}),
    ("instance_key a list", {"devices": [{**visual("s", SOIL),
                                          "instance_key": ["a"]}]}),
    ("instance_key empty", {"devices": [{**visual("s", SOIL),
                                         "instance_key": ""}]}),
    ("instance_key very long", {"devices": [{**visual("s", SOIL),
                                             "instance_key": LONG}]}),
    ("instance_key control chars", {"devices": [{**visual("s", SOIL),
                                                 "instance_key": CONTROL}]}),
    ("instance_key unicode", {"devices": [{**visual("s", SOIL),
                                           "instance_key": "🌱🌱🌱"}]}),
    ("duplicate instance_key",
     {"devices": [visual("same", SOIL), visual("same", DS18B20)]}),
    ("recipe_id missing",
     {"devices": [{k: v for k, v in visual("s", SOIL).items()
                   if k != "recipe_id"}]}),
    ("recipe_id null", {"devices": [{**visual("s", SOIL),
                                     "recipe_id": None}]}),
    ("recipe_id unknown", {"devices": [{**visual("s", SOIL),
                                        "recipe_id": "no_such_recipe"}]}),
    ("recipe_id an int", {"devices": [{**visual("s", SOIL),
                                       "recipe_id": 12}]}),
    ("recipe_id very long", {"devices": [{**visual("s", SOIL),
                                          "recipe_id": LONG}]}),
    ("recipe_version missing",
     {"devices": [{k: v for k, v in visual("s", SOIL).items()
                   if k != "recipe_version"}]}),
    ("recipe_version a string", {"devices": [{**visual("s", SOIL),
                                              "recipe_version": "1"}]}),
    ("recipe_version null", {"devices": [{**visual("s", SOIL),
                                          "recipe_version": None}]}),
    ("recipe_version negative", {"devices": [{**visual("s", SOIL),
                                              "recipe_version": -1}]}),
    ("recipe_version enormous", {"devices": [{**visual("s", SOIL),
                                              "recipe_version": 2**70}]}),
    ("recipe_version a float", {"devices": [{**visual("s", SOIL),
                                             "recipe_version": 1.5}]}),
    ("provenance missing",
     {"devices": [{k: v for k, v in visual("s", SOIL).items()
                   if k != "match_provenance"}]}),
    ("provenance null", {"devices": [{**visual("s", SOIL),
                                      "match_provenance": None}]}),
    ("provenance a string", {"devices": [{**visual("s", SOIL),
                                          "match_provenance": "visual"}]}),
    ("provenance empty", {"devices": [{**visual("s", SOIL),
                                       "match_provenance": {}}]}),
    ("match_method unknown",
     {"devices": [{**visual("s", SOIL),
                   "match_provenance": {"match_method": "telepathy"}}]}),
    ("match_method null",
     {"devices": [{**visual("s", SOIL),
                   "match_provenance": {"match_method": None}}]}),
    ("match_method an int",
     {"devices": [{**visual("s", SOIL),
                   "match_provenance": {"match_method": 3}}]}),
    ("reference a string",
     {"devices": [{**visual("s", SOIL),
                   "match_provenance": {"match_method": "exact_reference",
                                        "reference": "DFRobot"}}]}),
    ("reference a list",
     {"devices": [{**visual("s", SOIL),
                   "match_provenance": {"match_method": "exact_reference",
                                        "reference": ["a", "b"]}}]}),
    ("visual_profile very long",
     {"devices": [{**visual("s", SOIL),
                   "match_provenance": {"match_method": "visual_match",
                                        "visual_profile": LONG}}]}),
    ("forged auto_detected",
     {"devices": [{**visual("s", SOIL),
                   "match_provenance": {"match_method": "auto_detected"}}]}),
    ("operational_settings a string",
     {"devices": [{**visual("s", SOIL), "operational_settings": "fast"}]}),
    ("operational_settings a list",
     {"devices": [{**visual("s", SOIL), "operational_settings": [1, 2]}]}),
    ("operational_settings null",
     {"devices": [{**visual("s", SOIL), "operational_settings": None}]}),
    ("interval a string",
     {"devices": [{**visual("s", SOIL),
                   "operational_settings": {"interval_seconds": "30"}}]}),
    ("interval zero",
     {"devices": [{**visual("s", SOIL),
                   "operational_settings": {"interval_seconds": 0}}]}),
    ("interval negative",
     {"devices": [{**visual("s", SOIL),
                   "operational_settings": {"interval_seconds": -5}}]}),
    ("interval enormous",
     {"devices": [{**visual("s", SOIL),
                   "operational_settings": {"interval_seconds": 2**63}}]}),
    ("operational setting names a pin",
     {"devices": [{**visual("s", SOIL),
                   "operational_settings": {"pin": 34}}]}),
    ("power_policy unknown",
     {"devices": [visual("s", SOIL)], "power_policy": "solar"}),
    ("power_policy null",
     {"devices": [visual("s", SOIL)], "power_policy": None}),
    ("power_policy an int",
     {"devices": [visual("s", SOIL)], "power_policy": 3}),
    ("preserve_existing a string",
     {"devices": [visual("s", SOIL)], "preserve_existing": "yes"}),
    ("preserve_existing null",
     {"devices": [visual("s", SOIL)], "preserve_existing": None}),
    ("unexpected top-level key",
     {"devices": [visual("s", SOIL)], "board_profile_id": "bp_devkit38"}),
    ("unexpected device key",
     {"devices": [{**visual("s", SOIL), "gpio": 34}]}),
    ("empty devices list", {"devices": []}),
    ("far too many devices",
     {"devices": [visual(f"s{i:04d}", SOIL) for i in range(3000)]}),
    ("exhausting request",
     {"devices": [visual(f"s{i}", SOIL) for i in range(40)]}),
    ("deeply nested provenance",
     {"devices": [{**visual("s", SOIL),
                   "match_provenance": {"match_method": "visual_match",
                                        "visual_profile": {"a": {"b": {
                                            "c": [1, 2, 3]}}}}}]}),
]

IDS = [label for label, _body in MALFORMED_BODIES]


def test_the_hostile_corpus_is_big_enough_to_mean_something():
    assert len(MALFORMED_BODIES) >= 30
    assert len(IDS) == len(set(IDS))


@pytest.mark.parametrize("label,body", MALFORMED_BODIES, ids=IDS)
def test_no_malformed_preview_request_ever_returns_a_500(label, body, client):
    response = client.post("/api/nodes/n1/wiring-plan", json=body)
    assert response.status_code != 500, (
        f"{label}: {response.status_code} {response.text[:400]}")
    assert 200 <= response.status_code < 500


@pytest.mark.parametrize("label,body", MALFORMED_BODIES, ids=IDS)
def test_a_rejected_preview_is_structured_not_prose(label, body, client):
    """A refusal a client cannot branch on is a screen with nothing on it."""
    response = client.post("/api/nodes/n1/wiring-plan", json=body)
    if response.status_code == 200:
        return
    assert response.status_code in (400, 422)
    payload = response.json()
    assert isinstance(payload, dict)
    # 422 from the planner carries `errors`; 422 from the schema carries
    # FastAPI's own `detail`. Both are structured; neither is a traceback.
    assert ("errors" in payload) or ("detail" in payload)
    assert "Traceback" not in response.text


@pytest.mark.parametrize("label,body", MALFORMED_BODIES, ids=IDS)
def test_no_malformed_apply_request_ever_returns_a_500(label, body, client):
    """The apply path recomputes the same plan, and must refuse just as
    cleanly — before creating a config revision."""
    response = client.post("/api/nodes/n1/config", json={
        "power_policy": "wired", "devices": {}, "intervals": {},
        "wiring_request": body,
    })
    assert response.status_code != 500, (
        f"{label}: {response.status_code} {response.text[:400]}")


@pytest.mark.parametrize("label,body", MALFORMED_BODIES, ids=IDS)
def test_a_refused_apply_creates_no_config_revision(label, body, db, client):
    """A revision that exists but must not be sent is worse than no revision:
    it becomes the desired version, and the next honest push looks like a
    duplicate."""
    response = client.post("/api/nodes/n1/config", json={
        "power_policy": "wired", "devices": {}, "intervals": {},
        "wiring_request": body,
    })
    if response.status_code in (200, 201):
        return
    count = db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions WHERE node_id='n1'"
    ).fetchone()[0]
    assert count == 0, f"{label} left a revision behind"
    commands = db.get_connection().execute(
        "SELECT COUNT(*) FROM node_commands WHERE node_id='n1'"
    ).fetchone()[0]
    assert commands == 0, f"{label} queued a command"


# ═══════════════════════════════════════════════════════════════
# Non-JSON and transport-level abuse
# ═══════════════════════════════════════════════════════════════


def raw_post(client, path, body: bytes, content_type="application/json"):
    """POST a body the shared JSON client cannot express.

    The suite's ASGITestClient only serialises dicts, and half the point here
    is sending things that are not valid JSON at all. Same server, same port —
    only the body-building is bypassed.
    """
    request = urllib.request.Request(
        f"http://127.0.0.1:{client.port}{path}", data=body,
        headers={"Content-Type": content_type}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


@pytest.mark.parametrize("raw", [
    b"", b"not json", b"{", b"[]", b"null", b"true", b'"a string"',
    b'{"devices": [', b"\x00\x01\x02", b'{"devices": [' + b'{},' * 2000 + b']}',
    b'{"devices": 1e400}', b'{"devices":' + b"[" * 500 + b"]" * 500 + b"}",
])
def test_a_body_that_is_not_a_json_object_is_refused_cleanly(raw, client):
    status, payload = raw_post(client, "/api/nodes/n1/wiring-plan", raw)
    assert status != 500, payload[:400]
    assert status in (400, 422)
    assert b"Traceback" not in payload


@pytest.mark.parametrize("raw", [
    b'{"devices": 1e400}', b'{"devices": -1e400}',
    b'{"devices": [{"recipe_version": 1e400}]}',
    b'{"devices": [], "power_policy": 1e400}',
])
def test_a_float_json_cannot_represent_does_not_break_the_error_renderer(
    raw, client,
):
    """``1e400`` parses to infinity, which JSON has no literal for. FastAPI's
    default handler echoes the offending input into its own error body and then
    fails to render it — turning a clean 422 into a 500 on every validated
    endpoint in the hub."""
    status, payload = raw_post(client, "/api/nodes/n1/wiring-plan", raw)
    assert status == 422, payload[:400]
    assert b"Traceback" not in payload
    json.loads(payload)


def test_json_safe_leaves_ordinary_values_alone():
    assert json_safe({"a": [1, "b", True, None, 2.5]}) == {
        "a": [1, "b", True, None, 2.5]}
    assert json_safe(float("inf")) == "inf"
    assert json_safe(float("-inf")) == "-inf"
    assert json_safe(float("nan")) == "nan"
    assert json_safe(b"bytes") == "bytes"


@pytest.mark.parametrize("content_type", [
    "text/plain", "application/xml", "application/x-www-form-urlencoded",
    "", "application/json; charset=utf-16",
])
def test_a_wrong_content_type_is_refused_cleanly(content_type, client):
    status, payload = raw_post(
        client, "/api/nodes/n1/wiring-plan", b'{"devices": []}', content_type)
    assert status != 500, payload[:400]


def test_planning_an_unknown_node_is_a_404_not_a_500(client):
    response = client.post("/api/nodes/does-not-exist/wiring-plan",
                           json={"devices": [visual("s", SOIL)]})
    assert response.status_code == 404


def test_reading_the_current_plan_of_an_unknown_node_is_a_404(client):
    assert client.get("/api/nodes/nope/wiring-plan/current").status_code == 404


@pytest.mark.parametrize("node_id", [
    "../../etc/passwd", "n1' OR '1'='1", "n1; DROP TABLE nodes",
    "🌱", "x" * 2048, "%00", "n1 OR 1=1", "' UNION SELECT 1 --",
])
def test_a_hostile_node_id_never_reaches_an_internal_error(node_id, client,
                                                           db):
    """Node ids are interpolated into no SQL anywhere, and this proves the
    table is still there afterwards."""
    quoted = urllib.parse.quote(node_id, safe="")
    status, payload = raw_post(
        client, f"/api/nodes/{quoted}/wiring-plan",
        json.dumps({"devices": [visual("s", SOIL)]}).encode())
    assert status != 500, payload[:400]
    assert status in (404, 422, 400)
    assert db.get_connection().execute(
        "SELECT COUNT(*) FROM nodes").fetchone()[0] == 1


# ═══════════════════════════════════════════════════════════════
# The planner's own refusals over HTTP
# ═══════════════════════════════════════════════════════════════


def test_a_planner_refusal_is_422_with_every_reason_listed(client):
    response = client.post("/api/nodes/n1/wiring-plan", json={"devices": [
        {**visual("bad-version", SOIL), "recipe_version": 99},
        {**visual("bad-recipe", SOIL), "recipe_id": "nope"},
    ]})
    assert response.status_code == 422
    codes = {entry["code"] for entry in response.json()["errors"]}
    assert codes == {"recipe_version_mismatch", "unknown_recipe"}


def test_an_oversized_request_is_refused_by_counting_not_by_searching(client):
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [visual(f"s{i:04d}", SOIL) for i in range(5000)]})
    assert response.status_code == 422
    error = response.json()["errors"][0]
    assert error["code"] == "resource_exhausted"
    assert error["context"]["requested"] == 5000
    assert error["context"]["available"] < error["context"]["requested"]


def test_a_successful_preview_writes_nothing_at_all(db, client):
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [visual("soil", SOIL), visual("air", BME280)]})
    assert response.status_code == 200
    conn = db.get_connection()
    assert conn.execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM node_commands").fetchone()[0] == 0


def test_repeating_a_preview_returns_an_identical_document(client):
    body = {"devices": [visual("soil", SOIL), visual("level", FLOAT),
                        visual("probe", DS18B20)]}
    first = client.post("/api/nodes/n1/wiring-plan", json=body).json()
    for _ in range(10):
        assert client.post("/api/nodes/n1/wiring-plan", json=body).json() == (
            first)


def test_the_fingerprint_is_served_and_is_stable_across_previews(client):
    body = {"devices": [visual("soil", SOIL)]}
    prints = {client.post("/api/nodes/n1/wiring-plan",
                          json=body).json()["plan_fingerprint"]
              for _ in range(10)}
    assert len(prints) == 1
    assert len(next(iter(prints))) == 64
