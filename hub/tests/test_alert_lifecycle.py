"""Frozen Alpha Alert Episode lifecycle and reconciliation transitions."""

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from nodegarden.alerts.api import (
    PatchRuleRequest,
    delete_rule,
    get_event,
    patch_rule,
    resolve_event,
)
from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.api.gardens import delete_garden, delete_system
from nodegarden.api.nodes import PatchNodeRequest, delete_node, patch_node
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion import processor
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.node_detail.service import build_measurement_inventory
from nodegarden.onboarding.discovery_handler import DiscoveryHandler
from test_overview_garden_health import add_config, add_garden, add_node


NOW = "2026-08-10T10:00:00Z"
EC_CONDITION = {
    "measurement_id": "ec_1", "operator": "gt", "threshold_value": 10,
    "threshold_min": None, "threshold_max": None,
}


class RecordingWebSockets:
    def __init__(self):
        self.calls = []
        self._lock = threading.Lock()

    def broadcast_sync(self, channel, event, payload):
        with self._lock:
            self.calls.append((channel, event, payload))


class RecordingNotifier:
    def __init__(self):
        self.calls = []
        self._lock = threading.Lock()

    def notify(self, kind, payload):
        with self._lock:
            self.calls.append((kind, payload))


def request_with(ws):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ws_manager=ws)))


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def add_topology(db, *, node_id="n1", garden_id="g1", system_id="s1"):
    conn = db.get_connection()
    conn.execute(
        "INSERT OR IGNORE INTO gardens VALUES (?, ?, NULL, 0, ?, ?)",
        (garden_id, garden_id, NOW, NOW),
    )
    if system_id:
        conn.execute(
            "INSERT OR IGNORE INTO systems VALUES (?, ?, ?, ?, ?)",
            (system_id, garden_id, system_id, NOW, NOW),
        )
    conn.execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, system_id, provisioning_state,
            discovered_at, created_at, updated_at
        ) VALUES (?, ?, ?, ?, 'provisioned', ?, ?, ?)
        """,
        (node_id, node_id, garden_id, system_id, NOW, NOW, NOW),
    )


def add_rule(
    db,
    *,
    rule_id="r1",
    scope_type="global",
    scope_id=None,
    measurement_id="ec_1",
    enabled=True,
    notify=True,
    cooldown=None,
):
    db.get_connection().execute(
        """
        INSERT INTO alert_rules (
            alert_rule_id, name, measurement_id, severity, operator,
            threshold_value, scope_type, scope_id, enabled, notify,
            cooldown_seconds, created_at, updated_at
        ) VALUES (?, 'EC high', ?, 'critical', 'gt', 10, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rule_id,
            measurement_id,
            scope_type,
            scope_id,
            int(enabled),
            int(notify),
            cooldown,
            NOW,
            NOW,
        ),
    )


def event(db, event_id=None):
    conn = db.get_connection()
    if event_id:
        return conn.execute(
            "SELECT * FROM alert_events WHERE alert_event_id = ?", (event_id,)
        ).fetchone()
    return conn.execute(
        "SELECT * FROM alert_events ORDER BY triggered_at, alert_event_id"
    ).fetchall()


def trigger(db, value=12, ts=NOW, *, ws=None, notifier=None, measurement="ec_1"):
    AlertEvaluator(db, ws_manager=ws, notifier=notifier).evaluate_measurement(
        "n1", measurement, value, ts
    )


def test_continuous_violation_reuses_episode_then_recovery_and_retrigger(db):
    add_topology(db)
    add_rule(db)
    ws = RecordingWebSockets()
    notifier = RecordingNotifier()

    trigger(db, 12, "2026-08-10T10:01:00Z", ws=ws, notifier=notifier)
    first = event(db)[0]
    trigger(db, 13, "2026-08-10T10:02:00Z", ws=ws, notifier=notifier)

    rows = event(db)
    assert len(rows) == 1
    assert rows[0]["alert_event_id"] == first["alert_event_id"]
    assert rows[0]["last_triggered_at"] == "2026-08-10T10:02:00Z"
    assert rows[0]["trigger_value"] == 13
    assert [kind for kind, _ in notifier.calls] == ["triggered"]
    assert [name for _, name, _ in ws.calls] == ["alert_triggered", "alert_retriggered"]
    assert ws.calls[-1] == ("alerts", "alert_retriggered", {
        "alert_event_id": first["alert_event_id"], "node_id": "n1", "measurement_id": "ec_1",
    })

    trigger(db, 9, "2026-08-10T10:03:00Z", ws=ws, notifier=notifier)
    closed = event(db, first["alert_event_id"])
    assert closed["lifecycle_status"] == "resolved"
    assert closed["resolution_source"] == "auto"
    assert closed["closure_reason"] == "measurement_recovered"
    assert closed["resolved_at"] == "2026-08-10T10:03:00Z"
    assert [kind for kind, _ in notifier.calls] == ["triggered", "resolved"]

    trigger(db, 14, "2026-08-10T10:04:00Z", ws=ws, notifier=notifier)
    rows = event(db)
    assert len(rows) == 2
    assert len([row for row in rows if row["lifecycle_status"] == "open"]) == 1
    assert rows[-1]["alert_event_id"] != first["alert_event_id"]


def test_reconnect_buffer_cannot_rewind_or_recover_an_open_episode(db):
    add_topology(db)
    add_rule(db)
    ws, notifier = RecordingWebSockets(), RecordingNotifier()

    def sample(value, when):
        trigger(db, value, when, ws=ws, notifier=notifier)

    latest = "2026-08-10T10:02:00Z"
    sample(12, NOW)
    opened = event(db)[0]["alert_event_id"]
    sample(13, latest)
    sample(14, latest)  # Simultaneous breaches still update the same episode.
    sample(15, "2026-08-10T10:01:00Z")
    sample(9, "2026-08-10T10:01:50Z")
    sample(9, "2026-08-10T11:02:00+01:00")  # Same instant as latest.
    row = event(db, opened)
    assert (row["lifecycle_status"], row["resolved_at"]) == ("open", None)
    assert (row["last_triggered_at"], row["trigger_value"]) == (latest, 14)
    assert [kind for kind, _ in notifier.calls] == ["triggered"]
    expected = ["alert_triggered", "alert_retriggered", "alert_retriggered"]
    assert [name for _, name, _ in ws.calls] == expected

    sample(9, "2026-08-10T10:02:01Z")
    sample(16, latest)  # Replayed after confirmed recovery.
    assert len(event(db)) == 1
    assert event(db, opened)["closure_reason"] == "measurement_recovered"
    assert [kind for kind, _ in notifier.calls] == ["triggered", "resolved"]
    assert [name for _, name, _ in ws.calls] == [*expected, "alert_resolved"]


@pytest.mark.parametrize("relative_breach", [False, True])
def test_buffered_relative_normal_is_not_physical_recovery(db, monkeypatch, relative_breach):
    """One MQTT queue, one registration, no proof of a shared boot."""
    base = datetime.fromisoformat(NOW)
    mid = "water_temp_1"
    conn = db.get_connection()
    add_garden(db, "g1", "Garden")
    add_node(db, "n1", "g1", last_seen=NOW)
    add_config(db, "n1", {mid: {"type": "ds18b20", "pin": 23}})
    add_rule(db, measurement_id=mid)
    conn.execute("UPDATE alert_rules SET threshold_value=30")
    generation = conn.execute("SELECT registration_generation FROM nodes").fetchone()[0]
    notifier = RecordingNotifier()

    class Clock(datetime):
        instant = base

        @classmethod
        def now(cls, tz=None):
            return cls.instant

    monkeypatch.setattr(processor, "time", SimpleNamespace(time=lambda: Clock.instant.timestamp()))
    monkeypatch.setattr(processor, "datetime", Clock)

    class LatestPoint:
        """Apply LAST by stored timestamp across the actual sensor_data writes."""
        def __init__(self):
            self.points = {}

        def write_points(self, line):
            tags, fields, ns = line.split()
            if tags.startswith("sensor_data,"):
                assert f"registration_generation={generation}" in tags
                self.points[int(ns)] = dict(field.split("=") for field in fields.split(","))

        def measurement_ref(self, name):
            return name

        def query(self, query):
            assert 'LAST("uncalibrated")' in query
            ns = max(self.points)
            fields = self.points[ns]
            timestamp = datetime.fromtimestamp(ns / 1e9, tz=base.tzinfo)
            row = {"time": timestamp.isoformat(), "value": float(fields["value"])}
            if '"receipt_time"' in query:
                row["receipt_time"] = fields["receipt_time"] == "true"
            return {"results": [{"series": [{
                "tags": {"node_id": "n1", "measurement_id": mid, "unit": "°C"},
                "columns": list(row), "values": [list(row.values())],
            }]}]}

    influx = LatestPoint()

    def sample(received, value, **payload):
        Clock.instant = base + timedelta(seconds=received)
        payload.setdefault("node_generation", generation)
        payload.update(value=value, unit="°C", runtime_mode="continuous")
        # No memory of the previous sample survives this evaluator restart.
        processor.IngestionProcessor(
            db, influx, alert_evaluator=AlertEvaluator(db, notifier=notifier),
        )._process(f"nodegarden/n1/{mid}", json.dumps(payload).encode())

    def reading():
        return build_measurement_inventory(
            conn, influx, None, "n1", generated_at=Clock.instant,
        ).response.items[0]

    # Five queued points, then a live breach, then the rest of the queue.
    epoch = int(base.timestamp())
    for index, stamp in enumerate((2, 62, 122, 182, 242)):
        sample(363.50 + index / 100, 23, ts=stamp, time_relative=True)
    assert reading().living.status == "green"  # Relative telemetry still works.
    if relative_breach:
        sample(363.55, 38, ts=362, time_relative=True)
    else:
        sample(363.55, 38, ts=epoch + 362)
    after_breach = reading()
    sample(363.56, 23, ts=302, time_relative=True)
    assert event(db)[0]["lifecycle_status"] == "open"
    assert after_breach.living.status == "red"
    # The first five receipt times can already outrank the absolute breach.
    assert after_breach.state == ("ok" if relative_breach else "unknown")
    sample(364, 23, ts=422, time_relative=True)  # A larger uptime cannot identify a boot.
    sample(365, 23)  # No timestamp.
    sample(366, 23, ts=epoch + 366, node_generation="old")
    current = reading()
    assert (current.state, current.latest.value, current.living.status) == ("unknown", 23, "red")
    assert len(current.open_episodes) == 1
    assert current.open_episodes[0]["trigger_value"] == 38
    assert influx.points[max(influx.points)]["receipt_time"] == "true"
    if relative_breach:
        sample(367, 39, ts=482, time_relative=True)
    else:
        sample(367, 39, ts=epoch + 367)
    sample(368, 23, ts=epoch + 367)
    sample(369, 23, ts=epoch + 366)
    assert [kind for kind, _ in notifier.calls] == ["triggered"]
    assert event(db)[0]["trigger_value"] == 39
    assert reading().state == "unknown"  # Conflicting values at the same instant.
    sample(370, 23, ts=epoch + 370)
    assert len(event(db)) == 1
    assert event(db)[0]["closure_reason"] == "measurement_recovered"
    assert [kind for kind, _ in notifier.calls] == ["triggered", "resolved"]
    assert influx.points[max(influx.points)]["receipt_time"] == "false"
    recovered = reading()
    assert (recovered.state, recovered.living.status) == ("ok", "green")


def test_database_enforces_one_open_but_allows_closed_history(db):
    add_topology(db)
    add_rule(db)
    trigger(db)
    first = event(db)[0]
    generation = first["generation_id"]
    conn = db.get_connection()

    with pytest.raises(sqlite3.IntegrityError, match="idx_alert_events_one_open"):
        conn.execute(
            """
            INSERT INTO alert_events (
                alert_event_id, alert_rule_id, node_id, measurement_id,
                alert_type, severity, title, lifecycle_status,
                triggered_at, last_triggered_at, created_at, generation_id
            ) VALUES ('duplicate', 'r1', 'n1', 'ec_1', 'threshold_breach',
                      'critical', 'duplicate', 'open', ?, ?, ?, ?)
            """,
            (NOW, NOW, NOW, generation),
        )

    conn.execute(
        """
        INSERT INTO alert_events (
            alert_event_id, alert_rule_id, node_id, measurement_id,
            alert_type, severity, title, lifecycle_status,
            triggered_at, last_triggered_at, created_at, generation_id
        ) VALUES ('other_generation', 'r1', 'n1', 'ec_1',
                  'threshold_breach', 'critical', 'other generation', 'open',
                  ?, ?, ?, 'gen_other')
        """,
        (NOW, NOW, NOW),
    )
    assert conn.execute(
        "SELECT COUNT(*) FROM alert_events WHERE lifecycle_status='open'"
    ).fetchone()[0] == 2
    conn.execute("DELETE FROM alert_events WHERE alert_event_id='other_generation'")

    trigger(db, 9, "2026-08-10T10:01:00Z")
    conn.execute(
        """
        INSERT INTO alert_events (
            alert_event_id, alert_rule_id, node_id, measurement_id,
            alert_type, severity, title, lifecycle_status,
            resolution_source, closure_reason, triggered_at,
            last_triggered_at, resolved_at, created_at, generation_id
        ) VALUES ('closed_2', 'r1', 'n1', 'ec_1', 'threshold_breach',
                  'critical', 'history', 'resolved', 'auto',
                  'measurement_recovered', ?, ?, ?, ?, ?)
        """,
        (NOW, NOW, NOW, NOW, generation),
    )
    trigger(db, 12, "2026-08-10T10:02:00Z")
    assert conn.execute(
        "SELECT COUNT(*) FROM alert_events WHERE lifecycle_status='resolved'"
    ).fetchone()[0] == 2
    assert conn.execute(
        "SELECT COUNT(*) FROM alert_events WHERE lifecycle_status='open'"
    ).fetchone()[0] == 1


def test_rule_disable_closes_without_notification_and_stays_disabled(db):
    add_topology(db)
    add_rule(db)
    notifier = RecordingNotifier()
    trigger(db, notifier=notifier)
    opened = event(db)[0]
    ws = RecordingWebSockets()

    patch_rule("r1", PatchRuleRequest(enabled=False), request_with(ws), db)

    assert event(db, opened["alert_event_id"])["closure_reason"] == "rule_disabled"
    trigger(db, 15, "2026-08-10T10:01:00Z", notifier=notifier)
    assert len(event(db)) == 1
    assert [kind for kind, _ in notifier.calls] == ["triggered"]
    resolved = [payload for _, name, payload in ws.calls if name == "alert_resolved"]
    assert resolved[0]["closure_reason"] == "rule_disabled"


def test_rule_condition_change_closes_but_metadata_edit_keeps_episode(db):
    add_topology(db)
    add_rule(db)
    trigger(db, 12)
    first_id = event(db)[0]["alert_event_id"]

    patch_rule(
        "r1",
        PatchRuleRequest(name="Renamed", notify=False, severity="warning"),
        request_with(None),
        db,
    )
    unchanged = event(db, first_id)
    assert unchanged["lifecycle_status"] == "open"
    assert unchanged["severity"] == "critical"

    patch_rule(
        "r1", PatchRuleRequest(threshold_value=20, expected_condition=EC_CONDITION),
        request_with(None), db
    )
    assert event(db, first_id)["closure_reason"] == "rule_changed"
    trigger(db, 12, "2026-08-10T10:01:00Z")
    assert len(event(db)) == 1
    trigger(db, 21, "2026-08-10T10:02:00Z")
    assert len(event(db)) == 2
    assert event(db)[-1]["severity"] == "warning"


@pytest.mark.parametrize(
    ("patch", "measurement", "value"),
    [
        (PatchRuleRequest(operator="lt", threshold_value=10, expected_condition=EC_CONDITION), "ec_1", 5),
        (PatchRuleRequest(measurement_id="ph_1", expected_condition=EC_CONDITION), "ph_1", 12),
    ],
)
def test_operator_or_measurement_retarget_ends_old_definition(
    db, patch, measurement, value
):
    add_topology(db)
    add_rule(db)
    trigger(db)
    old_id = event(db)[0]["alert_event_id"]

    patch_rule("r1", patch, request_with(None), db)

    assert event(db, old_id)["closure_reason"] == "rule_changed"
    trigger(db, value, "2026-08-10T10:01:00Z", measurement=measurement)
    assert len(event(db)) == 2


def test_rule_delete_preserves_queryable_frozen_episode_history(db):
    add_topology(db)
    add_rule(db)
    trigger(db)
    event_id = event(db)[0]["alert_event_id"]

    delete_rule("r1", request_with(None), db)

    historical = event(db, event_id)
    assert historical["alert_rule_id"] is None
    assert historical["lifecycle_status"] == "resolved"
    assert historical["closure_reason"] == "rule_deleted"
    assert historical["severity"] == "critical"
    assert historical["title"] == "ec_1 above 10.0"
    assert json.loads(historical["threshold_context_json"]) == {
        "operator": "gt",
        "threshold_value": 10.0,
    }
    assert get_event(event_id, db)["rule_name"] == "EC high"


def test_manual_resolve_is_nonphysical_and_next_bad_reading_is_deterministic(db):
    add_topology(db)
    add_rule(db)
    trigger(db)
    first_id = event(db)[0]["alert_event_id"]

    result = resolve_event(first_id, request_with(None), db)
    assert result["resolution_source"] == "user"
    assert result["closure_reason"] == "manual"

    trigger(db, 13, "2026-08-10T10:01:00Z")
    rows = event(db)
    assert len(rows) == 2
    assert rows[-1]["lifecycle_status"] == "open"


def test_manual_resolve_retrigger_remains_subject_to_existing_cooldown(db):
    add_topology(db)
    add_rule(db, cooldown=300)
    trigger(db, 12, "2026-08-10T10:00:00Z")
    first_id = event(db)[0]["alert_event_id"]
    resolve_event(first_id, request_with(None), db)

    trigger(db, 13, "2026-08-10T10:01:00Z")
    assert len(event(db)) == 1
    trigger(db, 13, "2026-08-10T10:06:00Z")
    assert len(event(db)) == 2


def test_node_move_and_remove_close_current_generation_episodes(db):
    add_topology(db)
    db.get_connection().execute(
        "INSERT INTO gardens VALUES ('g2', 'g2', NULL, 1, ?, ?)", (NOW, NOW)
    )
    add_rule(db, scope_type="system", scope_id="s1")
    trigger(db)
    first_id = event(db)[0]["alert_event_id"]

    patch_node("n1", PatchNodeRequest(garden_id="g2"), request_with(None), db)
    assert event(db, first_id)["closure_reason"] == "node_moved"

    add_rule(db, rule_id="r2", scope_type="node", scope_id="n1")
    trigger(db, 12, "2026-08-10T10:01:00Z")
    open_id = [row for row in event(db) if row["lifecycle_status"] == "open"][0][
        "alert_event_id"
    ]
    delete_node("n1", request_with(None), db)
    assert event(db, open_id)["closure_reason"] == "node_removed"
    assert not db.get_connection().execute(
        "SELECT 1 FROM alert_events WHERE lifecycle_status='open' AND node_id='n1'"
    ).fetchone()


def test_generation_reassociation_defensively_closes_old_generation(db):
    add_topology(db)
    add_rule(db)
    trigger(db)
    conn = db.get_connection()
    old = event(db)[0]
    conn.execute("DELETE FROM node_runtime_state WHERE node_id='n1'")
    conn.execute("DELETE FROM node_config_state WHERE node_id='n1'")
    conn.execute(
        "UPDATE nodes SET removed_at=?, name=NULL, garden_id=NULL, system_id=NULL, "
        "provisioning_state='discovered' "
        "WHERE node_id='n1'",
        (NOW,),
    )
    payload = json.dumps({"chip_model": "ESP32", "camera_module": False}).encode()
    message = SimpleNamespace(
        topic="nodegarden/unprovisioned/n1/hardware_info", payload=payload
    )

    DiscoveryHandler(db)._process(message.topic, message.payload)

    assert event(db, old["alert_event_id"])["closure_reason"] == "node_generation_changed"
    new_generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='n1'"
    ).fetchone()[0]
    assert new_generation != old["generation_id"]


def test_system_and_garden_delete_clean_rules_and_close_open_episodes(db):
    add_topology(db)
    add_rule(db, scope_type="system", scope_id="s1")
    trigger(db)
    system_event = event(db)[0]["alert_event_id"]

    delete_system("g1", "s1", request_with(None), db)
    assert event(db, system_event)["closure_reason"] == "rule_deleted"

    add_rule(db, rule_id="garden_rule", scope_type="garden", scope_id="g1")
    # Remove the node through its lifecycle boundary, then create a legacy
    # stranded row to prove Garden deletion itself reconciles direct Rules.
    delete_node("n1", request_with(None), db)
    conn = db.get_connection()
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='n1'"
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO alert_events (
            alert_event_id, alert_rule_id, node_id, measurement_id,
            alert_type, severity, title, lifecycle_status,
            triggered_at, last_triggered_at, created_at, generation_id
        ) VALUES ('legacy_garden_open', 'garden_rule', 'n1', 'ec_1',
                  'threshold_breach', 'warning', 'legacy', 'open', ?, ?, ?, ?)
        """,
        (NOW, NOW, NOW, generation),
    )

    delete_garden("g1", request_with(None), db)
    garden_event = event(db, "legacy_garden_open")
    assert garden_event["alert_rule_id"] is None
    assert garden_event["closure_reason"] == "rule_deleted"
    assert conn.execute(
        "SELECT COUNT(*) FROM alert_rules WHERE scope_id IN ('s1', 'g1')"
    ).fetchone()[0] == 0


def test_concurrent_evaluations_emit_and_notify_once(tmp_path):
    path = str(tmp_path / "race.db")
    run_migrations(path)
    run_seed(path)
    setup_db = SQLiteManager(path)
    add_topology(setup_db)
    add_rule(setup_db)
    ws = RecordingWebSockets()
    notifier = RecordingNotifier()
    barrier = threading.Barrier(3)

    def evaluate(value):
        manager = SQLiteManager(path)
        barrier.wait()
        trigger(manager, value, ws=ws, notifier=notifier)
        manager.close()

    threads = [
        threading.Thread(target=evaluate, args=(12,)),
        threading.Thread(target=evaluate, args=(13,)),
    ]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    conn = setup_db.get_connection()
    assert conn.execute(
        "SELECT COUNT(*) FROM alert_events WHERE lifecycle_status='open'"
    ).fetchone()[0] == 1
    # Publication follows each commit, possibly on different threads.
    assert sorted(name for _, name, _ in ws.calls) == ["alert_retriggered", "alert_triggered"]
    assert [kind for kind, _ in notifier.calls] == ["triggered"]
