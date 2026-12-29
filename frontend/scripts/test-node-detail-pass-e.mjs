import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";
import { QueryClient } from "@tanstack/react-query";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root },
)).module;
const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");

const model = await importModule("../src/features/nodes/nodeDetailModel.ts");
const camera = await importModule("../src/features/nodes/cameraPresentation.ts");
const cameraApi = await importModule("../src/api/camera.ts");
const { cameraKeys } = await importModule("../src/hooks/useCamera.ts");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");

const snapshot = (overrides = {}) => ({
  snapshot_id: "s1",
  trigger_type: "scheduled",
  fetch_status: "stored",
  resolution: "1600x1200",
  file_size: 120_000,
  mime_type: "image/jpeg",
  last_error: null,
  retry_count: 0,
  captured_at: "2026-08-10T10:00:00Z",
  stored_at: "2026-08-10T10:00:02Z",
  retention_until: "2026-09-09T10:00:00Z",
  ...overrides,
});
const availability = (value, code = null, message = null) =>
  ({ availability: value, reason_code: code, reason_message: message });

// ---------------------------------------------------------------------------
// Capability — the Camera tab exists from Applied Config alone
// ---------------------------------------------------------------------------

const inventory = ({ items = [{}] } = {}) => ({
  node_id: "n1",
  applied_revision_status: "known",
  applied_version: 12,
  coverage: { status: "known", applied_revision_present: true, applied_config_loaded: true },
  has_any_calibratable_target: false,
  device_actions: [],
  items,
  generated_at: "2026-08-10T10:00:00Z",
});
const roster = (cameraResource, inventoryResource = { state: "ready", data: inventory() }) =>
  model.buildNodeTabRoster({
    provisioning_state: "provisioned",
    inventory: inventoryResource,
    applied_camera: cameraResource,
  });

assert.equal(roster({ state: "ready", data: "present" }).capabilities.camera.state, "usable");
assert.equal(roster({ state: "ready", data: "absent" }).capabilities.camera.state, "absent");
assert.equal(roster({ state: "loading" }).capabilities.camera.state, "unavailable");
assert.equal(roster({ state: "error" }).capabilities.camera.state, "unavailable");

// Hardware discovery never creates the tab: a node whose Applied Config carries
// no camera has no Camera tab, whatever `has_camera` reports.
const hardwareCameraOnly = roster({ state: "ready", data: "absent" });
assert.ok(
  !hardwareCameraOnly.tabs.some((tab) => tab.id === "camera"),
  "Applied camera absent means no Camera tab even with has_camera true",
);
// An unavailable Camera tab stays visible but is never the default.
const unprovableCamera = roster({ state: "error" }, { state: "ready", data: inventory({ items: [] }) });
assert.ok(unprovableCamera.tabs.some((tab) => tab.id === "camera"));
assert.notEqual(model.resolveNodeTabSelection(null, unprovableCamera).active_tab, "camera");

// Capability change (§80): Applied Config removing the camera falls back and replaces history.
const cameraRemoved = roster({ state: "ready", data: "absent" });
assert.deepEqual(model.resolveNodeTabSelection(null, cameraRemoved, "camera"), {
  active_tab: "config",
  requested_tab_valid: false,
  needs_history_replace: true,
});
assert.equal(model.resolveNodeTabSelection("camera", cameraRemoved).needs_history_replace, true);
// A later-usable Readings tab does not steal an active Camera selection.
assert.equal(
  model.resolveNodeTabSelection(null, roster({ state: "ready", data: "present" }), "camera").active_tab,
  "camera",
);

// ---------------------------------------------------------------------------
// Primary camera state
// ---------------------------------------------------------------------------

const primary = (input) => camera.presentCameraPrimary({
  latest_record: null,
  latest_stored: null,
  resolved: true,
  request_failed: false,
  has_cached_data: true,
  ...input,
});

assert.equal(primary({ resolved: false, has_cached_data: false }).state.kind, "loading");
assert.equal(
  primary({ resolved: false, request_failed: true, has_cached_data: false }).state.kind,
  "unavailable",
);

// First frame (§71): camera-capable, no snapshots, no failure → waiting, not error.
assert.equal(primary({}).state.kind, "waiting_first_frame");

// Latest frame (§72): the stored record is displayed from its own backend timestamp.
const stored = snapshot();
const latestFrame = primary({ latest_record: stored, latest_stored: stored }).state;
assert.equal(latestFrame.kind, "image");
assert.equal(latestFrame.snapshot.captured_at, "2026-08-10T10:00:00Z");
assert.equal(latestFrame.failed_latest, null);
assert.equal(latestFrame.pending_latest, null);

// Offline/stale (§8, §72): the retained image stays, qualified by the node's state.
assert.equal(camera.connectivityQualifier("offline"), "The node is currently offline.");
assert.equal(camera.connectivityQualifier("stale"), "The node is currently stale.");
assert.equal(camera.connectivityQualifier("unknown"), "The node's contact status is unavailable.");
assert.equal(camera.connectivityQualifier("online"), null);

// Fetch failure (§73), case one: nothing was ever stored.
const failedOnly = snapshot({
  snapshot_id: "s2",
  fetch_status: "fetch_failed",
  last_error: "Node IP is unavailable",
  captured_at: "2026-08-10T11:00:00Z",
});
const noImage = primary({ latest_record: failedOnly, latest_stored: null }).state;
assert.equal(noImage.kind, "first_fetch_failed");
assert.equal(noImage.attempt.last_error, "Node IP is unavailable");

// Fetch failure (§73), case two: an older good image survives a failed newest fetch.
const withOlderImage = primary({ latest_record: failedOnly, latest_stored: stored }).state;
assert.equal(withOlderImage.kind, "image");
assert.equal(withOlderImage.snapshot.snapshot_id, "s1");
assert.equal(withOlderImage.failed_latest.snapshot_id, "s2");

// A newest record still awaiting fetch is neither an error nor a fresh image.
const pending = snapshot({ snapshot_id: "s3", fetch_status: "pending_fetch", captured_at: "2026-08-10T12:00:00Z" });
assert.equal(primary({ latest_record: pending, latest_stored: null }).state.kind, "first_fetch_pending");
assert.equal(primary({ latest_record: pending, latest_stored: stored }).state.pending_latest.snapshot_id, "s3");
// Retention emptying the store is its own state, not a capture failure.
const prunedOnly = snapshot({ snapshot_id: "s4", fetch_status: "pruned" });
assert.equal(primary({ latest_record: prunedOnly, latest_stored: null }).state.kind, "no_retained_image");

// Cached error (§81): a failed refetch qualifies the retained image, never replaces it.
const cachedError = primary({
  latest_record: stored,
  latest_stored: stored,
  request_failed: true,
  has_cached_data: true,
});
assert.equal(cachedError.state.kind, "image");
assert.equal(cachedError.refresh_failed, true);
assert.equal(primary({ latest_record: stored, latest_stored: stored }).refresh_failed, false);

// ---------------------------------------------------------------------------
// Action availability — backend only
// ---------------------------------------------------------------------------

// Snapshot request (§74): the current firmware truth is blocked, explained, inert.
const blockedSnapshot = camera.presentCameraAction(
  availability("blocked", "firmware_not_supported", "This action is not supported by the current firmware."),
);
assert.equal(blockedSnapshot.activatable, false);
assert.equal(blockedSnapshot.blocked, true);
assert.equal(blockedSnapshot.reason_code, "firmware_not_supported");
assert.match(blockedSnapshot.reason, /not supported by the current firmware/);
assert.equal(camera.availabilityLabel(blockedSnapshot), "Not available");

const queuedSnapshot = camera.presentCameraAction(availability("queued_until_contact", "node_sleeping", "Checks in later."));
assert.equal(queuedSnapshot.activatable, true);
assert.equal(queuedSnapshot.queued, true);
assert.equal(camera.availabilityLabel(queuedSnapshot), "Queued until contact");

// A missing Assessment is reported as unavailable, never as a local block.
const noAssessment = camera.presentCameraAction(null);
assert.equal(noAssessment.availability, "unknown");
assert.equal(noAssessment.activatable, false);
assert.equal(noAssessment.blocked, false);
assert.match(noAssessment.reason, /availability is unavailable/i);

// Live (§75): only an immediate backend availability opens a stream.
assert.equal(camera.liveStreamOpens(availability("immediate")), true);
assert.equal(camera.liveStreamOpens(availability("blocked", "firmware_not_supported")), false);
assert.equal(camera.liveStreamOpens(availability("queued_until_contact")), false);
assert.equal(camera.liveStreamOpens(null), false);

// ---------------------------------------------------------------------------
// Timelapse states (§79)
// ---------------------------------------------------------------------------

assert.deepEqual(camera.presentTimelapseStatus("pending"), {
  status: "pending", label: "Queued for rendering", tone: "neutral", playable: false,
});
assert.equal(camera.presentTimelapseStatus("rendering").playable, false);
assert.equal(camera.presentTimelapseStatus("completed").playable, true);
assert.equal(camera.presentTimelapseStatus("failed").tone, "danger");
assert.equal(camera.presentTimelapseStatus("failed").playable, false);
// An unknown status is shown as it arrived instead of being mapped to a guess.
assert.deepEqual(camera.presentTimelapseStatus("weird_new_state"), {
  status: "unknown", label: "weird_new_state", tone: "neutral", playable: false,
});

// ---------------------------------------------------------------------------
// Accessible naming (§50, §51)
// ---------------------------------------------------------------------------

const alt = camera.primaryImageAltText("Reservoir Camera", "2026-08-10T10:00:00Z");
assert.match(alt, /^Latest stored image from Reservoir Camera, captured /);
assert.doesNotMatch(alt, /\.jpg|snapshot_id|s1/, "alt text is provenance, not a file name");
assert.match(camera.snapshotAccessibleName(snapshot()), /^Stored image captured /);
assert.match(camera.snapshotAccessibleName(failedOnly), /^Failed image fetch at /);
assert.match(camera.snapshotAccessibleName(prunedOnly), /removed by retention/i);

// ---------------------------------------------------------------------------
// Camera wire — canonical URLs and parameters
// ---------------------------------------------------------------------------

const originalFetch = globalThis.fetch;
const requests = [];
globalThis.fetch = async (url, init = {}) => {
  requests.push({ url: String(url).replace(/^.*\/api/, "/api"), method: init.method ?? "GET" });
  const payload = String(url).includes("/timelapse")
    ? { items: [] }
    : { items: [snapshot()], has_more: false };
  return new Response(JSON.stringify(payload), {
    status: 200, headers: { "Content-Type": "application/json" },
  });
};
await cameraApi.getSnapshots("n1", { limit: 1 });
await cameraApi.getSnapshots("n1", { limit: 24 });
await cameraApi.getTimelapses("n1");
await cameraApi.createTimelapse("n1", { start: "2026-08-10T08:00:00Z", end: "2026-08-10T10:00:00Z" });
assert.deepEqual(requests, [
  { url: "/api/nodes/n1/camera/snapshots?limit=1", method: "GET" },
  { url: "/api/nodes/n1/camera/snapshots?limit=24", method: "GET" },
  { url: "/api/nodes/n1/camera/timelapse", method: "GET" },
  { url: "/api/nodes/n1/camera/timelapse", method: "POST" },
]);
globalThis.fetch = originalFetch;

assert.equal(
  cameraApi.getSnapshotImageUrl("n1", "s1"),
  "http://localhost/api/nodes/n1/camera/snapshots/s1/image",
  "the canonical image URL is used, never a constructed file path",
);
assert.equal(
  cameraApi.getTimelapseVideoUrl("n1", "tl_1"),
  "http://localhost/api/nodes/n1/camera/timelapse/tl_1/video",
);
assert.equal(cameraApi.getCameraStreamUrl("n1"), "http://localhost/api/nodes/n1/camera/stream");

// ---------------------------------------------------------------------------
// Realtime (§77) — events invalidate resources, they never carry the truth
// ---------------------------------------------------------------------------

for (const event of ["snapshot_available", "snapshot_fetch_failed", "timelapse_ready"]) {
  assert.equal(typeof WS_EVENT_MAP[event], "function", `${event} must be registered`);
}
const keysFor = (event, payload = { node_id: "n1" }) =>
  WS_EVENT_MAP[event](payload).queryKeys.map(JSON.stringify);
const contains = (keys, key) => keys.includes(JSON.stringify(key));

const { settingsKeys } = await importModule("../src/hooks/useSettings.ts");
for (const event of ["snapshot_available", "timelapse_ready", "node_removed"]) {
  assert.ok(contains(keysFor(event), settingsKeys.mediaStorage()));
  assert.ok(!contains(keysFor(event), settingsKeys.list()));
}
assert.ok(!contains(keysFor("snapshot_fetch_failed"), settingsKeys.mediaStorage()));
let keys = keysFor("snapshot_available");
assert.ok(contains(keys, cameraKeys.latest("n1")));
assert.ok(contains(keys, cameraKeys.snapshots("n1")));
assert.ok(contains(keys, cameraKeys.storage("n1")));
assert.ok(!contains(keys, cameraKeys.timelapses("n1")), "a snapshot does not refetch timelapses");

keys = keysFor("snapshot_fetch_failed");
assert.ok(contains(keys, cameraKeys.latest("n1")));
assert.ok(contains(keys, cameraKeys.snapshots("n1")));

keys = keysFor("timelapse_ready");
assert.ok(contains(keys, cameraKeys.timelapses("n1")));
assert.ok(!contains(keys, cameraKeys.snapshots("n1")), "a render does not refetch snapshots");

// The families really are separable, and a camera event never touches another node.
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
for (const nodeId of ["n1", "n2"]) {
  queryClient.setQueryData(cameraKeys.latest(nodeId), { items: [snapshot()] });
  queryClient.setQueryData(cameraKeys.snapshots(nodeId), { items: [snapshot()] });
  queryClient.setQueryData(cameraKeys.timelapses(nodeId), { items: [] });
}
for (const key of WS_EVENT_MAP.snapshot_available({ node_id: "n1" }).queryKeys) {
  await queryClient.invalidateQueries({ queryKey: key });
}
assert.equal(queryClient.getQueryState(cameraKeys.latest("n1")).isInvalidated, true);
assert.equal(queryClient.getQueryState(cameraKeys.snapshots("n1")).isInvalidated, true);
assert.notEqual(queryClient.getQueryState(cameraKeys.timelapses("n1")).isInvalidated, true);
assert.notEqual(queryClient.getQueryState(cameraKeys.latest("n2")).isInvalidated, true);

// Reconnect (§78/§33): the whole cache is reconciled, so a camera event missed
// while disconnected is recovered by the REST read, not by replay.
await queryClient.invalidateQueries();
assert.equal(queryClient.getQueryState(cameraKeys.timelapses("n1")).isInvalidated, true);
assert.equal(queryClient.getQueryState(cameraKeys.latest("n2")).isInvalidated, true);

// ---------------------------------------------------------------------------
// Source fidelity
// ---------------------------------------------------------------------------

const tabSource = await source("../src/features/nodes/CameraTab.tsx");
const hookSource = await source("../src/hooks/useCamera.ts");
const apiSource = await source("../src/api/camera.ts");
const pageSource = await source("../src/features/nodes/NodeDetailPage.tsx");
const wsSource = await source("../src/providers/wsEventMap.ts");
const presentationSource = await source("../src/features/nodes/cameraPresentation.ts");
const css = await source("../src/features/nodes/CameraTab.css");

// §4 — hardware discovery is never the camera authority in the node detail path.
for (const [name, text] of [
  ["CameraTab", tabSource],
  ["useCamera", hookSource],
  ["cameraPresentation", presentationSource],
]) {
  assert.doesNotMatch(text, /has_camera/, `${name} must not use has_camera as camera authority`);
}

// §10, §42, §43, §44 — availability is read, never reconstructed.
assert.match(tabSource, /presentCameraAction\(actions\?\.camera_live\)/);
assert.match(tabSource, /presentCameraAction\(actions\?\.snapshot_request\)/);
assert.doesNotMatch(
  tabSource,
  /connectivity_status\s*===|power_policy\s*===|runtime_mode\s*===|safe_mode/,
  "no local connectivity, power, runtime or safe-mode gating of camera actions",
);
// The tab gets the node, the assessment-derived availability, and the applied
// revision its settings editor starts from. Matched as separate props rather
// than as one exact line so adding a prop is a review question, not a failure.
assert.match(pageSource, /<CameraTab[\s\S]{0,300}node=\{node\}/);
assert.match(pageSource, /<CameraTab[\s\S]{0,300}actions=\{assessmentActions\}/);
assert.match(
  pageSource,
  /<CameraTab[\s\S]{0,300}appliedRevision=\{detail\.appliedConfig\.data \?\? null\}/,
  "camera settings edit the applied revision, not an invented base",
);

// §12 — a stored snapshot is never labelled live.
assert.match(tabSource, /Latest snapshot ·/);
assert.match(tabSource, /showingLive \? \(/);
assert.doesNotMatch(tabSource, /setInterval|setTimeout/, "no timer simulates live, capture or render progress");

// Wired Camera Pass 4 supersedes the old deferred snapshot rule. The action
// uses the camera hook and correlates command capture_id with stored REST media;
// an ACK alone is not rendered as saved success.
assert.match(tabSource, /useTakeSnapshot\(nodeId\)/);
assert.match(tabSource, /ack_payload\?\.capture_id/);
assert.match(tabSource, /item\.capture_id === manualCaptureId/);
assert.match(tabSource, /manualSnapshot\?\.fetch_status === "stored"/);
assert.doesNotMatch(tabSource, /SNAPSHOT_REQUEST_PATH_EXISTS = false/);

// §17/§18 — history comes from the camera API in its canonical order.
assert.doesNotMatch(tabSource, /\.sort\(/, "snapshot order is the hub's, not the client's");
assert.match(tabSource, /loading="lazy"/, "thumbnails load lazily");

// §28/§30 — a render finishing is backend truth, played back as real video.
assert.match(tabSource, /<video[\s\S]*controls/);
assert.match(tabSource, /preload="metadata"/);

// §32 — events never become cache truth.
assert.doesNotMatch(tabSource, /setQueryData/);
assert.doesNotMatch(hookSource, /setQueryData/);

// §25/§31 — no second subscription or event registry in the camera surface.
assert.doesNotMatch(tabSource, /useChannel|addListener|new WebSocket/);
assert.match(pageSource, /useChannel\(`camera:\$\{nodeId\}`\)/);

// §47 — capture time is the backend's.
assert.doesNotMatch(tabSource, /Date\.now\(\)/);
assert.doesNotMatch(presentationSource, /Date\.now\(\)/);

// §63/§64 — central API + separable query keys.
assert.doesNotMatch(tabSource, /\bfetch\(|apiJsonRequest/, "no component-local fetches");
for (const family of ["latest", "snapshots", "timelapses", "timelapse", "storage"]) {
  assert.match(hookSource, new RegExp(`${family}:`), `cameraKeys.${family} must exist`);
}
assert.match(wsSource, /cameraKeys\.latest/);

// §24/§79 — no endpoints or fields the hub does not have.
for (const invented of ["renameTimelapse", "getTimelapsePosterUrl", "has_poster"]) {
  assert.doesNotMatch(apiSource, new RegExp(invented), `${invented} is not part of the camera wire`);
}

// §22/§58/§59 — stable image box, honest fit, tokens only.
assert.match(css, /aspect-ratio/);
assert.match(css, /object-fit: contain/);
assert.match(css, /prefers-reduced-motion/);
assert.match(css, /--touch-target-min/);
assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b|rgba?\(/, "Pass E styles use semantic tokens only");

// §52/§53 — the shared dialog carries focus trap, Escape and focus return.
assert.match(tabSource, /import \{ ModalDialog \}/);
assert.match(tabSource, /<ModalDialog[\s\S]*Stored snapshot/);

// §21/§76 — camera queries start only when the Camera tab is the active tab.
assert.match(
  pageSource,
  /activeTab === "overview" \? \([\s\S]*?\) : \([\s\S]*?<ActiveTabContent key=\{node.registration_id\} activeTab=\{activeTab\}/,
  "only the active tab's panel is mounted",
);
assert.match(
  pageSource,
  /if \(event\.key === "ArrowRight" \|\| event\.key === "ArrowLeft"[\s\S]*?setFocusedTab\(next\.id\);[\s\S]*?return;/,
  "arrow focus moves focus only — it never activates a tab",
);
assert.match(hookSource, /enabled: Boolean\(nodeId\) && enabled/);
assert.match(hookSource, /enabled: Boolean\(nodeId\) && Boolean\(timelapseId\)/);

// §67/§68/§69 — each camera resource keeps its own boundary.
assert.match(tabSource, /Snapshot history could not be loaded/);
assert.match(tabSource, /Timelapses could not be loaded/);
assert.match(tabSource, /Camera data could not be loaded/);

// §6/§9/§35 — the empty and failure states stay distinct.
assert.match(tabSource, /Waiting for the first image/);
assert.match(tabSource, /The latest image fetch failed/);
assert.match(tabSource, /No snapshots have been recorded/);
assert.match(tabSource, /No timelapses have been rendered/);
assert.doesNotMatch(tabSource, /No camera data/, "no catch-all empty surface");
assert.doesNotMatch(tabSource, /Camera offline|Capture failed|No camera\b/);

console.log("Node Detail Pass E contract checks passed.");
