import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { MemoryRouter } from "react-router-dom";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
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

const episodes = await importModule("../src/features/alerts/alertEpisodePresentation.ts");
const alertsApi = await importModule("../src/api/alerts.ts");
const { alertKeys } = await importModule("../src/hooks/useAlerts.ts");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");
const { formatTimestamp } = await importModule("../src/lib/formatters.ts");

const event = (overrides = {}) => ({
  alert_event_id: "ae-1",
  alert_rule_id: "ar-1",
  rule_name: "Nutrient EC",
  node_id: "n1",
  node_name: "Reservoir",
  measurement_id: "ec_1",
  alert_type: "threshold_breach",
  severity: "warning",
  title: "ec_1 below 1.2",
  trigger_value: 0.82,
  threshold_context: { operator: "lt", threshold_value: 1.2 },
  lifecycle_status: "open",
  resolution_source: null,
  closure_reason: null,
  triggered_at: "2026-08-13T16:43:00Z",
  last_triggered_at: "2026-08-13T16:43:00Z",
  resolved_at: null,
  created_at: "2026-08-13T16:43:00Z",
  ...overrides,
});

const { presentReading } = await importModule("../src/features/nodes/nodeDetailPresentation.ts");
const measurement = (open_episodes = [], overrides = {}) => ({
  device_id: "ec_1", measurement_id: "ec_1", display_name: "Nutrient EC",
  unit: "mS/cm", semantic_type: "conductivity", state: "stale",
  interpretation: "READY", semantically_assessable: true, has_reported: true,
  last_reported_at: "2026-08-13T17:02:00Z", order: 1,
  latest: { timestamp: "2026-08-13T17:02:00Z", value: 0.78, raw: null },
  error: null, active_calibration: null, calibration_workflow: null,
  living: {
    status: "red", reason: "open_alert", message: "EC alert remains open.",
    node_id: "n1", measurement_id: "ec_1", data_gap: "No recent reading.",
    open_alert_count: open_episodes.length,
  },
  open_episodes, ...overrides,
});
const present = (rows) => presentReading(measurement(rows), "n1", true);
assert.deepEqual(present([]).episodes, []);
assert.deepEqual(present([
  event({ lifecycle_status: "resolved", closure_reason: "measurement_recovered" }),
  event({ measurement_id: "ph_1" }), event({ node_id: "n2" }),
]).episodes, [], "other, closed or mismatched episodes cannot attach to this channel");
const repeated = event({ last_triggered_at: "2026-08-13T17:02:00Z", trigger_value: 0.79 });
assert.deepEqual(present([repeated]).episodes, [repeated]);
assert.equal(repeated.triggered_at, "2026-08-13T16:43:00Z");

// Hub order is authoritative. The browser does not rank or truncate it.
const critical = event({ alert_event_id: "c1", severity: "critical", title: "EC low" });
const many = [critical, event({ ...critical, alert_event_id: "c2" }),
  ...Array.from({ length: 203 }, (_, i) => event({ alert_event_id: "warn-" + i }))];
assert.deepEqual(present(many).episodes, many);
assert.equal(episodes.alertSeverityTone("error"), "warning");
assert.equal(episodes.alertSeverityTone("critical"), "danger");

// Exercise the production row with its real queries in a read-only server
// render. Only channel subscription and CSS are stubbed. SSR never fetches.
const importReadings = async (name) => (await runnerImport(
  fileURLToPath(new URL(`../src/features/nodes/${name}.tsx`, import.meta.url)), {
    root, plugins: [{
      name: "readings-ssr", enforce: "pre",
      resolveId(id) {
        if (id.endsWith("/hooks/useTheme")) return "\0theme";
        if (id.endsWith(".css")) return "\0no-style";
        if (id.endsWith("/providers/useWebSocket")) return "\0no-socket";
      },
      load(id) {
        if (id === "\0theme") return 'export function useTheme() { return {theme:"light"} }';
        if (id === "\0no-style") return "export default {}";
        if (id === "\0no-socket") return "export function useChannelEvent() {} export function useChannel() {}";
      },
    }],
  },
)).module;
const { ReadingsTab, ReadingsBoard } = await importReadings("ReadingsTab");
const { OverviewReadings } = await importReadings("DetailViews");
function renderReading(row, current = true, inventoryState = "current", View = ReadingsTab, scope) {
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
  const identity = { node_id: "n1", registration_id: "active", garden_id: "g1", system_id: "s1" };
  const revision = { applied_revision_status: "known", applied_version: 1 };
  const boardSource = {
    node: { ...identity, config: revision, provisioning_state: "provisioned", name: "Reservoir", discovered_at: "2026-08-12T09:00:00Z" },
    inventory: { ...identity, ...revision, coverage: { status: "known" }, items: [row], generated_at: "2026-08-13T17:05:00Z" },
    current,
  };
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(MemoryRouter, null, createElement(View, scope
      ? { scope, sources: [boardSource] }
      : { ...boardSource, inventoryState, onRetryInventory: () => {} })),
  ));
  assert.ok(!client.getQueryCache().getAll().some(({ queryKey }) =>
    queryKey[0] === "alerts" && queryKey[1] === "events" && queryKey[2] !== "infinite"));
  client.clear();
  return html;
}
const lost = renderReading(measurement(many));
for (const text of ["Critical", "EC alert remains open.", "No recent reading.", "Last known: 0.78",
  "Last trigger 0.82 mS/cm", "Open since", "+204 additional rules", "EC low", "Nutrient EC"]) {
  assert.ok(lost.includes(text), text);
}
assert.match(lost, /data-reading="overdue"/);
assert.doesNotMatch(lost, /data-reading="current"|aria-valuenow|All good/);
assert.equal((lost.match(/class="nd-active-episode /g) ?? []).length, 1);
for (const [current, inventoryState] of [[false, "current"], [true, "stale_due_to_error"], [true, "reconciling"]]) {
  const cached = renderReading(measurement([critical], { state: "ok" }), current, inventoryState);
  assert.match(cached, /Last known · Critical/);
  assert.match(cached, /Last known open alert episode/);
  assert.match(cached, /Last known: 0\.78/);
  assert.doesNotMatch(cached, /Open since|nd-reading-state-mark--(critical|ok)|data-reading="current"/);
}
const recovered = renderReading(measurement([], {
  state: "ok", latest: { value: 1.5 }, threshold_evidence: null,
  living: { ...measurement().living, status: "green", reason: "within_limits", message: "Within limits.", data_gap: null },
}));
assert.match(recovered, /No action needed/);
assert.match(recovered, /data-reading="current"[\s\S]*<span>1\.5<\/span>/);
assert.doesNotMatch(recovered, /nd-active-episode|Last known|Last trigger/);

// A buffered sample with a later timestamp must not obscure a cooldown breach.
const breach = { value: 38, unit: "°C", timestamp: "2026-08-13T16:47:00Z", receipt_time: false, current: true };
const conflict = measurement([], {
  device_id: "temp", measurement_id: "temp", display_name: "Water temperature",
  semantic_type: "temperature", unit: "°C", state: "ok", threshold_evidence: breach,
  latest: { value: 23, timestamp: "2026-08-13T17:02:00Z", raw: null },
  living: { ...measurement().living, measurement_id: "temp", reason: "threshold",
    message: "Above limit.", data_gap: null },
});
const measuredAt = formatTimestamp(breach.timestamp);
function assertBreach(confirmed) {
  assert.match(confirmed, /Critical/);
  assert.match(confirmed, /data-reading="current"[\s\S]*<span>38<\/span><small>°C<\/small>/);
  assert.ok(confirmed.includes("Breach measured " + measuredAt));
  assert.doesNotMatch(confirmed, /<span>23<\/span>|nd-active-episode|Open since/);
}
assertBreach(renderReading(conflict));
assertBreach(renderReading({ ...conflict, state: "stale", latest: null, has_reported: false, last_reported_at: null }));
for (const scope of [{ kind: "node", id: "n1" }, { kind: "garden", id: "g1" }, { kind: "system", id: "s1" }]) {
  for (const View of [OverviewReadings, ReadingsBoard]) {
    assertBreach(renderReading(conflict, true, "current", View, scope));
  }
}
for (const [row, current] of [
  [conflict, false],
  [{ ...conflict, threshold_evidence: { ...breach, current: false },
    living: { ...conflict.living, status: "neutral", reason: "overdue", message: "Reading overdue.", data_gap: "No recent reading." } }, true],
  [{ ...conflict, open_episodes: undefined }, true],
]) {
  const historical = renderReading(row, current);
  assert.match(historical, /Last known: 38 °C/);
  assert.ok(historical.includes("Breach measured " + measuredAt));
  assert.doesNotMatch(historical, /data-reading="current"|Last known: 23|aria-valuenow/);
}
const failed = renderReading({
  ...conflict, state: "failed",
  error: { code: "sensor_read_failed", message: "Probe read failed.", occurred_at: "2026-08-13T17:03:00Z" },
  living: { ...conflict.living, data_gap: "Water temperature · Reading failed." },
});
assert.match(failed, /Critical/);
assert.match(failed, /Last known: 38 °C/);
assert.ok(failed.includes("Breach measured " + measuredAt));
assert.match(failed, /Probe read failed\./);
assert.equal(failed.match(/Reading failed/g)?.length, 1);
assert.doesNotMatch(failed, /data-reading="current"|Last known: 23|aria-valuenow/);

const received = renderReading({ ...conflict, threshold_evidence: { ...breach, unit: null, receipt_time: true } });
assert.match(received, /Last known: 38<\/p>/, "never borrow the conflicting sample's unit");
assert.ok(received.includes("Breach received " + measuredAt));
assert.match(received, /Measurement time unconfirmed/);
assert.doesNotMatch(received, /Breach measured|data-reading="current"|aria-valuenow/);

const raw = renderReading(measurement([critical], {
  interpretation: "CALIBRATION_REQUIRED", semantically_assessable: false,
  latest: { value: null, raw: 1723 },
}));
assert.match(raw, /Raw signal 1723 ADC/);
assert.match(raw, /Calibration required/);
assert.match(raw, /Open since/);
assert.doesNotMatch(raw, /1723 mS\/cm|aria-valuenow/);

assert.equal(episodes.alertSeverityLabel("critical"), "Critical");
assert.equal(episodes.alertThresholdLabel({ operator: "lt", threshold_value: 1.2 }, "mS/cm"), "Below 1.2 mS/cm");
assert.equal(episodes.alertThresholdLabel({ operator: "gt", threshold_value: 30 }, "°C"), "Above 30 °C");
assert.equal(episodes.alertThresholdLabel({ operator: "outside_range", threshold_min: 5.5, threshold_max: 6.5 }, "pH"), "Outside 5.5–6.5 pH");

// Physical and administrative closure language remain semantically distinct.
assert.equal(episodes.alertClosureLabel("measurement_recovered"), "Returned to target");
assert.equal(episodes.alertClosureLabel("rule_disabled"), "Closed when rule was disabled");
assert.doesNotMatch(episodes.alertClosureLabel("rule_disabled"), /returned|normal|target/i);
assert.equal(episodes.alertClosureLabel("rule_changed"), "Closed when rule changed");
assert.equal(episodes.alertClosureLabel("rule_deleted"), "Closed when rule was deleted");
assert.equal(episodes.alertClosureLabel("node_removed"), "Closed when node was removed");
assert.equal(episodes.alertClosureLabel("node_moved"), "Closed when node was moved");
assert.equal(episodes.alertClosureLabel("node_generation_changed"), "Closed when node was reconfigured");
assert.equal(episodes.alertClosureLabel("manual"), "Closed manually");
assert.doesNotMatch(episodes.alertClosureLabel("manual"), /returned|normal|target/i);

// Cursor history uses the backend cursor verbatim.
const originalFetch = globalThis.fetch;
const requests = [];
globalThis.fetch = async (url) => {
  requests.push(String(url).replace(/^.*\/api/, "/api"));
  return new Response(JSON.stringify({ items: [], has_more: false, next_cursor: null }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
};
await alertsApi.getAlertEvents({
  nodeId: "n1",
  measurementId: "ec_1",
  limit: 20,
  beforeTriggeredAt: "2026-08-13T16:43:00Z",
  beforeAlertEventId: "ae-1",
});
assert.equal(requests[0], "/api/alerts/events?node_id=n1&measurement_id=ec_1&limit=20&before_triggered_at=2026-08-13T16%3A43%3A00Z&before_alert_event_id=ae-1");
globalThis.fetch = originalFetch;

const change = WS_EVENT_MAP.threshold_evidence_changed({ node_id: "n1", measurement_id: "temp" });
assert.deepEqual(change.queryKeys, [
  ["nodes", "detail", "n1", "inventory"],
  ["nodes", "detail", "n1", "assessment"],
  alertKeys.attention(),
  ["gardenHealth", "detail"],
], "a cooldown breach refreshes assessments and attention without invalidating the event list or journal");
assert.ok(change.debounceMs > 0);

// WebSocket events remain freshness signals for every REST Episode query.
for (const name of ["alert_triggered", "alert_resolved"]) {
  const keys = WS_EVENT_MAP[name]({ node_id: "n1" }).queryKeys;
  for (const resource of ["inventory", "assessment"]) {
    assert.ok(keys.some((key) => JSON.stringify(key) === JSON.stringify(["nodes", "detail", "n1", resource])));
  }
  assert.ok(
    WS_EVENT_MAP[name]({ node_id: "n1" }).queryKeys
      .some((key) => JSON.stringify(key) === JSON.stringify(alertKeys.events())),
    `${name} invalidates the Alert Episode REST family`,
  );
}

const readingsSource = await source("../src/features/nodes/ReadingsTab.tsx");
const hookSource = await source("../src/hooks/useAlerts.ts");
const dialogSource = await source("../src/features/alerts/RuleScopeDialog.tsx");

assert.doesNotMatch(readingsSource, /useAlertEvents|limit: 200|lifecycleStatus: "open"|healthEligible|presentReadingHealth/);
assert.match(readingsSource, /episodes\.length > 0 &&/, "no empty Episode panel");
assert.match(readingsSource, /primary\.title/);
assert.match(readingsSource, /"Open since" : "Opened"} \{formatRelativeTime\(primary\.triggered_at\)\}/);
assert.doesNotMatch(readingsSource, /formatRelativeTime\(primary\.last_triggered_at\)/);
assert.match(readingsSource, /Rule: \{primary\.rule_name \?\? "Unavailable"\}/);
assert.match(readingsSource, /alertClosureLabel\(event\.closure_reason\)/);
assert.match(readingsSource, /editableRule && \(\s*<button[\s\S]*onEdit\(editableRule, event.currentTarget\)/,
  "a missing/deleted Rule leaves evidence but no broken action");
const board = readingsSource.slice(readingsSource.indexOf("export function ReadingsBoard"), readingsSource.indexOf("function seriesLabel"));
assert.match(board, /setEpisodeEditor\(\{ rule, node \}\)/);
assert.match(board, /episodeEditor && \(\s*<RuleScopeDialog[\s\S]*initialRule=\{episodeEditor.rule\}/,
  "a foreign closure must not unmount the editor with the episode row");
assert.match(dialogSource, /useState<AlertRule \| "new" \| null>\(\(\) => initialRule \?\? null\)/, "Edit rule reuses the shared Rule editor without effect-owned state");
assert.doesNotMatch(readingsSource, />\s*(Resolve|Acknowledge|Dismiss|Snooze)\s*</i);
const incomplete = renderReading(measurement([], { open_episodes: undefined }));
assert.match(incomplete, /Current alert episodes are unavailable/);
assert.match(incomplete, /Last known: 0\.78/, "an unavailable episode list never deletes the reading");
assert.match(readingsSource, /Load older episodes/);
assert.match(hookSource, /useInfiniteAlertEvents[\s\S]*getNextPageParam: \(lastPage\) => lastPage\.next_cursor/);

console.log("Node Detail current Alert Episode contract checks passed.");
