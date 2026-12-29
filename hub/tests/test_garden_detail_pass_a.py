import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException

from nodegarden.alerts.api import (
    CreateRuleRequest,
    PatchRuleRequest,
    RuleImpactPreviewRequest,
    create_rule,
    delete_rule,
    list_rules,
    patch_rule,
    preview_rule_impact,
    router as alerts_router,
)
from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.api.gardens import (
    CreateGardenRequest,
    CreateSystemRequest,
    PatchGardenRequest,
    PatchSystemRequest,
    create_garden,
    create_system,
    delete_garden,
    delete_system,
    patch_garden,
    patch_system,
    router as gardens_router,
)
from nodegarden.api.nodes import PatchNodeRequest, patch_node
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.ws.channels import validate_channel
from test_journal_api import ASGITestClient


NOW = "2026-08-04T12:00:00Z"


class RecordingWebSockets:
    def __init__(self, db=None):
        self.calls = []
        self.db = db
        self.snapshots = []
        self.fail = False

    def broadcast_sync(self, channel, event, payload):
        if self.fail:
            raise RuntimeError("websocket unavailable")
        self.calls.append((channel, event, payload))
        if self.db is not None:
            conn = self.db.get_connection()
            self.snapshots.append({
                "event": event,
                "system_exists": conn.execute(
                    "SELECT COUNT(*) FROM systems"
                ).fetchone()[0],
                "rule_exists": conn.execute(
                    "SELECT COUNT(*) FROM alert_rules"
                ).fetchone()[0],
            })


class ExplodingInflux:
    def query(self, *_args, **_kwargs):
        raise AssertionError("System delete touched Influx")


def request_with(ws):
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(ws_manager=ws))
    )


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def add_garden(db, garden_id, name="Garden", order=0):
    db.get_connection().execute(
        "INSERT INTO gardens VALUES (?, ?, NULL, ?, ?, ?)",
        (garden_id, name, order, NOW, NOW),
    )


def add_system(db, system_id, garden_id, name="System"):
    db.get_connection().execute(
        "INSERT INTO systems VALUES (?, ?, ?, ?, ?)",
        (system_id, garden_id, name, NOW, NOW),
    )


def add_node(
    db,
    node_id,
    garden_id,
    *,
    system_id=None,
    provisioning_state="provisioned",
):
    db.get_connection().execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, system_id, provisioning_state,
            discovered_at, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            node_id,
            node_id,
            garden_id,
            system_id,
            provisioning_state,
            NOW,
            NOW,
            NOW,
        ),
    )


def add_config(db, node_id, applied, *, desired=None, invalid=False):
    conn = db.get_connection()
    payload = "{invalid-json" if invalid else json.dumps(applied)
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
        (node_id, payload, NOW),
    )
    desired_version = 1
    sync_status = "in_sync"
    if desired is not None:
        desired_version = 2
        sync_status = "pending_delivery"
        conn.execute(
            "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES "
            "(?, 2, ?, 'user_edit', ?)",
            (node_id, json.dumps(desired), NOW),
        )
    conn.execute(
        """
        INSERT INTO node_config_state (
            node_id, desired_config_version, last_applied_config_version,
            sync_status, confirmation_source, created_at, updated_at
        ) VALUES (?, ?, 1, ?, 'cmd_ack', ?, ?)
        """,
        (node_id, desired_version, sync_status, NOW, NOW),
    )


def config(devices):
    return {
        "power_policy": "wired",
        "devices": devices,
        "intervals": {device_id: 60 for device_id in devices},
        "camera": None,
    }


def add_rule(
    db,
    rule_id,
    scope_type,
    scope_id,
    *,
    enabled=True,
    measurement_id="ec_1",
):
    db.get_connection().execute(
        """
        INSERT INTO alert_rules (
            alert_rule_id, name, measurement_id, severity, operator,
            threshold_value, scope_type, scope_id, enabled, notify,
            created_at, updated_at
        ) VALUES (?, ?, ?, 'warning', 'gt', 10, ?, ?, ?, 1, ?, ?)
        """,
        (
            rule_id,
            rule_id,
            measurement_id,
            scope_type,
            scope_id,
            1 if enabled else 0,
            NOW,
            NOW,
        ),
    )


def add_alert_event(db, event_id, rule_id, node_id):
    db.get_connection().execute(
        """
        INSERT INTO alert_events (
            alert_event_id, alert_rule_id, node_id, measurement_id,
            alert_type, severity, title, trigger_value,
            threshold_context_json, lifecycle_status, triggered_at,
            last_triggered_at, created_at
        ) VALUES (?, ?, ?, 'ec_1', 'threshold_breach', 'warning',
                  'EC high', 12, ?, 'open', ?, ?, ?)
        """,
        (
            event_id,
            rule_id,
            node_id,
            json.dumps({"operator": "gt", "threshold_value": 10}),
            NOW,
            NOW,
            NOW,
        ),
    )


def test_impact_preview_uses_applied_config_for_all_scopes_without_influx(
    db,
    monkeypatch,
):
    add_garden(db, "g1")
    add_garden(db, "g_empty", "Empty", 1)
    add_system(db, "s1", "g1")
    add_node(db, "matched", "g1", system_id="s1")
    add_node(db, "known_miss", "g1", system_id="s1")
    add_node(db, "empty_applied", "g1", system_id="s1")
    add_node(db, "missing", "g1", system_id="s1")
    add_node(db, "invalid", "g1")
    add_node(
        db,
        "onboarding",
        "g1",
        system_id="s1",
        provisioning_state="onboarding",
    )
    add_node(
        db,
        "discovered",
        "g1",
        system_id="s1",
        provisioning_state="discovered",
    )
    add_config(
        db,
        "matched",
        config({"ec_1": {"type": "analog_ec"}}),
        desired=config({"desired_only_1": {"type": "analog_ec"}}),
    )
    add_config(db, "known_miss", config({"ec_2": {"type": "analog_ec"}}))
    add_config(db, "empty_applied", {})
    add_config(db, "invalid", {}, invalid=True)

    monkeypatch.setattr(
        "nodegarden.liveness.inventory.query_latest_sensor_readings",
        lambda *_args, **_kwargs: pytest.fail("Preview touched Influx"),
    )

    global_result = preview_rule_impact(
        RuleImpactPreviewRequest(
            scope_type="global", scope_id=None, measurement_id="ec_1"
        ),
        db,
    )
    garden_result = preview_rule_impact(
        RuleImpactPreviewRequest(
            scope_type="garden", scope_id="g1", measurement_id="ec_1"
        ),
        db,
    )
    system_result = preview_rule_impact(
        RuleImpactPreviewRequest(
            scope_type="system", scope_id="s1", measurement_id="ec_1"
        ),
        db,
    )
    node_result = preview_rule_impact(
        RuleImpactPreviewRequest(
            scope_type="node", scope_id="matched", measurement_id="ec_1"
        ),
        db,
    )

    assert global_result == {
        "total_provisioned_nodes": 5,
        "matched_node_count": 1,
        "unknown_config_node_count": 2,
    }
    assert garden_result == global_result
    assert system_result == {
        "total_provisioned_nodes": 4,
        "matched_node_count": 1,
        "unknown_config_node_count": 1,
    }
    assert node_result == {
        "total_provisioned_nodes": 1,
        "matched_node_count": 1,
        "unknown_config_node_count": 0,
    }
    assert preview_rule_impact(
        RuleImpactPreviewRequest(
            scope_type="node",
            scope_id="empty_applied",
            measurement_id="ec_1",
        ),
        db,
    ) == {
        "total_provisioned_nodes": 1,
        "matched_node_count": 0,
        "unknown_config_node_count": 0,
    }

    assert preview_rule_impact(
        RuleImpactPreviewRequest(
            scope_type="garden", scope_id="g_empty", measurement_id="ec_1"
        ),
        db,
    ) == {
        "total_provisioned_nodes": 0,
        "matched_node_count": 0,
        "unknown_config_node_count": 0,
    }


def test_impact_preview_exact_multi_output_and_desired_only_semantics(db):
    add_garden(db, "g1")
    add_node(db, "n1", "g1")
    add_config(
        db,
        "n1",
        config({"air_2": {"type": "bme280"}}),
        desired=config({"ec_1": {"type": "analog_ec"}}),
    )

    def preview(measurement_id):
        return preview_rule_impact(
            RuleImpactPreviewRequest(
                scope_type="node",
                scope_id="n1",
                measurement_id=measurement_id,
            ),
            db,
        )["matched_node_count"]

    assert preview("air_temp_2") == 1
    assert preview("humidity_2") == 1
    assert preview("pressure_2") == 1
    assert preview("air_temp_1") == 0
    assert preview("ec_1") == 0


@pytest.mark.parametrize(
    "body",
    [
        {"scope_type": "global", "scope_id": "g1", "measurement_id": "ec_1"},
        {"scope_type": "garden", "scope_id": None, "measurement_id": "ec_1"},
        {"scope_type": "node", "scope_id": "missing", "measurement_id": "ec_1"},
    ],
)
def test_impact_preview_rejects_invalid_scope_combinations(db, body):
    add_garden(db, "g1")
    with pytest.raises(HTTPException) as exc:
        preview_rule_impact(RuleImpactPreviewRequest(**body), db)
    assert exc.value.status_code == 422


def test_impact_preview_request_validates_measurement_id():
    for measurement_id in ("", "   ", "x" * 101):
        with pytest.raises(ValueError):
            RuleImpactPreviewRequest(
                scope_type="global",
                scope_id=None,
                measurement_id=measurement_id,
            )


def test_system_delete_removes_only_direct_rules_and_preserves_history(db):
    add_garden(db, "g1")
    add_system(db, "s1", "g1")
    add_system(db, "s_other", "g1", "Other")
    add_node(db, "n1", "g1", system_id="s1")
    add_node(db, "n2", "g1", system_id="s1")
    for rule in (
        ("r_active", "system", "s1", True),
        ("r_disabled", "system", "s1", False),
        ("r_other", "system", "s_other", True),
        ("r_global", "global", None, True),
        ("r_garden", "garden", "g1", True),
        ("r_node", "node", "n1", True),
    ):
        add_rule(db, *rule[:3], enabled=rule[3])
    add_alert_event(db, "e_active", "r_active", "n1")
    add_alert_event(db, "e_disabled", "r_disabled", "n2")

    preflight = list_rules(
        scope_type="system",
        scope_id="s1",
        measurement_id=None,
        enabled=None,
        db=db,
    )
    assert {item["alert_rule_id"] for item in preflight["items"]} == {
        "r_active",
        "r_disabled",
    }

    ws = RecordingWebSockets(db)
    request = request_with(ws)
    request.app.state.influxdb = ExplodingInflux()
    assert delete_system("g1", "s1", request, db) is None

    conn = db.get_connection()
    assert conn.execute(
        "SELECT 1 FROM systems WHERE system_id = 's1'"
    ).fetchone() is None
    assert {
        row["alert_rule_id"]
        for row in conn.execute(
            "SELECT alert_rule_id FROM alert_rules ORDER BY alert_rule_id"
        ).fetchall()
    } == {"r_global", "r_garden", "r_node", "r_other"}
    assert [
        (row["node_id"], row["garden_id"], row["system_id"])
        for row in conn.execute(
            "SELECT node_id, garden_id, system_id FROM nodes ORDER BY node_id"
        ).fetchall()
    ] == [("n1", "g1", None), ("n2", "g1", None)]
    events = conn.execute(
        "SELECT alert_event_id, alert_rule_id, lifecycle_status, closure_reason "
        "FROM alert_events ORDER BY alert_event_id"
    ).fetchall()
    assert [tuple(row) for row in events] == [
        ("e_active", None, "resolved", "rule_deleted"),
        ("e_disabled", None, "resolved", "rule_deleted"),
    ]
    assert [event for _, event, _ in ws.calls] == [
        "alert_resolved",
        "alert_resolved",
        "alert_rule_removed",
        "alert_rule_removed",
        "node_updated",
        "node_updated",
        "system_removed",
    ]
    assert all(snapshot["system_exists"] == 1 for snapshot in ws.snapshots)
    assert all(snapshot["rule_exists"] == 4 for snapshot in ws.snapshots)
    resolved = conn.execute(
        "SELECT lifecycle_status, resolution_source, closure_reason FROM alert_events "
        "WHERE alert_event_id = 'e_active'"
    ).fetchone()
    assert tuple(resolved) == ("resolved", "auto", "rule_deleted")


def test_system_delete_without_rules_and_404_behavior(db):
    add_garden(db, "g1")
    add_garden(db, "g2", "Other", 1)
    add_system(db, "s1", "g1")
    ws = RecordingWebSockets()

    assert delete_system("g1", "s1", request_with(ws), db) is None
    assert ws.calls == [
        (
            "gardens",
            "system_removed",
            {"garden_id": "g1", "system_id": "s1"},
        )
    ]
    for garden_id in ("g1", "g2"):
        with pytest.raises(HTTPException) as exc:
            delete_system(garden_id, "s1", request_with(ws), db)
        assert exc.value.status_code == 404
    assert len(ws.calls) == 1


@pytest.mark.parametrize("denied_table", ["alert_rules", "systems"])
def test_system_delete_sql_failure_rolls_back_everything(db, denied_table):
    add_garden(db, "g1")
    add_system(db, "s1", "g1")
    add_node(db, "n1", "g1", system_id="s1")
    add_rule(db, "r1", "system", "s1")
    add_alert_event(db, "e1", "r1", "n1")
    ws = RecordingWebSockets()
    conn = db.get_connection()

    def deny_delete(action, arg1, _arg2, _db_name, _trigger):
        if action == sqlite3.SQLITE_DELETE and arg1 == denied_table:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    conn.set_authorizer(deny_delete)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            delete_system("g1", "s1", request_with(ws), db)
    finally:
        conn.set_authorizer(None)

    assert conn.execute(
        "SELECT 1 FROM systems WHERE system_id = 's1'"
    ).fetchone() is not None
    assert conn.execute(
        "SELECT 1 FROM alert_rules WHERE alert_rule_id = 'r1'"
    ).fetchone() is not None
    assert conn.execute(
        "SELECT system_id FROM nodes WHERE node_id = 'n1'"
    ).fetchone()[0] == "s1"
    event = conn.execute(
        "SELECT alert_rule_id, lifecycle_status FROM alert_events "
        "WHERE alert_event_id = 'e1'"
    ).fetchone()
    assert tuple(event) == ("r1", "open")
    assert ws.calls == []


def test_garden_system_and_rule_crud_emit_committed_events(db):
    ws = RecordingWebSockets(db)
    request = request_with(ws)

    garden = create_garden(CreateGardenRequest(name="North"), request, db)
    garden_id = garden["garden_id"]
    patch_garden(
        garden_id,
        PatchGardenRequest(name="North House", description="Main"),
        request,
        db,
    )
    patch_garden(
        garden_id,
        PatchGardenRequest(name="North House"),
        request,
        db,
    )
    system = create_system(
        garden_id, CreateSystemRequest(name="Climate"), request, db
    )
    system_id = system["system_id"]
    patch_system(
        garden_id,
        system_id,
        PatchSystemRequest(name="Air"),
        request,
        db,
    )
    patch_system(
        garden_id,
        system_id,
        PatchSystemRequest(name="Air"),
        request,
        db,
    )

    rule = create_rule(
        CreateRuleRequest(
            name="EC high",
            measurement_id="ec_1",
            operator="gt",
            threshold_value=10,
            scope_type="system",
            scope_id=system_id,
        ),
        request,
        db,
    )
    patch_rule(
        rule["alert_rule_id"],
        PatchRuleRequest(enabled=False),
        request,
        db,
    )
    delete_rule(rule["alert_rule_id"], request, db)
    delete_system(garden_id, system_id, request, db)
    delete_garden(garden_id, request, db)

    assert ws.calls == [
        ("gardens", "garden_created", {"garden_id": garden_id}),
        (
            "gardens",
            "garden_updated",
            {
                "garden_id": garden_id,
                "updated_fields": ["name", "description"],
            },
        ),
        (
            "gardens",
            "system_created",
            {"garden_id": garden_id, "system_id": system_id},
        ),
        (
            "gardens",
            "system_updated",
            {
                "garden_id": garden_id,
                "system_id": system_id,
                "updated_fields": ["name"],
            },
        ),
        (
            "alerts",
            "alert_rule_created",
            {
                "alert_rule_id": rule["alert_rule_id"],
                "scope_type": "system",
                "scope_id": system_id,
            },
        ),
        (
            "alerts",
            "alert_rule_updated",
            {
                "alert_rule_id": rule["alert_rule_id"],
                "scope_type": "system",
                "scope_id": system_id,
            },
        ),
        (
            "alerts",
            "alert_rule_removed",
            {
                "alert_rule_id": rule["alert_rule_id"],
                "scope_type": "system",
                "scope_id": system_id,
            },
        ),
        (
            "gardens",
            "system_removed",
            {"garden_id": garden_id, "system_id": system_id},
        ),
        ("gardens", "garden_removed", {"garden_id": garden_id}),
    ]
    assert [snapshot["rule_exists"] for snapshot in ws.snapshots[4:7]] == [
        1,
        1,
        0,
    ]


def test_global_rule_event_keeps_nullable_scope_id(db):
    ws = RecordingWebSockets()
    rule = create_rule(
        CreateRuleRequest(
            name="Global EC",
            measurement_id="ec_1",
            operator="gt",
            threshold_value=10,
            scope_type="global",
            scope_id=None,
        ),
        request_with(ws),
        db,
    )
    assert ws.calls[0][2] == {
        "alert_rule_id": rule["alert_rule_id"],
        "scope_type": "global",
        "scope_id": None,
    }


def test_rule_and_topology_errors_emit_nothing(db):
    add_garden(db, "g1")
    add_system(db, "s1", "g1")
    ws = RecordingWebSockets()
    request = request_with(ws)

    with pytest.raises(HTTPException):
        create_system("missing", CreateSystemRequest(name="Nope"), request, db)
    with pytest.raises(HTTPException):
        create_rule(
            CreateRuleRequest(
                name="Bad scope",
                measurement_id="ec_1",
                operator="gt",
                threshold_value=10,
                scope_type="system",
                scope_id="missing",
            ),
            request,
            db,
        )
    with pytest.raises(HTTPException):
        patch_rule(
            "missing",
            PatchRuleRequest(enabled=False),
            request,
            db,
        )
    with pytest.raises(HTTPException):
        delete_rule("missing", request, db)

    assert ws.calls == []


def test_node_patch_emits_final_metadata_and_assignment_changes(db):
    add_garden(db, "g1")
    add_garden(db, "g2", "Other", 1)
    add_system(db, "s1", "g1")
    add_system(db, "s2", "g1", "Other System")
    add_system(db, "s3", "g2", "Target System")
    add_node(db, "n1", "g1", system_id="s1")
    ws = RecordingWebSockets(db)
    request = request_with(ws)

    patch_node("n1", PatchNodeRequest(name="Renamed"), request, db)
    patch_node("n1", PatchNodeRequest(system_id="s2"), request, db)
    patch_node("n1", PatchNodeRequest(garden_id="g2"), request, db)
    patch_node("n1", PatchNodeRequest(system_id="s3"), request, db)
    patch_node("n1", PatchNodeRequest(system_id=None), request, db)
    before_noop = len(ws.calls)
    patch_node("n1", PatchNodeRequest(name="Renamed"), request, db)

    assert len(ws.calls) == before_noop
    assert [payload["updated_fields"] for _, _, payload in ws.calls] == [
        ["name"],
        ["system_id"],
        ["garden_id", "system_id"],
        ["system_id"],
        ["system_id"],
    ]
    assert all(channel == "nodes" for channel, _, _ in ws.calls)
    assert all(event == "node_updated" for _, event, _ in ws.calls)
    assert ws.calls[-1][2]["garden_id"] == "g2"
    assert ws.calls[-1][2]["garden_name"] == "Other"
    assert ws.calls[-1][2]["system_id"] is None
    assert ws.calls[-1][2]["system_name"] is None


def test_node_patch_validation_errors_emit_nothing(db):
    add_garden(db, "g1")
    add_node(db, "n1", "g1")
    ws = RecordingWebSockets()
    request = request_with(ws)

    for node_id, body in (
        ("missing", PatchNodeRequest(name="Nope")),
        ("n1", PatchNodeRequest(garden_id="missing")),
        ("n1", PatchNodeRequest(system_id="missing")),
    ):
        with pytest.raises(HTTPException) as exc:
            patch_node(node_id, body, request, db)
        assert exc.value.status_code in {404, 422}
    assert ws.calls == []


def test_websocket_failure_after_commit_does_not_fail_mutation(db, caplog):
    ws = RecordingWebSockets()
    ws.fail = True
    caplog.set_level("ERROR", logger="nodegarden.ws.events")
    result = create_garden(
        CreateGardenRequest(name="Durable"), request_with(ws), db
    )
    assert db.get_connection().execute(
        "SELECT 1 FROM gardens WHERE garden_id = ?",
        (result["garden_id"],),
    ).fetchone() is not None
    assert "Failed to emit garden_created" in caplog.text


def test_persisted_rule_scope_is_immutable(db):
    add_garden(db, "g1")
    add_garden(db, "g2", "Other", 1)
    add_rule(db, "r1", "garden", "g1")
    ws = RecordingWebSockets()

    for patch in (
        PatchRuleRequest(scope_type="global", scope_id=None),
        PatchRuleRequest(scope_id="g2"),
        PatchRuleRequest(name="Still here", scope_id="g2"),
    ):
        with pytest.raises(HTTPException) as exc:
            patch_rule("r1", patch, request_with(ws), db)
        assert exc.value.status_code == 422

    unchanged = db.get_connection().execute(
        "SELECT name, scope_type, scope_id FROM alert_rules "
        "WHERE alert_rule_id = 'r1'"
    ).fetchone()
    assert tuple(unchanged) == ("r1", "garden", "g1")
    assert ws.calls == []

    updated = patch_rule(
        "r1", PatchRuleRequest(name="Still here"), request_with(ws), db
    )
    assert updated["name"] == "Still here"
    assert updated["scope_type"] == "garden"
    assert updated["scope_id"] == "g1"
    assert ws.calls[-1][1] == "alert_rule_updated"


def test_gardens_is_a_valid_exact_match_websocket_channel():
    assert validate_channel("gardens") is True
    assert validate_channel("gardens:anything") is False


def test_public_preview_and_system_delete_http_contract(db):
    add_garden(db, "g1")
    add_system(db, "s1", "g1")
    add_node(db, "n1", "g1", system_id="s1")
    add_config(db, "n1", config({"ec_1": {"type": "analog_ec"}}))
    add_rule(db, "r1", "system", "s1")
    add_alert_event(db, "e1", "r1", "n1")
    app = FastAPI()
    app.state.db = db
    ws = RecordingWebSockets()
    app.state.ws_manager = ws
    app.include_router(gardens_router)
    app.include_router(alerts_router)

    operation = app.openapi()["paths"][
        "/api/alerts/rules/impact-preview"
    ]["post"]
    assert operation["requestBody"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/RuleImpactPreviewRequest"}
    assert operation["responses"]["200"]["content"][
        "application/json"
    ]["schema"] == {
        "$ref": "#/components/schemas/RuleImpactPreviewResponse"
    }
    scope_schema = app.openapi()["components"]["schemas"][
        "RuleImpactPreviewRequest"
    ]["properties"]["scope_type"]
    assert scope_schema["enum"] == ["global", "garden", "system", "node"]

    with ASGITestClient(app) as client:
        preview = client.request(
            "POST",
            "/api/alerts/rules/impact-preview",
            json={
                "scope_type": "system",
                "scope_id": "s1",
                "measurement_id": "ec_1",
            },
        )
        invalid = client.request(
            "POST",
            "/api/alerts/rules/impact-preview",
            json={
                "scope_type": "global",
                "scope_id": None,
                "measurement_id": " ",
            },
        )
        invalid_scope = client.request(
            "POST",
            "/api/alerts/rules/impact-preview",
            json={
                "scope_type": "measurement",
                "scope_id": "n1",
                "measurement_id": "ec_1",
            },
        )
        deleted = client.request(
            "DELETE", "/api/gardens/g1/systems/s1"
        )
        repeated = client.request(
            "DELETE", "/api/gardens/g1/systems/s1"
        )
        ws.fail = True
        durable = client.request(
            "POST", "/api/gardens", json={"name": "Durable over HTTP"}
        )

    assert preview.status_code == 200
    assert preview.json() == {
        "total_provisioned_nodes": 1,
        "matched_node_count": 1,
        "unknown_config_node_count": 0,
    }
    assert invalid.status_code == 422
    assert invalid_scope.status_code == 422
    assert deleted.status_code == 204
    assert deleted.text == ""
    assert repeated.status_code == 404
    assert db.get_connection().execute(
        "SELECT system_id FROM nodes WHERE node_id = 'n1'"
    ).fetchone()[0] is None
    assert db.get_connection().execute(
        "SELECT 1 FROM alert_rules WHERE alert_rule_id = 'r1'"
    ).fetchone() is None
    event = db.get_connection().execute(
        "SELECT alert_rule_id, lifecycle_status, closure_reason FROM alert_events "
        "WHERE alert_event_id = 'e1'"
    ).fetchone()
    assert tuple(event) == (None, "resolved", "rule_deleted")
    assert durable.status_code == 201
    durable_id = durable.json()["garden_id"]
    assert db.get_connection().execute(
        "SELECT 1 FROM gardens WHERE garden_id = ?", (durable_id,)
    ).fetchone() is not None
