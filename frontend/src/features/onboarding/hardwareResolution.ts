/**
 * Measurement -> physical hardware resolution.
 *
 * The user says what they want to know. This module answers "which physical
 * device delivers that?" — and nothing else. It selects no pins, allocates no
 * buses and knows no GPIO numbers; those belong to the hub's WiringPlanner.
 *
 * Everything it decides with comes from the API:
 *
 *   GET /api/measurements     which recipes can answer a measurement, which
 *                             output does it, and what else that device brings
 *   GET /api/nodes/{id}       what this node's discovery actually found
 *
 * There is deliberately no frontend table of measurement -> hardware. A second
 * mapping beside the catalog is a second authority, and the one that drifts is
 * the one the user is looking at.
 *
 *
 * One physical device, several answers
 * ------------------------------------
 * A BME280 reports air temperature, humidity and pressure from one chip. Asking
 * for all three must produce ONE device, not three, so resolution is a small
 * deterministic set-cover rather than a per-measurement lookup: once a device is
 * chosen for one measurement, every other selected measurement it also answers
 * collapses onto it.
 *
 *
 * When the user is asked a hardware question
 * ------------------------------------------
 * Only when the measurement cannot be resolved to one hardware class honestly.
 * With today's catalog that is EC alone: two qualified Standard classes exist
 * (a budget TDS-style board and a BNC K=1 chain) and nothing in the request
 * distinguishes them. pH has one Standard class, so asking "which pH family?"
 * would be a question with one answer — see `docs/frontend/ONBOARDING_MEASUREMENT_FIRST.md`.
 */

import type {
  MeasurementOption,
  MeasurementRecipeOption,
  MeasurementTier,
  SupportLevel,
} from "../../api/sensorRecipes";
import type { PublicDiscoveredHardware } from "../../api/nodeDetail";
import type { OnboardingHardwareState } from "./hardwareModel";

// ---------------------------------------------------------------------------
// Detection
// ---------------------------------------------------------------------------

/**
 * Device types this node positively found.
 *
 * Mirrors the hub's own reading of the same report (`_detected_device_types` in
 * `hub/nodegarden/wiring/planner.py`) because the hub is the authority that
 * accepts or refuses an `auto_detected` claim, and a frontend that guessed
 * differently would offer a match the planner then rejects.
 *
 * Absence is NO EVIDENCE, never a fault: a BH1750 ACKs on the scan and is
 * dropped, the OneWire array is empty, and analog hardware is undetectable by
 * physics. Seven of the ten recipes can never appear here.
 */
export function detectedDeviceTypes(
  discovered: PublicDiscoveredHardware | null | undefined,
): Set<string> {
  const found = new Set<string>();
  if (!discovered) return found;
  for (const entry of discovered.i2c ?? []) {
    if (typeof entry === "string") found.add(entry.toLowerCase());
  }
  for (const [deviceType, roms] of Object.entries(discovered.onewire ?? {})) {
    if (Array.isArray(roms) && roms.length > 0) found.add(deviceType);
  }
  return found;
}

/**
 * Whether discovery evidence backs this option on this node.
 *
 * `detection_reported` is checked as well as the device type: a recipe that
 * COULD be identified but is never actually surfaced must not be treated as
 * "not found", and a UI that waits for it waits forever.
 */
export function isOptionDetected(
  option: MeasurementRecipeOption,
  detected: Set<string>,
): boolean {
  return option.detection_reported && detected.has(option.device_type);
}

/**
 * May Standard Mode plan this hardware at all?
 *
 * `standard`      yes — recommended and planned.
 * `detected_only` only when this node reported it. Selecting a BMP280 by hand
 *                 would be recommending the sensor that does less.
 * `pro`/`unsupported` never; there is no honest guided path.
 */
export function isStandardEligible(
  option: MeasurementRecipeOption,
  detected: Set<string>,
): boolean {
  if (option.support_level === "standard") return true;
  if (option.support_level === "detected_only") {
    return isOptionDetected(option, detected);
  }
  return false;
}

// ---------------------------------------------------------------------------
// Resolution result
// ---------------------------------------------------------------------------

/**
 * How this measurement's hardware was settled.
 *
 * detected       the node found the device; nothing was asked
 * automatic      one Standard class answers it, so it was resolved silently
 * user_selected  the user answered a hardware question
 * needs_choice   several Standard classes answer it and none is implied
 * declined       the user said their hardware does not match ours
 * unresolvable   no Standard class can answer it on this node
 */
export type ResolutionStatus =
  | "detected"
  | "automatic"
  | "user_selected"
  | "needs_choice"
  | "declined"
  | "unresolvable";

export type MeasurementResolution = {
  measurement: string;
  label: string;
  tier: MeasurementTier;
  note: string | null;
  status: ResolutionStatus;
  /** The hardware settled on, or null while unresolved. */
  option: MeasurementRecipeOption | null;
  /** Every Standard-eligible class for this measurement, in catalog order. */
  choices: MeasurementRecipeOption[];
};

/** One PHYSICAL device, after every measurement it answers has collapsed onto it. */
export type ResolvedDevice = {
  recipe_id: string;
  recipe_version: number;
  display_name: string;
  beginner_label: string;
  device_type: string;
  support_level: SupportLevel;
  detected: boolean;
  /** Selected measurements this one device answers, in catalog order. */
  answers: string[];
  /**
   * Measurements it reports that were NOT asked for. The chip produces them
   * whether or not anyone wanted them; the UI says so lightly rather than
   * silently ticking boxes the user did not tick.
   */
  extras: string[];
};

export type HardwareResolution = {
  measurements: MeasurementResolution[];
  /** One entry per physical device the user will actually wire. */
  devices: ResolvedDevice[];
  /** Measurements still waiting on a hardware answer. */
  openQuestions: MeasurementResolution[];
  /** Measurements whose hardware the user said looks different. */
  declined: MeasurementResolution[];
  /** Measurements no Standard class can answer here. */
  unresolvable: MeasurementResolution[];
  /**
   * Whether a hardware step is warranted at all. Keyed on the SHAPE of the
   * selection rather than on whether the question is answered yet, so answering
   * the EC question does not make the step the user is standing on disappear.
   */
  hardwareStepRequired: boolean;
  /** Every selected measurement is answered by a device we can plan. */
  complete: boolean;
};

// ---------------------------------------------------------------------------
// Resolution
// ---------------------------------------------------------------------------

/** The measurements one option's device delivers: the asked one plus its siblings. */
function providedBy(option: MeasurementRecipeOption, measurement: string): string[] {
  return [measurement, ...option.also_provides];
}

/**
 * Would this measurement force a hardware question if nothing else settled it?
 *
 * Two Standard classes that answer the same measurements, neither detected, are
 * a genuine question. This is deliberately independent of the user's answer so
 * that the Hardware step's existence is stable while they are using it.
 */
function isAmbiguous(
  option: MeasurementOption,
  detected: Set<string>,
): boolean {
  const eligible = option.recipes.filter((entry) => isStandardEligible(entry, detected));
  if (eligible.length < 2) return false;
  const first = eligible[0];
  return eligible.some(
    (entry) =>
      entry !== first &&
      isOptionDetected(entry, detected) === isOptionDetected(first, detected) &&
      entry.support_level === first.support_level &&
      entry.also_provides.length === first.also_provides.length,
  );
}

/**
 * Rank the classes that can answer one measurement.
 *
 * 1. how many still-unanswered selected measurements it covers — one BME280
 *    beats a detected BMP280 when humidity was also asked for, because only
 *    the BME280 can deliver humidity and two air sensors would collide
 * 2. whether this node actually found it
 * 3. `standard` before `detected_only`
 * 4. catalog order, so the result never depends on object identity
 */
function rankOptions(
  options: MeasurementRecipeOption[],
  measurement: string,
  uncovered: Set<string>,
  detected: Set<string>,
): MeasurementRecipeOption[] {
  const coverage = (option: MeasurementRecipeOption) =>
    providedBy(option, measurement).filter((entry) => uncovered.has(entry)).length;
  const supportRank = (option: MeasurementRecipeOption) =>
    option.support_level === "standard" ? 0 : 1;
  return options
    .map((option, index) => ({ option, index }))
    .sort((a, b) => {
      const byCoverage = coverage(b.option) - coverage(a.option);
      if (byCoverage !== 0) return byCoverage;
      const byDetected =
        Number(isOptionDetected(b.option, detected)) -
        Number(isOptionDetected(a.option, detected));
      if (byDetected !== 0) return byDetected;
      const bySupport = supportRank(a.option) - supportRank(b.option);
      if (bySupport !== 0) return bySupport;
      return a.index - b.index;
    })
    .map((entry) => entry.option);
}

/** Do the top two candidates differ on anything the resolver may decide with? */
function tiedOnEveryCriterion(
  first: MeasurementRecipeOption,
  second: MeasurementRecipeOption,
  measurement: string,
  uncovered: Set<string>,
  detected: Set<string>,
): boolean {
  const coverage = (option: MeasurementRecipeOption) =>
    providedBy(option, measurement).filter((entry) => uncovered.has(entry)).length;
  return (
    coverage(first) === coverage(second) &&
    isOptionDetected(first, detected) === isOptionDetected(second, detected) &&
    first.support_level === second.support_level
  );
}

/**
 * Resolve a measurement selection into the physical devices that answer it.
 *
 * Pure and total: the same state and the same catalog always produce the same
 * result, which is what lets a React Query refetch of semantically identical
 * catalog data leave every selection, key and choice exactly where it was.
 */
export function resolveHardware(
  state: OnboardingHardwareState,
  catalog: MeasurementOption[],
  discovered: PublicDiscoveredHardware | null | undefined,
): HardwareResolution {
  const detected = detectedDeviceTypes(discovered);
  const selected = new Set(state.selectedMeasurements);
  const declined = new Set(state.declinedMeasurements);
  // Catalog order throughout: the user's click order must not change what
  // hardware they end up with.
  const wanted = catalog.filter((entry) => selected.has(entry.measurement));

  const chosen = new Map<string, MeasurementRecipeOption>();
  const status = new Map<string, ResolutionStatus>();

  const uncovered = new Set(
    wanted.map((entry) => entry.measurement).filter((entry) => !declined.has(entry)),
  );
  const settle = (
    measurement: string,
    option: MeasurementRecipeOption,
    how: ResolutionStatus,
  ) => {
    chosen.set(measurement, option);
    status.set(measurement, how);
    for (const covered of providedBy(option, measurement)) uncovered.delete(covered);
  };

  for (const entry of wanted) {
    const measurement = entry.measurement;
    if (declined.has(measurement)) {
      status.set(measurement, "declined");
      continue;
    }

    const eligible = entry.recipes.filter((option) => isStandardEligible(option, detected));

    // The user's own answer outranks everything the resolver would infer. It is
    // re-validated against the catalog rather than trusted: a choice recorded
    // before a hub update may name hardware that is no longer Standard.
    const answered = state.hardwareChoices[measurement];
    if (answered) {
      const picked = eligible.find((option) => option.recipe_id === answered);
      if (picked) {
        settle(measurement, picked, "user_selected");
        continue;
      }
    }

    // Collapse: a device already chosen for another measurement that also
    // answers this one is the same physical device, not a second purchase.
    const covering = eligible.find((option) =>
      [...chosen.values()].some((existing) => existing.recipe_id === option.recipe_id),
    );
    if (covering) {
      settle(
        measurement,
        covering,
        isOptionDetected(covering, detected) ? "detected" : "automatic",
      );
      continue;
    }

    if (eligible.length === 0) {
      status.set(measurement, "unresolvable");
      continue;
    }

    const ranked = rankOptions(eligible, measurement, uncovered, detected);
    if (
      ranked.length > 1 &&
      tiedOnEveryCriterion(ranked[0], ranked[1], measurement, uncovered, detected)
    ) {
      status.set(measurement, "needs_choice");
      continue;
    }
    settle(
      measurement,
      ranked[0],
      isOptionDetected(ranked[0], detected) ? "detected" : "automatic",
    );
  }

  const measurements: MeasurementResolution[] = wanted.map((entry) => ({
    measurement: entry.measurement,
    label: entry.label,
    tier: entry.tier,
    note: entry.note,
    status: status.get(entry.measurement) ?? "unresolvable",
    option: chosen.get(entry.measurement) ?? null,
    choices: entry.recipes.filter((option) => isStandardEligible(option, detected)),
  }));

  return {
    measurements,
    devices: collapseDevices(measurements, detected),
    openQuestions: measurements.filter((entry) => entry.status === "needs_choice"),
    declined: measurements.filter((entry) => entry.status === "declined"),
    unresolvable: measurements.filter((entry) => entry.status === "unresolvable"),
    hardwareStepRequired:
      wanted.some((entry) => isAmbiguous(entry, detected)) || declined.size > 0,
    complete:
      measurements.length > 0 &&
      measurements.every((entry) => entry.option !== null),
  };
}

/** Fold the per-measurement answers into one entry per physical device. */
function collapseDevices(
  measurements: MeasurementResolution[],
  detected: Set<string>,
): ResolvedDevice[] {
  const byRecipe = new Map<string, ResolvedDevice>();
  for (const entry of measurements) {
    const option = entry.option;
    if (!option) continue;
    const existing = byRecipe.get(option.recipe_id);
    if (existing) {
      existing.answers.push(entry.measurement);
      continue;
    }
    byRecipe.set(option.recipe_id, {
      recipe_id: option.recipe_id,
      recipe_version: option.recipe_version,
      display_name: option.display_name,
      beginner_label: option.beginner_label,
      device_type: option.device_type,
      support_level: option.support_level,
      detected: isOptionDetected(option, detected),
      answers: [entry.measurement],
      extras: [],
    });
  }
  // What the chip reports beyond what was asked. `provides` on the physical
  // recipe stays complete either way — this is presentation, not a claim that
  // the device was configured for less.
  for (const entry of measurements) {
    const option = entry.option;
    if (!option) continue;
    const device = byRecipe.get(option.recipe_id);
    if (!device) continue;
    for (const extra of option.also_provides) {
      if (!device.answers.includes(extra) && !device.extras.includes(extra)) {
        device.extras.push(extra);
      }
    }
  }
  return [...byRecipe.values()];
}
