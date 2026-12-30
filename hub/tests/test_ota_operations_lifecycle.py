"""OTA H3-B1: migration 018, lifecycle coupling and coexistence.

The lifecycle triggers must close OTA operations honestly at every
registration boundary — removal, reinstall, reassociation — through the
product's own code paths, and must never change or break what those paths do
for config, calibration, camera or any other command.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from nodegarden.api.nodes import delete_node
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.commands.service import create_command
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init import migrate
from nodegarden.ota import operations as ops
from ota_operation_fixtures import (
    ARTIFACT,
    NOW,
    OLD_BUILD,
    OLD_VERSION,
    add_node,
    at,
    create,
    database,
    drive,
    event,
    generation,
    op,
    transport,
)
from test_firmware_reinstall_recovery import (
    NODE as REFLASH_NODE,
    _provisioned_node,
    _reflash_announcement,
)


@pytest.fixture
def db(tmp_path):
    return database(tmp_path)


def _request():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))


class MQTT:
    is_connected = True

    def __init__(self):
        self.messages = []

    def publish(self, topic, payload, qos=1):
        self.messages.append((topic, json.loads(payload), qos))


# ── Migration ──────────────────────────────────────────────────

def test_a_fresh_database_carries_the_operation_model(db):
    conn = db.get_connection()
    assert conn.execute(
        "SELECT MAX(version) FROM schema_version").fetchone()[0] == 26  # 018 + 019 + 020 + 021 + 022 + 023 + 024 + 025 + 026
    names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'index', "
        "'trigger')")}
    assert {"ota_operations", "ota_operation_events", "ota_requests",
            "idx_commands_one_active_ota", "idx_ota_one_unresolved_per_node",
            "ota_transport_closed", "ota_node_lifecycle_boundary",
            "ota_operation_transition_guard"} <= names
    assert conn.execute("SELECT COUNT(*) FROM ota_operations").fetchone()[0] == 0


def _schema_017(tmp_path, monkeypatch):
    source = migrate.MIGRATIONS_DIR
    old = tmp_path / "migrations-017"
    old.mkdir()
    for sql in sorted(source.glob("*.sql")):
        if int(sql.name.split("_", 1)[0]) <= 17:
            shutil.copy(sql, old)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", old)
    path = str(tmp_path / "upgrade.db")
    migrate.run_migrations(path)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", source)
    return path


def test_upgrade_from_017_closes_historical_active_ota_rows(
        tmp_path, monkeypatch):
    path = _schema_017(tmp_path, monkeypatch)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 17
    conn.execute("INSERT INTO gardens VALUES ('g1','G',NULL,0,?,?)", (NOW, NOW))
    for node in ("n1", "n2"):
        conn.execute(
            "INSERT INTO nodes (node_id, garden_id, provisioning_state, "
            "discovered_at, created_at, updated_at) "
            "VALUES (?, 'g1', 'provisioned', ?, ?, ?)", (node, NOW, NOW, NOW))
    rows = [
        # Two active rows for one node: possible before 018 (no index).
        ("cmd_o1", "n1", "ota", "pending", None, None, None),
        ("cmd_o2", "n1", "ota", "pending", None, None, None),
        ("cmd_o3", "n2", "ota", "sent", NOW, None, None),
        ("cmd_o4", "n2", "ota", "completed", NOW, "started", NOW),
        ("cmd_c1", "n1", "calibrate", "pending", None, None, None),
        ("cmd_f1", "n2", "find", "sent", NOW, None, None),
    ]
    for cid, node, kind, status, sent, ack, acked in rows:
        conn.execute(
            """INSERT INTO node_commands (command_id, node_id, cmd_type,
                   payload_json, delivery_status, last_sent_at, ack_status,
                   acked_at, terminal_at, created_at)
               VALUES (?, ?, ?, '{}', ?, ?, ?, ?, ?, ?)""",
            (cid, node, kind, status, sent, ack, acked,
             NOW if status == "completed" else None, NOW))
    conn.commit()
    conn.close()

    migrate.run_migrations(path)

    manager = SQLiteManager(path)
    conn = manager.get_connection()
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 26  # through 026
    status = {r["command_id"]: r for r in conn.execute(
        "SELECT * FROM node_commands")}
    for cid in ("cmd_o1", "cmd_o2", "cmd_o3"):
        assert status[cid]["delivery_status"] == "failed", cid
        assert status[cid]["failure_reason"] == "firmware_not_supported"
        assert status[cid]["terminal_at"] is not None
        assert status[cid]["ack_status"] is None
    assert status["cmd_o4"]["delivery_status"] == "completed"
    assert status["cmd_o4"]["ack_status"] == "started"
    assert status["cmd_c1"]["delivery_status"] == "pending"
    assert status["cmd_f1"]["delivery_status"] == "sent"
    assert status["cmd_c1"]["failure_reason"] is None
    assert conn.execute("SELECT COUNT(*) FROM ota_operations").fetchone()[0] == 0
    # The one-active index now holds.
    create_command(conn, "n1", "ota")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        create_command(conn, "n1", "ota")


def test_a_legacy_ota_row_without_an_operation_is_still_never_sent(db):
    add_node(db)
    conn = db.get_connection()
    create_command(conn, "n1", "ota", payload={"version": "1.2.3"})
    mqtt = MQTT()
    DeliveryEngine(db, mqtt)._deliver_pending()
    row = conn.execute("SELECT * FROM node_commands").fetchone()
    assert (row["delivery_status"], row["failure_reason"]) == (
        "failed", "ota_operation_missing")
    assert mqtt.messages == []


def test_the_live_delivery_tick_never_sends_a_legacy_operation(db):
    add_node(db)
    oid = create(db, now=None).operation["operation_id"]
    mqtt = MQTT()
    DeliveryEngine(db, mqtt)._deliver_pending()
    assert mqtt.messages == []
    assert op(db, oid)["state"] == "queued"
    assert op(db, oid)["dispatch_attempted_at"] is None


# ── Removal (the real endpoint) ────────────────────────────────

REMOVAL = {
    "queued": "cancelled",
    "dispatched": "abandoned",
    "downloading": "abandoned",
    "installed": "abandoned",
    "verifying": "abandoned",
    "unknown": "abandoned",
}


@pytest.mark.parametrize("state", sorted(REMOVAL))
def test_removal_closes_the_operation_administratively(db, state):
    add_node(db)
    oid = drive(db, state)
    delete_node("n1", _request(), db)

    row = op(db, oid)
    assert row["state"] == REMOVAL[state]
    assert row["outcome_reason"] == "node_removed"
    # Administrative closure is never a node-observed outcome.
    assert row["outcome_source"] in ("lifecycle", "transport")
    assert row["state"] not in ("failed", "rolled_back", "declined",
                                "succeeded")
    if state == "queued":
        assert row["dispatch_attempted_at"] is None
    else:
        assert row["dispatch_attempted_at"] is not None
    assert transport(db, oid)["delivery_status"] in (
        "failed", "superseded", "expired", "completed")
    removed = db.get_connection().execute(
        "SELECT removed_at FROM nodes WHERE node_id = 'n1'").fetchone()[0]
    assert removed is not None


def test_removal_does_the_same_to_other_commands_with_or_without_ota(db):
    def other_commands(node_id):
        conn = db.get_connection()
        create_command(conn, node_id, "calibrate", payload={"device": "ph_1"})
        create_command(conn, node_id, "camera_capture", payload={})
        sent = create_command(conn, node_id, "find", payload={})
        conn.execute("UPDATE node_commands SET delivery_status = 'sent', "
                     "last_sent_at = ? WHERE command_id = ?",
                     (NOW, sent["command_id"]))

    def outcome(node_id):
        return sorted(
            (r["cmd_type"], r["delivery_status"], r["failure_reason"])
            for r in db.get_connection().execute(
                "SELECT * FROM node_commands WHERE node_id = ? "
                "AND cmd_type <> 'ota'", (node_id,)))

    add_node(db, "with")
    add_node(db, "without")
    drive(db, "downloading", "with")
    other_commands("with")
    other_commands("without")
    delete_node("with", _request(), db)
    delete_node("without", _request(), db)
    assert outcome("with") == outcome("without")
    assert {s for _, s, _ in outcome("with")} == {"failed"}


# ── Reinstall and reassociation (the real discovery path) ──────

def _reflash_node(db):
    _provisioned_node(db)
    db.get_connection().execute(
        "UPDATE node_runtime_state SET power_policy = 'wired', "
        "fw_version = ?, fw_build_hash = ? WHERE node_id = ?",
        (OLD_VERSION, OLD_BUILD, REFLASH_NODE))
    db.get_connection().commit()


@pytest.mark.parametrize("state, closed", [
    ("queued", "cancelled"), ("dispatched", "abandoned"),
    ("downloading", "abandoned"), ("unknown", "abandoned")])
def test_a_reinstall_supersedes_the_operation_and_still_repairs(
        db, state, closed):
    _reflash_node(db)
    old_generation = generation(db, REFLASH_NODE)
    oid = drive(db, state, REFLASH_NODE)

    _reflash_announcement(db)

    new_generation = generation(db, REFLASH_NODE)
    assert new_generation != old_generation
    row = op(db, oid)
    assert (row["state"], row["outcome_reason"], row["outcome_source"]) == (
        closed, "generation_replaced", "lifecycle")
    cmd = transport(db, oid)
    assert cmd["delivery_status"] in ("superseded", "completed", "expired")
    if state in ("queued", "dispatched"):
        assert (cmd["delivery_status"], cmd["failure_reason"]) == (
            "superseded", "ota_operation_closed")
    # The recovery's own work is unchanged: config replayed in G2.
    config = db.get_connection().execute(
        "SELECT * FROM node_commands WHERE node_id = ? AND cmd_type = 'config' "
        "ORDER BY created_at DESC LIMIT 1", (REFLASH_NODE,)).fetchone()
    assert config["delivery_status"] == "pending"
    assert config["generation_id"] == new_generation


def test_a_late_event_from_the_old_generation_changes_nothing(db):
    _reflash_node(db)
    oid = drive(db, "downloading", REFLASH_NODE)
    old = op(db, oid)
    _reflash_announcement(db)
    result = event(db, oid, "installed", {"boot_id": "boot-1"},
                   generation_id=old["node_generation"])
    assert result.disposition == "ignored_terminal"
    other = ops.record_node_event(
        db, node_id=REFLASH_NODE, command_id=old["command_id"],
        node_generation=generation(db, REFLASH_NODE), event="installed",
        detail={"boot_id": "boot-1"}, now=at(60))
    assert other.disposition == "uncorrelated"
    assert op(db, oid)["state"] == "abandoned"


def test_reassociation_starts_clean_and_unblocks_the_node(db):
    _reflash_node(db)
    oid = drive(db, "unknown", REFLASH_NODE)
    delete_node(REFLASH_NODE, _request(), db)
    assert op(db, oid)["state"] == "abandoned"
    _reflash_announcement(db)                    # removed board comes back

    conn = db.get_connection()
    assert op(db, oid)["state"] == "abandoned"   # untouched by the return
    conn.execute(
        "UPDATE nodes SET garden_id = 'g1', provisioning_state = 'provisioned',"
        " provisioned_at = ? WHERE node_id = ?", (NOW, REFLASH_NODE))
    conn.execute(
        "UPDATE node_runtime_state SET power_policy = 'wired' "
        "WHERE node_id = ?", (REFLASH_NODE,))
    fresh = create(db, REFLASH_NODE).operation
    assert fresh["node_generation"] == generation(db, REFLASH_NODE)
    assert fresh["node_generation"] != op(db, oid)["node_generation"]


def test_a_generation_change_releases_the_transport_index(db):
    add_node(db)
    oid = drive(db, "dispatched")
    db.get_connection().execute(
        "UPDATE nodes SET registration_generation = 'gen_next' "
        "WHERE node_id = 'n1'")
    assert op(db, oid)["state"] == "abandoned"
    assert transport(db, oid)["delivery_status"] == "superseded"
    # Runtime facts of the previous generation never make the new one
    # eligible ...
    with pytest.raises(ops.OtaRefused) as exc:
        create(db)
    assert exc.value.code == "power_policy_not_eligible"
    # ... once the new generation reports, the node is free again.
    db.get_connection().execute(
        "UPDATE node_runtime_state SET generation_id = 'gen_next' "
        "WHERE node_id = 'n1'")
    assert create(db).outcome == "created"


def test_the_lifecycle_trigger_leaves_other_commands_as_they_were(db):
    add_node(db)
    conn = db.get_connection()
    create_command(conn, "n1", "calibrate", payload={"device": "ph_1"})
    create_command(conn, "n1", "camera_capture", payload={})
    before = [dict(r) for r in conn.execute(
        "SELECT * FROM node_commands ORDER BY command_id")]
    conn.execute("UPDATE nodes SET registration_generation = 'gen_next' "
                 "WHERE node_id = 'n1'")
    after = [dict(r) for r in conn.execute(
        "SELECT * FROM node_commands ORDER BY command_id")]
    assert after == before


def test_closure_does_not_claim_the_installation_stopped(db):
    add_node(db)
    oid = drive(db, "installed")
    delete_node("n1", _request(), db)
    row = op(db, oid)
    assert row["state"] == "abandoned"
    assert row["installed_at"] is not None       # evidence kept as it was
    assert row["confirmed_at"] is None
    lifecycle = [e for e in ops.operation_events(db.get_connection(), oid)
                 if e["source"] == "lifecycle"]
    assert [(e["event"], e["from_state"], e["to_state"]) for e in lifecycle] \
        == [("node_removed", "installed", "abandoned")]


# ── Evidence retention ─────────────────────────────────────────

def test_operations_events_and_requests_cannot_be_deleted(db):
    add_node(db)
    oid = create(db, request_key="req-1").operation["operation_id"]
    conn = db.get_connection()
    for statement in (
        "DELETE FROM ota_operations",
        "DELETE FROM ota_operation_events",
        "DELETE FROM ota_requests",
        "UPDATE ota_operation_events SET event = 'x'",
        "UPDATE ota_requests SET created_at = 'x'",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="ota_evidence"):
            conn.execute(statement)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("DELETE FROM node_commands WHERE command_id = ?",
                     (op(db, oid)["command_id"],))
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("DELETE FROM nodes WHERE node_id = 'n1'")
    assert conn.execute("SELECT COUNT(*) FROM ota_operation_events "
                        "WHERE operation_id = ?", (oid,)).fetchone()[0] == 1


def test_an_unbound_command_can_still_be_deleted(db):
    """Negative control: the restriction is the OTA reference, not a
    blanket change to node_commands."""
    add_node(db)
    create(db)
    conn = db.get_connection()
    find = create_command(conn, "n1", "find", payload={})
    conn.execute("DELETE FROM node_commands WHERE command_id = ?",
                 (find["command_id"],))


def test_without_the_delete_trigger_events_would_still_protect_operations(db):
    """Negative control: dropping the trigger exposes the RESTRICT key."""
    add_node(db)
    create(db)
    conn = db.get_connection()
    conn.execute("DROP TRIGGER ota_operations_no_delete")
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("DELETE FROM ota_operations")


def test_without_the_transport_trigger_expiry_would_strand_the_operation(db):
    """Negative control for ota_transport_closed."""
    add_node(db)
    oid = create(db).operation["operation_id"]
    conn = db.get_connection()
    conn.execute("DROP TRIGGER ota_transport_closed")
    ops.reconcile_deadlines(db, now=at(24 * 3600))
    assert transport(db, oid)["delivery_status"] == "expired"
    assert op(db, oid)["state"] == "queued"


def test_without_the_lifecycle_trigger_removal_would_strand_it(db):
    """Negative control for ota_node_lifecycle_boundary."""
    add_node(db)
    oid = drive(db, "downloading")
    db.get_connection().execute("DROP TRIGGER ota_node_lifecycle_boundary")
    delete_node("n1", _request(), db)
    assert op(db, oid)["state"] == "downloading"
