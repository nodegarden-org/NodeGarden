/**
 * SensorRecipe → SensorInterpretationProfile.
 *
 * The hub's recipe catalog carries the interpretation contract — terminology,
 * instructions, canonical/display units, suggested and fixed reference values
 * — in a shape that mirrors `SensorInterpretationProfile` field for field. So
 * this module is a rename, not a translation, which is the whole point: the
 * copy has ONE author, and the wizard component never had to be rewritten to
 * become recipe-driven.
 *
 * What the API cannot carry is behaviour. `toCanonical` and `formatDisplay`
 * are functions; JSON has none. They are resolved here from the declared unit
 * pair, and an UNKNOWN pair resolves to nothing rather than to identity —
 * see below.
 */

import {
  EC_CANONICAL_UNIT,
  EC_DISPLAY_UNIT,
  ecDisplayToCanonical,
  formatEcDisplay,
} from "../../../lib/ecUnits";
import type {
  GuidedInterpretation,
  RecipeInterpretation,
  RecipeReferenceInput,
} from "../../../api/sensorRecipes";
import { isGuidedInterpretation } from "../../../api/sensorRecipes";
import type {
  ReferenceInputSpec,
  ReferencePointSpec,
  SensorInterpretationProfile,
} from "./interpretationModel";

// ---------------------------------------------------------------------------
// Unit conversion
// ---------------------------------------------------------------------------

type UnitConversion = {
  toCanonical: (displayValue: number) => number;
  formatDisplay: (canonicalValue: number) => string;
};

/**
 * Conversions between a declared display unit and its canonical unit.
 *
 * Deliberately a closed set with NO identity default. If the hub adds a unit
 * pair this build does not know, the honest answer is "I cannot render this
 * control", not "I will pass the number through unchanged" — a silent
 * identity on mS/cm → µS/cm is a 1000x calibration error that looks perfectly
 * plausible on screen, which is the exact regression the analog truth pass
 * was created to close.
 */
const CONVERSIONS: Record<string, UnitConversion> = {
  // Dimensionless: display unit IS the canonical unit.
  "pH→pH": {
    toCanonical: (value) => value,
    formatDisplay: (value) => String(Number(value.toFixed(2))),
  },
  // People read mS/cm off a bottle; storage, firmware and alerts are µS/cm.
  [`${EC_DISPLAY_UNIT}→${EC_CANONICAL_UNIT}`]: {
    toCanonical: ecDisplayToCanonical,
    formatDisplay: formatEcDisplay,
  },
};

export function unitConversion(
  displayUnit: string,
  canonicalUnit: string,
): UnitConversion | null {
  return CONVERSIONS[`${displayUnit}→${canonicalUnit}`] ?? null;
}

// ---------------------------------------------------------------------------
// Adapter
// ---------------------------------------------------------------------------

function referenceFromRecipe(
  reference: RecipeReferenceInput,
): ReferenceInputSpec | null {
  const conversion = unitConversion(
    reference.display_unit,
    reference.canonical_unit,
  );
  if (!conversion) return null;
  return {
    label: reference.label,
    helper: reference.helper,
    displayUnit: reference.display_unit,
    canonicalUnit: reference.canonical_unit,
    inputStep: reference.input_step,
    presets: [...reference.presets],
    allowCustom: reference.allow_custom,
    ...conversion,
  };
}

function pointFromRecipe(
  point: GuidedInterpretation["points"][number],
): ReferencePointSpec {
  return {
    title: point.title,
    instruction: point.instruction,
    fixedValue: point.fixed_value,
    fixedValueLabel: point.fixed_value_label,
    ...(point.anchor_key === null ? {} : { anchorKey: point.anchor_key }),
  };
}

/**
 * Build the wizard's profile from a recipe's interpretation contract.
 *
 * Returns null when the contract cannot be rendered faithfully — a READY
 * device type (there is no wizard), a malformed point count, or a unit pair
 * this build cannot convert. Callers fall back to the built-in profile rather
 * than rendering a control that would produce wrong numbers.
 */
export function profileFromRecipe(
  interpretation: RecipeInterpretation,
): SensorInterpretationProfile | null {
  if (!isGuidedInterpretation(interpretation)) return null;
  if (interpretation.points.length !== 2) return null;
  if (interpretation.trail_labels.length !== 2) return null;

  let reference: ReferenceInputSpec | null = null;
  if (interpretation.reference) {
    reference = referenceFromRecipe(interpretation.reference);
    // The recipe says a reference control is needed and this build cannot
    // convert its units. Rendering it anyway would ask the user for a number
    // NodeGarden would then store in the wrong unit.
    if (!reference) return null;
  }

  const [first, second] = interpretation.points;
  const [trailFirst, trailSecond] = interpretation.trail_labels;

  return {
    deviceType: interpretation.device_type,
    mode: interpretation.kind,
    title: interpretation.title,
    subtitle: interpretation.subtitle,
    startLabel: interpretation.start_label,
    applyLabel: interpretation.apply_label,
    lede: interpretation.lede,
    preparation: [...interpretation.preparation],
    points: [pointFromRecipe(first), pointFromRecipe(second)],
    reference,
    trailLabels: [trailFirst, trailSecond],
    reviewCopy: interpretation.review_copy,
    resultPendingCopy: interpretation.result_pending_copy,
  };
}

/**
 * Index a fetched catalog by device type.
 *
 * Keyed by device type, not recipe id, because that is all a node's config
 * records: three recipes resolve to `analog_ec`, and the hub guarantees (by
 * test) that recipes sharing a device type share one interpretation contract.
 */
export function interpretationByDeviceType(
  recipes: { device_type: string; interpretation: RecipeInterpretation }[],
): Record<string, RecipeInterpretation> {
  const index: Record<string, RecipeInterpretation> = {};
  for (const recipe of recipes) {
    index[recipe.device_type] ??= recipe.interpretation;
  }
  return index;
}
