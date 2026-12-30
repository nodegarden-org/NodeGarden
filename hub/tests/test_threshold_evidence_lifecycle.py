"""Lifecycle boundaries of a cooldown breach without an open alert (case 28)."""

import json
from types import SimpleNamespace

import pytest

from nodegarden.alerts.api import PatchRuleRequest, patch_rule
from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.api.nodes import PatchNodeRequest, patch_node
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.finalize import confirm_config_observed
from nodegarden.commands.service import create_command
from nodegarden.init import migrate
from ota_operation_fixtures import NOW, at, generation
from test_alert_lifecycle import (
    EC_CONDITION, RecordingNotifier, add_rule, event, request_with, trigger,
)
from test_living_assessment import MID, scenario
from test_overview_garden_health import add_system


def retained(db):
    return dict(db.get_connection().execute(
        "SELECT alert_rule_id, breach_value FROM threshold_evidence"
    ))


def test_upgrade_preserves_alerts_without_inventing_evidence(tmp_path, monkeypatch):
    previous = [entry for entry in migrate._discover_migrations() if entry[0] <= 25]
    with monkeypatch.context() as before:
        before.setattr(migrate, "_discover_migrations", lambda: previous)
        db, _ = scenario(tmp_path, "19")
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO alert_events (
               alert_event_id, alert_rule_id, node_id, measurement_id, alert_type,
               severity, title, lifecycle_status, triggered_at, last_triggered_at,
               trigger_value, created_at, generation_id
           ) VALUES ('existing','limit-1','n1',?,'threshold_breach','critical',
                     'High','open',?,?,15,?,?)""",
        (MID, NOW, NOW, NOW, generation(db)),
    )
    original = [dict(row) for row in event(db)]
    path = conn.execute("PRAGMA database_list").fetchone()["file"]
    migrate.run_migrations(path)
    migrate.run_migrations(path)
    assert [dict(row) for row in event(db)] == original
    assert not retained(db)
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    db.close()


@pytest.fixture
def db(tmp_path):
    db, _ = scenario(tmp_path, "19")
    db.get_connection().execute("UPDATE alert_rules SET cooldown_seconds=600, notify=1")
    yield db
    db.close()


def during_cooldown(db):
    trigger(db, 14, NOW, measurement=MID)
    trigger(db, 7, at(60), measurement=MID)
    assert event(db)[0]["closure_reason"] == "measurement_recovered"


@pytest.mark.parametrize("change", [
    PatchRuleRequest(enabled=False),
    PatchRuleRequest(threshold_value=20, expected_condition={**EC_CONDITION, "measurement_id": MID}),
], ids=["disabled", "condition-changed"])
def test_rule_metadata_keeps_breach_but_invalidated_rule_drops_it(db, change):
    during_cooldown(db)
    trigger(db, 16, at(90), measurement=MID)
    patch_rule("limit-1", PatchRuleRequest(name="New", notify=False, severity="warning"),
               request_with(None), db)
    assert retained(db) == {"limit-1": 16}
    patch_rule("limit-1", change, request_with(None), db)
    assert not retained(db)
    assert [row["closure_reason"] for row in event(db)] == ["measurement_recovered"]


def test_only_matching_rules_survive_a_move_and_none_cross_registrations(db):
    add_system(db, "s2", "g1", "Other system")
    add_rule(db, rule_id="node", scope_type="node", scope_id="n1",
             measurement_id=MID, cooldown=600)
    during_cooldown(db)
    trigger(db, 16, at(90), measurement=MID)
    assert retained(db) == {"limit-1": 16, "node": 16}
    for system in ("s2", "s1"):
        patch_node("n1", PatchNodeRequest(system_id=system), request_with(None), db)
        assert retained(db) == {"node": 16}
    previous = generation(db)
    db.get_connection().execute("UPDATE nodes SET registration_generation='gen_next'")
    AlertEvaluator(db).evaluate_measurement("n1", MID, 18, at(95), generation_id=previous)
    assert not retained(db)
    assert len(event(db)) == 2


def test_only_committed_visible_changes_invalidate_clients_without_notification(db):
    during_cooldown(db)
    calls = []

    def broadcast(channel, name, payload):
        calls.append((channel, name, payload, db.get_connection().in_transaction, retained(db)))

    notifier = RecordingNotifier()
    ws = SimpleNamespace(broadcast_sync=broadcast)
    for offset, value in [(90, 16), (90, 16), (80, 9), (95, 18), (100, 7), (105, 7)]:
        trigger(db, value, at(offset), measurement=MID, ws=ws, notifier=notifier)
    assert calls == [
        ("alerts", "threshold_evidence_changed", {"node_id": "n1", "measurement_id": MID},
         False, {"limit-1": value}) for value in (16, 18, None)
    ]
    assert notifier.calls == []
    assert len(event(db)) == 1


def test_new_episode_after_cooldown_takes_over(db):
    during_cooldown(db)
    trigger(db, 16, at(599), measurement=MID)
    assert retained(db) == {"limit-1": 16}
    trigger(db, 18, at(600), measurement=MID)
    assert not retained(db)
    assert [e["lifecycle_status"] for e in event(db)] == ["resolved", "open"]


def stage_revision(db, version, devices):
    config = {"power_policy": "wired", "devices": devices,
              "intervals": {mid: 90 for mid in devices}, "camera": None}
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO node_config_revisions
               (node_id,config_version,payload_json,origin,created_at)
               VALUES ('n1',?,?,'user_edit',?)""", (version, json.dumps(config), NOW)
        )
        command = create_command(conn, "n1", "config", config_version=version)
        conn.execute(
            "UPDATE node_commands SET delivery_status='sent', last_sent_at=?, "
            "delivery_attempts=1 WHERE command_id=?", (NOW, command["command_id"])
        )
        conn.execute(
            "UPDATE node_config_state SET desired_config_version=?, last_sent_config_version=?, "
            "sync_status='pending_ack'", (version, version)
        )
    return {"command_id": command["command_id"], "config_version": version,
            "node_generation": generation(db)}


@pytest.mark.parametrize("source", ["cmd_ack", "traffic_observed"])
def test_only_applied_removal_retires_evidence_and_readding_cannot_revive_it(db, source):
    during_cooldown(db)
    trigger(db, 16, at(90), measurement=MID)
    devices = {MID: {"type": "ds18b20"}}
    ack = AckHandler(db)
    assert ack._handle_ack("n1", "config", "applied", stage_revision(db, 2, devices))
    removal = stage_revision(db, 3, {})
    assert retained(db) == {"limit-1": 16}
    if source == "cmd_ack":
        assert ack._handle_ack("n1", "config", "applied", removal)
    else:
        with db.transaction() as conn:
            conn.execute("UPDATE nodes SET provisioning_state='onboarding'")
            hello = {"provisioned": True, "cfg": removal}
            assert confirm_config_observed(conn, "n1", hello, at(100))
    assert not retained(db)
    # A late delivery while the output is absent must not repopulate it.
    trigger(db, 16, at(90), measurement=MID)
    assert ack._handle_ack("n1", "config", "applied", stage_revision(db, 4, devices))
    assert not retained(db)


@pytest.mark.parametrize("cooldown", [None, 60])
def test_shorter_cooldown_does_not_turn_old_breach_into_new_episode(db, cooldown):
    during_cooldown(db)
    trigger(db, 16, at(90), measurement=MID)
    trigger(db, 7, at(110), measurement=MID)
    patch_rule("limit-1", PatchRuleRequest(cooldown_seconds=cooldown), request_with(None), db)
    notifier = RecordingNotifier()
    trigger(db, 16, at(90), measurement=MID, notifier=notifier)
    assert len(event(db)) == 1
    assert notifier.calls == []
    trigger(db, 16, at(120), measurement=MID, notifier=notifier)
    assert len(event(db)) == 2
    assert [kind for kind, payload in notifier.calls] == ["triggered"]


def test_evidence_is_bounded_and_normal_writes_stop_when_cooldown_is_disabled(db):
    conn = db.get_connection()
    during_cooldown(db)
    for offset in range(61, 100):
        trigger(db, 16, at(offset), measurement=MID)
    assert conn.execute("SELECT COUNT(*) FROM threshold_evidence").fetchone()[0] == 1
    trigger(db, 7, at(100), measurement=MID)
    trigger(db, 7, at(600), measurement=MID)
    trigger(db, 7, at(601), measurement=MID)
    assert conn.execute("SELECT observed_at FROM threshold_evidence").fetchone()[0] == at(601)
    conn.execute("UPDATE alert_rules SET cooldown_seconds=NULL")
    before = conn.total_changes
    for offset in (601, 602, 800):
        trigger(db, 7, at(offset), measurement=MID)
    assert conn.total_changes == before
    assert retained(db) == {"limit-1": None}


def test_failed_transaction_keeps_previous_fact_and_emits_nothing(db):
    during_cooldown(db)
    trigger(db, 16, at(90), measurement=MID)
    db.get_connection().execute(
        """CREATE TEMP TRIGGER prevent_recovery BEFORE UPDATE ON threshold_evidence
           BEGIN SELECT RAISE(ABORT, 'injected write failure'); END"""
    )
    calls = []
    ws = SimpleNamespace(broadcast_sync=lambda *args: calls.append(args))
    notifier = RecordingNotifier()
    trigger(db, 7, at(100), measurement=MID, ws=ws, notifier=notifier)
    assert not db.get_connection().in_transaction
    assert retained(db) == {"limit-1": 16}
    assert calls == notifier.calls == []
