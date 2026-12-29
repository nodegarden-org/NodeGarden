/**
 * Sensor recipe catalog — typed access to the hub's product/hardware truth.
 *
 * A recipe is a hardware COMPATIBILITY CLASS, not a manufacturer product:
 * the original board, a clone and an unbranded board with the same terminals
 * and supply are all one recipe. `reference_hardware` is the evidence
 * NodeGarden qualified against, never the recipe's identity.
 *
 * Every type here mirrors the API record exactly — the hub serves the catalog
 * entry unreshaped, and `hub/tests/test_sensor_recipes.py` asserts the payload
 * keys match the catalog. Nothing in this file may invent a field: a frontend
 * that adds one is a frontend inventing hardware truth.
 *
 * See docs/SENSOR_RECIPE_CONTRACT.md.
 */

import { apiJsonRequest } from "./client";

// ---------------------------------------------------------------------------
// Vocabularies
// ---------------------------------------------------------------------------

/**
 * Does NodeGarden recommend and plan this hardware?
 *
 * standard       recommended; Standard Mode may plan it automatically
 * detected_only  honoured when discovery finds it; never proposed
 * pro            the runtime may carry it; no guided Standard recipe
 * unsupported    no honest runtime path today
 */
export type SupportLevel = "standard" | "detected_only" | "pro" | "unsupported";

/** How well the hardware CLASS is established — not how it was matched. */
export type Qualification =
  | "qualified"
  | "pending_reference_qualification"
  | "not_applicable";

/**
 * What is PHYSICALLY possible. Pair it with `detection_reported`, which says
 * whether discovery actually surfaces it today — a BH1750 is `bus_presence`
 * and is never reported, so a UI that waits for it waits forever.
 */
export type DetectionMode = "identified" | "bus_presence" | "undetectable";

export type RecipeInterface = "i2c" | "onewire" | "analog" | "digital";

export type SupplyRail = "3v3" | "5v";

export type ResourceKind =
  | "adc_input"
  | "digital_input"
  | "onewire_bus"
  | "i2c_bus"
  | "supply"
  | "ground";

export type TerminalRole =
  | "power"
  | "ground"
  | "signal"
  | "bus_data"
  | "bus_clock"
  | "address_select"
  | "unused";

/**
 * Why we believe a user's hardware is this recipe. There is deliberately no
 * confidence score anywhere in this contract — the method IS the provenance.
 */
export type MatchMethod =
  | "auto_detected"
  | "exact_reference"
  | "visual_match"
  | "custom";

export type ReferenceRole = "verified_reference" | "documented_example";

// ---------------------------------------------------------------------------
// Recipe parts
// ---------------------------------------------------------------------------

/** One measurement this recipe delivers, bound to a runtime output. */
export type ProvidedMeasurement = {
  measurement: string;
  /** The device's output id prefix; null when measurement_id == device_id. */
  output: string | null;
};

/**
 * One terminal as PRINTED on the module the user is holding.
 *
 * `alt_labels` carries the same pad's other silkscreens (VCC/VIN) — a guide
 * naming only one sends the user looking for a label that is not there.
 * `required: false` means the terminal exists and stays unconnected in
 * Standard Mode (BME280's SDO/CSB, BH1750's ADDR).
 */
export type RecipeTerminal = {
  label: string;
  alt_labels: string[];
  role: TerminalRole;
  required: boolean;
  note: string | null;
};

/** A component that is on neither the module nor the board. */
export type ExternalPart = {
  part_id: string;
  description: string;
  placement: string;
  required: boolean;
};

/** What this recipe needs from a board. The planner turns these into pins. */
export type ResourceRequirement = {
  kind: ResourceKind;
  sharing: "exclusive" | "shared";
  rail: SupplyRail | null;
  params: Record<string, unknown>;
  note: string | null;
};

/** Evidence and examples beneath the class — never its identity. */
export type ReferenceHardware = {
  manufacturer: string;
  model: string;
  role: ReferenceRole;
  note: string | null;
};

/** Structured hints a beginner can match by eye. Similarity is not proof. */
export type IdentificationHints = {
  visual_profile: string;
  form_factor: string | null;
  connectors: string[];
  terminal_patterns: string[];
  recognition: string;
};

/** A property of ONE recipe: how this hardware should and should not be used. */
export type UsageConstraint = {
  code: string;
  note: string;
};

/**
 * A relationship between this recipe and a CATEGORY of others. Matched against
 * another recipe's `compatibility_tags`, so a new conductivity recipe inherits
 * the pH conflict by carrying the tag rather than by being named.
 */
export type CompatibilityConstraint = {
  with_category: string;
  standard_policy: "blocked" | "discouraged";
  reason_code: string;
  note: string | null;
};

// ---------------------------------------------------------------------------
// Interpretation contract
// ---------------------------------------------------------------------------

export type InterpretationKind = "ready" | "calibration" | "scaling";

/**
 * The reference-value control for a calibration wizard.
 *
 * `presets` are CANONICAL values. EC's canonical unit is µS/cm and its display
 * unit mS/cm; the conversion happens once, in the wizard.
 */
export type RecipeReferenceInput = {
  label: string;
  helper: string;
  display_unit: string;
  canonical_unit: string;
  input_step: string;
  presets: number[];
  allow_custom: boolean;
};

export type RecipeReferencePoint = {
  title: string;
  instruction: string;
  /** A fixed semantic anchor the user does NOT type — soil dry = 0 %. */
  fixed_value: number | null;
  fixed_value_label: string | null;
  anchor_key: string | null;
};

/** A device type that needs nothing from the user before its value means something. */
export type ReadyInterpretation = {
  device_type: string;
  kind: "ready";
};

/** The full wizard contract, mirroring `SensorInterpretationProfile`. */
export type GuidedInterpretation = {
  device_type: string;
  kind: "calibration" | "scaling";
  title: string;
  subtitle: string;
  start_label: string;
  apply_label: string;
  lede: string;
  preparation: string[];
  points: RecipeReferencePoint[];
  /** Null when both points are fixed anchors, or when the unit is user-defined. */
  reference: RecipeReferenceInput | null;
  trail_labels: string[];
  review_copy: string;
  result_pending_copy: string;
};

export type RecipeInterpretation = ReadyInterpretation | GuidedInterpretation;

export function isGuidedInterpretation(
  interpretation: RecipeInterpretation,
): interpretation is GuidedInterpretation {
  return interpretation.kind !== "ready";
}

// ---------------------------------------------------------------------------
// Recipe
// ---------------------------------------------------------------------------

export type SensorRecipe = {
  // identity
  recipe_id: string;
  recipe_version: number;
  display_name: string;
  /** Measurement-led wording for a first-time user. */
  beginner_label: string;
  support_level: SupportLevel;

  // mapping
  device_type: string;
  provides: ProvidedMeasurement[];

  // physical
  compatibility_class_name: string;
  interface: RecipeInterface;
  /** Null for a passive device that takes no supply (a dry-contact switch). */
  supply_rail: SupplyRail | null;
  terminals: RecipeTerminal[];
  external_parts: ExternalPart[];
  identification: IdentificationHints | null;

  // planner
  resource_requirements: ResourceRequirement[];
  i2c_addresses: string[];

  // detection
  detection: DetectionMode;
  /** Whether discovery actually surfaces it today — not whether it could. */
  detection_reported: boolean;
  detection_note: string | null;

  // lifecycle
  interpretation: RecipeInterpretation;

  // qualification
  reference_hardware: ReferenceHardware[];
  qualification: Qualification;
  /** Null unless a range has actually been qualified for this class. */
  measurement_range: { min: number; max: number; unit: string } | null;
  range_qualification: Qualification;

  // usage / compatibility
  usage_constraints: UsageConstraint[];
  compatibility_tags: string[];
  compatibility_constraints: CompatibilityConstraint[];

  // match
  match_methods: MatchMethod[];
  notes: string | null;
};

// ---------------------------------------------------------------------------
// Measurements
// ---------------------------------------------------------------------------

export type MeasurementTier = "primary" | "show_more";

/** One hardware option for a measurement, as the selection step needs it. */
export type MeasurementRecipeOption = {
  recipe_id: string;
  recipe_version: number;
  display_name: string;
  beginner_label: string;
  support_level: SupportLevel;
  device_type: string;
  qualification: Qualification;
  detection: DetectionMode;
  detection_reported: boolean;
  /** Which of this recipe's outputs answers THIS measurement. */
  output: string | null;
  /**
   * The other measurements this device brings along whether or not they were
   * asked for — a BME280 reports all three. The UI says so lightly rather
   * than pretending the extras were requested.
   */
  also_provides: string[];
};

export type MeasurementOption = {
  measurement: string;
  label: string;
  tier: MeasurementTier;
  semantic_type: string;
  canonical_unit: string | null;
  note: string | null;
  recipes: MeasurementRecipeOption[];
};

/** A Standard-Mode refusal, with the reason and which recipe declares it. */
export type RecipeConflict = {
  /** The counterpart from the caller's side. */
  with_recipe: string;
  /** Which recipe owns the rule — often not the one that was asked. */
  declared_by: string;
  applies_to: string;
  with_category: string;
  standard_policy: "blocked" | "discouraged";
  reason_code: string;
  note: string | null;
};

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

export function getSensorRecipes() {
  return apiJsonRequest<{ items: SensorRecipe[] }>("/sensor-recipes");
}

export function getSensorRecipe(recipeId: string) {
  return apiJsonRequest<SensorRecipe>(`/sensor-recipes/${recipeId}`);
}

export function getRecipeConflicts(recipeId: string) {
  return apiJsonRequest<{ recipe_id: string; items: RecipeConflict[] }>(
    `/sensor-recipes/${recipeId}/conflicts`,
  );
}

export function getMeasurements() {
  return apiJsonRequest<{ items: MeasurementOption[] }>("/measurements");
}

// ---------------------------------------------------------------------------
// Catalog helpers — derived, never a second mapping
// ---------------------------------------------------------------------------

/**
 * The recipes that resolve to one runtime device type.
 *
 * Three recipes answer `analog_ec`; a node's config records only the device
 * type, which is why interpretation is keyed by device type rather than by
 * recipe. See `recipeProfile.ts`.
 */
export function recipesForDeviceType(
  recipes: SensorRecipe[],
  deviceType: string,
): SensorRecipe[] {
  return recipes.filter((recipe) => recipe.device_type === deviceType);
}

export function standardRecipes(recipes: SensorRecipe[]): SensorRecipe[] {
  return recipes.filter((recipe) => recipe.support_level === "standard");
}
