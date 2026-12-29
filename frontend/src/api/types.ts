/**
 * NodeGarden API Response Types
 *
 * These types match the backend wire format exactly (snake_case).
 * See api_endpoints.md for the full contract.
 *
 * Organized by API group. Add types as new features are built.
 */

import type { NodeSnapshot } from "./nodeDetail";
import type { CalibrationSummary } from "./nodeDetail";

// ---------------------------------------------------------------------------
// Global
// ---------------------------------------------------------------------------

/** All list endpoints use this envelope. */
export type ListResponse<T> = {
  items: T[];
};

/** Cursor-paginated list endpoints add these fields. */
export type PaginatedResponse<T, C = Record<string, string>> = {
  items: T[];
  has_more: boolean;
  next_cursor: C | null;
};

/** Command accepted response (POST commands). */
export type CommandAcceptedResponse = {
  node_id: string;
  command_id: string;
  cmd_type: "find";
  delivery_status: "pending" | "sent" | "completed" | "failed" | "expired" | "superseded";
  ack_status: "applied" | "rejected" | "started" | "already_current" | null;
  created_at: string;
};

// ---------------------------------------------------------------------------
// Gardens & Systems
// ---------------------------------------------------------------------------

export type System = {
  image_id?: string | null;
  system_id: string;
  name: string;
  created_at: string;
  updated_at: string;
};

export type GardenListItem = {
  image_id?: string | null;
  garden_id: string;
  name: string;
  description: string | null;
  display_order: number;
  created_at: string;
  updated_at: string;
  systems: System[];
  node_count: number;
  unassigned_node_count: number;
};

export type GardenNodeSummary = {
  node_id: string;
  name: string | null;
  system_id: string | null;
  system_name: string | null;
  provisioning_state: string;
  connectivity_status: string;
};

export type GardenDetail = GardenListItem & {
  nodes: GardenNodeSummary[];
};

// ---------------------------------------------------------------------------
// Nodes
// ---------------------------------------------------------------------------

export type NodeListItem = {
  registration_id?: string | null;
  node_id: string;
  name: string | null;
  garden_id: string | null;
  garden_name: string | null;
  system_id: string | null;
  system_name: string | null;
  board_profile_id: string | null;
  board_display_name: string | null;
  provisioning_state: string;
  connectivity_status: string;
  last_seen_at: string | null;
  fw_version: string | null;
  power_policy: string | null;
  runtime_mode: string | null;
  /** Legacy discovery flag. False on a genuine ESP32-CAM — never capability truth. */
  has_camera: boolean;
  /** Board-profile capability: may this board host a camera at all. */
  camera_capable: boolean | null;
  has_microsd: boolean;
  config_sync_status: string | null;
};

/**
 * How `board_profile_id` was established. "reported" = the node published it
 * from its own NVS, "manual" = a human picked it, "unknown" = neither, so the
 * board must be asked for rather than displayed. A legacy row can be "unknown"
 * while still carrying a stale `board_profile_id`; do not trust it.
 */
export type BoardIdentitySource = "reported" | "manual" | "unknown";

export type DiscoveredNodeItem = {
  registration_id: string;
  fw_version: string | null;
  node_id: string;
  board_profile_id: string | null;
  board_display_name: string | null;
  board_identity_source: BoardIdentitySource;
  provisioning_state: string;
  chip_model: string | null;
  has_camera: boolean;
  ip: string | null;
  discovered_at: string;
  discovered_hardware_json: Record<string, unknown> | null;
};

export type DiscoveredHardware = {
  i2c: string[];
  onewire: Record<string, string[]>;
  analog: string[];
};

/** @deprecated Pass-C surfaces still use this historic name. */
export type NodeDetail = NodeSnapshot;
/** @deprecated Use CalibrationSummary from api/nodeDetail. */
export type NodeCalibration = CalibrationSummary;

// ---------------------------------------------------------------------------
// Sensor Data
// ---------------------------------------------------------------------------

export type LatestReading = {
  node_id: string;
  measurement_id: string;
  unit: string;
  value: number;
  raw: number | null;
  uncalibrated: boolean;
  time: string;
};

export type SensorPointRaw = {
  time: string;
  value: number | null;
  raw: number | null;
  uncalibrated: boolean;
  unscaled?: boolean | null;
  runtime_mode: string | null;
};

export type SensorPointDownsampled = {
  time: string;
  mean_value: number | null;
  min_value: number | null;
  max_value: number | null;
  sample_count: number | null;
  from_raw?: boolean;
  mean_raw: number | null;
};

export type SensorSeries = {
  node_id: string;
  measurement_id: string;
  registration_id: string;
  applied_version: number | null;
  unit: string | null;
  points: SensorPointRaw[] | SensorPointDownsampled[];
};

export type SensorHistoryResponse = {
  source: "raw" | "downsampled";
  resolution: string;
  series: SensorSeries[];
};

// ---------------------------------------------------------------------------
// Alerts
// ---------------------------------------------------------------------------

export type AlertScopeType = "global" | "garden" | "system" | "node";
export type AlertOperator = "lt" | "lte" | "gt" | "gte" | "eq" | "neq" | "outside_range" | "inside_range";
export type AlertSeverity = "info" | "warning" | "error" | "critical";
export type AlertClosureReason =
  | "measurement_recovered"
  | "manual"
  | "rule_disabled"
  | "rule_changed"
  | "rule_deleted"
  | "node_removed"
  | "node_moved"
  | "node_generation_changed"
  | "topology_changed"
  | "legacy_duplicate";

export type AlertThresholdContext = {
  operator?: AlertOperator;
  threshold_value?: number | null;
  threshold_min?: number | null;
  threshold_max?: number | null;
};

export type AlertRule = {
  alert_rule_id: string;
  name: string;
  measurement_id: string;
  operator: AlertOperator;
  threshold_value: number | null;
  threshold_min: number | null;
  threshold_max: number | null;
  severity: AlertSeverity;
  scope_type: AlertScopeType;
  scope_id: string | null;
  scope_name: string | null;
  enabled: boolean;
  notify: boolean;
  cooldown_seconds: number | null;
  created_at: string;
  updated_at: string;
};

export type RuleImpactPreviewRequest = {
  scope_type: AlertScopeType;
  scope_id: string | null;
  measurement_id: string;
};

export type RuleImpactPreviewResponse = {
  total_provisioned_nodes: number;
  matched_node_count: number;
  unknown_config_node_count: number;
};

export type AlertEvent = {
  alert_event_id: string;
  alert_rule_id: string | null;
  /** Live Rule name with the Episode snapshot as the deletion-safe fallback. */
  rule_name: string | null;
  node_id: string;
  node_name: string | null;
  measurement_id: string | null;
  alert_type: string;
  severity: AlertSeverity;
  title: string;
  trigger_value: number;
  threshold_context: AlertThresholdContext | null;
  lifecycle_status: "open" | "resolved";
  resolution_source: "auto" | "user" | null;
  closure_reason: AlertClosureReason | null;
  triggered_at: string;
  last_triggered_at: string;
  resolved_at: string | null;
  created_at: string;
};

export type AlertEventCursor = {
  before_triggered_at: string;
  before_alert_event_id: string;
};
