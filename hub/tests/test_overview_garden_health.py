import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException

import nodegarden.api.garden_health as garden_health_api
from nodegarden.alerts.api import PatchRuleRequest, patch_rule
from nodegarden.api.garden_health import (
    compute_garden_health,
    get_garden_health,
    router as garden_health_router,
)
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from test_journal_api import ASGITestClient


NOW = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)
CREATED = "2026-08-01T00:00:00Z"

# A soil sensor whose dry/wet range has been set. Health scopes need a
# SEMANTICALLY assessable measurement; an unscaled analog device only
# proves the hardware reads, which is covered by its own test below.
SCALED_SOIL = {
    "type": "analog_soil",
    "pin": 34,
    "params": {"v_min": 200, "v_max": 2300, "out_min": 100,
               "out_max": 0, "unit": "%"},
}


def iso(value=NOW):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def add_garden(db, garden_id, name, *, order=0, created=CREATED):
    db.get_connection().execute(
        "INSERT INTO gardens VALUES (?, ?, NULL, ?, ?, ?)",
        (garden_id, name, order, created, created),
    )


def add_system(db, system_id, garden_id, name, *, created=CREATED):
    db.get_connection().execute(
        """INSERT INTO systems (
               system_id, garden_id, name, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?)""",
        (system_id, garden_id, name, created, created),
    )


def add_node(
    db,
    node_id,
    garden_id,
    *,
    system_id=None,
    status="online",
    last_seen=iso(),
    provisioning_state="provisioned",
):
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO nodes (
               node_id, name, garden_id, system_id, provisioning_state,
               discovered_at, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            node_id,
            node_id,
            garden_id,
            system_id,
            provisioning_state,
            CREATED,
            CREATED,
            CREATED,
        ),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (
               node_id, last_seen_at, connectivity_status, offline_since,
               runtime_mode, created_at, updated_at
           ) VALUES (?, ?, ?, ?, 'continuous', ?, ?)""",
        (
            node_id,
            last_seen,
            status,
            CREATED if status == "offline" else None,
            CREATED,
            CREATED,
        ),
    )


def add_config(db, node_id, devices, intervals=None):
    config = {
        "power_policy": "wired",
        "devices": devices,
        "intervals": intervals if intervals is not None else {
            device_id: 60 for device_id in devices
        },
        "camera": None,
    }
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
        (node_id, json.dumps(config), CREATED),
    )
    conn.execute(
        """INSERT INTO node_config_state (
               node_id, desired_config_version, last_applied_config_version,
               sync_status, confirmation_source, created_at, updated_at
           ) VALUES (?, 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
        (node_id, CREATED, CREATED),
    )


def add_invalid_config(db, node_id, payload="{invalid-json"):
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
        (node_id, payload, CREATED),
    )
    conn.execute(
        """INSERT INTO node_config_state (
               node_id, desired_config_version, last_applied_config_version,
               sync_status, confirmation_source, created_at, updated_at
           ) VALUES (?, 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
        (node_id, CREATED, CREATED),
    )


def add_alert(db, node_id, measurement_id, severity, *, event_id=None):
    event_id = event_id or f"ae_{node_id}_{measurement_id}_{severity}"
    db.get_connection().execute(
        """INSERT INTO alert_events (
               alert_event_id, node_id, measurement_id, alert_type,
               severity, title, lifecycle_status, triggered_at,
               last_triggered_at, created_at
           ) VALUES (?, ?, ?, 'threshold', ?, ?, 'open', ?, ?, ?)""",
        (
            event_id,
            node_id,
            measurement_id,
            severity,
            f"{measurement_id} {severity}",
            CREATED,
            CREATED,
            CREATED,
        ),
    )


def inventory(node_id, measurement_id, state, *, reported=True):
    return {
        "node_id": node_id,
        "device_id": measurement_id,
        "measurement_id": measurement_id,
        "state": state,
        "has_reported": reported,
        "last_reported_at": iso() if reported else None,
        "threshold_seconds": 240.0,
    }


def coverage(node_id, *, revision_present=True, config_loaded=True):
    return {
        "node_id": node_id,
        "applied_revision_present": revision_present,
        "applied_config_loaded": config_loaded,
    }


def garden(response, garden_id):
    return next(item for item in response["gardens"] if item["garden_id"] == garden_id)


@pytest.mark.parametrize(
    ("severity", "expected_status"),
    [
        (None, "green"),
        ("info", "green"),
        ("warning", "yellow"),
        ("error", "yellow"),
        ("critical", "red"),
    ],
)
def test_legacy_combined_status_keeps_the_frozen_alert_mapping(
    tmp_path, severity, expected_status
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "System")
    add_node(db, "n1", "g1", system_id="s1")
    if severity is not None:
        add_alert(db, "n1", "soil_1", severity)

    response = compute_garden_health(
        db.get_connection(), [inventory("n1", "soil_1", "ok")]
    )
    garden_scope = response["gardens"][0]
    system_scope = garden_scope["systems"][0]
    node = system_scope["nodes"][0]

    assert response["status"] == expected_status
    assert garden_scope["status"] == expected_status
    assert system_scope["status"] == expected_status
    assert node["status"] == expected_status
    assert node["open_alert_counts"] == {
        "critical": int(severity == "critical"),
        "error": int(severity == "error"),
        "warning": int(severity == "warning"),
        "info": int(severity == "info"),
    }
    assert len(node["reasons"]) == int(severity is not None)
    assert response["health"]["status"] == expected_status


@pytest.mark.parametrize(
    ("severity", "expected_status"),
    [("warning", "yellow"), ("error", "yellow"), ("critical", "red")],
)
def test_health_uses_only_expected_ok_alerts_and_preserves_legacy(
    tmp_path, severity, expected_status
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "System")
    add_node(db, "n1", "g1", system_id="s1")
    for measurement_id, alert_severity in (
        ("fresh_1", severity),
        ("stale_1", "critical"),
        ("failed_1", "critical"),
        ("unknown_1", "critical"),
        ("removed_1", "critical"),
    ):
        add_alert(db, "n1", measurement_id, alert_severity)

    items = [
        inventory("n1", "fresh_1", "ok"),
        inventory("n1", "stale_1", "stale"),
        inventory("n1", "failed_1", "failed"),
        inventory("n1", "unknown_1", "unknown"),
    ]
    response = compute_garden_health(db.get_connection(), items)

    assert response["status"] == "red"
    assert response["gardens"][0]["status"] == "red"
    assert response["gardens"][0]["systems"][0]["status"] == "red"
    assert response["gardens"][0]["systems"][0]["nodes"][0]["status"] == "red"
    assert response["health"]["status"] == expected_status
    assert response["health"]["primary_reason"]["measurement_id"] == "fresh_1"
    assert response["health"]["primary_reason"]["state"] == "ok"
    assert response["health"]["alert_counts"] == {
        "critical": 1 if severity == "critical" else 0,
        "warning_or_error": 0 if severity == "critical" else 1,
    }
    assert response["completeness"]["has_assessable_measurements"] is True
    assert response["completeness"]["assessable_measurement_count"] == 1
    assert db.get_connection().execute(
        "SELECT COUNT(*) FROM alert_events WHERE lifecycle_status = 'open'"
    ).fetchone()[0] == 5


def test_health_counts_status_and_reason_share_filtered_findings(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "System")
    add_node(db, "n1", "g1", system_id="s1")
    for measurement_id, severity in (
        ("critical_ok", "critical"),
        ("warning_ok", "warning"),
        ("error_ok", "error"),
        ("info_ok", "info"),
        ("critical_stale", "critical"),
        ("warning_failed", "warning"),
        ("error_unknown", "error"),
        ("critical_removed", "critical"),
    ):
        add_alert(db, "n1", measurement_id, severity)

    response = compute_garden_health(db.get_connection(), [
        inventory("n1", "critical_ok", "ok"),
        inventory("n1", "warning_ok", "ok"),
        inventory("n1", "error_ok", "ok"),
        inventory("n1", "info_ok", "ok"),
        inventory("n1", "critical_stale", "stale"),
        inventory("n1", "warning_failed", "failed"),
        inventory("n1", "error_unknown", "unknown"),
    ])

    for health in (
        response["health"],
        response["gardens"][0]["health"],
        response["gardens"][0]["systems"][0]["health"],
    ):
        assert health["status"] == "red"
        assert health["primary_reason"]["measurement_id"] == "critical_ok"
        assert health["alert_counts"] == {
            "critical": 1,
            "warning_or_error": 2,
        }


def test_garden_and_system_last_contact_use_provisioned_hub_receive_times(
    tmp_path, monkeypatch
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_garden(db, "g_never", "Never Contacted", order=1)
    add_system(db, "s_live", "g1", "Live")
    add_system(db, "s_never", "g1", "Never")
    add_node(
        db, "n_old", "g1", system_id="s_live",
        last_seen="2026-08-01T10:00:00Z",
    )
    add_node(
        db, "n_new", "g1", system_id="s_live",
        last_seen="2026-08-01T11:00:00Z",
    )
    add_node(db, "n_system_never", "g1", system_id="s_never", last_seen=None)
    add_node(
        db, "n_unassigned", "g1", last_seen="2026-08-01T12:00:00Z"
    )
    add_node(
        db,
        "n_discovered",
        "g1",
        system_id="s_live",
        last_seen="2026-08-01T13:00:00Z",
        provisioning_state="discovered",
    )
    add_node(
        db,
        "n_onboarding",
        "g1",
        system_id="s_live",
        last_seen="2026-08-01T13:30:00Z",
        provisioning_state="onboarding",
    )
    add_node(db, "n_garden_never", "g_never", last_seen=None)
    monkeypatch.setattr(
        garden_health_api, "_now_iso", lambda: "2026-08-01T14:00:00Z"
    )

    response = compute_garden_health(db.get_connection())
    populated = garden(response, "g1")
    never = garden(response, "g_never")
    systems = {system["system_id"]: system for system in populated["systems"]}

    assert response["generated_at"] == "2026-08-01T14:00:00Z"
    assert populated["last_contact_at"] == "2026-08-01T12:00:00Z"
    assert systems["s_live"]["last_contact_at"] == "2026-08-01T11:00:00Z"
    assert systems["s_never"]["last_contact_at"] is None
    assert never["last_contact_at"] is None
    assert response["generated_at"] != populated["last_contact_at"]


def test_no_assessable_measurements_distinguishes_readings_unavailable(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", status="online")
    add_alert(db, "n1", "soil_1", "critical")

    response = compute_garden_health(
        db.get_connection(), [inventory("n1", "soil_1", "stale")]
    )
    completeness = response["completeness"]

    assert response["health"] == {
        "status": None,
        "primary_reason": None,
        "alert_counts": {"critical": 0, "warning_or_error": 0},
    }
    assert completeness["has_assessable_measurements"] is False
    assert completeness["connectivity_counts"]["online"] == 1
    assert completeness["primary_reason"]["type"] == "measurement_stale"
    assert completeness["primary_reason"]["connectivity_status"] is None


def test_assessable_measurement_without_actionable_alert_is_green(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", status="online")
    add_alert(db, "n1", "soil_1", "info")

    response = compute_garden_health(
        db.get_connection(), [inventory("n1", "soil_1", "ok")]
    )

    assert response["status"] == "green"
    assert response["health"] == {
        "status": "green",
        "primary_reason": None,
        "alert_counts": {"critical": 0, "warning_or_error": 0},
    }
    assert response["completeness"]["is_complete"] is True
    assert response["completeness"]["has_assessable_measurements"] is True
    assert response["completeness"]["measurement_state_counts"] == {
        "ok": 1, "stale": 0, "failed": 0, "unknown": 0,
    }


def test_rule_disable_removes_current_health_finding_without_affecting_completeness(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", status="online")
    conn = db.get_connection()
    conn.execute(
        """
        INSERT INTO alert_rules (
            alert_rule_id, name, measurement_id, severity, operator,
            threshold_value, scope_type, enabled, notify, created_at, updated_at
        ) VALUES ('r1', 'Soil high', 'soil_1', 'critical', 'gt', 10,
                  'global', 1, 1, ?, ?)
        """,
        (CREATED, CREATED),
    )
    conn.execute(
        """
        INSERT INTO alert_events (
            alert_event_id, alert_rule_id, node_id, measurement_id,
            alert_type, severity, title, lifecycle_status, triggered_at,
            last_triggered_at, created_at
        ) VALUES ('ae1', 'r1', 'n1', 'soil_1', 'threshold', 'critical',
                  'Soil high', 'open', ?, ?, ?)
        """,
        (CREATED, CREATED, CREATED),
    )
    reading_inventory = [inventory("n1", "soil_1", "ok")]
    before = compute_garden_health(conn, reading_inventory)

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(ws_manager=None))
    )
    patch_rule("r1", PatchRuleRequest(enabled=False), request, db)
    after = compute_garden_health(conn, reading_inventory)

    assert before["health"]["status"] == "red"
    assert after["health"] == {
        "status": "green",
        "primary_reason": None,
        "alert_counts": {"critical": 0, "warning_or_error": 0},
    }
    assert after["completeness"] == before["completeness"]
    closed = conn.execute(
        "SELECT lifecycle_status, closure_reason FROM alert_events WHERE alert_event_id='ae1'"
    ).fetchone()
    assert tuple(closed) == ("resolved", "rule_disabled")


@pytest.mark.parametrize("initial_state", ["failed", "stale"])
def test_open_alert_becomes_health_relevant_again_when_measurement_returns_to_ok(
    tmp_path, initial_state
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", status="online")
    add_alert(db, "n1", "soil_1", "critical")

    unavailable = compute_garden_health(
        db.get_connection(), [inventory("n1", "soil_1", initial_state)]
    )
    recovered = compute_garden_health(
        db.get_connection(), [inventory("n1", "soil_1", "ok")]
    )

    assert unavailable["health"]["status"] is None
    assert recovered["health"]["status"] == "red"
    assert recovered["health"]["primary_reason"]["measurement_id"] == "soil_1"
    assert recovered["completeness"]["has_assessable_measurements"] is True
    assert db.get_connection().execute(
        "SELECT lifecycle_status FROM alert_events"
    ).fetchone()[0] == "open"


def test_online_node_with_unknown_only_measurement_is_unassessable(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", status="online")

    response = compute_garden_health(
        db.get_connection(), [inventory("n1", "soil_1", "unknown")]
    )

    assert response["health"]["status"] is None
    assert response["completeness"]["has_assessable_measurements"] is False
    assert response["completeness"]["is_complete"] is False
    assert response["completeness"]["primary_reason"]["type"] == (
        "measurement_unknown"
    )


@pytest.mark.parametrize("connectivity", ["stale", "offline", "unknown"])
def test_connectivity_does_not_colour_assessable_health(tmp_path, connectivity):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", status=connectivity)

    response = compute_garden_health(
        db.get_connection(), [inventory("n1", "soil_1", "ok")]
    )

    assert response["health"] == {
        "status": "green",
        "primary_reason": None,
        "alert_counts": {"critical": 0, "warning_or_error": 0},
    }
    legacy_node = response["gardens"][0]["unassigned_nodes"][0]
    assert response["status"] == "yellow"
    assert legacy_node["status"] == "yellow"
    assert legacy_node["reasons"] == [{
        "type": "connectivity",
        "connectivity_status": connectivity,
        "message": f"Node is {connectivity}",
    }]
    assert response["completeness"]["has_assessable_measurements"] is True
    assert response["completeness"]["is_complete"] is False


@pytest.mark.parametrize(
    ("item", "reason_type"),
    [
        (inventory("n1", "soil_1", "stale", reported=False),
         "measurement_never_reported"),
        (inventory("n1", "soil_1", "failed", reported=False),
         "measurement_failed"),
    ],
)
def test_online_node_with_missing_or_only_failed_measurement_is_incomplete(
    tmp_path, item, reason_type
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", status="online")

    response = compute_garden_health(db.get_connection(), [item])
    completeness = response["completeness"]

    assert response["health"]["status"] is None
    assert completeness["is_complete"] is False
    assert completeness["has_assessable_measurements"] is False
    assert completeness["connectivity_counts"]["online"] == 1
    assert completeness["primary_reason"]["type"] == reason_type


def test_whole_garden_no_contact_is_a_distinct_higher_priority_finding(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Greenhouse")
    add_node(db, "n1", "g1", status="offline")

    response = compute_garden_health(
        db.get_connection(), [inventory("n1", "soil_1", "stale")]
    )
    completeness = response["completeness"]

    assert response["health"]["status"] is None
    assert completeness["has_assessable_measurements"] is False
    assert completeness["connectivity_counts"]["offline"] == 1
    assert completeness["primary_reason"]["type"] == "garden_no_contact"
    assert completeness["primary_reason"]["garden_id"] == "g1"
    assert completeness["primary_reason"]["node_id"] == "n1"


def test_garden_no_contact_source_is_unique_across_provisioned_nodes_only(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n_source", "g1", status="offline")
    add_node(
        db,
        "n_onboarding",
        "g1",
        status="offline",
        provisioning_state="onboarding",
    )

    response = compute_garden_health(
        db.get_connection(), [inventory("n_source", "soil_1", "stale")]
    )
    reason = garden(response, "g1")["completeness"]["primary_reason"]

    assert reason["type"] == "garden_no_contact"
    assert reason["node_id"] == "n_source"
    assert reason["node_name"] == "n_source"
    assert reason["system_id"] is None


def test_garden_no_contact_multiple_provisioned_nodes_has_no_source(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", status="offline")
    add_node(db, "n2", "g1", status="offline")

    response = compute_garden_health(db.get_connection(), [
        inventory("n1", "soil_1", "stale"),
        inventory("n2", "soil_2", "stale"),
    ])
    reason = garden(response, "g1")["completeness"]["primary_reason"]

    assert reason["type"] == "garden_no_contact"
    assert reason["node_id"] is None
    assert reason["node_name"] is None


def test_garden_no_contact_unique_assigned_node_keeps_system_scope_null(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Climate")
    add_node(db, "n1", "g1", system_id="s1", status="offline")

    response = compute_garden_health(
        db.get_connection(), [inventory("n1", "air_1", "stale")]
    )
    reason = garden(response, "g1")["completeness"]["primary_reason"]

    assert reason["type"] == "garden_no_contact"
    assert reason["node_id"] == "n1"
    assert reason["system_id"] is None
    assert reason["system_name"] is None


def test_system_no_contact_source_is_unique_across_provisioned_nodes_only(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Climate")
    add_node(db, "n_source", "g1", system_id="s1", status="offline")
    add_node(
        db,
        "n_discovered",
        "g1",
        system_id="s1",
        status="offline",
        provisioning_state="discovered",
    )

    response = compute_garden_health(
        db.get_connection(), [inventory("n_source", "air_1", "stale")]
    )
    system = garden(response, "g1")["systems"][0]
    reason = system["completeness"]["primary_reason"]

    assert reason["type"] == "system_no_contact"
    assert reason["system_id"] == "s1"
    assert reason["node_id"] == "n_source"


def test_system_no_contact_multiple_provisioned_nodes_has_no_source(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Climate")
    add_node(db, "n1", "g1", system_id="s1", status="offline")
    add_node(db, "n2", "g1", system_id="s1", status="offline")

    response = compute_garden_health(db.get_connection(), [
        inventory("n1", "air_1", "stale"),
        inventory("n2", "air_2", "stale"),
    ])
    reason = garden(response, "g1")["systems"][0]["completeness"][
        "primary_reason"
    ]

    assert reason["type"] == "system_no_contact"
    assert reason["node_id"] is None


def test_multiple_silent_systems_are_grouped_before_lower_priority_gaps(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    for system_id, name in (
        ("s_climate", "Climate"),
        ("s_irrigation", "Irrigation"),
        ("s_lighting", "Lighting"),
        ("s_live", "Ventilation"),
    ):
        add_system(db, system_id, "g1", name)
    for node_id, system_id in (
        ("n_climate", "s_climate"),
        ("n_irrigation", "s_irrigation"),
        ("n_lighting", "s_lighting"),
    ):
        add_node(db, node_id, "g1", system_id=system_id, status="offline")
    add_node(db, "n_live", "g1", system_id="s_live", status="online")

    items = [
        inventory("n_climate", "air_1", "stale"),
        inventory("n_irrigation", "water_1", "stale"),
        inventory("n_lighting", "light_1", "stale"),
        inventory("n_live", "fan_1", "failed"),
    ]
    response = compute_garden_health(db.get_connection(), items)
    reason = response["completeness"]["primary_reason"]

    assert reason["type"] == "system_no_contact"
    assert reason["system_id"] == "s_climate"
    assert reason["message"] == (
        "Climate system and 2 more systems aren't checking in."
    )
    assert reason["node_id"] is None


def test_partial_silent_system_uses_offline_node_reason(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "System")
    add_node(db, "n_off", "g1", system_id="s1", status="offline")
    add_node(db, "n_on", "g1", system_id="s1", status="online")

    response = compute_garden_health(db.get_connection(), [
        inventory("n_off", "soil_1", "stale"),
        inventory("n_on", "light_1", "ok"),
    ])

    assert response["completeness"]["primary_reason"]["type"] == "offline_node"
    assert response["completeness"]["primary_reason"]["node_id"] == "n_off"


def test_completeness_tie_breaks_by_garden_then_system_node_measurement(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g_later", "Later", order=1, created="2026-01-01T00:00:00Z")
    add_garden(db, "g_first", "First", order=0, created="2026-02-01T00:00:00Z")
    add_system(db, "s_z", "g_first", "Zulu")
    add_system(db, "s_a", "g_first", "Alpha")
    add_node(db, "n_z", "g_first", system_id="s_z")
    add_node(db, "n_b", "g_first", system_id="s_a")
    add_node(db, "n_a", "g_first", system_id="s_a")
    add_node(db, "n_other", "g_later")

    response = compute_garden_health(db.get_connection(), [
        inventory("n_z", "a_1", "failed"),
        inventory("n_b", "a_1", "failed"),
        inventory("n_a", "z_1", "failed"),
        inventory("n_a", "a_1", "failed"),
        inventory("n_other", "a_1", "failed"),
    ])
    reason = response["completeness"]["primary_reason"]

    assert reason["garden_id"] == "g_first"
    assert reason["system_id"] == "s_a"
    assert reason["node_id"] == "n_a"
    assert reason["measurement_id"] == "a_1"


def test_completeness_uses_garden_created_at_after_equal_display_order(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g_new", "New", order=0, created="2026-02-01T00:00:00Z")
    add_garden(db, "g_old", "Old", order=0, created="2026-01-01T00:00:00Z")
    add_node(db, "n_new", "g_new")
    add_node(db, "n_old", "g_old")

    response = compute_garden_health(db.get_connection(), [
        inventory("n_new", "soil_1", "failed"),
        inventory("n_old", "soil_1", "failed"),
    ])

    assert response["completeness"]["primary_reason"]["garden_id"] == "g_old"


def test_garden_array_is_sorted_by_display_order_then_created_at(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g_later", "Later", order=1, created="2026-01-01T00:00:00Z")
    add_garden(db, "g_new", "New", order=0, created="2026-02-01T00:00:00Z")
    add_garden(db, "g_old", "Old", order=0, created="2026-01-01T00:00:00Z")

    response = compute_garden_health(db.get_connection())

    assert [item["garden_id"] for item in response["gardens"]] == [
        "g_old", "g_new", "g_later",
    ]


def test_unassigned_nodes_count_and_empty_structures_are_not_assessable(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden", order=0)
    add_garden(db, "g_empty", "Empty", order=1)
    add_system(db, "s_empty", "g_empty", "Empty System")
    add_node(db, "n_unassigned", "g1", status="offline")

    response = compute_garden_health(
        db.get_connection(), [inventory("n_unassigned", "soil_1", "stale")]
    )
    populated = garden(response, "g1")
    empty = garden(response, "g_empty")

    assert len(populated["unassigned_nodes"]) == 1
    assert response["status"] == "yellow"
    assert populated["status"] == "yellow"
    assert populated["unassigned_nodes"][0]["status"] == "yellow"
    assert populated["completeness"]["connectivity_counts"]["offline"] == 1
    assert empty["status"] == "green"
    assert empty["health"]["status"] is None
    assert empty["completeness"]["is_complete"] is False
    assert empty["completeness"]["primary_reason"]["type"] == "unknown"
    assert empty["systems"][0]["health"]["status"] is None
    assert empty["systems"][0]["completeness"]["is_complete"] is False


class FakeInflux:
    def __init__(self, node_id="n1"):
        self.node_id = node_id

    @staticmethod
    def measurement_ref(name):
        return f'"nodegarden"."rp_raw"."{name}"'

    def query(self, _query):
        current = datetime.now(timezone.utc)
        return {
            "results": [{
                "series": [{
                    "tags": {
                        "node_id": self.node_id,
                        "measurement_id": "soil_1",
                        "unit": "%",
                    },
                    "columns": ["time", "value", "raw", "uncalibrated"],
                    "values": [[iso(current), 42, None, False]],
                }],
            }],
        }


class UnavailableInflux(FakeInflux):
    def query(self, _query):
        return None


def test_single_system_node_without_applied_revision_is_unknown_at_all_scopes(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Climate")
    add_node(db, "n_missing", "g1", system_id="s1", status="online")

    response = get_garden_health(
        db=db,
        influxdb=FakeInflux("n_missing"),
        calibration_sessions=None,
    )
    scopes = [
        response["completeness"],
        response["gardens"][0]["completeness"],
        response["gardens"][0]["systems"][0]["completeness"],
    ]

    for completeness in scopes:
        assert completeness["is_complete"] is False
        assert completeness["has_assessable_measurements"] is False
        assert completeness["unknown_node_coverage_count"] == 1
        assert completeness["primary_reason"]["type"] == "unknown"
        assert completeness["primary_reason"]["state"] == "unknown"
        assert completeness["primary_reason"]["node_id"] == "n_missing"
        assert completeness["primary_reason"]["measurement_id"] is None
        assert completeness["primary_reason"]["message"] == (
            "NodeGarden can't determine the expected readings for n_missing."
        )
        assert completeness["primary_reason"]["garden_id"] == "g1"
        assert completeness["primary_reason"]["system_id"] == "s1"
    assert response["health"]["status"] is None
    assert response["status"] == "green"


def test_mixed_scope_keeps_unassigned_node_without_applied_revision_incomplete(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Irrigation")
    add_node(db, "n1", "g1", system_id="s1", status="online")
    add_config(db, "n1", {"soil_1": SCALED_SOIL})
    add_node(db, "n_missing", "g1", status="online")

    response = get_garden_health(
        db=db,
        influxdb=FakeInflux("n1"),
        calibration_sessions=None,
    )
    completeness = response["completeness"]
    garden_scope = response["gardens"][0]

    assert completeness["expected_measurement_count"] == 1
    assert completeness["connectivity_counts"]["online"] == 2
    assert completeness["unknown_node_coverage_count"] == 1
    assert completeness["has_assessable_measurements"] is True
    assert completeness["is_complete"] is False
    assert completeness["primary_reason"]["type"] == "unknown"
    assert completeness["primary_reason"]["state"] == "unknown"
    assert completeness["primary_reason"]["node_id"] == "n_missing"
    assert completeness["primary_reason"]["measurement_id"] is None
    assert garden_scope["completeness"]["is_complete"] is False
    assert garden_scope["completeness"]["unknown_node_coverage_count"] == 1
    assert garden_scope["systems"][0]["completeness"]["is_complete"] is True
    assert garden_scope["systems"][0]["completeness"][
        "unknown_node_coverage_count"
    ] == 0
    assert garden_scope["unassigned_nodes"][0]["node_id"] == "n_missing"
    assert response["health"] == {
        "status": "green",
        "primary_reason": None,
        "alert_counts": {"critical": 0, "warning_or_error": 0},
    }
    assert response["status"] == "green"


def test_invalid_applied_payload_is_unknown_in_system_garden_and_global_scopes(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Climate")
    add_node(db, "n1", "g1", system_id="s1", status="online")
    add_config(db, "n1", {"soil_1": SCALED_SOIL})
    add_node(db, "n_invalid", "g1", system_id="s1", status="online")
    add_invalid_config(db, "n_invalid")

    response = get_garden_health(
        db=db,
        influxdb=FakeInflux("n1"),
        calibration_sessions=None,
    )
    scopes = [
        response["completeness"],
        response["gardens"][0]["completeness"],
        response["gardens"][0]["systems"][0]["completeness"],
    ]

    for completeness in scopes:
        assert completeness["is_complete"] is False
        assert completeness["unknown_node_coverage_count"] == 1
        assert completeness["primary_reason"]["type"] == "unknown"
        assert completeness["primary_reason"]["state"] == "unknown"
        assert completeness["primary_reason"]["node_id"] == "n_invalid"
        assert completeness["primary_reason"]["measurement_id"] is None
    assert response["health"] == {
        "status": "green",
        "primary_reason": None,
        "alert_counts": {"critical": 0, "warning_or_error": 0},
    }
    assert response["status"] == "green"


@pytest.mark.parametrize("state", ["stale", "failed", "unknown"])
def test_valid_applied_config_measurement_states_do_not_count_as_unknown_coverage(
    tmp_path, state
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Climate")
    add_node(db, "n1", "g1", system_id="s1", status="online")

    response = compute_garden_health(
        db.get_connection(),
        [inventory("n1", "air_1", state, reported=state != "stale")],
        [coverage("n1")],
    )

    for completeness in (
        response["completeness"],
        response["gardens"][0]["completeness"],
        response["gardens"][0]["systems"][0]["completeness"],
    ):
        assert completeness["unknown_node_coverage_count"] == 0


def test_mixed_never_reported_and_missing_applied_keeps_priority_and_coverage(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Climate")
    add_node(db, "n_waiting", "g1", system_id="s1", status="online")
    add_node(db, "n_missing", "g1", system_id="s1", status="online")

    response = compute_garden_health(
        db.get_connection(),
        [inventory("n_waiting", "air_1", "stale", reported=False)],
        [
            coverage("n_waiting"),
            coverage(
                "n_missing", revision_present=False, config_loaded=False
            ),
            coverage(
                "n_missing", revision_present=False, config_loaded=False
            ),
        ],
    )

    for completeness in (
        response["completeness"],
        response["gardens"][0]["completeness"],
        response["gardens"][0]["systems"][0]["completeness"],
    ):
        assert completeness["expected_measurement_count"] == 1
        assert completeness["never_reported_count"] == 1
        assert completeness["unknown_node_coverage_count"] == 1
        assert completeness["primary_reason"]["type"] == (
            "measurement_never_reported"
        )
        assert completeness["primary_reason"]["node_id"] == "n_waiting"
        assert completeness["is_complete"] is False
    assert response["health"]["status"] is None
    assert response["status"] == "green"


def test_non_provisioned_nodes_never_count_as_unknown_inventory_coverage(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_system(db, "s1", "g1", "Climate")
    add_node(
        db, "n_discovered", "g1", system_id="s1",
        provisioning_state="discovered",
    )
    add_node(
        db, "n_onboarding", "g1", system_id="s1",
        provisioning_state="onboarding",
    )

    response = compute_garden_health(
        db.get_connection(),
        [],
        [
            coverage(
                "n_discovered", revision_present=False, config_loaded=False
            ),
            coverage(
                "n_onboarding", revision_present=False, config_loaded=False
            ),
        ],
    )

    assert response["completeness"]["unknown_node_coverage_count"] == 0
    assert response["gardens"][0]["completeness"][
        "unknown_node_coverage_count"
    ] == 0
    assert response["gardens"][0]["systems"][0]["completeness"][
        "unknown_node_coverage_count"
    ] == 0
    assert response["gardens"][0]["systems"][0]["nodes"] == []
    assert response["gardens"][0]["unassigned_nodes"] == []


def test_endpoint_builder_adds_axes_without_changing_legacy_shape(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden", order=3, created="2026-01-01T00:00:00Z")
    add_system(db, "s1", "g1", "System")
    add_node(db, "n1", "g1", system_id="s1")
    add_config(db, "n1", {"soil_1": SCALED_SOIL})
    add_alert(db, "n1", "soil_1", "warning")

    response = get_garden_health(
        db=db,
        influxdb=FakeInflux(),
        calibration_sessions=None,
    )

    assert response["status"] == "yellow"
    assert response["gardens"][0]["status"] == "yellow"
    assert response["gardens"][0]["systems"][0]["status"] == "yellow"
    assert response["health"]["status"] == "yellow"
    assert response["health"]["alert_counts"] == {
        "critical": 0,
        "warning_or_error": 1,
    }
    assert response["completeness"]["is_complete"] is True
    assert response["completeness"]["primary_reason"] is None
    assert response["gardens"][0]["display_order"] == 3
    assert response["gardens"][0]["created_at"] == "2026-01-01T00:00:00Z"
    assert response["gardens"][0]["last_contact_at"] == iso()
    assert response["gardens"][0]["systems"][0]["last_contact_at"] == iso()
    assert {
        "garden_id", "name", "status", "systems", "unassigned_nodes"
    }.issubset(response["gardens"][0])
    assert set(response["health"]["primary_reason"]) == {
        "type", "message", "garden_id", "garden_name", "system_id",
        "system_name", "node_id", "node_name", "measurement_id", "state",
        "connectivity_status", "severity",
    }


def test_endpoint_does_not_invent_axes_when_telemetry_is_unavailable(tmp_path):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1")
    add_config(db, "n1", {"soil_1": SCALED_SOIL})

    with pytest.raises(HTTPException) as caught:
        get_garden_health(
            db=db,
            influxdb=UnavailableInflux(),
            calibration_sessions=None,
        )

    assert caught.value.status_code == 503
    assert caught.value.detail["error"] == "telemetry_unavailable"


def test_http_garden_health_contract_uses_dependencies_and_serializes_nulls(
    tmp_path,
):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Garden")
    add_node(db, "n_missing", "g1", status="online")

    app = FastAPI()
    app.state.db = db
    app.state.influxdb = FakeInflux("n_missing")
    app.state.calibration_sessions = None
    app.include_router(garden_health_router)

    with ASGITestClient(app) as client:
        response = client.get("/api/garden-health")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "green"
    assert body["health"] == {
        "status": None,
        "primary_reason": None,
        "alert_counts": {"critical": 0, "warning_or_error": 0},
    }
    assert body["completeness"]["is_complete"] is False
    assert body["completeness"]["unknown_node_coverage_count"] == 1
    assert body["gardens"][0]["last_contact_at"] == iso()
    reason = body["completeness"]["primary_reason"]
    assert reason["type"] == "unknown"
    assert reason["state"] == "unknown"
    assert reason["measurement_id"] is None
    assert reason["system_id"] is None
    assert reason["system_name"] is None
    assert reason["connectivity_status"] is None
    assert reason["severity"] is None
