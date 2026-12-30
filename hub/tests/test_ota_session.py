"""OTA F1-B: migration 019 and the Hub session handler (contract §5.2, §10.6).

Covers the schema boundary (tables, constraints and every new trigger, both
ways; the 018 → 019 upgrade), the hello transaction row by row (pre-discovery,
candidate, fresh challenge, expiry, promotion with C-1 invalidation, refresh,
duplicates, T-2, superseded/expired rows, conflicts, the candidate cap, Hub
restart), the grant body (registration, authority, ota_v, fences), the
registration transactions that recompute the grant (discovery,
reassociation, reinstall recovery, removal, quarantine) and the MQTT wiring.
The cross-language run against the real firmware is
firmware/test/session_e2e.py.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from nodegarden.api.nodes import delete_node
from nodegarden.init import migrate
from nodegarden.ingestion.router import parse_topic
from nodegarden.mqtt import client as mqtt_client
from nodegarden.onboarding.discovery_handler import DiscoveryHandler
from nodegarden.ota import protocol
from nodegarden.ota import session as S
from ota_operation_fixtures import NOW, add_node, create, database, drive, op

NODE = "3c71bf"
BOOT = "9f2c4e1a7b3d5f6081a2b3c4d5e6f708"
NONCE = "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f"
T0 = datetime(2026, 11, 12, 8, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    return database(tmp_path)


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t

    def advance(self, seconds: float):
        self.t += timedelta(seconds=seconds)


class Hub:
    def __init__(self, db):
        self.db = db
        self.clock = Clock()
        self.sent: list[tuple[str, str, int, bool]] = []
        self.h = S.SessionHandler(db, self._publish, clock=self.clock)

    def _publish(self, topic, payload, qos=1, retain=False):
        self.sent.append((topic, payload, qos, retain))

    def hello(self, **kw) -> S.HelloResult:
        return self.h.on_hello(NODE, hello(**kw))

    def one(self, sql, *args):
        return self.db.get_connection().execute(sql, args).fetchone()

    def authority(self):
        return self.one("SELECT * FROM ota_node_authority WHERE node_id = ?", NODE)

    def row(self, conn=1, boot=BOOT):
        return self.one("SELECT * FROM node_sessions WHERE node_id = ? AND boot_id = ? AND conn_seq = ?",
                        NODE, boot, conn)

    def live(self):
        return self.one("SELECT * FROM node_sessions WHERE node_id = ? AND state = 'live'", NODE)

    def negotiate(self, conn=1, boot=BOOT, nonce=NONCE, seq=1, **kw) -> S.HelloResult:
        r = self.hello(conn=conn, boot=boot, nonce=nonce, seq=seq, **kw)
        assert r.outcome == S.CANDIDATE, r.outcome
        challenge = msg(r)["challenge"]
        return self.hello(conn=conn, boot=boot, nonce=nonce, seq=seq + 1, reason="retry",
                          challenge=challenge, **kw)


@pytest.fixture
def hub(db):
    return Hub(db)


def hello(*, boot=BOOT, conn=1, seq=1, nonce=NONCE, reason="connect", challenge=None,
          provisioned=True, cfg=None, assoc=None, mark=None, state="absent",
          ota=(1,), session=(1,), node=NODE, executor="absent") -> bytes:
    m = {"msg": "hello", "session_v": 1, "node_id": node, "boot_id": boot, "conn_seq": conn,
         "hello_seq": seq, "session_nonce": nonce, "reason": reason, "reset_reason": "poweron",
         "uptime_s": 7, "provisioned": provisioned,
         "running": {"slot": "ota_0", "img_state": "valid", "fw_version": "0.1.0",
                     "fw_build_hash": "859c94d"},
         "journal": {"state": state},
         "supports": {"session": list(session), "ota": list(ota), "journal_r": [1], "journal_w": [1]},
         "executor": executor}
    if challenge:
        m["challenge"] = challenge
    if cfg:
        m["cfg"] = {"node_generation": cfg, "config_version": 1793600000}
    if assoc:
        m["assoc"] = {"node_generation": assoc[1], "generation_ordinal": assoc[0], "grant_rev": 0,
                      "baseline_id": "bsl_" + "5b" * 16}
        m["journal"] = {"state": "degraded", "op_seq_mark": mark or 0}
    elif mark is not None:
        raise ValueError("a mark needs an association")
    return protocol.encode("hello", m)


def msg(result: S.HelloResult, i: int = 0) -> dict:
    topic, payload = result.publish[i]
    assert topic == S.grant_topic(NODE)
    r = protocol.parse("grant", payload)
    assert r.ok, (r.error, r.field)
    return r.message


def discovered(db, provisioning="discovered") -> str:
    return add_node(db, NODE, provisioning=provisioning)


def count(db, table) -> int:
    return db.get_connection().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ── Migration 019 ─────────────────────────────────────────────────────────────

def test_fresh_database_is_at_019_with_every_table(db):
    conn = db.get_connection()
    # 020 through 026 preserve the 019 tables.
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 26
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert {"node_sessions", "ota_node_authority", "ota_protocol_conflicts", "ota_baselines",
            "ota_admissions", "ota_event_receipts", "idx_node_sessions_one_live",
            "idx_ota_operations_node_op_seq", "ota_node_authority_on_discovery",
            "ota_node_authority_grant_rev", "ota_operations_v1_insert_guard",
            "ota_operations_evidence_pairs", "ota_operations_v1_success_identity"} <= names
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ota_operations)")}
    assert {"protocol_v", "op_seq", "fingerprint", "installed_app_sha256", "installed_image_len",
            "confirmed_app_sha256", "confirmed_image_len"} <= cols


def _schema(tmp_path, monkeypatch, upto: int) -> str:
    source = migrate.MIGRATIONS_DIR
    old = tmp_path / f"migrations-{upto}"
    old.mkdir()
    for sql in sorted(source.glob("*.sql")):
        if int(sql.name.split("_", 1)[0]) <= upto:
            shutil.copy(sql, old)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", old)
    path = str(tmp_path / "upgrade.db")
    migrate.run_migrations(path)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", source)
    return path


def _table_hashes(conn, columns_of=None) -> dict[str, str]:
    out = {}
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                "AND name NOT IN ('schema_version') ORDER BY name"):
        cols = (columns_of or {}).get(name, "*")
        rows = conn.execute(f"SELECT {cols} FROM {name} ORDER BY rowid").fetchall()
        out[name] = hashlib.sha256(repr(rows).encode()).hexdigest()
    return out


def test_upgrade_from_018_keeps_every_row_and_backfills_authority(tmp_path, monkeypatch):
    path = _schema(tmp_path, monkeypatch, 18)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO gardens VALUES ('g1','G',NULL,0,?,?)", (NOW, NOW))
    for node, removed in (("aaaaaa", None), ("bbbbbb", NOW)):
        conn.execute("INSERT INTO nodes (node_id, garden_id, provisioning_state, discovered_at, created_at, "
                     "updated_at, removed_at) VALUES (?, 'g1', 'provisioned', ?, ?, ?, ?)",
                     (node, NOW, NOW, NOW, removed))
    conn.execute("""INSERT INTO node_commands (command_id, node_id, cmd_type, payload_json,
                        delivery_status, created_at) VALUES ('cmd_c1', 'aaaaaa', 'calibrate', '{}',
                        'pending', ?)""", (NOW,))
    conn.commit()
    before = _table_hashes(conn)
    old_op_cols = ", ".join(r[1] for r in conn.execute("PRAGMA table_info(ota_operations)"))
    conn.close()

    migrate.run_migrations(path)

    conn = sqlite3.connect(path)
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 26  # 019 + 020 + 021 + 022 + 023 + 024 + 025 + 026
    after = _table_hashes(conn, {"ota_operations": old_op_cols})
    for name, digest in before.items():
        assert after[name] == digest, name
    rows = conn.execute("SELECT node_id, op_seq_last, grant_rev, grant_body_json, live_session_id, "
                        "fence FROM ota_node_authority ORDER BY node_id").fetchall()
    assert rows == [("aaaaaa", 0, 0, None, None, None), ("bbbbbb", 0, 0, None, None, None)]
    # The 018 triggers still fire.
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    assert {"ota_operation_insert_guard", "ota_node_lifecycle_boundary", "nodes_initialize_lifecycle"} <= names


def test_discovery_insert_creates_the_authority_row_in_its_transaction(db):
    conn = db.get_connection()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("INSERT INTO nodes (node_id, discovered_at, created_at, updated_at) VALUES (?, ?, ?, ?)",
                 (NODE, NOW, NOW, NOW))
    assert conn.execute("SELECT COUNT(*) FROM ota_node_authority").fetchone()[0] == 1
    conn.execute("ROLLBACK")
    assert count(db, "ota_node_authority") == 0 and count(db, "nodes") == 0


def test_hard_deleting_a_node_without_evidence_still_works(db, hub):
    discovered(db)
    hub.negotiate()
    db.get_connection().execute("DELETE FROM nodes WHERE node_id = ?", (NODE,))
    assert count(db, "ota_node_authority") == 0 and count(db, "node_sessions") == 0


def _abort(conn, sql, args=(), match=None):
    with pytest.raises(sqlite3.IntegrityError, match=match):
        conn.execute(sql, args)


def test_authority_triggers(db, hub):
    discovered(db)
    conn = db.get_connection()
    a = "UPDATE ota_node_authority SET "
    _abort(conn, a + "grant_body_json = '{\"x\":1}'", match="grant_rev")          # body w/o bump
    _abort(conn, a + "grant_rev = 1", match="grant_rev")                         # bump w/o body
    _abort(conn, a + "grant_body_json = '{\"x\":1}', grant_rev = 2", match="grant_rev")  # +2
    conn.execute(a + "grant_body_json = '{\"x\":1}', grant_rev = 1")              # body ⇔ +1
    _abort(conn, a + "grant_body_json = '{\"x\":2}', grant_rev = 0", match="grant_rev")  # decrease
    conn.execute(a + "op_seq_last = 5")
    _abort(conn, a + "op_seq_last = 4", match="op_seq_last")
    conn.execute(a + "conflicts_dropped = 1, orphans_dropped = 1")
    _abort(conn, a + "conflicts_dropped = 0", match="drop counters")
    _abort(conn, a + "orphans_dropped = 0", match="drop counters")
    _abort(conn, a + "fence = 'regressed'", match="CHECK")                        # evidence required
    _abort(conn, a + "fence = 'other', fence_evidence_json = '{}'", match="CHECK")
    _abort(conn, a + "node_id = 'ffffff'")
    _abort(conn, "INSERT INTO ota_node_authority (node_id, grant_rev, created_at, updated_at) "
                 "SELECT 'x', 1, 'a', 'a'", match="starts empty")
    hub.negotiate()
    candidate = hub.hello(conn=2, nonce="ab" * 16).outcome
    assert candidate == S.CANDIDATE
    cand_id = hub.row(2)["session_id"]
    _abort(conn, a + "live_session_id = ?", (cand_id,), match="live session")      # not live
    add_node(db, "dddddd")
    _abort(conn, "UPDATE ota_node_authority SET live_session_id = ? WHERE node_id = 'dddddd'",
           (hub.live()["session_id"],), match="live session")                     # other node


def test_session_triggers(db, hub):
    discovered(db)
    conn = db.get_connection()
    hub.negotiate()
    live = hub.live()
    sid = live["session_id"]
    u = "UPDATE node_sessions SET "
    for column, value in (("boot_id", "ab" * 16), ("conn_seq", 9), ("session_nonce", "cd" * 16),
                          ("executor", "ready"), ("ota_v", None), ("first_seen_at", "x")):
        _abort(conn, u + f"{column} = ? WHERE session_id = ?", (value, sid), match="immutable")
    _abort(conn, u + "state = 'candidate' WHERE session_id = ?", (sid,), match="transition")
    _abort(conn, u + "challenge = ? WHERE session_id = ?", ("ef" * 16, sid), match="challenge")
    _abort(conn, u + "hello_seq_last = 1 WHERE session_id = ?", (sid,), match="increase")
    _abort(conn, u + "snapshot_json = '{}' WHERE session_id = ?", (sid,), match="snapshot")
    _abort(conn, u + "state = 'superseded' WHERE session_id = ?", (sid,), match="CHECK")  # needs superseded_at
    conn.execute(u + "state = 'superseded', superseded_at = 'x' WHERE session_id = ?", (sid,))
    _abort(conn, u + "state = 'live', superseded_at = NULL WHERE session_id = ?", (sid,), match="transition")
    row = dict(live)
    row.pop("session_id")
    insert = (f"INSERT INTO node_sessions ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})")
    _abort(conn, insert, tuple(row.values()), match="candidate")                  # not a candidate
    row.update(state="candidate", promoted_at=None, superseded_at=None)
    _abort(conn, insert, tuple(row.values()), match="UNIQUE")                     # same correlation
    row.update(conn_seq=5)
    _abort(conn, insert, tuple(row.values()), match="UNIQUE")                     # same nonce
    row.update(session_nonce="00" * 16)
    _abort(conn, insert, tuple(row.values()), match="CHECK")                      # all-zero id
    row.update(session_nonce="12" * 16, snapshot_json="x" * 1537)
    _abort(conn, insert, tuple(row.values()), match="CHECK")                      # > 1536 B


def test_one_live_session_per_node(db, hub):
    discovered(db)
    hub.negotiate()
    hub.hello(conn=2, nonce="ab" * 16)
    conn = db.get_connection()
    _abort(conn, "UPDATE node_sessions SET state = 'live', promoted_at = 'x' WHERE conn_seq = 2",
           match="UNIQUE")


def test_evidence_tables_are_immutable_and_never_deleted(db, hub):
    discovered(db)
    hub.negotiate()
    conn = db.get_connection()
    sid = hub.live()["session_id"]
    gen = conn.execute("SELECT registration_generation FROM nodes").fetchone()[0]
    baseline = ("bsl_" + "1a" * 16, NODE, sid, 1, "e" * 64, "automatic", gen, 1, 0, "absent",
                "ota_0", "a" * 64, 1000, None, "{}", NOW, "{}")
    insert = ("INSERT INTO ota_baselines (baseline_id, node_id, session_id, grant_rev, evidence_sha256, "
              "kind, node_generation, generation_ordinal, op_seq_floor, expect_journal, expect_slot, "
              "expect_app_sha256, expect_image_len, operator, node_evidence_json, decided_at, "
              "response_json) VALUES (" + ", ".join("?" * 17) + ")")
    _abort(conn, insert, baseline[:8] + (3,) + baseline[9:], match="floor")       # floor ≠ op_seq_last
    _abort(conn, insert, baseline[:5] + ("operator",) + baseline[6:], match="CHECK")  # operator missing
    conn.execute(insert, baseline)
    _abort(conn, insert, ("bsl_" + "2b" * 16,) + baseline[1:], match="UNIQUE")    # same context
    _abort(conn, "UPDATE ota_baselines SET kind = 'operator', operator = 'x'", match="immutable")
    _abort(conn, "DELETE FROM ota_baselines", match="never deleted")

    hub.hello(conn=1, nonce="ab" * 16, seq=9)  # a nonce conflict: one conflict row
    assert count(db, "ota_protocol_conflicts") == 1
    _abort(conn, "UPDATE ota_protocol_conflicts SET kind = 'ledger'", match="append-only")
    _abort(conn, "DELETE FROM ota_protocol_conflicts", match="append-only")


_V1_TAG = [0]


def _v1_operation(db, *, allocate: bool = True, **overrides):
    """A v1 operation row on node n2, built from a real legacy row's columns.

    With ``allocate`` the row takes the op_seq this call allocates (§6.6);
    without it, op_seq_last + 1 (never allocated) unless overridden.
    """
    conn = db.get_connection()
    _V1_TAG[0] += 1
    tag = _V1_TAG[0]
    gen = add_node(db, "n2") if conn.execute(
        "SELECT 1 FROM nodes WHERE node_id = 'n2'").fetchone() is None else \
        conn.execute("SELECT registration_generation FROM nodes WHERE node_id = 'n2'").fetchone()[0]
    oid = create(db, "n1").operation["operation_id"] if conn.execute(
        "SELECT 1 FROM ota_operations WHERE node_id = 'n1'").fetchone() is None else \
        conn.execute("SELECT operation_id FROM ota_operations WHERE node_id = 'n1'").fetchone()[0]
    with db.transaction() as conn:  # allocation, transport and row: all or nothing (§6.6)
        return _v1_insert(conn, oid, gen, tag, allocate, overrides)


def _v1_insert(conn, oid, gen, tag, allocate, overrides):
    src = dict(conn.execute("SELECT * FROM ota_operations WHERE operation_id = ?", (oid,)).fetchone())
    t = dict(conn.execute("SELECT * FROM node_commands WHERE command_id = ?", (src["command_id"],)).fetchone())
    command_id = f"cmd_v1{tag:014d}"
    t.update(command_id=command_id, node_id="n2", generation_id=gen)
    conn.execute(f"INSERT INTO node_commands ({', '.join(t)}) VALUES ({', '.join('?' * len(t))})",
                 tuple(t.values()))
    if allocate:
        conn.execute("UPDATE ota_node_authority SET op_seq_last = op_seq_last + 1 WHERE node_id = 'n2'")
    last = conn.execute("SELECT op_seq_last FROM ota_node_authority WHERE node_id = 'n2'").fetchone()[0]
    src.update(operation_id="ota_" + f"{tag:032x}", command_id=command_id, node_id="n2",
               node_generation=gen, request_key=None, protocol_v=1,
               op_seq=last if allocate else last + 1, fingerprint="f" * 64)
    src.update(overrides)
    conn.execute(f"INSERT INTO ota_operations ({', '.join(src)}) VALUES ({', '.join('?' * len(src))})",
                 tuple(src.values()))
    return src["operation_id"]


def test_operation_v1_columns(db):
    add_node(db, "n1")
    conn = db.get_connection()
    with pytest.raises(sqlite3.IntegrityError, match="v1 columns"):
        _v1_operation(db, allocate=False)                    # op_seq not allocated
    with pytest.raises(sqlite3.IntegrityError, match="v1 columns"):
        _v1_operation(db, fingerprint=None)                  # fingerprint missing
    with pytest.raises(sqlite3.IntegrityError, match="v1 columns"):
        _v1_operation(db, protocol_v=None)                   # legacy row with op_seq
    with pytest.raises(sqlite3.IntegrityError, match="v1 columns"):
        _v1_operation(db, installed_app_sha256="a" * 64, installed_image_len=1000)
    oid = _v1_operation(db)
    assert op(db, oid)["state"] == "queued"
    taken = op(db, oid)["op_seq"]
    u = "UPDATE ota_operations SET "
    for column, value in (("protocol_v", None), ("op_seq", 9), ("fingerprint", "e" * 64)):
        _abort(conn, u + f"{column} = ? WHERE operation_id = ?", (value, oid), match="immutable")
    row = op(db, oid)
    _abort(conn, u + "installed_app_sha256 = ? WHERE operation_id = ?", (row["artifact_sha256"], oid),
           match="pair")                                                      # half a pair
    _abort(conn, u + "installed_app_sha256 = ?, installed_image_len = ? WHERE operation_id = ?",
           ("b" * 64, row["artifact_size"], oid), match="pair")               # ≠ binding
    conn.execute(u + "installed_app_sha256 = ?, installed_image_len = ? WHERE operation_id = ?",
                 (row["artifact_sha256"], row["artifact_size"], oid))
    _abort(conn, u + "installed_image_len = ? WHERE operation_id = ?", (row["artifact_size"] + 1, oid),
           match="pair")                                                      # write-once
    # UNIQUE(node_id, op_seq): the current op_seq_last passes the guard, the index refuses it.
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _v1_operation(db, allocate=False, op_seq=taken)


def test_v1_success_requires_reported_identity(db):
    add_node(db, "n1")
    oid = _v1_operation(db)
    conn = db.get_connection()
    row = op(db, oid)
    conn.execute("DROP TRIGGER ota_operation_transition_guard")  # isolate the 019 trigger
    _abort(conn, "UPDATE ota_operations SET state = 'installed' WHERE operation_id = ?", (oid,),
           match="reported identity")
    conn.execute("UPDATE ota_operations SET installed_app_sha256 = ?, installed_image_len = ? "
                 "WHERE operation_id = ?", (row["artifact_sha256"], row["artifact_size"], oid))
    for state in ("verifying", "succeeded"):  # the confirmed pair is still missing
        _abort(conn, "UPDATE ota_operations SET state = ? WHERE operation_id = ?", (state, oid),
               match="reported identity")


def test_legacy_operations_are_unchanged_by_019(db):
    """M7 is deliberately not in 019 (report §8.3): legacy creation and success still work."""
    add_node(db, "n1")
    oid = drive(db, "succeeded")
    row = op(db, oid)
    assert row["state"] == "succeeded" and row["protocol_v"] is None and row["op_seq"] is None
    conn = db.get_connection()
    _abort(conn, "UPDATE ota_operations SET confirmed_app_sha256 = ?, confirmed_image_len = ? "
                 "WHERE operation_id = ?", (row["artifact_sha256"], row["artifact_size"], oid), match="pair")


def test_receipts_stage_once_then_freeze(db):
    add_node(db, "n1")
    conn = db.get_connection()
    insert = ("INSERT INTO ota_event_receipts (node_id, node_generation, command_id, event_seq, event, "
              "payload_sha256, payload_json, received_at, final, disposition, applied, finalized_at) "
              "VALUES ('n1', 'g', 'cmd_x', 1, 'accepted', ?, '{}', ?, ?, ?, ?, ?)")
    _abort(conn, insert, ("a" * 64, NOW, 1, "awaiting_predecessor", 0, NOW), match="CHECK")
    _abort(conn, insert, ("a" * 64, NOW, 1, "retained", 1, NOW), match="CHECK")
    conn.execute(insert, ("a" * 64, NOW, 0, "awaiting_predecessor", 0, None))
    _abort(conn, insert, ("b" * 64, NOW, 0, "awaiting_predecessor", 0, None), match="UNIQUE")
    _abort(conn, "UPDATE ota_event_receipts SET payload_sha256 = ?", ("c" * 64,), match="immutable")
    conn.execute("UPDATE ota_event_receipts SET final = 1, disposition = 'orphan', finalized_at = ?", (NOW,))
    _abort(conn, "UPDATE ota_event_receipts SET receipt_json = '{}'", match="immutable")
    _abort(conn, "DELETE FROM ota_event_receipts", match="never deleted")


def test_admissions_are_immutable(db):
    add_node(db, "n1")
    oid = _v1_operation(db)
    conn = db.get_connection()
    row = ("adm_" + "1a" * 16, oid, "n2", "g", "cmd_x", 1, "f" * 64, "11" * 16, "22" * 16, "33" * 16,
           "ota_0", "a" * 64, 1000, "0.1.0", "859c94d", "ota_1", NOW, "{}")
    insert = ("INSERT INTO ota_admissions (admission_id, operation_id, node_id, node_generation, command_id, "
              "op_seq, fingerprint, boot_id, session_nonce, admission_nonce, source_slot, source_app_sha256, "
              "source_image_len, source_fw_version, source_fw_build_hash, dest_slot, decided_at, response_json) "
              "VALUES (" + ", ".join("?" * 18) + ")")
    conn.execute(insert, row)
    _abort(conn, insert, ("adm_" + "2b" * 16,) + row[1:], match="UNIQUE")          # one per operation
    _abort(conn, "UPDATE ota_admissions SET dest_slot = 'ota_0'", match="immutable")
    _abort(conn, "DELETE FROM ota_admissions", match="never deleted")


# ── Hello transaction (§5.2) ─────────────────────────────────────────────────

def test_pre_discovery_answers_unknown_and_writes_nothing(db, hub):
    r = hub.hello()
    assert r.outcome == S.UNKNOWN
    m = msg(r)
    assert m == {"msg": "grant", "session_v": 1, "node_id": NODE, "boot_id": BOOT, "conn_seq": 1,
                 "session_nonce": NONCE, "grant_rev": 0, "registration": "unknown"}
    for table in ("node_sessions", "ota_node_authority", "ota_protocol_conflicts", "ota_baselines"):
        assert count(db, table) == 0


def test_connect_creates_a_candidate_and_publishes_its_challenge(db, hub):
    discovered(db)
    r = hub.hello()
    assert r.outcome == S.CANDIDATE
    row = hub.row()
    m = msg(r)
    assert m == {"msg": "challenge", "session_v": 1, "node_id": NODE, "boot_id": BOOT, "conn_seq": 1,
                 "session_nonce": NONCE, "challenge": row["challenge"]}
    assert row["state"] == "candidate" and row["hello_seq_last"] == 1 and row["executor"] == "absent"
    assert row["ota_v"] == 1 and hub.authority()["live_session_id"] is None


def test_retry_without_echo_republishes_the_same_challenge_bytes(db, hub):
    discovered(db)
    first = hub.hello()
    hub.clock.advance(59)
    again = hub.hello(seq=2, reason="retry")
    assert again.outcome == S.CHALLENGE and again.publish == first.publish
    assert hub.row()["hello_seq_last"] == 1  # nothing else changes


def test_wrong_echo_takes_the_fresh_challenge_path(db, hub):
    discovered(db)
    first = hub.hello()
    r = hub.hello(seq=2, reason="retry", challenge="ab" * 16)
    assert r.outcome == S.CHALLENGE and r.publish == first.publish
    assert hub.row()["state"] == "candidate"


def test_echo_promotes_and_grants(db, hub):
    gen = discovered(db)
    r = hub.negotiate()
    assert r.outcome == S.PROMOTED
    m = msg(r)
    assert m["grant_rev"] == 1 and m["registration"] == "active" and m["authority"] == "ok"
    assert m["node_generation"] == gen and m["generation_ordinal"] == 1 and m["ota_v"] == 1
    assert (m["boot_id"], m["conn_seq"], m["session_nonce"]) == (BOOT, 1, NONCE)
    live = hub.live()
    assert live["conn_seq"] == 1 and live["hello_seq_last"] == 2 and live["promoted_at"]
    assert hub.authority()["live_session_id"] == live["session_id"]


def test_expired_challenge_is_replaced_even_for_a_correct_echo(db, hub):
    discovered(db)
    old = msg(hub.hello())["challenge"]
    hub.clock.advance(60.001)
    r = hub.hello(seq=2, reason="retry", challenge=old)
    assert r.outcome == S.CHALLENGE
    new = msg(r)["challenge"]
    assert new != old and hub.row()["challenge"] == new
    assert hub.hello(seq=3, reason="retry", challenge=old).outcome == S.CHALLENGE  # old never promotes
    assert hub.hello(seq=4, reason="retry", challenge=new).outcome == S.PROMOTED


def test_challenge_issued_exactly_60_s_ago_still_promotes(db, hub):
    discovered(db)
    c = msg(hub.hello())["challenge"]
    hub.clock.advance(60)
    assert hub.hello(seq=2, reason="retry", challenge=c).outcome == S.PROMOTED


def test_challenge_age_boundaries():
    issued = S._iso(T0)
    assert S.challenge_fresh(issued, T0)
    assert S.challenge_fresh(issued, T0 + timedelta(seconds=60))
    assert not S.challenge_fresh(issued, T0 + timedelta(seconds=60, milliseconds=1))
    assert not S.challenge_fresh(issued, T0 - timedelta(milliseconds=1))


@pytest.mark.parametrize("step", [-3600, -0.001])
def test_a_clock_step_back_fails_closed_and_recovers(db, hub, step):
    discovered(db)
    old = msg(hub.hello())["challenge"]
    hub.clock.advance(step)  # the Hub's wall clock went back behind the stored issue time
    r = hub.hello(seq=2, reason="retry", challenge=old)
    assert r.outcome == S.CHALLENGE and hub.live() is None
    new = msg(r)["challenge"]
    assert new != old and hub.row()["challenge_issued_at"] == S._iso(hub.clock.t)
    assert hub.hello(seq=3, reason="retry", challenge=old).outcome == S.CHALLENGE
    hub.clock.advance(5)
    assert hub.hello(seq=4, reason="retry", challenge=new).outcome == S.PROMOTED


def _echo_behind_writer(db, hub, *, before: float, waiting: float) -> tuple[S.HelloResult, bool]:
    """An echo whose transaction waits for another writer (another thread's
    connection holds BEGIN IMMEDIATE) while the clock advances ``waiting``."""
    import threading
    challenge = msg(hub.hello())["challenge"]
    hub.clock.advance(before)
    sampled = threading.Event()
    clock = hub.h._clock

    def observed():
        sampled.set()
        return clock()
    hub.h._clock = observed
    result, errors = [], []

    def worker():
        try:
            result.append(hub.hello(seq=2, reason="retry", challenge=challenge))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(repr(exc))
    with db.transaction():
        t = threading.Thread(target=worker)
        t.start()
        sampled_while_blocked = sampled.wait(0.3)
        hub.clock.advance(waiting)
    t.join(10)
    assert not t.is_alive() and not errors, errors
    return result[0], sampled_while_blocked


def test_expiry_crossed_while_waiting_for_the_writer_lock_does_not_promote(db, hub):
    discovered(db)
    r, sampled_while_blocked = _echo_behind_writer(db, hub, before=59, waiting=2)
    assert not sampled_while_blocked  # no time is taken before the lock is held
    assert r.outcome == S.CHALLENGE and hub.live() is None
    row = hub.row()
    assert row["state"] == "candidate" and row["challenge_issued_at"] == S._iso(T0 + timedelta(seconds=61))


def test_a_valid_echo_behind_a_writer_still_promotes(db, hub):
    discovered(db)
    r, sampled_while_blocked = _echo_behind_writer(db, hub, before=30, waiting=5)
    assert not sampled_while_blocked
    assert r.outcome == S.PROMOTED and hub.live()["promoted_at"] == S._iso(T0 + timedelta(seconds=35))


def test_a_failed_promotion_rolls_back_the_challenge_and_the_rows(db, hub):
    discovered(db)
    c = msg(hub.hello())["challenge"]
    before = dict(hub.row())
    conn = db.get_connection()
    conn.execute("DROP TRIGGER ota_node_authority_grant_rev")
    conn.execute("UPDATE ota_node_authority SET grant_rev = ?", (S.U31_MAX,))
    hub.sent.clear()
    hub.h.handle_message(None, None, SimpleNamespace(
        topic=f"nodegarden/session/{NODE}/hello", payload=hello(seq=2, reason="retry", challenge=c)))
    assert hub.sent == [] and dict(hub.row()) == before and hub.live() is None
    assert hub.authority()["live_session_id"] is None


def test_refresh_updates_the_snapshot_and_duplicates_change_nothing(db, hub):
    discovered(db)
    promoted = msg(hub.negotiate())
    c = hub.live()["challenge"]
    hub.clock.advance(300)
    r = hub.hello(seq=3, reason="refresh", challenge=c)
    assert r.outcome == S.REFRESH and msg(r) == promoted
    live = hub.live()
    assert live["hello_seq_last"] == 3
    snapshot = live["snapshot_json"]
    for seq in (3, 2, 1):
        r = hub.hello(seq=seq, reason="refresh", challenge=c)
        assert r.outcome == S.GRANT and msg(r) == promoted
    assert hub.live()["hello_seq_last"] == 3 and hub.live()["snapshot_json"] == snapshot
    assert hub.authority()["grant_rev"] == 1


def test_reconnect_supersedes_the_old_live_session(db, hub):
    discovered(db)
    hub.negotiate()
    r = hub.negotiate(conn=2, nonce="ab" * 16)
    assert r.outcome == S.PROMOTED
    assert hub.row(1)["state"] == "superseded" and hub.row(1)["superseded_at"]
    assert hub.live()["conn_seq"] == 2 and hub.authority()["grant_rev"] == 1  # same body
    # Every later hello of connection 1 is ignored.
    assert hub.hello(conn=1, seq=9, reason="refresh").outcome == S.IGNORED_STATE


def test_t2_an_older_connection_never_becomes_a_candidate(db, hub):
    discovered(db)
    hub.negotiate(conn=3, nonce="ab" * 16)
    r = hub.hello(conn=2, nonce="cd" * 16)
    assert r.outcome == S.OLDER_CONNECTION and r.publish == []
    assert hub.row(2) is None and hub.live()["conn_seq"] == 3


def test_another_boot_only_creates_a_candidate(db, hub):
    discovered(db)
    hub.negotiate(conn=5)
    r = hub.hello(boot="ab" * 16, conn=1, nonce="cd" * 16)
    assert r.outcome == S.CANDIDATE and hub.live()["conn_seq"] == 5 and hub.live()["boot_id"] == BOOT


def test_nonce_conflicts_are_recorded_bounded_and_ignored(db, hub):
    discovered(db)
    hub.negotiate()
    for i in range(S.HELLO_CONFLICTS_KEPT + 3):
        r = hub.hello(nonce=f"{i + 1:032x}", seq=3)
        assert r.outcome == S.CONFLICT and r.publish == []
    assert hub.hello(nonce=f"{1:032x}", seq=3).outcome == S.CONFLICT  # same bytes: not re-recorded
    assert count(db, "ota_protocol_conflicts") == S.HELLO_CONFLICTS_KEPT
    assert hub.authority()["conflicts_dropped"] == 3
    row = hub.one("SELECT * FROM ota_protocol_conflicts ORDER BY conflict_id LIMIT 1")
    assert row["kind"] == "hello" and json.loads(row["key_json"]) == {"boot_id": BOOT, "conn_seq": 1,
                                                                       "node_id": NODE}
    assert row["original_sha256"] == hashlib.sha256(hub.live()["snapshot_json"].encode()).hexdigest()
    assert hub.live()["session_nonce"] == NONCE


def test_a_nonce_reused_under_another_correlation_is_a_conflict(db, hub):
    discovered(db)
    hub.negotiate()
    r = hub.hello(conn=2)  # connection 2 with connection 1's nonce
    assert r.outcome == S.CONFLICT and hub.row(2) is None


def test_candidate_cap_expires_the_oldest(db, hub):
    discovered(db)
    for conn in range(1, S.MAX_CANDIDATES + 2):
        assert hub.hello(conn=conn, nonce=f"{conn:032x}").outcome == S.CANDIDATE
    states = [hub.row(c)["state"] for c in range(1, S.MAX_CANDIDATES + 2)]
    assert states == ["expired"] + ["candidate"] * S.MAX_CANDIDATES
    assert hub.hello(conn=1, nonce=f"{1:032x}", seq=2).outcome == S.IGNORED_STATE


def test_c1a_delayed_old_echo_after_a_newer_promotion(db, hub):
    """§5.2 trace C1-a: B stays live; A's delayed echo only gets a new challenge."""
    discovered(db)
    ca = msg(hub.hello(conn=1, nonce="aa" * 16))["challenge"]
    hub.negotiate(conn=2, nonce="bb" * 16)
    a_row = hub.row(1)
    assert a_row["state"] == "candidate" and a_row["challenge"] != ca  # invalidated, not published
    r = hub.hello(conn=1, nonce="aa" * 16, seq=2, reason="retry", challenge=ca)
    assert r.outcome == S.CHALLENGE and msg(r)["challenge"] == a_row["challenge"]
    assert hub.live()["conn_seq"] == 2
    c = hub.live()["challenge"]
    assert hub.hello(conn=2, nonce="bb" * 16, seq=3, reason="refresh", challenge=c).outcome == S.REFRESH


def test_c1b_invalidated_current_candidate_recovers(db, hub):
    """§5.2 trace C1-b: A promoted by its delayed echo; B recovers with one retry."""
    discovered(db)
    ca = msg(hub.hello(conn=1, nonce="aa" * 16))["challenge"]
    cb = msg(hub.hello(conn=2, nonce="bb" * 16))["challenge"]
    assert hub.hello(conn=1, nonce="aa" * 16, seq=2, reason="retry", challenge=ca).outcome == S.PROMOTED
    r = hub.hello(conn=2, nonce="bb" * 16, seq=2, reason="retry", challenge=cb)
    assert r.outcome == S.CHALLENGE
    cb2 = msg(r)["challenge"]
    assert cb2 != cb
    assert hub.hello(conn=2, nonce="bb" * 16, seq=3, reason="retry", challenge=cb2).outcome == S.PROMOTED
    assert hub.row(1)["state"] == "superseded" and hub.live()["conn_seq"] == 2


def test_state_survives_a_hub_restart(db, hub):
    discovered(db)
    c = msg(hub.hello())["challenge"]
    restarted = S.SessionHandler(db, clock=hub.clock)
    assert restarted.on_hello(NODE, hello(seq=2, reason="retry", challenge=c)).outcome == S.PROMOTED


def test_refused_hellos_change_nothing(db, hub):
    discovered(db)
    good = hello()
    assert hub.h.on_hello(NODE, good.replace(b'"conn_seq":1', b'"conn_seq": 1')).outcome == S.INVALID
    assert hub.h.on_hello("aaaaaa", good).outcome == S.TOPIC_MISMATCH
    # §0.5: every supports set is exactly [1] in the Alpha; anything else is invalid.
    other = good.replace(b'"session":[1]', b'"session":[2]')
    assert hub.h.on_hello(NODE, other).outcome == S.INVALID
    assert count(db, "node_sessions") == 0


# ── Grant body, fences, registration changes ─────────────────────────────────

def test_negotiation_takes_the_highest_common_version_never_greater_equal():
    assert S.negotiate((1,), [1]) == 1
    assert S.negotiate((1, 2), [1, 2, 3]) == 2
    assert S.negotiate((1,), [2, 3]) is None
    assert S.negotiate((2,), [1]) is None


def test_recovery_pending_when_the_hub_holds_a_provisioned_registration(db, hub):
    discovered(db, provisioning="provisioned")
    m = msg(hub.negotiate(provisioned=False))
    assert m["registration"] == "recovery_pending" and m["ota_v"] == 1 and "authority" not in m


def test_provisioned_node_with_this_configuration_is_active(db, hub):
    gen = discovered(db, provisioning="provisioned")
    m = msg(hub.negotiate(cfg=gen))
    assert m["registration"] == "active" and m["authority"] == "ok"


@pytest.mark.parametrize("report,fence", [
    (dict(assoc=(2, None)), "regressed"),                    # ordinal above the Hub's maximum
    (dict(assoc=(1, "gen_" + "ab" * 16)), "conflict"),       # equal ordinal, other generation
    (dict(assoc=(1, None), mark=1), "regressed"),            # mark above op_seq_last
    (dict(cfg="gen_" + "cd" * 16), "regressed"),             # configuration from no generation of ours
])
def test_fences_from_the_hello(db, hub, report, fence):
    gen = discovered(db)
    if "assoc" in report:
        report = dict(report, assoc=(report["assoc"][0], report["assoc"][1] or gen))
    m = msg(hub.negotiate(**report))
    assert m["authority"] == {"regressed": "fenced_regressed", "conflict": "fenced_conflict"}[fence]
    a = hub.authority()
    assert a["fence"] == fence and json.loads(a["fence_evidence_json"])["rule"]
    assert m["ota_v"] == 1  # §4.4: evidence keeps flowing


def test_a_lower_ordinal_is_not_a_fence(db, hub):
    discovered(db)
    with hub.db.transaction() as conn:  # a second generation (reassociation-like history)
        conn.execute("INSERT INTO node_lifecycle_history (generation_id, node_id, generation_number, "
                     "discovered_at, created_at) VALUES (?, ?, 2, ?, ?)", ("gen_" + "77" * 16, NODE, NOW, NOW))
        conn.execute("UPDATE nodes SET registration_generation = ? WHERE node_id = ?", ("gen_" + "77" * 16, NODE))
    gen1 = hub.one("SELECT generation_id FROM node_lifecycle_history WHERE generation_number = 1")[0]
    m = msg(hub.negotiate(assoc=(1, gen1)))
    assert m["authority"] == "ok" and m["generation_ordinal"] == 2


def test_a_fence_is_sticky_across_hellos(db, hub):
    gen = discovered(db)
    hub.negotiate(assoc=(5, gen))
    c = hub.live()["challenge"]
    r = hub.hello(seq=3, reason="refresh", challenge=c, cfg=gen)
    assert msg(r)["authority"] == "fenced_regressed" and hub.authority()["grant_rev"] == 1


def test_a_hello_never_replaces_a_recorded_fence(db, hub):
    """Only re-anchor changes a fence: a quarantined node reporting a regression stays quarantined."""
    gen = discovered(db)
    hub.negotiate(cfg=gen)
    with db.transaction() as conn:
        S.quarantine_all(conn, hub.clock())
    before = hub.authority()
    c = hub.live()["challenge"]
    r = hub.hello(seq=3, reason="refresh", challenge=c, assoc=(1, "gen_" + "ab" * 16))  # → conflict rule
    after = hub.authority()
    assert msg(r)["authority"] == "quarantined"
    assert (after["fence"], after["fence_evidence_json"], after["grant_rev"]) == \
        (before["fence"], before["fence_evidence_json"], before["grant_rev"])


def test_quarantine_all_bumps_every_grant_and_keeps_the_previous_fence(db, hub):
    discovered(db)
    add_node(db, "eeeeee")
    hub.negotiate(cfg="gen_" + "cd" * 16)  # fenced: regressed, rev 1
    with db.transaction() as conn:
        assert S.quarantine_all(conn, hub.clock()) == 2
    a = hub.authority()
    assert a["fence"] == "quarantined" and a["grant_rev"] == 2
    assert json.loads(a["fence_evidence_json"])["previous_fence"] == "regressed"
    assert json.loads(a["grant_body_json"])["authority"] == "quarantined"
    other = hub.one("SELECT * FROM ota_node_authority WHERE node_id = 'eeeeee'")
    assert other["fence"] == "quarantined" and other["grant_rev"] == 0  # no live session: no body
    assert hub.h.publish_live_grant(NODE)
    pushed = protocol.parse("grant", hub.sent[-1][1].encode()).message
    assert pushed["authority"] == "quarantined" and pushed["grant_rev"] == 2


def test_quarantine_command_line(db, tmp_path, capsys):
    discovered(db)
    path = db.get_connection().execute("PRAGMA database_list").fetchone()[2]
    assert S.main(["quarantine", "--db", path]) == 0
    assert "quarantined 1 node(s)" in capsys.readouterr().out
    assert db.get_connection().execute("SELECT fence FROM ota_node_authority").fetchone()[0] == "quarantined"


def test_removal_recomputes_and_publishes_the_grant(db, hub):
    discovered(db)
    hub.negotiate()
    hub.sent.clear()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ota_sessions=hub.h)))
    delete_node(NODE, request, db)
    a = hub.authority()
    assert a["grant_rev"] == 2 and json.loads(a["grant_body_json"]) == {"registration": "removed", "ota_v": 1}
    assert len(hub.sent) == 1
    topic, payload, qos, retain = hub.sent[0]
    m = protocol.parse("grant", payload.encode()).message
    assert topic == S.grant_topic(NODE) and qos == 1 and retain is False
    assert m["grant_rev"] == 2 and m["registration"] == "removed" and m["conn_seq"] == 1


def test_reassociation_and_reinstall_recompute_in_their_transactions(db, hub):
    discovered(db, provisioning="provisioned")
    gen1 = hub.one("SELECT registration_generation FROM nodes")[0]
    hub.negotiate(cfg=gen1)
    hub.sent.clear()
    disc = DiscoveryHandler(db, None, ota_sessions=hub.h)
    # A provisioned node announcing itself unprovisioned: reinstall recovery.
    disc.handle_message(None, None, SimpleNamespace(
        topic=f"nodegarden/unprovisioned/{NODE}/hardware_info",
        payload=json.dumps({"chip_model": "ESP32", "flash_size": 4194304}).encode()))
    gen2 = hub.one("SELECT registration_generation FROM nodes")[0]
    assert gen2 != gen1
    a = hub.authority()
    body = json.loads(a["grant_body_json"])
    assert a["grant_rev"] == 2 and body["node_generation"] == gen2 and body["generation_ordinal"] == 2
    assert len(hub.sent) == 1 and json.loads(hub.sent[0][1])["grant_rev"] == 2


# ── Onboarding finalization (every caller of try_finalize_onboarding) ─────────

ACTIVE_BEFORE = "active"  # the unprovisioned node's grant while onboarding


def _onboarding(db, hub, *, sync="in_sync", garden=True) -> None:
    """A discovered node with a live session (hello: unprovisioned, no cfg)
    whose configuration is applied; finalization makes it `provisioned`."""
    discovered(db)
    assert hub.negotiate(provisioned=False).outcome == S.PROMOTED
    conn = db.get_connection()
    conn.execute("INSERT OR IGNORE INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)", (NOW, NOW))
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                 "created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, NOW))
    applied, source = (1, "cmd_ack") if sync == "in_sync" else (None, None)
    conn.execute("INSERT INTO node_config_state (node_id, sync_status, desired_config_version, "
                 "last_applied_config_version, confirmation_source, created_at, updated_at) "
                 "VALUES (?, ?, 1, ?, ?, ?, ?)", (NODE, sync, applied, source, NOW, NOW))
    if garden:
        conn.execute("UPDATE nodes SET garden_id = 'g1' WHERE node_id = ?", (NODE,))
    a = hub.authority()
    assert a["grant_rev"] == 1 and json.loads(a["grant_body_json"])["registration"] == ACTIVE_BEFORE
    hub.sent.clear()


def _committed(db) -> tuple[str, int, str]:
    """Read through a SECOND connection: only committed state is visible."""
    with sqlite3.connect(db._db_path) as other:
        state = other.execute("SELECT provisioning_state FROM nodes WHERE node_id = ?",
                              (NODE,)).fetchone()[0]
        rev, body = other.execute("SELECT grant_rev, grant_body_json FROM ota_node_authority "
                                  "WHERE node_id = ?", (NODE,)).fetchone()
    return state, rev, body


def _observing(hub, db) -> list:
    """Make every publication record what was committed at that instant."""
    seen = []
    inner = hub.h._publish

    def publish(topic, payload, qos=1, retain=False):
        seen.append(_committed(db))
        inner(topic, payload, qos=qos, retain=retain)
    hub.h._publish = publish
    return seen


def _assert_recovery_pending_published(db, hub, seen) -> None:
    a = hub.authority()
    assert hub.one("SELECT provisioning_state FROM nodes")[0] == "provisioned"
    assert a["grant_rev"] == 2
    assert json.loads(a["grant_body_json"]) == {"registration": "recovery_pending", "ota_v": 1}
    assert len(hub.sent) == 1
    m = protocol.parse("grant", hub.sent[0][1].encode()).message
    assert m["grant_rev"] == 2 and m["registration"] == "recovery_pending" and m["conn_seq"] == 1
    # Published after the commit: the publisher saw the promotion AND the grant durable.
    assert seen == [("provisioned", 2, a["grant_body_json"])]
    # A later duplicate hello cannot bring the stale `active` grant back.
    r = hub.hello(seq=2, reason="retry", provisioned=False)
    assert r.outcome == S.GRANT
    assert msg(r)["registration"] == "recovery_pending" and msg(r)["grant_rev"] == 2


def test_api_patch_finalization_recomputes_and_publishes_after_commit(db, hub):
    from nodegarden.api.nodes import PatchNodeRequest, patch_node
    _onboarding(db, hub, garden=False)
    seen = _observing(hub, db)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ota_sessions=hub.h)))
    patch_node(NODE, PatchNodeRequest(garden_id="g1"), request, db)
    _assert_recovery_pending_published(db, hub, seen)


def test_api_patch_without_finalization_changes_no_grant(db, hub):
    from nodegarden.api.nodes import PatchNodeRequest, patch_node
    _onboarding(db, hub, sync="pending_ack", garden=False)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ota_sessions=hub.h)))
    patch_node(NODE, PatchNodeRequest(garden_id="g1"), request, db)
    assert hub.one("SELECT provisioning_state, garden_id FROM nodes")[:] == ("discovered", "g1")
    assert hub.authority()["grant_rev"] == 1 and hub.sent == []


def _sent_config_command(db) -> str:
    from nodegarden.commands.service import create_command
    with db.transaction() as conn:
        command_id = create_command(conn, NODE, "config", config_version=1)["command_id"]
    db.get_connection().execute(
        "UPDATE node_commands SET delivery_status = 'sent', last_sent_at = ?, "
        "delivery_attempts = 1, ack_deadline_at = ? WHERE command_id = ?",
        (NOW, "2099-01-01T00:00:00Z", command_id))
    db.get_connection().execute(
        "UPDATE node_config_state SET sync_status = 'pending_ack', "
        "last_applied_config_version = NULL, confirmation_source = NULL")
    return command_id


def _config_ack(db, command_id: str):
    gen = db.get_connection().execute("SELECT registration_generation FROM nodes").fetchone()[0]
    return SimpleNamespace(topic=f"nodegarden/unprovisioned/{NODE}/status", payload=json.dumps(
        {"cmd": "config", "status": "applied", "command_id": command_id,
         "config_version": 1, "node_generation": gen}).encode())


def test_config_ack_finalization_recomputes_and_publishes_after_commit(db, hub):
    from nodegarden.commands.ack_handler import AckHandler
    _onboarding(db, hub)
    command_id = _sent_config_command(db)
    seen = _observing(hub, db)
    AckHandler(db, ota_sessions=hub.h).handle_message(None, None, _config_ack(db, command_id))
    assert hub.one("SELECT delivery_status FROM node_commands WHERE command_id = ?",
                   command_id)[0] == "completed"
    _assert_recovery_pending_published(db, hub, seen)


def test_a_rolled_back_config_ack_leaves_authority_and_publishes_nothing(db, hub, monkeypatch):
    from nodegarden.commands.ack_handler import AckHandler
    from nodegarden.flash import recovery
    _onboarding(db, hub)
    command_id = _sent_config_command(db)

    def fail(*args, **kwargs):  # after the finalizer ran, inside the ack transaction
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(recovery, "resolve_recovery", fail)
    AckHandler(db, ota_sessions=hub.h).handle_message(None, None, _config_ack(db, command_id))
    state, rev, body = _committed(db)
    assert state == "discovered" and rev == 1 and json.loads(body)["registration"] == "active"
    assert hub.sent == []


def test_startup_reconciliation_finalization_recomputes_without_publishing(db, hub):
    from nodegarden.startup import _reconcile_stuck_onboarding
    _onboarding(db, hub)
    with db.transaction() as conn:
        assert _reconcile_stuck_onboarding(conn, NOW) == 1
    a = hub.authority()
    assert a["grant_rev"] == 2
    assert json.loads(a["grant_body_json"])["registration"] == "recovery_pending"
    assert hub.sent == []  # before MQTT: the next hello answer carries it
    assert msg(hub.hello(seq=2, reason="retry", provisioned=False))["registration"] == "recovery_pending"
    r = hub.hello(seq=3, reason="refresh", provisioned=False)
    assert r.outcome == S.REFRESH and msg(r)["grant_rev"] == 2


def test_registration_change_without_a_live_session_clears_the_body(db, hub):
    discovered(db)
    hub.negotiate()
    db.get_connection().execute("UPDATE ota_node_authority SET live_session_id = NULL")
    with db.transaction() as conn:
        assert S.recompute_grant(conn, NODE)
    a = hub.authority()
    assert a["grant_body_json"] is None and a["grant_rev"] == 2
    assert not hub.h.publish_live_grant(NODE)


def test_grant_rev_exhaustion_fails_closed(db, hub):
    gen = discovered(db)
    hub.negotiate()
    conn = db.get_connection()
    conn.execute("DROP TRIGGER ota_node_authority_grant_rev")
    conn.execute("UPDATE ota_node_authority SET grant_rev = ?", (S.U31_MAX,))
    c = hub.live()["challenge"]
    hub.sent.clear()
    hub.h.handle_message(None, None, SimpleNamespace(
        topic=f"nodegarden/session/{NODE}/hello",
        payload=hello(seq=3, reason="refresh", challenge=c, cfg="gen_" + "cd" * 16)))
    assert hub.sent == [] and hub.authority()["fence"] is None  # rolled back, nothing published
    assert hub.live()["hello_seq_last"] == 2
    assert gen


# ── The provisioning confirmation fallback (issue #48, R4e) ──────────────────
# The onboarding ACK was not definite (nvs_write_uncertain): the node's next
# boot runs what its store selected, on the provisioned command topic. Its
# live hello's cfg confirms that configuration (finalize.confirm_config_observed).

CFG_V = 1793600000  # hello(cfg=...)'s config_version


def _uncertain(db, hub, *, sent=True, version=CFG_V, desired=CFG_V, ack="nvs_write_uncertain") -> str:
    """A discovered node in a garden whose first configuration was sent and
    ACKed rejected `ack`, live on an unprovisioned hello. Returns its generation."""
    from nodegarden.commands.service import create_command
    gen = discovered(db)
    assert hub.negotiate(provisioned=False).outcome == S.PROMOTED
    conn = db.get_connection()
    conn.execute("INSERT OR IGNORE INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)", (NOW, NOW))
    conn.execute("UPDATE nodes SET garden_id = 'g1' WHERE node_id = ?", (NODE,))
    for v in sorted({version, desired}):
        conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                     "created_at) VALUES (?, ?, '{}', 'onboarding', ?)", (NODE, v, NOW))
    conn.execute("INSERT INTO node_config_state (node_id, sync_status, desired_config_version, "
                 "last_rejected_config_version, created_at, updated_at, generation_id) "
                 "VALUES (?, 'rejected', ?, ?, ?, ?, ?)", (NODE, desired, version, NOW, NOW, gen))
    with db.transaction() as txn:
        cid = create_command(txn, NODE, "config", config_version=version)["command_id"]
    if sent:
        conn.execute("UPDATE node_commands SET delivery_status = 'failed', last_sent_at = ?, "
                     "delivery_attempts = 1, ack_status = 'rejected', ack_reason = ?, acked_at = ?, "
                     "terminal_at = ?, failure_reason = ? WHERE command_id = ?",
                     (NOW, ack, NOW, NOW, ack, cid))
    hub.sent.clear()
    return gen


def _refresh(hub, gen, **kw):
    """The rebooted node's next hello on its live session (seq 3)."""
    c = hub.live()["challenge"]
    return hub.hello(seq=3, reason="refresh", challenge=c, cfg=gen, **kw)


def _ncs(hub):
    return tuple(hub.one("SELECT sync_status, desired_config_version, last_applied_config_version, "
                         "confirmation_source FROM node_config_state WHERE node_id = ?", NODE))


def test_live_hello_cfg_confirms_an_uncertain_onboarding_config(db, hub):
    gen = _uncertain(db, hub)
    r = _refresh(hub, gen)
    assert r.outcome == S.REFRESH
    assert hub.one("SELECT provisioning_state FROM nodes")[0] == "provisioned"
    assert _ncs(hub) == ("in_sync", CFG_V, CFG_V, "traffic_observed")
    # No ACK is invented: the command keeps its own rejected history.
    assert tuple(hub.one("SELECT delivery_status, ack_status, ack_reason FROM node_commands")) == \
        ("failed", "rejected", "nvs_write_uncertain")
    a = hub.authority()
    body = json.loads(a["grant_body_json"])
    assert body["registration"] == "active" and body["node_generation"] == gen
    assert msg(r)["registration"] == "active" and msg(r)["grant_rev"] == a["grant_rev"]
    from nodegarden.commands.delivery import _config_confirmed, _resolve_topic
    conn = db.get_connection()
    assert _config_confirmed(conn, NODE)
    assert _resolve_topic(NODE, "provisioned") == f"nodegarden/{NODE}/cmd"


@pytest.mark.parametrize("case", ["unprovisioned_hello", "other_generation", "never_sent", "older_lifecycle",
                                  "stale_lifecycle", "candidate_only", "removed"])
def test_hello_cfg_without_positive_evidence_confirms_nothing(db, hub, case):
    gen = _uncertain(db, hub, sent=case != "never_sent")
    conn = db.get_connection()
    old_gen = "gen_" + "ee" * 16
    if case == "older_lifecycle":
        conn.execute("UPDATE node_config_state SET generation_id = ?", (old_gen,))
    if case == "stale_lifecycle":  # config state and command of an older lifecycle, which the hello reports
        conn.execute("UPDATE node_config_state SET generation_id = ?", (old_gen,))
        conn.execute("UPDATE node_commands SET generation_id = ?", (old_gen,))
    if case == "removed":
        conn.execute("UPDATE nodes SET removed_at = ?", (NOW,))
    before = (_ncs(hub), hub.one("SELECT provisioning_state FROM nodes")[0])
    if case == "unprovisioned_hello":
        c = hub.live()["challenge"]
        hub.hello(seq=3, reason="refresh", challenge=c, provisioned=False)
    elif case == "other_generation":
        _refresh(hub, "gen_" + "ab" * 16)
    elif case == "stale_lifecycle":
        _refresh(hub, old_gen)
    elif case == "candidate_only":  # a new connection's first hello: not yet proved live
        assert hub.hello(conn=2, seq=1, nonce="7e" * 16, cfg=gen).outcome == S.CANDIDATE
    else:
        _refresh(hub, gen)
    assert (_ncs(hub), hub.one("SELECT provisioning_state FROM nodes")[0]) == before
    from nodegarden.commands.delivery import _config_confirmed
    assert not _config_confirmed(conn, NODE)


def test_an_in_flight_retry_of_the_confirmed_version_is_superseded(db, hub):
    gen = _uncertain(db, hub)
    from nodegarden.commands.service import create_command
    with db.transaction() as txn:  # the operator's retry: the same version, sent to the unprovisioned topic
        retry = create_command(txn, NODE, "config", config_version=CFG_V)["command_id"]
    db.get_connection().execute("UPDATE node_commands SET delivery_status = 'sent', last_sent_at = ?, "
                                "delivery_attempts = 1, ack_deadline_at = ? WHERE command_id = ?",
                                (NOW, "2099-01-01T00:00:00Z", retry))
    _refresh(hub, gen)
    assert tuple(hub.one("SELECT delivery_status, ack_status, failure_reason FROM node_commands "
                         "WHERE command_id = ?", retry)) == ("superseded", None, "confirmed_by_node")
    assert _ncs(hub) == ("in_sync", CFG_V, CFG_V, "traffic_observed")


def test_a_newer_desired_version_records_the_observed_one_and_routes_to_the_node(db, hub):
    v2 = CFG_V + 1
    gen = _uncertain(db, hub, desired=v2)
    db.get_connection().execute("UPDATE node_config_state SET sync_status = 'pending_ack'")
    _refresh(hub, gen)
    assert hub.one("SELECT provisioning_state FROM nodes")[0] == "discovered"
    assert _ncs(hub) == ("pending_ack", v2, CFG_V, "traffic_observed")
    from nodegarden.commands.delivery import _config_confirmed, _resolve_topic
    assert _config_confirmed(db.get_connection(), NODE)
    assert _resolve_topic(NODE, "discovered", True) == f"nodegarden/{NODE}/cmd"
    assert _resolve_topic(NODE, "discovered", False) == f"nodegarden/unprovisioned/{NODE}/cmd"
    _refresh(hub, gen)  # the same report again: nothing changes
    assert _ncs(hub) == ("pending_ack", v2, CFG_V, "traffic_observed")


def test_a_confirmation_of_another_lifecycle_does_not_route_to_the_provisioned_topic(db, hub):
    gen = _uncertain(db, hub, desired=CFG_V + 1)
    db.get_connection().execute("UPDATE node_config_state SET sync_status = 'pending_ack'")
    _refresh(hub, gen)
    from nodegarden.commands.delivery import _config_confirmed
    conn = db.get_connection()
    assert _config_confirmed(conn, NODE)
    # The same confirmed state, but of an earlier lifecycle (a node row whose
    # registration moved on without a fresh config state): it never counts.
    conn.execute("UPDATE node_config_state SET generation_id = ?", ("gen_" + "ee" * 16,))
    assert not _config_confirmed(conn, NODE)


def test_a_definite_rejection_keeps_the_unprovisioned_topic(db, hub):
    _uncertain(db, hub, ack="nvs_write_failed")
    c = hub.live()["challenge"]
    hub.hello(seq=3, reason="refresh", challenge=c, provisioned=False)  # still unprovisioned
    from nodegarden.commands.delivery import _config_confirmed
    assert not _config_confirmed(db.get_connection(), NODE)
    assert _ncs(hub)[0] == "rejected"


# ── MQTT wiring ──────────────────────────────────────────────────────────────

def test_handle_message_filters_topics_and_publishes_after_commit(db, hub):
    discovered(db)
    for topic in ("nodegarden/3c71bf/status", "nodegarden/session/3c71bf/grant",
                  "nodegarden/session/3c71bf/hello/x", "other/session/3c71bf/hello"):
        hub.h.handle_message(None, None, SimpleNamespace(topic=topic, payload=hello()))
    assert hub.sent == [] and count(db, "node_sessions") == 0
    hub.h.handle_message(None, None, SimpleNamespace(topic=f"nodegarden/session/{NODE}/hello", payload=hello()))
    assert len(hub.sent) == 1 and hub.sent[0][2:] == (1, False)


def test_a_failed_publish_keeps_the_committed_state(db):
    discovered(db)

    def broken(*args, **kwargs):
        raise RuntimeError("MQTT publish rejected with rc=4")

    h = S.SessionHandler(db, broken, clock=Clock())
    h.handle_message(None, None, SimpleNamespace(topic=f"nodegarden/session/{NODE}/hello", payload=hello()))
    assert count(db, "node_sessions") == 1  # the next retry republishes the stored challenge


def test_the_hub_subscribes_to_session_hellos_and_other_handlers_ignore_them():
    subscribed = []
    fake = SimpleNamespace(subscribe=lambda topic, qos: subscribed.append((topic, qos)))
    client = mqtt_client.MQTTClient.__new__(mqtt_client.MQTTClient)
    client._client = fake
    client._resubscribe()
    assert ("nodegarden/session/+/hello", 1) in subscribed
    assert ("nodegarden/+/+", 1) in subscribed  # does not match four levels (§4.1, T-7)
    assert parse_topic(f"nodegarden/session/{NODE}/hello") is None
