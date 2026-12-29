/**
 * Design System v2 — component and fixture-adapter contract (P1).
 *
 * Renders the real v2 React components (no browser) and proves the
 * presentation invariants of DS-C01–C08 and DS-P01–P03:
 *  - every reading status keeps identity, assessment and reason,
 *    provenance and freshness; absent is an em dash, never zero; a
 *    retained value is "Last known"; history is drawn from samples only
 *    and gaps are never joined;
 *  - the components render the SUPPLIED assessment and never derive one
 *    from a value or a limit;
 *  - instruments appear only where the data justifies them (DS-C03);
 *  - shared primitives keep their accessible semantics, including the
 *    reused Switch and ModalDialog;
 *  - the fixture adapter yields every scenario for both gardens and the
 *    whole gallery renders for each of them.
 */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const previousWindow = globalThis.window;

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
const importModule = async (relativePath) =>
  (await runnerImport(fileURLToPath(new URL(relativePath, import.meta.url)), { root, plugins: [stubStyles] })).module;

const h = React.createElement;
const html = (element) => renderToStaticMarkup(element);
const count = (haystack, needle) => haystack.split(needle).length - 1;

try {
  const ds = await importModule("../src/design-system/index.ts");
  const fixtures = await importModule("../reference/fixtures/gardens.ts");

  /* ---------- Presentation rules ---------- */
  assert.equal(ds.resolveDensity("auto", 4), "standard");
  assert.equal(ds.resolveDensity("auto", 5), "compact", "specimen rule: compact above four cards");
  assert.equal(ds.resolveDensity("standard", 12), "standard", "explicit override wins");
  assert.equal(ds.resolveTreatment("auto", "compact"), "instrument", "compact is uniform");
  assert.equal(ds.resolveTreatment("auto", "standard"), "context", "standard is specialised");
  assert.equal(ds.resolveTreatment("trend", "standard"), "trend");

  const base = {
    id: "x", name: "Reservoir pH A", kind: "ph", unit: "", precision: 2,
    reading: { status: "current", display: "6.12", value: 6.12 },
    assessment: { state: "ok", reason: "Within configured range" },
    source: "Reservoir Node · Strawberry Tower", freshness: "12 seconds ago",
    limits: { low: 5.5, high: 6.5, display: "5.5–6.5" },
    history: { label: "Last 35 min", points: [5.98, 6.02, null, 6.08, 6.12].map((v, i) => ({ t: 1_765_188_000_000 + i * 300_000, v })) },
  };
  const m = (patch) => ({ ...base, ...patch });

  assert.deepEqual(ds.encodingFor(base), { type: "range", value: 6.12, low: 5.5, high: 6.5 });
  assert.equal(ds.encodingFor(m({ assessment: { state: "critical", reason: "r" } })).type, "none", "critical: reason first");
  assert.equal(ds.encodingFor(m({ limits: undefined })).type, "none", "no configured limits, no scale");
  assert.equal(ds.encodingFor(m({ limits: { high: 6.5, display: "≤6.5" } })).type, "none", "one limit is not a range");
  assert.equal(ds.encodingFor(m({ reading: { status: "waiting" } })).type, "none", "no instrument without a current value");
  assert.equal(ds.encodingFor(m({ kind: "relative_humidity", unit: "%", reading: { status: "current", display: "61", value: 61 }, limits: undefined })).type, "humidity");
  assert.equal(ds.encodingFor(m({ kind: "relative_humidity", unit: "%", reading: { status: "current", display: "120", value: 120 }, limits: undefined })).type, "none", "out-of-bounds RH gets no fill");
  assert.equal(ds.encodingFor(m({ kind: "soil_moisture", unit: "%", reading: { status: "current", display: "38", value: 38 }, limits: undefined })).type, "none", "only relative humidity gets the 0–100 fill");
  assert.equal(ds.encodingFor(m({ kind: "water_level_switch", reading: { status: "current", display: "Above low mark" }, limits: undefined })).type, "none", "a switch never becomes a fill level");

  const stats = ds.historyStats(base.history.points);
  assert.deepEqual(stats, { count: 4, min: 5.98, max: 6.12, gaps: 1 }, "statistics over supplied samples; gaps counted, not filled");
  assert.equal(ds.historyStats([{ t: 1, v: null }]), undefined, "no samples, no statistics");

  /* ---------- MeasurementCard: every reading status ---------- */
  const card = (measurement, density = "standard", treatment = "instrument") =>
    html(h(ds.MeasurementCard, { measurement, density, treatment, onExpand: () => {} }));

  const essentials = (out, label) => {
    assert.match(out, /Reservoir Node · Strawberry Tower/, `${label}: source kept`);
    assert.ok(out.includes("Source: ") && out.includes("Freshness: "), `${label}: provenance and freshness named for AT`);
  };

  for (const density of ["standard", "compact", "expanded"]) {
    const out = card(m({ assessment: { state: "attention", reason: "Above configured upper limit (6.5)" }, reading: { status: "current", display: "6.84", value: 6.84 } }), density);
    essentials(out, density);
    assert.match(out, /6\.84/, `${density}: value kept`);
    assert.match(out, /Needs attention/, `${density}: assessment label kept`);
    assert.match(out, /Above configured upper limit \(6\.5\)/, `${density}: concrete reason kept`);
    assert.match(out, /12 seconds ago/, `${density}: freshness kept`);
    if (density !== "expanded") assert.match(out, /Reservoir pH A/, `${density}: identity kept`);
    assert.equal(count(out, "Expand Reservoir pH A"), density === "expanded" ? 0 : 1, `${density}: one expand action`);
  }

  const ok = card(base);
  assert.match(ok, /<span class="ngds-sr-only">No action needed: <\/span>Within configured range/, "ok: label kept for AT, reason shown");
  assert.match(ok, /class="ngds-spark"/, "history glyph from samples");
  assert.equal(count(ok, 'class="ngds-spark__line"'), 2, "a gap splits the line; samples are never joined across it");

  const waiting = card(m({ reading: { status: "waiting" }, assessment: { state: "not_assessed", reason: "Waiting for first reading" }, freshness: "Never reported", history: undefined }));
  assert.match(waiting, /—/, "waiting: em dash");
  assert.match(waiting, /No current value/, "waiting: dash is named");
  assert.doesNotMatch(waiting, />0</, "waiting: never zero");
  assert.doesNotMatch(waiting, /Last known/, "waiting: nothing to retain");
  assert.doesNotMatch(waiting, /ngds-spark/, "waiting: no fabricated sparkline");
  assert.match(waiting, /Waiting for first reading/);
  assert.match(waiting, /Never reported/);

  const overdue = card(m({ reading: { status: "overdue", lastKnown: { display: "6.12" } }, assessment: { state: "attention", reason: "Expected reading overdue" }, freshness: "Last reading 3 hours ago" }));
  assert.match(overdue, /—/, "overdue: no current value");
  assert.match(overdue, /Last known: 6\.12/, "overdue: retained value labelled");
  assert.match(overdue, /Historical · Last 35 min/, "overdue: history labelled historical");
  assert.match(overdue, /Expected reading overdue/);

  const unavailable = card(m({ reading: { status: "unavailable", lastKnown: { display: "6.84" } }, assessment: { state: "not_assessed", reason: "Current state unknown · last known alert unresolved" }, freshness: "Last known · 12 seconds before disconnect" }));
  assert.match(unavailable, /Not assessed/, "hub unavailable: never calm green");
  assert.doesNotMatch(unavailable, /No action needed/);
  assert.match(unavailable, /Last known: 6\.84/);
  assert.match(unavailable, /last known alert unresolved/, "unresolved alert kept as history");

  const calibration = card(m({ reading: { status: "calibration_required" }, assessment: { state: "attention", reason: "Calibration required" }, freshness: "Raw sensor data received", history: undefined }), "standard", "context");
  assert.match(calibration, /No current value/, "raw signal is not an interpreted value");
  assert.doesNotMatch(calibration, /ngds-instrument/, "no instrument for a raw signal");
  assert.match(calibration, /Calibration required/);

  const zero = card(m({ reading: { status: "current", display: "0.00", value: 0 } }));
  assert.match(zero, /0\.00/, "a real zero is shown as zero");

  // Supplied assessment is rendered as supplied: a value outside the limits
  // with a supplied "ok" stays ok. The component does not compute KISS.
  const supplied = card(m({ reading: { status: "current", display: "9.10", value: 9.1 } }), "standard", "context");
  assert.match(supplied, /^<article class="ngds-mc"[^>]*data-state="ok"/, "the card carries the supplied state");
  assert.doesNotMatch(supplied, /Needs attention|Critical/, "no client-side verdict");

  const context = card(base, "standard", "context");
  assert.match(context, /Configured range 5\.5 to 6\.5; measured 6\.12/, "range instrument names both limits and the value");
  const humidity = card(m({ kind: "relative_humidity", unit: "%", reading: { status: "current", display: "61", value: 61 }, limits: undefined }), "standard", "context");
  assert.match(humidity, /Relative humidity 61 percent of 100 percent/);
  const textual = card(m({ kind: "water_level_switch", reading: { status: "current", display: "Above low mark" }, limits: undefined, history: undefined }));
  assert.match(textual, /data-textual="true"/, "state reading rendered as text, not a metric");

  /* ---------- Board ---------- */
  const terrace = fixtures.buildGarden("terrace", "attention");
  const board = html(h(ds.MeasurementBoard, { label: "Terrace measurements", measurements: terrace.measurements }));
  assert.match(board, /role="region" aria-label="Terrace measurements"/);
  assert.match(board, /data-density="compact"/, "nine cards: auto compact");
  assert.match(board, /data-treatment="instrument"/, "compact: uniform treatment");
  assert.equal(count(board, 'class="ngds-mc__expand"'), terrace.measurements.length, "one expand action per card");
  const emptyBoard = html(h(ds.MeasurementBoard, { label: "Empty", measurements: [] }));
  assert.match(emptyBoard, /No measurements here yet/, "explicit empty state, not a blank board");

  const chart = html(h(ds.HistoryChart, { name: "pH A", unit: "", precision: 2, history: base.history, limits: base.limits, timeZone: "UTC" }));
  assert.match(chart, /4 samples · Min 5\.98 · Max 6\.12/, "statistics of supplied samples");
  assert.match(chart, /1 missing sample shown as a gap/);
  assert.match(chart, /<td>No sample<\/td>/, "textual evidence keeps the gap");
  assert.match(chart, /<td>10:00<\/td>/, "real timestamps, fixed zone");
  assert.match(chart, /Dashed lines: configured limits/);

  /* ---------- Objects, facts, camera ---------- */
  const objectWithLink = html(h(ds.ObjectCard, { object: { ...terrace.systems[0], href: "/gardens/terrace/systems/strawberry-tower" } }));
  assert.match(objectWithLink, /<a class="ngds-object-card__link" href="\/gardens\/terrace\/systems\/strawberry-tower">Strawberry Tower<\/a>/, "real link to a supplied destination");
  assert.match(objectWithLink, /Needs attention/);
  assert.match(objectWithLink, /aria-hidden="true"[^>]*viewBox="0 0 220 195"|viewBox="0 0 220 195"[^>]*aria-hidden="true"/, "art is decorative beside the name");
  const objectNoLink = html(h(ds.ObjectCard, { object: terrace.systems[0] }));
  assert.doesNotMatch(objectNoLink, /<a /, "no destination, no link");
  for (const garden of fixtures.GARDENS) {
    const g = fixtures.buildGarden(garden.id, "attention");
    for (const o of [g.gardenCard, ...g.systems, ...g.nodes]) {
      assert.equal(o.href, undefined, `${o.id}: fixture cards stay static until P2 navigation`);
    }
  }

  const anchor = html(h(ds.VisualAnchor, { name: "Terrace Garden", art: "garden_hydro", assessment: { state: "critical", reason: "r" } }));
  assert.match(anchor, /ngds-anchor__aura/, "aura present");
  assert.match(anchor, /Critical/, "aura never replaces the label");
  assert.match(anchor, /role="img" aria-label="Schematic hydroponic garden illustration, not a physical reference"/);

  const facts = html(h(ds.TechnicalFacts, { title: "Facts", facts: [{ label: "Connectivity", value: "Online" }, { label: "Node ID", value: "90723C", mono: true }] }));
  assert.equal(count(facts, "<dt>"), 2, "only supplied facts");
  assert.doesNotMatch(facts, /Needs attention|No action needed|Critical/, "facts carry no assessment");

  const camWaiting = html(h(ds.CameraCard, { camera: { name: "Cam", context: "c", state: { status: "waiting" } } }));
  assert.doesNotMatch(camWaiting, /<img/, "waiting: no image");
  assert.match(camWaiting, /Waiting for first snapshot/);
  const camStored = html(h(ds.CameraCard, { camera: { name: "Cam", context: "c", state: { status: "stored", src: "data:,", alt: "Stored frame", capturedLabel: "10:30" } } }));
  assert.match(camStored, /<img[^>]*alt="Stored frame"/);
  assert.match(camStored, /Not a live view/);
  const camUnavailable = html(h(ds.CameraCard, { camera: { name: "Cam", context: "c", state: { status: "unavailable", reason: "Capture failed." } } }));
  assert.match(camUnavailable, /Camera unavailable/);
  assert.match(camUnavailable, /Capture failed\./);

  /* ---------- Primitives ---------- */
  const loading = html(h(ds.Button, { variant: "primary", loading: true, loadingLabel: "Saving…" }, "Save"));
  assert.match(loading, /aria-disabled="true"/, "loading blocks a duplicate submit");
  assert.match(loading, /aria-busy="true"/);
  assert.doesNotMatch(loading, / disabled=""/, "loading keeps focus (not natively disabled)");
  assert.match(loading, /Saving…/);
  assert.match(html(h(ds.IconButton, { label: "More information" }, "i")), /aria-label="More information"/);
  assert.match(html(h(ds.ButtonLink, { href: "#x" }, "Go")), /^<a [^>]*href="#x"/, "link semantics kept");

  const invalid = html(h(ds.TextField, { label: "Node name", value: "", onChange: () => {}, helper: "Help", error: "Enter a name" }));
  assert.match(invalid, /aria-invalid="true"/);
  const describedBy = invalid.match(/aria-describedby="([^"]+)"/)[1].split(" ");
  assert.equal(describedBy.length, 2, "helper and error both describe the input");
  assert.match(invalid, /role="alert">Enter a name/);
  const number = html(h(ds.NumberField, { label: "Upper EC limit", unit: "mS/cm", value: "1.7", onChange: () => {} }));
  assert.match(number, /type="number"/);
  const unitId = number.match(/id="([^"]+)">mS\/cm/)[1];
  assert.ok(number.match(/aria-describedby="([^"]+)"/)[1].split(" ").includes(unitId), "unit is part of the description");

  const sw = html(h(ds.SwitchField, { label: "Send notifications", description: "External delivery only", checked: true, onChange: () => {} }));
  assert.match(sw, /class="ng-switch__control"/, "the existing shared Switch is reused");
  assert.match(sw, /role="switch"/);
  assert.match(sw, /aria-checked="true"/);
  assert.match(sw, /aria-label="Send notifications"/);

  const tabs = html(h(ds.Tabs, { label: "Node", tabs: [{ id: "a", label: "A", content: "pa" }, { id: "b", label: "B", content: "pb" }] }));
  assert.equal(count(tabs, 'aria-selected="true"'), 1);
  assert.equal(count(tabs, 'tabindex="-1"'), 1, "roving tab index");
  assert.equal(count(tabs, "hidden"), 1, "inactive panel hidden");

  const help = html(h(ds.ContextHelp, { topic: "EC" }, "Electrical conductivity"));
  assert.match(help, /aria-expanded="false"/);
  assert.match(help, /hidden=""/, "help starts closed; opens on activation, not hover");

  const confirm = html(h(ds.ConfirmDialog, { title: "Shorten retention?", description: "d", confirmLabel: "Keep 30 days", destructive: true, onConfirm: () => {}, onCancel: () => {} }));
  assert.match(confirm, /class="ng-modal ng-modal--medium" role="dialog" aria-modal="true"/, "the existing ModalDialog is reused");
  assert.ok(confirm.indexOf(">Cancel<") < confirm.indexOf("Keep 30 days"), "Cancel precedes the destructive verb");
  assert.match(confirm, /ngds-button--destructive/);

  assert.match(html(h(ds.StateNotice, { kind: "error", title: "Could not load" })), /role="alert"/);
  assert.match(html(h(ds.StateNotice, { kind: "loading", title: "Loading" })), /role="status" aria-busy="true"/);
  assert.doesNotMatch(html(h(ds.StateNotice, { kind: "empty", title: "Empty", live: false })), /role=/);

  const scope = html(h(ds.DesignSystemRoot, { theme: "dark", forceReducedMotion: true }, "x"));
  assert.match(scope, /data-ngds="v2" data-ngds-theme="dark" data-ngds-motion="reduce"/, "theme and motion are properties of the scope");

  /* ---------- Fixture adapter and whole gallery ---------- */
  globalThis.window = { location: { search: "", pathname: "/" }, history: { replaceState() {} } };
  const { Gallery } = await importModule("../reference/Gallery.tsx");
  let rendered = 0;
  for (const garden of fixtures.GARDENS) {
    for (const scenario of fixtures.SCENARIOS) {
      const g = fixtures.buildGarden(garden.id, scenario.id);
      for (const ms of g.measurements) {
        assert.ok(ms.assessment.reason && ms.source && ms.freshness, `${garden.id}/${scenario.id}/${ms.id}: reason, source, freshness`);
        if (ms.reading.status !== "current") assert.equal(ms.history === undefined || ms.reading.status !== "waiting", true, "waiting has no history");
      }
      if (scenario.id === "hub_unavailable") {
        assert.ok(g.measurements.every((x) => x.reading.status === "unavailable"), "hub unavailable: nothing current");
        assert.notEqual(g.assessment.state, "ok", "hub unavailable: garden never calm");
      }
      if (scenario.id === "waiting") assert.ok(g.measurements.every((x) => x.reading.status === "waiting" && !x.history));
      if (scenario.id === "critical") assert.equal(g.assessment.state, "critical");
      if (scenario.id === "unassessed") assert.ok(g.measurements.every((x) => x.assessment.state === "not_assessed" && !x.limits));
      for (const section of ["all"]) {
        window.location.search = `?garden=${garden.id}&scenario=${scenario.id}&section=${section}`;
        const out = html(h(Gallery));
        assert.match(out, /fixture data only/, "fixture banner always visible");
        rendered += 1;
      }
    }
  }
  // Overdue: retained history ends at the stated reading age on the fixture
  // clock, keeps its values, gaps and identity, and is not labelled current.
  const OVERDUE_FOCUS = { terrace: "ph-a", backyard: "soil-temp" };
  for (const garden of fixtures.GARDENS) {
    const normal = fixtures.buildGarden(garden.id, "normal").measurements;
    const overdueGarden = fixtures.buildGarden(garden.id, "overdue").measurements;
    const overdueChannels = overdueGarden.filter((x) => x.reading.status === "overdue");
    assert.deepEqual(overdueChannels.map((x) => x.id), [OVERDUE_FOCUS[garden.id]], `${garden.id}: one overdue channel`);
    const ch = overdueChannels[0];
    const before = normal.find((x) => x.id === ch.id);
    assert.equal(ch.name, before.name, `${garden.id}: identity kept`);
    assert.equal(ch.source, before.source, `${garden.id}: provenance kept`);
    assert.deepEqual(ch.history.points.map((p) => p.v), before.history.points.map((p) => p.v), `${garden.id}: values and gaps kept`);
    const last = ch.history.points[ch.history.points.length - 1];
    const age = fixtures.FIXTURE_NOW - last.t;
    assert.equal(new Date(last.t).toISOString(), "2026-12-08T07:35:00.000Z", `${garden.id}: final sample timestamp`);
    assert.ok(age >= fixtures.OVERDUE_AGE_MS && age < fixtures.OVERDUE_AGE_MS + 60_000, `${garden.id}: final sample is ~3 h before the fixture clock (${age} ms)`);
    assert.ok(ch.history.points.every((p) => p.t <= fixtures.FIXTURE_NOW - fixtures.OVERDUE_AGE_MS), `${garden.id}: no retained sample newer than the stated age`);
    assert.equal(Math.round(age / 3_600_000), 3, `${garden.id}: matches "Last reading 3 hours ago"`);
    assert.equal(ch.freshness, "Last reading 3 hours ago");
    assert.equal(ch.reading.lastKnown.display, before.reading.display, `${garden.id}: last known equals the final sample`);
    assert.doesNotMatch(ch.history.label, /^Last /, `${garden.id}: window not labelled as current`);
    assert.equal(ch.history.label, "35 min ending 07:35 UTC");
    const rendered = html(h(ds.MeasurementCard, { measurement: ch, density: "standard", treatment: "instrument", onExpand: () => {} }));
    assert.match(rendered, /Historical · 35 min ending 07:35 UTC/, `${garden.id}: historical window rendered`);
    assert.doesNotMatch(rendered, /Last 35 min/, `${garden.id}: no current-window label`);
    const chartOut = html(h(ds.HistoryChart, { name: ch.name, unit: ch.unit, precision: ch.precision, history: ch.history, limits: ch.limits, timeZone: fixtures.FIXTURE_TIME_ZONE }));
    assert.match(chartOut, /<td>07:35<\/td>/, `${garden.id}: expanded evidence shows the real final timestamp`);
    assert.doesNotMatch(chartOut, /<td>10:35<\/td>/, `${garden.id}: no current timestamp in retained history`);
    for (const other of overdueGarden.filter((x) => x.id !== ch.id && x.history)) {
      assert.equal(other.history.points.at(-1).t, fixtures.FIXTURE_NOW - 12_000, `${garden.id}/${other.id}: current channels stay current`);
    }
  }

  const terraceNormal = fixtures.buildGarden("terrace", "normal");
  const sources = new Set(terraceNormal.measurements.map((x) => x.source.split(" · ")[0]));
  assert.deepEqual([...sources].sort(), ["Climate Node", "EC Node", "NFT Node", "Reservoir Node", "pH Node B"], "Terrace sensor nodes (camera is the sixth)");
  const backyard = fixtures.buildGarden("backyard", "normal");
  assert.equal(backyard.camera, undefined, "Backyard has no camera; the gallery shows an explicit empty state");
  assert.ok(!backyard.measurements.some((x) => x.kind === "ec"), "no unqualified soil EC in the soil fixture (UX P01)");

  console.log(`PASS test-ds-v2-components (${rendered} gallery renders, both gardens × ${fixtures.SCENARIOS.length} scenarios)`);
} finally {
  globalThis.window = previousWindow;
}
