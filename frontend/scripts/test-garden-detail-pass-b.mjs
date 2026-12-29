import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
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

const {
  impactCopy,
  initialReachingFilter,
  newRuleScopeSelection,
  normalizeRuleMeasurementId,
  persistedRuleScopeValue,
  previewDisplayState,
  previewInputIsComplete,
  rulesReachingContext,
  scopeSelectionIsValid,
  scopeOptions,
} = await importModule("../src/features/alerts/ruleEditorModel.ts");
const { nextTrapTarget } = await importModule("../src/features/alerts/dialogFocusModel.ts");
const {
  applyOnboardingContextSnapshot,
  assignmentPatchConsumesUrlContext,
  onboardingSearch,
  reconcileOnboardingSelection,
  resolveOnboardingContext,
  resolveOnboardingContextFromSearch,
  shouldInitializeFromUrl,
} = await importModule("../src/features/onboarding/onboardingContext.ts");
const { alertKeys } = await importModule("../src/hooks/useAlerts.ts");
const { NODE_LIST_QUERY_FAMILY } = await importModule("../src/hooks/useGardens.ts");
const { nodeKeys } = await importModule("../src/hooks/useNodes.ts");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");
const { applyQueryInvalidation } = await importModule("../src/providers/queryInvalidation.ts");
const { previewAlertRuleImpact } = await importModule("../src/api/alerts.ts");

const gardens = [
  {
    garden_id: "g1", name: "Greenhouse", description: null, display_order: 0,
    created_at: "", updated_at: "", node_count: 2, unassigned_node_count: 1,
    systems: [
      { system_id: "s1", name: "NFT", created_at: "", updated_at: "" },
      { system_id: "s2", name: "Climate", created_at: "", updated_at: "" },
    ],
  },
  {
    garden_id: "g2", name: "Outside", description: null, display_order: 1,
    created_at: "", updated_at: "", node_count: 1, unassigned_node_count: 0,
    systems: [{ system_id: "s3", name: "Bed", created_at: "", updated_at: "" }],
  },
];
const nodes = [
  node("n1", "g1", "s1"),
  node("n2", "g1", null),
  node("n3", "g2", "s3"),
  node("n4", null, null),
];
const rules = [
  rule("global", "global", null),
  rule("garden-1", "garden", "g1"),
  rule("garden-2", "garden", "g2"),
  rule("system-1", "system", "s1"),
  rule("system-2", "system", "s2"),
  rule("system-3", "system", "s3"),
  rule("node-1", "node", "n1"),
  rule("node-2", "node", "n2"),
  rule("node-3", "node", "n3"),
  rule("node-4", "node", "n4"),
  rule("orphan-garden", "garden", "deleted-garden"),
  rule("orphan-system", "system", "deleted-system"),
  rule("orphan-node", "node", "deleted-node"),
];

assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "garden", scopeId: "g1", gardenId: "g1", label: "Greenhouse",
}, gardens, nodes)), ["global", "garden-1", "system-1", "system-2", "node-1", "node-2"]);
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "system", scopeId: "s1", gardenId: "g1", systemId: "s1", label: "NFT",
}, gardens, nodes)), ["global", "garden-1", "system-1", "node-1"]);
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "node", scopeId: "n2", nodeId: "n2", gardenId: "g1", systemId: "s1", label: "Garden-wide Node",
}, gardens, nodes)), ["global", "garden-1", "node-2"], "a garden-wide node must not inherit an invocation System");
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "node", scopeId: "n4", nodeId: "n4", label: "Unassigned Node",
}, gardens, nodes)), ["global", "node-4"], "an existing Node without a Garden must retain its direct Node Rules");
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "garden", scopeId: "deleted-garden", gardenId: "deleted-garden", label: "Deleted Garden",
}, gardens, nodes)), ["global"], "an unresolved Garden context must not reach orphaned Rules");
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "system", scopeId: "deleted-system", gardenId: "g1", systemId: "deleted-system", label: "Deleted System",
}, gardens, nodes)), ["global"], "an unresolved System context must not fall back to a stale Garden");
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "node", scopeId: "deleted-node", nodeId: "deleted-node", gardenId: "g1", systemId: "s1", label: "Deleted Node",
}, gardens, nodes)), ["global"], "an unresolved Node context must not inherit stale invocation lineage");
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "node", scopeId: "n1", nodeId: "n1", gardenId: "g2", systemId: "s3", label: "Reservoir Node",
}, gardens, nodes)), ["global", "garden-1", "system-1", "node-1"], "current ID topology must beat stale invocation lineage");
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "node", scopeId: "n1", nodeId: "n1", label: "Reservoir Node",
}, gardens, nodes)), ["global", "garden-1", "system-1", "node-1"]);
assert.deepEqual(ids(rulesReachingContext(rules, {
  scopeType: "global", scopeId: null, label: "Everywhere",
}, gardens, nodes)), ids(rules));

assert.deepEqual(new Set(scopeOptions(gardens, nodes).map(({ scopeType }) => scopeType)), new Set(["global", "garden", "system", "node"]));
assert.equal(scopeOptions(gardens, nodes).some(({ scopeType }) => scopeType === "measurement"), false);
for (const [scopeType, expected] of [["garden", true], ["system", true], ["node", true], ["global", false]]) {
  assert.equal(
    initialReachingFilter({ scopeType, scopeId: scopeType === "global" ? null : "x", label: "Anything" }),
    expected,
    `${scopeType} invocations must derive their start filter from the invocation context alone`,
  );
}
const filteredGarden = rulesReachingContext(rules, {
  scopeType: "garden", scopeId: "g1", gardenId: "g1", label: "Greenhouse",
}, gardens, nodes);
assert.deepEqual(
  ids(filteredGarden),
  ids(rules).filter((id) => ids(filteredGarden).includes(id)),
  "removing or applying the filter must not reorder the shared Rule resource",
);
assert.deepEqual(newRuleScopeSelection("node"), { scope_type: "node", scope_id: null }, "changing a new Rule scope must clear the old scope ID");
assert.deepEqual(newRuleScopeSelection("global"), { scope_type: "global", scope_id: null });
assert.equal(normalizeRuleMeasurementId(" ec_1 "), "ec_1");
const ruleScopeOptions = scopeOptions(gardens, nodes);
assert.equal(previewInputIsComplete("global", null, "ec_1", ruleScopeOptions), true);
assert.equal(previewInputIsComplete("global", "g1", "ec_1", ruleScopeOptions), false);
assert.equal(previewInputIsComplete("system", null, "ec_1", ruleScopeOptions), false);
assert.equal(previewInputIsComplete("system", "s1", "  ", ruleScopeOptions), false);
assert.equal(previewInputIsComplete("system", "deleted-system", "ec_1", ruleScopeOptions), false, "Preview must stay disabled for an unresolved Scope ID");
assert.equal(previewInputIsComplete("system", "s1", "m".repeat(100), ruleScopeOptions), true);
assert.equal(previewInputIsComplete("system", "s1", "m".repeat(101), ruleScopeOptions), false, "Preview must not send a measurement ID the backend rejects");
assert.equal(previewDisplayState("ec_1", "ec_1", "ready"), "ready");
assert.equal(previewDisplayState(" ec_1 ", "ec_1", "ready"), "ready", "normalization must decide currency, not the raw field value");
assert.equal(previewDisplayState("ec_12", "ec_1", "ready"), "pending", "a settled result for an older input must never read as current");
assert.equal(previewDisplayState("ec_12", "ec_1", "error"), "pending");
assert.equal(previewDisplayState("ec_1", "ec_1", "error"), "error", "the current Preview error must stay visible");
assert.equal(previewDisplayState("ec_1", "", "ready"), "pending", "an unrequested input has no result to show");
assert.equal(scopeSelectionIsValid("node", "n1", ruleScopeOptions), true);
assert.equal(scopeSelectionIsValid("node", "deleted-node", ruleScopeOptions), false, "Create must reject an unresolved Scope ID");
assert.equal(persistedRuleScopeValue(rules.find(({ alert_rule_id }) => alert_rule_id === "system-1"), ruleScopeOptions), "Greenhouse · NFT · system", "a persisted Rule must expose its saved Scope as a read-only value");
assert.equal(impactCopy({ total_provisioned_nodes: 1, matched_node_count: 1, unknown_config_node_count: 1 }).matched, "1 of 1 node will be watched.");
assert.equal(impactCopy({ total_provisioned_nodes: 3, matched_node_count: 2, unknown_config_node_count: 2 }).matched, "2 of 3 nodes will be watched.");
assert.equal(impactCopy({ total_provisioned_nodes: 1, matched_node_count: 1, unknown_config_node_count: 1 }).unknown, "1 node could not be checked because its applied configuration is unavailable.");
assert.equal(impactCopy({ total_provisioned_nodes: 3, matched_node_count: 1, unknown_config_node_count: 2 }).unknown, "2 nodes could not be checked because their applied configurations are unavailable.");
assert.equal(impactCopy({ total_provisioned_nodes: 0, matched_node_count: 0, unknown_config_node_count: 0 }).matched, "0 of 0 nodes will be watched.", "a valid empty Scope is a result, not an error");
assert.equal(impactCopy({ total_provisioned_nodes: 0, matched_node_count: 0, unknown_config_node_count: 0 }).unknown, null);
assert.equal(impactCopy({ total_provisioned_nodes: 3, matched_node_count: 0, unknown_config_node_count: 0 }).matched, "0 of 3 nodes will be watched.");
assert.doesNotThrow(
  () => impactCopy({ total_provisioned_nodes: 1, matched_node_count: 0, unknown_config_node_count: 5 }),
  "an impossible Unknown count must not crash the editor",
);

assert.equal(nextTrapTarget(3, -1, false), 0, "focus outside the dialog must be pulled back inside");
assert.equal(nextTrapTarget(3, -1, true), 2, "reverse Tab from outside must land on the last control");
assert.equal(nextTrapTarget(3, 2, false), 0, "Tab past the last control must wrap");
assert.equal(nextTrapTarget(3, 0, true), 2, "Shift+Tab before the first control must wrap");
assert.equal(nextTrapTarget(3, 1, false), null, "an interior Tab must not be intercepted");
assert.equal(nextTrapTarget(3, 1, true), null);
assert.equal(nextTrapTarget(0, -1, false), null, "an empty dialog cannot trap focus");
assert.notDeepEqual(
  alertKeys.impactPreview({ scope_type: "system", scope_id: "s1", measurement_id: "ec_1" }),
  alertKeys.impactPreview({ scope_type: "system", scope_id: "s1", measurement_id: "ec_2" }),
  "measurement changes must receive a separate cache identity",
);
const previousFetch = globalThis.fetch;
let impactRequest;
globalThis.fetch = async (url, options) => {
  impactRequest = { url: String(url), options };
  return new Response(JSON.stringify({
    total_provisioned_nodes: 3,
    matched_node_count: 2,
    unknown_config_node_count: 1,
  }), { status: 200, headers: { "Content-Type": "application/json" } });
};
const abortController = new AbortController();
assert.deepEqual(await previewAlertRuleImpact({
  scope_type: "system", scope_id: "s1", measurement_id: "ec_1",
}, abortController.signal), {
  total_provisioned_nodes: 3,
  matched_node_count: 2,
  unknown_config_node_count: 1,
});
assert.equal(impactRequest.url, "http://localhost/api/alerts/rules/impact-preview");
assert.equal(impactRequest.options.method, "POST");
assert.equal(impactRequest.options.signal, abortController.signal);
assert.deepEqual(JSON.parse(impactRequest.options.body), {
  scope_type: "system", scope_id: "s1", measurement_id: "ec_1",
});
globalThis.fetch = previousFetch;
assert.notDeepEqual(
  alertKeys.impactPreview({ scope_type: "system", scope_id: "s1", measurement_id: "ec_1" }),
  alertKeys.impactPreview({ scope_type: "garden", scope_id: "g1", measurement_id: "ec_1" }),
  "scope changes must receive a separate cache identity",
);

await testPreviewRace();
await testPreviewErrorClearsPreviousResult();

assert.deepEqual(resolveOnboardingContext("g1", null, gardens), {
  gardenId: "g1", gardenName: "Greenhouse", gardenWasDormantAtSelection: false,
  systemId: null, systemName: null,
});
assert.equal(resolveOnboardingContext("g1", "s1", gardens).systemId, "s1");
assert.equal(resolveOnboardingContext("g1", "s3", gardens).systemId, null);
assert.equal(resolveOnboardingContext(null, "s1", gardens).gardenId, null);
assert.equal(resolveOnboardingContext("deleted", "s1", gardens).gardenId, null);
assert.equal(resolveOnboardingContextFromSearch(new URLSearchParams("garden_id=g1&garden_id=g2&system_id=s1"), gardens).gardenId, null, "duplicate Garden values must be ignored");
assert.equal(resolveOnboardingContextFromSearch(new URLSearchParams("garden_id=g1&system_id=s1&system_id=s2"), gardens).systemId, null, "duplicate System values must be ignored without blocking a valid Garden");
assert.equal(resolveOnboardingContextFromSearch(new URLSearchParams("garden_id=&system_id=s1"), gardens).gardenId, null);
assert.equal(onboardingSearch(new URLSearchParams()), "");
assert.equal(onboardingSearch(new URLSearchParams("garden_id=g%201&system_id=s%2F1")), "?garden_id=g+1&system_id=s%2F1");
const userChoice = resolveOnboardingContext("g2", "s3", gardens);
assert.equal(reconcileOnboardingSelection(userChoice, gardens).gardenId, "g2", "a refetch must preserve a valid user choice");
assert.equal(reconcileOnboardingSelection(userChoice, gardens.slice(1)).gardenId, "g2", "deleting the originally linked Garden must not clear a different valid user choice");
assert.equal(reconcileOnboardingSelection(userChoice, gardens.slice(0, 1)).gardenId, null, "external garden deletion must clear the assignment");
assert.equal(reconcileOnboardingSelection(resolveOnboardingContext("g1", "s1", gardens), [
  { ...gardens[0], systems: gardens[0].systems.filter(({ system_id }) => system_id !== "s1") },
  gardens[1],
]).systemId, null, "external system deletion must clear only the system assignment");
const initialUrlSelection = applyOnboardingContextSnapshot(
  resolveOnboardingContext(null, null, gardens),
  gardens,
  new URLSearchParams("garden_id=g1&system_id=s1"),
  true,
);
assert.equal(initialUrlSelection.systemId, "s1");
const changedByUser = resolveOnboardingContext("g2", "s3", gardens);
assert.equal(applyOnboardingContextSnapshot(
  changedByUser,
  gardens,
  new URLSearchParams("garden_id=g1&system_id=s1"),
  false,
).gardenId, "g2", "a query refetch must not reapply the URL context");
assert.equal(applyOnboardingContextSnapshot(
  changedByUser,
  gardens,
  new URLSearchParams("garden_id=g1&system_id=s2"),
  true,
).systemId, "s2", "a new Wizard URL must initialize its own context");
assert.equal(shouldInitializeFromUrl(null, "n1?garden_id=g1"), true, "an unconsumed URL context must initialize once");
assert.equal(shouldInitializeFromUrl("n1?garden_id=g1", "n1?garden_id=g1"), false, "a refetch or a Strict Mode double effect must not reinitialize");
assert.equal(shouldInitializeFromUrl("n1?garden_id=g1", "n1?garden_id=g2"), true, "a changed Wizard URL must reinitialize");
assert.equal(shouldInitializeFromUrl("n1?garden_id=g1", "n2?garden_id=g1"), true, "a changed Node must reinitialize");
assert.equal(assignmentPatchConsumesUrlContext({ gardenId: "g2", gardenName: "Outside" }), true, "a deliberate Garden change consumes the URL context");
assert.equal(assignmentPatchConsumesUrlContext({ systemId: null, systemName: null }), true, "clearing the System is a deliberate change too");
assert.equal(assignmentPatchConsumesUrlContext({ gardenName: "renamed" }), false, "a non-assignment patch must not consume the URL context");
assert.equal(assignmentPatchConsumesUrlContext({}), false);

const healthKey = JSON.stringify(["gardenHealth", "detail"]);
const nodeListKey = JSON.stringify(["nodes", "list"]);
const rulesKey = JSON.stringify(["alerts", "rules"]);
const previewKey = JSON.stringify(["alerts", "impact-preview"]);
const keysFor = (event, payload) => WS_EVENT_MAP[event](payload).queryKeys.map(JSON.stringify);
for (const event of ["garden_created", "garden_updated", "garden_removed", "system_created", "system_updated", "system_removed", "alert_rule_created", "alert_rule_updated", "alert_rule_removed"]) {
  assert.equal(typeof WS_EVENT_MAP[event], "function", `${event} must be registered`);
}
assert.ok(keysFor("garden_created", { garden_id: "g1" }).includes(previewKey));
assert.ok(keysFor("garden_created", { garden_id: "g1" }).includes(healthKey));
assert.ok(keysFor("garden_created", { garden_id: "g1" }).includes(rulesKey));
const removedGarden = keysFor("garden_removed", { garden_id: "g1" });
assert.ok(removedGarden.includes(nodeListKey) && removedGarden.includes(healthKey) && removedGarden.includes(rulesKey) && removedGarden.includes(previewKey));
const createdSystem = keysFor("system_created", { garden_id: "g1", system_id: "s1" });
assert.ok(createdSystem.includes(healthKey) && createdSystem.includes(previewKey));
assert.equal(createdSystem.includes(nodeListKey), false);
const renamedSystem = keysFor("system_updated", { garden_id: "g1", system_id: "s1", updated_fields: ["name"] });
assert.ok(renamedSystem.includes(healthKey) && renamedSystem.includes(nodeListKey) && renamedSystem.includes(rulesKey));
const removedSystem = keysFor("system_removed", { garden_id: "g1", system_id: "s1" });
assert.ok(removedSystem.includes(healthKey) && removedSystem.includes(nodeListKey) && removedSystem.includes(rulesKey) && removedSystem.includes(previewKey));
const descriptionOnly = keysFor("garden_updated", { garden_id: "g1", updated_fields: ["description"] });
assert.equal(descriptionOnly.includes(healthKey), false);
assert.equal(descriptionOnly.includes(nodeListKey), false);
assert.equal(descriptionOnly.includes(rulesKey), false);
const renamed = keysFor("garden_updated", { garden_id: "g1", updated_fields: ["name"] });
assert.ok(renamed.includes(healthKey) && renamed.includes(nodeListKey) && renamed.includes(rulesKey));
assert.doesNotThrow(() => WS_EVENT_MAP.garden_updated({ garden_id: "g1" }), "a known malformed event must not crash its consumer");
const moved = keysFor("node_updated", {
  node_id: "n1", name: "Node", garden_id: "g2", garden_name: "Outside",
  system_id: null, system_name: null, updated_fields: ["garden_id", "system_id"], updated_at: "",
});
assert.ok(moved.includes(JSON.stringify(["gardens"])), "the documented current-only payload needs the Garden-family fallback for old and new details");
for (const event of ["alert_rule_created", "alert_rule_updated", "alert_rule_removed"]) {
  const keys = keysFor(event, { alert_rule_id: "r1", scope_type: "global", scope_id: null });
  assert.ok(keys.includes(rulesKey) && keys.includes(previewKey));
  assert.ok(keys.includes(healthKey), "a Rule edit can change Living Assessment before any new episode");
  assert.ok(keys.includes(JSON.stringify(["nodes", "detail"])), "a Rule edit refreshes both assessment and inventory");
}
assert.ok(keysFor("config_sync_changed", { node_id: "n1" }).includes(previewKey));
assert.ok(keysFor("node_connectivity_changed", { node_id: "n1" }).includes(JSON.stringify(["gardens"])));
assert.equal(keysFor("node_connectivity_changed", { node_id: "n1" }).includes(rulesKey), false, "connectivity alone must not touch the Rule list");
assert.ok(
  keysFor("node_updated", { node_id: "n1", updated_fields: ["name"] }).includes(rulesKey),
  "a renamed Node restates scope_name on its Rules — the echo must reconcile R like the local patch hook does",
);
for (const event of ["node_updated", "node_provisioned", "node_removed"]) {
  assert.ok(
    keysFor(event, { node_id: "n1", garden_id: "g1", updated_fields: ["garden_id"] }).includes(rulesKey),
    `${event} changes reaching membership and must invalidate R`,
  );
}
assert.deepEqual(NODE_LIST_QUERY_FAMILY, nodeKeys.lists(), "the cycle-avoiding Node-list literal must not drift from nodeKeys");

const invalidationClient = new QueryClient();
const concreteRulesKey = alertKeys.rulesList();
const concretePreviewKey = alertKeys.impactPreview({ scope_type: "system", scope_id: "s1", measurement_id: "ec_1" });
const oldGardenDetailKey = ["gardens", "detail", "g1"];
const newGardenDetailKey = ["gardens", "detail", "g2"];
invalidationClient.setQueryData(concreteRulesKey, { items: [] });
invalidationClient.setQueryData(concretePreviewKey, { total_provisioned_nodes: 0, matched_node_count: 0, unknown_config_node_count: 0 });
invalidationClient.setQueryData(oldGardenDetailKey, {});
invalidationClient.setQueryData(newGardenDetailKey, {});
applyQueryInvalidation(WS_EVENT_MAP.alert_rule_updated({ alert_rule_id: "r1", scope_type: "system", scope_id: "s1" }), invalidationClient, new Map());
assert.equal(invalidationClient.getQueryState(concreteRulesKey).isInvalidated, true, "the Rules prefix must hit the concrete global list key");
assert.equal(invalidationClient.getQueryState(concretePreviewKey).isInvalidated, true, "the Preview prefix must hit a complete input key");
applyQueryInvalidation(WS_EVENT_MAP.node_updated({ node_id: "n1", garden_id: "g2", updated_fields: ["garden_id", "system_id"] }), invalidationClient, new Map());
assert.equal(invalidationClient.getQueryState(oldGardenDetailKey).isInvalidated, true, "the Garden-family fallback must cover the old assignment absent from the wire payload");
assert.equal(invalidationClient.getQueryState(newGardenDetailKey).isInvalidated, true, "the Garden-family fallback must cover the new assignment");

// Prefixes must reach the concrete keys the app actually registers, and a
// description-only change must reach none of them.
const concreteHealthKey = ["gardenHealth", "detail"];
const concreteNodeListKey = nodeKeys.list();
const concreteGardenDetailKey = ["gardens", "detail", "g1"];
const seedClient = () => {
  const client = new QueryClient();
  client.setQueryData(concreteRulesKey, { items: [] });
  client.setQueryData(concretePreviewKey, { total_provisioned_nodes: 0, matched_node_count: 0, unknown_config_node_count: 0 });
  client.setQueryData(concreteHealthKey, {});
  client.setQueryData(concreteNodeListKey, { items: [] });
  client.setQueryData(concreteGardenDetailKey, {});
  return client;
};

const renameClient = seedClient();
applyQueryInvalidation(WS_EVENT_MAP.node_updated({ node_id: "n1", garden_id: "g1", updated_fields: ["name"] }), renameClient, new Map());
assert.equal(renameClient.getQueryState(concreteRulesKey).isInvalidated, true, "a Node rename must reach the concrete Rule list key");

const descriptionClient = seedClient();
applyQueryInvalidation(WS_EVENT_MAP.garden_updated({ garden_id: "g1", updated_fields: ["description"] }), descriptionClient, new Map());
assert.equal(descriptionClient.getQueryState(concreteGardenDetailKey).isInvalidated, true, "a description change must reach Garden Topology");
for (const [name, key] of [["Health", concreteHealthKey], ["Node lists", concreteNodeListKey], ["Rules", concreteRulesKey], ["Preview", concretePreviewKey]]) {
  assert.equal(
    descriptionClient.getQueryState(key).isInvalidated,
    false,
    `a description-only change must leave ${name} untouched`,
  );
}

const dialogSource = await source("../src/features/alerts/RuleScopeDialog.tsx");
assert.match(dialogSource, /useAlertRules\(\)/, "the editor must load one unfiltered Rule resource");
assert.match(dialogSource, /initialReachingFilter\(context\)/);
assert.doesNotMatch(dialogSource, /useLatestReadings|deriveDraftImpact|deriveImpact\(/, "Latest and local matching must not define impact");
assert.match(dialogSource, /Remove Reaching .* filter/);
assert.match(dialogSource, /initial \? \(/, "persisted Rules must render a read-only scope branch");
assert.match(dialogSource, /persistedRuleScopeValue\(initial, options\).*readOnly/, "persisted Rule Scope must be semantically read-only rather than disabled");
assert.match(dialogSource, /scope_type: input\.scope_type/);
assert.doesNotMatch(dialogSource, /patchRule\.mutateAsync\([^\n]*scope_type/, "persisted Rule PATCH must not send scope");
assert.match(dialogSource, /Checking Applied Config reach/);
assert.doesNotMatch(dialogSource, /placeholderData/, "a new Preview input must not retain an old result");
assert.doesNotMatch(dialogSource, /0 of 0[^\n]*Checking/, "pending impact must not claim a zero result");
assert.match(dialogSource, /Retry preview/);
assert.match(dialogSource, /role="dialog"/);
assert.match(dialogSource, /event\.key === "Escape"/);
assert.match(dialogSource, /returnFocusTarget\?\.focus/);
assert.match(dialogSource, /\{open && <RuleScopeDialog/, "closing the dialog must drop its ephemeral state so the filter restarts from the invocation context");
assert.match(dialogSource, /useDialogFocus\(dialogRef, onClose, editing \? "editor" : "list"/, "the focus trap must re-seat itself when the dialog swaps views");
assert.match(dialogSource, /nextTrapTarget\(/);
const impactPreviewSource = dialogSource.slice(
  dialogSource.indexOf("function ImpactPreview"),
  dialogSource.indexOf("function ScopeLink"),
);
assert.match(impactPreviewSource, /aria-busy=\{state === "pending"\}/, "the Preview live region must stay mounted and mark its pending phase");
assert.doesNotMatch(impactPreviewSource, /role="status"|role="alert"/, "a re-inserted region announces unreliably and narrates every keystroke");
assert.match(dialogSource, /useDebouncedValue\(\s*normalizeRuleMeasurementId\(draft\.measurement_id\)/, "the Preview request must be debounced, not fired per keystroke");

// Exactly one shared Rule editor. `AlertRulesButton` is only a trigger wrapper
// (button + open state + focus-return ref) around `RuleScopeDialog`; a call
// site that offers the editor from a `⋯` menu mounts the same dialog directly.
// What must never exist is a second editor or a duplicated rule form/mutation
// path outside it.
const CALL_SITES = [
  "../src/features/settings/SettingsPage.tsx",
  "../src/features/gardens/GardenDetailPage.tsx",
  "../src/features/gardens/SystemCard.tsx",
  "../src/features/nodes/ConfigTab.tsx",
];
for (const file of CALL_SITES) {
  const text = await source(file);
  assert.match(
    text,
    /AlertRulesButton|RuleScopeDialog/,
    `${file} must reach the shared editor`,
  );
  assert.match(
    text,
    /scopeType: "(global|garden|system|node)"/,
    `${file} must hand the shared editor its invocation scope`,
  );
  // A call site may read rules for its own purposes (a delete preflight
  // counts direct system rules), but it must not rebuild the editor.
  assert.doesNotMatch(
    text,
    /useCreateAlertRule|usePatchAlertRule|useDeleteAlertRule|RuleDraft|useRuleImpactPreview/,
    `${file} must not duplicate Rule form or mutation logic`,
  );
}
// The editor exists exactly once in the codebase.
const editorOwners = (await Promise.all(
  (await readdir(new URL("../src/features", import.meta.url), { recursive: true }))
    .filter((entry) => /\.tsx?$/.test(entry))
    .map(async (entry) => [entry, await source(`../src/features/${entry}`)]),
)).filter(([, text]) =>
  /export function RuleScopeDialog|function RuleEditor\(/.test(text));
assert.deepEqual(
  editorOwners.map(([entry]) => entry.replaceAll("\\", "/")),
  ["alerts/RuleScopeDialog.tsx"],
  "exactly one module may implement the Rule editor",
);
const wrapper = (await source("../src/features/alerts/RuleScopeDialog.tsx")).slice(
  (await source("../src/features/alerts/RuleScopeDialog.tsx")).indexOf("export function AlertRulesButton"),
  (await source("../src/features/alerts/RuleScopeDialog.tsx")).indexOf("export function RuleScopeDialog"),
);
assert.match(wrapper, /<RuleScopeDialog\s+context=\{context\}/,
  "AlertRulesButton must delegate to the shared dialog, not reimplement it");
assert.doesNotMatch(wrapper, /useAlertRules|useQuery|RuleDraft/,
  "AlertRulesButton must stay a trigger wrapper without editor semantics");
assert.match(await source("../src/features/settings/SettingsPage.tsx"), /scopeType: "global"/);
assert.match(await source("../src/features/gardens/GardenDetailPage.tsx"), /scopeType: "garden"/);
assert.match(await source("../src/features/gardens/SystemCard.tsx"), /scopeType: "system"/);
assert.match(await source("../src/features/nodes/ConfigTab.tsx"), /scopeType: "node"/);
const onboardingPageSource = await source("../src/features/onboarding/OnboardingPage.tsx");
const onboardingWizardSource = await source("../src/features/onboarding/OnboardingWizard.tsx");
assert.match(onboardingPageSource, /pathname: `\/onboarding\/\$\{encodeURIComponent\(node\.node_id\)\}`/);
assert.match(onboardingPageSource, /search,/);
assert.match(onboardingWizardSource, /useState<WizardData>\(\(\) => [\s\S]*initialPlacement\(node, gardens, context, saved\)/);
assert.match(onboardingWizardSource, /reconcileOnboardingSelection\(prev, gardens\)/);
assert.match(onboardingWizardSource, /new URLSearchParams\(context\)/);
assert.doesNotMatch(onboardingWizardSource, /onUpdate[^{]*\{[^}]*initialPlacement/);
assert.match(onboardingWizardSource, /useChannel\("gardens"\)/);
assert.match(await source("../src/app/layout/AppShell.tsx"), /useChannel\("gardens"\)/);

const alertApiSource = await source("../src/api/alerts.ts");
assert.match(alertApiSource, /"\/alerts\/rules\/impact-preview"/);
assert.match(alertApiSource, /method: "POST"/);
assert.match(alertApiSource, /signal/);
const patchSignature = alertApiSource.slice(
  alertApiSource.indexOf("export function patchAlertRule"),
  alertApiSource.indexOf("export function deleteAlertRule"),
);
assert.doesNotMatch(patchSignature, /scope_type|scope_id/, "the frontend PATCH type must enforce persisted scope immutability");
const gardenHooksSource = await source("../src/hooks/useGardens.ts");
const nodeHooksSource = await source("../src/hooks/useNodes.ts");
const alertHooksSource = await source("../src/hooks/useAlerts.ts");
assert.match(gardenHooksSource, /impactPreviews/);
assert.match(nodeHooksSource, /impactPreviews/);
assert.match(alertHooksSource, /impactPreviews/);
assert.match(await source("../src/providers/WebSocketProvider.tsx"), /queryClient\.invalidateQueries\(\)/, "reconnect must invalidate all active queries");
const eventMapSource = await source("../src/providers/wsEventMap.ts");
assert.doesNotMatch(eventMapSource, /worst|primary_reason|completeness/i, "the event layer must select queries, not calculate product state");

console.log("Garden Detail Pass B contract checks passed");

async function testPreviewRace() {
  const previous = globalThis.fetch;
  const aborted = [];
  globalThis.fetch = async (_url, options) => {
    const input = JSON.parse(options.body);
    const delay = input.measurement_id === "ec_1" ? 50 : 5;
    return new Promise((resolve) => {
      setTimeout(() => resolve(jsonResponse({
        total_provisioned_nodes: 3,
        matched_node_count: input.measurement_id === "ec_1" ? 1 : 2,
        unknown_config_node_count: 0,
      })), delay);
      options.signal?.addEventListener("abort", () => {
        aborted.push(input.measurement_id);
      }, { once: true });
    });
  };
  try {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const observer = new QueryObserver(client, previewOptions("ec_1"));
    const unsubscribe = observer.subscribe(() => undefined);
    await Promise.resolve();
    observer.setOptions(previewOptions("ph_1"));
    await wait(70);
    assert.equal(observer.getCurrentResult().data.matched_node_count, 2, "a late ec_1 response must never replace the current ph_1 result");
    assert.ok(aborted.includes("ec_1"), "changing Preview input must abort the obsolete request");
    unsubscribe();
  } finally {
    globalThis.fetch = previous;
  }
}

async function testPreviewErrorClearsPreviousResult() {
  const previous = globalThis.fetch;
  globalThis.fetch = async (_url, options) => {
    const input = JSON.parse(options.body);
    return input.measurement_id === "ph_error"
      ? jsonResponse({ detail: "preview failed" }, 500)
      : jsonResponse({ total_provisioned_nodes: 1, matched_node_count: 1, unknown_config_node_count: 0 });
  };
  try {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const observer = new QueryObserver(client, previewOptions("ec_1"));
    const unsubscribe = observer.subscribe(() => undefined);
    await wait(0);
    assert.equal(observer.getCurrentResult().data.matched_node_count, 1);
    observer.setOptions(previewOptions("ph_error"));
    assert.equal(observer.getCurrentResult().data, undefined, "a new pending input must not retain the previous success result");
    await wait(0);
    assert.ok(observer.getCurrentResult().error, "the current Preview error must remain visible");
    assert.equal(observer.getCurrentResult().data, undefined, "a Preview error must not leave stale success data visible");
    unsubscribe();
  } finally {
    globalThis.fetch = previous;
  }
}

function previewOptions(measurementId) {
  const input = { scope_type: "system", scope_id: "s1", measurement_id: measurementId };
  return {
    queryKey: alertKeys.impactPreview(input),
    queryFn: ({ signal }) => previewAlertRuleImpact(input, signal),
    retry: false,
  };
}

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function node(nodeId, gardenId, systemId) {
  return {
    node_id: nodeId, name: nodeId, garden_id: gardenId, garden_name: null,
    system_id: systemId, system_name: null, board_profile_id: null,
    board_display_name: null, provisioning_state: "provisioned",
    connectivity_status: "online", last_seen_at: null, fw_version: null,
    power_policy: null, runtime_mode: null, has_camera: false, has_microsd: false,
    config_sync_status: null,
  };
}
function rule(id, scopeType, scopeId) {
  return {
    alert_rule_id: id, name: id, measurement_id: "ec_1", operator: "gt",
    threshold_value: 1, threshold_min: null, threshold_max: null,
    severity: "warning", scope_type: scopeType, scope_id: scopeId,
    scope_name: null, enabled: true, notify: true, cooldown_seconds: null,
    created_at: "", updated_at: "",
  };
}
function ids(items) { return items.map(({ alert_rule_id }) => alert_rule_id); }
async function source(relativePath) {
  return readFile(new URL(relativePath, import.meta.url), "utf8");
}
