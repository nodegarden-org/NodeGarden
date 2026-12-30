"""Canonical Node Snapshot, Inventory, and Assessment projections."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping

from ..alerts.evidence import unresolved_by_node
from ..alerts.lifecycle import event_to_dict
from ..db.sqlite import read_snapshot
from ..assessment import assess_node, check_context, enabled_limits, open_episodes, reading_state
from ..liveness.inventory import TelemetryUnavailableError, build_expected_measurement_inventory
from ..analog.interpretation import SCALED_TYPES
from ..onboarding.config_validator import CALIBRATABLE
from ..runtime.schedule import derive_expected_contact_schedule
from .applied_revision import AppliedRevisionIdentity
from .registration import registration_id
from .schemas import (
    ActionAvailability,
    ActiveCalibration,
    AssessmentFreshness,
    AssessmentPreconditions,
    AssessmentReason,
    CalibrationSummary,
    CalibrationWorkflow,
    CompletenessAssessment,
    ConfigPrecondition,
    DeviceActions,
    DiagnosticsSnapshot,
    InventoryCoverage,
    LatestMeasurement,
    MeasurementError,
    MeasurementInventoryItem,
    MeasurementInventoryResponse,
    NodeAssessmentResponse,
    NodeConfigSummary,
    NodeSnapshot,
    PowerPrecondition,
    PublicDiscoveredHardware,
    PublicOneWireHardware,
    SignalPrecondition,
    TrustAssessment,
)
from .actions import evaluate_node_actions


PUBLIC_HARDWARE_SCHEMA_VERSION = 1
PUBLIC_HARDWARE_MAX_ITEMS = 64
PUBLIC_HARDWARE_MAX_STRING_LENGTH = 128


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _bounded_strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if not isinstance(item, str) or len(item) > PUBLIC_HARDWARE_MAX_STRING_LENGTH:
            continue
        result.append(item)
        if len(result) == PUBLIC_HARDWARE_MAX_ITEMS:
            break
    return result


def project_public_discovered_hardware(
    raw_json: str | None,
) -> PublicDiscoveredHardware | None:
    if not raw_json:
        return None
    try:
        payload = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, Mapping):
        return None

    if "discovered" in payload:
        discovered = payload["discovered"]
    elif "i2c" in payload or "onewire" in payload:
        # Also accept the stored discovery sub-object itself.
        discovered = payload
    else:
        return None
    if not isinstance(discovered, Mapping):
        return None
    onewire = discovered.get("onewire")
    onewire = onewire if isinstance(onewire, Mapping) else {}
    return PublicDiscoveredHardware(
        schema_version=PUBLIC_HARDWARE_SCHEMA_VERSION,
        i2c=_bounded_strings(discovered.get("i2c")),
        onewire=PublicOneWireHardware(
            ds18b20=_bounded_strings(onewire.get("ds18b20")),
        ),
    )


def _known_hardware_bool(node, column: str) -> bool | None:
    # The existing columns predate tri-state discovery and default to false.
    # Only a retained discovery payload proves that false was observed.
    if node["discovered_hardware_json"] is None:
        return None
    return bool(node[column])


def _reject_reason(conn, node_id: str, rejected_version: int | None) -> str | None:
    if rejected_version is None:
        return None
    row = conn.execute(
        """
        SELECT ack_reason
        FROM node_commands
        WHERE node_id = ? AND cmd_type = 'config' AND config_version = ?
          AND delivery_status = 'completed' AND ack_status = 'rejected'
        ORDER BY created_at DESC, command_id DESC
        LIMIT 1
        """,
        (node_id, rejected_version),
    ).fetchone()
    return row["ack_reason"] if row else None


def _diagnostics(nrs) -> DiagnosticsSnapshot | None:
    if nrs is None:
        return None
    values = {
        "heap_free": nrs["diag_heap_free"],
        "heap_min": nrs["diag_heap_min"],
        "i2c_resets": nrs["diag_i2c_resets"],
        "wifi_reconnects": nrs["diag_wifi_reconnects"],
        "mqtt_reconnects": nrs["diag_mqtt_reconnects"],
        "watchdog_resets": nrs["diag_watchdog_resets"],
    }
    observed = {
        name: nrs[f"diag_{name}_observed_at"] for name in values
    }
    if not any(value is not None for value in (*values.values(), *observed.values())):
        return None
    fields = {}
    for name, value in values.items():
        fields[name] = value
        fields[f"{name}_observed_at"] = observed[name]
    return DiagnosticsSnapshot(**fields)


def _config_summary(conn, node_id: str, ncs) -> NodeConfigSummary | None:
    if ncs is None:
        return None
    identity = AppliedRevisionIdentity.from_config_state(dict(ncs))
    return NodeConfigSummary(
        sync_status=ncs["sync_status"],
        desired_version=ncs["desired_config_version"],
        sent_version=ncs["last_sent_config_version"],
        applied_version=identity.version,
        applied_revision_status=identity.status,
        rejected_version=ncs["last_rejected_config_version"],
        reject_reason=_reject_reason(
            conn, node_id, ncs["last_rejected_config_version"]
        ),
        confirmation_source=ncs["confirmation_source"],
    )


def _camera_configured(conn, node_id: str, generation_id: str, ncs) -> bool | None:
    """Project camera intent from the exact applied revision."""
    identity = AppliedRevisionIdentity.from_config_state(
        dict(ncs) if ncs is not None else None
    )
    if identity.status == "absent":
        return False
    if identity.status != "known":
        return None
    row = conn.execute(
        """
        SELECT r.payload_json
        FROM node_config_revisions r
        JOIN node_config_revision_lifecycles l
          ON l.node_id = r.node_id AND l.config_version = r.config_version
        WHERE r.node_id = ? AND r.config_version = ? AND l.generation_id = ?
        """,
        (node_id, identity.version, generation_id),
    ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload_json"])
    except (json.JSONDecodeError, TypeError):
        return None
    return isinstance(payload, Mapping) and isinstance(payload.get("camera"), Mapping)


# Older overview projections import this name directly.
_registration_id = registration_id


def build_node_snapshot(conn, node_id: str) -> NodeSnapshot:
    node = conn.execute(
        """
        SELECT n.*, g.name AS garden_name, s.name AS system_name,
               bp.display_name AS board_display_name,
               bp.has_camera AS board_camera_capable
        FROM nodes n
        LEFT JOIN gardens g ON n.garden_id = g.garden_id
        LEFT JOIN systems s ON n.system_id = s.system_id
        LEFT JOIN board_profiles bp ON n.board_profile_id = bp.board_profile_id
        WHERE n.node_id = ? AND n.removed_at IS NULL
        """,
        (node_id,),
    ).fetchone()
    if node is None:
        raise LookupError(node_id)

    nrs = conn.execute(
        "SELECT * FROM node_runtime_state WHERE node_id = ? AND generation_id = ?",
        (node_id, node["registration_generation"]),
    ).fetchone()
    ncs = conn.execute(
        "SELECT * FROM node_config_state WHERE node_id = ? AND generation_id = ?",
        (node_id, node["registration_generation"]),
    ).fetchone()
    calibrations = conn.execute(
        """
        SELECT c.calibration_id, c.device_id, c.sensor_class, c.slope, c.offset,
               c.calibrated_at
        FROM calibration_records c
        JOIN calibration_record_lifecycles l
          ON l.calibration_id = c.calibration_id
        WHERE c.node_id = ? AND c.status = 'active'
          AND l.generation_id = ?
        ORDER BY c.device_id, c.calibrated_at DESC, c.calibration_id
        """,
        (node_id, node["registration_generation"]),
    ).fetchall()

    runtime = dict(nrs) if nrs is not None else {}
    return NodeSnapshot(
        registration_id=_registration_id(node["registration_generation"]),
        node_id=node["node_id"],
        name=node["name"] or f"NodeGarden-{node['node_id']}",
        garden_id=node["garden_id"],
        garden_name=node["garden_name"],
        system_id=node["system_id"],
        system_name=node["system_name"],
        provisioning_state=node["provisioning_state"],
        discovered_at=node["discovered_at"],
        provisioned_at=node["provisioned_at"],
        board_profile_id=node["board_profile_id"],
        board_display_name=node["board_display_name"],
        board_identity_source=node["board_identity_source"],
        chip_model=node["chip_model"],
        psram_size=node["psram_size"],
        flash_size=node["flash_size"],
        has_camera=_known_hardware_bool(node, "has_camera"),
        camera_capable=(
            bool(node["board_camera_capable"])
            if node["board_camera_capable"] is not None
            else None
        ),
        camera_configured=_camera_configured(
            conn,
            node_id,
            node["registration_generation"],
            ncs,
        ),
        camera_state=runtime.get("camera_state"),
        camera_sensor=runtime.get("camera_sensor"),
        camera_failure_code=runtime.get("camera_failure_code"),
        camera_observed_at=runtime.get("camera_state_observed_at"),
        runtime_status_observed_at=runtime.get("runtime_status_observed_at"),
        has_microsd=_known_hardware_bool(node, "has_microsd"),
        microsd_capacity=node["microsd_capacity"],
        hardware_observed_at=None,
        discovered_hardware=project_public_discovered_hardware(
            node["discovered_hardware_json"]
        ),
        connectivity_status=runtime.get("connectivity_status", "unknown"),
        last_seen_at=runtime.get("last_seen_at"),
        offline_since=runtime.get("offline_since"),
        ip=runtime.get("ip"),
        ip_observed_at=runtime.get("ip_observed_at"),
        last_rssi=runtime.get("last_rssi"),
        last_rssi_observed_at=runtime.get("last_rssi_observed_at"),
        fw_version=runtime.get("fw_version"),
        fw_version_observed_at=runtime.get("fw_version_observed_at"),
        fw_build_hash=runtime.get("fw_build_hash"),
        fw_build_hash_observed_at=runtime.get("fw_build_hash_observed_at"),
        power_policy=runtime.get("power_policy"),
        power_policy_observed_at=runtime.get("power_policy_observed_at"),
        runtime_mode=runtime.get("runtime_mode"),
        runtime_mode_observed_at=runtime.get("runtime_mode_observed_at"),
        usb_present=(
            bool(runtime["usb_present"])
            if runtime.get("usb_present") is not None
            else None
        ),
        usb_present_observed_at=runtime.get("usb_present_observed_at"),
        battery_voltage=runtime.get("battery_voltage"),
        battery_voltage_observed_at=runtime.get("battery_voltage_observed_at"),
        battery_percent=runtime.get("battery_percent"),
        battery_percent_observed_at=runtime.get("battery_percent_observed_at"),
        safe_mode_reason_code=runtime.get("safe_mode_reason_code"),
        safe_mode_reason_code_observed_at=runtime.get(
            "safe_mode_reason_code_observed_at"
        ),
        safe_mode_entered_at=runtime.get("safe_mode_entered_at"),
        safe_mode_entered_at_observed_at=runtime.get(
            "safe_mode_entered_at_observed_at"
        ),
        recommended_recovery_action_ids=[],
        diagnostics=_diagnostics(nrs),
        config=_config_summary(conn, node_id, ncs),
        calibrations=[CalibrationSummary(**dict(row)) for row in calibrations],
    )


def _pending_session_id(conn, calibration_id: str) -> str | None:
    row = conn.execute(
        "SELECT session_context_json FROM calibration_sample_sets "
        "WHERE calibration_id = ?",
        (calibration_id,),
    ).fetchone()
    if row is None or not row["session_context_json"]:
        return None
    try:
        context = json.loads(row["session_context_json"])
    except (json.JSONDecodeError, TypeError):
        return None
    session_id = context.get("session_id") if isinstance(context, Mapping) else None
    return session_id if isinstance(session_id, str) else None


def _calibration_availability(
    device_type: str,
    *,
    has_pending: bool,
    active_session_device: str | None,
    device_id: str,
    power_policy: str | None,
    runtime_mode: str | None,
) -> ActionAvailability:
    if device_type not in CALIBRATABLE:
        return ActionAvailability(
            availability="blocked",
            reason_code="unsupported_capability",
            reason_message="This device is not calibratable.",
        )
    if has_pending:
        return ActionAvailability(
            availability="blocked",
            reason_code="calibration_pending",
            reason_message="A calibration is waiting for device confirmation.",
        )
    if active_session_device not in (None, device_id):
        return ActionAvailability(
            availability="blocked",
            reason_code="active_calibration_session",
            reason_message="Another calibration session is active on this node.",
        )
    if power_policy in ("battery", "backup") and runtime_mode != "on_demand":
        return ActionAvailability(
            availability="blocked",
            reason_code=(
                "runtime_unknown" if runtime_mode is None else "requires_on_demand"
            ),
            reason_message=(
                "Runtime information is unavailable."
                if runtime_mode is None
                else "Battery nodes must be in on-demand mode for calibration."
            ),
        )
    return ActionAvailability(
        availability="immediate", reason_code=None, reason_message=None
    )


def _scaling_availability(
    device_type: str,
    *,
    sync_status: str | None,
) -> ActionAvailability:
    """Whether the analog scaling range can be set for this device right now.

    Mirrors the analog-scaling apply endpoint: anchors are captured from the
    RUNNING node, so the desired config must already match the applied one.
    """
    if device_type not in SCALED_TYPES:
        return ActionAvailability(
            availability="blocked",
            reason_code="unsupported_capability",
            reason_message="This device does not use an analog scaling range.",
        )
    if sync_status != "in_sync":
        return ActionAvailability(
            availability="blocked",
            reason_code="config_not_in_sync",
            reason_message=(
                "The node has not confirmed its current configuration yet."
            ),
        )
    return ActionAvailability(
        availability="immediate", reason_code=None, reason_message=None
    )


@dataclass(frozen=True)
class InventoryEvaluation:
    response: MeasurementInventoryResponse
    applied_config: dict | None
    connectivity_status: str


def build_measurement_inventory(
    conn,
    influxdb,
    calibration_sessions,
    node_id: str,
    *,
    generated_at: datetime | None = None,
) -> InventoryEvaluation:
    generated_at = generated_at or utc_now()
    internal = build_expected_measurement_inventory(
        conn,
        influxdb,
        calibration_sessions,
        node_ids=[node_id],
        now=generated_at,
    )
    context = internal["contexts"].get(node_id)
    config_state = context.get("config_state") if context else None
    identity = AppliedRevisionIdentity.from_config_state(config_state)
    applied_config = context.get("applied_config") if context else None
    config_loaded = bool(context and context.get("applied_config_loaded"))
    coverage_known = identity.status == "known" and config_loaded

    with read_snapshot(conn):
        episodes = open_episodes(conn, node_id)
        limits = enabled_limits(conn)
        node = conn.execute(
            """SELECT n.node_id, n.garden_id, n.system_id, n.registration_generation,
                      n.name, n.provisioning_state, r.connectivity_status, r.runtime_mode,
                      c.last_applied_config_version
               FROM nodes n LEFT JOIN node_runtime_state r
                 ON r.node_id = n.node_id AND r.generation_id = n.registration_generation
               LEFT JOIN node_config_state c
                 ON c.node_id = n.node_id AND c.generation_id = n.registration_generation
               WHERE n.node_id = ? AND n.removed_at IS NULL""", (node_id,)
        ).fetchone()
        if node is None:
            raise LookupError(node_id)
        generation = node["registration_generation"]
        if context or node["provisioning_state"] == "provisioned":
            check_context(node, context)
        living, readings, by_measurement, evidence = assess_node(
            node, internal["items"], coverage_known, episodes[node_id], limits,
            unresolved_by_node(conn, node_id)[node_id],
        )
    active_rows = conn.execute(
        """
        SELECT c.calibration_id, c.device_id, c.calibrated_at
        FROM calibration_records c
        JOIN calibration_record_lifecycles l
          ON l.calibration_id = c.calibration_id
        WHERE c.node_id = ? AND c.status = 'active'
          AND l.generation_id = (
              SELECT registration_generation FROM nodes
              WHERE node_id = ? AND removed_at IS NULL
          )
        ORDER BY c.calibrated_at DESC, c.calibration_id
        """,
        (node_id, node_id),
    ).fetchall()
    active_by_device = {}
    for row in active_rows:
        active_by_device.setdefault(row["device_id"], row)
    pending_rows = conn.execute(
        """
        SELECT c.calibration_id, c.device_id
        FROM calibration_records c
        JOIN calibration_record_lifecycles l
          ON l.calibration_id = c.calibration_id
        WHERE c.node_id = ? AND c.status = 'pending_apply'
          AND l.generation_id = (
              SELECT registration_generation FROM nodes
              WHERE node_id = ? AND removed_at IS NULL
          )
        ORDER BY c.calibrated_at DESC, c.calibration_id
        """,
        (node_id, node_id),
    ).fetchall()
    pending_by_device = {}
    for row in pending_rows:
        pending_by_device.setdefault(row["device_id"], row)
    active_session = internal["calibration_sessions"].get(node_id)

    items = []
    for order, internal_item in enumerate(internal["items"]):
        if internal_item["node_id"] != node_id:
            continue
        measurement_id = internal_item["measurement_id"]
        latest = internal_item["latest"]
        active = active_by_device.get(internal_item["device_id"])
        pending = pending_by_device.get(internal_item["device_id"])
        workflow = None
        if (
            active_session is not None
            and active_session.device_id == internal_item["device_id"]
        ):
            workflow = CalibrationWorkflow(
                state="calibrating",
                session_id=active_session.session_id,
                candidate_calibration_id=None,
            )
        elif pending is not None:
            workflow = CalibrationWorkflow(
                state="pending_apply",
                session_id=_pending_session_id(conn, pending["calibration_id"]),
                candidate_calibration_id=pending["calibration_id"],
            )

        current_error = internal_item.get("latest_error")
        items.append(MeasurementInventoryItem(
            living=readings[measurement_id],
            threshold_evidence=evidence.get(measurement_id),
            open_episodes=[event_to_dict(e) for e in by_measurement[measurement_id]],
            device_id=internal_item["device_id"],
            measurement_id=measurement_id,
            display_name=internal_item["display_name"],
            unit=internal_item["unit"],
            semantic_type=internal_item["semantic_type"],
            state=reading_state(internal_item, by_measurement[measurement_id]),
            interpretation=internal_item["interpretation"],
            semantically_assessable=internal_item["semantically_assessable"],
            has_reported=internal_item["has_reported"],
            last_reported_at=internal_item["last_reported_at"],
            order=order,
            latest=(
                LatestMeasurement(
                    timestamp=latest["time"],
                    value=latest.get("value"),
                    raw=latest.get("raw"),
                    uncalibrated=bool(latest.get("uncalibrated", False)),
                    unscaled=bool(latest.get("unscaled", False)),
                    runtime_mode=latest.get("runtime_mode"),
                )
                if latest is not None
                else None
            ),
            error=(
                MeasurementError(**current_error)
                if internal_item["state"] == "failed" and current_error
                else None
            ),
            active_calibration=(
                ActiveCalibration(
                    calibration_id=active["calibration_id"],
                    calibrated_at=active["calibrated_at"],
                )
                if active is not None
                else None
            ),
            calibration_workflow=workflow,
        ))

    device_actions = []
    has_any_calibratable_target = None
    if coverage_known:
        devices = applied_config.get("devices", {}) if applied_config else {}
        has_any_calibratable_target = any(
            isinstance(device, Mapping) and device.get("type") in CALIBRATABLE
            for device in devices.values()
        )
        runtime = context.get("node_state", {}) if context else {}
        sync_status = (config_state or {}).get("sync_status")
        for device_id in sorted(devices):
            device = devices[device_id]
            if not isinstance(device, Mapping):
                continue
            device_actions.append(DeviceActions(
                device_id=device_id,
                calibration=_calibration_availability(
                    str(device.get("type", "")),
                    has_pending=device_id in pending_by_device,
                    active_session_device=(
                        active_session.device_id if active_session else None
                    ),
                    device_id=device_id,
                    power_policy=runtime.get("power_policy"),
                    runtime_mode=runtime.get("runtime_mode"),
                ),
                scaling=_scaling_availability(
                    str(device.get("type", "")),
                    sync_status=sync_status,
                ),
            ))
    elif identity.status == "absent":
        has_any_calibratable_target = False

    response = MeasurementInventoryResponse(
        registration_id=_registration_id(generation),
        living=living,
        node_id=node_id,
        applied_version=identity.version,
        applied_revision_status=identity.status,
        coverage=InventoryCoverage(
            status="known" if coverage_known else "unknown",
            applied_revision_present=identity.revision_present,
            applied_config_loaded=config_loaded,
        ),
        has_any_calibratable_target=has_any_calibratable_target,
        device_actions=device_actions,
        items=items if coverage_known else [],
        generated_at=generated_at,
    )
    return InventoryEvaluation(
        response=response, applied_config=applied_config,
        connectivity_status=node["connectivity_status"] or "unknown",
    )


def signal_class(rssi: int | None) -> str:
    if rssi is None:
        return "unknown"
    if rssi >= -55:
        return "excellent"
    if rssi >= -67:
        return "good"
    if rssi >= -75:
        return "fair"
    return "poor"


def _reason(
    code: str,
    message: str,
    *,
    item: MeasurementInventoryItem | None = None,
    observed_at=None,
    count: int | None = None,
) -> AssessmentReason:
    return AssessmentReason(
        code=code,
        message=message,
        device_id=item.device_id if item else None,
        measurement_id=item.measurement_id if item else None,
        observed_at=observed_at,
        count=count,
    )


def _completeness(inventory: MeasurementInventoryResponse) -> CompletenessAssessment:
    if inventory.coverage.status == "unknown":
        reason = _reason(
            "applied_coverage_unknown",
            "NodeGarden cannot determine the expected readings.",
        )
        return CompletenessAssessment(
            status="unknown",
            primary_reason=reason,
            reasons=[],
            expected_count=0,
            reporting_count=0,
            never_reported_count=0,
            stale_count=0,
            failed_count=0,
            unknown_count=0,
        )

    items = inventory.items
    counts = {
        state: sum(item.state == state for item in items)
        for state in ("ok", "stale", "failed", "unknown")
    }
    never = [item for item in items if not item.has_reported]
    findings = []
    for state, code, message in (
        ("failed", "measurement_failed", "Expected reading failed."),
        ("stale", "measurement_stale", "Expected reading is stale."),
        ("unknown", "measurement_unknown", "Expected reading status is unavailable."),
    ):
        matches = [item for item in items if item.state == state]
        if matches:
            first = matches[0]
            observed_at = (
                first.error.occurred_at
                if first.error is not None
                else first.last_reported_at
            )
            findings.append((code, _reason(
                code, message, item=first, observed_at=observed_at, count=len(matches)
            )))
    if never:
        first = never[0]
        findings.append(("measurement_never_reported", _reason(
            "measurement_never_reported",
            "Expected reading has not reported yet.",
            item=first,
            count=len(never),
        )))

    priority = {
        "measurement_failed": 0,
        "measurement_never_reported": 1,
        "measurement_stale": 2,
        "measurement_unknown": 3,
    }
    findings.sort(key=lambda finding: priority[finding[0]])
    reasons = [finding[1] for finding in findings]
    if not items:
        status = "not_applicable"
    elif reasons:
        status = "incomplete"
    else:
        status = "complete"
    return CompletenessAssessment(
        status=status,
        primary_reason=reasons[0] if reasons else None,
        reasons=reasons[1:],
        expected_count=len(items),
        reporting_count=counts["ok"],
        never_reported_count=len(never),
        stale_count=counts["stale"],
        failed_count=counts["failed"],
        unknown_count=counts["unknown"],
    )


def _normalize_inventory_for_assessment(
    snapshot: NodeSnapshot,
    inventory: MeasurementInventoryResponse,
) -> MeasurementInventoryResponse:
    """Suppress current OK evidence when the node reports Safe Mode.

    The public Inventory remains an independently evaluated resource.  The
    Assessment contract, however, requires Safe Mode and Completeness to be
    normalized inside one evaluation so an older/currently cached OK row
    cannot make the Assessment complete.
    """
    if (
        snapshot.runtime_mode != "safe_mode"
        or inventory.coverage.status != "known"
    ):
        return inventory

    normalized_items = [
        item.model_copy(update={"state": "unknown"})
        if item.state == "ok"
        else item
        for item in inventory.items
    ]
    return inventory.model_copy(update={"items": normalized_items})


def _trust(
    snapshot: NodeSnapshot,
    inventory: MeasurementInventoryResponse,
    completeness: CompletenessAssessment,
    *,
    applied_config: dict | None,
) -> TrustAssessment:
    items = inventory.items
    failed = [item for item in items if item.state == "failed"]
    findings: list[tuple[int, int, AssessmentReason]] = []

    if snapshot.runtime_mode == "safe_mode":
        findings.append((3, 0, _reason(
            "safe_mode",
            "This node is in safe mode.",
            observed_at=snapshot.runtime_mode_observed_at,
        )))
    if snapshot.connectivity_status == "offline":
        findings.append((3, 2, _reason(
            "node_offline", "This node is offline.", observed_at=snapshot.offline_since
        )))
    if completeness.expected_count > 0 and len(failed) == completeness.expected_count:
        findings.append((3, 3, _reason(
            "all_measurements_failed",
            "All expected readings failed.",
            item=failed[0],
            observed_at=failed[0].error.occurred_at if failed[0].error else None,
            count=len(failed),
        )))
    elif failed:
        findings.append((2, 4, _reason(
            "measurement_read_failed",
            "One or more expected readings failed.",
            item=failed[0],
            observed_at=failed[0].error.occurred_at if failed[0].error else None,
            count=len(failed),
        )))
    if snapshot.connectivity_status == "stale":
        findings.append((2, 5, _reason(
            "node_stale", "This node is late checking in.", observed_at=snapshot.last_seen_at
        )))

    has_current_measurement_evidence = any(item.state == "ok" for item in items)
    measurementless_assessable = (
        inventory.coverage.status == "known"
        and not items
        and snapshot.connectivity_status == "online"
        and snapshot.runtime_mode is not None
        and isinstance(applied_config, dict)
    )
    if (
        not findings
        and not has_current_measurement_evidence
        and not measurementless_assessable
    ):
        findings.append((1, 8, _reason(
            "assessment_unknown", "Current trust evidence is unavailable."
        )))

    findings.sort(key=lambda finding: (-finding[0], finding[1]))
    reasons = [finding[2] for finding in findings]
    severity = findings[0][0] if findings else 0
    status = {3: "unreliable", 2: "attention", 1: "unknown", 0: "reliable"}[severity]
    return TrustAssessment(
        status=status,
        primary_reason=reasons[0] if reasons else None,
        reasons=reasons[1:],
    )


def build_node_assessment(
    conn,
    influxdb,
    calibration_sessions,
    node_id: str,
    *,
    generated_at: datetime | None = None,
) -> NodeAssessmentResponse:
    generated_at = generated_at or utc_now()
    snapshot = build_node_snapshot(conn, node_id)
    evaluation = build_measurement_inventory(
        conn,
        influxdb,
        calibration_sessions,
        node_id,
        generated_at=generated_at,
    )
    inventory = _normalize_inventory_for_assessment(
        snapshot, evaluation.response
    )
    if (snapshot.registration_id != inventory.registration_id
            or snapshot.connectivity_status != evaluation.connectivity_status
            or (snapshot.config.applied_version if snapshot.config else None)
            != inventory.applied_version):
        raise TelemetryUnavailableError("Monitoring changed during assessment")
    completeness = _completeness(inventory)
    trust = _trust(
        snapshot,
        inventory,
        completeness,
        applied_config=evaluation.applied_config,
    )
    config = snapshot.config
    runtime_state = conn.execute(
        "SELECT sleep_phase FROM node_runtime_state r JOIN nodes n ON n.node_id = r.node_id "
        "WHERE r.node_id = ? AND r.generation_id = n.registration_generation",
        (node_id,),
    ).fetchone()
    schedule = derive_expected_contact_schedule(
        power_policy=snapshot.power_policy,
        runtime_mode=snapshot.runtime_mode,
        sleep_phase=(runtime_state["sleep_phase"] if runtime_state else None),
        # The current universal firmware has no periodic Deep Sleep scheduler.
        periodic_scheduler_supported=False,
    )
    return NodeAssessmentResponse(
        registration_id=inventory.registration_id,
        living=inventory.living,
        node_id=node_id,
        applied_version=inventory.applied_version,
        applied_revision_status=inventory.applied_revision_status,
        trust=trust,
        completeness=completeness,
        freshness=AssessmentFreshness(
            connectivity_status=snapshot.connectivity_status,
            last_contact_at=snapshot.last_seen_at,
            offline_since=snapshot.offline_since,
            sleep_schedule=schedule.sleep_schedule,
            sleep_phase=schedule.sleep_phase,
            expected_contact_interval_seconds=(
                schedule.expected_contact_interval_seconds
            ),
            next_expected_contact_at=schedule.next_expected_contact_at,
        ),
        preconditions=AssessmentPreconditions(
            signal=SignalPrecondition(
                rssi_dbm=snapshot.last_rssi,
                rssi_observed_at=snapshot.last_rssi_observed_at,
                signal_class=signal_class(snapshot.last_rssi),
            ),
            power=PowerPrecondition(
                power_policy=snapshot.power_policy,
                power_policy_observed_at=snapshot.power_policy_observed_at,
                runtime_mode=snapshot.runtime_mode,
                runtime_mode_observed_at=snapshot.runtime_mode_observed_at,
                battery_percent=snapshot.battery_percent,
                battery_percent_observed_at=snapshot.battery_percent_observed_at,
                usb_present=snapshot.usb_present,
                usb_present_observed_at=snapshot.usb_present_observed_at,
            ),
            config=ConfigPrecondition(
                sync_status=config.sync_status if config else "no_config",
                reject_reason=config.reject_reason if config else None,
            ),
        ),
        actions=evaluate_node_actions(conn, snapshot, evaluation.applied_config),
        generated_at=generated_at,
    )
