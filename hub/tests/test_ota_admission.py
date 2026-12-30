"""OTA F1-B durable admission, Hub side (docs/OTA_DURABLE_ADMISSION.md).

Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.4 (the four
predicates), §5.5.2 (baselines), §5.6.3 (re-anchor), §6.1-§6.7 (creation,
dispatch, admission), §10.1-§10.2 (ledger, H3-B reconciliation). Every node
message here is synthetic and passes the real codec; the cross-language run
against the real firmware is firmware/test/admission_e2e.py.

The OTA gate is a TEST gate (open, accepting only ``test_fake``) passed
explicitly; the production gate's refusals are tested with
``operations.PRODUCTION_GATE``.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from nodegarden.commands.ack_handler import AckHandler
from nodegarden.ota import admission as A
from nodegarden.ota import operations as ops
from nodegarden.ota import protocol
from nodegarden.ota import session as S
from nodegarden.ota.operations import ArtifactBinding, OtaGate
from ota_operation_fixtures import add_node, database, transport

NODE = "3c71bf"
BOOT = "9f2c4e1a7b3d5f6081a2b3c4d5e6f708"
NONCE = "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f"
ANONCE = "0a9b8c7d6e5f40312a3b4c5d6e7f8091"
RUN_SHA = "a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b"
RUN_LEN = 1055952
T0 = datetime(2026, 11, 13, 8, 0, 0, tzinfo=timezone.utc)
# A binding as bind_artifact returns it for a v1 candidate (bytes checked:
# v1_incompatibility None); test_ota_artifact_compat.py covers the check.
ART = ArtifactBinding("6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192", 1084704,
                      "0.2.0", "4be1c7d", None)
TEST_GATE = OtaGate(lambda: True, lambda c, n: False, accepts_executor=lambda e: e == "test_fake")


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t

    def iso(self) -> str:
        return self.t.strftime("%Y-%m-%dT%H:%M:%SZ")


class OkStore:
    """verify_bound_artifact: the bound artifact is present and intact."""

    def open_artifact_strict(self, sha):
        import os
        import tempfile
        fd, path = tempfile.mkstemp()
        os.write(fd, b"\0" * ART.size)
        os.unlink(path)
        os.lseek(fd, 0, 0)
        return ArtifactRow(), fd


class ArtifactRow:
    sha256, version, build_hash = ART.sha256, ART.version, ART.build_hash


class World:
    def __init__(self, db, executor="test_fake", identity=True, state="idle", mark=0, fence=None,
                 *, promotion_executor=None):
        self.db = db
        self.clock = Clock()
        self.sent: list[tuple[str, str]] = []
        pub = lambda t, p, qos=1, retain=False: self.sent.append((t, p))  # noqa: E731
        self.sessions = S.SessionHandler(db, pub, clock=self.clock)
        self.svc = A.AdmissionService(db, pub, firmware_store=OkStore(), gate=TEST_GATE, clock=self.clock)
        self.gen = add_node(db, NODE)
        self.ordinal = self.one("SELECT generation_number FROM node_lifecycle_history WHERE generation_id = ?",
                                self.gen)[0]
        self.executor, self.identity, self.state, self.mark, self.fence = executor, identity, state, mark, fence
        self.seq = 0
        r = self.sessions.on_hello(NODE, self.hello("connect"))
        challenge = protocol.parse("grant", r.publish[0][1]).message["challenge"]
        r = self.sessions.on_hello(
            NODE, self.hello("retry", challenge, executor=promotion_executor or executor))
        assert r.outcome == S.PROMOTED, r.outcome
        self.sent.clear()

    def hello(self, reason="refresh", challenge=None, **over) -> bytes:
        self.seq += 1
        running = {"slot": "ota_0", "img_state": "valid", "fw_version": "0.1.0", "fw_build_hash": "859c94d"}
        if self.identity:
            running.update(app_sha256=RUN_SHA, image_len=RUN_LEN)
        journal = {"state": self.state, "op_seq_mark": self.mark}
        if self.state in ("active", "unresolved"):
            journal.update(over.pop("txn", {}))
        m = {"msg": "hello", "session_v": 1, "node_id": NODE, "boot_id": BOOT, "conn_seq": 1,
             "hello_seq": self.seq, "session_nonce": NONCE, "reason": reason, "reset_reason": "poweron",
             "uptime_s": 7, "provisioned": True,
             "cfg": {"node_generation": self.gen, "config_version": 1793600000},
             "assoc": {"node_generation": self.gen, "generation_ordinal": self.ordinal, "grant_rev": 1,
                       "baseline_id": "bsl_" + "5b" * 16},
             "running": running, "journal": journal,
             "supports": {"session": [1], "ota": [1], "journal_r": [1], "journal_w": [1]},
             "executor": self.executor}
        if self.state in ("absent", "corrupt", "conflict", "inconsistent"):
            del m["assoc"]  # no selected record (§4.5.1)
            m["journal"] = {"state": self.state}
        if self.fence:
            m["assoc"]["fence"] = self.fence
        if challenge:
            m["challenge"] = challenge
        m.update(over)
        return protocol.encode("hello", m)

    def refresh(self, **over) -> S.HelloResult:
        return self.sessions.on_hello(NODE, self.hello(**over))

    def one(self, sql, *args):
        return self.db.get_connection().execute(sql, args).fetchone()

    def create(self, gate=TEST_GATE, artifact=ART):
        return ops.create_operation(self.db, node_id=NODE, artifact=artifact, gate=gate,
                                    now=self.clock.iso(), protocol_v=1)

    def dispatched(self):
        oid = self.create().operation["operation_id"]
        assert ops.mark_dispatch_attempt(self.db, oid, now=self.clock.iso(), gate=TEST_GATE)
        return self.op(oid)

    def op(self, oid):
        return self.one("SELECT * FROM ota_operations WHERE operation_id = ?", oid)

    def request(self, op, **over) -> bytes:
        m = {"cmd": "ota", "status": "admission_request", "ota_v": 1, "command_id": op["command_id"],
             "node_generation": op["node_generation"], "op_seq": op["op_seq"],
             "fingerprint": op["fingerprint"], "boot_id": BOOT, "session_nonce": NONCE,
             "admission_nonce": ANONCE, "source_slot": "ota_0", "source_app_sha256": RUN_SHA,
             "source_image_len": RUN_LEN, "source_fw_version": "0.1.0", "source_fw_build_hash": "859c94d",
             "dest_slot": "ota_1"}
        m.update(over)
        return protocol.encode("status", m)

    def admit(self, op, **over):
        r = self.svc.on_status(NODE, self.request(op, **over))
        answer = protocol.parse("cmd", r.publish[0][1]).message if r.publish else None
        return r, answer


@pytest.fixture
def db(tmp_path):
    return database(tmp_path)


def count(db, table) -> int:
    return db.get_connection().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ── §6.6 creation and §4.4 readiness ────────────────────────────────────────

def test_v1_creation_allocates_op_seq_and_fingerprint(db):
    w = World(db)
    created = w.create()
    o = created.operation
    assert created.created and o["protocol_v"] == 1 and o["op_seq"] == 1
    assert o["fingerprint"] == protocol.fingerprint(o["command_id"], o["node_generation"], 1, ART.sha256,
                                                    ART.size, ART.version, ART.build_hash, "esp32")
    assert w.one("SELECT op_seq_last FROM ota_node_authority")[0] == 1
    with pytest.raises(ops.OtaOperationConflict):  # D-b: one unresolved operation
        w.create()
    assert w.one("SELECT op_seq_last FROM ota_node_authority")[0] == 1  # rolled back with it


def test_v1_creation_ignores_label_equality_m6(db):
    w = World(db)
    db.get_connection().execute("UPDATE node_runtime_state SET fw_version = ?, fw_build_hash = ?",
                                (ART.version, ART.build_hash))
    assert w.create().created  # M6: never suppressed on labels


@pytest.mark.parametrize("session,setup,code", [
    ({}, lambda w: None, None),
    ({}, lambda w: setattr(w, "state", "absent"), "journal_not_ready"),
    # executor is session identity (fixed at the candidate insert).
    ({"executor": "absent"}, lambda w: None, "executor_not_accepted"),
    ({}, lambda w: setattr(w, "identity", False), "running_image_unconfirmed"),
    ({}, lambda w: setattr(w, "fence", "conflict"), "node_fenced"),
])
def test_creation_readiness_on_the_live_snapshot(db, session, setup, code):
    w = World(db, **session)
    setup(w)
    w.refresh()
    if code is None:
        assert w.create().created
        return
    with pytest.raises(ops.OtaRefused) as exc:
        w.create()
    assert exc.value.code == code
    assert count(db, "ota_operations") == 0


def test_creation_refuses_a_stale_snapshot_and_the_production_gate(db):
    w = World(db)
    w.clock.t += timedelta(seconds=901)
    with pytest.raises(ops.OtaRefused) as exc:
        w.create()
    assert exc.value.code == "session_snapshot_stale"
    w.clock.t = T0
    with pytest.raises(ops.OtaRefused) as exc:
        w.create(gate=ops.PRODUCTION_GATE)
    assert exc.value.code == "executor_not_accepted"
    assert count(db, "ota_operations") == 0


def test_a_gate_accepts_no_executor_unless_told(db):
    w = World(db)  # the session reports test_fake
    open_default = OtaGate(lambda: True, lambda c, n: True)  # accepts_executor left at its default
    with pytest.raises(ops.OtaRefused) as exc:
        w.create(gate=open_default)
    assert exc.value.code == "executor_not_accepted"
    assert ops.PRODUCTION_GATE.accepts_executor("ready")
    for executor in ("test_fake", "absent", "unknown", "READY", "", None):
        assert not ops.PRODUCTION_GATE.accepts_executor(executor)


def test_op_seq_exhaustion_refuses_and_rolls_back(db):
    w = World(db)
    db.get_connection().execute("UPDATE ota_node_authority SET op_seq_last = 2147483647")
    with pytest.raises(ops.OtaRefused) as exc:
        w.create()
    assert exc.value.code == "op_seq_exhausted" and count(db, "ota_operations") == 0
    assert count(db, "node_commands") == 0  # the transport row rolled back too


def test_labels_outside_v1_refuse(db):
    w = World(db)
    with pytest.raises(ops.OtaRefused) as exc:
        w.create(artifact=ArtifactBinding(ART.sha256, ART.size, "v" * 40, ART.build_hash, None))
    assert exc.value.code == "labels_not_v1"


# ── §4.4 (4) dispatch eligibility and the canonical command ─────────────────

def test_dispatch_eligibility_is_operation_relative(db):
    w = World(db)
    o = w.op(w.create().operation["operation_id"])
    node = w.one("SELECT * FROM nodes WHERE node_id = ?", NODE)
    conn = db.get_connection()
    assert A.ota_dispatch_eligible(conn, node, o, TEST_GATE, T0)
    assert not A.ota_dispatch_eligible(conn, node, o, ops.PRODUCTION_GATE, T0)
    assert not A.ota_dispatch_eligible(conn, node, o, TEST_GATE, T0 + timedelta(seconds=901))
    w.state = "active"
    w.refresh(txn={"command_id": o["command_id"], "op_seq": 1, "phase": "admit_requested", "pending": []})
    assert A.ota_dispatch_eligible(conn, node, o, TEST_GATE, T0 + timedelta(seconds=5000)), \
        "the node holds this operation: redelivery only replays"
    w.refresh(txn={"command_id": "cmd_" + "1" * 16, "op_seq": 1, "phase": "admit_requested", "pending": []})
    assert not A.ota_dispatch_eligible(conn, node, o, TEST_GATE, T0), "another command held"


def test_v1_command_is_canonical_and_bound(db):
    w = World(db)
    o = w.op(w.create().operation["operation_id"])
    body = A.v1_command(o, "http://hub.local:8000")
    raw = protocol.encode("cmd", body)
    parsed = protocol.parse("cmd", raw)
    assert parsed.ok and protocol.verify_ota_fingerprint(parsed)


# ── §6.3 admission ──────────────────────────────────────────────────────────

def test_admission_authorizes_once_and_replays_the_stored_bytes(db):
    w = World(db)
    o = w.dispatched()
    r, answer = w.admit(o)
    assert r.outcome == "authorized" and answer["decision"] == "authorized"
    assert answer["start_within_s"] == 60 and answer["install_within_s"] == 780
    row = w.one("SELECT * FROM ota_admissions")
    assert row["admission_id"] == answer["admission_id"]
    again, _ = w.admit(o)
    assert again.outcome == "stored" and again.publish[0][1] == r.publish[0][1]
    assert count(db, "ota_admissions") == 1
    # Same nonce, another context: conflict, recorded; another nonce: already admitted.
    c, ca = w.admit(o, source_fw_version="0.1.1")
    assert ca.get("reason") == "admission_conflict" and count(db, "ota_protocol_conflicts") == 1
    d, da = w.admit(o, admission_nonce="1" * 32)
    assert da.get("reason") == "already_admitted" and count(db, "ota_admissions") == 1
    # The stored decision answers even after the transport closed (§6.4).
    db.get_connection().execute("UPDATE node_commands SET delivery_status = 'expired', "
                                "terminal_at = ? WHERE command_id = ?", (w.clock.iso(), o["command_id"]))
    late, _ = w.admit(o)
    assert late.outcome == "stored"


@pytest.mark.parametrize("change,reason", [
    ("queued", "operation_not_admissible"),
    ("expired_ttl", "dispatch_expired"),
    ("closed", "transport_closed"),
    ("fence", "authority_fenced"),
    ("session", "session_mismatch"),
    ("gate", "gate_closed"),
    ("source", "source_mismatch"),
    ("dest", "source_mismatch"),
    ("artifact", "artifact_unavailable"),
    ("binding", "binding_mismatch"),
])
def test_first_ineligible_refuses_statelessly(db, change, reason):
    w = World(db)
    conn = db.get_connection()
    over = {}
    if change == "queued":
        o = w.op(w.create().operation["operation_id"])
    else:
        o = w.dispatched()
    if change == "expired_ttl":
        conn.execute("UPDATE node_commands SET expires_at = ? WHERE command_id = ?",
                     ("2026-11-13T07:00:00Z", o["command_id"]))
    elif change == "closed":
        conn.execute("UPDATE node_commands SET delivery_status = 'completed', ack_status = 'started', "
                     "acked_at = ?, terminal_at = ?, last_sent_at = ? WHERE command_id = ?",
                     (w.clock.iso(), w.clock.iso(), w.clock.iso(), o["command_id"]))
    elif change == "fence":
        conn.execute("UPDATE ota_node_authority SET fence = 'quarantined', fence_evidence_json = '{}'")
    elif change == "session":
        over = {"session_nonce": "2" * 32}
    elif change == "gate":
        w.svc._gate = ops.PRODUCTION_GATE
    elif change == "source":
        over = {"source_app_sha256": "0" * 63 + "1"}
    elif change == "dest":
        over = {"dest_slot": "ota_0"}
    elif change == "artifact":
        w.svc.bind_firmware_store(None)
    elif change == "binding":
        over = {"op_seq": 2}
    r, answer = w.admit(o, **over)
    assert answer["decision"] == "refused" and answer["reason"] == reason, (r.outcome, answer)
    assert count(db, "ota_admissions") == 0  # a refusal is not a decision (§6.1)


def test_an_admission_nonce_is_never_reused_across_operations(db):
    w = World(db)
    first = w.dispatched()
    w.admit(first)
    m = {"cmd": "ota", "status": "rejected", "ota_v": 1, "command_id": first["command_id"],
         "node_generation": first["node_generation"], "op_seq": first["op_seq"], "reason": "stale_operation"}
    w.svc.on_status(NODE, protocol.encode("status", m))  # first ends declined
    second = w.dispatched()
    _, answer = w.admit(second)  # the same admission_nonce (A9)
    assert answer["reason"] == "nonce_reused" and count(db, "ota_admissions") == 1


def test_registration_change_refuses_and_unknown_operation(db):
    w = World(db)
    o = w.dispatched()
    _, answer = w.admit(o, command_id="cmd_" + "9" * 16)
    assert answer["reason"] == "unknown_operation"
    conn = db.get_connection()
    conn.execute("UPDATE nodes SET removed_at = ? WHERE node_id = ?", (w.clock.iso(), NODE))
    _, answer = w.admit(o)
    assert answer["reason"] == "operation_not_admissible"  # the lifecycle boundary abandoned it


def test_admission_refusal_is_recorded_as_bounded_evidence(db):
    w = World(db)
    o = w.dispatched()
    w.svc._gate = ops.PRODUCTION_GATE
    w.admit(o)
    ev = w.one("SELECT * FROM ota_operation_events WHERE event = 'admission_refused'")
    assert ev["disposition"] == "rejected_evidence" and json.loads(ev["detail_json"])["reason"] == "gate_closed"
    assert w.op(o["operation_id"])["state"] == "dispatched"  # no H3-B state change


# ── §10.1.3 the ledger ──────────────────────────────────────────────────────

def admitted(w):
    o = w.dispatched()
    _, answer = w.admit(o)
    return o, answer["admission_id"]


def event(o, status, adm=None, **fields) -> bytes:
    m = {"cmd": "ota", "status": status, "ota_v": 1, "command_id": o["command_id"],
         "node_generation": o["node_generation"], "op_seq": o["op_seq"], "boot_id": BOOT}
    if status == "accepted":
        m.update(event_seq=1, admission_id=adm, admission_nonce=ANONCE)
    elif status == "failed":
        m.update(event_seq=3)
        if adm:
            m.update(admission_id=adm, phase="download", reason="install_timeout", bytes=0)
        else:
            m.update(phase="admission", reason="not_authorized", bytes=0)
    m.update(fields)
    return protocol.encode("status", m)


def receipts(r):
    return [protocol.parse("cmd", p).message for _, p in r.publish]


def receipt1(r):
    """The one receipt a ledger input must produce (an assertion, not an
    unpacking error, when there is none)."""
    out = receipts(r)
    assert len(out) == 1, (r.outcome, out)
    return out[0]


BOOT2 = "7e" * 16   # the boot after the switch (confirmed / rolled_back)
SOURCE = {"fw_version": "0.1.0", "fw_build_hash": "859c94d", "app_sha256": RUN_SHA, "image_len": RUN_LEN}
TARGET = {"fw_version": ART.version, "fw_build_hash": ART.build_hash, "app_sha256": ART.sha256,
          "image_len": ART.size}


def xmsg(o, adm, status, **fields) -> dict:
    """A strict v1 execution event (installed / confirmed / rolled_back)."""
    m = {"cmd": "ota", "status": status, "ota_v": 1, "command_id": o["command_id"],
         "node_generation": o["node_generation"], "op_seq": o["op_seq"], "admission_id": adm}
    if status == "installed":
        m.update(event_seq=2, boot_id=BOOT, slot="ota_1", **TARGET)
    elif status == "confirmed":
        m.update(event_seq=3, boot_id=BOOT2, img_state="valid", reset_reason="sw", **TARGET)
    else:
        m.update(event_seq=3, boot_id=BOOT2, reason="trial_reset", dest_img_state="aborted", **SOURCE)
    m.update(fields)
    return m


def xevent(o, adm, status, **fields) -> bytes:
    return protocol.encode("status", xmsg(o, adm, status, **fields))


def test_accepted_is_applied_and_replayed(db):
    w = World(db)
    o, adm = admitted(w)
    r = w.svc.on_status(NODE, event(o, "accepted", adm))
    rc = receipt1(r)
    assert rc["disposition"] == "applied" and rc["final"] is True
    assert w.op(o["operation_id"])["state"] == "downloading"
    assert transport(db, o["operation_id"])["ack_status"] == "started"
    again = w.svc.on_status(NODE, event(o, "accepted", adm))
    assert again.publish == r.publish and count(db, "ota_event_receipts") == 1  # L1


def test_accepted_without_admission_row_is_retained(db):
    w = World(db)
    o = w.dispatched()
    rc = receipt1(w.svc.on_status(NODE, event(o, "accepted", "adm_" + "4" * 32)))
    assert rc["disposition"] == "retained" and rc["final"] is True
    assert w.one("SELECT h3b_disposition FROM ota_event_receipts")[0] == "admission_unknown"
    assert w.op(o["operation_id"])["state"] == "dispatched"


def test_out_of_order_failed_is_staged_until_accepted(db):
    w = World(db)
    o, adm = admitted(w)
    r = w.svc.on_status(NODE, event(o, "failed", adm))
    rc = receipt1(r)
    assert rc["final"] is False and rc["need"] == [1] and rc["disposition"] == "awaiting_predecessor"
    again = receipts(w.svc.on_status(NODE, event(o, "failed", adm)))
    assert again[0]["final"] is False  # still staged, no second row
    assert count(db, "ota_event_receipts") == 1
    r = w.svc.on_status(NODE, event(o, "accepted", adm))
    out = receipts(r)
    assert [(x["event_seq"], x["final"], x["disposition"]) for x in out] == [
        (1, True, "applied"), (3, True, "applied")]
    assert w.op(o["operation_id"])["state"] == "failed"


def test_admission_failure_and_conflicting_digest(db):
    w = World(db)
    o = w.dispatched()
    rc = receipt1(w.svc.on_status(NODE, event(o, "failed")))
    assert rc["disposition"] == "applied" and w.op(o["operation_id"])["state"] == "failed"
    original = w.one("SELECT * FROM ota_event_receipts")
    cc = receipt1(w.svc.on_status(NODE, event(o, "failed", reason="admission_timeout")))
    assert cc["disposition"] == "conflict" and cc["payload_sha256"] != original["payload_sha256"]
    assert tuple(w.one("SELECT * FROM ota_event_receipts")) == tuple(original)
    assert count(db, "ota_protocol_conflicts") == 1


def test_orphan_superseded_rejected_and_deferred(db):
    w = World(db)
    o, adm = admitted(w)
    fake = dict(o)
    fake["command_id"] = "cmd_" + "7" * 16
    rc = receipt1(w.svc.on_status(NODE, event(fake, "failed")))
    assert rc["disposition"] == "orphan"
    # An execution event reaches the ledger (M1-M3): installed before its
    # accepted is staged, need [1] (§10.1.4), never dropped.
    rs = receipt1(w.svc.on_status(NODE, xevent(o, adm, "installed")))
    assert rs["disposition"] == "awaiting_predecessor" and rs["final"] is False and rs["need"] == [1]
    assert count(db, "ota_event_receipts") == 2
    # The registration's generation moves on: the old generation's event is superseded.
    db.get_connection().execute(
        "UPDATE nodes SET registration_generation = 'gen_" + "e" * 32 + "' WHERE node_id = ?", (NODE,))
    rs = receipt1(w.svc.on_status(NODE, event(o, "accepted", adm)))
    assert rs["disposition"] == "superseded"


def test_v1_replies_reconcile_h3b(db):
    w = World(db)
    o = w.dispatched()
    m = {"cmd": "ota", "status": "already_current", "ota_v": 1, "command_id": o["command_id"],
         "node_generation": o["node_generation"], "op_seq": o["op_seq"], "fw_version": "0.2.0",
         "fw_build_hash": "4be1c7d", "app_sha256": RUN_SHA, "image_len": RUN_LEN}
    assert w.svc.on_status(NODE, protocol.encode("status", m)).outcome == "rejected_evidence"
    assert w.op(o["operation_id"])["state"] == "dispatched"  # hash and length must be the binding
    m.update(app_sha256=ART.sha256, image_len=ART.size)
    assert w.svc.on_status(NODE, protocol.encode("status", m)).outcome == "reply_applied"
    assert w.op(o["operation_id"])["state"] == "declined"


@pytest.mark.parametrize("event_name", ["accepted", "failed", "rejected"])
def test_legacy_writer_excludes_v1_operations(db, monkeypatch, event_name):
    w = World(db)
    op = w.dispatched()

    def unexpected_transition(*args, **kwargs):
        pytest.fail("legacy writer selected a V1 operation")

    monkeypatch.setattr(ops, "apply_node_event", unexpected_transition)
    ack = {"command_id": op["command_id"], "node_generation": w.gen}
    status = "started" if event_name == "accepted" else event_name
    assert not AckHandler(db)._handle_ota_event(NODE, status, ack)
    assert w.op(op["operation_id"])["state"] == "dispatched"
    assert count(db, "ota_event_receipts") == 0


def test_ack_handler_routes_every_v1_status_to_admission(db):
    w = World(db)
    o = w.dispatched()
    acks = AckHandler(db, None, None, ota_admission=w.svc)

    class Msg:
        topic, payload = f"nodegarden/{NODE}/status", w.request(o)
    acks.handle_message(None, None, Msg)
    assert count(db, "ota_admissions") == 1
    assert w.op(o["operation_id"])["state"] == "dispatched"  # never the H3-B event path


# ── §5.5.2 baselines and §5.6.3 re-anchor ───────────────────────────────────

def test_automatic_baseline_once_per_context(db):
    w = World(db, state="absent")
    r = w.refresh()
    assert len(r.publish) == 2
    b = protocol.parse("grant", r.publish[1][1]).message
    assert b["msg"] == "baseline" and b["kind"] == "automatic" and b["expect_journal"] == "absent"
    assert b["op_seq_floor"] == 0 and b["expect_app_sha256"] == RUN_SHA
    r2 = w.refresh()  # same grant_rev and evidence: the same bytes
    assert r2.publish[1][1] == r.publish[1][1] and count(db, "ota_baselines") == 1


def test_no_automatic_baseline_without_identity_or_in_idle(db):
    w = World(db, state="absent", identity=False)
    assert len(w.refresh().publish) == 1 and count(db, "ota_baselines") == 0
    w2db = db
    w.state, w.identity = "idle", True
    assert len(w.refresh().publish) == 1 and count(w2db, "ota_baselines") == 0


def test_operator_baseline(db):
    w = World(db, state="corrupt")
    w.refresh()
    assert count(db, "ota_baselines") == 0  # never automatic for corrupt
    data = w.sessions.operator_baseline(NODE, "alice")
    b = protocol.parse("grant", data).message
    assert b["kind"] == "operator" and w.one("SELECT operator FROM ota_baselines")[0] == "alice"
    w.state = "absent"
    w.refresh()  # an automatic state: the Hub decides automatically
    automatic = w.one("SELECT response_json FROM ota_baselines WHERE kind = 'automatic'")[0]
    # One decision per context (§4.5.3): an operator request answers it, adds none.
    assert w.sessions.operator_baseline(NODE, "alice").decode() == automatic
    assert count(db, "ota_baselines") == 2
    w.identity = False
    w.refresh()  # a new context that is not eligible for an operator baseline
    with pytest.raises(S.OtaActionRefused):
        w.sessions.operator_baseline(NODE, "alice")


def test_operator_cli_decision_reaches_the_next_hello(db, tmp_path, capsys):
    w = World(db, state="corrupt")
    w.refresh()
    path = str(tmp_path / "ota.db")
    assert S.main(["baseline", "--db", path, "--node", NODE, "--operator", "alice"]) == 0
    r = w.refresh()  # the same context: the stored operator decision is answered
    assert len(r.publish) == 2 and protocol.parse("grant", r.publish[1][1]).message["kind"] == "operator"
    assert S.main(["reanchor", "--db", path, "--node", NODE, "--operator", "alice"]) == 1
    assert "refused: not_fenced" in capsys.readouterr().out


def test_reanchor_opens_a_new_authority_boundary(db):
    w = World(db)
    o = w.op(w.create().operation["operation_id"])
    conn = db.get_connection()
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                 "created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, w.clock.iso()))
    with pytest.raises(S.OtaActionRefused) as exc:
        w.sessions.reanchor(NODE, "alice")
    assert exc.value.code == "not_fenced"
    w.mark = 0
    with db.transaction() as c:
        S.quarantine_all(c)
    rev = w.one("SELECT grant_rev FROM ota_node_authority")[0]
    result = w.sessions.reanchor(NODE, "alice")
    a = w.one("SELECT * FROM ota_node_authority")
    assert a["fence"] is None and a["grant_rev"] == rev + 1
    assert result["generation_number"] == w.ordinal + 1 and result["config_version"] > 1793600000
    assert w.op(o["operation_id"])["state"] in ("cancelled", "abandoned")  # step 4
    assert json.loads(a["grant_body_json"])["generation_ordinal"] == result["generation_number"]
    assert count(db, "ota_reanchors") == 1
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE ota_reanchors SET operator = 'x'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM ota_reanchors")


# ── Acceptance remediation (review of 2026-11-14): the independent
#    counterexamples, made permanent ───────────────────────────────────────

def recovery_hello(w) -> bytes:
    """A live hello that makes the durable registration recovery_pending
    (probe-hub.py CURRENT_AUTHORITY)."""
    m = json.loads(w.hello())
    m["provisioned"] = False
    del m["cfg"]
    return protocol.encode("hello", m)


def test_admission_requires_the_current_durable_authority(db):
    w = World(db)
    o = w.dispatched()                       # created and dispatched under active authority
    w.sessions.on_hello(NODE, recovery_hello(w))
    body = json.loads(w.one("SELECT grant_body_json FROM ota_node_authority")[0])
    assert body["registration"] == "recovery_pending"
    r, answer = w.admit(o)                   # the old request arrives afterwards
    assert answer["decision"] == "refused" and answer["reason"] == "registration_changed", r.outcome
    assert count(db, "ota_admissions") == 0


def test_authority_committed_during_the_artifact_check_is_seen(db, monkeypatch):
    """P2 runs outside the transaction; a change committed meanwhile is read by S3."""
    w = World(db)
    o = w.dispatched()
    real = ops.verify_bound_artifact

    def meanwhile(store, op):
        w.sessions.on_hello(NODE, recovery_hello(w))
        return real(store, op)
    monkeypatch.setattr(ops, "verify_bound_artifact", meanwhile)
    _, answer = w.admit(o)
    assert answer.get("reason") == "registration_changed" and count(db, "ota_admissions") == 0


def test_a_node_reported_fence_refuses_admission(db):
    w = World(db)
    o = w.dispatched()
    w.fence = "conflict"
    w.refresh()
    _, answer = w.admit(o)
    assert answer.get("reason") == "authority_fenced" and count(db, "ota_admissions") == 0


def test_a_committed_decision_is_replayed_lookup_first(db):
    """S2 precedes S3: the exact retry of a decided request gets the stored
    bytes even after the authority changed; nothing new is decided."""
    w = World(db)
    o = w.dispatched()
    first, answer = w.admit(o)
    assert answer["decision"] == "authorized"
    w.sessions.on_hello(NODE, recovery_hello(w))
    again, _ = w.admit(o)
    assert again.outcome == "stored" and again.publish == first.publish
    assert count(db, "ota_admissions") == 1


@pytest.mark.parametrize("over,disposition,h3b", [
    ({"op_seq": 999}, "rejected_protocol", None),
    ({"boot_id": "7" * 32}, "retained", "admission_unknown"),
    ({"admission_nonce": "6" * 32}, "retained", "admission_unknown"),
    ({"admission_id": "adm_" + "8" * 32}, "retained", "admission_unknown"),
])
def test_accepted_must_match_its_admission(db, over, disposition, h3b):
    """probe-hub.py ACCEPTED_BINDING: neither applied nor projected."""
    w = World(db)
    o, adm = admitted(w)
    rc = receipt1(w.svc.on_status(NODE, event(o, "accepted", adm, **over)))
    row = w.one("SELECT * FROM ota_event_receipts")
    assert rc["disposition"] == disposition and rc["final"] is True
    assert row["applied"] == 0 and row["h3b_disposition"] == h3b
    assert w.op(o["operation_id"])["state"] == "dispatched"


@pytest.mark.parametrize("over", [
    {"op_seq": 999},
    {"admission_id": "adm_" + "8" * 32},
    {"op_seq": 999, "admission_id": "adm_" + "8" * 32},
])
def test_a_failure_must_name_its_operation_and_admission(db, over):
    """probe-hub.py FAILED_BINDING."""
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    rc = receipt1(w.svc.on_status(NODE, event(o, "failed", adm, **over)))
    assert rc["disposition"] == "rejected_protocol"
    assert w.op(o["operation_id"])["state"] == "downloading"


def test_recovery_failures_from_a_later_boot_apply(db):
    """No blanket same-boot rule: R-A1 / R-A2 name the boot that determined
    the failure (§4.5.7)."""
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    rc = receipt1(w.svc.on_status(NODE, event(o, "failed", adm, boot_id=BOOT2, reason="interrupted")))
    assert rc["disposition"] == "applied" and w.op(o["operation_id"])["state"] == "failed"


def test_admission_phase_failure_from_a_later_boot_applies(db):
    w = World(db)
    o, adm = admitted(w)
    rc = receipt1(w.svc.on_status(NODE, event(o, "failed", boot_id=BOOT2, reason="admission_interrupted")))
    assert rc["disposition"] == "applied" and w.op(o["operation_id"])["state"] == "failed"


def test_execution_chain_installed_then_confirmed(db):
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    ri = receipt1(w.svc.on_status(NODE, xevent(o, adm, "installed")))
    op = w.op(o["operation_id"])
    assert ri["disposition"] == "applied" and op["state"] == "installed" and op["installed_boot_id"] == BOOT
    rc = receipt1(w.svc.on_status(NODE, xevent(o, adm, "confirmed")))
    assert rc["disposition"] == "applied" and w.op(o["operation_id"])["state"] == "verifying"
    assert receipts(w.svc.on_status(NODE, xevent(o, adm, "confirmed"))) == [rc]   # L1 replay
    cc = receipt1(w.svc.on_status(NODE, xevent(o, adm, "rolled_back")))      # same key, other digest
    assert cc["disposition"] == "conflict" and w.op(o["operation_id"])["state"] == "verifying"


def test_execution_events_out_of_order_3_2_1(db):
    """§10.1.4: staged until the chain is final, then applied in order."""
    w = World(db)
    o, adm = admitted(w)
    r3 = receipt1(w.svc.on_status(NODE, xevent(o, adm, "confirmed")))
    assert r3["final"] is False and r3["need"] == [1, 2]
    r2 = receipt1(w.svc.on_status(NODE, xevent(o, adm, "installed")))
    assert r2["final"] is False and r2["need"] == [1]
    out = receipts(w.svc.on_status(NODE, event(o, "accepted", adm)))
    assert [(x["event_seq"], x["disposition"], x["final"]) for x in out] == [
        (1, "applied", True), (2, "applied", True), (3, "applied", True)]
    assert w.op(o["operation_id"])["state"] == "verifying"


@pytest.mark.parametrize("over", [
    {"boot_id": BOOT2},                         # not the admitting boot
    {"slot": "ota_0"},                          # not the admitted destination
    {"admission_id": "adm_" + "8" * 32},        # another admission
    {"op_seq": 999},                            # another operation sequence
])
def test_installed_binding_is_l3(db, over):
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    rc = receipt1(w.svc.on_status(NODE, xevent(o, adm, "installed", **over)))
    assert rc["disposition"] == "rejected_protocol"
    assert w.op(o["operation_id"])["state"] == "downloading"


def test_a_missing_required_field_is_rejected_protocol_m1(db):
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    m = xmsg(o, adm, "installed")
    del m["image_len"]
    raw = json.dumps(m, sort_keys=True, separators=(",", ":")).encode()
    rc = receipt1(w.svc.on_status(NODE, raw))
    assert rc["disposition"] == "rejected_protocol" and w.op(o["operation_id"])["state"] == "downloading"


@pytest.mark.parametrize("field,value", [
    ("app_sha256", "0" * 63 + "1"), ("image_len", ART.size + 16), ("fw_version", "0.2.1"),
    ("fw_build_hash", "5be1c7d")])
def test_installed_identity_mismatch_is_unknown_m3(db, field, value):
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    rc = receipt1(w.svc.on_status(NODE, xevent(o, adm, "installed", **{field: value})))
    op = w.op(o["operation_id"])
    assert rc["disposition"] == "applied" and op["state"] == "unknown"
    assert op["unknown_reason"] == "installed_identity_mismatch" and op["installed_at"] is None


@pytest.mark.parametrize("field,value", [("app_sha256", "0" * 63 + "1"), ("image_len", ART.size + 16)])
def test_confirmed_hash_or_length_mismatch_is_unknown_m2(db, field, value):
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    w.svc.on_status(NODE, xevent(o, adm, "installed"))
    rc = receipt1(w.svc.on_status(NODE, xevent(o, adm, "confirmed", **{field: value})))
    op = w.op(o["operation_id"])
    assert rc["disposition"] == "applied" and op["state"] == "unknown"
    assert op["unknown_reason"] == "confirmed_identity_mismatch"


def test_rollback_to_the_source_identity_m2(db):
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    w.svc.on_status(NODE, xevent(o, adm, "installed"))
    rc = receipt1(w.svc.on_status(NODE, xevent(o, adm, "rolled_back")))
    assert rc["disposition"] == "applied" and w.op(o["operation_id"])["state"] == "rolled_back"


def test_rollback_identity_mismatch_is_unknown(db):
    w = World(db)
    o, adm = admitted(w)
    w.svc.on_status(NODE, event(o, "accepted", adm))
    w.svc.on_status(NODE, xevent(o, adm, "installed"))
    rc = receipt1(w.svc.on_status(NODE, xevent(o, adm, "rolled_back", **TARGET)))
    op = w.op(o["operation_id"])
    assert rc["disposition"] == "applied" and op["state"] == "unknown"
    assert op["unknown_reason"] == "rollback_identity_mismatch"


def test_execution_orphan_is_bounded(db):
    w = World(db)
    o, adm = admitted(w)
    fake = dict(o)
    fake["command_id"] = "cmd_" + "7" * 16
    rc = receipt1(w.svc.on_status(NODE, xevent(fake, adm, "installed")))
    assert rc["disposition"] == "orphan" and rc["final"] is True


# ── Migration 020: genuinely append-only ────────────────────────────────────

def reanchored(db):
    w = World(db)
    conn = db.get_connection()
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                 "created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, w.clock.iso()))
    with db.transaction() as c:
        S.quarantine_all(c)
    w.sessions.reanchor(NODE, "alice")
    return w, conn, dict(conn.execute("SELECT * FROM ota_reanchors").fetchone())


def _generation(conn, row: dict, number: int) -> str:
    """A further lifecycle generation of the node (so an audit row can be
    valid in every respect except the one under test)."""
    gid = "gen_" + format(number, "032x")
    conn.execute("INSERT INTO node_lifecycle_history (generation_id, node_id, generation_number, "
                 "discovered_at, created_at, continuity) SELECT ?, node_id, ?, discovered_at, "
                 "created_at, 'reinstall' FROM node_lifecycle_history WHERE generation_id = ?",
                 (gid, number, row["new_generation"]))
    return gid


def _insert(conn, verb: str, row: dict):
    cols = ", ".join(row)
    conn.execute(f"{verb} INTO ota_reanchors ({cols}) VALUES ({', '.join('?' for _ in row)})",
                 tuple(row.values()))


def test_reanchor_audit_cannot_be_replaced_or_duplicated(db):
    w, conn, row = reanchored(db)
    assert conn.execute("PRAGMA recursive_triggers").fetchone()[0] == 0   # the application's setting
    replaced = dict(row, operator="replacement")
    for verb in ("INSERT OR REPLACE", "REPLACE", "INSERT OR IGNORE", "INSERT"):
        with pytest.raises(sqlite3.DatabaseError):
            _insert(conn, verb, replaced)
    boundary = dict(row)
    boundary.pop("reanchor_id")
    for verb in ("INSERT OR REPLACE", "INSERT"):
        with pytest.raises(sqlite3.DatabaseError):
            _insert(conn, verb, boundary)                                  # the same authority boundary
        with pytest.raises(sqlite3.DatabaseError):
            _insert(conn, verb, dict(boundary, new_generation="gen_" + "c" * 32))  # same (node, number)
    # The same reanchor_id with an otherwise valid, non-colliding row: only
    # the id collides, and REPLACE would delete the original.
    spare = _generation(conn, row, row["generation_number"] + 5)
    same_id = dict(row, new_generation=spare, generation_number=row["generation_number"] + 5,
                   operator="replacement")
    for verb in ("INSERT OR REPLACE", "REPLACE"):
        with pytest.raises(sqlite3.DatabaseError):
            _insert(conn, verb, same_id)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE ota_reanchors SET operator = 'x'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM ota_reanchors")
    assert [dict(r) for r in conn.execute("SELECT * FROM ota_reanchors")] == [row]


def test_reanchor_audit_binds_node_generation_and_session(db):
    w, conn, row = reanchored(db)
    other = add_node(db, "aabbcc")
    fresh = dict(row)
    fresh.pop("reanchor_id")
    spare = _generation(conn, row, row["generation_number"] + 5)
    valid = dict(fresh, new_generation=spare, generation_number=row["generation_number"] + 5)
    cases = [
        dict(valid, generation_number=row["generation_number"] + 6),   # the generation has another number
        dict(valid, previous_generation=other),                        # another node's generation
        dict(valid, new_generation=row["previous_generation"],         # new = previous
             generation_number=row["generation_number"] + 7),
    ]
    for bad in cases:
        with pytest.raises(sqlite3.DatabaseError):
            _insert(conn, "INSERT", bad)
    assert count(db, "ota_reanchors") == 1
    _insert(conn, "INSERT", valid)   # control: a consistent row is accepted, so the refusals were the binding's
    assert count(db, "ota_reanchors") == 2


def test_a_failed_audit_insert_rolls_the_reanchor_back(db):
    w = World(db)
    conn = db.get_connection()
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, origin, "
                 "created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, w.clock.iso()))
    with db.transaction() as c:
        S.quarantine_all(c)
    before = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")]
              for t in ("nodes", "node_lifecycle_history", "ota_node_authority", "node_config_revisions",
                        "node_commands", "ota_reanchors")}
    conn.execute("CREATE TEMP TRIGGER audit_fail BEFORE INSERT ON main.ota_reanchors "
                 "BEGIN SELECT RAISE(ABORT, 'fault'); END")
    with pytest.raises(sqlite3.DatabaseError):
        w.sessions.reanchor(NODE, "alice")
    conn.execute("DROP TRIGGER audit_fail")
    after = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in before}
    assert after == before


def test_migration_020_upgrades_a_populated_019_database(tmp_path, monkeypatch):
    from nodegarden.init import migrate
    from ota_operation_fixtures import drive
    discover = migrate._discover_migrations
    monkeypatch.setattr(migrate, "_discover_migrations", lambda: [(v, p) for v, p in discover() if v <= 19])
    db = database(tmp_path)
    w = World(db)
    admitted(w)
    for i, state in enumerate(["queued", "dispatched", "unknown", "installed", "verifying", "succeeded",
                               "rolled_back", "failed", "cancelled", "abandoned"]):
        add_node(db, f"n{i}")
        drive(db, state, f"n{i}")
    conn = db.get_connection()
    assert conn.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 19
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                         "AND name NOT LIKE 'sqlite_%' AND name <> 'schema_version'")]
    snapshot = lambda: {t: sorted(map(tuple, conn.execute(f"SELECT * FROM {t}")), key=repr)  # noqa: E731
                        for t in tables}
    before = snapshot()
    monkeypatch.setattr(migrate, "_discover_migrations", discover)
    migrate.run_migrations(str(tmp_path / "ota.db"))
    assert snapshot() == before
    assert conn.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 27
    assert list(conn.execute("PRAGMA foreign_key_check")) == []
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert count(db, "ota_reanchors") == 0
