import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";
import { QueryClient, QueryObserver } from "@tanstack/react-query";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const importModule = async (relativePath) => {
  const modulePath = fileURLToPath(new URL(relativePath, import.meta.url));
  return (await runnerImport(modulePath, { root })).module;
};

const model = await importModule("../src/features/nodes/nodeDetailModel.ts");
const { NODE_ACTION_KEYS, getNodeAssessment, getNodeMeasurementInventory } =
  await importModule("../src/api/nodeDetail.ts");
const { ApiClientError } = await importModule("../src/api/client.ts");
const { nodeDetailKeys } = await importModule("../src/hooks/nodeDetailKeys.ts");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");
const {
  activeNodeIdsFromChannels,
  invalidateActiveNodeDetailQueries,
  invalidateNodeDetail,
  removeNodeDetailQueries,
} = await importModule("../src/providers/nodeDetailInvalidation.ts");

const known = (version) => ({ applied_revision_status: "known", applied_version: version });
const absent = { applied_revision_status: "absent", applied_version: null };
const unknown = { applied_revision_status: "unknown", applied_version: null };
const reconcile = (snapshot, inventory, assessment) =>
  model.reconcileAppliedRevisions({ snapshot, inventory, assessment });

assert.equal(reconcile(known(12), known(12), known(12)).state, "correlated");
assert.equal(reconcile(known(13), known(12), known(12)).state, "reconciling");
assert.equal(reconcile(known(13), known(13), known(12)).state, "reconciling");
assert.equal(reconcile(absent, absent, absent).state, "correlated");
assert.equal(reconcile(absent, known(12), known(12)).state, "reconciling");
assert.deepEqual(reconcile(unknown, known(12), known(12)), {
  state: "correlated",
  correlated_sources: ["inventory", "assessment"],
  unresolved_sources: ["snapshot"],
});
assert.equal(reconcile(unknown, unknown, unknown).state, "insufficient_identity");
assert.equal(reconcile(known(12), unknown, known(12)).state, "reconciling");

const inventory = ({ items = [{}], coverage = "known", identity = known(12) } = {}) => ({
  node_id: "n1",
  ...identity,
  coverage: {
    status: coverage,
    applied_revision_present: identity.applied_revision_status === "known" ? true : null,
    applied_config_loaded: coverage === "known",
  },
  has_any_calibratable_target: false,
  device_actions: [],
  items,
  generated_at: "2026-08-09T10:00:00Z",
});
const roster = (inventoryResource, cameraResource) => model.buildNodeTabRoster({
  provisioning_state: "provisioned",
  inventory: inventoryResource,
  applied_camera: cameraResource,
});

let tabs = roster(
  { state: "ready", data: inventory() },
  { state: "ready", data: "present" },
);
assert.equal(tabs.capabilities.readings.state, "usable");
assert.equal(tabs.capabilities.camera.state, "usable");
assert.equal(tabs.capabilities.config.state, "usable");
assert.equal(tabs.capabilities["node-info"].state, "usable");
assert.equal(model.resolveNodeTabSelection(null, tabs).active_tab, "readings");

tabs = roster(
  { state: "ready", data: inventory({ items: [], coverage: "unknown" }) },
  { state: "ready", data: "present" },
);
assert.equal(tabs.capabilities.readings.state, "unavailable");
assert.equal(model.resolveNodeTabSelection(null, tabs).active_tab, "camera");

tabs = roster(
  { state: "ready", data: inventory({ items: [] }) },
  { state: "ready", data: "absent" },
);
assert.equal(tabs.capabilities.readings.state, "absent");
assert.equal(tabs.capabilities.camera.state, "absent");
assert.deepEqual(tabs.tabs.map(({ id }) => id), ["config", "node-info"]);
assert.equal(model.resolveNodeTabSelection(null, tabs).active_tab, "config");

tabs = roster(
  { state: "ready", data: inventory({ items: [], identity: absent }) },
  { state: "error" },
);
assert.equal(tabs.capabilities.readings.state, "absent");
assert.equal(tabs.capabilities.camera.state, "unavailable");
assert.equal(tabs.tabs.some(({ state }) => state === "absent"), false);

const onlyNodeInfo = {
  capabilities: {},
  tabs: [{ id: "node-info", state: "usable", reason_code: null, reason_message: null }],
};
assert.equal(model.resolveNodeTabSelection(null, onlyNodeInfo).active_tab, "node-info");

const arrivingReadings = roster(
  { state: "ready", data: inventory() },
  { state: "ready", data: "present" },
);
assert.equal(
  model.resolveNodeTabSelection(null, arrivingReadings, "camera").active_tab,
  "camera",
  "a newly usable earlier tab must not steal an active user selection",
);
const cameraRemoved = roster(
  { state: "ready", data: inventory() },
  { state: "ready", data: "absent" },
);
assert.deepEqual(model.resolveNodeTabSelection(null, cameraRemoved, "camera"), {
  active_tab: "config",
  requested_tab_valid: false,
  needs_history_replace: true,
});
assert.equal(model.resolveNodeTabSelection("camera", cameraRemoved).needs_history_replace, true);

assert.equal(model.resourcePresentationState({
  hasData: true, isPending: false, isError: true,
}), "stale_due_to_error");
assert.equal(model.resourcePresentationState({
  hasData: false, isPending: false, isError: true,
}), "error_without_data");
assert.equal(model.resourcePresentationState({
  hasData: true, isPending: false, isError: false, isReconciling: true,
}), "reconciling");

assert.deepEqual(NODE_ACTION_KEYS, [
  "find", "config_validate", "config_push", "camera_live", "snapshot_request",
  "ota_update", "enter_on_demand_mode", "enter_sleep_mode", "remove_from_hub",
  "rename_node", "move_node", "view_history",
]);
assert.equal(model.isActionActivatable({ availability: "immediate" }), true);
assert.equal(model.isActionActivatable({ availability: "queued_until_contact" }), true);
assert.equal(model.isActionActivatable({ availability: "read_only" }), false);
assert.equal(model.isActionActivatable({ availability: "read_only" }, "read_only"), true);
assert.equal(model.actionWillQueue({ availability: "queued_until_contact" }), true);

assert.equal(model.deriveNodeRouteState({
  nodeId: "n1", isPending: true, error: null,
}).state, "loading");
assert.deepEqual(model.deriveNodeRouteState({
  nodeId: "n1",
  isPending: false,
  error: null,
  snapshot: { provisioning_state: "onboarding" },
}), { state: "redirect_onboarding", to: "/onboarding/n1" });
assert.equal(model.deriveNodeRouteState({
  nodeId: "n1",
  isPending: false,
  error: new ApiClientError({ kind: "not_found", status: 404, message: "Missing", code: "node_not_found" }),
}).state, "not_found");

const registration = { node_id: "n1", applied_version: 12, registration_id: "current" };
const other = { ...registration, registration_id: "retired" };
assert.equal(model.registrationConflict(registration, registration, registration), false);
assert.equal(model.registrationConflict(registration, other, registration), true, "same Applied revision, replaced node");
assert.equal(model.registrationConflict(registration, registration, other), true);
assert.equal(model.registrationConflict(registration, undefined, other), true);
assert.equal(model.registrationConflict(registration, { ...registration, node_id: "n2" }), true);
assert.equal(model.deriveNodeRouteState({
  nodeId: "n1", isPending: false, snapshot: { provisioning_state: "provisioned" },
  error: { kind: "not_found" },
}).state, "not_found", "a confirmed removal supersedes cached evidence");
const hookSource = await readFile(new URL("../src/hooks/useNodeDetail.ts", import.meta.url), "utf8");
assert.equal(hookSource.match(/refetchInterval: GARDEN_HEALTH_REFETCH_INTERVAL_MS/g)?.length, 2,
  "both node evaluation resources revalidate on the existing Hub cadence");
assert.match(hookSource, /useNodeLivingCurrent\(nodeId, snapshot, inventory, assessment\)/);

const keysFor = (event, payload = { node_id: "n1" }) =>
  WS_EVENT_MAP[event](payload).queryKeys.map(JSON.stringify);
const contains = (keys, key) => keys.includes(JSON.stringify(key));
for (const event of [
  "node_updated", "node_connectivity_changed", "node_runtime_changed", "node_removed",
  "sensor_reading", "sensor_error", "diagnostics_update", "battery_update",
  "config_sync_changed", "command_status_changed", "alert_triggered", "alert_resolved",
  "snapshot_available", "snapshot_fetch_failed", "timelapse_ready",
  "calibration_sample", "calibration_stability", "calibration_timeout_warning",
]) assert.equal(typeof WS_EVENT_MAP[event], "function", `${event} must be registered`);

assert.ok(contains(keysFor("node_updated"), nodeDetailKeys.node("n1")));
for (const event of ["node_connectivity_changed", "node_runtime_changed"]) {
  const keys = keysFor(event);
  assert.ok(contains(keys, nodeDetailKeys.node("n1")));
  assert.ok(contains(keys, nodeDetailKeys.assessment("n1")));
}
for (const event of ["sensor_reading", "sensor_error"]) {
  const keys = keysFor(event);
  assert.ok(contains(keys, nodeDetailKeys.inventory("n1")));
  assert.ok(contains(keys, nodeDetailKeys.assessment("n1")));
  assert.ok(contains(keys, nodeDetailKeys.readingHistory("n1")));
}
let keys = keysFor("diagnostics_update");
assert.ok(contains(keys, nodeDetailKeys.node("n1")));
assert.ok(contains(keys, nodeDetailKeys.assessment("n1")));
assert.ok(contains(keys, nodeDetailKeys.diagnosticsHistoryRoot("n1")));
keys = keysFor("battery_update");
assert.ok(contains(keys, nodeDetailKeys.node("n1")));
assert.ok(contains(keys, nodeDetailKeys.assessment("n1")));
assert.ok(contains(keys, nodeDetailKeys.batteryHistoryRoot("n1")));
keys = keysFor("config_sync_changed");
for (const key of [
  nodeDetailKeys.node("n1"), nodeDetailKeys.inventory("n1"),
  nodeDetailKeys.assessment("n1"), nodeDetailKeys.config("n1"),
  nodeDetailKeys.configRevisions("n1"),
]) assert.ok(contains(keys, key));
keys = keysFor("command_status_changed", { node_id: "n1", cmd_type: "config" });
assert.ok(contains(keys, nodeDetailKeys.commands("n1")));
assert.ok(contains(keys, nodeDetailKeys.assessment("n1")));
assert.ok(contains(keys, nodeDetailKeys.config("n1")));
assert.equal(keysFor("calibration_stability").length, 0, "stability stays local to the active workflow");

const channels = new Map([
  ["nodes", 1], ["data:n1", 2], ["commands:n1", 1], ["camera:n2", 1], ["data:n3", 0],
]);
assert.deepEqual(activeNodeIdsFromChannels(channels), ["n1", "n2"]);

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
queryClient.setQueryData(nodeDetailKeys.node("n1"), { node_id: "n1" });
queryClient.setQueryData(nodeDetailKeys.inventory("n1"), inventory());
queryClient.setQueryData(nodeDetailKeys.node("n2"), { node_id: "n2" });
const observer = new QueryObserver(queryClient, {
  queryKey: nodeDetailKeys.node("n1"), queryFn: async () => ({ node_id: "n1" }), enabled: false,
});
const unsubscribe = observer.subscribe(() => {});
await invalidateNodeDetail(queryClient, "n1", { activeOnly: true });
assert.equal(queryClient.getQueryState(nodeDetailKeys.node("n1")).isInvalidated, true);
assert.notEqual(queryClient.getQueryState(nodeDetailKeys.node("n2")).isInvalidated, true);
await invalidateActiveNodeDetailQueries(queryClient);
assert.equal(queryClient.getQueryState(nodeDetailKeys.node("n1")).isInvalidated, true);
unsubscribe();
removeNodeDetailQueries(queryClient, "n1");
assert.equal(queryClient.getQueryData(nodeDetailKeys.node("n1")), undefined);
assert.equal(queryClient.getQueryData(nodeDetailKeys.inventory("n1")), undefined);
assert.deepEqual(queryClient.getQueryData(nodeDetailKeys.node("n2")), { node_id: "n2" });

const originalFetch = globalThis.fetch;
const requests = [];
globalThis.fetch = async (url) => {
  requests.push(String(url));
  if (String(url).endsWith("/assessment")) {
    return new Response(JSON.stringify({ error: "node_not_found", message: "Node not found." }), {
      status: 404, headers: { "Content-Type": "application/json" },
    });
  }
  return new Response(JSON.stringify(inventory()), {
    status: 200, headers: { "Content-Type": "application/json" },
  });
};
assert.deepEqual(await getNodeMeasurementInventory("n1"), inventory());
await assert.rejects(
  getNodeAssessment("missing"),
  (error) => error.name === "ApiClientError"
    && error.kind === "not_found"
    && error.code === "node_not_found"
    && error.message === "Node not found.",
);
assert.deepEqual(requests, [
  "http://localhost/api/nodes/n1/measurement-inventory",
  "http://localhost/api/nodes/missing/assessment",
]);
globalThis.fetch = originalFetch;

const typeSource = await readFile(new URL("../src/api/nodeDetail.ts", import.meta.url), "utf8");
assert.match(typeSource, /has_camera: boolean \| null/);
assert.match(typeSource, /has_microsd: boolean \| null/);
assert.match(typeSource, /value: number \| string \| boolean/);
assert.match(typeSource, /raw: number \| string \| boolean \| null/);
for (const field of [
  "ip_observed_at", "last_rssi_observed_at", "fw_version_observed_at",
  "fw_build_hash_observed_at", "power_policy_observed_at", "runtime_mode_observed_at",
  "usb_present_observed_at", "battery_voltage_observed_at", "battery_percent_observed_at",
]) assert.match(typeSource, new RegExp(`${field}: string \\| null`));
assert.doesNotMatch(typeSource, /latestRuntimeTimestamp|HealthStatus/);

console.log("Node Detail Pass B contract tests passed.");
