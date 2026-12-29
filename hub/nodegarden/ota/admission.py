"""Durable OTA admission, Hub side (docs/OTA_DURABLE_ADMISSION.md).

The contract is ``docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md``:

* §4.4 the four predicates, evaluated on the LIVE session (the database's
  committed authority, never the last published grant):
  ``ota_protocol_compatible``, ``creation_problems`` (= ``ota_creation_ready``),
  ``ota_may_continue`` (admission A7) and ``ota_dispatch_eligible``;
* §6.6 v1 creation: ``allocate_v1`` allocates ``op_seq`` and computes the
  fingerprint inside the existing creation transaction
  (``operations.create_operation(protocol_v=1)``);
* §6.7 dispatch: ``v1_command`` is the canonical v1 ``ota`` body that
  delivery publishes (``commands/delivery.py``);
* §6.1-§6.4 admission: ``AdmissionService.on_status`` runs the §6.3
  transaction for an ``admission_request`` and publishes the stored or
  computed ``ota_authorize`` after the commit;
* §10.1.3 the receipt ledger for durable events, with the §10.2 H3-B
  reconciliation through ``operations.apply_node_event``;
* §10.2 the v1 stateless replies (``rejected``, ``already_current``).

Scope of this package. Every durable event reaches the ledger (§10.1.3,
Control Plane report §8.1: the staged ledger and M1-M3 are this package's):
``accepted`` (T02), ``failed`` (T03, T05, R-A1, R-A2, T16) and the
execution events ``installed``, ``confirmed`` and ``rolled_back``. L3 binds
each to its operation and admission (op_seq, admission_id, the admitting
boot and destination slot of ``installed``); M1 is the codec's strict v1
schema (a missing field is ``rejected_protocol``); M2/M3 compare the full
reported identity (labels, hash, length) with the binding, or with the
admission's source identity for ``rolled_back``, and a mismatch becomes
``unknown`` where H3-B permits it. Migration 019 already makes a v1
``installed`` / ``verifying`` / ``succeeded`` row carry its reported pairs
(the M4/M5 triggers), so the applied transition writes the reported pair
in the same UPDATE (M4's code side).
``progress`` (§4.5.8: stateless, never journaled, no receipt) is counted
and otherwise ignored.

Production requires the session identity and accepted hello to agree on
``ready``. Tests can inject a gate that accepts a matching ``test_fake``.

Concurrency follows the Hub's model: one ``BEGIN IMMEDIATE`` transaction per
input on the caller's thread-local connection, never nested; every MQTT
publication happens after the commit, of bytes the transaction stored or
computed; a failed publication keeps the committed state (the node's exact
retry gets the stored bytes).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from ..commands.service import iso
from . import operations as ops
from . import protocol
from .policy import DEFAULT_POLICY, OtaPolicy

log = logging.getLogger(__name__)

SNAPSHOT_MAX_AGE = timedelta(seconds=900)   # §4.4 (2), §6.7
START_WITHIN_S = 60                         # §4.5.6, §8.2
INSTALL_WITHIN_S = 780
CONFLICTS_KEPT = 16                         # §10.1.5: per node and kind
ORPHANS_KEPT = 16
OP_SEQ_MAX = 2147483647                     # op_seq_last domain (migration 019)
PRED = {"accepted": (), "installed": (1,), "confirmed": (2, 1), "rolled_back": (2, 1)}
LEDGER_EVENTS = protocol.DURABLE_EVENTS    # every durable event (module docstring)

_CMD_ID = re.compile(r"cmd_[0-9a-f]{16}")
_GEN_ID = re.compile(r"gen_[0-9a-f]{32}")


def cmd_topic(node_id: str) -> str:
    return f"nodegarden/{node_id}/cmd"


def _canonical(obj: dict[str, Any]) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _parse_iso(s: str) -> datetime:
    # node_sessions stamps carry milliseconds (session._iso); others do not.
    fmt = "%Y-%m-%dT%H:%M:%S.%fZ" if "." in s else "%Y-%m-%dT%H:%M:%SZ"
    return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)


# ── Live session and the §4.4 predicates ────────────────────────────────────

@dataclass
class Live:
    row: Any            # node_sessions row (live)
    hello: dict         # its snapshot, parsed by the codec


def live_session(conn, node_id: str) -> Live | None:
    row = conn.execute(
        "SELECT s.* FROM ota_node_authority a JOIN node_sessions s "
        "ON s.session_id = a.live_session_id WHERE a.node_id = ? AND s.state = 'live'",
        (node_id,)).fetchone()
    if row is None:
        return None
    parsed = protocol.parse("hello", row["snapshot_json"].encode())
    return Live(row, parsed.message) if parsed.ok else None


def ota_protocol_compatible(live: Live | None) -> bool:
    """§4.4 (1): session_v 1 and ota_v 1 negotiated; journal_r/w include 1."""
    if live is None:
        return False
    sup = live.hello["supports"]
    return (live.row["session_v"] == 1 and live.row["ota_v"] == 1
            and 1 in sup["journal_r"] and 1 in sup["journal_w"])


def _executor_accepted(live: Live, gate: ops.OtaGate) -> bool:
    executor = live.row["executor"]
    return executor == live.hello["executor"] and gate.accepts_executor(executor)


def _ordinal(conn, node) -> int | None:
    row = conn.execute(
        "SELECT generation_number FROM node_lifecycle_history WHERE node_id = ? "
        "AND generation_id = ?", (node["node_id"], node["registration_generation"])).fetchone()
    return row[0] if row else None


def _fresh(live: Live, now: datetime) -> bool:
    age = now - _parse_iso(live.row["last_seen_at"])
    return timedelta(0) <= age <= SNAPSHOT_MAX_AGE


def _authority(conn, node_id: str):
    return conn.execute("SELECT * FROM ota_node_authority WHERE node_id = ?",
                        (node_id,)).fetchone()


def _current_grant(authority) -> dict | None:
    if authority is not None and authority["grant_body_json"]:
        return json.loads(authority["grant_body_json"])
    return None


def creation_problems(conn, node, gate: ops.OtaGate, now: str | datetime | None) -> list[str]:
    """§4.4 (2) ``ota_creation_ready``: [] when ready, else reason codes in order."""
    now_dt = ops._at(now)
    live = live_session(conn, node["node_id"])
    if not ota_protocol_compatible(live):
        return ["node_ota_unsupported"]
    problems: list[str] = []
    if not _executor_accepted(live, gate):
        problems.append("executor_not_accepted")
    if not _fresh(live, now_dt):
        problems.append("session_snapshot_stale")
    h = live.hello
    if h["journal"]["state"] != "idle":
        problems.append("journal_not_ready")
    running = h["running"]
    if running["img_state"] != "valid" or "app_sha256" not in running:
        problems.append("running_image_unconfirmed")
    assoc = h.get("assoc")
    if (assoc is None or assoc["node_generation"] != node["registration_generation"]
            or assoc["generation_ordinal"] != _ordinal(conn, node)):
        problems.append("association_mismatch")
    authority = _authority(conn, node["node_id"])
    # The current authoritative grant (§4.5.2): a node told `recovery_pending`
    # (or given no grant) must not get an operation that contradicts it.
    grant = _current_grant(authority)
    if grant is None or grant.get("registration") != "active":
        problems.append("grant_not_active")
    if authority is None or authority["fence"] is not None:
        problems.append("authority_fenced")
    if assoc is not None and "fence" in assoc:
        problems.append("node_fenced")
    # The deterministic allocate_v1 limit, predicted for the read side.
    if authority is not None and authority["op_seq_last"] >= OP_SEQ_MAX:
        problems.append("op_seq_exhausted")
    if not gate.global_enabled():
        problems.append("firmware_not_supported")
    return problems


def select_protocol(conn, node_id: str, gate: ops.OtaGate) -> int | None:
    """The product API's creation path for one node (Firmware Execution, §7
    of docs/OTA_FIRMWARE_EXECUTION.md): ``1`` (v1, §6.6) when the gate
    accepts the live session's executor AND that session is OTA-protocol
    compatible (§4.4 (1)); ``None`` (the legacy H3-B path, unchanged) in
    every other case. The v1 path then applies §4.4 (2) in full and refuses
    with its own reason. Production requires matching ``ready`` evidence.
    """
    live = live_session(conn, node_id)
    if live is None or not _executor_accepted(live, gate):
        return None
    return 1 if ota_protocol_compatible(live) else None


_RUNNING_FIELDS = ("slot", "img_state", "fw_version", "fw_build_hash", "app_sha256", "image_len")


def node_ota_state(conn, node_id: str) -> dict:
    """Read-only projection of the stored v1 facts of one node, for the status.

    ``session``: the live session's last accepted hello snapshot as the node
    reported it (a claim, not a verification), with ``last_seen_at`` so a
    reader can tell its age; None without a live session. ``authority``: the
    Hub-side fence. ``recovery.reanchor``: whether
    ``POST /api/ota/nodes/{node_id}/reanchor`` would pass its preconditions
    now (``session.reanchor_refusal``); the action checks them again.
    """
    from . import session as ota_session
    live = live_session(conn, node_id)
    session = None
    if live is not None:
        h = live.hello
        session = {
            "session_v": live.row["session_v"], "ota_v": live.row["ota_v"],
            "executor": live.row["executor"],
            "journal_state": h["journal"]["state"],
            "journal_problem": h["journal"].get("problem"),
            "running": {k: h["running"].get(k) for k in _RUNNING_FIELDS},
            "last_seen_at": live.row["last_seen_at"],
        }
    authority = _authority(conn, node_id)
    fence = authority["fence"] if authority is not None else None
    refusal = ota_session.reanchor_refusal(conn, node_id)
    return {
        "session": session,
        "authority": {"fenced": fence is not None, "fence": fence},
        "recovery": {"reanchor": {"available": refusal is None, "reason_code": refusal}},
    }


def ota_may_continue(live: Live | None, gate: ops.OtaGate) -> bool:
    """§4.4 (3), admission A7: compatible, gate open and accepting the
    session's executor. Not idle-bound."""
    return (ota_protocol_compatible(live) and gate.global_enabled()
            and _executor_accepted(live, gate))


def ota_dispatch_eligible(conn, node, op, gate: ops.OtaGate, now: str | datetime | None) -> bool:
    """§4.4 (4): the operation-relative dispatch gate (replaces
    ``node_capable`` for v1 rows)."""
    if node is None or op["protocol_v"] != 1:
        return False
    live = live_session(conn, node["node_id"])
    if not ota_may_continue(live, gate):
        return False
    authority = _authority(conn, node["node_id"])
    grant = _current_grant(authority)
    if (grant is None or grant.get("registration") != "active" or authority["fence"] is not None
            or grant.get("authority") != "ok" or "fence" in live.hello.get("assoc", {})):
        return False
    if op["state"] not in ("queued", "dispatched") or \
            node["registration_generation"] != op["node_generation"]:
        return False
    unresolved = ops.unresolved_operation(conn, node["node_id"])
    if unresolved is None or unresolved["operation_id"] != op["operation_id"]:
        return False
    journal = live.hello["journal"]
    if journal["state"] == "idle":
        return _fresh(live, ops._at(now))
    return journal.get("command_id") == op["command_id"]


# ── v1 creation and command (§6.6, §6.7) ────────────────────────────────────

def v1_command(op, hub_base_url: str) -> dict:
    """The complete v1 ``ota`` (§4.5.4) of an operation row, every field bound."""
    body = ops.delivery_payload(op, hub_base_url)
    body.update(ota_v=1, command_id=op["command_id"], node_generation=op["node_generation"],
                op_seq=op["op_seq"], fingerprint=op["fingerprint"])
    return body


def allocate_v1(txn, node, command_id: str, artifact: ops.ArtifactBinding,
                firmware_target: str) -> tuple[int, str]:
    """§6.6 in the creation transaction: op_seq_last + 1, then the fingerprint.

    Raises ``OtaRefused`` (the transaction rolls back, the sequence with it):
    ``op_seq_exhausted``, or ``labels_not_v1`` when the bound labels or target
    are outside the v1 domains (§4.2.3: the command would not encode).
    """
    changed = txn.execute(
        "UPDATE ota_node_authority SET op_seq_last = op_seq_last + 1 "
        "WHERE node_id = ? AND op_seq_last < ?", (node["node_id"], OP_SEQ_MAX)).rowcount
    if changed != 1:
        raise ops.OtaRefused("op_seq_exhausted", "The node's operation sequence is exhausted.")
    op_seq = txn.execute("SELECT op_seq_last FROM ota_node_authority WHERE node_id = ?",
                         (node["node_id"],)).fetchone()[0]
    fp = protocol.fingerprint(command_id, node["registration_generation"], op_seq,
                              artifact.sha256, artifact.size, artifact.version,
                              artifact.build_hash, firmware_target)
    probe = {"cmd": "ota", "ota_v": 1, "command_id": command_id,
             "node_generation": node["registration_generation"], "op_seq": op_seq,
             "artifact_sha256": artifact.sha256, "size": artifact.size,
             "url": "http://hub.local" + ops.artifact_path(artifact.sha256),
             "target_version": artifact.version, "target_build_hash": artifact.build_hash,
             "firmware_target": firmware_target, "fingerprint": fp}
    try:
        protocol.encode("cmd", probe)
    except protocol.ProtocolError as exc:
        raise ops.OtaRefused("labels_not_v1",
                             f"The artifact labels do not fit OTA v1 ({exc}).") from exc
    return op_seq, fp


# ── The status-channel service ──────────────────────────────────────────────

@dataclass
class StatusResult:
    outcome: str
    publish: list[tuple[str, bytes]] = field(default_factory=list)


class AdmissionService:
    """v1 status messages of ``nodegarden/{id}/status`` (routed here by the
    ack handler before any legacy processing). One instance per Hub process.

    ``publish(topic, payload: str, qos=1, retain=False)`` is the MQTT
    client's. ``gate``, ``clock`` and ``rng`` are injectable for tests;
    production uses ``operations.PRODUCTION_GATE``, UTC and ``secrets``.
    """

    def __init__(self, db, publish: Callable[..., None] | None = None, *,
                 firmware_store=None, gate: ops.OtaGate | None = None,
                 policy: OtaPolicy | None = None,
                 clock: Callable[[], datetime] | None = None,
                 rng: Callable[[int], str] | None = None):
        self._db = db
        self._publish = publish
        self._store = firmware_store
        self._gate = gate or ops.PRODUCTION_GATE
        self._policy = policy or DEFAULT_POLICY
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._rng = rng or secrets.token_hex
        self.counters: Counter[str] = Counter()

    def bind_firmware_store(self, store) -> None:
        """The store that verifies a bound artifact (A10), once it exists."""
        self._store = store

    # Entry point (paho network thread, via the ack handler). Never raises.
    def handle_status(self, node_id: str, payload: bytes) -> bool:
        try:
            result = self.on_status(node_id, payload)
        except Exception:
            log.exception("OTA admission: status of %s failed", node_id)
            return True
        self._send(result.publish)
        return True

    def _send(self, messages: list[tuple[str, bytes]]) -> None:
        if self._publish is None:
            return
        for topic, data in messages:
            try:
                self._publish(topic, data.decode("ascii"), qos=1, retain=False)
            except Exception:
                # Committed state stays; the node's retry gets the stored bytes.
                log.warning("OTA admission: publish to %s failed", topic, exc_info=True)

    def on_status(self, node_id: str, payload: bytes) -> StatusResult:
        result = self._on_status(node_id, bytes(payload))
        self.counters[result.outcome] += 1
        return result

    def _on_status(self, node_id: str, payload: bytes) -> StatusResult:
        parsed = protocol.parse("status", payload)
        if parsed.ok and parsed.kind == "admission_request":
            return self._admission(node_id, parsed.message, payload)
        if parsed.ok and parsed.kind in ("rejected", "already_current"):
            return self._reply(node_id, parsed.kind, parsed.message)
        if parsed.ok and parsed.kind == "progress":
            return StatusResult("progress_ignored")
        return self._ledger(node_id, parsed, payload)

    # ── §6.3 admission ──────────────────────────────────────────────────

    def _refused(self, req: dict, reason: str) -> bytes:
        return protocol.encode("cmd", {
            "cmd": "ota_authorize", "ota_v": 1, "decision": "refused", "reason": reason,
            "admission_nonce": req["admission_nonce"], "boot_id": req["boot_id"],
            "session_nonce": req["session_nonce"], "command_id": req["command_id"],
            "node_generation": req["node_generation"], "op_seq": req["op_seq"],
            "fingerprint": req["fingerprint"]})

    @staticmethod
    def _context(row_or_req) -> tuple:
        keys = ("node_generation", "command_id", "op_seq", "fingerprint", "boot_id",
                "session_nonce", "admission_nonce", "source_slot", "source_app_sha256",
                "source_image_len", "source_fw_version", "source_fw_build_hash", "dest_slot")
        return tuple(row_or_req[k] for k in keys)

    def _admission(self, node_id: str, req: dict, payload: bytes) -> StatusResult:
        topic = cmd_topic(node_id)
        # P2: outside any transaction, read-only. The artifact is verified
        # (file hash, may take time) only when no decision exists yet.
        conn = self._db.get_connection()
        pre = conn.execute("SELECT * FROM ota_operations WHERE command_id = ?",
                           (req["command_id"],)).fetchone()
        artifact_problem = "unverified"
        if pre is not None and conn.execute(
                "SELECT 1 FROM ota_admissions WHERE operation_id = ?",
                (pre["operation_id"],)).fetchone() is None:
            artifact_problem = ops.verify_bound_artifact(self._store, pre)
        with self._db.transaction() as txn:
            now = self._clock()
            now_iso = iso(now)
            # S1
            op = txn.execute("SELECT * FROM ota_operations WHERE command_id = ?",
                             (req["command_id"],)).fetchone()
            if op is None or op["node_id"] != node_id:
                return StatusResult("unknown_operation", [(topic, self._refused(req, "unknown_operation"))])
            # S2
            dec = txn.execute("SELECT * FROM ota_admissions WHERE operation_id = ?",
                              (op["operation_id"],)).fetchone()
            if dec is not None:
                if self._context(dec) == self._context(req):
                    return StatusResult("stored", [(topic, dec["response_json"].encode())])
                if dec["admission_nonce"] == req["admission_nonce"]:
                    self._conflict(txn, node_id, "admission",
                                   {"node_id": node_id, "admission_nonce": req["admission_nonce"]},
                                   dec["response_json"], payload, None, now_iso)
                    return StatusResult("admission_conflict",
                                        [(topic, self._refused(req, "admission_conflict"))])
                return StatusResult("already_admitted", [(topic, self._refused(req, "already_admitted"))])
            # S3
            reason = self._first_ineligible(txn, op, req, now_iso, pre, artifact_problem)
            if reason is not None:
                ops.record_evidence(txn, op, "hub", "admission_refused", "rejected_evidence",
                                    {"reason": reason}, now_iso, self._policy)
                return StatusResult(reason, [(topic, self._refused(req, reason))])
            # S4
            admission_id = "adm_" + self._hex128()
            response = protocol.encode("cmd", {
                "cmd": "ota_authorize", "ota_v": 1, "decision": "authorized",
                "admission_id": admission_id, "admission_nonce": req["admission_nonce"],
                "boot_id": req["boot_id"], "session_nonce": req["session_nonce"],
                "command_id": req["command_id"], "node_generation": req["node_generation"],
                "op_seq": req["op_seq"], "fingerprint": req["fingerprint"],
                "start_within_s": START_WITHIN_S, "install_within_s": INSTALL_WITHIN_S})
            txn.execute(
                """INSERT INTO ota_admissions (admission_id, operation_id, node_id,
                       node_generation, command_id, op_seq, fingerprint, boot_id,
                       session_nonce, admission_nonce, source_slot, source_app_sha256,
                       source_image_len, source_fw_version, source_fw_build_hash,
                       dest_slot, decided_at, response_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (admission_id, op["operation_id"], node_id, req["node_generation"],
                 req["command_id"], req["op_seq"], req["fingerprint"], req["boot_id"],
                 req["session_nonce"], req["admission_nonce"], req["source_slot"],
                 req["source_app_sha256"], req["source_image_len"], req["source_fw_version"],
                 req["source_fw_build_hash"], req["dest_slot"], now_iso, response.decode()))
            ops.record_evidence(txn, op, "hub", "admission_authorized", "applied",
                                {"admission_id": admission_id}, now_iso, self._policy)
        log.info("OTA admission: %s authorized %s", node_id, admission_id)
        return StatusResult("authorized", [(topic, response)])

    def _first_ineligible(self, txn, op, req, now_iso, pre, artifact_problem) -> str | None:
        """A1..A10 in order (§6.2); the first failure, or None."""
        if op["protocol_v"] != 1:
            return "unknown_operation"
        if (op["node_generation"], op["op_seq"], op["fingerprint"]) != (
                req["node_generation"], req["op_seq"], req["fingerprint"]):
            return "binding_mismatch"
        if op["state"] != "dispatched" or op["dispatch_attempted_at"] is None:      # A2
            return "operation_not_admissible"
        transport = txn.execute(                                                    # A3
            "SELECT delivery_status, expires_at FROM node_commands WHERE command_id = ?",
            (op["command_id"],)).fetchone()
        if transport is None or transport["delivery_status"] not in ("pending", "sent"):
            return "transport_closed"
        if transport["expires_at"] is not None and transport["expires_at"] <= now_iso:
            return "dispatch_expired"
        # A4-A6 read the CURRENT durable authority in this transaction: the
        # registration row and the grant body that the last committed
        # registration, generation, fence or hello change computed (§5.2,
        # Control Plane report §8.4). An earlier operation, dispatch or
        # published grant proves nothing about now.
        node = txn.execute("SELECT * FROM nodes WHERE node_id = ?", (op["node_id"],)).fetchone()
        authority = _authority(txn, op["node_id"])
        body = _current_grant(authority)
        if (node is None or node["removed_at"] is not None                         # A4
                or node["registration_generation"] != op["node_generation"]
                or body is None or body.get("registration") != "active"
                or body.get("node_generation") != op["node_generation"]
                or body.get("generation_ordinal") != _ordinal(txn, node)):
            return "registration_changed"
        if authority["fence"] is not None or body.get("authority") != "ok":       # A5
            return "authority_fenced"
        live = live_session(txn, op["node_id"])                                    # A6
        if (live is None or live.row["boot_id"] != req["boot_id"]
                or live.row["session_nonce"] != req["session_nonce"] or live.row["ota_v"] != 1
                or body.get("ota_v") != 1):
            return "session_mismatch"
        assoc = live.hello.get("assoc")                                            # A5, node side
        if (assoc is None or "fence" in assoc
                or assoc["node_generation"] != op["node_generation"]
                or assoc["generation_ordinal"] != body["generation_ordinal"]):
            # The live session's own association is not the grant's, or the
            # node reports a fence: it may not execute (§5.3, C-5).
            return "authority_fenced"
        if not ota_may_continue(live, self._gate):                                 # A7
            return "gate_closed"
        running = live.hello["running"]                                            # A8
        if (running.get("app_sha256") != req["source_app_sha256"]
                or running.get("image_len") != req["source_image_len"]
                or req["dest_slot"] == req["source_slot"]):
            return "source_mismatch"
        if txn.execute("SELECT 1 FROM ota_admissions WHERE node_id = ? AND admission_nonce = ?",  # A9
                       (op["node_id"], req["admission_nonce"])).fetchone() is not None:
            return "nonce_reused"
        binding = ("artifact_sha256", "artifact_size", "target_version", "target_build_hash")
        if (artifact_problem is not None or pre is None                             # A10
                or any(pre[k] != op[k] for k in binding)):
            return "artifact_unavailable"
        return None

    def _hex128(self) -> str:
        while True:
            value = self._rng(16)
            if value != "0" * 32:
                return value

    def _conflict(self, txn, node_id: str, kind: str, key: dict, original: str,
                  payload: bytes, receipt: bytes | None, now_iso: str):
        """Bounded append-only conflict record (§10.1.5); returns the row or None."""
        key_json = _canonical(key)
        digest = hashlib.sha256(payload).hexdigest()
        row = txn.execute("SELECT * FROM ota_protocol_conflicts WHERE kind = ? AND key_json = ? "
                          "AND conflicting_sha256 = ?", (kind, key_json, digest)).fetchone()
        if row is not None:
            return row
        kept = txn.execute("SELECT COUNT(*) FROM ota_protocol_conflicts WHERE node_id = ? "
                           "AND kind = ?", (node_id, kind)).fetchone()[0]
        if kept >= CONFLICTS_KEPT:
            txn.execute("UPDATE ota_node_authority SET conflicts_dropped = conflicts_dropped + 1 "
                        "WHERE node_id = ?", (node_id,))
            return None
        txn.execute(
            """INSERT INTO ota_protocol_conflicts (node_id, kind, key_json, original_sha256,
                   conflicting_sha256, payload_json, receipt_json, received_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (node_id, kind, key_json, hashlib.sha256(original.encode()).hexdigest(), digest,
             payload.decode("ascii"), receipt.decode() if receipt else None, now_iso))
        return txn.execute("SELECT * FROM ota_protocol_conflicts WHERE kind = ? AND key_json = ? "
                           "AND conflicting_sha256 = ?", (kind, key_json, digest)).fetchone()

    # ── §10.2 v1 stateless replies ───────────────────────────────────────

    def _reply(self, node_id: str, kind: str, m: dict) -> StatusResult:
        with self._db.transaction() as txn:
            now_iso = iso(self._clock())
            op = txn.execute("SELECT * FROM ota_operations WHERE command_id = ?",
                             (m["command_id"],)).fetchone()
            if (op is None or op["node_id"] != node_id or op["protocol_v"] != 1
                    or op["node_generation"] != m["node_generation"] or op["op_seq"] != m["op_seq"]):
                return StatusResult("reply_uncorrelated")
            if kind == "already_current" and (m["app_sha256"], m["image_len"]) != (
                    op["artifact_sha256"], op["artifact_size"]):
                ops.record_evidence(txn, op, "node", "already_current", "rejected_evidence",
                                    {"reason": "already_current_identity_mismatch"}, now_iso,
                                    self._policy)
                return StatusResult("rejected_evidence")
            detail = {"reason": m["reason"]} if kind == "rejected" else {
                "fw_version": m["fw_version"], "fw_build_hash": m["fw_build_hash"]}
            clean, dropped = ops.sanitize_event(kind, detail)
            result = ops.apply_node_event(txn, op, kind, clean, dropped, now_iso, self._policy)
        return StatusResult(f"reply_{result.disposition}")

    # ── §10.1.3 the receipt ledger ──────────────────────────────────────

    def _receipt(self, key: dict, digest: str, disposition: str, final: bool,
                 need: list[int] | None = None) -> bytes:
        message = {"cmd": "ota_receipt", "ota_v": 1, "command_id": key["command_id"],
                   "node_generation": key["node_generation"], "event_seq": key["event_seq"],
                   "payload_sha256": digest, "disposition": disposition, "final": final}
        if not final:
            message["need"] = need
        return protocol.encode("cmd", message)

    def _ledger(self, node_id: str, parsed, payload: bytes) -> StatusResult:
        # Outside a transaction: cap, canonical, the key fields (§10.1.3).
        if len(payload) > protocol.CHANNEL_CAPS["status"]:
            return StatusResult("ledger_unparsable")
        try:
            msg = protocol._parse_canonical(payload)
        except Exception:
            return StatusResult("ledger_unparsable")
        key = {"command_id": msg.get("command_id"), "node_generation": msg.get("node_generation"),
               "event_seq": msg.get("event_seq")}
        event = msg.get("status")
        if (msg.get("cmd") != "ota" or event not in protocol.DURABLE_EVENTS
                or not isinstance(key["command_id"], str) or not _CMD_ID.fullmatch(key["command_id"])
                or not isinstance(key["node_generation"], str)
                or not _GEN_ID.fullmatch(key["node_generation"])
                or type(key["event_seq"]) is not int or not 1 <= key["event_seq"] <= 3):
            return StatusResult("ledger_unparsable")   # dropped, counted; the node retries
        digest = hashlib.sha256(payload).hexdigest()
        topic = cmd_topic(node_id)
        with self._db.transaction() as txn:
            now_iso = iso(self._clock())
            if txn.execute("SELECT 1 FROM ota_node_authority WHERE node_id = ?",
                           (node_id,)).fetchone() is None:
                return StatusResult("ledger_no_node")
            row = self._row(txn, node_id, key)
            # L1
            if row is not None and row["payload_sha256"] == digest:
                if row["final"]:
                    return StatusResult("ledger_replayed", [(topic, row["receipt_json"].encode())])
                finalized = self._reconcile(txn, node_id, key, now_iso)
                row = self._row(txn, node_id, key)
                own = (row["receipt_json"].encode() if row["final"]
                       else self._staged_receipt(txn, row))
                return StatusResult("ledger_final" if row["final"] else "ledger_staged",
                                    [(topic, own)] + [(topic, r) for r in finalized if r != own])
            if row is not None:
                receipt = self._receipt(key, digest, "conflict", True)
                c = self._conflict(txn, node_id, "ledger", key, row["payload_json"], payload,
                                   receipt, now_iso)
                if c is None or c["receipt_json"] is None:
                    return StatusResult("ledger_conflict_dropped")
                return StatusResult("ledger_conflict", [(topic, c["receipt_json"].encode())])
            # L2
            op = txn.execute("SELECT * FROM ota_operations WHERE command_id = ?",
                             (key["command_id"],)).fetchone()
            if op is None or op["node_id"] != node_id:
                orphans = txn.execute("SELECT COUNT(*) FROM ota_event_receipts WHERE node_id = ? "
                                      "AND disposition = 'orphan'", (node_id,)).fetchone()[0]
                if orphans >= ORPHANS_KEPT:
                    txn.execute("UPDATE ota_node_authority SET orphans_dropped = orphans_dropped + 1 "
                                "WHERE node_id = ?", (node_id,))
                    return StatusResult("ledger_orphan_dropped")
                return self._final(txn, node_id, key, event, digest, payload, None, "orphan",
                                   None, now_iso, topic)
            # L3: structure and binding (never measured identity).
            if not self._bound(txn, op, parsed, event, key):
                return self._final(txn, node_id, key, event, digest, payload, op,
                                   "rejected_protocol", None, now_iso, topic)
            # L4
            node = txn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
            if node["removed_at"] is not None or node["registration_generation"] != op["node_generation"]:
                return self._final(txn, node_id, key, event, digest, payload, op, "superseded",
                                   None, now_iso, topic)
            # L5: inserted staged, with the staged receipt of this moment
            # (a staged row changes once only: to final, 019 trigger).
            # An event without predecessors (accepted, failed/admission) is
            # never left staged: L6 finalizes it in this transaction.
            need = self._need(txn, node_id, key, event, msg)
            staged = self._receipt(key, digest, "awaiting_predecessor", False, need) if need else None
            txn.execute(
                """INSERT INTO ota_event_receipts (node_id, node_generation, command_id, event_seq,
                       event, payload_sha256, payload_json, operation_id, received_at, final,
                       disposition, applied, need_json, receipt_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'awaiting_predecessor', 0, ?, ?)""",
                (node_id, key["node_generation"], key["command_id"], key["event_seq"], event,
                 digest, payload.decode("ascii"), op["operation_id"], now_iso,
                 json.dumps(need) if need else None, staged.decode() if staged else None))
            finalized = self._reconcile(txn, node_id, key, now_iso)
            row = self._row(txn, node_id, key)
            own = row["receipt_json"].encode() if row["final"] else self._staged_receipt(txn, row)
            return StatusResult("ledger_final" if row["final"] else "ledger_staged",
                                [(topic, own)] + [(topic, r) for r in finalized if r != own])

    @staticmethod
    def _bound(txn, op, parsed, event: str, key: dict) -> bool:
        """L3 (§10.1.3): the event is the strict v1 message of its kind (M1:
        every required field, in its domain) and is bound to this operation
        and its admission. An event that names an admission (every event but
        an admission-phase ``failed``; the codec enforces that split) other
        than an ``accepted`` must name THIS operation's decided admission;
        ``installed`` must come from the admitting boot and write the
        admitted destination slot. ``accepted`` is matched against the
        admission at L6 (``admission_unknown``). Failure events carry no
        boot constraint: R-A1 / R-A2 legitimately name a later boot."""
        if (not parsed.ok or parsed.kind != event or op["protocol_v"] != 1
                or key["node_generation"] != op["node_generation"]):
            return False
        m = parsed.message
        if m["op_seq"] != op["op_seq"]:
            return False
        if event == "accepted" or "admission_id" not in m:
            return True
        adm = txn.execute("SELECT * FROM ota_admissions WHERE operation_id = ?",
                          (op["operation_id"],)).fetchone()
        if adm is None or adm["admission_id"] != m["admission_id"]:
            return False
        if event == "installed":
            return m["boot_id"] == adm["boot_id"] and m["slot"] == adm["dest_slot"]
        return True

    @staticmethod
    def _v1_mismatch(txn, op, event: str, m: dict) -> bool:
        """M2 (§10.5): the reported identity (labels, hash, length) against
        the binding (``installed``, ``confirmed``), or against the admission's
        source identity (``rolled_back``). Not an L3 error: M3 projects it."""
        reported = (m.get("fw_version"), m.get("fw_build_hash"), m.get("app_sha256"),
                    m.get("image_len"))
        if event in ("installed", "confirmed"):
            return reported != (op["target_version"], op["target_build_hash"],
                                op["artifact_sha256"], op["artifact_size"])
        if event == "rolled_back":
            adm = txn.execute("SELECT * FROM ota_admissions WHERE operation_id = ?",
                              (op["operation_id"],)).fetchone()
            return adm is None or reported != (adm["source_fw_version"], adm["source_fw_build_hash"],
                                               adm["source_app_sha256"], adm["source_image_len"])
        return False

    @staticmethod
    def _row(txn, node_id: str, key: dict):
        return txn.execute(
            "SELECT * FROM ota_event_receipts WHERE node_id = ? AND node_generation = ? "
            "AND command_id = ? AND event_seq = ?",
            (node_id, key["node_generation"], key["command_id"], key["event_seq"])).fetchone()

    def _final(self, txn, node_id, key, event, digest, payload, op, disposition, h3b,
               now_iso, topic) -> StatusResult:
        receipt = self._receipt(key, digest, disposition, True)
        txn.execute(
            """INSERT INTO ota_event_receipts (node_id, node_generation, command_id, event_seq,
                   event, payload_sha256, payload_json, operation_id, received_at, final,
                   disposition, applied, h3b_disposition, receipt_json, finalized_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0, ?, ?, ?)""",
            (node_id, key["node_generation"], key["command_id"], key["event_seq"], event,
             digest, payload.decode("ascii"), op["operation_id"] if op is not None else None,
             now_iso, disposition, h3b, receipt.decode(), now_iso))
        return StatusResult(f"ledger_{disposition}", [(topic, receipt)])

    def _reconcile(self, txn, node_id: str, key: dict, now_iso: str) -> list[bytes]:
        """L6-L8 for the group (node, generation, command) to a fixed point.

        Updates staged rows only (never a second insert); returns the final
        receipts of every row finalized here, in event_seq order.
        """
        group = (node_id, key["node_generation"], key["command_id"])
        finalized: list[bytes] = []
        for _ in range(3):
            changed = False
            rows = {r["event_seq"]: r for r in txn.execute(
                "SELECT * FROM ota_event_receipts WHERE node_id = ? AND node_generation = ? "
                "AND command_id = ? ORDER BY event_seq", group)}
            for seq in (1, 2, 3):
                r = rows.get(seq)
                if r is None or r["final"]:
                    continue
                m = json.loads(r["payload_json"])
                preds = PRED.get(r["event"], ()) if r["event"] != "failed" else (
                    (1,) if "admission_id" in m else ())
                if not all(p in rows and rows[p]["final"] for p in preds):
                    continue
                op = txn.execute("SELECT * FROM ota_operations WHERE operation_id = ?",
                                 (r["operation_id"],)).fetchone()
                # L6, k = 1: the admission this `accepted` names, decided for
                # this operation, with its nonce, in the admitting boot (T02
                # is written only in the admitting connection, §4.5.6).
                if r["event"] == "accepted" and txn.execute(
                        "SELECT 1 FROM ota_admissions WHERE operation_id = ? AND admission_id = ? "
                        "AND admission_nonce = ? AND boot_id = ?",
                        (op["operation_id"], m["admission_id"], m["admission_nonce"],
                         m["boot_id"])).fetchone() is None:
                    disposition, h3b = "retained", "admission_unknown"
                elif any(not rows[p]["applied"] for p in preds):
                    disposition, h3b = "retained", "predecessor_not_applied"
                else:
                    # The fields H3-B keeps for this event (its sanitizer's
                    # table); the rest of the strict message is in the ledger.
                    detail = {k: m[k] for k in ops.NODE_EVENT_FIELDS.get(r["event"], ()) if k in m}
                    clean, dropped = ops.sanitize_event(r["event"], detail)
                    reported = ((m["app_sha256"], m["image_len"])
                                if r["event"] in ("installed", "confirmed") else None)
                    result = ops.apply_node_event(txn, op, r["event"], clean, dropped, now_iso,
                                                  self._policy,
                                                  self._v1_mismatch(txn, op, r["event"], m), reported)
                    disposition, h3b = (("applied", None) if result.disposition == "applied"
                                        else ("retained", result.disposition))
                receipt = self._receipt(dict(zip(("command_id", "node_generation", "event_seq"),
                                                 (r["command_id"], r["node_generation"], seq))),
                                        r["payload_sha256"], disposition, True)
                txn.execute(
                    "UPDATE ota_event_receipts SET final = 1, disposition = ?, applied = ?, "
                    "h3b_disposition = ?, need_json = NULL, receipt_json = ?, finalized_at = ? "
                    "WHERE receipt_id = ?",
                    (disposition, 1 if disposition == "applied" else 0, h3b, receipt.decode(),
                     now_iso, r["receipt_id"]))
                finalized.append(receipt)
                changed = True
            if not changed:
                break
        return finalized

    @staticmethod
    def _need(txn, node_id: str, key: dict, event: str, m: dict) -> list[int]:
        """L7: the chain's predecessors absent from the ledger; with all
        present but staged, the chain (``need`` is a seq_set1). [] only for
        an event without predecessors, which is never staged."""
        preds = PRED.get(event, ()) if event != "failed" else ((1,) if "admission_id" in m else ())
        present = {x[0] for x in txn.execute(
            "SELECT event_seq FROM ota_event_receipts WHERE node_id = ? AND "
            "node_generation = ? AND command_id = ?",
            (node_id, key["node_generation"], key["command_id"]))}
        need = sorted(p for p in preds if p not in present)
        return need or sorted(preds)

    def _staged_receipt(self, txn, row) -> bytes:
        """L8 for a row still staged: its receipt as of now (not stored)."""
        key = {"command_id": row["command_id"], "node_generation": row["node_generation"],
               "event_seq": row["event_seq"]}
        need = self._need(txn, row["node_id"], key, row["event"], json.loads(row["payload_json"]))
        return self._receipt(key, row["payload_sha256"], "awaiting_predecessor", False, need)
