/**
 * WiringPlan — the hub's resolved answer to "how does this node wire up?".
 *
 * The frontend does NOT plan. It does not choose GPIOs, allocate buses, order
 * preferred pins, or infer conflicts; a second copy of that logic would be a
 * second authority, and the one that drifts would be the one drawing pictures.
 * What it may do is render this document and hand the same planner request
 * back on apply.
 *
 * Every type here mirrors the API record exactly. Nothing may be invented:
 * `hub/tests/test_wiring_plan_api.py` and `scripts/test-wiring-plan.mjs`
 * assert the payload matches, and a field that exists only here would be the
 * frontend describing hardware the hub never resolved.
 *
 * See docs/WIRING_PLANNER.md.
 */

import { apiJsonRequest } from "./client";
import type { MatchMethod, ProvidedMeasurement, TerminalRole } from "./sensorRecipes";

// ---------------------------------------------------------------------------
// Resolved terminal targets
// ---------------------------------------------------------------------------

/**
 * What a sensor pad is physically connected to.
 *
 * Power and ground are both `shared_net` rather than having separate kinds:
 * they behave identically — many terminals, one board rail, a branch when the
 * header runs out — and two shapes would mean handling one topology twice.
 */
export type TerminalTargetKind =
  | "gpio"
  | "shared_bus_line"
  | "shared_net"
  | "not_connected"
  | "module_local";

/** An exclusive GPIO. `board_label` is the silkscreen, and it matters: on the
 * 38-pin DevKit the pad printed "D2" is GPIO9. */
export type GpioTarget = {
  kind: "gpio";
  gpio: number;
  board_label: string;
  role: string;
};

export type SharedBusLineTarget = {
  kind: "shared_bus_line";
  bus_id: string;
  line: "sda" | "scl";
  gpio: number;
  board_label: string;
};

export type SharedNetTarget = {
  kind: "shared_net";
  net_id: string;
  net_kind: "power" | "ground";
  board_rail: string;
  board_labels: string[];
};

/** A visible pad Standard Mode deliberately leaves alone. Present rather than
 * omitted: the user can see it, and a guide that skips it looks incomplete. */
export type NotConnectedTarget = { kind: "not_connected"; reason: string };

/** A pad that connects to something on the module, not the node — the pH
 * board's BNC socket. Not the same as unconnected. */
export type ModuleLocalTarget = { kind: "module_local"; reason: string };

export type TerminalTarget =
  | GpioTarget
  | SharedBusLineTarget
  | SharedNetTarget
  | NotConnectedTarget
  | ModuleLocalTarget;

export type ResolvedTerminal = {
  /** The label as PRINTED on the module. */
  terminal: string;
  alt_labels: string[];
  role: TerminalRole;
  binding: string;
  required: boolean;
  note: string | null;
  target: TerminalTarget;
};

// ---------------------------------------------------------------------------
// External parts
// ---------------------------------------------------------------------------

export type PartEndpoint =
  | {
      kind: "sensor_terminal";
      instance_key: string;
      device_id: string;
      terminal: string;
      target: TerminalTarget;
    }
  | {
      kind: "shared_net";
      net_id: string;
      net_kind: "power" | "ground";
      board_rail: string;
      board_labels: string[];
    };

/** A component on neither the module nor the board, with both ends already
 * resolved — the DS18B20's 4.7 kΩ pull-up is the case this exists for. */
export type ResolvedExternalPart = {
  part_id: string;
  description: string;
  required: boolean;
  /** Why it is needed, in words. The endpoints say where it goes. */
  placement_note: string;
  endpoints: PartEndpoint[];
};

// ---------------------------------------------------------------------------
// Shared resources
// ---------------------------------------------------------------------------

export type BusLine = { gpio: number; board_label: string };

/**
 * How a device's I2C address is established. NodeGarden has one mode: the
 * driver probes its candidates and verifies the chip id. There is no address
 * field in the device config, and the plan does not invent one.
 */
export type AddressMode = "runtime_probed";

export type BusMember = {
  instance_key: string;
  device_id: string;
  /** The address the module answers at with its address-select terminal left
   * alone — which is what Standard Mode always does. Not a chosen address. */
  standard_address: string;
  candidate_addresses: string[];
  address_mode: AddressMode;
};

export type SharedBus = {
  bus_id: string;
  kind: "i2c";
  lines: { sda: BusLine; scl: BusLine };
  members: BusMember[];
};

export type NetMember = {
  instance_key: string;
  device_id: string;
  terminal: string;
};

/**
 * A shared electrical net, with its topology stated honestly.
 *
 * `distribution_required` means the members outnumber the header pins carrying
 * the rail — a branch is needed. It is a fact, not a product recommendation:
 * breadboard rail, terminal block or splitter is the guide's call.
 */
export type SharedNet = {
  net_id: string;
  kind: "power" | "ground";
  board_rail: string;
  board_labels: string[];
  board_pin_count: number;
  members: NetMember[];
  fanout: number;
  distribution_required: boolean;
};

// ---------------------------------------------------------------------------
// Plan
// ---------------------------------------------------------------------------

/** Why we believe this user's hardware is this recipe. Built by the hub, never
 * accepted from a client. There is deliberately no confidence score. */
export type PlanMatchProvenance = {
  recipe_id: string;
  recipe_version: number;
  match_method: MatchMethod;
  match_evidence: Record<string, unknown>;
};

export type PlannedProvidedMeasurement = ProvidedMeasurement & {
  /** The runtime id this output publishes under — `air_1` → `humidity_1`. */
  measurement_id: string;
};

export type PlannedDevice = {
  instance_key: string;
  device_id: string;
  recipe_id: string;
  recipe_version: number;
  device_type: string;
  display_name: string;
  beginner_label: string;
  interface: string;
  match_provenance: PlanMatchProvenance;
  provides: PlannedProvidedMeasurement[];
  resolved_terminals: ResolvedTerminal[];
  external_parts: ResolvedExternalPart[];
};

/** Structured observations that are not refusals — a bus was shared, a rail
 * needs a branch. Codes rather than sentences: a UI can act on a code. */
export type PlannerFact = {
  code: string;
  context: Record<string, unknown>;
};

/** The device entry the ESP32 actually receives. No recipe, no provenance. */
export type PlannedConfigDevice = {
  type: string;
  pin: number | null;
  rom: string | null;
  params?: Record<string, unknown>;
};

export type WiringPlan = {
  /** The SHAPE of this document. */
  plan_schema_version: number;
  /** The ALGORITHM's physical allocation semantics. A bump means the same
   * request could now be given a different pin. */
  planner_version: number;
  /**
   * Identity for this plan's PHYSICAL content, computed by the hub.
   *
   * Carried back on apply so the hub can refuse when its recomputation would
   * store a different wiring than the one on screen. Opaque: the frontend
   * never computes, parses or compares it against anything but itself —
   * deciding which parts of a plan are electrical is hardware knowledge, and
   * that lives in the hub.
   *
   * Attached to every plan the API serves, and never part of the stored
   * document, so plans written before it existed still read back whole.
   */
  plan_fingerprint: string;
  planner_mode: "standard";
  node_id: string;
  board: {
    board_profile_id: string;
    board_identity_source: "reported" | "manual";
    display_name: string;
    reference_layout: string | null;
  };
  devices: PlannedDevice[];
  shared_buses: SharedBus[];
  shared_nets: SharedNet[];
  /** The hardware config, exactly as it will be sent. The frontend must not
   * rebuild or reinterpret these. */
  config_devices: Record<string, PlannedConfigDevice>;
  config_intervals: Record<string, number>;
  planner_facts: PlannerFact[];
};

// ---------------------------------------------------------------------------
// Requests
// ---------------------------------------------------------------------------

/**
 * The CLAIM about why this hardware is this recipe — not the finished record.
 *
 * `auto_detected` carries nothing: nothing a client could attach would make it
 * more true, and the hub checks its own discovery evidence instead.
 */
export type MatchProvenanceClaim = {
  match_method: MatchMethod;
  reference?: { manufacturer: string; model: string };
  visual_profile?: string;
};

/**
 * One PHYSICAL device the user has, not one measurement they want.
 *
 * `instance_key` is stable identity for one physical thing, and it is what
 * keeps two DS18B20 probes two devices. It is also the planner's tie-break
 * when two devices want the same class of pin, so it is meaningful rather
 * than arbitrary.
 */
export type PlannedDeviceRequest = {
  instance_key: string;
  recipe_id: string;
  recipe_version: number;
  match_provenance: MatchProvenanceClaim;
  /** Non-hardware runtime values only. These may never affect a pin, a bus or
   * a device type — the hub refuses any that try. */
  operational_settings?: { interval_seconds?: number };
};

export type WiringPlanRequest = {
  devices: PlannedDeviceRequest[];
  power_policy?: string;
  /** Keep the installed plan's ids and pins where still valid, so adding one
   * sensor does not rewire the others. */
  preserve_existing?: boolean;
};

// ---------------------------------------------------------------------------
// Refusals
// ---------------------------------------------------------------------------

/**
 * Why the hub will not produce a plan. Grouped by what the user would have to
 * change, which is the only grouping the eventual copy can be written against.
 */
export type PlannerErrorCode =
  // the board is not something the planner can act on
  | "board_identity_required"
  | "board_not_standard_plannable"
  // the request names hardware the catalog cannot honour
  | "unknown_recipe"
  | "recipe_version_mismatch"
  | "recipe_not_standard_supported"
  | "detected_only_not_detected"
  | "invalid_recipe_contract"
  // the evidence tying the hardware to that recipe does not hold up
  | "invalid_match_provenance"
  | "custom_hardware_requires_pro"
  // the requested devices cannot coexist
  | "recipe_compatibility_conflict"
  | "i2c_address_conflict"
  // the board cannot host what was asked of it
  | "resource_unavailable"
  | "resource_exhausted"
  // the request itself is malformed
  | "duplicate_instance_key"
  | "invalid_operational_setting"
  | "empty_plan_request"
  // a planner bug, surfaced rather than half-written
  | "config_projection_invalid";

export type PlannerError = {
  code: PlannerErrorCode;
  message: string;
  context: Record<string, unknown>;
};

export type PlannerRefusal = { errors: PlannerError[] };

/**
 * Every code the union carries, as a value.
 *
 * The type alone cannot be iterated, and a UI that maps codes to copy needs to
 * be checkable against the whole set — an unmapped refusal is a screen with
 * nothing on it. `frontend/scripts/test-onboarding-measurements.mjs` asserts
 * this list and the type stay in step.
 */
export const PLANNER_ERROR_CODES = [
  "board_identity_required",
  "board_not_standard_plannable",
  "unknown_recipe",
  "recipe_version_mismatch",
  "recipe_not_standard_supported",
  "detected_only_not_detected",
  "invalid_recipe_contract",
  "invalid_match_provenance",
  "custom_hardware_requires_pro",
  "recipe_compatibility_conflict",
  "i2c_address_conflict",
  "resource_unavailable",
  "resource_exhausted",
  "duplicate_instance_key",
  "invalid_operational_setting",
  "empty_plan_request",
  "config_projection_invalid",
] as const satisfies readonly PlannerErrorCode[];

const PLANNER_ERROR_CODE_SET: ReadonlySet<string> = new Set(PLANNER_ERROR_CODES);

/**
 * The planner refusals inside a thrown API error, or null if it is not one.
 *
 * A refusal is a 422 whose body is `{errors: [...]}`, which the shared client
 * parses into `fieldErrors` — the same slot as a field validation error, and
 * these are not that. Rather than widening the client for one caller, the
 * entries are validated structurally here: an object is a planner error only if
 * it carries a code the union actually declares.
 */
export function plannerRefusal(error: unknown): PlannerError[] | null {
  // Read the normalized error structurally. This remains reliable across
  // browser realms and test/module boundaries where `instanceof` can reject
  // an otherwise genuine ApiClientError created by another copy of the class.
  if (!error || typeof error !== "object") return null;
  const normalized = error as { status?: unknown; fieldErrors?: unknown };
  if (normalized.status !== 422) return null;
  const entries = normalized.fieldErrors;
  if (!Array.isArray(entries) || entries.length === 0) return null;
  const refusals: PlannerError[] = [];
  for (const entry of entries) {
    if (!entry || typeof entry !== "object") return null;
    const candidate = entry as Record<string, unknown>;
    if (typeof candidate.code !== "string") return null;
    if (!PLANNER_ERROR_CODE_SET.has(candidate.code)) return null;
    refusals.push({
      code: candidate.code as PlannerErrorCode,
      message: typeof candidate.message === "string" ? candidate.message : "",
      context:
        candidate.context && typeof candidate.context === "object"
          ? (candidate.context as Record<string, unknown>)
          : {},
    });
  }
  return refusals;
}

// ---------------------------------------------------------------------------
// Current plan
// ---------------------------------------------------------------------------

/**
 * Why a node has no plan to show. Distinguished because they need completely
 * different words: "set up before wiring plans existed" is not "no config".
 */
export type CurrentPlanStatus =
  | "present"
  | "legacy_config_without_wiring_plan"
  | "no_applied_config";

export type CurrentWiringPlan = {
  registration_id?: string;
  generated_at?: string;
  node_id: string;
  status: CurrentPlanStatus;
  config_version: number | null;
  wiring_plan: WiringPlan | null;
};

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

/** Compute a plan. A preview: it creates no revision and sends nothing. */
export function previewWiringPlan(nodeId: string, request: WiringPlanRequest) {
  return apiJsonRequest<WiringPlan>(`/nodes/${nodeId}/wiring-plan`, {
    method: "POST",
    body: request,
  });
}

/** The plan for the node's applied config revision, or a truthful absence. */
export function getCurrentWiringPlan(nodeId: string, signal?: AbortSignal) {
  return apiJsonRequest<CurrentWiringPlan>(`/nodes/${nodeId}/wiring-plan/current`, {
    params: { detail: true }, signal,
  });
}

// ---------------------------------------------------------------------------
// Derived helpers — reading the plan, never rebuilding it
// ---------------------------------------------------------------------------

export function isGpioTarget(target: TerminalTarget): target is GpioTarget {
  return target.kind === "gpio";
}

export function isBusLineTarget(
  target: TerminalTarget,
): target is SharedBusLineTarget {
  return target.kind === "shared_bus_line";
}

/**
 * The terminals a user has to physically connect, in catalog order.
 *
 * Unconnected and module-local pads stay in `resolved_terminals` on purpose —
 * a guide still has to account for them — but they are not wiring steps.
 */
export function wiringSteps(device: PlannedDevice): ResolvedTerminal[] {
  return device.resolved_terminals.filter(
    (entry) =>
      entry.target.kind !== "not_connected" &&
      entry.target.kind !== "module_local",
  );
}

/** Nets that cannot be served by header pins alone and need a branch. */
export function netsNeedingDistribution(plan: WiringPlan): SharedNet[] {
  return plan.shared_nets.filter((net) => net.distribution_required);
}
