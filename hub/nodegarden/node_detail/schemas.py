"""Frozen Alpha response models for Node Detail truth resources."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..assessment import LivingAssessment


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PublicOneWireHardware(FrozenModel):
    ds18b20: list[str]


class PublicDiscoveredHardware(FrozenModel):
    schema_version: int
    i2c: list[str]
    onewire: PublicOneWireHardware


class DiagnosticsSnapshot(FrozenModel):
    heap_free: int | None
    heap_free_observed_at: datetime | None
    heap_min: int | None
    heap_min_observed_at: datetime | None
    i2c_resets: int | None
    i2c_resets_observed_at: datetime | None
    wifi_reconnects: int | None
    wifi_reconnects_observed_at: datetime | None
    mqtt_reconnects: int | None
    mqtt_reconnects_observed_at: datetime | None
    watchdog_resets: int | None
    watchdog_resets_observed_at: datetime | None


class NodeConfigSummary(FrozenModel):
    sync_status: Literal[
        "unknown", "pending_delivery", "pending_ack", "in_sync", "rejected"
    ]
    desired_version: int | None
    sent_version: int | None
    applied_version: int | None
    applied_revision_status: Literal["known", "absent", "unknown"]
    rejected_version: int | None
    reject_reason: str | None
    confirmation_source: Literal["cmd_ack", "traffic_observed"] | None


class CalibrationSummary(FrozenModel):
    calibration_id: str
    device_id: str
    sensor_class: Literal["analog_ph", "analog_ec"]
    slope: float
    offset: float
    calibrated_at: datetime


class NodeSnapshot(FrozenModel):
    node_id: str
    registration_id: str
    name: str
    garden_id: str | None
    garden_name: str | None
    system_id: str | None
    system_name: str | None
    provisioning_state: Literal["discovered", "onboarding", "provisioned"]
    discovered_at: datetime
    provisioned_at: datetime | None

    board_profile_id: str | None
    board_display_name: str | None
    # How board_profile_id was established. 'unknown' means it is not
    # authoritative — a legacy row may still carry a value.
    board_identity_source: Literal["reported", "manual", "unknown"]
    chip_model: str | None
    psram_size: int | None
    flash_size: int | None
    has_camera: bool | None
    camera_capable: bool | None
    camera_configured: bool | None
    camera_state: Literal["not_supported", "ready", "failed"] | None
    camera_sensor: str | None
    camera_failure_code: str | None
    camera_observed_at: datetime | None
    runtime_status_observed_at: datetime | None
    has_microsd: bool | None
    microsd_capacity: int | None
    hardware_observed_at: datetime | None
    discovered_hardware: PublicDiscoveredHardware | None

    connectivity_status: Literal["online", "stale", "offline", "unknown"]
    last_seen_at: datetime | None
    offline_since: datetime | None
    ip: str | None
    ip_observed_at: datetime | None
    last_rssi: int | None
    last_rssi_observed_at: datetime | None
    fw_version: str | None
    fw_version_observed_at: datetime | None
    fw_build_hash: str | None
    fw_build_hash_observed_at: datetime | None
    power_policy: Literal["wired", "battery", "backup"] | None
    power_policy_observed_at: datetime | None
    runtime_mode: Literal[
        "continuous", "sleep_cycle", "conservation", "on_demand", "safe_mode"
    ] | None
    runtime_mode_observed_at: datetime | None
    usb_present: bool | None
    usb_present_observed_at: datetime | None
    battery_voltage: float | None
    battery_voltage_observed_at: datetime | None
    battery_percent: float | None
    battery_percent_observed_at: datetime | None
    safe_mode_reason_code: str | None
    safe_mode_reason_code_observed_at: datetime | None
    safe_mode_entered_at: datetime | None
    safe_mode_entered_at_observed_at: datetime | None
    recommended_recovery_action_ids: list[str]

    diagnostics: DiagnosticsSnapshot | None
    config: NodeConfigSummary | None
    calibrations: list[CalibrationSummary]


class ActionAvailability(FrozenModel):
    availability: Literal["immediate", "queued_until_contact", "blocked", "read_only"]
    reason_code: str | None
    reason_message: str | None


class InventoryCoverage(FrozenModel):
    status: Literal["known", "unknown"]
    applied_revision_present: bool | None
    applied_config_loaded: bool


class DeviceActions(FrozenModel):
    device_id: str
    calibration: ActionAvailability
    # Set/replace the analog scaling range (analog_soil, generic_analog).
    scaling: ActionAvailability


Scalar = int | float | str | bool


class LatestMeasurement(FrozenModel):
    timestamp: datetime
    # None when the node published raw evidence with no semantic reading. It is
    # never a stand-in for "we don't know" — `raw` carries the real evidence and
    # the item's `interpretation` says why the value is absent.
    value: Scalar | None
    raw: Scalar | None
    uncalibrated: bool
    unscaled: bool
    runtime_mode: Literal[
        "continuous", "sleep_cycle", "conservation", "on_demand", "safe_mode"
    ] | None


class MeasurementError(FrozenModel):
    code: str
    message: str
    occurred_at: datetime


class ActiveCalibration(FrozenModel):
    calibration_id: str
    calibrated_at: datetime


class CalibrationWorkflow(FrozenModel):
    state: Literal["calibrating", "pending_apply"]
    session_id: str | None
    candidate_calibration_id: str | None


class ThresholdEvidence(FrozenModel):
    value: float
    unit: str | None
    timestamp: datetime
    receipt_time: bool
    current: bool


class MeasurementInventoryItem(FrozenModel):
    threshold_evidence: ThresholdEvidence | None = None
    living: LivingAssessment
    open_episodes: list[dict]
    device_id: str
    measurement_id: str
    display_name: str
    unit: str | None
    semantic_type: str | None
    state: Literal["ok", "stale", "failed", "unknown"]
    # Canonical interpretation truth, derived once by the Hub. Clients must not
    # re-derive it from device type / calibration records / params.
    interpretation: Literal[
        "READY", "CALIBRATION_REQUIRED", "SCALING_REQUIRED"
    ]
    # Whether alerts / health may treat `latest.value` as a real measurement.
    semantically_assessable: bool
    has_reported: bool
    last_reported_at: datetime | None
    order: int = Field(ge=0)
    latest: LatestMeasurement | None
    error: MeasurementError | None
    active_calibration: ActiveCalibration | None
    calibration_workflow: CalibrationWorkflow | None


class MeasurementInventoryResponse(FrozenModel):
    node_id: str
    registration_id: str
    living: LivingAssessment
    applied_version: int | None
    applied_revision_status: Literal["known", "absent", "unknown"]
    coverage: InventoryCoverage
    has_any_calibratable_target: bool | None
    device_actions: list[DeviceActions]
    items: list[MeasurementInventoryItem]
    generated_at: datetime


class AssessmentReason(FrozenModel):
    code: str
    message: str
    device_id: str | None
    measurement_id: str | None
    observed_at: datetime | None
    count: int | None


class TrustAssessment(FrozenModel):
    status: Literal["reliable", "attention", "unreliable", "unknown"]
    primary_reason: AssessmentReason | None
    reasons: list[AssessmentReason]


class CompletenessAssessment(FrozenModel):
    status: Literal["complete", "incomplete", "unknown", "not_applicable"]
    primary_reason: AssessmentReason | None
    reasons: list[AssessmentReason]
    expected_count: int
    reporting_count: int
    never_reported_count: int
    stale_count: int
    failed_count: int
    unknown_count: int


class AssessmentFreshness(FrozenModel):
    connectivity_status: Literal["online", "stale", "offline", "unknown"]
    last_contact_at: datetime | None
    offline_since: datetime | None
    sleep_schedule: Literal["expected", "not_expected", "unknown"]
    sleep_phase: Literal["awake", "sleeping", "unknown"]
    expected_contact_interval_seconds: int | None
    next_expected_contact_at: datetime | None


class SignalPrecondition(FrozenModel):
    rssi_dbm: int | None
    rssi_observed_at: datetime | None
    signal_class: Literal["excellent", "good", "fair", "poor", "unknown"]


class PowerPrecondition(FrozenModel):
    power_policy: Literal["wired", "battery", "backup"] | None
    power_policy_observed_at: datetime | None
    runtime_mode: Literal[
        "continuous", "sleep_cycle", "conservation", "on_demand", "safe_mode"
    ] | None
    runtime_mode_observed_at: datetime | None
    battery_percent: float | None
    battery_percent_observed_at: datetime | None
    usb_present: bool | None
    usb_present_observed_at: datetime | None


class ConfigPrecondition(FrozenModel):
    sync_status: Literal[
        "unknown", "pending_delivery", "pending_ack", "in_sync", "rejected", "no_config"
    ]
    reject_reason: str | None


class AssessmentPreconditions(FrozenModel):
    signal: SignalPrecondition
    power: PowerPrecondition
    config: ConfigPrecondition


class NodeActions(FrozenModel):
    find: ActionAvailability
    config_validate: ActionAvailability
    config_push: ActionAvailability
    camera_live: ActionAvailability
    snapshot_request: ActionAvailability
    ota_update: ActionAvailability
    enter_on_demand_mode: ActionAvailability
    enter_sleep_mode: ActionAvailability
    remove_from_hub: ActionAvailability
    rename_node: ActionAvailability
    move_node: ActionAvailability
    view_history: ActionAvailability


class NodeAssessmentResponse(FrozenModel):
    node_id: str
    registration_id: str
    living: LivingAssessment
    applied_version: int | None
    applied_revision_status: Literal["known", "absent", "unknown"]
    trust: TrustAssessment
    completeness: CompletenessAssessment
    freshness: AssessmentFreshness
    preconditions: AssessmentPreconditions
    actions: NodeActions
    generated_at: datetime
