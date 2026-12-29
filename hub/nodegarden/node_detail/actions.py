"""Backend-owned node action availability for the frozen Alpha keyset."""

from __future__ import annotations

from collections.abc import Mapping

from .schemas import ActionAvailability, NodeActions, NodeSnapshot


def _value(kind: str, code: str | None = None, message: str | None = None):
    return ActionAvailability(
        availability=kind, reason_code=code, reason_message=message
    )


def _blocked(code: str, message: str):
    return _value("blocked", code, message)


def _queued(code: str, message: str):
    return _value("queued_until_contact", code, message)


def _config_push(conn, snapshot: NodeSnapshot):
    active = conn.execute(
        """
        SELECT 1 FROM node_commands
        WHERE node_id = ? AND cmd_type = 'config'
          AND delivery_status IN ('pending', 'sent')
        LIMIT 1
        """,
        (snapshot.node_id,),
    ).fetchone()
    if active:
        return _blocked("config_pending", "A config command is already active.")
    # While a firmware update is unresolved, delivery holds config back (it
    # stays queued with its own expiry). Never true while OTA is disabled.
    from ..ota.operations import unresolved_operation
    if unresolved_operation(conn, snapshot.node_id) is not None:
        return _queued(
            "ota_unresolved",
            "Held until the firmware update on this node is resolved.")
    runtime = conn.execute(
        "SELECT sleep_phase FROM node_runtime_state WHERE node_id = ?",
        (snapshot.node_id,),
    ).fetchone()
    sleep_phase = runtime["sleep_phase"] if runtime else None
    if snapshot.runtime_mode is None:
        return _queued("runtime_unknown", "Queued until this node makes contact.")
    if sleep_phase == "sleeping":
        return _queued(
            "node_sleeping", "This setting will be delivered when the node checks in."
        )
    if snapshot.connectivity_status == "online":
        return _value("immediate")
    if snapshot.connectivity_status == "stale":
        return _queued("node_stale", "Queued until this node makes contact.")
    if snapshot.connectivity_status == "offline":
        return _queued("node_offline", "Queued until this node reconnects.")
    return _queued("node_offline", "Queued until this node makes contact.")


_OTA_MESSAGES = {
    "firmware_not_supported": "This action is not supported by the current firmware.",
    "ota_in_progress": "A firmware update on this node is still in progress.",
    "ota_outcome_unknown": "The outcome of the last firmware update is not known yet.",
    "authority_fenced": "Firmware updates are fenced for this node; it needs recovery.",
    "node_fenced": "The node reports a fence; it needs recovery.",
    "session_snapshot_stale": "The node has not reported recently.",
    "power_policy_not_eligible": "Only a wired node can be updated.",
}


def _ota_update(conn, snapshot: NodeSnapshot, gate):
    """From the same assessment the OTA status reports and the same
    authorities creation applies (``operations.assess_node``): ``immediate``
    exactly when an operation could be created now, else blocked with the
    code creation would refuse with first. While the production gate is
    closed that is ``firmware_not_supported``, as before."""
    from ..ota.operations import PRODUCTION_GATE, assess_node
    assessment = assess_node(conn, snapshot.node_id, gate or PRODUCTION_GATE)
    reasons = assessment["eligibility"]["reason_codes"]
    if not reasons:
        return _value("immediate")
    return _blocked(reasons[0], _OTA_MESSAGES.get(
        reasons[0], "A firmware update is not possible right now."))


def evaluate_node_actions(
    conn,
    snapshot: NodeSnapshot,
    applied_config: dict | None,
    ota_gate=None,
) -> NodeActions:
    """Evaluate every node-level action from persisted canonical facts.

    The current universal firmware implements Config, Calibration and manual
    Camera capture commands. Route existence is never treated as firmware
    support; the camera gate below is still authoritative. ``ota_gate`` is
    the production OTA gate unless a test injects another.
    """
    camera = applied_config.get("camera") if isinstance(applied_config, dict) else None
    has_camera = isinstance(camera, Mapping)
    firmware_missing = _blocked(
        "firmware_not_supported",
        "This action is not supported by the current firmware.",
    )
    camera_missing = _blocked(
        "unsupported_capability", "This node has no applied camera capability."
    )
    immediate = _value("immediate")

    def camera_gate():
        """The conjunction every current camera operation shares.

        Returns a blocked availability, or None when the camera is genuinely
        usable right now. Intent, runtime state and reachability are three
        separate facts and each gets its own answer, because "camera failed"
        and "node offline" need different things from the user.
        """
        if not has_camera:
            return camera_missing
        if snapshot.camera_state != "ready":
            return _blocked(
                "camera_not_ready",
                "The configured camera is not currently ready.",
            )
        if snapshot.connectivity_status != "online":
            return _blocked(
                "node_offline",
                "The camera node is not currently reachable.",
            )
        return None

    def live_action():
        """Live view is real now: the node serves MJPEG on /stream.

        Only `immediate` — a live view is a thing happening now, so there is
        nothing sensible to queue until contact. Whether the stream actually
        opens is still the stream route's answer; this says only that it is
        worth trying.
        """
        return camera_gate() or immediate

    def snapshot_action():
        """Manual capture is immediate only while the Camera is usable now."""
        return camera_gate() or immediate

    return NodeActions(
        find=firmware_missing,
        config_validate=immediate,
        config_push=_config_push(conn, snapshot),
        camera_live=live_action(),
        snapshot_request=snapshot_action(),
        ota_update=_ota_update(conn, snapshot, ota_gate),
        enter_on_demand_mode=firmware_missing,
        enter_sleep_mode=firmware_missing,
        remove_from_hub=immediate,
        rename_node=immediate,
        move_node=immediate,
        view_history=_value("read_only"),
    )
