"""Onboarding API — discovered nodes, board profiles, config push, node events."""

import json, secrets, time
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from ..api.deps import get_db
from ..api.nodes import publish_node_updates, write_node_updates
from ..node_detail.registration import registration_id, require_registration
from ..commands.finalize import try_finalize_onboarding
from ..db.sqlite import SQLiteManager
from ..commands.service import config_restart_expected, create_command
from ..wiring import errors as wiring_errors
from ..wiring.persistence import load_plan, serialize_plan
from ..wiring.model import plan_fingerprint
from ..wiring.service import (
    WiringPlanRequest,
    build_plan as build_wiring_plan,
    refusal_response,
    served_plan,
)
from .config_validator import normalize, validate, serialize_canonical
from .config_edit import ConfigEdit, check_edit, checked_base, require_idle_config
from .attempts import OnboardingRequest, bind_attempt, check_setup, replay, setup_detail

router = APIRouter(tags=["onboarding"])

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_or_none(raw):
    return json.loads(raw) if raw else None

# ── Discovered Nodes ───────────────────────────────────────────

@router.get("/api/nodes/discovered")
def list_discovered(db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    rows = conn.execute("""
        SELECT n.*, bp.display_name AS board_display_name,
            bp.has_camera AS board_camera_capable,
            nrs.ip, nrs.fw_version, nrs.last_rssi,
            nrs.camera_state, nrs.camera_sensor, nrs.camera_failure_code
        FROM nodes n
        LEFT JOIN board_profiles bp ON n.board_profile_id = bp.board_profile_id
        LEFT JOIN node_runtime_state nrs ON n.node_id = nrs.node_id
        WHERE n.provisioning_state IN ('discovered', 'onboarding')
          AND n.removed_at IS NULL
        ORDER BY n.discovered_at DESC
    """).fetchall()
    return {"items": [{
        "node_id": r["node_id"], "name": r["name"],
        "registration_id": registration_id(r["registration_generation"]),
        "board_profile_id": r["board_profile_id"],
        "board_display_name": r["board_display_name"],
        # 'reported'/'manual' → trust board_profile_id. 'unknown' → the board
        # has not been established; ask the user rather than showing a guess.
        "board_identity_source": r["board_identity_source"],
        "provisioning_state": r["provisioning_state"],
        # Three DIFFERENT camera truths, kept apart on the wire because
        # collapsing them is what made the hub record "camera: false" for a
        # real ESP32-CAM. Design capability comes from the BOARD profile,
        # runtime state from what the node reported, and `has_camera` is the
        # legacy discovery flag kept only for compatibility — nothing new
        # should branch on it.
        "camera_capable": (
            bool(r["board_camera_capable"])
            if r["board_camera_capable"] is not None else None
        ),
        "camera_state": r["camera_state"],
        "camera_sensor": r["camera_sensor"],
        "camera_failure_code": r["camera_failure_code"],
        "has_camera": bool(r["has_camera"]),
        "has_microsd": bool(r["has_microsd"]),
        "chip_model": r["chip_model"], "psram_size": r["psram_size"],
        "ip": r["ip"], "fw_version": r["fw_version"],
        "last_rssi": r["last_rssi"],
        "hardware_info": json.loads(r["discovered_hardware_json"]) if r["discovered_hardware_json"] else None,
        "discovered_at": r["discovered_at"],
    } for r in rows]}


# ── Board Profiles ─────────────────────────────────────────────

def _board_summary(r):
    """Fields every board-profile response carries.

    i2c_sda_pin/i2c_scl_pin were stored and typed by the frontend but never
    serialized, so a client asking "does this board have an I2C bus?" always
    read undefined and hid the I2C section — no BME280/BMP280/BH1750 in custom
    mode on any board. They are part of the summary now precisely because that
    question gets asked before the detail request.
    """
    return {
        "board_profile_id": r["board_profile_id"],
        "profile_key": r["profile_key"],
        "display_name": r["display_name"],
        "reference_layout": r["reference_layout"],
        "has_camera": bool(r["has_camera"]),
        "i2c_sda_pin": r["i2c_sda_pin"],
        "i2c_scl_pin": r["i2c_scl_pin"],
        "deep_sleep_current_ua": r["deep_sleep_current_ua"],
    }


@router.get("/api/board-profiles")
def list_board_profiles(db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    rows = conn.execute("SELECT * FROM board_profiles ORDER BY display_name ASC").fetchall()
    return {"items": [_board_summary(r) for r in rows]}


@router.get("/api/board-profiles/{board_profile_id}")
def get_board_profile(board_profile_id: str, db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    r = conn.execute("SELECT * FROM board_profiles WHERE board_profile_id = ?",
                      (board_profile_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    return {
        **_board_summary(r),
        # Every physically exposed GPIO, with its printed label, electrical
        # capability and the restrictions that govern who may use it. Pins
        # NodeGarden will not offer are present and restricted rather than
        # absent, so a client can tell "does not exist" from "not offered".
        "pin_map": json.loads(r["pin_map_json"]) if r["pin_map_json"] else None,
        "power_rails": _json_or_none(r["power_rails_json"]),
        "preferred_resources": _json_or_none(r["preferred_resources_json"]),
        # Whether the Standard WiringPlanner will plan for this board at all.
        # Served here so a client can tell before it asks: a UI that has to
        # POST a plan request to discover the ESP32-CAM is unplannable will
        # already have shown the wrong screen.
        "standard_planning": _json_or_none(r["standard_planning_json"]),
        "power_defaults": _json_or_none(r["power_defaults_json"]),
    }


# ── Config State + Push ───────────────────────────────────────

@router.get("/api/nodes/{node_id}/config")
def get_config_state(
    node_id: str, db: SQLiteManager = Depends(get_db), detail: bool = False,
    onboarding_request_id: str | None = None,
):
    if detail or onboarding_request_id is not None:
        with db.snapshot() as conn:
            return setup_detail(conn, node_id, onboarding_request_id)
    conn = db.get_connection()
    node = conn.execute("SELECT 1 FROM nodes WHERE node_id = ? AND removed_at IS NULL", (node_id,)).fetchone()
    if not node:
        raise HTTPException(404)
    ncs = conn.execute("SELECT * FROM node_config_state WHERE node_id = ?", (node_id,)).fetchone()
    if not ncs:
        return {"sync_status": "no_config", "desired_version": None,
                "applied_version": None, "rejected_version": None,
                "desired_config": None}
    desired_config = None
    if ncs["desired_config_version"]:
        rev = conn.execute("SELECT payload_json FROM node_config_revisions WHERE node_id=? AND config_version=?",
            (node_id, ncs["desired_config_version"])).fetchone()
        desired_config = json.loads(rev["payload_json"]) if rev else None
    return {
        "sync_status": ncs["sync_status"],
        "desired_version": ncs["desired_config_version"],
        "sent_version": ncs["last_sent_config_version"],
        "applied_version": ncs["last_applied_config_version"],
        "rejected_version": ncs["last_rejected_config_version"],
        "confirmation_source": ncs["confirmation_source"],
        "desired_config": desired_config,
    }


class ConfigBody(BaseModel):
    edit: ConfigEdit | None = None
    onboarding: OnboardingRequest | None = None
    power_policy: str = "wired"
    sbm_enabled: bool = False
    power_io: dict | None = None
    battery_curve: list | None = None
    devices: dict = {}
    intervals: dict = {}
    camera: dict | None = None
    # The planner-driven path. When present, the hub recomputes the WiringPlan
    # from these physical device requests and OWNS the resulting devices and
    # intervals — see _planned_config. Absent, this is the legacy manual path
    # and `devices` is taken as sent, which is how current onboarding still
    # works until the Measurement-first frontend replaces it.
    wiring_request: WiringPlanRequest | None = None
    # The identity of the plan the client last showed the user, from the
    # preview response. Present, it is enforced: the hub refuses to store a
    # revision whose recomputed wiring differs from what was on screen. Absent,
    # the recomputation stands unchecked — which is the legacy behaviour, and
    # why the onboarding client always sends it.
    expected_plan_fingerprint: str | None = None


def _load_pin_map(conn, board_profile_id):
    """Load and parse a board profile's pin_map_json.

    Returns None when no board profile is assigned or the map is absent —
    the validator then falls back to its hardcoded ADC1 list.
    """
    if not board_profile_id:
        return None
    bp = conn.execute(
        "SELECT pin_map_json FROM board_profiles WHERE board_profile_id = ?",
        (board_profile_id,),
    ).fetchone()
    if not bp or not bp["pin_map_json"]:
        return None
    try:
        return json.loads(bp["pin_map_json"])
    except (json.JSONDecodeError, TypeError):
        return None


def _runtime_facts(node):
    """Per-node discovery facts that resolve conditional pin restrictions.

    Board identity says a pin is shared with the SD slot; these say whether
    this particular node has a card in it. Absent facts stay absent — the
    restriction model treats unknown as "still restricted".
    """
    keys = node.keys()
    facts = {}
    if "has_camera" in keys:
        facts["has_camera"] = bool(node["has_camera"])
    if "has_microsd" in keys:
        facts["has_microsd"] = bool(node["has_microsd"])
    if "psram_size" in keys and node["psram_size"] is not None:
        facts["has_psram"] = node["psram_size"] > 0
    return facts


def _planned_config(conn, node_id, body):
    """Recompute the plan and take its config as authoritative.

    The hub plans; the client does not submit pins. A planner-driven request
    carries physical device requests, and the devices/intervals the client
    sends must be empty — rejected rather than ignored, because silently
    discarding a device someone thought they had configured is worse than
    refusing it.

    Returns ``(devices, intervals, plan)``. The plan is recomputed here rather
    than carried over from the client's preview: a preview can be stale (the
    node reassociated, discovery changed) or simply edited on the way back, and
    deterministic recomputation costs nothing.
    """
    request = body.wiring_request
    if body.devices or body.intervals:
        raise HTTPException(422, detail={"errors": [{
            "field": "devices",
            "code": "planner_owns_devices",
            "message": (
                "A planner-driven config must not carry devices or intervals; "
                "the hub derives both from wiring_request."
            ),
        }]})

    request = request.model_copy(update={"power_policy": body.power_policy})
    plan = build_wiring_plan(conn, node_id, request)
    return plan["config_devices"], plan["config_intervals"], plan


class WiringPlanChanged(Exception):
    """The recomputed plan is not the plan the user reviewed.

    Raised instead of returned so it cannot be dropped by a caller that only
    remembered to look at the happy path.
    """

    def __init__(self, plan):
        super().__init__("wiring_plan_changed")
        self.plan = plan


def _assert_reviewed_plan(plan, expected_fingerprint):
    """Refuse to proceed when the wiring moved between review and apply.

    The plan is recomputed on apply from live hub truth — the node's discovery
    report, its board identity, the plan already installed — so the same
    request can legitimately resolve to different pins than it did a minute
    ago. Applying that silently would leave the user holding a diagram of a
    node that is wired some other way, which is the one failure that cannot be
    detected by looking at the screen.
    """
    if expected_fingerprint is None or plan is None:
        return
    actual = plan_fingerprint(plan)
    if actual != expected_fingerprint:
        raise WiringPlanChanged(plan)


def _wiring_plan_changed_response(exc: WiringPlanChanged) -> JSONResponse:
    """409, and no revision or command was created.

    Not a validation error: nothing the client sent was wrong. The world moved,
    and the answer is for the user to look at the new wiring — so the new plan
    travels with the refusal rather than making the client fetch it.
    """
    return JSONResponse(status_code=409, content={"detail": {
        "error": "wiring_plan_changed",
        "message": (
            "The wiring plan for this node changed since it was reviewed. "
            "No configuration was sent."
        ),
        "wiring_plan": served_plan(exc.plan),
    }})


def _camera_configurable(conn, node) -> bool:
    """May a camera object be configured for this node?

    Design capability is the authority, and it lives on the BOARD profile.
    `nodes.has_camera` is derived from a `camera_module` field the firmware
    never publishes, so it reads false for a genuine ESP32-CAM — validating
    against it refused the camera config of the one board Alpha supports.

    The legacy flag is still honoured where it is true, so nothing that
    validated before stops validating: this only ever widens what is allowed,
    and only to boards that really can host a camera.

    Note what this does NOT say. It is not "a camera exists", and it is
    certainly not "a camera works" — those are the runtime state's answer.
    It says a camera MAY be configured here, which is the only question
    config validation is entitled to ask.
    """
    board_capable = False
    if node["board_profile_id"]:
        row = conn.execute(
            "SELECT has_camera FROM board_profiles WHERE board_profile_id = ?",
            (node["board_profile_id"],),
        ).fetchone()
        board_capable = bool(row["has_camera"]) if row else False
    return board_capable or bool(node["has_camera"])


def _prepare_config(conn, node_id, body, request, *, scaling=False):
    # Scaling is an internal call with actual captured anchors. A section
    # label on a public config edit is not evidence of those captures.
    if (body.edit is not None and body.edit.section == "scaling") != scaling:
        raise HTTPException(422, detail="Use the analog scaling procedure for this change.")
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id = ? AND removed_at IS NULL", (node_id,),
    ).fetchone()
    if not node:
        raise HTTPException(404)
    if body.onboarding is not None:
        require_registration(node, body.onboarding.registration_id)
        if body.edit is not None:
            raise HTTPException(422, detail="Do not combine onboarding and editing.")
    context = checked_base(conn, node, body.edit, request) if body.edit is not None else None
    pin_map = _load_pin_map(conn, node["board_profile_id"])
    normalized = normalize(body.model_dump())
    plan = None
    if body.wiring_request is not None:
        devices, intervals, plan = _planned_config(conn, node_id, body)
        _assert_reviewed_plan(plan, body.expected_plan_fingerprint)
        normalized["devices"] = devices
        normalized["intervals"] = intervals
    if context is not None:
        plan = check_edit(conn, node, body, normalized, plan, context)
    setup = None
    if body.onboarding is not None:
        setup = check_setup(conn, node, body, request, normalized, plan)
    errors = validate(normalized, _camera_configurable(conn, node),
                      node["psram_size"] or 0, pin_map, _runtime_facts(node))
    return node, normalized, plan, errors, setup


@router.post("/api/nodes/{node_id}/config/validate")
def validate_config(
    node_id: str, body: ConfigBody, db: SQLiteManager = Depends(get_db),
    request: Request = None,
):
    try:
        with db.snapshot() as conn:
            detail = replay(conn, node_id, body) if body.onboarding else None
            if detail is not None:
                # An identical request already exists. No metadata or command
                # will be created when the client asks for its recorded result.
                return {"valid": True, "errors": [], "normalized": detail["desired_config"],
                        "wiring_plan": served_plan(load_plan(conn, node_id, detail["desired_version"]))}
            _, normalized, plan, errors, _ = _prepare_config(conn, node_id, body, request)
    except wiring_errors.PlannerRefusal as refusal:
        return refusal_response(refusal)
    except WiringPlanChanged as changed:
        return _wiring_plan_changed_response(changed)
    if errors:
        return {"valid": False, "errors": errors, "normalized": None,
                "wiring_plan": None}
    return {"valid": True, "errors": [], "normalized": normalized,
            "wiring_plan": served_plan(plan)}


@router.post("/api/nodes/{node_id}/config")
def push_config(
    node_id: str, body: ConfigBody, db: SQLiteManager = Depends(get_db),
    request: Request = None,
):
    # One writer boundary from checking the base and planner evidence to
    # recording the revision and its command. No transport I/O here.
    try:
        with db.transaction() as conn:
            if body.onboarding is None:
                return _push_config(conn, node_id, body, db, request)
            existing = replay(conn, node_id, body)
            if existing is not None:
                return existing
            node, normalized, plan, errors, setup = _prepare_config(conn, node_id, body, request)
            if errors:
                raise HTTPException(422, detail={"errors": errors, "normalized": None})
            updates, unchanged, retry = setup
            now = _now()
            created_id = None
            if not unchanged:
                created_id = _record_config(conn, node, normalized, plan, now)["command"]["command_id"]
            elif retry:
                # Validation above holds the same writer lock. Keep both the
                # expired history and the reviewed revision immutable.
                created_id = create_command(
                    conn, node_id, "config", config_version=retry["config_version"],
                    retry_of_command_id=retry["command_id"], created_at=datetime.fromisoformat(now),
                )["command_id"]
                conn.execute(
                    "UPDATE node_commands SET retry_count = ? WHERE command_id = ?",
                    (retry["retry_count"] + 1, created_id),
                )
            closures = write_node_updates(conn, node, updates, now)
            promoted = not created_id and try_finalize_onboarding(conn, node_id, now)
            result = bind_attempt(conn, node_id, body, created_id=created_id)
        if request is not None and (updates or promoted):
            publish_node_updates(db, request, node_id, list(updates), closures, promoted, now)
        return JSONResponse(status_code=201 if created_id else 200, content=result)
    except wiring_errors.PlannerRefusal as refusal:
        return refusal_response(refusal)
    except WiringPlanChanged as changed:
        return _wiring_plan_changed_response(changed)


def push_scaling(node_id, body, db, request):
    """Apply an anchor pair through the same guarded revision and command path."""
    with db.transaction() as conn:
        return _push_config(conn, node_id, body, db, request, scaling=True)


def _push_config(conn, node_id, body, db, request, *, scaling=False):
    node, normalized, plan, errors, _ = _prepare_config(
        conn, node_id, body, request, scaling=scaling,
    )
    if errors:
        raise HTTPException(422, detail={"errors": errors, "normalized": None})

    canonical = serialize_canonical(normalized)
    now = _now()

    # Idempotency check
    ncs = conn.execute("SELECT * FROM node_config_state WHERE node_id = ?", (node_id,)).fetchone()
    if ncs and ncs["desired_config_version"]:
        rev = conn.execute("SELECT payload_json FROM node_config_revisions WHERE node_id=? AND config_version=?",
            (node_id, ncs["desired_config_version"])).fetchone()
        if rev and serialize_canonical(json.loads(rev["payload_json"])) == canonical:
            return get_config_state(node_id, db)

    require_idle_config(conn, node_id)
    result = _record_config(conn, node, normalized, plan, now)
    if body.edit:
        result["registration_id"] = body.edit.registration_id
    return JSONResponse(status_code=201, content=result)


def _record_config(conn, node, normalized, plan, now):
    """Shared revision, wiring and command insertion inside the caller's transaction."""
    node_id = node["node_id"]
    # Generate version
    config_version = int(time.time())
    last_rev = conn.execute("SELECT MAX(config_version) FROM node_config_revisions WHERE node_id=?",
        (node_id,)).fetchone()
    if last_rev and last_rev[0] and last_rev[0] >= config_version:
        config_version = last_rev[0] + 1

    restart_expected = config_restart_expected(node["provisioning_state"])
    origin = "user_edit" if restart_expected else "onboarding"
    # The plan is written in the same statement as the config it produced.
    # One revision, one plan, one write — there is no window in which a
    # revision exists without the wiring it was planned from.
    conn.execute("""INSERT INTO node_config_revisions (node_id, config_version, payload_json,
        wiring_plan_json, origin, created_at)
        VALUES (?, ?, ?, ?, ?, ?)""",
        (node_id, config_version, json.dumps(normalized),
         serialize_plan(plan) if plan is not None else None, origin, now))
    conn.execute("""UPDATE node_config_state SET desired_config_version=?, sync_status='pending_delivery',
        updated_at=? WHERE node_id=?""", (config_version, now, node_id))
    if node["provisioning_state"] == "discovered":
        conn.execute("UPDATE nodes SET provisioning_state='onboarding', updated_at=? WHERE node_id=?", (now, node_id))
    command = create_command(
        conn, node_id, "config", config_version=config_version,
        restart_expected=restart_expected,
        created_at=datetime.fromisoformat(now.replace("Z", "+00:00")),
    )
    cmd_id = command["command_id"]
    ncs = conn.execute("SELECT * FROM node_config_state WHERE node_id=?", (node_id,)).fetchone()
    return {
        "sync_status": ncs["sync_status"],
        "desired_version": ncs["desired_config_version"],
        "sent_version": ncs["last_sent_config_version"],
        "applied_version": ncs["last_applied_config_version"],
        "rejected_version": ncs["last_rejected_config_version"],
        "confirmation_source": ncs["confirmation_source"],
        "desired_config": normalized,
        # Null on the legacy manual path. Never fabricated for one — see
        # migration 013.
        "wiring_plan": served_plan(plan),
        "origin": origin,
        "created_at": now,
        "command": {"command_id": cmd_id, "delivery_status": "pending", "restart_expected": restart_expected},
    }


# ── Config Revisions ──────────────────────────────────────────

@router.get("/api/nodes/{node_id}/config/revisions")
def list_revisions(node_id: str, db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    node = conn.execute("SELECT registration_generation FROM nodes WHERE node_id=? AND removed_at IS NULL", (node_id,)).fetchone()
    if not node:
        raise HTTPException(404)
    rows = conn.execute("""SELECT r.config_version, r.origin, r.created_at,
            r.wiring_plan_json IS NOT NULL AS has_wiring_plan
        FROM node_config_revisions r
        JOIN node_config_revision_lifecycles l
          ON l.node_id = r.node_id AND l.config_version = r.config_version
        WHERE r.node_id=? AND l.generation_id=? ORDER BY r.config_version DESC""",
        (node_id, node["registration_generation"])).fetchall()
    return {"items": [{"config_version": r["config_version"], "origin": r["origin"],
                        # Legacy and manual revisions have none. The flag lets
                        # a history view offer "view wiring" only where there
                        # is wiring to view, instead of fetching to find out.
                        "has_wiring_plan": bool(r["has_wiring_plan"]),
                        "created_at": r["created_at"]} for r in rows]}


@router.get("/api/nodes/{node_id}/config/revisions/{config_version}")
def get_revision(node_id: str, config_version: int, db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    node = conn.execute("SELECT registration_generation FROM nodes WHERE node_id=? AND removed_at IS NULL", (node_id,)).fetchone()
    if not node:
        raise HTTPException(404)
    r = conn.execute("""SELECT r.* FROM node_config_revisions r
        JOIN node_config_revision_lifecycles l
          ON l.node_id = r.node_id AND l.config_version = r.config_version
        WHERE r.node_id=? AND r.config_version=? AND l.generation_id=?""",
        (node_id, config_version, node["registration_generation"])).fetchone()
    if not r:
        raise HTTPException(404)
    return {"config_version": r["config_version"], "origin": r["origin"],
            "body": json.loads(r["payload_json"]),
            # The resolved snapshot as it was planned, not a replan. A planner
            # or recipe change since then does not move wires that are already
            # in a box, so history renders from what was stored.
            "wiring_plan": served_plan(load_plan(conn, node_id, config_version)),
            "created_at": r["created_at"]}


# ── Node Events ────────────────────────────────────────────────

@router.get("/api/nodes/{node_id}/events")
def list_node_events(
    node_id: str,
    category: str | None = Query(None),
    severity: str | None = Query(None),
    since: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    before_occurred_at: str | None = Query(None),
    before_event_id: str | None = Query(None),
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = conn.execute(
        "SELECT registration_generation FROM nodes "
        "WHERE node_id=? AND removed_at IS NULL", (node_id,)
    ).fetchone()
    if not node:
        raise HTTPException(404)
    where = ["node_id = ?", "generation_id = ?"]
    params: list = [node_id, node["registration_generation"]]
    if category:
        where.append("category = ?"); params.append(category)
    if severity:
        where.append("severity = ?"); params.append(severity)
    if since:
        where.append("occurred_at >= ?"); params.append(since)
    if before_occurred_at and before_event_id:
        where.append("(occurred_at < ? OR (occurred_at = ? AND event_id < ?))")
        params.extend([before_occurred_at, before_occurred_at, before_event_id])
    rows = conn.execute(f"""SELECT event_id, category, event_code, severity,
        message, details_json, occurred_at, created_at
        FROM node_events WHERE {' AND '.join(where)}
        ORDER BY occurred_at DESC, event_id DESC LIMIT ?""", params + [limit + 1]).fetchall()
    has_more = len(rows) > limit
    items = [{
        "node_id": node_id,
        "event_id": r["event_id"],
        "category": r["category"],
        "code": r["event_code"],
        "severity": r["severity"],
        "message": r["message"],
        "details": json.loads(r["details_json"]) if r["details_json"] else None,
        "occurred_at": r["occurred_at"],
        "created_at": r["created_at"],
    } for r in rows[:limit]]
    result = {"items": items, "has_more": has_more, "next_cursor": None}
    if has_more and items:
        result["next_cursor"] = {"before_occurred_at": items[-1]["occurred_at"],
                                  "before_event_id": items[-1]["event_id"]}
    return result
