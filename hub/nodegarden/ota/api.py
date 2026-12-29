"""
OTA — /api/ota

Status overview, firmware upload, batch update trigger,
and binary serving for nodes during OTA download.
"""

import json
import os
import re
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from ..api.deps import get_db
from ..db.sqlite import SQLiteManager
from ..ws.events import emit_firmware_artifact_changed
from .firmware_store import (
    SHA256_RE,
    UNSATISFIABLE,
    FirmwareIdentityConflict,
    FirmwareIdentityContested,
    FirmwareIntegrityError,
    FirmwarePublicationUncertain,
    FirmwareStore,
    FirmwareStoreCheckFailed,
    FirmwareStoreUnverified,
    parse_byte_range,
    stream_fd,
)
from . import admission as ota_admission
from . import image_identity as ota_image_identity
from . import operations as ota_ops
from . import protocol as ota_protocol
from .session import OtaActionRefused
from .operations import OtaGate

router = APIRouter(prefix="/api/ota", tags=["ota"])


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _get_store(request: Request) -> FirmwareStore:
    return request.app.state.firmware_store


def get_ota_gate() -> OtaGate:
    """The OTA gate these routes use: always the production gate.

    There is no setting, header or parameter that changes it. A test that
    needs an open gate builds its own FastAPI app and replaces this function
    through ``app.dependency_overrides`` — code-level construction the hub's
    own app (``nodegarden.main``) never does.
    """
    return ota_ops.PRODUCTION_GATE


def _get_ota_events(request: Request):
    return getattr(request.app.state, "ota_events", None)


# Bounds of one update request.
MAX_UPDATE_NODES = 64
_NODE_ID_MAX = 128


class UpdateRequest(BaseModel):
    node_ids: list[str]
    # Optional, both: the artifact to install (default: the current firmware,
    # resolved once, now) and the client's idempotency key for the request.
    artifact_sha256: str | None = None
    request_key: str | None = None


def _support_block(gate: OtaGate) -> dict:
    enabled = bool(gate.global_enabled())
    return {"enabled": enabled,
            "reason_code": None if enabled else "firmware_not_supported"}


def _artifact_v1(store: FirmwareStore, firmware: dict | None) -> dict | None:
    """One artifact's OTA v1 compatibility, as a creation would bind it.

    ``bind_artifact`` reads and hashes the bytes exactly as an update request
    does, so the client can show the verdict before it asks. Creation checks
    again at binding; this is a preview, never an authorization.

    Read on every status, never kept: the recorded identity does not change
    when the stored bytes do, so a kept verdict could outlive the bytes it
    judged. A read or integrity failure is reported by its own code
    (``artifact_unreadable`` / ``artifact_not_found`` / ``artifact_unavailable``),
    distinct from the incompatibility codes of an intact USB-only artifact.
    """
    if firmware is None:
        return None
    try:
        binding = ota_ops.bind_artifact(store, firmware["sha256"])
    except ota_ops.OtaRefused as refused:
        return {"compatible": False, "reason_code": refused.code}
    # The library labels must still describe the exact bytes we just checked.
    if (binding.version != firmware["version"]
            or binding.build_hash != firmware["build_hash"]
            or firmware["file_size"] not in (None, binding.size)):
        return {"compatible": False, "reason_code": "artifact_unavailable"}
    return {"compatible": binding.v1_incompatibility is None,
            "reason_code": binding.v1_incompatibility}


def _unconfirmed_changes(conn, nodes: list[dict]) -> list[str]:
    """Qualify a config_pending hold only for the same registration/change.

    A missing confirmation does not prove that delivery is still in progress.
    This affects the wording of an existing hold, never the admission rule.
    """
    held = {n["node_id"] for n in nodes
            if "config_pending" in n["ota_eligibility"]["reason_codes"]}
    if not held:
        return []
    rows = conn.execute(
        """
        SELECT DISTINCT n.node_id
        FROM nodes n
        JOIN node_config_state s ON s.node_id = n.node_id
         AND s.generation_id = n.registration_generation
        JOIN node_commands c ON c.node_id = n.node_id
         AND c.generation_id = n.registration_generation
         AND c.cmd_type = 'config' AND c.config_version = s.desired_config_version
         AND c.delivery_status IN ('pending', 'sent')
        WHERE n.removed_at IS NULL
          AND s.desired_config_version IS NOT s.last_applied_config_version
          AND NOT (
              (s.sync_status = 'pending_delivery' AND c.delivery_status = 'pending')
              OR (s.sync_status = 'pending_ack' AND c.delivery_status = 'sent'
                  AND s.last_sent_config_version IS s.desired_config_version)
          )
        ORDER BY n.node_id
        """
    )
    return [r["node_id"] for r in rows if r["node_id"] in held]


def _runs_selected(node: dict, selected: dict) -> bool:
    """A reported running SHA takes precedence over version/build labels."""
    session = node["ota_session"]
    reported = (session["running"] or {}).get("app_sha256") if session else None
    if reported is not None:
        return reported == selected["sha256"]
    return (node["fw_version"] == selected["version"]
            and node["fw_build_hash"] == selected["build_hash"])


def _firmware_library(store: FirmwareStore, conn, status: dict,
                      requested: str | None, hub_base_url: str | None) -> dict:
    """One optional read projection. No publication, reservation or grant.

    The current artifact was bound for status. Only a distinct, explicitly
    chosen file warrants one more verified open, irrespective of fleet size.
    An absent choice must not turn into an implicit review of another file.
    """
    current = status["current_firmware"]
    current_sha = current["sha256"] if current else None
    target = requested if requested is not None else current_sha
    records = store.describe_artifacts()
    entries = []
    if current:
        entries.append({**current, "current": True,
                        "verdict": status["current_firmware_ota_v1"]})
    for record in records or ():
        sha = record["sha256"]
        if sha != current_sha:
            verdict = _artifact_v1(store, record) if sha == target else None
            entries.append({**record, "current": False, "verdict": verdict})

    selected = next((f for f in entries if f["sha256"] == target), None)
    running, ready = [], []
    blocked = None
    if selected:
        compatible = selected["verdict"]["compatible"]
        if (compatible and hub_base_url is not None
                and not ota_protocol._url(ota_ops.artifact_url(hub_base_url, target))):
            blocked = "hub_url_not_v1"
        for node in status["nodes"]:
            if _runs_selected(node, selected):
                running.append(node["node_id"])
            elif (compatible and blocked is None and status["ota_support"]["enabled"]
                  and node["ota_eligible"] and node["pending_ota"] is None):
                ready.append(node["node_id"])
    # No entries is a genuine empty library only in a healthy, empty store.
    # A published file withheld by the Hub must not prompt a first upload.
    empty = (status["current_firmware_state"] == "absent"
             and status["artifact_store"]["state"] == "ok")
    return {
        "listable": records is not None and (bool(entries) or empty),
        "entries": entries,
        "selected_sha256": target if selected else None,
        "current_node_ids": running,
        "ready_node_ids": ready,
        "blocked_reason": blocked,
        "config_unconfirmed_node_ids": _unconfirmed_changes(conn, status["nodes"]),
    }


# ── Status ─────────────────────────────────────────────────────

@router.get("")
def get_ota_status(
    db: SQLiteManager = Depends(get_db),
    store: FirmwareStore = Depends(_get_store),
    gate: OtaGate = Depends(get_ota_gate),
    library: bool = False,
    artifact_sha256: str | None = None,
    request: Request = None,
):
    """Overview: current firmware + per-node OTA capability and eligibility.

    Firmware: ``current_firmware_state`` says whether anything is published
    (``absent``) and whether its metadata can be vouched for (``available``
    / ``unavailable``); ``current_firmware_integrity`` says that this status
    never establishes byte integrity — that is checked on every hand-out.

    Nodes: ``ota_capability`` (does the node implement OTA at all) is kept
    apart from ``ota_eligibility`` (could an operation be created now);
    ``pending_ota`` is the node's unresolved OTA operation, ``unknown``
    included, projected from ``ota_operations``; ``held_commands`` lists the
    commands delivery holds back meanwhile. No progress percentage exists:
    the hub only knows phases.

    Ask for library=true for stored metadata and readiness for the current
    file, or name a particular stored artifact_sha256 for that projection.
    The choice only affects the library block. Library reads also scope
    runtime facts to the active registration, while a plain status keeps
    its original last-reported runtime projection.
    """
    if artifact_sha256 is not None and not SHA256_RE.fullmatch(artifact_sha256):
        raise _invalid("invalid_artifact",
                       "artifact_sha256 must be 64 lowercase hex digits.")
    # Validated by the store: either a record it can vouch for, typed, or
    # none at all — never a field of the wrong type or a guess.
    current = store.describe_current()
    current_fw = current["firmware"]

    include_library = library or artifact_sha256 is not None
    conn = db.get_connection()
    rows = conn.execute(
        """
        SELECT
            n.node_id, n.name,
            nrs.fw_version, nrs.fw_build_hash,
            nrs.connectivity_status, nrs.power_policy,
            nrs.battery_percent
        FROM nodes n
        LEFT JOIN node_runtime_state nrs ON n.node_id = nrs.node_id
         AND (:last_report OR nrs.generation_id = n.registration_generation)
        WHERE n.provisioning_state = 'provisioned' AND n.removed_at IS NULL
        """,
        {"last_report": not include_library},
    ).fetchall()

    target_version = current_fw["version"] if current_fw else None
    target_hash = current_fw["build_hash"] if current_fw else None

    nodes = []
    for r in rows:
        is_current = (
            target_version is not None
            and r["fw_version"] == target_version
            and r["fw_build_hash"] == target_hash
        )

        # Eligibility describes end-to-end support — the hub-wide gate, then
        # the node's own capability, then the per-node rules — never route
        # existence or an uploaded binary. The first reason stays in
        # ota_blocked_reason ('firmware_not_supported' while OTA is closed).
        assessment = ota_ops.assess_node(conn, r["node_id"], gate)
        reasons = assessment["eligibility"]["reason_codes"]

        nodes.append({
            "node_id": r["node_id"],
            "name": r["name"],
            "fw_version": r["fw_version"],
            "fw_build_hash": r["fw_build_hash"],
            "is_current": is_current,
            "connectivity_status": r["connectivity_status"] or "unknown",
            "power_policy": r["power_policy"],
            "battery_percent": r["battery_percent"],
            "ota_eligible": assessment["eligibility"]["eligible"],
            "ota_blocked_reason": reasons[0] if reasons else None,
            "ota_capability": assessment["capability"],
            "ota_eligibility": assessment["eligibility"],
            # From ota_operations: the node's unresolved operation, if any.
            # Its delivery_status is the transport's, never an install result.
            "pending_ota": ota_ops.pending_operation_summary(conn, r["node_id"]),
            # The most recently created terminal operation, independent of
            # pending_ota: the last outcome stays discoverable after a reload.
            # Its detail is GET /api/ota/operations/{operation_id}.
            "latest_terminal_ota": ota_ops.latest_terminal_operation_summary(
                conn, r["node_id"]),
            "held_commands": ota_ops.held_commands(conn, r["node_id"]),
            # v1 session snapshot, Hub-side fence, re-anchor availability.
            **{f"ota_{k}": v for k, v in
               ota_admission.node_ota_state(conn, r["node_id"]).items()},
        })

    # Sort: outdated first, then by name
    nodes.sort(key=lambda n: (n["is_current"], n["name"] or ""))

    status = {
        "current_firmware": current_fw,
        # available | absent | unavailable: null firmware means "none" only
        # when absent; unavailable is published firmware withheld as damaged,
        # malformed, contested or not yet checked (see artifact_store).
        "current_firmware_state": current["state"],
        # The published generation is described by metadata. The separate
        # binding preview checks its SHA-addressed copy. Every hand-out
        # (download, flash, OTA delivery) still checks the bytes it serves.
        "current_firmware_integrity": (
            "not_established" if current["state"] == "available"
            else "not_applicable"),
        # {compatible, reason_code} for the current artifact, null when none
        # is available: the binding check an update request applies, on the
        # bytes as stored now. A preview; creation checks again.
        "current_firmware_ota_v1": _artifact_v1(store, current_fw),
        "ota_support": _support_block(gate),
        "nodes": nodes,
        # ok | degraded | failed | not_run, with the contradicting records.
        # Degraded quarantines only the firmware involved; see FirmwareStore.
        "artifact_store": store.migration_report(),
    }
    if include_library:
        settings = getattr(request.app.state, "settings", None) if request else None
        status["library"] = _firmware_library(
            store, conn, status, artifact_sha256, getattr(settings, "hub_base_url", None))
    return status


# ── Operations ─────────────────────────────────────────────────

_OPERATION_ID_RE = re.compile(r"ota_[0-9a-f]{32}")


@router.get("/requests/{request_key}")
def get_update_request(request_key: str, db: SQLiteManager = Depends(get_db)):
    """Recover a confirmed request without replaying or re-evaluating it.

    One SELECT observes the original target set and only its own operations.
    A target with no operation may have been refused, already current, or
    not yet evaluated. Its verdict requires the original HTTP response.
    No operation was necessary for an all-refused or all-current request,
    in which case there may be no stored request either.
    """
    rows = db.get_connection().execute(
        "SELECT r.artifact_sha256, r.node_ids_json, o.node_id, o.operation_id "
        "FROM ota_requests r JOIN ota_operations o "
        "ON o.request_key = r.request_key AND o.artifact_sha256 = r.artifact_sha256 "
        "WHERE r.request_key = ? ORDER BY o.node_id", (request_key,)
    ).fetchall()
    if not rows:
        raise HTTPException(404, detail={"error": "request_not_found",
                                         "message": "No such OTA request."})
    return {"request_key": request_key,
            "artifact_sha256": rows[0]["artifact_sha256"],
            "node_ids": json.loads(rows[0]["node_ids_json"]),
            "operations": [{"node_id": row["node_id"],
                            "operation_id": row["operation_id"]} for row in rows]}


@router.get("/operations/{operation_id}")
def get_operation(operation_id: str, db: SQLiteManager = Depends(get_db)):
    """One OTA operation: bound identity, state, outcome, transport, evidence.

    ``state_class`` / ``installation_outcome`` / ``explanation`` say what the
    state does and does not establish — notably that ``abandoned`` is an
    administrative closure, not an installation result, and that ``unknown``
    is unresolved. The transport block is MQTT delivery only.
    """
    if _OPERATION_ID_RE.fullmatch(operation_id) is None:
        raise HTTPException(404, detail={"error": "operation_not_found",
                                         "message": "No such OTA operation."})
    detail = ota_ops.operation_detail(db.get_connection(), operation_id)
    if detail is None:
        raise HTTPException(404, detail={"error": "operation_not_found",
                                         "message": "No such OTA operation."})
    return detail


# ── Recovery ───────────────────────────────────────────────────

# The audit label of a re-anchor taken through this route (ota_reanchors.
# operator). Fixed by the Hub: the LAN API has no caller identity (TA-1,
# D-12), so a caller-supplied name would be an unverified claim.
REANCHOR_OPERATOR = "lan_api"
_REANCHOR_STATUS = {"node_not_found": 404}


@router.post("/nodes/{node_id}/reanchor")
def reanchor_node(
    node_id: str,
    request: Request,
    ota_events=Depends(_get_ota_events),
):
    """§5.6.3 operator re-anchor of one fenced node (``SessionHandler.reanchor``).

    The only state-changing OTA recovery route, and only a wrapper: every
    precondition and refusal is the existing re-anchor's, checked in its own
    transaction (``409`` with its code, ``404`` for an unknown node). It
    clears a fence only on a node that is fenced, provisioned and in a live
    session that reports its configuration; it opens a new generation,
    closes older generations' unresolved operations without claiming an
    outcome, queues the recovery configuration and publishes the new grant.
    No body: nothing the caller sends is trusted as authorization or
    identity. Never automatic; the gate does not matter (fences come from
    sessions, which run whether OTA is enabled or not).
    """
    sessions = getattr(request.app.state, "ota_sessions", None)
    if sessions is None:
        raise HTTPException(503, detail={"error": "ota_sessions_unavailable",
                                         "message": "The OTA session handler is not running."})
    try:
        result = sessions.reanchor(node_id, REANCHOR_OPERATOR)
    except OtaActionRefused as refused:
        raise HTTPException(_REANCHOR_STATUS.get(refused.code, 409),
                            detail={"error": refused.code, "message": str(refused)})
    if ota_events is not None:
        try:
            ota_events.flush()
        except Exception:       # noqa: BLE001 — notifications are best effort
            pass
    return {"node_id": node_id, "reanchored": True, **result}


@router.get("/retention")
def get_retention_report(
    db: SQLiteManager = Depends(get_db),
    store: FirmwareStore = Depends(_get_store),
):
    """Which stored artifacts OTA operations reference. Read only.

    Nothing is deleted, pruned or tombstoned by this hub (no garbage
    collection exists). ``retained`` artifacts back an unresolved operation
    and must survive any future pruning; ``historical`` ones are evidence of
    finished operations and stay referenced by their immutable SHA-256.
    """
    report = ota_ops.retention_report(db.get_connection(), store)
    report["garbage_collection"] = "disabled"
    report["evidence_policy"] = (
        "Operation records and their artifact references are never deleted; "
        "a finished operation keeps naming the exact SHA-256 it bound.")
    return report


# ── Upload ─────────────────────────────────────────────────────

# Absolute floor for the upload cap, used only when no firmware target is
# installed and there is therefore no real capacity to derive one from. A
# classic ESP32 app partition is 1.25 MB; 4 MB is comfortably above anything
# an installed target could accept and still bounds memory use.
_FALLBACK_MAX_UPLOAD_BYTES = 4 * 1024 * 1024

# Read granularity for the bounded upload. Small enough that the cap is
# enforced long before a large body is resident, large enough to be cheap.
_UPLOAD_CHUNK_BYTES = 256 * 1024


def _max_upload_bytes(request: Request) -> int:
    """The largest firmware this hub could actually flash.

    Derived from installed target truth — the app partition capacity — rather
    than an arbitrary constant, so the limit means something: a binary above
    it could not be written to any node this hub knows how to flash.
    """
    registry = getattr(request.app.state, "firmware_targets", None)
    capacity = registry.max_application_bytes() if registry is not None else None
    return capacity or _FALLBACK_MAX_UPLOAD_BYTES


async def _read_bounded(upload: UploadFile, limit: int) -> bytes:
    """Read an upload, refusing anything past the limit.

    Reads in chunks and stops at the first byte over the cap, so an oversized
    or hostile body never becomes a full in-memory copy. The existing artifact
    is untouched — nothing is written until the whole body has been accepted
    and validated.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                413,
                detail={
                    "error": "firmware_too_large",
                    "message": (
                        "That file is larger than the application partition "
                        "of any board this hub can flash, so it could never "
                        "be written to a node."
                    ),
                    "max_bytes": limit,
                },
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/upload")
async def upload_firmware(
    request: Request,
    firmware: UploadFile = File(...),
    version: str = Form(...),
    build_hash: str = Form(...),
    changelog: str | None = Form(None),
    db: SQLiteManager = Depends(get_db),
    store: FirmwareStore = Depends(_get_store),
):
    data = await _read_bounded(firmware, _max_upload_bytes(request))

    # Off the event loop: publication hashes, fsyncs and may wait on the
    # store's flock behind another writer, and nothing else this hub serves
    # should wait with it.
    try:
        manifest = await run_in_threadpool(
            store.store, data, version, build_hash, changelog)
    except FirmwareIdentityConflict as e:
        raise HTTPException(
            409,
            detail={
                "error": "firmware_identity_conflict",
                "message": str(e),
            },
        )
    except FirmwareIntegrityError as e:
        raise _refusal(e)
    except ValueError as e:
        raise HTTPException(
            422,
            detail={
                "error": "invalid_firmware",
                "message": str(e),
            },
        )
    except FirmwarePublicationUncertain as e:
        # Current and visible, but not confirmed durable: never reported as
        # a plain success. Clients refresh (the pointer did move), and the
        # operator is told exactly what is and is not known.
        _emit_artifact_changed(request, e.manifest)
        raise HTTPException(
            500,
            detail={
                "error": "firmware_publication_uncertain",
                "message": (
                    "The firmware is now current, but the hub's storage did "
                    "not confirm that this survives a power cut. Check the "
                    "storage, and check which firmware is current after the "
                    "next restart."
                ),
                "version": e.manifest["version"],
                "build_hash": e.manifest["build_hash"],
                "sha256": e.manifest["sha256"],
                "artifact_url": f"/api/ota/artifacts/{e.manifest['sha256']}.bin",
            },
        )
    except FirmwareStoreCheckFailed as e:
        # The check of the stored records could not complete: publishing is
        # fail-closed until it does.
        raise _refusal(FirmwareStoreUnverified(str(e)))

    _emit_artifact_changed(request, manifest)

    # Count outdated nodes
    conn = db.get_connection()
    outdated = conn.execute(
        """
        SELECT COUNT(*) FROM nodes n
        LEFT JOIN node_runtime_state nrs ON n.node_id = nrs.node_id
        WHERE n.provisioning_state = 'provisioned' AND n.removed_at IS NULL
            AND (
                nrs.fw_version IS NULL
                OR nrs.fw_version != ?
                OR nrs.fw_build_hash != ?
            )
        """,
        (version, build_hash),
    ).fetchone()[0]

    return {
        "version": manifest["version"],
        "build_hash": manifest["build_hash"],
        "sha256": manifest["sha256"],
        "file_size": manifest["file_size"],
        "artifact_url": f"/api/ota/artifacts/{manifest['sha256']}.bin",
        "previous_version": manifest.get("previous_version"),
        "nodes_outdated": outdated,
        # Early feedback only: whether these exact bytes are an OTA v1
        # candidate under the labels given (NGFWID1/NGFWID2, target, dv=1).
        # Never a reason to refuse the upload — the store also serves USB
        # flashing — and not the decision: every v1 creation re-checks the
        # stored bytes (operations.bind_artifact).
        "ota_v1": ota_image_identity.check(data, version, build_hash),
    }


# ── Update Trigger ─────────────────────────────────────────────

def _invalid(error: str, message: str) -> HTTPException:
    return HTTPException(422, detail={"error": error, "message": message})


def _node_ids(body: UpdateRequest) -> list[str]:
    """The request's nodes, de-duplicated in request order, bounded."""
    seen: list[str] = []
    for node_id in body.node_ids:
        if (not isinstance(node_id, str) or not node_id
                or len(node_id) > _NODE_ID_MAX):
            raise _invalid("invalid_request", "Node ids must be 1-128 characters.")
        if node_id not in seen:
            seen.append(node_id)
    if not seen:
        raise _invalid("invalid_request", "Name at least one node.")
    if len(seen) > MAX_UPDATE_NODES:
        raise _invalid("invalid_request",
                       f"At most {MAX_UPDATE_NODES} nodes per request.")
    return seen


def _target_sha(body: UpdateRequest, store: FirmwareStore) -> str:
    """The artifact the request names, or the current firmware, resolved once.

    No firmware at all and published-but-unusable firmware are different
    answers (H3-A follow-up): 'no_firmware' versus 'firmware_unavailable'.
    """
    if body.artifact_sha256 is not None:
        if (not isinstance(body.artifact_sha256, str)
                or SHA256_RE.fullmatch(body.artifact_sha256) is None):
            raise _invalid("invalid_artifact",
                           "artifact_sha256 must be 64 lowercase hex digits.")
        return body.artifact_sha256
    current = store.describe_current()
    if current["state"] == "absent":
        raise HTTPException(409, detail={
            "error": "no_firmware",
            "message": "No firmware uploaded. Upload firmware first.",
        })
    if current["state"] != "available":
        raise HTTPException(409, detail={
            "error": "firmware_unavailable",
            "message": ("Firmware is published, but this hub cannot vouch "
                        "for it (damaged, malformed, contested or not yet "
                        "checked). See artifact_store in GET /api/ota."),
        })
    return current["firmware"]["sha256"]


def _rejected(node_id: str, code: str, message: str,
              operation_id: str | None = None) -> dict:
    return {"node_id": node_id, "status": "rejected", "reason_code": code,
            "reason": message, "operation_id": operation_id,
            "operation": None}


@router.post("/update", status_code=202)
def trigger_update(
    body: UpdateRequest,
    db: SQLiteManager = Depends(get_db),
    store: FirmwareStore = Depends(_get_store),
    gate: OtaGate = Depends(get_ota_gate),
    ota_events=Depends(_get_ota_events),
    request: Request = None,
):
    """Batch endpoint — every node is evaluated and created independently.

    Each node gets one result: ``created`` (a new operation), ``replayed``
    (the same request key already created it), ``already_current`` (a no-op;
    nothing was created) or ``rejected`` with a reason code. Nodes are
    processed in request order, each in its own transaction, so a partial
    batch is deterministic and a retry with the same ``request_key`` never
    creates a second operation: created nodes replay, refused ones are
    evaluated again. A request key reused for another node set or artifact
    is refused as a whole with 409 ``idempotency_conflict``.

    If the hub-wide gate is closed, every existing node is rejected with
    ``firmware_not_supported`` and nothing is written.
    """
    node_ids = _node_ids(body)
    sha256 = _target_sha(body, store)
    if body.request_key is not None and (
            not isinstance(body.request_key, str)
            or ota_ops._LABEL.fullmatch(body.request_key) is None):
        raise _invalid("invalid_request_key",
                       "A request key is 1-128 printable ASCII characters.")
    conn = db.get_connection()

    if not gate.global_enabled():
        results = []
        for node_id in node_ids:
            exists = conn.execute(
                "SELECT 1 FROM nodes WHERE node_id = ? AND removed_at IS NULL",
                (node_id,)).fetchone()
            results.append(_rejected(
                node_id,
                "firmware_not_supported" if exists else "node_not_found",
                "The current firmware has no OTA apply handler."
                if exists else "Node not found."))
        return {"results": results, "artifact_sha256": sha256,
                "ota_support": _support_block(gate)}

    if body.request_key is not None:
        stored = conn.execute(
            "SELECT request_digest FROM ota_requests WHERE request_key = ?",
            (body.request_key,)).fetchone()
        if stored is not None and stored["request_digest"] != \
                ota_ops.request_digest(sha256, node_ids):
            raise HTTPException(409, detail={
                "error": "idempotency_conflict",
                "message": ("This request key was used for a different node "
                            "set or artifact."),
            })
    try:
        artifact = ota_ops.bind_artifact(store, sha256)
    except ota_ops.OtaRefused as refused:
        if isinstance(refused.__cause__, FirmwareIntegrityError):
            raise _refusal(refused.__cause__)
        if refused.code == "artifact_unreadable":
            raise HTTPException(503, detail={"error": refused.code,
                                             "message": refused.message})
        raise HTTPException(404 if refused.code == "artifact_not_found"
                            else 422, detail={"error": refused.code,
                                              "message": refused.message})

    # The URL the delivery engine will build from (main.py passes the same
    # setting to it); checked against the v1 url domain at creation.
    settings = (getattr(request.app.state, "settings", None)
                if request is not None else None)
    hub_base_url = getattr(settings, "hub_base_url", None)
    results = []
    for node_id in node_ids:
        try:
            # The v1 creation path (§6.6) only where the gate accepts the
            # node's live executor and the session is v1-compatible; the
            # production gate accepts only the ready executor.
            outcome = ota_ops.create_operation(
                db, node_id=node_id, artifact=artifact,
                request_key=body.request_key, request_node_ids=node_ids,
                gate=gate,
                protocol_v=ota_admission.select_protocol(conn, node_id, gate),
                hub_base_url=hub_base_url)
        except ota_ops.OtaRequestKeyConflict as conflict:
            # Another request committed this key after the lookup above.
            # Still a refusal of the whole request: the key's stored digest
            # is immutable, so finding another one means this request has
            # created nothing — earlier nodes can only have been no-ops.
            raise HTTPException(409, detail={"error": conflict.code,
                                             "message": conflict.message})
        except ota_ops.OtaRefused as refused:
            results.append(_rejected(node_id, refused.code, refused.message,
                                     refused.operation_id))
            continue
        summary = (ota_ops.summarize_operation(
                       conn, outcome.operation["operation_id"])
                   if outcome.operation is not None else None)
        results.append({
            "node_id": node_id, "status": outcome.outcome,
            "reason_code": None, "reason": None,
            "operation_id": (outcome.operation["operation_id"]
                             if outcome.operation else None),
            "operation": summary,
        })
    if ota_events is not None:
        try:
            ota_events.flush()
        except Exception:       # noqa: BLE001 — notifications are best effort
            pass
    return {"results": results, "artifact_sha256": sha256,
            "ota_support": _support_block(gate)}


# ── Firmware Binary ────────────────────────────────────────────

class _ArtifactResponse(StreamingResponse):
    """A streaming response that owns the descriptor it sends from.

    Starlette's own ``FileResponse`` opens the file inside the coroutine that
    sends the body, so a client that vanishes mid-download releases it as the
    coroutine unwinds. This response is handed a descriptor that was opened
    *earlier* — deliberately, so publication cannot reclaim the generation
    first — which means the release has to be arranged explicitly rather than
    inherited.

    Leaving it to the generator's own cleanup is not enough: an abandoned
    download leaves the generator suspended at a yield, holding the
    descriptor until the collector notices. A fleet of nodes retrying over bad
    WiFi is exactly the workload that turns that into descriptor exhaustion,
    so the close happens here, where the end of the response — successful or
    not — is actually observable.
    """

    def __init__(self, fd: int, *args, **kwargs):
        self._fd = fd
        super().__init__(*args, **kwargs)

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                os.close(self._fd)
            except OSError:
                pass


@router.get("/firmware.bin")
def get_firmware_binary(
    request: Request,
    store: FirmwareStore = Depends(_get_store),
):
    """Serve current firmware. Used by nodes during OTA download.

    Resolves **and opens** the artifact in one act, before any response object
    exists. Both halves matter and they answer different failures.

    Resolving once is what keeps a response internally coherent: every header
    and every byte below comes from that single resolution, so a replacement
    landing mid-request cannot pair this response's checksum with another
    generation's bytes.

    Opening is what keeps the response answerable at all. Resolution names a
    generation directory; it does not hold it. Publication reclaims superseded
    generations, and the grace buffer spares exactly one — so two uploads in
    quick succession can unlink the directory this request resolved. A
    response still holding only a *path* would then fail when the body was
    finally read, which for a full download is after the handler has returned.
    The descriptor from ``open_current`` survives the unlink, so these exact
    bytes stay readable for the life of the response.

    Range is answered by the hub rather than the framework, and the body is
    streamed from the descriptor for the same reason. The hub pins
    ``fastapi>=0.115,<1.0`` and does not constrain Starlette, so handing the
    body to ``FileResponse`` would hand it the Range header too: Starlette
    parses that header itself and answers on its own terms, including with
    ``multipart/byteranges``, which this server does not implement and must
    not appear to. A node's ability to resume a download cannot depend on
    whichever Starlette the resolver picked. See
    ``firmware_store.parse_byte_range``.
    """
    try:
        opened = store.open_current()
    except FirmwareIntegrityError as exc:
        raise _refusal(exc)
    if opened is None:
        raise HTTPException(404, detail="No firmware uploaded")
    artifact, fd = opened
    return _serve_descriptor(request, fd, artifact)


@router.get("/artifacts/{sha256}.bin")
def get_artifact_binary(
    sha256: str,
    request: Request,
    store: FirmwareStore = Depends(_get_store),
):
    """Serve one published firmware by its SHA-256, for as long as it exists.

    Unlike ``/firmware.bin`` this URL never changes meaning: later uploads do
    not affect it, so a download — and every Range resume of it — always
    concerns exactly these bytes. Same transfer semantics as
    ``/firmware.bin`` (Range, If-Range, 416), and the bytes are verified
    against the name before anything is sent.

    Only a lowercase 64-hex name is ever looked up; anything else is a 404
    before the filesystem is touched.
    """
    if not SHA256_RE.match(sha256):
        raise HTTPException(404, detail="No such firmware artifact")
    try:
        opened = store.open_artifact(sha256)
    except FirmwareIntegrityError as exc:
        raise _refusal(exc)
    if opened is None:
        raise HTTPException(404, detail="No such firmware artifact")
    artifact, fd = opened
    return _serve_descriptor(request, fd, artifact)


def _refusal(exc: FirmwareIntegrityError) -> HTTPException:
    """Why firmware is not handed out, as an HTTP answer. Always fail closed.

    * contested — this hub's own records dispute the firmware's identity: 409;
    * unverified — the check for such disputes could not complete, so no
      firmware is known to be undisputed: 503 until a check succeeds;
    * otherwise the bytes do not match their checksum: 500.
    """
    if isinstance(exc, FirmwareIdentityContested):
        status, error = 409, "firmware_identity_conflict"
    elif isinstance(exc, FirmwareStoreUnverified):
        status, error = 503, "firmware_store_unverified"
    else:
        status, error = 500, "firmware_integrity_failed"
    return HTTPException(status, detail={"error": error, "message": str(exc)})


def _emit_artifact_changed(request: Request, manifest: dict) -> None:
    ws_manager = getattr(request.app.state, "ws_manager", None)
    if ws_manager is not None:
        emit_firmware_artifact_changed(ws_manager, {
            "version": manifest["version"],
            "build_hash": manifest["build_hash"],
        })


def _serve_descriptor(request: Request, fd: int, artifact) -> Response:
    """Answer one firmware download from an already-opened, verified descriptor.

    Takes ownership of ``fd``: it is handed to the response on success and
    closed here on every other path.
    """
    try:
        # Size from the descriptor, not a second path lookup, so the length in
        # the headers describes the bytes this response will actually send.
        total = os.fstat(fd).st_size
        headers = {
            "Accept-Ranges": "bytes",
            "ETag": artifact.etag,
            "X-Firmware-Version": artifact.version,
            "X-Build-Hash": artifact.build_hash,
        }

        # If-Range (RFC 9110 §13.1.5): a client resuming a download names the
        # artifact its first part came from. Unless that is strongly this
        # artifact, the Range is not applied and the whole of this artifact is
        # sent — otherwise a resume that straddles a publication would splice
        # the tail of one firmware onto the head of another. A date never
        # matches: no Last-Modified is sent, so no date can validate.
        range_header = request.headers.get("range")
        if_range = request.headers.get("if-range")
        if if_range is not None and if_range.strip() != artifact.etag:
            range_header = None

        requested = parse_byte_range(range_header, total)

        if requested is UNSATISFIABLE:
            # RFC 9110: 416 must state the current length so a client can
            # retarget. No body, so the descriptor is done with here.
            os.close(fd)
            return Response(
                status_code=416,
                headers={**headers, "Content-Range": f"bytes */{total}"},
            )

        if requested is None:
            start, length, status = 0, total, 200
        else:
            start, length, status = requested.start, requested.length, 206
            headers["Content-Range"] = requested.content_range(total)

        headers["Content-Length"] = str(length)
        return _ArtifactResponse(
            fd,
            stream_fd(fd, start, length),
            status_code=status,
            media_type="application/octet-stream",
            headers=headers,
        )
    except BaseException:
        # The descriptor is only handed to the response on the success path;
        # anything else has to give it back.
        os.close(fd)
        raise
