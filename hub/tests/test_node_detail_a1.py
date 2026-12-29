import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI

from nodegarden.api.nodes import (
    get_measurement_inventory,
    get_node,
    get_node_assessment,
    router as nodes_router,
)
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.node_detail.applied_revision import AppliedRevisionIdentity
from nodegarden.node_detail.schemas import NodeSnapshot
from nodegarden.node_detail.service import (
    build_measurement_inventory,
    build_node_assessment,
    build_node_snapshot,
    project_public_discovered_hardware,
)
from nodegarden.onboarding.config_validator import (
    derive_measurement_metadata,
    validate,
)
from test_journal_api import ASGITestClient


NOW = datetime(2026, 8, 9, 12, 0, tzinfo=timezone.utc)
NOW_ISO = "2026-08-09T12:00:00Z"
CREATED = "2026-08-01T00:00:00Z"


class FakeInflux:
    def __init__(self, readings=(), *, unavailable=False):
        self.readings = list(readings)
        self.unavailable = unavailable

    @staticmethod
    def measurement_ref(name):
        return f'"nodegarden"."rp_raw"."{name}"'

    def query(self, _query):
        if self.unavailable:
            return None
        series = []
        for reading in self.readings:
            series.append({
                "tags": {
                    "node_id": reading.get("node_id", "n1"),
                    "measurement_id": reading["measurement_id"],
                    "unit": reading.get("unit", "wrong-source-unit"),
                },
                "columns": [
                    "time", "value", "raw", "uncalibrated", "runtime_mode"
                ],
                "values": [[
                    reading.get("time", NOW_ISO),
                    reading.get("value", 1),
                    reading.get("raw"),
                    reading.get("uncalibrated", False),
                    reading.get("runtime_mode"),
                ]],
            })
        return {"results": [{"series": series}]}


class Sessions:
    def __init__(self, session=None):
        self.session = session

    def get(self, node_id):
        return self.session if self.session and self.session.node_id == node_id else None


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    manager.get_connection().execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (CREATED, CREATED),
    )
    return manager


def config(devices, *, camera=None, power_policy="wired", intervals=None):
    return {
        "power_policy": power_policy,
        "devices": devices,
        "intervals": intervals if intervals is not None else {
            device_id: 60 for device_id in devices
        },
        "camera": camera,
    }


def add_node(
    db,
    node_id="n1",
    *,
    applied_config=None,
    config_state="absent",
    connectivity="online",
    runtime_mode="continuous",
    power_policy="wired",
    discovered_hardware=None,
):
    conn = db.get_connection()
    raw_hardware = (
        json.dumps(discovered_hardware)
        if discovered_hardware is not None
        else None
    )
    conn.execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, provisioning_state,
            has_camera, has_microsd, discovered_hardware_json,
            discovered_at, provisioned_at, created_at, updated_at
        ) VALUES (?, ?, 'g1', 'provisioned', 0, 0, ?, ?, ?, ?, ?)
        """,
        (node_id, node_id, raw_hardware, CREATED, CREATED, CREATED, CREATED),
    )
    offline_since = NOW_ISO if connectivity == "offline" else None
    conn.execute(
        """
        INSERT INTO node_runtime_state (
            node_id, last_seen_at, connectivity_status, offline_since,
            power_policy, runtime_mode, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            node_id, NOW_ISO, connectivity, offline_since, power_policy,
            runtime_mode, CREATED, CREATED,
        ),
    )
    if config_state == "unknown":
        conn.execute(
            "INSERT INTO node_config_state "
            "(node_id, sync_status, created_at, updated_at) "
            "VALUES (?, 'unknown', ?, ?)",
            (node_id, CREATED, CREATED),
        )
    elif applied_config is not None:
        conn.execute(
            "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 12, ?, 'onboarding', ?)",
            (node_id, json.dumps(applied_config), CREATED),
        )
        conn.execute(
            """
            INSERT INTO node_config_state (
                node_id, desired_config_version, last_applied_config_version,
                sync_status, confirmation_source, created_at, updated_at
            ) VALUES (?, 12, 12, 'in_sync', 'cmd_ack', ?, ?)
            """,
            (node_id, CREATED, CREATED),
        )


def add_error(db, measurement_id, *, occurred_at=NOW_ISO, code="read_failed"):
    db.get_connection().execute(
        """
        INSERT INTO node_events (
            event_id, node_id, category, severity, event_code, message,
            details_json, occurred_at, created_at
        ) VALUES (?, 'n1', 'sensor', 'warning', ?, ?, ?, ?, ?)
        """,
        (
            f"evt_{measurement_id}_{occurred_at}", code,
            f"Sensor read failed: {measurement_id} ({code})",
            json.dumps({"measurement_id": measurement_id, "error": code}),
            occurred_at, occurred_at,
        ),
    )


def assessment(db, readings=(), sessions=None):
    return build_node_assessment(
        db.get_connection(), FakeInflux(readings), sessions or Sessions(), "n1",
        generated_at=NOW,
    )


def inventory(db, readings=(), sessions=None):
    return build_measurement_inventory(
        db.get_connection(), FakeInflux(readings), sessions or Sessions(), "n1",
        generated_at=NOW,
    ).response


def test_snapshot_model_openapi_null_honesty_and_hardware_allowlist(db):
    add_node(db, discovered_hardware=None, config_state="unknown", runtime_mode=None)
    snapshot = build_node_snapshot(db.get_connection(), "n1")
    assert snapshot.has_camera is None
    assert snapshot.has_microsd is None
    assert snapshot.discovered_hardware is None
    assert snapshot.runtime_mode is None
    assert snapshot.runtime_mode_observed_at is None
    assert snapshot.ip_observed_at is None
    assert snapshot.config.applied_revision_status == "unknown"
    assert set(NodeSnapshot.model_json_schema()["required"]) == set(
        NodeSnapshot.model_fields
    )

    app = FastAPI()
    app.include_router(nodes_router)
    schema = app.openapi()
    operation = schema["paths"]["/api/nodes/{node_id}"]["get"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/NodeSnapshot"
    }


def test_public_discovered_hardware_is_bounded_and_discards_unknown_keys():
    long_value = "x" * 129
    raw = json.dumps({
        "password": "secret",
        "discovered": {
            "i2c": ["bme280", long_value] + [f"dev-{i}" for i in range(70)],
            "onewire": {"ds18b20": ["28-abc"], "future": ["hidden"]},
            "debug": {"mqtt_password": "secret"},
        },
    })
    projected = project_public_discovered_hardware(raw)
    assert projected.schema_version == 1
    assert projected.i2c[0] == "bme280"
    assert long_value not in projected.i2c
    assert len(projected.i2c) == 64
    assert projected.onewire.ds18b20 == ["28-abc"]
    assert set(projected.model_dump()) == {"schema_version", "i2c", "onewire"}
    assert project_public_discovered_hardware("{bad-json") is None
    assert project_public_discovered_hardware(None) is None


def test_applied_revision_identity_known_absent_unknown():
    assert AppliedRevisionIdentity.from_config_state(
        {"last_applied_config_version": 12, "sync_status": "in_sync"}
    ) == AppliedRevisionIdentity("known", 12)
    assert AppliedRevisionIdentity.from_config_state(None) == AppliedRevisionIdentity(
        "absent", None
    )
    assert AppliedRevisionIdentity.from_config_state(
        {"last_applied_config_version": None, "sync_status": "unknown"}
    ) == AppliedRevisionIdentity("unknown", None)


def test_snapshot_applied_identity_known_absent_unknown(db):
    add_node(db, "known", applied_config=config({"ph_1": {"type": "analog_ph"}}))
    add_node(db, "absent", config_state="absent")
    add_node(db, "unknown", config_state="unknown")
    db.get_connection().execute(
        "INSERT INTO node_config_state "
        "(node_id, sync_status, created_at, updated_at) "
        "VALUES ('absent', 'pending_delivery', ?, ?)",
        (CREATED, CREATED),
    )

    known = build_node_snapshot(db.get_connection(), "known")
    absent = build_node_snapshot(db.get_connection(), "absent")
    unknown = build_node_snapshot(db.get_connection(), "unknown")
    assert (known.config.applied_revision_status, known.config.applied_version) == (
        "known", 12
    )
    assert (absent.config.applied_revision_status, absent.config.applied_version) == (
        "absent", None
    )
    assert (unknown.config.applied_revision_status, unknown.config.applied_version) == (
        "unknown", None
    )


def test_metadata_registry_single_multi_dynamic_bh1750_and_pir_consistency():
    assert derive_measurement_metadata("ph_1", "analog_ph")[0] == {
        "measurement_id": "ph_1", "display_name": "pH", "unit": "pH",
        "semantic_type": "acidity", "relative_order": 0,
    }
    bme = derive_measurement_metadata("air_2", "bme280")
    assert [item["measurement_id"] for item in bme] == [
        "air_temp_2", "humidity_2", "pressure_2"
    ]
    assert [item["relative_order"] for item in bme] == [0, 1, 2]
    assert [item["measurement_id"] for item in derive_measurement_metadata(
        "air_3", "bmp280"
    )] == ["air_temp_3", "pressure_3"]
    assert derive_measurement_metadata("lux_1", "bh1750")[0]["unit"] == "lux"
    assert derive_measurement_metadata(
        "analog_1", "generic_analog", {"unit": "ppm"}
    )[0]["unit"] == "ppm"
    errors = validate(config(
        {"pir_1": {"type": "pir", "pin": 13}}, intervals={"pir_1": 60}
    ))
    assert any(error["code"] == "unknown_type" for error in errors)


def test_inventory_normal_never_stale_unknown_and_stable_order(db):
    add_node(db, applied_config=config({
        "z_soil": {
            "type": "analog_soil",
            "params": {"unit": "%", "v_min": 0, "v_max": 1, "out_min": 0, "out_max": 100},
        },
        "air_2": {"type": "bme280"},
        "water_1": {"type": "ds18b20"},
    }, intervals={"z_soil": 60, "air_2": 60}))
    fresh = {"measurement_id": "air_temp_2", "value": 23.4}
    stale = {
        "measurement_id": "humidity_2",
        "time": (NOW - timedelta(seconds=241)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    first = inventory(db, [fresh, stale])
    second = inventory(db, [fresh])
    assert [item.measurement_id for item in first.items] == [
        "air_temp_2", "humidity_2", "pressure_2", "water_1", "z_soil"
    ]
    assert [item.order for item in first.items] == list(range(5))
    assert [item.measurement_id for item in second.items] == [
        item.measurement_id for item in first.items
    ]
    by_id = {item.measurement_id: item for item in first.items}
    assert by_id["air_temp_2"].state == "ok"
    assert by_id["humidity_2"].state == "stale"
    assert by_id["pressure_2"].has_reported is False
    assert by_id["water_1"].state == "unknown"
    assert by_id["z_soil"].unit == "%"


def test_inventory_error_is_cleared_by_newer_success(db):
    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    add_error(db, "ph_1", occurred_at="2026-08-09T11:00:00Z")
    result = inventory(db, [{"measurement_id": "ph_1", "time": NOW_ISO}])
    assert result.items[0].state == "ok"
    assert result.items[0].error is None


def test_inventory_latest_uses_newest_point_across_unit_tag_series(db):
    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    newest = {"measurement_id": "ph_1", "time": NOW_ISO, "value": 7.1}
    older = {
        "measurement_id": "ph_1",
        "time": "2026-08-09T11:00:00Z",
        "value": 6.8,
    }
    result = inventory(db, [newest, older])
    assert result.items[0].latest.value == 7.1
    assert result.items[0].latest.timestamp == NOW


def test_inventory_known_identity_payload_unavailable_retains_version(db):
    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    db.get_connection().execute(
        "UPDATE node_config_revisions SET payload_json = '{bad-json' "
        "WHERE node_id = 'n1' AND config_version = 12"
    )
    result = inventory(db)
    snapshot = build_node_snapshot(db.get_connection(), "n1")
    assert snapshot.config.applied_revision_status == "known"
    assert snapshot.config.applied_version == 12
    assert result.applied_revision_status == "known"
    assert result.applied_version == 12
    assert result.coverage.status == "unknown"
    assert result.coverage.applied_revision_present is True
    assert result.coverage.applied_config_loaded is False
    assert result.items == []
    assert result.device_actions == []
    assert result.has_any_calibratable_target is None
    assessed = assessment(db)
    assert assessed.applied_version == 12
    assert assessed.completeness.status == "unknown"


def test_inventory_absent_and_unknown_coverage_are_distinct(db):
    add_node(db, config_state="absent")
    absent = inventory(db)
    assert (absent.applied_revision_status, absent.applied_version) == ("absent", None)
    assert absent.coverage.applied_revision_present is False
    assert absent.has_any_calibratable_target is False

    add_node(db, "n2", config_state="unknown")
    unknown = build_measurement_inventory(
        db.get_connection(), FakeInflux(), Sessions(), "n2", generated_at=NOW
    ).response
    assert unknown.applied_revision_status == "unknown"
    assert unknown.coverage.applied_revision_present is None
    assert unknown.has_any_calibratable_target is None


def test_active_and_pending_calibration_are_simultaneously_projected(db):
    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO calibration_records "
        "(calibration_id, node_id, device_id, sensor_class, slope, offset, status, calibrated_at, created_at) VALUES "
        "('cal_active','n1','ph_1','analog_ph',1,0,'active',?,?)",
        (CREATED, CREATED),
    )
    conn.execute(
        "INSERT INTO calibration_records "
        "(calibration_id, node_id, device_id, sensor_class, slope, offset, status, calibrated_at, created_at) VALUES "
        "('cal_pending','n1','ph_1','analog_ph',2,1,'pending_apply',?,?)",
        (NOW_ISO, NOW_ISO),
    )
    conn.execute(
        "INSERT INTO calibration_sample_sets VALUES "
        "('ss1','cal_pending','[]',?,?)",
        (json.dumps({"session_id": "sess-old"}), NOW_ISO),
    )
    result = inventory(db)
    item = result.items[0]
    assert item.active_calibration.calibration_id == "cal_active"
    assert item.calibration_workflow.state == "pending_apply"
    assert item.calibration_workflow.candidate_calibration_id == "cal_pending"
    assert item.state == "stale"


def test_calibrating_exemption_but_pending_alone_does_not_exempt(db):
    from types import SimpleNamespace

    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    reading = [{"measurement_id": "ph_1"}]
    active_session = SimpleNamespace(
        node_id="n1", device_id="ph_1", session_id="sess-live"
    )
    calibrating = inventory(db, reading, Sessions(active_session))
    assert calibrating.items[0].state == "unknown"
    assert calibrating.items[0].calibration_workflow.state == "calibrating"

    db.get_connection().execute(
        "INSERT INTO calibration_records "
        "(calibration_id, node_id, device_id, sensor_class, slope, offset, status, calibrated_at, created_at) VALUES "
        "('cal_pending','n1','ph_1','analog_ph',2,1,'pending_apply',?,?)",
        (NOW_ISO, NOW_ISO),
    )
    pending = inventory(db, reading)
    assert pending.items[0].state == "ok"
    assert pending.items[0].calibration_workflow.state == "pending_apply"


def test_per_device_calibration_availability_is_not_node_aggregated(db):
    add_node(db, applied_config=config({
        "air_1": {"type": "bme280"},
        "ec_1": {"type": "analog_ec", "pin": 33},
        "ph_1": {"type": "analog_ph", "pin": 32},
    }))
    result = inventory(db)
    actions = {
        item.device_id: item.calibration for item in result.device_actions
    }
    assert result.has_any_calibratable_target is True
    assert actions["air_1"].availability == "blocked"
    assert actions["air_1"].reason_code == "unsupported_capability"
    assert actions["ec_1"].availability == "immediate"
    assert actions["ph_1"].availability == "immediate"


@pytest.mark.parametrize(
    ("readings", "errors", "connectivity", "expected_trust"),
    [
        ([{"measurement_id": "a_1"}], [], "online", "reliable"),
        ([], ["a_1"], "online", "attention"),
        ([], ["a_1", "b_1", "c_1"], "online", "unreliable"),
        ([], [], "online", "unknown"),
        ([{"measurement_id": "a_1"}], [], "stale", "attention"),
        ([{"measurement_id": "a_1"}], [], "offline", "unreliable"),
    ],
)
def test_trust_total_function(db, readings, errors, connectivity, expected_trust):
    add_node(db, applied_config=config({
        "a_1": {"type": "generic_digital"},
        "b_1": {"type": "generic_digital"},
        "c_1": {"type": "generic_digital"},
    }), connectivity=connectivity)
    for measurement_id in errors:
        add_error(db, measurement_id)
    result = assessment(db, readings)
    assert result.trust.status == expected_trust
    assert result.completeness.expected_count == 3
    assert (
        result.completeness.reporting_count
        + result.completeness.stale_count
        + result.completeness.failed_count
        + result.completeness.unknown_count
    ) == 3


def test_one_failed_plus_two_never_is_attention_and_never_overlay(db):
    add_node(db, applied_config=config({
        "a_1": {"type": "generic_digital"},
        "b_1": {"type": "generic_digital"},
        "c_1": {"type": "generic_digital"},
    }))
    add_error(db, "a_1")
    result = assessment(db)
    assert result.trust.status == "attention"
    assert result.completeness.status == "incomplete"
    assert result.completeness.failed_count == 1
    assert result.completeness.stale_count == 2
    assert result.completeness.never_reported_count == 3
    assert result.completeness.primary_reason.code == "measurement_failed"
    assert result.completeness.reasons[0].code == "measurement_never_reported"


def test_all_reported_stale_and_all_unknown_are_trust_unknown(db):
    devices = {
        "a_1": {"type": "generic_digital"},
        "b_1": {"type": "generic_digital"},
    }
    add_node(db, applied_config=config(devices))
    old = (NOW - timedelta(seconds=241)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stale = assessment(db, [
        {"measurement_id": "a_1", "time": old},
        {"measurement_id": "b_1", "time": old},
    ])
    assert stale.trust.status == "unknown"
    assert stale.completeness.stale_count == 2
    assert stale.completeness.never_reported_count == 0

    db.get_connection().execute(
        "UPDATE node_config_revisions SET payload_json = ? "
        "WHERE node_id = 'n1' AND config_version = 12",
        (json.dumps(config(devices, intervals={})),),
    )
    unknown = assessment(db, [
        {"measurement_id": "a_1"}, {"measurement_id": "b_1"}
    ])
    assert unknown.trust.status == "unknown"
    assert unknown.completeness.unknown_count == 2


def test_safe_mode_normalizes_current_ok_evidence_inside_assessment(db):
    add_node(
        db,
        applied_config=config({"ph_1": {"type": "analog_ph", "pin": 32}}),
        runtime_mode="safe_mode",
    )
    result = assessment(db, [{"measurement_id": "ph_1"}])
    assert result.trust.status == "unreliable"
    assert result.trust.primary_reason.code == "safe_mode"
    assert result.completeness.status == "incomplete"
    assert result.completeness.reporting_count == 0
    assert result.completeness.unknown_count == 1


def test_safe_mode_measurementless_completeness_is_not_applicable(db):
    add_node(
        db,
        applied_config=config({}, camera={"snapshot_interval": 60}),
        runtime_mode="safe_mode",
    )
    result = assessment(db)
    assert result.trust.status == "unreliable"
    assert result.completeness.status == "not_applicable"
    assert result.completeness.expected_count == 0


def test_measurementless_node_is_not_full_failure(db):
    add_node(db, applied_config=config({}, camera={"snapshot_interval": 60}))
    result = assessment(db)
    assert result.completeness.status == "not_applicable"
    assert result.completeness.expected_count == 0
    assert result.trust.status == "reliable"


def test_assessment_a2_continuous_runtime_and_actions_complete(db):
    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    result = assessment(db, [{"measurement_id": "ph_1", "value": 9999}])
    assert result.trust.status == "reliable"  # Plant value is not Trust.
    assert result.freshness.sleep_schedule == "not_expected"
    assert result.freshness.sleep_phase == "unknown"
    assert result.freshness.expected_contact_interval_seconds is None
    assert result.freshness.next_expected_contact_at is None
    action_keys = set(result.actions.model_dump())
    assert action_keys == {
        "find", "config_validate", "config_push", "camera_live",
        "snapshot_request", "ota_update", "enter_on_demand_mode",
        "enter_sleep_mode", "remove_from_hub", "rename_node", "move_node",
        "view_history",
    }
    assert not action_keys.intersection({
        "calibration", "retry_command", "export_measurement", "manage_rules",
        "timelapse_create",
    })


def test_camera_actions_gate_live_and_manual_capture_together(db):
    """Live and manual capture share one gate and now clear it together.

    Both actions share one gate — configured, ready, reachable — so a camera
    that has not come up reads as a camera problem for both. Pass 4 added the
    `camera_capture` command to the wire contract, so past that gate manual
    capture is offered exactly when Live is, and neither is ever queued.
    """
    add_node(db, applied_config=config({}, camera={"snapshot_interval": 60}))
    result = assessment(db)
    assert result.actions.camera_live.availability == "blocked"
    assert result.actions.camera_live.reason_code == "camera_not_ready"
    assert result.actions.snapshot_request.reason_code == "camera_not_ready"

    db.get_connection().execute(
        "UPDATE node_runtime_state SET camera_state='ready', "
        "camera_state_observed_at=? WHERE node_id='n1'", (NOW_ISO,)
    )
    ready = assessment(db)
    # A ready camera on a reachable node may be watched now. Never queued: a
    # live view is a thing happening, not a thing to deliver later.
    assert ready.actions.camera_live.availability == "immediate"
    # Manual capture is a real command in Pass 4, and it is immediate for the
    # same reason: it takes the one Camera now or it is refused now.
    assert ready.actions.snapshot_request.availability == "immediate"


def test_camera_live_is_refused_when_the_node_is_not_reachable(db):
    add_node(db, applied_config=config({}, camera={"snapshot_interval": 60}))
    conn = db.get_connection()
    conn.execute(
        "UPDATE node_runtime_state SET camera_state='ready', "
        "camera_state_observed_at=? WHERE node_id='n1'", (NOW_ISO,)
    )
    conn.execute(
        "UPDATE node_runtime_state SET connectivity_status='offline', "
        "offline_since=? WHERE node_id='n1'", (NOW_ISO,)
    )
    offline = assessment(db)
    # An offline node is not a failed camera, and the reason code says which.
    assert offline.actions.camera_live.availability == "blocked"
    assert offline.actions.camera_live.reason_code == "node_offline"


def test_camera_live_needs_configured_camera_not_board_capability(db):
    # A camera-capable board with no applied camera config is not a camera.
    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    db.get_connection().execute(
        "UPDATE node_runtime_state SET camera_state='ready', "
        "camera_state_observed_at=? WHERE node_id='n1'", (NOW_ISO,)
    )
    result = assessment(db)
    assert result.actions.camera_live.availability == "blocked"
    assert result.actions.camera_live.reason_code == "unsupported_capability"


def test_three_resource_applied_revision_correlation(db):
    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    snapshot = build_node_snapshot(db.get_connection(), "n1")
    inv = inventory(db)
    assessed = assessment(db)
    assert snapshot.config.applied_revision_status == "known"
    assert snapshot.config.applied_version == 12
    assert (inv.applied_revision_status, inv.applied_version) == ("known", 12)
    assert (assessed.applied_revision_status, assessed.applied_version) == (
        "known", 12
    )

    # Each response carries the version used for its own evaluation. A later
    # transition does not retroactively rewrite the earlier snapshot.
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES "
        "('n1', 13, ?, 'user_edit', ?)",
        (json.dumps(config({"ec_1": {"type": "analog_ec"}})), NOW_ISO),
    )
    conn.execute(
        "UPDATE node_config_state SET desired_config_version = 13, "
        "last_applied_config_version = 13 WHERE node_id = 'n1'"
    )
    transitioned = inventory(db)
    assert snapshot.config.applied_version == 12
    assert transitioned.applied_version == 13


def test_http_success_shapes_and_correlated_versions(db):
    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    app = FastAPI()
    app.state.db = db
    app.state.influxdb = FakeInflux([{
        "measurement_id": "ph_1",
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }])
    app.state.calibration_sessions = Sessions()
    app.include_router(nodes_router)

    with ASGITestClient(app) as client:
        snapshot = client.get("/api/nodes/n1")
        inv = client.get("/api/nodes/n1/measurement-inventory")
        assessed = client.get("/api/nodes/n1/assessment")

    assert snapshot.status_code == inv.status_code == assessed.status_code == 200
    assert snapshot.json()["config"]["applied_version"] == 12
    assert inv.json()["applied_version"] == 12
    assert assessed.json()["applied_version"] == 12
    assert inv.json()["items"][0]["unit"] == "pH"
    assert assessed.json()["trust"]["status"] == "reliable"


def test_new_wire_error_envelopes(db):
    missing = get_node("missing", db)
    assert missing.status_code == 404
    assert json.loads(missing.body)["error"] == "node_not_found"

    add_node(db, applied_config=config({"ph_1": {"type": "analog_ph"}}))
    inv = get_measurement_inventory(
        "n1", db, FakeInflux(unavailable=True), Sessions()
    )
    assert inv.status_code == 503
    assert json.loads(inv.body)["error"] == "telemetry_unavailable"
    assessed = get_node_assessment(
        "n1", db, FakeInflux(unavailable=True), Sessions()
    )
    assert assessed.status_code == 503
    assert json.loads(assessed.body)["error"] == "assessment_unavailable"


def test_snapshot_service_failure_has_stable_error_envelope(db, monkeypatch):
    def unavailable(_conn, _node_id):
        raise sqlite3.OperationalError("database unavailable")

    monkeypatch.setattr(
        "nodegarden.api.nodes.build_node_snapshot", unavailable
    )
    response = get_node("n1", db)
    assert response.status_code == 503
    assert json.loads(response.body)["error"] == "node_detail_unavailable"
