import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const importModule = async (relativePath) => {
  const modulePath = fileURLToPath(new URL(relativePath, import.meta.url));
  return (await runnerImport(modulePath, { root })).module;
};

const { createOverviewPageModel } = await importModule(
  "../src/features/dashboard/dashboardModels.ts",
);
const { isGardenCardActivationKey } = await importModule(
  "../src/features/dashboard/gardenCardInteraction.ts",
);
const { GardenCard } = await importModule(
  "../src/features/dashboard/GardenCard.tsx",
);
const { gardenHealthQueryOptions } = await importModule(
  "../src/hooks/useGardenHealth.ts",
);

const { presentLiving } = await importModule("../src/lib/livingAssessment.ts");
const { livingCurrent } = await importModule("../src/hooks/useLivingCurrent.ts");
const { canonicalAxes } = await importModule("../src/features/gardens/gardenDetailModel.ts");

function living(status, reason, message, fields = {}) {
  return {
    status, reason, message, data_gap: null, open_alert_count: 0,
    node_id: "n1", measurement_id: "ph_1", ...fields,
  };
}
const green = living("green", "within_limits", "Assessed readings are within limits.");
const quiet = living("neutral", "no_limits", "No limits configured.");
const warning = living("amber", "open_alert", "Check the pH.", { open_alert_count: 1 });
const critical = living("red", "open_alert", "Critical pH alert.", { open_alert_count: 1 });
const lost = { ...critical, data_gap: "The node is offline." };
const offline = living("amber", "offline", "No contact with Greenhouse.");
const waiting = living("neutral", "waiting", "Waiting for the first reading.");
const empty = living("neutral", "empty", "No measurements.");

const LAST_CONTACT_AT = new Date(Date.now() - (2 * 60 * 60 + 5) * 1_000)
  .toISOString();
const NO_CONTACT_AT = new Date(Date.now() - (3 * 60 * 60 + 5) * 1_000)
  .toISOString();

const nullableReason = {
  type: "alert",
  message: "pH is outside its target range.",
  garden_id: "g1",
  garden_name: "Greenhouse",
  system_id: "s1",
  system_name: "Nutrients",
  node_id: "n1",
  node_name: "Reservoir Node",
  measurement_id: "ph_1",
  state: "ok",
  connectivity_status: null,
  severity: "warning",
};

function health(status = "green", primaryReason = null, alertCounts = null) {
  return {
    status,
    primary_reason: primaryReason,
    alert_counts: alertCounts ?? {
      critical: status === "red" ? 1 : 0,
      warning_or_error: status === "yellow" ? 1 : 0,
    },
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

function garden(overrides = {}) {
  return {
    garden_id: "g1",
    name: "Greenhouse",
    display_order: 0,
    created_at: "2026-01-01T00:00:00Z",
    last_contact_at: LAST_CONTACT_AT,
    status: "green",
    health: health(),
    living: green,
    completeness: completeness(),
    systems: [],
    unassigned_nodes: [],
    ...overrides,
  };
}

function response(overrides = {}) {
  return {
    generated_at: "2026-08-01T12:00:00Z",
    status: "green",
    health: health(),
    living: green,
    completeness: completeness(),
    gardens: [garden()],
    ...overrides,
  };
}

function modelFor(assessment, completenessAxis = completeness(), current = true) {
  return createOverviewPageModel(response({
    living: assessment,
    completeness: completenessAxis,
    gardens: [garden({ living: assessment, completeness: completenessAxis })],
  }), undefined, current);
}

// 1–9. Legacy status, health, gaps and episode counts cannot override O01.
// Identical input must give the same verdict from Overview to a System.
for (const [assessment, label, state] of [
  [green, "All good", "steady"],
  [quiet, "Not assessed", "readings-unavailable"],
  [empty, "Not assessed", "readings-unavailable"],
  [waiting, "Not assessed", "readings-unavailable"],
  [living("neutral", "unknown", "Unknown coverage."), "Not assessed", "readings-unavailable"],
  [living("neutral", "uninterpreted", "Calibration required."), "Not assessed", "readings-unavailable"],
  [living("amber", "overdue", "ph_1 is overdue."), "Needs attention", "warning"],
  [living("amber", "failed", "ph_1 failed."), "Needs attention", "warning"],
  [living("amber", "stale", "Late contact."), "Needs attention", "warning"],
  [offline, "Needs attention", "warning"],
  [warning, "Needs attention", "warning"],
  [{ ...warning, open_alert_count: 2 }, "Needs attention", "warning"],
  [critical, "Critical", "critical"],
  [living("red", "threshold", "Over the critical limit."), "Critical", "critical"],
  [{ ...critical, open_alert_count: 6 }, "Critical", "critical"],
  [lost, "Critical", "critical"],
]) {
  const model = modelFor(assessment);
  const card = model.gardens[0];
  assert.equal(model.steward.pill, label);
  assert.equal(model.steward.state, state);
  assert.ok(model.steward.supportingCopy.includes(assessment.message));
  assert.equal(card.pill, label);
  assert.equal(card.state, state);
  assert.equal(card.healthReason, assessment.message);
  assert.equal(card.completenessReason, assessment.data_gap);
  assert.equal(canonicalAxes(assessment, completeness(), 1).verdict, label);
  assert.equal(presentLiving(assessment).label, label);
  assert.equal(card.alerts, assessment.open_alert_count
    ? assessment.open_alert_count + (assessment.open_alert_count === 1 ? " open alert" : " open alerts")
    : null);
}
const calm = modelFor(green);
assert.doesNotMatch(JSON.stringify(calm), /plants|healthy/i);
const lostCard = modelFor(lost).gardens[0];
assert.equal(lostCard.completenessReason, "The node is offline.");
assert.equal(lostCard.healthReason, "Critical pH alert.");
for (const systems of ["Climate", "Climate and 2 other systems"]) {
  const message = systems + " stopped reporting.";
  const partial = modelFor(living("amber", "offline", message), completeness({
    is_complete: false,
    primary_reason: { ...nullableReason, type: "system_no_contact", message },
  }));
  assert.equal(partial.steward.supportingCopy, message);
  assert.equal(partial.gardens[0].healthReason, message);
  assert.doesNotMatch(JSON.stringify(partial), /rest looks|steady/);
}

// A WS handshake alone cannot make cached data current. No measurement
// timestamp participates in this check.
const cached = { isSuccess: true, isPaused: false, failureCount: 0, dataUpdatedAt: 90 };
const confirmed = { ...cached, dataUpdatedAt: 110 };
for (const status of ["connecting", "disconnected", "reconnecting"]) {
  assert.equal(livingCurrent(status, 0, [cached]), false);
}
assert.equal(livingCurrent("connected", 0, [cached]), true);
assert.equal(livingCurrent("connected", 100, [cached]), false);
assert.equal(livingCurrent("connected", 100, [confirmed, cached]), false);
assert.equal(livingCurrent("connected", 100, [confirmed]), true);
for (const failed of [{ isSuccess: false }, { isPaused: true }, { failureCount: 1 }]) {
  assert.equal(livingCurrent("connected", 100, [{ ...confirmed, ...failed }]), false);
}
for (const assessment of [
  undefined, { ...green, message: undefined }, { ...green, status: "future" },
  { ...green, data_gap: {} }, { ...green, open_alert_count: -1 }, { ...green, node_id: undefined },
]) {
  assert.equal(modelFor(assessment).steward.pill, "Not assessed");
  assert.equal(modelFor(assessment).gardens[0].pill, "Not assessed");
}
for (const assessment of [green, quiet, lost, warning]) {
  const historical = modelFor(assessment, completeness(), false);
  assert.equal(historical.steward.state, "readings-unavailable");
  assert.match(historical.steward.pill, /^Last known · /);
  assert.equal(historical.gardens[0].state, "readings-unavailable");
  assert.equal(historical.gardens[0].historical, true);
  const markup = renderToStaticMarkup(React.createElement(GardenCard, {
    garden: historical.gardens[0], firstReadingReceived: true, onOpen: () => {},
  }));
  assert.doesNotMatch(markup, /gcard--steady|is live/);
  assert.match(markup, /Last known/);
  if (assessment === lost) {
    assert.match(markup, /Last known · Critical/);
    assert.match(markup, /Last known · 1 open alert/);
    assert.match(markup, /Critical pH alert/);
    assert.match(markup, /node is offline/);
  }
}
const { deriveOverviewEntryState } = await importModule("../src/features/dashboard/entryStateModel.ts");
const cachedOnly = deriveOverviewEntryState({
  gardenHealth: response({ living: lost, gardens: [garden({ living: lost })] }), current: false,
});
assert.equal(cachedOnly.pageModel.gardens[0].pill, "Last known · Critical");
assert.equal(cachedOnly.pageModel.gardens[0].completenessReason, "The node is offline.");

const noContactCompleteness = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  assessable_measurement_count: 0,
  measurement_state_counts: { ok: 0, stale: 1, failed: 0, unknown: 0 },
  connectivity_counts: { online: 0, stale: 0, offline: 1, unknown: 0 },
  primary_reason: { ...nullableReason, type: "garden_no_contact" },
});

// Home copy is more specific than the neutral assessment. A normal
// invalidation on another garden and a lost connection are distinct.
const { welcomeGarden } = await importModule("../src/features/dashboard/homePresentation.ts");
const { WELCOME_HEADLINE } = await importModule("../src/design-system/product/presentation.ts");
const welcome = (fact, axis = completeness(), current = true, reconnecting = false) =>
  welcomeGarden(modelFor(fact, axis, current).gardens[0], false, reconnecting);
const monitoring = welcome(quiet);
assert.equal(WELCOME_HEADLINE[monitoring.tone], "Monitoring your garden.");
assert.equal(monitoring.explanation, "Readings are coming in. No limits configured yet.");
assert.equal(monitoring.assessment.state, "not_assessed");
assert.deepEqual(monitoring.pills, [{ label: "Not assessed", state: "not_assessed" }]);
for (const fact of [green, quiet, warning, critical]) {
  const pending = welcome(fact, completeness(), false);
  assert.equal(pending.tone, "unavailable");
  assert.equal(pending.assessment.state, "not_assessed");
  assert.match(pending.pills[0].label, /^Last known/);
  assert.equal(WELCOME_HEADLINE[welcome(fact, completeness(), false, true).tone], "Out of touch.");
}
const uncertain = living("neutral", "unknown", "Reading status unknown.");
for (const fact of [
  undefined, uncertain, empty, { ...quiet, message: "" }, { ...quiet, measurement_id: null },
  { ...quiet, node_id: null }, { ...quiet, data_gap: "Missing data." }, { ...quiet, open_alert_count: 1 },
]) assert.equal(welcome(fact).tone, "unavailable");
assert.equal(welcome(quiet, completeness({ measurement_state_counts: { ok: 0 } })).tone, "unavailable");
assert.equal(welcome(quiet, completeness({ connectivity_counts: { online: 0, stale: 1 } })).tone, "unavailable");
assert.equal(WELCOME_HEADLINE[welcome(uncertain, noContactCompleteness).tone], "Out of touch.");
assert.equal(welcome(uncertain, noContactCompleteness, false).tone, "unavailable");
assert.equal(welcome(green).tone, "calm");
assert.equal(welcome(offline, noContactCompleteness).tone, "attention");
assert.equal(welcome(warning).tone, "attention");
assert.equal(welcome(lost, noContactCompleteness).tone, "critical");
assert.equal(welcome(waiting, completeness({
  has_assessable_measurements: false, assessable_measurement_count: 0, never_reported_count: 1,
  primary_reason: { ...nullableReason, type: "measurement_never_reported" },
})).tone, "waiting");

// 10–12. Legacy status is ignored; ordering never follows urgency.
const criticalHealth = health("red", nullableReason);
const legacyRed = createOverviewPageModel(response({
  status: "red", health: criticalHealth, gardens: [garden({ status: "red", health: criticalHealth })],
}));
assert.equal(legacyRed.steward.state, "steady");
assert.equal(legacyRed.gardens[0].state, "steady");

const orderedResponse = response({
  gardens: [
    garden({ garden_id: "late", name: "Critical", display_order: 2, health: criticalHealth, living: critical }),
    garden({ garden_id: "older", name: "Older", display_order: 1, created_at: "2025-01-01T00:00:00Z" }),
    garden({ garden_id: "newer", name: "Newer", display_order: 1, created_at: "2026-01-01T00:00:00Z" }),
  ],
});
assert.deepEqual(
  createOverviewPageModel(orderedResponse).gardens.map(({ gardenId }) => gardenId),
  ["older", "newer", "late"],
);
orderedResponse.gardens[0].living = green;
orderedResponse.gardens[1].living = critical;
assert.deepEqual(
  createOverviewPageModel(orderedResponse).gardens.map(({ gardenId }) => gardenId),
  ["older", "newer", "late"],
);

// 13–16. Card content and interaction remain constrained and accessible.
const cardMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: calm.gardens[0],
  onOpen: () => undefined,
}));
assert.match(cardMarkup, /role="link"/);
assert.match(cardMarkup, /tabindex="0"/);
assert.match(cardMarkup, /aria-label="Open Greenhouse garden details"/);
assert.doesNotMatch(cardMarkup, /node count|nodes online|View node/i);
assert.match(cardMarkup, /Updated 2h ago/);
assert.equal(isGardenCardActivationKey("Enter"), true);
assert.equal(isGardenCardActivationKey(" "), true);
assert.equal(isGardenCardActivationKey("Escape"), false);

const timedNoContact = createOverviewPageModel(response({
  health: health(null),
  completeness: noContactCompleteness,
  gardens: [garden({
    last_contact_at: NO_CONTACT_AT,
    health: health(null),
    living: offline,
    completeness: noContactCompleteness,
  })],
}));
const noContactMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: timedNoContact.gardens[0],
  onOpen: () => undefined,
}));
assert.match(noContactMarkup, /No contact with Greenhouse/);
assert.match(noContactMarkup, /Needs attention/);
assert.match(noContactMarkup, /Last seen 3h ago/);

const unknownContact = createOverviewPageModel(response({
  health: health(null),
  completeness: noContactCompleteness,
  gardens: [garden({
    last_contact_at: null,
    health: health(null),
    living: offline,
    completeness: noContactCompleteness,
  })],
}));
const unknownContactMarkup = renderToStaticMarkup(React.createElement(GardenCard, {
  garden: unknownContact.gardens[0],
  onOpen: () => undefined,
}));
assert.match(unknownContactMarkup, /Last contact time unavailable/);
assert.doesNotMatch(unknownContactMarkup, /for —|seen —|Updated —/);

// 17. Real response facts drive every empty-state stair.
const noGardens = createOverviewPageModel(response({
  completeness: completeness({
    is_complete: false,
    has_assessable_measurements: false,
    expected_measurement_count: 0,
    assessable_measurement_count: 0,
    measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
    connectivity_counts: { online: 0, stale: 0, offline: 0, unknown: 0 },
  }),
  gardens: [],
}));
assert.equal(noGardens.stage, "nothing_yet");

const dormantCompleteness = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  expected_measurement_count: 0,
  assessable_measurement_count: 0,
  measurement_state_counts: { ok: 0, stale: 0, failed: 0, unknown: 0 },
  connectivity_counts: { online: 0, stale: 0, offline: 0, unknown: 0 },
});
assert.equal(modelFor(empty, dormantCompleteness).stage, "dormant_gardens");

const waitingCompleteness = completeness({
  is_complete: false,
  has_assessable_measurements: false,
  expected_measurement_count: 1,
  assessable_measurement_count: 0,
  never_reported_count: 1,
  measurement_state_counts: { ok: 0, stale: 1, failed: 0, unknown: 0 },
  primary_reason: { ...nullableReason, type: "measurement_never_reported",
    message: "ph_1 has never reported",
    state: "stale",
  },
});
const waitingResponse = response({
  living: waiting,
  health: health(null),
  completeness: waitingCompleteness,
  gardens: [garden({ living: waiting, health: health(null), completeness: waitingCompleteness })],
});
assert.equal(
  createOverviewPageModel(waitingResponse).stage,
  "waiting_for_first_reading",
);
assert.equal(calm.stage, "populated");
const overdue = modelFor(living("amber", "overdue", "First reading overdue."), waitingCompleteness);
assert.equal(overdue.stage, "populated");
assert.equal(overdue.gardens[0].pill, "Needs attention");
assert.equal(modelFor(lost, waitingCompleteness).steward.pill, "Critical");
assert.equal(modelFor(waiting, waitingCompleteness, false).stage, "populated");

// 18–20. Loading/error gates, no forbidden summaries, focus, and polling.
const dashboardSource = await readFile(
  new URL("../src/features/dashboard/DashboardPage.tsx", import.meta.url),
  "utf8",
);
const modelSource = await readFile(
  new URL("../src/features/dashboard/dashboardModels.ts", import.meta.url),
  "utf8",
);
const cardSource = await readFile(
  new URL("../src/features/dashboard/GardenCard.tsx", import.meta.url),
  "utf8",
);
const cardCss = await readFile(
  new URL("../src/features/dashboard/GardenCard.css", import.meta.url),
  "utf8",
);
assert.match(dashboardSource, /LoadingState/);
assert.match(dashboardSource, /ErrorState/);
assert.doesNotMatch(dashboardSource, /useAlertEvents|useLatestReadings|config_sync_status/);
assert.match(
  dashboardSource,
  /gardenHealth: gardenHealth\.data,[\s\S]*gardens: gardens\.data\?\.items/,
  "Gardens may supply structural entry-state facts, never a health rollup",
);
assert.doesNotMatch(dashboardSource, /ChipRow|open alert|node count|Customize/);
assert.doesNotMatch(modelSource, /HEALTH_RANK|alertHealth|config_sync_status|\.health\./);
assert.match(dashboardSource, /useLivingCurrent\(gardenHealth, gardens\)/);
assert.doesNotMatch(modelSource, /response\.generated_at|open_alert_counts/);
assert.match(cardSource, /onClick: onOpen/);
assert.match(cardSource, /role: "link"/);
assert.match(cardSource, /tabIndex: 0/);
assert.match(cardSource, /"aria-label": `Open \$\{garden\.name\} garden details`/);
assert.doesNotMatch(cardSource, /node count|nodes online|View node|onOpenNode/i);
assert.match(cardCss, /\.gcard:focus-visible/);
assert.equal(gardenHealthQueryOptions.refetchInterval, 30_000);

console.log("Overview frozen-contract checks passed");
