/**
 * SensorRecipe — frontend contract.
 *
 * Covers what the frontend is responsible for once the hub owns hardware truth:
 *
 *   1. Adapter fidelity      recipe interpretation -> wizard profile, losslessly
 *   2. Unit safety           an unknown unit pair resolves to NOTHING
 *   3. Catalog precedence    live hub data wins over the built-in first frame
 *   4. Device-type keying    three EC recipes, one calibration story
 *   5. No invented truth     the frontend states no hardware fact of its own
 *
 * Section 1 asserts the adapter against the SAME built-in payloads the panels
 * render, so "the adapter works" and "the built-ins are renderable" are one
 * check rather than two that can pass separately.
 *
 * The catalog values themselves are bound to the hub in
 * hub/tests/test_sensor_recipe_frontend_binding.py — a node script cannot
 * import the Python catalog, so verbatim copy checks live on that side.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const stubStyles = {
  name: "test-stub-css",
  enforce: "pre",
  resolveId: (id) => (id.endsWith(".css") ? "\0stub-css" : null),
  load: (id) => (id === "\0stub-css" ? "export default {};" : null),
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root, plugins: [stubStyles] },
)).module;
const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");
/** Prose about a rejected design is not a use of it — judge the code. */
const stripComments = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

const recipes = await importModule("../src/api/sensorRecipes.ts");
const adapter = await importModule("../src/features/nodes/interpretation/recipeProfile.ts");
const profiles = await importModule("../src/features/nodes/interpretation/sensorProfiles.ts");
const ec = await importModule("../src/lib/ecUnits.ts");

const BUILT_IN = profiles.BUILT_IN_INTERPRETATIONS;

// ===========================================================================
// 1. Adapter fidelity — recipe interpretation -> wizard profile
// ===========================================================================

for (const [deviceType, interpretation] of Object.entries(BUILT_IN)) {
  const built = adapter.profileFromRecipe(interpretation);
  assert.ok(built, `${deviceType}: the adapter can render its interpretation`);

  // Identity and mode survive the crossing.
  assert.equal(built.deviceType, interpretation.device_type);
  assert.equal(built.mode, interpretation.kind);

  // Copy is carried, not rewritten. The adapter is a rename; anything it
  // paraphrased would be frontend copy with no author.
  assert.equal(built.title, interpretation.title);
  assert.equal(built.subtitle, interpretation.subtitle);
  assert.equal(built.startLabel, interpretation.start_label);
  assert.equal(built.applyLabel, interpretation.apply_label);
  assert.equal(built.lede, interpretation.lede);
  assert.deepEqual(built.preparation, interpretation.preparation);
  assert.deepEqual(built.trailLabels, interpretation.trail_labels);
  assert.equal(built.reviewCopy, interpretation.review_copy);
  assert.equal(built.resultPendingCopy, interpretation.result_pending_copy);

  // The wizard captures exactly two references, always.
  assert.equal(built.points.length, 2, `${deviceType} captures two points`);
  built.points.forEach((point, index) => {
    const canonical = interpretation.points[index];
    assert.equal(point.title, canonical.title);
    assert.equal(point.instruction, canonical.instruction);
    assert.equal(point.fixedValue, canonical.fixed_value);
    assert.equal(point.fixedValueLabel, canonical.fixed_value_label);
    // A null anchor_key must not become the string "null" or an own property
    // the backend would then receive.
    if (canonical.anchor_key === null) {
      assert.equal("anchorKey" in point, false,
        `${deviceType} point ${index}: no anchor key is absent, not null`);
    } else {
      assert.equal(point.anchorKey, canonical.anchor_key);
    }
  });
}

// The profile the panels actually get is the adapted one.
const phProfile = profiles.interpretationProfile("analog_ph");
const ecProfile = profiles.interpretationProfile("analog_ec");
const soilProfile = profiles.interpretationProfile("analog_soil");
const genericProfile = profiles.interpretationProfile("generic_analog");
assert.ok(phProfile && ecProfile && soilProfile && genericProfile);
assert.equal(profiles.interpretationProfile("bme280"), null,
  "a READY device type has no wizard");
assert.equal(profiles.interpretationProfile("nonsense_type"), null);

// ===========================================================================
// 2. Unit safety — the 1000x error, structurally prevented
// ===========================================================================

// Known pairs convert.
const ecConversion = adapter.unitConversion(ec.EC_DISPLAY_UNIT, ec.EC_CANONICAL_UNIT);
assert.ok(ecConversion, "mS/cm -> µS/cm is a known conversion");
assert.equal(ecConversion.toCanonical(1.413), 1413);
assert.equal(ecConversion.formatDisplay(1413), "1.413");

const phConversion = adapter.unitConversion("pH", "pH");
assert.ok(phConversion, "pH is dimensionless but still declared");
assert.equal(phConversion.toCanonical(7), 7);

// Unknown pairs resolve to NOTHING. An identity fallback here would pass
// 1.413 through as 1413 µS/cm's worth of meaning — the exact regression.
assert.equal(adapter.unitConversion("mS/cm", "ppm"), null);
assert.equal(adapter.unitConversion("µS/cm", "mS/cm"), null,
  "even the inverse of a known pair is not assumed");
assert.equal(adapter.unitConversion("bananas", "µS/cm"), null);

// A recipe demanding a control this build cannot convert renders nothing
// rather than a control that would collect a number in the wrong unit.
const unconvertible = {
  ...BUILT_IN.analog_ec,
  reference: { ...BUILT_IN.analog_ec.reference, canonical_unit: "ppm" },
};
assert.equal(adapter.profileFromRecipe(unconvertible), null,
  "an unconvertible reference control is refused, not rendered");

// The canonical values reaching the API are unchanged by this pass.
assert.equal(ecProfile.reference.canonicalUnit, "µS/cm");
assert.equal(ecProfile.reference.displayUnit, "mS/cm");
assert.deepEqual(ecProfile.reference.presets, [1413, 2760]);
assert.equal(ecProfile.reference.toCanonical(1.413), 1413);
assert.equal(phProfile.reference.canonicalUnit, "pH");
assert.deepEqual(phProfile.reference.presets, [4, 7, 10]);

// Soil anchors stay fixed — the user never types 0 or 100.
assert.equal(soilProfile.reference, null);
assert.deepEqual(soilProfile.points.map((p) => p.fixedValue), [0, 100]);
assert.deepEqual(soilProfile.points.map((p) => p.anchorKey), ["dry", "wet"]);

// ===========================================================================
// 3. Catalog precedence — live hub truth wins
// ===========================================================================

const liveCatalog = {
  analog_ph: {
    ...BUILT_IN.analog_ph,
    title: "Calibrate pH probe (from catalog)",
  },
};
assert.equal(
  profiles.interpretationProfile("analog_ph", liveCatalog).title,
  "Calibrate pH probe (from catalog)",
  "fetched catalog data takes precedence over the built-in first frame",
);
assert.equal(
  profiles.interpretationProfile("analog_ec", liveCatalog).title,
  BUILT_IN.analog_ec.title,
  "a device type absent from the fetched catalog falls back, not fails",
);
assert.equal(
  profiles.interpretationProfile("analog_ph", null).title,
  BUILT_IN.analog_ph.title,
  "no catalog at all still renders",
);

// A catalog entry the adapter cannot render must fall back rather than blank
// the panel.
const brokenCatalog = {
  analog_ec: {
    ...BUILT_IN.analog_ec,
    reference: { ...BUILT_IN.analog_ec.reference, canonical_unit: "ppm" },
  },
};
assert.equal(
  profiles.interpretationProfile("analog_ec", brokenCatalog).reference.canonicalUnit,
  "µS/cm",
  "an unrenderable catalog entry falls back to the built-in",
);

// ===========================================================================
// 4. Device-type keying — three EC recipes, one calibration story
// ===========================================================================

const catalogFixture = [
  { device_type: "analog_ec", interpretation: { ...BUILT_IN.analog_ec, title: "First" } },
  { device_type: "analog_ec", interpretation: { ...BUILT_IN.analog_ec, title: "Second" } },
  { device_type: "analog_ph", interpretation: BUILT_IN.analog_ph },
];
const indexed = adapter.interpretationByDeviceType(catalogFixture);
assert.deepEqual(Object.keys(indexed).sort(), ["analog_ec", "analog_ph"]);
assert.equal(indexed.analog_ec.title, "First",
  "recipes sharing a device type resolve to one interpretation");

// ===========================================================================
// 5. No invented truth — the frontend states no hardware fact of its own
// ===========================================================================

const apiSource = await source("../src/api/sensorRecipes.ts");
const adapterSource = await source("../src/features/nodes/interpretation/recipeProfile.ts");
const apiCode = stripComments(apiSource);

// Types and helpers only. A hardcoded catalog entry here would be a second
// authority wearing a type annotation.
for (const [name, text] of Object.entries({ api: apiCode, adapter: stripComments(adapterSource) })) {
  assert.doesNotMatch(text, /recipe_id:\s*"/, `${name} hardcodes no recipe`);
  assert.doesNotMatch(text, /\bDFRobot\b/, `${name} names no manufacturer`);
}

// No confidence score anywhere in the provenance contract. Comments are
// stripped first: the type file explains at length WHY there is no score, and
// a keyword ban on the prose would forbid the explanation with the mistake.
assert.doesNotMatch(apiCode, /confidence/i,
  "match provenance carries a method, never an invented certainty");

// The support levels and match methods are the hub's four, not a frontend set.
assert.match(apiSource, /"standard" \| "detected_only" \| "pro" \| "unsupported"/);
assert.match(apiSource, /"auto_detected"/);
assert.match(apiSource, /"exact_reference"/);
assert.match(apiSource, /"visual_match"/);
assert.match(apiSource, /"custom"/);

// Detection capability and what discovery reports stay separate fields.
assert.match(apiSource, /detection_reported/);

// The API client hits the real endpoints — no fixture module in between.
assert.match(apiSource, /"\/sensor-recipes"/);
assert.match(apiSource, /"\/measurements"/);
assert.equal(typeof recipes.getSensorRecipes, "function");
assert.equal(typeof recipes.getMeasurements, "function");
assert.equal(typeof recipes.getRecipeConflicts, "function");

// Multi-output devices are one recipe; the helper never splits them.
assert.equal(typeof recipes.recipesForDeviceType, "function");
const multi = [
  { device_type: "bme280", recipe_id: "air_bme280_compatible" },
  { device_type: "analog_ec", recipe_id: "ec_budget_tds_analog_compatible" },
  { device_type: "analog_ec", recipe_id: "ec_bnc_k1_analog_compatible" },
];
assert.equal(recipes.recipesForDeviceType(multi, "bme280").length, 1);
assert.equal(recipes.recipesForDeviceType(multi, "analog_ec").length, 2);

console.log("Sensor recipe contract checks passed.");
