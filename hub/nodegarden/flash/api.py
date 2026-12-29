"""Flashing API — context, flash plan, NVS image, hub-direct, download package.

Flashing a node is one pipeline with three executors:

    board profile → firmware target → static artifacts + generated NVS
                  → canonical flash plan
                  → hub-direct  |  Web Serial  |  download package

The plan is built by flash.plan.build_flash_plan and is the only place that
decides what gets written where. No executor, and no client, carries an offset
of its own.

A flash starts from a fully erased chip, so the plan must contain the boot
artifacts too — bootloader, partition table and otadata come from the released
firmware target bundle (see targets.py). The plan is always assembled and
validated *before* an erase, so a missing artifact can never strand a node.

There is exactly one provisioning-image builder; it is the sole holder of
credential material in this module.
"""

import hashlib, logging, os, secrets, subprocess
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from ..api.deps import get_db
from ..db.sqlite import SQLiteManager
from ..lifecycle import active_registration
from ..ota.operations import unresolved_operation
from ..init.credentials import CredentialMissingError, read_plaintext_secret
from ..ota.firmware_store import (
    SHA256_RE,
    FirmwareIdentityContested,
    FirmwareIntegrityError,
    FirmwareStoreUnverified,
    stream_fd,
)
from .errors import TARGET_IDENTITY_FAILED, USB_NOT_FOUND
from .node_identity import valid_target
from .executor import FlashWorker
from .nvs_image import (
    NVS_PARTITION_OFFSET,
    NVS_PARTITION_SIZE,
    NvsGenerationError,
    build_provisioning_nvs,
)
from .package import build_download_package
from .plan import ORIGIN_STATIC, FlashPlan, FlashPlanError, build_flash_plan
from .recovery import note_reinstall_intent
from .serial_devices import detect_serial_devices
from .session import FlashSession, FlashSessionStore, PortBusyError
from .targets import (
    ROLE_APPLICATION,
    FirmwareTargetError,
    FirmwareTargetRegistry,
    resolve_board_firmware_target,
)
from .wifi import validate_wifi_credentials

log = logging.getLogger(__name__)

# Responses carrying a provisioning image must never be cached — it holds
# live WiFi and MQTT credentials.
_NO_STORE = {"Cache-Control": "no-store"}

# Released target artifacts are identical for every node and not secret. A
# plan names each one by a URL bound to its exact SHA-256 (?sha256=), and the
# hub serves that URL only with bytes it has just verified to have that
# digest, so such a response is immutable and may be cached for good. The
# role-only URL (no digest) names whatever the bundle holds now: the browser
# must revalidate it every time (its ETag is the digest). A historical hub
# served role-only URLs with max-age=3600; a corrected plan never uses one
# (issue #48, R4 F1).
_DIGEST_CACHE = {"Cache-Control": "public, max-age=31536000, immutable"}
_REVALIDATE = {"Cache-Control": "no-cache"}

router = APIRouter(prefix="/api/flash", tags=["flash"])

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _node_facing_mqtt_port() -> int:
    """The broker port an ESP32 node connects to.

    This is the port Compose publishes on the *host* (HUB_MQTT_PORT, from the
    installer's MQTT_PORT), not the container-internal 1883 the hub itself
    dials. They differ whenever the operator moved the published port to avoid
    a conflict, and the node has to be told the published one or it dials a
    port nothing is listening on.
    """
    raw = os.environ.get("HUB_MQTT_PORT", "1883")
    try:
        port = int(raw)
    except (TypeError, ValueError):
        log.warning("Invalid HUB_MQTT_PORT %r; provisioning nodes with 1883", raw)
        return 1883
    if not 1 <= port <= 65535:
        log.warning("HUB_MQTT_PORT %r out of range; provisioning nodes with 1883", raw)
        return 1883
    return port


def _get_firmware_store(request: Request):
    return request.app.state.firmware_store

def _get_settings(request: Request):
    return request.app.state.settings

def _get_target_registry(request: Request) -> FirmwareTargetRegistry:
    registry = getattr(request.app.state, "firmware_targets", None)
    if registry is None:
        registry = FirmwareTargetRegistry()
        request.app.state.firmware_targets = registry
    return registry


def _artifact_url(target_id: str, role: str) -> str:
    return f"/api/flash/targets/{target_id}/artifacts/{role}"


def _plan_urls(plan: FlashPlan) -> dict:
    """Where a browser fetches each step's bytes from."""
    urls = {}
    for step in plan.steps:
        if step.origin == ORIGIN_STATIC:
            urls[step.role] = _artifact_url(plan.target_id, step.role)
            if step.sha256:
                # Pin the exact bytes this plan verified, for every static
                # role (R4 F1): a publication or a bundle replacement between
                # this response and the browser's fetch, or a cached copy from
                # an earlier hub, must not hand Web Serial other bytes than the
                # plan describes.
                urls[step.role] += f"?sha256={step.sha256}"
        else:
            urls[step.role] = "/api/flash/nvs-image"
    return urls


def _verified_firmware(store, sha256: str | None) -> tuple[object, bytes]:
    """The application to serve, as ``(artifact, bytes)``, or an HTTP error.

    ``sha256`` pins one artifact (a plan's); None means the current one.
    Gated and verified like the OTA routes (contested 409, store not fully
    checked 503, bytes not matching their checksum 500), and the response
    body is exactly the bytes verified (issue #48, R4c F1): read through the
    descriptor the store verified and hashed again as read, never a path
    opened a second time after the check.
    """
    if not store or not store.has_firmware():
        raise HTTPException(404, detail="No firmware uploaded")
    if sha256 is not None and not SHA256_RE.match(sha256):
        raise HTTPException(404, detail="No such firmware on this hub")
    try:
        if sha256 is None:
            current = store.open_current()
            if current is None:
                raise HTTPException(404, detail="No such firmware on this hub")
            os.close(current[1])
            sha256 = current[0].sha256
        opened = store.open_artifact(sha256)
        if opened is None:
            raise HTTPException(404, detail="No such firmware on this hub")
        artifact, fd = opened
        try:
            data = b"".join(stream_fd(fd, 0, os.fstat(fd).st_size))
        finally:
            os.close(fd)
    except FirmwareIdentityContested as exc:
        raise HTTPException(409, detail={
            "error": "firmware_identity_conflict", "message": str(exc)})
    except FirmwareStoreUnverified as exc:
        raise HTTPException(503, detail={
            "error": "firmware_store_unverified", "message": str(exc)})
    except FirmwareIntegrityError as exc:
        raise HTTPException(500, detail={
            "error": "firmware_integrity_failed", "message": str(exc)})
    if hashlib.sha256(data).hexdigest() != artifact.sha256:
        raise HTTPException(500, detail={
            "error": "firmware_integrity_failed",
            "message": "The stored firmware binary does not match its recorded checksum."})
    return artifact, data


def _planned_firmware_manifest(store, plan: FlashPlan) -> dict:
    """The manifest describing the application this plan actually writes.

    The plan holds the verified bytes; the version a session or package is
    labelled with is read separately, so it is held against the plan's
    checksum rather than trusted to still describe them.
    """
    manifest = (store.get_manifest() if store else None) or {}
    planned = next((s.sha256 for s in plan.steps
                    if s.role == ROLE_APPLICATION), None)
    if planned is not None and manifest.get("sha256") != planned:
        raise HTTPException(
            409,
            detail=("The firmware changed while this flash was being "
                    "prepared. Start the flash again."),
        )
    return manifest


# ── Flash Context ──────────────────────────────────────────────

@router.get("")
def get_flash_context(
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    store = _get_firmware_store(request)
    settings = _get_settings(request)
    registry = _get_target_registry(request)
    manifest = store.get_manifest() if store else None

    # Detect USB devices
    usb_devices = detect_serial_devices()

    # Board profiles, each with the firmware target it is flashed from.
    profiles = conn.execute(
        "SELECT board_profile_id, display_name, has_camera, firmware_target "
        "FROM board_profiles"
    ).fetchall()

    # WiFi cached?
    wifi_cached = conn.execute(
        "SELECT 1 FROM hub_secrets WHERE secret_key='wifi:default' AND status='active'"
    ).fetchone() is not None

    # WiFi SSID from env
    wifi_ssid = os.environ.get("HUB_WIFI_SSID", "")

    # Layout of every target these boards actually use, so no client has to
    # know an offset. Loading here also surfaces a broken or missing bundle on
    # the flash page instead of at flash time.
    target_ids = sorted({p["firmware_target"] for p in profiles if p["firmware_target"]})
    targets, app_offsets = {}, set()
    for target_id in target_ids:
        try:
            target = registry.get(target_id)
        except FirmwareTargetError as exc:
            targets[target_id] = {"target_id": target_id, "available": False,
                                  "error": str(exc)}
            continue
        app_offsets.add(target.artifact(ROLE_APPLICATION).offset)
        targets[target_id] = {
            "target_id": target.target_id,
            "available": True,
            "mcu_family": target.mcu_family,
            "chip": target.chip,
            "application_offset": target.artifact(ROLE_APPLICATION).offset,
            "nvs_partition_offset": target.nvs_partition.offset,
            "nvs_partition_size": target.nvs_partition.size,
            "artifacts": [
                {"role": a.role, "offset": a.offset, "size": a.size,
                 "sha256": a.sha256, "source": a.source}
                for a in target.artifacts
            ],
        }

    return {
        "hub_usb_devices": usb_devices,
        "firmware_version": manifest["version"] if manifest else None,
        "firmware_build_hash": manifest["build_hash"] if manifest else None,
        "board_profiles": [
            {"board_profile_id": p["board_profile_id"],
             "display_name": p["display_name"],
             "has_camera": bool(p["has_camera"]),
             "firmware_target": p["firmware_target"]}
            for p in profiles
        ],
        "firmware_targets": [targets[t] for t in target_ids],
        "wifi_ssid": wifi_ssid,
        "wifi_password_cached": wifi_cached,
        "hub_address": os.environ.get("HUB_ADDRESS", "nodegarden.local"),
        "hub_mqtt_port": _node_facing_mqtt_port(),
        # Flat layout fields, kept for clients that only ever handled one
        # target. They are published only while every installed target agrees;
        # a second MCU family with a different application offset makes them
        # null and clients read firmware_targets instead.
        "app_partition_offset": app_offsets.pop() if len(app_offsets) == 1 else None,
        "nvs_partition_offset": NVS_PARTITION_OFFSET,
        "nvs_partition_size": NVS_PARTITION_SIZE,
    }




# ── Firmware Target Resolution ─────────────────────────────────

def _resolve_target(request: Request, db: SQLiteManager, board_profile_id: str):
    """Board profile → validated firmware target bundle.

    Explicit mapping only. Raises HTTPException with a user-safe message; a
    board whose target is unknown, unmapped or incompletely installed must
    fail here, long before anything is erased.
    """
    conn = db.get_connection()
    try:
        target_id = resolve_board_firmware_target(conn, board_profile_id)
    except FirmwareTargetError as exc:
        raise HTTPException(422, detail=str(exc))
    try:
        return _get_target_registry(request).get(target_id)
    except FirmwareTargetError as exc:
        # An unusable bundle is a hub installation problem, not a bad request.
        log.error("Firmware target '%s' unusable: %s", target_id, exc)
        raise HTTPException(500, detail=str(exc))


def _build_plan(request, db, body, *, erase_before_write: bool = True) -> FlashPlan:
    """Resolve target, build the provisioning image, assemble the full plan.

    Everything a flash needs is validated here, so callers can treat a
    returned plan as safe to execute — including the erase that precedes it.
    """
    target = _resolve_target(request, db, body.board_profile_id)
    nvs_image = _build_provisioning_image(body, db)
    try:
        return build_flash_plan(
            target=target,
            firmware_store=_get_firmware_store(request),
            nvs_image=nvs_image,
            erase_before_write=erase_before_write,
        )
    except FlashPlanError as exc:
        # Messages are written to be user-safe and carry no device material.
        raise HTTPException(409, detail=str(exc))


# ── NVS Provisioning Image ─────────────────────────────────────

class NvsImageRequest(BaseModel):
    # The firmware-facing board identifier ("bp_devkit38"). NOT profile_key:
    # the firmware's board profile resolver matches on the bp_* id.
    board_profile_id: str
    wifi_ssid: str
    wifi_password: str
    hub_address: str | None = None


def _build_provisioning_image(
    body: NvsImageRequest,
    db: SQLiteManager,
) -> bytes:
    """Resolve every provisioning fact and build the NVS image.

    The single credential + board-profile authority behind all three flash
    paths. Raises HTTPException with user-safe detail; never leaks secrets.
    """
    conn = db.get_connection()

    # Board profile: the firmware needs board_profile_id, so resolve and
    # validate it here rather than trusting the caller to send the right form.
    bp = conn.execute(
        "SELECT board_profile_id FROM board_profiles WHERE board_profile_id = ?",
        (body.board_profile_id,),
    ).fetchone()
    if not bp:
        raise HTTPException(
            422, detail=f"Board profile '{body.board_profile_id}' not found")

    # Node MQTT credential. The username is the broker-role identity; the
    # password MUST be the canonical plaintext from hub_secrets, because the
    # ESP32 authenticates with it. broker_credentials.password_hash is the
    # derived broker-side representation and is NOT a usable password.
    cred = conn.execute("""SELECT username FROM broker_credentials
        WHERE role='node_shared' AND status='active'""").fetchone()
    if not cred:
        raise HTTPException(500, detail="No active node_shared MQTT credentials")
    try:
        mqtt_password = read_plaintext_secret(conn, "node_shared")
    except CredentialMissingError:
        # Deliberately generic — never echo credential material or the
        # underlying store contents into an API response.
        raise HTTPException(500, detail="No active node_shared MQTT credentials")

    hub_addr = body.hub_address or os.environ.get("HUB_ADDRESS", "nodegarden.local")

    try:
        image = build_provisioning_nvs(
            wifi_ssid=body.wifi_ssid,
            wifi_password=body.wifi_password,
            hub_host=hub_addr,
            mqtt_port=_node_facing_mqtt_port(),
            mqtt_username=cred["username"],
            mqtt_password=mqtt_password,
            board_profile_id=bp["board_profile_id"],
        )
    except NvsGenerationError as exc:
        # NvsGenerationError messages are written to be user-safe.
        raise HTTPException(
            500,
            detail=f"NodeGarden could not prepare the device configuration. {exc}",
        )

    # Cache WiFi password for subsequent flashes.
    now = _now()
    conn.execute("""INSERT OR REPLACE INTO hub_secrets (secret_id, secret_type, secret_key,
        secret_blob, status, created_at, updated_at)
        VALUES (?, 'wifi_password', 'wifi:default', ?, 'active', ?, ?)""",
        (f"sec_{secrets.token_hex(6)}", body.wifi_password, now, now))

    return image


@router.post("/nvs-image")
def build_nvs_image(
    body: NvsImageRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    """Build this node's factory provisioning NVS partition image.

    Returns the raw partition bytes to be written at the nvs offset the flash
    plan reports. The image carries live WiFi and MQTT credentials, so the
    response is marked no-store.
    """
    # Resolve the target first: it validates that this board's bundle is
    # complete, so a caller assembling a flash never gets a provisioning image
    # for a node it could not finish flashing.
    _resolve_target(request, db, body.board_profile_id)
    image = _build_provisioning_image(body, db)
    return Response(
        content=image,
        media_type="application/octet-stream",
        headers={**_NO_STORE,
                 "Content-Disposition": "attachment; filename=nvs.bin"},
    )


# ── Flash Plan ─────────────────────────────────────────────────

@router.get("/plan")
def get_flash_plan(
    board_profile_id: str,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    """The canonical flash plan for a board, minus the per-device image.

    This is what Web Serial executes: every role, offset and size, plus where
    to fetch each artifact. The nvs step is described but not generated here —
    a client POSTs /api/flash/nvs-image for those bytes, which keeps
    credentials out of a cacheable, GET-able response.
    """
    target = _resolve_target(request, db, board_profile_id)
    try:
        plan = build_flash_plan(
            target=target,
            firmware_store=_get_firmware_store(request),
            # Placeholder of the exact partition size: the plan's shape does
            # not depend on provisioning content, and no credential is built
            # or returned on this route.
            nvs_image=bytes(target.nvs_partition.size),
        )
    except FlashPlanError as exc:
        raise HTTPException(409, detail=str(exc))

    document = plan.public(artifact_urls=_plan_urls(plan))
    document["board_profile_id"] = board_profile_id
    return document


# ── Target Artifacts ───────────────────────────────────────────

@router.get("/targets/{target_id}/artifacts/{role}")
def get_target_artifact(
    target_id: str,
    role: str,
    request: Request,
):
    """Serve one static flash artifact of a firmware target.

    Bootloader, partition table, otadata and the application are release
    artifacts: identical for every node, not secret, and safe to cache. The
    per-device NVS image is never served from here.
    """
    try:
        target = _get_target_registry(request).get(target_id)
    except FirmwareTargetError as exc:
        raise HTTPException(404, detail=str(exc))

    try:
        artifact = target.artifact(role)
    except FirmwareTargetError as exc:
        raise HTTPException(404, detail=str(exc))

    requested = request.query_params.get("sha256")
    if requested is not None and not SHA256_RE.match(requested):
        raise HTTPException(404, detail=f"No such '{role}' artifact on this hub")

    if artifact.role == ROLE_APPLICATION:
        # Gated and verified, and the body is exactly the verified bytes, so
        # the ETag and the bytes come from one resolution and one read (R4c
        # F1: a path reopened after the check could serve other bytes under
        # the immutable URL). A plan URL pins the artifact it verified
        # (?sha256=); without one, the current.
        stored, data = _verified_firmware(_get_firmware_store(request), requested)
        headers = dict(_DIGEST_CACHE if requested else _REVALIDATE)
        headers["ETag"] = stored.etag
        return Response(content=data, media_type="application/octet-stream", headers=headers)

    if not artifact.path or not artifact.sha256:
        raise HTTPException(404, detail=f"Artifact '{role}' has no bytes to serve")
    if requested is not None and requested != artifact.sha256:
        # A URL bound to other bytes (an older bundle's, or a tampered plan)
        # never resolves to what the bundle holds now.
        raise HTTPException(404, detail=f"No such '{role}' artifact on this hub")
    # The bytes served are the bytes just verified: read once, hashed, and
    # returned from memory (bundle artifacts are a few KiB), so a file
    # replaced after the bundle was loaded is refused, not served.
    try:
        with open(artifact.path, "rb") as handle:
            data = handle.read()
    except OSError:
        raise HTTPException(500, detail={
            "error": "flash_artifact_integrity_failed",
            "message": f"The '{role}' artifact cannot be read."})
    if len(data) != artifact.size or hashlib.sha256(data).hexdigest() != artifact.sha256:
        log.error("flash artifact %s/%s no longer matches its manifest", target_id, role)
        raise HTTPException(500, detail={
            "error": "flash_artifact_integrity_failed",
            "message": f"The '{role}' artifact no longer matches its manifest."})
    headers = dict(_DIGEST_CACHE if requested else _REVALIDATE)
    headers["ETag"] = f'"{artifact.sha256}"'
    return Response(content=data, media_type="application/octet-stream", headers=headers)


# ── Hub-Direct Flash ───────────────────────────────────────────
#
# The Pi-hosted path, and the primary one for Alpha: the hub owns the cable,
# so it also owns the truth about what happened on it. Sessions, the per-port
# lock and the worker live in session.py / executor.py; this module is only
# the HTTP surface over them.


class HubDirectRequest(BaseModel):
    port: str
    board_profile_id: str
    wifi_ssid: str
    wifi_password: str
    # Older callers indicated reinstalls solely by supplying node_id.
    intent: str | None = None
    node_id: str | None = None


def _get_flash_sessions(request: Request) -> FlashSessionStore:
    store = getattr(request.app.state, "flash_sessions", None)
    if store is None:
        store = FlashSessionStore()
        request.app.state.flash_sessions = store
    return store


@router.post("/hub-direct", status_code=202)
def start_hub_direct_flash(
    body: HubDirectRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    validate_wifi_credentials(body.wifi_ssid, body.wifi_password)

    intent = body.intent
    if intent is None:
        intent = "reinstall" if body.node_id is not None else "install"
    if not valid_target(intent, body.node_id):
        raise HTTPException(422, detail={"error": TARGET_IDENTITY_FAILED})
    if body.node_id is not None:
        with db.snapshot() as conn:
            if active_registration(conn, body.node_id) is None:
                raise HTTPException(422, detail={"error": TARGET_IDENTITY_FAILED})
            # Also enforce the existing USB entry guard for stale browser data.
            if unresolved_operation(conn, body.node_id) is not None:
                raise HTTPException(422, detail={"error": "ota_in_progress"})

    if not os.path.exists(body.port):
        raise HTTPException(422, detail={
            "error": USB_NOT_FOUND,
            "message": f"The USB port {body.port} is not available on this hub.",
        })

    sessions = _get_flash_sessions(request)

    # One cable, one flash. Claimed before the plan is built so two requests
    # racing on the same port cannot both get as far as erasing.
    existing = sessions.active_session_for_port(body.port)
    if existing is not None:
        raise HTTPException(409, detail={
            "error": "flash_port_busy",
            "message": (
                "A flash is already running on that USB port. Wait for it to "
                "finish before starting another one."
            ),
            "port": body.port,
            "session_id": existing.session_id,
        })

    # The complete plan is assembled BEFORE anything touches the board: target
    # artifacts, application and provisioning image are all resolved, and the
    # stored application is re-hashed against its manifest. A failure aborts
    # while the node is still intact — never after the erase has wiped it.
    plan = _build_plan(
        request,
        db,
        NvsImageRequest(board_profile_id=body.board_profile_id,
                        wifi_ssid=body.wifi_ssid, wifi_password=body.wifi_password),
    )

    manifest = _planned_firmware_manifest(_get_firmware_store(request), plan)

    session = FlashSession(
        session_id=f"fs_{secrets.token_hex(8)}",
        port=body.port,
        board_profile_id=body.board_profile_id,
        firmware_target=plan.target_id,
        firmware_version=manifest.get("version"),
        firmware_build_hash=manifest.get("build_hash"),
        node_id=body.node_id,
        intent=intent,
    )

    try:
        sessions.create(session)
    except PortBusyError as busy:
        raise HTTPException(409, detail={
            "error": "flash_port_busy",
            "message": (
                "A flash is already running on that USB port. Wait for it to "
                "finish before starting another one."
            ),
            "port": busy.port,
            "session_id": busy.session_id,
        })

    # This note is context only. A refused target must not leave a repair
    # marker behind. Recovery still requires the node's own announcement.
    FlashWorker(session, plan, sessions, on_reinstall_erase=lambda node_id:
                note_reinstall_intent(db, node_id)).start()
    return session.public()


@router.get("/hub-direct/{session_id}")
def get_flash_status(session_id: str, request: Request):
    """Current state of one flash.

    A session id that this hub does not know is answered with 404 plus the
    reason it might be missing, because the honest explanation after a hub
    restart is "the result is unknown", not "it worked".
    """
    session = _get_flash_sessions(request).get(session_id)
    if session is None:
        raise HTTPException(404, detail={
            "error": "flash_session_unknown",
            "message": (
                "This hub has no record of that flash. If the hub restarted "
                "while flashing, the result is unknown — check the Node and "
                "flash again."
            ),
        })
    return session.public()


# ── Download Package ───────────────────────────────────────────

@router.post("/download-package")
def download_package(
    body: NvsImageRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    """Self-contained ZIP executing the same plan as the other two paths.

    Every artifact is resolved and validated before the ZIP is assembled, so
    a failure never yields a package that would erase a node and leave it
    without boot code.
    """
    plan = _build_plan(request, db, body)
    manifest = _planned_firmware_manifest(_get_firmware_store(request), plan)

    try:
        archive = build_download_package(
            plan,
            board_profile_id=body.board_profile_id,
            firmware_version=manifest.get("version"),
            firmware_build_hash=manifest.get("build_hash"),
        )
    except FlashPlanError as exc:
        # A bundle artifact that no longer matches its manifest (R4 F1): no
        # package at all rather than one that writes other bytes.
        raise HTTPException(500, detail={
            "error": "flash_artifact_integrity_failed", "message": str(exc)})

    # The package embeds this node's provisioning image, so the whole ZIP is
    # as sensitive as the credentials inside it.
    return Response(
        content=archive,
        media_type="application/zip",
        headers={**_NO_STORE,
                 "Content-Disposition": "attachment; filename=nodegarden-flash.zip"})


# ── Firmware Binary (alias) ───────────────────────────────────

@router.get("/firmware")
def get_firmware(request: Request):
    """Same binary as /api/ota/firmware.bin — the application artifact.

    Gated and verified like it: contested firmware, or any firmware while the
    store could not be fully checked, is never handed out here either.
    """
    _, data = _verified_firmware(_get_firmware_store(request), None)
    return Response(content=data, media_type="application/octet-stream")
