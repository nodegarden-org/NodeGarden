"""WiringPlan over HTTP: preview, apply, retrieval, and durable persistence.

These exercise real service and API boundaries rather than Pydantic models.
The failures being defended against all live at the seams: a plan that
previews cleanly and is then rejected on apply, a config whose pins came from
somewhere other than the plan, provenance leaking onto the node, a legacy
revision quietly given a wiring plan it never had.
"""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI

from nodegarden.api.deps import get_db
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import router as onboarding_router
from nodegarden.recipes.catalog import recipe_by_id
from nodegarden.wiring.api import router as wiring_router
from nodegarden.wiring.persistence import (
    PLAN_LEGACY_REVISION,
    PLAN_NO_APPLIED_CONFIG,
    PLAN_PRESENT,
)
from test_journal_api import ASGITestClient

CREATED = "2026-08-17T09:00:00Z"

BME280 = "air_bme280_compatible"
DS18B20 = "water_temp_ds18b20_3wire"
SOIL = "soil_capacitive_v12_compatible"
PH = "ph_gravity_v2_compatible"
EC_BUDGET = "ec_budget_tds_analog_compatible"

DISCOVERED = {
    "board_profile_id": "bp_devkit30",
    "discovered": {"i2c": ["bme280"], "onewire": {"ds18b20": []}},
}

FRONTEND_ACCEPTANCE_REQUEST = (
    Path(__file__).parents[2]
    / "frontend/src/api/__fixtures__/wiring-request-devkit30.json"
)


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


def detected(instance_key, recipe_id):
    recipe = recipe_by_id(recipe_id)
    return {
        "instance_key": instance_key,
        "recipe_id": recipe_id,
        "recipe_version": recipe["recipe_version"],
        "match_provenance": {"match_method": "auto_detected"},
    }


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "wiring.db")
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
    # node_lifecycle_history is written by the nodes_initialize_lifecycle
    # trigger; inserting it here would collide with the row it just made.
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
    app = FastAPI()
    app.include_router(wiring_router)
    app.include_router(onboarding_router)
    app.dependency_overrides[get_db] = lambda: db
    with ASGITestClient(app) as c:
        yield c


def set_board_identity(db, source, board="bp_devkit30"):
    db.get_connection().execute(
        "UPDATE nodes SET board_identity_source=?, board_profile_id=? "
        "WHERE node_id='n1'", (source, board),
    )
    db.get_connection().commit()


def apply_revision(db, version, status="in_sync"):
    """Mark a revision applied through the columns the lifecycle owns."""
    conn = db.get_connection()
    conn.execute(
        "UPDATE node_config_state SET last_applied_config_version=?, "
        "sync_status=?, confirmation_source='cmd_ack' WHERE node_id='n1'",
        (version, status),
    )
    conn.commit()


def clear_pending_command(db):
    """Complete the outstanding config command the way an ACK would.

    A second push is refused while one is in flight, so a test that pushes
    twice has to walk the real lifecycle rather than force the column — the
    command table's CHECK constraints exist precisely to stop half-states.
    """
    conn = db.get_connection()
    conn.execute(
        "UPDATE node_commands SET delivery_status='completed', "
        "ack_status='applied', acked_at=?, last_sent_at=?, terminal_at=?, "
        "expects_ack=1 WHERE node_id='n1' AND cmd_type='config' "
        "AND delivery_status IN ('pending', 'sent')",
        (CREATED, CREATED, CREATED),
    )
    conn.commit()


# ═══════════════════════════════════════════════════════════════
# 1. Preview
# ═══════════════════════════════════════════════════════════════


def test_preview_returns_a_plan_and_writes_nothing(client, db):
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [detected("air", BME280), visual("soil", SOIL)],
    })
    assert response.status_code == 200
    plan = response.json()
    assert set(plan["config_devices"]) == {"air_1", "soil_1"}
    assert plan["board"]["board_profile_id"] == "bp_devkit30"

    revisions = db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0]
    assert revisions == 0
    commands = db.get_connection().execute(
        "SELECT COUNT(*) FROM node_commands").fetchone()[0]
    assert commands == 0


def test_frontend_acceptance_request_runs_through_the_real_planner(client):
    """Bind the frontend resolver to this planner with one shared artifact."""
    request = json.loads(FRONTEND_ACCEPTANCE_REQUEST.read_text())
    response = client.post("/api/nodes/n1/wiring-plan", json=request)

    assert response.status_code == 200
    plan = response.json()
    assert set(plan["config_devices"]) == {
        "air_1", "ec_1", "soil_1", "water_temp_1",
    }
    assert plan["config_intervals"] == {
        "air_1": 30, "ec_1": 30, "soil_1": 30, "water_temp_1": 30,
    }


def test_preview_takes_the_board_from_the_node_not_the_client(client):
    """A client that could name the board could plan against a board the node
    is not."""
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [visual("soil", SOIL)],
        "board_profile_id": "bp_esp32cam",
    })
    assert response.status_code == 200
    assert response.json()["board"]["board_profile_id"] == "bp_devkit30"


def test_preview_of_an_unknown_node_is_a_404(client):
    response = client.post("/api/nodes/nope/wiring-plan", json={
        "devices": [visual("soil", SOIL)]})
    assert response.status_code == 404


def test_a_structured_conflict_comes_back_as_structured_errors(client):
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [
            {**visual("ph", PH), "match_provenance": {
                "match_method": "exact_reference",
                "reference": {"manufacturer": "DFRobot",
                              "model": "Gravity analog pH V2"}}},
            visual("ec", EC_BUDGET),
        ],
    })
    assert response.status_code == 422
    errors = response.json()["errors"]
    assert [entry["code"] for entry in errors] == ["recipe_compatibility_conflict"]
    assert errors[0]["context"]["reason_code"] == "shared_water_interference"


def test_an_unestablished_board_refuses_before_any_pin_is_chosen(client, db):
    set_board_identity(db, "unknown")
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [visual("soil", SOIL)]})
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "board_identity_required"


def test_an_unplannable_board_refuses(client, db):
    set_board_identity(db, "manual", "bp_esp32cam")
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [visual("soil", SOIL)]})
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "board_not_standard_plannable"


def test_custom_provenance_refuses_over_http(client):
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [{**visual("soil", SOIL),
                     "match_provenance": {"match_method": "custom"}}],
    })
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "custom_hardware_requires_pro"


def test_a_stale_recipe_version_refuses_over_http(client):
    request = visual("soil", SOIL)
    request["recipe_version"] = 99
    response = client.post("/api/nodes/n1/wiring-plan",
                           json={"devices": [request]})
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "recipe_version_mismatch"


def test_resource_exhaustion_refuses_over_http(client):
    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [visual(f"soil{index}", SOIL) for index in range(7)]})
    assert response.status_code == 422
    error = response.json()["errors"][0]
    assert error["code"] == "resource_exhausted"
    assert error["context"]["resource"] == "adc_input"


def test_auto_detection_is_checked_against_the_nodes_own_discovery(client, db):
    db.get_connection().execute(
        "UPDATE nodes SET discovered_hardware_json=? WHERE node_id='n1'",
        (json.dumps({"discovered": {"i2c": [], "onewire": {"ds18b20": []}}}),),
    )
    db.get_connection().commit()

    response = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [detected("air", BME280)]})
    assert response.status_code == 422
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_match_provenance"
    assert error["context"]["reason"] == "auto_detection_not_evidenced"


# ═══════════════════════════════════════════════════════════════
# 2. Planner-driven apply
# ═══════════════════════════════════════════════════════════════


def planner_config(devices, **extra):
    return {"power_policy": "wired", "sbm_enabled": False,
            "wiring_request": {"devices": devices}, **extra}


def test_apply_stores_the_plan_beside_the_revision_it_created(client, db):
    response = client.post("/api/nodes/n1/config", json=planner_config(
        [detected("air", BME280), visual("soil", SOIL),
         visual("water", DS18B20)]))
    assert response.status_code == 201
    body = response.json()
    version = body["desired_version"]

    row = db.get_connection().execute(
        "SELECT payload_json, wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='n1' AND config_version=?", (version,),
    ).fetchone()
    stored_plan = json.loads(row["wiring_plan_json"])
    stored_config = json.loads(row["payload_json"])

    assert stored_plan["config_devices"] == stored_config["devices"]
    assert stored_plan["config_intervals"] == stored_config["intervals"]
    assert body["wiring_plan"]["config_devices"] == stored_config["devices"]


def test_the_config_sent_to_the_node_is_the_planner_output(client, db):
    """The invariant. The hardware config the node receives is the planner's,
    with no independent pin or type reinterpretation anywhere between."""
    preview = client.post("/api/nodes/n1/wiring-plan", json={
        "devices": [detected("air", BME280), visual("soil", SOIL),
                    visual("water", DS18B20)]}).json()

    applied = client.post("/api/nodes/n1/config", json=planner_config(
        [detected("air", BME280), visual("soil", SOIL),
         visual("water", DS18B20)])).json()

    assert applied["desired_config"]["devices"] == preview["config_devices"]
    assert applied["desired_config"]["intervals"] == preview["config_intervals"]


def test_the_hub_recomputes_and_will_not_take_client_supplied_devices(client):
    """Deterministic recomputation is cheap and protects against a stale or
    edited preview. Sending devices alongside a planner request is refused
    rather than ignored — silently discarding one is worse."""
    response = client.post("/api/nodes/n1/config", json={
        "power_policy": "wired",
        "devices": {"ph_1": {"type": "analog_ph", "pin": 36}},
        "intervals": {"ph_1": 30},
        "wiring_request": {"devices": [visual("soil", SOIL)]},
    })
    assert response.status_code == 422
    assert response.json()["detail"]["errors"][0]["code"] == "planner_owns_devices"


def test_no_recipe_provenance_reaches_the_node(client, db):
    client.post("/api/nodes/n1/config", json=planner_config(
        [visual("ec", EC_BUDGET), visual("water", DS18B20)]))

    row = db.get_connection().execute(
        "SELECT payload_json, wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='n1'").fetchone()

    config_text = row["payload_json"]
    for forbidden in ("recipe_id", "recipe_version", "match_method",
                      "match_evidence", "visual_profile", "instance_key"):
        assert forbidden not in config_text

    plan = json.loads(row["wiring_plan_json"])
    assert plan["devices"][0]["recipe_id"] == EC_BUDGET
    assert plan["devices"][0]["match_provenance"]["match_method"] == "visual_match"


def test_a_planner_refusal_creates_no_revision_and_no_command(client, db):
    response = client.post("/api/nodes/n1/config", json=planner_config(
        [{**visual("soil", SOIL),
          "match_provenance": {"match_method": "custom"}}]))
    assert response.status_code == 422

    conn = db.get_connection()
    assert conn.execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM node_commands").fetchone()[0] == 0


def test_the_existing_command_lifecycle_is_unchanged(client, db):
    response = client.post("/api/nodes/n1/config", json=planner_config(
        [visual("soil", SOIL)]))
    body = response.json()

    assert body["sync_status"] == "pending_delivery"
    assert body["command"]["delivery_status"] == "pending"
    command = db.get_connection().execute(
        "SELECT cmd_type, config_version, delivery_status FROM node_commands "
        "WHERE node_id='n1'").fetchone()
    assert command["cmd_type"] == "config"
    assert command["config_version"] == body["desired_version"]
    assert command["delivery_status"] == "pending"


def test_validate_returns_the_plan_without_creating_anything(client, db):
    response = client.post("/api/nodes/n1/config/validate", json=planner_config(
        [visual("soil", SOIL)]))
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["wiring_plan"]["config_devices"] == body["normalized"]["devices"]
    assert db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0] == 0


# ═══════════════════════════════════════════════════════════════
# 3. Retrieval
# ═══════════════════════════════════════════════════════════════


def test_a_node_with_no_applied_config_says_so(client):
    body = client.get("/api/nodes/n1/wiring-plan/current").json()
    assert body["status"] == PLAN_NO_APPLIED_CONFIG
    assert body["wiring_plan"] is None
    assert body["config_version"] is None


def test_the_current_plan_follows_the_applied_revision(client, db):
    version = client.post("/api/nodes/n1/config", json=planner_config(
        [detected("air", BME280), visual("soil", SOIL)])).json()["desired_version"]
    apply_revision(db, version)

    body = client.get("/api/nodes/n1/wiring-plan/current").json()
    assert body["status"] == PLAN_PRESENT
    assert body["config_version"] == version
    assert set(body["wiring_plan"]["config_devices"]) == {"air_1", "soil_1"}


def test_a_legacy_revision_reports_absence_and_is_never_given_a_plan(client, db):
    """What the hub knows about a manually configured node is a pin number
    someone typed, not how the hardware was matched."""
    response = client.post("/api/nodes/n1/config", json={
        "power_policy": "wired",
        "devices": {"ph_1": {"type": "analog_ph", "pin": 34, "rom": None}},
        "intervals": {"ph_1": 30},
    })
    assert response.status_code == 201
    assert response.json()["wiring_plan"] is None
    version = response.json()["desired_version"]
    apply_revision(db, version)

    stored = db.get_connection().execute(
        "SELECT wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='n1' AND config_version=?", (version,)).fetchone()
    assert stored["wiring_plan_json"] is None

    body = client.get("/api/nodes/n1/wiring-plan/current").json()
    assert body["status"] == PLAN_LEGACY_REVISION
    assert body["config_version"] == version
    assert body["wiring_plan"] is None


def test_a_rejected_revision_keeps_its_plan_and_does_not_become_current(client, db):
    first = client.post("/api/nodes/n1/config", json=planner_config(
        [visual("soil", SOIL)])).json()["desired_version"]
    apply_revision(db, first)
    clear_pending_command(db)

    second = client.post("/api/nodes/n1/config", json=planner_config(
        [visual("soil", SOIL), visual("water", DS18B20)])).json()["desired_version"]
    conn = db.get_connection()
    conn.execute(
        "UPDATE node_config_state SET last_rejected_config_version=?, "
        "sync_status='rejected' WHERE node_id='n1'", (second,))
    conn.commit()

    current = client.get("/api/nodes/n1/wiring-plan/current").json()
    assert current["config_version"] == first
    assert set(current["wiring_plan"]["config_devices"]) == {"soil_1"}

    # The rejected revision keeps its own plan, historically.
    rejected = client.get(f"/api/nodes/n1/config/revisions/{second}").json()
    assert set(rejected["wiring_plan"]["config_devices"]) == {
        "soil_1", "water_temp_1"}


def test_history_exposes_each_revisions_own_plan(client, db):
    first = client.post("/api/nodes/n1/config", json=planner_config(
        [visual("soil", SOIL)])).json()["desired_version"]
    apply_revision(db, first)
    clear_pending_command(db)
    second = client.post("/api/nodes/n1/config", json=planner_config(
        [visual("soil", SOIL), visual("water", DS18B20)])).json()["desired_version"]

    listing = client.get("/api/nodes/n1/config/revisions").json()["items"]
    assert {entry["config_version"] for entry in listing} == {first, second}
    assert all(entry["has_wiring_plan"] for entry in listing)

    detail = client.get(f"/api/nodes/n1/config/revisions/{first}").json()
    assert set(detail["wiring_plan"]["config_devices"]) == {"soil_1"}


def test_a_legacy_revision_is_flagged_as_having_no_plan_in_history(client):
    client.post("/api/nodes/n1/config", json={
        "power_policy": "wired",
        "devices": {"ph_1": {"type": "analog_ph", "pin": 34, "rom": None}},
        "intervals": {"ph_1": 30}})
    listing = client.get("/api/nodes/n1/config/revisions").json()["items"]
    assert listing[0]["has_wiring_plan"] is False


# ═══════════════════════════════════════════════════════════════
# 4. Persistence and generations
# ═══════════════════════════════════════════════════════════════


def test_a_stored_plan_survives_a_round_trip_losslessly(client, db):
    posted = client.post("/api/nodes/n1/config", json=planner_config(
        [detected("air", BME280), visual("soil", SOIL),
         visual("water", DS18B20)])).json()
    apply_revision(db, posted["desired_version"])

    read_back = client.get("/api/nodes/n1/wiring-plan/current").json()
    assert read_back["wiring_plan"] == posted["wiring_plan"]


def test_recipe_identity_and_provenance_survive_reopening_the_database(
        client, db, tmp_path):
    version = client.post("/api/nodes/n1/config", json=planner_config(
        [visual("ec", EC_BUDGET)])).json()["desired_version"]
    apply_revision(db, version)

    reopened = SQLiteManager(str(tmp_path / "wiring.db"))
    stored = reopened.get_connection().execute(
        "SELECT wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='n1' AND config_version=?", (version,)).fetchone()
    plan = json.loads(stored["wiring_plan_json"])

    device = plan["devices"][0]
    assert device["recipe_id"] == EC_BUDGET
    assert device["recipe_version"] == 1
    assert device["match_provenance"]["match_method"] == "visual_match"
    assert device["match_provenance"]["match_evidence"]["kind"] == "visual"


def test_a_previous_generations_plan_is_not_the_current_setup(client, db):
    """After a reassociation the old plan is history, not a description of
    what is plugged into the board now."""
    version = client.post("/api/nodes/n1/config", json=planner_config(
        [visual("soil", SOIL)])).json()["desired_version"]
    apply_revision(db, version)
    assert client.get("/api/nodes/n1/wiring-plan/current").json()["wiring_plan"]

    conn = db.get_connection()
    conn.execute(
        """INSERT INTO node_lifecycle_history (generation_id, node_id,
           generation_number, board_profile_id, discovered_at, created_at)
           VALUES ('g-2', 'n1', 2, 'bp_devkit30', ?, ?)""", (CREATED, CREATED))
    conn.execute("UPDATE nodes SET registration_generation='g-2' "
                 "WHERE node_id='n1'")
    conn.commit()

    body = client.get("/api/nodes/n1/wiring-plan/current").json()
    assert body["status"] == PLAN_LEGACY_REVISION
    assert body["wiring_plan"] is None


def test_replanning_the_same_hardware_produces_the_same_stored_plan(client, db):
    devices = [detected("air", BME280), visual("soil", SOIL)]
    first = client.post("/api/nodes/n1/config",
                        json=planner_config(devices)).json()
    apply_revision(db, first["desired_version"])
    clear_pending_command(db)

    again = client.post("/api/nodes/n1/wiring-plan", json={"devices": devices})
    assert again.json()["config_devices"] == first["wiring_plan"]["config_devices"]


# ═══════════════════════════════════════════════════════════════
# 7. Plan freshness — the reviewed plan is the applied plan
# ═══════════════════════════════════════════════════════════════
#
# The user reads a wiring guide on one screen and presses Apply on another,
# and the hub replans in between from live truth: the node's discovery report,
# its board identity, the plan already installed. Those can move. Recomputation
# is therefore not, on its own, a guarantee that the wiring being stored is the
# wiring that was on screen — and a diagram that silently stops describing the
# hardware is the one error a person cannot catch by looking.
#
# The fingerprint closes exactly that gap and nothing else. It is computed by
# the hub over the plan's electrical content, handed to the client with the
# preview, and given back on apply.


def fingerprint_of(client, devices):
    response = client.post("/api/nodes/n1/wiring-plan", json={"devices": devices})
    assert response.status_code == 200
    return response.json()["plan_fingerprint"]


def test_every_served_plan_carries_its_identity(client, db):
    devices = [detected("air", BME280), visual("soil", SOIL)]
    preview = client.post("/api/nodes/n1/wiring-plan",
                          json={"devices": devices}).json()
    assert preview["plan_fingerprint"]

    pushed = client.post("/api/nodes/n1/config", json=planner_config(
        devices, expected_plan_fingerprint=preview["plan_fingerprint"]))
    assert pushed.status_code == 201
    body = pushed.json()
    assert body["wiring_plan"]["plan_fingerprint"] == preview["plan_fingerprint"]

    apply_revision(db, body["desired_version"])
    current = client.get("/api/nodes/n1/wiring-plan/current").json()
    assert current["wiring_plan"]["plan_fingerprint"] == preview["plan_fingerprint"]

    revision = client.get(
        f"/api/nodes/n1/config/revisions/{body['desired_version']}").json()
    assert revision["wiring_plan"]["plan_fingerprint"] == preview["plan_fingerprint"]


def test_the_fingerprint_is_not_written_into_the_stored_document(client, db):
    """It is transport, not content.

    Storing a derived value would put it inside the historical record, and
    every plan written before it existed would be a document missing a field
    its own schema claimed to have.
    """
    devices = [visual("soil", SOIL)]
    version = client.post("/api/nodes/n1/config", json=planner_config(
        devices)).json()["desired_version"]

    stored = db.get_connection().execute(
        "SELECT wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='n1' AND config_version=?", (version,)).fetchone()
    assert "plan_fingerprint" not in json.loads(stored["wiring_plan_json"])


def test_replanning_unchanged_hardware_keeps_the_same_identity(client):
    devices = [detected("air", BME280), visual("soil", SOIL)]
    assert fingerprint_of(client, devices) == fingerprint_of(client, devices)


def test_different_hardware_is_a_different_plan(client):
    assert fingerprint_of(client, [visual("soil", SOIL)]) \
        != fingerprint_of(client, [visual("soil", SOIL), visual("water", DS18B20)])


def test_an_interval_change_is_not_a_wiring_change(client):
    """Intervals move no wire.

    The interval step legitimately runs AFTER the wiring guide, so a
    fingerprint that moved here would send the user back to re-review a diagram
    that had not changed.
    """
    plain = [visual("soil", SOIL)]
    timed = [{**visual("soil", SOIL), "operational_settings": {"interval_seconds": 900}}]
    assert fingerprint_of(client, plain) == fingerprint_of(client, timed)


def test_apply_refuses_when_the_wiring_moved_since_it_was_reviewed(client, db):
    """The load-bearing case.

    The user reviews a plan for one sensor. Before they press Apply the node
    reports a second device on the bus, which the planner preserves differently
    — so the recomputed plan is valid, and is not the one on screen.
    """
    devices = [visual("soil", SOIL)]
    reviewed = fingerprint_of(client, devices)

    # A different plan for the same request: the board identity changed, so the
    # pins resolve against a different header.
    set_board_identity(db, "manual", "bp_firebeetle")

    response = client.post("/api/nodes/n1/config", json=planner_config(
        devices, expected_plan_fingerprint=reviewed))

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["error"] == "wiring_plan_changed"
    # The new plan travels with the refusal so the client can show it rather
    # than fetch it back.
    assert detail["wiring_plan"]["plan_fingerprint"] != reviewed
    assert detail["wiring_plan"]["board"]["board_profile_id"] == "bp_firebeetle"


def test_a_refused_apply_creates_no_revision_and_no_command(client, db):
    """A revision that exists but must not be sent is worse than none: it
    becomes the desired version, and the next honest push looks like a
    duplicate."""
    devices = [visual("soil", SOIL)]
    reviewed = fingerprint_of(client, devices)
    set_board_identity(db, "manual", "bp_firebeetle")

    assert client.post("/api/nodes/n1/config", json=planner_config(
        devices, expected_plan_fingerprint=reviewed)).status_code == 409

    conn = db.get_connection()
    assert conn.execute(
        "SELECT COUNT(*) FROM node_config_revisions WHERE node_id='n1'"
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM node_commands WHERE node_id='n1'"
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT sync_status FROM node_config_state WHERE node_id='n1'"
    ).fetchone()[0] == "unknown"


def test_validate_reports_the_change_before_the_user_presses_apply(client, db):
    devices = [visual("soil", SOIL)]
    reviewed = fingerprint_of(client, devices)
    set_board_identity(db, "manual", "bp_firebeetle")

    response = client.post("/api/nodes/n1/config/validate", json=planner_config(
        devices, expected_plan_fingerprint=reviewed))
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "wiring_plan_changed"


def test_the_matching_plan_applies_normally(client, db):
    """The guard is a guard, not a toll. An unchanged plan is not obstructed."""
    devices = [detected("air", BME280), visual("soil", SOIL)]
    response = client.post("/api/nodes/n1/config", json=planner_config(
        devices, expected_plan_fingerprint=fingerprint_of(client, devices)))
    assert response.status_code == 201


def test_the_stored_plan_is_the_reviewed_plan(client, db):
    """§64: what the user reviewed and what was persisted are compared
    directly, on their electrical content."""
    devices = [detected("air", BME280), visual("soil", SOIL),
               visual("water", DS18B20)]
    reviewed = client.post("/api/nodes/n1/wiring-plan",
                           json={"devices": devices}).json()

    version = client.post("/api/nodes/n1/config", json=planner_config(
        devices, expected_plan_fingerprint=reviewed["plan_fingerprint"],
    )).json()["desired_version"]
    apply_revision(db, version)

    persisted = client.get("/api/nodes/n1/wiring-plan/current").json()["wiring_plan"]
    for field in ("board", "devices", "shared_buses", "shared_nets",
                  "config_devices"):
        assert persisted[field] == reviewed[field], field
    assert persisted["plan_fingerprint"] == reviewed["plan_fingerprint"]


def test_an_omitted_fingerprint_leaves_the_legacy_behaviour(client, db):
    """The field is additive. A client that does not send it gets the previous
    contract — which is why the onboarding client always sends it, asserted on
    the frontend side."""
    devices = [visual("soil", SOIL)]
    set_board_identity(db, "manual", "bp_firebeetle")
    assert client.post("/api/nodes/n1/config",
                       json=planner_config(devices)).status_code == 201
