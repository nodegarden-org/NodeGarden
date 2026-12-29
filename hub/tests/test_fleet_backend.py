import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from nodegarden.api.fleet import get_fleet, router as fleet_router
from nodegarden.db.influxdb import quote_influxql_string_literal
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.fleet.models import FleetItem, OperatorVerdict, TechnicalContext
from nodegarden.fleet.service import (
    REASON_DEFINITIONS,
    build_fleet_response,
    compose_operator,
    connectivity_reasons,
    firmware_reasons,
    make_reason,
    measurement_reasons,
    project_setup,
    reason_needs_attention,
)
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.liveness.inventory import query_latest_sensor_readings
from nodegarden.ota.firmware_store import FirmwareManifestError, FirmwareStore
from test_journal_api import ASGITestClient


NOW = datetime(2026, 8, 14, 12, 0, tzinfo=timezone.utc)
NOW_TEXT = "2026-08-14T12:00:00Z"
DEFAULT_CONFIG = object()
DEFAULT_INFLUX_RESULT = object()


def iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeInflux:
    def __init__(
        self,
        readings=(),
        *,
        available=True,
        query_result=DEFAULT_INFLUX_RESULT,
    ):
        self.readings = list(readings)
        self.available = available
        self.query_result = query_result
        self.queries = []

    @staticmethod
    def measurement_ref(name):
        return f'"nodegarden"."rp_raw"."{name}"'

    def query(self, query):
        self.queries.append(query)
        if not self.available:
            return None
        if self.query_result is not DEFAULT_INFLUX_RESULT:
            return self.query_result
        series = []
        for reading in self.readings:
            generation = reading.get("registration_generation")
            if generation is not None and (
                f'"registration_generation" = \'{generation}\'' not in query
            ):
                continue
            series.append({
                "tags": {
                    "node_id": reading["node_id"],
                    "measurement_id": reading["measurement_id"],
                    "unit": reading.get("unit", "unit"),
                },
                "columns": [
                    "time", "value", "raw", "uncalibrated", "runtime_mode"
                ],
                "values": [[
                    reading["time"], reading.get("value", 1), None, False,
                    reading.get("runtime_mode", "continuous"),
                ]],
            })
        return {"results": [{"series": series}]}


class FakeFirmwareStore:
    def __init__(self, manifest=None, *, binary_present=True, error=None):
        self.manifest = manifest
        self.binary_present = binary_present
        self.error = error
        self.manifest_reads = 0

    def get_manifest_strict(self):
        self.manifest_reads += 1
        if self.error is not None:
            raise self.error
        if not self.binary_present or self.manifest is None:
            return None
        return self.manifest

    def get_manifest(self):
        self.manifest_reads += 1
        return self.manifest

    def has_firmware(self):
        return self.binary_present and self.manifest is not None


class NoSessions:
    def get(self, _node_id):
        return None


def database(tmp_path):
    path = str(tmp_path / "fleet.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1','Alpha Garden',NULL,0,?,?)",
        (NOW_TEXT, NOW_TEXT),
    )
    conn.execute(
        "INSERT INTO systems VALUES ('s1','g1','Reservoir',?,?)",
        (NOW_TEXT, NOW_TEXT),
    )
    return db


def default_config(*, intervals=True):
    return {
        "power_policy": "wired",
        "devices": {"ph_1": {"type": "analog_ph"}},
        "intervals": {"ph_1": 60} if intervals else {},
        "camera": None,
    }


def add_node(
    db,
    node_id,
    *,
    name=None,
    provisioning_state="provisioned",
    garden_id="g1",
    system_id="s1",
    connectivity="online",
    last_seen=NOW_TEXT,
    power_policy="wired",
    runtime_mode="continuous",
    sleep_phase="awake",
    battery_percent=None,
    fw_version=None,
    fw_build_hash=None,
    sync_status="in_sync",
    config=DEFAULT_CONFIG,
    board_profile_id="bp_devkit30",
):
    if provisioning_state != "provisioned" and garden_id == "g1" and system_id == "s1":
        garden_id = None
        system_id = None
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO nodes (
               node_id,name,garden_id,system_id,board_profile_id,
               provisioning_state,discovered_at,provisioned_at,created_at,updated_at
           ) VALUES (?,?,?,?,?,?,?, ?,?,?)""",
        (
            node_id, name, garden_id, system_id, board_profile_id,
            provisioning_state, NOW_TEXT,
            NOW_TEXT if provisioning_state == "provisioned" else None,
            NOW_TEXT, NOW_TEXT,
        ),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (
               node_id,last_seen_at,connectivity_status,offline_since,power_policy,runtime_mode,
               sleep_phase,battery_percent,fw_version,fw_build_hash,created_at,updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            node_id, last_seen, connectivity,
            NOW_TEXT if connectivity == "offline" else None,
            power_policy, runtime_mode,
            sleep_phase, battery_percent, fw_version, fw_build_hash,
            NOW_TEXT, NOW_TEXT,
        ),
    )
    if config is DEFAULT_CONFIG and provisioning_state == "provisioned":
        config = default_config()
    elif config is DEFAULT_CONFIG:
        config = None
    if config is not None:
        conn.execute(
            "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?,1,?,'onboarding',?)",
            (node_id, json.dumps(config), NOW_TEXT),
        )
        conn.execute(
            """INSERT INTO node_config_state (
                   node_id,desired_config_version,last_sent_config_version,
                   last_applied_config_version,last_rejected_config_version,
                   sync_status,confirmation_source,
                   created_at,updated_at
               ) VALUES (?,1,1,1,?,?,'cmd_ack',?,?)""",
            (
                node_id, 1 if sync_status == "rejected" else None,
                sync_status, NOW_TEXT, NOW_TEXT,
            ),
        )
    elif sync_status != "missing":
        conn.execute(
            """INSERT INTO node_config_state (
                   node_id,sync_status,created_at,updated_at
               ) VALUES (?,?,?,?)""",
            (node_id, sync_status, NOW_TEXT, NOW_TEXT),
        )
    return conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (node_id,)
    ).fetchone()[0]


def add_sensor_error(db, node_id, measurement_id, *, when=NOW_TEXT, event_id=None):
    db.get_connection().execute(
        """INSERT INTO node_events (
               event_id,node_id,category,severity,event_code,message,
               details_json,occurred_at,created_at
           ) VALUES (?,?,'sensor','warning','read_failed',?,?,?,?)""",
        (
            event_id or f"err_{node_id}_{measurement_id}_{when}",
            node_id,
            f"Sensor read failed: {measurement_id} (read_failed)",
            json.dumps({"measurement_id": measurement_id}), when, when,
        ),
    )


def fleet(
    db,
    *,
    readings=(),
    available=True,
    query_result=DEFAULT_INFLUX_RESULT,
    manifest=None,
    attention=False,
):
    influx = FakeInflux(
        readings, available=available, query_result=query_result
    )
    store = FakeFirmwareStore(manifest)
    response = build_fleet_response(
        db.get_connection(), influx, NoSessions(), store,
        attention=attention, generated_at=NOW,
    )
    return response, influx, store


def by_id(response):
    return {item.node_id: item for item in response.items}


def reason_codes(item):
    if item.operator is None or item.operator.primary_reason is None:
        return []
    return [
        item.operator.primary_reason.code,
        *(reason.code for reason in item.operator.secondary_reasons),
    ]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("abc123", "'abc123'"),
        ("abc'123", "'abc\\'123'"),
        (r"abc\123", r"'abc\\123'"),
        ("abc' OR '1'='1", "'abc\\' OR \\'1\\'=\\'1'"),
    ],
)
def test_influxql_string_literals_are_escaped_as_one_value(value, expected):
    assert quote_influxql_string_literal(value) == expected


def test_influxql_hostile_node_id_cannot_bypass_generation_filter():
    node_id = "abc' OR '1'='1"
    generation = "gen-safe"
    influx = FakeInflux(query_result={"results": [{}]})

    query_latest_sensor_readings(
        influx,
        [node_id],
        {
            node_id: {
                "registration_generation": generation,
                "generation_required": 1,
            }
        },
    )

    expected_clause = (
        "(\"node_id\" = 'abc\\' OR \\'1\\'=\\'1' AND "
        "\"registration_generation\" = 'gen-safe')"
    )
    assert expected_clause in influx.queries[0]
    assert influx.queries[0].count('"registration_generation" =') == 1


def test_influxql_generation_value_uses_the_same_safe_literal_boundary():
    influx = FakeInflux(query_result={"results": [{}]})
    query_latest_sensor_readings(
        influx,
        ["abc123"],
        {
            "abc123": {
                "registration_generation": "gen'\\value",
                "generation_required": 1,
            }
        },
    )
    assert (
        '"registration_generation" = \'gen\\\'\\\\value\''
        in influx.queries[0]
    )


@pytest.mark.parametrize(
    ("state", "section"),
    [("discovered", "setup"), ("onboarding", "setup"), ("provisioned", "operational")],
)
def test_membership_and_cross_field_shapes(tmp_path, state, section):
    db = database(tmp_path)
    add_node(db, "n1", provisioning_state=state, sync_status="unknown", config=None)
    item = fleet(db)[0].items[0]
    assert item.section == section
    assert (item.setup is not None) == (section == "setup")
    assert (item.operator is not None) == (section == "operational")
    if section == "setup":
        assert item.technical_context.connectivity_status is None
    else:
        assert item.placement.scope != "unplaced"


def test_removed_node_is_excluded(tmp_path):
    db = database(tmp_path)
    add_node(db, "active")
    add_node(db, "removed")
    db.get_connection().execute(
        "UPDATE nodes SET removed_at=? WHERE node_id='removed'", (NOW_TEXT,)
    )
    response = fleet(db)[0]
    assert [item.node_id for item in response.items] == ["active"]


@pytest.mark.parametrize(
    ("provisioning", "sync", "stage", "severity"),
    [
        ("discovered", "rejected", "discovered", "info"),
        ("onboarding", "rejected", "config_rejected", "warning"),
        ("onboarding", "pending_ack", "config_awaiting_confirmation", "info"),
        ("onboarding", "pending_delivery", "config_sending", "info"),
        ("onboarding", "in_sync", "awaiting_placement", "info"),
        ("onboarding", "unknown", "awaiting_configuration", "info"),
    ],
)
def test_every_frozen_setup_stage(provisioning, sync, stage, severity):
    result = project_setup(provisioning, sync, "unplaced")
    assert (result.stage, result.severity) == (stage, severity)


def test_awaiting_placement_copy_is_placement_honest():
    assert "garden" in project_setup("onboarding", "in_sync", "unplaced").detail
    assert "garden" not in project_setup(
        "onboarding", "in_sync", "garden_wide"
    ).detail.lower()


@pytest.mark.parametrize(
    ("status", "expected_code", "attention"),
    [
        ("online", None, False),
        ("stale", "contact_stale", True),
        ("offline", "no_contact", True),
        ("unknown", "connectivity_unknown", False),
    ],
)
def test_connectivity_mapping(tmp_path, status, expected_code, attention):
    db = database(tmp_path)
    add_node(db, "n1", connectivity=status)
    item = fleet(db, readings=[{
        "node_id": "n1", "measurement_id": "ph_1", "time": NOW_TEXT
    }])[0].items[0]
    assert (item.operator.primary_reason.code if expected_code else None) == expected_code
    assert item.operator.needs_attention is attention


def test_silent_normal_operational_node(tmp_path):
    db = database(tmp_path)
    add_node(db, "n1", name="Quiet")
    item = fleet(db, readings=[{
        "node_id": "n1", "measurement_id": "ph_1", "time": NOW_TEXT
    }])[0].items[0]
    assert item.operator == OperatorVerdict(
        needs_attention=False, primary_reason=None, secondary_reasons=[]
    )


@pytest.mark.parametrize(
    ("_case", "manifest", "version", "build_hash", "expected"),
    [
        ("A", {"version": "1", "build_hash": "a"}, None, None,
         "firmware_unknown"),
        ("B-match", {"version": "1", "build_hash": "a"}, "1", None, None),
        ("B-mismatch", {"version": "1", "build_hash": "a"}, "2", None,
         "firmware_outdated"),
        ("C", {"version": "1", "build_hash": "a"}, None, "a",
         "firmware_unknown"),
        ("D", {"version": "1", "build_hash": "a"}, "1", "a", None),
        ("E", {"version": "1", "build_hash": "a"}, "2", "a",
         "firmware_outdated"),
        ("F", {"version": "1", "build_hash": "a"}, "1", "b",
         "firmware_outdated"),
        ("G-unknown", None, None, None, None),
        ("G-known", None, "9", "z", None),
    ],
)
def test_complete_firmware_matrix_a_to_g(
    tmp_path, _case, manifest, version, build_hash, expected
):
    db = database(tmp_path)
    add_node(db, "n1", fw_version=version, fw_build_hash=build_hash)
    response = fleet(db, readings=[{
        "node_id": "n1", "measurement_id": "ph_1", "time": NOW_TEXT
    }], manifest=manifest)[0]
    item = response.items[0]
    assert response.evidence.firmware_artifact == (
        "present" if manifest is not None else "absent"
    )
    assert (item.operator.primary_reason.code if expected else None) == expected
    assert item.operator.needs_attention is False


def test_firmware_dynamic_detail_is_exact():
    reason = firmware_reasons(
        {"fw_version": "1", "fw_build_hash": "old"},
        {"version": "1", "build_hash": "new"},
    )[0]
    assert reason.detail == "Running 1 (old) · Hub artifact 1 (new)."


def test_firmware_matrix_h_invalid_present_manifest_fails(tmp_path):
    artifact_dir = tmp_path / "firmware"
    artifact_dir.mkdir()
    (artifact_dir / "firmware.bin").write_bytes(b"present")
    (artifact_dir / "manifest.json").write_text("{malformed", encoding="utf-8")

    db = database(tmp_path)
    add_node(db, "n1")
    store = FirmwareStore(str(artifact_dir))
    with pytest.raises(FirmwareManifestError, match="cannot be read"):
        build_fleet_response(
            db.get_connection(), FakeInflux(), NoSessions(), store,
            generated_at=NOW,
        )


@pytest.mark.parametrize(
    "manifest",
    [
        {},
        {"version": "1"},
        {"version": "", "build_hash": "a"},
        {"version": "1", "build_hash": None},
    ],
)
def test_present_manifest_requires_fleet_comparison_fields(tmp_path, manifest):
    artifact_dir = tmp_path / "firmware"
    artifact_dir.mkdir()
    (artifact_dir / "firmware.bin").write_bytes(b"present")
    (artifact_dir / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    with pytest.raises(FirmwareManifestError):
        FirmwareStore(str(artifact_dir)).get_manifest_strict()


def test_real_firmware_store_distinguishes_absent_and_valid(tmp_path):
    absent = FirmwareStore(str(tmp_path / "absent"))
    assert absent.get_manifest_strict() is None

    artifact_dir = tmp_path / "valid"
    artifact_dir.mkdir()
    (artifact_dir / "firmware.bin").write_bytes(b"present")
    manifest = {"version": "1", "build_hash": "a"}
    (artifact_dir / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    assert FirmwareStore(str(artifact_dir)).get_manifest_strict() == manifest


@pytest.mark.parametrize("missing", ["binary", "manifest"])
def test_incomplete_firmware_artifact_storage_fails(tmp_path, missing):
    artifact_dir = tmp_path / "incomplete"
    artifact_dir.mkdir()
    if missing != "binary":
        (artifact_dir / "firmware.bin").write_bytes(b"present")
    if missing != "manifest":
        (artifact_dir / "manifest.json").write_text(
            json.dumps({"version": "1", "build_hash": "a"}),
            encoding="utf-8",
        )
    with pytest.raises(FirmwareManifestError, match="incomplete"):
        FirmwareStore(str(artifact_dir)).get_manifest_strict()


@pytest.mark.parametrize("sync", ["in_sync", "pending_delivery", "pending_ack", "unknown"])
def test_non_rejected_operational_config_is_silent(tmp_path, sync):
    db = database(tmp_path)
    add_node(db, "n1", sync_status=sync)
    item = fleet(db, readings=[{
        "node_id": "n1", "measurement_id": "ph_1", "time": NOW_TEXT
    }])[0].items[0]
    assert "config_rejected" not in reason_codes(item)


def test_rejected_operational_config_is_a_reason(tmp_path):
    db = database(tmp_path)
    add_node(db, "n1", sync_status="rejected")
    item = fleet(db, readings=[{
        "node_id": "n1", "measurement_id": "ph_1", "time": NOW_TEXT
    }])[0].items[0]
    assert item.operator.primary_reason.code == "config_rejected"


def test_measurement_reason_matrix_is_exact():
    known = {"applied_revision_status": "known", "applied_config_loaded": True}
    unknown = {"applied_revision_status": "unknown", "applied_config_loaded": False}
    assert [r.code for r in measurement_reasons([], unknown)] == [
        "applied_coverage_unknown"
    ]
    assert [r.code for r in measurement_reasons([
        {"state": "stale", "has_reported": False}
    ], known)] == ["awaiting_first_readings"]
    reason = measurement_reasons([
        {"state": "stale", "has_reported": True},
        {"state": "ok", "has_reported": True},
        {"state": "ok", "has_reported": True},
    ], known)[0]
    assert (reason.code, reason.count) == ("expected_measurements_unavailable", 1)
    reason = measurement_reasons([
        {"state": "failed", "has_reported": False},
        {"state": "ok", "has_reported": True},
        {"state": "unknown", "has_reported": True},
    ], known)[0]
    assert (reason.code, reason.count) == ("expected_measurements_unavailable", 1)
    assert [r.code for r in measurement_reasons([
        {"state": "failed", "has_reported": False},
        {"state": "failed", "has_reported": False},
    ], known)] == ["all_measurements_failed"]
    assert measurement_reasons([
        {"state": "unknown", "has_reported": True},
        {"state": "unknown", "has_reported": True},
    ], known) == []


def test_awaiting_partial_failed_partial_stale_all_failed_and_unknown(tmp_path):
    cases = [
        ("awaiting", [], default_config(), "awaiting_first_readings", None),
        ("failed", [], default_config(), "all_measurements_failed", None),
        (
            "stale", [{"node_id": "stale", "measurement_id": "ph_1",
                       "time": iso(NOW - timedelta(seconds=241))}],
            default_config(), "expected_measurements_unavailable", 1,
        ),
        (
            "unknown", [{"node_id": "unknown", "measurement_id": "ph_1",
                         "time": NOW_TEXT}],
            default_config(intervals=False), None, None,
        ),
    ]
    db = database(tmp_path)
    readings = []
    for node_id, node_readings, config, _code, _count in cases:
        add_node(db, node_id, config=config)
        readings.extend(node_readings)
    add_sensor_error(db, "failed", "ph_1")
    items = by_id(fleet(db, readings=readings)[0])
    for node_id, _readings, _config, code, count in cases:
        reason = items[node_id].operator.primary_reason
        assert (reason.code if reason else None) == code
        assert (reason.count if reason else None) == count


def test_first_overdue_reading_joins_unavailable_and_attention_filter(tmp_path):
    db = database(tmp_path)
    add_node(db, "late")
    add_node(db, "waiting")
    db.get_connection().execute(
        "UPDATE node_config_state SET updated_at=? WHERE node_id='late'",
        (iso(NOW - timedelta(seconds=241)),),
    )
    filtered = fleet(db, attention=True)[0]
    assert [item.node_id for item in filtered.items] == ["late"]
    reason = filtered.items[0].operator.primary_reason
    assert (reason.code, reason.count) == ("expected_measurements_unavailable", 1)


def test_coverage_unknown_suppresses_other_measurement_claims(tmp_path):
    db = database(tmp_path)
    add_node(db, "n1", config=None, sync_status="missing")
    item = fleet(db)[0].items[0]
    assert reason_codes(item) == ["applied_coverage_unknown"]


def test_telemetry_degradation_keeps_sqlite_reasons_and_returns_model(tmp_path):
    db = database(tmp_path)
    add_node(
        db, "n1", connectivity="offline", sync_status="rejected",
        runtime_mode="safe_mode", fw_version=None,
    )
    response, influx, _store = fleet(
        db, available=False,
        manifest={"version": "2", "build_hash": "b"},
    )
    item = response.items[0]
    assert response.evidence.measurements == "unavailable"
    assert len(influx.queries) == 1
    assert reason_codes(item) == [
        "no_contact", "safe_mode", "config_rejected",
        "assessment_unavailable", "firmware_unknown",
    ]
    assert item.operator.needs_attention is True


@pytest.mark.parametrize(
    ("query_result", "unavailable"),
    [
        (None, True),
        ({}, True),
        ({"results": []}, True),
        ({"results": [None]}, True),
        ({"results": [{"partial": True}]}, True),
        ({"results": [{"series": [{"partial": True}]}]}, True),
        ({"results": [{"series": [{}]}]}, True),
        ({"results": [{"series": [{"tags": {"node_id": "n1", "measurement_id": "ec"},
                                    "columns": ["time", "value"], "values": [[]]}]}]}, True),
        ({"error": "simulated top-level failure"}, True),
        ({"results": [{"error": "simulated query failure"}]}, True),
        ({"results": [{}, {"error": "second statement failed"}]}, True),
        ({"results": [{}]}, False),
    ],
)
def test_influx_error_payloads_and_valid_empty_results_are_distinct(
    tmp_path, query_result, unavailable
):
    db = database(tmp_path)
    add_node(db, "n1")
    response = fleet(db, query_result=query_result)[0]
    item = response.items[0]

    if unavailable:
        assert response.evidence.measurements == "unavailable"
        assert reason_codes(item) == ["assessment_unavailable"]
    else:
        assert response.evidence.measurements == "available"
        assert reason_codes(item) == ["awaiting_first_readings"]


def test_telemetry_degradation_only_marks_affected_operational_nodes(tmp_path):
    db = database(tmp_path)
    add_node(db, "measured")
    add_node(
        db,
        "camera-only",
        config={
            "power_policy": "wired",
            "devices": {},
            "intervals": {},
            "camera": {"snapshot_interval": 60},
        },
    )
    add_node(db, "coverage-unknown", config=None, sync_status="missing")
    add_node(
        db, "setup", provisioning_state="discovered", sync_status="missing"
    )

    response = fleet(db, available=False)[0]
    items = by_id(response)
    assert response.evidence.measurements == "unavailable"
    assert reason_codes(items["measured"]) == ["assessment_unavailable"]
    assert reason_codes(items["camera-only"]) == []
    assert reason_codes(items["coverage-unknown"]) == [
        "applied_coverage_unknown"
    ]
    assert items["setup"].operator is None


def test_offline_and_config_rejected_keep_ranking_during_influx_error(tmp_path):
    db = database(tmp_path)
    add_node(db, "offline", connectivity="offline")
    add_node(db, "rejected", sync_status="rejected")
    response = fleet(
        db,
        query_result={"results": [{"error": "simulated query failure"}]},
    )[0]
    items = by_id(response)
    assert reason_codes(items["offline"])[:2] == [
        "no_contact", "assessment_unavailable"
    ]
    assert reason_codes(items["rejected"])[:2] == [
        "config_rejected", "assessment_unavailable"
    ]


def test_reason_ranking_and_narrow_offline_safe_mode_exception():
    reasons = [
        make_reason("firmware_outdated"), make_reason("config_rejected"),
        make_reason("all_measurements_failed"), make_reason("no_contact"),
        make_reason("safe_mode"),
    ]
    assert [r.code for r in compose_operator(
        reasons, connectivity_status="online"
    ).secondary_reasons][:2] == ["no_contact", "all_measurements_failed"]
    offline = compose_operator(reasons, connectivity_status="offline")
    assert offline.primary_reason.code == "no_contact"
    assert offline.secondary_reasons[0].code == "safe_mode"


def test_reason_metadata_matches_frozen_contract_independently():
    expected = {
        "safe_mode": (
            "error", True, 1, "Safe mode",
            "Running with limited operation until it is cleared.", "node-info",
        ),
        "no_contact": (
            "error", True, 2, "No contact",
            "Has not checked in — reporting schedule unknown", "node-info",
        ),
        "all_measurements_failed": (
            "error", True, 3, "All readings failed",
            "No expected reading could be obtained.", "readings",
        ),
        "config_rejected": (
            "error", True, 4, "Config rejected",
            "The Node refused the last configuration it was sent.", "config",
        ),
        "contact_stale": (
            "warning", True, 5, "Contact stale",
            "Expected contact has not arrived.", "node-info",
        ),
        "applied_coverage_unknown": (
            "warning", True, 6, "Expected readings unknown",
            "NodeGarden cannot determine what this Node should be reporting.",
            "config",
        ),
        "expected_measurements_unavailable": (
            "warning", True, 7, "Expected readings unavailable", None,
            "readings",
        ),
        "assessment_unavailable": (
            "warning", True, 8, "Assessment unavailable",
            "NodeGarden cannot assess this Node's readings right now.",
            "readings",
        ),
        "connectivity_unknown": (
            "info", False, 9, "Connectivity unknown",
            "NodeGarden cannot currently tell whether this Node is reachable.",
            "node-info",
        ),
        "awaiting_first_readings": (
            "info", False, 10, "Awaiting first readings",
            "Set up — waiting for the first reading.", "readings",
        ),
        "firmware_unknown": (
            "info", False, 11, "Firmware unknown",
            "NodeGarden does not know which firmware this Node is running.",
            "node-info",
        ),
        "firmware_outdated": (
            "info", False, 12, "Firmware outdated", None, "node-info",
        ),
    }

    assert set(REASON_DEFINITIONS) == set(expected)
    for code, (
        severity, attention, rank, title, static_detail, evidence_tab
    ) in expected.items():
        reason = make_reason(code)
        assert reason.severity == severity
        assert reason_needs_attention(code) is attention
        assert REASON_DEFINITIONS[code][2] == rank
        assert reason.title == title
        if static_detail is not None:
            assert reason.detail == static_detail
        assert reason.evidence_tab == evidence_tab


def test_dynamic_reason_details_match_frozen_contract():
    assert connectivity_reasons("offline", "not_expected")[0].detail == (
        "Expected continuous connection"
    )
    assert connectivity_reasons("offline", "unknown")[0].detail == (
        "Has not checked in — reporting schedule unknown"
    )
    partial = measurement_reasons(
        [
            {"state": "failed", "has_reported": False},
            {"state": "ok", "has_reported": True},
        ],
        {"applied_revision_status": "known", "applied_config_loaded": True},
    )[0]
    assert partial.count == 1
    assert partial.detail == "1 expected readings are not currently available."


def test_offline_plus_config_rejected_order(tmp_path):
    db = database(tmp_path)
    add_node(db, "n1", connectivity="offline", sync_status="rejected")
    item = fleet(db, readings=[{
        "node_id": "n1", "measurement_id": "ph_1", "time": NOW_TEXT
    }])[0].items[0]
    assert reason_codes(item)[:2] == ["no_contact", "config_rejected"]


def test_attention_filter_and_counts_share_one_predicate(tmp_path):
    db = database(tmp_path)
    add_node(db, "setup", provisioning_state="discovered", sync_status="missing")
    add_node(db, "info", connectivity="unknown")
    add_node(db, "warning", connectivity="stale")
    add_node(db, "error", connectivity="offline")
    readings = [
        {"node_id": node_id, "measurement_id": "ph_1", "time": NOW_TEXT}
        for node_id in ("info", "warning", "error")
    ]
    full = fleet(db, readings=readings)[0]
    filtered = fleet(db, readings=readings, attention=True)[0]
    assert full.counts.model_dump() == {
        "setup": 1, "operational": 3, "needs_attention": 2
    }
    assert filtered.counts == full.counts
    assert [item.node_id for item in filtered.items] == ["error", "warning"]
    assert all(item.section == "operational" for item in filtered.items)
    assert all(item.operator.needs_attention for item in filtered.items)


def test_placement_identity_battery_and_expected_contact(tmp_path):
    db = database(tmp_path)
    add_node(
        db, "system", name="Named", system_id="s1", battery_percent=73,
        fw_version="1",
    )
    add_node(db, "wide", name=None, system_id=None, fw_version="1")
    add_node(
        db, "setup", provisioning_state="onboarding", garden_id=None,
        system_id=None, sync_status="in_sync", config=default_config(),
    )
    response = fleet(db, readings=[
        {"node_id": "system", "measurement_id": "ph_1", "time": NOW_TEXT},
        {"node_id": "wide", "measurement_id": "ph_1", "time": NOW_TEXT},
    ])[0]
    items = by_id(response)
    assert items["system"].placement.scope == "system"
    assert items["wide"].placement.scope == "garden_wide"
    assert items["setup"].placement.scope == "unplaced"
    assert items["system"].identity.display_name == "Named"
    assert items["wide"].identity.fallback_label == "Node wide"
    assert items["system"].identity.hardware_label is None
    assert items["setup"].identity.hardware_label == "ESP32 DevKit 30-pin"
    assert items["system"].technical_context.battery_percent == 73
    assert items["system"].technical_context.expected_contact.sleep_schedule == "not_expected"


def test_battery_power_does_not_fabricate_sleep_or_percent(tmp_path):
    db = database(tmp_path)
    add_node(
        db, "battery", power_policy="battery", runtime_mode="continuous",
        sleep_phase=None, battery_percent=None,
    )
    item = fleet(db, readings=[{
        "node_id": "battery", "measurement_id": "ph_1", "time": NOW_TEXT
    }])[0].items[0]
    assert item.technical_context.battery_percent is None
    assert item.technical_context.expected_contact.model_dump() == {
        "sleep_schedule": "unknown", "sleep_phase": "unknown"
    }
    assert "battery_low" not in REASON_DEFINITIONS


def test_stable_case_insensitive_sort_unnamed_last_and_node_id_tiebreak(tmp_path):
    db = database(tmp_path)
    for node_id, name in (
        ("z", None), ("b", "alpha"), ("a", "Alpha"), ("c", "beta")
    ):
        add_node(db, node_id, name=name)
    readings = [
        {"node_id": node_id, "measurement_id": "ph_1", "time": NOW_TEXT}
        for node_id in ("z", "b", "a", "c")
    ]
    assert [item.node_id for item in fleet(db, readings=readings)[0].items] == [
        "a", "b", "c", "z"
    ]


def test_current_generation_isolation_for_runtime_config_errors_and_influx(tmp_path):
    db = database(tmp_path)
    generation = add_node(
        db, "n1", connectivity="offline", runtime_mode="safe_mode",
        sync_status="rejected",
    )
    add_sensor_error(db, "n1", "ph_1")
    conn = db.get_connection()
    conn.execute(
        "UPDATE node_runtime_state SET generation_id='old-generation' WHERE node_id='n1'"
    )
    conn.execute(
        "UPDATE node_config_state SET generation_id='old-generation' WHERE node_id='n1'"
    )
    conn.execute(
        "UPDATE node_events SET generation_id='old-generation' WHERE node_id='n1'"
    )
    response, influx, _store = fleet(db)
    item = response.items[0]
    assert item.technical_context.connectivity_status == "unknown"
    assert reason_codes(item) == ["applied_coverage_unknown", "connectivity_unknown"]
    assert f'"registration_generation" = \'{generation}\'' in influx.queries[0]


def test_g2_fleet_cannot_inherit_g1_reading_and_accepts_first_g2_reading(tmp_path):
    db = database(tmp_path)
    g1 = add_node(db, "same-hardware")
    conn = db.get_connection()
    g2 = "gen-two"
    conn.execute(
        "UPDATE nodes SET registration_generation=?,generation_required=1 "
        "WHERE node_id='same-hardware'",
        (g2,),
    )
    conn.execute(
        """INSERT INTO node_lifecycle_history (
               generation_id,node_id,generation_number,node_name,garden_id,
               system_id,board_profile_id,discovered_at,provisioned_at,created_at
           ) VALUES (?, 'same-hardware', 2, 'G2', 'g1', 's1',
                     'bp_devkit30', ?, ?, ?)""",
        (g2, NOW_TEXT, NOW_TEXT, NOW_TEXT),
    )
    conn.execute(
        "UPDATE node_runtime_state SET generation_id=? "
        "WHERE node_id='same-hardware'",
        (g2,),
    )
    conn.execute(
        "UPDATE node_config_state SET generation_id=? "
        "WHERE node_id='same-hardware'",
        (g2,),
    )
    conn.execute(
        "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES "
        "('same-hardware',2,?,'onboarding',?)",
        (json.dumps(default_config()), NOW_TEXT),
    )
    conn.execute(
        "UPDATE node_config_state SET desired_config_version=2,"
        "last_sent_config_version=2,last_applied_config_version=2 "
        "WHERE node_id='same-hardware'"
    )

    influx = FakeInflux([{
        "node_id": "same-hardware",
        "measurement_id": "ph_1",
        "registration_generation": g1,
        "time": NOW_TEXT,
    }])
    store = FakeFirmwareStore()
    before = build_fleet_response(
        conn, influx, NoSessions(), store, generated_at=NOW
    ).items[0]
    assert reason_codes(before) == ["awaiting_first_readings"]
    assert f'"registration_generation" = \'{g2}\'' in influx.queries[-1]
    assert f'"registration_generation" = \'{g1}\'' not in influx.queries[-1]

    influx.readings.append({
        "node_id": "same-hardware",
        "measurement_id": "ph_1",
        "registration_generation": g2,
        "time": NOW_TEXT,
    })
    after = build_fleet_response(
        conn, influx, NoSessions(), store, generated_at=NOW
    ).items[0]
    assert reason_codes(after) == []


def test_reassociated_generation_returns_only_new_setup_registration(tmp_path):
    db = database(tmp_path)
    old_generation = add_node(
        db, "same-hardware", connectivity="offline", runtime_mode="safe_mode",
        sync_status="rejected",
    )
    add_sensor_error(db, "same-hardware", "ph_1")
    conn = db.get_connection()
    conn.execute("DELETE FROM node_runtime_state WHERE node_id='same-hardware'")
    conn.execute("DELETE FROM node_config_state WHERE node_id='same-hardware'")
    conn.execute(
        """UPDATE nodes SET name=NULL,garden_id=NULL,system_id=NULL,
           provisioning_state='discovered',provisioned_at=NULL,removed_at=NULL,
           registration_generation='new-generation',generation_required=1,
           updated_at=? WHERE node_id='same-hardware'""",
        (NOW_TEXT,),
    )
    conn.execute(
        """INSERT INTO node_lifecycle_history (
           generation_id,node_id,generation_number,board_profile_id,
           discovered_at,created_at
           ) VALUES ('new-generation','same-hardware',2,'bp_devkit30',?,?)""",
        (NOW_TEXT, NOW_TEXT),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (
           node_id,last_seen_at,connectivity_status,created_at,updated_at,generation_id
           ) VALUES ('same-hardware',?,'online',?,?,'new-generation')""",
        (NOW_TEXT, NOW_TEXT, NOW_TEXT),
    )
    conn.execute(
        """INSERT INTO node_config_state (
           node_id,sync_status,created_at,updated_at,generation_id
           ) VALUES ('same-hardware','unknown',?,?,'new-generation')""",
        (NOW_TEXT, NOW_TEXT),
    )

    response, influx, _store = fleet(db)
    assert old_generation != "new-generation"
    assert response.counts.model_dump() == {
        "setup": 1, "operational": 0, "needs_attention": 0
    }
    assert len(response.items) == 1
    item = response.items[0]
    assert (item.node_id, item.section, item.setup.stage) == (
        "same-hardware", "setup", "discovered"
    )
    assert item.operator is None
    assert influx.queries == []


def test_cross_field_models_reject_impossible_shapes():
    with pytest.raises(ValueError):
        FleetItem(
            node_id="n1", section="setup",
            identity={"display_name": None, "fallback_label": "Node n1", "hardware_label": None},
            placement={"scope": "unplaced", "garden_id": None, "garden_name": None,
                       "system_id": None, "system_name": None},
            technical_context=TechnicalContext(
                power_policy=None, battery_percent=None, last_contact_at=None,
                connectivity_status="online",
                expected_contact={"sleep_schedule": "unknown", "sleep_phase": "unknown"},
            ),
            setup={"stage": "discovered", "severity": "info", "title": "Discovered",
                   "detail": "Ready."},
            operator=None,
        )
    with pytest.raises(ValueError):
        OperatorVerdict(needs_attention=True, primary_reason=None, secondary_reasons=[])


@pytest.mark.parametrize("node_count", [1, 5, 30, 100])
def test_query_count_remains_constant_with_fleet_size(tmp_path, node_count):
    db = database(tmp_path)
    for index in range(node_count):
        add_node(db, f"n{index:03d}", name=f"Node {index:03d}")
    conn = db.get_connection()
    sqlite_statements = []
    conn.set_trace_callback(
        lambda statement: sqlite_statements.append(statement)
        if statement.lstrip().upper().startswith(("SELECT", "WITH")) else None
    )
    influx = FakeInflux()
    store = FakeFirmwareStore()
    response = build_fleet_response(
        conn, influx, NoSessions(), store, generated_at=NOW
    )
    conn.set_trace_callback(None)
    assert len(response.items) == node_count
    assert len(sqlite_statements) == 6
    assert len(influx.queries) == 1
    assert store.manifest_reads == 1


def test_attention_filter_keeps_single_constant_query_profile(tmp_path):
    db = database(tmp_path)
    add_node(db, "attention", connectivity="offline")
    conn = db.get_connection()
    sqlite_statements = []
    conn.set_trace_callback(
        lambda statement: sqlite_statements.append(statement)
        if statement.lstrip().upper().startswith(("SELECT", "WITH")) else None
    )
    influx = FakeInflux()
    store = FakeFirmwareStore()
    response = build_fleet_response(
        conn, influx, NoSessions(), store, attention=True, generated_at=NOW
    )
    conn.set_trace_callback(None)

    assert [item.node_id for item in response.items] == ["attention"]
    assert len(sqlite_statements) == 6
    assert len(influx.queries) == 1
    assert store.manifest_reads == 1


def test_sensor_error_query_returns_only_latest_fact_per_measurement(tmp_path):
    db = database(tmp_path)
    add_node(db, "n1")
    for index in range(50):
        when = iso(NOW - timedelta(seconds=50 - index))
        add_sensor_error(
            db, "n1", "ph_1", when=when, event_id=f"err_{index:03d}"
        )
    item = fleet(db)[0].items[0]
    assert item.operator.primary_reason.code == "all_measurements_failed"


def test_route_function_uses_dedicated_fleet_dependencies(tmp_path):
    db = database(tmp_path)
    add_node(db, "n1")
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(firmware_store=FakeFirmwareStore()))
    )
    result = get_fleet(
        request=request, attention=False, db=db, influxdb=FakeInflux(),
        calibration_sessions=NoSessions(),
    )
    assert result.counts.operational == 1


def test_fleet_workshop_board_identity_and_current_firmware(tmp_path):
    db = database(tmp_path)
    conn = db.get_connection()
    for source in ("reported", "manual", "unknown"):
        add_node(db, source, board_profile_id="bp_devkit30", fw_version="0.2.3")
        conn.execute("UPDATE nodes SET board_identity_source=? WHERE node_id=?",
                     (source, source))
    add_node(db, "stale-fw", fw_version="0.1.0")
    conn.execute("UPDATE node_runtime_state SET generation_id='earlier' "
                 "WHERE node_id='stale-fw'")
    add_node(db, "new", provisioning_state="discovered", sync_status="unknown")
    items = by_id(fleet(db)[0])
    for source in ("reported", "manual", "unknown"):
        item = items[source]
        assert item.identity.board_identity_source == source
        expected = "bp_devkit30" if source != "unknown" else None
        assert item.identity.board_profile_id == expected
        assert item.technical_context.fw_version == "0.2.3"
    assert items["stale-fw"].technical_context.fw_version is None
    assert items["new"].section == "setup"
    assert items["new"].identity.board_profile_id is None
    assert items["new"].technical_context.connectivity_status is None


def test_http_fleet_contract_and_attention_filter(tmp_path):
    db = database(tmp_path)
    fresh = iso(datetime.now(timezone.utc))
    add_node(
        db, "setup", provisioning_state="discovered", sync_status="unknown"
    )
    add_node(db, "normal", name="Normal", last_seen=fresh)
    add_node(
        db, "attention", name="Attention", connectivity="stale", last_seen=fresh
    )
    readings = [
        {"node_id": node_id, "measurement_id": "ph_1", "time": fresh}
        for node_id in ("normal", "attention")
    ]

    app = FastAPI()
    app.state.db = db
    influx = FakeInflux(readings)
    app.state.influxdb = influx
    app.state.calibration_sessions = NoSessions()
    app.state.firmware_store = FakeFirmwareStore()
    app.include_router(fleet_router)

    with ASGITestClient(app) as client:
        full_response = client.get("/api/fleet")
        attention_response = client.get("/api/fleet?attention=true")
        influx.available = False
        degraded_response = client.get("/api/fleet")

    assert full_response.status_code == 200, full_response.text
    full = full_response.json()
    assert full["counts"] == {
        "setup": 1, "operational": 2, "needs_attention": 1
    }
    assert full["evidence"]["firmware_artifact"] == "absent"
    assert [item["node_id"] for item in full["items"]] == [
        "setup", "attention", "normal"
    ]
    assert full["items"][0]["technical_context"]["connectivity_status"] is None
    assert full["items"][2]["operator"] == {
        "needs_attention": False,
        "primary_reason": None,
        "secondary_reasons": [],
    }

    assert attention_response.status_code == 200, attention_response.text
    filtered = attention_response.json()
    assert filtered["counts"] == full["counts"]
    assert [item["node_id"] for item in filtered["items"]] == ["attention"]
    assert filtered["items"][0]["operator"]["primary_reason"]["code"] == (
        "contact_stale"
    )

    assert degraded_response.status_code == 200, degraded_response.text
    degraded = degraded_response.json()
    assert degraded["evidence"]["measurements"] == "unavailable"
    degraded_items = {item["node_id"]: item for item in degraded["items"]}
    assert degraded_items["normal"]["operator"]["primary_reason"]["code"] == (
        "assessment_unavailable"
    )
    assert degraded_items["attention"]["operator"]["primary_reason"]["code"] == (
        "contact_stale"
    )
    assert degraded_items["attention"]["operator"]["secondary_reasons"][0][
        "code"
    ] == "assessment_unavailable"


def test_http_influx_error_payload_and_zero_expected_scope(tmp_path):
    db = database(tmp_path)
    fresh = iso(datetime.now(timezone.utc))
    add_node(db, "measured", last_seen=fresh)
    add_node(
        db,
        "camera-only",
        last_seen=fresh,
        config={
            "power_policy": "wired",
            "devices": {},
            "intervals": {},
            "camera": {"snapshot_interval": 60},
        },
    )
    app = FastAPI()
    app.state.db = db
    app.state.influxdb = FakeInflux(
        query_result={"results": [{"error": "simulated query failure"}]}
    )
    app.state.calibration_sessions = NoSessions()
    app.state.firmware_store = FakeFirmwareStore()
    app.include_router(fleet_router)

    with ASGITestClient(app) as client:
        response = client.get("/api/fleet")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["evidence"]["measurements"] == "unavailable"
    items = {item["node_id"]: item for item in payload["items"]}
    assert items["measured"]["operator"]["primary_reason"]["code"] == (
        "assessment_unavailable"
    )
    assert items["camera-only"]["operator"] == {
        "needs_attention": False,
        "primary_reason": None,
        "secondary_reasons": [],
    }


def test_http_invalid_present_firmware_manifest_fails_explicitly(tmp_path):
    db = database(tmp_path)
    add_node(db, "n1")
    artifact_dir = tmp_path / "firmware"
    artifact_dir.mkdir()
    (artifact_dir / "firmware.bin").write_bytes(b"present")
    (artifact_dir / "manifest.json").write_text("{malformed", encoding="utf-8")

    app = FastAPI()
    app.state.db = db
    app.state.influxdb = FakeInflux()
    app.state.calibration_sessions = NoSessions()
    app.state.firmware_store = FirmwareStore(str(artifact_dir))
    app.include_router(fleet_router)

    with ASGITestClient(app) as client:
        response = client.get("/api/fleet")

    assert response.status_code == 500
    assert '"firmware_artifact":"absent"' not in response.text
