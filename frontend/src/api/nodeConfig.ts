import { apiJsonRequest } from "./client";
import type { NodeCommand } from "./commands";
import type { NodeConfigStateFull } from "./nodes";
import type { WiringPlan, WiringPlanRequest } from "./wiringPlan";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** One read of the current registration, immutable revisions and command. */
export type ConfigurationDetail = NodeConfigStateFull & {
  registration_id: string;
  applied_config: ConfigPayload | null;
  command: NodeCommand | null;
};

export type ConfigurationEdit = {
  registration_id: string;
  applied_version: number;
  desired_version: number | null;
} & (
  | { section: "intervals" | "camera" }
  | {
      section: "hardware";
      board_profile_id: string;
      board_identity_source: string;
      garden_id: string | null;
      system_id: string | null;
    }
);

export type SetupRequest = {
  retry_of_command_id?: string;
  power_marker: number | null;
  request_id: string;
  registration_id: string;
  applied_version: number | null;
  desired_version: number | null;
  board_profile_id: string;
  board_identity_source: "reported" | "manual";
  expected_identity: {name: string | null; garden_id: string | null; system_id: string | null};
  name: string;
  garden_id: string;
  system_id: string | null;
};

export type SetupDetail = ConfigurationDetail & {
  can_retry_setup?: boolean;
  origin: string | null;
  request_id: string | null;
  provisioning_state: string;
  name: string;
  garden_id: string | null;
  system_id: string | null;
  confirmed: boolean;
};

export function readSetup(nodeId: string, requestId?: string, signal?: AbortSignal) {
  return apiJsonRequest<SetupDetail>(`/nodes/${nodeId}/config`, {
    params: { detail: true, onboarding_request_id: requestId }, signal,
  });
}

export type ConfigPayload = {
  onboarding?: SetupRequest;
  /** Read/write preconditions only. Never part of the device payload. */
  edit?: ConfigurationEdit;
  power_policy: string;
  sbm_enabled: boolean;
  power_io: {
    battery_adc_pin: number | null;
    battery_voltage_divider: number | null;
    usb_detect_pin: number | null;
  } | null;
  battery_curve: [number, number][] | null;
  devices: Record<
    string,
    {
      pin: number | null;
      type: string;
      rom?: string | null;
      // Config-parametrised types carry params. Digital types
      // (generic_digital, float_switch) use { pull, inverted }.
      // Analog scaling params (v_min/v_max/...) are NOT set here —
      // they come from the separate analog-scaling capture flow.
      params?: Record<string, unknown> | null;
    }
  >;
  intervals: Record<string, number>;
  camera: {
    snapshot_resolution: string;
    storage_mode: string;
    snapshot_interval: number;
    stream_resolution: string;
  } | null;
  /**
   * The planner-driven path. When present the hub recomputes the WiringPlan
   * and OWNS the resulting devices and intervals, so `devices` and `intervals`
   * must be left empty — sending both is refused rather than silently
   * discarding one. Absent, this is the legacy manual path.
   */
  wiring_request?: WiringPlanRequest;
  /**
   * The `plan_fingerprint` of the plan the user reviewed. Sent so the hub can
   * refuse rather than silently store a different valid wiring when its
   * recomputation disagrees with what was on screen. Opaque to the client.
   */
  expected_plan_fingerprint?: string;
};

export type ConfigValidationResult = {
  valid: boolean;
  errors: { field: string; code: string; message: string }[];
  normalized: ConfigPayload | null;
  /** Null on the legacy manual path. Never fabricated for one. */
  wiring_plan: WiringPlan | null;
};

export type ConfigPushResult = {
  request_id?: string | null;
  registration_id?: string;
  sync_status: string;
  desired_version: number;
  sent_version: number | null;
  applied_version: number | null;
  rejected_version: number | null;
  confirmation_source: string | null;
  desired_config: ConfigPayload;
  /** The plan this revision was built from. Null for a manual config. */
  wiring_plan?: WiringPlan | null;
  origin?: string;
  created_at?: string;
  command?: {
    command_id: string;
    delivery_status: string;
    restart_expected: boolean;
  };
};

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export function getConfigurationDetail(nodeId: string, signal?: AbortSignal) {
  return apiJsonRequest<ConfigurationDetail>(
    `/nodes/${nodeId}/config`,
    { params: { detail: true }, signal },
  );
}

export function validateConfig(nodeId: string, config: ConfigPayload) {
  return apiJsonRequest<ConfigValidationResult>(
    `/nodes/${nodeId}/config/validate`,
    { method: "POST", body: config },
  );
}

export function pushConfig(nodeId: string, config: ConfigPayload) {
  return apiJsonRequest<ConfigPushResult>(
    `/nodes/${nodeId}/config`,
    { method: "POST", body: config },
  );
}

// ---------------------------------------------------------------------------
// Apply refusals
// ---------------------------------------------------------------------------

/**
 * The hub's answer when the wiring moved between review and apply.
 *
 * A 409 carrying `error: "wiring_plan_changed"` and the plan it computed
 * instead. Nothing was stored and nothing was sent — the user has to see the
 * new connections before anything is.
 */
export type WiringPlanChangedRefusal = {
  error: "wiring_plan_changed";
  message: string;
  wiring_plan: WiringPlan | null;
};

/**
 * The refusal inside a thrown API error, or null if it is not one.
 *
 * Read structurally rather than with `instanceof`: the shared client normalizes
 * error bodies, and this stays reliable across module and realm boundaries the
 * same way `plannerRefusal` does. The hub nests it under `detail`, which is the
 * same 409 shape `config_pending` already uses.
 */
export function wiringPlanChanged(error: unknown): WiringPlanChangedRefusal | null {
  if (!error || typeof error !== "object") return null;
  const normalized = error as { status?: unknown; detail?: unknown };
  if (normalized.status !== 409) return null;
  const detail = normalized.detail;
  if (!detail || typeof detail !== "object") return null;
  const candidate = detail as Record<string, unknown>;
  if (candidate.error !== "wiring_plan_changed") return null;
  return {
    error: "wiring_plan_changed",
    message: typeof candidate.message === "string" ? candidate.message : "",
    wiring_plan: (candidate.wiring_plan as WiringPlan | null) ?? null,
  };
}
