"""Optional preconditions for editing one section of an applied revision.

Neither the preconditions nor public registration IDs enter the wire payload.
The caller reads and checks again inside the transaction creating the command.
"""
from __future__ import annotations

import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, StrictInt

from ..commands.service import command_to_dict
from ..node_detail.registration import registration_id, require_registration
from ..wiring.model import PLANNER_VERSION, STANDARD_MODE, validate_plan
from ..wiring.persistence import load_plan
from .config_validator import ANALOG_SCALABLE, normalize, serialize_canonical


class ConfigEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    registration_id: str
    applied_version: StrictInt
    desired_version: StrictInt | None
    section: Literal["intervals", "camera", "hardware", "scaling"]
    garden_id: str | None = None
    system_id: str | None = None
    board_profile_id: str | None = None
    board_identity_source: str | None = None
    device_id: str | None = None


def _conflict(code, message):
    raise HTTPException(409, detail={"error": code, "message": message})


def _fields(obj, keys):
    return obj is None or (
        isinstance(obj, dict) and obj.keys() <= keys
        and all(not isinstance(value, (list, dict)) for value in obj.values())
    )


def _public_revision(row):
    """Fail closed for unsupported shapes. Never return a partial editable body."""
    if not row:
        return None
    try:
        raw = json.loads(row["payload_json"])
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.keys() - normalize({}).keys():
        return None
    body = normalize(raw)
    camera = body["camera"]
    if camera is not None:
        options = {"snapshot_resolution", "stream_resolution", "storage_mode"}
        if (not isinstance(camera, dict) or camera.keys() != options | {"snapshot_interval"}
                or any(not isinstance(camera[key], str) or not camera[key] for key in options)
                or type(camera["snapshot_interval"]) is not int):
            return None
    if not _fields(body["power_io"], {"usb_detect_pin", "battery_adc_pin",
                                       "battery_voltage_divider"}):
        return None
    curve = body["battery_curve"]
    if curve is not None and not (isinstance(curve, list) and all(
        isinstance(point, list) and len(point) == 2
        and all(type(value) in (int, float) for value in point) for point in curve
    )):
        return None
    if (not isinstance(body["power_policy"], str) or type(body["sbm_enabled"]) is not bool
            or not isinstance(body["devices"], dict) or not isinstance(body["intervals"], dict)
            or any(type(v) is not int for v in body["intervals"].values())):
        return None
    for device in body["devices"].values():
        if (not isinstance(device, dict)
                or not _fields({k: v for k, v in device.items() if k != "params"}, {"type", "pin", "rom"})
                or not _fields(device.get("params"), {"v_min", "v_max", "out_min", "out_max",
                                                      "unit", "inverted", "pull"})):
            return None
    return body


def configuration_detail(conn, node_id):
    node = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=? AND removed_at IS NULL",
        (node_id,),
    ).fetchone()
    if not node:
        raise HTTPException(404)
    generation = node["registration_generation"]
    state = conn.execute(
        "SELECT * FROM node_config_state WHERE node_id=? AND generation_id=?",
        (node_id, generation),
    ).fetchone()
    state = dict(state) if state else {}
    desired = state.get("desired_config_version")
    applied = state.get("last_applied_config_version")
    rows = conn.execute(
        """SELECT r.config_version, r.payload_json, r.origin FROM node_config_revisions r
           JOIN node_config_revision_lifecycles l USING(node_id, config_version)
           WHERE r.node_id=? AND l.generation_id=? AND r.config_version IN (?,?)""",
        (node_id, generation, applied, desired),
    ).fetchall()
    revisions = {row["config_version"]: _public_revision(row) for row in rows}
    command = conn.execute(
        """SELECT * FROM node_commands WHERE node_id=? AND generation_id=?
           AND cmd_type='config' AND config_version=?
           ORDER BY created_at DESC, rowid DESC LIMIT 1""",
        (node_id, generation, desired),
    ).fetchone()
    return {
        "registration_id": registration_id(generation),
        "origin": next((row["origin"] for row in rows if row["config_version"] == desired), None),
        "sync_status": state.get("sync_status", "no_config"),
        "desired_version": desired,
        "sent_version": state.get("last_sent_config_version"),
        "applied_version": applied,
        "rejected_version": state.get("last_rejected_config_version"),
        "confirmation_source": state.get("confirmation_source"),
        "desired_config": revisions.get(desired),
        "applied_config": revisions.get(applied),
        "command": command_to_dict(conn, command) if command else None,
    }


def require_idle_config(conn, node_id):
    active_config = conn.execute(
        """
        SELECT command_id FROM node_commands
        WHERE node_id = ? AND cmd_type = 'config'
          AND delivery_status IN ('pending', 'sent')
        LIMIT 1
        """,
        (node_id,),
    ).fetchone()
    if active_config:
        raise HTTPException(
            409,
            detail={
                "error": "config_pending",
                "message": "A config command is already active.",
                "command_id": active_config["command_id"],
            },
        )


def check_edit_locks(conn, node, request, *, hardware):
    """Keep setup and later configuration changes behind the same interlocks."""
    node_id = node["node_id"]
    sessions = getattr(request.app.state, "calibration_sessions", None) if request else None
    if sessions is not None and sessions.has_active(node_id):
        _conflict("calibration_active", "Finish the active calibration first.")
    pending = conn.execute(
        """SELECT 1 FROM calibration_records c
           JOIN calibration_record_lifecycles l USING(calibration_id)
           WHERE c.node_id=? AND l.generation_id=? AND c.status='pending_apply' LIMIT 1""",
        (node_id, node["registration_generation"]),
    ).fetchone()
    if pending:
        _conflict("calibration_active", "A calibration is waiting for confirmation.")
    if hardware:
        from ..ota.operations import unresolved_operation
        if unresolved_operation(conn, node_id) is not None:
            _conflict("ota_unresolved", "Wait until the firmware update is resolved.")


def checked_base(conn, node, edit, request):
    """Resolve and check the reviewed revision before consulting the planner."""
    require_registration(node, edit.registration_id)
    node_id = node["node_id"]
    detail = configuration_detail(conn, node_id)
    if (node["provisioning_state"] != "provisioned"
            or detail["applied_version"] != edit.applied_version
            or detail["desired_version"] != edit.desired_version
            or not detail["applied_config"] or not detail["desired_config"]):
        _conflict("config_changed", "The configuration changed or is incomplete. Check the current values.")
    command = detail["command"] or {}
    status = command.get("delivery_status")
    if status in ("pending", "sent"):
        raise HTTPException(409, detail={
            "error": "config_pending", "message": "A config command is already active.",
            "command_id": command["command_id"],
        })
    sync = detail["sync_status"]
    current = sync == "in_sync" and edit.desired_version == edit.applied_version
    rejected = (sync == "rejected" and detail["rejected_version"] == edit.desired_version
                and status == "failed" and command.get("ack_status") == "rejected")
    if not current and not rejected and status != "expired":
        _conflict("config_unconfirmed", "The outcome of the last configuration is still unknown.")
    check_edit_locks(conn, node, request, hardware=edit.section in ("hardware", "scaling"))
    base = detail["applied_config"]
    try:
        previous = load_plan(conn, node_id, edit.applied_version)
        usable = previous is None or (
            previous["node_id"] == node_id
            and previous["config_devices"] == base["devices"]
            and previous["config_intervals"] == base["intervals"]
            and all(previous["board"][key] == node[key]
                    for key in ("board_profile_id", "board_identity_source"))
            and previous["planner_mode"] == STANDARD_MODE
            and previous["planner_version"] == PLANNER_VERSION
            and not validate_plan(previous)
        )
    except (KeyError, TypeError, AttributeError, ValueError):
        usable = False
    if not usable:
        _conflict("hardware_changed", "The stored plan does not match this board, planner or applied configuration.")
    return detail, previous


def _check_hardware(conn, node, edit, previous, plan):
    fields = {"board_profile_id", "board_identity_source", "garden_id", "system_id"}
    if (not fields <= edit.model_fields_set or not edit.garden_id
            or edit.board_identity_source not in ("reported", "manual")
            or any(node[key] != getattr(edit, key) for key in fields)):
        _conflict("hardware_changed", "Check the current board and placement before editing.")
    if not previous or not plan:
        _conflict("missing_plan", "The applied hardware cannot be reconstructed from a stored plan.")
    from ..node_detail.actions import _config_push
    from ..node_detail.service import build_node_snapshot
    action = _config_push(conn, build_node_snapshot(conn, node["node_id"]))
    if action.availability != "immediate":
        _conflict(action.reason_code, action.reason_message)
    # A stable device_id alone is not a physical identity. Never let a
    # replacement inherit another probe's active coefficients or range.
    calibrated = conn.execute(
        """SELECT c.device_id FROM calibration_records c
           JOIN calibration_record_lifecycles l USING(calibration_id)
           WHERE c.node_id=? AND l.generation_id=? AND c.status='active'""",
        (node["node_id"], node["registration_generation"]),
    ).fetchall()
    protected = {row["device_id"] for row in calibrated}
    old = {d["device_id"]: d for d in previous["devices"]}
    new = {d["device_id"]: d for d in plan["devices"]}
    for key, device in previous["config_devices"].items():
        if device.get("params") and device["type"] in ANALOG_SCALABLE:
            protected.add(key)
    for key in protected:
        if (key not in old or old[key] != new.get(key)
                or previous["config_devices"][key] != plan["config_devices"].get(key)):
            _conflict("interpretation_conflict", "This change cannot preserve a calibrated or scaled sensor safely.")


CAMERA_CHOICES = {
    "snapshot_resolution": ("svga", "vga"),
    "stream_resolution": ("vga", "qvga"),
    "snapshot_interval": (300, 600, 900, 1800, 3600),
    "storage_mode": ("hub",),
}


def _check_camera(base, next_camera):
    if not base or not next_camera or next_camera.get("storage_mode") != "hub":
        _conflict("camera_changed", "Only an existing Hub camera configuration can be edited.")
    choices = CAMERA_CHOICES
    if (base.keys() != next_camera.keys()
            or type(next_camera.get("snapshot_interval")) is not int
            or next_camera["snapshot_interval"] <= 0
            or all(next_camera.get(k) == base.get(k) for k in choices if k != "storage_mode")
            or any(base.get(k) != v and v not in choices.get(k, ()) for k, v in next_camera.items())):
        _conflict("camera_changed", "Choose supported settings or keep the existing values.")


def check_edit(conn, node, body, normalized, plan, context):
    """Validate intent and carry the exact wiring forward for a non-hardware edit."""
    edit = body.edit
    detail, previous = context
    base = detail["applied_config"]
    if set(normalized["intervals"]) != set(normalized["devices"]) or any(
        type(v) is not int for v in normalized["intervals"].values()
    ):
        raise HTTPException(422, detail="Supply integer intervals for exactly the selected devices.")
    allowed = {
        "hardware": {"devices", "intervals"}, "camera": {"camera"},
        "intervals": {"intervals"}, "scaling": {"devices"},
    }[edit.section]
    if any(base[key] != normalized[key] for key in base if key not in allowed):
        _conflict("config_changed", "An unrelated setting would be overwritten.")
    if edit.section == "hardware":
        if not body.wiring_request or not body.wiring_request.preserve_existing or not body.expected_plan_fingerprint:
            _conflict("missing_plan", "Review the complete wiring plan before applying.")
        _check_hardware(conn, node, edit, previous, plan)
    else:
        if plan is not None:
            _conflict("unexpected_plan", "Only hardware editing can plan new connections.")
        if edit.section == "camera":
            _check_camera(base["camera"], normalized["camera"])
        elif edit.section == "scaling":
            device = base["devices"].get(edit.device_id)
            if not device or device.get("type") not in ANALOG_SCALABLE:
                _conflict("device_changed", "The selected analog sensor changed.")
            changed = {**base["devices"], edit.device_id: {
                **device, "params": normalized["devices"][edit.device_id].get("params"),
            }}
            if changed != normalized["devices"]:
                _conflict("device_changed", "Scaling cannot change other settings.")
        if previous is not None:
            plan = {**previous, "config_intervals": normalized["intervals"],
                    "config_devices": normalized["devices"]}
    if serialize_canonical(normalized) == serialize_canonical(detail["desired_config"]):
        _conflict("unchanged_payload", "These settings already match the requested configuration.")
    return plan
