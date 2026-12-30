"""First setup uses the existing config revision and command as its lifecycle.

Only a request-to-command binding is new. It lets an interrupted client read
the outcome after a restart without replaying an HTTP write. Metadata and
request keys never enter the configuration sent to the node.
"""
import hashlib
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from ..api.nodes import ExpectedIdentity, PatchNodeRequest, checked_node_updates
from ..boards.catalog import camera_profile
from ..commands.service import UNPROVISIONED_STATES
from ..flash.recovery import open_recovery_state
from ..lifecycle import active_registration
from ..recipes.catalog import SENSOR_RECIPES, recipe_by_id
from ..wiring import errors
from ..wiring.model import plan_fingerprint
from ..wiring.persistence import load_plan
from ..wiring.planner import _detected_device_types
from ..wiring.service import discovered_hardware
from .config_edit import (
    CAMERA_CHOICES, _conflict, check_edit_locks, configuration_detail, require_idle_config,
)
from .config_validator import serialize_canonical


class OnboardingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    retry_of_command_id: str | None = Field(default=None, min_length=1, max_length=96)
    power_marker: StrictInt | None = Field(default=None, gt=0, le=253402300799999)
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{16,96}$")
    registration_id: str
    applied_version: StrictInt | None
    desired_version: StrictInt | None
    board_profile_id: str
    board_identity_source: Literal["reported", "manual"]
    expected_identity: ExpectedIdentity
    name: str = Field(min_length=1, max_length=100)
    garden_id: str = Field(min_length=1)
    system_id: str | None


def _digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _request_digest(node_id, body):
    # Includes the full planner request (intervals too), camera, reviewed
    # identity, base versions and intended metadata. A plan hash alone does not.
    content = body.model_dump(mode="json")
    if body.onboarding.retry_of_command_id is None:
        # Preserve the digest of requests made before explicit retry existed.
        del content["onboarding"]["retry_of_command_id"]
    return _digest([node_id, content])


def _target_digest(conn, node, detail):
    """Check retained target against current placement, board and revision."""
    version = detail["desired_version"]
    plan = load_plan(conn, node["node_id"], version)
    return _digest([
        node["node_id"], detail["registration_id"], version, detail["command"]["command_id"],
        node["board_profile_id"], node["board_identity_source"],
        node["name"], node["garden_id"], node["system_id"],
        detail["desired_config"], plan_fingerprint(plan) if plan else None,
    ])


# Only commands created with pre-publish attempt accounting can prove that
# zero attempts means no publish. A later no-op binding cannot upgrade one.
_DISPATCH_GUARDED = "v2:"


def _retryable_expiry(conn, node, detail):
    cmd = detail["command"]
    if (not cmd or cmd["delivery_status"] != "expired"
            or cmd["failure_reason"] != "command_expired"
            or not cmd["terminal_at"] or not cmd["expires_at"]
            or cmd["terminal_at"] < cmd["expires_at"]
            or cmd["delivery_attempts"] or cmd["last_sent_at"]
            or cmd["acked_at"] or cmd["ack_status"] or cmd["ack_reason"]
            or cmd["origin"] != "user" or not cmd["expects_ack"] or cmd["restart_expected"]
            or node["provisioning_state"] != "onboarding" or detail["origin"] != "onboarding"
            or detail["sync_status"] != "pending_delivery" or not detail["desired_config"]
            or detail["applied_version"] is not None or detail["confirmation_source"]
            or detail["desired_version"] in (detail["sent_version"], detail["rejected_version"])):
        return False
    return conn.execute(
        "SELECT 1 FROM onboarding_requests WHERE command_id=? AND target_digest=? LIMIT 1",
        (cmd["command_id"], _DISPATCH_GUARDED + _target_digest(conn, node, detail)),
    ).fetchone() is not None


def _confirmed(node, detail):
    """A matching observation may follow a lost ACK or uncertain terminal ACK."""
    cmd = detail["command"]
    if (not cmd or not cmd["last_sent_at"] or cmd["origin"] != "user"
            or detail["origin"] != "onboarding"
            or node["provisioning_state"] != "provisioned" or not node["garden_id"]
            or detail["sync_status"] != "in_sync" or not detail["applied_config"]
            or detail["applied_version"] != detail["desired_version"]
            or cmd["config_version"] != detail["applied_version"]):
        return False
    if detail["confirmation_source"] == "traffic_observed":
        # confirm_config_observed() requires a sent revision of this generation.
        # The command may already have expired or failed. Do not rewrite it.
        return (cmd["delivery_status"] in ("expired", "failed")
                or (cmd["delivery_status"] == "superseded"
                    and cmd["failure_reason"] == "confirmed_by_node"))
    return (detail["confirmation_source"] == "cmd_ack"
            and cmd["delivery_status"] == "completed" and cmd["ack_status"] == "applied")


def setup_detail(conn, node_id, request_id=None):
    """Read the current command or recover exactly the named request in one snapshot."""
    detail = configuration_detail(conn, node_id)
    node = active_registration(conn, node_id)
    command_id = (detail["command"] or {}).get("command_id")
    if request_id is not None:
        row = conn.execute(
            """SELECT r.* FROM onboarding_requests r JOIN node_commands c USING(command_id)
               WHERE r.request_id=? AND c.node_id=? AND c.generation_id=?""",
            (request_id, node_id, node["registration_generation"]),
        ).fetchone()
        if not row:
            raise HTTPException(404, detail="No recorded setup in this registration.")
        if row["command_id"] != command_id:
            _conflict("config_changed", "A different configuration or command replaced this setup.")
    else:
        row = conn.execute(
            "SELECT * FROM onboarding_requests WHERE command_id=? ORDER BY rowid DESC LIMIT 1",
            (command_id,),
        ).fetchone()
    matches = not row or row["target_digest"].removeprefix(_DISPATCH_GUARDED) == _target_digest(conn, node, detail)
    if request_id is not None and not matches:
        _conflict("config_changed", "The board, placement or configuration changed after setup.")
    return {
        **detail, "request_id": row["request_id"] if row else None,
        "provisioning_state": node["provisioning_state"],
        "name": node["name"] or f"NodeGarden-{node_id}",
        "garden_id": node["garden_id"], "system_id": node["system_id"],
        "confirmed": matches and _confirmed(node, detail),
        "can_retry_setup": matches and _retryable_expiry(conn, node, detail),
    }


def replay(conn, node_id, body):
    request_id = body.onboarding.request_id
    row = conn.execute(
        "SELECT request_digest FROM onboarding_requests WHERE request_id=?", (request_id,),
    ).fetchone()
    if not row:
        return None
    if row["request_digest"] != _request_digest(node_id, body):
        _conflict("request_conflict", "This request already belongs to a different setup.")
    return setup_detail(conn, node_id, request_id)


def bind_attempt(conn, node_id, body, *, created_id):
    detail = configuration_detail(conn, node_id)
    if (not detail["command"] or not detail["desired_config"]
            or (created_id and detail["command"]["command_id"] != created_id)):
        _conflict("config_changed", "The current configuration cannot be verified.")
    node = active_registration(conn, node_id)
    conn.execute(
        """INSERT INTO onboarding_requests
           (request_id, request_digest, target_digest, command_id) VALUES (?,?,?,?)""",
        (body.onboarding.request_id, _request_digest(node_id, body),
         (_DISPATCH_GUARDED if created_id else "") + _target_digest(conn, node, detail),
         detail["command"]["command_id"]),
    )
    return setup_detail(conn, node_id, body.onboarding.request_id)


def _check_sensor_evidence(node, wiring):
    # The planner already validates recipe/version, model and detected matches.
    # A look-alike chip cannot be identified by shape, or over a contrary report.
    found = _detected_device_types(discovered_hardware(node))
    for device in wiring.devices:
        recipe = recipe_by_id(device.recipe_id)
        profile = (recipe["identification"] or {}).get("visual_profile")
        others = {r["device_type"] for r in SENSOR_RECIPES if profile
                  and (r["identification"] or {}).get("visual_profile") == profile
                  and r["device_type"] != recipe["device_type"]}
        if others and (device.match_provenance.match_method == "visual_match"
                       or (others & found and recipe["device_type"] not in found)):
            raise errors.PlannerRefusal([errors.planner_error(
                errors.INVALID_MATCH_PROVENANCE,
                "Check the sensor model and the chip reported by this node.",
                instance_key=device.instance_key, recipe_id=device.recipe_id,
            )])


def check_setup(conn, node, body, request, normalized, plan):
    """Validate before writing; repeat under BEGIN IMMEDIATE on submission."""
    setup = body.onboarding
    node_id = node["node_id"]
    updates = checked_node_updates(conn, node, PatchNodeRequest(
        expected_registration_id=setup.registration_id,
        expected_identity=setup.expected_identity, name=setup.name,
        garden_id=setup.garden_id, system_id=setup.system_id,
    ))
    board = conn.execute(
        "SELECT has_camera, standard_planning_json FROM board_profiles WHERE board_profile_id=?",
        (node["board_profile_id"],),
    ).fetchone()
    if (not board or node["board_profile_id"] != setup.board_profile_id
            or node["board_identity_source"] != setup.board_identity_source):
        _conflict("hardware_changed", "Check the board before continuing.")
    if (body.edit is not None or body.power_policy != "wired" or body.sbm_enabled
            or body.battery_curve is not None
            or (body.power_io or {}).keys() - {"battery_adc_pin", "battery_voltage_divider", "usb_detect_pin"}
            or any(v is not None for v in (body.power_io or {}).values())):
        raise HTTPException(422, detail="First setup only supports wired power.")

    standard = json.loads(board["standard_planning_json"] or "{}").get("enabled")
    if body.camera is not None:
        try:
            camera_bus = camera_profile(node["board_profile_id"])
        except KeyError:
            camera_bus = None
        if (not board["has_camera"] or not camera_bus or standard is not False
                or setup.power_marker is not None
                or plan or body.expected_plan_fingerprint or body.devices or body.intervals):
            raise HTTPException(422, detail="Choose a supported camera-only board.")
        camera = body.camera
        if (camera.keys() != CAMERA_CHOICES.keys()
                or type(camera["snapshot_interval"]) is not int
                or any(camera[k] not in options for k, options in CAMERA_CHOICES.items())):
            raise HTTPException(422, detail="Choose supported camera settings.")
    else:
        if standard is not True or not plan or not body.expected_plan_fingerprint:
            _conflict("missing_plan", "Review the connections before applying setup.")
        _check_sensor_evidence(node, body.wiring_request)
        # The UI marks power-up with the Hub time returned by GET current
        # wiring. Recheck fresh contact for this registration, in UTC ms.
        # This establishes contact, not the position of a physical wire.
        contact = conn.execute(
            """SELECT 1 FROM node_runtime_state
               WHERE node_id=? AND generation_id=? AND connectivity_status='online'
                 AND unixepoch(last_seen_at) * 1000 > ?
                 AND unixepoch(?) * 1000 <= ?""",
            (node_id, node["registration_generation"], setup.power_marker,
             node["discovered_at"], setup.power_marker),
        ).fetchone()
        if not contact:
            _conflict("contact_unconfirmed", "Check that this node is back after power-up.")

    detail = configuration_detail(conn, node_id)
    command = detail["command"] or {}
    require_idle_config(conn, node_id)
    if (detail["sync_status"] == "no_config"
            or setup.applied_version != detail["applied_version"]
            or setup.desired_version != detail["desired_version"]
            or (setup.desired_version is not None and (
                not detail["desired_config"] or not command or detail["origin"] != "onboarding"))):
        _conflict("config_changed", "Check the latest configuration.")
    check_edit_locks(conn, node, request, hardware=True)
    recovery = open_recovery_state(conn, node_id)
    if recovery and recovery["config_restored"]:
        _conflict("recovery_pending", "Resolve the recovery before starting setup.")

    unchanged = bool(detail["desired_config"]) and (
        serialize_canonical(normalized) == serialize_canonical(detail["desired_config"]))
    if unchanged:
        # Same driver payload alone need not mean the same reviewed hardware.
        previous = load_plan(conn, node_id, setup.desired_version)
        if (plan_fingerprint(previous) if previous else None) != body.expected_plan_fingerprint:
            _conflict("hardware_changed", "The stored wiring differs from this review.")
    retry_of = setup.retry_of_command_id
    if retry_of is not None or command.get("delivery_status") == "expired":
        # A new request key alone is a read-back for identical settings.
        # Neither a stale command ID nor changed settings may bypass an
        # uncertain previous dispatch.
        if retry_of is not None and retry_of != command.get("command_id"):
            _conflict("config_changed", "The setup changed. Check the latest attempt.")
        if unchanged and updates and not retry_of:
            _conflict("config_changed", "Review the expired setup before changing its name or placement.")
        if (retry_of or not unchanged) and not _retryable_expiry(conn, node, detail):
            _conflict("config_unconfirmed", "Check the earlier setup before trying again.")
    if node["provisioning_state"] not in UNPROVISIONED_STATES:
        if updates or not unchanged or not _confirmed(node, detail):
            _conflict("config_changed", "The node is already set up. Open its configuration.")
    elif not unchanged and setup.desired_version is not None:
        rejected = (command["delivery_status"] == "failed" and command["ack_status"] == "rejected"
                    and command["ack_reason"] != "nvs_write_uncertain")
        if not rejected and command["delivery_status"] != "expired":
            _conflict("config_unconfirmed", "Check the outcome of the earlier setup first.")
    return updates, unchanged, command if unchanged and retry_of else None
