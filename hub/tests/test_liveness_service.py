import json
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from nodegarden.api.garden_health import compute_garden_health
from nodegarden.camera.api import stream_proxy
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.liveness.service import LivenessService


NOW = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)


def make_db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    created = "2026-08-01T00:00:00Z"
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (created, created),
    )
    return db


def add_node(db, node_id, *, status="online", last_seen="2026-08-01T11:40:00Z",
             interval=300, provisioned=True):
    conn = db.get_connection()
    now = "2026-08-01T00:00:00Z"
    state = "provisioned" if provisioned else "discovered"
    garden = "g1" if provisioned else None
    conn.execute(
        """INSERT INTO nodes (
               node_id, name, garden_id, provisioning_state,
               discovered_at, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (node_id, node_id, garden, state, now, now, now),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (
               node_id, last_seen_at, connectivity_status, offline_since,
               created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?)""",
        (node_id, last_seen, status, now if status == "offline" else None, now, now),
    )
    if interval is not None:
        payload = {
            "power_policy": "wired",
            "devices": {"soil_1": {"type": "analog_soil"}},
            "intervals": {"soil_1": interval},
            "camera": None,
        }
        conn.execute(
            "INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, created_at) VALUES (?, 1, ?, 'onboarding', ?)",
            (node_id, json.dumps(payload), now),
        )
        conn.execute(
            """INSERT INTO node_config_state (
                   node_id, desired_config_version, last_applied_config_version,
                   sync_status, confirmation_source, created_at, updated_at
               ) VALUES (?, 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
            (node_id, now, now),
        )


def runtime(db, node_id):
    return db.get_connection().execute(
        "SELECT * FROM node_runtime_state WHERE node_id = ?", (node_id,)
    ).fetchone()


class FakeWebSockets:
    def __init__(self):
        self.messages = []

    def broadcast_sync(self, channel, event, payload):
        self.messages.append((channel, event, payload))


def test_persists_stale_then_offline_and_writes_only_on_transition(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", last_seen="2026-08-01T11:40:00Z")
    service = LivenessService(db, now_fn=lambda: NOW)

    first = service.evaluate_node("n1")
    assert first["connectivity_status"] == "stale"
    assert runtime(db, "n1")["offline_since"] is None
    assert service.evaluate_node("n1") is None

    offline_now = datetime(2026, 8, 1, 13, 0, tzinfo=timezone.utc)
    second = service.evaluate_node("n1", now=offline_now)
    row = runtime(db, "n1")
    assert second["connectivity_status"] == "offline"
    assert row["offline_since"] == "2026-08-01T13:00:00Z"
    assert service.evaluate_node("n1", now=offline_now) is None
    severities = [
        row["severity"]
        for row in db.get_connection().execute(
            "SELECT severity FROM node_events WHERE node_id = 'n1' ORDER BY occurred_at"
        ).fetchall()
    ]
    assert severities == ["warning", "error"]


def test_recovery_clears_offline_since(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", status="offline", last_seen="2026-08-01T12:00:00Z")
    conn = db.get_connection()
    conn.execute(
        "UPDATE node_runtime_state SET offline_since = '2026-08-01T11:00:00Z' WHERE node_id = 'n1'"
    )
    transition = LivenessService(db, now_fn=lambda: NOW).evaluate_node("n1")
    assert transition["connectivity_status"] == "online"
    assert runtime(db, "n1")["offline_since"] is None
    event = db.get_connection().execute(
        "SELECT severity, event_code FROM node_events WHERE node_id = 'n1'"
    ).fetchone()
    assert dict(event) == {
        "severity": "info",
        "event_code": "node_connectivity_online",
    }


def test_initial_convergence_is_silent_and_skips_unprovisioned_nodes(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "provisioned", last_seen="2026-08-01T10:00:00Z")
    add_node(db, "discovered", last_seen="2026-08-01T10:00:00Z", provisioned=False)
    emitted = []
    service = LivenessService(db, now_fn=lambda: NOW, transition_handler=emitted.append)

    transitions = service.evaluate_all(emit_transitions=False)
    assert [item["node_id"] for item in transitions] == ["provisioned"]
    assert runtime(db, "provisioned")["connectivity_status"] == "offline"
    assert runtime(db, "discovered")["connectivity_status"] == "online"
    assert emitted == []


def test_each_real_transition_writes_one_event_and_one_websocket_message(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", last_seen="2026-08-01T11:40:00Z")
    ws = FakeWebSockets()
    service = LivenessService(db, now_fn=lambda: NOW, ws_manager=ws)

    service.evaluate_node("n1")
    service.evaluate_node("n1")

    events = db.get_connection().execute(
        "SELECT * FROM node_events WHERE node_id = 'n1' ORDER BY occurred_at"
    ).fetchall()
    assert len(events) == 1
    assert events[0]["category"] == "connectivity"
    assert events[0]["severity"] == "warning"
    assert events[0]["event_code"] == "node_connectivity_stale"
    assert len(ws.messages) == 1
    assert ws.messages[0][0:2] == ("nodes", "node_connectivity_changed")
    assert ws.messages[0][2]["connectivity_status"] == "stale"


def test_initial_convergence_writes_no_event_or_websocket_message(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", last_seen="2026-08-01T10:00:00Z")
    ws = FakeWebSockets()
    service = LivenessService(db, now_fn=lambda: NOW, ws_manager=ws)

    service.evaluate_all(emit_transitions=False)

    count = db.get_connection().execute(
        "SELECT COUNT(*) FROM node_events WHERE node_id = 'n1'"
    ).fetchone()[0]
    assert count == 0
    assert ws.messages == []


def test_unknown_when_applied_config_has_no_cadence(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", interval=None)
    transition = LivenessService(db, now_fn=lambda: NOW).evaluate_node("n1")
    assert transition["connectivity_status"] == "unknown"
    assert runtime(db, "n1")["offline_since"] is None


def test_complete_transition_mechanism_and_existing_consumers(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", last_seen="2026-08-01T11:50:00Z")
    conn = db.get_connection()
    conn.execute(
        "UPDATE nodes SET has_camera=1, board_profile_id='bp_esp32cam' "
        "WHERE node_id='n1'"
    )
    configured = {
        "power_policy": "wired",
        "devices": {},
        "intervals": {},
        "camera": {
            "snapshot_interval": 300,
            "snapshot_resolution": "svga",
            "stream_resolution": "vga",
            "storage_mode": "hub",
        },
    }
    conn.execute(
        "UPDATE node_config_revisions SET payload_json=? "
        "WHERE node_id='n1' AND config_version=1",
        (json.dumps(configured),),
    )
    conn.execute(
        "UPDATE node_runtime_state SET camera_state='ready', "
        "ip='192.168.8.42' WHERE node_id='n1'"
    )
    ws = FakeWebSockets()
    service = LivenessService(db, ws_manager=ws)

    stale = service.evaluate_node(
        "n1", now=datetime(2026, 8, 1, 12, 3, tzinfo=timezone.utc)
    )
    assert stale["connectivity_status"] == "stale"
    assert service.evaluate_node(
        "n1", now=datetime(2026, 8, 1, 12, 3, tzinfo=timezone.utc)
    ) is None

    offline_at = datetime(2026, 8, 1, 12, 26, tzinfo=timezone.utc)
    offline = service.evaluate_node("n1", now=offline_at)
    assert offline["connectivity_status"] == "offline"
    assert runtime(db, "n1")["offline_since"] == "2026-08-01T12:26:00Z"
    assert service.evaluate_node("n1", now=offline_at) is None

    health = compute_garden_health(db.get_connection())
    health_node = health["gardens"][0]["unassigned_nodes"][0]
    assert health["status"] == "yellow"
    assert health_node["connectivity_status"] == "offline"
    assert health_node["reasons"][0]["type"] == "connectivity"
    # An unreachable node cannot be watched live. `request` is unused on this
    # path — the gate refuses before any relaying starts — so the refusal is
    # what a browser would receive, ahead of any response body.
    with pytest.raises(HTTPException) as exc:
        stream_proxy(request=None, node_id="n1", db=db)
    assert exc.value.status_code == 503
    # A stable category the UI can act on, not prose it has to parse.
    assert exc.value.detail["error"] == "node_unreachable"
    assert exc.value.detail["message"] == "The node is not reachable right now."

    recovered_at = datetime(2026, 8, 1, 12, 26, 1, tzinfo=timezone.utc)
    db.get_connection().execute(
        "UPDATE node_runtime_state SET last_seen_at = ? WHERE node_id = 'n1'",
        ("2026-08-01T12:26:01Z",),
    )
    recovered = service.evaluate_node("n1", now=recovered_at)
    assert recovered["connectivity_status"] == "online"
    assert runtime(db, "n1")["offline_since"] is None

    events = db.get_connection().execute(
        "SELECT event_code FROM node_events WHERE node_id = 'n1' ORDER BY occurred_at"
    ).fetchall()
    assert [row["event_code"] for row in events] == [
        "node_connectivity_stale",
        "node_connectivity_offline",
        "node_connectivity_online",
    ]
    assert [message[2]["connectivity_status"] for message in ws.messages] == [
        "stale", "offline", "online"
    ]
