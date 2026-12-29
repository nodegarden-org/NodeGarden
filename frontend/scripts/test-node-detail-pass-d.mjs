import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root },
)).module;

const presentation = await importModule("../src/features/nodes/configPresentation.ts");
const calibrationPresentation = await importModule("../src/features/nodes/calibrationPresentation.ts");
const empty = presentation.chooseConfigEditBase(null, null);
assert.deepEqual(empty.devices, {});
assert.deepEqual(empty.intervals, {});
assert.equal(empty.power_policy, "wired");

const applied = { ...empty, devices: { applied: { pin: 34, type: "analog_ph" } }, intervals: { applied: 30 } };
const desired = { ...empty, devices: { desired: { pin: 35, type: "analog_ph" } }, intervals: { desired: 60 } };
assert.deepEqual(Object.keys(presentation.chooseConfigEditBase(desired, applied).devices), ["desired"], "an existing desired draft is the edit base");
assert.deepEqual(Object.keys(presentation.chooseConfigEditBase(null, applied).devices), ["applied"], "applied is only the edit base when desired is absent");
assert.equal(presentation.configVersionsDiffer(13, 12), true);
assert.equal(presentation.configVersionsDiffer(12, 12), false);
assert.equal(presentation.configLifecycleCopy("in_sync"), null, "normal sync stays quiet");
assert.match(presentation.configLifecycleCopy("pending_delivery").message, /previous applied revision/);
assert.match(presentation.configLifecycleCopy("pending_ack").message, /until the node confirms/);
assert.match(presentation.configLifecycleCopy("rejected").message, /previous applied revision remains current/);
assert.match(presentation.configLifecycleCopy("no_config").message, /No applied devices or readings are assumed/);
assert.equal(presentation.configActionCanRun({ availability: "immediate", reason_code: null, reason_message: null }), true);
assert.equal(presentation.configActionCanRun({ availability: "queued_until_contact", reason_code: "node_sleeping", reason_message: "Checks in later." }), true);
assert.equal(presentation.configActionCanRun({ availability: "blocked", reason_code: "config_pending", reason_message: "A command is active." }), false);
const preview = calibrationPresentation.computeCalibrationPreview(
  { reference_value: 4, raw_adc: 100 },
  { reference_value: 7, raw_adc: 200 },
);
assert.equal(preview.valid, true);
assert.equal(preview.slope, 0.03);
assert.equal(preview.offset, 1);
assert.equal(calibrationPresentation.computeCalibrationPreview({ reference_value: 4, raw_adc: 100 }, { reference_value: 7, raw_adc: 100 }).valid, false);
assert.equal(calibrationPresentation.calibrationCandidateCopy("pending_apply", true).phase, "pending");
assert.match(calibrationPresentation.calibrationCandidateCopy("pending_apply", true).activeTruth, /previous active/);
assert.equal(calibrationPresentation.calibrationCandidateCopy("active", true).phase, "active");
assert.equal(calibrationPresentation.calibrationCandidateCopy("invalid", true).phase, "invalid");
assert.match(calibrationPresentation.calibrationCandidateCopy("invalid", true).activeTruth, /remains in use/);

const originalFetch = globalThis.fetch;
const requests = [];
globalThis.fetch = async (url, init = {}) => {
  requests.push({ url: String(url), method: init.method ?? "GET" });
  const path = String(url);
  const payload = path.endsWith("/config/revisions")
    ? { items: [{ config_version: 12, origin: "user_edit", created_at: "2026-08-10T10:00:00Z" }] }
    : path.endsWith("/config/revisions/12")
      ? { config_version: 12, origin: "user_edit", created_at: "2026-08-10T10:00:00Z", body: applied }
      : path.endsWith("/calibration/cal-1")
        ? { calibration_id: "cal-1", device_id: "ph_1", sensor_class: "analog_ph", slope: 0.01, offset: -1, status: "active", calibrated_at: "2026-08-10T10:00:00Z", created_at: "2026-08-10T10:00:00Z", reference_points: [], session_context: null }
        : { items: [{ calibration_id: "cal-1", device_id: "ph_1", sensor_class: "analog_ph", slope: 0.01, offset: -1, status: "active", calibrated_at: "2026-08-10T10:00:00Z", created_at: "2026-08-10T10:00:00Z" }] };
  return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
};
const nodeApi = await importModule("../src/api/nodeDetail.ts");
const calibrationApi = await importModule("../src/api/calibration.ts");
assert.equal((await nodeApi.getNodeConfigRevisions("n1")).items[0].config_version, 12);
assert.deepEqual((await nodeApi.getNodeConfigRevision("n1", 12)).body.devices, applied.devices);
assert.equal((await calibrationApi.getCalibrationHistory("n1")).items[0].status, "active");
assert.equal((await calibrationApi.getCalibrationRecord("n1", "cal-1")).calibration_id, "cal-1");
assert.deepEqual(requests.map(({ url, method }) => [url.replace(/^.*\/api/, "/api"), method]), [
  ["/api/nodes/n1/config/revisions", "GET"],
  ["/api/nodes/n1/config/revisions/12", "GET"],
  ["/api/nodes/n1/calibration", "GET"],
  ["/api/nodes/n1/calibration/cal-1", "GET"],
]);
globalThis.fetch = originalFetch;

const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");
const configSource = (await Promise.all([
  "ConfigTab.tsx", "configurationModel.ts", "configPresentation.ts", "useConfiguration.ts",
  "ConfigurationTechnical.tsx", "interpretation/LivingInterpretation.tsx",
].map(name => source("../src/features/nodes/" + name)))).join("\n");
const configHookSource = await source("../src/hooks/useNodeConfig.ts");
const calibrationSource = await source("../src/features/nodes/CalibrationWizard.tsx");
const calibrationHookSource = await source("../src/hooks/useCalibrationSession.ts");
const analogSource = await source("../src/features/nodes/AnalogScalingPanel.tsx");
const wizardSource = await source("../src/features/nodes/interpretation/InterpretationWizard.tsx");
const profilesSource = await source("../src/features/nodes/interpretation/sensorProfiles.ts");
const modelSource = await source("../src/features/nodes/interpretation/interpretationModel.ts");
/** Developer prose is not product copy — judge the wording users actually see. */
const stripComments = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");
const pageSource = await source("../src/features/nodes/NodeDetailPage.tsx");
const modalSource = await source("../src/components/ModalDialog.tsx");
const wsSource = await source("../src/providers/wsEventMap.ts");
const css = [
  await source("../src/features/nodes/ConfigTab.css"),
  await source("../src/features/nodes/CalibrationWizard.css"),
  await source("../src/components/ModalDialog.css"),
].join("\n");

assert.match(configSource, /const applied = appliedRevision\?\.body \?\? null/, "Applied payload comes from immutable revision detail");
assert.match(configSource, /const desired = state\?\.desired_config/, "Desired remains a separate truth");
assert.match(configSource, /actions\.config_validate/);
assert.match(configSource, /actions\?\.config_push/);
assert.match(configSource, /inventory\.device_actions/);
assert.doesNotMatch(configSource, /semantic_type\s*===|latestRejectedCommand|ack_reason\s*\?\?/, "Calibration availability and reject reasons are not reconstructed");
assert.match(configSource, /previous applied revision remains current/i);
assert.match(configSource, /Applied configuration/);
assert.match(configSource, /Desired configuration/);
assert.match(configSource, /Revision history/);
assert.match(configSource, /Calibration history/);
assert.match(configSource, /Previously loaded applied payload shown/, "cached Applied data is qualified");
assert.doesNotMatch(configHookSource, /setQueryData/, "Config push never writes desired or applied cache as truth");
for (const family of ["assessment", "inventory", "configRevisions"]) assert.match(configHookSource, new RegExp(`nodeDetailKeys\\.${family}`));

// Scaling never borrows calibration vocabulary in anything the user reads.
assert.doesNotMatch(stripComments(analogSource), /calibrat/i, "Analog range-setting uses no calibration language");
assert.doesNotMatch(
  stripComments(profilesSource).split("const SOIL_PROFILE")[1] ?? "",
  /calibrat/i,
  "The soil profile's product terminology is range-setting, not calibration",
);
assert.match(analogSource, /Range saved as desired configuration/);
assert.match(analogSource, /applied configuration has not changed/i);

// One interaction core, rendered for every sensor. Both wizards go through it.
assert.match(calibrationSource, /InterpretationWizard/);
assert.match(analogSource, /InterpretationWizard/);
assert.match(calibrationSource, /interpretationProfile\(sensorClass\)/);
assert.match(analogSource, /interpretationProfile\(deviceType\)/);

// The apply/ack lifecycle stays honest through the genericized UI.
assert.match(calibrationSource, /calibrationCandidateCopy\(recordStatus/);
assert.match(calibrationSource, /candidate\.activeTruth/);
assert.match(wizardSource, /aria-current=\{current \? "step"/);

// Beginner path: stability is the hero, raw/statistics/coefficients are not.
assert.match(modelSource, /Stable — ready to capture/);
assert.match(wizardSource, /Advanced details/);
assert.doesNotMatch(
  wizardSource,
  /calw-reading-value">\s*\{signal\.raw/,
  "the raw ADC count is never the hero value in the capture step",
);
for (const advancedOnly of ["Raw signal", "Std deviation", "Drift"]) {
  const occurrences = wizardSource.split(advancedOnly).length - 1;
  const inAdvanced = (wizardSource.split("function AdvancedDetails")[1] ?? "")
    .split(advancedOnly).length - 1;
  assert.equal(occurrences, inAdvanced, `${advancedOnly} appears only in Advanced details`);
}
assert.doesNotMatch(calibrationSource, /Math\.random|setTimeout|standard deviation.*</i, "the client does not invent stability or timeout truth");
assert.match(calibrationHookSource, /"calibration_sample"/);
assert.match(calibrationHookSource, /"calibration_stability"/);
assert.doesNotMatch(calibrationHookSource, /last 10|drift\s*</, "stability is consumed, not calculated");

assert.match(pageSource, /inventory=\{inventoryCurrent \? detail\.inventory\.data/);
assert.match(pageSource, /actions=\{assessmentCurrent \? detail\.assessment\.data\?\.actions/);
assert.match(wsSource, /nodeDetailKeys\.calibrationHistory/);
assert.match(wsSource, /nodeKeys\.detail\(nodeId\)[\s\S]*nodeDetailKeys\.inventory\(nodeId\)[\s\S]*nodeDetailKeys\.calibrationHistory\(nodeId\)/);

assert.match(modalSource, /role="dialog"/);
assert.match(modalSource, /aria-modal="true"/);
assert.match(modalSource, /event\.key === "Escape"/);
assert.match(modalSource, /nextTrapTarget/);
assert.match(modalSource, /previousFocus\?\.focus\(\)/);
assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b|rgba\(/, "Pass D styles use semantic tokens only");
assert.match(css, /prefers-reduced-motion/);
assert.match(css, /max-width: 620px/);

console.log("Node Detail Pass D contract checks passed.");
