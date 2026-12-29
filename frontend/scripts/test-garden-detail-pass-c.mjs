import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));

// Components pull their stylesheets in; the node-side runner has no CSS
// pipeline, so side-effect CSS imports resolve to an empty module.
const stubStyles = {
  name: "test-stub-css",
  enforce: "pre",
  resolveId: (id) => (id.endsWith(".css") ? "\0stub-css" : null),
  load: (id) => (id === "\0stub-css" ? "export default {};" : null),
};
const importModule = async (relativePath) => {
  const modulePath = fileURLToPath(new URL(relativePath, import.meta.url));
  return (await runnerImport(modulePath, { root, plugins: [stubStyles] })).module;
};

const {
  cameraCandidate,
  scopeMembers,
  canonicalAxes,
  completenessStateLabel,
  countCopy,
  createGardenDetailModel,
  createSystemCardModel,
  freshnessCopy,
  headerCounts,
  nodeRows,
  setupCopy,
  waitingCopy,
} = await importModule("../src/features/gardens/gardenDetailModel.ts");
const { HealthAxes } = await importModule("../src/features/gardens/HealthAxes.tsx");
const { NodeDisclosure } = await importModule("../src/features/gardens/NodeDisclosure.tsx");
const { SystemCard, SystemActions } = await importModule("../src/features/gardens/SystemCard.tsx");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");

const render = (element) => renderToStaticMarkup(
  React.createElement(MemoryRouter, { initialEntries: ["/gardens/g1"] }, element),
);

/** Renders a real SystemCard: router + query client, no network in SSR. */
const renderCard = (props) => renderToStaticMarkup(
  React.createElement(
    QueryClientProvider,
    { client: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
    React.createElement(
      MemoryRouter,
      { initialEntries: ["/gardens/g1"] },
      React.createElement(SystemCard, {
        gardenId: "g1", current: true, health: undefined,
        onDelete: () => {}, ...props,
      }),
    ),
  ),
);

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const RECENT = new Date(Date.now() - 2 * 60_000).toISOString();

function reason(overrides = {}) {
  return {
    type: "alert", message: "pH is outside its target range.",
    garden_id: "g1", garden_name: "Greenhouse",
    system_id: "s1", system_name: "NFT",
    node_id: "n1", node_name: "Reservoir Node",
    measurement_id: "ph_1", state: "ok",
    connectivity_status: null, severity: "warning",
    ...overrides,
  };
}

function completeness(overrides = {}) {
  return {
    is_complete: true, has_assessable_measurements: true,
    expected_measurement_count: 2, assessable_measurement_count: 2,
    never_reported_count: 0, unknown_node_coverage_count: 0,
    measurement_state_counts: { ok: 2, stale: 0, failed: 0, unknown: 0 },
    connectivity_counts: { online: 1, stale: 0, offline: 0, unknown: 0 },
    primary_reason: null,
    ...overrides,
  };
}

function health(status, overrides = {}) {
  return {
    status,
    primary_reason: status === "yellow" || status === "red" ? reason() : null,
    alert_counts: { critical: 0, warning_or_error: 0 },
    ...overrides,
  };
}

function living(status, overrides = {}) {
  return {
    status, node_id: "n1", measurement_id: "ph_1",
    message: "pH is outside its target range.", reason: "open_alert",
    open_alert_count: 1, data_gap: null,
    ...overrides,
  };
}
const greenLiving = living("green", { reason: "within_limits", message: "Within limits.", open_alert_count: 0 });
const waitingLiving = living("neutral", { reason: "waiting", message: "Waiting.", open_alert_count: 0 });
const unknownLiving = living("neutral", { reason: "unknown", message: "Unknown.", open_alert_count: 0 });

function summary(nodeId, systemId, state = "provisioned") {
  return {
    node_id: nodeId, name: nodeId.toUpperCase(), system_id: systemId,
    system_name: systemId, provisioning_state: state, connectivity_status: "online",
  };
}

function listNode(nodeId, systemId, overrides = {}) {
  return {
    node_id: nodeId, name: nodeId.toUpperCase(), garden_id: "g1", garden_name: "Greenhouse",
    system_id: systemId, system_name: systemId, board_profile_id: null,
    board_display_name: "ESP32-WROOM", provisioning_state: "provisioned",
    connectivity_status: "online", last_seen_at: RECENT, fw_version: null,
    power_policy: null, runtime_mode: null, has_camera: false, has_microsd: false,
    camera_capable: false, config_sync_status: null,
    ...overrides,
  };
}

function topology(overrides = {}) {
  return {
    garden_id: "g1", name: "Greenhouse", description: null, display_order: 0,
    created_at: "", updated_at: "", node_count: 2, unassigned_node_count: 1,
    systems: [
      { system_id: "s1", name: "NFT", created_at: "", updated_at: "" },
      { system_id: "s2", name: "Climate", created_at: "", updated_at: "" },
    ],
    nodes: [summary("n1", "s1"), summary("n2", null)],
    ...overrides,
  };
}

function healthGarden(overrides = {}) {
  return {
    garden_id: "g1", name: "Greenhouse", display_order: 0, created_at: "",
    last_contact_at: RECENT, status: "green",
    health: health("green"), living: greenLiving, completeness: completeness(),
    systems: [], unassigned_nodes: [],
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// 1–6 Data authority
// ---------------------------------------------------------------------------

const modelSource = await readFile(
  new URL("../src/features/gardens/gardenDetailModel.ts", import.meta.url), "utf8",
);
const pageSource = await readFile(
  new URL("../src/features/gardens/GardenDetailPage.tsx", import.meta.url), "utf8",
);
const cardSource = await readFile(
  new URL("../src/features/gardens/SystemCard.tsx", import.meta.url), "utf8",
);

for (const [name, source] of [["model", modelSource], ["page", pageSource], ["card", cardSource]]) {
  assert.doesNotMatch(source, /useAlertEvents|useLatestReadings|useSensorHistory/,
    `${name}: alert events and latest readings must not feed Garden Detail`);
  assert.doesNotMatch(source, /worstAlert|severityHealth|OFFLINE_STATES|fullyOffline/,
    `${name}: local worst-of and offline folding must be gone`);
  // The shared adapter alone reads the verdict.
  assert.doesNotMatch(source, /\.status\b/,
    `${name}: the legacy status field must not drive a verdict`);
}
assert.match(pageSource, /useGardenHealth\(\)/, "verdicts come from the garden health API");
assert.match(pageSource, /useGarden\(gardenId\)/, "topology comes from the garden endpoint");
assert.match(pageSource, /useNodes\(\{ gardenId \}\)/, "node rows come from the node list");
assert.doesNotMatch(modelSource, /connectivity_status\s*===/,
  "connectivity must never be folded into a health judgement");

// ---------------------------------------------------------------------------
// 7–14 Header axes
// ---------------------------------------------------------------------------

const steady = canonicalAxes(greenLiving, completeness(), 2);
assert.equal(steady.verdict, "All good");
assert.equal(steady.completenessReason, null, "a complete garden gets no normal completeness line");

const attention = canonicalAxes(living("amber", { open_alert_count: 2 }), completeness(), 2);
assert.equal(attention.verdict, "Needs attention");
assert.equal(attention.healthReason.message, "pH is outside its target range.");
assert.deepEqual(attention.alertCounts, ["2 open alerts"]);

const critical = canonicalAxes(living("red", { open_alert_count: 4 }), completeness(), 2);
assert.equal(critical.verdict, "Critical");
assert.deepEqual(critical.alertCounts, ["4 open alerts"]);
assert.deepEqual(
  canonicalAxes(living("amber", { reason: "threshold", open_alert_count: 0 }), completeness(), 1).alertCounts,
  [],
  "a warning with no episode must not claim an alert",
);

const gap = completeness({
  is_complete: false,
  primary_reason: reason({ type: "measurement_stale", message: "ec_1 is stale", state: "stale" }),
});
const missingReading = living("amber", { reason: "overdue", message: "Reading overdue.", open_alert_count: 0 });
const rest = canonicalAxes(missingReading, gap, 2);
assert.equal(rest.verdict, "Needs attention");
assert.equal(rest.healthReason.message, "Reading overdue.");
assert.ok(rest.completenessReason.message.length > 0);
assert.equal(canonicalAxes({ ...missingReading, data_gap: "Reading overdue." }, gap, 2).completenessReason, null);

const openAndMissing = living("red", { data_gap: "The reading is overdue." });
const both = canonicalAxes(openAndMissing, gap, 2);
assert.equal(both.verdict, "Critical");
assert.equal(both.healthReason.message, "pH is outside its target range.");
assert.equal(both.completenessReason.message, "The reading is overdue.");
assert.equal(both.completenessReason.nodeId, null, "a second gap must not inherit the first node's link");
assert.equal(canonicalAxes(undefined, completeness(), 2).verdict, "Not assessed");
assert.equal(canonicalAxes(greenLiving, completeness(), 2, false).state, "readings-unavailable");
const old = canonicalAxes(openAndMissing, gap, 2, false);
assert.equal(old.verdict, "Last known · Critical");
assert.equal(old.healthReason.nodeId, null);
assert.equal(old.completenessReason.message, "The reading is overdue.");
assert.deepEqual(old.alertCounts, ["Last known · 1 open alert"]);

for (const [code, status, expected] of [
  ["offline", "amber", "Needs attention"],
  ["overdue", "amber", "Needs attention"],
  ["failed", "amber", "Needs attention"],
  ["unknown", "neutral", "Not assessed"],
  ["waiting", "neutral", "Not assessed"],
  ["no_limits", "neutral", "Not assessed"],
]) {
  const axes = canonicalAxes(living(status, { reason: code, message: code, open_alert_count: 0 }), completeness(), 2);
  assert.equal(axes.verdict, expected);
  assert.equal(axes.healthReason.message, code);
  assert.deepEqual(axes.alertCounts, []);
}

assert.equal(freshnessCopy(RECENT, 2, false), "Updated 2 min ago");
assert.equal(freshnessCopy(RECENT, 2, true), "Last seen 2 min ago");
assert.equal(freshnessCopy(null, 2, false), "No contact yet");
assert.equal(freshnessCopy(null, 0, false), null, "without provisioned nodes there is no technical freshness");
assert.equal(freshnessCopy(RECENT, 0, false), null);

// 15 — header counts include onboarding nodes and stay reconcilable
assert.deepEqual(headerCounts(topology()), ["2 systems", "2 nodes", "1 garden-wide node"]);
assert.deepEqual(
  headerCounts(topology({ nodes: [summary("n1", "s1"), summary("n3", "s1", "onboarding")] })),
  ["2 systems", "2 nodes"],
  "garden-wide count is hidden at zero and onboarding nodes still count organisationally",
);
assert.deepEqual(
  headerCounts(topology({ systems: [], nodes: [] })),
  ["0 systems", "0 nodes"],
  "zero systems is always shown",
);
assert.equal(countCopy(1, "system"), "1 system");
assert.equal(countCopy(1, "garden-wide node"), "1 garden-wide node");
assert.equal(countCopy(2, "garden-wide node"), "2 garden-wide nodes");

// ---------------------------------------------------------------------------
// 16–20 Systems
// ---------------------------------------------------------------------------

const ordered = createGardenDetailModel(
  topology({ systems: [
    { system_id: "s2", name: "Zebra", created_at: "", updated_at: "" },
    { system_id: "s1", name: "Alpha", created_at: "", updated_at: "" },
  ] }),
  healthGarden({ systems: [
    { system_id: "s1", name: "Alpha", last_contact_at: RECENT, status: "red", living: living("red"), health: health("red", { alert_counts: { critical: 1, warning_or_error: 0 } }), completeness: completeness(), nodes: [] },
    { system_id: "s2", name: "Zebra", last_contact_at: RECENT, status: "green", living: greenLiving, health: health("green"), completeness: completeness(), nodes: [] },
  ] }),
  [listNode("n1", "s1")],
);
assert.deepEqual(ordered.systems.map((s) => s.systemId), ["s2", "s1"],
  "system order is exactly the garden endpoint order — never urgency-sorted");

const mixed = createGardenDetailModel(
  topology({
    systems: [
      { system_id: "s1", name: "NFT", created_at: "", updated_at: "" },
      { system_id: "s2", name: "Climate", created_at: "", updated_at: "" },
      { system_id: "s3", name: "Bed", created_at: "", updated_at: "" },
    ],
    nodes: [summary("n1", "s1"), summary("n2", "s2"), summary("n4", "s3", "onboarding")],
  }),
  healthGarden({ systems: [
    { system_id: "s1", name: "NFT", last_contact_at: RECENT, status: "red", living: living("red"), health: health("red", { alert_counts: { critical: 1, warning_or_error: 0 } }), completeness: completeness(), nodes: [] },
    { system_id: "s2", name: "Climate", last_contact_at: RECENT, status: "green", living: greenLiving, health: health("green"), completeness: completeness(), nodes: [] },
  ] }),
  [listNode("n1", "s1"), listNode("n2", "s2")],
);
assert.deepEqual(
  mixed.systems.map((s) => s.axes.verdict),
  ["Critical", "All good", "Setup in progress"],
  "critical, steady and setup cards stay visible at the same time",
);
assert.equal(mixed.emptyState, null, "a mixed garden gets no global replacement empty state");

// 19 — garden_no_contact never labels a system card
assert.equal(completenessStateLabel(reason({ type: "garden_no_contact" }), completeness(), 1), null);
assert.equal(completenessStateLabel(reason({ type: "system_no_contact" }), completeness(), 1), "No contact");
assert.equal(completenessStateLabel(reason({ type: "offline_node" }), completeness(), 1), "Node offline");
assert.equal(completenessStateLabel(reason({ type: "measurement_failed" }), completeness(), 1), "Reading failed");
assert.equal(completenessStateLabel(reason({ type: "measurement_stale" }), completeness(), 1), "Readings stale");
assert.equal(completenessStateLabel(reason({ type: "node_stale" }), completeness(), 1), "Readings stale");
assert.equal(completenessStateLabel(reason({ type: "measurement_unknown" }), completeness(), 1), "Readings unavailable");
const waitingCompleteness = completeness({
  is_complete: false, has_assessable_measurements: false, assessable_measurement_count: 0,
  never_reported_count: 2, expected_measurement_count: 2,
  measurement_state_counts: { ok: 0, stale: 2, failed: 0, unknown: 0 },
  primary_reason: reason({ type: "measurement_never_reported", message: "ec_1 has never reported", state: "stale" }),
});
assert.equal(
  completenessStateLabel(waitingCompleteness.primary_reason, waitingCompleteness, 1, waitingLiving),
  "Waiting for readings",
);
assert.equal(
  completenessStateLabel(
    waitingCompleteness.primary_reason,
    { ...waitingCompleteness, unknown_node_coverage_count: 1 },
    1, waitingLiving,
  ),
  "Readings unavailable",
  "unknown coverage disqualifies waiting",
);
// Regression: a scope whose nodes are offline or stale is never labelled
// waiting, even though its canonical reason is measurement_never_reported.
const offlineNeverReported = {
  ...waitingCompleteness,
  connectivity_counts: { online: 0, stale: 1, offline: 1, unknown: 0 },
};
assert.equal(
  completenessStateLabel(offlineNeverReported.primary_reason, offlineNeverReported, 2, waitingLiving),
  "Readings unavailable",
  "an offline or stale scope must not be dressed up as waiting",
);
assert.equal(
  canonicalAxes(missingReading, offlineNeverReported, 2).verdict,
  "Needs attention",
  "label and verdict must agree on the same canonical basis",
);
assert.equal(completenessStateLabel(reason({ type: "unknown" }), completeness(), 0), "No nodes yet");
assert.equal(canonicalAxes(waitingLiving, waitingCompleteness, 1).supportingCopy, waitingCopy(1));
assert.equal(canonicalAxes(missingReading, waitingCompleteness, 1).supportingCopy, null);
assert.equal(completenessStateLabel(waitingCompleteness.primary_reason, waitingCompleteness, 1, missingReading), "Readings unavailable");

// 20 — triage only with a node id
const withSource = render(React.createElement(HealthAxes, { axes: attention, idPrefix: "t" }));
assert.match(withSource, /href="\/nodes\/n1"/, "a reason naming a node offers source triage");
const noNode = canonicalAxes(
  living("amber", { node_id: null }),
  completeness(), 1,
);
assert.doesNotMatch(
  render(React.createElement(HealthAxes, { axes: noNode, idPrefix: "t" })),
  /href="\/nodes\//,
  "a reason without a node id stays plain text",
);
assert.match(withSource, /aria-describedby="t-health-reason"/,
  "verdict and reason are programmatically linked");

// The bounded state label accompanies a completeness reason, but never
// repeats a verdict that already says the same word.
const gapAxes = canonicalAxes(missingReading, gap, 2);
assert.match(
  render(React.createElement(HealthAxes, { axes: gapAxes, idPrefix: "t", stateLabel: "Readings stale" })),
  /gd-reason-label">Readings stale</,
  "a distinct state label is shown next to its canonical reason",
);
const unavailableAxesModel = canonicalAxes(unknownLiving, completeness({
  is_complete: false, has_assessable_measurements: false,
  primary_reason: reason({ type: "measurement_unknown", message: "ec_1 state is unknown", state: "unknown" }),
}), 2);
assert.equal(unavailableAxesModel.verdict, "Not assessed");
assert.doesNotMatch(
  render(React.createElement(HealthAxes, {
    axes: unavailableAxesModel, idPrefix: "t", stateLabel: "Not assessed",
  })),
  /gd-reason-label/,
  "a label identical to the verdict is not repeated",
);

// ---------------------------------------------------------------------------
// 21–25 Camera
// ---------------------------------------------------------------------------

assert.equal(cameraCandidate("s1", [listNode("n1", "s1")]), null, "no camera node means no request");
assert.equal(
  cameraCandidate("s1", [listNode("n1", "s1", { camera_capable: true })]),
  "n1",
  "exactly one provisioned camera node is the deterministic candidate",
);
assert.equal(
  cameraCandidate("s1", [listNode("n1", "s1", { camera_capable: true }), listNode("n2", "s1", { camera_capable: true })]),
  null,
  "several cameras means no request and no arbitrary pick",
);
assert.equal(
  cameraCandidate("s1", [listNode("n1", "s1", { camera_capable: true, provisioning_state: "onboarding" })]),
  null,
  "an onboarding camera node is not eligible",
);
assert.equal(
  cameraCandidate("s1", [listNode("n1", "s1", { camera_capable: true, connectivity_status: "offline" })]),
  "n1",
  "an offline camera keeps its stored snapshot eligibility",
);
assert.equal(
  cameraCandidate("s1", [listNode("n1", "s1", { camera_capable: true })], "pending"),
  null,
  "camera stays suppressed while the node list is unavailable",
);
// The ESP32-CAM misclassification found on real hardware. The board profile
// says the board hosts a camera; the legacy discovery flag the firmware never
// publishes says it does not. Garden Detail must follow the board profile, or
// a genuine camera node loses its role, its shortcut and its thumbnail.
const realEsp32Cam = listNode("n1", "s1", {
  camera_capable: true, has_camera: false, board_profile_id: "bp_esp32cam",
});
assert.equal(
  cameraCandidate("s1", [realEsp32Cam]), "n1",
  "a genuine ESP32-CAM is a camera candidate despite has_camera being false",
);
const camRow = nodeRows([summary("n1", "s1")], [realEsp32Cam])[0];
assert.equal(camRow.role, "Camera", "a genuine ESP32-CAM carries the Camera role");
assert.equal(camRow.cameraHref, "/nodes/n1/camera",
  "a genuine ESP32-CAM offers the camera shortcut");
assert.equal(
  cameraCandidate("s1", [listNode("n1", "s1", { has_camera: true, camera_capable: false })]),
  null,
  "the legacy discovery flag alone never makes a board camera-capable",
);

const thumbSource = await readFile(
  new URL("../src/features/nodes/DetailViews.tsx", import.meta.url), "utf8",
);
assert.match(thumbSource, /fetchStatus: "stored", limit: 1/, "only the latest stored snapshot is read");
assert.match(thumbSource, /before_last_reinstall/, "a historical frame keeps its reinstall provenance");
assert.match(thumbSource, /<CameraCard/, "the P5 camera exposes stored, waiting and unavailable states");

// ---------------------------------------------------------------------------
// 26–30 Disclosure
// ---------------------------------------------------------------------------

const card = createSystemCardModel(
  "s1", "NFT",
  [summary("n1", "s1"), summary("n5", "s1", "onboarding")],
  { system_id: "s1", name: "NFT", last_contact_at: RECENT, status: "green", living: greenLiving, health: health("green"), completeness: completeness(), nodes: [] },
  [listNode("n1", "s1", { camera_capable: true })],
);
assert.equal(card.nodeCount, 2, "the disclosure count comes from garden topology, onboarding included");
assert.equal(card.disclosureLabel(false), "Show 2 nodes in NFT");
assert.equal(card.disclosureLabel(true), "Hide 2 nodes in NFT");
assert.equal(card.nodes[0].href, "/nodes/n1", "a provisioned row leads to node detail");
assert.equal(card.nodes[1].href, "/onboarding/n5", "an onboarding row leads to the wizard");
assert.equal(card.nodes[0].cameraHref, "/nodes/n1/camera");
assert.equal(card.nodes[1].cameraHref, null, "an onboarding row has no camera entry");
assert.equal(card.nodes[0].role, "Camera");
assert.equal(card.nodes[1].role, null);
assert.deepEqual(
  nodeRows([summary("n1", "s1")], [listNode("n1", "s1")]).map((row) => row.role),
  [null],
  "board names are never used as node role copy",
);

const disclosure = render(React.createElement(NodeDisclosure, {
  listId: "list-1", label: "2 nodes", count: 2, expanded: false,
  onToggle: () => {}, nodes: card.nodes, pending: false,
}));
assert.match(disclosure, /aria-expanded="false"/);
assert.match(disclosure, /aria-controls="list-1"/);
assert.match(disclosure, /id="list-1"/);
assert.match(disclosure, /<button type="button"/, "the toggle is a real button");
assert.doesNotMatch(disclosure, /<a[^>]*>[^<]*<a/, "node row and camera entry are never nested");

// ---------------------------------------------------------------------------
// 31–34 Garden-wide
// ---------------------------------------------------------------------------

const wide = createGardenDetailModel(
  topology({ nodes: [summary("n1", "s1"), summary("n2", null), summary("n6", null, "onboarding")] }),
  healthGarden({ living: openAndMissing, unassigned_nodes: [{ node_id: "n2", living: openAndMissing }] }),
  [listNode("n1", "s1"), listNode("n2", null), listNode("n6", null, { provisioning_state: "onboarding" })],
);
assert.deepEqual(wide.gardenWideNodes.map((n) => n.nodeId), ["n2", "n6"],
  "the garden-wide tier holds exactly the nodes without a system");
assert.equal(wide.header.axes.verdict, "Critical");
assert.equal(wide.gardenWideNodes[0].livingLabel, "Critical");
assert.equal(wide.gardenWideNodes[1].livingLabel, null);
assert.equal(wide.gardenWideNodes[0].href, "/nodes/n2");
assert.equal(wide.gardenWideNodes[1].href, "/onboarding/n6");
assert.doesNotMatch(pageSource, /Unassigned/, "the word Unassigned never appears");
assert.match(pageSource, /Direct garden nodes[\s\S]*Their placement and coverage are not implied/);

// ---------------------------------------------------------------------------
// 35–42 Empty, setup and waiting states
// ---------------------------------------------------------------------------

const bare = createGardenDetailModel(topology({ systems: [], nodes: [] }), healthGarden(), []);
assert.equal(bare.emptyState.headline, "This garden is ready");
assert.match(bare.emptyState.supporting, /Add a node to start monitoring it\./);
assert.equal(bare.header.axes.verdict, "This garden is ready");
assert.notEqual(bare.header.axes.verdict, "No contact");

const noSystems = createGardenDetailModel(
  topology({ systems: [], nodes: [summary("n2", null)] }), healthGarden(), [listNode("n2", null)],
);
assert.equal(noSystems.emptyState, null);
assert.equal(noSystems.systemsEmptyState.headline, "No systems yet");
assert.equal(noSystems.systemsEmptyState.supporting,
  "Systems group nodes that work together in one growing setup.");

const onboardingOnly = createGardenDetailModel(
  topology({ systems: [], nodes: [summary("n7", null, "onboarding")] }), healthGarden(), [],
);
assert.equal(onboardingOnly.systemsEmptyState.headline, "Setup in progress");
assert.notEqual(onboardingOnly.emptyState?.headline, "This garden is ready");
assert.equal(onboardingOnly.header.axes.verdict, "Setup in progress");
assert.equal(onboardingOnly.header.axes.supportingCopy, "Your node is still being provisioned.");

const emptySystem = createSystemCardModel("s1", "NFT", [], undefined, []);
assert.equal(emptySystem.emptyState.headline, "No nodes yet");
assert.equal(emptySystem.emptyState.supporting, "This system is ready for its first node.");
assert.equal(emptySystem.axes.verdict, "No nodes yet");
assert.notEqual(emptySystem.axes.verdict, "No contact", "an empty system is never No contact");

const onboardingSystem = createSystemCardModel(
  "s1", "NFT", [summary("n5", "s1", "onboarding")], undefined, [],
);
assert.equal(onboardingSystem.axes.verdict, "Setup in progress");
assert.equal(onboardingSystem.emptyState.supporting, "This node is still being provisioned.");
assert.equal(
  createSystemCardModel("s1", "NFT", [summary("n5", "s1", "onboarding"), summary("n6", "s1", "discovered")], undefined, []).emptyState.supporting,
  "2 nodes are still being provisioned.",
);
// Rendered card: the setup sentence appears exactly once, not in both the
// axes and the empty-state block.
const setupCardMarkup = renderCard({ system: onboardingSystem });
assert.equal(
  setupCardMarkup.split("This node is still being provisioned.").length - 1,
  1,
  "the setup sentence must be stated once, not repeated by the empty-state block",
);
assert.match(setupCardMarkup, /Setup in progress/);
assert.doesNotMatch(setupCardMarkup, /Add node/, "a still-provisioning system offers no Add node CTA");

// Rendered card: an empty system keeps its own supporting copy and CTA.
const emptyCardMarkup = renderCard({ system: emptySystem });
assert.equal(
  emptyCardMarkup.split("This system is ready for its first node.").length - 1,
  1,
);
assert.match(emptyCardMarkup, /No nodes yet/);
assert.match(emptyCardMarkup, /href="\/onboarding\?garden_id=g1&amp;system_id=s1"/,
  "the Add node CTA carries garden and system ids");

// P6.4: the card is a real link. Its menu lives on the System page.
const activeCardMarkup = renderCard({ system: card });
assert.match(activeCardMarkup, /2 nodes/);
assert.match(activeCardMarkup, /<article class="ngds-object-card" data-kind="system" data-layout="row"/);
assert.match(activeCardMarkup, /href="\/gardens\/g1\/systems\/s1">NFT<\/a>/);
assert.match(activeCardMarkup, /192\/system.ground-bed.neutral.webp/);
assert.doesNotMatch(activeCardMarkup, /aria-haspopup="menu"/);
const systemActions = render(React.createElement(SystemActions, { system: card, gardenId: "g1", onDelete: () => {} }));
assert.match(systemActions, /aria-expanded="false"/);
assert.match(systemActions, /aria-label="Actions for NFT"/);
assert.match(pageSource, /system \? system.cameraNodeId : cameraCandidate\(null, nodes, nodeAvailability\)/);
assert.match(pageSource, /node\.system_id !== \(systemId \?\? null\)[\s\S]*!node.camera_configured/);
assert.match(pageSource, /garden\.garden_id !== gardenId \|\| \(systemId !== undefined && !system\)/);
assert.match(pageSource, /<ScopeReadings garden=\{garden\} systemId=\{systemId\}/);
const scopeTopology = {
  systems: [{ system_id: "s_2" }, { system_id: "s_1" }],
  nodes: [summary("direct", null), summary("a", "s_1"), summary("b", "s_2"),
    summary("c", "s_2"), summary("setup", "s_2", "onboarding"), summary("other", "unknown")],
};
assert.deepEqual(scopeMembers(scopeTopology).map(n => n.node_id), ["b", "c", "a", "direct"]);
assert.deepEqual(scopeMembers(scopeTopology, "s_2").map(n => n.node_id), ["b", "c"]);
assert.deepEqual(scopeMembers(scopeTopology, "unknown"), []);

assert.equal(setupCopy(1, "garden"), "Your node is still being provisioned.");
assert.equal(setupCopy(1, "system"), "This node is still being provisioned.");
assert.equal(setupCopy(3, "system"), "3 nodes are still being provisioned.");
assert.equal(waitingCopy(1), "Your node is set up — waiting for its first reading.");
assert.equal(waitingCopy(2), "2 nodes are set up — waiting for their first readings.");

// 40b — a valid but empty provisioned scope is never waiting
const emptyScopeCompleteness = completeness({
  is_complete: false, has_assessable_measurements: false,
  expected_measurement_count: 0, assessable_measurement_count: 0, never_reported_count: 0,
  measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
  connectivity_counts: { online: 0, stale: 0, offline: 0, unknown: 0 },
  primary_reason: reason({
    type: "unknown", message: "No expected measurements are available",
    node_id: null, node_name: null, measurement_id: null, state: "unknown", severity: null,
  }),
});
assert.notEqual(
  canonicalAxes(unknownLiving, emptyScopeCompleteness, 1).verdict,
  "Waiting for readings",
  "an empty scope has nothing to wait for",
);
assert.equal(canonicalAxes(unknownLiving, emptyScopeCompleteness, 1).verdict, "Not assessed");

// 40c — green + complete offers no alternative state copy
const green = canonicalAxes(greenLiving, completeness(), 2);
assert.equal(green.completenessReason, null);
assert.equal(green.supportingCopy, null);
assert.deepEqual(green.alertCounts, []);

// 41 — stale / failed / unknown / offline are never waiting
for (const type of ["measurement_stale", "measurement_failed", "measurement_unknown", "offline_node", "node_stale"]) {
  const axes = canonicalAxes(unknownLiving, completeness({
    is_complete: false, has_assessable_measurements: false,
    primary_reason: reason({ type, message: `${type} message`, state: "unknown" }),
  }), 2);
  assert.equal(axes.supportingCopy, null, `${type} must not become waiting`);
}

// 42 — a failed or pending request is never an empty state
const raceModel = createGardenDetailModel(topology(), undefined, [], "unavailable");
assert.equal(raceModel.emptyState, null, "a missing health response is not an empty garden");
assert.equal(raceModel.header.axes.state, "unavailable");
assert.equal(raceModel.header.axes.verdict, "Status unavailable");
assert.equal(raceModel.systems[0].axes.verdict, "Status unavailable",
  "a system without a health counterpart shows unavailable axes, not a local status");
assert.match(pageSource, /Health and completeness are unavailable\./);

// ---------------------------------------------------------------------------
// 43–52 Actions and delete flows
// ---------------------------------------------------------------------------

const gardenMenu = pageSource.slice(
  pageSource.indexOf("label={`Actions for ${garden.name}`}"),
  pageSource.indexOf("</header>"),
);
for (const action of ["Rename", "Edit description", "New system", "Add node", "Alert rules…", "Delete garden"]) {
  assert.ok(gardenMenu.includes(`label: "${action}"`), `garden menu must offer ${action}`);
}
assert.equal((gardenMenu.match(/label: "/g) ?? []).length, 6, "the garden menu includes contextual assignment");

const systemMenu = cardSource.slice(
  cardSource.indexOf("label={`Actions for ${system.name}`}"),
  cardSource.indexOf("/>", cardSource.indexOf("label={`Actions for ${system.name}`}")),
);
for (const action of ["Rename", "Add node", "Alert rules…", "Delete system"]) {
  assert.ok(systemMenu.includes(`label: "${action}"`), `system menu must offer ${action}`);
}
assert.equal((systemMenu.match(/label: "/g) ?? []).length, 4, "the system menu includes contextual assignment");
assert.doesNotMatch(systemMenu, /Edit description|Move|Find/, "a system has no description, move or find action");

// 45/46 — the shared Pass B editor, with the invocation scope only
assert.match(pageSource, /scopeType: "garden", scopeId: gardenId/);
assert.match(cardSource, /scopeType: "system",\s*scopeId: system\.systemId/);
assert.match(pageSource, /RuleScopeDialog/);
assert.match(cardSource, /RuleScopeDialog/);

// 47 — onboarding search params carry ids, never names
assert.match(pageSource, /\/onboarding\?garden_id=\$\{encodeURIComponent\(gardenId\)\}/);
assert.match(cardSource, /\/onboarding\?garden_id=\$\{encodeURIComponent\(gardenId\)\}&system_id=\$\{encodeURIComponent\(system\.systemId\)\}/);

// 48–50 — garden delete
const dialogSource = await readFile(
  new URL("../src/features/gardens/DeleteDialogs.tsx", import.meta.url), "utf8",
);
assert.match(dialogSource, /there is no other\s*\n?\s*garden to move them to/,
  "without a target garden the dialog is honest instead of offering a doomed button");
assert.match(dialogSource, /Move nodes & continue/);
assert.match(pageSource, /update: \{ garden_id: targetGardenId, system_id: null \}/,
  "every moved node lands garden-wide in the target garden");
assert.doesNotMatch(pageSource, /system_name|systems\.find\(.*name/,
  "system assignments are never matched or recreated by name");
assert.match(pageSource, /setMoveProgress\(\{ moved, remaining: movable\.length - moved/,
  "a partial move reports moved and remaining counts");
const partialFailureIndex = pageSource.indexOf('"Some nodes could not be moved.');
const deleteAfterMoveIndex = pageSource.indexOf("deleteGarden.mutate(gardenId");
assert.ok(partialFailureIndex >= 0, "a partial move must report a failure");
assert.ok(deleteAfterMoveIndex >= 0, "the move flow must end in a garden delete");
assert.ok(
  partialFailureIndex < deleteAfterMoveIndex,
  "a partial move returns before the garden delete — the source garden is kept",
);
assert.match(pageSource, /setActionError\(errorText\(error, "Some nodes could not be moved[\s\S]{0,40}\);\s*\n\s*return;/,
  "the partial-move branch returns instead of falling through to delete");

// 51/52 — system delete preflight and atomic backend
assert.match(dialogSource, /nodes become garden-wide\./);
assert.match(dialogSource, /direct system rules will be deleted\./);
assert.match(dialogSource, /Measurements and alert history remain unchanged\./);
assert.match(pageSource, /useAlertRules\(\{ scopeType: "system", scopeId: systemId \}\)/,
  "the preflight counts direct system rules only");
assert.match(pageSource, /deleteSystem\.mutate\(/);
assert.doesNotMatch(pageSource, /patchNode[\s\S]{0,200}deleteSystem/,
  "no local node or rule pre-mutation before the atomic system delete");

// ---------------------------------------------------------------------------
// 53–61 Accessibility, responsive and styling
// ---------------------------------------------------------------------------

assert.match(pageSource, /<Breadcrumbs items=\{\[/);
assert.match(pageSource, /label: garden.name, href: system \? gardenHref : undefined/);
const menuSource = await readFile(
  new URL("../src/features/gardens/ActionsMenu.tsx", import.meta.url), "utf8",
);
assert.match(menuSource, /aria-haspopup="menu"/);
assert.match(menuSource, /aria-expanded=\{open\}/);
assert.match(menuSource, /event\.key === "Escape"/);
assert.match(menuSource, /ArrowDown/, "menus are keyboard operable");
assert.match(menuSource, /triggerRef\.current\?\.focus\(\)/, "focus returns to the trigger");
assert.match(dialogSource, /role="dialog"/);
assert.match(dialogSource, /aria-modal="true"/);
assert.match(dialogSource, /nextTrapTarget\(/, "dialogs reuse the reviewed Pass B focus trap");
assert.match(dialogSource, /return \(\) => previous\?\.focus\(\)/, "dialogs return focus to their opener");

const css = await readFile(
  new URL("../src/features/gardens/GardenDetailPage.css", import.meta.url), "utf8",
);
assert.doesNotMatch(css, /1160px/, "no historical hard-coded dashboard island");
assert.doesNotMatch(css, /\.gd-card\s*\{[^}]*box-shadow/, "system cards carry no resting shadow");
assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b/, "colours come from tokens, never hard-coded hex");
assert.match(css, /prefers-reduced-motion/);
assert.match(css, /min-height: 44px/, "touch targets reach 44px");
assert.match(css, /@media \(max-width: 680px\)[\s\S]*grid-template-columns: 1fr/,
  "narrow viewports collapse to one column");
assert.match(css, /gd-verdict-mark/, "status is carried by more than colour");

console.log("Garden Detail Pass C contract checks passed");
