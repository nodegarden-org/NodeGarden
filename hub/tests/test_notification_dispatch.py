"""Telegram alert delivery: gates, message content, failure isolation.

Three independent switches must all be on before a message leaves the hub —
the global setting, the rule's notify flag, and the channel's enabled flag.
A notification that escapes a disabled gate is worse than one that is never
sent, so each gate is asserted on its own.

Ported from the pre-pytest standalone script of the same scope.
"""

import json
import secrets
import time

import pytest

from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.alerts.notifier import NotificationDispatcher
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.settings.api import CreateChannelRequest, create_notification


NOW = "2026-07-05T10:00:00Z"

TRIGGERED = {
    "node_id": "n1",
    "measurement_id": "ph_1",
    "severity": "critical",
    "title": "ph_1 below 5.5",
    "rule_name": "pH low",
    "trigger_value": 4.5,
    "triggered_at": NOW,
    "notify": True,
}

RESOLVED = {
    "node_id": "n1",
    "measurement_id": "ph_1",
    "title": "ph_1 below 5.5",
    "resolved_at": NOW,
    "notify": True,
}


class Recorder:
    """Stands in for telegram_send; can be told which tokens fail."""

    def __init__(self, fail_tokens=()):
        self.calls = []
        self.fail_tokens = set(fail_tokens)

    def __call__(self, bot_token, chat_id, text):
        if bot_token in self.fail_tokens:
            raise RuntimeError("telegram 401")
        self.calls.append(
            {"bot_token": bot_token, "chat_id": chat_id, "text": text})

    @property
    def tokens(self):
        return {call["bot_token"] for call in self.calls}


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    conn = manager.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Main Garden', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, provisioning_state,
           discovered_at, created_at, updated_at)
           VALUES ('n1', 'Basil Box', 'g1', 'provisioned', ?, ?, ?)""",
        (NOW, NOW, NOW),
    )
    return manager


def add_channel(db, label, token, chat_id, enabled=1):
    conn = db.get_connection()
    secret_id = f"sec_{secrets.token_hex(6)}"
    channel_id = f"nc_{secrets.token_hex(6)}"
    conn.execute(
        """INSERT INTO hub_secrets (secret_id, secret_type, secret_key,
           secret_blob, status, created_at, updated_at)
           VALUES (?, 'notification_token', ?, ?, 'active', ?, ?)""",
        (secret_id, f"notification:{channel_id}:credentials",
         json.dumps({"bot_token": token, "chat_id": chat_id}), NOW, NOW),
    )
    conn.execute(
        """INSERT INTO notification_channels (channel_id, channel_type, label,
           secret_id, enabled, created_at, updated_at)
           VALUES (?, 'telegram', ?, ?, ?, ?, ?)""",
        (channel_id, label, secret_id, enabled, NOW, NOW),
    )
    return channel_id


def set_global_notifications(db, enabled):
    db.get_connection().execute(
        "UPDATE hub_settings SET value_json=? WHERE setting_key=?",
        (json.dumps(enabled), "global_notifications_enabled"),
    )


def last_sent_at(db, channel_id):
    return db.get_connection().execute(
        "SELECT last_sent_at FROM notification_channels WHERE channel_id=?",
        (channel_id,),
    ).fetchone()["last_sent_at"]


def dispatch(db, payload=None, kind="triggered", sender=None):
    recorder = sender or Recorder()
    NotificationDispatcher(db, sender=recorder)._dispatch(
        kind, TRIGGERED if payload is None else payload)
    return recorder


# ── gates ──────────────────────────────────────────────────────

def test_trigger_sends_to_an_enabled_channel_and_records_the_send(db):
    channel_id = add_channel(db, "Alerts", "tok1", "111")

    recorder = dispatch(db)

    assert len(recorder.calls) == 1
    assert recorder.calls[0]["bot_token"] == "tok1"
    assert recorder.calls[0]["chat_id"] == "111"
    assert last_sent_at(db, channel_id) is not None


def test_global_switch_off_suppresses_delivery(db):
    add_channel(db, "Alerts", "tok1", "111")
    set_global_notifications(db, False)

    assert dispatch(db).calls == []


def test_rule_without_notify_is_not_delivered(db):
    add_channel(db, "Alerts", "tok1", "111")

    assert dispatch(db, {**TRIGGERED, "notify": False}).calls == []


def test_disabled_channel_is_not_delivered_to(db):
    add_channel(db, "Alerts", "tok1", "111", enabled=0)

    assert dispatch(db).calls == []


def test_no_channels_configured_is_not_an_error(db):
    assert dispatch(db).calls == []


@pytest.mark.parametrize("enabled", [False, True])
def test_create_channel_honors_initial_enabled_state(db, enabled):
    result = create_notification(
        CreateChannelRequest(
            channel_type="telegram",
            label="Initial state",
            config={"bot_token": "token", "chat_id": "123"},
            enabled=enabled,
        ),
        db,
    )

    persisted = db.get_connection().execute(
        "SELECT enabled FROM notification_channels WHERE channel_id = ?",
        (result["channel_id"],),
    ).fetchone()[0]
    assert result["enabled"] is enabled
    assert bool(persisted) is enabled


def test_create_channel_defaults_to_enabled_for_compatibility(db):
    result = create_notification(
        CreateChannelRequest(
            channel_type="telegram",
            label="Default state",
            config={"bot_token": "token", "chat_id": "123"},
        ),
        db,
    )

    assert result["enabled"] is True


# ── message content ────────────────────────────────────────────

def test_trigger_message_names_the_node_garden_and_value(db):
    # The message has to stand alone in a phone notification: which plant,
    # which garden, what reading, how bad.
    add_channel(db, "Alerts", "tok1", "111")

    text = dispatch(db).calls[0]["text"]

    assert "🔴" in text
    assert "ph_1 below 5.5" in text
    assert "Basil Box" in text
    assert "Main Garden" in text
    assert "4.5" in text


def test_resolve_message_is_distinguishable_from_a_trigger(db):
    add_channel(db, "Alerts", "tok1", "111")

    text = dispatch(db, RESOLVED, kind="resolved").calls[0]["text"]

    assert "✅" in text
    assert "Resolved" in text
    assert "Basil Box" in text


# ── failure isolation ──────────────────────────────────────────

def test_one_failing_channel_does_not_block_the_others(db):
    add_channel(db, "Alerts", "tok1", "111")
    add_channel(db, "Broken", "badtok", "222")

    recorder = dispatch(db, sender=Recorder(fail_tokens={"badtok"}))

    assert "tok1" in recorder.tokens
    assert "badtok" not in recorder.tokens


# ── worker thread ──────────────────────────────────────────────

def test_notify_delivers_through_the_worker_thread(db):
    add_channel(db, "Alerts", "tok1", "111")
    recorder = Recorder()
    dispatcher = NotificationDispatcher(db, sender=recorder)

    dispatcher.start()
    try:
        dispatcher.notify("triggered", TRIGGERED)
        deadline = time.monotonic() + 5
        while not recorder.calls and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        dispatcher.stop()

    assert recorder.tokens == {"tok1"}


# ── evaluator integration ──────────────────────────────────────

def add_rule(db, rule_id="ar_1", notify=1):
    db.get_connection().execute(
        """INSERT INTO alert_rules (alert_rule_id, name, measurement_id,
           severity, operator, threshold_value, scope_type, enabled, notify,
           created_at, updated_at)
           VALUES (?, 'pH low', 'ph_1', 'critical', 'lt', 5.5, 'global', 1, ?,
                   ?, ?)""",
        (rule_id, notify, NOW, NOW),
    )


def drain(dispatcher, recorder):
    kind, payload = dispatcher._q.get_nowait()
    dispatcher._dispatch(kind, payload)
    return kind, recorder


def test_breach_evaluated_by_the_evaluator_reaches_telegram(db):
    add_channel(db, "E2E", "e2etok", "999")
    add_rule(db)
    recorder = Recorder()
    dispatcher = NotificationDispatcher(db, sender=recorder)
    evaluator = AlertEvaluator(db, ws_manager=None, notifier=dispatcher)

    evaluator.evaluate_measurement("n1", "ph_1", 4.2, "2026-07-05T10:05:00Z")
    kind, _ = drain(dispatcher, recorder)

    assert kind == "triggered"
    assert recorder.tokens == {"e2etok"}
    assert "🔴" in recorder.calls[0]["text"]
    assert "Basil Box" in recorder.calls[0]["text"]


def test_returning_to_normal_auto_resolves_and_notifies(db):
    add_channel(db, "E2E", "e2etok", "999")
    add_rule(db)
    recorder = Recorder()
    dispatcher = NotificationDispatcher(db, sender=recorder)
    evaluator = AlertEvaluator(db, ws_manager=None, notifier=dispatcher)

    evaluator.evaluate_measurement("n1", "ph_1", 4.2, "2026-07-05T10:05:00Z")
    drain(dispatcher, recorder)
    recorder.calls.clear()

    evaluator.evaluate_measurement("n1", "ph_1", 6.5, "2026-07-05T10:06:00Z")
    kind, _ = drain(dispatcher, recorder)

    assert kind == "resolved"
    assert any("Resolved" in call["text"] for call in recorder.calls)
