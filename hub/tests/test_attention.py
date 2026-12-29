"""P6.9 global attention. Real routers, migrated SQLite, synthetic telemetry."""

import sqlite3
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from fastapi import Response

from nodegarden.alerts import api as alerts
from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.api import journal
from test_alert_lifecycle import RecordingNotifier, RecordingWebSockets, add_rule
from test_journal_api import ASGITestClient
from test_living_assessment import app_for, scenario
from test_overview_garden_health import (
    SCALED_SOIL, add_config, add_garden, add_node, add_system, make_db,
)


ATTENTION = "/api/alerts/attention"
OPTIONS = "/api/alerts/rule-measurements"
NOW = "2026-10-27T12:00:00Z"
OPENED = "2026-10-15T12:00:00Z"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    db = make_db(tmp_path)
    add_garden(db, "g1", "Terrace")
    add_system(db, "s1", "g1", "Reservoir")
    add_node(db, "n1", "g1", system_id="s1")
    add_config(db, "n1", {"weather_1": {"type": "bme280"}})
    monkeypatch.setattr(journal, "_now_utc", lambda: NOW)
    # An unavailable Influx service must not be needed by either route.
    app = app_for(db, None, monkeypatch)
    app.state.settings = SimpleNamespace(tz="Europe/Berlin")
    app.include_router(journal.router)
    try:
        with ASGITestClient(app) as client:
            yield client, db, app
    finally:
        db.close()


HUMIDITY = dict(measurement_id="humidity_1", operator="gt", threshold_value=85,
                threshold_min=None, threshold_max=None)
WATER = dict(HUMIDITY, measurement_id="water_temp_1", threshold_value=26)
BAND = dict(HUMIDITY, operator="outside_range", threshold_value=None,
            threshold_min=40, threshold_max=80)


def create_limit(client, condition):
    response = client.post("/api/alerts/rules", json={
        **condition, "scope_type": "global", "severity": "critical", "name": "Limit",
    })
    assert response.status_code == 201
    return "/api/alerts/rules/" + response.json()["alert_rule_id"]


@pytest.mark.parametrize("original,current,draft,sample,unit", [
    (HUMIDITY, WATER, 78, 32, "°C"),
    (WATER, HUMIDITY, 24.8, 90, "%RH"),
])
def test_stale_threshold_preserves_episode_and_all_rule_fields(
    hub, original, current, draft, sample, unit,
):
    client, db, app = hub
    path = create_limit(client, original)
    result = client.patch(path, json={
        "measurement_id": current["measurement_id"], "threshold_value": current["threshold_value"],
        "expected_condition": original,
    })
    assert result.status_code == 200
    saved = result.json()
    assert all(saved[k] == v for k, v in current.items())
    ws = app.state.ws_manager = RecordingWebSockets()
    notifier = app.state.notifier = RecordingNotifier()
    evaluator = AlertEvaluator(db, ws, notifier)
    evaluator.evaluate_measurement("n1", current["measurement_id"], sample, OPENED, unit=unit)
    window = read(client)
    assert window["active"]["total"] == 1
    episode = window["active"]["items"][0]["alert_episode"]
    assert episode["severity"] == "critical"
    ws.calls.clear()
    notifier.calls.clear()
    conn = db.get_connection()
    version = conn.execute("PRAGMA data_version").fetchone()[0]
    for extra in ({}, {"enabled": False, "notify": False, "name": "Lost", "severity": "info"}):
        rejected = client.patch(path, json={
            **extra, "threshold_value": draft, "expected_condition": original,
        })
        assert rejected.status_code == 409
        assert client.get(path).json() == saved
        assert read(client) == window
        assert conn.execute("PRAGMA data_version").fetchone()[0] == version
        assert not ws.calls and not notifier.calls

    evaluator.evaluate_measurement("n1", current["measurement_id"], sample + 1, NOW, unit=unit)
    active = read(client)["active"]
    assert ids(active) == [episode["alert_event_id"]]
    assert active["items"][0]["alert_episode"]["trigger_value"] == sample + 1
    ws.calls.clear()
    accepted = client.patch(path, json={
        "threshold_value": current["threshold_value"] + 1, "expected_condition": current,
    })
    assert accepted.status_code == 200
    assert [name for _, name, _ in ws.calls] == ["alert_resolved", "alert_rule_updated"]
    assert ws.calls[0][2]["closure_reason"] == "rule_changed"


@pytest.mark.parametrize("original,first,second", [
    (HUMIDITY, {"threshold_value": 80}, {"threshold_value": 78}),
    (HUMIDITY, {"measurement_id": "water_temp_1"}, {"threshold_value": 78}),
    (HUMIDITY, BAND, {"threshold_value": 78}),
    (BAND, HUMIDITY, {"threshold_min": 50}),
    (BAND, {"operator": "inside_range"}, {"threshold_min": 50}),
    (BAND, {"threshold_min": 45}, {"threshold_max": 75}),
    (BAND, {"threshold_max": 75}, {"threshold_min": 45}),
])
def test_compare_entire_condition_before_merging_even_in_same_second(
    hub, monkeypatch, original, first, second,
):
    client, _, _ = hub
    monkeypatch.setattr(alerts, "_now", lambda: NOW)
    path = create_limit(client, original)
    saved = client.patch(path, json={**first, "expected_condition": original})
    assert saved.status_code == 200
    assert client.patch(path, json={**second, "expected_condition": original}).status_code == 409
    assert client.get(path).json() == saved.json()


def test_notify_and_condition_edits_are_independent(hub):
    client, _, _ = hub
    path = create_limit(client, HUMIDITY)
    first = client.patch(path, json={"threshold_value": 80, "expected_condition": HUMIDITY})
    assert first.status_code == 200
    notified = client.patch(path, json={"notify": False})
    assert notified.status_code == 200
    assert notified.json()["threshold_value"] == 80
    last = client.patch(path, json={
        "threshold_value": 79, "expected_condition": dict(HUMIDITY, threshold_value=80),
    })
    assert last.status_code == 200
    assert last.json()["threshold_value"] == 79 and not last.json()["notify"]


def test_condition_precondition_is_required_complete_and_valid(hub):
    client, _, _ = hub
    path = create_limit(client, HUMIDITY)
    before = client.get(path).json()
    for field, value in HUMIDITY.items():
        assert client.patch(path, json={field: value}).status_code == 422
        incomplete = {k: v for k, v in HUMIDITY.items() if k != field}
        assert client.patch(path, json={
            "threshold_value": 78, "expected_condition": incomplete,
        }).status_code == 422
    for invalid in (
        None, [], {}, dict(HUMIDITY, threshold_value=True), dict(HUMIDITY, threshold_value="85"),
        dict(HUMIDITY, measurement_id=" "), dict(HUMIDITY, operator="bad"),
        dict(HUMIDITY, threshold_min=1), dict(HUMIDITY, threshold_value=None),
        dict(BAND, threshold_max=40), dict(BAND, threshold_min=None), dict(BAND, notify=True),
    ):
        assert client.patch(path, json={
            "threshold_value": 78, "notify": False, "expected_condition": invalid,
        }).status_code == 422
    assert client.patch(path, json={"expected_condition": HUMIDITY}).status_code == 422
    assert client.get(path).json() == before


def insert(conn, key, end=None, start=OPENED):
    conn.execute(
        """INSERT INTO alert_events (
            alert_event_id, node_id, measurement_id, alert_type, severity, title,
            triggered_at, last_triggered_at, created_at, lifecycle_status,
            resolved_at, resolution_source, closure_reason
        ) VALUES (?, 'n1', ?, 'threshold_breach', 'warning', 'Too warm',
                  ?, ?, ?, ?, ?, ?, ?)""",
        (key, key, start, start, start, "resolved" if end else "open", end,
         "auto" if end else None, "measurement_recovered" if end else None),
    )


def read(client):
    result = client.get(ATTENTION)
    assert result.status_code == 200
    return result.json()


def ids(section):
    return [item["alert_episode"]["alert_event_id"] for item in section["items"]]


def test_complete_window_and_unchanged_history_cursor(hub):
    client, db, app = hub
    response = Response()
    alerts.attention(SimpleNamespace(app=app), response, db)
    assert response.headers["cache-control"] == "no-store"
    with db.transaction() as conn:
        insert(conn, "last", NOW, "2026-07-01T23:00:00Z")
        for i in range(201):
            insert(conn, f"old{i}", "2026-10-16T12:00:00Z")
        insert(conn, "boundary", "2026-10-20T12:00:00Z")
        insert(conn, "before", "2026-10-20T11:59:59Z")
        insert(conn, "fraction", "2026-10-20T11:59:59.999999Z")
    url = "/api/alerts/events?lifecycle_status=resolved&limit=200"
    first = client.get(url).json()
    assert first["has_more"] and len(first["items"]) == 200
    second = client.get(url + "&" + urlencode(first["next_cursor"])).json()
    assert second["items"][-1]["alert_event_id"] == "last"
    assert ids(read(client)["recent"]) == ["last", "boundary"]
    with db.transaction() as conn:
        for i in range(204):
            insert(conn, f"open{i:03}")
        for i in range(11):
            insert(conn, f"end{i:02}", "2026-10-22T12:00:00Z")
    before = [tuple(row) for row in conn.execute("SELECT * FROM alert_events")]
    data = read(client)
    assert data["hub_now"] == NOW and data["timezone"] == "Europe/Berlin"
    assert data["active"]["complete"] and data["active"]["total"] == 204
    assert ids(data["active"]) == [f"open{i:03}" for i in reversed(range(204))]
    assert data["recent"]["complete"] and data["recent"]["total"] == 13
    assert ids(data["recent"]) == ["last"] + [f"end{i:02}" for i in range(10, 1, -1)]
    assert data["recent"]["items"][0]["time"]["effective_date"] == "2026-07-02"
    assert before == [tuple(row) for row in conn.execute("SELECT * FROM alert_events")]
    app.state.settings.tz = "UTC"
    assert read(client)["recent"]["items"][0]["time"]["effective_date"] == "2026-07-01"


def test_partial_reads_preserve_independent_rows_and_totals(hub):
    client, db, _ = hub
    conn = db.get_connection()
    for key in ("a", "b"):
        insert(conn, key)
        insert(conn, "closed-" + key, NOW)
    good = read(client)
    conn.execute("UPDATE alert_events SET threshold_context_json='invalid' WHERE alert_event_id='b'")
    partial = read(client)
    assert not partial["active"]["complete"] and partial["active"]["total"] is None
    assert ids(partial["active"]) == ["a"] and partial["recent"] == good["recent"]
    conn.execute("UPDATE alert_events SET threshold_context_json=NULL")
    insert(conn, "future", "2026-10-27T12:00:01Z")
    insert(conn, "unknown", "not a date")
    insert(conn, "earlier", "2026-10-22T12:00:00.000001+00:00")
    insert(conn, "later", "2026-10-22T14:00:00.000002+02:00")
    partial = read(client)
    assert not partial["recent"]["complete"] and partial["recent"]["total"] is None
    assert ids(partial["recent"]) == ["closed-b", "closed-a", "later", "earlier"]
    assert partial["active"] == good["active"]
    conn.execute("ALTER TABLE alert_events RENAME TO suspended")
    missing = read(client)
    assert missing["attention_revision"] is None
    assert missing["recent"] == missing["active"] == {"total": None, "items": [], "complete": False}


def test_concurrent_closure_is_one_transition(hub, monkeypatch):
    client, db, _ = hub
    writer = db.get_connection()
    insert(writer, "open")
    before = read(client)
    original = journal._recent_closures

    def close_during_read(conn, *args):
        assert writer is not conn and conn.in_transaction
        writer.execute(
            """UPDATE alert_events SET lifecycle_status='resolved', resolved_at=?,
                      resolution_source='auto', closure_reason='measurement_recovered'
               WHERE alert_event_id='open'""", (NOW,),
        )
        return original(conn, *args)

    with monkeypatch.context() as patch:
        patch.setattr(journal, "_recent_closures", close_during_read)
        assert read(client) == before
    after = read(client)
    assert ids(after["active"]) == [] and ids(after["recent"]) == ["open"]
    assert before["attention_revision"] != after["attention_revision"]


def test_applied_binding_and_historical_unit_are_separate(hub):
    client, db, _ = hub
    add_rule(db, measurement_id="air_temp_1")
    evaluator = AlertEvaluator(db)
    evaluator.evaluate_measurement("n1", "air_temp_1", 15, OPENED, unit="°C")
    first = read(client)
    evaluator.evaluate_measurement("n1", "air_temp_1", 17, NOW, unit="°C")
    second = read(client)
    assert first["attention_revision"] != second["attention_revision"]
    assert ids(first["active"]) == ids(second["active"])
    item, = second["active"]["items"]
    episode = item["alert_episode"]
    assert (episode["trigger_value"], episode["opening_value"]) == (17, 15)
    assert (episode["last_triggered_at"], episode["triggered_at"]) == (NOW, OPENED)
    assert episode.pop("unit_snapshot") == "°C"
    day = item["time"]["effective_date"]
    assert [item] == client.get(
        f"/api/journal/items?date_from={day}&date_to={day}&event_type=alerts"
    ).json()["items"]
    assert second["verified_measurements"] == {
        episode["alert_event_id"]: {"display_name": "Air temperature", "semantic_type": "temperature"}
    }
    conn = db.get_connection()
    conn.execute("UPDATE node_config_revisions SET payload_json='{}'")
    assert not read(client)["verified_measurements"]
    conn.execute("UPDATE nodes SET system_id=NULL")
    moved = read(client)
    moved_episode = moved["active"]["items"][0]["alert_episode"]
    assert moved_episode["unit_snapshot"] == "°C" and moved_episode["binding"] is None
    assert moved["attention_revision"] != second["attention_revision"]
    conn.execute("UPDATE nodes SET registration_generation='new'")
    replaced = read(client)
    assert replaced["active"]["items"][0]["context"]["node"]["availability"] == "deleted"
    assert not replaced["verified_measurements"]
    assert replaced["attention_revision"] != moved["attention_revision"]


def test_many_rules_on_one_node_use_one_inventory_key_and_reject_duplicate_outputs(hub):
    _, db, app = hub
    for i in range(204):
        add_rule(db, rule_id=f"limit-{i}", measurement_id="air_temp_1")
    AlertEvaluator(db).evaluate_measurement("n1", "air_temp_1", 15, OPENED, unit="°C")
    conn = db.get_connection()
    conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 1)
    result = alerts.attention(SimpleNamespace(app=app), Response(), db)
    assert result["active"]["total"] == len(result["verified_measurements"]) == 204
    # Each of these physical devices would publish air_temp_1.
    conn.execute(
        """UPDATE node_config_revisions SET payload_json =
           '{"devices":{"weather_1":{"type":"bme280"},"duplicate_1":{"type":"bmp280"}}}'"""
    )
    assert not alerts.attention(SimpleNamespace(app=app), Response(), db)["verified_measurements"]
    assert alerts.rule_measurements(Response(), "global", db=db) == {
        "items": [], "unknown_config_node_count": 1,
    }


def test_removed_during_telemetry_cannot_certify_the_new_inventory(tmp_path, monkeypatch):
    db, influx = scenario(tmp_path, "01")
    original = influx.query

    def remove_during_read(query):
        response = original(query)
        db.get_connection().execute(
            """UPDATE nodes SET removed_at=?, name=NULL, garden_id=NULL,
                      system_id=NULL, provisioning_state='discovered' WHERE node_id='n1'""",
            (NOW,),
        )
        return response

    influx.query = remove_during_read
    try:
        with ASGITestClient(app_for(db, influx, monkeypatch)) as client:
            assert client.get("/api/garden-health").status_code == 503
    finally:
        db.close()


@pytest.mark.parametrize(("case", "reason"), [
    ("04", "no_limits"), ("08", "overdue"), ("11", "open_alert"), ("22", "offline"),
])
def test_revision_matches_o01_without_evaluating_in_the_history_read(tmp_path, monkeypatch, case, reason):
    db, influx = scenario(tmp_path, case)
    app = app_for(db, influx, monkeypatch)
    app.state.settings = SimpleNamespace(tz="Europe/Berlin")
    monkeypatch.setattr(journal, "_now_utc", lambda: "2026-10-30T10:01:00Z")
    try:
        with ASGITestClient(app) as client:
            health = client.get("/api/garden-health").json()
            assert health["living"]["reason"] == reason
            node = health["gardens"][0]["systems"][0]["nodes"][0]
            assert node["registration_id"] == client.get("/api/nodes/n1").json()["registration_id"]
            if case == "11":
                assert health["living"]["status"] == "red" and health["living"]["data_gap"]
            influx.unavailable = True
            window = read(client)
            assert window["attention_revision"] == health["attention_revision"]
            assert window["active"]["total"] == int(case == "11")
            add_rule(db, measurement_id="water_temp_1")
            assert read(client)["attention_revision"] != health["attention_revision"]
    finally:
        db.close()


def test_guided_measurements_follow_preview_scope_without_inventing_units(hub):
    client, db, _ = hub
    add_garden(db, "g2", "Yard")
    for node in ("n2", "n3", "unknown"):
        add_node(db, node, "g2")
    add_config(db, "n2", {"soil_1": SCALED_SOIL})
    add_config(db, "n3", {"soil_1": {"type": "analog_soil"}})
    global_scope = client.get(OPTIONS + "?scope_type=global").json()
    assert global_scope["unknown_config_node_count"] == 1
    soil = [row for row in global_scope["items"] if row["measurement_id"] == "soil_1"]
    assert [(row["node_id"], row["unit"]) for row in soil] == [("n2", "%"), ("n3", None)]
    for kind, key in (("garden", "g1"), ("system", "s1"), ("node", "n1")):
        data = client.get(f"{OPTIONS}?scope_type={kind}&scope_id={key}").json()
        assert data["unknown_config_node_count"] == 0
        assert {row["measurement_id"] for row in data["items"]} == {
            "air_temp_1", "humidity_1", "pressure_1",
        }
        assert all(row["node_name"] == "n1" for row in data["items"])
    assert client.get(OPTIONS + "?scope_type=global&scope_id=g1").status_code == 422
    assert client.get(OPTIONS + "?scope_type=garden&scope_id=missing").status_code == 422


def test_info_and_delivery_cannot_supply_action(tmp_path, monkeypatch):
    db, influx = scenario(tmp_path, "04")
    app = app_for(db, influx, monkeypatch)
    app.state.settings = SimpleNamespace(tz="UTC")
    monkeypatch.setattr(journal, "_now_utc", lambda: "2026-10-30T10:01:00Z")
    add_rule(db, measurement_id="water_temp_1")
    db.get_connection().execute("UPDATE alert_rules SET severity='info', threshold_value=5")
    AlertEvaluator(db).evaluate_measurement("n1", "water_temp_1", 7, "2026-10-30T10:00:30Z", unit="°C")
    try:
        with ASGITestClient(app) as client:
            window = read(client)
            assert window["active"]["total"] == 1
            assert window["active"]["items"][0]["alert_episode"]["severity"] == "info"
            health = client.get("/api/garden-health").json()
            assert health["attention_revision"] == window["attention_revision"]
            assert health["living"]["status"] == "neutral"
            assert health["living"]["open_alert_count"] == 0
            assert client.patch("/api/alerts/rules/r1", json={"notify": False}).status_code == 200
            assert read(client) == window
    finally:
        db.close()
