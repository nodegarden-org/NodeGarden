"""OTA H3-B2: delivery, ack routing, startup recovery and health evidence.

Every node message in this file is synthetic. No firmware implements the
planned F1 OTA protocol (accepted/installed/confirmed events, boot_id,
uptime_s); these tests qualify the hub's handling of it against the real
delivery engine, ack handler, startup reconciliation and ingestion — not
hardware, and not a real MQTT broker.

The OTA gate is opened per test, explicitly: the delivery module's view of
FIRMWARE_SUPPORTED_COMMANDS is patched and the engine is given OPEN_GATE.
The production-gate tests at the end run without either.
"""

from __future__ import annotations

import builtins
import dataclasses
import errno
import json
import os
import pathlib
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from nodegarden import startup
from nodegarden.commands import ack_handler, delivery
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.commands.service import create_command, iso, utc_now
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion import processor
from nodegarden.ingestion.processor import IngestionProcessor
from nodegarden.ota import firmware_store as fwstore
from nodegarden.ota import operations as ops
from nodegarden.ota import protocol as v1_protocol
from nodegarden.ota.firmware_store import (
    FirmwareArtifactUnreadable,
    FirmwareIdentityContested,
    FirmwareStore,
    FirmwareStoreUnverified,
)
from nodegarden.ota.operations import ArtifactBinding
from nodegarden.startup import run_startup_reconciliation
from ota_operation_fixtures import (
    BOOT_NEW,
    BOOT_OLD,
    OPEN_GATE,
    TARGET_BUILD,
    TARGET_VERSION,
    add_node,
    database,
    generation,
    op,
    transport,
)

BASE = "http://hub.test:8000"


def _firmware(seed: int, size: int = 4096) -> bytes:
    body = bytes(((i * 7 + seed * 131) % 251) + 1 for i in range(size - 1))
    return b"\xe9" + body


FW_A = _firmware(1)
FW_B = _firmware(2, 5000)


class Crash(BaseException):
    """The hub process dies at exactly this point (not an Exception: no
    handler in the delivery engine may swallow it)."""


class MQTT:
    is_connected = True

    def __init__(self):
        self.messages = []
        self.before = None      # runs before the message counts as published
        self.after = None       # runs after it has been handed to the broker

    def publish(self, topic, payload, qos=1):
        body = json.loads(payload)
        if self.before:
            self.before(topic, body)
        self.messages.append((topic, body, qos))
        if self.after:
            self.after(topic, body)


class Clock:
    def __init__(self, start: datetime):
        self.t = start

    def now(self) -> datetime:
        return self.t

    def iso(self) -> str:
        return iso(self.t)

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch):
    c = Clock(utc_now().replace(microsecond=0))
    monkeypatch.setattr(delivery, "utc_now", c.now)
    monkeypatch.setattr(delivery, "_now", c.iso)
    monkeypatch.setattr(ack_handler, "_now", c.iso)
    monkeypatch.setattr(startup, "_now_iso", c.iso)

    class _ClockDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return c.t

    monkeypatch.setattr(processor, "datetime", _ClockDatetime)
    return c


def _engine(e, **kwargs):
    kwargs.setdefault("hub_started_at", e.clock.now() - timedelta(hours=1))
    kwargs.setdefault("ota_gate", OPEN_GATE)
    return DeliveryEngine(e.db, e.mqtt, firmware_store=e.store,
                          hub_base_url=BASE, **kwargs)


@pytest.fixture
def env(tmp_path, monkeypatch, clock):
    monkeypatch.setattr(delivery, "FIRMWARE_SUPPORTED_COMMANDS",
                        delivery.FIRMWARE_SUPPORTED_COMMANDS | {"ota"})
    db = database(tmp_path)
    store = FirmwareStore(str(tmp_path / "fw"))
    sha_a = store.store(FW_A, TARGET_VERSION, TARGET_BUILD)["sha256"]
    add_node(db)
    e = SimpleNamespace(db=db, store=store, sha_a=sha_a, clock=clock,
                        tmp=tmp_path, mqtt=MQTT())
    e.engine = _engine(e)
    e.oid = ops.create_operation(
        db, node_id="n1", artifact=ops.bind_artifact(store, sha_a),
        gate=OPEN_GATE, now=clock.iso()).operation["operation_id"]
    return e


def tick(e, seconds: float = 0) -> None:
    e.clock.advance(seconds)
    e.engine._deliver_pending()


def ota_sent(e):
    return [m for m in e.mqtt.messages if m[1].get("cmd") == "ota"]


def state(e) -> str:
    return op(e.db, e.oid)["state"]


def node_says(e, status: str, *, generation_id=None, omit_generation=False,
              **fields) -> None:
    row = op(e.db, e.oid)
    body = {"cmd": "ota", "status": status, "command_id": row["command_id"],
            **fields}
    if not omit_generation:
        body["node_generation"] = generation_id or row["node_generation"]
    AckHandler(e.db)._process("nodegarden/n1/status",
                              json.dumps(body).encode())


def confirmed(**overrides):
    body = {"boot_id": BOOT_NEW, "fw_version": TARGET_VERSION,
            "fw_build_hash": TARGET_BUILD, "img_state": "valid"}
    body.update(overrides)
    return body


def telemetry(e, *, uptime: int, boot=BOOT_NEW, version=TARGET_VERSION,
              build=TARGET_BUILD, generation_id=None) -> None:
    """A runtime status message as F1 firmware is planned to send it."""
    AckHandler(e.db)._process("nodegarden/n1/status", json.dumps({
        "fw_version": version, "fw_build_hash": build, "boot_id": boot,
        "uptime_s": uptime,
        "node_generation": generation_id or generation(e.db)}).encode())


def to_phase(e, phase: str) -> None:
    """Drive the operation along the real delivery and ack paths."""
    if phase == "queued":
        return
    tick(e)
    if phase == "dispatched":
        return
    node_says(e, "accepted")
    if phase == "downloading":
        return
    if phase == "unknown":
        tick(e, 15 * 60 + 1)
        assert state(e) == "unknown"
        return
    tick(e, 30)
    node_says(e, "installed", boot_id=BOOT_OLD)
    if phase == "installed":
        return
    tick(e, 30)
    node_says(e, "confirmed", **confirmed())
    assert phase == "verifying"


def restart(e, downtime: float) -> None:
    """The hub process ends, stays down, and starts again on the same DB."""
    e.clock.advance(downtime)
    e.db = SQLiteManager(e.db._db_path)
    run_startup_reconciliation(e.db, str(e.tmp / "snap"), str(e.tmp / "tl"))
    e.mqtt = MQTT()
    e.engine = _engine(e, hub_started_at=e.clock.now())


# ── B2.1 Immutable delivery ────────────────────────────────────

class BoundOnlyStore:
    """A store that fails the test if OTA delivery looks at 'current'."""

    def __init__(self, real):
        self._real = real

    def open_artifact_strict(self, sha256):
        return self._real.open_artifact_strict(sha256)

    def __getattr__(self, name):
        raise AssertionError(f"OTA delivery used store.{name}")


def test_delivery_references_the_bound_artifact_after_a_new_upload(env):
    sha_b = env.store.store(FW_B, "0.3.0", "def5678")["sha256"]
    assert env.store.get_manifest()["sha256"] == sha_b      # B is current
    env.engine._firmware_store = BoundOnlyStore(env.store)
    tick(env)
    [(topic, payload, qos)] = ota_sent(env)
    row = op(env.db, env.oid)
    assert (topic, qos) == ("nodegarden/n1/cmd", 1)
    assert payload == {
        "cmd": "ota", "artifact_sha256": env.sha_a, "size": len(FW_A),
        "url": f"{BASE}/api/ota/artifacts/{env.sha_a}.bin",
        "target_version": TARGET_VERSION, "target_build_hash": TARGET_BUILD,
        "firmware_target": "esp32", "command_id": row["command_id"],
        "node_generation": row["node_generation"],
    }
    assert "firmware.bin" not in json.dumps(payload)
    assert sha_b not in json.dumps(payload)
    # A redelivery after an ack timeout is the same command, still A.
    env.store.store(_firmware(3), "0.4.0", "aaa1111")
    tick(env, 31)       # ack timeout -> pending, backoff 5 s
    tick(env, 6)
    first, second = ota_sent(env)
    assert first[1] == second[1]
    assert op(env.db, env.oid)["dispatch_attempts"] == 2


def test_the_dispatch_intent_is_committed_before_the_publish(env):
    seen = {}

    def look(topic, body):
        other = SQLiteManager(env.db._db_path).get_connection()
        row = other.execute("SELECT * FROM ota_operations").fetchone()
        cmd = other.execute("SELECT * FROM node_commands").fetchone()
        seen.update(state=row["state"], attempted=row["dispatch_attempted_at"],
                    transport=cmd["delivery_status"])

    env.mqtt.before = look
    tick(env)
    assert seen == {"state": "dispatched", "attempted": env.clock.iso(),
                    "transport": "pending"}
    assert transport(env.db, env.oid)["delivery_status"] == "sent"


def _crash(*_):
    raise Crash()


def test_a_crash_after_intent_before_publish_is_never_safely_expired(env):
    env.mqtt.before = _crash
    with pytest.raises(Crash):
        tick(env)
    assert ota_sent(env) == []
    row, cmd = op(env.db, env.oid), transport(env.db, env.oid)
    assert row["state"] == "dispatched" and row["dispatch_attempts"] == 1
    assert (cmd["delivery_status"], cmd["last_sent_at"],
            cmd["delivery_attempts"]) == ("pending", None, 0)

    # Down past the dispatch TTL; after the restart grace silence is unknown.
    restart(env, 25 * 3600)
    tick(env, 60)
    assert state(env) == "dispatched"           # within grace
    tick(env, 5 * 60)
    row = op(env.db, env.oid)
    assert (row["state"], row["unknown_reason"]) == (
        "unknown", "transport_expired_after_dispatch")
    assert ota_sent(env) == []                  # an expired row is never sent


def test_dispatched_never_claims_that_the_command_was_sent(env):
    """Codex D7: 'dispatched' is a recorded attempt, not a delivery."""
    env.mqtt.before = _crash
    with pytest.raises(Crash):
        tick(env)
    assert ota_sent(env) == []                  # nothing reached the broker
    summary = ops.summarize_operation(env.db.get_connection(), env.oid)
    assert summary["state"] == "dispatched"
    assert "may or may not have reached the node" in summary["explanation"]
    for _class, _outcome, words in ops.STATE_SEMANTICS.values():
        assert "handed to mqtt" not in words.lower()
        assert "at least once" not in words.lower()


def test_a_crash_after_intent_is_redelivered_under_the_same_command(env):
    command_id = op(env.db, env.oid)["command_id"]
    env.mqtt.before = _crash
    with pytest.raises(Crash):
        tick(env)
    restart(env, 60)
    tick(env)
    [(_, payload, _)] = ota_sent(env)
    assert payload["command_id"] == command_id
    assert op(env.db, env.oid)["dispatch_attempts"] == 2


def test_a_crash_after_publish_before_the_transport_update(env):
    env.mqtt.after = _crash
    with pytest.raises(Crash):
        tick(env)
    [(_, first, _)] = ota_sent(env)             # the broker has it
    assert transport(env.db, env.oid)["delivery_status"] == "pending"
    restart(env, 60)
    tick(env)
    [(_, second, _)] = ota_sent(env)            # duplicate publish
    assert second == first
    node_says(env, "accepted")
    node_says(env, "accepted")                  # QoS 1 duplicate answer
    row = op(env.db, env.oid)
    assert row["state"] == "downloading"
    events = ops.operation_events(env.db.get_connection(), env.oid)
    assert [e["disposition"] for e in events if e["event"] == "accepted"] == [
        "applied", "duplicate"]
    cmd = transport(env.db, env.oid)
    assert (cmd["delivery_status"], cmd["ack_status"]) == ("completed",
                                                           "started")


def test_a_crash_after_the_transport_update_redelivers_after_restart(env):
    tick(env)
    command_id = op(env.db, env.oid)["command_id"]
    assert transport(env.db, env.oid)["delivery_status"] == "sent"
    restart(env, 60)
    assert transport(env.db, env.oid)["delivery_status"] == "pending"
    tick(env)
    [(_, payload, _)] = ota_sent(env)
    assert payload["command_id"] == command_id
    assert state(env) == "dispatched"


# ── B3.4 Notifications through the live paths ──────────────────

class RecordingWS:
    def __init__(self):
        self.calls = []

    def broadcast_sync(self, channel, event_name, payload):
        self.calls.append((channel, event_name, payload))


def test_live_paths_announce_each_transition_once(env):
    from nodegarden.ota.notifications import OtaEventPublisher
    ws = RecordingWS()
    publisher = OtaEventPublisher(env.db, ws)
    env.engine = _engine(env, ota_events=publisher)

    def says(status, **fields):
        row = op(env.db, env.oid)
        AckHandler(env.db, ota_events=publisher)._process(
            "nodegarden/n1/status", json.dumps({
                "cmd": "ota", "status": status,
                "command_id": row["command_id"],
                "node_generation": row["node_generation"],
                **fields}).encode())

    # The operation was created before this publisher existed: like a
    # restarted hub, it announces only what happens from now on.
    tick(env)                                   # dispatched
    says("accepted")
    says("accepted")                            # duplicate: silent
    tick(env, 15 * 60 + 1)                      # deadline -> unknown
    says("accepted")                            # late: silent
    tick(env, 2)
    seen = [(p["from_state"], p["state"]) for c, e, p in ws.calls
            if e == "ota_operation_changed" and c == "commands:n1"]
    assert seen == [("queued", "dispatched"), ("dispatched", "downloading"),
                    ("downloading", "unknown")]
    assert len([c for c, e, p in ws.calls if c == "nodes"
                and e == "ota_operation_changed"]) == len(seen)
    # A restarted hub does not announce any of it again.
    later = RecordingWS()
    restarted = OtaEventPublisher(env.db, later)
    env.engine = _engine(env, ota_events=restarted)
    tick(env, 2)
    assert later.calls == []


# ── B3.5 A lifecycle change between intent and publish ─────────

def _inject_after_intent(e, monkeypatch, action):
    """Run ``action`` in the window after the intent commits, before the
    publish — the moment a concurrent removal or reinstall could land."""
    original = ops.mark_dispatch_attempt

    def intent_then_lifecycle(*args, **kwargs):
        allowed = original(*args, **kwargs)
        action()
        return allowed

    monkeypatch.setattr(ops, "mark_dispatch_attempt", intent_then_lifecycle)


def _remove(e):
    from nodegarden.api.nodes import delete_node
    delete_node("n1", SimpleNamespace(app=SimpleNamespace(
        state=SimpleNamespace())), e.db)


def _reinstall(e):
    e.db.get_connection().execute(
        "UPDATE nodes SET registration_generation = 'gen_reinstalled' "
        "WHERE node_id = 'n1'")


@pytest.mark.parametrize("change, closed", [
    (_remove, "abandoned"), (_reinstall, "abandoned")])
def test_a_lifecycle_change_after_intent_is_not_published(
        env, monkeypatch, change, closed):
    _inject_after_intent(env, monkeypatch, lambda: change(env))
    tick(env)
    assert ota_sent(env) == []
    row = op(env.db, env.oid)
    assert row["state"] == closed
    assert row["dispatch_attempted_at"] is not None   # never "cancelled"
    cmd = transport(env.db, env.oid)
    assert cmd["delivery_status"] in ("failed", "superseded")
    assert cmd["last_sent_at"] is None


def test_without_the_final_check_the_stale_command_would_be_sent(
        env, monkeypatch):
    """Negative control: the read-only check is what stops it."""
    _inject_after_intent(env, monkeypatch, lambda: _remove(env))
    monkeypatch.setattr(ops, "still_dispatchable", lambda conn, oid, **_: True)
    tick(env)
    assert len(ota_sent(env)) == 1          # reached the broker regardless
    assert op(env.db, env.oid)["state"] == "abandoned"


def test_the_final_check_holds_no_transaction_across_the_publish(env):
    seen = {}

    def look(topic, body):
        seen["in_transaction"] = env.db.get_connection().in_transaction

    env.mqtt.before = look
    tick(env)
    assert seen == {"in_transaction": False}
    assert len(ota_sent(env)) == 1


# ── The dispatch TTL runs out between selection and publish ────

class SlowStore:
    """Verification takes long enough for the dispatch TTL to run out."""

    def __init__(self, e, seconds):
        self._e, self._seconds = e, seconds

    def open_artifact_strict(self, sha256):
        self._e.clock.advance(self._seconds)
        return self._e.store.open_artifact_strict(sha256)


def test_a_ttl_that_runs_out_during_verification_is_never_published(env):
    """Codex D2: selected while valid, expired by the time it is verified."""
    env.engine._firmware_store = SlowStore(env, 5)
    tick(env, 24 * 3600 - 1)        # selected one second before the TTL ends
    assert ota_sent(env) == []
    row, cmd = op(env.db, env.oid), transport(env.db, env.oid)
    assert (row["state"], row["dispatch_attempted_at"]) == ("queued", None)
    assert (cmd["last_sent_at"], cmd["delivery_attempts"]) == (None, 0)
    env.engine._firmware_store = env.store
    tick(env, 2)
    assert ota_sent(env) == []
    row = op(env.db, env.oid)
    # No intent and no send: the honest outcome is the certain one.
    assert (row["state"], row["outcome_source"]) == ("expired", "transport")


def test_a_ttl_that_runs_out_after_the_intent_is_never_published(
        env, monkeypatch):
    """The final check sees the expiry; the recorded intent keeps the
    outcome honest — 'unknown', never 'expired'."""
    _inject_after_intent(env, monkeypatch, lambda: env.clock.advance(5))
    tick(env, 24 * 3600 - 1)
    assert ota_sent(env) == []
    row = op(env.db, env.oid)
    assert (row["state"], row["dispatch_attempts"]) == ("dispatched", 1)
    tick(env, 2)
    row = op(env.db, env.oid)
    assert (row["state"], row["unknown_reason"]) == (
        "unknown", "transport_expired_after_dispatch")
    assert ota_sent(env) == []


# ── B2.2 OTA events through the real ack handler ───────────────

def test_a_late_acceptance_after_an_ack_timeout_is_applied(env):
    tick(env)
    tick(env, 31)
    cmd = transport(env.db, env.oid)
    assert (cmd["delivery_status"], cmd["failure_reason"]) == (
        "pending", "ack_timeout")
    node_says(env, "accepted")
    assert state(env) == "downloading"
    cmd = transport(env.db, env.oid)
    assert (cmd["delivery_status"], cmd["ack_status"]) == ("completed",
                                                           "started")
    # Transport acknowledged: no redelivery while the install runs.
    for _ in range(5):
        tick(env, 120)
    assert len(ota_sent(env)) == 1
    assert state(env) == "downloading"
    tick(env, 6 * 60)                           # past the 15 min deadline
    assert state(env) == "unknown"
    assert len(ota_sent(env)) == 1


def test_started_or_accepted_alone_never_succeeds(env):
    tick(env)
    node_says(env, "started")                   # contract spelling
    assert state(env) == "downloading"
    for _ in range(4):
        tick(env, 600)
    row = op(env.db, env.oid)
    assert (row["state"], row["unknown_reason"]) == (
        "unknown", "download_install_deadline")
    assert transport(env.db, env.oid)["ack_status"] == "started"


def test_the_generic_ack_path_is_never_used_for_ota(env, monkeypatch):
    called = []
    monkeypatch.setattr(AckHandler, "_handle_ack",
                        lambda self, *a: called.append(a) or True)
    tick(env)
    node_says(env, "accepted")
    assert called == [] and state(env) == "downloading"


def test_out_of_order_and_terminal_replays_change_nothing(env):
    to_phase(env, "installed")
    node_says(env, "accepted")                  # older phase
    node_says(env, "rejected", reason="x")      # cannot follow an install
    assert state(env) == "installed"
    node_says(env, "rolled_back", boot_id=BOOT_NEW, reason="boot_failed")
    assert state(env) == "rolled_back"
    before = op(env.db, env.oid)
    for status, fields in (("confirmed", confirmed()),
                           ("installed", {"boot_id": BOOT_OLD}),
                           ("accepted", {})):
        node_says(env, status, **fields)
    after = op(env.db, env.oid)
    assert {k: after[k] for k in after if k not in (
        "events_recorded", "last_event_at", "updated_at")} == {
        k: before[k] for k in before if k not in (
            "events_recorded", "last_event_at", "updated_at")}
    dispositions = [e["disposition"] for e in ops.operation_events(
        env.db.get_connection(), env.oid)][-3:]
    assert dispositions == ["ignored_terminal"] * 3


def test_a_stale_or_missing_generation_is_rejected(env):
    tick(env)
    node_says(env, "accepted", generation_id="gen_other")
    assert state(env) == "dispatched"
    # Even a legacy lenient registration needs the generation for OTA.
    env.db.get_connection().execute(
        "UPDATE nodes SET generation_required = 0 WHERE node_id = 'n1'")
    node_says(env, "accepted", omit_generation=True)
    assert state(env) == "dispatched"
    old = op(env.db, env.oid)["node_generation"]
    env.db.get_connection().execute(
        "UPDATE nodes SET registration_generation = 'gen_next' "
        "WHERE node_id = 'n1'")
    assert state(env) == "abandoned"
    node_says(env, "accepted", generation_id=old)
    assert state(env) == "abandoned"


def test_an_ota_answer_for_an_unknown_command_is_dropped(env):
    AckHandler(env.db)._process("nodegarden/n1/status", json.dumps({
        "cmd": "ota", "status": "accepted", "command_id": "cmd_none",
        "node_generation": generation(env.db)}).encode())
    assert state(env) == "queued"



# ── P2: a v1 node's answer to the H3-B ota (§4.5.12) ───────────
#
# v1 firmware answers an `ota` without `ota_v` with the H3-B event envelope,
# echoing only the two identifiers (firmware/src/ota/legacy_ota.cpp; the
# firmware tests pin the same bytes against the contract example). These
# tests feed exactly those bytes to the Hub's existing event path.

CONTRACT = (pathlib.Path(__file__).resolve().parents[2]
            / "docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md")
_LEGACY_EXAMPLE = re.compile(
    r"<!-- legacy-example: ota/protocol_unsupported -->\n\s*```json\n\s*(\{.*?\})\n",
    re.S)


def protocol_unsupported(command_id: str, generation: str) -> bytes:
    """The firmware's reply, byte for byte (legacy_ota.h)."""
    return ('{"cmd":"ota","command_id":"%s","status":"rejected",'
            '"reason":"protocol_unsupported","node_generation":"%s"}'
            % (command_id, generation)).encode("ascii")


def firmware_would_answer(command_id: str, generation: str) -> bool:
    """The firmware's identifier domains (§4.2.3)."""
    return (re.fullmatch(r"cmd_[0-9a-f]{16}", command_id) is not None
            and command_id[4:] != "0" * 16
            and re.fullmatch(r"gen_[0-9a-f]{32}", generation) is not None
            and generation[4:] != "0" * 32)


def test_the_contract_example_is_the_firmware_reply():
    (body,) = _LEGACY_EXAMPLE.findall(CONTRACT.read_text(encoding="utf-8"))
    data = body.encode("ascii")
    assert data == protocol_unsupported(
        "cmd_5a1b2c3d4e5f6071", "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718")
    assert len(data) == 158
    assert list(json.loads(data)) == [
        "cmd", "command_id", "status", "reason", "node_generation"]
    # Not a v1 message: no ota_v, no op_seq (the v1 codec refuses it).
    assert not v1_protocol.parse("status", data).ok


def test_protocol_unsupported_declines_the_dispatched_legacy_operation(env):
    tick(env)
    assert state(env) == "dispatched"
    ((_, sent, _),) = ota_sent(env)
    assert "ota_v" not in sent and "op_seq" not in sent   # the H3-B shape
    assert firmware_would_answer(sent["command_id"], sent["node_generation"])
    reply = protocol_unsupported(sent["command_id"], sent["node_generation"])
    AckHandler(env.db)._process("nodegarden/n1/status", reply)
    row = op(env.db, env.oid)
    assert (row["state"], row["outcome_reason"], row["outcome_source"]) == (
        "declined", "protocol_unsupported", "node")
    assert all(row[k] is None for k in (
        "accepted_at", "installed_at", "installed_boot_id", "confirmed_at",
        "confirmed_boot_id", "confirmed_fw_version", "confirmed_fw_build_hash"))
    t = transport(env.db, env.oid)
    assert (t["delivery_status"], t["ack_status"], t["ack_reason"]) == (
        "failed", "rejected", "protocol_unsupported")
    (last,) = ops.operation_events(env.db.get_connection(), env.oid)[-1:]
    assert (last["event"], last["disposition"]) == ("rejected", "applied")
    assert json.loads(last["detail_json"]) == {"reason": "protocol_unsupported"}
    # A redelivered reply is recomputed by the node and changes nothing here;
    # the closed transport is never sent again.
    AckHandler(env.db)._process("nodegarden/n1/status", reply)
    tick(env, 3600)
    assert state(env) == "declined" and len(ota_sent(env)) == 1


@pytest.mark.parametrize("change", ["command_id", "generation", "node"])
def test_a_mismatched_protocol_unsupported_correlates_nothing(env, change):
    tick(env)
    ((_, sent, _),) = ota_sent(env)
    command_id, gen, node = sent["command_id"], sent["node_generation"], "n1"
    if change == "command_id":
        command_id = "cmd_" + ("0" if command_id[4] != "0" else "1") + command_id[5:]
    elif change == "generation":
        gen = "gen_" + ("0" if gen[4] != "0" else "1") + gen[5:]
    else:
        add_node(env.db, "n2")
        node = "n2"
    assert firmware_would_answer(command_id, gen)
    before = len(ops.operation_events(env.db.get_connection(), env.oid))
    AckHandler(env.db)._process(f"nodegarden/{node}/status",
                                protocol_unsupported(command_id, gen))
    assert state(env) == "dispatched"
    assert transport(env.db, env.oid)["ack_status"] is None
    assert len(ops.operation_events(env.db.get_connection(), env.oid)) == before


@pytest.mark.parametrize("phase", ["downloading", "installed", "verifying"])
def test_protocol_unsupported_is_never_progress_or_success(env, phase):
    to_phase(env, phase)
    before = op(env.db, env.oid)
    AckHandler(env.db)._process(
        "nodegarden/n1/status",
        protocol_unsupported(before["command_id"], before["node_generation"]))
    after = op(env.db, env.oid)
    assert after["state"] == phase
    assert after["outcome_reason"] == before["outcome_reason"]
    (last,) = ops.operation_events(env.db.get_connection(), env.oid)[-1:]
    assert (last["event"], last["disposition"]) == ("rejected", "out_of_order")


# ── B2.3 Startup and deadlines ─────────────────────────────────

AFTER_RESTART = {
    # phase -> (within grace, after grace)
    "queued": ("dispatched", "dispatched"),
    "dispatched": ("dispatched", "dispatched"),
    "downloading": ("downloading", "unknown"),
    "installed": ("installed", "unknown"),
    "verifying": ("verifying", "unknown"),
    "unknown": ("unknown", "unknown"),
}


@pytest.mark.parametrize("phase", sorted(AFTER_RESTART))
def test_a_hub_restart_in_every_phase(env, phase):
    to_phase(env, phase)
    command_id = op(env.db, env.oid)["command_id"]
    before_restart = len(ota_sent(env))
    restart(env, 2 * 3600)                      # every phase deadline passed
    within, after = AFTER_RESTART[phase]
    tick(env, 60)
    assert state(env) == within, "grace: missed evidence may still arrive"
    if phase in ("queued", "dispatched"):
        [(_, payload, _)] = ota_sent(env)       # (re)delivered, same command
        assert payload["command_id"] == command_id
    else:
        assert ota_sent(env) == []              # no redelivery mid-install
    tick(env, 5 * 60)
    assert state(env) == after
    assert len(ota_sent(env)) == (1 if phase in ("queued", "dispatched")
                                  else 0)
    assert before_restart <= 1


def test_evidence_that_lands_within_the_grace_is_applied(env):
    to_phase(env, "downloading")
    restart(env, 2 * 3600)
    tick(env, 30)
    node_says(env, "installed", boot_id=BOOT_OLD)
    tick(env, 5 * 60)
    assert state(env) == "installed"            # its own deadline, from now


def test_after_a_restart_a_never_sent_operation_expires_at_once(env):
    env.db.get_connection().execute(
        "UPDATE node_runtime_state SET connectivity_status = 'offline', "
        "offline_since = ? WHERE node_id = 'n1'", (env.clock.iso(),))
    tick(env)
    assert ota_sent(env) == [] and state(env) == "queued"
    restart(env, 25 * 3600)                     # startup reconciliation
    row = op(env.db, env.oid)
    assert (row["state"], row["outcome_reason"]) == ("expired",
                                                     "command_expired")


def test_after_a_restart_a_dispatched_operation_becomes_unknown(env):
    tick(env)                                   # sent, never answered
    restart(env, 25 * 3600)
    assert state(env) == "dispatched"           # not expired by startup
    assert transport(env.db, env.oid)["delivery_status"] == "pending"
    tick(env, 60)
    assert state(env) == "dispatched"
    tick(env, 5 * 60)
    assert state(env) == "unknown"
    assert transport(env.db, env.oid)["delivery_status"] == "expired"


@pytest.mark.parametrize("how", ["intent", "legacy_send", "publish_failed"])
def test_expiry_or_unknown_follows_both_kinds_of_send_evidence(env, how):
    if how == "intent":
        env.mqtt.before = _crash
        with pytest.raises(Crash):
            tick(env)
        env.mqtt.before = None
    elif how == "legacy_send":
        env.db.get_connection().execute(
            "UPDATE node_commands SET delivery_status = 'sent', "
            "last_sent_at = ? WHERE command_id = ?",
            (env.clock.iso(), op(env.db, env.oid)["command_id"]))
    else:
        def refuse(*_):
            raise RuntimeError("broker refused")
        env.mqtt.before = refuse
        tick(env)                               # intent + delivery_attempts
        env.mqtt.before = None
        assert transport(env.db, env.oid)["delivery_attempts"] == 1
    env.db.get_connection().execute(
        "UPDATE node_runtime_state SET connectivity_status = 'offline', "
        "offline_since = ? WHERE node_id = 'n1'", (env.clock.iso(),))
    tick(env, 24 * 3600 + 1)
    assert state(env) == "unknown"


def test_a_legacy_send_waits_out_the_grace_after_a_restart(env):
    """Queued, but the transport shows a send: not certain, so the restart
    grace applies to it as to any dispatched operation."""
    env.db.get_connection().execute(
        "UPDATE node_commands SET delivery_status = 'sent', last_sent_at = ? "
        "WHERE command_id = ?",
        (env.clock.iso(), op(env.db, env.oid)["command_id"]))
    restart(env, 25 * 3600)
    assert state(env) == "queued"
    tick(env, 60)
    assert state(env) == "queued"
    tick(env, 5 * 60)
    assert state(env) == "unknown"


def test_a_never_sent_operation_expires_through_the_live_tick(env):
    env.db.get_connection().execute(
        "UPDATE node_runtime_state SET connectivity_status = 'offline', "
        "offline_since = ? WHERE node_id = 'n1'", (env.clock.iso(),))
    tick(env, 24 * 3600 + 1)
    assert state(env) == "expired"


def test_unknown_stays_unresolved_and_blocking(env):
    to_phase(env, "unknown")
    for _ in range(3):
        tick(env, 24 * 3600)
    assert state(env) == "unknown"
    with pytest.raises(ops.OtaOperationConflict) as exc:
        ops.create_operation(env.db, node_id="n1", artifact=ArtifactBinding(
            "c" * 64, 10, "9", "z"), gate=OPEN_GATE, now=env.clock.iso())
    assert exc.value.code == "ota_outcome_unknown"


def test_an_ota_reconcile_failure_never_stops_other_deliveries(env, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("ota table unreadable")

    monkeypatch.setattr(ops, "reconcile_deadlines", broken)
    create_command(env.db.get_connection(), "n1", "camera_capture", payload={})
    tick(env)
    assert [m[1]["cmd"] for m in env.mqtt.messages][0] == "camera_capture"


# ── B2.4 Health evidence ───────────────────────────────────────

def test_the_full_path_succeeds_only_with_two_distinct_observations(env):
    to_phase(env, "verifying")
    tick(env, 30)
    telemetry(env, uptime=30)                   # before the health minimum
    tick(env, 40)
    telemetry(env, uptime=70)                   # 1st qualifying
    assert state(env) == "verifying"
    tick(env, 1)
    telemetry(env, uptime=70)                   # replay: not independent
    tick(env, 1)
    telemetry(env, uptime=70)
    assert op(env.db, env.oid)["health_observations"] == 1
    tick(env, 5)
    telemetry(env, uptime=76)                   # 2nd distinct
    row = op(env.db, env.oid)
    assert (row["state"], row["outcome_source"]) == ("succeeded",
                                                     "hub_verification")
    assert row["health_observations"] == 2


def test_insufficient_health_evidence_ends_unknown_not_succeeded(env):
    to_phase(env, "verifying")
    tick(env, 70)
    telemetry(env, uptime=70)
    for _ in range(3):
        tick(env, 1)
        telemetry(env, uptime=70)               # the same message, replayed
    tick(env, 10 * 60)
    row = op(env.db, env.oid)
    assert (row["state"], row["unknown_reason"]) == (
        "unknown", "health_unconfirmed")


@pytest.mark.parametrize("kwargs", [
    {"boot": "boot-3"}, {"version": "0.1.0"}, {"build": "old1234"}])
def test_contradicting_telemetry_never_succeeds(env, kwargs):
    to_phase(env, "verifying")
    tick(env, 70)
    telemetry(env, uptime=70)
    tick(env, 5)
    telemetry(env, uptime=75, **kwargs)
    assert state(env) == "unknown"
    tick(env, 5)
    telemetry(env, uptime=80)                   # good evidence comes too late
    assert state(env) == "unknown"


def test_telemetry_from_the_pre_install_boot_is_stale_not_evidence(env):
    to_phase(env, "verifying")
    tick(env, 70)
    telemetry(env, uptime=5000, boot=BOOT_OLD, version="0.1.0",
              build="old1234")
    assert state(env) == "verifying"
    assert op(env.db, env.oid)["health_observations"] == 0


@pytest.mark.parametrize("fields", [
    confirmed(boot_id=BOOT_OLD), confirmed(fw_version="0.1.0"),
    confirmed(fw_build_hash="old1234")])
def test_a_contradictory_confirmation_never_succeeds(env, fields):
    to_phase(env, "installed")
    node_says(env, "confirmed", **fields)
    assert state(env) == "unknown"
    tick(env, 70)
    telemetry(env, uptime=70)
    tick(env, 5)
    telemetry(env, uptime=75)
    assert state(env) == "unknown"


def test_telemetry_with_another_generation_never_counts(env):
    to_phase(env, "verifying")
    tick(env, 70)
    telemetry(env, uptime=70, generation_id="gen_other")
    tick(env, 5)
    telemetry(env, uptime=75, generation_id="gen_other")
    assert op(env.db, env.oid)["health_observations"] == 0


class Influx:
    def __init__(self):
        self.lines = []

    def measurement_ref(self, name):
        return f'"db"."rp"."{name}"'

    def write_points(self, line):
        self.lines.append(line)
        return True


def _measurement(e, uptime, **extra):
    body = {"value": 31.5, "unit": "%", "ts": 1792000000,
            "fw_version": TARGET_VERSION, "fw_build_hash": TARGET_BUILD,
            "boot_id": BOOT_NEW, "uptime_s": uptime,
            "node_generation": generation(e.db), **extra}
    IngestionProcessor(e.db, e.influx)._process(
        "nodegarden/n1/soil_1", json.dumps(body).encode())


def test_measurement_telemetry_is_health_evidence_too(env):
    env.influx = Influx()
    to_phase(env, "verifying")
    tick(env, 70)
    _measurement(env, 70)
    _measurement(env, 70)                       # replay
    assert op(env.db, env.oid)["health_observations"] == 1
    tick(env, 30)
    _measurement(env, 100)
    assert state(env) == "succeeded"
    assert len(env.influx.lines) >= 3           # ingestion itself unchanged


def test_telemetry_without_the_f1_fields_never_reaches_ota(env, monkeypatch):
    env.influx = Influx()

    def forbidden(*a, **k):
        raise AssertionError("current-firmware telemetry reached OTA")

    monkeypatch.setattr(ops, "record_health_observation", forbidden)
    body = {"value": 31.5, "unit": "%", "ts": 1792000000,
            "fw_version": "0.1.0", "fw_build_hash": "old1234",
            "node_generation": generation(env.db)}
    IngestionProcessor(env.db, env.influx)._process(
        "nodegarden/n1/soil_1", json.dumps(body).encode())
    AckHandler(env.db)._process("nodegarden/n1/status", json.dumps(
        {"fw_version": "0.1.0", "fw_build_hash": "old1234",
         "node_generation": generation(env.db)}).encode())
    assert len(env.influx.lines) >= 1


# ── B2.5 Coexistence ───────────────────────────────────────────

def _config(e, version=1):
    conn = e.db.get_connection()
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
               payload_json, origin, created_at)
           VALUES ('n1', ?, '{}', 'onboarding', ?)""",
        (version, e.clock.iso()))
    return create_command(conn, "n1", "config", config_version=version)


def test_conflicting_commands_wait_while_ota_is_unresolved(env):
    to_phase(env, "downloading")
    conn = env.db.get_connection()
    config = _config(env)
    calibrate = create_command(conn, "n1", "calibrate", payload={"device": "p"})
    camera = create_command(conn, "n1", "camera_capture", payload={})
    abort = create_command(conn, "n1", "calibrate_abort",
                           payload={"device": "p"})
    env.mqtt.messages.clear()
    tick(env, 2)
    assert sorted(m[1]["cmd"] for m in env.mqtt.messages) == [
        "calibrate_abort", "camera_capture"]
    status = {r["command_id"]: r["delivery_status"] for r in conn.execute(
        "SELECT * FROM node_commands")}
    assert status[config["command_id"]] == "pending"
    assert status[calibrate["command_id"]] == "pending"
    assert status[camera["command_id"]] == "sent"
    assert status[abort["command_id"]] == "sent"
    # Telemetry keeps flowing while the OTA is unresolved.
    telemetry(env, uptime=10, boot=BOOT_OLD, version="0.1.0", build="old1234")
    assert conn.execute("SELECT last_seen_at FROM node_runtime_state "
                        "WHERE node_id='n1'").fetchone()[0] == env.clock.iso()
    # Once the operation is resolved, the held commands go out unchanged.
    node_says(env, "failed", reason="checksum_mismatch")
    env.mqtt.messages.clear()
    tick(env, 2)
    assert sorted(m[1]["cmd"] for m in env.mqtt.messages) == [
        "calibrate", "config"]


def test_unknown_also_holds_conflicting_commands(env):
    to_phase(env, "unknown")
    _config(env)
    env.mqtt.messages.clear()
    tick(env, 2)
    assert env.mqtt.messages == []


def test_the_ota_waits_for_answers_already_owed(env):
    camera = create_command(env.db.get_connection(), "n1", "camera_capture",
                            payload={})
    tick(env)
    assert [m[1]["cmd"] for m in env.mqtt.messages] == ["camera_capture"]
    assert state(env) == "queued"               # no intent recorded either
    AckHandler(env.db)._process("nodegarden/n1/status", json.dumps({
        "cmd": "camera_capture", "status": "captured", "capture_id": "c1",
        "command_id": camera["command_id"],
        "node_generation": generation(env.db)}).encode())
    tick(env, 2)
    assert len(ota_sent(env)) == 1 and state(env) == "dispatched"


def test_creation_refuses_while_a_conflicting_command_is_active(env):
    add_node(env.db, "n2")
    create_command(env.db.get_connection(), "n2", "sleep", payload={})
    with pytest.raises(ops.OtaRefused) as exc:
        ops.create_operation(env.db, node_id="n2", artifact=ops.bind_artifact(
            env.store, env.sha_a), gate=OPEN_GATE, now=env.clock.iso())
    assert exc.value.code == "command_pending"


# ── W1 through the delivery path ───────────────────────────────

class FakeStore:
    def __init__(self, real, *, raises=None, version=None):
        self._real, self._raises, self._version = real, raises, version

    def open_artifact_strict(self, sha256):
        if self._raises is not None:
            raise self._raises
        opened = self._real.open_artifact_strict(sha256)
        if opened is not None and self._version is not None:
            artifact, fd = opened
            manifest = {**artifact.manifest, "version": self._version}
            return dataclasses.replace(artifact, manifest=manifest), fd
        return opened


def _damage(e):
    path = e.store.get_artifact(e.sha_a).binary_path
    os.chmod(path, 0o644)
    with open(path, "r+b") as handle:
        handle.seek(100)
        handle.write(b"\x00")


@pytest.mark.parametrize("make, reason", [
    (lambda e: _damage(e) or e.store, "artifact_integrity_failed"),
    (lambda e: FakeStore(e.store, raises=FirmwareIdentityContested("x")),
     "artifact_contested"),
    (lambda e: FakeStore(e.store, version="9.9.9"), "artifact_mismatch"),
])
def test_a_verified_pre_dispatch_failure_is_the_hubs(env, make, reason):
    env.engine._firmware_store = make(env)
    tick(env)
    assert ota_sent(env) == []
    row = op(env.db, env.oid)
    assert (row["state"], row["outcome_source"], row["outcome_reason"]) == (
        "failed", "hub", reason)
    last = ops.operation_events(env.db.get_connection(), env.oid)[-1]
    assert (last["source"], last["event"]) == ("hub", "predispatch_failed")
    assert transport(env.db, env.oid)["delivery_status"] == "failed"


def test_a_missing_bound_artifact_fails_before_dispatch(env):
    add_node(env.db, "n2")
    missing = ops.create_operation(
        env.db, node_id="n2", gate=OPEN_GATE, now=env.clock.iso(),
        artifact=ArtifactBinding("c" * 64, 10, "9.9.9", "zzz"),
    ).operation["operation_id"]
    tick(env)
    row = op(env.db, missing)
    assert (row["state"], row["outcome_reason"]) == ("failed",
                                                     "artifact_missing")


def test_an_unverifiable_store_holds_instead_of_failing(env):
    env.engine._firmware_store = FakeStore(
        env.store, raises=FirmwareStoreUnverified("scan incomplete"))
    tick(env)
    tick(env, 60)
    assert ota_sent(env) == [] and state(env) == "queued"
    env.engine._firmware_store = env.store
    tick(env, 2)
    assert len(ota_sent(env)) == 1


def test_after_a_send_a_damaged_artifact_is_not_redelivered_nor_failed(env):
    tick(env)                                   # sent once
    _damage(env)
    tick(env, 31)                               # ack timeout -> pending
    tick(env, 6)
    assert len(ota_sent(env)) == 1
    assert state(env) == "dispatched"
    tick(env, 24 * 3600)
    assert state(env) == "unknown"


# ── A storage error is "not now", never "missing" (Codex D1) ────

FAULTS = ("binary_open", "record_read", "binary_read", "unmounted",
          "store_gone_at_binary_open")


def _storage_fault(e, monkeypatch, where):
    """Make the bound artifact unreadable at ``where`` (EIO, or the store's
    volume gone); returns the function that clears the fault again.

    The ``*_gone_at_binary_open`` faults really move the store (or just this
    artifact's directory) away after its record was read, right as the
    binary is opened (Codex final review F1)."""
    binary = e.store.get_artifact(e.sha_a).binary_path
    record = os.path.join(os.path.dirname(binary), "manifest.json")
    artifacts = os.path.dirname(os.path.dirname(binary))
    gone = {"store_gone_at_binary_open": artifacts,
            "record_gone_at_binary_open": os.path.dirname(binary)}.get(where)
    active = [True]
    moved = []

    def eio():
        return OSError(errno.EIO, "Input/output error")

    if gone:
        real_open = os.open

        def fault(path, flags, *args, **kwargs):
            if active[0] and not moved and os.fspath(path) == binary:
                os.rename(gone, gone + ".unmounted")
                moved.append(gone)
            return real_open(path, flags, *args, **kwargs)
        monkeypatch.setattr(fwstore.os, "open", fault)
    elif where == "binary_open":
        real_open = os.open

        def fault(path, flags, *args, **kwargs):
            if active[0] and os.fspath(path) == binary:
                raise eio()
            return real_open(path, flags, *args, **kwargs)
        monkeypatch.setattr(fwstore.os, "open", fault)
    elif where == "record_read":
        real_builtin = builtins.open

        def fault(path, *args, **kwargs):
            if active[0] and os.fspath(path) == record:
                raise eio()
            return real_builtin(path, *args, **kwargs)
        monkeypatch.setattr(fwstore, "open", fault, raising=False)
    elif where == "binary_read":
        real_pread = os.pread

        def fault(fd, length, offset):
            if active[0]:
                raise eio()
            return real_pread(fd, length, offset)
        monkeypatch.setattr(fwstore.os, "pread", fault)
    else:
        os.rename(artifacts, artifacts + ".unmounted")

    def clear():
        active[0] = False
        if where == "unmounted":
            os.rename(artifacts + ".unmounted", artifacts)
        for path in moved:
            os.rename(path + ".unmounted", path)
        moved.clear()
    return clear


@pytest.mark.parametrize("where", FAULTS + ("record_gone_at_binary_open",))
def test_the_strict_open_never_reports_a_storage_error_as_absent(
        env, monkeypatch, where):
    clear = _storage_fault(env, monkeypatch, where)
    with pytest.raises(FirmwareArtifactUnreadable):
        env.store.open_artifact_strict(env.sha_a)
    clear()
    artifact, fd = env.store.open_artifact_strict(env.sha_a)
    os.close(fd)
    assert artifact.sha256 == env.sha_a


def test_the_download_paths_lenient_open_is_unchanged(env, monkeypatch):
    """H3-A semantics kept: ``open_artifact`` still answers None (a 404) for
    an unreadable artifact; only the strict open tells the two apart."""
    _storage_fault(env, monkeypatch, "binary_open")
    assert env.store.open_artifact(env.sha_a) is None
    assert env.store.open_artifact_strict("c" * 64) is None   # proven absent


def test_a_binary_missing_from_a_present_store_is_proven_absent(env):
    """The recheck after a failed binary open does not turn real absence
    into "not now": store and record there, binary not, is still None."""
    _remove_binary(env)
    assert env.store.open_artifact_strict(env.sha_a) is None


def test_a_record_lost_mid_lookup_holds_once_and_recovers(env, monkeypatch):
    clear = _storage_fault(env, monkeypatch, "record_gone_at_binary_open")
    tick(env)
    row = op(env.db, env.oid)
    assert (row["state"], row["outcome_reason"]) == ("queued", None)
    assert ota_sent(env) == []
    clear()
    tick(env, 2)
    assert len(ota_sent(env)) == 1
    assert state(env) == "dispatched"


@pytest.mark.parametrize("where", FAULTS)
def test_a_transient_storage_error_holds_delivery_and_recovers(
        env, monkeypatch, where):
    clear = _storage_fault(env, monkeypatch, where)
    for _ in range(3):
        tick(env, 30)
    assert ota_sent(env) == []
    row = op(env.db, env.oid)
    assert (row["state"], row["outcome_source"], row["outcome_reason"]) == (
        "queued", None, None)
    assert transport(env.db, env.oid)["delivery_status"] == "pending"
    clear()
    tick(env, 2)
    [(_, payload, _)] = ota_sent(env)
    assert payload["artifact_sha256"] == env.sha_a
    assert state(env) == "dispatched"


def _remove_binary(e):
    binary = e.store.get_artifact(e.sha_a).binary_path
    os.chmod(os.path.dirname(binary), 0o755)
    os.remove(binary)


def _malform_record(e):
    binary = e.store.get_artifact(e.sha_a).binary_path
    record = os.path.join(os.path.dirname(binary), "manifest.json")
    os.chmod(record, 0o644)
    with open(record, "w", encoding="utf-8") as handle:
        handle.write("{not a record")


@pytest.mark.parametrize("damage, reason", [
    (_remove_binary, "artifact_missing"),
    (_malform_record, "artifact_integrity_failed"),
])
def test_proven_absence_or_a_damaged_record_still_fails_before_dispatch(
        env, damage, reason):
    damage(env)
    tick(env)
    assert ota_sent(env) == []
    row = op(env.db, env.oid)
    assert (row["state"], row["outcome_source"], row["outcome_reason"]) == (
        "failed", "hub", reason)


# ── B2.6 Production gate ───────────────────────────────────────

@pytest.fixture
def production(tmp_path, clock):
    """No patches: the delivery module's real gate, the engine's default."""
    db = database(tmp_path)
    store = FirmwareStore(str(tmp_path / "fw"))
    sha_a = store.store(FW_A, TARGET_VERSION, TARGET_BUILD)["sha256"]
    add_node(db)
    oid = ops.create_operation(                 # only a test can open this
        db, node_id="n1", artifact=ops.bind_artifact(store, sha_a),
        gate=OPEN_GATE, now=clock.iso()).operation["operation_id"]
    mqtt = MQTT()
    return SimpleNamespace(db=db, store=store, oid=oid, mqtt=mqtt,
                           engine=DeliveryEngine(db, mqtt, firmware_store=store,
                                                 hub_base_url=BASE),
                           clock=clock)


def test_the_production_engine_never_sends_a_legacy_operation(production):
    for _ in range(3):
        production.clock.advance(60)
        production.engine._deliver_pending()
    assert production.mqtt.messages == []
    row = op(production.db, production.oid)
    assert row["state"] == "queued" and row["dispatch_attempted_at"] is None


def test_production_wires_only_the_production_gate():
    package = pathlib.Path(ops.__file__).resolve().parents[1]
    for path in package.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "OPEN_GATE" not in text, path
        assert "OtaGate(" not in text or path.name == "operations.py", path
    main = (package / "main.py").read_text(encoding="utf-8")
    assert "ota_gate" not in main
    assert DeliveryEngine(None, None)._ota_gate is ops.PRODUCTION_GATE
    assert ops.PRODUCTION_GATE.global_enabled()


def test_the_update_endpoint_refuses_an_unresolved_legacy_operation(production):
    from nodegarden.ota.api import UpdateRequest, trigger_update
    conn = production.db.get_connection()
    before = conn.execute("SELECT COUNT(*) FROM node_commands").fetchone()[0]
    result = trigger_update(UpdateRequest(node_ids=["n1"]), production.db,
                            production.store, gate=ops.PRODUCTION_GATE,
                            ota_events=None)
    assert result["results"][0]["reason_code"] == "ota_in_progress"
    assert conn.execute(
        "SELECT COUNT(*) FROM node_commands").fetchone()[0] == before
    assert conn.execute(
        "SELECT COUNT(*) FROM ota_operations").fetchone()[0] == 1
