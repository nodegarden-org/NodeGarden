import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const stubStyles = {
  name: "stub-styles",
  enforce: "pre",
  resolveId(id) {
    return id.endsWith(".css") ? "\0stub-styles.js" : null;
  },
  load(id) {
    return id === "\0stub-styles.js" ? "export default {};" : null;
  },
};
const importModule = async (relativePath) => {
  const modulePath = fileURLToPath(new URL(relativePath, import.meta.url));
  return (await runnerImport(modulePath, { root, plugins: [stubStyles] })).module;
};

const {
  createOverviewPageModel,
  hasReportedExpectedMeasurement,
  isWaitingForFirstReading,
} = await importModule("../src/features/dashboard/dashboardModels.ts");
const { deriveOverviewEntryState, isOverviewEntryRoute } = await importModule(
  "../src/features/dashboard/entryStateModel.ts",
);
const {
  addFirstReadingRewardHolds,
  confirmedFirstReadingHandoff,
  expireFirstReadingRewardHold,
  FirstReadingSessionTracker,
  consumeFirstReadingHandoff,
  registerFirstReadingHandoff,
  scheduleFirstReadingRewardExpirations,
} = await importModule("../src/features/dashboard/firstReadingSession.ts");
const { FirstRunPage } = await importModule(
  "../src/features/dashboard/FirstRunPage.tsx",
);
const { GardenCard } = await importModule(
  "../src/features/dashboard/GardenCard.tsx",
);

function health(status = "green") {
  return {
    status,
    primary_reason: null,
    alert_counts: { critical: 0, warning_or_error: 0 },
  };
}

function reason(type, overrides = {}) {
  return {
    type,
    message: "Canonical completeness reason.",
    garden_id: "g1",
    garden_name: "Greenhouse",
    system_id: "s1",
    system_name: "Climate",
    node_id: "n1",
    node_name: "Reservoir Node",
    measurement_id: "temperature_air",
    state: "stale",
    connectivity_status: null,
    severity: null,
    ...overrides,
  };
}

function completeness(overrides = {}) {
  return {
    is_complete: true,
    has_assessable_measurements: true,
    expected_measurement_count: 1,
    assessable_measurement_count: 1,
    never_reported_count: 0,
    unknown_node_coverage_count: 0,
    measurement_state_counts: { ok: 1, stale: 0, failed: 0, unknown: 0 },
    connectivity_counts: { online: 1, stale: 0, offline: 0, unknown: 0 },
    primary_reason: null,
    ...overrides,
  };
}

const clearAssessment = {
  status: "green", reason: "within_limits", message: "Within limits.",
  node_id: "n1", measurement_id: "ph_1", data_gap: null, open_alert_count: 0,
};
const waitingAssessment = { ...clearAssessment, status: "neutral", reason: "waiting", message: "Waiting for readings." };
const unavailableAssessment = { ...clearAssessment, status: "neutral", reason: "unknown", message: "Monitoring unknown." };

function garden(completenessAxis = completeness(), overrides = {}) {
  return {
    garden_id: "g1",
    name: "Greenhouse",
    display_order: 0,
    created_at: "2026-01-01T00:00:00Z",
    last_contact_at: "2026-08-03T08:00:00Z",
    status: "green",
    health: health(completenessAxis.has_assessable_measurements ? "green" : null),
    living: completenessAxis.is_complete ? clearAssessment
      : completenessAxis.primary_reason?.type === "measurement_never_reported" ? waitingAssessment : unavailableAssessment,
    completeness: completenessAxis,
    systems: [],
    unassigned_nodes: [],
    ...overrides,
  };
}

function response(completenessAxis = completeness(), overrides = {}) {
  return {
    generated_at: "2026-08-03T08:00:01Z",
    status: "green",
    health: health(completenessAxis.has_assessable_measurements ? "green" : null),
    living: completenessAxis.is_complete ? clearAssessment
      : completenessAxis.primary_reason?.type === "measurement_never_reported" ? waitingAssessment : unavailableAssessment,
    completeness: completenessAxis,
    gardens: [garden(completenessAxis)],
    ...overrides,
  };
}

function structure(overrides = {}) {
  return {
    garden_id: "g1",
    name: "Greenhouse",
    description: null,
    display_order: 0,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-08-03T08:00:00Z",
    systems: [],
    node_count: 1,
    unassigned_node_count: 0,
    ...overrides,
  };
}

const waiting = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  assessable_measurement_count: 0,
  never_reported_count: 1,
  measurement_state_counts: { ok: 0, stale: 1, failed: 0, unknown: 0 },
  primary_reason: reason("measurement_never_reported", {
    message: "temperature_air has never reported.",
  }),
});
const reported = completeness();

function waitingFor(gardenId, gardenName, nodeId, nodeName) {
  return completeness({
    is_complete: false,
    has_assessable_measurements: false,
    assessable_measurement_count: 0,
    never_reported_count: 1,
    measurement_state_counts: { ok: 0, stale: 1, failed: 0, unknown: 0 },
    primary_reason: reason("measurement_never_reported", {
      message: "temperature_air has never reported.",
      garden_id: gardenId,
      garden_name: gardenName,
      node_id: nodeId,
      node_name: nodeName,
    }),
  });
}

// The central entry model owns every durable composition choice.
assert.equal(deriveOverviewEntryState({
  setupState: {
    first_run_completed_at: null,
    has_gardens: false,
    has_provisioned_nodes: false,
    show_first_run: true,
  },
}).state, "first_run");
assert.equal(deriveOverviewEntryState({
  setupState: {
    first_run_completed_at: null,
    has_gardens: true,
    has_provisioned_nodes: false,
    show_first_run: false,
  },
}).state, "populated", "existing installations must bypass First Run");
assert.equal(isOverviewEntryRoute("/"), true);
for (const deepLink of [
  "/onboarding",
  "/onboarding/n1",
  "/nodes/n1",
  "/settings",
  "/gardens/g1",
]) {
  assert.equal(
    isOverviewEntryRoute(deepLink),
    false,
    `${deepLink} must bypass the First Run gate`,
  );
}

assert.equal(confirmedFirstReadingHandoff(false, true, {
  node_id: "n1",
  garden_id: "g1",
  provisioning_state: "provisioned",
}), null, "intermediate Onboarding state must not navigate");
assert.equal(confirmedFirstReadingHandoff(true, true, {
  node_id: "n1",
  garden_id: "g1",
  provisioning_state: "onboarding",
}), null, "unconfirmed provisioning must not navigate");
assert.equal(confirmedFirstReadingHandoff(true, true, {
  node_id: "n1",
  garden_id: null,
  provisioning_state: "provisioned",
}), null, "an unconfirmed Garden ID must not enter the handoff");
assert.equal(confirmedFirstReadingHandoff(true, false, {
  node_id: "n1",
  garden_id: "g1",
  provisioning_state: "provisioned",
}), null, "a populated Garden must not manufacture a first-reading reward");
assert.deepEqual(confirmedFirstReadingHandoff(true, true, {
  node_id: "n1",
  garden_id: "g1",
  provisioning_state: "provisioned",
}), {
  pendingFirstReadingGardenId: "g1",
  pendingFirstReadingNodeId: "n1",
});

// O05: a shell-free choice. Entering either path is read-only.
const firstRunMarkup = renderToStaticMarkup(React.createElement(FirstRunPage, {
  hub: "connected", theme: "light", onTheme() {}, onStart() {}, onExplore() {},
}));
assert.match(firstRunMarkup, /Welcome to/);
assert.match(firstRunMarkup, /Explore NodeGarden/);
assert.match(firstRunMarkup, /Start growing/);
assert.match(firstRunMarkup, /Hub connected/);
assert.match(firstRunMarkup, /illustrations\/768\/system\.grow-tower\.strawberry\.webp/);
assert.match(firstRunMarkup, /illustrations\/768\/system\.pot\.herbs\.webp/);
assert.doesNotMatch(firstRunMarkup, /app-shell|ngds-dock|simulated/i);
assert.equal((firstRunMarkup.match(/class="fe-choice"/g) ?? []).length, 2);

// Nothing Yet uses the Gardens API structure and frozen copy.
const nothing = createOverviewPageModel(response(completeness({
  is_complete: false,
  has_assessable_measurements: false,
  expected_measurement_count: 0,
  assessable_measurement_count: 0,
  measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
  connectivity_counts: { online: 0, stale: 0, offline: 0, unknown: 0 },
}), { gardens: [] }), []);
assert.equal(nothing.stage, "nothing_yet");
assert.equal(deriveOverviewEntryState({
  gardenHealth: response(completeness({
    is_complete: false,
    has_assessable_measurements: false,
    expected_measurement_count: 0,
    assessable_measurement_count: 0,
    measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
    connectivity_counts: { online: 0, stale: 0, offline: 0, unknown: 0 },
  }), { gardens: [] }),
  gardens: [],
}).state, "nothing_yet");
assert.equal(nothing.steward.headline, "Welcome to NodeGarden");
assert.match(nothing.steward.supportingCopy, /plant the first node together/);

// Dormant is structural: discovered/onboarding nodes do not increase node_count.
const dormant = createOverviewPageModel(
  response(completeness({
    is_complete: false,
    has_assessable_measurements: false,
    expected_measurement_count: 0,
    assessable_measurement_count: 0,
    measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
    connectivity_counts: { online: 0, stale: 0, offline: 0, unknown: 0 },
  })),
  [structure({ node_count: 0 })],
);
assert.equal(dormant.stage, "dormant_gardens");
assert.equal(dormant.steward.headline, "One step to go");
assert.equal(dormant.gardens[0].pill, "Not assessed");
const dormantMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: dormant.gardens[0],
  onOpen: () => undefined,
  onAddNode: () => undefined,
}));
assert.match(dormantMarkup, /Add node/);
assert.match(dormantMarkup, /waiting for its first node to bring it to life/);
assert.doesNotMatch(dormantMarkup, /role="link"|tabindex="0"/);
assert.doesNotMatch(dormantMarkup, /Open Greenhouse garden details/);

// Garden ordering remains display_order then created_at in entry states.
const ordered = response(waiting, {
  gardens: [
    garden(waiting, { garden_id: "g3", name: "Third", display_order: 2 }),
    garden(waiting, { garden_id: "g2", name: "Second", display_order: 1, created_at: "2026-02-01T00:00:00Z" }),
    garden(waiting, { garden_id: "g1", name: "First", display_order: 1, created_at: "2026-01-01T00:00:00Z" }),
  ],
});
assert.deepEqual(
  createOverviewPageModel(ordered, [
    structure({ garden_id: "g3", display_order: 2, node_count: 0 }),
    structure({ garden_id: "g2", display_order: 1, created_at: "2026-02-01T00:00:00Z", node_count: 0 }),
    structure({ garden_id: "g1", display_order: 1, created_at: "2026-01-01T00:00:00Z", node_count: 0 }),
  ]).gardens.map(({ gardenId }) => gardenId),
  ["g1", "g2", "g3"],
);
assert.equal(createOverviewPageModel(ordered, [
  structure({ garden_id: "g3", display_order: 2, node_count: 0 }),
  structure({ garden_id: "g2", display_order: 1, node_count: 0 }),
  structure({ garden_id: "g1", display_order: 1, node_count: 0 }),
]).stage, "dormant_gardens");

// Mixed installations always retain every Garden card.
const noNodes = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  expected_measurement_count: 0,
  assessable_measurement_count: 0,
  never_reported_count: 0,
  measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
  connectivity_counts: { online: 0, stale: 0, offline: 0, unknown: 0 },
});
const waitingG1 = waitingFor("g1", "Propagation", "n1", "Propagation Node");
const waitingG2 = waitingFor("g2", "Greenhouse", "n2", "Climate Node");
const mixedGlobal = completeness({
  is_complete: false,
  expected_measurement_count: 2,
  assessable_measurement_count: 1,
  never_reported_count: 1,
  measurement_state_counts: { ok: 1, stale: 1, failed: 0, unknown: 0 },
  connectivity_counts: { online: 2, stale: 0, offline: 0, unknown: 0 },
  primary_reason: waitingG2.primary_reason,
});

const populatedAndDormant = createOverviewPageModel(response(completeness(), {
  gardens: [
    garden(completeness(), { garden_id: "g1", name: "Greenhouse" }),
    garden(noNodes, { garden_id: "g2", name: "Orchard", display_order: 1 }),
  ],
}), [
  structure({ garden_id: "g1", name: "Greenhouse", node_count: 1 }),
  structure({ garden_id: "g2", name: "Orchard", display_order: 1, node_count: 0 }),
]);
assert.equal(populatedAndDormant.stage, "populated");
assert.deepEqual(
  populatedAndDormant.gardens.map(({ gardenId, state }) => [gardenId, state]),
  [["g1", "steady"], ["g2", "dormant"]],
);

const populatedAndWaiting = createOverviewPageModel(response(mixedGlobal, {
  gardens: [
    garden(completeness(), { garden_id: "g1", name: "Propagation" }),
    garden(waitingG2, { garden_id: "g2", name: "Greenhouse", display_order: 1 }),
  ],
}), [
  structure({ garden_id: "g1", name: "Propagation" }),
  structure({ garden_id: "g2", name: "Greenhouse", display_order: 1 }),
]);
assert.equal(populatedAndWaiting.stage, "populated");
assert.deepEqual(
  populatedAndWaiting.gardens.map(({ gardenId, state }) => [gardenId, state]),
  [["g1", "steady"], ["g2", "waiting"]],
);

const waitingDormantPopulated = createOverviewPageModel(response(mixedGlobal, {
  gardens: [
    garden(waitingG1, { garden_id: "g1", name: "Propagation" }),
    garden(noNodes, { garden_id: "g2", name: "Orchard", display_order: 1 }),
    garden(completeness(), { garden_id: "g3", name: "Greenhouse", display_order: 2 }),
  ],
}), [
  structure({ garden_id: "g1", name: "Propagation" }),
  structure({ garden_id: "g2", name: "Orchard", display_order: 1, node_count: 0 }),
  structure({ garden_id: "g3", name: "Greenhouse", display_order: 2 }),
]);
assert.equal(waitingDormantPopulated.stage, "populated");
assert.deepEqual(
  waitingDormantPopulated.gardens.map(({ gardenId, state }) => [gardenId, state]),
  [["g1", "waiting"], ["g2", "dormant"], ["g3", "steady"]],
);

const allWaitingGlobal = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  expected_measurement_count: 2,
  assessable_measurement_count: 0,
  never_reported_count: 2,
  measurement_state_counts: { ok: 0, stale: 2, failed: 0, unknown: 0 },
  connectivity_counts: { online: 2, stale: 0, offline: 0, unknown: 0 },
  primary_reason: waitingG1.primary_reason,
});
const multipleWaiting = createOverviewPageModel(response(allWaitingGlobal, {
  gardens: [
    garden(waitingG1, { garden_id: "g1", name: "Propagation" }),
    garden(waitingG2, { garden_id: "g2", name: "Greenhouse", display_order: 1 }),
  ],
}), [
  structure({ garden_id: "g1", name: "Propagation" }),
  structure({ garden_id: "g2", name: "Greenhouse", display_order: 1 }),
]);
assert.equal(multipleWaiting.stage, "waiting_for_first_reading");
assert.deepEqual(
  multipleWaiting.gardens.map(({ gardenId, state }) => [gardenId, state]),
  [["g1", "waiting"], ["g2", "waiting"]],
);

// Waiting is narrow, named, reload-reconstructable, and never an error style.
assert.equal(isWaitingForFirstReading(waiting), true);
const waitingModel = createOverviewPageModel(response(waiting), [structure()]);
assert.equal(waitingModel.stage, "waiting_for_first_reading");
assert.equal(deriveOverviewEntryState({
  gardenHealth: response(waiting),
  gardens: [structure()],
}).state, "waiting_for_first_reading");
assert.equal(waitingModel.steward.headline, "Almost there");
assert.equal(waitingModel.gardens[0].pill, "Not assessed");
const waitingMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: waitingModel.gardens[0],
  onOpen: () => undefined,
}));
assert.match(waitingMarkup, /Reservoir Node is provisioned/);
assert.match(waitingMarkup, /Reservoir Node · never/);
assert.equal(
  createOverviewPageModel(response(waiting), [structure()]).stage,
  "waiting_for_first_reading",
  "reload must reconstruct Waiting from backend facts",
);

const pluralWaitingModel = createOverviewPageModel(
  response(waiting),
  [structure({ node_count: 2 })],
);
const pluralWaitingMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: pluralWaitingModel.gardens[0],
  onOpen: () => undefined,
}));
assert.match(
  pluralWaitingModel.steward.supportingCopy,
  /Your nodes are set up — waiting for their first readings/,
);
assert.match(pluralWaitingMarkup, /2 nodes are provisioned/);
assert.match(pluralWaitingMarkup, /2 nodes · never/);
assert.doesNotMatch(pluralWaitingMarkup, /Reservoir Node is provisioned/);

const missingApplied = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  expected_measurement_count: 0,
  assessable_measurement_count: 0,
  never_reported_count: 0,
  unknown_node_coverage_count: 1,
  measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
  primary_reason: reason("unknown", { measurement_id: null, state: "unknown" }),
});
const invalidApplied = { ...missingApplied, primary_reason: reason("unknown", {
  message: "NodeGarden can't determine the expected readings for Reservoir Node.",
  measurement_id: null,
  state: "unknown",
}) };
const mixedCoverageGap = completeness({
  ...waiting,
  unknown_node_coverage_count: 1,
});
const failed = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  assessable_measurement_count: 0,
  never_reported_count: 1,
  measurement_state_counts: { ok: 0, stale: 0, failed: 1, unknown: 0 },
  primary_reason: reason("measurement_failed", { state: "failed" }),
});
const staleAfterValue = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  assessable_measurement_count: 0,
  never_reported_count: 0,
  measurement_state_counts: { ok: 0, stale: 1, failed: 0, unknown: 0 },
  primary_reason: reason("measurement_stale"),
});
const otherUnknown = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  assessable_measurement_count: 0,
  never_reported_count: 1,
  measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 1 },
  primary_reason: reason("measurement_unknown", { state: "unknown" }),
});
const partiallyReported = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  expected_measurement_count: 2,
  assessable_measurement_count: 0,
  never_reported_count: 1,
  measurement_state_counts: { ok: 0, stale: 2, failed: 0, unknown: 0 },
  primary_reason: reason("measurement_never_reported"),
});
const noExpectedMeasurements = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  expected_measurement_count: 0,
  assessable_measurement_count: 0,
  never_reported_count: 0,
  measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
  primary_reason: reason("unknown", { measurement_id: null, state: "unknown" }),
});
for (const unavailable of [
  missingApplied,
  invalidApplied,
  mixedCoverageGap,
  failed,
  staleAfterValue,
  otherUnknown,
  partiallyReported,
  noExpectedMeasurements,
]) {
  assert.equal(isWaitingForFirstReading(unavailable), false);
  assert.notEqual(
    createOverviewPageModel(response(unavailable), [structure()]).gardens[0].state,
    "waiting",
  );
  assert.equal(deriveOverviewEntryState({
    gardenHealth: response(unavailable),
    gardens: [structure()],
  }).state, "populated");
}
assert.equal(mixedCoverageGap.primary_reason.type, "measurement_never_reported");
assert.equal(
  createOverviewPageModel(response(mixedCoverageGap), [structure()]).gardens[0].state,
  "readings-unavailable",
  "an unknown node-coverage gap must disqualify warm Waiting even when never-reported wins",
);

// Reward requires a confirmed REST transition; repeated observations dedupe.
assert.equal(hasReportedExpectedMeasurement(waiting), false);
assert.equal(hasReportedExpectedMeasurement(reported), true);
const tracker = new FirstReadingSessionTracker();
assert.deepEqual(tracker.observe(null, response(waiting)), []);
assert.deepEqual(
  tracker.observe(response(waiting), response(waiting)),
  [],
  "an event without a changed REST response must not reward",
);
assert.deepEqual(tracker.observe(response(waiting), response(reported)), ["g1"]);
assert.deepEqual(tracker.observe(response(waiting), response(reported)), []);
assert.deepEqual(tracker.observe(response(reported), response(reported)), []);
assert.deepEqual(tracker.observe(response(reported), response(waiting)), []);
assert.deepEqual(
  tracker.observe(response(waiting), response(reported)),
  [],
  "a garden is rewarded at most once per running session",
);
assert.deepEqual(tracker.observe(null, response(reported)), [], "remount must not replay");
assert.deepEqual(
  new FirstReadingSessionTracker().observe(null, response(reported)),
  [],
  "reload starts without an observed transition and must not replay",
);

const fastTracker = new FirstReadingSessionTracker();
assert.deepEqual(fastTracker.observe(null, response(reported), {
  pendingFirstReadingGardenId: "g1",
  pendingFirstReadingNodeId: "n1",
}), ["g1"]);

const sharedRewards = new Set();
const beforeRemount = new FirstReadingSessionTracker(sharedRewards);
assert.deepEqual(beforeRemount.observe(null, response(waiting)), []);
const afterRemount = new FirstReadingSessionTracker(sharedRewards);
assert.deepEqual(
  afterRemount.observe(null, response(reported)),
  [],
  "mount-local arming must not survive an ordinary Overview remount",
);

const twoWaitingResponse = response(allWaitingGlobal, {
  gardens: [
    garden(waitingG1, { garden_id: "g1", name: "Propagation" }),
    garden(waitingG2, { garden_id: "g2", name: "Greenhouse", display_order: 1 }),
  ],
});
const twoReportedResponse = response(completeness({
  expected_measurement_count: 2,
  assessable_measurement_count: 2,
  never_reported_count: 0,
  measurement_state_counts: { ok: 2, stale: 0, failed: 0, unknown: 0 },
  connectivity_counts: { online: 2, stale: 0, offline: 0, unknown: 0 },
}), {
  gardens: [
    garden(reported, { garden_id: "g1", name: "Propagation" }),
    garden(reported, { garden_id: "g2", name: "Greenhouse", display_order: 1 }),
  ],
});
const twoGardenTracker = new FirstReadingSessionTracker();
assert.deepEqual(twoGardenTracker.observe(null, twoWaitingResponse), []);
assert.deepEqual(
  twoGardenTracker.observe(twoWaitingResponse, twoReportedResponse),
  ["g1", "g2"],
  "Gardens that report together need independent rewards",
);

const wrongGardenTracker = new FirstReadingSessionTracker();
assert.deepEqual(wrongGardenTracker.observe(null, response(reported, {
  gardens: [
    garden(waitingG1, { garden_id: "g1", name: "Propagation" }),
    garden(reported, { garden_id: "g2", name: "Greenhouse", display_order: 1 }),
  ],
}), {
  pendingFirstReadingGardenId: "g1",
  pendingFirstReadingNodeId: "n1",
}), [], "a Garden A handoff must not reward Garden B");

const handoff = {
  pendingFirstReadingGardenId: "g1",
  pendingFirstReadingNodeId: "n1",
};
registerFirstReadingHandoff(handoff);
assert.equal(consumeFirstReadingHandoff({ pendingFirstReadingGardenId: "wrong", pendingFirstReadingNodeId: "n1" }), null);
assert.equal(consumeFirstReadingHandoff(handoff), null, "a checked mismatch consumes the stale handoff");
registerFirstReadingHandoff(handoff);
assert.deepEqual(consumeFirstReadingHandoff(handoff), handoff);
assert.equal(consumeFirstReadingHandoff(handoff), null);

const holds = addFirstReadingRewardHolds(new Map(), ["g1", "g2"], 100);
assert.deepEqual([...holds], [["g1", 3_900], ["g2", 3_900]]);
assert.equal(addFirstReadingRewardHolds(holds, ["g1"], 200), holds);
const scheduled = [];
const cleared = [];
const expired = [];
const cleanupRewardTimers = scheduleFirstReadingRewardExpirations(
  holds,
  (gardenId, expiresAt) => expired.push([gardenId, expiresAt]),
  {
    now: () => 100,
    set: (callback, delayMs) => {
      const handle = scheduled.length + 1;
      scheduled.push({ handle, callback, delayMs });
      return handle;
    },
    clear: (handle) => cleared.push(handle),
  },
);
assert.deepEqual(scheduled.map(({ delayMs }) => delayMs), [3_800, 3_800]);
scheduled[0].callback();
assert.deepEqual(expired, [["g1", 3_900]]);
assert.deepEqual([...expireFirstReadingRewardHold(holds, "g1", 3_900)], [["g2", 3_900]]);
cleanupRewardTimers();
assert.deepEqual(cleared, [1, 2], "unmount cleanup clears every Garden timer");

const rewardMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: createOverviewPageModel(response(reported), [structure()]).gardens[0],
  onOpen: () => undefined,
  firstReadingReceived: true,
}));
assert.match(rewardMarkup, /First reading received — your garden is live/);
assert.doesNotMatch(rewardMarkup, /Healthy|all in range/);

const criticalReason = {
  ...reason("alert", { severity: "critical", state: "ok" }),
  message: "pH needs immediate attention.",
};
const criticalAxis = {
  status: "red",
  primary_reason: criticalReason,
  alert_counts: { critical: 1, warning_or_error: 0 },
};
const openAssessment = {
  ...clearAssessment, status: "red", reason: "open_alert",
  message: criticalReason.message, open_alert_count: 1,
};
const criticalResponse = response(reported, {
  living: openAssessment,
  health: criticalAxis,
  gardens: [garden(reported, { health: criticalAxis, living: openAssessment })],
});
const criticalModel = createOverviewPageModel(criticalResponse, [structure()]);
const criticalRewardMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: criticalModel.gardens[0],
  onOpen: () => undefined,
  firstReadingReceived: true,
}));
assert.doesNotMatch(criticalRewardMarkup, /First reading received|gcard--arrival/);
assert.match(criticalRewardMarkup, /pH needs immediate attention/);
assert.match(criticalRewardMarkup, /Critical/);
assert.match(criticalRewardMarkup, /1 open alert/);
assert.doesNotMatch(criticalRewardMarkup, /Everything looks steady|Healthy/);
const criticalSettledMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: criticalModel.gardens[0],
  onOpen: () => undefined,
}));
assert.match(criticalSettledMarkup, /pH needs immediate attention/);

const partialAfterFirst = completeness({
  is_complete: false,
  expected_measurement_count: 2,
  assessable_measurement_count: 1,
  never_reported_count: 1,
  measurement_state_counts: { ok: 1, stale: 1, failed: 0, unknown: 0 },
  primary_reason: reason("measurement_never_reported", {
    message: "humidity_air has never reported.",
    measurement_id: "humidity_air",
  }),
});
const partialModel = createOverviewPageModel(
  response(partialAfterFirst, {
    gardens: [garden(partialAfterFirst, {
      living: { ...waitingAssessment, message: "humidity_air has never reported." },
    })],
  }),
  [structure()],
);
assert.equal(partialModel.gardens[0].state, "readings-unavailable");
assert.equal(partialModel.gardens[0].pill, "Not assessed");
const partialSettledMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: partialModel.gardens[0],
  onOpen: () => undefined,
}));
assert.match(partialSettledMarkup, /humidity_air has never reported/);

const appShellSource = await readFile(
  new URL("../src/app/layout/AppShell.tsx", import.meta.url),
  "utf8",
);
const gateSource = await readFile(
  new URL("../src/features/dashboard/OverviewEntryGate.tsx", import.meta.url),
  "utf8",
);
const dashboardSource = await readFile(
  new URL("../src/features/dashboard/DashboardPage.tsx", import.meta.url),
  "utf8",
);
const dashboardCss = await readFile(
  new URL("../src/features/dashboard/GardenCard.css", import.meta.url),
  "utf8",
);
const onboardingSource = await readFile(
  new URL("../src/features/onboarding/OnboardingWizard.tsx", import.meta.url),
  "utf8",
);
const setupApiSource = await readFile(
  new URL("../src/api/setupState.ts", import.meta.url),
  "utf8",
);
const gardenHealthApiSource = await readFile(
  new URL("../src/api/gardenHealth.ts", import.meta.url),
  "utf8",
);
const modelSource = await readFile(
  new URL("../src/features/dashboard/dashboardModels.ts", import.meta.url),
  "utf8",
);
const entryModelSource = await readFile(
  new URL("../src/features/dashboard/entryStateModel.ts", import.meta.url),
  "utf8",
);
const firstReadingSource = await readFile(
  new URL("../src/features/dashboard/firstReadingSession.ts", import.meta.url),
  "utf8",
);
const routesSource = await readFile(
  new URL("../src/app/routes.tsx", import.meta.url),
  "utf8",
);

assert.match(appShellSource, /isOverviewEntryRoute\(location\.pathname\)/);
assert.match(appShellSource, /OverviewEntryGate/);
assert.match(appShellSource, /useConnectionStatus\(\) === "connected"/);
assert.doesNotMatch(appShellSource, /Hub Online/);
assert.equal(
  appShellSource.match(/useTheme\(\)/g)?.length,
  1,
  "First Run and the shell must share one theme boundary",
);
for (const deepLink of ["nodes/:nodeId", "settings", "onboarding/:nodeId"]) {
  assert.match(routesSource, new RegExp(deepLink.replace("/", "\\/")));
}
assert.match(routesSource, /path: "\/onboarding"/);
assert.match(entryModelSource, /show_first_run/);
assert.match(gateSource, /deriveOverviewEntryState/);
assert.doesNotMatch(gateSource, /completeFirstRun|mutateAsync|POST/i);
assert.match(gateSource, /navigate\("\/onboarding"\)/);
assert.match(gateSource, /window\.location\.assign\("\/explore"\)/);
assert.ok(
  gateSource.indexOf("setupState.isLoading")
    < gateSource.lastIndexOf("deriveOverviewEntryState"),
  "the quiet loading gate must run before First Run can render",
);
assert.ok(
  gateSource.indexOf("setupState.error")
    < gateSource.lastIndexOf("deriveOverviewEntryState"),
  "setup API errors must render an error state, not First Run",
);
assert.doesNotMatch(setupApiSource, /localStorage|sessionStorage/);
assert.match(gardenHealthApiSource, /unknown_node_coverage_count: number/);
assert.equal(
  modelSource.match(/unknown_node_coverage_count/g)?.length,
  1,
  "Waiting must consume the canonical count without reconstructing it",
);
assert.match(firstReadingSource, /FIRST_READING_REWARD_MS = 3_800/);
assert.match(dashboardSource, /scheduleFirstReadingRewardExpirations/);
assert.match(dashboardSource, /rewardHolds\.has\(garden\.gardenId\)/);
assert.match(dashboardSource, /firstReadingTracker\.current!\.observe/);
assert.match(dashboardSource, /useGardens/);
assert.match(dashboardSource, /deriveOverviewEntryState/);
assert.match(dashboardSource, /Your first garden starts with a node/);
assert.match(dashboardSource, /Add your first node/);
assert.match(dashboardSource, /navigate\("\/onboarding"\)/);
assert.doesNotMatch(dashboardSource, /useAlertEvents|useLatestReadings|config_sync_status/);
// P6.6 hands off to the assigned Garden. The existing Overview tracker
// remains independent and never determines whether setup may finish.
const outcome = await readFile(new URL("../src/features/onboarding/steps/ApplyStep.tsx", import.meta.url), "utf8");
assert.match(onboardingSource, /<SetupOutcome/);
assert.match(outcome, /armFirstData\(node, first\)/);
assert.match(outcome, /navigate\(`\/gardens\/\$\{encodeURIComponent\(node.garden_id\)\}/);
assert.match(outcome, /camera \? "" : "\?tab=readings"/);
assert.doesNotMatch(outcome, /node\.garden_id \?\? wizardData\.gardenId|if \(!first\) return/);
assert.doesNotMatch(onboardingSource, /Finishing setup|finishRequested/);
assert.match(dashboardCss, /prefers-reduced-motion: reduce/);
assert.match(dashboardCss, /\.gcard__waiting-dot/);
assert.match(dashboardCss, /animation: none/);
for (const state of [
  "first_run",
  "nothing_yet",
  "dormant_gardens",
  "waiting_for_first_reading",
  "populated",
]) {
  assert.match(entryModelSource, new RegExp(state));
}

// ---------------------------------------------------------------------------
// Legacy /alerts surface stays removed
//
// Attention is spatial (Overview → Garden → Node) and Alert history is
// temporal (Journal). Neither the router, the sidebar, nor any product link
// may reintroduce a global Alerts list page.
// ---------------------------------------------------------------------------

assert.doesNotMatch(routesSource, /path: "alerts"/, "no /alerts route is registered");
assert.doesNotMatch(routesSource, /AlertsPage/, "the legacy Alerts page is not imported");

// P6.4 replaces sidebar and top bar with the reviewed four direct destinations.
const dock = appShellSource.slice(appShellSource.indexOf("<Shell brandHref="), appShellSource.indexOf("utility={"));
assert.doesNotMatch(dock, /alerts/i);
for (const href of ["/", "/journal", "/nodes", "/settings"]) {
  assert.ok(dock.includes(`href: "${href}"`), `${href} remains in navigation`);
}
assert.equal(dock.match(/href:/g).length, 4);
assert.ok(routesSource.includes("gardens/:gardenId/systems/:systemId"));
assert.match(appShellSource, /UtilityCapsule/);
assert.match(appShellSource, /onTheme=\{toggleTheme\}/);
assert.match(appShellSource, /AttentionPanel/);
assert.match(appShellSource, /useAttention\(open\)/);
const bell = await readFile(new URL("../src/features/alerts/useAttention.ts", import.meta.url), "utf8");
assert.match(bell, /gardenAttention\(health.data, current\)/);
assert.doesNotMatch(appShellSource, /app-topbar-bell|⚑|🔔|useAlertEvents/);
const { gardenAttention, coversGardens, homeOrder, welcomeGarden } = await importModule("../src/features/dashboard/homePresentation.ts");
const { showcaseOrder } = await importModule("../src/design-system/product/presentation.ts");
const gardens64 = ["green", "red", "amber", "red"].map((status, index) => ({
  garden_id: "g_" + index, name: "Garden " + index, systems: [], unassigned_nodes: [],
  living: { status, node_id: null, measurement_id: null, open_alert_count: 0, reason: "reading", message: "Reason " + index, data_gap: null },
}));
const health64 = { gardens: gardens64, living: gardens64[1].living, generated_at: "2026-12-22T08:00:00Z" };
assert.ok(coversGardens(health64, gardens64));
assert.ok(!coversGardens(health64, gardens64.slice(1)));
assert.ok(!coversGardens({ ...health64, gardens: [] }, gardens64));
assert.equal(gardenAttention(undefined, false).summary.state, "unknown");
const historical64 = gardens64.map(g => welcomeGarden({gardenId: g.garden_id, state: "readings-unavailable", historical: true}, false));
assert.deepEqual(homeOrder(historical64, health64).map(x => x.garden.id), ["g_1", "g_3", "g_2", "g_0"]);
assert.ok(historical64.every(g => g.assessment.state === "not_assessed"));
const urgent = gardenAttention(health64, true);
assert.equal(urgent.summary.state, "critical");
assert.deepEqual(urgent.items.map(i => i.gardenId), ["g_1", "g_3", "g_2"]);
assert.equal(urgent.items[0].evidenceHref, "/gardens/g_1");
gardens64[1].living.node_id = "n_1";
gardens64[1].living.measurement_id = "ph";
assert.equal(gardenAttention(health64, true).items[0].evidenceHref, "/gardens/g_1");
gardens64[1].unassigned_nodes.push({ node_id: "n_1" });
assert.equal(gardenAttention(health64, true).items[0].evidenceHref, "/nodes/n_1/readings?focus=ph");
assert.equal(gardenAttention(health64, false).summary.state, "unknown");
assert.ok(gardenAttention(health64, false).items.every(i => i.status === "last_known"));
const ordered64 = showcaseOrder(["steady", "warning", "dormant", "critical", "waiting"].map(state =>
  welcomeGarden({ state, gardenId: state, name: state, healthReason: "test", pill: "Label" }, false)));
assert.deepEqual(ordered64.map(g => g.id), ["critical", "warning", "steady", "dormant", "waiting"]);
assert.equal(ordered64[3].tone, "waiting");
assert.equal(welcomeGarden({state: "critical", gardenId: "g1", pill: "Critical"}, true).pills.length, 1);
assert.equal(welcomeGarden({state: "steady", gardenId: "g1", pill: "All good"}, true).pills.length, 2);

const sourceFiles = [];
const collectSources = async (directory) => {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const child = new URL(`${entry.name}${entry.isDirectory() ? "/" : ""}`, directory);
    if (entry.isDirectory()) await collectSources(child);
    else if (/\.(ts|tsx|css)$/.test(entry.name)) sourceFiles.push(child);
  }
};
await collectSources(new URL("../src/", import.meta.url));
assert.ok(sourceFiles.length > 50, "the product source scan found the frontend tree");

for (const file of sourceFiles) {
  const contents = await readFile(file, "utf8");
  // `/api/alerts/**` is a live backend namespace and is deliberately exempt.
  const productLinks = contents.match(
    /(?:to=\{?"|href="|navigate\(")\/alerts(?![\w-])/g,
  );
  assert.equal(
    productLinks,
    null,
    `${fileURLToPath(file)} still links to the removed /alerts route`,
  );
}

console.log("Overview entry-state contract checks passed");

const entry = await readFile(root + "/src/app/App.tsx", "utf8");
assert.match(entry, /exploring\s*\? lazy\(\(\) => import\("\.\.\/features\/explore\/Explore"\)\)\s*: lazy\(\(\) => import\("\.\/Installation"\)/);
assert.doesNotMatch(entry, /from ["'].*(?:providers|routes|api)\//);
const explore = await readFile(root + "/src/features/explore/Explore.tsx", "utf8");
assert.match(explore, /window\.confirm\([^)]+\)\) window\.location\.assign\("\/onboarding"\)/);
assert.match(explore, /window\.location\.assign\("\/"\).*Leave the demo/);
assert.doesNotMatch(explore, /completeFirstRun|registerFirstReadingHandoff|sessionStorage/);
