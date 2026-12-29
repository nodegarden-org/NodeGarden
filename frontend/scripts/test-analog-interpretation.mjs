/**
 * Analog truth & sensor interpretation — frontend contract.
 *
 * Covers, in one place, the invariants this pass exists to protect:
 *
 *   1. EC unit contract        UI mS/cm ⇄ API µS/cm, no 1000× ambiguity
 *   2. Analog anchor contract  v_min/v_max are RAW ADC counts, never volts
 *   3. Node Detail truth       raw is shown as raw, never as pH/EC/%
 *   4. Generic wizard core     one state machine, three sensor variants
 *   5. Onboarding              no calibration step, no id-substring inference
 *
 * Section 4 exercises state transitions, not markup snapshots: the same
 * component is driven through prepare → capture → capture → review → result
 * for pH, EC and Soil, asserting what each transition allows.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
// Components pull their stylesheets in; the node-side runner has no CSS
// pipeline, so side-effect CSS imports resolve to an empty module.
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
/** Prose about a removed helper is not a use of it — judge the code. */
const stripComments = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "")
  .replace(/\{\/\*[\s\S]*?\*\/\}/g, "");

const ec = await importModule("../src/lib/ecUnits.ts");
const analog = await importModule("../src/lib/analog.ts");
const configBuilder = await importModule("../src/lib/configBuilder.ts");
const model = await importModule("../src/features/nodes/interpretation/interpretationModel.ts");
const profiles = await importModule("../src/features/nodes/interpretation/sensorProfiles.ts");
const wizard = await importModule("../src/features/nodes/interpretation/InterpretationWizard.tsx");
const presentation = await importModule("../src/features/nodes/nodeDetailPresentation.ts");

// ===========================================================================
// 1. EC unit contract — canonical µS/cm, display mS/cm
// ===========================================================================

assert.equal(ec.EC_CANONICAL_UNIT, "µS/cm");
assert.equal(ec.EC_DISPLAY_UNIT, "mS/cm");

// UI 1.413 mS/cm → API 1413 µS/cm
assert.equal(ec.ecDisplayToCanonical(1.413), 1413);
// UI custom 1.72 mS/cm → API 1720 µS/cm (and not 1719.9999999999998)
assert.equal(ec.ecDisplayToCanonical(1.72), 1720);
// API 1720 µS/cm → UI 1.72 mS/cm
assert.equal(ec.ecCanonicalToDisplay(1720), 1.72);
assert.equal(ec.formatEcDisplay(1720), "1.72");
assert.equal(ec.formatEcDisplay(1413), "1.413");
assert.equal(ec.formatEcDisplay(2760), "2.76");

// Round trip in both directions for every preset and a custom value.
for (const canonical of [...ec.EC_REFERENCE_PRESETS_CANONICAL, 1720, 500, 12880]) {
  assert.equal(
    ec.ecDisplayToCanonical(ec.ecCanonicalToDisplay(canonical)),
    canonical,
    `EC round trip is lossless for ${canonical} µS/cm`,
  );
}

// Recommended presets are the hydroponic pair, in canonical units.
assert.deepEqual([...ec.EC_REFERENCE_PRESETS_CANONICAL], [1413, 2760]);
assert.ok(
  !ec.EC_REFERENCE_PRESETS_CANONICAL.includes(12880),
  "12.88 mS/cm is a seawater standard, not a normal hydroponic preset",
);

// The EC reference control converts before anything leaves the UI.
const ecSpec = profiles.EC_REFERENCE;
assert.equal(ecSpec.displayUnit, "mS/cm");
assert.equal(ecSpec.canonicalUnit, "µS/cm");
assert.equal(ecSpec.toCanonical(1.413), 1413);
assert.equal(ecSpec.allowCustom, true);
assert.deepEqual(ecSpec.presets, [1413, 2760]);

const ecValid = model.validateReferenceInput("1.72", ecSpec, null);
assert.equal(ecValid.ok, true);
assert.equal(ecValid.canonical, 1720, "a typed display value never escapes as canonical");
assert.equal(model.validateReferenceInput("1.413", ecSpec, 1413).ok, false, "duplicate reference is rejected after conversion");
assert.equal(model.validateReferenceInput("", ecSpec, null).reason, "empty");
assert.equal(model.validateReferenceInput("abc", ecSpec, null).reason, "not_a_number");

// pH is dimensionless: display == canonical, no scaling factor anywhere.
const phSpec = profiles.PH_REFERENCE;
assert.equal(phSpec.displayUnit, "pH");
assert.equal(phSpec.canonicalUnit, "pH");
assert.equal(phSpec.toCanonical(7), 7);
assert.deepEqual(phSpec.presets, [4, 7, 10]);

// The user is never asked where a trusted number came from.
const profilesSource = await source("../src/features/nodes/interpretation/sensorProfiles.ts");
assert.doesNotMatch(
  profilesSource,
  /handheld meter vs|calibration source|source of (the )?reference/i,
  "no handheld-vs-solution decision step exists",
);
assert.match(ecSpec.helper, /handheld EC meter/, "one control covers both sources in helper copy");

// ===========================================================================
// 2. Analog anchor contract — v_min/v_max are RAW ADC counts
// ===========================================================================

assert.equal(analog.ADC_MAX, 4095);
assert.equal(analog.rawToVolts, undefined, "the volts conversion helper is gone");
assert.equal(analog.buildAnalogParams, undefined, "no frontend path builds scaling params");

assert.equal(analog.isRawAdcAnchor(2311), true);
assert.equal(analog.isRawAdcAnchor(0), true);
assert.equal(analog.isRawAdcAnchor(4095), true);
assert.equal(analog.isRawAdcAnchor(4096), false);
// The exact regression: a volts value is not a raw anchor.
assert.equal(analog.isRawAdcAnchor(1.863), false, "volts must never be accepted as a raw anchor");
assert.equal(analog.isRawAdcAnchor(3.3), false);

const analogSource = await source("../src/lib/analog.ts");
const builderSource = await source("../src/lib/configBuilder.ts");
const measureStepSource = await source("../src/features/onboarding/steps/MeasureStep.tsx");
const hardwareStepSource = await source("../src/features/onboarding/steps/HardwareStep.tsx");
for (const [name, text] of [["analog.ts", analogSource], ["configBuilder.ts", builderSource], ["MeasureStep.tsx", measureStepSource], ["HardwareStep.tsx", hardwareStepSource]]) {
  assert.doesNotMatch(stripComments(text), /rawToVolts|ADC_VREF|3\.3/, `${name} performs no raw→volts conversion`);
}

// Onboarding sends physical recipe instances to the planner, never locally
// authored analog config entries. No converted value can reach v_min/v_max by
// that path because the request has no scaling-parameter field at all.
const WIZARD_DATA = {
  name: "Bed", gardenId: "g1", gardenName: "G", gardenWasDormantAtSelection: false,
  systemId: null, systemName: null, powerPolicy: "wired",
  hardware: {
    selectedMeasurements: ["ph", "ec", "soil_moisture"],
    measurementsSeededFor: "90723c",
    hardwareChoices: { ec: "ec_budget_tds_analog_compatible" },
    declinedMeasurements: [], instanceCounts: {}, instanceIntervals: {},
  },
  intervalMode: "standard", standardInterval: 30,
  snapshotResolution: "uxga", storageMode: "hub", snapshotInterval: 900, streamResolution: "vga",
};
const WIRING_REQUEST = {
  devices: [
    { instance_key: "ph_gravity_v2_compatible#1", recipe_id: "ph_gravity_v2_compatible", recipe_version: 1, match_provenance: { match_method: "visual_match", visual_profile: "small_bnc_analog_ph_board" }, operational_settings: { interval_seconds: 30 } },
    { instance_key: "ec_budget_tds_analog_compatible#1", recipe_id: "ec_budget_tds_analog_compatible", recipe_version: 1, match_provenance: { match_method: "visual_match", visual_profile: "small_analog_conductivity_board" }, operational_settings: { interval_seconds: 30 } },
    { instance_key: "soil_capacitive_v12_compatible#1", recipe_id: "soil_capacitive_v12_compatible", recipe_version: 1, match_provenance: { match_method: "visual_match", visual_profile: "capacitive_soil_pcb_v12" }, operational_settings: { interval_seconds: 30 } },
  ],
  power_policy: "wired", preserve_existing: true,
};
const payload = configBuilder.buildConfigPayload(WIZARD_DATA, false, WIRING_REQUEST);
assert.deepEqual(payload.devices, {}, "the frontend authors no analog device map");
assert.deepEqual(payload.intervals, {}, "the frontend authors no analog interval map");
assert.deepEqual(payload.wiring_request, WIRING_REQUEST, "the planner request is retained unchanged");
assert.doesNotMatch(JSON.stringify(payload), /v_min|v_max/, "onboarding emits no scaling anchors at all");

// ===========================================================================
// 3. Node Detail truth — raw is evidence, never a semantic value
// ===========================================================================

const measurement = (overrides = {}) => ({
  device_id: "ph_1", measurement_id: "ph_1", display_name: "pH", unit: "pH",
  semantic_type: "acidity", state: "ok", interpretation: "READY",
  semantically_assessable: true, has_reported: true,
  last_reported_at: "2026-08-16T10:00:00Z", order: 0,
  latest: { timestamp: "2026-08-16T10:00:00Z", value: 6.12, raw: 1723, uncalibrated: false, unscaled: false, runtime_mode: "continuous" },
  error: null, active_calibration: null, calibration_workflow: null,
  ...overrides,
});

const ready = presentation.presentInterpretation(measurement());
assert.equal(ready.showsSemanticValue, true);
assert.equal(ready.placeholder, null);

const uncalibrated = measurement({
  interpretation: "CALIBRATION_REQUIRED", semantically_assessable: false,
  latest: { timestamp: "2026-08-16T10:00:00Z", value: null, raw: 1723, uncalibrated: true, unscaled: false, runtime_mode: "continuous" },
});
const uncalibratedView = presentation.presentInterpretation(uncalibrated);
assert.equal(uncalibratedView.showsSemanticValue, false, "no number is rendered in pH");
assert.equal(uncalibratedView.placeholder, "Calibration required");
assert.equal(uncalibratedView.rawEvidence, "1723 ADC", "raw evidence is labelled as ADC counts");
assert.equal(uncalibratedView.actionLabel, "Calibrate");

const unscaled = measurement({
  device_id: "soil_1", measurement_id: "soil_1", display_name: "Soil moisture",
  unit: null, semantic_type: "moisture",
  interpretation: "SCALING_REQUIRED", semantically_assessable: false,
  latest: { timestamp: "2026-08-16T10:00:00Z", value: null, raw: 2311, uncalibrated: false, unscaled: true, runtime_mode: "continuous" },
});
const unscaledView = presentation.presentInterpretation(unscaled);
assert.equal(unscaledView.placeholder, "Set moisture range");
assert.equal(unscaledView.rawEvidence, "2311 ADC");
assert.equal(unscaledView.actionLabel, "Set range");

// Uninterpreted ADC evidence cannot supply a semantic value. The action
// verdict can still retain an independent OPEN episode.
const uncalibratedTechnical = presentation.presentReadingTechnicalState(uncalibrated);
assert.equal(uncalibratedTechnical.valueKind, "none", "no value is presented at all");
assert.equal(uncalibratedTechnical.label, "Calibration required");
const rawReading = (open) => presentation.presentReading({
  ...uncalibrated,
  living: {
    status: open ? "red" : "neutral", reason: open ? "open_alert" : "uninterpreted",
    message: open ? "Open pH alert." : "Calibration required.", open_alert_count: open ? 1 : 0,
    data_gap: open ? "Calibration required." : null, node_id: "n1", measurement_id: "ph_1",
  },
  open_episodes: open ? [
    { node_id: "n1", measurement_id: "ph_1", lifecycle_status: "open", trigger_value: 4.5, severity: "critical" },
  ] : [],
}, "n1", true);
assert.equal(rawReading(false).verdict.label, "Not assessed");
assert.equal(rawReading(true).verdict.label, "Critical");
assert.equal(rawReading(true).episodes[0].trigger_value, 4.5);
assert.equal(rawReading(true).technical.label, "Calibration required");
assert.equal(rawReading(true).valueKind, "none", "neither raw ADC nor alert trigger may be presented as a pH reading");

// A read failure still outranks the interpretation notice: broken hardware is
// the more useful thing to say.
const failedUncalibrated = presentation.presentReadingTechnicalState(measurement({
  interpretation: "CALIBRATION_REQUIRED", semantically_assessable: false, state: "failed",
  error: { code: "read_failed", message: "Probe read failed.", occurred_at: "2026-08-16T10:00:00Z" },
  latest: null,
}));
assert.equal(failedUncalibrated.label, "Reading failed");

// No interpreted history is charted under a semantic unit.
assert.equal(presentation.numericHistoryApplies(measurement()), true);
assert.equal(presentation.numericHistoryApplies(uncalibrated), false);
assert.equal(presentation.numericHistoryApplies(unscaled), false);

// ===========================================================================
// 4. Generic wizard core — one state machine, three sensor variants
// ===========================================================================

const phProfile = profiles.interpretationProfile("analog_ph");
const ecProfile = profiles.interpretationProfile("analog_ec");
const soilProfile = profiles.interpretationProfile("analog_soil");
const genericProfile = profiles.interpretationProfile("generic_analog");
for (const [name, profile] of Object.entries({ phProfile, ecProfile, soilProfile, genericProfile })) {
  assert.ok(profile, `${name} exists`);
  assert.equal(profile.points.length, 2, `${name} captures exactly two references`);
}

// Product terminology differs; the interaction does not.
assert.equal(phProfile.mode, "calibration");
assert.equal(ecProfile.mode, "calibration");
assert.equal(soilProfile.mode, "scaling");
assert.match(phProfile.title, /Calibrate/);
assert.match(soilProfile.title, /Set moisture range/);
assert.doesNotMatch(soilProfile.title, /Calibrat/i);
// Soil references are FIXED anchors — the user never types 0 or 100.
assert.equal(soilProfile.reference, null);
assert.deepEqual(soilProfile.points.map((p) => p.fixedValue), [0, 100]);
assert.deepEqual(soilProfile.trailLabels, ["Dry reference", "Wet reference"]);
for (const point of soilProfile.points) {
  assert.doesNotMatch(point.instruction, /v_min|v_max|ADC|anchor/i, "soil wording stays physical");
}
// pH/EC take a user-supplied reference.
assert.equal(phProfile.reference.canonicalUnit, "pH");
assert.equal(ecProfile.reference.canonicalUnit, "µS/cm");

// -- Phase progression, shared by all three ---------------------------------
assert.equal(model.derivePhase({ started: false, capturedCount: 0, applied: false }), "prepare");
assert.equal(model.derivePhase({ started: true, capturedCount: 0, applied: false }), "point1");
assert.equal(model.derivePhase({ started: true, capturedCount: 1, applied: false }), "point2");
assert.equal(model.derivePhase({ started: true, capturedCount: 2, applied: false }), "review");
assert.equal(model.derivePhase({ started: true, capturedCount: 2, applied: true }), "result");
assert.equal(model.derivePhase({ started: false, capturedCount: 0, applied: true }), "result");
assert.equal(model.activePointIndex("point1"), 0);
assert.equal(model.activePointIndex("point2"), 1);
assert.equal(model.activePointIndex("review"), null);

// -- Live signal: settle → Stable, for both backends ------------------------
const settling = model.calibrationSignal({
  raw: 1723, streaming: true, isStable: false, samples: 3, driftPercent: 4.2, stddev: 12, timedOut: false,
});
assert.equal(settling.state, "settling");
const stable = model.calibrationSignal({
  raw: 1723, streaming: true, isStable: true, samples: 12, driftPercent: 0.2, stddev: 1.1, timedOut: false,
});
assert.equal(stable.state, "stable");
assert.match(stable.message, /Stable/);
assert.equal(
  model.calibrationSignal({ raw: null, streaming: false, isStable: false, samples: 0, driftPercent: null, stddev: null, timedOut: false }).state,
  "waiting",
);
assert.ok(
  model.calibrationSignal({ raw: 1723, streaming: true, isStable: false, samples: 40, driftPercent: 9, stddev: 30, timedOut: true }).warning,
  "a probe that will not settle is called out",
);
// Scaling reuses the same three states against reading freshness.
assert.equal(model.scalingSignal({ raw: null, ageSeconds: null, maxAgeSeconds: 60 }).state, "waiting");
assert.equal(model.scalingSignal({ raw: 2311, ageSeconds: 12, maxAgeSeconds: 60 }).state, "stable");
const staleSignal = model.scalingSignal({ raw: 2311, ageSeconds: 300, maxAgeSeconds: 60 });
assert.equal(staleSignal.state, "settling");
assert.ok(staleSignal.warning);

// -- Capture is gated on stability first ------------------------------------
assert.equal(model.canCapture({ signal: stable, referenceReady: true, busy: false }), true);
assert.equal(model.canCapture({ signal: settling, referenceReady: true, busy: false }), false, "capture is locked while settling");
assert.equal(model.canCapture({ signal: stable, referenceReady: false, busy: false }), false);
assert.equal(model.canCapture({ signal: stable, referenceReady: true, busy: true }), false);

// -- Fit preview rejects a signal that did not move --------------------------
assert.equal(model.previewFit({ referenceValue: 4, raw: 1200, stddev: 0 }, { referenceValue: 7, raw: 2000, stddev: 0 }).valid, true);
assert.equal(model.previewFit({ referenceValue: 4, raw: 1800, stddev: 0 }, { referenceValue: 7, raw: 1800, stddev: 0 }).valid, false);

// -- Drive the real component through every variant --------------------------
const noop = () => {};
const baseAdapter = (overrides = {}) => ({
  loading: false, loadError: false, retry: noop, availability: { availability: "immediate", reason_code: null, reason_message: null },
  blockers: [], started: false, signal: model.WAITING_SIGNAL, points: [], result: null,
  busy: { start: false, capture: false, apply: false },
  errors: { start: null, capture: null, apply: null },
  start: noop, capture: noop, apply: noop, startOver: noop, advanced: [],
  ...overrides,
});
const render = (profile, adapter, deviceId = "dev_1") => renderToStaticMarkup(
  React.createElement(wizard.InterpretationWizard, { profile, deviceId, adapter, onClose: noop }),
);

for (const [label, profile] of [["pH", phProfile], ["EC", ecProfile], ["Soil", soilProfile]]) {
  // Prepare: the task is explained, nothing is captured.
  const prepare = render(profile, baseAdapter());
  assert.match(prepare, new RegExp(escapeRegExp(profile.startLabel)), `${label}: prepare offers the start action`);
  assert.match(prepare, new RegExp(escapeRegExp(profile.preparation[0])), `${label}: preparation guidance is shown`);

  // First reference, settling: capture is disabled and the state is named.
  const settlingMarkup = render(profile, baseAdapter({ started: true, signal: settling }));
  assert.match(settlingMarkup, /Settling/, `${label}: settling is named`);
  assert.match(settlingMarkup, /Capture unlocks once the reading is stable/, `${label}: capture is gated`);
  assert.match(settlingMarkup, new RegExp(escapeRegExp(profile.points[0].title)), `${label}: first reference step is shown`);
  // Raw is present only inside the advanced disclosure.
  const beforeAdvanced = settlingMarkup.split("Advanced details")[0];
  assert.doesNotMatch(beforeAdvanced, /1723/, `${label}: the raw ADC count is not on the main path`);
  assert.match(settlingMarkup, /1723 ADC/, `${label}: raw remains available for troubleshooting`);

  // Stable: the wizard says so.
  const stableMarkup = render(profile, baseAdapter({ started: true, signal: stable }));
  assert.match(stableMarkup, /Stable/, `${label}: stability is the headline`);
  assert.doesNotMatch(stableMarkup, /Capture unlocks once/, `${label}: the gate hint clears when stable`);

  // Second reference, after one capture.
  const secondMarkup = render(profile, baseAdapter({
    started: true, signal: stable,
    points: [{ referenceValue: profile.points[0].fixedValue ?? 1413, raw: 1200, stddev: 0.4 }],
  }));
  assert.match(secondMarkup, new RegExp(escapeRegExp(profile.points[1].title)), `${label}: advances to the second reference`);

  // Review: both points, the apply verb, and no raw on the main path.
  const reviewMarkup = render(profile, baseAdapter({
    started: true, signal: stable,
    points: [
      { referenceValue: profile.points[0].fixedValue ?? 1413, raw: 1200, stddev: 0.4 },
      { referenceValue: profile.points[1].fixedValue ?? 2760, raw: 2000, stddev: 0.6 },
    ],
  }));
  assert.match(reviewMarkup, new RegExp(escapeRegExp(profile.applyLabel)), `${label}: review offers apply`);
  assert.doesNotMatch(reviewMarkup.split("Advanced details")[0], /slope|offset/i, `${label}: coefficients stay advanced`);
  assert.match(reviewMarkup, /slope/, `${label}: coefficients remain available under advanced`);

  // Result: honest apply state.
  const resultMarkup = render(profile, baseAdapter({
    started: true,
    result: { tone: "pending", title: "Saved", body: "Waiting for the node.", footnote: null },
  }));
  assert.match(resultMarkup, /Waiting for the node/, `${label}: result reflects the real apply state`);
}

// Soil never asks the user to type its fixed anchors.
const soilCapture = render(soilProfile, baseAdapter({ started: true, signal: stable }));
assert.doesNotMatch(soilCapture, /<input[^>]*type="number"/, "soil captures fixed anchors with no numeric input");
assert.match(soilCapture, /0% moisture/, "the fixed anchor is stated, not requested");

// pH/EC render the reference control with recommended values as chips.
const ecCapture = render(ecProfile, baseAdapter({ started: true, signal: stable }));
assert.match(ecCapture, /Reference EC/);
assert.match(ecCapture, /1\.413 mS\/cm/, "presets are shown in the display unit");
assert.match(ecCapture, /2\.76 mS\/cm/);
assert.doesNotMatch(ecCapture, /1413 µS\/cm/, "the canonical unit is not shown as the reference input");
assert.match(ecCapture, /handheld EC meter/, "one control, both sources");
assert.doesNotMatch(ecCapture, /TDS|ppm|cell constant|K-value/i, "no TDS concepts are exposed");

// Blocked availability keeps the start action inert and explains why.
const blocked = render(phProfile, baseAdapter({
  availability: { availability: "blocked", reason_code: "requires_on_demand", reason_message: "Battery nodes must be in on-demand mode." },
}));
assert.match(blocked, /Battery nodes must be in on-demand mode/);
assert.match(blocked, /aria-disabled="true"/);

// ===========================================================================
// 5. Onboarding — calibration is not an onboarding task
// ===========================================================================

const onboardingSource = await source("../src/features/onboarding/OnboardingWizard.tsx");
assert.doesNotMatch(onboardingSource, /CalibrationStep|"calibration"/, "the onboarding calibration step is gone");
assert.doesNotMatch(onboardingSource, /getCalibratable|includes\("ph"\)/, "no device-id substring sensor-class inference remains");
assert.doesNotMatch(onboardingSource, /analog_ph|analog_ec/, "onboarding no longer reasons about calibratable classes");
const steps = (await source("../src/features/onboarding/onboardingProgress.ts"))
  .match(/export type Step =([\s\S]*?);/)[1];
assert.doesNotMatch(steps, /calibration/, "the step union has no calibration member");
// Review hands off to the Apply phase; the config lifecycle finishes
// onboarding. Review used to finish it directly, from an HTTP 201 — which is
// how a rejected config could leave the wizard claiming to be finishing setup
// forever.
assert.match(steps, /"review"[\s\S]*"apply"/, "Apply is the last step");
assert.match(onboardingSource, /step === "review"[\s\S]{0,900}onApplyStarted=\{startApply\}/,
  "Review starts the apply phase rather than declaring completion");

// Onboarding completion never waits on calibration or scaling. Those need a
// live node to stream from, so blocking on them would gate setup on hardware
// that is not wired yet.
const applyModelSource = stripComments(
  await source("../src/features/onboarding/applyModel.ts"),
);
// What the phase is allowed to depend on. Copy may mention readings — telling
// someone what happens next is the point — but nothing that DECIDES the phase
// may, or a pH probe waiting on calibration would hold setup open.
const applyInputs = applyModelSource.match(/type Inputs = \{([\s\S]*?)\n\};/)[1];
assert.doesNotMatch(applyInputs, /calibrat|scaling|reading|telemetry|measurement/i,
  "the apply phase is derived from the config lifecycle alone");
const applyUnion = applyModelSource.match(/export type ApplyPhase =([\s\S]*?)\n\n/)[1];
assert.doesNotMatch(applyUnion, /calibrat|scaling|reading|telemetry/i,
  "no phase waits on interpretation or a first reading");

let missing = false;
try {
  await readFile(new URL("../src/features/onboarding/steps/CalibrationStep.tsx", import.meta.url));
} catch {
  missing = true;
}
assert.ok(missing, "the duplicate onboarding calibration component is deleted");

// A pH/EC/Soil node can finish onboarding while still needing interpretation.
// The hub projects devices from the recipe instances; the frontend neither
// sends calibration/scaling params nor reconstructs that projected map.
const pendingPayload = configBuilder.buildConfigPayload(WIZARD_DATA, false, WIRING_REQUEST);
assert.deepEqual(pendingPayload.devices, {});
assert.deepEqual(pendingPayload.intervals, {});
assert.equal(pendingPayload.wiring_request.devices.length, 3);
assert.doesNotMatch(JSON.stringify(pendingPayload), /params|v_min|v_max/);

assert.doesNotMatch(measureStepSource + hardwareStepSource, /Point 1|Point 2|→ output/, "onboarding no longer collects scaling points");
assert.doesNotMatch(measureStepSource + hardwareStepSource, /calibrat|scaling/i, "interpretation stays in Node Detail");

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

console.log("Analog interpretation contract checks passed.");
