"""Persistent Journal contracts across day boundaries, concurrent writers and upgrades."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest

from nodegarden.api import nodes
from nodegarden.api.errors import install_error_handlers
from nodegarden.init import migrate
from test_journal_api import ASGITestClient, assert_error, create_app, payload, seed_context

BASE = "/api/journal"
ENTRIES = BASE + "/entries"
CLOCK = BASE + "/state?include_clock=true"


@pytest.fixture
def hub(tmp_path):
    path = str(tmp_path / "journal.db")
    migrate.run_migrations(path)
    app, db = create_app(path)
    install_error_handlers(app)
    app.include_router(nodes.router)
    seed_context(db)
    try:
        with ASGITestClient(app) as client:
            yield client, db
    finally:
        db.close()


def window(client, day, *, endpoint="items", filters=""):
    response = client.get(f"{BASE}/{endpoint}?date_from={day}&date_to={day}{filters}")
    assert response.status_code == 200
    return response.json()


def test_projection_clock_filters_original_detail_and_sparse_edit(hub):
    client, _ = hub
    state = client.get(BASE + "/state").json()
    assert set(state) == {"timezone", "today", "has_any_items", "sources"}
    clock = client.get(CLOCK).json()
    assert clock["has_history"] is False
    assert datetime.fromisoformat(clock["hub_now"]).date().isoformat() == clock["today"]
    assert datetime.fromisoformat(clock["hub_now"]).utcoffset() is not None
    new = payload("midnight", day="2024-03-01", time="00:12", body="x" * 310,
                  scope_type="garden", scope_id="g_a")
    new["effective"]["timezone"] = "Europe/Berlin"
    original = client.post(ENTRIES, json=new).json()
    item_id = original["item_id"]
    plain = client.post(ENTRIES, json=payload("date", day="2024-03-01")).json()
    assert [x["item_id"] for x in window(client, "2024-03-01")["items"]] == [item_id, plain["item_id"]]
    client.app.state.settings.tz = "UTC"
    leap = window(client, "2024-02-29", filters="&garden_id=g_a")
    assert leap["counts_by_date"] == {"2024-02-29": 1}
    row, = leap["items"]
    assert row["time"]["effective_at"] == "2024-02-29T23:12+00:00"
    assert "body" not in row and row["body_preview"] == "x" * 240
    assert window(client, "2024-03-01")["items"][0]["item_id"] == plain["item_id"]
    for query in ("&garden_id=g_b", "&subtype=care"):
        assert not window(client, "2024-02-29", filters=query)["items"]
    options = window(client, "2024-02-29", endpoint="filter-options")
    assert options["timezone"] == "UTC"
    assert [o["entity_id"] for o in options["gardens"]] == ["g_a"]
    assert not window(client, "2024-03-01", endpoint="filter-options")["gardens"]
    assert client.get(BASE + "/items/" + item_id).json() == original
    assert client.post(ENTRIES, json=new).json() == original
    assert_error(client.post(ENTRIES, json=dict(new, client_request_id="other")), 409, "timezone_changed")
    url = ENTRIES + "/" + item_id
    after = client.patch(url, json=dict(expected_revision=1, body="updated")).json()
    assert after["time"] == original["time"] and after["context"] == original["context"]
    assert_error(client.patch(url, json=dict(expected_revision=2, effective=new["effective"])),
                 409, "timezone_changed")
    cleared = client.patch(url, json=dict(expected_revision=2, effective=dict(
        date="2024-03-01", time=None, timezone="UTC"))).json()
    assert cleared["time"]["effective_at"] is None and cleared["time"]["precision"] == "date"


@pytest.mark.parametrize("source, target, date, projected, clock", [
    ("Pacific/Kiritimati", "Pacific/Pago_Pago", "2024-06-01", "2024-05-30", "23:12"),
    ("Europe/Berlin", "UTC", "2024-07-01", "2024-06-30", "22:12"),
])
def test_date_line_and_summer_time(hub, source, target, date, projected, clock):
    client, _ = hub
    client.app.state.settings.tz = source
    original = client.post(ENTRIES, json=payload("timed", day=date, time="00:12")).json()
    client.app.state.settings.tz = target
    row, = window(client, projected)["items"]
    assert row["time"]["effective_at"].startswith(projected + "T" + clock)
    assert row["time"]["timezone"] == target
    assert client.get(BASE + "/items/" + row["item_id"]).json() == original


def test_validation_errors_never_echo_a_draft(hub):
    client, _ = hub
    result = client.post(ENTRIES, json={"body": "private draft"})
    assert result.status_code == 422 and "private draft" not in result.text
    result = client.post(ENTRIES, json=payload("too-long", body="private draft" * 2000))
    assert result.status_code == 422 and "private draft" not in result.text


def test_hub_clock_offset_selects_second_occurrence_of_repeated_minute(hub):
    client, _ = hub
    new = payload("repeat", day="2024-10-27", time="02:12")
    new["effective"].update(timezone="Europe/Berlin", offset="+01:00")
    saved = client.post(ENTRIES, json=new).json()
    assert saved["time"]["effective_at"] == "2024-10-27T02:12+01:00"
    new["effective"]["offset"] = "+02:00"
    assert_error(client.post(ENTRIES, json=new), 409, "idempotency_key_reused")
    new["effective"]["offset"] = "-01:00"
    assert_error(client.post(ENTRIES, json=dict(new, client_request_id="wrong")),
                 422, "invalid_effective_time")


def test_dst_gap_and_clock_order_across_repeat_hour(hub):
    client, _ = hub
    response = client.post(ENTRIES, json=payload("gap", day="2024-03-31", time="02:55"))
    assert_error(response, 422, "invalid_effective_time")
    day = "2024-10-27"
    client.app.state.settings.tz = "UTC"
    for key, time in [("after", "01:10"), ("before", "00:50")]:
        assert client.post(ENTRIES, json=payload(key, day=day, time=time)).status_code == 201
    client.app.state.settings.tz = "Europe/Berlin"
    assert [i["time"]["effective_at"] for i in window(client, day)["items"]] == [
        day + "T02:50+02:00", day + "T02:10+01:00",
    ]


def race(first, second):
    ready = Barrier(2)

    def execute(fn):
        ready.wait(timeout=5)
        return fn()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(execute, (first, second)))


def test_simultaneous_create_recovery_concurrent_patch_and_revision_delete(hub):
    client, db = hub
    lookup = BASE + "/requests/unique"
    assert client.get(lookup).status_code == 404

    def create():
        return client.post(ENTRIES, json=payload("unique"))

    attempts = race(create, create)
    assert sorted(a.status_code for a in attempts) == [200, 201]
    original = client.get(lookup).json()
    assert attempts[0].json() == attempts[1].json() == original
    url = ENTRIES + "/" + original["item_id"]

    def edit(text):
        return client.patch(url, json=dict(expected_revision=1, body=text))

    attempts = race(lambda: edit("one"), lambda: edit("two"))
    assert sorted(a.status_code for a in attempts) == [200, 409]
    latest = next(a.json() for a in attempts if a.status_code == 200)
    assert latest["revision"] == 2
    assert client.delete(url + "?expected_revision=0").status_code == 422
    stale = client.delete(url + "?expected_revision=1")
    assert_error(stale, 409, "edit_conflict")
    assert stale.json()["detail"]["current_revision"] == 2
    assert client.get(lookup).json() == latest
    assert client.delete(url + "?expected_revision=2").status_code == 204
    assert client.delete(url + "?expected_revision=2").status_code == 404
    assert_error(client.get(lookup), 410, "entry_deleted")
    assert_error(create(), 410, "entry_deleted")
    state = client.get(CLOCK).json()
    assert state["has_any_items"] is False and state["has_history"] is True
    conn = db.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0] == 0
    assert tuple(conn.execute("SELECT * FROM journal_deleted_requests").fetchone()) == ("unique",)


def test_registration_guard_lookup_and_distinct_historical_options(hub):
    client, db = hub

    def registration():
        nodes = client.get("/api/nodes").json()["items"]
        return next(n["registration_id"] for n in nodes if n["node_id"] == "n_full")

    new = payload("identity", scope_type="node", scope_id="n_full")
    original = registration()
    new["scope"]["expected_registration_id"] = original
    old = client.post(ENTRIES, json=new).json()
    conn = db.get_connection()
    conn.execute("UPDATE nodes SET registration_generation='next', name='New' WHERE node_id='n_full'")
    assert_error(client.post(ENTRIES, json=dict(new, client_request_id="draft")),
                 409, "registration_changed")
    recovered = client.post(ENTRIES, json=new).json()
    assert recovered["item_id"] == old["item_id"]
    node = recovered["context"]["node"]
    assert node["registration_id"] == original and node["availability"] == "deleted"
    assert node["snapshot_name"] == "Node Full" and node["current_name"] is None
    replacement = registration()
    new["scope"]["expected_registration_id"] = replacement
    assert_error(client.post(ENTRIES, json=new), 409, "idempotency_key_reused")
    new["client_request_id"] = "explicit"
    assert client.post(ENTRIES, json=new).status_code == 201
    options = window(client, "2020-01-02", endpoint="filter-options")["nodes"]
    assert {o["registration_id"] for o in options} == {original, replacement}
    url = ENTRIES + "/" + old["item_id"]
    assert client.patch(url, json=dict(expected_revision=1, body="kept")).json()["context"]["node"] == node
    changed = client.patch(url, json=dict(expected_revision=2, scope=new["scope"])).json()
    assert changed["context"]["node"]["registration_id"] == replacement


def test_upgrade_023_unknown_history_restart_and_restore(tmp_path, monkeypatch):
    path = str(tmp_path / "prior.db")
    backup = str(tmp_path / "backup.db")
    preceding = [(v, p) for v, p in migrate._discover_migrations() if v < 24]
    with monkeypatch.context() as sandbox:
        sandbox.setattr(migrate, "_discover_migrations", lambda: preceding)
        migrate.run_migrations(path)
    with sqlite3.connect(path) as source, sqlite3.connect(backup) as target:
        source.backup(target)
    source.close()
    target.close()
    migrate.run_migrations(path)
    migrate.run_migrations(path)
    app, db = create_app(path)
    try:
        with ASGITestClient(app) as client:
            assert client.get(CLOCK).json()["has_history"] is None
            saved = client.post(ENTRIES, json=payload("post-upgrade")).json()
            assert client.delete(ENTRIES + "/" + saved["item_id"]).status_code == 204
    finally:
        db.close()
    migrate.run_migrations(path)
    app, db = create_app(path)
    try:
        with ASGITestClient(app) as client:
            assert client.get(CLOCK).json()["has_history"] is True
            assert_error(client.post(ENTRIES, json=payload("post-upgrade")), 410, "entry_deleted")
    finally:
        db.close()
    # Explicit restore to an isolated file. Post-upgrade writes are lost.
    with sqlite3.connect(backup) as source, sqlite3.connect(tmp_path / "restore.db") as restored:
        source.backup(restored)
        assert restored.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 23
        assert restored.execute("SELECT COUNT(*) FROM journal_entries").fetchone()[0] == 0
        assert restored.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    source.close()
    restored.close()


def test_unknown_alert_source_cannot_claim_a_fresh_journal(hub):
    client, db = hub
    conn = db.get_connection()
    conn.execute("ALTER TABLE alert_events RENAME TO suspended")
    state = client.get(CLOCK).json()
    assert state["sources"]["alerts"] == "unavailable"
    assert state["has_any_items"] is False and state["has_history"] is None
    assert client.post(ENTRIES, json=payload("offline")).status_code == 201
    assert client.get(CLOCK).json()["has_history"] is True
    assert window(client, "2020-01-02")["counts_by_date"] == {"2020-01-02": 1}
    conn.execute("ALTER TABLE suspended RENAME TO alert_events")
    assert client.get(CLOCK).json()["sources"]["alerts"] == "available"


def test_populated_023_and_failed_migration_leave_original_rows_intact(tmp_path, monkeypatch):
    path = str(tmp_path / "upgrade.db")
    migrations = migrate._discover_migrations()
    previous = [(v, p) for v, p in migrations if v < 24]
    with monkeypatch.context() as sandbox:
        sandbox.setattr(migrate, "_discover_migrations", lambda: previous)
        migrate.run_migrations(path)
    _, db = create_app(path)
    seed_context(db)
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO alert_events (
            alert_event_id, node_id, measurement_id, alert_type, severity, title,
            triggered_at, last_triggered_at, trigger_value, created_at
        ) VALUES ('episode', 'n_full', 'ph', 'threshold_breach', 'warning', 'High pH',
                  '2020-01-02T06:00:00Z', '2020-01-02T07:00:00Z', 8, '2020-01-02T06:00:00Z')"""
    )
    conn.execute(
        """INSERT INTO journal_entries (
            entry_id, client_request_id, request_fingerprint, subtype, title, body, effective_date,
            time_precision, timezone, scope_type, created_at, updated_at
        ) VALUES ('je_original', 'old-key', 'old-fp', 'note', 'Preserved', 'Original',
                  '2020-01-02', 'date', 'Europe/Berlin', 'global',
                  '2020-01-02T07:00:00Z', '2020-01-02T07:00:00Z')"""
    )
    original = tuple(conn.execute("SELECT * FROM journal_entries").fetchone())
    event = tuple(conn.execute("SELECT * FROM alert_events").fetchone())
    db.close()
    # Inject a failure after the actual DDL. The runner must roll back both
    # the migration and its schema-version record before a successful retry.
    bad = tmp_path / "024_broken.sql"
    bad.write_text(dict(migrations)[24].read_text() + "\nSELECT * FROM absent_table;\n")
    with monkeypatch.context() as sandbox:
        sandbox.setattr(migrate, "_discover_migrations", lambda: [*previous, (24, bad)])
        with pytest.raises(sqlite3.OperationalError, match="absent_table"):
            migrate.run_migrations(path)
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 23
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='journal_history'").fetchone()
    assert conn.execute("SELECT * FROM alert_events").fetchone() == event
    conn.close()
    migrate.run_migrations(path)
    migrate.run_migrations(path)
    app, db = create_app(path)
    try:
        conn = db.get_connection()
        assert tuple(conn.execute("SELECT * FROM journal_entries").fetchone()) == original
        assert tuple(conn.execute("SELECT * FROM alert_events").fetchone())[:len(event)] == event
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        with ASGITestClient(app) as client:
            assert client.get(CLOCK).json()["has_history"] is True
            assert client.get(BASE + "/requests/old-key").json()["body"] == "Original"
            episode, entry = window(client, "2020-01-02")["items"]
            assert episode["context"]["garden"] is None and episode["context"]["system"] is None
            assert episode["alert_episode"]["binding"] is None
            assert episode["alert_episode"]["opening_value"] is None
            assert episode["alert_episode"]["trigger_value"] == 8
            assert entry["item_id"] == "je_original"
    finally:
        db.close()
