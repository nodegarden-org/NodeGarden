/**
 * WIRED CAMERA PASS 3 — the grower-facing camera contract.
 *
 * Behavioural where behaviour exists: the presentation model and the live
 * session reducer are executed against real inputs. Source assertions are used
 * only for the things that are genuinely properties of the source — that no
 * frame rate is promised, that internal GPIOs never appear, that dead storage
 * modes are not offered.
 *
 * Nothing here claims anything about physical camera hardware.
 */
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
const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");

const camera = await importModule("../src/features/nodes/cameraPresentation.ts");
const cameraApi = await importModule("../src/api/camera.ts");
const progress = await importModule("../src/features/onboarding/onboardingProgress.ts");
const hardware = await importModule("../src/features/onboarding/hardwareModel.ts");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");

const tabSource = await source("../src/features/nodes/CameraTab.tsx");
const presentationSource = await source("../src/features/nodes/cameraPresentation.ts");
const cameraStepSource = await source("../src/features/onboarding/steps/CameraConfigStep.tsx");
const measureSource = await source("../src/features/onboarding/steps/MeasureStep.tsx");
const wizardSource = await source("../src/features/onboarding/OnboardingWizard.tsx");
const reviewSource = await source("../src/features/onboarding/steps/ReviewStep.tsx");
const cssSource = await source("../src/features/nodes/CameraTab.css");

const status = (overrides = {}) => camera.presentCameraStatus({
  configured: true,
  capable: true,
  state: "ready",
  failure_code: null,
  sensor: "OV2640",
  observed_at: "2026-08-18T12:00:00Z",
  connectivity: "online",
  ...overrides,
});

// ---------------------------------------------------------------------------
// §31, §32 — the camera's own state, as distinct product states
// ---------------------------------------------------------------------------

assert.equal(status().kind, "ready", "a ready camera on an online node is ready");
assert.equal(status({ state: "failed", failure_code: "sensor_not_detected" }).kind, "failed");
assert.equal(status({ state: "not_supported" }).kind, "not_supported");
assert.equal(status({ state: null }).kind, "unknown", "no report is unknown, never ready");

// §39 — offline is NOT failed, and a stale state is never presented as current.
for (const connectivity of ["offline", "stale"]) {
  const offline = status({ connectivity });
  assert.equal(offline.kind, "offline", `${connectivity} is its own state`);
}
const offlineAfterReady = status({ connectivity: "offline", state: "ready" });
assert.equal(offlineAfterReady.kind, "offline");
assert.equal(offlineAfterReady.last_known, "ready", "the last report is kept as history");
// The decisive one: a node that is merely unplugged must not be described as a
// broken camera, or someone goes looking for a fault that does not exist.
assert.equal(
  status({ connectivity: "offline", state: "failed", failure_code: "sensor_not_detected" }).kind,
  "offline",
  "an unreachable node reports as offline, not as a camera failure",
);

// §15, §70 — a camera is never inferred from stored images or a board id.
assert.equal(
  status({ state: null, capable: true, configured: true }).kind,
  "unknown",
  "board capability alone never becomes ready",
);

// §37, §38 — failure codes become grower language with a next step.
for (const code of [
  "sensor_not_detected", "psram_required", "driver_init_failed", "unsupported_profile",
]) {
  const failed = status({ state: "failed", failure_code: code });
  assert.equal(failed.kind, "failed");
  assert.ok(failed.headline.length > 0, `${code} has a headline`);
  assert.ok(failed.explanation.length > 0, `${code} explains itself`);
  assert.doesNotMatch(failed.headline, new RegExp(code), `${code} is not shown raw as the headline`);
  assert.doesNotMatch(failed.explanation, /esp_err|0x[0-9a-f]+|GPIO|PSRAM bytes/i,
    `${code} explanation carries no internals`);
  // The code itself stays reachable, for technical details.
  assert.equal(failed.failure_code, code);
}
// A failed camera still names the sensor it expected: "no OV2640 detected"
// tells someone which cable to reseat; "no camera" does not.
assert.equal(status({ state: "failed", failure_code: "sensor_not_detected" }).sensor, "OV2640");

// §23 — only a ready camera may open a live view.
assert.equal(camera.liveAvailable(status()), true);
for (const bad of [
  status({ state: "failed", failure_code: "driver_init_failed" }),
  status({ state: "not_supported" }),
  status({ state: null }),
  status({ connectivity: "offline" }),
]) {
  assert.equal(camera.liveAvailable(bad), false, `${bad.kind} cannot open live`);
}

// ---------------------------------------------------------------------------
// §30, §33, §35, §36 — the live session
// ---------------------------------------------------------------------------

const reduce = camera.liveSessionReducer;
const idle = camera.IDLE_LIVE_SESSION;

// §33 — live never starts by itself. The only route out of idle is `start`.
assert.equal(idle.kind, "idle");
assert.equal(camera.liveShowing(idle), false);
for (const event of [{ type: "connected" }, { type: "camera_lost" }, { type: "stop" }]) {
  assert.equal(reduce(idle, event).kind, "idle", `${event.type} does not start a live view`);
}

const starting = reduce(idle, { type: "start" });
assert.equal(starting.kind, "starting");
assert.equal(camera.liveShowing(starting), true);
const livePlaying = reduce(starting, { type: "connected" });
assert.equal(livePlaying.kind, "live");
assert.equal(reduce(livePlaying, { type: "stop" }).kind, "idle");

// §35 — a failure is NEVER a dead end. This is the defect the probe found:
// live failure became trapped until the component remounted.
const failed = reduce(livePlaying, { type: "failed", category: "stream_timeout" });
assert.equal(failed.kind, "failed");
assert.equal(camera.liveRetryable(failed), true, "a failed session offers a way back");
const retried = reduce(failed, { type: "start" });
assert.equal(retried.kind, "starting", "retry works without a remount");
assert.ok(retried.attempt > failed.attempt, "a retry is a NEW attempt, not a repeat of the dead one");

// And it keeps working: failing twice does not trap it either.
const failedAgain = reduce(retried, { type: "failed", category: null });
assert.equal(reduce(failedAgain, { type: "start" }).kind, "starting");
assert.ok(reduce(failedAgain, { type: "start" }).attempt > retried.attempt);

// §36 — busy is calm, distinct, and retryable. It is not a broken camera.
const busy = reduce(starting, { type: "busy" });
assert.equal(busy.kind, "busy");
assert.equal(camera.liveRetryable(busy), true);
assert.equal(reduce(busy, { type: "start" }).kind, "starting");
const busyText = camera.liveFailureMessage("stream_in_use");
assert.match(busyText, /already open/i);
assert.doesNotMatch(busyText, /fail|error|broken|offline/i, "busy never reads as broken");

// §68 — a camera leaving `ready` closes an open view rather than freezing it.
assert.equal(reduce(livePlaying, { type: "camera_lost" }).kind, "idle");
assert.equal(reduce(starting, { type: "camera_lost" }).kind, "idle");

// §30 — every hub failure category has calm copy with no internals in it.
for (const category of [
  "stream_in_use", "camera_not_ready", "node_unreachable",
  "stream_timeout", "stream_invalid_response", "stream_connect_failed",
  "stream_ended", null, undefined, "something_new",
]) {
  const message = camera.liveFailureMessage(category);
  assert.ok(message.length > 0, `${category} has a message`);
  assert.doesNotMatch(message, /http|409|502|504|mjpeg|multipart|urllib|socket|\d+\.\d+\.\d+\.\d+/i,
    `${category} copy carries no internals`);
}

// §41 — a retry is a genuinely different URL, or the browser reuses a dead one.
const first = cameraApi.getCameraStreamUrl("n1", 1);
const second = cameraApi.getCameraStreamUrl("n1", 2);
assert.notEqual(first, second, "each attempt is its own request");
assert.match(cameraApi.getCameraStreamUrl("n1"), /\/nodes\/n1\/camera\/stream$/);
// §17, §25 — the client never names a host, port or path of its own.
assert.doesNotMatch(cameraApi.getCameraStreamUrl("n1", 3), /https?:\/\/\d/,
  "the browser cannot choose an upstream address");

// ---------------------------------------------------------------------------
// §28 — "Stop" must actually stop, at the node.
//
// Removing an <img> does not end an in-flight multipart load. Measured in
// Chrome against the real stack: the Hub still held its per-node lease more
// than 24 seconds after the user pressed Stop, so the node's camera stayed
// held and a second viewer was told it was busy when it was not. Clearing the
// src on the way out aborts the load; with it, the lease is released in under
// half a second.
assert.match(tabSource, /function LiveFrame/, "the live image owns its teardown");
assert.match(
  tabSource,
  /return \(\) => \{[\s\S]{0,400}element\.src = "";[\s\S]{0,200}removeAttribute\("src"\)/,
  "the live image aborts its load on every exit path",
);

// §40, §63 — realtime invalidation, with REST still the authority
// ---------------------------------------------------------------------------

assert.ok(WS_EVENT_MAP.camera_state_changed, "camera_state_changed is handled");
const stateChange = WS_EVENT_MAP.camera_state_changed({
  node_id: "n1", node_generation: "gen_7", camera_state: "failed",
});
assert.ok(stateChange.queryKeys.length > 0, "it invalidates rather than writing state");
const flattened = JSON.stringify(stateChange.queryKeys);
assert.match(flattened, /"n1"/);
// The payload names the event; it is never the new truth.
assert.ok(!("data" in stateChange) && !("setQueryData" in stateChange),
  "no camera event writes a value into the cache");
for (const event of ["snapshot_available", "snapshot_fetch_failed", "timelapse_ready"]) {
  assert.ok(WS_EVENT_MAP[event], `${event} still handled`);
  assert.ok(WS_EVENT_MAP[event]({ node_id: "n1" }).queryKeys.length > 0);
}

// ---------------------------------------------------------------------------
// §42, §43, §44 — camera-only onboarding
// ---------------------------------------------------------------------------

const progressState = (overrides = {}) => ({
  name: "Bench",
  gardenId: "g1",
  selectedMeasurements: [],
  cameraOnly: false,
  hardwareComplete: true,
  planReady: true,
  planPending: false,
  ...overrides,
});

// The defect: a normal node with no measurements must STILL be blocked.
assert.equal(progress.stepComplete("measure", progressState()), false,
  "measurement-first is intact for a normal node");
assert.deepEqual(
  progress.applyBlockers(["identify", "assign", "measure", "review", "apply"], progressState()),
  ["measure"],
  "a normal node cannot apply zero measurements",
);

// The exception: an explicit camera-only decision completes the step.
const cameraOnly = progressState({ cameraOnly: true });
assert.equal(progress.stepComplete("measure", cameraOnly), true);
assert.deepEqual(
  progress.applyBlockers(["identify", "assign", "measure", "camera", "review", "apply"], cameraOnly),
  [],
  "the camera-only path can reach Apply",
);
// And Review is reachable rather than bounced back to Measure.
assert.equal(
  progress.redirectStep(["identify", "assign", "measure", "camera", "review"], "review", cameraOnly),
  null,
  "camera-only Review is not redirected away",
);
assert.equal(
  progress.redirectStep(["identify", "assign", "measure", "review"], "review", progressState()),
  "measure",
  "a normal node with no measurements is still sent back",
);

// §43 — the exception keys off the DECISION, never off the empty selection.
assert.equal(hardware.INITIAL_HARDWARE_STATE.sensorFreeChoice, false,
  "the default state is not a camera-only consent");
assert.match(measureSource, /sensorFreeChoice: true/,
  "the sensor-free choice is recorded where the user makes it");
assert.match(
  wizardSource,
  /sensorFreeChoice/,
  "the wizard derives camera-only from the explicit choice",
);
// All three conditions, not just the empty selection.
const capability = await source("../src/features/onboarding/setupDraft.ts");
assert.match(capability, /gate\.state === "not_plannable"[\s\S]*bp_esp32cam/);
assert.match(wizardSource, /sensorFreeChoice:\s*capability === "camera"/);
assert.match(reviewSource, /!sensor && data\.hardware\.sensorFreeChoice && node\.camera_capable === true/);

// §44 — a camera is never a fake measurement.
for (const [name, text] of [
  ["MeasureStep", measureSource],
  ["onboardingProgress", await source("../src/features/onboarding/onboardingProgress.ts")],
]) {
  assert.doesNotMatch(text, /"camera"\s*,\s*"photo"|measurement:\s*"camera"|addMeasurement\(\s*"camera"/,
    `${name} never adds a camera as a measurement`);
}

// §31, §37 — the camera step and tab branch on capability, not the legacy flag.
assert.match(capability, /camera_capable/, "the wizard reads board camera capability");
assert.match(reviewSource, /camera_capable/, "Review builds the payload from capability");
assert.doesNotMatch(tabSource, /has_camera/, "the Camera tab never reads the legacy flag");

// ---------------------------------------------------------------------------
// §46, §47, §54 — Standard camera defaults
// ---------------------------------------------------------------------------

assert.match(wizardSource, /snapshotResolution: "svga"/, "Standard snapshot default is SVGA");
assert.match(wizardSource, /streamResolution: "vga"/, "Standard live default is VGA");
assert.match(wizardSource, /storageMode: "hub"/);
assert.doesNotMatch(wizardSource, /snapshotResolution: "uxga"/, "UXGA is no longer a default");

// §47 — dead storage modes are gone from the Standard product UI.
for (const [name, text] of [["onboarding camera step", cameraStepSource], ["CameraTab", tabSource]]) {
  assert.doesNotMatch(text, /value: "sd"|value: "both"|SD card only/,
    `${name} does not offer storage NodeGarden never implemented`);
}

// §54 — Standard sizes only. UXGA is not offered anywhere the user picks.
const sizes = await source("../src/features/nodes/configurationModel.ts");
assert.match(cameraStepSource, /SNAPSHOT_SIZES/);
assert.match(cameraStepSource, /LIVE_SIZES/);
const snapshotChoices = sizes.match(/const SNAPSHOT_SIZES = \[([\s\S]*?)\] as const;/)[1];
assert.match(snapshotChoices, /"svga"/);
assert.match(snapshotChoices, /"vga"/);
assert.doesNotMatch(snapshotChoices, /"uxga"/, "UXGA is not a Standard choice");
const liveChoices = sizes.match(/const LIVE_SIZES = \[([\s\S]*?)\] as const;/)[1];
assert.match(liveChoices, /"vga"/);
assert.match(liveChoices, /"qvga"/);
assert.doesNotMatch(liveChoices, /"svga"|"uxga"/, "SVGA live is not Standard yet");

// §34, §44 (report) — no frame rate is promised anywhere. None was measured.
for (const [name, text] of [
  ["onboarding camera step", cameraStepSource],
  ["CameraTab", tabSource],
  ["cameraPresentation", presentationSource],
]) {
  assert.doesNotMatch(text, /\d+\s*-?\s*\d*\s*FPS|frames per second/i,
    `${name} promises no frame rate`);
  assert.doesNotMatch(text, /MB\/day|\d+\s*MB per day/i, `${name} promises no data volume`);
}

// §34, §74 — live view is described as a grow check, not surveillance.
assert.doesNotMatch(tabSource, /security (camera|stream)|surveillance|continuous recording/i,
  "live view makes no security-camera promise");
assert.match(tabSource, /Start live view/);
assert.match(tabSource, /Stop live view/);

// Wired Camera Pass 4 — command ACK is correlated with the matching REST
// capture, and a failed Hub fetch becomes a terminal, calm UI state rather than
// an endless “Saving snapshot…” status.
assert.match(tabSource, /manualCommand\.data\?\.ack_payload\?\.capture_id/);
assert.match(tabSource, /manualSnapshot\?\.fetch_status === "stored"/);
assert.match(tabSource, /manualSnapshot\?\.fetch_status === "fetch_failed"/);
assert.match(tabSource, /manualSnapshotStorageFailure/);

// §51 — the internal camera bus never reaches the UI.
for (const [name, text] of [
  ["CameraTab", tabSource],
  ["onboarding camera step", cameraStepSource],
  ["cameraPresentation", presentationSource],
]) {
  // HREF is deliberately absent from this list: it is also an HTML attribute,
  // and matching it case-insensitively flags every download link. The remaining
  // signals are unambiguous camera-bus names.
  assert.doesNotMatch(text, /\bXCLK\b|\bPCLK\b|\bVSYNC\b|\bSIOD\b|\bSIOC\b|\bPWDN\b|GPIO\s*\d+/i,
    `${name} exposes no internal camera pin`);
}

// §74 — protocol vocabulary stays out of the visible copy. `capture_id` and
// `node_generation` appear in neither surface, and MJPEG only in a comment
// about what the hub speaks, never in something a grower reads.
for (const [name, text] of [["CameraTab", tabSource], ["camera step", cameraStepSource]]) {
  assert.doesNotMatch(
    text,
    /["'`]capture_id["'`]|["'`]node_generation["'`]/,
    `${name} renders no protocol identifier as product copy`,
  );
}

// ---------------------------------------------------------------------------
// §52, §53 — settings use the ordinary config authority
// ---------------------------------------------------------------------------

assert.match(tabSource, /usePushConfig/, "settings push a normal config revision");
assert.match(tabSource, /chooseConfigEditBase/, "settings edit the applied revision as their base");
assert.match(tabSource, /edit: edit\.guard/, "the dialog sends the versions captured at opening");
assert.doesNotMatch(tabSource, /fetch\(\s*["'`]http:\/\//, "settings never write to a node directly");
// §53 — it does not claim the node changed the moment the hub accepted.
assert.match(tabSource, /new configuration revision/i);
assert.match(tabSource, /never changes the node directly/i);
// Storage is stated, not offered, and normalised on save.
assert.match(tabSource, /storage_mode: "hub"/);

// §61 — accessible names and a status region exist for the live surface.
assert.match(tabSource, /alt=\{`Live view from \$\{nodeName\}`\}/,
  "the live image is named by its source, not by its changing content");
assert.match(tabSource, /role="status"\s+aria-live="polite"/,
  "stream status is announced in its own region");
assert.match(tabSource, /aria-expanded=\{showTechnical\}/, "technical details declare their state");
// §61 — no window.confirm anywhere in the new UI.
assert.doesNotMatch(tabSource, /window\.confirm/, "the shared dialog is used, never window.confirm");
assert.match(tabSource, /ModalDialog/, "settings use the shared dialog pattern");

// §60 — media stays contained and the new surfaces are reachable at 390px.
assert.match(cssSource, /max-width: 640px/);
assert.match(cssSource, /\.cam-live-recovery \{/);
assert.match(cssSource, /min-height: var\(--touch-target-min\)/);
assert.doesNotMatch(cssSource, /--space-3xs|--status-danger-border|--accent-border/,
  "only real design tokens are referenced");

console.log("Camera product contract checks passed.");
