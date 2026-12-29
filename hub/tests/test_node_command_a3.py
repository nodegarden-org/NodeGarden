import json
import shutil
from datetime import datetime, timedelta, timezone

import sqlite3

import pytest
from fastapi import FastAPI, HTTPException

from nodegarden.api.commands import (
    create_find,
    create_on_demand,
    retry_command,
    router as commands_router,
)
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine, _resolve_topic
from nodegarden.commands.service import (
    UNPROVISIONED_STATES,
    config_restart_expected,
    create_command,
    iso,
    utc_now,
)
from nodegarden.onboarding.api import router as onboarding_router
from nodegarden.startup import _reconcile_stale_config_sync
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init import migrate
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.node_detail.actions import evaluate_node_actions
from nodegarden.node_detail.service import build_node_snapshot
from test_journal_api import ASGITestClient


NOW = "2026-08-09T12:00:00Z"


class MQTT:
    def __init__(self, *, connected=True, fail=False):
        self.is_connected = connected
        self.fail = fail
        self.messages = []

    def publish(self, topic, payload, qos=1):
        if self.fail:
            raise RuntimeError("publish rejected")
        self.messages.append((topic, json.loads(payload), qos))


class WS:
    def __init__(self):
        self.events = []

    def broadcast_sync(self, channel, event, payload):
        self.events.append((channel, event, payload))


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "a3.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    conn = manager.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, provisioning_state, provisioned_at,
            discovered_at, created_at, updated_at
        ) VALUES ('n1', 'Node', 'g1', 'provisioned', ?, ?, ?, ?)
        """,
        (NOW, NOW, NOW, NOW),
    )
    conn.execute(
        """
        INSERT INTO node_runtime_state (
                node_id, connectivity_status, offline_since, power_policy, runtime_mode,
                sleep_phase, created_at, updated_at
            ) VALUES ('n1', 'offline', ?, 'battery', 'continuous', 'awake', ?, ?)
            """,
            (NOW, NOW, NOW),
    )
    yield manager
    manager.close()


def command(db, cmd_type="calibrate", payload=None):
    with db.transaction() as conn:
        return create_command(conn, "n1", cmd_type, payload=payload or {"device": "ph"})[
            "command_id"
        ]


def row(db, command_id):
    return db.get_connection().execute(
        "SELECT * FROM node_commands WHERE command_id = ?", (command_id,)
    ).fetchone()


def test_action_availability_is_backend_owned_and_support_honest(db):
    snapshot = build_node_snapshot(db.get_connection(), "n1")
    actions = evaluate_node_actions(db.get_connection(), snapshot, {})
    assert actions.config_validate.availability == "immediate"
    assert actions.config_push.availability == "queued_until_contact"
    assert actions.config_push.reason_code == "node_offline"
    assert actions.find.availability == "blocked"
    assert actions.find.reason_code == "firmware_not_supported"
    assert actions.snapshot_request.reason_code == "unsupported_capability"

    conn = db.get_connection()
    conn.execute(
        """UPDATE node_runtime_state SET connectivity_status='online',
           offline_since=NULL, runtime_mode=NULL, sleep_phase=NULL WHERE node_id='n1'"""
    )
    unknown = evaluate_node_actions(conn, build_node_snapshot(conn, "n1"), {})
    assert unknown.config_push.availability == "queued_until_contact"
    assert unknown.config_push.reason_code == "runtime_unknown"

    conn.execute(
        "UPDATE node_runtime_state SET runtime_mode='sleep_cycle', sleep_phase='sleeping'"
    )
    sleeping = evaluate_node_actions(conn, build_node_snapshot(conn, "n1"), {})
    assert sleeping.config_push.availability == "queued_until_contact"
    assert sleeping.config_push.reason_code == "node_sleeping"


def test_offline_queue_stays_pending_then_battery_contact_delivers(db):
    command_id = command(db)
    mqtt = MQTT()
    engine = DeliveryEngine(db, mqtt)
    engine._deliver_pending()
    assert row(db, command_id)["delivery_status"] == "pending"
    assert mqtt.messages == []

    db.get_connection().execute(
        "UPDATE node_runtime_state SET connectivity_status = 'online', offline_since = NULL WHERE node_id = 'n1'"
    )
    engine._deliver_pending()
    sent = row(db, command_id)
    assert sent["delivery_status"] == "sent"
    assert sent["delivery_attempts"] == 1
    assert mqtt.messages[0][1]["command_id"] == command_id
    assert mqtt.messages[0][1]["cmd"] == "calibrate"


def test_publish_failure_never_marks_sent(db):
    command_id = command(db)
    db.get_connection().execute(
        "UPDATE node_runtime_state SET connectivity_status = 'online', offline_since = NULL WHERE node_id = 'n1'"
    )
    DeliveryEngine(db, MQTT(fail=True))._deliver_pending()
    failed_attempt = row(db, command_id)
    assert failed_attempt["delivery_status"] == "pending"
    assert failed_attempt["failure_reason"] == "delivery_attempt_failed"
    assert failed_attempt["delivery_attempts"] == 1


def test_expired_and_superseded_commands_never_deliver(db):
    expired = command(db)
    superseded = command(db, payload={"device": "ec"})
    past = iso(utc_now() - timedelta(seconds=1))
    conn = db.get_connection()
    conn.execute("UPDATE node_commands SET expires_at = ? WHERE command_id = ?", (past, expired))
    conn.execute(
        """
        UPDATE node_commands SET delivery_status = 'superseded', terminal_at = ?
        WHERE command_id = ?
        """,
        (NOW, superseded),
    )
    conn.execute("UPDATE node_runtime_state SET connectivity_status = 'online', offline_since = NULL")
    mqtt = MQTT()
    DeliveryEngine(db, mqtt)._deliver_pending()
    assert row(db, expired)["delivery_status"] == "expired"
    assert row(db, superseded)["delivery_status"] == "superseded"
    assert mqtt.messages == []


def test_ack_requires_exact_command_id_and_is_idempotent(db):
    first = command(db)
    second = command(db, payload={"device": "ec"})
    conn = db.get_connection()
    for command_id in (first, second):
        conn.execute(
            """
            UPDATE node_commands SET delivery_status = 'sent', last_sent_at = ?,
                delivery_attempts = 1, ack_deadline_at = ? WHERE command_id = ?
            """,
            (NOW, "2026-08-09T12:01:00Z", command_id),
        )
    ws = WS()
    handler = AckHandler(db, ws)
    handler._handle_ack("n1", "calibrate", "started", {
        "command_id": first, "device": "ph"
    })
    assert row(db, first)["delivery_status"] == "completed"
    assert row(db, second)["delivery_status"] == "sent"
    assert ws.events[-1][2]["node_id"] == "n1"
    event_count = len(ws.events)
    handler._handle_ack("n1", "calibrate", "started", {"command_id": first})
    handler._handle_ack("n1", "calibrate", "started", {"command_id": "cmd_unknown"})
    handler._handle_ack("n1", "calibrate", "started", {})
    assert len(ws.events) == event_count


def test_rejected_ack_is_failed_and_raw_ack_is_retained(db):
    command_id = command(db)
    db.get_connection().execute(
        "UPDATE node_commands SET delivery_status='sent', last_sent_at=?, delivery_attempts=1 WHERE command_id=?",
        (NOW, command_id),
    )
    AckHandler(db)._handle_ack("n1", "calibrate", "rejected", {
        "command_id": command_id, "reason": "not_calibratable", "device": "ph"
    })
    rejected = row(db, command_id)
    assert rejected["delivery_status"] == "failed"
    assert rejected["ack_status"] == "rejected"
    assert rejected["ack_reason"] == "not_calibratable"
    assert json.loads(rejected["ack_payload_json"]) == {"device": "ph"}


def test_config_push_is_not_applied_until_correlated_ack(db):
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO node_config_revisions
           (node_id,config_version,payload_json,origin,created_at)
           VALUES ('n1',1,'{"devices":{},"intervals":{}}','user_edit',?)""",
        (NOW,),
    )
    conn.execute(
        """INSERT INTO node_config_state
           (node_id,desired_config_version,sync_status,created_at,updated_at)
           VALUES ('n1',1,'pending_delivery',?,?)""",
        (NOW, NOW),
    )
    with db.transaction() as txn:
        config = create_command(txn, "n1", "config", config_version=1)
        command_id = config["command_id"]
    conn.execute(
        "UPDATE node_runtime_state SET connectivity_status='online', offline_since=NULL"
    )
    mqtt = MQTT()
    DeliveryEngine(db, mqtt)._deliver_pending()
    assert row(db, command_id)["delivery_status"] == "sent"
    assert conn.execute(
        "SELECT sync_status,last_applied_config_version FROM node_config_state"
    ).fetchone()[:] == ("pending_ack", None)

    AckHandler(db)._handle_ack("n1", "config", "applied", {
        "command_id": command_id, "config_version": 1
    })
    assert row(db, command_id)["delivery_status"] == "completed"
    assert conn.execute(
        "SELECT sync_status,last_applied_config_version FROM node_config_state"
    ).fetchone()[:] == ("in_sync", 1)


def test_ack_timeout_requeues_same_command_with_backoff(db):
    command_id = command(db)
    conn = db.get_connection()
    conn.execute(
        """
        UPDATE node_commands SET delivery_status='sent', last_sent_at=?,
            delivery_attempts=1, ack_deadline_at=? WHERE command_id=?
        """,
        (NOW, "2000-01-01T00:00:00Z", command_id),
    )
    DeliveryEngine(db, MQTT(connected=False))._deliver_pending()
    timed_out = row(db, command_id)
    assert timed_out["delivery_status"] == "pending"
    assert timed_out["failure_reason"] == "ack_timeout"
    assert timed_out["next_attempt_at"] is not None


def test_retry_creates_new_history_record(db):
    old_id = command(db)
    db.get_connection().execute(
        """
        UPDATE node_commands SET delivery_status='failed',
            failure_reason='transport_failed', terminal_at=? WHERE command_id=?
        """,
        (NOW, old_id),
    )
    result = retry_command("n1", old_id, db)
    assert result["command_id"] != old_id
    assert result["retry_of_command_id"] == old_id
    assert result["delivery_status"] == "pending"
    assert row(db, old_id)["delivery_status"] == "failed"


def test_unsupported_find_and_runtime_create_no_command(db):
    for call in (create_find, create_on_demand):
        with pytest.raises(HTTPException) as exc:
            call("n1", db)
        assert exc.value.status_code == 422
        assert exc.value.detail["error"] == "firmware_not_supported"
    count = db.get_connection().execute("SELECT COUNT(*) FROM node_commands").fetchone()[0]
    assert count == 0


def test_migration_005_upgrades_existing_commands(monkeypatch, tmp_path):
    source = migrate.MIGRATIONS_DIR
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for version in ("001", "002", "003", "004"):
        shutil.copy(next(source.glob(f"{version}_*.sql")), migrations)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", migrations)
    path = str(tmp_path / "upgrade.db")
    migrate.run_migrations(path)
    manager = SQLiteManager(path)
    conn = manager.get_connection()
    conn.execute("INSERT INTO gardens VALUES ('g1','G',NULL,0,?,?)", (NOW, NOW))
    conn.execute(
        """INSERT INTO nodes (node_id,garden_id,provisioning_state,discovered_at,created_at,updated_at)
           VALUES ('n1','g1','provisioned',?,?,?)""", (NOW, NOW, NOW)
    )
    conn.execute(
        """INSERT INTO node_commands
           (command_id,node_id,cmd_type,payload_json,delivery_status,created_at)
           VALUES ('cmd_old','n1','calibrate','{}','pending',?)""", (NOW,)
    )
    conn.execute(
        """INSERT INTO node_commands
           (command_id,node_id,cmd_type,payload_json,delivery_status,ack_status,
            ack_reason,created_at,last_sent_at,acked_at)
           VALUES ('cmd_rejected','n1','calibrate','{}','completed','rejected',
                   'not_calibratable',?,?,?)""", (NOW, NOW, NOW)
    )
    manager.close()
    shutil.copy(source / "005_command_truth.sql", migrations)
    migrate.run_migrations(path)
    upgraded = SQLiteManager(path)
    old = upgraded.get_connection().execute(
        "SELECT * FROM node_commands WHERE command_id='cmd_old'"
    ).fetchone()
    assert old["delivery_status"] == "pending"
    assert old["retry_of_command_id"] is None
    assert old["delivery_attempts"] == 0
    rejected = upgraded.get_connection().execute(
        "SELECT * FROM node_commands WHERE command_id='cmd_rejected'"
    ).fetchone()
    assert rejected["delivery_status"] == "failed"
    assert rejected["ack_status"] == "rejected"
    assert upgraded.get_connection().execute(
        "SELECT MAX(version) FROM schema_version"
    ).fetchone()[0] == 5


# ── Config restart expectation ────────────────────────────────
#
# The firmware branches on the topic a config arrives on: an initial config on
# the unprovisioned topic is applied in place (ack restart=false), while a
# reconfiguration on the provisioned topic acks restart=true and reboots.
# The hub used to record restart_expected=True for every config command.


def config_body():
    return {
        "power_policy": "wired",
        "devices": {"air_1": {"type": "bme280", "pin": None}},
        "intervals": {"air_1": 30},
    }


def config_app(db):
    app = FastAPI()
    app.state.db = db
    app.include_router(onboarding_router)
    return app


def prepare_config_node(db, provisioning_state):
    conn = db.get_connection()
    conn.execute(
        "UPDATE nodes SET provisioning_state=?, board_profile_id='bp_devkit30' "
        "WHERE node_id='n1'",
        (provisioning_state,),
    )
    conn.execute(
        "INSERT INTO node_config_state (node_id, sync_status, created_at, updated_at) "
        "VALUES ('n1', 'unknown', ?, ?)",
        (NOW, NOW),
    )


def test_config_restart_expected_follows_the_delivery_topic():
    # The unprovisioned states are exactly the ones routed to the
    # unprovisioned cmd topic, where the firmware applies in place.
    for state in UNPROVISIONED_STATES:
        assert config_restart_expected(state) is False
        assert _resolve_topic("n1", state) == "nodegarden/unprovisioned/n1/cmd"
    assert config_restart_expected("provisioned") is True
    assert _resolve_topic("n1", "provisioned") == "nodegarden/n1/cmd"


def test_onboarding_config_command_expects_no_restart(db):
    prepare_config_node(db, "discovered")

    with ASGITestClient(config_app(db)) as client:
        response = client.post("/api/nodes/n1/config", json=config_body())

    assert response.status_code == 201
    body = response.json()
    assert body["command"]["restart_expected"] is False

    conn = db.get_connection()
    stored = conn.execute(
        "SELECT restart_expected FROM node_commands WHERE command_id=?",
        (body["command"]["command_id"],),
    ).fetchone()
    assert stored["restart_expected"] == 0
    revision = conn.execute(
        "SELECT origin FROM node_config_revisions WHERE node_id='n1'"
    ).fetchone()
    assert revision["origin"] == "onboarding"


def test_reconfiguring_a_provisioned_node_still_expects_a_restart(db):
    prepare_config_node(db, "provisioned")

    with ASGITestClient(config_app(db)) as client:
        response = client.post("/api/nodes/n1/config", json=config_body())

    assert response.status_code == 201
    body = response.json()
    assert body["command"]["restart_expected"] is True

    conn = db.get_connection()
    stored = conn.execute(
        "SELECT restart_expected FROM node_commands WHERE command_id=?",
        (body["command"]["command_id"],),
    ).fetchone()
    assert stored["restart_expected"] == 1
    revision = conn.execute(
        "SELECT origin FROM node_config_revisions WHERE node_id='n1'"
    ).fetchone()
    assert revision["origin"] == "user_edit"


def test_startup_reconciler_reuses_the_node_state_for_restart_expectation(db):
    prepare_config_node(db, "onboarding")
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO node_config_revisions "
        "(node_id, config_version, payload_json, origin, created_at) "
        "VALUES ('n1', 7, '{}', 'onboarding', ?)",
        (NOW,),
    )
    conn.execute(
        "UPDATE node_config_state SET desired_config_version=7, "
        "sync_status='pending_delivery' WHERE node_id='n1'"
    )

    assert _reconcile_stale_config_sync(conn) == 1

    created = conn.execute(
        "SELECT restart_expected, origin FROM node_commands "
        "WHERE node_id='n1' AND cmd_type='config'"
    ).fetchone()
    assert created["origin"] == "system"
    assert created["restart_expected"] == 0


# ── The active filter ──────────────────────────────────────────
#
# "Active" is two statuses, so `delivery_status` cannot express it. Onboarding
# needs the distinction to recover a running config after a browser refresh
# WITHOUT adopting an older completed one — which is how a finished setup would
# end up vouching for a new attempt.


def config_command(db, version):
    """A config command as the schema requires one: a version that points at a
    real revision, and no payload of its own."""
    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO node_config_revisions (node_id, config_version,
               payload_json, origin, created_at)
               VALUES ('n1', ?, '{}', 'user_edit', ?)""",
            (version, NOW),
        )
        return create_command(
            conn, "n1", "config", config_version=version,
        )["command_id"]


def commands_app(db):
    app = FastAPI()
    app.state.db = db
    app.include_router(commands_router)
    return app


def list_commands(db, **params):
    with ASGITestClient(commands_app(db)) as client:
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return client.get(f"/api/nodes/n1/commands?{query}").json()["items"]


def test_active_returns_only_what_the_hub_is_still_working_on(db):
    """`idx_commands_one_active_config` already makes two live config commands
    impossible, so the interesting case is one live command beside a finished
    one — exactly the state a browser refresh has to read correctly."""
    done = config_command(db, 1)
    conn = db.get_connection()
    conn.execute("UPDATE node_commands SET delivery_status='completed', "
                 "ack_status='applied', acked_at=?, last_sent_at=?, "
                 "terminal_at=? WHERE command_id=?", (NOW, NOW, NOW, done))
    conn.commit()

    live = config_command(db, 2)
    conn.execute("UPDATE node_commands SET delivery_status='sent', "
                 "last_sent_at=? WHERE command_id=?", (NOW, live))
    conn.commit()

    active = [c["command_id"] for c in list_commands(db, cmd_type="config", active="true")]
    assert active == [live], "a finished setup is never adopted as the live one"

    terminal = {c["command_id"] for c in list_commands(db, cmd_type="config", active="false")}
    assert terminal == {done}

    # Omitted, the filter does not apply at all.
    assert len(list_commands(db, cmd_type="config")) == 2


def test_the_schema_forbids_a_second_live_config_command(db):
    """Double-submit protection is structural, not a frontend courtesy."""
    config_command(db, 1)
    with pytest.raises(sqlite3.IntegrityError):
        config_command(db, 2)


def test_active_commands_are_scoped_to_the_current_generation(db):
    """A node that reassociated mid-setup has no active command from before:
    the previous generation's attempt is history, and adopting it would show
    progress for a registration the node has moved on from."""
    stale = config_command(db, 1)
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO node_lifecycle_history (generation_id, node_id,
           generation_number, discovered_at, created_at)
           VALUES ('g-2', 'n1', 2, ?, ?)""", (NOW, NOW))
    conn.execute("UPDATE nodes SET registration_generation='g-2' WHERE node_id='n1'")
    conn.commit()

    assert list_commands(db, cmd_type="config", active="true") == []
    with ASGITestClient(commands_app(db)) as client:
        assert client.get(f"/api/nodes/n1/commands/{stale}").status_code == 404
