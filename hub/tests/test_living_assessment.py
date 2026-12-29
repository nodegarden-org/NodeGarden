"""P6.2 O01. One fixed clock, real SQLite migrations and read models, no devices."""
from datetime import datetime

import pytest
from fastapi import FastAPI

import ota_operation_fixtures as ota
from nodegarden.alerts import api as alerts
from nodegarden.api import garden_health, gardens, nodes
from nodegarden.fleet.service import firmware_reasons
from nodegarden.liveness import inventory
from nodegarden.node_detail import service
from test_alert_lifecycle import add_rule, event, request_with, trigger
from test_journal_api import ASGITestClient
from test_node_detail_a1 import FakeInflux, Sessions, add_error
from test_overview_garden_health import add_config, add_garden, add_system

NOW = datetime.fromisoformat(ota.at(60))
MID = "water_temp_1"

# id, applied channels, O01 state (19 exercises transport loss in the browser too)
CASES = [
    ("01", "ok ok ok ok ok", "green"),
    ("02", "ok ok ok ok free", "green"),
    ("03", "ok free free free free", "green"),
    ("04", "free free", "neutral"),
    ("05", "", "neutral"),
    ("06", "waiting", "neutral"),
    ("07", "ok ok ok ok late", "amber"),
    ("08", "missing", "amber"),
    ("09", "ok ok ok ok critical", "red"),
    ("10", "warning critical", "red"),
    ("11", "lost", "red"),
    ("12", "reconnected", "red"),
    ("13", "recovered ok", "green"),
    ("14", "inactive ok", "green"),
    ("15", "inactive", "neutral"),
    ("16", "ok", "green"),
    ("17", "ok", "green"),
    ("18", "ok", "green"),
    ("19", "ok", "unavailable"),
    ("20", "ok failed", "amber"),
    ("21a", "ok waiting", "neutral"),
    ("21b", "ok raw", "neutral"),
    ("21c", "ok unknown", "neutral"),
    ("21d", "ok uncalibrated", "neutral"),
    ("21e", "ok no_anchor", "neutral"),
    ("24b", "lost", "red"),
    ("22", "ok", "amber"),
    ("23", "ok", "neutral"),
    ("24", "ok", "neutral"),
    ("25", "closed", "neutral"),
    ("27", "disabled", "neutral"),
    ("28", "cooldown", "red"),
    ("warning", "warning free", "amber"),
    ("both", "failed critical", "red"),
    ("gap", "lost ok", "red"),
    ("missing", "ok missing", "amber"),
    ("raw", "raw", "neutral"),
    ("scope", "wrong_scope", "neutral"),
]


def scenario(tmp_path, case):
    channels = next(row[1] for row in CASES if row[0] == case)
    db = ota.database(tmp_path)
    conn = db.get_connection()
    if case == "05":
        add_garden(db, "g1", "Garden")
        add_system(db, "s1", "g1", "Empty")
        return db, FakeInflux()
    ota.add_node(db)
    add_system(db, "s1", "g1", "Water")
    conn.execute("UPDATE nodes SET system_id='s1'")
    conn.execute("UPDATE node_runtime_state SET runtime_mode='continuous'")
    readings = []
    devices, intervals = {}, {}
    for index, channel in enumerate(channels.split(), 1):
        mid = f"water_temp_{index}"
        rule = f"limit-{index}"
        if channel == "inactive":
            # Removed from Applied. Even a historical sample is irrelevant.
            readings.append({"measurement_id": mid, "time": ota.at(-800)})
            continue
        devices[mid] = {"type": {
            "raw": "analog_soil", "uncalibrated": "analog_ph",
        }.get(channel, "ds18b20")}
        if channel != "unknown":
            intervals[mid] = 60
        if channel == "failed":
            add_error(db, mid, occurred_at=ota.at(20))
            continue
        if channel in ("missing", "waiting", "no_anchor"):
            continue
        if channel != "free":
            add_rule(
                db, rule_id=rule, measurement_id=mid, notify=False,
                scope_type="system", scope_id="elsewhere" if channel == "wrong_scope" else "s1",
                enabled=channel != "disabled", cooldown=600 if channel == "cooldown" else None,
            )
            conn.execute("UPDATE alert_rules SET name=?, severity=? WHERE alert_rule_id=?",
                         (f"High temperature {index}", "warning" if channel == "warning"
                          else "critical", rule))
        ts = ota.at(30)
        value = 7
        if channel in ("critical", "warning", "lost", "reconnected", "recovered", "closed", "cooldown"):
            value = 14
            ts = ota.at(-500) if channel in ("lost", "reconnected") else ota.NOW
            trigger(db, value, ts, measurement=mid)
            if channel == "closed":
                alerts.patch_rule(rule, alerts.PatchRuleRequest(enabled=False),
                                  request_with(None), db=db)
            if channel in ("recovered", "cooldown"):
                value, ts = 7, ota.at(15)
                trigger(db, value, ts, measurement=mid)
                if channel == "cooldown":
                    value, ts = 14, ota.at(20)
                    trigger(db, value, ts, measurement=mid)
            if channel == "reconnected":
                continue
        readings.append({"measurement_id": mid, "unit": "°C", "value": value,
                         "time": ota.at(-500) if channel == "late" else ts})
    add_config(db, "n1", devices, intervals)
    if "no_anchor" in channels:
        conn.execute("UPDATE node_config_state SET sync_status='pending_ack'")
    if "waiting" in channels:
        conn.execute("UPDATE node_config_state SET updated_at=?", (ota.NOW,))
    if "lost" in channels or case == "22":
        conn.execute("UPDATE node_runtime_state SET connectivity_status='offline', offline_since=?, last_seen_at=?",
                     (ota.NOW, ota.at(-500)))
    elif case == "23":
        conn.execute("UPDATE node_runtime_state SET connectivity_status='unknown'")
    elif case == "24":
        conn.execute("UPDATE node_runtime_state SET runtime_mode='safe_mode'")
    elif case == "16":
        conn.execute("""UPDATE node_runtime_state SET power_policy='battery',
                     runtime_mode='sleep_cycle', sleep_phase='sleeping'""")
        conn.execute("""UPDATE node_config_revisions SET payload_json =
                     json_set(payload_json, '$.power_policy', 'battery')""")
    elif case == "17":
        node = dict(conn.execute("SELECT * FROM node_runtime_state").fetchone())
        assert firmware_reasons(node, {"version": ota.TARGET_VERSION})
    elif case == "18":
        operation = ota.drive(db, "downloading")
        assert ota.op(db, operation)["state"] == "downloading"
    if case == "24b":
        conn.execute("UPDATE node_config_revisions SET payload_json='invalid'")
    return db, FakeInflux(readings)


def app_for(db, influx, monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(inventory, "datetime", Frozen)
    monkeypatch.setattr(service, "utc_now", lambda: NOW)
    monkeypatch.setattr(garden_health, "_now_iso", lambda: ota.at(60))
    app = FastAPI()
    app.state.db = db
    app.state.influxdb = influx
    app.state.calibration_sessions = Sessions()
    app.state.ws_manager = None
    for module in (garden_health, gardens, nodes, alerts):
        app.include_router(module.router)
    return app


def overview(conn, influx):
    data = inventory.build_expected_measurement_inventory(conn, influx, Sessions(), now=NOW)
    return garden_health.compute_garden_health(
        conn, data["items"], data["node_coverage"], contexts=data["contexts"]
    )


@pytest.mark.parametrize("case,channels,expected", CASES)
def test_living_contract(tmp_path, monkeypatch, case, channels, expected):
    db, influx = scenario(tmp_path, case)
    conn = db.get_connection()
    if case == "19":
        with ASGITestClient(app_for(db, influx, monkeypatch)) as client:
            assert client.get("/api/garden-health").json()["living"]["status"] == "green"
            influx.unavailable = True
            for path in ("garden-health", "nodes/n1/assessment", "nodes/n1/measurement-inventory"):
                assert client.get("/api/" + path).status_code == 503
        return
    before = conn.total_changes
    result = overview(conn, influx)
    garden = result["gardens"][0]
    system = garden["systems"][0]
    living = result["living"]
    assert living["status"] == expected
    assert living == garden["living"] == system["living"]
    if case == "05":
        return
    inv = service.build_measurement_inventory(
        conn, influx, Sessions(), "n1", generated_at=NOW
    ).response
    assessment = service.build_node_assessment(conn, influx, Sessions(), "n1", generated_at=NOW)
    assert living == system["nodes"][0]["living"] == inv.living.model_dump()
    assert inv.living == assessment.living
    assert conn.total_changes == before
    if case == "24b":
        assert inv.coverage.status == "unknown" and not inv.items
        assert living["open_alert_count"] == 1 and living["data_gap"]
        return
    assert len(inv.items) == len([c for c in channels.split() if c != "inactive"])
    for item, channel in zip(inv.items, (c for c in channels.split() if c != "inactive"), strict=True):
        if channel in ("free", "raw", "disabled", "waiting", "unknown"):
            assert item.living.status == "neutral"
        if channel == "ok" and case != "24":
            assert item.living.status == "green"
    if case in ("11", "12", "gap"):
        assert living["data_gap"] and living["open_alert_count"] == 1
        assert inv.items[0].open_episodes[0]["trigger_value"] == 14
        assert inv.items[0].state == "stale"
        if case == "12":
            assert inv.items[0].latest is None
    if case in ("13", "25", "28"):
        assert living["open_alert_count"] == 0
        assert event(db)[0]["closure_reason"] == (
            "rule_disabled" if case == "25" else "measurement_recovered"
        )


def test_both_hierarchy_paths_and_stacked_scopes(tmp_path):
    db, influx = scenario(tmp_path, "03")
    conn = db.get_connection()
    ota.add_node(db, "direct")
    add_config(db, "direct", {MID: {"type": "ds18b20"}})
    influx.readings.append({"node_id": "direct", "measurement_id": MID,
                            "time": ota.at(10), "value": 15})
    add_system(db, "empty", "g1", "Empty")
    add_garden(db, "other", "Other")
    assert overview(conn, influx)["living"]["status"] == "green"
    for scope, scope_id in (("garden", "g1"), ("node", "direct"), ("global", None)):
        add_rule(db, rule_id=scope, measurement_id=MID, scope_type=scope, scope_id=scope_id)
        result = overview(conn, influx)
        garden, other = sorted(result["gardens"], key=lambda g: g["garden_id"])
        direct = garden["unassigned_nodes"][0]
        assert result["living"] == garden["living"] == direct["living"]
        assert direct["living"]["status"] == "red"
        assert other["living"]["status"] == "neutral"
        assert {s["system_id"]: s["living"]["status"] for s in garden["systems"]} == {
            "s1": "green", "empty": "neutral",
        }
        conn.execute("UPDATE alert_rules SET enabled=0 WHERE alert_rule_id=?", (scope,))


def test_http_all_current_episodes_independent_of_history_page(tmp_path, monkeypatch):
    db, influx = scenario(tmp_path, "11")
    conn = db.get_connection()
    for i in range(205):
        add_rule(db, rule_id=f"other-{i}", measurement_id=MID, notify=False)
    conn.execute("UPDATE alert_rules SET severity='warning' WHERE alert_rule_id LIKE 'other-%'")
    conn.execute("""
        INSERT INTO alert_events (alert_event_id, alert_rule_id, node_id, measurement_id,
            alert_type, severity, title, lifecycle_status, triggered_at, last_triggered_at,
            created_at, generation_id)
        SELECT alert_rule_id, alert_rule_id, 'n1', measurement_id, 'threshold_breach',
               severity, name, 'open', ?, ?, ?, ?
        FROM alert_rules WHERE severity='warning' AND alert_rule_id LIKE 'other-%'
    """, (ota.NOW, ota.NOW, ota.NOW, ota.generation(db)))
    with ASGITestClient(app_for(db, influx, monkeypatch)) as client:
        page = client.get("/api/alerts/events?limit=200").json()
        assert page["has_more"] and len(page["items"]) == 200
        assert all(item["severity"] == "warning" for item in page["items"])
        health = client.get("/api/garden-health").json()
        snapshot = client.get("/api/nodes/n1").json()
        assessment = client.get("/api/nodes/n1/assessment").json()
        inv = client.get("/api/nodes/n1/measurement-inventory").json()
        assert health["living"] == assessment["living"] == inv["living"]
        assert snapshot["registration_id"] == inv["registration_id"] == assessment["registration_id"]
        assert inv["living"]["status"] == "red"
        assert inv["living"]["open_alert_count"] == 206
        assert len(inv["items"][0]["open_episodes"]) == 206
        assert inv["items"][0]["open_episodes"][0]["severity"] == "critical"
        assert all(key in health for key in ("health", "completeness", "status"))
        assert all(key in assessment for key in ("trust", "freshness", "completeness"))
        conn.execute("UPDATE nodes SET registration_generation='gen_replaced'")
        influx.readings.clear()
        replaced = client.get("/api/nodes/n1/measurement-inventory").json()
        assert replaced["registration_id"] != inv["registration_id"]
        assert replaced["living"]["open_alert_count"] == 0
        assert replaced["living"]["status"] == "neutral"
        assert client.get("/api/garden-health").json()["living"] == replaced["living"]


@pytest.mark.parametrize("mutation", [
    "UPDATE node_runtime_state SET runtime_mode='safe_mode'",
    "UPDATE node_config_state SET last_applied_config_version=NULL, "
    "confirmation_source=NULL, sync_status='unknown'",
    "UPDATE nodes SET registration_generation='gen_replaced'",
])
@pytest.mark.parametrize("path", [
    "garden-health", "nodes/n1/assessment", "nodes/n1/measurement-inventory",
])
def test_evidence_change_during_telemetry_read(tmp_path, monkeypatch, mutation, path):
    db, influx = scenario(tmp_path, "01")
    original = influx.query

    def change_context(query):
        result = original(query)
        db.get_connection().execute(mutation)
        return result

    influx.query = change_context
    with ASGITestClient(app_for(db, influx, monkeypatch)) as client:
        assert client.get("/api/" + path).status_code == 503


@pytest.mark.parametrize("original,changed,reason", [
    ("info", "critical", "threshold"),
    ("warning", "critical", "threshold"),
    ("critical", "warning", "open_alert"),
    ("critical", "critical", "open_alert"),
])
def test_severity_edit_preserves_episode_and_current_breach(tmp_path, original, changed, reason):
    from test_alert_lifecycle import RecordingNotifier

    db, influx = scenario(tmp_path, "19")
    conn = db.get_connection()
    conn.execute("UPDATE alert_rules SET threshold_value=30, severity=?, notify=1, "
                 "cooldown_seconds=600 WHERE alert_rule_id='limit-1'", (original,))
    add_rule(db, rule_id="other", measurement_id=MID, notify=False)
    conn.execute("UPDATE alert_rules SET threshold_value=45, severity='warning' "
                 "WHERE alert_rule_id='other'")
    recorder = RecordingNotifier()

    def sample(value, sec):
        influx.readings[0].update(value=value, time=ota.at(sec))
        trigger(db, value, ota.at(sec), measurement=MID, notifier=recorder)

    sample(37, 10)
    first, = event(db)
    assert overview(conn, influx)["living"]["status"] == {
        "info": "green", "warning": "amber", "critical": "red",
    }[original]
    alerts.patch_rule("limit-1", alerts.PatchRuleRequest(severity=changed),
                      request_with(None), db=db)
    for value in (37, 38):
        if value == 38:
            sample(value, 20)
        writes = conn.total_changes
        living = overview(conn, influx)["living"]
        inv = service.build_measurement_inventory(conn, influx, Sessions(), "n1", generated_at=NOW).response
        assert (living["status"], living["reason"]) == ("red", reason)
        assert inv.living.model_dump() == inv.items[0].living.model_dump() == living
        assert living["open_alert_count"] == int(original != "info")
        assert conn.total_changes == writes
        row, = event(db)
        assert row["alert_event_id"] == first["alert_event_id"]
        assert row["severity"] == original and row["trigger_value"] == value
        assert row["lifecycle_status"] == "open"
        assert [kind for kind, _ in recorder.calls] == ["triggered"]

    # LAST may be a buffered receipt without reliable time. A gap must not
    # erase a promoted, still-open breach or count Info as a second alert.
    influx.readings[0].update(value=23, time=ota.at(21))
    gap = overview(conn, influx)["living"]
    assert (gap["status"], gap["reason"]) == ("red", reason)
    assert gap["data_gap"] and gap["open_alert_count"] == int(original != "info")
    assert event(db)[0]["trigger_value"] == 38

    sample(23, 30)
    assert event(db)[0]["closure_reason"] == "measurement_recovered"
    assert overview(conn, influx)["living"]["status"] == "green"
    sample(38, 40)  # Within cooldown. A new episode and repeat delivery stay suppressed.
    living = overview(conn, influx)["living"]
    assert living["status"] == ("red" if changed == "critical" else "amber")
    assert living["reason"] == "threshold" and living["open_alert_count"] == 0
    assert len(event(db)) == 1
    assert [kind for kind, _ in recorder.calls] == ["triggered", "resolved"]


@pytest.mark.parametrize("operation", ["disabled", "deleted"])
def test_promoted_limit_administrative_closure(tmp_path, operation):
    db, influx = scenario(tmp_path, "19")
    db.get_connection().execute("UPDATE alert_rules SET severity='info'")
    trigger(db, 15, ota.at(30), measurement=MID)
    influx.readings[0]["value"] = 15
    alerts.patch_rule("limit-1", alerts.PatchRuleRequest(severity="critical"),
                      request_with(None), db=db)
    assert overview(db.get_connection(), influx)["living"]["status"] == "red"
    if operation == "deleted":
        alerts.delete_rule("limit-1", request_with(None), db=db)
    else:
        alerts.patch_rule("limit-1", alerts.PatchRuleRequest(enabled=False),
                          request_with(None), db=db)
    assert event(db)[0]["closure_reason"] == "rule_" + operation
    assert overview(db.get_connection(), influx)["living"]["reason"] == "no_limits"


@pytest.mark.parametrize("before,after", [("offline", "online"), ("online", "stale")])
def test_assessment_contact_change_during_read(tmp_path, before, after):
    db, influx = scenario(tmp_path, "19")
    conn = db.get_connection()
    sql = "UPDATE node_runtime_state SET connectivity_status=?, offline_since=?"
    conn.execute(sql, (before, ota.NOW if before == "offline" else None))
    query = influx.query

    def change_contact(statement):
        result = query(statement)
        conn.execute(sql, (after, None))
        return result

    influx.query = change_contact
    with pytest.raises(inventory.TelemetryUnavailableError):
        service.build_node_assessment(conn, influx, Sessions(), "n1", generated_at=NOW)
    settled = service.build_node_assessment(conn, influx, Sessions(), "n1", generated_at=NOW)
    assert settled.freshness.connectivity_status == after
    assert settled.living.status == ("green" if after == "online" else "amber")
