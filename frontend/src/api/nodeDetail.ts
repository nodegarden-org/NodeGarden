import { apiJsonRequest } from "./client";
import type { ConfigPayload } from "./nodeConfig";
import type { LivingAssessment } from "../lib/livingAssessment";
import type { AlertEvent, BoardIdentitySource } from "./types";

export type AppliedRevisionStatus = "known" | "absent" | "unknown";

export type AppliedRevisionIdentity =
  | { applied_revision_status: "known"; applied_version: number }
  | { applied_revision_status: "absent" | "unknown"; applied_version: null };

export type ConnectivityStatus = "online" | "stale" | "offline" | "unknown";

/**
 * The node's published camera runtime state. Three values on purpose: usable,
 * unusable, or not part of this node — everything finer is a failure code.
 */
export type CameraRuntimeState = "not_supported" | "ready" | "failed";

/** Bounded, stable reasons a camera that was expected did not come up. */
export type CameraFailureCode =
  | "psram_required"
  | "sensor_not_detected"
  | "driver_init_failed"
  | "unsupported_profile";
export type RuntimeMode =
  | "continuous"
  | "sleep_cycle"
  | "conservation"
  | "on_demand"
  | "safe_mode";

export type ActionAvailability = {
  availability: "immediate" | "queued_until_contact" | "blocked" | "read_only";
  reason_code: string | null;
  reason_message: string | null;
};

export const NODE_ACTION_KEYS = [
  "find",
  "config_validate",
  "config_push",
  "camera_live",
  "snapshot_request",
  "ota_update",
  "enter_on_demand_mode",
  "enter_sleep_mode",
  "remove_from_hub",
  "rename_node",
  "move_node",
  "view_history",
] as const;

export type NodeActionKey = (typeof NODE_ACTION_KEYS)[number];
export type NodeActionAvailabilityMap = {
  [Key in NodeActionKey]: ActionAvailability;
};

export type PublicDiscoveredHardware = {
  schema_version: number;
  i2c: string[];
  onewire: { ds18b20: string[] };
};

export type NodeDiagnosticsSnapshot = {
  heap_free: number | null;
  heap_free_observed_at: string | null;
  heap_min: number | null;
  heap_min_observed_at: string | null;
  i2c_resets: number | null;
  i2c_resets_observed_at: string | null;
  wifi_reconnects: number | null;
  wifi_reconnects_observed_at: string | null;
  mqtt_reconnects: number | null;
  mqtt_reconnects_observed_at: string | null;
  watchdog_resets: number | null;
  watchdog_resets_observed_at: string | null;
};

export type NodeConfigSummary = {
  sync_status: "unknown" | "pending_delivery" | "pending_ack" | "in_sync" | "rejected";
  desired_version: number | null;
  sent_version: number | null;
  rejected_version: number | null;
  reject_reason: string | null;
  confirmation_source: "cmd_ack" | "traffic_observed" | null;
} & AppliedRevisionIdentity;

export type CalibrationSummary = {
  calibration_id: string;
  device_id: string;
  sensor_class: "analog_ph" | "analog_ec";
  slope: number;
  offset: number;
  calibrated_at: string;
};

export type NodeSnapshot = {
  registration_id: string;
  node_id: string;
  name: string;
  garden_id: string | null;
  garden_name: string | null;
  system_id: string | null;
  system_name: string | null;
  provisioning_state: "discovered" | "onboarding" | "provisioned";
  discovered_at: string;
  provisioned_at: string | null;

  board_profile_id: string | null;
  board_display_name: string | null;
  board_identity_source: BoardIdentitySource;
  chip_model: string | null;
  psram_size: number | null;
  flash_size: number | null;
  /**
   * Legacy discovery flag, derived from a `camera_module` field the firmware
   * never publishes. It is false for a real ESP32-CAM, so nothing may branch
   * on it — the three fields below are the camera's actual truths.
   */
  has_camera: boolean | null;
  /** Design capability: this BOARD can host the reference camera. */
  camera_capable: boolean | null;
  /** Intent: the applied config carries a camera object. */
  camera_configured: boolean | null;
  /** Runtime: a camera actually initialised, or did not. The only fact that
   *  may enable a live view or a capture. */
  camera_state: CameraRuntimeState | null;
  /** The sensor the node reports, or the one a failed camera expected. */
  camera_sensor: string | null;
  camera_failure_code: CameraFailureCode | null;
  camera_observed_at: string | null;
  has_microsd: boolean | null;
  microsd_capacity: number | null;
  hardware_observed_at: string | null;
  discovered_hardware: PublicDiscoveredHardware | null;

  connectivity_status: ConnectivityStatus;
  last_seen_at: string | null;
  offline_since: string | null;
  ip: string | null;
  ip_observed_at: string | null;
  last_rssi: number | null;
  last_rssi_observed_at: string | null;
  fw_version: string | null;
  fw_version_observed_at: string | null;
  fw_build_hash: string | null;
  fw_build_hash_observed_at: string | null;
  power_policy: "wired" | "battery" | "backup" | null;
  power_policy_observed_at: string | null;
  runtime_mode: RuntimeMode | null;
  runtime_mode_observed_at: string | null;
  usb_present: boolean | null;
  usb_present_observed_at: string | null;
  battery_voltage: number | null;
  battery_voltage_observed_at: string | null;
  battery_percent: number | null;
  battery_percent_observed_at: string | null;
  safe_mode_reason_code: string | null;
  safe_mode_reason_code_observed_at: string | null;
  safe_mode_entered_at: string | null;
  safe_mode_entered_at_observed_at: string | null;
  recommended_recovery_action_ids: string[];

  diagnostics: NodeDiagnosticsSnapshot | null;
  config: NodeConfigSummary | null;
  calibrations: CalibrationSummary[];
};

export type MeasurementInventoryCoverage = {
  status: "known" | "unknown";
  applied_revision_present: boolean | null;
  applied_config_loaded: boolean;
};

export type MeasurementLatest = {
  timestamp: string;
  /**
   * null when the node published raw evidence with no semantic reading. It is
   * never a stand-in for "unknown" — `raw` carries the evidence and the item's
   * `interpretation` says why the value is absent.
   */
  value: number | string | boolean | null;
  raw: number | string | boolean | null;
  uncalibrated: boolean;
  unscaled: boolean;
  runtime_mode: RuntimeMode | null;
};

export type MeasurementError = {
  code: string;
  message: string;
  occurred_at: string;
};

export type ActiveCalibration = {
  calibration_id: string;
  calibrated_at: string;
};

export type CalibrationWorkflow = {
  state: "calibrating" | "pending_apply";
  session_id: string | null;
  candidate_calibration_id: string | null;
};

export type DeviceActionAvailability = {
  device_id: string;
  calibration: ActionAvailability;
  /** Set/replace the analog scaling range (analog_soil, generic_analog). */
  scaling: ActionAvailability;
};

/**
 * Canonical interpretation truth, derived once by the hub. Clients must NOT
 * re-derive it from device type, calibration records or config params.
 */
export type InterpretationState =
  | "READY"
  | "CALIBRATION_REQUIRED"
  | "SCALING_REQUIRED";

export type MeasurementInventoryItem = {
  living: LivingAssessment;
  /** All OPEN episodes for this applied channel and registration, in Hub order. */
  open_episodes: AlertEvent[];
  device_id: string;
  measurement_id: string;
  display_name: string;
  unit: string | null;
  semantic_type: string | null;
  state: "ok" | "stale" | "failed" | "unknown";
  interpretation: InterpretationState;
  /** Whether alerts / health may treat `latest.value` as a real measurement. */
  semantically_assessable: boolean;
  has_reported: boolean;
  last_reported_at: string | null;
  order: number;
  latest: MeasurementLatest | null;
  /** Hub-confirmed breach when the technical latest sample is missing or conflicts. */
  threshold_evidence?: {
    value: number;
    timestamp: string;
    unit: string | null;
    receipt_time: boolean;
    current: boolean;
  } | null;
  error: MeasurementError | null;
  active_calibration: ActiveCalibration | null;
  calibration_workflow: CalibrationWorkflow | null;
};

export type MeasurementInventoryResponse = {
  registration_id: string;
  living: LivingAssessment;
  node_id: string;
  coverage: MeasurementInventoryCoverage;
  has_any_calibratable_target: boolean | null;
  device_actions: DeviceActionAvailability[];
  items: MeasurementInventoryItem[];
  generated_at: string;
} & AppliedRevisionIdentity;

export type AssessmentReason = {
  code: string;
  message: string;
  device_id: string | null;
  measurement_id: string | null;
  observed_at: string | null;
  count: number | null;
};

export type TrustAssessment = {
  status: "reliable" | "attention" | "unreliable" | "unknown";
  primary_reason: AssessmentReason | null;
  reasons: AssessmentReason[];
};

export type CompletenessAssessment = {
  status: "complete" | "incomplete" | "unknown" | "not_applicable";
  primary_reason: AssessmentReason | null;
  reasons: AssessmentReason[];
  expected_count: number;
  reporting_count: number;
  never_reported_count: number;
  stale_count: number;
  failed_count: number;
  unknown_count: number;
};

export type FreshnessAssessment = {
  connectivity_status: ConnectivityStatus;
  last_contact_at: string | null;
  offline_since: string | null;
  sleep_schedule: "expected" | "not_expected" | "unknown";
  sleep_phase: "awake" | "sleeping" | "unknown";
  expected_contact_interval_seconds: number | null;
  next_expected_contact_at: string | null;
};

export type AssessmentPreconditions = {
  signal: {
    rssi_dbm: number | null;
    rssi_observed_at: string | null;
    signal_class: "excellent" | "good" | "fair" | "poor" | "unknown";
  };
  power: {
    power_policy: "wired" | "battery" | "backup" | null;
    power_policy_observed_at: string | null;
    runtime_mode: RuntimeMode | null;
    runtime_mode_observed_at: string | null;
    battery_percent: number | null;
    battery_percent_observed_at: string | null;
    usb_present: boolean | null;
    usb_present_observed_at: string | null;
  };
  config: {
    sync_status: NodeConfigSummary["sync_status"] | "no_config";
    reject_reason: string | null;
  };
};

export type NodeAssessmentResponse = {
  registration_id: string;
  living: LivingAssessment;
  node_id: string;
  trust: TrustAssessment;
  completeness: CompletenessAssessment;
  freshness: FreshnessAssessment;
  preconditions: AssessmentPreconditions;
  actions: NodeActionAvailabilityMap;
  generated_at: string;
} & AppliedRevisionIdentity;

export type HistoryRange = { start: string; end: string };
export type HistoryGauge = { mean: number | null; min: number | null; max: number | null };
export type HistoryResponse<TPoint> = {
  node_id: string;
  range: HistoryRange;
  source: "raw" | "downsampled";
  resolution: "raw" | "1h";
  points: TPoint[];
};

export type DiagnosticsHistoryPointRaw = {
  timestamp: string;
  rssi: number | null;
  heap_free: number | null;
  heap_min: number | null;
  i2c_resets: number | null;
  wifi_reconnects: number | null;
  mqtt_reconnects: number | null;
  watchdog_resets: number | null;
};
export type DiagnosticsHistoryPointDownsampled = Omit<
  DiagnosticsHistoryPointRaw,
  "rssi" | "heap_free" | "heap_min"
> & {
  rssi: HistoryGauge | null;
  heap_free: HistoryGauge | null;
  heap_min: HistoryGauge | null;
};
export type DiagnosticsHistoryResponse = HistoryResponse<
  DiagnosticsHistoryPointRaw | DiagnosticsHistoryPointDownsampled
>;

export type BatteryHistoryPointRaw = {
  timestamp: string;
  battery_voltage: number | null;
  battery_percent: number | null;
  usb_present: boolean | null;
};
export type BatteryHistoryPointDownsampled = Omit<
  BatteryHistoryPointRaw,
  "battery_voltage" | "battery_percent"
> & {
  battery_voltage: HistoryGauge | null;
  battery_percent: HistoryGauge | null;
};
export type BatteryHistoryResponse = HistoryResponse<
  BatteryHistoryPointRaw | BatteryHistoryPointDownsampled
>;

export type NodeTechnicalEvent = {
  node_id: string;
  event_id: string;
  category: string;
  severity: string;
  code: string;
  message: string;
  occurred_at: string;
  created_at: string;
  details: Record<string, unknown> | null;
};

export type TechnicalEventCursor = {
  before_occurred_at: string;
  before_event_id: string;
};

export type NodeTechnicalEventList = {
  items: NodeTechnicalEvent[];
  has_more: boolean;
  next_cursor: TechnicalEventCursor | null;
};

export type TechnicalEventParams = {
  category?: string;
  severity?: string;
  limit?: number;
  beforeOccurredAt?: string;
  beforeEventId?: string;
};

export type ConfigRevision = {
  config_version: number;
  origin: string;
  created_at: string;
  body: ConfigPayload;
};

export type ConfigRevisionSummary = Omit<ConfigRevision, "body">;
export type ConfigRevisionList = { items: ConfigRevisionSummary[] };

export type NodeHistoryParams = {
  range?: "1h" | "6h" | "12h" | "24h" | "7d" | "30d" | "90d";
  start?: string;
  end?: string;
  resolution?: "auto" | "raw" | "1h";
};

export function getNodeMeasurementInventory(nodeId: string) {
  return apiJsonRequest<MeasurementInventoryResponse>(
    `/nodes/${nodeId}/measurement-inventory`,
  );
}

export function getNodeAssessment(nodeId: string) {
  return apiJsonRequest<NodeAssessmentResponse>(`/nodes/${nodeId}/assessment`);
}

export function getNodeConfigRevision(nodeId: string, version: number) {
  return apiJsonRequest<ConfigRevision>(
    `/nodes/${nodeId}/config/revisions/${version}`,
  );
}

export function getNodeConfigRevisions(nodeId: string) {
  return apiJsonRequest<ConfigRevisionList>(
    `/nodes/${nodeId}/config/revisions`,
  );
}

export function getNodeDiagnosticsHistory(nodeId: string, params: NodeHistoryParams) {
  return apiJsonRequest<DiagnosticsHistoryResponse>("/data/diagnostics", {
    params: { node_id: nodeId, ...params },
  });
}

export function getNodeBatteryHistory(nodeId: string, params: NodeHistoryParams) {
  return apiJsonRequest<BatteryHistoryResponse>("/data/battery", {
    params: { node_id: nodeId, ...params },
  });
}

/**
 * Technical node events with cursor pagination. Alert events live in the alert
 * surface and are never mixed in here.
 */
export function getNodeTechnicalEvents(nodeId: string, params?: TechnicalEventParams) {
  return apiJsonRequest<NodeTechnicalEventList>(`/nodes/${nodeId}/events`, {
    params: {
      category: params?.category,
      severity: params?.severity,
      limit: params?.limit,
      before_occurred_at: params?.beforeOccurredAt,
      before_event_id: params?.beforeEventId,
    },
  });
}
