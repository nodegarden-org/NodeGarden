#!/usr/bin/env python3
"""Cross-language durable admission: the firmware's production v1 owner and
OTA core against the PRODUCTION Hub admission path.

    $HUB_PYTHON test/admission_e2e.py <admission_e2e_node binary>

Node side: test/admission_e2e_node.cpp (real mqtt_client.cpp, session
control plane, OtaCore::Core with the accepted journal stack over a
file-backed fake NVS; the test-only `test_fake` executor, which downloads
nothing). A node "reboot" is a new process over the same journal file.

Hub side, all production code over an isolated SQLite database migrated to
head and seeded like a fresh Hub:
  * SessionHandler (hello, challenge, grant, automatic baseline),
    DiscoveryHandler, patch_node (finalization), quarantine_all, reanchor;
  * operations.create_operation(protocol_v=1) (§6.6), with a real
    FirmwareStore holding the artifact;
  * DeliveryEngine._deliver_pending (the operation-relative dispatch gate
    and the canonical v1 `ota`, §6.7);
  * AckHandler.handle_message -> AdmissionService (admission §6.3, the
    receipt ledger §10.1.3, H3-B reconciliation §10.2).
The OTA gate is an injected TEST gate: open, accepting only `test_fake`
(§4.4). A separate check proves the production gate refuses creation.
The script is the broker: every PUBLISH goes to the other side unless a step
drops it on purpose. No broker, no network, no device.

Exit status: 0 all checks passed, 1 a check failed.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hub"))
from nodegarden.ota import protocol  # noqa: E402

NODE = "3c71bf"
HELLO = f"nodegarden/session/{NODE}/hello"
GRANT = f"nodegarden/session/{NODE}/grant"
CMD = f"nodegarden/{NODE}/cmd"
STATUS = f"nodegarden/{NODE}/status"
DISCOVERY = f"nodegarden/unprovisioned/{NODE}/hardware_info"
HARDWARE = {"chip_model": "ESP32-D0WD-V3", "psram_size": 0, "flash_size": 4194304,
            "camera_module": False, "microsd": False}
EPOCH = datetime(2026, 11, 13, 8, 0, 0, tzinfo=timezone.utc)
BASE = "http://nodegarden.local:8000"

VERSION, BUILD = "0.5.0-qual.1", "fe1b2c3"

checks = failures = 0


def check(ok: bool, cid: str, what: str) -> None:
    global checks, failures
    checks += 1
    if not ok:
        failures += 1
        print(f"FAIL {cid}: {what}")


def status_kind(payload: str) -> str:
    r = protocol.parse("status", payload.encode())
    return r.kind if r.ok else f"invalid:{r.error}:{r.field}"


def candidate(record: str | None = None, seg1_len: int = 5000) -> bytes:
    """An ESP32 app image in the supported profile with one NGFWID2 record."""
    record = record if record is not None else (
        f"NGFWID2|{VERSION}|{BUILD}|target=esp32|session=1|ota=1|jr=1|jw=1|dv=1|")
    head = bytearray(24)
    head[0], head[1], head[2], head[3] = 0xE9, 2, 2, 0x20
    struct.pack_into("<I", head, 4, 0x40080400)
    head[8], head[23] = 0xEE, 1
    seg0 = bytearray(512)
    struct.pack_into("<I", seg0, 0, 0xABCD5432)
    seg0[48:48 + len(record) + 1] = record.encode() + b"\0"
    seg1 = bytes(((i * 7 + 3) & 0xFF) for i in range((seg1_len + 3) & ~3))
    body = bytearray(head)
    checksum = 0xEF
    for addr, data in ((0x3F400020, bytes(seg0)), (0x40080000, seg1)):
        body += struct.pack("<II", addr, len(data)) + data
        for b in data:
            checksum ^= b
    end = (len(body) + 1 + 15) & ~15
    body += bytes(end - len(body))
    body[end - 1] = checksum
    body += hashlib.sha256(body).digest()
    return bytes(body)


class Node:
    def __init__(self, binary: str, store: str, seed: int) -> None:
        self.p = subprocess.Popen([binary, store, str(seed)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.now_ms = 0
        self.info: dict[str, list[str]] = {}

    def cmd(self, line: str) -> list[tuple[str, str]]:
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        pubs = []
        while True:
            out = self.p.stdout.readline()
            if not out:
                raise RuntimeError("node exited")
            out = out.rstrip("\n")
            if out == "END":
                return pubs
            if out.startswith("PUB "):
                _, topic, payload = out.split(" ", 2)
                pubs.append((topic, payload))
            elif out.startswith("CLOCK "):
                self.now_ms = int(out.split()[1])
            elif out.split(" ", 1)[0] in ("JOURNAL", "STATE", "COUNTERS"):
                self.info[out.split()[0]] = out.split()[1:]
            elif out.startswith("ERROR"):
                raise RuntimeError(out)

    def journal(self) -> list[str]:
        self.cmd("journal")
        return self.info["JOURNAL"]

    def state(self) -> str:
        self.cmd("state")
        return self.info["STATE"][0]

    def close(self) -> None:
        self.p.stdin.close()
        self.p.wait(timeout=10)


class Msg:
    def __init__(self, topic: str, payload: bytes) -> None:
        self.topic, self.payload = topic, payload


class FakeMqtt:
    is_connected = True

    def __init__(self, hub) -> None:
        self.hub = hub

    def publish(self, topic, payload, qos=1, retain=False):
        self.hub.out.append((topic, payload))


class Hub:
    def __init__(self, node: Node, workdir: str, image: bytes | None = None) -> None:
        from nodegarden.commands import ack_handler, delivery
        from nodegarden.commands.ack_handler import AckHandler
        from nodegarden.commands.delivery import DeliveryEngine
        from nodegarden.db.sqlite import SQLiteManager
        from nodegarden.init import migrate, seed
        from nodegarden.onboarding.discovery_handler import DiscoveryHandler
        from nodegarden.ota import admission, operations, session
        from nodegarden.ota.firmware_store import FirmwareStore

        self.node = node
        self.ops, self.session_mod = operations, session
        path = os.path.join(workdir, "hub.db")
        migrate.run_migrations(path)
        seed.run_seed(path)
        self.db = SQLiteManager(path)
        self.out: list[tuple[str, str]] = []
        clock = self.now
        self.gate = operations.OtaGate(lambda: True, lambda c, n: False,
                                       accepts_executor=lambda e: e == "test_fake")
        publish = lambda t, p, qos=1, retain=False: self.out.append((t, p))  # noqa: E731
        self.sessions = session.SessionHandler(self.db, publish, clock=clock)
        self.discovery = DiscoveryHandler(self.db, None, ota_sessions=self.sessions)
        self.store = FirmwareStore(os.path.join(workdir, "fw"))
        if image is None:
            image = candidate()
        self.sha = self.store.store(image, VERSION, BUILD)["sha256"]
        self.admission = admission.AdmissionService(self.db, publish, firmware_store=self.store,
                                                    gate=self.gate, clock=clock)
        self.acks = AckHandler(self.db, None, None, ota_admission=self.admission)
        # The delivery engine's clock and command list follow this harness.
        delivery.utc_now = clock
        delivery._now = lambda: clock().strftime("%Y-%m-%dT%H:%M:%SZ")
        ack_handler._now = delivery._now
        delivery.FIRMWARE_SUPPORTED_COMMANDS = delivery.FIRMWARE_SUPPORTED_COMMANDS | {"ota"}
        self.delivery = DeliveryEngine(self.db, FakeMqtt(self), firmware_store=self.store,
                                       hub_base_url=BASE, ota_gate=self.gate,
                                       hub_started_at=clock() - timedelta(hours=1))

    def now(self) -> datetime:
        return EPOCH + timedelta(milliseconds=self.node.now_ms)

    def take(self) -> list[tuple[str, str]]:
        out, self.out = self.out, []
        return out

    def receive(self, topic: str, payload: str) -> None:
        if topic == HELLO:
            self.sessions.handle_message(None, None, Msg(topic, payload.encode()))
        elif topic == STATUS:
            self.acks.handle_message(None, None, Msg(topic, payload.encode()))

    def one(self, sql: str, *args):
        return self.db.get_connection().execute(sql, args).fetchone()

    def generation(self) -> str:
        return self.one("SELECT registration_generation FROM nodes WHERE node_id = ?", NODE)[0]

    def op(self, operation_id: str):
        return self.one("SELECT * FROM ota_operations WHERE operation_id = ?", operation_id)

    def discover_and_finalize(self) -> None:
        self.discovery.handle_message(None, None, Msg(DISCOVERY, json.dumps(HARDWARE).encode()))
        from nodegarden.api.nodes import PatchNodeRequest, patch_node
        conn = self.db.get_connection()
        stamp = "2026-11-13T08:00:00Z"
        conn.execute("INSERT OR IGNORE INTO gardens (garden_id, name, display_order, created_at, "
                     "updated_at) VALUES ('g1', 'Garden', 0, ?, ?)", (stamp, stamp))
        conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, "
                     "origin, created_at) VALUES (?, 1, '{}', 'onboarding', ?)", (NODE, stamp))
        conn.execute("UPDATE node_config_state SET sync_status = 'in_sync', desired_config_version = 1, "
                     "last_applied_config_version = 1, confirmation_source = 'cmd_ack', updated_at = ? "
                     "WHERE node_id = ?", (stamp, NODE))
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ota_sessions=self.sessions)))
        patch_node(NODE, PatchNodeRequest(garden_id="g1"), request, self.db)
        # A wired, online node of a known board (the H3-B creation checks).
        conn.execute("UPDATE nodes SET board_profile_id = 'bp_devkit30' WHERE node_id = ?", (NODE,))
        conn.execute("UPDATE node_runtime_state SET connectivity_status = 'online', power_policy = 'wired', "
                     "fw_version = '0.1.0', fw_build_hash = '859c94d' WHERE node_id = ?", (NODE,))

    def create(self, gate=None):
        artifact = self.ops.bind_artifact(self.store, self.sha)
        return self.ops.create_operation(self.db, node_id=NODE, artifact=artifact, gate=gate or self.gate,
                                         now=self.now(), protocol_v=1)

    def deliver(self) -> None:
        self.delivery._deliver_pending()


def pump(node: Node, hub: Hub, pubs=None, rounds: int = 12, drop=None, seen=None):
    """Exchange until quiet; `drop(direction, topic, payload)` loses a message."""
    pubs = pubs if pubs is not None else []
    seen = seen if seen is not None else []
    for _ in range(rounds):
        for topic, payload in pubs:
            seen.append(("node", topic, payload))
            if drop and drop("node", topic, payload):
                continue
            hub.receive(topic, payload)
        replies = hub.take()
        for topic, payload in replies:
            seen.append(("hub", topic, payload))
            if drop and drop("hub", topic, payload):
                continue
            node.cmd(f"deliver {topic} {payload}")
        pubs = node.cmd("iter 1")
        if not replies and not pubs:
            break
    return seen


def kinds(seen, side: str, topic: str) -> list[str]:
    out = []
    for s, t, p in seen:
        if s == side and t == topic:
            r = protocol.parse("status" if topic == STATUS else "cmd", p.encode())
            out.append(r.kind if r.ok else "invalid")
    return out


def ready_node(binary: str, workdir: str, seed: int = 1):
    """A discovered, finalized, granted node with an automatic baseline (idle)."""
    store = os.path.join(workdir, "nvs.txt")
    node = Node(binary, store, seed)
    hub = Hub(node, workdir)
    hub.discover_and_finalize()
    node.cmd(f"cfg {hub.generation()}")
    seen = pump(node, hub, node.cmd("establish"))
    return node, hub, store, seen


# ── Scenarios ────────────────────────────────────────────────────────────────

def baseline_and_admission(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, seen = ready_node(binary, wd)
        check(node.state() == "granted", "B-1", "the node is GRANTED on the live session")
        check(hub.one("SELECT COUNT(*) FROM ota_baselines")[0] == 1, "B-2",
              "the Hub decided one automatic baseline for the absent journal (§5.5.2)")
        check(node.journal()[0] == "idle", "B-3", f"the node applied it: idle ({node.journal()})")
        live = hub.one("SELECT snapshot_json FROM node_sessions WHERE state = 'live'")[0]
        check(json.loads(live)["journal"]["state"] == "idle", "B-4", "the Hub snapshot shows idle (refresh)")

        created = hub.create()
        check(created.created and created.operation["protocol_v"] == 1 and created.operation["op_seq"] == 1,
              "C-1", f"v1 creation with op_seq 1 ({created.outcome})")
        op_id = created.operation["operation_id"]
        hub.deliver()
        cmd_out = hub.take()
        check(len(cmd_out) == 1 and cmd_out[0][0] == CMD and protocol.parse("cmd", cmd_out[0][1].encode()).ok,
              "D-1", "delivery publishes one canonical v1 ota")
        check(hub.op(op_id)["state"] == "dispatched", "D-2", "intent committed before publish")
        node.cmd(f"deliver {CMD} {cmd_out[0][1]}")
        seen = pump(node, hub, node.cmd("iter 1"))
        statuses = kinds(seen, "node", STATUS)
        check(statuses[:2] == ["admission_request", "accepted"], "A-1", f"request then accepted ({statuses})")
        check(kinds(seen, "hub", CMD)[:2] == ["ota_authorize", "ota_receipt"], "A-2",
              f"authorize then receipt ({kinds(seen, 'hub', CMD)})")
        check(hub.one("SELECT COUNT(*) FROM ota_admissions")[0] == 1, "A-3", "one immutable admission row")
        check(hub.op(op_id)["state"] == "downloading", "A-4", "accepted applied: downloading (H3-B)")
        rec = hub.one("SELECT * FROM ota_event_receipts WHERE event_seq = 1")
        check(rec["final"] == 1 and rec["disposition"] == "applied", "A-5", "ledger: accepted final / applied")
        check(node.journal()[1] == "2", "A-6", f"node AUTHORIZED ({node.journal()})")
        # The duplicate `ota` (transport redelivery): a replay, no second row.
        node.cmd(f"deliver {CMD} {cmd_out[0][1]}")
        seen = pump(node, hub, node.cmd("iter 1"))
        check(hub.one("SELECT COUNT(*) FROM ota_event_receipts")[0] == 1, "A-7",
              "a duplicate ota re-publishes the event; the ledger replays, no second row")
        # No executor: start_within_s passes; T05 install_timeout ends it.
        seen = pump(node, hub, node.cmd("advance 61000"))
        check("failed" in kinds(seen, "node", STATUS), "T-1", "T05 failed (install_timeout) published")
        op = hub.op(op_id)
        check(op["state"] == "failed" and op["outcome_reason"] == "install_timeout", "T-2",
              f"H3-B failed / install_timeout, never success ({op['state']}, {op['outcome_reason']})")
        check(node.journal()[0] == "idle", "T-3", f"node retired after the final receipts ({node.journal()})")
        check(hub.one("SELECT COUNT(*) FROM ota_event_receipts WHERE final = 1")[0] == 2, "T-4",
              "two final ledger rows")
        node.close()


def refused_and_lost(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        # The Hub's gate closes after dispatch: refused, gate_closed (A7).
        hub.admission._gate = hub.ops.PRODUCTION_GATE
        node.cmd(f"deliver {CMD} {ota}")
        seen = pump(node, hub, node.cmd("iter 1"))
        auth = [p for s, t, p in seen if s == "hub" and t == CMD and protocol.parse("cmd", p.encode()).kind
                == "ota_authorize"]
        check(auth and json.loads(auth[0])["decision"] == "refused" and json.loads(auth[0])["reason"]
              == "gate_closed", "R-1", "refused / gate_closed")
        check(hub.one("SELECT COUNT(*) FROM ota_admissions")[0] == 0, "R-2", "a refusal stores no decision")
        op = hub.op(op_id)
        check(op["state"] == "failed" and op["outcome_reason"] == "not_authorized", "R-3",
              f"node's failed/not_authorized applied ({op['state']}, {op['outcome_reason']})")
        check(node.journal()[0] == "idle", "R-4", "retired")
        node.close()

    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        node.cmd(f"deliver {CMD} {ota}")
        # The first authorization is lost (publish after commit lost).
        lost = {"n": 0}

        def drop(side, topic, payload):
            if side == "hub" and topic == CMD and protocol.parse("cmd", payload.encode()).kind == "ota_authorize":
                lost["n"] += 1
                return lost["n"] == 1
            return False
        pump(node, hub, node.cmd("iter 1"), drop=drop)
        check(node.journal()[1] == "1" and hub.one("SELECT COUNT(*) FROM ota_admissions")[0] == 1, "L-1",
              "authorization committed, publication lost; the node waits")
        seen = pump(node, hub, node.cmd("advance 15000"), drop=drop)
        check(node.journal()[1] == "2" and hub.one("SELECT COUNT(*) FROM ota_admissions")[0] == 1, "L-2",
              "the exact retry gets the stored bytes; no second decision")
        node.close()


def reboot_and_loss(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        node.cmd(f"deliver {CMD} {ota}")
        # Every authorization is lost; the node reboots in ADMIT_REQUESTED.
        drop = lambda s, t, p: s == "hub" and t == CMD  # noqa: E731
        pump(node, hub, node.cmd("iter 1"), drop=drop)
        node.close()
        node = Node(binary, store, 2)
        hub.node = node
        node.cmd(f"cfg {hub.generation()}")
        seen = pump(node, hub, node.cmd("establish"))
        failed = [json.loads(p) for s, t, p in seen if s == "node" and t == STATUS and status_kind(p) == "failed"]
        check(failed and failed[0]["reason"] == "admission_interrupted", "RB-1", "R-A1 after the reboot")
        op = hub.op(op_id)
        check(op["state"] == "failed" and op["outcome_reason"] == "admission_interrupted", "RB-2",
              "H3-B failed; the stored authorization is never used")
        check(node.journal()[0] == "idle", "RB-3", "retired in the new boot")
        node.close()

    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        node.cmd(f"deliver {CMD} {ota}")
        pump(node, hub, node.cmd("iter 1"), drop=lambda s, t, p: s == "hub" and t == CMD)
        # Wi-Fi loss before the answer: the connection's authority ends.
        node.cmd("wifi_down")
        node.cmd("iter 1")
        node.cmd("wifi_up")
        seen = pump(node, hub, node.cmd("establish"))
        failed = [json.loads(p) for s, t, p in seen if s == "node" and t == STATUS and status_kind(p) == "failed"]
        check(failed and failed[0]["reason"] == "admission_interrupted", "WL-1", "T03 after the Wi-Fi loss")
        check(hub.op(op_id)["state"] == "failed", "WL-2", "the operation ends failed, not succeeded")
        node.close()


def authority_change(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        node.cmd(f"deliver {CMD} {ota}")
        # The node's request is held while the Hub's durable authority
        # changes (restore quarantine) after the ota was published.
        held = []
        pump(node, hub, node.cmd("iter 1"),
             drop=lambda s, t, p: s == "node" and t == STATUS and held.append(p) is None)
        with hub.db.transaction() as conn:
            hub.session_mod.quarantine_all(conn)
        hub.sessions.publish_live_grant(NODE)
        for p in held:
            hub.receive(STATUS, p)
        out = hub.take()
        auth = [json.loads(p) for t, p in out if t == CMD and protocol.parse("cmd", p.encode()).kind
                == "ota_authorize"]
        check(auth and auth[0]["decision"] == "refused" and auth[0]["reason"] == "authority_fenced", "AC-1",
              "the database authority, not the last grant, decides: authority_fenced")
        for t, p in out:
            node.cmd(f"deliver {t} {p}")
        seen = pump(node, hub, node.cmd("iter 1"))
        check(node.state() == "fenced", "AC-2", "the node applied the quarantined grant")
        check(node.journal()[1] == "1", "AC-3",
              "FENCED: the refusal is an execution message and is ignored (§5.9); still ADMIT_REQUESTED")
        seen = pump(node, hub, node.cmd("advance 61000"))
        failed = [json.loads(p) for s, t, p in seen if s == "node" and t == STATUS and status_kind(p) == "failed"]
        op = hub.op(op_id)
        check(failed and failed[0]["reason"] == "admission_timeout" and op["state"] == "failed", "AC-4",
              f"T03 admission_timeout; the evidence drains while fenced (§4.4) -> failed ({op['state']})")
        check(node.journal()[0] == "idle", "AC-5", "retired while fenced (receipts flow with ota_v)")
        # Operator re-anchor: a new generation, the fence cleared; the node
        # adopts the higher ordinal (T16) and keeps its mark.
        result = hub.sessions.reanchor(NODE, "operator@test")
        for t, p in hub.take():
            node.cmd(f"deliver {t} {p}")
        pump(node, hub, node.cmd("advance 300000"))
        check(node.state() == "granted", "RA-1", f"granted again after the re-anchor ({node.state()})")
        assoc = json.loads(hub.one("SELECT snapshot_json FROM node_sessions WHERE state = 'live'")[0])["assoc"]
        check(assoc["generation_ordinal"] == result["generation_number"], "RA-2",
              "the node adopted the re-anchored generation (T16)")
        check(hub.one("SELECT COUNT(*) FROM ota_reanchors")[0] == 1, "RA-3", "one audit row")
        node.close()


def persistence_boundaries(binary: str) -> None:
    # Hub: the admission transaction fails after the insert, before COMMIT:
    # nothing is stored or published; the node's exact retry is decided anew.
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        real = hub.ops.record_evidence
        calls = {"n": 0}

        def failing(txn, op, source, event, *a, **k):
            if event == "admission_authorized" and calls["n"] == 0:
                calls["n"] += 1
                raise RuntimeError("crash before COMMIT")
            return real(txn, op, source, event, *a, **k)
        hub.ops.record_evidence = failing
        node.cmd(f"deliver {CMD} {ota}")
        seen = pump(node, hub, node.cmd("iter 1"))
        check(hub.one("SELECT COUNT(*) FROM ota_admissions")[0] == 0 and not kinds(seen, "hub", CMD), "HR-1",
              "rolled back: no decision row, nothing published")
        pump(node, hub, node.cmd("advance 15000"))
        hub.ops.record_evidence = real
        check(hub.one("SELECT COUNT(*) FROM ota_admissions")[0] == 1 and node.journal()[1] == "2", "HR-2",
              "the retry is authorized once; T02")
        node.close()

    # Node: the T02 write tears (UNCERTAIN): restart; the next boot wraps the
    # survivor in UNRESOLVED (R-D1); the Hub's automatic baseline (pending
    # empty) leaves it; the Hub operation is never claimed successful.
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        node.cmd(f"deliver {CMD} {ota}")
        node.cmd("fault none")
        pubs = node.cmd("iter 1")
        for t, p in pubs:
            hub.receive(t, p)
        node.cmd("fault torn")
        for t, p in hub.take():
            node.cmd(f"deliver {t} {p}")
        node.cmd("iter 1")
        node.cmd("state")
        check(node.info["STATE"][2] == "1", "NT-1", "UNCERTAIN T02: the node wants a restart")
        node.close()
        node = Node(binary, store, 3)
        hub.node = node
        check(node.journal()[0] == "unresolved", "NT-2", f"R-D1 at boot ({node.journal()})")
        node.cmd(f"cfg {hub.generation()}")
        pump(node, hub, node.cmd("establish"))
        check(node.journal()[0] == "idle", "NT-3", f"automatic baseline from unresolved ({node.journal()})")
        check(hub.op(op_id)["state"] == "dispatched", "NT-4",
              "the Hub operation waits for its deadline (unknown), never success")
        node.close()


def review_regressions(binary: str) -> None:
    """The acceptance review's probe-production.py, made permanent."""
    # T16 DEFINITE after a re-anchor: retried without a disconnect.
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        before = node.journal()
        with hub.db.transaction() as conn:
            hub.session_mod.quarantine_all(conn)
        result = hub.sessions.reanchor(NODE, "reviewer")
        node.cmd("fault fail")
        pump(node, hub)
        after = node.journal()
        check(after[3] == before[3], "RR-T16-1", f"the adoption write failed ({before} -> {after})")
        for _ in range(6):
            pump(node, hub, node.cmd("advance 300000"))
        final = node.journal()
        assoc = json.loads(hub.one("SELECT snapshot_json FROM node_sessions WHERE state = 'live'")[0])["assoc"]
        check(int(final[3]) == int(before[3]) + 1 and assoc["generation_ordinal"] == result["generation_number"]
              and node.state() == "granted", "RR-T16-2",
              f"retried in the same connection: adopted ({final}, ordinal {assoc['generation_ordinal']})")
        node.close()

    # Wi-Fi loss while the admission evidence is collected: no T01, nothing sent.
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        before = node.journal()
        node.cmd("loss_in_evidence")
        node.cmd(f"deliver {CMD} {ota}")
        pubs = node.cmd("iter 1")
        check(node.journal() == before and not any(t == STATUS for t, _ in pubs), "RR-LOSS-1",
              f"journal unchanged, no admission_request ({before} -> {node.journal()})")
        check(node.state() == "disconnected", "RR-LOSS-2", "the session ended")
        check(hub.one("SELECT COUNT(*) FROM ota_admissions")[0] == 0 and hub.op(op_id)["state"] == "dispatched",
              "RR-LOSS-3", "the Hub decided nothing")
        node.close()

    # T11 DEFINITE: retried once storage is healthy, without a new receipt.
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        pump(node, hub)
        held = []

        def hold_final(s, t, p):
            m = json.loads(p)
            if s == "hub" and m.get("cmd") == "ota_receipt" and m.get("event_seq") == 3:
                held.append((t, p))
                return True
            return False
        pump(node, hub, node.cmd("advance 61000"), drop=hold_final)
        node.cmd("fault fail")
        for t, p in held:
            node.cmd(f"deliver {t} {p}")
        pump(node, hub, node.cmd("iter 1"))
        after = node.journal()
        check(held and after[0] == "active", "RR-T11-1", f"the retirement write failed ({after})")
        for _ in range(6):
            pump(node, hub, node.cmd("advance 300000"))
        final = node.journal()
        check(final[0] == "idle" and int(final[3]) == int(after[3]) + 1, "RR-T11-2",
              f"retired by the retry, no new receipt ({after} -> {final})")
        check(hub.op(op_id)["state"] == "failed", "RR-T11-3", "Hub: failed (install_timeout, final receipt)")
        node.close()

    # §9.3 R-U at the first connection, and recovery before the first hello.
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        op_id = hub.create().operation["operation_id"]
        hub.deliver()
        (_, ota), = hub.take()
        node.cmd(f"deliver {CMD} {ota}")
        pump(node, hub, node.cmd("iter 1"), drop=lambda s, t, p: s == "hub" and t == CMD)
        node.close()
        node = Node(binary, store, 4)
        hub.node = node
        node.cmd("evidence unread")
        node.cmd(f"cfg {hub.generation()}")
        seen = pump(node, hub, node.cmd("establish"))
        check(node.journal()[:2] == ["active", "1"] and not kinds(seen, "node", STATUS), "RR-RU-1",
              f"R-U: H(R) / otadata unavailable, nothing recovered or invented ({node.journal()})")
        node.close()
        node = Node(binary, store, 5)
        hub.node = node
        node.cmd(f"cfg {hub.generation()}")
        seen = pump(node, hub, node.cmd("establish"))
        hellos = [json.loads(p) for s, t, p in seen if s == "node" and t == HELLO]
        check(hellos and hellos[0]["journal"].get("phase") == "done_failed", "RR-ORD-1",
              "the first hello of the boot already reports the R-A1 result (recovery before any hello)")
        check(hub.op(op_id)["state"] == "failed" and node.journal()[0] == "idle", "RR-ORD-2",
              "R-A1 drains: failed, retired")
        node.close()


def production_gate(binary: str) -> None:
    with tempfile.TemporaryDirectory(prefix="adm_e2e_") as wd:
        node, hub, store, _ = ready_node(binary, wd)
        try:
            hub.create(gate=hub.ops.PRODUCTION_GATE)
            refused = None
        except hub.ops.OtaRefused as exc:
            refused = exc.code
        check(refused == "executor_not_accepted", "PG-1", f"the production gate refuses the test executor ({refused})")
        check(hub.one("SELECT COUNT(*) FROM ota_operations")[0] == 0, "PG-2", "nothing created")
        node.close()


def main(binary: str) -> int:
    baseline_and_admission(binary)
    refused_and_lost(binary)
    reboot_and_loss(binary)
    authority_change(binary)
    persistence_boundaries(binary)
    review_regressions(binary)
    production_gate(binary)
    print(f"admission e2e: {checks} checks, {failures} failed")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
