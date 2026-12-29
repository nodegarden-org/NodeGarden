from types import SimpleNamespace

from nodegarden.alerts.api import resolve_event
from nodegarden.api.nodes import delete_node
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.ws.events import (
    emit_config_sync_changed,
    emit_node_connectivity_changed,
)


NOW = "2026-08-01T12:00:00Z"


class RecordingWebSockets:
    def __init__(self, db=None):
        self.calls = []
        self.db = db
        self.node_exists_when_broadcast = None

    def broadcast_sync(self, channel, event, payload):
        if event == "node_removed" and self.db is not None:
            row = self.db.get_connection().execute(
                "SELECT 1 FROM nodes WHERE node_id = ? AND removed_at IS NULL",
                (payload["node_id"],),
            ).fetchone()
            self.node_exists_when_broadcast = row is not None
        self.calls.append((channel, event, payload))


def make_db(tmp_path, name):
    path = str(tmp_path / name)
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def request_with(ws):
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(ws_manager=ws))
    )


def add_topology(db, *, node_id="node_1"):
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('garden_1', 'North Garden', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        """INSERT INTO systems (
               system_id, garden_id, name, created_at, updated_at
           ) VALUES ('system_1', 'garden_1', 'Climate', ?, ?)""",
        (NOW, NOW),
    )
    conn.execute(
        """INSERT INTO nodes (
               node_id, name, garden_id, system_id, provisioning_state,
               discovered_at, created_at, updated_at
           ) VALUES (?, 'Canopy Node', 'garden_1', 'system_1',
                     'provisioned', ?, ?, ?)""",
        (node_id, NOW, NOW, NOW),
    )


def test_delete_node_emits_node_removed_after_commit_with_scope_references(tmp_path):
    db = make_db(tmp_path, "delete.db")
    add_topology(db)
    ws = RecordingWebSockets(db)

    delete_node("node_1", request_with(ws), db)

    assert ws.node_exists_when_broadcast is False
    assert ws.calls == [
        (
            "nodes",
            "node_removed",
            {
                "node_id": "node_1",
                "node_name": "Canopy Node",
                "garden_id": "garden_1",
                "garden_name": "North Garden",
                "system_id": "system_1",
                "system_name": "Climate",
            },
        )
    ]


def test_manual_alert_resolve_emits_alert_resolved_without_other_lifecycle_changes(
    tmp_path,
):
    db = make_db(tmp_path, "resolve.db")
    add_topology(db)
    db.get_connection().execute(
        """INSERT INTO alert_events (
               alert_event_id, node_id, measurement_id, alert_type,
               severity, title, lifecycle_status, triggered_at,
               last_triggered_at, created_at
           ) VALUES ('alert_1', 'node_1', 'air_temp_1', 'threshold',
                     'warning', 'Air temperature high', 'open', ?, ?, ?)""",
        (NOW, NOW, NOW),
    )
    ws = RecordingWebSockets()

    event = resolve_event("alert_1", request_with(ws), db)

    assert event["lifecycle_status"] == "resolved"
    assert event["resolution_source"] == "user"
    assert event["closure_reason"] == "manual"
    assert ws.calls == [
        (
            "alerts",
            "alert_resolved",
            {
                "alert_event_id": "alert_1",
                "alert_rule_id": None,
                "node_id": "node_1",
                "measurement_id": "air_temp_1",
                "resolution_source": "user",
                "closure_reason": "manual",
                "resolved_at": event["resolved_at"],
            },
        )
    ]


def test_backend_uses_exact_node_connectivity_event_name():
    ws = RecordingWebSockets()
    payload = {
        "node_id": "node_1",
        "previous_status": "online",
        "connectivity_status": "offline",
        "offline_since": NOW,
    }

    emit_node_connectivity_changed(ws, payload)

    assert ws.calls == [("nodes", "node_connectivity_changed", payload)]


def test_applied_config_change_reaches_global_nodes_subscription():
    ws = RecordingWebSockets()
    payload = {
        "node_id": "node_1",
        "sync_status": "in_sync",
        "desired_version": 7,
        "applied_version": 7,
        "rejected_version": None,
    }

    emit_config_sync_changed(ws, "node_1", payload)

    assert ws.calls == [
        ("commands:node_1", "config_sync_changed", payload),
        ("nodes", "config_sync_changed", payload),
    ]
