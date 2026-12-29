import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Link, MemoryRouter } from "react-router-dom";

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
const journalApi = await importModule("../src/api/journal.ts");
const { journalKeys } = await importModule("../src/hooks/useJournal.ts");
const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");

const context = {
  garden: { entity_type: "garden", entity_id: "g1", snapshot_name: "Greenhouse", current_name: "Greenhouse", availability: "available" },
  system: { entity_type: "system", entity_id: "s1", snapshot_name: "Nutrient loop", current_name: "Nutrient loop", availability: "available" },
  node: { entity_type: "node", entity_id: "n1", snapshot_name: "Reservoir", current_name: "Reservoir", availability: "available" },
  related: [],
};
const episode = (overrides = {}) => ({
  item_id: "alert:ae-1",
  item_type: "alert",
  category: "alert",
  subtype: "alert_episode",
  title: "EC below 1.2 mS/cm",
  body_preview: null,
  revision: null,
  time: {
    effective_date: "2026-08-10",
    effective_at: "2026-08-10T23:00:00+02:00",
    end_at: null,
    precision: "datetime",
    recorded_at: "2026-08-10T21:00:00Z",
    timezone: "Europe/Berlin",
  },
  context,
  grow: null,
  media: [],
  alert_episode: {
    alert_event_id: "ae-1",
    alert_rule_id: "r1",
    rule_name: "EC minimum",
    measurement_id: "ec_1",
    severity: "critical",
    trigger_value: 1.0,
    threshold_context: { operator: "lt", threshold_value: 1.2 },
    lifecycle_status: "open",
    resolution_source: null,
    closure_reason: null,
    triggered_at: "2026-08-10T21:00:00Z",
    last_triggered_at: "2026-08-11T07:00:00Z",
    resolved_at: null,
  },
  allowed_actions: ["open"],
  ...overrides,
});
const manual = {
  item_id: "je-1",
  item_type: "entry",
  category: "activity",
  subtype: "care",
  title: "Changed nutrients",
  body_preview: "Fresh solution",
  revision: 1,
  time: {
    effective_date: "2026-08-10",
    effective_at: null,
    precision: "date",
    recorded_at: "2026-08-10T22:00:00Z",
    timezone: "Europe/Berlin",
  },
  context,
  grow: null,
  media: [],
  allowed_actions: ["open", "edit", "delete"],
};

// Timestamped Alert Episodes and date-only manual entries share one day without
// inventing a time for the manual entry. Episode identity is stable even when
// last_triggered_at advances.
assert.deepEqual([manual, episode()].sort(utils.sortItems).map((item) => item.item_id), [
  "alert:ae-1",
  "je-1",
]);
assert.equal(episode().time.effective_at, "2026-08-10T23:00:00+02:00");
assert.equal(episode().alert_episode.last_triggered_at, "2026-08-11T07:00:00Z");
assert.equal(utils.itemPresentation(manual).label, "Manual entry");
assert.equal(utils.itemPresentation(episode()).label, "Alert episode");
assert.equal(utils.alertIntervalLabel(episode()), "23:00 – ongoing");
assert.match(utils.itemSummary(episode()), /Critical · Ongoing/);

const recovered = episode({
  time: { ...episode().time, end_at: "2026-08-10T23:14:00+02:00" },
  alert_episode: {
    ...episode().alert_episode,
    lifecycle_status: "resolved",
    resolution_source: "auto",
    closure_reason: "measurement_recovered",
    resolved_at: "2026-08-10T21:14:00Z",
  },
});
assert.equal(utils.alertIntervalLabel(recovered), "23:00 – 23:14");
assert.match(utils.itemSummary(recovered), /Returned to target/);

const administrative = episode({
  alert_episode: {
    ...episode().alert_episode,
    lifecycle_status: "resolved",
    resolution_source: "auto",
    closure_reason: "rule_disabled",
    resolved_at: "2026-08-10T21:14:00Z",
  },
});
assert.match(utils.itemSummary(administrative), /Closed when rule was disabled/);
assert.doesNotMatch(utils.itemSummary(administrative), /returned|target/i);

const multiDay = episode({
  time: { ...episode().time, end_at: "2026-08-12T09:00:00+02:00" },
  alert_episode: {
    ...episode().alert_episode,
    lifecycle_status: "resolved",
    resolution_source: "auto",
    closure_reason: "measurement_recovered",
    resolved_at: "2026-08-12T07:00:00Z",
  },
});
assert.match(utils.alertIntervalLabel(multiDay), /^23:00 – Wed 12 Aug, 09:00$/);

// Each source gets the same bounded calendar range and context filters. Older
// months are direct range reads, never a permanently truncated first page.
const originalFetch = globalThis.fetch;
const requests = [];
globalThis.fetch = async (url) => {
  requests.push(String(url).replace(/^.*\/api/, "/api"));
  return new Response(JSON.stringify({
    timezone: "Europe/Berlin",
    range: { date_from: "2026-07-01", date_to: "2026-07-31" },
    items: [],
    counts_by_date: {},
    sources: { manual: "not_requested", alerts: "available" },
  }), { status: 200, headers: { "Content-Type": "application/json" } });
};
await journalApi.getJournalItems({
  dateFrom: "2026-07-01",
  dateTo: "2026-07-31",
  gardenId: "g1",
  systemId: "s1",
  nodeId: "n1",
  eventType: "alerts",
});
assert.equal(
  requests[0],
  "/api/journal/items?date_from=2026-07-01&date_to=2026-07-31&garden_id=g1&system_id=s1&node_id=n1&event_type=alerts",
);
globalThis.fetch = originalFetch;

for (const name of ["alert_triggered", "alert_resolved"]) {
  const keys = WS_EVENT_MAP[name]({ node_id: "n1" }).queryKeys;
  assert.ok(keys.some((key) => JSON.stringify(key) === JSON.stringify(journalKeys.lists())));
  assert.ok(keys.some((key) => JSON.stringify(key) === JSON.stringify(journalKeys.filterOptions())));
}

for (const name of ["config_sync_changed", "node_provisioned", "node_updated", "node_removed"]) {
  const keys = WS_EVENT_MAP[name]({ node_id: "n1" }).queryKeys;
  assert.ok(keys.some(key => JSON.stringify(key) === JSON.stringify(journalKeys.lists())), name);
}
const { JournalDayPanel } = await importModule("../src/features/journal/JournalDayPanel.tsx");
const { EpisodePanel } = await importModule("../src/features/journal/JournalEvidence.tsx");
const { validDay, episodeOn, contextTarget, measurementTarget, episodeEvidence, closedInterval } =
  await importModule("../src/features/journal/journalLinks.ts");
const { readingsHref } = await importModule("../src/features/nodes/detailViewModel.ts");

const day = "2026-08-10";
const id = "ae-1";
const row = episode({
  context: { ...context, node: { ...context.node, registration_id: "first" } },
  alert_episode: {
    ...episode().alert_episode, rule_name: "Reservoir cold", trigger_value: 19.8, opening_value: 19.9,
    measurement_id: "water_1", threshold_context: { operator: "lt", threshold_value: 20.2 },
    binding: { registration_id: "first", applied_version: 42, device_id: "probe_a", measurement_id: "water_1", unit: "°C" },
  },
});
const node = {
  node_id: "n1", name: "Tank", garden_id: "g1", system_id: "s1", registration_id: "first",
  provisioning_state: "provisioned", config: { applied_version: 42, applied_revision_status: "known" },
};
const gardens = [{ garden_id: "g1", name: "Greenhouse", systems: [{ system_id: "s1", name: "New loop" }] }];
const topology = { gardens, nodes: [node] };
const page = {
  timezone: "Europe/Berlin", range: { date_from: day, date_to: day }, items: [manual, row],
  sources: { alerts: "available", manual: "not_requested" },
};
const probe = { display_name: "Temperature", device_id: "probe_a", measurement_id: "water_1", unit: "°C" };
const namesake = { ...probe, device_id: "probe_b", measurement_id: "water_2" };
const channel = {
  node, item: probe, id: probe.measurement_id,
  inventory: {
    node_id: "n1", registration_id: "first", applied_revision_status: "known", applied_version: 42,
    items: [probe, namesake],
  },
};

assert.ok(validDay("2028-02-29"));
for (const date of ["2026-02-29", "2026-04-31", "2026-9-01", "2026-12-17T00:00Z", ""]) assert.ok(!validDay(date));
assert.equal(episodeOn(page.items, day, id), row);
assert.equal(episodeOn(page.items, "2026-08-11", id), undefined, "anchor to the start, never the last trigger");
assert.equal(episodeOn([manual], day, manual.item_id), undefined);
assert.equal(episodeOn([{ ...row, item_id: "alert:other" }], day, id), undefined);
assert.equal(episodeOn([row, row], day, id), undefined);

const { system, garden } = row.context;
assert.deepEqual(contextTarget(topology, system, garden), {
  label: "Nutrient loop (now New loop)", href: "/gardens/g1/systems/s1",
});
assert.equal(contextTarget(topology, system, { ...garden, entity_id: "g2" }).href, undefined);
assert.equal(contextTarget(topology, system, { ...garden, availability: "deleted" }).href, undefined);
assert.equal(contextTarget(topology, system, null).href, undefined);
assert.equal(contextTarget(topology, { ...system, availability: "deleted" }, garden).label, "Nutrient loop (deleted)");
assert.equal(contextTarget(topology, context.node).href, undefined, "no generation proof");
assert.equal(contextTarget(topology, { ...context.node, availability: "deleted" }).label, "Reservoir (unavailable)");
assert.equal(contextTarget(topology, { ...context.node, snapshot_name: null, current_name: null, availability: "deleted" }).label, "n1 (unavailable)");
assert.equal(contextTarget(topology, { ...row.context.node, snapshot_name: null }).label, "n1 (now Tank)");
assert.equal(contextTarget(topology, row.context.node).href, "/nodes/n1?registration=first");
assert.equal(contextTarget({ gardens, nodes: [{ ...node, registration_id: "second" }] }, row.context.node).href, undefined);

assert.equal(measurementTarget(row, topology),
  "/nodes/n1/readings?focus=water_1&date=2026-08-10&episode=ae-1&registration=first");
const evidence = episodeEvidence(page, day, id, channel);
assert.deepEqual(evidence, { item: row, unit: "°C", name: "Temperature" });
assert.equal(episodeEvidence({ ...page, sources: { alerts: "unavailable" } }, day, id, channel), undefined);
assert.equal(episodeEvidence({ ...page, timezone: "UTC" }, day, id, channel), undefined);
assert.equal(episodeEvidence(page, "2026-08-11", id, channel), undefined);
assert.equal(episodeEvidence(page, day, "other", channel), undefined);
for (const delta of [{ node_id: "n2" }, { garden_id: "g2" }, { system_id: null }, { registration_id: "second" },
  { provisioning_state: "discovered" }]) {
  const replacement = { ...node, ...delta };
  assert.equal(measurementTarget(row, { gardens, nodes: [replacement] }), undefined);
  assert.equal(episodeEvidence(page, day, id, { ...channel, node: replacement }), undefined);
}
for (const change of [
  { binding: null }, { measurement_id: "water_2" }, { triggered_at: "2026-08-10T20:00:00Z" },
  { last_triggered_at: "2026-08-09T21:00:00Z" }, { trigger_value: null },
  { binding: { ...row.alert_episode.binding, registration_id: "second" } },
  { binding: { ...row.alert_episode.binding, unit: null } },
]) {
  const changed = { ...row, alert_episode: { ...row.alert_episode, ...change } };
  assert.equal(measurementTarget(changed, topology), undefined);
  assert.equal(episodeEvidence({ ...page, items: [changed] }, day, id, channel), undefined);
}
for (const change of [
  { id: "water_2", item: namesake }, { item: { ...probe, unit: "°F" } }, { item: { ...probe, device_id: "probe_b" } },
  { node: { ...node, config: { ...node.config, applied_version: 43 } } },
  { node: { ...node, config: { ...node.config, applied_revision_status: "unknown" } } },
  { inventory: { ...channel.inventory, items: [{ ...probe, device_id: "probe_b" }] } },
  ...[{ registration_id: "second" }, { applied_version: 43 }, { items: [probe, probe] }, { node_id: "n2" }]
    .map(delta => ({ inventory: { ...channel.inventory, ...delta } })),
]) {
  assert.equal(episodeEvidence(page, day, id, { ...channel, ...change }), undefined);
}
assert.equal(readingsHref("/nodes/n1", "?episode=ae-1&date=2026-08-10&focus=water_1", "water_2", true),
  "/nodes/n1/readings?focus=water_2", "a new Focus cannot inherit an episode");

assert.deepEqual(closedInterval(multiDay), { end: multiDay.time.end_at, duration: "34 h" });
assert.equal(closedInterval(episode()), null);
assert.equal(closedInterval({ ...multiDay, time: { ...multiDay.time, end_at: recovered.time.end_at } }), null);
const spring = {
  ...multiDay,
  time: { ...multiDay.time, effective_date: "2026-03-29", effective_at: "2026-03-29T01:59:30+01:00",
    end_at: "2026-03-29T03:02:00+02:00" },
  alert_episode: { ...multiDay.alert_episode, triggered_at: "2026-03-29T00:59:30Z", resolved_at: "2026-03-29T01:02:00Z" },
};
assert.equal(closedInterval(spring).duration, "2 min 30 s");

function render(item, actions = {}) {
  return renderToStaticMarkup(createElement(MemoryRouter, null, createElement(JournalDayPanel, {
    selected: day, rows: [item], actions: { Link, topology, opened: item.item_id, ...actions },
  })));
}
const html = render(row);
assert.match(html, /href="\/gardens\/g1\/systems\/s1"/);
assert.match(html, /Nutrient loop \(now New loop\)/);
assert.match(html, /Reservoir \(now Tank\)/);
assert.match(html, /Critical · Read only/);
assert.match(html, /11 Aug 2026, 09:00/);
assert.match(html, /data-return-id="alert:ae-1:measurement"/);
assert.match(html, /View measurement evidence/);
assert.doesNotMatch(html, />\s*(Resolve|Acknowledge|Dismiss|Snooze|Edit|Delete)\s*</i);
assert.doesNotMatch(html, /href="\/alerts/);
assert.match(render(row, { opened: undefined }), /Critical · Ongoing/);
assert.match(render({ ...row, alert_episode: { ...row.alert_episode, severity: "warning" } }, { opened: undefined }), /Warning · Ongoing/);
const removed = render({ ...row, context: { ...row.context, node: { ...row.context.node, availability: "deleted" } } });
assert.match(removed, /Reservoir \(deleted\)/);
assert.match(removed, /Historical measurement evidence unavailable/);
assert.doesNotMatch(removed, /href="\/nodes|°C/);
assert.match(render(multiDay), /Returned to target[\s\S]*34 h/);
assert.match(render(administrative), /Closed when rule was disabled/);
assert.doesNotMatch(render(administrative), /Recovered|Returned to target/);
const panel = renderToStaticMarkup(createElement(EpisodePanel, evidence));
assert.match(panel, /first trigger<\/dt><dd>19.9 °C/);
assert.match(panel, /last trigger<\/dt><dd>19.8 °C[\s\S]*Below 20.2 °C[\s\S]*Current channel/);
assert.doesNotMatch(panel, /<svg|<button/);

const note = { ...manual, body_preview: "a".repeat(240) };
const detail = { ...note, body: note.body_preview + "remaining text" };
assert.match(render(note, { detail }), /remaining text[\s\S]*>Edit</);
for (const stale of [{ ...detail, item_id: "other" }, { ...detail, revision: 2 }, undefined]) {
  assert.doesNotMatch(render(note, { detail: stale }), /remaining text|>Edit</);
}
assert.doesNotMatch(render(note, { detail, detailError: true }), /remaining text|>Edit</);
const routesSource = await source("../src/app/routes.tsx");
assert.doesNotMatch(routesSource, /path: "alerts"/, "Journal is the only global Alert history");

console.log("Journal Alert projection, identity, day cards and measurement evidence checks passed.");
