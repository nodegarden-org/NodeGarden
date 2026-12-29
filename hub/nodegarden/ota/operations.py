"""Persistent OTA operations (H3-B1).

One operation is one operator request to install one immutable artifact on
one node registration. It owns exactly one ``'ota'`` row in ``node_commands``,
which stays a pure MQTT transport: the generic delivery, retry, expiry and
ack rules apply to it unchanged, and ``started`` keeps meaning "terminal" for
every other command. Everything the transport cannot express — download,
install, reboot, confirmation, health, and "outcome unknown" — is tracked here
(schema: migration 018).

What this module guarantees:

* **Bound identity.** Artifact SHA-256 and size, version and build hash, the
  node generation and a target-policy snapshot are written once, in the same
  transaction as the transport row. Nothing here, and nothing in SQLite,
  re-resolves "the current firmware" later.
* **One unresolved operation per node.** ``unknown`` counts: an outcome the
  hub does not know blocks the next OTA until evidence or a lifecycle boundary
  resolves it.
* **No success without evidence.** ``succeeded`` needs a confirmation from a
  new boot running the bound identity plus repeated health observations of
  that boot. ``started``/``accepted`` and ``already_current`` never succeed.
* **Honest timeouts.** Before a dispatch attempt an operation may expire;
  after one, a missing answer makes it ``unknown`` — never ``expired`` or
  ``failed``.

Integration (H3-B2): the delivery engine dispatches through
``verify_bound_artifact``, ``mark_dispatch_attempt`` and ``delivery_payload``
and runs ``reconcile_deadlines`` every tick; the ack handler routes
``cmd:"ota"`` to ``record_node_event``; the telemetry pipelines offer messages
to ``observe_telemetry``. Production creates V1 operations through the update
route for eligible live sessions reporting executor ``ready``. The legacy
capability predicate remains closed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable

from ..commands import service as command_service
from ..commands.service import create_command, iso
from ..flash.targets import FirmwareTargetError, resolve_board_firmware_target
from ..lifecycle import active_registration
from .firmware_store import FirmwareIntegrityError
from .policy import DEFAULT_POLICY, OtaPolicy


# ── States and transitions ─────────────────────────────────────

ACTIVE_STATES = ("queued", "dispatched", "downloading", "installed", "verifying")
UNRESOLVED_STATES = ACTIVE_STATES + ("unknown",)
TERMINAL_STATES = (
    "succeeded", "failed", "rolled_back", "declined",
    "expired", "cancelled", "abandoned",
)
STATES = UNRESOLVED_STATES + TERMINAL_STATES

# Mirrors the ``ota_operation_transition_guard`` trigger exactly (a test
# compares the two pair by pair). queued -> unknown/abandoned exist only for
# a transport that shows a send the operation never recorded; queued ->
# failed only for a hub-established pre-dispatch failure (W1).
TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"dispatched", "expired", "cancelled", "unknown",
                         "abandoned", "failed"}),
    "dispatched": frozenset({"downloading", "installed", "declined", "failed",
                             "unknown", "abandoned"}),
    "downloading": frozenset({"installed", "failed", "unknown", "abandoned"}),
    "installed": frozenset({"verifying", "rolled_back", "unknown", "abandoned"}),
    "verifying": frozenset({"succeeded", "rolled_back", "unknown", "abandoned"}),
    "unknown": frozenset({"installed", "verifying", "failed", "rolled_back",
                          "abandoned"}),
    **{state: frozenset() for state in TERMINAL_STATES},
}

TARGET_POLICY_SOURCE = "board_profile_release_target_v1"

# The only failures the hub may establish itself, and only before any
# possible send (W1). Must match the CHECK in migration 018.
PREDISPATCH_FAILURE_REASONS = frozenset({
    "artifact_missing",            # the bound artifact is not on this hub
    "artifact_integrity_failed",   # its bytes no longer match its SHA-256
    "artifact_contested",          # records on this hub disagree about it
    "artifact_mismatch",           # it is not the identity the operation bound
})
# verify_bound_artifact's answer when the store cannot vouch *right now*
# (scan not complete, I/O): not a failure, just not this delivery tick.
ARTIFACT_NOT_NOW = "not_now"
# An ArtifactBinding whose bytes nobody checked for v1 (only bind_artifact does).
ARTIFACT_NOT_CHECKED = "artifact_not_checked"

# Commands that change what the node runs or persists, or its runtime mode.
# While an OTA operation is unresolved they are held back by delivery, and an
# active one blocks creating the operation. Telemetry is never affected, nor
# are find, camera_capture, image_ack and calibrate_abort (which only returns
# the node to normal operation).
OTA_CONFLICTING_COMMANDS = frozenset({
    "config", "calibrate", "calibrate_save", "sleep", "on_demand",
})

# Ack status spellings that mean the same planned F1 event. The contract
# (§6) calls the first node answer 'started'.
NODE_EVENT_ALIASES = {"started": "accepted"}

# ── Node event protocol (planned, F1) ──────────────────────────
#
# Each event names its permitted detail fields and their kind. Anything else
# is dropped and counted, never stored: the event log is bounded evidence, not
# a mirror of whatever a node sends.
_FIELDS: dict[str, dict[str, str]] = {
    "accepted": {},
    "progress": {"bytes": "count", "total": "count"},
    "rejected": {"reason": "token"},
    "already_current": {"fw_version": "label", "fw_build_hash": "label"},
    "failed": {"reason": "token", "bytes": "count"},
    "installed": {"boot_id": "label", "fw_version": "label",
                  "fw_build_hash": "label", "app_sha256": "sha256"},
    "confirmed": {"boot_id": "label", "fw_version": "label",
                  "fw_build_hash": "label", "img_state": "token",
                  "reset_reason": "label", "app_sha256": "sha256"},
    "rolled_back": {"boot_id": "label", "fw_version": "label",
                    "fw_build_hash": "label", "reason": "token"},
}
NODE_EVENTS = tuple(_FIELDS)
NODE_EVENT_FIELDS: dict[str, tuple[str, ...]] = {e: tuple(f) for e, f in _FIELDS.items()}
_REQUIRED: dict[str, tuple[str, ...]] = {
    "already_current": ("fw_version", "fw_build_hash"),
    "installed": ("boot_id",),
    "confirmed": ("boot_id", "fw_version", "fw_build_hash", "img_state"),
    "rolled_back": ("boot_id",),
}

_TOKEN = re.compile(r"[a-z][a-z0-9_]{0,63}")
_LABEL = re.compile(r"[!-~]{1,128}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MAX_COUNT = 2 ** 31 - 1


# ── Errors and results ─────────────────────────────────────────

class OtaRefused(Exception):
    """A request the hub will not turn into an operation, with a reason code."""

    def __init__(self, code: str, message: str, *,
                 operation_id: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.operation_id = operation_id


class OtaOperationConflict(OtaRefused):
    """The node already has an unresolved operation (never superseded)."""


class OtaIdempotencyConflict(OtaRefused):
    """A request key was reused with different canonical parameters."""


class OtaRequestKeyConflict(OtaIdempotencyConflict):
    """The request key already names another request (artifact or node set).

    A property of the whole request, not of one node, so the API refuses
    the request as a whole wherever this is discovered — including inside
    the creation transaction, after another request committed the key.
    The registration and target-policy replay conflicts stay per node.
    """


@dataclass(frozen=True)
class ArtifactBinding:
    """The artifact identity an operation binds, read from a verified open."""

    sha256: str
    size: int
    version: str
    build_hash: str
    # Why the bytes are not a v1 OTA candidate (``image_identity.check``),
    # None when they are. Only ``bind_artifact`` reads the bytes; any other
    # construction is unchecked and refused for v1 (fail closed).
    v1_incompatibility: str | None = ARTIFACT_NOT_CHECKED


@dataclass(frozen=True)
class TargetPolicySnapshot:
    """What the board/release contract says, not a property of the binary."""

    board_profile_id: str
    board_target: str
    release_target: str
    source: str = TARGET_POLICY_SOURCE


@dataclass(frozen=True)
class CreateResult:
    # created | replayed | already_current (a no-op: no operation exists)
    outcome: str
    operation: dict | None

    @property
    def created(self) -> bool:
        return self.outcome == "created"


@dataclass(frozen=True)
class EventResult:
    # applied | duplicate | out_of_order | ignored_terminal | rejected_evidence
    # (stored when within bounds) or progress | uncorrelated |
    # unsupported_event | no_verifying_operation | stale_boot | too_early
    # (never stored).
    disposition: str
    operation_id: str | None = None
    from_state: str | None = None
    to_state: str | None = None
    recorded: bool = False


def _no_executor(executor: str) -> bool:
    """Gates must explicitly opt in to an executor."""
    return False


@dataclass(frozen=True)
class OtaGate:
    """The conditions under which an operation may be created at all.

    ``node_capable`` is the legacy (H3-B) capability; v1 operations use the
    contract's creation readiness instead (``admission.creation_problems``),
    which asks ``accepts_executor`` about the live session's ``executor``.
    """

    global_enabled: Callable[[], bool]
    node_capable: Callable[[sqlite3.Connection, sqlite3.Row], bool]
    accepts_executor: Callable[[str], bool] = _no_executor


def _global_gate_open() -> bool:
    # Read at call time: the gate is the command service's list, not a copy.
    return "ota" in command_service.FIRMWARE_SUPPORTED_COMMANDS


def node_reports_ota_capability(conn, node) -> bool:
    """Production disables the legacy OTA protocol for every registration."""
    return False


PRODUCTION_GATE = OtaGate(_global_gate_open, node_reports_ota_capability,
                          accepts_executor=lambda executor: executor == "ready")


# ── Small helpers ──────────────────────────────────────────────

def _at(value: datetime | str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    if value.tzinfo is None:
        raise ValueError("OTA timestamps must be timezone-aware")
    return value


def _plus(value: str, seconds: int) -> str:
    return iso(_at(value) + timedelta(seconds=seconds))


def _row(conn, operation_id: str):
    return conn.execute(
        "SELECT * FROM ota_operations WHERE operation_id = ?", (operation_id,)
    ).fetchone()


def operation_to_dict(row) -> dict:
    return {key: row[key] for key in row.keys()}


def get_operation(conn, operation_id: str) -> dict | None:
    row = _row(conn, operation_id)
    return operation_to_dict(row) if row is not None else None


def operation_events(conn, operation_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM ota_operation_events WHERE operation_id = ? "
        "ORDER BY seq", (operation_id,),
    ).fetchall()
    return [{key: r[key] for key in r.keys()} for r in rows]


def _valid(kind: str, value) -> bool:
    if kind == "count":
        return (isinstance(value, int) and not isinstance(value, bool)
                and 0 <= value <= _MAX_COUNT)
    if not isinstance(value, str):
        return False
    pattern = {"token": _TOKEN, "label": _LABEL, "sha256": _SHA256}[kind]
    return pattern.fullmatch(value) is not None


def _sanitize(event: str, detail) -> tuple[dict, int]:
    allowed = _FIELDS[event]
    if detail is None:
        return {}, 0
    if not isinstance(detail, dict):
        return {}, 1
    clean, dropped = {}, 0
    for key, value in detail.items():
        kind = allowed.get(key) if isinstance(key, str) else None
        if kind is None or not _valid(kind, value):
            dropped += 1
            continue
        clean[key] = value
    return clean, dropped


def _detail_json(body: dict, dropped: int, policy: OtaPolicy) -> str | None:
    body = dict(body)
    if dropped:
        body["dropped_fields"] = dropped
    if not body:
        return None
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    if len(text.encode("ascii")) > policy.event_detail_max_bytes:
        text = json.dumps({"oversize": True, "dropped_fields": dropped},
                          sort_keys=True, separators=(",", ":"))
    return text


def _record(txn, op, *, source: str, event: str, disposition: str,
            to_state: str | None, detail: str | None, now: str,
            policy: OtaPolicy) -> bool:
    """Append one event; state changes always, the rest within bounds.

    Returns whether the event was stored. Only the bookkeeping columns are
    touched here, which the terminal-final trigger still permits.
    """
    applied = disposition == "applied"
    if not applied and op["events_recorded"] >= policy.events_per_operation_max:
        txn.execute(
            "UPDATE ota_operations SET events_dropped = events_dropped + 1, "
            "updated_at = ? WHERE operation_id = ?",
            (now, op["operation_id"]),
        )
        return False
    seq = op["events_recorded"] + 1
    txn.execute(
        """INSERT INTO ota_operation_events (operation_id, seq, recorded_at,
               source, event, disposition, from_state, to_state, detail_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (op["operation_id"], seq, now, source, event, disposition,
         op["state"], to_state or op["state"], detail),
    )
    txn.execute(
        "UPDATE ota_operations SET events_recorded = ?, last_event_at = ?, "
        "updated_at = ? WHERE operation_id = ?",
        (seq, now, now, op["operation_id"]),
    )
    return True


def _transition(txn, op, to_state: str, now: str, **fields) -> None:
    """Move one operation, guarded on the state it was read in."""
    if to_state not in TRANSITIONS[op["state"]]:
        raise AssertionError(f"illegal OTA transition {op['state']}->{to_state}")
    columns = {"state": to_state, "updated_at": now, **fields}
    if to_state in TERMINAL_STATES:
        columns.setdefault("terminal_at", now)
        columns["phase_deadline_at"] = None
    elif to_state == "unknown":
        columns.setdefault("unknown_at", now)
        columns["phase_deadline_at"] = None
    assignments = ", ".join(f"{name} = ?" for name in columns)
    changed = txn.execute(
        f"UPDATE ota_operations SET {assignments} "
        "WHERE operation_id = ? AND state = ?",
        (*columns.values(), op["operation_id"], op["state"]),
    ).rowcount
    if changed != 1:
        raise AssertionError("OTA operation changed under its own transaction")


# ── Artifact and target policy ─────────────────────────────────

def _read_checked(fd: int, size: int, sha256: str) -> bytes | None:
    """The descriptor's bytes when they hash to ``sha256``, else None."""
    chunks, offset = [], 0
    while offset < size:
        chunk = os.pread(fd, min(size - offset, 1 << 20), offset)
        if not chunk:
            return None
        chunks.append(chunk)
        offset += len(chunk)
    data = b"".join(chunks)
    return data if hashlib.sha256(data).hexdigest() == sha256 else None


def bind_artifact(store, sha256: str,
                  policy: OtaPolicy = DEFAULT_POLICY) -> ArtifactBinding:
    """Open and verify one stored artifact and return what an operation binds.

    The same gate as every hand-out path (scan state, contradiction check,
    SHA-256 and size through the open descriptor); the size bound is the one
    read from that descriptor, not the manifest's claim. A storage error is
    ``artifact_unreadable`` (try again), never ``artifact_not_found``.

    The v1 compatibility (``image_identity.check``: NGFWID1/NGFWID2 labels
    equal the stored ones, target, protocol sets, ``dv=1``) is decided here,
    on the bytes read through that descriptor and hashed again, for uploaded
    and bundled artifacts alike. It is recorded, not raised: only a v1
    creation refuses on it, and nothing here changes what the store or the
    USB paths accept.
    """
    from . import image_identity
    if not isinstance(sha256, str) or _SHA256.fullmatch(sha256) is None:
        raise OtaRefused("invalid_artifact", "Not a SHA-256 artifact name.")
    try:
        opened = store.open_artifact_strict(sha256)
    except FirmwareIntegrityError as exc:
        raise OtaRefused("artifact_unavailable", str(exc)) from exc
    except OSError as exc:
        raise OtaRefused("artifact_unreadable",
                         "The artifact could not be read right now.") from exc
    if opened is None:
        raise OtaRefused("artifact_not_found", "No such artifact on this hub.")
    artifact, fd = opened
    try:
        size = os.fstat(fd).st_size
        data = (_read_checked(fd, size, sha256)
                if size <= policy.app_slot_max_bytes else b"")
    except OSError as exc:
        raise OtaRefused("artifact_unreadable",
                         "The artifact could not be read right now.") from exc
    finally:
        os.close(fd)
    if data is None:
        raise OtaRefused("artifact_unavailable",
                         "The artifact's bytes do not match its SHA-256.")
    incompatibility = (
        "artifact_too_large" if size > policy.app_slot_max_bytes else
        image_identity.check(data, artifact.version, artifact.build_hash,
                             policy)["reason_code"])
    return ArtifactBinding(sha256, size, artifact.version, artifact.build_hash,
                           incompatibility)


def _validate_binding(artifact: ArtifactBinding, policy: OtaPolicy) -> None:
    if (not isinstance(artifact.sha256, str)
            or _SHA256.fullmatch(artifact.sha256) is None):
        raise OtaRefused("invalid_artifact", "Not a SHA-256 artifact name.")
    if (not isinstance(artifact.size, int) or isinstance(artifact.size, bool)
            or artifact.size <= 0):
        raise OtaRefused("invalid_artifact", "The artifact has no usable size.")
    if artifact.size > policy.app_slot_max_bytes:
        raise OtaRefused("artifact_too_large",
                         "The artifact does not fit the application slot.")
    for label in (artifact.version, artifact.build_hash):
        if not isinstance(label, str) or _LABEL.fullmatch(label) is None:
            raise OtaRefused("invalid_artifact",
                             "The artifact identity is not a valid label.")


def target_policy_snapshot(conn, node, policy: OtaPolicy = DEFAULT_POLICY
                           ) -> TargetPolicySnapshot:
    """The node's board target against this hub's release target.

    Fail-closed: an unknown board, an unmapped profile or a different target
    refuses. Matching here is a statement about the configured contract only.
    """
    board_profile_id = node["board_profile_id"]
    if not board_profile_id:
        raise OtaRefused("target_unknown",
                         "This node has no known board profile.")
    try:
        board_target = resolve_board_firmware_target(conn, board_profile_id)
    except FirmwareTargetError as exc:
        raise OtaRefused("target_unknown", str(exc)) from exc
    if board_target != policy.store_release_target:
        raise OtaRefused(
            "target_mismatch",
            "This node's board needs a different firmware target.")
    return TargetPolicySnapshot(board_profile_id, board_target,
                                policy.store_release_target)


def _snapshot_of(op) -> TargetPolicySnapshot:
    return TargetPolicySnapshot(
        op["target_policy_board_profile_id"],
        op["target_policy_board_target"],
        op["target_policy_release_target"],
        op["target_policy_source"],
    )


# ── Creation ───────────────────────────────────────────────────

def _canonical_node_ids(node_id: str, request_node_ids) -> list[str]:
    ids = [node_id] if request_node_ids is None else list(request_node_ids)
    if not ids or not all(isinstance(i, str) and i for i in ids):
        raise OtaRefused("invalid_request", "Node ids must be non-empty text.")
    if node_id not in ids:
        raise OtaRefused("invalid_request",
                         "The node is not part of the request.")
    return sorted(set(ids))


def request_digest(artifact_sha256: str, node_ids: Iterable[str]) -> str:
    """The canonical identity of one client request: one artifact, a node set."""
    canonical = json.dumps(
        {"v": 1, "artifact_sha256": artifact_sha256,
         "node_ids": sorted(set(node_ids))},
        sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _replay(txn, request_key: str, digest: str, node_id: str,
            policy: OtaPolicy) -> CreateResult | None:
    stored = txn.execute(
        "SELECT * FROM ota_requests WHERE request_key = ?", (request_key,)
    ).fetchone()
    if stored is None:
        return None
    if stored["request_digest"] != digest:
        raise OtaRequestKeyConflict(
            "idempotency_conflict",
            "This request key was used for a different node set or artifact.")
    op = txn.execute(
        "SELECT * FROM ota_operations WHERE request_key = ? AND node_id = ?",
        (request_key, node_id),
    ).fetchone()
    if op is None:
        # The key is known but produced no operation for this node (it was
        # refused, or this node's part of a batch never ran): evaluate anew.
        return None
    node = active_registration(txn, node_id)
    if node is None or node["registration_generation"] != op["node_generation"]:
        raise OtaIdempotencyConflict(
            "idempotency_conflict",
            "This request key belongs to a previous registration of the node.",
            operation_id=op["operation_id"])
    try:
        current = target_policy_snapshot(txn, node, policy)
    except OtaRefused:
        current = None
    if current != _snapshot_of(op):
        raise OtaIdempotencyConflict(
            "idempotency_conflict",
            "The node's target policy changed since this request key was used.",
            operation_id=op["operation_id"])
    return CreateResult("replayed", operation_to_dict(op))


def _insert_operation(txn, *, operation_id: str, command_id: str, node,
                      request_key: str | None, artifact: ArtifactBinding,
                      snapshot: TargetPolicySnapshot, runtime, deadline: str,
                      now: str, v1: tuple[int, str] | None = None) -> None:
    # v1 (§6.6): protocol_v 1 with the op_seq just allocated and the §4.3
    # fingerprint; legacy rows carry none of the three (019 insert guard).
    protocol_v, op_seq, fingerprint = (1, v1[0], v1[1]) if v1 else (None, None, None)
    txn.execute(
        """INSERT INTO ota_operations (
               operation_id, command_id, node_id, node_generation, request_key,
               artifact_sha256, artifact_size, target_version,
               target_build_hash, target_policy_source,
               target_policy_board_profile_id, target_policy_board_target,
               target_policy_release_target, from_fw_version,
               from_fw_build_hash, state, phase_deadline_at, events_recorded,
               last_event_at, created_at, updated_at, protocol_v, op_seq,
               fingerprint)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?,
                   1, ?, ?, ?, ?, ?, ?)""",
        (operation_id, command_id, node["node_id"],
         node["registration_generation"], request_key, artifact.sha256,
         artifact.size, artifact.version, artifact.build_hash, snapshot.source,
         snapshot.board_profile_id, snapshot.board_target,
         snapshot.release_target,
         runtime["fw_version"] if runtime else None,
         runtime["fw_build_hash"] if runtime else None,
         deadline, now, now, now, protocol_v, op_seq, fingerprint),
    )
    txn.execute(
        """INSERT INTO ota_operation_events (operation_id, seq, recorded_at,
               source, event, disposition, from_state, to_state, detail_json)
           VALUES (?, 1, ?, 'hub', 'created', 'applied', 'queued', 'queued',
                   ?)""",
        (operation_id, now, json.dumps(
            {"artifact_sha256": artifact.sha256,
             "target_policy": snapshot.source,
             "target": snapshot.release_target},
            sort_keys=True, separators=(",", ":"))),
    )


def _current_runtime(conn, node):
    """Runtime facts of this registration only; a previous one's never count."""
    return conn.execute(
        "SELECT fw_version, fw_build_hash, power_policy "
        "FROM node_runtime_state WHERE node_id = ? AND generation_id = ?",
        (node["node_id"], node["registration_generation"]),
    ).fetchone()


def _eligibility_problems(conn, node, gate: OtaGate, policy: OtaPolicy,
                          protocol_v: int | None = None, now: str | None = None):
    """Every reason this registration cannot get a new operation, in order.

    Yields ``OtaRefused`` (or ``OtaOperationConflict``) instances. Creation
    raises the first; the status reports their codes. The per-node checks
    after capability only run for a node that reports OTA support: for any
    other node they would describe a hypothetical.

    ``protocol_v=1`` (§6.6): after the unresolved-operation check (D-b),
    ``ota_creation_ready`` (§4.4 (2)) replaces the legacy capability.
    """
    if node["provisioning_state"] != "provisioned":
        yield OtaRefused("node_not_provisioned",
                         "Only a provisioned node can be updated.")
    unresolved = unresolved_operation(conn, node["node_id"])
    if unresolved is not None:
        code = ("ota_outcome_unknown" if unresolved["state"] == "unknown"
                else "ota_in_progress")
        yield OtaOperationConflict(
            code, "This node already has an unresolved OTA operation.",
            operation_id=unresolved["operation_id"])
    if protocol_v == 1:
        from . import admission  # the v1 predicates (§4.4); imports this module
        readiness = admission.creation_problems(conn, node, gate, now)
        if readiness:
            # Every code, for the status; creation raises the first.
            for code in readiness:
                yield OtaRefused(code, "The node is not ready for a v1 OTA operation.")
            return
    elif not gate.node_capable(conn, node):
        yield OtaRefused("node_ota_unsupported",
                         "This node does not report OTA support.")
        return
    try:
        target_policy_snapshot(conn, node, policy)
    except OtaRefused as refused:
        yield refused
    runtime = _current_runtime(conn, node)
    # Battery and backup nodes report no battery level; unknown is not
    # eligible (contract §7), and neither is an unknown power policy.
    if runtime is None or runtime["power_policy"] != "wired":
        yield OtaRefused("power_policy_not_eligible",
                         "Only a wired node can be updated.")
    # An active 'ota' transport of the unresolved operation is that
    # operation, already reported above; any other one is a stray.
    blocking = sorted(OTA_CONFLICTING_COMMANDS
                      | (set() if unresolved is not None else {"ota"}))
    busy = conn.execute(
        "SELECT command_id, cmd_type FROM node_commands "
        "WHERE node_id = ? AND delivery_status IN ('pending', 'sent') "
        f"AND cmd_type IN ({','.join('?' * len(blocking))}) "
        "ORDER BY cmd_type = 'config' DESC LIMIT 1",
        (node["node_id"], *blocking),
    ).fetchone()
    if busy is not None:
        code = {"config": "config_pending",
                "ota": "ota_transport_active"}.get(busy["cmd_type"],
                                                   "command_pending")
        yield OtaRefused(code, "Another command must finish first.")


def assess_node(conn, node_id: str, gate: OtaGate = PRODUCTION_GATE,
                policy: OtaPolicy = DEFAULT_POLICY,
                now: datetime | str | None = None) -> dict:
    """Read-only OTA capability and eligibility of one node, for the status
    and the node-detail ``ota_update`` action.

    The same authorities, in the same order, as ``create_operation`` behind
    ``POST /api/ota/update``: the hub-wide gate first (while it is closed
    nothing else is evaluated, exactly as creation refuses before reading
    anything), then the protocol creation would select
    (``admission.select_protocol``) and that protocol's checks
    (``_eligibility_problems``; for v1 the §4.4 (2) readiness on the live
    session snapshot). ``reason_codes[0]`` is the code creation refuses with.
    Artifact-level refusals (``artifact_*``, ``hub_url_not_v1``) belong to
    a request and are not node facts, so they are not assessed here.

    ``capability``: v1 when creation would select v1; the legacy capability
    otherwise. A v1 session whose executor the gate does not accept is
    ``executor_not_accepted``, anything else ``node_ota_unsupported``.
    """
    from . import admission
    node = active_registration(conn, node_id)
    protocol_v = (admission.select_protocol(conn, node_id, gate)
                  if node is not None else None)
    live = admission.live_session(conn, node_id) if node is not None else None
    if protocol_v == 1:
        capable, capability_code = True, None
    elif node is not None and gate.node_capable(conn, node):
        capable, capability_code = True, None
    elif admission.ota_protocol_compatible(live):
        capable, capability_code = False, "executor_not_accepted"
    else:
        capable, capability_code = False, "node_ota_unsupported"
    reasons: list[str] = []
    if not gate.global_enabled():
        reasons.append("firmware_not_supported")
    elif node is None:
        reasons.append("node_not_found")
    else:
        reasons.extend(p.code for p in _eligibility_problems(
            conn, node, gate, policy, protocol_v, iso(_at(now))))
    if not capable and not {"node_ota_unsupported",
                            "executor_not_accepted"} & set(reasons):
        reasons.append(capability_code)
    return {
        "capability": {
            "capable": capable,
            "reason_code": capability_code,
            "protocol_v": protocol_v,
            "executor": live.row["executor"] if live is not None else None,
        },
        "eligibility": {"eligible": not reasons, "reason_codes": reasons},
    }


def create_operation(
    db,
    *,
    node_id: str,
    artifact: ArtifactBinding,
    request_key: str | None = None,
    request_node_ids: Iterable[str] | None = None,
    gate: OtaGate = PRODUCTION_GATE,
    policy: OtaPolicy = DEFAULT_POLICY,
    now: datetime | str | None = None,
    protocol_v: int | None = None,
    hub_base_url: str | None = None,
) -> CreateResult:
    """Create the transport row, the operation and its first event, atomically.

    ``artifact`` comes from ``bind_artifact`` (verified before the
    transaction, so no hashing happens under the write lock).
    ``request_key`` is the client's idempotency key for the whole request;
    ``request_node_ids`` is that request's node set (one node by default), so
    a batch shares one key and a reuse with another set is a conflict.

    Raises ``OtaRefused`` (or a subclass) with a reason code. Returns
    ``already_current`` without creating anything when the hub already sees
    the node running the bound identity.

    v1 only, before anything is written: the bound bytes must be a v1
    candidate (``artifact.v1_incompatibility``, decided by
    ``bind_artifact``), and, when the caller passes the hub's
    ``hub_base_url``, the download URL built from it at dispatch must fit
    the v1 ``url`` domain (§4.2.3). Otherwise the dispatch attempt would be
    recorded and the command then not encode, leaving an ``unknown``
    operation that blocks the node: ``hub_url_not_v1`` refuses up front.
    """
    now_dt = _at(now)
    now_iso = iso(now_dt)
    _validate_binding(artifact, policy)
    if request_key is not None and (
            not isinstance(request_key, str)
            or _LABEL.fullmatch(request_key) is None):
        raise OtaRefused("invalid_request_key",
                         "A request key is 1-128 printable ASCII characters.")
    node_ids = _canonical_node_ids(node_id, request_node_ids)
    if not gate.global_enabled():
        raise OtaRefused("firmware_not_supported",
                         "OTA is not enabled on this hub.")
    digest = (request_digest(artifact.sha256, node_ids)
              if request_key is not None else None)

    try:
        with db.transaction() as txn:
            if request_key is not None:
                replayed = _replay(txn, request_key, digest, node_id, policy)
                if replayed is not None:
                    return replayed

            # Fresh creation only: a durable replay above already names its
            # operation, whatever the URL setting says now.
            if protocol_v == 1:
                if artifact.v1_incompatibility is not None:
                    raise OtaRefused(artifact.v1_incompatibility,
                                     "The artifact is not an OTA v1 candidate.")
                if hub_base_url is not None:
                    from . import protocol
                    if not protocol._url(artifact_url(hub_base_url,
                                                      artifact.sha256)):
                        raise OtaRefused(
                            "hub_url_not_v1",
                            "The hub's HUB_BASE_URL does not give a valid "
                            "OTA v1 download URL (plain http://host[:port], "
                            "at most 163 characters in all).")

            node = active_registration(txn, node_id)
            if node is None:
                raise OtaRefused("node_not_found", "Node not found.")
            # Generation and eligibility are (re)checked here, inside the
            # creation transaction, with the same rules the status reports.
            problem = next(_eligibility_problems(txn, node, gate, policy,
                                                 protocol_v, now_iso), None)
            if problem is not None:
                raise problem
            snapshot = target_policy_snapshot(txn, node, policy)
            runtime = _current_runtime(txn, node)
            # M6 (§10.5): a v1 operation is never suppressed on label
            # equality; a node already running the artifact answers
            # already_current with its hash and length (-> declined).
            if protocol_v is None and (
                    runtime["fw_version"] == artifact.version
                    and runtime["fw_build_hash"] == artifact.build_hash):
                return CreateResult("already_current", None)

            if request_key is not None and txn.execute(
                    "SELECT 1 FROM ota_requests WHERE request_key = ?",
                    (request_key,)).fetchone() is None:
                txn.execute(
                    "INSERT INTO ota_requests (request_key, request_digest, "
                    "artifact_sha256, node_ids_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (request_key, digest, artifact.sha256,
                     json.dumps(node_ids, separators=(",", ":")), now_iso),
                )

            transport = create_command(
                txn, node_id, "ota", payload=None, origin="user",
                expects_ack=True, restart_expected=True, created_at=now_dt,
            )
            deadline = _plus(now_iso, policy.queued_dispatch_ttl_seconds)
            txn.execute(
                "UPDATE node_commands SET expires_at = ? WHERE command_id = ?",
                (deadline, transport["command_id"]),
            )
            operation_id = f"ota_{secrets.token_hex(16)}"
            v1 = None
            if protocol_v == 1:
                from . import admission
                v1 = admission.allocate_v1(
                    txn, node, transport["command_id"], artifact,
                    snapshot.release_target)
            _insert_operation(
                txn, operation_id=operation_id,
                command_id=transport["command_id"], node=node,
                request_key=request_key, artifact=artifact,
                snapshot=snapshot, runtime=runtime, deadline=deadline,
                now=now_iso, v1=v1,
            )
            return CreateResult("created",
                                operation_to_dict(_row(txn, operation_id)))
    except sqlite3.IntegrityError as exc:
        # The serialized checks above make this unreachable; the indexes are
        # the backstop, and a backstop that fires is still a refusal.
        raise OtaOperationConflict(
            "ota_in_progress", f"Refused by a uniqueness rule: {exc}") from exc


# ── Dispatch intent (for H3-B2's delivery path) ────────────────

def mark_dispatch_attempt(db, operation_id: str, *,
                          now: datetime | str | None = None,
                          gate: OtaGate = PRODUCTION_GATE,
                          policy: OtaPolicy = DEFAULT_POLICY) -> bool:
    """Persist the intent to publish, before publishing (AD-4).

    Returns whether the caller may publish. Only a queued or dispatched
    operation whose transport is still pending and not past its dispatch
    TTL (``expires_at``, compared with ``now``) qualifies — the TTL can run
    out while the artifact is being verified, after delivery selected the
    row. After this commits, the operation can no longer be called safely
    expired.
    """
    now_iso = iso(_at(now))
    with db.transaction() as txn:
        op = _row(txn, operation_id)
        if op is None or op["state"] not in ("queued", "dispatched"):
            return False
        if op["protocol_v"] == 1:
            # Authority may have changed while delivery verified the artifact.
            from . import admission
            node = active_registration(txn, op["node_id"])
            if not admission.ota_dispatch_eligible(txn, node, op, gate, now):
                return False
        transport = txn.execute(
            "SELECT delivery_status, expires_at FROM node_commands "
            "WHERE command_id = ?", (op["command_id"],),
        ).fetchone()
        if transport is None or transport["delivery_status"] != "pending":
            return False
        if (transport["expires_at"] is not None
                and transport["expires_at"] <= now_iso):
            return False
        if op["state"] == "queued":
            _record(txn, op, source="hub", event="dispatch_attempted",
                    disposition="applied", to_state="dispatched", detail=None,
                    now=now_iso, policy=policy)
            _transition(txn, op, "dispatched", now_iso,
                        dispatch_attempted_at=now_iso, dispatch_attempts=1)
        else:
            # Redeliveries are counted, not logged: bounded evidence.
            txn.execute(
                "UPDATE ota_operations SET dispatch_attempts = "
                "dispatch_attempts + 1, updated_at = ? "
                "WHERE operation_id = ? AND state = 'dispatched'",
                (now_iso, operation_id),
            )
        return True


def fail_before_dispatch(db, operation_id: str, reason: str, *,
                         now: datetime | str | None = None,
                         policy: OtaPolicy = DEFAULT_POLICY) -> bool:
    """Record a hub-established failure for an operation never sent (W1).

    Only a recognised pre-dispatch reason, only while the operation is queued
    with no dispatch intent, and only while its transport is still pending
    with no send and no publish attempt. Returns False — and changes
    nothing — otherwise: after any possible send the honest answer is
    ``unknown``, which only the deadline may give. Schema guards enforce the
    same conditions (migration 018).
    """
    if reason not in PREDISPATCH_FAILURE_REASONS:
        raise ValueError(f"not a pre-dispatch failure: {reason!r}")
    now_iso = iso(_at(now))
    with db.transaction() as txn:
        op = _row(txn, operation_id)
        if (op is None or op["state"] != "queued"
                or op["dispatch_attempted_at"] is not None):
            return False
        unsent = txn.execute(
            "SELECT 1 FROM node_commands WHERE command_id = ? "
            "AND delivery_status = 'pending' AND last_sent_at IS NULL "
            "AND delivery_attempts = 0", (op["command_id"],),
        ).fetchone()
        if unsent is None:
            return False
        _record(txn, op, source="hub", event="predispatch_failed",
                disposition="applied", to_state="failed",
                detail=_detail_json({"reason": reason}, 0, policy),
                now=now_iso, policy=policy)
        _transition(txn, op, "failed", now_iso, outcome_reason=reason,
                    outcome_source="hub")
        # The trigger finds the operation already terminal and leaves it.
        txn.execute(
            """UPDATE node_commands SET delivery_status = 'failed',
                   failure_reason = ?, terminal_at = ?,
                   ack_deadline_at = NULL, next_attempt_at = NULL
               WHERE command_id = ? AND delivery_status = 'pending'""",
            (reason, now_iso, op["command_id"]),
        )
        return True


# ── Delivery support (H3-B2) ───────────────────────────────────

def unresolved_operation(conn, node_id: str):
    """The node's unresolved operation row (at most one), or None."""
    return conn.execute(
        "SELECT * FROM ota_operations WHERE node_id = ? AND state IN "
        f"({','.join('?' * len(UNRESOLVED_STATES))})",
        (node_id, *UNRESOLVED_STATES),
    ).fetchone()


def verify_bound_artifact(store, operation) -> str | None:
    """Check the operation's bound artifact through the hand-out gate.

    Returns None when it is present, intact, uncontested and exactly the
    bound identity (SHA-256 via the store's verified open, size from the open
    descriptor, version and build hash from its record). Returns
    ``ARTIFACT_NOT_NOW`` when the store cannot answer at the moment — scan
    incomplete, or any storage error — or one of
    ``PREDISPATCH_FAILURE_REASONS``. ``artifact_missing`` only for an
    artifact the store proves absent (``open_artifact_strict``), never for
    one it merely could not read. Never consults "current".
    """
    from .firmware_store import (FirmwareIdentityContested,
                                 FirmwareStoreUnverified)
    if store is None:
        return ARTIFACT_NOT_NOW
    sha256 = operation["artifact_sha256"]
    try:
        opened = store.open_artifact_strict(sha256)
    except FirmwareStoreUnverified:
        return ARTIFACT_NOT_NOW
    except FirmwareIdentityContested:
        return "artifact_contested"
    except FirmwareIntegrityError:
        return "artifact_integrity_failed"
    except OSError:
        return ARTIFACT_NOT_NOW
    if opened is None:
        return "artifact_missing"
    artifact, fd = opened
    try:
        size = os.fstat(fd).st_size
    except OSError:
        return ARTIFACT_NOT_NOW
    finally:
        os.close(fd)
    if (artifact.sha256 != sha256 or size != operation["artifact_size"]
            or artifact.version != operation["target_version"]
            or artifact.build_hash != operation["target_build_hash"]):
        return "artifact_mismatch"
    return None


def artifact_path(sha256: str) -> str:
    """The content-addressed download path; never the 'current' alias."""
    if _SHA256.fullmatch(sha256) is None:
        raise ValueError("not a SHA-256 artifact name")
    return f"/api/ota/artifacts/{sha256}.bin"


def artifact_url(hub_base_url: str, sha256: str) -> str:
    """The download URL a dispatch sends: ``HUB_BASE_URL`` plus the path."""
    return hub_base_url.rstrip("/") + artifact_path(sha256)


def delivery_payload(operation, hub_base_url: str) -> dict:
    """The OTA command body, built from the operation row alone.

    Every field is a bound, immutable column; the URL path is a pure function
    of the bound SHA-256. The delivery engine adds ``command_id`` and
    ``node_generation`` as it does for every command.
    """
    return {
        "cmd": "ota",
        "artifact_sha256": operation["artifact_sha256"],
        "size": operation["artifact_size"],
        "url": artifact_url(hub_base_url, operation["artifact_sha256"]),
        "target_version": operation["target_version"],
        "target_build_hash": operation["target_build_hash"],
        "firmware_target": operation["target_policy_release_target"],
    }


def still_dispatchable(conn, operation_id: str, *,
                       now: datetime | str | None = None) -> bool:
    """Last read-only check immediately before a publish (B3.5).

    The dispatch intent was committed a moment ago; this confirms that the
    operation, its transport and the registration it was bound to are all
    still the ones the intent was for, and that the transport's dispatch TTL
    has not run out by ``now`` — a removal, generation change or expiry that
    landed in between would otherwise still reach the broker. It narrows the
    window to the publish call itself and cannot close it: the broker and
    the node's own session queue a QoS 1 message beyond the hub's reach,
    which is why F1 must reject any command whose ``node_generation`` is not
    the node's current one.
    """
    now_iso = iso(_at(now))
    row = conn.execute(
        """SELECT o.state, o.node_generation, nc.delivery_status,
                  nc.expires_at, n.registration_generation, n.removed_at
             FROM ota_operations o
             JOIN node_commands nc ON nc.command_id = o.command_id
             JOIN nodes n ON n.node_id = o.node_id
            WHERE o.operation_id = ?""", (operation_id,),
    ).fetchone()
    return (row is not None and row["state"] == "dispatched"
            and row["delivery_status"] == "pending"
            and (row["expires_at"] is None or row["expires_at"] > now_iso)
            and row["removed_at"] is None
            and row["registration_generation"] == row["node_generation"])


def held_commands(conn, node_id: str) -> list[dict]:
    """Pending commands delivery holds back because of an unresolved OTA."""
    if unresolved_operation(conn, node_id) is None:
        return []
    kinds = sorted(OTA_CONFLICTING_COMMANDS)
    rows = conn.execute(
        "SELECT command_id, cmd_type, created_at FROM node_commands "
        "WHERE node_id = ? AND delivery_status = 'pending' "
        f"AND cmd_type IN ({','.join('?' * len(kinds))}) "
        "ORDER BY created_at, command_id",
        (node_id, *kinds),
    ).fetchall()
    return [{"command_id": r["command_id"], "cmd_type": r["cmd_type"],
             "created_at": r["created_at"], "hold_reason": "ota_unresolved"}
            for r in rows]


# ── Projection (H3-B3) ─────────────────────────────────────────

# What each state does and does not establish. The status and the operation
# detail repeat these words verbatim, so an operator never has to infer them.
STATE_SEMANTICS: dict[str, tuple[str, str, str]] = {
    # state: (state class, installation outcome, explanation)
    "queued": ("active", "pending",
               "Waiting for its first dispatch. Nothing was sent to the node."),
    "dispatched": ("active", "pending",
                   "A dispatch attempt was recorded; it is written before "
                   "the publish, so the command may or may not have reached "
                   "the node. The node has not answered."),
    "downloading": ("active", "pending",
                    "The node accepted the command, which completes its "
                    "transport. No installation has been reported yet."),
    "installed": ("active", "pending",
                  "The node reported the image written, verified and "
                  "selected for boot. It has not confirmed a new boot yet."),
    "verifying": ("active", "pending",
                  "A new boot confirmed the bound firmware. The hub is "
                  "collecting health evidence; nothing is verified yet."),
    "unknown": ("unresolved", "unknown",
                "The hub cannot tell what the node did. This still blocks "
                "OTA for the node and keeps its artifact; only node "
                "evidence or the end of the registration resolves it."),
    "succeeded": ("terminal", "installed_and_verified",
                  "Verified: a new boot ran the bound firmware and was "
                  "observed healthy repeatedly."),
    "failed": ("terminal", "not_installed",
               "The installation did not happen: either the node reported a "
               "failure before switching images, or the hub refused before "
               "anything was sent."),
    "rolled_back": ("terminal", "rolled_back",
                    "The node reported that the new image was rejected at "
                    "boot and the previous image runs."),
    "declined": ("terminal", "not_installed",
                 "The node did not attempt the installation (it rejected "
                 "the command or reported already running the target — a "
                 "claim, not a verified result)."),
    "expired": ("terminal", "not_installed",
                "Never sent: the dispatch window ended first."),
    "cancelled": ("terminal", "not_installed",
                  "Never sent: closed before any dispatch (gate, removal or "
                  "re-registration)."),
    "abandoned": ("terminal", "unknown",
                  "Closed administratively after a possible dispatch, "
                  "because the node was removed or re-registered. This does "
                  "not establish an installation outcome: the node may or "
                  "may not have installed the firmware."),
}


def outcome_class(row) -> str | None:
    """Who established a terminal outcome, as one stable word."""
    state, source = row["state"], row["outcome_source"]
    if state not in TERMINAL_STATES:
        return None
    if state == "succeeded":
        return "verified_success"
    if state == "failed":
        return ("hub_predispatch_failure" if source == "hub"
                else "node_reported_failure")
    if state == "rolled_back":
        return "node_reported_rollback"
    if state == "declined":
        return "node_declined"
    if state in ("expired", "cancelled"):
        return "never_dispatched"
    return "administrative_closure"


def _state_block(row) -> dict:
    state_class, installation, explanation = STATE_SEMANTICS[row["state"]]
    return {"state": row["state"], "state_class": state_class,
            "installation_outcome": installation,
            "explanation": explanation}


def operation_summary(row, transport=None) -> dict:
    """The bounded projection of one operation used in lists and results.

    ``delivery_status`` is the transport's (MQTT) status, kept for
    compatibility with the earlier ``pending_ota`` shape. It is never an
    installation result: a 'completed' transport only means the node
    answered.
    """
    return {
        "operation_id": row["operation_id"],
        "command_id": row["command_id"],
        "node_generation": row["node_generation"],
        # 1 for a v1 operation (§6.6), None for a legacy (H3-B) row.
        "protocol_v": row["protocol_v"],
        "delivery_status": transport["delivery_status"] if transport else None,
        **_state_block(row),
        "outcome_class": outcome_class(row),
        "outcome_reason": row["outcome_reason"],
        "unknown_reason": row["unknown_reason"],
        "artifact_sha256": row["artifact_sha256"],
        "target_version": row["target_version"],
        "target_build_hash": row["target_build_hash"],
        "created_at": row["created_at"],
        "phase_deadline_at": row["phase_deadline_at"],
        "terminal_at": row["terminal_at"],
    }


def _summary_with_transport(conn, row) -> dict:
    transport = conn.execute(
        "SELECT delivery_status FROM node_commands WHERE command_id = ?",
        (row["command_id"],),
    ).fetchone()
    return operation_summary(row, transport)


def pending_operation_summary(conn, node_id: str) -> dict | None:
    """The node's unresolved operation (``unknown`` included), or None."""
    row = unresolved_operation(conn, node_id)
    return _summary_with_transport(conn, row) if row is not None else None


def latest_terminal_operation_summary(conn, node_id: str) -> dict | None:
    """The node's most recently created terminal operation (any
    registration), or None: the last known outcome, discoverable after a
    reload next to ``pending_operation_summary``. Creation order is the
    event log's: every operation's ``created`` event is written in its
    creation transaction, and ``event_id`` (INTEGER PRIMARY KEY, rows never
    deleted) only grows, whatever the wall clock did.
    """
    row = conn.execute(
        "SELECT o.* FROM ota_operations o JOIN ota_operation_events e "
        "ON e.operation_id = o.operation_id AND e.seq = 1 "  # its 'created' event
        f"WHERE o.node_id = ? AND o.state IN ({','.join('?' * len(TERMINAL_STATES))}) "
        "ORDER BY e.event_id DESC LIMIT 1", (node_id, *TERMINAL_STATES)).fetchone()
    return _summary_with_transport(conn, row) if row is not None else None


def summarize_operation(conn, operation_id: str) -> dict | None:
    row = _row(conn, operation_id)
    return _summary_with_transport(conn, row) if row is not None else None


DETAIL_EVENT_LIMIT = 50


def operation_detail(conn, operation_id: str,
                     policy: OtaPolicy = DEFAULT_POLICY) -> dict | None:
    """The full, bounded, well-defined projection of one operation.

    Every field is a named column; the event list carries the latest
    ``DETAIL_EVENT_LIMIT`` entries without their stored detail, so no
    node-supplied payload is echoed. There are no credentials anywhere in an
    operation to leak.
    """
    row = _row(conn, operation_id)
    if row is None:
        return None
    transport = conn.execute(
        "SELECT delivery_status, ack_status, last_sent_at, acked_at, "
        "delivery_attempts, expires_at FROM node_commands "
        "WHERE command_id = ?", (row["command_id"],),
    ).fetchone()
    events = conn.execute(
        "SELECT seq, recorded_at, source, event, disposition, from_state, "
        "to_state FROM ota_operation_events WHERE operation_id = ? "
        "ORDER BY seq DESC LIMIT ?", (operation_id, DETAIL_EVENT_LIMIT),
    ).fetchall()
    return {
        "operation_id": row["operation_id"],
        "node_id": row["node_id"],
        "node_generation": row["node_generation"],
        "command_id": row["command_id"],
        "request_key": row["request_key"],
        # §6.6: protocol 1 with its op_seq and §4.3 fingerprint; all three
        # None for a legacy (H3-B) row.
        "protocol": {"protocol_v": row["protocol_v"], "op_seq": row["op_seq"],
                     "fingerprint": row["fingerprint"]},
        "artifact": {
            "sha256": row["artifact_sha256"],
            "size": row["artifact_size"],
            "version": row["target_version"],
            "build_hash": row["target_build_hash"],
            "download_path": artifact_path(row["artifact_sha256"]),
        },
        "target_policy": {
            "source": row["target_policy_source"],
            "board_profile_id": row["target_policy_board_profile_id"],
            "board_target": row["target_policy_board_target"],
            "release_target": row["target_policy_release_target"],
            "verified_property_of_binary": False,
        },
        "from_firmware": {"version": row["from_fw_version"],
                          "build_hash": row["from_fw_build_hash"]},
        **_state_block(row),
        "outcome": {
            "class": outcome_class(row),
            "reason": row["outcome_reason"],
            "source": row["outcome_source"],
        },
        "unknown_reason": row["unknown_reason"],
        "transport": {
            "note": "MQTT delivery of the command only; never an "
                    "installation result.",
            "delivery_status": transport["delivery_status"] if transport else None,
            "ack_status": transport["ack_status"] if transport else None,
            "last_sent_at": transport["last_sent_at"] if transport else None,
            "acked_at": transport["acked_at"] if transport else None,
            "delivery_attempts": (transport["delivery_attempts"]
                                  if transport else None),
            "expires_at": transport["expires_at"] if transport else None,
        },
        "timestamps": {name: row[name] for name in (
            "created_at", "dispatch_attempted_at", "accepted_at",
            "installed_at", "confirmed_at", "unknown_at", "terminal_at",
            "phase_deadline_at", "updated_at")},
        "evidence": {
            "dispatch_attempts": row["dispatch_attempts"],
            "installed_boot_id": row["installed_boot_id"],
            "confirmed_boot_id": row["confirmed_boot_id"],
            "confirmed_fw_version": row["confirmed_fw_version"],
            "confirmed_fw_build_hash": row["confirmed_fw_build_hash"],
            "health_observations": row["health_observations"],
            "health_observations_required": policy.health_minimum_observations,
            "events_recorded": row["events_recorded"],
            "events_dropped": row["events_dropped"],
        },
        "events": [{key: e[key] for key in e.keys()} for e in events],
        "events_truncated": row["events_recorded"] > len(events),
    }


# ── Node events ────────────────────────────────────────────────

def _complete_transport(txn, op, ack_status: str, now: str) -> None:
    """The node answered: the transport's job is done (generic semantics)."""
    txn.execute(
        """UPDATE node_commands SET delivery_status = 'completed',
               ack_status = ?, acked_at = ?, terminal_at = ?,
               last_sent_at = COALESCE(last_sent_at, ?),
               ack_deadline_at = NULL, next_attempt_at = NULL,
               failure_reason = NULL
           WHERE command_id = ? AND delivery_status IN ('pending', 'sent')""",
        (ack_status, now, now, op["dispatch_attempted_at"], op["command_id"]),
    )


def _fail_transport(txn, op, now: str, *, rejected_reason: str | None) -> None:
    if rejected_reason is not None:
        txn.execute(
            """UPDATE node_commands SET delivery_status = 'failed',
                   ack_status = 'rejected', ack_reason = ?,
                   failure_reason = ?, acked_at = ?, terminal_at = ?,
                   ack_deadline_at = NULL, next_attempt_at = NULL
               WHERE command_id = ?
                 AND delivery_status IN ('pending', 'sent')""",
            (rejected_reason, rejected_reason, now, now, op["command_id"]),
        )
    else:
        txn.execute(
            """UPDATE node_commands SET delivery_status = 'failed',
                   failure_reason = 'ota_failed', terminal_at = ?,
                   ack_deadline_at = NULL, next_attempt_at = NULL
               WHERE command_id = ?
                 AND delivery_status IN ('pending', 'sent')""",
            (now, op["command_id"]),
        )


def _identity_matches(op, clean: dict) -> bool:
    return (clean.get("fw_version") == op["target_version"]
            and clean.get("fw_build_hash") == op["target_build_hash"])


def _apply(txn, op, event: str, clean: dict, dropped: int, now: str,
           policy: OtaPolicy, v1_mismatch: bool = False,
           reported: tuple[str, int] | None = None):
    """Decide one node event. Returns (disposition, to_state, fields, extra).

    The operation's own transition happens in the caller; transport updates
    happen after it, so the transport trigger always finds the operation
    already moved and leaves it alone.

    ``v1_mismatch`` (v1 receipt ledger only, M2/M3 of the architecture
    §10.5): the event's full reported identity (labels, hash, length)
    differs from the binding (``installed``, ``confirmed``) or from the
    admission's source identity (``rolled_back``). The ledger computes it
    from the strict v1 message; legacy callers never set it.

    ``reported`` (v1 only, M4): the event's reported (app_sha256, image_len),
    written in the same UPDATE as the ``installed`` / ``verifying``
    transition. Migration 019 requires the pair for those v1 states and
    checks it equals the binding (write-once); M2 has already compared it.
    """
    state = op["state"]
    if event == "accepted":
        if state == "dispatched":
            return ("applied", "downloading",
                    {"accepted_at": now,
                     "phase_deadline_at": _plus(now,
                                                policy.download_install_seconds)},
                    ("complete", "started"))
        if state == "downloading":
            return ("duplicate", None, None, None)
        return ("out_of_order", None, None, None)

    if event == "progress":
        if state == "downloading":
            return ("progress", None, None, None)
        return ("out_of_order", None, None, None)

    if event == "rejected":
        if state == "dispatched":
            reason = clean.get("reason", "node_rejected")
            return ("applied", "declined",
                    {"outcome_reason": reason, "outcome_source": "node"},
                    ("reject", reason))
        return ("out_of_order", None, None, None)

    if event == "already_current":
        # A claim, never a verified success (C4).
        if state == "dispatched":
            return ("applied", "declined",
                    {"outcome_reason": "node_reports_already_current",
                     "outcome_source": "node"},
                    ("complete", "already_current"))
        return ("out_of_order", None, None, None)

    if event == "failed":
        if state in ("dispatched", "downloading") or (
                state == "unknown" and op["installed_at"] is None):
            return ("applied", "failed",
                    {"outcome_reason": clean.get("reason", "install_failed"),
                     "outcome_source": "node"},
                    ("fail", None) if state == "dispatched" else None)
        return ("out_of_order", None, None, None)

    if event == "installed":
        boot_id = clean["boot_id"]
        if v1_mismatch:
            # M3: a v1 installed identity that is not the binding's is
            # unknown where that transition is permitted, else evidence only.
            if state in ("downloading", "dispatched"):
                return ("applied", "unknown",
                        {"unknown_reason": "installed_identity_mismatch"},
                        ("complete", "started") if state == "dispatched" else None)
            return ("rejected_evidence", None, None, None)
        if state in ("downloading", "dispatched") or (
                state == "unknown" and op["installed_at"] is None):
            fields = {"installed_at": now, "installed_boot_id": boot_id,
                      "phase_deadline_at": _plus(now, policy.reboot_confirm_seconds)}
            if reported is not None:
                fields.update(installed_app_sha256=reported[0], installed_image_len=reported[1])
            return ("applied", "installed", fields,
                    ("complete", "started") if state == "dispatched" else None)
        if state == "installed" and boot_id == op["installed_boot_id"]:
            return ("duplicate", None, None, None)
        return ("out_of_order", None, None, None)

    if event == "confirmed":
        boot_id = clean["boot_id"]
        if state == "verifying":
            if (boot_id == op["confirmed_boot_id"]
                    and _identity_matches(op, clean)):
                return ("duplicate", None, None, None)
            return ("out_of_order", None, None, None)
        # From unknown only while no confirmation was ever recorded:
        # confirmation evidence is write-once.
        resumable = (state == "unknown" and op["installed_at"] is not None
                     and op["confirmed_at"] is None)
        if state != "installed" and not resumable:
            return ("out_of_order", None, None, None)
        if clean["img_state"] != "valid":
            # Not confirmed yet (e.g. pending_verify): evidence, no change.
            return ("rejected_evidence", None, None, None)
        contradiction = None
        if boot_id == op["installed_boot_id"]:
            contradiction = "confirm_without_reboot"
        elif not _identity_matches(op, clean) or v1_mismatch:
            contradiction = "confirmed_identity_mismatch"
        if contradiction is not None:
            if state == "installed":
                return ("applied", "unknown",
                        {"unknown_reason": contradiction}, None)
            return ("rejected_evidence", None, None, None)
        fields = {"confirmed_at": now, "confirmed_boot_id": boot_id,
                  "confirmed_fw_version": clean["fw_version"],
                  "confirmed_fw_build_hash": clean["fw_build_hash"],
                  "phase_deadline_at": _plus(
                      now, policy.health_observation_window_seconds)}
        if reported is not None:
            fields.update(confirmed_app_sha256=reported[0], confirmed_image_len=reported[1])
        return ("applied", "verifying", fields, None)

    if event == "rolled_back":
        if state in ("installed", "verifying") or (
                state == "unknown" and op["installed_at"] is not None):
            if clean["boot_id"] == op["installed_boot_id"]:
                # A rollback without a reboot is not one.
                return ("rejected_evidence", None, None, None)
            if v1_mismatch:
                # M3: the running image after a v1 rollback is not the
                # admission's source image.
                if state in ("installed", "verifying"):
                    return ("applied", "unknown",
                            {"unknown_reason": "rollback_identity_mismatch"}, None)
                return ("rejected_evidence", None, None, None)
            return ("applied", "rolled_back",
                    {"outcome_reason": clean.get("reason", "rolled_back"),
                     "outcome_source": "node"},
                    None)
        return ("out_of_order", None, None, None)

    raise AssertionError(event)


def record_node_event(
    db,
    *,
    node_id: str,
    command_id: str,
    node_generation: str,
    event: str,
    detail: dict | None = None,
    now: datetime | str | None = None,
    policy: OtaPolicy = DEFAULT_POLICY,
) -> EventResult:
    """Apply one legacy node-reported OTA event.

    Correlation is strict: the legacy operation is found by ``command_id``,
    and both the node and the node generation must be the ones it was bound
    to — an event without a generation is never accepted, whatever the
    registration's legacy compatibility. Terminal operations are never
    rewritten; late events are kept as bounded evidence.
    """
    now_iso = iso(_at(now))
    if event not in _FIELDS:
        return EventResult("unsupported_event")
    if (not isinstance(command_id, str) or not command_id
            or not isinstance(node_generation, str) or not node_generation):
        return EventResult("uncorrelated")
    clean, dropped = _sanitize(event, detail)

    with db.transaction() as txn:
        op = txn.execute(
            "SELECT * FROM ota_operations WHERE command_id = ? AND protocol_v IS NULL",
            (command_id,),
        ).fetchone()
        if (op is None or op["node_id"] != node_id
                or op["node_generation"] != node_generation):
            return EventResult("uncorrelated")
        return apply_node_event(txn, op, event, clean, dropped, now_iso,
                                policy)


def apply_node_event(txn, op, event: str, clean: dict, dropped: int,
                     now_iso: str, policy: OtaPolicy = DEFAULT_POLICY,
                     v1_mismatch: bool = False,
                     reported: tuple[str, int] | None = None) -> EventResult:
    """The H3-B decision of one correlated node event, in the caller's open
    transaction (record, transition, transport): the body of
    ``record_node_event``, shared with the v1 receipt ledger (§10.1.3 L6),
    which correlates and bounds the event itself. ``clean`` comes from
    ``sanitize_event``; ``v1_mismatch`` and ``reported`` are the ledger's M2
    verdict and M4 pair (see ``_apply``)."""
    state = op["state"]
    detail_text = _detail_json(clean, dropped, policy)

    if state in TERMINAL_STATES:
        stored = _record(txn, op, source="node", event=event,
                         disposition="ignored_terminal", to_state=None,
                         detail=detail_text, now=now_iso, policy=policy)
        return EventResult("ignored_terminal", op["operation_id"],
                           state, state, stored)

    missing = [name for name in _REQUIRED.get(event, ())
               if name not in clean]
    if missing:
        body = dict(clean)
        body["missing_fields"] = sorted(missing)
        stored = _record(txn, op, source="node", event=event,
                         disposition="rejected_evidence", to_state=None,
                         detail=_detail_json(body, dropped, policy),
                         now=now_iso, policy=policy)
        return EventResult("rejected_evidence", op["operation_id"],
                           state, state, stored)

    disposition, to_state, fields, transport = _apply(
        txn, op, event, clean, dropped, now_iso, policy, v1_mismatch, reported)
    if disposition == "progress":
        return EventResult("progress", op["operation_id"], state, state)
    stored = _record(txn, op, source="node", event=event,
                     disposition=disposition, to_state=to_state,
                     detail=detail_text, now=now_iso, policy=policy)
    if disposition != "applied":
        return EventResult(disposition, op["operation_id"], state, state,
                           stored)

    _transition(txn, op, to_state, now_iso, **fields)
    if transport is not None:
        kind, value = transport
        if kind == "complete":
            _complete_transport(txn, op, value, now_iso)
        elif kind == "reject":
            _fail_transport(txn, op, now_iso, rejected_reason=value)
        else:
            _fail_transport(txn, op, now_iso, rejected_reason=None)
    return EventResult("applied", op["operation_id"], state, to_state,
                       stored)


def sanitize_event(event: str, detail) -> tuple[dict, int]:
    """The H3-B detail sanitizer, for callers outside this module."""
    return _sanitize(event, detail)


def record_evidence(txn, op, source: str, event: str, disposition: str,
                    detail: dict | None, now_iso: str,
                    policy: OtaPolicy = DEFAULT_POLICY) -> bool:
    """Evidence without a state change, bounded like every non-applied event
    (§6.1, §6.3: ``admission_authorized`` applied, ``admission_refused``
    rejected_evidence; §10.2: a v1 ``already_current`` whose identity is not
    the binding, rejected_evidence)."""
    return _record(txn, op, source=source, event=event,
                   disposition=disposition, to_state=None,
                   detail=_detail_json(detail or {}, 0, policy),
                   now=now_iso, policy=policy)


# ── Health verification (evidence for H3-B2/F1) ────────────────

def _health_satisfied(op, policy: OtaPolicy) -> bool:
    """Every counted observation is already a qualifying one (after the
    health minimum, inside the window, a strictly later uptime of the
    confirmed boot); success needs enough of them."""
    if op["confirmed_at"] is None or op["health_first_at"] is None:
        return False
    return (op["health_observations"] >= policy.health_minimum_observations
            and op["health_first_at"]
            >= _plus(op["confirmed_at"], policy.health_minimum_seconds)
            and op["health_last_at"]
            <= _plus(op["confirmed_at"],
                     policy.health_observation_window_seconds))


def _succeed(txn, op, now: str, policy: OtaPolicy) -> None:
    _record(txn, op, source="hub", event="verified", disposition="applied",
            to_state="succeeded", detail=_detail_json(
                {"health_observations": op["health_observations"],
                 "confirmed_boot_id": op["confirmed_boot_id"]}, 0, policy),
            now=now, policy=policy)
    op = _row(txn, op["operation_id"])
    _transition(txn, op, "succeeded", now,
                outcome_reason="verified_running_target",
                outcome_source="hub_verification")


def record_health_observation(
    db,
    *,
    node_id: str,
    node_generation: str,
    boot_id: str,
    uptime_s: int,
    fw_version: str,
    fw_build_hash: str,
    observed_at: datetime | str | None = None,
    policy: OtaPolicy = DEFAULT_POLICY,
) -> EventResult:
    """Count one observation of the node running, for its verifying operation.

    Correlation: the node's **current** registration generation, its
    verifying operation, the **confirmed boot** (same boot id) and the
    **bound identity**. In order:

    * the pre-install boot (``installed_boot_id``) is over once the node has
      confirmed a new boot, so a message from it is stale and ignored;
    * any other boot, or another identity, contradicts the confirmation and
      makes the outcome ``unknown`` — never success;
    * outside the window after confirmation: not counted;
    * before the health minimum (hub time since confirmation and the node's
      own uptime): not counted, not stored;
    * an uptime not strictly later than the last counted one is a replay or
      a duplicate: not counted.

    Success needs ``health_minimum_observations`` such distinct qualifying
    observations. Current firmware reports neither boot id nor uptime, so in
    production no message reaches this far.
    """
    obs = iso(_at(observed_at))
    labels = (boot_id, fw_version, fw_build_hash)
    if (not all(isinstance(v, str) and _LABEL.fullmatch(v) for v in labels)
            or not _valid("count", uptime_s)
            or not isinstance(node_generation, str) or not node_generation):
        return EventResult("rejected_evidence")
    with db.transaction() as txn:
        node = active_registration(txn, node_id)
        if node is None or node["registration_generation"] != node_generation:
            return EventResult("uncorrelated")
        op = txn.execute(
            "SELECT * FROM ota_operations WHERE node_id = ? "
            "AND node_generation = ? AND state = 'verifying'",
            (node_id, node_generation),
        ).fetchone()
        if op is None:
            return EventResult("no_verifying_operation")
        if boot_id == op["installed_boot_id"]:
            return EventResult("stale_boot", op["operation_id"],
                               "verifying", "verifying")
        if (boot_id != op["confirmed_boot_id"]
                or fw_version != op["target_version"]
                or fw_build_hash != op["target_build_hash"]):
            stored = _record(txn, op, source="hub", event="health_observation",
                             disposition="applied", to_state="unknown",
                             detail=_detail_json(
                                 {"boot_id": boot_id, "fw_version": fw_version,
                                  "fw_build_hash": fw_build_hash}, 0, policy),
                             now=obs, policy=policy)
            _transition(txn, _row(txn, op["operation_id"]), "unknown", obs,
                        unknown_reason="health_contradiction")
            return EventResult("applied", op["operation_id"], "verifying",
                               "unknown", stored)
        window_end = _plus(op["confirmed_at"],
                           policy.health_observation_window_seconds)
        if obs <= op["confirmed_at"] or obs > window_end:
            stored = _record(txn, op, source="hub", event="health_observation",
                             disposition="out_of_order", to_state=None,
                             detail=None, now=obs, policy=policy)
            return EventResult("out_of_order", op["operation_id"],
                               "verifying", "verifying", stored)
        if (obs < _plus(op["confirmed_at"], policy.health_minimum_seconds)
                or uptime_s < policy.health_minimum_seconds):
            return EventResult("too_early", op["operation_id"],
                               "verifying", "verifying")
        if (op["health_last_uptime_s"] is not None
                and uptime_s <= op["health_last_uptime_s"]):
            stored = _record(txn, op, source="hub", event="health_observation",
                             disposition="duplicate", to_state=None,
                             detail=_detail_json({"uptime_s": uptime_s}, 0,
                                                 policy),
                             now=obs, policy=policy)
            return EventResult("duplicate", op["operation_id"],
                               "verifying", "verifying", stored)
        txn.execute(
            """UPDATE ota_operations SET
                   health_observations = health_observations + 1,
                   health_first_at = COALESCE(health_first_at, ?),
                   health_last_at = ?, health_last_uptime_s = ?,
                   updated_at = ?
               WHERE operation_id = ? AND state = 'verifying'""",
            (obs, obs, uptime_s, obs, op["operation_id"]),
        )
        op = _row(txn, op["operation_id"])
        if _health_satisfied(op, policy):
            _succeed(txn, op, obs, policy)
            return EventResult("applied", op["operation_id"], "verifying",
                               "succeeded", True)
        return EventResult("applied", op["operation_id"], "verifying",
                           "verifying", False)


def observe_telemetry(db, node_id: str, payload, observed_at: str,
                      policy: OtaPolicy = DEFAULT_POLICY) -> EventResult | None:
    """Feed one telemetry message to health verification, if it can be one.

    Called by the telemetry pipelines after their own processing. Only a
    message that carries the planned F1 fields ``boot_id`` and ``uptime_s``
    is considered — no current firmware sends them, so for today's fleet this
    returns None without touching the database. The message's own
    ``node_generation`` must be the current registration (no lenient branch).
    """
    if (not isinstance(payload, dict) or "boot_id" not in payload
            or "uptime_s" not in payload):
        return None
    return record_health_observation(
        db, node_id=node_id, node_generation=payload.get("node_generation"),
        boot_id=payload.get("boot_id"), uptime_s=payload.get("uptime_s"),
        fw_version=payload.get("fw_version"),
        fw_build_hash=payload.get("fw_build_hash"),
        observed_at=observed_at, policy=policy)


# ── Deadlines ──────────────────────────────────────────────────

def _expire_transport(txn, op, now: str) -> int:
    """Close the transport as the generic expiry does; the trigger decides."""
    return txn.execute(
        """UPDATE node_commands SET delivery_status = 'expired',
               failure_reason = 'command_expired', ack_deadline_at = NULL,
               next_attempt_at = NULL, terminal_at = ?
           WHERE command_id = ? AND delivery_status IN ('pending', 'sent')""",
        (now, op["command_id"]),
    ).rowcount


_DEADLINE_UNKNOWN = {
    "dispatched": "dispatch_unconfirmed",
    "downloading": "download_install_deadline",
    "installed": "reboot_confirm_deadline",
    "verifying": "health_unconfirmed",
}


def reconcile_deadlines(
    db,
    *,
    now: datetime | str | None = None,
    hub_started_at: datetime | str | None = None,
    policy: OtaPolicy = DEFAULT_POLICY,
) -> list[dict]:
    """Apply every phase deadline that has passed. A domain operation only.

    * queued: the transport expires; nothing was ever dispatched, so the
      operation is ``expired`` (unless the transport itself shows a send).
    * dispatched / downloading / installed: ``unknown``. A missing answer
      proves nothing about what the node did.
    * verifying: ``succeeded`` when the health evidence is complete,
      otherwise ``unknown``.

    For ``post_restart_grace_seconds`` after ``hub_started_at`` no deadline
    past dispatch fires: the hub was not listening and may still receive the
    evidence. Only the expiry of a queued operation whose transport shows no
    send is exempt — it is certain either way.

    Returns the changes made, as ``{operation_id, from_state, to_state}``.
    """
    now_iso = iso(_at(now))
    grace_until = (_plus(iso(_at(hub_started_at)),
                         policy.post_restart_grace_seconds)
                   if hub_started_at is not None else None)
    due = db.get_connection().execute(
        "SELECT operation_id FROM ota_operations "
        f"WHERE state IN ({','.join('?' * len(ACTIVE_STATES))}) "
        "AND phase_deadline_at IS NOT NULL AND phase_deadline_at <= ? "
        "ORDER BY phase_deadline_at, operation_id",
        (*ACTIVE_STATES, now_iso),
    ).fetchall()
    changes = []
    for (operation_id,) in due:
        with db.transaction() as txn:
            op = _row(txn, operation_id)
            if (op is None or op["state"] not in ACTIVE_STATES
                    or op["phase_deadline_at"] is None
                    or op["phase_deadline_at"] > now_iso):
                continue
            state = op["state"]
            # Certain is only a queued operation whose transport shows no
            # send either; everything else waits out the restart grace.
            certain = state == "queued" and txn.execute(
                "SELECT 1 FROM node_commands WHERE command_id = ? "
                "AND last_sent_at IS NULL AND delivery_attempts = 0",
                (op["command_id"],)).fetchone() is not None
            if not certain and grace_until is not None \
                    and now_iso < grace_until:
                continue
            if state in ("queued", "dispatched") and \
                    _expire_transport(txn, op, now_iso):
                pass        # ota_transport_closed moved the operation
            elif state == "verifying" and _health_satisfied(op, policy):
                _succeed(txn, op, now_iso, policy)
            elif state == "queued":
                continue    # no active transport: nothing certain to say
            else:
                reason = _DEADLINE_UNKNOWN[state]
                _record(txn, op, source="deadline", event=reason,
                        disposition="applied", to_state="unknown",
                        detail=None, now=now_iso, policy=policy)
                _transition(txn, _row(txn, operation_id), "unknown", now_iso,
                            unknown_reason=reason)
            after = _row(txn, operation_id)
            if after["state"] != state:
                changes.append({"operation_id": operation_id,
                                "from_state": state,
                                "to_state": after["state"]})
    return changes


# ── Retention reporting (report only; nothing is deleted) ──────

def retention_report(conn, store=None) -> dict:
    """Which artifacts OTA operations reference, for a later retention policy.

    ``retained`` lists artifacts an unresolved operation (``unknown``
    included) still needs; any future pruning must keep them. ``historical``
    lists artifacts referenced only by finished operations — evidence of what
    was installed, kept until a retention policy (O-5) says otherwise. With a
    ``store``, retained artifacts the store no longer holds are reported as
    ``missing_retained``. This function reads only.
    """
    rows = conn.execute(
        "SELECT artifact_sha256, operation_id, node_id, state "
        "FROM ota_operations ORDER BY artifact_sha256, created_at, operation_id"
    ).fetchall()
    retained: dict[str, list[dict]] = {}
    historical: dict[str, int] = {}
    for row in rows:
        if row["state"] in UNRESOLVED_STATES:
            retained.setdefault(row["artifact_sha256"], []).append(
                {"operation_id": row["operation_id"],
                 "node_id": row["node_id"], "state": row["state"]})
        else:
            historical[row["artifact_sha256"]] = (
                historical.get(row["artifact_sha256"], 0) + 1)
    report = {
        "policy": "report_only",
        "retained": [{"artifact_sha256": sha, "operations": ops}
                     for sha, ops in retained.items()],
        "historical": [{"artifact_sha256": sha, "finished_operations": count}
                       for sha, count in historical.items()
                       if sha not in retained],
    }
    if store is not None:
        report["missing_retained"] = sorted(
            sha for sha in retained if store.get_artifact(sha) is None)
    return report
