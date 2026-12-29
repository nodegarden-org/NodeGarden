/**
 * Per-sensor configuration for the shared interpretation wizard.
 *
 * These objects are the ONLY thing that differs between pH calibration, EC
 * calibration and soil range-setting — and they are no longer authored here.
 * The hub's SensorRecipe catalog owns the interpretation contract
 * (`hub/nodegarden/recipes/interpretation.py`); this module builds the
 * wizard's profile from it via `profileFromRecipe`.
 *
 * Why a built-in copy still exists
 * --------------------------------
 * `interpretationProfile()` is called synchronously by the calibration and
 * scaling panels, which must render before any catalog request resolves. The
 * BUILT_IN payloads below are that first frame — typed as the API's
 * `RecipeInterpretation`, so TypeScript forbids inventing a field the catalog
 * does not have, and bound to the hub catalog by
 * `hub/tests/test_sensor_recipe_frontend_binding.py`, which fails when the two
 * disagree on any load-bearing value.
 *
 * This is a MIGRATION SEAM, not a second authority: pass the fetched catalog
 * to `interpretationProfile(deviceType, catalog)` and the built-ins are not
 * consulted at all. They disappear entirely once the panels take the catalog
 * from a query — see docs/SENSOR_RECIPE_CONTRACT.md §11.
 */

import type { RecipeInterpretation } from "../../../api/sensorRecipes";
import {
  EC_CANONICAL_UNIT,
  EC_DISPLAY_UNIT,
  EC_REFERENCE_PRESETS_CANONICAL,
  PH_REFERENCE_PRESETS,
} from "../../../lib/ecUnits";
import type { SensorInterpretationProfile } from "./interpretationModel";
import { profileFromRecipe } from "./recipeProfile";

// ---------------------------------------------------------------------------
// Built-in interpretation payloads — a typed mirror of the hub catalog
// ---------------------------------------------------------------------------

const PH_INTERPRETATION: RecipeInterpretation = {
  device_type: "analog_ph",
  kind: "calibration",
  title: "Calibrate pH probe",
  subtitle: "Two-point calibration",
  start_label: "Start calibration",
  apply_label: "Save and request apply",
  lede:
    "Calibration teaches this probe how its signal maps to real pH readings. You will place it in two reference solutions of known value; NodeGarden waits until the reading settles before capturing each point.",
  preparation: [
    "Rinse the probe with clean water and shake off the excess.",
    "Place it in your first reference solution.",
    "Wait for the reading to settle, then confirm the solution's value.",
    "Repeat with a second solution of a different value.",
  ],
  points: [
    {
      title: "First reference",
      instruction:
        "Place the probe in your first reference solution and let the reading settle.",
      fixed_value: null,
      fixed_value_label: null,
      anchor_key: null,
    },
    {
      title: "Second reference",
      instruction:
        "Rinse the probe, place it in a second solution of a different value, and let the reading settle.",
      fixed_value: null,
      fixed_value_label: null,
      anchor_key: null,
    },
  ],
  // pH is dimensionless: display unit == canonical unit, no conversion.
  reference: {
    label: "Reference pH",
    helper: "Use the value printed on your calibration solution.",
    display_unit: "pH",
    canonical_unit: "pH",
    input_step: "0.01",
    presets: [...PH_REFERENCE_PRESETS],
    allow_custom: true,
  },
  trail_labels: ["First reference", "Second reference"],
  review_copy:
    "Both reference points are captured. Saving sends the new calibration to the node; it applies once the node confirms.",
  result_pending_copy:
    "The node has been asked to apply this calibration. It becomes active once the node acknowledges it.",
};

/**
 * EC: the user works in mS/cm, the API and storage in µS/cm.
 *
 * There is deliberately NO "calibration solution or handheld meter?" step.
 * NodeGarden does not need to know where a trusted number came from, and
 * asking adds a decision that changes nothing downstream. One control, one
 * custom field, one canonical conversion.
 */
const EC_INTERPRETATION: RecipeInterpretation = {
  device_type: "analog_ec",
  kind: "calibration",
  title: "Calibrate EC probe",
  subtitle: "Two-point calibration",
  start_label: "Start calibration",
  apply_label: "Save and request apply",
  lede:
    "Calibration teaches this probe how its signal maps to real conductivity readings. You will place it in two liquids of known EC; NodeGarden waits until the reading settles before capturing each point.",
  preparation: [
    "Rinse the probe with clean water and shake off the excess.",
    "Place it in your first liquid of known EC.",
    // No automatic temperature compensation exists: calibrating at the
    // temperature the probe will actually work at is the honest mitigation.
    "Let it reach the temperature it normally operates at, then confirm the value.",
    "Repeat with a second liquid of a different EC.",
  ],
  points: [
    {
      title: "First reference",
      instruction:
        "Place the probe in your first liquid and let the reading settle. Enter the known EC of the liquid the probe is in.",
      fixed_value: null,
      fixed_value_label: null,
      anchor_key: null,
    },
    {
      title: "Second reference",
      instruction:
        "Rinse the probe, place it in a liquid of clearly different EC, and let the reading settle.",
      fixed_value: null,
      fixed_value_label: null,
      anchor_key: null,
    },
  ],
  reference: {
    label: "Reference EC",
    helper:
      "Use the value printed on your calibration solution, or enter the reading from a trusted handheld EC meter.",
    display_unit: EC_DISPLAY_UNIT,
    canonical_unit: EC_CANONICAL_UNIT,
    input_step: "0.001",
    presets: [...EC_REFERENCE_PRESETS_CANONICAL],
    allow_custom: true,
  },
  trail_labels: ["First reference", "Second reference"],
  review_copy:
    "Both reference points are captured. Saving sends the new calibration to the node; it applies once the node confirms.",
  result_pending_copy:
    "The node has been asked to apply this calibration. It becomes active once the node acknowledges it.",
};

/**
 * Soil: the same interaction in scaling mode. The two references are FIXED
 * semantic anchors — the user never types 0 or 100, they put the probe in dry
 * soil and then wet soil. Either physical direction is fine: capacitive
 * sensors usually read higher when dry, resistive ones the other way, and the
 * hub pairs each captured raw with its own anchor.
 */
const SOIL_INTERPRETATION: RecipeInterpretation = {
  device_type: "analog_soil",
  kind: "scaling",
  title: "Set moisture range",
  subtitle: "Dry and wet reference",
  start_label: "Start setting the range",
  apply_label: "Save moisture range",
  lede:
    "This teaches NodeGarden what dry and wet mean for this sensor. You will capture the sensor's reading in each condition; NodeGarden turns the two into a moisture percentage.",
  preparation: [
    "Have the probe in dry soil (or clean and dry in air) for the first reading.",
    "Have water or thoroughly wet soil ready for the second.",
    "The sensor reports on its normal reading interval — each capture waits for a fresh reading.",
  ],
  points: [
    {
      title: "Dry reference",
      instruction:
        "Place the probe in dry soil and wait for the next reading before capturing.",
      fixed_value: 0,
      fixed_value_label: "0% moisture",
      anchor_key: "dry",
    },
    {
      title: "Wet reference",
      instruction:
        "Fully wet the soil or submerge the probe tip and wait for the next reading before capturing.",
      fixed_value: 100,
      fixed_value_label: "100% moisture",
      anchor_key: "wet",
    },
  ],
  reference: null,
  trail_labels: ["Dry reference", "Wet reference"],
  review_copy:
    "Both references are captured. Saving pushes a new configuration to the node; moisture readings start once the node applies it.",
  result_pending_copy:
    "The moisture range was saved as the desired configuration. It takes effect once the node applies that revision.",
};

/**
 * Generic analog: same scaling interaction, but the outputs are the user's
 * own — they choose what the low and high readings should mean and in which
 * unit, so the reference values are editable rather than fixed.
 */
const GENERIC_INTERPRETATION: RecipeInterpretation = {
  device_type: "generic_analog",
  kind: "scaling",
  title: "Set output range",
  subtitle: "Low and high reference",
  start_label: "Start setting the range",
  apply_label: "Save output range",
  lede:
    "This teaches NodeGarden how to turn this sensor's signal into useful values. You will capture its reading at two known conditions and say what each one should read.",
  preparation: [
    "Know what value the sensor should report at each of the two conditions.",
    "Be able to put the sensor into both conditions.",
    "The sensor reports on its normal reading interval — each capture waits for a fresh reading.",
  ],
  points: [
    {
      title: "Low reference",
      instruction:
        "Put the sensor at its low reference condition and wait for the next reading.",
      fixed_value: null,
      fixed_value_label: null,
      anchor_key: "dry",
    },
    {
      title: "High reference",
      instruction:
        "Put the sensor at its high reference condition and wait for the next reading.",
      fixed_value: null,
      fixed_value_label: null,
      anchor_key: "wet",
    },
  ],
  reference: null, // supplied by the caller — the unit is user-defined
  trail_labels: ["Low reference", "High reference"],
  review_copy:
    "Both references are captured. Saving pushes a new configuration to the node; scaled readings start once the node applies it.",
  result_pending_copy:
    "The output range was saved as the desired configuration. It takes effect once the node applies that revision.",
};

const BUILT_IN: Record<string, RecipeInterpretation> = {
  analog_ph: PH_INTERPRETATION,
  analog_ec: EC_INTERPRETATION,
  analog_soil: SOIL_INTERPRETATION,
  generic_analog: GENERIC_INTERPRETATION,
};

// ---------------------------------------------------------------------------
// Profiles
// ---------------------------------------------------------------------------

/**
 * The wizard profile for a device type.
 *
 * Pass `catalog` — an index of fetched recipe interpretations by device type
 * (see `interpretationByDeviceType`) — to drive the wizard from live hub
 * truth. Without it, or when the catalog cannot be rendered faithfully, the
 * built-in payload is used so the panels never render empty.
 */
export function interpretationProfile(
  deviceType: string,
  catalog?: Record<string, RecipeInterpretation> | null,
): SensorInterpretationProfile | null {
  const fromCatalog = catalog?.[deviceType];
  if (fromCatalog) {
    const built = profileFromRecipe(fromCatalog);
    if (built) return built;
  }
  const builtIn = BUILT_IN[deviceType];
  return builtIn ? profileFromRecipe(builtIn) : null;
}

/** The built-in payloads, for the contract test that binds them to the hub. */
export { BUILT_IN as BUILT_IN_INTERPRETATIONS };

// Reference controls, kept as named exports for the analog truth contract
// test. They are now derived from the built-in payloads rather than authored
// beside them, so a unit could not drift between the two.
const PH_REFERENCE = interpretationProfile("analog_ph")!.reference!;
const EC_REFERENCE = interpretationProfile("analog_ec")!.reference!;

export { EC_REFERENCE, PH_REFERENCE };
