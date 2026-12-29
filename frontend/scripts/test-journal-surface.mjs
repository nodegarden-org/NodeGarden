/**
 * Journal Alpha surface contract.
 *
 * Guards the frozen shape of the Journal: Calendar + Day Panel as the whole
 * temporal presentation, expectations as the only future-authored record,
 * first run distinguished from a quiet month, and honest navigation. Checks
 * behaviour and structure, never pixel values.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";

// The device clock is in a different day. All episode labels belong to the Hub.
process.env.TZ = "Pacific/Auckland";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root, plugins: [{
    name: "without-styles", enforce: "pre",
    resolveId(id) { if (id.endsWith(".css")) return "\0no-style"; },
    load(id) { if (id === "\0no-style") return "export default {}"; },
  }] },
)).module;
const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");

const utils = await importModule("../src/features/journal/journalUtils.ts");
const options = await importModule("../src/features/journal/journalOptions.ts");
const journalApi = await importModule("../src/api/journal.ts");
const { journalKeys } = await importModule("../src/hooks/useJournal.ts");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");

const featureSources = {
  live: await source("../src/features/journal/JournalLiveWorkspace.tsx"),
  calendar: await source("../src/features/journal/JournalCalendar.tsx"),
  panel: await source("../src/features/journal/JournalDayPanel.tsx"),
  composer: await source("../src/features/journal/JournalComposer.tsx"),
  filters: await source("../src/features/journal/JournalFilters.tsx"),
  page: await source("../src/features/journal/JournalPage.tsx"),
  css: await source("../src/features/journal/Journal.css"),
};
const routesSource = await source("../src/app/routes.tsx");
const journalFeature = Object.values(featureSources).join("\n");

// Both save paths and Add use the token-tested production primary control.
const controls = await source("../src/design-system/primitives/primitives.css");
assert.match(controls, /\.ngds-button--primary\s*\{[^}]*var\(--action-bg\)[^}]*var\(--action-text\)/);
for (const view of [featureSources.live, featureSources.composer]) assert.match(view, /<Button\b[^>]*variant="primary"/);
assert.doesNotMatch(featureSources.css, /ngds-button--primary/);

const context = {
  garden: { entity_type: "garden", entity_id: "g1", snapshot_name: "Greenhouse", current_name: "Greenhouse", availability: "available" },
  system: { entity_type: "system", entity_id: "s1", snapshot_name: "Nutrient loop", current_name: "Nutrient loop", availability: "available" },
  node: { entity_type: "node", entity_id: "n1", snapshot_name: "Reservoir", current_name: "Reservoir", availability: "available" },
  related: [],
};
const entry = (overrides = {}) => ({
  item_id: "je_1",
  item_type: "entry",
  category: "activity",
  subtype: "note",
  title: "Changed nutrients",
  body_preview: null,
  revision: 1,
  time: {
    effective_date: "2026-08-10",
    effective_at: null,
    precision: "date",
    recorded_at: "2026-08-10T18:00:00Z",
    timezone: "Europe/Berlin",
  },
  context,
  grow: null,
  media: [],
  allowed_actions: ["open", "edit", "delete"],
  ...overrides,
});

// --- Presentation: expectation is its own record, not a task -------------

const expectation = entry({
  item_id: "je_2",
  subtype: "expectation",
  title: "Expected germination",
  time: { ...entry().time, effective_date: "2026-08-20" },
});
assert.equal(utils.isExpectation(expectation), true);
assert.equal(utils.isExpectation(entry()), false);
assert.equal(utils.itemPresentation(expectation).label, "Expectation");
assert.equal(utils.itemPresentation(entry()).label, "Manual entry");
assert.notEqual(
  utils.itemPresentation(expectation).tone,
  utils.itemPresentation(entry()).tone,
  "an expectation must be distinguishable from something that happened",
);
assert.notEqual(
  utils.itemPresentation(expectation).icon,
  utils.itemPresentation(entry()).icon,
);

// --- Future model: only expectations may sit ahead of the hub's today ----

assert.equal(journalApi.EXPECTATION_SUBTYPE, "expectation");
assert.equal(utils.subtypeAllowsFuture("expectation"), true);
for (const subtype of [
  "note", "observation", "care", "planting", "nutrient_change",
  "repotting", "other",
]) {
  assert.equal(utils.subtypeAllowsFuture(subtype), false, subtype);
}
assert.equal(utils.isFutureDate("2026-08-21", "2026-08-20"), true);
assert.equal(utils.isFutureDate("2026-08-20", "2026-08-20"), false);
assert.equal(utils.isFutureDate("2026-08-19", "2026-08-20"), false);

// Expectation is a manual subtype in the filters, never its own event type
// or a separate tab.
assert.ok(
  options.LIVE_SUBTYPES.some(([value]) => value === "expectation"),
  "expectation must be authorable",
);
assert.ok(
  options.TYPE_FILTER_OPTIONS.some(([value]) => value === "expectation"),
  "expectation must be filterable as a manual subtype",
);
assert.deepEqual(
  options.EVENT_FILTER_OPTIONS.map(([value]) => value),
  ["all", "manual", "alerts"],
  "event type stays All / Manual / Alerts",
);
assert.ok(
  options.RECORDED_SUBTYPES.every(([value]) => value !== "expectation"),
);

// --- Canonical same-day ordering, shared with the backend read model -----

const timed = entry({
  item_id: "je_timed",
  time: {
    ...entry().time,
    effective_at: "2026-08-10T08:00:00+02:00",
    precision: "datetime",
  },
});
assert.deepEqual(
  [entry(), timed].sort(utils.sortItems).map((item) => item.item_id),
  ["je_timed", "je_1"],
  "a day runs on the clock; undated records follow",
);

// Exercise the live calendar, not a parallel date implementation.
const { JournalCalendar } = await importModule("../src/features/journal/JournalCalendar.tsx");
const { JournalFilters } = await importModule("../src/features/journal/JournalFilters.tsx");
const { hubDay, moveMonth, readWindow, matches, initial, emptyMessage } =
  await importModule("../src/features/journal/journalWindow.ts");
const zone = "Europe/Berlin";
const today = "2026-08-10";
const group = utils.groupItemsByDate([entry(), timed, expectation]);
const calendar = renderToStaticMarkup(createElement(JournalCalendar, {
  selected: "2026-08-20", select() {}, today, grouped: group, zone, loading: true,
}));
assert.equal((calendar.match(/aria-pressed="/g) ?? []).length, 42);
assert.equal((calendar.match(/tabindex="0"/gi) ?? []).length, 1);
assert.match(calendar, /August 2026/);
assert.match(calendar, /aria-current="date"/);
assert.match(calendar, /20 August 2026, Expectation" aria-pressed="true"/);
assert.match(calendar, /aria-busy="true"/);
assert.match(calendar, /Today/);
assert.match(calendar, /Previous month/);
assert.match(calendar, /Next month/);
assert.match(featureSources.css, /\.jn-grid button\):focus-visible/);
assert.equal(moveMonth("2024-01-31", 1), "2024-02-29");
assert.equal(moveMonth("2025-03-31", -1), "2025-02-28");
assert.equal(moveMonth("2025-12-18", 1), "2026-01-18");
const midnight = entry({time:{...timed.time, effective_at:"2024-03-01T00:12+01:00", effective_date:"2024-03-01"}});
assert.equal(hubDay(midnight, "UTC"), "2024-02-29");
assert.equal(hubDay(midnight, zone), "2024-03-01");
assert.equal(hubDay(entry(), "America/New_York"), today);
assert.ok(utils.sortItems(
  entry({time:{...timed.time, effective_at:"2026-10-25T02:59+02:00"}}),
  entry({time:{...timed.time, effective_at:"2026-10-25T02:01+01:00"}})) < 0);
const state = {timezone:zone,today,has_any_items:false,has_history:false,sources:{manual:"available",alerts:"available"}};
const history = {...state, has_history:true};
assert.match(emptyMessage(state, today, initial, [], []), /story starts/);
for (const unknown of [true,null,undefined]) {
  assert.doesNotMatch(emptyMessage({...state,has_history:unknown},today,initial,[],[]), /story starts/);
}
assert.match(emptyMessage(history,today,initial,[],[]), /Nothing recorded/);
assert.match(emptyMessage(state,today,initial,[],undefined), /manual/);
assert.match(emptyMessage(state,today,initial,undefined,undefined), /unavailable/);
const selected = {...initial,node:{...context.node,registration_id:"old"}};
assert.equal(matches(entry(),selected),false);
assert.equal(matches(entry({context:{...context,node:selected.node}}),selected),true);
assert.match(emptyMessage(state,today,selected,[],[]),/Nothing matches/);
const markup = renderToStaticMarkup(createElement(MemoryRouter,null,createElement(JournalFilters, {
  filters:selected,change(){},topology:{},options:{nodes:[]},
})));
assert.match(markup,/Clear filters/);
assert.ok(markup.includes(context.node.snapshot_name));
const {dateFrom,dateTo} = utils.calendarRange("2026-08");
const data = {...state,range:{date_from:dateFrom,date_to:dateTo},items:[entry()]};
assert.deepEqual(readWindow(data,"2026-08",zone,"manual"),[entry()]);
assert.equal(readWindow(data,"2026-09",zone,"manual"),undefined);
assert.equal(readWindow(data,"2026-08","UTC","manual"),undefined);
assert.deepEqual(readWindow(data,"2026-08",zone,"alerts"),[]);
assert.equal(readWindow({...data,sources:{alerts:"unavailable"}},"2026-08",zone,"alerts"),undefined);
assert.ok(routesSource.includes("gardens/:gardenId/systems/:systemId"));
assert.doesNotMatch(routesSource, /path: "systems/);
assert.doesNotMatch(journalFeature, /window\.confirm/);
assert.match(featureSources.composer, /<ConfirmDialog destructive/);
const requests = [];
globalThis.fetch = async (url,{method}) => {
  requests.push([method,url.pathname+url.search]);
  return new Response(null,{status:204});
};
await journalApi.getJournalClock();
await journalApi.getJournalRequest("req_1");
await journalApi.deleteJournalEntry("je_1", 7);
assert.deepEqual(requests,[
  ["GET","/api/journal/state?include_clock=true"],
  ["GET","/api/journal/requests/req_1"],
  ["DELETE","/api/journal/entries/je_1?expected_revision=7"],
]);

// --- Realtime: renamed or removed context restates Journal read models ---

for (const name of [
  "garden_updated", "garden_removed", "system_updated", "system_removed",
  "node_updated", "node_removed",
]) {
  const keys = WS_EVENT_MAP[name]({
    node_id: "n1",
    garden_id: "g1",
    system_id: "s1",
    updated_fields: ["name"],
  }).queryKeys;
  const has = (key) =>
    keys.some((entry) => JSON.stringify(entry) === JSON.stringify(key));
  assert.ok(has(journalKeys.details()), name);
  assert.ok(has(journalKeys.lists()), `${name} must restate Journal items`);
  assert.ok(
    has(journalKeys.filterOptions()),
    `${name} must restate Journal filter labels`,
  );
}
for (const name of ["alert_triggered", "alert_resolved", "node_removed"]) {
  const keys = WS_EVENT_MAP[name]({ node_id: "n1" }).queryKeys;
  assert.ok(
    keys.some((key) => JSON.stringify(key) === JSON.stringify(journalKeys.state())),
    `${name} can change whether the Journal holds any history`,
  );
}

// --- Frozen Alpha scope guards ------------------------------------------

assert.doesNotMatch(
  journalFeature,
  /\bTimeline\b/i,
  "Calendar + Day Panel is the whole Alpha temporal presentation",
);
assert.doesNotMatch(journalFeature, /\breminder\b/i);
assert.doesNotMatch(journalFeature, /\boverdue\b/i);
assert.doesNotMatch(
  journalFeature,
  /"(due|done|dismissed|snoozed|completed)"/i,
  "an expectation has no task lifecycle",
);
assert.doesNotMatch(
  featureSources.panel,
  />\s*(Resolve|Acknowledge|Dismiss|Snooze|Mark done|Complete)\s*</i,
);
assert.doesNotMatch(journalFeature, /["'`]\/alerts/);
assert.match(featureSources.page, /JournalLiveWorkspace/);
assert.doesNotMatch(featureSources.live, /activity feed|story view/i);

console.log("Journal surface contract checks passed.");
