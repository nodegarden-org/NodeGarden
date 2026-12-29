import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";
import { QueryClient } from "@tanstack/react-query";

globalThis.window = { location: { origin: "http://localhost", protocol: "http:", host: "localhost" } };
const load = async path => (await runnerImport(fileURLToPath(new URL("../src/" + path, import.meta.url)))).module;
const { changedRuleFields, ruleMeasurementChoices } = await load("features/alerts/ruleEditorModel.ts");
const { getRuleMeasurements, patchAlertRule } = await load("api/alerts.ts");
const { alertKeys } = await load("hooks/useAlerts.ts");
const { WS_EVENT_MAP } = await load("providers/wsEventMap.ts");
const { applyQueryInvalidation, clearQueryInvalidationTimers } = await load("providers/queryInvalidation.ts");

const a = {
  measurement_id: "water_1", display_name: "Water temperature", unit: "°C",
  semantic_type: "temperature", node_id: "a", node_name: "Reservoir",
};
const b = { ...a, node_id: "b", node_name: null };
const channels = (items, missing = 0) => ({ items, unknown_config_node_count: missing });
const options = ruleMeasurementChoices(channels([a, b, { ...b, measurement_id: "water_2" }]));
assert.deepEqual(options[0], {
  key: "water_1", label: "Water temperature", sources: ["Reservoir", "b"], conflict: false, unit: "°C",
});
assert.deepEqual(options.map(item => item.key), ["water_1", "water_2"], "same labels, distinct wire keys");
for (const difference of [
  { unit: "°F" }, { unit: null }, { display_name: "Air temperature" }, { semantic_type: "unknown" },
]) {
  const [conflict] = ruleMeasurementChoices(channels([a, { ...b, ...difference }]));
  assert.equal(conflict.conflict, true);
  assert.equal(conflict.unit, null, "conflicting outputs cannot lend a unit");
}
assert.equal(ruleMeasurementChoices(channels([a], 1))[0].unit, null, "unknown coverage can hide conflicting keys");
assert.equal(ruleMeasurementChoices(channels([{ ...a, unit: null }]))[0].unit, null);
assert.deepEqual(ruleMeasurementChoices(channels([])), []);

const existing = {
  name: "Cool reservoir", measurement_id: "water_1", operator: "lt", threshold_value: 20.1,
  threshold_min: null, threshold_max: null, severity: "warning", enabled: true, notify: false, cooldown_seconds: null,
};
assert.deepEqual(changedRuleFields(existing, existing), {});
assert.deepEqual(changedRuleFields(existing, { ...existing, notify: true }), { notify: true });
const range = { operator: "outside_range", threshold_min: 17, threshold_max: 26, threshold_value: null };
const original = {
  measurement_id: "water_1", operator: "lt", threshold_value: 20.1, threshold_min: null, threshold_max: null,
};
assert.deepEqual(changedRuleFields(existing, { ...existing, ...range }), { ...range, expected_condition: original });
for (const metadata of [{ enabled: false }, { severity: "info" }, { name: "Changed" }, { cooldown_seconds: 15 }]) {
  assert.deepEqual(changedRuleFields(existing, { ...existing, ...metadata }), metadata);
}
for (const delta of [{ measurement_id: "humidity_1" }, { operator: "lte" }, { threshold_value: 19, notify: true }]) {
  assert.deepEqual(changedRuleFields(existing, { ...existing, ...delta }), { ...delta, expected_condition: original });
}
const savedRange = { ...existing, ...range };
const single = { operator: "lt", threshold_value: 20.1, threshold_min: null, threshold_max: null };
for (const delta of [{ threshold_min: 16 }, { threshold_max: 24 }, single]) {
  assert.deepEqual(changedRuleFields(savedRange, { ...savedRange, ...delta }), {
    ...delta, expected_condition: { measurement_id: "water_1", ...range },
  });
}

const humidity = { ...original, measurement_id: "humidity_1", operator: "gt", threshold_value: 85 };
const opened = { ...existing, ...humidity };
const update = changedRuleFields(opened, { ...opened, threshold_value: 78 });
globalThis.fetch = async (url, opts) => {
  assert.equal(url.pathname, "/api/alerts/rules/r1");
  assert.equal(opts.method, "PATCH");
  assert.deepEqual(JSON.parse(opts.body), { threshold_value: 78, expected_condition: humidity });
  return Response.json({ detail: "Rule condition changed" }, { status: 409 });
};
await assert.rejects(patchAlertRule("r1", update), { kind: "conflict", status: 409 });

const controller = new AbortController();
const requests = [];
globalThis.fetch = async (url, opts) => {
  requests.push(url);
  assert.equal(opts.method, "GET");
  assert.equal(opts.cache, "no-store");
  assert.equal(opts.signal, controller.signal);
  return Response.json(channels([a]));
};
assert.deepEqual(await getRuleMeasurements("global", null, controller.signal), channels([a]));
await getRuleMeasurements("system", "x & y", controller.signal);
assert.deepEqual(requests.map(url => url.pathname + url.search), [
  "/api/alerts/rule-measurements?scope_type=global",
  "/api/alerts/rule-measurements?scope_type=system&scope_id=x+%26+y",
]);
globalThis.fetch = async () => { throw new TypeError("Disconnected"); };
await assert.rejects(getRuleMeasurements("garden", "g"), { kind: "network" });
globalThis.fetch = async () => new Response("Unavailable", { status: 503 });
await assert.rejects(getRuleMeasurements("node", "a"), { status: 503 });

const client = new QueryClient();
const timers = new Map();
const key = [...alertKeys.impactPreviews(), "measurements", "garden", "g"];
for (const event of ["node_removed", "node_updated", "node_provisioned", "config_sync_changed", "garden_removed"]) {
  client.setQueryData(key, channels([a]));
  applyQueryInvalidation(WS_EVENT_MAP[event]({ node_id: "a", garden_id: "g" }), client, timers);
  assert.equal(client.getQueryState(key).isInvalidated, true, event + " invalidates the picker with the preview");
  clearQueryInvalidationTimers(timers);
}
client.clear();
console.log("PASS Living rules · applied choices, conflicts, PATCH fields, scoped GET, network failure and topology changes");
