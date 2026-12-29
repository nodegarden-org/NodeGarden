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

const info = await importModule("../src/features/nodes/nodeInfoPresentation.ts");
const nodeApi = await importModule("../src/api/nodeDetail.ts");
const commandApi = await importModule("../src/api/commands.ts");
const { ApiClientError } = await importModule("../src/api/client.ts");
const { nodeDetailKeys } = await importModule("../src/hooks/nodeDetailKeys.ts");
const { commandKeys } = await importModule("../src/hooks/useCommands.ts");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");

// ---------------------------------------------------------------------------
// Facts — nullability and per-field observation (§97, §98)
// ---------------------------------------------------------------------------

assert.equal(info.presentNullableFlag(true), "Yes");
assert.equal(info.presentNullableFlag(false), "No");
assert.equal(info.presentNullableFlag(null), "Unknown");
assert.equal(info.presentNullableFlag(undefined), "Unknown");

// A missing count is unavailable, never zero.
assert.equal(info.presentCounter(0), "0");
assert.equal(info.presentCounter(12), "12");
assert.equal(info.presentCounter(null), "Unknown");
assert.equal(info.presentNumber(null, " dBm"), "Unknown");
assert.equal(info.presentNumber(-71, " dBm"), "-71 dBm");
assert.equal(info.presentNumber(3.87, " V", 2), "3.87 V");
assert.equal(info.presentText(null), "Unknown");
assert.equal(info.presentText("   "), "Unknown");
assert.equal(info.presentText("1.4.2"), "1.4.2");
assert.equal(info.presentBytes(null), "Unknown");
assert.equal(info.presentBytes(0), "0 B");

// Runtime and sleep: an honest unknown stays unknown (§13, §14).
assert.equal(info.presentRuntimeMode(null), "Unknown");
assert.equal(info.presentRuntimeMode("safe_mode"), "Safe mode");
assert.equal(info.presentSleepSchedule("unknown"), "Unknown");
assert.equal(info.presentSleepSchedule("expected"), "Periodic check-ins expected");
assert.equal(info.presentSleepSchedule("not_expected"), "No sleep schedule");
assert.equal(info.presentSleepPhase("unknown"), "Unknown");
assert.equal(info.presentSleepPhase("sleeping"), "Sleeping");
assert.equal(info.presentInterval(null), "Unknown");
assert.equal(info.presentInterval(45), "45 s");
assert.equal(info.presentInterval(900), "15 min");

// Applied identity: unknown is never absent, and a known version survives (§18).
assert.deepEqual(info.presentAppliedIdentity(null).label, "Unknown");
assert.equal(
  info.presentAppliedIdentity({ applied_revision_status: "unknown", applied_version: null }).label,
  "Unknown",
);
assert.equal(
  info.presentAppliedIdentity({ applied_revision_status: "absent", applied_version: null }).label,
  "None",
);
assert.equal(
  info.presentAppliedIdentity({ applied_revision_status: "known", applied_version: 12 }).label,
  "v12",
);

// ---------------------------------------------------------------------------
// Diagnostics history shapes (§26, §27, §28, §99)
// ---------------------------------------------------------------------------

const rawPoints = [
  { timestamp: "2026-08-10T10:00:00Z", rssi: -60, wifi_reconnects: 4 },
  { timestamp: "2026-08-10T10:05:00Z", rssi: null, wifi_reconnects: null },
  { timestamp: "2026-08-10T10:10:00Z", rssi: -64, wifi_reconnects: 5 },
];
const rawSeries = info.gaugeSeries(rawPoints, (point) => point.rssi);
assert.deepEqual(rawSeries.map((point) => point.value), [-60, null, -64], "a missing value stays a gap");

const downsampledPoints = [
  { timestamp: "2026-08-10T10:00:00Z", rssi: { mean: -62, min: -70, max: -55 } },
  { timestamp: "2026-08-10T11:00:00Z", rssi: null },
];
assert.deepEqual(
  info.gaugeSeries(downsampledPoints, (point) => point.rssi, "mean").map((point) => point.value),
  [-62, null],
);
assert.deepEqual(
  info.gaugeSeries(downsampledPoints, (point) => point.rssi, "min").map((point) => point.value),
  [-70, null],
);
assert.deepEqual(
  info.gaugeSeries(downsampledPoints, (point) => point.rssi, "max").map((point) => point.value),
  [-55, null],
);
// A raw scalar has no minimum or maximum of its own — it is not invented.
assert.deepEqual(
  info.gaugeSeries(rawPoints, (point) => point.rssi, "min").map((point) => point.value),
  [null, null, null],
);
assert.equal(info.isDownsampled({ resolution: "1h" }), true);
assert.equal(info.isDownsampled({ resolution: "raw" }), false);
assert.equal(info.isDownsampled(undefined), false);

// Counters: cumulative, never averaged, never turned into a delta (§22, §23, §27).
const counterPoints = [
  { timestamp: "t1", wifi_reconnects: 10 },
  { timestamp: "t2", wifi_reconnects: 15 },
  { timestamp: "t3", wifi_reconnects: 2 },
  { timestamp: "t4", wifi_reconnects: 3 },
];
const segments = info.counterSegments(counterPoints, (point) => point.wifi_reconnects);
assert.equal(segments.length, 2, "a drop is a sequence boundary, not a negative delta");
assert.deepEqual(segments[0].points.map((point) => point.value), [10, 15]);
assert.deepEqual(segments[1].points.map((point) => point.value), [2, 3]);
assert.equal(info.latestCounterValue(counterPoints, (point) => point.wifi_reconnects), 3);
assert.equal(
  info.latestCounterValue([{ timestamp: "t1", wifi_reconnects: null }], (point) => point.wifi_reconnects),
  null,
  "a counter that never reported is unavailable, not zero",
);
// A null splits the sequence rather than being read as a value.
assert.equal(
  info.counterSegments(
    [{ timestamp: "t1", c: 1 }, { timestamp: "t2", c: null }, { timestamp: "t3", c: 2 }],
    (point) => point.c,
  ).length,
  2,
);

// ---------------------------------------------------------------------------
// Battery history (§29, §30, §31, §100)
// ---------------------------------------------------------------------------

const batteryPoints = [
  { timestamp: "t1", battery_voltage: 4.1, battery_percent: null, usb_present: true },
  { timestamp: "t2", battery_voltage: null, battery_percent: null, usb_present: true },
  { timestamp: "t3", battery_voltage: 3.9, battery_percent: 62, usb_present: null },
  { timestamp: "t4", battery_voltage: 3.8, battery_percent: 58, usb_present: false },
];
assert.deepEqual(
  info.gaugeSeries(batteryPoints, (point) => point.battery_percent).map((point) => point.value),
  [null, null, 62, 58],
  "a percent that was not reported stays null, never 0",
);
const usb = info.booleanSpans(batteryPoints, (point) => point.usb_present);
assert.deepEqual(usb.map((span) => span.value), [true, null, false], "USB is a discrete state timeline");
assert.equal(usb[0].start, "t1");
assert.equal(usb[0].end, "t2", "consecutive equal observations form one span");
assert.equal(usb[1].value, null, "unknown USB is its own state, never false");

// ---------------------------------------------------------------------------
// History failures (§32, §33, §34)
// ---------------------------------------------------------------------------

const telemetryDown = info.presentHistoryError(new ApiClientError({
  kind: "server", status: 503, message: "Telemetry store unreachable.", code: "telemetry_unavailable",
}));
assert.equal(telemetryDown.title, "Telemetry unavailable");
assert.equal(telemetryDown.request_must_change, false);
assert.doesNotMatch(telemetryDown.title, /no history/i, "a telemetry outage is not an empty history");

const tooLarge = info.presentHistoryError(new ApiClientError({
  kind: "validation", status: 422, message: "Raw range exceeds 10000 points.",
}));
assert.equal(tooLarge.title, "Range too large for raw resolution");
assert.equal(tooLarge.request_must_change, true, "an explicit raw request is never silently downgraded");
assert.equal(info.presentHistoryError(new Error("boom")).title, "History unavailable");

// ---------------------------------------------------------------------------
// Commands (§41, §42, §43, §102)
// ---------------------------------------------------------------------------

const command = (overrides = {}) => ({
  command_id: "cmd-1",
  node_id: "n1",
  cmd_type: "config",
  delivery_status: "pending",
  ack_status: null,
  ack_reason: null,
  origin: "user",
  expects_ack: true,
  restart_expected: false,
  config_version: 12,
  retry_count: 0,
  retry_of_command_id: null,
  delivery_attempts: 1,
  failure_reason: null,
  created_at: "2026-08-10T10:00:00Z",
  last_sent_at: null,
  acked_at: null,
  terminal_at: null,
  expires_at: null,
  retry: { availability: "blocked", reason_code: "not_retryable", reason_message: "This command cannot be retried." },
  ...overrides,
});

for (const [status, label] of [
  ["pending", "Pending"], ["sent", "Sent"], ["completed", "Completed"],
  ["failed", "Failed"], ["expired", "Expired"], ["superseded", "Superseded"],
]) {
  assert.equal(info.presentCommandLifecycle(command({ delivery_status: status })).delivery.label, label);
}

// Acknowledgement is a separate axis and is never folded into delivery.
assert.equal(info.presentCommandLifecycle(command()).ack, null, "no ack yet is its own state");
for (const [ack, label] of [
  ["applied", "Applied"], ["rejected", "Rejected"],
  ["started", "Started"], ["already_current", "Already current"],
]) {
  assert.equal(info.presentCommandLifecycle(command({ ack_status: ack })).ack.label, label);
}
const rejected = info.presentCommandLifecycle(command({
  delivery_status: "completed", ack_status: "rejected", ack_reason: "Pin 34 is input-only.",
}));
assert.equal(rejected.delivery.label, "Completed");
assert.equal(rejected.ack.label, "Rejected");
assert.equal(rejected.reason, "Pin 34 is input-only.");

// Retry follows the command's own availability, never its delivery status.
assert.equal(commandRetry(command({ delivery_status: "failed" })), false, "failed alone does not enable retry");
assert.equal(commandRetry(command({ retry: availability("immediate") })), true);
assert.equal(commandRetry(command({ retry: availability("queued_until_contact") })), true);
assert.equal(commandRetry(command({ delivery_status: "completed", retry: availability("blocked") })), false);
function commandRetry(value) { return info.commandRetryActivatable(value); }
function availability(value) { return { availability: value, reason_code: null, reason_message: null }; }

// ---------------------------------------------------------------------------
// Events (§36, §101)
// ---------------------------------------------------------------------------

assert.deepEqual([...info.TECHNICAL_EVENT_CATEGORIES], ["connectivity", "sensor", "lifecycle"]);
for (const invented of ["command", "firmware", "camera", "system"]) {
  assert.ok(
    !info.TECHNICAL_EVENT_CATEGORIES.includes(invented),
    `${invented} has no producer and must not be offered as a filter`,
  );
}
assert.equal(info.presentEventSeverity("critical"), "danger");
assert.equal(info.presentEventSeverity("error"), "danger");
assert.equal(info.presentEventSeverity("warning"), "attention");
assert.equal(info.presentEventSeverity("info"), "neutral");

// ---------------------------------------------------------------------------
// Wire — canonical URLs and cursor parameters (§38, §56, §103)
// ---------------------------------------------------------------------------

const originalFetch = globalThis.fetch;
const requests = [];
globalThis.fetch = async (url, init = {}) => {
  requests.push({ url: String(url).replace(/^.*\/api/, "/api"), method: init.method ?? "GET" });
  return new Response(JSON.stringify({ items: [], has_more: false, next_cursor: null, points: [] }), {
    status: 200, headers: { "Content-Type": "application/json" },
  });
};
await nodeApi.getNodeTechnicalEvents("n1", { limit: 25 });
await nodeApi.getNodeTechnicalEvents("n1", {
  limit: 25, beforeOccurredAt: "2026-08-10T09:00:00Z", beforeEventId: "ev-9",
});
await nodeApi.getNodeDiagnosticsHistory("n1", { range: "24h", resolution: "auto" });
await nodeApi.getNodeBatteryHistory("n1", { range: "7d", resolution: "1h" });
await commandApi.getNodeCommand("n1", "cmd-1");
assert.deepEqual(requests, [
  { url: "/api/nodes/n1/events?limit=25", method: "GET" },
  {
    url: "/api/nodes/n1/events?limit=25&before_occurred_at=2026-08-10T09%3A00%3A00Z&before_event_id=ev-9",
    method: "GET",
  },
  { url: "/api/data/diagnostics?node_id=n1&range=24h&resolution=auto", method: "GET" },
  { url: "/api/data/battery?node_id=n1&range=7d&resolution=1h", method: "GET" },
  { url: "/api/nodes/n1/commands/cmd-1", method: "GET" },
]);
globalThis.fetch = originalFetch;

// ---------------------------------------------------------------------------
// Realtime (§88–§93, §107, §108)
// ---------------------------------------------------------------------------

const keysFor = (event, payload = { node_id: "n1" }) =>
  WS_EVENT_MAP[event](payload).queryKeys.map(JSON.stringify);
const contains = (keys, key) => keys.includes(JSON.stringify(key));

let keys = keysFor("diagnostics_update");
assert.ok(contains(keys, nodeDetailKeys.diagnosticsHistoryRoot("n1")));
keys = keysFor("battery_update");
assert.ok(contains(keys, nodeDetailKeys.batteryHistoryRoot("n1")));
keys = keysFor("node_runtime_changed");
assert.ok(contains(keys, nodeDetailKeys.assessment("n1")));
keys = keysFor("command_status_changed", { node_id: "n1", cmd_type: "config" });
assert.ok(contains(keys, nodeDetailKeys.commands("n1")));
keys = keysFor("config_sync_changed");
assert.ok(contains(keys, nodeDetailKeys.configRevisions("n1")));

// Command detail and the paged list both sit under the command family, so one
// event reconciles them together and the event payload is never the truth.
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
queryClient.setQueryData(commandKeys.list("n1", { limit: 20 }), { pages: [] });
queryClient.setQueryData(commandKeys.detail("n1", "cmd-1"), command());
queryClient.setQueryData(nodeDetailKeys.eventsList("n1", { limit: 25 }), { pages: [] });
queryClient.setQueryData(commandKeys.detail("n2", "cmd-9"), command());
for (const key of WS_EVENT_MAP.command_status_changed({ node_id: "n1", cmd_type: "config" }).queryKeys) {
  await queryClient.invalidateQueries({ queryKey: key });
}
assert.equal(queryClient.getQueryState(commandKeys.list("n1", { limit: 20 })).isInvalidated, true);
assert.equal(queryClient.getQueryState(commandKeys.detail("n1", "cmd-1")).isInvalidated, true);
assert.notEqual(queryClient.getQueryState(commandKeys.detail("n2", "cmd-9")).isInvalidated, true);

// Reconnect reconciles every mounted Node Info resource through REST.
await queryClient.invalidateQueries();
assert.equal(queryClient.getQueryState(nodeDetailKeys.eventsList("n1", { limit: 25 })).isInvalidated, true);
assert.equal(queryClient.getQueryState(commandKeys.detail("n2", "cmd-9")).isInvalidated, true);

// ---------------------------------------------------------------------------
// Source fidelity
// ---------------------------------------------------------------------------

const tabSource = await source("../src/features/nodes/NodeInfoTab.tsx");
const presentationSource = await source("../src/features/nodes/nodeInfoPresentation.ts");
const pageSource = await source("../src/features/nodes/NodeDetailPage.tsx");
const jsonSource = await source("../src/components/JsonEvidence.tsx");
const hookSource = await source("../src/hooks/useNodeDetail.ts");
const commandHookSource = await source("../src/hooks/useCommands.ts");
const css = [
  await source("../src/features/nodes/NodeInfoTab.css"),
  await source("../src/components/JsonEvidence.css"),
].join("\n");

// §3 — Node Info is always usable; nothing gates the tab on a capability.
assert.match(pageSource, /<NodeInfoTab/);
assert.doesNotMatch(
  tabSource,
  /has_camera\s*(&&|\?|===\s*true)/,
  "hardware evidence is displayed, never turned into a capability",
);
assert.match(tabSource, /roster\.capabilities\.camera\.state === "usable"/, "the camera link asks the tab roster");

// §4 — no truth is recomputed here.
assert.doesNotMatch(tabSource, /Date\.now\(\)/);
assert.doesNotMatch(presentationSource, /Date\.now\(\)/);
assert.doesNotMatch(
  tabSource,
  /usb_present && |charging|isCharging/i,
  "USB plus battery is never turned into a charging claim",
);
assert.doesNotMatch(
  presentationSource,
  /rssi\s*[<>]|dbm\s*[<>]/i,
  "signal class comes from the backend, never from a browser threshold",
);
assert.doesNotMatch(
  tabSource,
  /localeCompare\(.*fw_version|semver|versionIsOlder/i,
  "no firmware currentness is computed from version strings",
);

// §11/§12 — per-field observation times.
for (const field of [
  "fw_version_observed_at", "fw_build_hash_observed_at",
  "power_policy_observed_at", "usb_present_observed_at",
  "battery_voltage_observed_at", "battery_percent_observed_at",
  "runtime_mode_observed_at", "ip_observed_at",
]) {
  assert.match(tabSource, new RegExp(field), `${field} must be shown with its own field`);
}

// §6 — internal lifecycle identity stays server-side.
assert.doesNotMatch(tabSource, /registration_generation|generation_id/);

// §52/§55 — the raw scope is the canonical resources and nothing invented.
assert.match(tabSource, /label="Node snapshot"/);
assert.match(tabSource, /Applied config/);
assert.match(tabSource, /Desired config/);
assert.match(tabSource, /label="Command payload"/);
assert.match(tabSource, /label="Acknowledgement"/);
assert.match(tabSource, /Calibration \$\{/);
assert.doesNotMatch(tabSource, /raw MQTT|sqlite|SELECT |node_runtime_state/i);
assert.doesNotMatch(tabSource, /password|credential|secret|token/i);

// §53/§81 — the viewer is read-only, copyable and speaks its result.
assert.match(jsonSource, /Copy \{label\}/);
assert.match(jsonSource, /role="status"/);
assert.match(jsonSource, /<pre className="ng-json-body" tabIndex=\{0\}/);
assert.doesNotMatch(jsonSource, /contentEditable|onChange/);

// §57/§59 — OTA availability is the assessment's, and a request is not an
// installation. P7: the single-node panel is the shared OTA one, fed with
// the assessment's ota_update (behaviour in test-ota-product.mjs).
assert.match(tabSource, /<NodeOtaPanel nodeId=\{node\.node_id\} action=\{actions\?\.ota_update \?\? null\} \/>/,
  "the node panel receives the assessment's own ota_update");
const otaPanelSource = await source("../src/features/firmware/NodeOtaPanel.tsx");
const otaRequestSource = await source("../src/features/firmware/OtaUpdateRequest.tsx");
assert.match(otaPanelSource, /action\?\.availability === "immediate"/);
assert.match(otaRequestSource, /A request is not an installation/);
for (const text of [tabSource, otaPanelSource, otaRequestSource]) {
  assert.doesNotMatch(text, /firmware updated|update complete/i);
}

// §72/§73/§76 — heavy work waits for activation, then for disclosure.
assert.match(hookSource, /enabled: Boolean\(nodeId\) && enabled/);
assert.match(commandHookSource, /enabled: Boolean\(nodeId\) && enabled/);
assert.match(commandHookSource, /enabled: Boolean\(nodeId\) && Boolean\(commandId\)/);
assert.match(tabSource, /\{open && children\(open\)\}/, "a closed disclosure renders nothing, so it fetches nothing");
assert.match(tabSource, /useNodeDiagnosticsHistory\(nodeId, \{ range, resolution \}, open\)/);
assert.match(tabSource, /useNodeBatteryHistory\(nodeId, \{ range, resolution \}, open\)/);
assert.match(tabSource, /useNodeTechnicalEvents\(nodeId, \{[^)]*\}, open\)/);
assert.match(
  pageSource,
  /activeTab === "overview" \? \([\s\S]*?\) : \([\s\S]*?<ActiveTabContent key=\{node.registration_id\} activeTab=\{activeTab\}/,
  "only the active tab's panel is mounted, so arrow focus fetches nothing",
);

// §38 — pagination uses the hub's cursor.
assert.match(commandHookSource, /getNextPageParam: \(lastPage\) => lastPage\.next_cursor/);
assert.match(hookSource, /getNextPageParam: \(lastPage\) => lastPage\.next_cursor/);
assert.doesNotMatch(tabSource, /\.sort\(/, "pages are not re-sorted in the client");

// §65/§66 — Node Info links into Config instead of duplicating its forms.
assert.match(tabSource, /Open Config/);
assert.doesNotMatch(tabSource, /useValidateConfig|usePushConfig|CalibrationWizard/);

// §68/§69 — every section carries its own boundary.
for (const message of [
  "Technical events could not be loaded",
  "Command history could not be loaded",
  "Calibration history could not be loaded",
  "The desired configuration could not be loaded",
]) assert.match(tabSource, new RegExp(message));

// §70/§71/§106 — cached evidence stays visible and qualified.
assert.match(tabSource, /Refreshing the node snapshot failed/);
assert.match(tabSource, /the last ones loaded successfully/);
assert.match(tabSource, /the last ones loaded\./);

// §77/§80/§82 — semantic facts, real disclosures, status in words.
assert.match(tabSource, /<dl className="ni-facts/);
assert.match(tabSource, /<dt>\{label\}<\/dt>/);
assert.match(tabSource, /aria-expanded=\{open\} aria-controls=\{bodyId\}/);
assert.match(tabSource, /Delivery: \{lifecycle\.delivery\.label\}/);
assert.match(tabSource, /Acknowledgement: \{lifecycle\.ack\?\.label \?\? "None yet"\}/);

// §79 — charts carry a textual summary.
assert.match(tabSource, /<figure className="ni-chart" aria-labelledby=\{captionId\}>/);
assert.match(tabSource, /<figcaption id=\{captionId\}>\{summary\}<\/figcaption>/);
assert.match(tabSource, /connectNulls=\{false\}/, "gaps in a series are drawn as gaps");

// §83/§85/§86 — contained scrolling, tokens only, no animated diagnostics.
assert.match(css, /overflow: auto/);
assert.match(css, /prefers-reduced-motion/);
assert.match(css, /--touch-target-min/);
assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b|rgba?\(/, "Pass F styles use semantic tokens only");

console.log("Node Detail Pass F contract checks passed.");
