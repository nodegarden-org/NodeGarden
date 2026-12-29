import type { LivingAssessment } from "../lib/livingAssessment";
import { apiJsonRequest } from "./client";

export type GardenHealthLegacyStatus = "green" | "yellow" | "red";
export type GardenHealthAxisStatus = GardenHealthLegacyStatus | null;
export type MeasurementState = "ok" | "stale" | "failed" | "unknown";
export type ConnectivityState = "online" | "stale" | "offline" | "unknown";
export type GardenHealthReasonType =
  | "alert"
  | "garden_no_contact"
  | "system_no_contact"
  | "offline_node"
  | "measurement_failed"
  | "measurement_never_reported"
  | "measurement_stale"
  | "measurement_unknown"
  | "node_stale"
  | "node_unknown"
  | "unknown";
export type GardenHealthAlertSeverity = "critical" | "error" | "warning";

export type GardenHealthAlertCounts = {
  critical: number;
  warning_or_error: number;
};

export type GardenHealthPrimaryReason = {
  type: GardenHealthReasonType;
  message: string;
  garden_id: string | null;
  garden_name: string | null;
  system_id: string | null;
  system_name: string | null;
  node_id: string | null;
  node_name: string | null;
  measurement_id: string | null;
  state: MeasurementState | null;
  connectivity_status: ConnectivityState | null;
  severity: GardenHealthAlertSeverity | null;
};

export type GardenHealthAxis = {
  status: GardenHealthAxisStatus;
  primary_reason: GardenHealthPrimaryReason | null;
  alert_counts: GardenHealthAlertCounts;
};

export type MeasurementStateCounts = {
  ok: number;
  stale: number;
  failed: number;
  unknown: number;
};

export type ConnectivityCounts = {
  online: number;
  stale: number;
  offline: number;
  unknown: number;
};

export type GardenCompletenessAxis = {
  is_complete: boolean;
  has_assessable_measurements: boolean;
  expected_measurement_count: number;
  assessable_measurement_count: number;
  never_reported_count: number;
  unknown_node_coverage_count: number;
  measurement_state_counts: MeasurementStateCounts;
  connectivity_counts: ConnectivityCounts;
  primary_reason: GardenHealthPrimaryReason | null;
};

export type LegacyOpenAlertCounts = {
  critical: number;
  error: number;
  warning: number;
  info: number;
};

export type GardenHealthLegacyReason = {
  type: string;
  message: string;
  severity?: string;
  measurement_id?: string;
  connectivity_status?: ConnectivityState;
};

export type GardenHealthNode = {
  registration_id?: string;
  living: LivingAssessment;
  node_id: string;
  name: string | null;
  status: GardenHealthLegacyStatus;
  connectivity_status: ConnectivityState;
  open_alert_counts: LegacyOpenAlertCounts;
  reasons: GardenHealthLegacyReason[];
};

export type GardenHealthSystem = {
  living: LivingAssessment;
  system_id: string;
  name: string;
  last_contact_at: string | null;
  status: GardenHealthLegacyStatus;
  health: GardenHealthAxis;
  completeness: GardenCompletenessAxis;
  nodes: GardenHealthNode[];
};

export type GardenHealthGarden = {
  living: LivingAssessment;
  garden_id: string;
  name: string;
  display_order: number;
  created_at: string;
  last_contact_at: string | null;
  status: GardenHealthLegacyStatus;
  health: GardenHealthAxis;
  completeness: GardenCompletenessAxis;
  systems: GardenHealthSystem[];
  unassigned_nodes: GardenHealthNode[];
};

export type GardenHealthResponse = {
  attention_revision?: string | null;
  living: LivingAssessment;
  generated_at: string;
  status: GardenHealthLegacyStatus;
  health: GardenHealthAxis;
  completeness: GardenCompletenessAxis;
  gardens: GardenHealthGarden[];
};

export function getGardenHealth() {
  return apiJsonRequest<GardenHealthResponse>("/garden-health");
}
