import { apiJsonRequest } from "./client";
import type { BoardIdentitySource } from "./types";

export type FleetSection = "setup" | "operational";
export type FleetPlacementScope = "system" | "garden_wide" | "unplaced";
export type FleetPowerPolicy = "wired" | "battery" | "backup";
export type FleetConnectivityStatus = "online" | "stale" | "offline" | "unknown";
export type FleetSleepSchedule = "expected" | "not_expected" | "unknown";
export type FleetSleepPhase = "awake" | "sleeping" | "unknown";
export type FleetSetupStage =
  | "discovered"
  | "awaiting_configuration"
  | "config_sending"
  | "config_awaiting_confirmation"
  | "config_rejected"
  | "awaiting_placement";
export type FleetSetupSeverity = "info" | "warning";
export type FleetReasonSeverity = "info" | "warning" | "error";
export type FleetEvidenceTab = "readings" | "config" | "node-info";
export type FleetReasonCode =
  | "safe_mode"
  | "no_contact"
  | "all_measurements_failed"
  | "config_rejected"
  | "contact_stale"
  | "applied_coverage_unknown"
  | "expected_measurements_unavailable"
  | "assessment_unavailable"
  | "connectivity_unknown"
  | "awaiting_first_readings"
  | "firmware_unknown"
  | "firmware_outdated";

export type FleetIdentity = {
  display_name: string | null;
  fallback_label: string;
  hardware_label: string | null;
  // Older Hubs may omit these. A legacy hardware_label cannot prove identity.
  board_profile_id?: string | null;
  board_identity_source?: BoardIdentitySource;
};

export type FleetPlacement = {
  scope: FleetPlacementScope;
  garden_id: string | null;
  garden_name: string | null;
  system_id: string | null;
  system_name: string | null;
};

export type FleetTechnicalContext = {
  power_policy: FleetPowerPolicy | null;
  fw_version?: string | null;
  battery_percent: number | null;
  last_contact_at: string | null;
  connectivity_status: FleetConnectivityStatus | null;
  expected_contact: {
    sleep_schedule: FleetSleepSchedule;
    sleep_phase: FleetSleepPhase;
  };
};

export type FleetSetup = {
  stage: FleetSetupStage;
  severity: FleetSetupSeverity;
  title: string;
  detail: string;
};

export type FleetReason = {
  code: FleetReasonCode;
  severity: FleetReasonSeverity;
  title: string;
  detail: string;
  count: number | null;
  evidence_tab: FleetEvidenceTab | null;
};

export type FleetOperator = {
  needs_attention: boolean;
  primary_reason: FleetReason | null;
  secondary_reasons: FleetReason[];
};

type FleetItemBase = {
  node_id: string;
  identity: FleetIdentity;
  placement: FleetPlacement;
  technical_context: FleetTechnicalContext;
};

export type FleetSetupItem = FleetItemBase & {
  section: "setup";
  setup: FleetSetup;
  operator: null;
};

export type FleetOperationalItem = FleetItemBase & {
  section: "operational";
  setup: null;
  operator: FleetOperator;
};

export type FleetItem = FleetSetupItem | FleetOperationalItem;

export type FleetResponse = {
  generated_at: string;
  evidence: {
    measurements: "available" | "unavailable";
    firmware_artifact: "present" | "absent";
  };
  counts: {
    setup: number;
    operational: number;
    needs_attention: number;
  };
  items: FleetItem[];
};

export type FleetFilters = {
  attention?: boolean;
};

export function getFleet(filters?: FleetFilters, signal?: AbortSignal) {
  return apiJsonRequest<FleetResponse>("/fleet", {
    signal,
    params: {
      attention: filters?.attention ? true : undefined,
    },
  });
}
