import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = { location: { protocol: "http:", host: "localhost", origin: "http://localhost" } };
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root },
)).module;

const presentation = await importModule("../src/features/nodes/nodeDetailPresentation.ts");
const model = await importModule("../src/features/nodes/nodeDetailModel.ts");

const reason = (message = "Canonical reason") => ({
  code: "canonical_reason", message, device_id: null, measurement_id: null,
  observed_at: null, count: null,
});
const trust = (status, primary_reason = null) => ({ status, primary_reason, reasons: [] });
assert.deepEqual(presentation.presentTrust(trust("reliable")), { label: "Reliable", message: null });
assert.equal(presentation.presentTrust(trust("attention", reason())).label, "Limited");
assert.equal(presentation.presentTrust(trust("unreliable", reason())).label, "Unreliable");
assert.deepEqual(presentation.presentTrust(trust("unknown")), {
  label: "Unavailable",
  message: "NodeGarden cannot currently assess this instrument.",
});

const completeness = (status) => ({
  status, primary_reason: status === "incomplete" || status === "unknown" ? reason() : null,
  reasons: [], expected_count: 3, reporting_count: 2, never_reported_count: 0,
  stale_count: 0, failed_count: 1, unknown_count: 0,
});
assert.equal(presentation.presentCompleteness(completeness("complete")).visible, false);
assert.equal(presentation.presentCompleteness(completeness("not_applicable")).visible, false);
assert.equal(presentation.presentCompleteness(completeness("incomplete")).label, "Evidence incomplete");
assert.equal(presentation.presentCompleteness(completeness("unknown")).label, "Evidence coverage unavailable");

const item = (overrides = {}) => ({
  device_id: "air_1", measurement_id: "air_temp_1", display_name: "Air temperature",
  unit: "°C", semantic_type: "temperature", state: "ok",
  interpretation: "READY", semantically_assessable: true, has_reported: true,
  last_reported_at: "2026-08-09T10:00:00Z", order: 4,
  latest: { timestamp: "2026-08-09T10:00:00Z", value: 23.4, raw: null, uncalibrated: false, unscaled: false, runtime_mode: "continuous" },
  error: null, active_calibration: null, calibration_workflow: null,
  ...overrides,
});
const alert = (severity) => ({
  alert_event_id: `a-${severity}`, alert_rule_id: "r1", rule_name: "Rule", node_id: "n1",
  node_name: "Node", measurement_id: "air_temp_1", alert_type: "threshold", severity,
  title: `${severity} event`, trigger_value: 1, threshold_context: {}, lifecycle_status: "open",
  resolution_source: null, triggered_at: "2026-08-09T09:00:00Z", last_triggered_at: "2026-08-09T09:00:00Z",
  resolved_at: null, created_at: "2026-08-09T09:00:00Z",
});
const living = (status, message, data_gap = null) => ({
  status, message, data_gap, reason: "hub_code", open_alert_count: 0,
  node_id: "n1", measurement_id: "air_temp_1",
});
const reading = (verdict, overrides = {}, current = true) =>
  presentation.presentReading(item({ living: verdict, open_episodes: [], ...overrides }), "n1", current);
for (const [status, label] of [
  ["green", "All good"], ["amber", "Needs attention"], ["red", "Critical"], ["neutral", "Not assessed"],
]) {
  const view = reading(living(status, "Hub reason"));
  assert.equal(view.verdict.label, label, "the same sample can have any Hub-supplied verdict");
  assert.equal(view.verdict.reason, "Hub reason");
  assert.equal(view.valueKind, "current");
}

const critical = living("red", "Episode remains open.", "Reading failed.");
const failed = reading(critical, {
  state: "failed", error: { code: "read_failed", message: "Probe read failed.", occurred_at: "2026-08-09T10:00:00Z" },
  latest: null, open_episodes: [alert("critical")],
});
assert.equal(failed.technical.label, "Reading failed");
assert.equal(failed.valueKind, "none");
assert.equal(failed.verdict.label, "Critical");
assert.equal(failed.verdict.dataGap, "Reading failed.");
assert.equal(failed.episodes[0].severity, "critical");
const stale = reading(living("amber", "Open warning", "Reading overdue."), {
  state: "stale", open_episodes: [alert("warning")],
});
assert.equal(stale.technical.label, "Reading is stale");
assert.equal(stale.valueKind, "last");
assert.equal(stale.verdict.label, "Needs attention");
assert.equal(stale.verdict.dataGap, "Reading overdue.");
for (const [status, reason] of [["neutral", "Waiting for first reading"], ["amber", "First reading overdue"]]) {
  const never = reading(living(status, reason), { state: "stale", has_reported: false, latest: null, last_reported_at: null });
  assert.equal(never.valueKind, "none");
  assert.equal(never.verdict.reason, reason);
  assert.equal(never.verdict.label, status === "neutral" ? "Not assessed" : "Needs attention");
}
const unknown = reading(living("neutral", "Evidence unavailable"), { state: "unknown" });
assert.equal(unknown.technical.label, "Reading status unavailable");
assert.equal(unknown.verdict.state, "not_assessed");
assert.equal(unknown.valueKind, "last");
const cached = reading(critical, { open_episodes: [alert("critical")] }, false);
assert.equal(cached.verdict.label, "Last known · Critical");
assert.equal(cached.verdict.state, "not_assessed");
assert.equal(cached.episodes.length, 1);
assert.equal(cached.valueKind, "last");
assert.equal(reading(undefined).verdict.state, "not_assessed", "an older Hub has no current assessment");
assert.equal(reading(living("green", "OK"), { open_episodes: undefined }).verdict.state, "not_assessed", "a partial inventory cannot claim current green");
assert.equal(reading(living("green", "OK"), {}, false).verdict.state, "not_assessed");
const expected = item({ living: living("green", "Current"), open_episodes: [] });
assert.equal(presentation.hasReadingEvidence(expected, "n1"), true);
assert.equal(presentation.hasReadingEvidence(expected, "n2"), false);
assert.equal(presentation.hasReadingEvidence({ ...expected, measurement_id: "other" }, "n1"), false);
assert.equal(presentation.hasReadingEvidence({ ...expected, living: { ...expected.living, open_alert_count: 1 } }, "n1"), false);
assert.equal(presentation.hasReadingEvidence({ ...expected, open_episodes: null }, "n1"), false);
assert.equal(presentation.formatScalar(true), "True");
assert.equal(presentation.numericHistoryApplies(item({ semantic_type: "state", latest: { ...item().latest, value: true } })), false);

const inventory = ({ items = [{}], coverage = "known", identity = { applied_revision_status: "known", applied_version: 12 } } = {}) => ({
  node_id: "n1", ...identity,
  coverage: { status: coverage, applied_revision_present: identity.applied_revision_status === "known" ? true : null, applied_config_loaded: coverage === "known" },
  has_any_calibratable_target: false, device_actions: [], items, generated_at: "2026-08-09T10:00:00Z",
});

// Render each REST arrival separately against the real page and cache. All
// observations have the same registration and Applied revision.
const { module: { NodeDetailPage, JournalEditorProvider, WSContext, nodeDetailKeys: keys, circuit } } = await runnerImport("virtual:detail", {
  root, plugins: [{
    name: "node-detail-ssr",
    enforce: "pre",
    resolveId(id) {
      if (id === "virtual:detail") return "\0detail";
      if (id === "../../design-system/product/livingCircuit") return "\0circuit";
      if (id.endsWith(".css")) return "\0css";
    },
    load(id) {
      if (id === "\0css") return "export default {}";
      // Observe the real hook's inputs during server rendering. No effects
      // run here, so the check does not generate a synthetic receipt.
      if (id === "\0circuit") return `
        import { useLivingCircuit as original } from "/src/design-system/product/livingCircuit.ts";
        export const circuit = {};
        export function useLivingCircuit(seq, reduced, enabled) {
          Object.assign(circuit, { seq, enabled });
          return original(seq, reduced, enabled);
        }
      `;
      if (id === "\0detail") return `
        export { circuit } from "../../design-system/product/livingCircuit";
        export { default as NodeDetailPage } from "/src/features/nodes/NodeDetailPage.tsx";
        export { JournalEditorProvider } from "/src/features/journal/JournalComposer.tsx";
        export { WSContext } from "/src/providers/WebSocketContext.ts";
        export { nodeDetailKeys } from "/src/hooks/nodeDetailKeys.ts";
      `;
    },
  }],
});
const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
const node = { node_id: "n1", registration_id: "active" };
const revision = { applied_revision_status: "known", applied_version: 12 };
const snapshotAt = (connectivity_status) => client.setQueryData(keys.node("n1"), {
  ...node, name: "Node", provisioning_state: "provisioned", config: revision, connectivity_status, runtime_mode: "continuous",
});
const inventoryAt = (generated_at, verdict) => client.setQueryData(keys.inventory("n1"), {
  ...inventory({ items: [item({
    living: verdict, open_episodes: verdict.open_alert_count ? [alert("critical")] : [],
  })] }), ...node, generated_at, living: verdict,
});
const assessmentAt = (generated_at, verdict, connectivity_status) => client.setQueryData(keys.assessment("n1"), {
  ...node, ...revision, generated_at, living: verdict, freshness: { connectivity_status },
  trust: trust(connectivity_status === "stale" ? "attention" : "reliable"),
  completeness: completeness(connectivity_status === "stale" ? "incomplete" : "complete"),
  preconditions: { power: { runtime_mode: "continuous", power_policy: "wired" }, signal: { signal_class: "good" }, config: { sync_status: "in_sync" } },
});
function header(status = "connected") {
  const html = renderToStaticMarkup(h(QueryClientProvider, { client },
    h(WSContext.Provider, { value: { status, reconnectedAt: 0 } },
      h(MemoryRouter, { initialEntries: ["/nodes/n1/readings"] },
        h(Routes, null, h(Route, { path: "/nodes/:nodeId/readings", element: h(JournalEditorProvider, null, h(NodeDetailPage)) }))))));
  return (html.split('<div class="ngds-assessment"')[1]?.replace(/^[^>]+>/, "") ?? html).replace(/<[^>]+>/g, " ");
}
const edge = "2026-08-09T10:04:00Z", overdue = "2026-08-09T10:04:01Z", restored = "2026-08-09T10:12:10Z";
const green = expected.living, late = living("amber", "Reading overdue."), open = { ...critical, open_alert_count: 1 };
snapshotAt("online");
inventoryAt(edge, green);
assessmentAt("2026-08-09T10:03:59Z", green, "online");
assert.match(header(), /^\s*No action needed/, "stable refresh may have different generation times");
assessmentAt(overdue, late, "stale");
assert.doesNotMatch(header(), /No action needed|All good/, "older inventory cannot clear the newer stale assessment");
assert.match(header(), /Last known · Needs attention.*Node is stale/);
inventoryAt(overdue, late);
assert.match(header(), /Current assessment unavailable/, "snapshot still online");
snapshotAt("stale");
assert.match(header(), /^\s*Needs attention/);
inventoryAt(restored, green);
assert.match(header(), /Last known · Needs attention/, "older assessment awaiting confirmation");
assessmentAt(restored, green, "online");
assert.match(header(), /Current assessment unavailable/, "snapshot still stale");
snapshotAt("online");
assert.match(header(), /^\s*No action needed/);
assessmentAt("2026-08-09T10:12:30Z", open, "online");
assert.match(header(), /Last known · Critical/, "inventory still green");
inventoryAt("2026-08-09T10:12:30Z", open);
snapshotAt("stale");
assert.match(header(), /Last known · Critical/, "contact changed without a recovery");
assessmentAt("2026-08-09T10:17:00Z", late, "stale");
assert.match(header(), /Last known · Critical/, "one response alone cannot confirm a closure");
const gap = { ...open, data_gap: "Reading overdue." };
assessmentAt("2026-08-09T10:17:00Z", gap, "stale");
assert.match(header(), /Last known · Critical.*Reading overdue/, "a data gap matters even with identical status");
inventoryAt("2026-08-09T10:17:00Z", gap);
assert.match(header(), /^\s*Critical.*Node is stale/);
snapshotAt("online");
assessmentAt("2026-08-09T10:18:00Z", green, "online");
assert.match(header(), /Last known · Critical/);
inventoryAt("2026-08-09T10:18:00Z", green);
assert.match(header(), /^\s*No action needed/, "confirmed recovery");
assert.match(header("disconnected"), /Last known · All good.*Current assessment unavailable/);
assert.equal(circuit.enabled, false, "disconnected sensor");
await client.invalidateQueries({ queryKey: keys.inventory("n1"), refetchType: "none" });
assert.match(header(), /Last known · All good.*Current assessment unavailable/);
assert.deepEqual(circuit, { seq: 0, enabled: true }, "an invalidated verdict must not silence a connected sensor or replay old readings");
client.setQueryData(keys.inventory("n1"), (previous) => ({ ...previous, items: [] }));
header();
assert.equal(circuit.enabled, false, "a node without sensor channels has no receipt path");
client.setQueryData(keys.inventory("n1"), (previous) => ({ ...previous, node_id: "n2" }));
assert.match(header(), /Refreshing node identity/);
client.clear();

const roster = (inventoryResource, cameraResource) => model.buildNodeTabRoster({ provisioning_state: "provisioned", inventory: inventoryResource, applied_camera: cameraResource });
const sensor = roster({ state: "ready", data: inventory() }, { state: "ready", data: "absent" });
assert.equal(model.resolveNodeTabSelection(null, sensor).active_tab, "readings");
const cameraOnly = roster({ state: "ready", data: inventory({ items: [] }) }, { state: "ready", data: "present" });
assert.deepEqual(cameraOnly.tabs.map((tab) => tab.id), ["camera", "config", "node-info"]);
assert.equal(model.resolveNodeTabSelection(null, cameraOnly).active_tab, "camera");
const both = roster({ state: "ready", data: inventory() }, { state: "ready", data: "present" });
assert.equal(model.resolveNodeTabSelection("camera", both).active_tab, "camera");
const unknownCoverage = roster({ state: "ready", data: inventory({ items: [], coverage: "unknown" }) }, { state: "error" });
assert.equal(unknownCoverage.capabilities.readings.state, "unavailable");
assert.equal(unknownCoverage.capabilities.camera.state, "unavailable");
assert.equal(model.resolveNodeTabSelection("camera", unknownCoverage).needs_history_replace, true);
const cameraRemoved = roster({ state: "ready", data: inventory() }, { state: "ready", data: "absent" });
assert.equal(model.resolveNodeTabSelection(null, cameraRemoved, "camera").active_tab, "config");

const pageSource = await readFile(new URL("../src/features/nodes/NodeDetailPage.tsx", import.meta.url), "utf8");
const readingsSource = await readFile(new URL("../src/features/nodes/ReadingsTab.tsx", import.meta.url), "utf8");
const actionsSource = await readFile(new URL("../src/features/nodes/NodeHeaderActions.tsx", import.meta.url), "utf8");
const routesSource = await readFile(new URL("../src/app/routes.tsx", import.meta.url), "utf8");
const pageCss = await readFile(new URL("../src/features/nodes/NodeDetailPage.css", import.meta.url), "utf8");
const readingsCss = await readFile(new URL("../src/features/nodes/ReadingsTab.css", import.meta.url), "utf8");

assert.match(routesSource, /nodes\/:nodeId\/:tabId[^\n]+NodeDetailPage/, "deep links use the same node detail surface");
assert.match(pageSource, /<Breadcrumbs items=\{\[/);
assert.match(pageSource, /href: `\$\{garden\}\/systems\/\$\{encodeURIComponent\(node\.system_id\)\}/);
assert.match(pageSource, /role="tablist"/);
assert.match(pageSource, /role="tab"/);
assert.match(pageSource, /aria-disabled=\{tab\.state === "unavailable"\}/);
assert.match(pageSource, /ArrowRight[\s\S]*setFocusedTab/);
assert.match(pageSource, /event\.key === "Enter" \|\| event\.key === " "/);
assert.match(pageSource, /navigate\(normalizedPath, \{ replace: true, state: location.state \}\)/);
assert.match(pageSource, /tabRefs\.current\.get\("overview"\)\?\.focus\(\)/);
assert.match(pageSource, /useChannelEvent\(`data:\$\{nodeId\}`, "sensor_reading"/);
for (const channel of ["nodes", "alerts", "commands:", "camera:"]) {
  assert.equal(pageSource.includes(`useChannel(\`${channel}`) || pageSource.includes(`useChannel("${channel}")`), true, `${channel} realtime channel reaches the visible page`);
}
assert.match(pageSource, /useNodeRemovedSignal/);
assert.match(pageSource, /actionWillQueue\(detail\.assessment\.data\.actions\.find\)/, "Find queue truth uses the Pass B action model");
const boardSource = await readFile(new URL("../src/features/nodes/measurementBoard.ts", import.meta.url), "utf8");
const cardSource = await readFile(new URL("../src/design-system/product/MeasurementCard.tsx", import.meta.url), "utf8");
assert.match(boardSource, /for \(const item of inventory\.items\)/, "cards stay in backend order");
assert.doesNotMatch(boardSource, /inventory\.items[\s\S]{0,80}\.sort\(/);
assert.match(readingsSource, /enabled: numeric && channel\.node\.config\?\.applied_version/, "details require a selected numeric channel and matching configuration");
assert.match(cardSource, /aria-expanded=\{controls \? false : undefined\}/);
assert.match(cardSource, /aria-controls=\{controls\}/);
assert.match(readingsSource, /selected\)\?\.value \?\? "7d"/, "7-day default");
assert.match(readingsSource, /measurementId: channel\?\.item\.measurement_id/, "detail is scoped to the disclosed measurement");
assert.match(readingsSource, /useChannelEvent\(`data:\$\{node\.node_id[\s\S]*"sensor_reading"/);
assert.match(readingsSource, /lifecycleStatus: "resolved"/, "only history uses the paged events API");
assert.match(readingsSource, /presentReading\(item, node\.node_id, current\)/);
assert.match(readingsSource, /sources\.map\([\s\S]*<ReadingEvents key=\{node.node_id\}/);
assert.match(pageSource, /<TechnicalFacts[\s\S]*"Instrument trust"/);
const { nodeView, nodeDestination, readingsHref } = (await runnerImport(
  fileURLToPath(new URL("../src/features/nodes/detailViewModel.ts", import.meta.url)), { root },
)).module;
const path = "/nodes/node_1";
const query = "?focus=ph&compare=ec&range=24h&quantity=ph&action=1";
assert.equal(nodeView(path, "", "node_1"), "overview");
assert.equal(nodeView(path, query, "node_1"), "readings");
for (const view of ["camera", "config", "node-info", "readings", "overview"]) {
  const dest = nodeDestination("node_1", view, query);
  assert.equal(nodeView(dest.pathname, dest.search, "node_1"), view);
  for (const [key, value] of new URLSearchParams(query)) assert.equal(new URLSearchParams(dest.search).get(key), value);
}
assert.equal(readingsHref(path, query, "ph", true), path + "/readings?focus=ph&range=24h&quantity=ph&action=1");
const focus = new URL(readingsHref("/gardens/g_1/systems/s_2", query, "node_1:ph", false), "https://example.invalid");
assert.equal(focus.searchParams.get("tab"), "readings");
assert.equal(focus.searchParams.get("focus"), "node_1:ph");
assert.equal(focus.searchParams.has("compare"), false);
assert.doesNotMatch(pageSource, /trust\.tone|completeness\.tone|nd-precondition--/);
assert.ok(pageSource.includes("detail.roster_is_current && !detail.registrationChanged"));
assert.match(pageSource, /if \(detail\.registrationChanged\)/);
assert.match(readingsSource, /first && !second && \([\s\S]*<ChannelEvents channel=\{first\}/, "alert history stays lazy until disclosure");
assert.doesNotMatch(readingsSource, /humanizeMeasurement|split\("_"\)|titleCase/);
assert.match(actionsSource, /aria-disabled=\{!available\}/);
assert.match(actionsSource, /isActionActivatable\(action\)/, "identity actions use Pass B availability semantics");
assert.match(actionsSource, /nextTrapTarget/);
assert.match(actionsSource, /ArrowDown/);
assert.match(actionsSource, /event\.key === "Escape"/);
const removalSource = await readFile(new URL("../src/features/nodes/RemoveRegistration.tsx", import.meta.url), "utf8");
assert.match(actionsSource, /<RemoveRegistration/);
assert.match(removalSource, /deleteNode\(id,registration\)/);
assert.match(removalSource, /active\.registration_id !== registration/);
assert.match(removalSource, /confirmRemoval\(id, registration\)/);
assert.match(pageSource, /watchRemoval\(nodeId, registration/);
const { watchRemoval, confirmRemoval } = await importModule("../src/features/nodes/removalRequests.ts");
const returns = [];
const leave = watchRemoval("n1", "old", () => returns.push("configuration"));
leave();
confirmRemoval("n1", "old"); // no return from Journal
const other = watchRemoval("n2", "old", () => returns.push("foreign"));
const next = watchRemoval("n1", "new", () => returns.push("replacement"));
watchRemoval("n1", "old", () => returns.push("overview"));
confirmRemoval("n1", "old");
confirmRemoval("n1", "old"); // HTTP and WebSocket, in either order
assert.deepEqual(returns, ["overview"]);
other();
next();
// Deleting a node destroys its camera media, so the dialog has to say that
// BEFORE the button — and must not go on claiming the media is retained.
assert.match(
  removalSource,
  /stored camera snapshots and timelapses will be permanently deleted, including media from previous reinstallations/,
  "the destructive camera-media consequence is stated in the remove dialog",
);
assert.match(removalSource, /Save the pictures and videos you need first/);
const { MediaRemovalNotice } = await importModule("../src/features/nodes/MediaRemovalNotice.tsx");
const afterReload = (state, registration, cleanup = 0) => {
  const freshClient = new QueryClient();
  freshClient.setQueryData(["media-removals"], {
    items: state ? [{node_id: "a", registration_id: "original", state}] : [],
    recovery_pending: state === "media_restore_pending" ? 1 : 0,
    cleanup_pending: cleanup,
  });
  const html = renderToStaticMarkup(h(QueryClientProvider, {client: freshClient},
    h(MediaRemovalNotice, {node: registration ? {node_id: "a", registration_id: registration} : undefined})));
  freshClient.clear();
  return html;
};
assert.match(afterReload("media_removal_cancelled", "original"), /permanently deleted no camera files/);
assert.match(afterReload("media_restore_pending", "original"), /Do not retry removal/);
assert.match(afterReload("media_removal_started", "original"), /Wait for removal/);
assert.equal(afterReload("media_restore_pending", "replacement"), "");
assert.match(afterReload(null, null, 1), /registration ended.*cleanup automatically/);
assert.match(afterReload("media_restore_pending", null), /Camera recovery pending.*Keep the storage connected/);
const bothPending = afterReload("media_restore_pending", null, 1);
assert.match(bothPending, /Camera recovery pending.*contact support.*Camera cleanup pending.*Do not repeat removal/);
assert.doesNotMatch(afterReload("media_restore_pending", "original", 1), /Camera cleanup pending/);
assert.equal(afterReload(null, null), "");
assert.match(removalSource, /nc-life__warning/,
  "the camera-media consequence carries the danger treatment");
assert.match(removalSource, /Other grow history follows its normal retention/);
assert.doesNotMatch(
  removalSource,
  /calibrations, alerts, events, and retained media keep their normal retention/,
  "the dialog no longer promises retained media it now deletes",
);
assert.match(removalSource, /won’t be reset or reflashed/);
assert.doesNotMatch(`${pageCss}\n${readingsCss}`, /#[0-9a-fA-F]{3,8}\b|rgba\(/, "Pass C styles use tokens");
assert.match(`${pageCss}\n${readingsCss}`, /min-height: var\(--touch-target-min\)/);
assert.match(`${pageCss}\n${readingsCss}`, /prefers-reduced-motion/);

for (const forbidden of ["worstHealth", "split(\"_\")", "titleCase", "desired_config", "RSSI threshold", "battery threshold"]) {
  assert.equal(`${pageSource}\n${readingsSource}`.includes(forbidden), false, `${forbidden} is absent from Pass C`);
}

console.log("Node Detail Pass C contract checks passed.");
