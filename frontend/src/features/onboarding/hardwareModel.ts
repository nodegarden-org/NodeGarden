/**
 * The measurement-first onboarding state, and the planner request built from it.
 *
 * One explicit domain model rather than booleans scattered across steps: the
 * Measurement step, the Hardware step, the plan preview and Review all read the
 * same object, so they cannot disagree about what the user asked for.
 *
 * What lives here:
 *
 *   selectedMeasurements   what the user asked to monitor
 *   hardwareChoices        the answers to hardware questions that were asked
 *   declinedMeasurements   "mine looks different" — an honest dead end, never
 *                          a Standard match
 *   instanceCounts         how many physical copies of one recipe
 *   instanceIntervals      one interval per PHYSICAL device
 *
 * What deliberately does NOT live here: pins, buses, device ids, device types
 * and config defaults. Those are the hub's answer, not the user's question, and
 * a copy of them in wizard state would be a second wiring authority.
 */

import type { MeasurementOption } from "../../api/sensorRecipes";
import type { PublicDiscoveredHardware } from "../../api/nodeDetail";
import type {
  MatchProvenanceClaim,
  PlannedDeviceRequest,
  WiringPlanRequest,
} from "../../api/wiringPlan";
import type { SensorRecipe } from "../../api/sensorRecipes";
import type { ResolvedDevice } from "./hardwareResolution";
import { detectedDeviceTypes, isOptionDetected } from "./hardwareResolution";

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

export type OnboardingHardwareState = {
  /** What the user asked to monitor, in the order they chose it. */
  selectedMeasurements: string[];
  /**
   * The node whose discovery seeded the selection, or null before seeding.
   *
   * This is the whole user-choice-wins boundary. Seeding is asked for on every
   * render and every discovery refetch; once this matches the node, the answer
   * is always "no", so a later poll can never re-tick a box the user cleared.
   */
  measurementsSeededFor: string | null;
  /** measurement -> recipe_id, for the questions that were actually asked. */
  hardwareChoices: Record<string, string>;
  /** Measurements the user said our supported hardware does not match. */
  declinedMeasurements: string[];
  /** recipe_id -> physical copies. Absent means one; two probes are two. */
  instanceCounts: Record<string, number>;
  /** instance_key -> seconds. Absent means the shared interval. */
  instanceIntervals: Record<string, number>;
  /**
   * The user explicitly chose to set this node up with no sensors.
   *
   * An EXPLICIT decision, never an inference. "No measurements selected" is the
   * state every wizard starts in, so treating it as a choice would let any
   * half-filled form apply — which is precisely the class of bug the progress
   * model exists to prevent. Only the camera-only branch sets this, and only
   * when the board itself refused guided sensor planning.
   */
  sensorFreeChoice: boolean;
};

export const INITIAL_HARDWARE_STATE: OnboardingHardwareState = {
  selectedMeasurements: [],
  measurementsSeededFor: null,
  hardwareChoices: {},
  declinedMeasurements: [],
  instanceCounts: {},
  instanceIntervals: {},
  sensorFreeChoice: false,
};

// ---------------------------------------------------------------------------
// Selection
// ---------------------------------------------------------------------------

/** A copy without one key. */
function without<T>(record: Record<string, T>, key: string): Record<string, T> {
  const next = { ...record };
  delete next[key];
  return next;
}

/**
 * Turn one measurement on or off.
 *
 * Deselecting also drops the hardware answer and the "looks different" mark for
 * it: keeping them would mean a question the user can no longer see still
 * deciding what gets planned.
 */
export function toggleMeasurement(
  state: OnboardingHardwareState,
  measurement: string,
): OnboardingHardwareState {
  const selected = state.selectedMeasurements.includes(measurement);
  if (!selected) {
    return {
      ...state,
      selectedMeasurements: [...state.selectedMeasurements, measurement],
    };
  }
  return {
    ...state,
    selectedMeasurements: state.selectedMeasurements.filter(
      (entry) => entry !== measurement,
    ),
    hardwareChoices: without(state.hardwareChoices, measurement),
    declinedMeasurements: state.declinedMeasurements.filter(
      (entry) => entry !== measurement,
    ),
  };
}

/** Answer a hardware question. Answering clears any earlier "looks different". */
export function chooseHardware(
  state: OnboardingHardwareState,
  measurement: string,
  recipeId: string,
): OnboardingHardwareState {
  return {
    ...state,
    hardwareChoices: { ...state.hardwareChoices, [measurement]: recipeId },
    declinedMeasurements: state.declinedMeasurements.filter(
      (entry) => entry !== measurement,
    ),
  };
}

/**
 * "Mine looks different."
 *
 * This is NOT a weaker match. It withdraws the measurement from Standard
 * planning entirely: nothing is sent for it, and no `custom` provenance is
 * fabricated to keep the flow moving. Applying a recipe's wiring, supply and
 * required parts to hardware nobody has matched is exactly the thing the
 * provenance contract exists to prevent.
 */
export function declineHardware(
  state: OnboardingHardwareState,
  measurement: string,
): OnboardingHardwareState {
  return {
    ...state,
    hardwareChoices: without(state.hardwareChoices, measurement),
    declinedMeasurements: state.declinedMeasurements.includes(measurement)
      ? state.declinedMeasurements
      : [...state.declinedMeasurements, measurement],
  };
}

/** Take back "mine looks different" and let resolution run again. */
export function reconsiderHardware(
  state: OnboardingHardwareState,
  measurement: string,
): OnboardingHardwareState {
  return {
    ...state,
    declinedMeasurements: state.declinedMeasurements.filter(
      (entry) => entry !== measurement,
    ),
  };
}

// ---------------------------------------------------------------------------
// Discovery seeding
// ---------------------------------------------------------------------------

/**
 * The measurements this node's discovery suggests, or null when there is
 * nothing to seed.
 *
 * Seeded ONCE per node. A BME280 seeds air temperature, humidity AND pressure
 * because one chip delivers all three — seeding only the one the old checklist
 * happened to show would hide two measurements the user already owns. A BMP280
 * seeds temperature and pressure and never humidity, because it cannot measure
 * humidity.
 *
 * Absence seeds nothing and means nothing: seven of the ten recipes can never
 * be detected, so an empty result is "no evidence", not "no sensor".
 */
export function measurementSeed({
  seededFor,
  nodeId,
  catalog,
  discovered,
}: {
  seededFor: string | null;
  nodeId: string;
  catalog: MeasurementOption[] | null;
  discovered: PublicDiscoveredHardware | null | undefined;
}): Pick<
  OnboardingHardwareState,
  "selectedMeasurements" | "measurementsSeededFor"
> | null {
  if (seededFor === nodeId) return null;
  if (!catalog) return null;
  // `undefined` means the node query has not supplied its discovery field yet.
  // Marking the node seeded at that point races the catalog query against the
  // node query: if the catalog wins, real BME evidence arriving a moment later
  // is ignored forever. A loaded `null` is different — it is the node's honest
  // "no retained report" value and seeds an empty suggestion once.
  if (discovered === undefined) return null;
  const detected = detectedDeviceTypes(discovered);
  const selectedMeasurements = catalog
    .filter((entry) =>
      entry.recipes.some((option) => isOptionDetected(option, detected)),
    )
    .map((entry) => entry.measurement);
  return { selectedMeasurements, measurementsSeededFor: nodeId };
}

// ---------------------------------------------------------------------------
// Physical instances
// ---------------------------------------------------------------------------

export type PhysicalInstance = {
  /** Stable internal identity for ONE physical thing. Never shown or edited. */
  instance_key: string;
  recipe_id: string;
  recipe_version: number;
  device: ResolvedDevice;
};

/**
 * The instance keys for one recipe.
 *
 * Derived, not stored: `recipe_id` plus a per-recipe ordinal is already stable
 * across rerenders, Back/Forward and catalog refetches, and it cannot be
 * disturbed by display sorting or by adding an unrelated sensor — a stored key
 * would only be one more thing to keep in sync. Two probes of one recipe get
 * `#1` and `#2` and stay two devices.
 *
 * The planner uses the key as its tie-break when two devices want the same
 * class of pin. That is the hub's business: nothing here shapes a key to reach
 * for a particular GPIO.
 */
export function instanceKeys(recipeId: string, count: number): string[] {
  return Array.from({ length: Math.max(1, count) }, (_, index) =>
    `${recipeId}#${index + 1}`,
  );
}

/** Every physical device the user will wire, with its stable key. */
export function physicalInstances(
  state: OnboardingHardwareState,
  devices: ResolvedDevice[],
): PhysicalInstance[] {
  return devices.flatMap((device) =>
    instanceKeys(device.recipe_id, state.instanceCounts[device.recipe_id] ?? 1).map(
      (instance_key) => ({
        instance_key,
        recipe_id: device.recipe_id,
        recipe_version: device.recipe_version,
        device,
      }),
    ),
  );
}

// ---------------------------------------------------------------------------
// Match provenance
// ---------------------------------------------------------------------------

/**
 * The claim about why this hardware is this recipe.
 *
 * The frontend may claim only what a person can honestly assert:
 *
 *   auto_detected   NOT built here. The claim carries nothing, and the hub
 *                   checks its own discovery evidence — a client that could
 *                   assert it could assert it about anything.
 *   exact_reference the user named a product the recipe was qualified against
 *   visual_match    the user matched the recipe's own identification hint
 *
 * `visual_profile` comes from the recipe record. Inventing the string would
 * produce a claim about hardware nobody described, and the hub refuses it.
 */
export function matchProvenanceClaim(
  device: ResolvedDevice,
  recipe: SensorRecipe | undefined,
  reference?: { manufacturer: string; model: string },
): MatchProvenanceClaim | null {
  if (device.detected && recipe?.match_methods.includes("auto_detected")) {
    return { match_method: "auto_detected" };
  }
  if (reference && recipe?.match_methods.includes("exact_reference")) {
    const known = recipe.reference_hardware.some(
      (entry) =>
        entry.manufacturer === reference.manufacturer &&
        entry.model === reference.model,
    );
    if (known) return { match_method: "exact_reference", reference };
  }
  if (recipe?.match_methods.includes("visual_match") && recipe.identification) {
    return {
      match_method: "visual_match",
      visual_profile: recipe.identification.visual_profile,
    };
  }
  return null;
}

// ---------------------------------------------------------------------------
// Planner request
// ---------------------------------------------------------------------------

/**
 * The canonical planner request for this state, or null when it is not ready.
 *
 * Canonical because the same deliberate selection must produce a byte-identical
 * request on every render: devices are sorted by `instance_key`, and nothing
 * about the request depends on click order, display sorting or query timing.
 * That is what makes the plan preview a cache hit rather than a new allocation
 * every time React re-renders.
 *
 * Null rather than a partial request when any device lacks honest provenance —
 * a plan built on a claim we cannot make is worse than no plan.
 */
export function plannerRequest({
  state,
  devices,
  recipes,
  standardInterval,
}: {
  state: OnboardingHardwareState;
  devices: ResolvedDevice[];
  recipes: SensorRecipe[] | null;
  standardInterval: number;
}): WiringPlanRequest | null {
  if (!recipes || devices.length === 0) return null;
  const byId = new Map(recipes.map((entry) => [entry.recipe_id, entry]));

  const requested: PlannedDeviceRequest[] = [];
  for (const instance of physicalInstances(state, devices)) {
    const recipe = byId.get(instance.recipe_id);
    const provenance = matchProvenanceClaim(instance.device, recipe);
    if (!recipe || !provenance) return null;
    requested.push({
      instance_key: instance.instance_key,
      recipe_id: instance.recipe_id,
      // The catalog's version, never a hardcoded 1. A recipe the hub has since
      // revised must be refused loudly rather than silently re-planned.
      recipe_version: recipe.recipe_version,
      match_provenance: provenance,
      operational_settings: {
        interval_seconds:
          state.instanceIntervals[instance.instance_key] ?? standardInterval,
      },
    });
  }

  return {
    devices: requested.sort((a, b) => a.instance_key.localeCompare(b.instance_key)),
    power_policy: "wired",
    preserve_existing: true,
  };
}

/** A stable cache identity for one planner request. */
export function plannerRequestKey(request: WiringPlanRequest | null): string | null {
  return request ? JSON.stringify(request) : null;
}
