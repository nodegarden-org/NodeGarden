"""OTA H3-B1: persistent OTA operations — creation, transitions, evidence.

Lifecycle coupling, migration and coexistence with the existing command
flows are in ``test_ota_operations_lifecycle.py``.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time

import pytest

from nodegarden.commands import service as command_service
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands import delivery
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ota import operations as ops
from nodegarden.ota.firmware_store import FirmwareStore
from nodegarden.ota.operations import (
    ArtifactBinding,
    OtaIdempotencyConflict,
    OtaOperationConflict,
    OtaRefused,
)
from nodegarden.ota.policy import DEFAULT_POLICY, OtaPolicy
from ota_operation_fixtures import (
    ARTIFACT,
    ARTIFACT_B,
    BOOT_NEW,
    BOOT_OLD,
    NOW,
    OLD_BUILD,
    OLD_VERSION,
    SHA_A,
    TARGET_BUILD,
    TARGET_VERSION,
    add_node,
    at,
    confirmed_detail,
    create,
    database,
    drive,
    event,
    generation,
    health,
    op,
    transport,
)


@pytest.fixture
def db(tmp_path):
    return database(tmp_path)


def _count(db, table: str) -> int:
    return db.get_connection().execute(
        f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _events(db, oid):
    return ops.operation_events(db.get_connection(), oid)


# ── Gates ──────────────────────────────────────────────────────

def test_ota_is_supported_but_never_user_retryable():
    assert "ota" in command_service.FIRMWARE_SUPPORTED_COMMANDS
    assert "ota" not in command_service.USER_RETRYABLE_COMMANDS


def test_the_production_gate_creates_nothing_for_a_legacy_node(db):
    add_node(db)
    with pytest.raises(OtaRefused) as exc:
        ops.create_operation(db, node_id="n1", artifact=ARTIFACT, now=NOW)
    assert exc.value.code == "node_ota_unsupported"
    assert _count(db, "node_commands") == 0
    assert _count(db, "ota_operations") == 0
    assert _count(db, "ota_requests") == 0


def test_closing_the_command_gate_blocks_creation(db, monkeypatch):
    add_node(db)
    monkeypatch.setattr(command_service, "FIRMWARE_SUPPORTED_COMMANDS",
                        command_service.FIRMWARE_SUPPORTED_COMMANDS - {"ota"})
    assert not ops.PRODUCTION_GATE.global_enabled()
    with pytest.raises(OtaRefused) as exc:
        ops.create_operation(db, node_id="n1", artifact=ARTIFACT, now=NOW)
    assert exc.value.code == "firmware_not_supported"
    assert _count(db, "node_commands") == 0


# ── Creation ───────────────────────────────────────────────────

def test_creation_binds_transport_operation_and_evidence_at_once(db):
    gen = add_node(db)
    result = create(db)
    assert result.outcome == "created"
    row = result.operation
    assert row["state"] == "queued"
    assert row["node_generation"] == gen
    assert (row["artifact_sha256"], row["artifact_size"]) == (SHA_A, 1000)
    assert (row["target_version"], row["target_build_hash"]) == (
        TARGET_VERSION, TARGET_BUILD)
    assert (row["from_fw_version"], row["from_fw_build_hash"]) == (
        OLD_VERSION, OLD_BUILD)
    assert row["target_policy_source"] == "board_profile_release_target_v1"
    assert row["target_policy_board_profile_id"] == "bp_devkit30"
    assert row["target_policy_board_target"] == "esp32"
    assert row["target_policy_release_target"] == "esp32"
    assert row["dispatch_attempted_at"] is None
    assert row["phase_deadline_at"] == at(24 * 3600)

    cmd = transport(db, row["operation_id"])
    assert cmd["cmd_type"] == "ota"
    assert cmd["delivery_status"] == "pending"
    assert cmd["generation_id"] == gen
    assert cmd["payload_json"] is None      # the operation is the authority
    assert cmd["expires_at"] == at(24 * 3600)
    assert cmd["restart_expected"] == 1 and cmd["expects_ack"] == 1

    events = _events(db, row["operation_id"])
    assert [(e["seq"], e["event"], e["disposition"]) for e in events] == [
        (1, "created", "applied")]


def test_a_failure_between_transport_and_operation_leaves_nothing(
        db, monkeypatch):
    add_node(db)

    def explode(*args, **kwargs):
        raise RuntimeError("power cut between the two inserts")

    monkeypatch.setattr(ops, "_insert_operation", explode)
    with pytest.raises(RuntimeError):
        create(db, request_key="req-1")
    assert _count(db, "node_commands") == 0
    assert _count(db, "ota_operations") == 0
    assert _count(db, "ota_requests") == 0
    # And the node is not blocked by anything half-written.
    monkeypatch.undo()
    assert create(db, request_key="req-1").outcome == "created"


@pytest.mark.parametrize("change, code", [
    (lambda c: c.execute("UPDATE nodes SET removed_at = ? WHERE node_id='n1'",
                         (NOW,)), "node_not_found"),
    (lambda c: c.execute("UPDATE nodes SET provisioning_state='onboarding', "
                         "garden_id=NULL WHERE node_id='n1'"),
     "node_not_provisioned"),
    (lambda c: c.execute("UPDATE nodes SET board_profile_id=NULL "
                         "WHERE node_id='n1'"), "target_unknown"),
    (lambda c: c.execute("UPDATE board_profiles SET firmware_target=NULL "
                         "WHERE board_profile_id='bp_devkit30'"),
     "target_unknown"),
    (lambda c: c.execute("UPDATE board_profiles SET firmware_target='esp32c6' "
                         "WHERE board_profile_id='bp_devkit30'"),
     "target_mismatch"),
    (lambda c: c.execute("UPDATE node_runtime_state SET power_policy='battery' "
                         "WHERE node_id='n1'"), "power_policy_not_eligible"),
    (lambda c: c.execute("UPDATE node_runtime_state SET power_policy=NULL "
                         "WHERE node_id='n1'"), "power_policy_not_eligible"),
    (lambda c: c.execute("DELETE FROM node_runtime_state WHERE node_id='n1'"),
     "power_policy_not_eligible"),
])
def test_creation_refusals_are_fail_closed_and_write_nothing(db, change, code):
    add_node(db)
    change(db.get_connection())
    with pytest.raises(OtaRefused) as exc:
        create(db)
    assert exc.value.code == code
    assert _count(db, "ota_operations") == 0
    assert _count(db, "node_commands") == 0


def test_a_pending_config_blocks_creation(db):
    add_node(db)
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
               payload_json, origin, created_at)
           VALUES ('n1', 1, '{}', 'onboarding', ?)""", (NOW,))
    command_service.create_command(conn, "n1", "config", config_version=1)
    with pytest.raises(OtaRefused) as exc:
        create(db)
    assert exc.value.code == "config_pending"


@pytest.mark.parametrize("artifact, code", [
    (ArtifactBinding("A" * 64, 10, "1", "b"), "invalid_artifact"),
    (ArtifactBinding(SHA_A + "\n", 10, "1", "b"), "invalid_artifact"),
    (ArtifactBinding(SHA_A, 0, "1", "b"), "invalid_artifact"),
    (ArtifactBinding(SHA_A, True, "1", "b"), "invalid_artifact"),
    (ArtifactBinding(SHA_A, DEFAULT_POLICY.app_slot_max_bytes + 1, "1", "b"),
     "artifact_too_large"),
    (ArtifactBinding(SHA_A, 10, "1 0", "b"), "invalid_artifact"),
    (ArtifactBinding(SHA_A, 10, "1", ""), "invalid_artifact"),
])
def test_artifact_bindings_are_validated(db, artifact, code):
    add_node(db)
    with pytest.raises(OtaRefused) as exc:
        create(db, artifact=artifact)
    assert exc.value.code == code


def test_already_current_is_a_no_op_without_an_operation(db):
    add_node(db, fw=(TARGET_VERSION, TARGET_BUILD))
    result = create(db)
    assert result.outcome == "already_current" and result.operation is None
    assert _count(db, "ota_operations") == 0
    assert _count(db, "node_commands") == 0


def test_a_second_request_is_refused_and_never_supersedes(db):
    add_node(db)
    first = create(db).operation
    with pytest.raises(OtaOperationConflict) as exc:
        create(db, artifact=ARTIFACT_B)
    assert exc.value.code == "ota_in_progress"
    assert exc.value.operation_id == first["operation_id"]
    assert op(db, first["operation_id"]) == first


def test_an_unknown_outcome_blocks_the_node(db):
    add_node(db)
    oid = drive(db, "unknown")
    with pytest.raises(OtaOperationConflict) as exc:
        create(db, artifact=ARTIFACT_B)
    assert exc.value.code == "ota_outcome_unknown"
    assert exc.value.operation_id == oid
    # No automatic release, however long it waits.
    assert ops.reconcile_deadlines(db, now=at(365 * 24 * 3600)) == []
    assert op(db, oid)["state"] == "unknown"


def test_a_terminal_operation_releases_the_node(db):
    add_node(db)
    drive(db, "declined")
    assert create(db, artifact=ARTIFACT_B).outcome == "created"


def test_the_unresolved_index_backstops_the_service_check(db):
    add_node(db)
    first = drive(db, "unknown")           # its transport is terminal now
    conn = db.get_connection()
    cmd = command_service.create_command(conn, "n1", "ota")

    def insert():
        conn.execute(
            """INSERT INTO ota_operations (operation_id, command_id, node_id,
                   node_generation, artifact_sha256, artifact_size,
                   target_version, target_build_hash, target_policy_source,
                   target_policy_board_profile_id, target_policy_board_target,
                   target_policy_release_target, state, created_at, updated_at)
               VALUES (?, ?, 'n1', ?, ?, 1, 'v', 'b',
                       'board_profile_release_target_v1', 'bp_devkit30',
                       'esp32', 'esp32', 'queued', ?, ?)""",
            ("ota_" + "0" * 32, cmd["command_id"], generation(db), SHA_A,
             NOW, NOW))

    # The insert guard refuses it first (it also stops INSERT OR REPLACE);
    # beneath it, the partial unique index refuses it on its own.
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_evidence_is_append_only"):
        insert()
    conn.execute("DROP TRIGGER ota_operation_no_replace")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        insert()
    assert op(db, first)["state"] == "unknown"


def test_one_active_ota_transport_per_node(db):
    add_node(db)
    create(db)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        command_service.create_command(db.get_connection(), "n1", "ota")


# ── Immutable identity and insertion guard ─────────────────────

IDENTITY = {
    "operation_id": "'ota_" + "e" * 32 + "'",
    "command_id": "'cmd_other'", "node_id": "'n2'",
    "node_generation": "'gen_other'", "request_key": "'other'",
    "artifact_sha256": "'" + "c" * 64 + "'", "artifact_size": "7",
    "target_version": "'9.9.9'", "target_build_hash": "'zzz'",
    "target_policy_board_profile_id": "'bp_devkit38'",
    "target_policy_board_target": "'esp32c6'",
    "target_policy_release_target": "'esp32c6'",
    "from_fw_version": "'x'", "from_fw_build_hash": "'y'",
    "created_at": "'2030-01-01T00:00:00Z'",
}


@pytest.mark.parametrize("column", sorted(IDENTITY))
def test_the_bound_identity_is_immutable(db, column):
    add_node(db)
    oid = create(db).operation["operation_id"]
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_operation_identity_immutable"):
        db.get_connection().execute(
            f"UPDATE ota_operations SET {column} = {IDENTITY[column]} "
            "WHERE operation_id = ?", (oid,))


def test_bookkeeping_columns_still_move(db):
    """Negative control for the immutability guard."""
    add_node(db)
    oid = create(db).operation["operation_id"]
    db.get_connection().execute(
        "UPDATE ota_operations SET updated_at = ? WHERE operation_id = ?",
        (at(1), oid))
    assert op(db, oid)["updated_at"] == at(1)


def test_a_bound_transport_keeps_its_identity(db):
    add_node(db)
    oid = create(db).operation["operation_id"]
    conn = db.get_connection()
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_transport_identity_immutable"):
        conn.execute("UPDATE node_commands SET generation_id = 'gen_x' "
                     "WHERE command_id = ?", (op(db, oid)["command_id"],))
    other = command_service.create_command(conn, "n1", "find", payload={})
    conn.execute("UPDATE node_commands SET generation_id = 'gen_x' "
                 "WHERE command_id = ?", (other["command_id"],))


@pytest.mark.parametrize("mutate", [
    "state = 'dispatched'",
    "node_generation = 'gen_other'",
    "command_id = 'cmd_find'",
])
def test_an_operation_is_born_queued_on_its_own_pending_transport(db, mutate):
    gen = add_node(db)
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO node_commands (command_id, node_id, cmd_type, "
        "payload_json, delivery_status, created_at) "
        "VALUES ('cmd_find', 'n1', 'find', '{}', 'pending', ?)", (NOW,))
    cmd = command_service.create_command(conn, "n1", "ota")
    values = {"state": "'queued'", "node_generation": f"'{gen}'",
              "command_id": f"'{cmd['command_id']}'"}
    key, value = mutate.split(" = ")
    values[key] = value
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_operation_unbound_transport"):
        conn.execute(
            f"""INSERT INTO ota_operations (operation_id, command_id, node_id,
                   node_generation, artifact_sha256, artifact_size,
                   target_version, target_build_hash, target_policy_source,
                   target_policy_board_profile_id, target_policy_board_target,
                   target_policy_release_target, state, created_at, updated_at,
                   dispatch_attempted_at, dispatch_attempts)
               VALUES ('ota_{'1' * 32}', {values['command_id']}, 'n1',
                       {values['node_generation']}, '{SHA_A}', 1, 'v', 'b',
                       'board_profile_release_target_v1', 'bp_devkit30',
                       'esp32', 'esp32', {values['state']}, '{NOW}', '{NOW}',
                       {"'" + NOW + "'" if 'dispatched' in mutate else 'NULL'},
                       {1 if 'dispatched' in mutate else 0})""")


# ── Idempotency ────────────────────────────────────────────────

def test_the_same_key_and_parameters_replay_the_operation(db):
    add_node(db)
    first = create(db, request_key="req-1")
    again = create(db, request_key="req-1", now=at(30))
    assert first.outcome == "created" and again.outcome == "replayed"
    assert again.operation["operation_id"] == first.operation["operation_id"]
    assert _count(db, "ota_operations") == 1
    assert _count(db, "node_commands") == 1


def test_a_replay_returns_the_operation_even_when_finished(db):
    add_node(db)
    first = create(db, request_key="req-1").operation
    event(db, first["operation_id"], "accepted")      # out of order: queued
    ops.mark_dispatch_attempt(db, first["operation_id"], now=at(10))
    event(db, first["operation_id"], "rejected", {"reason": "battery_low"})
    again = create(db, request_key="req-1")
    assert again.outcome == "replayed"
    assert again.operation["state"] == "declined"


@pytest.mark.parametrize("second", [
    {"artifact": ARTIFACT_B},
    {"request_node_ids": ["n1", "n2"]},
])
def test_the_same_key_with_other_parameters_is_a_conflict(db, second):
    add_node(db)
    add_node(db, "n2")
    create(db, request_key="req-1")
    with pytest.raises(OtaIdempotencyConflict) as exc:
        create(db, request_key="req-1", **second)
    assert exc.value.code == "idempotency_conflict"
    assert _count(db, "ota_operations") == 1


def test_the_same_key_for_a_different_node_is_a_conflict(db):
    add_node(db)
    add_node(db, "n2")
    create(db, "n1", request_key="req-1")
    with pytest.raises(OtaIdempotencyConflict):
        create(db, "n2", request_key="req-1")


def test_a_batch_shares_one_key_across_its_nodes(db):
    add_node(db)
    add_node(db, "n2")
    batch = ["n2", "n1"]
    a = create(db, "n1", request_key="batch-1", request_node_ids=batch)
    b = create(db, "n2", request_key="batch-1", request_node_ids=batch)
    assert a.created and b.created
    assert a.operation["operation_id"] != b.operation["operation_id"]
    again = create(db, "n1", request_key="batch-1",
                   request_node_ids=["n1", "n2", "n1"])
    assert again.outcome == "replayed"
    assert again.operation["operation_id"] == a.operation["operation_id"]
    with pytest.raises(OtaIdempotencyConflict):
        create(db, "n1", request_key="batch-1", request_node_ids=["n1"])
    stored = db.get_connection().execute(
        "SELECT node_ids_json FROM ota_requests").fetchone()[0]
    assert stored == '["n1","n2"]'


def test_a_reused_key_after_a_generation_change_is_a_conflict(db):
    add_node(db)
    first = create(db, request_key="req-1").operation
    db.get_connection().execute(
        "UPDATE nodes SET registration_generation = 'gen_new' "
        "WHERE node_id = 'n1'")
    assert op(db, first["operation_id"])["state"] == "cancelled"
    with pytest.raises(OtaIdempotencyConflict) as exc:
        create(db, request_key="req-1")
    assert exc.value.operation_id == first["operation_id"]


def test_a_reused_key_after_a_target_policy_change_is_a_conflict(db):
    add_node(db)
    create(db, request_key="req-1")
    db.get_connection().execute(
        "UPDATE nodes SET board_profile_id = 'bp_devkit38' WHERE node_id='n1'")
    with pytest.raises(OtaIdempotencyConflict):
        create(db, request_key="req-1")


@pytest.mark.parametrize("key", ["", " ", "a b", "x" * 129, "ä", 5])
def test_request_keys_are_bounded(db, key):
    add_node(db)
    with pytest.raises(OtaRefused) as exc:
        create(db, request_key=key)
    assert exc.value.code == "invalid_request_key"


def _two_racers(tmp_path, monkeypatch, **kwargs):
    """Two connections race to create; the first holds its write lock.

    The first creator pauses inside its transaction, after its rows are
    written and before COMMIT. The second starts only then, so it must wait
    on SQLite's lock and see the committed result — the serialization the
    idempotency and uniqueness rules depend on, shown deterministically.
    """
    path = str(tmp_path / "race.db")
    seeded = database(tmp_path, "race.db")
    add_node(seeded)
    holding, release = threading.Event(), threading.Event()
    original = ops._insert_operation

    def slow_insert(txn, **kw):
        original(txn, **kw)
        if threading.current_thread().name == "first":
            holding.set()
            assert release.wait(10)

    monkeypatch.setattr(ops, "_insert_operation", slow_insert)
    results: dict[str, object] = {}

    def run(name):
        manager = SQLiteManager(path, busy_timeout_ms=15000)
        try:
            results[name] = create(manager, **kwargs)
        except Exception as exc:            # noqa: BLE001 — recorded
            results[name] = exc

    first = threading.Thread(target=run, args=("first",), name="first")
    first.start()
    assert holding.wait(10)
    second = threading.Thread(target=run, args=("second",), name="second")
    second.start()
    time.sleep(0.3)                         # second is now blocked on the lock
    assert "second" not in results
    release.set()
    first.join(15)
    second.join(15)
    return seeded, results


def test_concurrent_duplicates_with_one_key_create_once(tmp_path, monkeypatch):
    db, results = _two_racers(tmp_path, monkeypatch, request_key="req-race")
    assert results["first"].outcome == "created"
    assert results["second"].outcome == "replayed"
    assert (results["second"].operation["operation_id"]
            == results["first"].operation["operation_id"])
    assert _count(db, "ota_operations") == 1
    assert _count(db, "node_commands") == 1
    assert _count(db, "ota_requests") == 1


def test_concurrent_requests_without_a_key_create_once(tmp_path, monkeypatch):
    db, results = _two_racers(tmp_path, monkeypatch)
    assert results["first"].outcome == "created"
    assert isinstance(results["second"], OtaOperationConflict)
    assert results["second"].code == "ota_in_progress"
    assert _count(db, "ota_operations") == 1


# ── The transition table ───────────────────────────────────────

def test_the_python_table_and_the_sql_trigger_agree_pair_by_pair(db):
    conn = db.get_connection()
    for index, state in enumerate(ops.STATES):
        node_id = f"t{index}"
        add_node(db, node_id)
        oid = drive(db, state, node_id)
        assert op(db, oid)["state"] == state, state
        for target in ops.STATES:
            if target == state:
                continue
            # queued -> failed is in the table for the hub only (W1); the
            # trigger keys it on the source, so the probe supplies it.
            extra = (", outcome_source = 'hub'"
                     if (state, target) == ("queued", "failed") else "")
            conn.execute("SAVEPOINT probe")
            try:
                conn.execute(f"UPDATE ota_operations SET state = ?{extra} "
                             "WHERE operation_id = ?", (target, oid))
                message = ""
            except sqlite3.IntegrityError as exc:
                message = str(exc)
            finally:
                conn.execute("ROLLBACK TO probe")
                conn.execute("RELEASE probe")
            refused_by_table = ("ota_operation_illegal_transition" in message
                                or "ota_operation_terminal_final" in message)
            assert refused_by_table == (target not in ops.TRANSITIONS[state]), (
                state, target, message)


def test_without_the_trigger_an_illegal_transition_would_land(db):
    """Negative control: the probe above detects the guard, not chance."""
    add_node(db)
    oid = drive(db, "downloading")
    conn = db.get_connection()
    # downloading -> declined is illegal (a node cannot decline what it
    # already accepted), but satisfies every CHECK.
    illegal = ("UPDATE ota_operations SET state = 'declined', "
               "outcome_reason = 'x', outcome_source = 'node', terminal_at = ?, "
               "phase_deadline_at = NULL WHERE operation_id = ?")
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_operation_illegal_transition"):
        conn.execute(illegal, (at(500), oid))
    conn.execute("DROP TRIGGER ota_operation_transition_guard")
    conn.execute(illegal, (at(500), oid))
    assert op(db, oid)["state"] == "declined"


def test_terminal_outcomes_are_final(db):
    conn = db.get_connection()
    for index, state in enumerate(ops.TERMINAL_STATES):
        add_node(db, f"f{index}")
        oid = drive(db, state, f"f{index}")
        for column, value in (("outcome_reason", "'other'"),
                              ("terminal_at", "'2031-01-01T00:00:00Z'"),
                              ("outcome_source", "'operator'")):
            with pytest.raises(sqlite3.IntegrityError,
                               match="ota_operation_terminal_final"):
                conn.execute(f"UPDATE ota_operations SET {column} = {value} "
                             "WHERE operation_id = ?", (oid,))


def test_evidence_is_write_once(db):
    add_node(db)
    oid = drive(db, "verifying")
    conn = db.get_connection()
    for assignment in ("accepted_at = '2031-01-01T00:00:00Z'",
                       "installed_boot_id = 'boot-9'",
                       "confirmed_boot_id = 'boot-9'",
                       "dispatch_attempted_at = '2031-01-01T00:00:00Z'",
                       "dispatch_attempts = 0",
                       "events_recorded = 0"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"UPDATE ota_operations SET {assignment} "
                         "WHERE operation_id = ?", (oid,))


# ── Schema backstops: a missing value is never evidence (D3) ───
#
# SQLite accepts a CHECK that evaluates to NULL. Each write below leaves one
# piece of required evidence NULL and goes straight to SQL, past the
# service; each also shows the complete write is accepted, so the refusal
# is the missing value's and nothing else's.

def _try(conn, sql, args):
    conn.execute("SAVEPOINT probe")
    try:
        conn.execute(sql, args)
        return None
    except sqlite3.IntegrityError as exc:
        return str(exc)
    finally:
        conn.execute("ROLLBACK TO probe")
        conn.execute("RELEASE probe")


def _set(fields: dict) -> str:
    return ", ".join(f"{column} = ?" for column in fields)


@pytest.mark.parametrize("missing", [
    "confirmed_boot_id", "confirmed_fw_version", "confirmed_fw_build_hash"])
def test_confirmation_needs_its_complete_identity(db, missing):
    add_node(db)
    oid = drive(db, "installed")
    conn = db.get_connection()
    fields = {"state": "verifying", "confirmed_at": at(40),
              "confirmed_boot_id": BOOT_NEW,
              "confirmed_fw_version": TARGET_VERSION,
              "confirmed_fw_build_hash": TARGET_BUILD,
              "phase_deadline_at": at(640)}
    sql = f"UPDATE ota_operations SET {_set(fields)} WHERE operation_id = ?"
    assert _try(conn, sql, (*fields.values(), oid)) is None
    fields[missing] = None
    assert "CHECK" in (_try(conn, sql, (*fields.values(), oid)) or "")
    assert op(db, oid)["state"] == "installed"


@pytest.mark.parametrize("column, value", [
    ("confirmed_boot_id", BOOT_NEW), ("confirmed_fw_version", TARGET_VERSION),
    ("confirmed_fw_build_hash", TARGET_BUILD)])
def test_no_confirmation_field_without_the_confirmation(db, column, value):
    add_node(db)
    oid = drive(db, "installed")
    message = _try(db.get_connection(),
                   f"UPDATE ota_operations SET {column} = ? "
                   "WHERE operation_id = ?", (value, oid))
    assert "CHECK" in (message or "")


@pytest.mark.parametrize("missing", [
    "health_first_at", "health_last_at", "health_last_uptime_s"])
def test_counted_health_evidence_is_complete(db, missing):
    add_node(db)
    oid = drive(db, "verifying")
    conn = db.get_connection()
    fields = {"health_observations": 1, "health_first_at": at(101),
              "health_last_at": at(101), "health_last_uptime_s": 101}
    sql = f"UPDATE ota_operations SET {_set(fields)} WHERE operation_id = ?"
    assert _try(conn, sql, (*fields.values(), oid)) is None
    fields[missing] = None
    # A count without an uptime already meets the write-once trigger; the
    # timestamps only the CHECKs.
    assert _try(conn, sql, (*fields.values(), oid)) is not None


@pytest.mark.parametrize("column, value", [
    ("health_first_at", at(101)), ("health_last_at", at(101)),
    ("health_last_uptime_s", 101)])
def test_no_health_field_without_a_counted_observation(db, column, value):
    add_node(db)
    oid = drive(db, "verifying")
    message = _try(db.get_connection(),
                   f"UPDATE ota_operations SET {column} = ? "
                   "WHERE operation_id = ?", (value, oid))
    assert "CHECK" in (message or "")


def test_success_needs_complete_health_evidence(db):
    """Codex D3: 'succeeded' with a count and an uptime but no health times."""
    add_node(db)
    oid = drive(db, "verifying")
    conn = db.get_connection()
    fields = {"state": "succeeded", "outcome_source": "hub_verification",
              "outcome_reason": "verified", "terminal_at": at(200),
              "phase_deadline_at": None, "health_observations": 1,
              "health_first_at": at(101), "health_last_at": at(101),
              "health_last_uptime_s": 101}
    sql = f"UPDATE ota_operations SET {_set(fields)} WHERE operation_id = ?"
    assert _try(conn, sql, (*fields.values(), oid)) is None
    fields["health_first_at"] = fields["health_last_at"] = None
    assert "CHECK" in (_try(conn, sql, (*fields.values(), oid)) or "")
    assert op(db, oid)["state"] == "verifying"


# ── Evidence cannot be replaced (D4) ───────────────────────────

def _app_connection(db):
    """The hub's own connection settings (SQLiteManager): foreign keys on,
    recursive triggers off — so a REPLACE deletes without delete triggers."""
    conn = db.get_connection()
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA recursive_triggers").fetchone()[0] == 0
    return conn


def _rows(conn, table):
    return [tuple(r) for r in conn.execute(
        f"SELECT * FROM {table} ORDER BY rowid")]


_REWRITE_EVENT = (
    "{verb} INTO ota_operation_events (event_id, operation_id, seq, "
    "recorded_at, source, event, disposition, from_state, to_state) "
    "VALUES (?, ?, ?, ?, 'hub', 'rewritten', 'applied', 'queued', 'queued')")


@pytest.mark.parametrize("verb", ["INSERT OR REPLACE", "REPLACE"])
@pytest.mark.parametrize("key", ["event_id", "operation_and_seq"])
def test_a_recorded_event_cannot_be_replaced(db, verb, key):
    add_node(db)
    oid = create(db).operation["operation_id"]
    conn = _app_connection(db)
    before = _rows(conn, "ota_operation_events")
    first = conn.execute("SELECT * FROM ota_operation_events "
                         "WHERE operation_id = ? AND seq = 1", (oid,)).fetchone()
    # Each case collides on exactly one key: the event id, or the pair.
    args = ((first["event_id"], oid, 99, first["recorded_at"])
            if key == "event_id"
            else (None, oid, first["seq"], first["recorded_at"]))
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_evidence_is_append_only"):
        conn.execute(_REWRITE_EVENT.format(verb=verb), args)
    assert _rows(conn, "ota_operation_events") == before


def test_without_the_insert_guard_a_replace_would_rewrite_history(db):
    """Negative control: the delete trigger alone does not stop it."""
    add_node(db)
    oid = create(db).operation["operation_id"]
    conn = _app_connection(db)
    first = conn.execute("SELECT * FROM ota_operation_events "
                         "WHERE operation_id = ? AND seq = 1", (oid,)).fetchone()
    conn.execute("DROP TRIGGER ota_operation_events_no_replace")
    conn.execute(_REWRITE_EVENT.format(verb="INSERT OR REPLACE"),
                 (first["event_id"], oid, 1, first["recorded_at"]))
    assert [r["event"] for r in _events(db, oid)] == ["rewritten"]


@pytest.mark.parametrize("foreign_keys", [1, 0])
def test_requests_and_operations_cannot_be_replaced(db, foreign_keys):
    """Refused by the insert guards themselves — with foreign keys off too,
    as another writer might connect."""
    add_node(db)
    oid = create(db, request_key="k").operation["operation_id"]
    conn = db.get_connection()
    conn.execute(f"PRAGMA foreign_keys = {foreign_keys}")
    before = {t: _rows(conn, t) for t in ("ota_requests", "ota_operations")}
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_evidence_is_append_only"):
        conn.execute(
            "INSERT OR REPLACE INTO ota_requests (request_key, "
            "request_digest, artifact_sha256, node_ids_json, created_at) "
            "VALUES ('k', ?, ?, '[\"n2\"]', ?)", ("0" * 64, SHA_A, NOW))
    row = dict(op(db, oid))
    columns = [c for c in row if row[c] is not None]
    for changed in ({"target_version": "9.9.9"},
                    {"operation_id": "ota_" + "1" * 32}):
        values = {**{c: row[c] for c in columns}, **changed}
        with pytest.raises(sqlite3.IntegrityError,
                           match="ota_evidence_is_append_only"):
            conn.execute(
                f"INSERT OR REPLACE INTO ota_operations ({', '.join(values)}) "
                f"VALUES ({', '.join('?' * len(values))})",
                tuple(values.values()))
    conn.execute("PRAGMA foreign_keys = 1")
    assert {t: _rows(conn, t) for t in before} == before


# ── Node events: the full matrix ───────────────────────────────

EVENT_DETAIL = {
    "accepted": {},
    "progress": {"bytes": 10, "total": 1000},
    "rejected": {"reason": "battery_low"},
    "already_current": {"fw_version": TARGET_VERSION,
                        "fw_build_hash": TARGET_BUILD},
    "failed": {"reason": "checksum_mismatch"},
    "installed": {"boot_id": BOOT_OLD},
    "confirmed": confirmed_detail(),
    "rolled_back": {"boot_id": BOOT_NEW},
}

# (state, event) -> (disposition, to_state); unlisted unresolved pairs are
# out_of_order, every terminal pair is ignored_terminal.
EXPECTED = {
    ("dispatched", "accepted"): ("applied", "downloading"),
    ("dispatched", "rejected"): ("applied", "declined"),
    ("dispatched", "already_current"): ("applied", "declined"),
    ("dispatched", "failed"): ("applied", "failed"),
    ("dispatched", "installed"): ("applied", "installed"),
    ("downloading", "accepted"): ("duplicate", "downloading"),
    ("downloading", "progress"): ("progress", "downloading"),
    ("downloading", "failed"): ("applied", "failed"),
    ("downloading", "installed"): ("applied", "installed"),
    ("installed", "installed"): ("duplicate", "installed"),
    ("installed", "confirmed"): ("applied", "verifying"),
    ("installed", "rolled_back"): ("applied", "rolled_back"),
    ("verifying", "confirmed"): ("duplicate", "verifying"),
    ("verifying", "rolled_back"): ("applied", "rolled_back"),
    # unknown here was reached from dispatched: nothing was installed.
    ("unknown", "failed"): ("applied", "failed"),
    ("unknown", "installed"): ("applied", "installed"),
}


@pytest.mark.parametrize("state", ops.STATES)
def test_every_event_in_every_state(db, state):
    for index, name in enumerate(ops.NODE_EVENTS):
        node_id = f"m{index}"
        add_node(db, node_id)
        oid = drive(db, state, node_id)
        before = op(db, oid)
        result = event(db, oid, name, EVENT_DETAIL[name], now=at(500))
        if state in ops.TERMINAL_STATES:
            expected = ("ignored_terminal", state)
        else:
            expected = EXPECTED.get((state, name), ("out_of_order", state))
        assert (result.disposition, op(db, oid)["state"]) == expected, (
            state, name)
        if result.disposition != "applied":
            after = op(db, oid)
            for column in ("state", "outcome_reason", "terminal_at",
                           "accepted_at", "installed_at", "confirmed_at",
                           "phase_deadline_at"):
                assert after[column] == before[column], (state, name, column)


def test_a_declined_already_current_is_never_a_success(db):
    add_node(db)
    oid = drive(db, "dispatched")
    event(db, oid, "already_current", EVENT_DETAIL["already_current"])
    row = op(db, oid)
    assert row["state"] == "declined"
    assert row["outcome_reason"] == "node_reports_already_current"
    assert row["outcome_source"] == "node"
    assert transport(db, oid)["ack_status"] == "already_current"


def test_the_schema_refuses_success_without_health_evidence(db):
    add_node(db)
    oid = drive(db, "verifying")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.get_connection().execute(
            "UPDATE ota_operations SET state = 'succeeded', "
            "outcome_reason = 'x', outcome_source = 'hub_verification', "
            "terminal_at = ?, phase_deadline_at = NULL "
            "WHERE operation_id = ?", (at(500), oid))
    add_node(db, "n2")
    other = drive(db, "dispatched", "n2")
    with pytest.raises(sqlite3.IntegrityError):
        db.get_connection().execute(
            "UPDATE ota_operations SET state = 'succeeded', "
            "outcome_reason = 'x', outcome_source = 'hub_verification', "
            "terminal_at = ?, phase_deadline_at = NULL "
            "WHERE operation_id = ?", (at(500), other))


TERMINAL_SOURCES = [
    # (terminal state, a legal predecessor, reason, sources allowed to set it)
    ("succeeded", "verifying", "x", {"hub_verification"}),
    ("failed", "downloading", "x", {"node"}),
    # W1: before any send, the hub — and only the hub — may fail it, and
    # only for a recognised pre-dispatch reason.
    ("failed", "queued", "artifact_missing", {"hub"}),
    ("failed", "queued", "x", set()),
    ("rolled_back", "installed", "x", {"node"}),
    ("declined", "dispatched", "x", {"node"}),
    ("expired", "queued", "x", {"transport"}),
    ("cancelled", "queued", "x", {"transport", "lifecycle"}),
    ("abandoned", "dispatched", "x", {"lifecycle", "operator"}),
]
SOURCES = ("node", "hub", "hub_verification", "transport", "lifecycle",
           "operator")
GUARD_MESSAGES = ("CHECK", "ota_operation_illegal_transition",
                  "ota_hub_failure_after_possible_send")


@pytest.mark.parametrize("terminal, before, reason, allowed", TERMINAL_SOURCES)
def test_each_outcome_can_only_come_from_its_own_source(
        db, terminal, before, reason, allowed):
    """Administrative closure can never pose as a node-observed result, a
    node claim never as verified success, a hub failure never follows a
    send, and so on."""
    add_node(db)
    oid = drive(db, before)
    if terminal == "succeeded":
        health(db, oid, at(101))            # one observation: still verifying
        assert op(db, oid)["health_observations"] == 1
    conn = db.get_connection()
    for source in SOURCES:
        conn.execute("SAVEPOINT probe")
        try:
            conn.execute(
                "UPDATE ota_operations SET state = ?, outcome_reason = ?, "
                "outcome_source = ?, terminal_at = ?, phase_deadline_at = NULL "
                "WHERE operation_id = ?",
                (terminal, reason, source, at(500), oid))
            accepted = True
        except sqlite3.IntegrityError as exc:
            assert any(m in str(exc) for m in GUARD_MESSAGES), (
                terminal, source, exc)
            accepted = False
        finally:
            conn.execute("ROLLBACK TO probe")
            conn.execute("RELEASE probe")
        assert accepted == (source in allowed), (terminal, before, source)


def test_the_full_verified_path(db):
    add_node(db)
    oid = drive(db, "succeeded")
    row = op(db, oid)
    assert row["outcome_source"] == "hub_verification"
    assert row["outcome_reason"] == "verified_running_target"
    assert row["installed_boot_id"] == BOOT_OLD
    assert row["confirmed_boot_id"] == BOOT_NEW
    assert row["health_observations"] == 2
    assert transport(db, oid)["delivery_status"] == "completed"
    assert transport(db, oid)["ack_status"] == "started"
    assert [e["event"] for e in _events(db, oid)] == [
        "created", "dispatch_attempted", "accepted", "installed",
        "confirmed", "verified"]


def test_started_alone_never_succeeds_through_the_generic_ack(db):
    """The generic handler keeps 'started' terminal for the transport and
    never moves the operation; only its deadline does — to unknown."""
    add_node(db)
    oid = drive(db, "dispatched")
    conn = db.get_connection()
    conn.execute("UPDATE node_commands SET delivery_status = 'sent', "
                 "last_sent_at = ? WHERE command_id = ?",
                 (at(10), op(db, oid)["command_id"]))
    assert AckHandler(db)._handle_ack("n1", "ota", "started", {
        "command_id": op(db, oid)["command_id"]})
    assert transport(db, oid)["delivery_status"] == "completed"
    assert op(db, oid)["state"] == "dispatched"
    ops.reconcile_deadlines(db, now=at(24 * 3600))
    assert op(db, oid)["state"] == "unknown"
    assert op(db, oid)["unknown_reason"] == "dispatch_unconfirmed"


@pytest.mark.parametrize("detail, reason", [
    (confirmed_detail(boot=BOOT_OLD), "confirm_without_reboot"),
    (confirmed_detail(version="0.1.0"), "confirmed_identity_mismatch"),
    (confirmed_detail(build=OLD_BUILD), "confirmed_identity_mismatch"),
])
def test_a_contradictory_confirmation_is_unknown(db, detail, reason):
    add_node(db)
    oid = drive(db, "installed")
    assert event(db, oid, "confirmed", detail).to_state == "unknown"
    assert op(db, oid)["unknown_reason"] == reason
    assert op(db, oid)["confirmed_at"] is None


def test_an_unconfirmed_image_is_evidence_only(db):
    add_node(db)
    oid = drive(db, "installed")
    result = event(db, oid, "confirmed",
                   confirmed_detail(img_state="pending_verify"))
    assert result.disposition == "rejected_evidence"
    assert op(db, oid)["state"] == "installed"


def test_a_rollback_without_a_reboot_is_not_one(db):
    add_node(db)
    oid = drive(db, "installed")
    result = event(db, oid, "rolled_back", {"boot_id": BOOT_OLD})
    assert result.disposition == "rejected_evidence"
    assert op(db, oid)["state"] == "installed"


def test_health_needs_repeated_observations_of_the_confirmed_boot(db):
    add_node(db)
    oid = drive(db, "verifying")            # confirmed at +40 s
    assert health(db, oid, at(101)).to_state == "verifying"   # 1 of 2
    assert health(db, oid, at(102)).to_state == "succeeded"


def test_health_needs_the_minimum_healthy_time(db):
    """Both qualifying observations come after the health minimum (B2.4)."""
    add_node(db)
    oid = drive(db, "verifying")            # confirmed at +40 s
    for t in (50, 60, 70, 99):
        assert health(db, oid, at(t)).disposition == "too_early"
    assert op(db, oid)["health_observations"] == 0
    assert health(db, oid, at(100)).to_state == "verifying"   # 1st after min
    assert health(db, oid, at(101)).to_state == "succeeded"


def test_health_from_another_generation_never_counts(db):
    """The domain check, independent of the pipelines' generation gate."""
    add_node(db)
    oid = drive(db, "verifying")
    assert health(db, oid, at(101), generation_id="gen_other",
                  uptime=61).disposition == "uncorrelated"
    assert health(db, oid, at(102), generation_id="gen_other",
                  uptime=62).disposition == "uncorrelated"
    assert op(db, oid)["health_observations"] == 0
    assert op(db, oid)["state"] == "verifying"


def test_a_replayed_observation_is_not_a_second_one(db):
    add_node(db)
    oid = drive(db, "verifying")
    assert health(db, oid, at(101), uptime=61).to_state == "verifying"
    for t in (102, 103):                    # same message, later receipt
        assert health(db, oid, at(t), uptime=61).disposition == "duplicate"
    assert health(db, oid, at(104), uptime=60).disposition == "duplicate"
    assert op(db, oid)["health_observations"] == 1
    assert health(db, oid, at(105), uptime=65).to_state == "succeeded"


def test_the_schema_refuses_a_count_without_a_later_uptime(db):
    add_node(db)
    oid = drive(db, "verifying")
    health(db, oid, at(101), uptime=61)
    conn = db.get_connection()
    for uptime in (61, 50, None):
        with pytest.raises(sqlite3.IntegrityError,
                           match="ota_operation_evidence_write_once"):
            conn.execute(
                "UPDATE ota_operations SET health_observations = 2, "
                "health_last_uptime_s = ? WHERE operation_id = ?",
                (uptime, oid))
    conn.execute("UPDATE ota_operations SET health_observations = 2, "
                 "health_last_uptime_s = 62 WHERE operation_id = ?", (oid,))


def test_health_needs_the_node_to_have_been_up_long_enough(db):
    add_node(db)
    oid = drive(db, "verifying")
    assert health(db, oid, at(101), uptime=30).disposition == "too_early"
    assert health(db, oid, at(102), uptime=59).disposition == "too_early"
    assert op(db, oid)["health_observations"] == 0


@pytest.mark.parametrize("kwargs", [
    {"boot": "boot-3"}, {"version": "0.1.0"}, {"build": OLD_BUILD}])
def test_a_contradicting_observation_makes_the_outcome_unknown(db, kwargs):
    add_node(db)
    oid = drive(db, "verifying")
    assert health(db, oid, at(60), **kwargs).to_state == "unknown"
    assert op(db, oid)["unknown_reason"] == "health_contradiction"


def test_observations_outside_the_window_do_not_count(db):
    add_node(db)
    oid = drive(db, "verifying")
    assert health(db, oid, at(40)).disposition == "out_of_order"  # == confirm
    assert health(db, oid, at(40 + 601)).disposition == "out_of_order"
    assert op(db, oid)["health_observations"] == 0


def test_an_observation_without_a_verifying_operation_does_nothing(db):
    add_node(db)
    oid = drive(db, "installed")
    assert health(db, oid, at(60)).disposition == "no_verifying_operation"


# ── Correlation, duplicates, order, bounds ─────────────────────

def test_events_correlate_by_command_node_and_generation(db):
    add_node(db)
    add_node(db, "n2")
    oid = drive(db, "dispatched")
    row = op(db, oid)
    cases = [
        dict(node_id="n1", command_id="cmd_unknown",
             node_generation=row["node_generation"]),
        dict(node_id="n2", command_id=row["command_id"],
             node_generation=row["node_generation"]),
        dict(node_id="n1", command_id=row["command_id"],
             node_generation="gen_other"),
        dict(node_id="n1", command_id=row["command_id"], node_generation=""),
        dict(node_id="n1", command_id=row["command_id"], node_generation=None),
    ]
    for case in cases:
        result = ops.record_node_event(db, event="accepted", now=at(20), **case)
        assert result.disposition == "uncorrelated", case
    assert op(db, oid)["state"] == "dispatched"
    assert op(db, oid)["events_recorded"] == row["events_recorded"]


def test_a_legacy_lenient_registration_still_needs_the_generation(db):
    add_node(db)
    db.get_connection().execute(
        "UPDATE nodes SET generation_required = 0 WHERE node_id = 'n1'")
    oid = drive(db, "dispatched")
    result = ops.record_node_event(
        db, node_id="n1", command_id=op(db, oid)["command_id"],
        node_generation=None, event="accepted", now=at(20))
    assert result.disposition == "uncorrelated"


def test_duplicates_are_idempotent_and_bounded(db):
    add_node(db)
    oid = drive(db, "downloading")
    for _ in range(3):
        assert event(db, oid, "accepted").disposition == "duplicate"
    row = op(db, oid)
    assert row["state"] == "downloading"
    assert [e["disposition"] for e in _events(db, oid)][-3:] == [
        "duplicate"] * 3


def test_progress_is_never_stored(db):
    add_node(db)
    oid = drive(db, "downloading")
    before = op(db, oid)["events_recorded"]
    for n in range(20):
        assert event(db, oid, "progress", {"bytes": n}).disposition == "progress"
    assert op(db, oid)["events_recorded"] == before


def test_late_events_never_rewrite_a_terminal_outcome(db):
    add_node(db)
    oid = drive(db, "declined")
    for name in ops.NODE_EVENTS:
        assert event(db, oid, name, EVENT_DETAIL[name]).disposition == \
            "ignored_terminal"
    row = op(db, oid)
    assert row["state"] == "declined" and row["outcome_reason"] == "battery_low"


def test_non_applied_events_are_capped_but_transitions_always_recorded(
        tmp_path):
    db = database(tmp_path)
    add_node(db)
    policy = OtaPolicy(events_per_operation_max=4)
    oid = create(db, policy=policy).operation["operation_id"]
    ops.mark_dispatch_attempt(db, oid, now=at(10), policy=policy)
    row = op(db, oid)
    for _ in range(5):
        ops.record_node_event(db, node_id="n1", command_id=row["command_id"],
                              node_generation=row["node_generation"],
                              event="confirmed", detail=confirmed_detail(),
                              now=at(15), policy=policy)
    capped = op(db, oid)
    assert capped["events_recorded"] == 4 and capped["events_dropped"] == 3
    result = ops.record_node_event(
        db, node_id="n1", command_id=row["command_id"],
        node_generation=row["node_generation"], event="accepted",
        now=at(20), policy=policy)
    assert result.recorded and op(db, oid)["state"] == "downloading"
    assert op(db, oid)["events_recorded"] == 5


def test_event_detail_is_whitelisted_and_bounded(tmp_path):
    db = database(tmp_path)
    add_node(db)
    oid = drive(db, "downloading")
    detail = {"boot_id": BOOT_OLD, "extra": "x", "app_sha256": "zz",
              "fw_version": "bad label", 7: "x", "fw_build_hash": "ok"}
    event(db, oid, "installed", detail)
    stored = _events(db, oid)[-1]["detail_json"]
    assert stored == ('{"boot_id":"boot-1","dropped_fields":4,'
                      '"fw_build_hash":"ok"}')
    add_node(db, "n2")
    small = OtaPolicy(event_detail_max_bytes=40)
    oid2 = create(db, "n2", policy=small).operation["operation_id"]
    ops.mark_dispatch_attempt(db, oid2, now=at(10))
    row = op(db, oid2)
    ops.record_node_event(db, node_id="n2", command_id=row["command_id"],
                          node_generation=row["node_generation"],
                          event="rejected", detail={"reason": "a" * 64},
                          now=at(20), policy=small)
    assert _events(db, oid2)[-1]["detail_json"] == (
        '{"dropped_fields":0,"oversize":true}')
    assert op(db, oid2)["outcome_reason"] == "a" * 64


def test_missing_required_evidence_changes_nothing(db):
    add_node(db)
    oid = drive(db, "downloading")
    result = event(db, oid, "installed", {"fw_version": "x"})
    assert result.disposition == "rejected_evidence"
    assert op(db, oid)["state"] == "downloading"
    assert '"missing_fields":["boot_id"]' in _events(db, oid)[-1]["detail_json"]


def test_unknown_event_names_are_not_stored(db):
    add_node(db)
    oid = drive(db, "dispatched")
    before = op(db, oid)["events_recorded"]
    assert event(db, oid, "succeeded").disposition == "unsupported_event"
    assert event(db, oid, "Drop table").disposition == "unsupported_event"
    assert op(db, oid)["events_recorded"] == before


def test_a_node_rejection_closes_the_transport_as_rejected(db):
    add_node(db)
    oid = drive(db, "dispatched")
    event(db, oid, "rejected", {"reason": "ota_in_progress"})
    cmd = transport(db, oid)
    assert (cmd["delivery_status"], cmd["ack_status"], cmd["ack_reason"]) == (
        "failed", "rejected", "ota_in_progress")
    assert op(db, oid)["state"] == "declined"   # not rewritten by the trigger


def test_acceptance_after_a_lost_sent_update_completes_the_transport(db):
    """Publish succeeded, the hub died before writing 'sent': the transport
    is still pending with no last_sent_at. The node's answer completes it."""
    add_node(db)
    oid = drive(db, "dispatched")
    assert transport(db, oid)["last_sent_at"] is None
    event(db, oid, "accepted", now=at(20))
    cmd = transport(db, oid)
    assert cmd["delivery_status"] == "completed"
    assert cmd["last_sent_at"] == at(10)


# ── Dispatch intent ────────────────────────────────────────────

def test_dispatch_intent_is_persisted_once_and_counted(db):
    add_node(db)
    oid = create(db).operation["operation_id"]
    assert ops.mark_dispatch_attempt(db, oid, now=at(10))
    assert ops.mark_dispatch_attempt(db, oid, now=at(40))
    row = op(db, oid)
    assert row["state"] == "dispatched"
    assert row["dispatch_attempted_at"] == at(10)
    assert row["dispatch_attempts"] == 2
    assert [e["event"] for e in _events(db, oid)] == [
        "created", "dispatch_attempted"]


def test_dispatch_intent_is_refused_unless_the_transport_is_pending(db):
    add_node(db)
    oid = drive(db, "downloading")
    assert not ops.mark_dispatch_attempt(db, oid, now=at(50))
    assert not ops.mark_dispatch_attempt(db, "ota_" + "f" * 32, now=at(50))
    add_node(db, "n2")
    queued = create(db, "n2").operation
    db.get_connection().execute(
        "UPDATE node_commands SET delivery_status = 'sent', last_sent_at = ? "
        "WHERE command_id = ?", (at(5), queued["command_id"]))
    assert not ops.mark_dispatch_attempt(db, queued["operation_id"], now=at(6))


def test_intent_and_the_final_check_refuse_a_transport_past_its_ttl(db):
    """Codex D2: the TTL can run out after delivery selected the row."""
    add_node(db)
    oid = create(db).operation["operation_id"]
    ttl_end = transport(db, oid)["expires_at"]
    assert ttl_end == at(24 * 3600)
    assert not ops.mark_dispatch_attempt(db, oid, now=ttl_end)
    assert (op(db, oid)["state"], op(db, oid)["dispatch_attempts"]) == (
        "queued", 0)                                # no intent recorded
    assert ops.mark_dispatch_attempt(db, oid, now=at(24 * 3600 - 1))
    conn = db.get_connection()
    assert ops.still_dispatchable(conn, oid, now=at(24 * 3600 - 1))
    assert not ops.still_dispatchable(conn, oid, now=ttl_end)
    # A redelivery past the TTL is refused too, and not counted.
    assert not ops.mark_dispatch_attempt(db, oid, now=at(24 * 3600 + 60))
    assert op(db, oid)["dispatch_attempts"] == 1


# ── W1: hub-established failure before any possible send ───────

@pytest.mark.parametrize("reason", sorted(ops.PREDISPATCH_FAILURE_REASONS))
def test_a_pre_dispatch_failure_is_recorded_as_the_hubs(db, reason):
    add_node(db)
    oid = create(db).operation["operation_id"]
    assert ops.fail_before_dispatch(db, oid, reason, now=at(5))
    row = op(db, oid)
    assert (row["state"], row["outcome_source"], row["outcome_reason"]) == (
        "failed", "hub", reason)
    assert row["dispatch_attempted_at"] is None
    last = _events(db, oid)[-1]
    assert (last["source"], last["event"], last["from_state"],
            last["to_state"], last["detail_json"]) == (
        "hub", "predispatch_failed", "queued", "failed",
        f'{{"reason":"{reason}"}}')
    cmd = transport(db, oid)
    assert (cmd["delivery_status"], cmd["failure_reason"]) == ("failed", reason)
    assert create(db, artifact=ARTIFACT_B).outcome == "created"   # released


def test_no_hub_failure_after_a_dispatch_intent(db):
    add_node(db)
    oid = drive(db, "dispatched")
    assert not ops.fail_before_dispatch(db, oid, "artifact_missing", now=at(50))
    assert op(db, oid)["state"] == "dispatched"
    assert transport(db, oid)["delivery_status"] == "pending"


@pytest.mark.parametrize("sent", [
    "delivery_status = 'sent', last_sent_at = '2026-10-30T10:00:05Z'",
    "delivery_attempts = 1, failure_reason = 'delivery_attempt_failed'",
])
def test_no_hub_failure_when_the_transport_shows_a_send(db, sent):
    add_node(db)
    oid = create(db).operation["operation_id"]
    db.get_connection().execute(
        f"UPDATE node_commands SET {sent} WHERE command_id = ?",
        (op(db, oid)["command_id"],))
    assert not ops.fail_before_dispatch(db, oid, "artifact_missing", now=at(50))
    assert op(db, oid)["state"] == "queued"


def test_only_recognised_pre_dispatch_reasons(db):
    add_node(db)
    oid = create(db).operation["operation_id"]
    with pytest.raises(ValueError):
        ops.fail_before_dispatch(db, oid, "artifact_unavailable", now=at(5))
    with pytest.raises(ValueError):
        ops.fail_before_dispatch(db, oid, "download_failed", now=at(5))
    assert op(db, oid)["state"] == "queued"


def _raw_hub_failure(conn, oid, reason="artifact_missing"):
    conn.execute(
        "UPDATE ota_operations SET state = 'failed', outcome_source = 'hub', "
        "outcome_reason = ?, terminal_at = ?, phase_deadline_at = NULL "
        "WHERE operation_id = ?", (reason, at(5), oid))


def test_the_schema_list_matches_the_service_list(db):
    conn = db.get_connection()
    for index, reason in enumerate(sorted(ops.PREDISPATCH_FAILURE_REASONS)
                                   + ["artifact_unavailable", "x"]):
        add_node(db, f"w{index}")
        oid = create(db, f"w{index}").operation["operation_id"]
        conn.execute("SAVEPOINT probe")
        try:
            _raw_hub_failure(conn, oid, reason)
            accepted = True
        except sqlite3.IntegrityError as exc:
            assert "CHECK" in str(exc)
            accepted = False
        finally:
            conn.execute("ROLLBACK TO probe")
            conn.execute("RELEASE probe")
        assert accepted == (reason in ops.PREDISPATCH_FAILURE_REASONS), reason


def test_the_schema_refuses_a_hub_failure_after_a_possible_send(db):
    add_node(db)
    oid = create(db).operation["operation_id"]
    conn = db.get_connection()
    conn.execute("UPDATE node_commands SET delivery_status = 'sent', "
                 "last_sent_at = ? WHERE command_id = ?",
                 (at(5), op(db, oid)["command_id"]))
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_hub_failure_after_possible_send"):
        _raw_hub_failure(conn, oid)
    # Negative control: the trigger is what refuses it.
    conn.execute("DROP TRIGGER ota_operation_hub_failure_guard")
    _raw_hub_failure(conn, oid)
    assert op(db, oid)["state"] == "failed"


def test_the_schema_refuses_a_hub_failure_after_dispatch_intent(db):
    add_node(db)
    oid = drive(db, "dispatched")
    with pytest.raises(sqlite3.IntegrityError):
        _raw_hub_failure(db.get_connection(), oid)


def test_a_node_failure_still_needs_a_dispatch_and_the_node(db):
    """W1 does not weaken the node-origin rules."""
    add_node(db)
    oid = create(db).operation["operation_id"]
    conn = db.get_connection()
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_operation_illegal_transition"):
        conn.execute(
            "UPDATE ota_operations SET state = 'failed', outcome_source = "
            "'node', outcome_reason = 'download_failed', terminal_at = ?, "
            "phase_deadline_at = NULL, dispatch_attempted_at = ?, "
            "dispatch_attempts = 1 WHERE operation_id = ?",
            (at(5), at(5), oid))
    add_node(db, "n2")
    after = drive(db, "downloading", "n2")
    with pytest.raises(sqlite3.IntegrityError):
        _raw_hub_failure(conn, after, "artifact_missing")
    event(db, after, "failed", {"reason": "download_failed"})
    row = op(db, after)
    assert (row["state"], row["outcome_source"]) == ("failed", "node")


# ── "Never sent" needs the transport's word too (Codex D5) ─────

_NEVER_SENT = ("UPDATE ota_operations SET state = ?, outcome_source = ?, "
               "outcome_reason = ?, terminal_at = ?, phase_deadline_at = NULL, "
               "updated_at = ? WHERE operation_id = ?")


@pytest.mark.parametrize("history", [
    "last_sent_at = '2026-10-30T10:00:05Z'",
    "delivery_attempts = 1",
    "last_sent_at = '2026-10-30T10:00:05Z', delivery_attempts = 1",
])
@pytest.mark.parametrize("state, source, reason", [
    ("expired", "transport", "command_expired"),
    ("cancelled", "transport", "firmware_not_supported"),
    ("cancelled", "lifecycle", "node_removed"),
])
def test_never_sent_outcomes_need_a_transport_without_send_history(
        db, history, state, source, reason):
    """Direct SQL, past the service: the operation recorded no intent, but
    its transport shows a possible send."""
    add_node(db)
    oid = create(db).operation["operation_id"]
    conn = db.get_connection()
    args = (state, source, reason, at(6), at(6), oid)
    conn.execute("SAVEPOINT clean")         # control: no history, accepted
    conn.execute(_NEVER_SENT, args)
    assert op(db, oid)["state"] == state
    conn.execute("ROLLBACK TO clean")
    conn.execute("RELEASE clean")
    conn.execute(f"UPDATE node_commands SET {history} WHERE command_id = ?",
                 (op(db, oid)["command_id"],))
    with pytest.raises(sqlite3.IntegrityError,
                       match="ota_never_sent_after_possible_send"):
        conn.execute(_NEVER_SENT, args)
    assert op(db, oid)["state"] == "queued"


@pytest.mark.parametrize("close, expected", [
    ("UPDATE nodes SET removed_at = '2026-10-30T10:00:06Z' "
     "WHERE node_id = 'n1'", ("abandoned", "lifecycle", "node_removed")),
    ("UPDATE node_commands SET delivery_status = 'expired', "
     "failure_reason = 'command_expired', terminal_at = '2026-10-30T10:00:06Z' "
     "WHERE node_id = 'n1' AND cmd_type = 'ota'", ("unknown", None, None)),
])
def test_after_a_possible_send_the_product_paths_stay_honest(
        db, close, expected):
    """The guard leaves the valid outcomes alone: removal still closes as
    'abandoned' and transport expiry still yields 'unknown'."""
    add_node(db)
    oid = create(db).operation["operation_id"]
    conn = db.get_connection()
    conn.execute("UPDATE node_commands SET delivery_attempts = 1 "
                 "WHERE command_id = ?", (op(db, oid)["command_id"],))
    conn.execute(close)
    row = op(db, oid)
    assert (row["state"], row["outcome_source"], row["outcome_reason"]) == (
        expected)
    assert row["dispatch_attempted_at"] is not None


# ── Deadlines ──────────────────────────────────────────────────

def test_before_any_dispatch_attempt_an_operation_expires(db):
    add_node(db)
    oid = create(db).operation["operation_id"]
    assert ops.reconcile_deadlines(db, now=at(24 * 3600 - 1)) == []
    changes = ops.reconcile_deadlines(db, now=at(24 * 3600))
    assert changes == [{"operation_id": oid, "from_state": "queued",
                        "to_state": "expired"}]
    row = op(db, oid)
    assert (row["outcome_source"], row["outcome_reason"]) == (
        "transport", "command_expired")
    assert transport(db, oid)["delivery_status"] == "expired"
    closing = _events(db, oid)[-1]
    assert (closing["event"], closing["to_state"], closing["detail_json"]) == (
        "transport_expired", "expired", '{"failure_reason":"command_expired"}')


def test_after_a_dispatch_attempt_a_timeout_is_unknown_never_expired(db):
    add_node(db)
    oid = drive(db, "dispatched")
    ops.reconcile_deadlines(db, now=at(24 * 3600))
    row = op(db, oid)
    assert row["state"] == "unknown"
    assert row["unknown_reason"] == "transport_expired_after_dispatch"
    assert row["outcome_reason"] is None and row["terminal_at"] is None
    closing = _events(db, oid)[-1]
    assert (closing["from_state"], closing["to_state"]) == (
        "dispatched", "unknown")


@pytest.mark.parametrize("sent", [
    "delivery_status = 'sent', last_sent_at = '2026-10-30T10:00:05Z'",
    "delivery_attempts = 1, failure_reason = 'delivery_attempt_failed'",
])
def test_a_transport_send_without_the_marker_is_never_expired(db, sent):
    """Defence in depth: if any path published without marking the
    operation first, the transport's own history still forbids 'expired'."""
    add_node(db)
    oid = create(db).operation["operation_id"]
    db.get_connection().execute(
        f"UPDATE node_commands SET {sent} WHERE command_id = ?",
        (op(db, oid)["command_id"],))
    ops.reconcile_deadlines(db, now=at(24 * 3600))
    row = op(db, oid)
    assert row["state"] == "unknown"
    assert row["dispatch_attempted_at"] is not None
    assert row["dispatch_attempts"] >= 1
    # The evidence log says the same as the row.
    closing = _events(db, oid)[-1]
    assert (closing["source"], closing["event"], closing["from_state"],
            closing["to_state"]) == ("transport", "transport_expired",
                                     "queued", "unknown")


@pytest.mark.parametrize("state, due, reason", [
    ("downloading", 20 + 15 * 60, "download_install_deadline"),
    ("installed", 30 + 10 * 60, "reboot_confirm_deadline"),
    ("verifying", 40 + 10 * 60, "health_unconfirmed"),
])
def test_phase_deadlines_lead_to_unknown(db, state, due, reason):
    add_node(db)
    oid = drive(db, state)
    assert op(db, oid)["phase_deadline_at"] == at(due)
    assert ops.reconcile_deadlines(db, now=at(due - 1)) == []
    ops.reconcile_deadlines(db, now=at(due))
    row = op(db, oid)
    assert (row["state"], row["unknown_reason"]) == ("unknown", reason)
    assert row["phase_deadline_at"] is None


def test_a_hub_restart_defers_post_dispatch_deadlines(db):
    add_node(db)
    oid = drive(db, "downloading")          # due at +920 s
    started = at(900)
    assert ops.reconcile_deadlines(db, now=at(1000),
                                   hub_started_at=started) == []
    assert op(db, oid)["state"] == "downloading"
    ops.reconcile_deadlines(db, now=at(1200), hub_started_at=started)
    assert op(db, oid)["state"] == "unknown"


def test_a_hub_restart_does_not_defer_a_certain_expiry(db):
    add_node(db)
    oid = create(db).operation["operation_id"]
    ops.reconcile_deadlines(db, now=at(24 * 3600),
                            hub_started_at=at(24 * 3600 - 10))
    assert op(db, oid)["state"] == "expired"


def test_the_generic_delivery_expiry_reaches_the_same_answer(db):
    """The real delivery engine's TTL sweep, not the domain reconciler."""
    add_node(db)
    queued = create(db).operation["operation_id"]
    add_node(db, "n2")
    sent = drive(db, "dispatched", "n2")
    conn = db.get_connection()
    for oid in (queued, sent):
        conn.execute("UPDATE node_commands SET expires_at = "
                     "'2000-01-01T00:00:00Z' WHERE command_id = ?",
                     (op(db, oid)["command_id"],))
    DeliveryEngine(db, mqtt=None)._reconcile_timeouts(conn)
    assert op(db, queued)["state"] == "expired"
    assert op(db, sent)["state"] == "unknown"


def test_the_unsupported_gate_cancels_or_unknowns_by_dispatch_history(db, monkeypatch):
    monkeypatch.setattr(delivery, "FIRMWARE_SUPPORTED_COMMANDS",
                        delivery.FIRMWARE_SUPPORTED_COMMANDS - {"ota"})
    add_node(db)
    queued = create(db).operation["operation_id"]
    add_node(db, "n2")
    sent = drive(db, "dispatched", "n2")
    DeliveryEngine(db, mqtt=None)._fail_unsupported(db.get_connection())
    assert (op(db, queued)["state"], op(db, queued)["outcome_reason"]) == (
        "cancelled", "firmware_not_supported")
    assert op(db, sent)["state"] == "unknown"


def test_unknown_is_resolved_only_by_evidence(db):
    add_node(db)
    oid = drive(db, "unknown")
    event(db, oid, "installed", {"boot_id": BOOT_OLD}, now=at(90000))
    assert op(db, oid)["state"] == "installed"
    event(db, oid, "confirmed", confirmed_detail(), now=at(90010))
    health(db, oid, at(90071))
    health(db, oid, at(90072))
    assert op(db, oid)["state"] == "succeeded"


def test_unknown_after_install_can_still_confirm_or_roll_back(db):
    add_node(db)
    oid = drive(db, "installed")
    ops.reconcile_deadlines(db, now=at(30 + 600))
    assert op(db, oid)["state"] == "unknown"
    assert event(db, oid, "failed", {"reason": "x"}).disposition == \
        "out_of_order"                       # it was installed: not "failed"
    event(db, oid, "rolled_back", {"boot_id": BOOT_NEW}, now=at(900))
    assert op(db, oid)["state"] == "rolled_back"


# ── Artifact binding and retention ─────────────────────────────

def _firmware(seed: int, size: int = 4096) -> bytes:
    body = bytes(((i * 7 + seed * 131) % 251) + 1 for i in range(size - 1))
    return b"\xe9" + body


def test_bind_artifact_reads_a_verified_artifact(tmp_path):
    store = FirmwareStore(str(tmp_path / "fw"))
    manifest = store.store(_firmware(1), "1.2.3", "build-a")
    binding = ops.bind_artifact(store, manifest["sha256"])
    # A valid store artifact that is no OTA v1 candidate (no NGFWID2): bound
    # all the same; only a v1 creation refuses on the recorded reason.
    assert binding == ArtifactBinding(manifest["sha256"], 4096, "1.2.3",
                                      "build-a", "artifact_identity_missing")
    with pytest.raises(OtaRefused) as exc:
        ops.bind_artifact(store, "c" * 64)
    assert exc.value.code == "artifact_not_found"
    with pytest.raises(OtaRefused) as exc:
        ops.bind_artifact(store, manifest["sha256"] + "\n")
    assert exc.value.code == "invalid_artifact"


def test_bind_artifact_refuses_damaged_bytes(tmp_path):
    store = FirmwareStore(str(tmp_path / "fw"))
    manifest = store.store(_firmware(1), "1.2.3", "build-a")
    path = store.get_artifact(manifest["sha256"]).binary_path
    os.chmod(path, 0o644)
    with open(path, "r+b") as handle:
        handle.seek(100)
        handle.write(b"\x00")
    with pytest.raises(OtaRefused) as exc:
        ops.bind_artifact(store, manifest["sha256"])
    assert exc.value.code == "artifact_unavailable"


class _RecordingStore:
    def __init__(self, present):
        self.present = set(present)
        self.calls = []

    def get_artifact(self, sha):
        self.calls.append(sha)
        return object() if sha in self.present else None


def test_retention_reports_unresolved_references_and_deletes_nothing(db):
    sha_c = "c" * 64
    add_node(db, "n1")
    add_node(db, "n2")
    add_node(db, "n3")
    queued = create(db, "n1").operation["operation_id"]          # SHA_A
    unknown = drive(db, "unknown", "n2")                          # SHA_A
    finished = create(db, "n3", artifact=ArtifactBinding(
        sha_c, 10, "9", "z")).operation["operation_id"]
    ops.reconcile_deadlines(db, now=at(24 * 3600 + 1))            # n1, n3
    assert op(db, finished)["state"] == "expired"
    assert op(db, queued)["state"] == "expired"
    assert op(db, unknown)["state"] == "unknown"

    store = _RecordingStore(present=[])
    report = ops.retention_report(db.get_connection(), store)
    assert report["policy"] == "report_only"
    assert report["retained"] == [{"artifact_sha256": SHA_A, "operations": [
        {"operation_id": unknown, "node_id": "n2", "state": "unknown"}]}]
    assert report["historical"] == [
        {"artifact_sha256": sha_c, "finished_operations": 1}]
    assert report["missing_retained"] == [SHA_A]
    assert store.calls == [SHA_A]          # only looked up; nothing removed


def test_retention_keeps_every_unresolved_state(db):
    # 'unknown' first: driving it runs a reconcile that would move the rest.
    order = ("unknown",) + tuple(s for s in ops.UNRESOLVED_STATES
                                 if s != "unknown")
    for index, state in enumerate(order):
        add_node(db, f"r{index}")
        drive(db, state, f"r{index}")
    report = ops.retention_report(db.get_connection())
    states = sorted(o["state"] for o in report["retained"][0]["operations"])
    assert states == sorted(ops.UNRESOLVED_STATES)
    assert "missing_retained" not in report
