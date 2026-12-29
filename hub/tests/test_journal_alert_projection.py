"""Journal's read-only projection of authoritative Alert Episodes."""

from types import SimpleNamespace

import pytest

from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.api.journal import list_items
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations


NOW = "2026-08-10T20:00:00Z"


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "journal-alerts.db")
    run_migrations(path)
    database = SQLiteManager(path)
    conn = database.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Greenhouse', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        "INSERT INTO systems VALUES ('s1', 'g1', 'Nutrient loop', ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, system_id, provisioning_state,
            discovered_at, created_at, updated_at
        ) VALUES ('n1', 'Reservoir', 'g1', 's1', 'provisioned', ?, ?, ?)
        """,
        (NOW, NOW, NOW),
    )
    conn.execute(
        """
        INSERT INTO alert_rules (
            alert_rule_id, name, measurement_id, severity, operator,
            threshold_value, scope_type, enabled, notify, created_at, updated_at
        ) VALUES (
            'r1', 'EC minimum', 'ec_1', 'critical', 'lt', 1.2,
            'global', 1, 0, ?, ?
        )
        """,
        (NOW, NOW),
    )
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='n1'"
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO journal_entries (
            entry_id, client_request_id, request_fingerprint, subtype, title,
            body, effective_date, effective_at, time_precision, timezone,
            scope_type, scope_id_snapshot, garden_id_snapshot,
            garden_name_snapshot, system_id_snapshot, system_name_snapshot,
            node_id_snapshot, node_name_snapshot, node_generation_snapshot,
            revision, created_at, updated_at
        ) VALUES (
            'je_manual', 'request-manual', 'fingerprint', 'care',
            'Changed nutrients', 'Fresh solution', '2026-08-10', NULL,
            'date', 'Europe/Berlin', 'node', 'n1', 'g1', 'Greenhouse',
            's1', 'Nutrient loop', 'n1', 'Reservoir', ?, 1, ?, ?
        )
        """,
        (generation, NOW, NOW),
    )
    yield database
    database.close()


def _request():
    state = SimpleNamespace(settings=SimpleNamespace(tz="Europe/Berlin"))
    return SimpleNamespace(app=SimpleNamespace(state=state))


def _items(db, *, event_type=None, garden_id=None, system_id=None, node_id=None,
           date_from="2026-08-10", date_to="2026-08-16"):
    return list_items(
        _request(),
        date_from=date_from,
        date_to=date_to,
        garden_id=garden_id,
        system_id=system_id,
        node_id=node_id,
        subtype=None,
        event_type=event_type,
        db=db,
    )


def _trigger(db, value, timestamp):
    AlertEvaluator(db).evaluate_measurement("n1", "ec_1", value, timestamp)


def test_manual_and_multi_day_episode_share_start_day_without_duplicate(db):
    # Monday 23:00 local opens one Episode; Tuesday's repeated bad reading only
    # updates last_triggered_at; Wednesday 09:00 local closes it.
    _trigger(db, 1.0, "2026-08-10T21:00:00Z")
    _trigger(db, 0.9, "2026-08-11T07:00:00Z")
    _trigger(db, 1.3, "2026-08-12T07:00:00Z")

    result = _items(db)
    assert result["sources"] == {"manual": "available", "alerts": "available"}
    # Canonical order: the timed Episode sits on the day's clock, the
    # date-only manual entry follows it.
    assert [item["item_type"] for item in result["items"]] == ["alert", "entry"]
    alert = result["items"][0]
    assert alert["item_id"].startswith("alert:")
    assert alert["time"]["effective_date"] == "2026-08-10"
    assert alert["time"]["effective_at"] == "2026-08-10T23:00:00+02:00"
    assert alert["time"]["end_at"] == "2026-08-12T09:00:00+02:00"
    assert alert["alert_episode"]["triggered_at"] == "2026-08-10T21:00:00Z"
    assert alert["alert_episode"]["last_triggered_at"] == "2026-08-11T07:00:00Z"
    assert alert["alert_episode"]["closure_reason"] == "measurement_recovered"
    assert len([item for item in result["items"] if item["item_type"] == "alert"]) == 1
    assert result["counts_by_date"] == {"2026-08-10": 2}


def test_open_admin_closure_filters_context_and_old_range_reachability(db):
    _trigger(db, 1.0, "2026-08-10T21:00:00Z")
    opened = _items(db, event_type="alerts")["items"][0]
    assert opened["alert_episode"]["lifecycle_status"] == "open"
    assert opened["time"]["end_at"] is None

    conn = db.get_connection()
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='n1'"
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO alert_events (
            alert_event_id, alert_rule_id, node_id, measurement_id,
            alert_type, severity, title, lifecycle_status, resolution_source,
            closure_reason, triggered_at, last_triggered_at, resolved_at,
            created_at, generation_id, rule_name_snapshot
        ) VALUES (
            'ae_admin', 'r1', 'n1', 'ec_1', 'threshold_breach', 'warning',
            'EC rule retired', 'resolved', 'auto', 'rule_disabled',
            '2026-07-01T08:00:00Z', '2026-07-01T08:00:00Z',
            '2026-07-01T09:00:00Z', '2026-07-01T08:00:00Z', ?, 'EC minimum'
        )
        """,
        (generation,),
    )

    assert [item["item_type"] for item in _items(db, event_type="manual")["items"]] == ["entry"]
    assert all(item["item_type"] == "alert" for item in _items(db, event_type="alerts")["items"])
    for filter_name, filter_value in (
        ("garden_id", "g1"), ("system_id", "s1"), ("node_id", "n1")
    ):
        assert len(_items(db, event_type="alerts", **{filter_name: filter_value})["items"]) == 1
        assert _items(db, event_type="alerts", **{filter_name: "missing"})["items"] == []

    older = _items(
        db,
        event_type="alerts",
        date_from="2026-07-01",
        date_to="2026-07-31",
    )
    assert [item["alert_episode"]["closure_reason"] for item in older["items"]] == [
        "rule_disabled"
    ]


def test_unavailable_alert_source_keeps_manual_journal(db):
    db.get_connection().execute("DROP TABLE alert_events")

    result = _items(db)
    assert [item["item_id"] for item in result["items"]] == ["je_manual"]
    assert result["sources"] == {"manual": "available", "alerts": "unavailable"}


def _configure_channel(db):
    conn = db.get_connection()
    conn.execute(
        """UPDATE alert_rules SET name='Minimum', measurement_id='air_temp_1',
                  threshold_value=20.2 WHERE alert_rule_id='r1'"""
    )
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at)
           VALUES ('n1', 1, '{"devices":{"weather_1":{"type":"bme280"}}}', 'onboarding', ?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT INTO node_config_state (
               node_id, desired_config_version, last_applied_config_version,
               sync_status, confirmation_source, created_at, updated_at
           ) VALUES ('n1', 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
        (NOW, NOW),
    )
    return conn


def _breach(db, stamp="2026-08-10T21:00:00Z", value=19.8, **kwargs):
    AlertEvaluator(db).evaluate_measurement(
        "n1", "air_temp_1", value, stamp, **{"unit": "°C", **kwargs}
    )
    return _items(db, event_type="alerts")["items"][0]


def test_history_is_captured_at_opening_not_reconstructed_on_move_or_retrigger(db):
    conn = _configure_channel(db)
    original = _breach(db)
    bound = original["alert_episode"]["binding"]
    assert bound == {
        "registration_id": original["context"]["node"]["registration_id"],
        "applied_version": 1,
        "device_id": "weather_1",
        "measurement_id": "air_temp_1",
        "unit": "°C",
    }
    conn.execute("UPDATE systems SET name='Renamed'")
    conn.execute("UPDATE alert_rules SET name='Revised'")
    later = _breach(db, "2026-08-11T00:50:00Z", value=18.2)
    episode = later["alert_episode"]
    assert episode["binding"] == bound
    assert episode["trigger_value"] == 18.2 and episode["opening_value"] == 19.8
    assert episode["rule_name"] == "Minimum"
    assert episode["threshold_context"] == {"operator": "lt", "threshold_value": 20.2}
    assert later["context"]["system"]["current_name"] == "Renamed"
    assert later["context"]["system"]["snapshot_name"] == "Nutrient loop"
    conn.execute("INSERT INTO gardens VALUES ('g2','Other',NULL,0,?,?)", (NOW, NOW))
    conn.execute("UPDATE nodes SET system_id=NULL, garden_id='g2', name='Moved'")
    assert not _items(db, event_type="alerts", garden_id="g2")["items"]
    moved, = _items(db, event_type="alerts", garden_id="g1")["items"]
    assert moved["context"]["garden"]["snapshot_name"] == "Greenhouse"
    assert moved["context"]["node"]["snapshot_name"] == "Reservoir"
    assert moved["context"]["node"]["current_name"] == "Moved"
    assert moved["alert_episode"]["binding"] is None


def test_same_id_new_device_revision_then_registration_are_never_evidence(db):
    conn = _configure_channel(db)
    item = _breach(db)
    assert item["alert_episode"]["binding"]
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at)
           VALUES ('n1', 2, '{"devices":{"new_1":{"type":"bme280"}}}', 'user_edit', ?)""",
        (NOW,),
    )
    conn.execute("UPDATE node_config_state SET desired_config_version=2, last_applied_config_version=2")
    assert _items(db, event_type="alerts")["items"][0]["alert_episode"]["binding"] is None
    conn.execute("UPDATE node_config_state SET desired_config_version=1, last_applied_config_version=1")
    conn.execute("UPDATE nodes SET registration_generation='another'")
    replaced, = _items(db, event_type="alerts")["items"]
    node = replaced["context"]["node"]
    assert node["current_name"] is None and node["availability"] == "deleted"
    assert node["registration_id"] == item["context"]["node"]["registration_id"]
    assert replaced["alert_episode"]["binding"] is None
    conn.execute("UPDATE alert_events SET generation_id=NULL")
    unknown, = _items(db, event_type="alerts")["items"]
    assert unknown["context"]["node"]["registration_id"] is None
    assert unknown["context"]["node"]["availability"] == "deleted"


@pytest.mark.parametrize("kwargs", [{"unit": None}, {"unit": "°F"}, {"receipt_time": True}])
def test_missing_unit_conflicting_unit_or_receipt_time_cannot_prove_binding(db, kwargs):
    _configure_channel(db)
    item = _breach(db, **kwargs)
    assert item["alert_episode"]["binding"] is None
    assert item["alert_episode"]["opening_value"] == 19.8
    if kwargs.get("receipt_time"):
        assert item["context"]["garden"] is None


def test_buffered_breach_cannot_acquire_newer_placement_or_channel(db):
    conn = _configure_channel(db)
    conn.execute("UPDATE nodes SET updated_at='2026-08-11T00:00:00Z'")
    item = _breach(db)
    assert item["context"]["garden"] is None and item["context"]["system"] is None
    assert item["alert_episode"]["binding"] is None
    assert not _items(db, event_type="alerts", garden_id="g1")["items"]


def test_unconfirmed_revision_or_later_confirmation_is_insufficient(db):
    conn = _configure_channel(db)
    conn.execute("UPDATE node_config_state SET updated_at='2026-08-11T00:00:00Z'")
    item = _breach(db)
    assert item["context"]["garden"]["entity_id"] == "g1"
    assert item["alert_episode"]["binding"] is None


def test_newer_trigger_with_incompatible_units_revokes_binding(db):
    _configure_channel(db)
    assert _breach(db)["alert_episode"]["binding"]
    assert _breach(db, "2026-08-10T20:30:00Z", unit="°F")["alert_episode"]["binding"]
    assert not _breach(db, "2026-08-10T21:30:00Z", unit="°F")["alert_episode"]["binding"]
    assert not _breach(db, "2026-08-10T22:00:00Z")["alert_episode"]["binding"]


def test_legacy_episode_with_no_snapshot_never_borrows_current_placement(db):
    conn = _configure_channel(db)
    conn.execute(
        """INSERT INTO alert_events (
            alert_event_id, alert_rule_id, node_id, measurement_id, alert_type,
            severity, title, lifecycle_status, triggered_at, last_triggered_at, created_at
        ) VALUES ('old', 'r1', 'n1', 'air_temp_1', 'threshold_breach', 'critical', 'Low', 'open',
                  '2026-08-09T22:00:00.500Z', '2026-08-09T22:00:00.500Z', ?)""",
        (NOW,),
    )
    item, = _items(db, event_type="alerts")["items"]
    assert item["time"]["effective_at"] == "2026-08-10T00:00:00.500000+02:00"
    assert item["alert_episode"]["binding"] is None and item["alert_episode"]["opening_value"] is None
    assert item["context"]["garden"] is None and item["context"]["system"] is None
    assert not _items(db, event_type="alerts", system_id="s1")["items"]


def test_failed_alert_batch_never_leaks_a_partial_calendar(db):
    conn = _configure_channel(db)
    _breach(db)
    conn.execute(
        """INSERT INTO alert_events (
             alert_event_id, node_id, measurement_id, alert_type, severity, title,
             lifecycle_status, triggered_at, last_triggered_at, created_at, threshold_context_json
           ) VALUES ('bad', 'n1', 'other', 'threshold_breach', 'warning', 'Low', 'open',
                     '2026-08-11T01:00:00Z', '2026-08-11T01:00:00Z', ?, '{bad')""",
        (NOW,),
    )
    result = _items(db)
    assert result["sources"] == {"manual": "available", "alerts": "unavailable"}
    assert [item["item_id"] for item in result["items"]] == ["je_manual"]
