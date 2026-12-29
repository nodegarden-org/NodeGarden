"""Persisted calibration ACK correlation on disposable SQLite, with mock transport."""
import json
import sqlite3
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from nodegarden.api.commands import retry_command
from nodegarden.calibration import api
from nodegarden.calibration.session import SessionManager
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.commands.service import create_command
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init import migrate
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import get_config_state
from nodegarden.onboarding.discovery_handler import DiscoveryHandler
from nodegarden.startup import run_startup_reconciliation
from test_firmware_reinstall_recovery import (
    HARDWARE_INFO, NODE, NOW, RecordingWS, _ack, _provisioned_node, _reflash_announcement,
)


def installation(path):
    migrate.run_migrations(str(path))
    run_seed(str(path))
    db = SQLiteManager(str(path))
    _provisioned_node(db, config={
        "devices": {"ph_1": {"type": "analog_ph", "pin": 34},
                    "ec_1": {"type": "analog_ec", "pin": 35}},
        "intervals": {"ph_1": 30, "ec_1": 30},
    })
    return db


@pytest.fixture
def db(tmp_path):
    store = installation(tmp_path / "calibration.db")
    yield store
    store.close()


def command(db, cid):
    return db.get_connection().execute(
        """SELECT c.*, n.provisioning_state FROM node_commands c
           JOIN nodes n USING(node_id) WHERE command_id = ?""", (cid,),
    ).fetchone()


def send(db, cid):
    DeliveryEngine(db, Mock())._deliver_one(db.get_connection(), command(db, cid))
    assert command(db, cid)["delivery_status"] == "sent"


def ack(db, cid, status="applied", **overrides):
    row = command(db, cid)
    payload = dict(cmd=row["cmd_type"], command_id=cid, status=status,
                   node_generation=row["generation_id"])
    if status != "rejected":
        payload["device"] = json.loads(row["payload_json"])["device"]
    payload.update(overrides)
    AckHandler(db)._process(f"nodegarden/{NODE}/status", json.dumps(payload).encode())


def save(db, values, device="ph_1"):
    sessions = SessionManager()
    start = api.start_session(NODE, api.StartSessionRequest(device_id=device), db, sessions)
    cmd = start["command"]["command_id"]
    send(db, cmd)
    ack(db, cmd, "started")
    for i, raw in enumerate((2800, 1200)):
        for j in range(6):
            sessions.add_sample(NODE, device, raw, 20 * i + j)
        api.add_reference_point(NODE, start["session_id"],
                                api.ReferencePointRequest(reference_value=values[i]), db, sessions)
    result = api.save_calibration(NODE, start["session_id"], db, sessions)
    cid = result["command"]["command_id"]
    assert json.loads(command(db, cid)["payload_json"]) == {
        "device": device, "slope": result["slope"], "offset": result["offset"],
    }
    return result["calibration_id"], cid


def states(db):
    return {item["calibration_id"]: item["status"]
            for item in api.list_calibrations(NODE, None, None, db)["items"]}


def confirmed(db, device="ph_1", values=(4, 10)):
    record, cid = save(db, values, device)
    send(db, cid)
    ack(db, cid)
    return record


def history(db):
    return dict(db.get_connection().execute("SELECT calibration_id, status FROM calibration_records"))


def deliver_step(db, expected):
    """Use the real queue. Firmware accepts calibration only after config and
    only saves for the one probe whose start it has acknowledged.
    """
    transport = Mock()
    engine = DeliveryEngine(db, transport)
    engine._deliver_pending()
    transport.publish.assert_called_once()
    topic, body = transport.publish.call_args.args
    target = f"unprovisioned/{NODE}" if expected == "config" else NODE
    assert topic == f"nodegarden/{target}/cmd"
    payload = json.loads(body)
    assert payload["cmd"] == expected
    assert command(db, payload["command_id"])["generation_id"] == payload["node_generation"]
    transport.reset_mock()
    engine._deliver_pending()
    transport.publish.assert_not_called()
    return payload


def confirm_replay_config(db):
    config = deliver_step(db, "config")
    _ack(db, NODE, config["node_generation"], config["command_id"], config_version=config["config_version"])
    assert get_config_state(NODE, db)["sync_status"] == "in_sync"


@pytest.mark.parametrize("late", ["applied", "rejected"])
def test_reinstall_with_pending_successor_through_next_calibration(db, tmp_path, late):
    old = confirmed(db)
    discarded, first = save(db, (7, 10))
    send(db, first)
    api.invalidate_calibration(NODE, discarded, db)
    waiting, stale = save(db, (4, 7))
    send(db, stale)
    ack(db, first)
    before = command(db, stale)["generation_id"]
    assert states(db) == {old: "active", discarded: "invalid", waiting: "pending_apply"}
    _reflash_announcement(db)
    ack(db, stale, late)
    db.close()
    reopened = SQLiteManager(str(tmp_path / "calibration.db"))
    try:
        run_startup_reconciliation(reopened, str(tmp_path / "snap"), str(tmp_path / "tl"))
        conn = reopened.get_connection()
        current = conn.execute("SELECT registration_generation FROM nodes WHERE node_id=?", (NODE,)).fetchone()[0]
        assert current != before
        detail = get_config_state(NODE, reopened, detail=True)
        assert detail["sync_status"] == "pending_delivery" and detail["applied_version"] is None
        confirm_replay_config(reopened)
        (replay,) = conn.execute(
            """SELECT c.*, b.command_id, l.generation_id FROM calibration_records c
               JOIN calibration_save_commands b USING(calibration_id)
               JOIN calibration_record_lifecycles l USING(calibration_id)
               WHERE restored_from_calibration_id=?""", (old,),
        ).fetchall()
        restored, cid = replay["calibration_id"], replay["command_id"]
        assert replay["generation_id"] == current == command(reopened, cid)["generation_id"]
        source = conn.execute("SELECT slope, offset FROM calibration_records WHERE calibration_id=?", (old,)).fetchone()
        assert (replay["slope"], replay["offset"]) == tuple(source)
        assert json.loads(command(reopened, cid)["payload_json"]) == {"device": "ph_1", **dict(source)}
        start = deliver_step(reopened, "calibrate")
        assert start["device"] == "ph_1"
        ack(reopened, start["command_id"], "started", node_generation=before)
        assert command(reopened, start["command_id"])["delivery_status"] == "sent"
        ack(reopened, start["command_id"], "started")
        assert deliver_step(reopened, "calibrate_save")["command_id"] == cid
        ack(reopened, stale, late)
        ack(reopened, stale, late, node_generation=current)
        ack(reopened, cid, late, node_generation=before)
        assert command(reopened, stale)["delivery_status"] == "superseded"
        assert command(reopened, stale)["ack_status"] is None
        assert states(reopened) == {restored: "pending_apply"}
        pending = {old: "active", discarded: "invalid", waiting: "invalid", restored: "pending_apply"}
        assert history(reopened) == pending

        # Fail after superseding the source. The ACK and both records must roll back.
        conn.execute("""CREATE TEMP TRIGGER abort_replay BEFORE UPDATE ON calibration_records
                        WHEN NEW.status='active' BEGIN SELECT RAISE(ABORT, 'promotion'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="promotion"):
            ack(reopened, cid)
        assert history(reopened) == pending
        assert command(reopened, cid)["delivery_status"] == "sent"
        conn.execute("DROP TRIGGER abort_replay")
        ack(reopened, cid)
        assert history(reopened) == {**pending, old: "superseded", restored: "active"}
        assert command(reopened, cid)["ack_status"] == "applied"
        successor, regular = save(reopened, (7, 10))
        send(reopened, regular)
        ack(reopened, stale, late)
        assert states(reopened) == {restored: "active", successor: "pending_apply"}
        ack(reopened, regular)
        assert states(reopened) == {restored: "superseded", successor: "active"}
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        reopened.close()


@pytest.mark.parametrize("waiting", [False, True])
def test_reinstall_without_confirmed_calibration(db, waiting):
    if waiting:
        candidate, cid = save(db, (4, 7))
        send(db, cid)
    _reflash_announcement(db)
    if waiting:
        ack(db, cid)
        assert command(db, cid)["delivery_status"] == "superseded"
    assert history(db) == ({candidate: "invalid"} if waiting else {})
    assert not states(db)
    assert not db.get_connection().execute(
        """SELECT 1 FROM node_commands JOIN nodes USING(node_id)
           WHERE cmd_type IN ('calibrate','calibrate_save') AND generation_id=registration_generation"""
    ).fetchall()


@pytest.mark.parametrize("with_pending", [False, True])
def test_reinstall_keeps_probes_registrations_and_original_data_separate(db, with_pending):
    ph = confirmed(db)
    ec = confirmed(db, "ec_1", (1413, 2760))
    if with_pending:
        waiting, _ = save(db, (4, 7))
    conn = db.get_connection()
    DiscoveryHandler(db)._process("nodegarden/unprovisioned/112233/hardware_info",
                                  json.dumps(HARDWARE_INFO).encode())
    conn.execute("""INSERT INTO calibration_records (calibration_id, node_id, device_id,
                    sensor_class, slope, offset, status, calibrated_at, created_at)
                    VALUES ('other','112233','ph_1','analog_ph',-1,7,'pending_apply',?,?)""", (NOW, NOW))
    tables = ("calibration_sample_sets", "calibration_save_commands", "calibration_record_lifecycles",
              "node_config_revisions", "node_config_revision_lifecycles", "node_lifecycle_history")
    prior = {table: set(conn.execute(f"SELECT * FROM {table}")) for table in tables}
    other = conn.execute("SELECT * FROM nodes JOIN node_config_state USING(node_id) WHERE node_id='112233'").fetchone()
    _reflash_announcement(db)
    confirm_replay_config(db)
    probes = {"ph_1": ph, "ec_1": ec}
    while probes:
        start = deliver_step(db, "calibrate")
        device = start["device"]
        source = probes.pop(device)
        ack(db, start["command_id"], "started")
        (row,) = conn.execute(
            """SELECT c.calibration_id, b.command_id FROM calibration_records c
               JOIN calibration_save_commands b USING(calibration_id)
               JOIN calibration_records s ON s.calibration_id=c.restored_from_calibration_id
               WHERE s.calibration_id=? AND c.device_id=? AND c.slope=s.slope AND c.offset=s.offset""",
            (source, device),
        ).fetchall()
        payload = deliver_step(db, "calibrate_save")
        assert payload["command_id"] == row["command_id"] and payload["device"] == device
        ack(db, row["command_id"])
        assert history(db)[row["calibration_id"]] == "active"
        assert history(db)[source] == "superseded"
        for untouched in probes.values():
            assert history(db)[untouched] == "active"
    if with_pending:
        assert history(db)[waiting] == "invalid"
    assert history(db)["other"] == "pending_apply"
    assert other == conn.execute("SELECT * FROM nodes JOIN node_config_state USING(node_id) WHERE node_id='112233'").fetchone()
    for table in tables:
        assert prior[table] <= set(conn.execute(f"SELECT * FROM {table}"))


@pytest.mark.parametrize("config_in_flight", [False, True])
def test_failed_reinstall_rolls_back_replay_and_revokes_sync_until_retry(db, tmp_path, config_in_flight):
    old = confirmed(db)
    waiting, stale = save(db, (4, 7))
    send(db, stale)
    conn = db.get_connection()
    if config_in_flight:
        config = create_command(conn, NODE, "config", config_version=7)
        send(db, config["command_id"])
    tables = ("nodes", "node_lifecycle_history", "node_recovery_state", "node_runtime_state",
              "node_commands", "node_config_revisions", "node_config_revision_lifecycles",
              "calibration_records", "calibration_record_lifecycles", "calibration_save_commands",
              "calibration_sample_sets")
    prior = {table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in tables}
    before = get_config_state(NODE, db, detail=True)
    conn.execute("""CREATE TEMP TRIGGER abort_binding AFTER INSERT ON calibration_save_commands
                    BEGIN SELECT RAISE(ABORT, 'binding'); END""")
    ws = RecordingWS()
    with pytest.raises(sqlite3.IntegrityError, match="binding"):
        _reflash_announcement(db, ws)
    for table in tables:
        assert prior[table] == conn.execute(f"SELECT * FROM {table}").fetchall()
    assert get_config_state(NODE, db, detail=True) == {**before, "sync_status": "unknown"}
    assert "node_updated" not in ws.events()
    assert ("nodes", "config_sync_changed", "unknown") in [
        (channel, event, payload.get("sync_status")) for channel, event, payload in ws.calls]
    ack(db, stale, "applied")
    assert history(db) == {old: "active", waiting: "pending_apply"}
    if config_in_flight:
        _ack(db, NODE, config["generation_id"], config["command_id"], provisioned=True, config_version=7)
        assert command(db, config["command_id"])["ack_status"] is None
    db.close()
    reopened = SQLiteManager(str(tmp_path / "calibration.db"))
    try:
        ack(reopened, stale, "rejected")
        assert command(reopened, stale)["ack_status"] is None
        assert history(reopened) == {old: "active", waiting: "pending_apply"}
        assert get_config_state(NODE, reopened)["sync_status"] == "unknown"
        run_startup_reconciliation(reopened, str(tmp_path / "snap"), str(tmp_path / "tl"))
        assert command(reopened, stale)["delivery_status"] == "pending"
        transport = Mock()
        DeliveryEngine(reopened, transport)._deliver_pending()
        transport.publish.assert_not_called()
        _reflash_announcement(reopened)
        assert get_config_state(NODE, reopened)["sync_status"] == "pending_delivery"
        assert history(reopened)[waiting] == "invalid"
        assert list(states(reopened).values()) == ["pending_apply"]
    finally:
        reopened.close()


@pytest.mark.parametrize("status", ["applied", "rejected"])
@pytest.mark.parametrize("successor", [False, True])
def test_late_ack_cannot_touch_predecessor_or_successor(db, tmp_path, status, successor):
    old, prior = save(db, (4, 10))
    send(db, prior)
    ack(db, prior)
    a, first = save(db, (4, 7))
    send(db, first)
    api.invalidate_calibration(NODE, a, db)
    expected = {old: "active", a: "invalid"}
    if successor:
        b, second = save(db, (7, 10))
        expected[b] = "pending_apply"
        assert api.get_calibration(NODE, a, db)["offset"] != api.get_calibration(NODE, b, db)["offset"]
    db.close()
    reopened = SQLiteManager(str(tmp_path / "calibration.db"))
    try:
        assert states(reopened) == expected
        ack(reopened, first, status)
        assert command(reopened, first)["ack_status"] == status
        assert states(reopened) == expected
        if successor:
            assert command(reopened, second)["delivery_status"] == "pending"
            send(reopened, second)
            ack(reopened, second)
            expected.update({old: "superseded", b: "active"})
            assert states(reopened) == expected
            ack(reopened, second)
            ack(reopened, second, "rejected")
            assert command(reopened, second)["ack_status"] == "applied"
        ack(reopened, first, status)
        assert states(reopened) == expected
    finally:
        reopened.close()


def test_same_coefficients_are_not_an_identity_and_wrong_sensor_is_ignored(db):
    a, first = save(db, (1413, 2760), "ec_1")
    send(db, first)
    api.invalidate_calibration(NODE, a, db)
    b, second = save(db, (1413, 2760), "ec_1")
    send(db, second)
    ack(db, first)
    ack(db, second, device="ph_1")
    assert states(db) == {a: "invalid", b: "pending_apply"}
    assert command(db, second)["delivery_status"] == "sent"
    ack(db, second, "rejected")
    ack(db, second)
    assert states(db) == {a: "invalid", b: "invalid"}
    assert command(db, second)["ack_status"] == "rejected"


def test_old_generation_cannot_confirm_reinstall_replay(db):
    old, previous = save(db, (4, 10))
    send(db, previous)
    ack(db, previous)
    a, first = save(db, (4, 7))
    send(db, first)
    api.invalidate_calibration(NODE, a, db)
    _reflash_announcement(db)
    conn = db.get_connection()
    replay = conn.execute(
        """SELECT c.calibration_id, b.command_id FROM calibration_records c
           JOIN calibration_save_commands b USING(calibration_id)
           WHERE restored_from_calibration_id = ?""", (old,),
    ).fetchone()
    restored, current = replay
    send(db, current)
    before = command(db, first)["generation_id"]
    after = command(db, current)["generation_id"]
    assert before != after
    ack(db, first)
    ack(db, first, node_generation=after)
    ack(db, current, node_generation=before)
    assert states(db) == {restored: "pending_apply"}
    ack(db, current)
    assert states(db) == {restored: "active"}
    assert dict(conn.execute("SELECT calibration_id, status FROM calibration_records")) == {
        old: "superseded", a: "invalid", restored: "active",
    }


def test_retry_has_its_own_binding_and_only_one_active_attempt(db):
    candidate, first = save(db, (4, 7))
    conn = db.get_connection()
    conn.execute("UPDATE node_commands SET delivery_status='expired', terminal_at=? WHERE command_id=?",
                 (NOW, first))
    second = retry_command(NODE, first, db)["command_id"]
    assert dict(conn.execute("SELECT command_id, calibration_id FROM calibration_save_commands")) == {
        first: candidate, second: candidate,
    }
    with pytest.raises(HTTPException) as denied:
        retry_command(NODE, first, db)
    assert denied.value.status_code == 409
    send(db, second)
    ack(db, first)
    assert states(db) == {candidate: "pending_apply"}
    ack(db, second)
    assert states(db) == {candidate: "active"}
    with pytest.raises(HTTPException) as denied:
        retry_command(NODE, first, db)
    assert denied.value.status_code == 409


def test_ack_is_atomic_even_if_activation_fails(db):
    old, first = save(db, (4, 10))
    send(db, first)
    ack(db, first)
    successor, second = save(db, (7, 10))
    send(db, second)
    conn = db.get_connection()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO calibration_save_commands VALUES (?, ?)", (second, old))
    conn.execute("""CREATE TRIGGER fail_promotion BEFORE UPDATE ON calibration_records
                    WHEN NEW.status = 'active' BEGIN SELECT RAISE(ABORT, 'stop'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="stop"):
        ack(db, second)
    assert states(db) == {old: "active", successor: "pending_apply"}
    assert command(db, second)["delivery_status"] == "sent"


def test_additive_upgrade_no_guessed_links_and_legacy_sql_compatibility(tmp_path, monkeypatch):
    path = tmp_path / "upgrade.db"
    old_schema = [(v, p) for v, p in migrate._discover_migrations() if v <= 21]
    with monkeypatch.context() as m:
        m.setattr(migrate, "_discover_migrations", lambda: old_schema)
        db = installation(path)
    conn = db.get_connection()
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 21
    for cid, status in (("original", "active"), ("waiting", "pending_apply")):
        conn.execute("""INSERT INTO calibration_records (calibration_id, node_id, device_id,
                     sensor_class, slope, offset, status, calibrated_at, created_at)
                     VALUES (?, ?, 'ph_1', 'analog_ph', -1, 7, ?, ?, ?)""", (cid, NODE, status, NOW, NOW))
    legacy_insert = """INSERT INTO node_commands (command_id, node_id, cmd_type, payload_json,
                       delivery_status, created_at, last_sent_at, generation_id)
                       SELECT ?, node_id, 'calibrate_save', ?, 'sent', ?, ?, registration_generation
                       FROM nodes WHERE node_id=?"""
    args = (json.dumps(dict(device="ph_1", slope=-1, offset=7)), NOW, NOW, NODE)
    conn.execute(legacy_insert, ("unbound", *args))
    tables = ("calibration_records", "calibration_record_lifecycles", "node_commands")
    before = [conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in tables]
    migrate.run_migrations(str(path))
    migrate.run_migrations(str(path))
    assert conn.execute("SELECT COUNT(*) FROM schema_version WHERE version=22").fetchone()[0] == 1
    assert [conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() for table in tables] == before
    with monkeypatch.context() as m:
        m.setattr(migrate, "_discover_migrations", lambda: old_schema)
        migrate.run_migrations(str(path))
        conn.execute(legacy_insert, ("downgrade", *args))
    for cid in ("unbound", "downgrade"):
        ack(db, cid)
        assert command(db, cid)["ack_status"] is None
    assert states(db) == {"original": "active", "waiting": "pending_apply"}
    assert list(conn.execute("PRAGMA foreign_key_check")) == []
    db.close()
