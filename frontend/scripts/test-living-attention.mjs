import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";
import { QueryClient, QueryObserver } from "@tanstack/query-core";

const root = fileURLToPath(new URL("../", import.meta.url));
const load = async (path) => (await runnerImport(root + "src/" + path, { root })).module;
globalThis.window = { location: { origin: "http://hub.local" } };
const { attentionView, closureLabel } = await load("features/alerts/attentionModel.ts");
const { getAttentionWindow } = await load("api/alerts.ts");
const { WS_EVENT_MAP } = await load("providers/wsEventMap.ts");
const { applyQueryInvalidation, cancelAssessmentReads } = await load("providers/queryInvalidation.ts");
const { alertKeys } = await load("hooks/useAlerts.ts");

const quiet = { status: "green", reason: "within_limits", message: "Within limits",
  data_gap: null, node_id: null, measurement_id: null, open_alert_count: 0 };
const assessment = { attention_revision: "a", living: quiet, gardens: [] };
const empty = { items: [], total: 0, complete: true };
const partial = { ...empty, complete: false, total: null };
const snapshot = { attention_revision: "a", active: empty, recent: empty, verified_measurements: {},
  timezone: "Europe/Berlin", hub_now: "2026-10-27T12:00:00Z" };
const project = (data = snapshot, health = assessment, online = true, fresh = true, topology) =>
  attentionView(data, health, online, fresh, topology);
assert.ok(project().clear);
for (const read of [
  project({ ...snapshot, active: partial }), project({ ...snapshot, recent: partial }),
  project({ ...snapshot, attention_revision: null }), project(snapshot, { ...assessment, attention_revision: "b" }),
  project({ ...snapshot, active: { ...empty, total: 1 } }),
  project(snapshot, assessment, true, false), project(snapshot, assessment, false),
  project(snapshot, { ...assessment, living: { ...quiet, status: "neutral", reason: "no_limits" } }),
  project(snapshot, { ...assessment, living: { ...quiet, data_gap: "Missing channel" } }),
  attentionView(undefined, assessment, true, false),
]) assert.equal(read.clear, false);

const garden = { entity_id: "g", entity_type: "garden", availability: "available", snapshot_name: "Terrace" };
const node = { entity_id: "n", entity_type: "node", registration_id: "old", availability: "available", snapshot_name: "Tank" };
const owner = { node_id: "n", registration_id: "old", provisioning_state: "provisioned", garden_id: "g", system_id: null };
const topology = { gardens: [{ garden_id: "g", name: "Terrace", systems: [] }], nodes: [owner] };
const episode = { item_id: "alert:e", title: "Cool", item_type: "alert", context: { garden, system: null, node },
  time: { effective_date: "2026-10-25", effective_at: "2026-10-25T01:30:00+02:00", timezone: snapshot.timezone },
  alert_episode: { alert_event_id: "e", severity: "critical", lifecycle_status: "open",
    triggered_at: "2026-10-24T23:30:00Z", last_triggered_at: "2026-10-26T20:30:00Z",
    measurement_id: "water", unit_snapshot: "°C", trigger_value: 18.4,
    binding: { measurement_id: "water", device_id: "probe", unit: "°C", applied_version: 1, registration_id: "old" } } };
const active = { ...snapshot, active: { ...partial, items: [episode] },
  verified_measurements: { e: { semantic_type: "temperature", display_name: "Water temperature" } } };
const live = (data, sources = topology) => project(data, assessment, true, true, sources).active[0];
assert.equal(live(active).history, "/journal?event=alerts&date=2026-10-25&episode=e");
assert.equal(live(active).href, "/nodes/n/readings?focus=water&date=2026-10-25&episode=e&registration=old");
assert.equal(live(active).kind, "water_temperature");
assert.equal(live({ ...active, verified_measurements: {} }).href, "/nodes/n?registration=old");
assert.equal(live(active, { ...topology, nodes: [{ ...owner, registration_id: "new" }] }).href, undefined);
assert.equal(live(active, { ...topology, nodes: [{ ...owner, garden_id: "other" }] }).measurement, undefined);
assert.equal(live({ ...active, attention_revision: "stale" }).href, undefined);
const cached = project(active, assessment, false, false, topology);
assert.equal(cached.active[0].href, undefined);
assert.equal(cached.active[0].unit, "°C");
assert.equal(cached.active[0].event.trigger_value, 18.4);
assert.ok(!cached.activeComplete && !cached.closedComplete && !cached.clear);
assert.equal(project(active).closedComplete, true);

const offline = { type: "offline_node", garden_id: "g", system_id: null, node_id: "n",
  message: "Tank is offline", connectivity_status: "offline" };
const living = { ...quiet, node_id: "n", status: "amber", reason: "overdue", message: "Reading overdue" };
const health = { ...assessment, living, gardens: [{ ...topology.gardens[0], completeness: { primary_reason: offline },
  unassigned_nodes: [{ ...owner, living }] }] };
const monitoring = project(snapshot, health, true, true, topology);
assert.equal(monitoring.reasons[0].message, offline.message);
assert.equal(monitoring.reasons[0].href, "/nodes/n?registration=old");
assert.equal(monitoring.active.length, 0);
assert.ok(!monitoring.clear);
assert.deepEqual(project(snapshot, { ...health, attention_revision: "b" }).reasons, []);
assert.equal(project(snapshot, health, true, true, { nodes: [{ ...owner, registration_id: "new" }] }).reasons[0].href, undefined);
const labels = ["measurement_recovered", "manual", "rule_disabled", "rule_changed", "rule_deleted", "node_removed",
  "node_moved", "node_generation_changed", "topology_changed", "legacy_duplicate"].map(closureLabel);
assert.equal(new Set(labels).size, 10);
assert.equal(labels[0], "Returned to target");
for (const label of labels.slice(1)) assert.doesNotMatch(label, /recovered|returned to target/i);

const signal = new AbortController().signal;
globalThis.fetch = async (url, options) => {
  assert.equal(url.pathname, "/api/alerts/attention");
  assert.equal(options.method, "GET");
  assert.equal(options.cache, "no-store");
  assert.equal(options.signal, signal);
  throw new TypeError("No connection");
};
await assert.rejects(getAttentionWindow(signal), error => error.kind === "network");
const key = alertKeys.attention();
const affects = event => WS_EVENT_MAP[event]({ node_id: "n" }).queryKeys.some(prefix =>
  prefix.every((part, i) => part === key[i]));
for (const name of ["alert_triggered", "alert_resolved", "alert_retriggered", "alert_rule_updated",
  "node_removed", "node_updated", "config_sync_changed", "node_provisioned"]) assert.ok(affects(name), name);
assert.equal(affects("sensor_reading"), false);

// An initial GET can still be in flight when a committed event or reconnect arrives.
for (const cause of ["alert_triggered", "reconnect"]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const first = Promise.withResolvers();
  const next = Promise.withResolvers();
  const seen = [];
  let requests = 0;
  const observer = new QueryObserver(client, { queryKey: key,
    queryFn: () => ++requests === 1 ? first.promise : next.promise });
  const stop = observer.subscribe(({ data }) => { if (data) seen.push(data.attention_revision); });
  if (cause === "reconnect") {
    await cancelAssessmentReads(client);
    void client.invalidateQueries();
  } else applyQueryInvalidation(WS_EVENT_MAP[cause]({ node_id: "n" }), client, new Map());
  assert.equal(requests, 2);
  next.resolve({ ...active, attention_revision: "new" });
  await new Promise(resolve => setImmediate(resolve));
  first.resolve(snapshot);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(seen, ["new"]);
  stop();
  client.clear();
}
console.log("PASS Living Attention coverage, provenance, identity, closures, GET failure, WS and reconnect races");
