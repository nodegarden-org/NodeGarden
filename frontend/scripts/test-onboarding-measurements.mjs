/**
 * Measurement-first onboarding — frontend contract.
 *
 * What this pass is responsible for, and therefore what is asserted here:
 *
 *   1. Measurement step     the user's question, not a driver list
 *   2. Discovery seeding    once, and then the user is the authority
 *   3. Physical resolution  measurements collapse onto real devices
 *   4. Hardware questions   asked only where the catalog leaves a real choice
 *   5. Match provenance     nothing claimed that a person cannot assert
 *   6. Planner request      canonical, stable, and free of any pin
 *   7. Refusal copy         every planner error becomes something actionable
 *   8. No second authority  no GPIO, no pin map, no standard_pinout
 *
 * The catalog fixtures are SNAPSHOTS of the live hub payloads, not hand-written
 * shapes — `hub/tests/test_sensor_recipes.py` fails if they drift. The previous
 * onboarding fixture was hand-written and invented two fields the API never
 * sent, which is how a missing I2C bus went unnoticed for months.
 *
 * The plan itself is not built here. `wiring-request-devkit30.json` is the
 * canonical planner request this model produces for the acceptance scenario,
 * and `hub/tests/test_wiring_plan_api.py` runs the REAL planner against that
 * same file — so the two sides are bound by an artifact rather than by a
 * description of one.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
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
const fixture = async (name) => JSON.parse(
  await readFile(new URL(`../src/api/__fixtures__/${name}`, import.meta.url), "utf8"),
);
/** Prose about a rejected design is not a use of it — judge the code. */
const stripComments = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

const model = await importModule("../src/features/onboarding/hardwareModel.ts");
const resolve = await importModule("../src/features/onboarding/hardwareResolution.ts");
const eligibility = await importModule("../src/features/onboarding/boardEligibility.ts");
const errors = await importModule("../src/features/onboarding/plannerErrors.ts");
const wiring = await importModule("../src/api/wiringPlan.ts");
const { MeasureStep } = await importModule(
  "../src/features/onboarding/steps/MeasureStep.tsx",
);
const { HardwareStep } = await importModule(
  "../src/features/onboarding/steps/HardwareStep.tsx",
);

const CATALOG = (await fixture("measurements.json")).items;
const RECIPES = (await fixture("sensor-recipes.json")).items;
const DEVKIT = await fixture("board-profile-devkit30.json");

const NODE_ID = "90723c";
/** GET /api/nodes/90723c → discovered_hardware, as physically observed. */
const BME280_ONLY = { schema_version: 1, i2c: ["bme280"], onewire: { ds18b20: [] } };
const BMP280_ONLY = { schema_version: 1, i2c: ["bmp280"], onewire: { ds18b20: [] } };
const NO_DISCOVERY = { schema_version: 1, i2c: [], onewire: { ds18b20: [] } };

const noop = () => {};
const state = (overrides = {}) => ({ ...model.INITIAL_HARDWARE_STATE, ...overrides });
const resolved = (st, discovered = NO_DISCOVERY) =>
  resolve.resolveHardware(st, CATALOG, discovered);
const deviceIds = (resolution) => resolution.devices.map((d) => d.recipe_id).sort();

// ===========================================================================
// 1. The measurement vocabulary is the hub's
// ===========================================================================

assert.deepEqual(
  CATALOG.filter((m) => m.tier === "primary").map((m) => m.label),
  ["Air temperature", "Humidity", "Water temperature", "pH", "EC", "Light"],
  "the six primary measurements are the frozen Alpha vocabulary",
);
assert.deepEqual(
  CATALOG.filter((m) => m.tier === "show_more").map((m) => m.label),
  ["Air pressure", "Low-water switch", "Soil moisture"],
);

// ===========================================================================
// 2. Discovery seeding — once, and honestly
// ===========================================================================

const seed = (discovered, seededFor = null) =>
  model.measurementSeed({ seededFor, nodeId: NODE_ID, catalog: CATALOG, discovered });

// A BME280 is ONE chip that reports three things. Seeding only the one the old
// checklist happened to show would hide two the user already owns.
assert.deepEqual(seed(BME280_ONLY).selectedMeasurements,
  ["air_temperature", "humidity", "air_pressure"]);
assert.equal(seed(BME280_ONLY).measurementsSeededFor, NODE_ID);

// A BMP280 cannot measure humidity, so it must never seed it.
assert.deepEqual(seed(BMP280_ONLY).selectedMeasurements,
  ["air_temperature", "air_pressure"]);

// Absence is NO EVIDENCE. It seeds nothing and accuses nothing.
for (const blind of [null, NO_DISCOVERY]) {
  assert.deepEqual(seed(blind).selectedMeasurements, []);
}
// An identifier we have no recipe for is ignored, never mapped onto a
// similar-sounding one.
assert.deepEqual(
  seed({ schema_version: 1, i2c: ["bme680", "sht31"], onewire: { ds18b20: [] } })
    .selectedMeasurements,
  [],
);
// DS18B20 discovery is intentionally not implemented in Alpha. Even a
// synthetic non-empty ROM list must not become evidence while the recipe says
// the current discovery payload does not report it.
assert.deepEqual(
  seed({ schema_version: 1, i2c: [], onewire: { ds18b20: ["28ff640264013c2a"] } })
    .selectedMeasurements,
  [],
);

// Seeded once. Every later render and every discovery refetch asks again and
// is told no, which is the whole user-choice-wins boundary.
assert.equal(seed(BME280_ONLY, NODE_ID), null);
assert.equal(seed(BME280_ONLY, "other1").measurementsSeededFor, NODE_ID);
// No catalog yet → nothing to seed, and the node stays unseeded.
assert.equal(
  model.measurementSeed({ seededFor: null, nodeId: NODE_ID, catalog: null, discovered: BME280_ONLY }),
  null,
);
// No node payload yet is also not an empty discovery result. The catalog may
// win the query race, but it must wait for the node before consuming the
// one-time seed boundary.
assert.equal(
  model.measurementSeed({ seededFor: null, nodeId: NODE_ID, catalog: CATALOG, discovered: undefined }),
  null,
);

// The user removes one of the seeded measurements. A later poll reporting the
// same BME280 must not put it back.
const afterSeed = state({ ...seed(BME280_ONLY) });
const afterOverride = model.toggleMeasurement(afterSeed, "air_pressure");
assert.deepEqual(afterOverride.selectedMeasurements, ["air_temperature", "humidity"]);
assert.equal(seed(BME280_ONLY, afterOverride.measurementsSeededFor), null,
  "a discovery refetch must not re-seed over a deliberate removal");

// Undetectable hardware is selectable by hand — seven of the ten recipes can
// never be detected, and "not found" would be a lie about all of them.
const manual = ["water_temperature", "ph", "light", "soil_moisture", "water_level_switch"]
  .reduce((acc, m) => model.toggleMeasurement(acc, m), state());
assert.deepEqual(resolved(manual).unresolvable, []);

// ===========================================================================
// 3. Physical resolution — one device per physical thing
// ===========================================================================

const select = (...measurements) =>
  measurements.reduce((acc, m) => model.toggleMeasurement(acc, m), state());

// The load-bearing case: three measurements, ONE chip.
const climate = resolved(select("air_temperature", "humidity", "air_pressure"));
assert.deepEqual(deviceIds(climate), ["air_bme280_compatible"]);
assert.deepEqual(climate.devices[0].answers,
  ["air_temperature", "humidity", "air_pressure"]);
assert.deepEqual(climate.devices[0].extras, []);

// Humidity alone still resolves to the whole physical device. There is no
// humidity-only BME280, and inventing one would be inventing hardware.
const humidityOnly = resolved(select("humidity"));
assert.deepEqual(deviceIds(humidityOnly), ["air_bme280_compatible"]);
assert.deepEqual(humidityOnly.devices[0].answers, ["humidity"]);
assert.deepEqual(humidityOnly.devices[0].extras, ["air_temperature", "air_pressure"],
  "what the chip also reports is stated, not silently selected");
assert.deepEqual(humidityOnly.measurements.map((m) => m.measurement), ["humidity"],
  "the user's intent is not rewritten by what the hardware happens to do");

// A detected BMP280 is honoured for what it can do, and only that.
const detectedBmp = resolved(select("air_temperature", "air_pressure"), BMP280_ONLY);
assert.deepEqual(deviceIds(detectedBmp), ["air_bmp280_detected"]);
assert.equal(detectedBmp.devices[0].detected, true);
// ...but a BME280 wins as soon as humidity is asked for, because only it can
// deliver that, and two air sensors on one bus would collide.
assert.deepEqual(
  deviceIds(resolved(select("air_temperature", "humidity", "air_pressure"), BMP280_ONLY)),
  ["air_bme280_compatible"],
);
// Undetected, a detected_only recipe is never proposed.
assert.deepEqual(deviceIds(resolved(select("air_temperature"))), ["air_bme280_compatible"]);

// One Standard class each: resolved without a question.
const single = {
  water_temperature: "water_temp_ds18b20_3wire",
  light: "light_bh1750_compatible",
  soil_moisture: "soil_capacitive_v12_compatible",
  water_level_switch: "level_float_switch_2wire",
  ph: "ph_gravity_v2_compatible",
};
for (const [measurement, recipeId] of Object.entries(single)) {
  const one = resolved(select(measurement));
  assert.deepEqual(deviceIds(one), [recipeId], `${measurement} resolves to ${recipeId}`);
  assert.equal(one.measurements[0].status, "automatic");
  assert.equal(one.hardwareStepRequired, false,
    `${measurement} must not get a hardware question with one Standard class`);
  assert.equal(one.complete, true);
}

// EC has two qualified Standard classes and nothing implies either.
const ec = resolved(select("ec"));
assert.equal(ec.measurements[0].status, "needs_choice");
assert.deepEqual(ec.devices, []);
assert.equal(ec.complete, false);
assert.equal(ec.hardwareStepRequired, true);
assert.deepEqual(ec.openQuestions.map((q) => q.measurement), ["ec"]);
assert.deepEqual(ec.measurements[0].choices.map((c) => c.recipe_id),
  ["ec_budget_tds_analog_compatible", "ec_bnc_k1_analog_compatible"],
  "the pro-only industrial chain is never offered as a Standard choice");

const budget = resolved(model.chooseHardware(select("ec"), "ec", "ec_budget_tds_analog_compatible"));
assert.deepEqual(deviceIds(budget), ["ec_budget_tds_analog_compatible"]);
assert.equal(budget.measurements[0].status, "user_selected");
const bnc = resolved(model.chooseHardware(select("ec"), "ec", "ec_bnc_k1_analog_compatible"));
assert.deepEqual(deviceIds(bnc), ["ec_bnc_k1_analog_compatible"]);
// Answering does not make the step vanish from under the user.
assert.equal(bnc.hardwareStepRequired, true);

// A choice naming hardware Standard Mode cannot plan is ignored rather than
// obeyed — the industrial chain is `pro`, and a stale selection must not
// smuggle it in.
const industrial = resolved(
  model.chooseHardware(select("ec"), "ec", "ec_industrial_continuous_unqualified"),
);
assert.equal(industrial.measurements[0].status, "needs_choice");
assert.deepEqual(industrial.devices, []);

// Two physical instances of one recipe stay two devices.
const twoProbes = state({
  ...select("water_temperature"),
  instanceCounts: { water_temp_ds18b20_3wire: 2 },
});
const instances = model.physicalInstances(twoProbes, resolved(twoProbes).devices);
assert.deepEqual(instances.map((i) => i.instance_key),
  ["water_temp_ds18b20_3wire#1", "water_temp_ds18b20_3wire#2"]);

// ===========================================================================
// 4. Stable instance keys
// ===========================================================================

const before = select("water_temperature", "light");
const after = model.toggleMeasurement(before, "soil_moisture");
const keysOf = (st) =>
  model.physicalInstances(st, resolved(st).devices).map((i) => i.instance_key);
const beforeKeys = keysOf(before);
assert.deepEqual(beforeKeys, keysOf(before), "keys are stable across recomputation");
for (const key of beforeKeys) {
  assert.ok(keysOf(after).includes(key),
    "adding an unrelated sensor must not rename an existing instance");
}
// Selection ORDER must not reach the keys, and therefore cannot reach the
// planner's tie-break either.
assert.deepEqual(keysOf(select("light", "water_temperature")).sort(), beforeKeys.sort());

// ===========================================================================
// 5. Match provenance — only what a person can honestly assert
// ===========================================================================

const recipeById = (id) => RECIPES.find((r) => r.recipe_id === id);
const claimFor = (resolution, recipeId, reference) =>
  model.matchProvenanceClaim(
    resolution.devices.find((d) => d.recipe_id === recipeId),
    recipeById(recipeId),
    reference,
  );

// A detected BME280 is the hub's to verify: the claim carries nothing.
const detectedClimate = resolved(select("air_temperature", "humidity"), BME280_ONLY);
assert.deepEqual(claimFor(detectedClimate, "air_bme280_compatible"),
  { match_method: "auto_detected" });

// The SAME recipe, undetected, cannot claim it — the frontend has no evidence
// to forge one from.
assert.deepEqual(claimFor(resolved(select("humidity")), "air_bme280_compatible"), {
  match_method: "visual_match",
  visual_profile: recipeById("air_bme280_compatible").identification.visual_profile,
});

// Nothing that is not detected ever produces auto_detected, for any recipe.
for (const recipe of RECIPES) {
  const claim = model.matchProvenanceClaim(
    { recipe_id: recipe.recipe_id, detected: false }, recipe,
  );
  assert.notEqual(claim?.match_method, "auto_detected",
    `${recipe.recipe_id} must not be claimed as auto-detected without evidence`);
}
// A recipe the catalog says cannot be auto-detected is never claimed as such,
// even when discovery reports its device type.
const ds18b20 = recipeById("water_temp_ds18b20_3wire");
assert.equal(ds18b20.match_methods.includes("auto_detected"), false);
assert.deepEqual(
  model.matchProvenanceClaim({ recipe_id: ds18b20.recipe_id, detected: true }, ds18b20),
  { match_method: "visual_match", visual_profile: "stainless_probe_3wire" },
);

// The visual profile is the recipe's own string, never one the UI composed.
for (const recipeId of ["ph_gravity_v2_compatible", "ec_budget_tds_analog_compatible"]) {
  const claim = model.matchProvenanceClaim(
    { recipe_id: recipeId, detected: false }, recipeById(recipeId),
  );
  assert.equal(claim.match_method, "visual_match");
  assert.equal(claim.visual_profile, recipeById(recipeId).identification.visual_profile);
}
// The budget board has no qualified reference product, so exact_reference is
// not one of its methods and cannot be claimed for it.
assert.deepEqual(recipeById("ec_budget_tds_analog_compatible").match_methods,
  ["visual_match", "custom"]);
assert.equal(
  model.matchProvenanceClaim(
    { recipe_id: "ec_budget_tds_analog_compatible", detected: false },
    recipeById("ec_budget_tds_analog_compatible"),
    { manufacturer: "DFRobot", model: "Gravity analog EC (DFR0300-class, K=1)" },
  ).match_method,
  "visual_match",
  "a reference belonging to another recipe never becomes this one's evidence",
);
// The BNC chain does have one, and naming it exactly is accepted.
const bncReference = recipeById("ec_bnc_k1_analog_compatible").reference_hardware[0];
assert.deepEqual(
  model.matchProvenanceClaim(
    { recipe_id: "ec_bnc_k1_analog_compatible", detected: false },
    recipeById("ec_bnc_k1_analog_compatible"),
    { manufacturer: bncReference.manufacturer, model: bncReference.model },
  ),
  {
    match_method: "exact_reference",
    reference: { manufacturer: bncReference.manufacturer, model: bncReference.model },
  },
);
// An invented product is not evidence.
assert.equal(
  model.matchProvenanceClaim(
    { recipe_id: "ec_bnc_k1_analog_compatible", detected: false },
    recipeById("ec_bnc_k1_analog_compatible"),
    { manufacturer: "NoName", model: "EC-9000" },
  ).match_method,
  "visual_match",
);

// "Mine looks different" withdraws the measurement. It never becomes a
// Standard plan on a `custom` match.
const declined = model.declineHardware(select("ph"), "ph");
const declinedResolution = resolved(declined);
assert.deepEqual(declinedResolution.devices, []);
assert.deepEqual(declinedResolution.declined.map((d) => d.measurement), ["ph"]);
assert.equal(declinedResolution.hardwareStepRequired, true,
  "the escape hatch must land somewhere, not dead-end");
assert.equal(
  model.plannerRequest({
    state: declined, devices: declinedResolution.devices,
    recipes: RECIPES, standardInterval: 30,
  }),
  null,
  "a declined measurement produces no planner request at all",
);
// And it is reversible.
assert.deepEqual(
  deviceIds(resolved(model.reconsiderHardware(declined, "ph"))),
  ["ph_gravity_v2_compatible"],
);

// ===========================================================================
// 6. The planner request — canonical, stable, and free of any pin
// ===========================================================================

/** The §60 acceptance selection: BME280 + DS18B20 + soil + budget EC. */
const ACCEPTANCE = model.chooseHardware(
  select("air_temperature", "humidity", "air_pressure", "water_temperature",
         "soil_moisture", "ec"),
  "ec",
  "ec_budget_tds_analog_compatible",
);
const acceptanceResolution = resolved(ACCEPTANCE, BME280_ONLY);
assert.deepEqual(deviceIds(acceptanceResolution), [
  "air_bme280_compatible",
  "ec_budget_tds_analog_compatible",
  "soil_capacitive_v12_compatible",
  "water_temp_ds18b20_3wire",
], "six measurements collapse onto four physical devices");
assert.equal(acceptanceResolution.complete, true);

const request = model.plannerRequest({
  state: ACCEPTANCE,
  devices: acceptanceResolution.devices,
  recipes: RECIPES,
  standardInterval: 30,
});
assert.equal(request.devices.length, 4);
assert.equal(request.power_policy, "wired");

// The canonical request is checked in, and the hub runs the REAL planner
// against this exact file — see hub/tests/test_wiring_plan_api.py.
assert.deepEqual(request, await fixture("wiring-request-devkit30.json"),
  "the canonical planner request has changed; re-check the hub-side binding");

// Not one field of it describes a pin, a bus or a device id.
const requestJson = JSON.stringify(request);
for (const forbidden of ["pin", "gpio", "bus", "device_id", "device_type", "sda", "scl"]) {
  assert.doesNotMatch(requestJson, new RegExp(forbidden, "i"),
    `the planner request must not carry ${forbidden}`);
}
// Recipe versions come from the catalog, never from a constant.
for (const entry of request.devices) {
  assert.equal(entry.recipe_version, recipeById(entry.recipe_id).recipe_version);
}

// §65 — the same deliberate state produces the same request, whatever else
// changed around it. Rerender, catalog refetch and step navigation are all
// this function being called again.
const refetchedCatalog = JSON.parse(JSON.stringify(CATALOG));
const refetchedRecipes = JSON.parse(JSON.stringify(RECIPES));
const again = model.plannerRequest({
  state: ACCEPTANCE,
  devices: resolve.resolveHardware(ACCEPTANCE, refetchedCatalog, { ...BME280_ONLY }).devices,
  recipes: refetchedRecipes,
  standardInterval: 30,
});
assert.deepEqual(again, request, "a semantically identical refetch changes nothing");
assert.equal(model.plannerRequestKey(again), model.plannerRequestKey(request));

// Intervals are per PHYSICAL device: one BME280 read produces three readings,
// so it has one interval and cannot be given three contradictory ones.
const timed = model.plannerRequest({
  state: { ...ACCEPTANCE, instanceIntervals: { "air_bme280_compatible#1": 300 } },
  devices: acceptanceResolution.devices,
  recipes: RECIPES,
  standardInterval: 30,
});
assert.deepEqual(
  timed.devices.map((d) => [d.instance_key, d.operational_settings.interval_seconds]),
  [
    ["air_bme280_compatible#1", 300],
    ["ec_budget_tds_analog_compatible#1", 30],
    ["soil_capacitive_v12_compatible#1", 30],
    ["water_temp_ds18b20_3wire#1", 30],
  ],
);

// ===========================================================================
// 7. Board eligibility, before any hardware question
// ===========================================================================

assert.deepEqual(
  eligibility.boardGate({ identitySource: "unknown", profile: DEVKIT, profileLoading: false }),
  { state: "identity_required", boardProfileId: "bp_devkit30" },
  "a stale profile id on an unestablished board is not evidence of the board",
);
assert.equal(
  eligibility.boardGate({ identitySource: null, profile: null, profileLoading: false }).state,
  "identity_required",
);
assert.equal(
  eligibility.boardGate({ identitySource: "reported", profile: DEVKIT, profileLoading: false }).state,
  "ok",
);
const camProfile = {
  ...DEVKIT,
  display_name: "ESP32-CAM AI-Thinker",
  standard_planning: {
    enabled: false,
    reason: "board_resources_reserved",
    note: "The camera bus, microSD slot and console occupy nearly every exposed GPIO.",
  },
};
const camGate = eligibility.boardGate({
  identitySource: "reported", profile: camProfile, profileLoading: false,
});
assert.equal(camGate.state, "not_plannable");
assert.equal(camGate.reason, "board_resources_reserved");

// ===========================================================================
// 8. Refusals become something the user can act on
// ===========================================================================

// Every code in the union has copy. An unmapped refusal is a blank screen.
const codeType = (await source("../src/api/wiringPlan.ts"))
  .match(/export type PlannerErrorCode =([\s\S]*?);/)[1];
const declaredCodes = [...codeType.matchAll(/"([a-z0-9_]+)"/g)].map((m) => m[1]);
assert.deepEqual([...wiring.PLANNER_ERROR_CODES].sort(), declaredCodes.sort(),
  "PLANNER_ERROR_CODES and the type union have drifted apart");

for (const code of wiring.PLANNER_ERROR_CODES) {
  const problem = errors.plannerProblem(
    { code, message: "raw hub message", context: {} }, [],
  );
  assert.ok(problem.title.length > 0 && problem.body.length > 0, `${code} has copy`);
  assert.equal(problem.detail, "raw hub message",
    "the hub's own wording is preserved for disclosure");
  for (const jargon of [/GPIO/, /ADC/i, /I2C/, /OneWire/i, /recipe/i, /resource/i,
                        /device_type/, /allocation/i, /provenance/i]) {
    assert.doesNotMatch(`${problem.title} ${problem.body}`, jargon,
      `${code} copy leaks developer vocabulary: ${jargon}`);
  }
}

// The pH + conductivity case, turned into a real choice.
const conflict = errors.plannerProblem(
  {
    code: "recipe_compatibility_conflict",
    message: "Conductivity excitation couples into a high-impedance pH electrode…",
    context: {
      instances: ["ec-1", "ph-1"],
      recipes: ["ec_budget_tds_analog_compatible", "ph_gravity_v2_compatible"],
      reason_code: "shared_water_interference",
      declared_by: "ph_gravity_v2_compatible",
    },
  },
  resolved(
    model.chooseHardware(select("ph", "ec"), "ec", "ec_budget_tds_analog_compatible"),
  ).measurements,
);
assert.match(conflict.title, /interfere/i);
assert.doesNotMatch(conflict.title + conflict.body, /Invalid sensor combination/i);
assert.deepEqual(
  conflict.remedies.filter((r) => r.kind === "drop_measurement")
    .map((r) => [r.measurement, r.label]),
  [["ph", "Remove ph"], ["ec", "Remove ec"]],
  "the way out is named in the user's own measurements",
);
assert.match(conflict.body, /separate nodes/);

// Exhaustion explains the board, not the allocator.
const exhausted = errors.plannerProblem({
  code: "resource_exhausted",
  message: "this board cannot host 8 devices needing adc_input; 6 suitable pins exist",
  context: { resource: "adc_input", requested: 8, available: 6 },
}, []);
assert.match(exhausted.body, /room for 6 of this kind, and 8 were asked for/);
assert.doesNotMatch(exhausted.title + exhausted.body, /adc_input|exhaust/i);

// Custom hardware is refused truthfully, and the way out is another type.
const custom = errors.plannerProblem(
  { code: "custom_hardware_requires_pro", message: "…", context: {} }, [],
);
assert.match(custom.title, /can't create a guided wiring plan for this hardware yet/);
assert.deepEqual(custom.remedies.map((r) => r.kind), ["hardware", "measurements"]);

// An unknown board is a board question, not a sensor question.
assert.deepEqual(
  errors.plannerProblem({ code: "board_identity_required", message: "…", context: {} }, [])
    .remedies.map((r) => r.kind),
  ["board"],
);

// A refusal body is recognised only when it really is one — a field validation
// error must not be read as a planner refusal.
const { ApiClientError } = await importModule("../src/api/client.ts");
assert.equal(wiring.plannerRefusal(new Error("nope")), null);
assert.equal(
  wiring.plannerRefusal(new ApiClientError({
    kind: "validation", status: 422, message: "Validation failed",
    fieldErrors: [{ field: "devices.ph_1.pin", code: "pin_conflict", message: "…" }],
  })),
  null,
);
assert.deepEqual(
  wiring.plannerRefusal(new ApiClientError({
    kind: "validation", status: 422, message: "Validation failed",
    fieldErrors: [{ code: "resource_exhausted", message: "m", context: { requested: 8 } }],
  })),
  [{ code: "resource_exhausted", message: "m", context: { requested: 8 } }],
);

// ===========================================================================
// 9. The Measurement step, rendered
// ===========================================================================

function renderMeasure(st, { discovered = NO_DISCOVERY, gate = { state: "ok", profile: DEVKIT } } = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderToStaticMarkup(
    React.createElement(
      QueryClientProvider,
      { client: queryClient },
      React.createElement(MeasureStep, {
        nodeId: NODE_ID,
        state: st,
        onUpdate: noop,
        catalog: CATALOG,
        catalogLoading: false,
        recipes: RECIPES,
        resolution: resolved(st, discovered),
        discovered,
        gate,
        onNext: noop,
        onBack: noop,
      }),
    ),
  );
}

/** Every measurement checkbox, in catalog order. */
function measurementRows(markup) {
  return markup.split('<label class="ob-measure-item').slice(1).map((chunk) => ({
    label: /<span class="ob-measure-label">([^<]*)/.exec(chunk)?.[1] ?? "",
    checked: / checked=""/.test(chunk),
    isCheckbox: /type="checkbox"/.test(chunk),
  }));
}

const empty = renderMeasure(state());
assert.match(empty, /<h2>What do you want to measure\?<\/h2>/);
const rows = measurementRows(empty);
assert.deepEqual(rows.map((r) => r.label), [
  "Air temperature", "Humidity", "Water temperature", "pH", "EC", "Light",
  "Air pressure", "Low-water switch", "Soil moisture",
]);
assert.deepEqual(rows.map((r) => r.checked), new Array(9).fill(false));
// Real checkboxes: reachable by Tab, toggled by Space, self-announcing.
assert.ok(rows.every((r) => r.isCheckbox), "measurements are native checkboxes");

// Show more is a real disclosure with its state exposed, and it starts closed.
assert.match(empty, /aria-expanded="false"[^>]*aria-controls="ob-measure-more"/);
assert.match(empty, /<div id="ob-measure-more" hidden=""/);

// A selected secondary measurement must be discoverable, never invisible
// inside a collapsed region.
const withSoil = renderMeasure(select("soil_moisture"));
assert.match(withSoil, /aria-expanded="true"/);
assert.doesNotMatch(withSoil, /<div id="ob-measure-more" hidden=""/);

// Seeded from a detected BME280: three boxes ticked, one device, said plainly.
const seeded = renderMeasure(state(seed(BME280_ONLY)), { discovered: BME280_ONLY });
assert.deepEqual(measurementRows(seeded).filter((r) => r.checked).map((r) => r.label),
  ["Air temperature", "Humidity", "Air pressure"]);
assert.match(seeded, /<span class="ob-device-detected">Detected<\/span>/);
assert.match(seeded, /Air climate sensor/);
assert.equal((seeded.match(/ob-summary-item/g) ?? []).length, 1,
  "three measurements are one physical device, shown once");

// The multi-output sentence, on the honest side of the line.
const humidityMarkup = renderMeasure(select("humidity"));
assert.match(humidityMarkup,
  /This sensor also measures air temperature and air pressure\./);
assert.deepEqual(measurementRows(humidityMarkup).filter((r) => r.checked).map((r) => r.label),
  ["Humidity"], "the extras are described, not silently ticked");

// The happy path names no driver, no pin and no bus.
const happyPath = renderMeasure(
  select("air_temperature", "humidity", "water_temperature", "light", "soil_moisture"),
);
// Closed <details> content is progressive disclosure, not primary-path text.
const visibleText = happyPath
  .replace(/<details[\s\S]*?<\/details>/g, " ")
  .replace(/<[^>]+>/g, " ");
for (const jargon of [/GPIO/, /\bADC\b/, /\bI2C\b/, /OneWire/i, /bme280/i, /ds18b20/i,
                      /bh1750/i, /analog_/, /device_type/, /recipe/i, /driver/i,
                      /\bpin\b/i]) {
  assert.doesNotMatch(visibleText, jargon, `measurement step leaks ${jargon}`);
}

// Board gates replace the question entirely — nobody picks soil on a board
// that cannot carry it.
const camMarkup = renderMeasure(state(), { gate: camGate });
assert.match(camMarkup, /Guided sensor wiring is not available for this board yet/);
assert.doesNotMatch(camMarkup, /ob-measure-item/);
assert.match(camMarkup, /Continue without sensors/,
  "a camera node can still be named, assigned and configured");

const unknownMarkup = renderMeasure(state(), {
  gate: { state: "identity_required", boardProfileId: "bp_devkit30" },
});
assert.match(unknownMarkup, /Confirm your board first/);
assert.doesNotMatch(unknownMarkup, /ob-measure-item/);
assert.doesNotMatch(unknownMarkup, /Continue without sensors/,
  "there is nothing to continue to until the board is established");

// ===========================================================================
// 10. The Hardware step, rendered
// ===========================================================================

function renderHardware(st) {
  return renderToStaticMarkup(React.createElement(HardwareStep, {
    state: st,
    onUpdate: noop,
    recipes: RECIPES,
    resolution: resolved(st),
    onNext: noop,
    onBack: noop,
  }));
}

const ecMarkup = renderHardware(select("ec"));
assert.match(ecMarkup, /Which ec sensor are you using\?/i);
// Radios, one group: arrow keys move, Space selects, the state is on the
// control and not only in a colour.
assert.equal((ecMarkup.match(/type="radio"/g) ?? []).length, 2);
assert.match(ecMarkup, /EC probe \(budget\)/);
assert.match(ecMarkup, /EC probe \(BNC\)/);
// The decision is made on what the thing looks like.
assert.match(ecMarkup, /two parallel metal pins inside a plastic sleeve/);
assert.match(ecMarkup, /BNC socket and a three-wire lead/);
// The vocabulary a catalogue would lead with stays out of the decision.
const ecDecisionText = ecMarkup
  .split("<details")[0].replace(/<[^>]+>/g, " ");
for (const jargon of [/TDS factor/i, /K-?value/i, /cubic/i, /analog_ec/, /GPIO/]) {
  assert.doesNotMatch(ecDecisionText, jargon, `EC cards leak ${jargon}`);
}
// The industrial chain is not a Standard card.
assert.doesNotMatch(ecMarkup, /EC probe \(industrial\)/);
assert.match(ecMarkup, /Mine looks different/);

// pH gets no family-choice screen: one Standard class is not a question.
assert.equal(resolved(select("ph")).hardwareStepRequired, false);
// ...but the confirmation lives with the selection, escape hatch included.
const phMarkup = renderMeasure(select("ph"));
assert.match(phMarkup, /Hardware details/);
assert.match(phMarkup, /BNC socket/);
assert.match(phMarkup, /Mine looks different/);
assert.match(phMarkup, /Tested reference/);
assert.match(phMarkup, /you do not\s*need this exact one/,
  "an unbranded clone is a first-class match, not a compromise");
assert.doesNotMatch(phMarkup, /Detected DFRobot/);

// The dead end explains itself and offers two real ways out.
const declinedMarkup = renderHardware(model.declineHardware(select("ph"), "ph"));
assert.match(declinedMarkup, /NodeGarden can(?:'|&#x27;)t create a guided wiring plan for this hardware yet/);
assert.match(declinedMarkup, /Look at the supported types again/);
assert.match(declinedMarkup, /Leave ph out for now/);
assert.match(declinedMarkup, /disabled=""/, "a declined sensor blocks the step until resolved");

// ===========================================================================
// 11. No second wiring authority
// ===========================================================================

const NEW_PATH = [
  "../src/features/onboarding/hardwareModel.ts",
  "../src/features/onboarding/hardwareResolution.ts",
  "../src/features/onboarding/boardEligibility.ts",
  "../src/features/onboarding/plannerErrors.ts",
  "../src/features/onboarding/HardwareDetails.tsx",
  "../src/features/onboarding/BoardGateNotice.tsx",
  "../src/features/onboarding/steps/MeasureStep.tsx",
  "../src/features/onboarding/steps/HardwareStep.tsx",
  "../src/features/onboarding/steps/WiringPlanStep.tsx",
  "../src/features/onboarding/OnboardingWizard.tsx",
  "../src/lib/configBuilder.ts",
];
for (const path of NEW_PATH) {
  const code = stripComments(await source(path));
  assert.doesNotMatch(code, /standard_pinout/, `${path} reads the retired pin table`);
  assert.doesNotMatch(code, /pin_map|preferred_resources/, `${path} reads board pins`);
  assert.doesNotMatch(code, /\bgpio\b/i, `${path} names a GPIO`);
  assert.doesNotMatch(code, /i2c_sda_pin|i2c_scl_pin/, `${path} allocates a bus`);
  assert.doesNotMatch(code, /"bme280"|"ds18b20"|"analog_ph"|"analog_ec"|"bh1750"/,
    `${path} carries a device-type table`);
}

// The legacy checklist and its projections are gone, not merely bypassed.
for (const gone of [
  "../src/features/onboarding/steps/PinConfigStep.tsx",
  "../src/features/onboarding/steps/PowerStep.tsx",
  "../src/features/onboarding/sensorDiscovery.ts",
]) {
  let missing = false;
  try {
    await source(gone);
  } catch {
    missing = true;
  }
  assert.ok(missing, `${gone} is replaced by the measurement-first path`);
}

const wizardSource = await source("../src/features/onboarding/OnboardingWizard.tsx");
// One automatic pin authority. The wizard hands the plan on; it never edits it.
const planSource = await source("../src/features/onboarding/hardware/setupPlan.ts");
assert.match(planSource, /await previewWiringPlan/);
assert.doesNotMatch(stripComments(wizardSource + planSource), /config_devices|resolved_terminals/);
assert.match(await source("../src/features/onboarding/setupDraft.ts"), /gate\.state === "ok"[\s\S]*return "measure"/);
assert.match(wizardSource, /ready = confirmed && intent === capability/);
// Alpha is wired-only: no power question, and no battery path to expand.
assert.doesNotMatch(stripComments(wizardSource), /"battery"|"backup"/);
// The step union lives with the completeness rules that read it, so a step
// cannot be added without someone stating what finishing it means.
const progressSource = await source(
  "../src/features/onboarding/onboardingProgress.ts");
const stepUnion = progressSource.match(/export type Step =([\s\S]*?);/)[1];
assert.doesNotMatch(stepUnion, /"power"|"pins"/);
assert.match(stepUnion, /"measure"[\s\S]*"hardware"[\s\S]*"wiring"/,
  "measurements come before hardware, which comes before wiring");

// Browser Back moves between steps instead of leaving the wizard, and the step
// is deliberately excluded from the garden/system context identity.
assert.match(wizardSource, /params\.set\("step", next\)/);
assert.match(wizardSource, /for \(const key of \["garden_id","system_id"\]\)/);

const builderSource = stripComments(await source("../src/lib/configBuilder.ts"));
assert.match(builderSource, /wiring_request/);
assert.match(builderSource, /devices: \{\}/,
  "the hub owns the device map on the planner path");

const reviewSource = stripComments(await source(
  "../src/features/onboarding/steps/ReviewStep.tsx",
));
assert.match(reviewSource, /devices\?\.length && catalog && plan[\s\S]*wiring\.reviewComplete/,
  "a sensor config cannot be applied before its current real preview is ready");
const wiringStepSource = await source(
  "../src/features/onboarding/steps/WiringPlanStep.tsx",
);
assert.match(wiringStepSource, /role="alert"/);
assert.match(wiringStepSource, /errorFocus\.current\?\.focus\(\)/,
  "planner errors are announced and focused");

console.log("Measurement-first onboarding contract checks passed.");
