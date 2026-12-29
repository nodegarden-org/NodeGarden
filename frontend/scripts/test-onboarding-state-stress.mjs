/**
 * Onboarding state under stress — frontend contract.
 *
 * The wizard's answers live in React state; its position lives in the URL.
 * Everything asserted here is about what happens when those two disagree, or
 * when the user drives them faster than the network answers.
 *
 *   1. Refresh recovery   a URL is a request, not evidence of a filled-in form
 *   2. Apply guard        the step that WRITES checks for itself
 *   3. Rapid toggling     no duplicate physical device, whatever the sequence
 *   4. Planner races      a stale plan can never be shown for a newer selection
 *   5. Discovery refetch  seeding happens once; the user is then the authority
 *   6. Back/Forward       history cannot manufacture state that was never there
 *
 * The defect this file exists for
 * -------------------------------
 * A hard refresh on `?step=review` re-mounted the wizard with empty state and
 * left the route where it was. Review rendered with a blank Name and no
 * Garden, and its Apply button was ENABLED — the only completeness it checked
 * was the wiring plan, and an empty selection needs no plan. Pressing it
 * PATCHed the node BEFORE validating any config, so a real node's name was
 * replaced with an empty string and its system assignment cleared, and the
 * user's only clue was a config validation error about something else.
 *
 * Observed on real hardware during the onboarding qualification; characterised
 * and fixed here.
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
const fixture = async (name) => JSON.parse(
  await readFile(new URL(`../src/api/__fixtures__/${name}`, import.meta.url), "utf8"),
);
/** Prose about a rejected design is not a use of it — judge the code. */
const stripComments = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

const progress = await importModule(
  "../src/features/onboarding/onboardingProgress.ts");
const model = await importModule("../src/features/onboarding/hardwareModel.ts");
const resolve = await importModule(
  "../src/features/onboarding/hardwareResolution.ts");
const wiringKeys = await importModule("../src/hooks/useWiringPlan.ts");

const CATALOG = (await fixture("measurements.json")).items;
const RECIPES = (await fixture("sensor-recipes.json")).items;

const NODE_ID = "90723c";
const BME280_ONLY = { schema_version: 1, i2c: ["bme280"], onewire: { ds18b20: [] } };
const NO_DISCOVERY = { schema_version: 1, i2c: [], onewire: { ds18b20: [] } };

const state = (overrides = {}) => ({ ...model.INITIAL_HARDWARE_STATE, ...overrides });
const resolved = (st, discovered = NO_DISCOVERY) =>
  resolve.resolveHardware(st, CATALOG, discovered);

/** The step list the wizard builds for a plain sensor node. */
const FULL_STEPS = ["identify", "assign", "measure", "hardware", "wiring",
                    "intervals", "review", "apply"];
const NO_HARDWARE_STEPS = ["identify", "assign", "measure", "wiring",
                           "intervals", "review", "apply"];

/** Everything answered — the state a user reaches by working through. */
const COMPLETE = {
  name: "Greenhouse",
  gardenId: "g1",
  selectedMeasurements: ["air_temperature"],
  hardwareComplete: true,
  planReady: true,
  planPending: false,
};
/** What a hard refresh leaves behind: the URL, and nothing else. */
const AFTER_REFRESH = {
  name: "",
  gardenId: null,
  selectedMeasurements: [],
  hardwareComplete: false,
  planReady: false,
  planPending: false,
};

// ===========================================================================
// 1. Refresh recovery — every step, not just the one that was reported
// ===========================================================================

for (const step of FULL_STEPS) {
  const landing = progress.redirectStep(FULL_STEPS, step, AFTER_REFRESH);
  if (step === "identify") {
    assert.equal(landing, null, "the first step is always reachable");
  } else if (step === "apply") {
    assert.equal(
      landing, null,
      "apply is bound to a command id and reconstructs from hub truth",
    );
  } else {
    assert.equal(
      landing, "identify",
      `?step=${step} after a refresh must land on the earliest missing answer`,
    );
  }
}

// The route the real-hardware pass reported, spelled out.
assert.equal(
  progress.redirectStep(FULL_STEPS, "review", AFTER_REFRESH), "identify",
  "a refresh on Review must not leave the user on Review",
);
assert.deepEqual(
  progress.applyBlockers(FULL_STEPS, AFTER_REFRESH),
  ["identify", "assign", "measure", "hardware", "wiring"],
  "and Apply must name every answer it is missing",
);

// Partial recovery: the garden survives in the URL, the name never does.
assert.equal(
  progress.redirectStep(FULL_STEPS, "review",
                        { ...AFTER_REFRESH, gardenId: "g1" }),
  "identify",
  "a garden restored from the URL does not make the blank name acceptable",
);
assert.equal(
  progress.redirectStep(FULL_STEPS, "review",
                        { ...AFTER_REFRESH, name: "Greenhouse" }),
  "assign",
  "with a name but no garden, the gap is the garden",
);
assert.equal(
  progress.redirectStep(FULL_STEPS, "review",
                        { ...AFTER_REFRESH, name: "N", gardenId: "g1" }),
  "measure",
  "with name and garden, the gap is the measurement selection",
);

// A whitespace-only name is not a name.
for (const name of ["", "   ", "\t", "\n  "]) {
  assert.equal(
    progress.stepComplete("identify", { ...COMPLETE, name }), false,
    `${JSON.stringify(name)} must not count as a node name`,
  );
}

// ===========================================================================
// 2. The guard only ever sends the user backwards
// ===========================================================================

for (const step of FULL_STEPS) {
  assert.equal(
    progress.redirectStep(FULL_STEPS, step, COMPLETE), null,
    `a complete wizard must never be redirected away from ${step}`,
  );
}

// Standing on an early step with later answers missing is normal work, not a
// state to be corrected.
assert.equal(
  progress.redirectStep(FULL_STEPS, "identify", AFTER_REFRESH), null);
assert.equal(
  progress.redirectStep(FULL_STEPS, "assign",
                        { ...AFTER_REFRESH, name: "N" }), null);
assert.equal(
  progress.redirectStep(FULL_STEPS, "measure",
                        { ...AFTER_REFRESH, name: "N", gardenId: "g1" }), null);

// A step this node's flow does not contain cannot be a landing site.
assert.equal(
  progress.redirectStep(NO_HARDWARE_STEPS, "review", AFTER_REFRESH), "identify");
assert.ok(
  !progress.applyBlockers(NO_HARDWARE_STEPS, AFTER_REFRESH).includes("hardware"),
  "a flow with no hardware step is never blocked on one",
);

// ===========================================================================
// 3. A plan in flight is not a missing plan
// ===========================================================================

assert.equal(
  progress.redirectStep(FULL_STEPS, "review",
                        { ...COMPLETE, planReady: false, planPending: true }),
  null,
  "a refetching preview must not bounce the user off Review",
);
assert.equal(
  progress.redirectStep(FULL_STEPS, "review",
                        { ...COMPLETE, planReady: false, planPending: false }),
  "wiring",
  "a settled absence of a plan does send them back to the wiring step",
);
assert.deepEqual(
  progress.applyBlockers(FULL_STEPS,
                         { ...COMPLETE, planReady: false, planPending: false }),
  ["wiring"],
  "a refused plan blocks Apply, naming the step that can explain it",
);

// ===========================================================================
// 4. Apply is guarded independently of navigation
// ===========================================================================

assert.deepEqual(progress.applyBlockers(FULL_STEPS, COMPLETE), []);
assert.deepEqual(
  progress.applyBlockers(FULL_STEPS, { ...COMPLETE, name: "  " }),
  ["identify"]);
assert.deepEqual(
  progress.applyBlockers(FULL_STEPS, { ...COMPLETE, gardenId: null }),
  ["assign"]);
assert.deepEqual(
  progress.applyBlockers(FULL_STEPS, { ...COMPLETE, selectedMeasurements: [] }),
  ["measure"]);
assert.deepEqual(
  progress.applyBlockers(FULL_STEPS, { ...COMPLETE, hardwareComplete: false }),
  ["hardware"]);

// The screen that writes has to check for itself, not trust the router.
const reviewSource = await source(
  "../src/features/onboarding/steps/ReviewStep.tsx");
assert.match(reviewSource, /if \(sending\.current \|\| status !== "review" \|\| !ready \|\| !garden\) return;/);
assert.ok(reviewSource.indexOf("!ready || !garden") < reviewSource.indexOf("await submitSetup"));
const submission = await source("../src/features/onboarding/submission.ts");
assert.ok(submission.indexOf("await validateConfig") < submission.indexOf("await pushConfig"));
assert.doesNotMatch(reviewSource + submission, /patchNode|usePatchNode/);
const wizardSource = await source("../src/features/onboarding/OnboardingWizard.tsx");
const sensorJourney = await source("../src/features/onboarding/hardware/SetupSensors.tsx");
assert.match(wizardSource, /ready = confirmed && intent === capability/);
assert.match(sensorJourney, /sensorStep\(requested, draft, catalog\)/);
assert.match(sensorJourney, /requested !== step\) move\(step, true\)/);
assert.match(wizardSource, /setSearchParams\(params, \{replace\}\)/);

// ===========================================================================
// 5. Rapid toggling never manufactures a duplicate physical device
// ===========================================================================
//
// Air temperature, Humidity and Air pressure are three questions with ONE
// answer: a single BME280. Every order of ticking and unticking them has to
// converge on the same physical device set.

const MULTI = ["air_temperature", "humidity", "air_pressure"];

const subsets = [];
for (let mask = 0; mask < 8; mask += 1) {
  subsets.push(MULTI.filter((_m, index) => mask & (1 << index)));
}

for (const target of subsets) {
  // Reach the same selection by three different routes.
  const routes = [
    target,
    [...target].reverse(),
    // Tick everything, then untick what is not wanted.
    null,
  ];
  const results = [];
  for (const route of routes) {
    let st = state();
    if (route === null) {
      for (const m of MULTI) st = model.toggleMeasurement(st, m);
      for (const m of MULTI) {
        if (!target.includes(m)) st = model.toggleMeasurement(st, m);
      }
    } else {
      for (const m of route) st = model.toggleMeasurement(st, m);
    }
    const r = resolved(st, BME280_ONLY);
    results.push(JSON.stringify(r.devices.map((d) => d.recipe_id).sort()));
  }
  assert.equal(new Set(results).size, 1,
    `reaching ${JSON.stringify(target)} by different routes gave different hardware`);

  const devices = resolved(
    (() => { let st = state(); for (const m of target) st = model.toggleMeasurement(st, m); return st; })(),
    BME280_ONLY,
  ).devices;
  const bme = devices.filter((d) => d.recipe_id === "air_bme280_compatible");
  assert.ok(bme.length <= 1,
    `${JSON.stringify(target)} produced ${bme.length} BME280 instances`);
  if (target.length > 0) {
    assert.equal(bme.length, 1, "one module answers all three questions");
  }
}

// Hammering one measurement on and off must land exactly where it started.
{
  let st = state();
  const before = JSON.stringify(st);
  for (let i = 0; i < 50; i += 1) {
    st = model.toggleMeasurement(st, "soil_moisture");
  }
  assert.equal(JSON.stringify(st), before,
    "an even number of toggles must be a no-op, with no accumulated residue");

  let odd = state();
  for (let i = 0; i < 51; i += 1) {
    odd = model.toggleMeasurement(odd, "soil_moisture");
  }
  assert.deepEqual(odd.selectedMeasurements, ["soil_moisture"]);
  assert.equal(resolved(odd).devices.length, 1);
}

// Instance keys are a function of the selection, never of click order.
{
  let a = state();
  for (const m of ["soil_moisture", "water_temperature", "light"]) {
    a = model.toggleMeasurement(a, m);
  }
  let b = state();
  for (const m of ["light", "water_temperature", "soil_moisture"]) {
    b = model.toggleMeasurement(b, m);
  }
  const keysOf = (st) =>
    model.physicalInstances(st, resolved(st).devices)
      .map((i) => i.instanceKey).sort();
  assert.deepEqual(keysOf(a), keysOf(b),
    "click order must not change the instance keys the planner is asked about");
}

// ===========================================================================
// 6. The planner request is keyed so a stale plan cannot be shown
// ===========================================================================

const requestFor = (st) => model.plannerRequest({
  state: st,
  devices: resolved(st, BME280_ONLY).devices,
  recipes: RECIPES,
  standardInterval: 30,
});

{
  let selectionA = state();
  for (const m of ["air_temperature"]) selectionA = model.toggleMeasurement(selectionA, m);
  let selectionB = state();
  for (const m of ["air_temperature", "soil_moisture"]) {
    selectionB = model.toggleMeasurement(selectionB, m);
  }

  const keyA = model.plannerRequestKey(requestFor(selectionA));
  const keyB = model.plannerRequestKey(requestFor(selectionB));
  assert.notEqual(keyA, keyB,
    "two different selections must not share a cache entry");

  // The query key carries the request key, so React Query cannot hand a plan
  // computed for selection A to a component now asking about selection B.
  // That is what makes the out-of-order response in scenario 48 harmless:
  // the late answer lands in its OWN entry, which nothing is reading.
  const cacheA = wiringKeys.wiringPlanKeys.preview(NODE_ID, "bp_devkit30:reported", keyA);
  const cacheB = wiringKeys.wiringPlanKeys.preview(NODE_ID, "bp_devkit30:reported", keyB);
  assert.notDeepEqual(cacheA, cacheB);
  assert.ok(cacheA.includes(keyA) && cacheB.includes(keyB));

  // Same selection, reached differently → the SAME entry, so no refetch and no
  // flicker back to a loading state.
  let again = state();
  for (const m of ["soil_moisture", "air_temperature"]) {
    again = model.toggleMeasurement(again, m);
  }
  assert.equal(model.plannerRequestKey(requestFor(again)), keyB,
    "an equal selection must be an equal cache key, whatever order built it");

  // A changed board is a different question about the same devices.
  assert.notDeepEqual(
    wiringKeys.wiringPlanKeys.preview(NODE_ID, "bp_devkit30:reported", keyA),
    wiringKeys.wiringPlanKeys.preview(NODE_ID, "bp_firebeetle:manual", keyA),
  );
}

// A rapid burst of toggles must leave the key equal to the key for the final
// selection — never a key for something the user passed through.
{
  const sequence = ["air_temperature", "humidity", "soil_moisture",
                    "air_temperature", "light", "humidity", "light"];
  let st = state();
  for (const m of sequence) st = model.toggleMeasurement(st, m);

  let direct = state();
  for (const m of st.selectedMeasurements) {
    direct = model.toggleMeasurement(direct, m);
  }
  assert.equal(
    model.plannerRequestKey(requestFor(st)),
    model.plannerRequestKey(requestFor(direct)),
    "the key after a burst must describe the final selection only",
  );
}

// The preview query must not be able to serve a previous selection's data.
const previewCode = stripComments(await source("../src/hooks/useWiringPlan.ts"));
assert.doesNotMatch(
  previewCode, /placeholderData|keepPreviousData/,
  "keeping previous data here would render an old plan under a new selection",
);

// ===========================================================================
// 7. Discovery seeds once — refetching never overrules the user
// ===========================================================================

{
  const seed = model.measurementSeed({
    seededFor: null, nodeId: NODE_ID, catalog: CATALOG,
    discovered: BME280_ONLY,
  });
  assert.ok(seed, "a node with a detected BME must be seeded once");
  let st = state({ ...seed });
  assert.equal(st.measurementsSeededFor, NODE_ID);

  // The user deliberately drops pressure.
  st = model.toggleMeasurement(st, "air_pressure");
  assert.ok(!st.selectedMeasurements.includes("air_pressure"));
  const afterUser = JSON.stringify(st);

  // Twenty-five more discovery responses arrive. None may re-tick it.
  for (let i = 0; i < 25; i += 1) {
    const again = model.measurementSeed({
      seededFor: st.measurementsSeededFor, nodeId: NODE_ID, catalog: CATALOG,
      discovered: BME280_ONLY,
    });
    assert.equal(again, null, `discovery re-seeded on refetch ${i + 1}`);
  }
  assert.equal(JSON.stringify(st), afterUser);

  // Even a discovery report that suddenly finds nothing changes nothing.
  assert.equal(
    model.measurementSeed({
      seededFor: st.measurementsSeededFor, nodeId: NODE_ID, catalog: CATALOG,
      discovered: NO_DISCOVERY,
    }),
    null,
    "a flaky poll reporting an empty bus must not clear the user's selection",
  );

  // A DIFFERENT node is a different question, and is seeded on its own.
  assert.ok(model.measurementSeed({
    seededFor: st.measurementsSeededFor, nodeId: "other-node",
    catalog: CATALOG, discovered: BME280_ONLY,
  }));
}

// ===========================================================================
// 8. Back/Forward cannot manufacture state that was never there
// ===========================================================================
//
// The wizard step is a URL parameter, so history moves through steps. What it
// must never do is re-enter a step whose answers the user has since removed.

{
  // Forward into Review after emptying the measurement selection.
  const emptied = { ...COMPLETE, selectedMeasurements: [], hardwareComplete: false,
                    planReady: false };
  assert.equal(progress.redirectStep(FULL_STEPS, "review", emptied), "measure",
    "history must not restore a Review the current selection cannot support");
  assert.equal(progress.redirectStep(FULL_STEPS, "wiring", emptied), "measure");
  assert.equal(progress.redirectStep(FULL_STEPS, "measure", emptied), null,
    "the step where the user can fix it stays reachable");

  // Hammering back and forth is idempotent: the landing step is a function of
  // state, so repeating the journey repeats the answer.
  for (let i = 0; i < 20; i += 1) {
    assert.equal(progress.redirectStep(FULL_STEPS, "review", emptied), "measure");
  }
}

// ===========================================================================
// 9. Still no second electrical authority
// ===========================================================================

const progressCode = stripComments(await source(
  "../src/features/onboarding/onboardingProgress.ts"));
for (const forbidden of [/standard_pinout/, /pin_map/, /preferred_resources/,
                         /\bGPIO\s*\d+/, /\bgpio\b\s*[:=]\s*\d+/]) {
  assert.doesNotMatch(progressCode, forbidden,
    "the progress guard must not learn anything about pins");
}
assert.doesNotMatch(
  progressCode, /fetch\(|axios|useQuery/,
  "step completeness is a pure function of state, not a network call",
);

console.log("onboarding state stress contract OK");
