/**
 * Design System v2 — P2 connected Daily Experience: regression contract.
 *
 * Runs without a browser (CI), on the real modules:
 *  1. Pure rules: Living Circuit trigger/coalescing/reduced motion
 *     (DS-M01), Compare axes (UX W06.1, DS-C05), time domains and
 *     historical windows, showcase priority (UX W01.2).
 *  2. Fixture world invariants for every scenario: ownership and
 *     provenance (UX S01), direct Garden nodes, no merged same-type
 *     channels, authored welcome tone consistent with the authored
 *     assessment, no values on Home, truthful attention projection
 *     (UX W10C), and a frozen world (no mutation by the reference).
 *  3. Rendered markup of the new components: Living Welcome, Attention
 *     Panel, AppShell dock, anchor entry, circuit overlay, Board
 *     groups/filters/Focus/Compare, Compare table with gaps.
 *  4. Isolation: the reference performs no data access.
 * Browser journeys are in scripts/ds-v2-daily-evidence.mjs (not CI).
 */
import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const stubStyles = {
  name: "stub-styles",
  enforce: "pre",
  resolveId: (id) => (id.endsWith(".css") ? "\0stub-styles.js" : null),
  load: (id) => (id === "\0stub-styles.js" ? "export default {};" : null),
};
const importModule = async (rel) =>
  (await runnerImport(fileURLToPath(new URL(rel, import.meta.url)), { root, plugins: [stubStyles] })).module;
const h = React.createElement;
const html = (el) => renderToStaticMarkup(el);
const count = (s, needle) => s.split(needle).length - 1;

const ds = await importModule("../src/design-system/index.ts");
const worldMod = await importModule("../reference/daily/world.ts");
const router = await importModule("../reference/daily/router.ts");
let checks = 0;
const ok = (cond, msg) => { assert.ok(cond, msg); checks += 1; };
const eq = (a, b, msg) => { assert.deepEqual(a, b, msg); checks += 1; };

/* ---------- 1. Living Circuit (DS-M01) ---------- */
{
  const { circuitReducer, initialCircuit, CIRCUIT_MS } = ds;
  const tokens = await readFile(path.join(root, "src/styles/tokens.css"), "utf8");
  eq(`${CIRCUIT_MS}ms`, tokens.match(/--motion-circuit:\s*(\d+ms)/)[1], "JS duration mirrors --motion-circuit");
  let s = initialCircuit(7);
  eq(circuitReducer(s, { type: "receipt", seq: 7, reducedMotion: false }), s, "a receipt from before mount never replays");
  s = circuitReducer(s, { type: "receipt", seq: 8, reducedMotion: false });
  eq([s.signal, s.pulses], ["travel", 1], "a new receipt starts one travelling pulse");
  s = circuitReducer(s, { type: "receipt", seq: 9, reducedMotion: false });
  s = circuitReducer(s, { type: "receipt", seq: 10, reducedMotion: false });
  eq([s.signal, s.pulses, s.coalesced, s.seenSeq], ["travel", 1, 2, 10], "a burst coalesces into the running pulse");
  s = circuitReducer(s, { type: "settle" });
  eq(s.signal, "idle", "the pulse ends idle");
  s = circuitReducer(s, { type: "receipt", seq: 11, reducedMotion: true });
  eq(s.signal, "glow", "reduced motion: static glow, no travel");
  s = circuitReducer(circuitReducer(s, { type: "settle" }), { type: "receipt", seq: 12, reducedMotion: false, silent: true });
  eq([s.signal, s.seenSeq], ["idle", 12], "disabled circuit consumes receipts without motion");
  eq(circuitReducer(s, { type: "settle" }), s, "settling idle is a no-op");
}

/* ---------- 1. Compare and showcase rules ---------- */
const W = worldMod.buildWorld("attention");
const M = (id) => W.measurements.get(id);
{
  const shared = ds.compareLayout(M("ph-a"), M("ph-b"));
  ok(shared.shared && shared.left.id === "ph-a", "pH vs pH: shared axis, first selection left");
  const phEc = ds.compareLayout(M("ph-a"), M("ec-tower"));
  ok(!phEc.shared && phEc.left.id === "ec-tower" && phEc.right.id === "ph-a", "pH first, EC second: EC left, pH right");
  const ecPh = ds.compareLayout(M("ec-tower"), M("ph-b"));
  ok(!ecPh.shared && ecPh.left.id === "ec-tower", "EC first: EC left");
  ok(ds.compareLayout(M("air-temp"), M("water-temp")).shared, "air and water temperature (°C): one quantity, shared axis");
  const tRh = ds.compareLayout(M("air-temp"), M("air-rh"));
  ok(!tRh.shared && tRh.left.id === "air-temp", "temperature vs humidity: separate axes, first selection left");
  ok(ds.sameQuantity(M("ec-tower"), M("nft-ec")), "EC vs EC in the same unit is the same quantity");
  eq(ds.axisLabel(M("ec-tower")), "EC (mS/cm)", "axis label carries the unit");
  eq(ds.axisLabel(M("ph-a")), "pH", "dimensionless axis is named by quantity");
  const [lo, hi] = ds.axisDomain([6.1, 6.2], 2);
  ok(lo < 6.1 && hi > 6.2, "axis domain pads around the samples");
  eq(ds.axisDomain([], 2), undefined, "no samples, no axis");

  const missing = worldMod.buildWorld("missing");
  const old = missing.measurements.get("ph-a").history.points;
  const cur = missing.measurements.get("ph-b").history.points;
  ok(ds.disjointWindows(old, cur), "overdue history and current history do not overlap");
  const [t0, t1] = ds.timeDomain(old, cur);
  eq([t0, t1], [old[0].t, cur.at(-1).t], "time domain spans both real windows");

  const items = [
    { id: "a", assessment: { state: "ok" } }, { id: "b", assessment: { state: "attention" } },
    { id: "c", assessment: { state: "not_assessed" } }, { id: "d", assessment: { state: "critical" } },
    { id: "e", assessment: { state: "attention" } },
  ];
  eq(ds.showcaseOrder(items).map((i) => i.id), ["d", "b", "e", "a", "c"], "critical, attention, then others; ties stable");
  eq(ds.SHOWCASE_DWELL_MS, 6000, "provisional equal dwell, 6 s owner-review candidate (O03)");

  // Deterministic Home language (owner revision 3): canonical reason +
  // configured names + supported next step in, the same words out.
  const lang = { measurement: "Reservoir pH A", place: "Strawberry Tower", check: "reservoir" };
  eq(ds.welcomeExplanation({ reason: "none" }), "No current assessment is available for this garden.", "no supplied evidence stays neutral");
  eq(ds.welcomeExplanation({ reason: "garden_clear" }), "No active alerts in this garden.", "calm is scoped to the assessed garden");
  for (const [reason, phrase] of [["no_nodes", "No nodes"], ["camera_only", "cameras only"]]) {
    ok(ds.welcomeExplanation({ reason }).includes(phrase), "unassessed garden: " + reason);
    eq(ds.welcomeActionLabel({ reason, ...lang }), undefined, "no action without a measurement: " + reason);
  }
  eq(ds.welcomeExplanation({ reason: "above_critical_limit", ...lang }),
    "The Reservoir pH A reading in your Strawberry Tower is above your critical limit. Check your reservoir now.", "language: critical keeps the configured limit and the supplied check");
  eq(ds.welcomeExplanation({ reason: "above_configured_range", ...lang }),
    "The Reservoir pH A reading in your Strawberry Tower is above your configured range. Have a look at your reservoir.", "language: attention keeps the configured range");
  eq(ds.welcomeExplanation({ reason: "below_configured_range", measurement: "M", place: "P" }), "The M reading in your P is below your configured range.", "language: no next step unless supplied");
  eq(ds.welcomeExplanation({ reason: "reading_overdue", ...lang, overdue: "about 3 hours" }),
    "The Reservoir pH A reading from your Strawberry Tower is about 3 hours overdue.", "language: overdue is missing evidence, not a value judgment");
  ok(/can't be confirmed/.test(ds.welcomeExplanation({ reason: "hub_unavailable", ...lang, lastKnownOpen: true }))
    && /alert was still open at last contact/.test(ds.welcomeExplanation({ reason: "hub_unavailable", ...lang, lastKnownOpen: true })), "language: hub unavailable is uncertainty plus history");
  eq(ds.welcomeExplanation({ reason: "above_critical_limit", ...lang }), ds.welcomeExplanation({ reason: "above_critical_limit", ...lang }), "language: deterministic");
  eq([ds.welcomeActionLabel({ reason: "none", ...lang }), ds.welcomeActionLabel({ reason: "above_critical_limit", ...lang }), ds.welcomeActionLabel({ reason: "awaiting_first_readings", ...lang })],
    [undefined, "Show Reservoir pH A", undefined], "language: an action only where there is evidence to show");
  for (const reason of ["none", "above_configured_range", "below_configured_range", "above_critical_limit", "below_critical_limit", "reading_overdue", "awaiting_first_readings", "hub_unavailable"]) {
    const text = ds.welcomeExplanation({ reason, ...lang, overdue: "about 3 hours", lastKnownOpen: true });
    ok(!/healthy|thriving|plants? (are|is)|disease|deficien|add (acid|base|water)|dose/i.test(text), `language ${reason}: no diagnosis, corrective action or plant claim`);
  }
  for (const tone of ["calm", "attention", "critical", "waiting", "unknown"]) ok(ds.WELCOME_HEADLINE[tone], `headline for ${tone}`);
}

/* ---------- 2. World invariants, every scenario ---------- */
const TONE_STATE = { calm: ["ok"], attention: ["attention"], critical: ["critical"], waiting: ["not_assessed"], unknown: ["not_assessed"] };
for (const { id: scenario } of worldMod.WORLD_SCENARIOS) {
  const w = worldMod.buildWorld(scenario);
  const tag = `[${scenario}]`;
  ok(Object.isFrozen(w) && Object.isFrozen(w.attention) && Object.isFrozen(w.gardens[0].welcome), `${tag} world is frozen`);
  assert.throws(() => { w.attention[0].status = "closed"; }, TypeError, `${tag} an episode cannot be mutated`);
  checks += 1;

  eq(w.gardens.map((g) => g.id), ["terrace", "backyard"], `${tag} both demo Gardens`);
  const terrace = worldMod.gardenOf(w, "terrace");
  eq(terrace.systemIds, ["strawberry-tower", "nft-lettuce"], `${tag} Terrace systems`);
  eq(terrace.directNodeIds, ["climate-node", "terrace-camera"], `${tag} direct Garden nodes without System`);
  eq([...w.nodes.values()].filter((n) => n.gardenId === "terrace").length, 6, `${tag} six Terrace nodes`);
  const camera = w.nodes.get("terrace-camera");
  ok(camera.camera && camera.channelIds.length === 0 && !camera.receiptCapable, `${tag} camera node has no sensor channel and no receipt path`);
  ok(terrace.camera?.nodeId === "terrace-camera", `${tag} Garden camera provided by its Node`);
  ok(!worldMod.gardenOf(w, "backyard").camera, `${tag} Backyard has no invented camera`);

  for (const [channel, nodeId] of w.owner) {
    const node = w.nodes.get(nodeId);
    ok(w.measurements.get(channel).source.startsWith(`${node.name} · `), `${tag} ${channel}: source names its owning Node`);
  }
  eq(w.owner.size, w.measurements.size, `${tag} every channel has exactly one owner`);
  for (const g of w.gardens) {
    const { groups, measurements } = worldMod.gardenBoard(w, g);
    const ids = groups.flatMap((x) => x.measurementIds);
    eq(new Set(ids).size, ids.length, `${tag} ${g.id}: no channel appears twice`);
    eq(measurements.length, [...w.owner.values()].filter((n) => w.nodes.get(n).gardenId === g.id).length, `${tag} ${g.id}: board holds every descendant channel`);
    eq(groups.at(-1).label, "Direct garden nodes", `${tag} ${g.id}: direct nodes grouped after Systems`);
    const st = g.welcome.assessment.state;
    ok(TONE_STATE[g.welcome.tone].includes(st), `${tag} ${g.id}: tone ${g.welcome.tone} matches authored ${st}`);
    ok(!/\d\.\d|°C|mS\/cm|%/.test(g.welcome.explanation + g.welcome.pills.map((p) => p.label).join(" ")), `${tag} ${g.id}: no measurement values on Home`);
    ok(!/healthy|thriving|plants? (are|is) (fine|ok)/i.test(g.welcome.explanation), `${tag} ${g.id}: no plant-health claim`);
    eq(g.welcome.href, `#/gardens/${g.id}`, `${tag} ${g.id}: welcome entry is the canonical Garden route`);
    // Home language comes from the DS templates, fed with configured names.
    const named = g.welcome.tone !== "calm" && g.welcome.tone !== "waiting";
    ok(!named || g.welcome.explanation.includes(g.id === "terrace" ? "Reservoir pH A" : "Soil temperature"), `${tag} ${g.id}: explanation names the configured measurement`);
    ok(!/Good to see you/.test(g.welcome.explanation), `${tag} ${g.id}: no fixed greeting in the copy`);
    const own = w.attention.find((i) => i.status !== "closed" && i.gardenId === g.id);
    eq(g.welcome.action?.href, own?.evidenceHref, `${tag} ${g.id}: welcome action is the evidence of the Garden's open episode, else none`);
  }
  // O03 summary policy (provisional): System cards show the supplied
  // evidence of an open or last-known episode, else facts only.
  for (const sys of w.systems.values()) {
    const episode = w.attention.find((i) => i.status !== "closed" && sys.nodeIds.includes(w.owner.get(i.measurementId)));
    eq(sys.card.preview?.value, episode?.evidence, `${tag} ${sys.id}: card evidence is the episode's, never a picked reading`);
    ok(/^\d+ nodes? · \d+ channels?$/.test(sys.card.context), `${tag} ${sys.id}: card context is System facts`);
  }
  eq(w.coverage.length > 0, scenario === "missing", `${tag} alerting coverage gap stated only where a Garden waits for readings`);
  for (const item of w.attention) {
    ok(!!item.affected && !!item.when, `${tag} ${item.id}: short affected object and time for the overview`);
    if (item.status === "closed") eq(item.closureKind === "recovered", !/not evidence/.test(item.closure), `${tag} ${item.id}: recovery and rule closure are distinct`);
  }
  ok(w.measurements.has("ph-a") && w.measurements.has("ph-b"), `${tag} pH A and pH B are separate channels`);

  const active = w.attention.filter((i) => i.status === "active");
  eq(w.attentionSummary.state === "none", active.length === 0 && w.hub === "connected", `${tag} bell 'none' only without active attention`);
  if (w.hub === "unavailable") {
    eq(active.length, 0, `${tag} no current alert claimed while the hub is unavailable`);
    eq(w.attentionSummary.state, "unknown", `${tag} bell unknown while the hub is unavailable`);
    ok(w.attention.some((i) => i.status === "last_known"), `${tag} unresolved alert kept as last known`);
    ok(!w.gardens.some((g) => g.assessment.state === "ok"), `${tag} nothing looks calm while the hub is unavailable`);
    ok([...w.nodes.values()].every((n) => !n.receiptCapable), `${tag} no receipt can be genuine`);
  }
  // Fixture consistency: every open or unresolved alert a Garden, channel
  // or welcome claims has exactly one episode in the global panel, and no
  // open episode lacks a claim (review finding 5). Fixture text only; no
  // judgment is derived here.
  const focusOf = (item) => router.parseHash(item.evidenceHref).query.focus;
  const open = w.attention.filter((i) => i.status !== "closed");
  const claimed = [...w.measurements.values()]
    .filter((m) => m.assessment.state === "attention" || m.assessment.state === "critical" || /alert unresolved/.test(m.assessment.reason ?? ""))
    .map((m) => m.id).sort();
  eq(open.map(focusOf).sort(), claimed, `${tag} open episodes match the channels that claim an alert`);
  for (const g of w.gardens) {
    const episodes = open.filter((i) => i.gardenId === g.id);
    const unresolved = /alert unresolved/.test(g.assessment.reason ?? "");
    eq(episodes.some((i) => i.status === "last_known"), unresolved, `${tag} ${g.id}: last-known episode iff the Garden claims an unresolved alert`);
    eq(g.welcome.pills.some((p) => /alert unresolved/.test(p.label)), unresolved, `${tag} ${g.id}: welcome pill agrees with the episodes`);
    ok(episodes.every((i) => i.context.startsWith(`${g.name} · `)), `${tag} ${g.id}: episode context names its Garden`);
  }
  for (const item of w.attention) {
    ok(item.status !== "closed" || !!item.closure, `${tag} ${item.id}: closed episode states its closure`);
    const target = router.parseHash(item.evidenceHref);
    ok(target.route.page === "node" && w.nodes.get(target.route.id)?.channelIds.includes(target.query.focus), `${tag} ${item.id}: evidence link focuses a channel of the owning Node`);
  }
}
{
  const attention = worldMod.buildWorld("attention");
  eq([attention.measurements.get("ph-a").reading.display, attention.measurements.get("ph-b").reading.display], ["6.84", "6.18"], "warning variant: pH A 6.84 differs from pH B 6.18, never averaged");
  const critical = worldMod.buildWorld("critical");
  eq(worldMod.gardenOf(critical, "backyard").assessment.state, "ok", "T13a: one calm Garden ...");
  eq(critical.attentionSummary.state, "critical", "... while the bell carries the other Garden's critical alert");
  eq(router.parseHash("#/nodes/reservoir-node?tab=measurements&focus=ph-a&compare=ph-b").query, { tab: "measurements", focus: "ph-a", compare: "ph-b" }, "Focus/Compare deep link round-trips");
  eq(router.parseHash("#/nowhere").route.page, "not_found", "unknown route is explicit, not Home");
}

/* ---------- 3. Rendered components ---------- */
{
  const crit = worldMod.buildWorld("critical");
  const ordered = ds.showcaseOrder(crit.gardens.map((g) => g.welcome));
  const backyard = ordered.find((g) => g.id === "backyard");
  const welcome = html(h(ds.LivingWelcome, { gardens: ordered, selected: backyard, onSelect: () => {} }));
  ok(/Looking good\./.test(welcome) && !/Good to see you|Welcome back/.test(welcome), "welcome: tone headline, no permanent greeting line");
  const entering = html(h(ds.LivingWelcome, { entrance: true, gardens: ordered, selected: backyard, onSelect: () => {} }));
  ok(/class="ngds-welcome__greeting" data-phase="shown"><p>Welcome back\.<\/p>/.test(entering), "welcome: entrance greeting on request");
  ok(entering.indexOf("Welcome back") < entering.indexOf('aria-live=') && /Looking good\./.test(entering), "welcome: greeting outside the live region; the assessment is rendered from the start");
  const terraceWelcome = ordered.find((g) => g.id === "terrace");
  const critWelcome = html(h(ds.LivingWelcome, { gardens: ordered, selected: terraceWelcome, onSelect: () => {} }));
  ok(/Your garden needs you\./.test(critWelcome) && /above your critical limit\. Check your reservoir now\./.test(critWelcome), "welcome: direct critical language");
  ok(/<a class="ngds-button[^"]*" href="#\/nodes\/reservoir-node\?tab=measurements&amp;focus=ph-a">Show Reservoir pH A/.test(critWelcome), "welcome: one supported next step to the evidence");
  ok(!/ngds-welcome__action/.test(welcome), "welcome: no action when nothing needs doing");
  eq(count(welcome, 'class="ngds-dots__dot"'), 2, "welcome: one dot per Garden");
  ok(/aria-label="Show Backyard Garden" aria-pressed="true"/.test(welcome), "welcome: selection state on the dot");
  ok(!/ngds-mc|ngds-object-card|ngds-spark|Explore|All Gardens/.test(welcome), "welcome: no cards, charts, Explore or list");
  const single = html(h(ds.LivingWelcome, { gardens: [backyard], selected: backyard, onSelect: () => {} }));
  ok(!/ngds-dots/.test(single), "a single Garden needs no dot selector");

  const panelDown = html(h(ds.AttentionPanel, { id: "p", open: true, hub: "unavailable", items: worldMod.buildWorld("hub_unavailable").attention, onClose: () => {} }));
  ok(/Current alerts can&#x27;t be confirmed/.test(panelDown) && !/Nothing needs action/.test(panelDown), "panel: hub unavailable is not an empty success");
  ok(/Last known, unresolved/.test(panelDown) && /Open at last contact/.test(panelDown), "panel: last known episode labelled as history");
  const panelCalm = html(h(ds.AttentionPanel, { id: "p", open: true, hub: "connected", items: worldMod.buildWorld("normal").attention, onClose: () => {} }));
  ok(/Nothing needs action right now\./.test(panelCalm) && /not a statement about plant health/.test(panelCalm), "panel: empty is about alert evidence, not plant health");
  const buttons = [...panelCalm.matchAll(/<button[^>]*>([^<]*)</g)].map((m) => m[1]);
  eq(buttons, ["Close"], "panel: no acknowledge, snooze, read or resolve control");
  ok(/Closed: rule disabled, not a recovery/.test(panelCalm) && /Recovered/.test(panelCalm), "panel: rule closure reads differently from recovery");
  ok(/<details class="ngds-attention__details">[\s\S]*Rule disabled\. This is not evidence that the condition recovered\./.test(panelCalm), "panel: closure explanation kept in the details");
  const panelAttn = html(h(ds.AttentionPanel, { id: "p", open: true, hub: "connected", items: worldMod.buildWorld("critical").attention, onClose: () => {} }));
  const overview = panelAttn.replace(/<details[\s\S]*?<\/details>/g, "");
  ok(/Reservoir pH A above critical limit/.test(overview) && /Strawberry Tower · Terrace Garden/.test(overview) && /Since 10:35 UTC/.test(overview) && /Show evidence/.test(overview), "panel overview: what, where, since when, evidence");
  ok(!/7\.42 · critical limit 7\.2|Reservoir Node · Reservoir pH A|above upper limit since 10:25/.test(overview), "panel overview: thresholds, provenance and full timestamps only in the details");
  ok(/7\.42 · critical limit 7\.2/.test(panelAttn) && /Terrace Garden · Strawberry Tower · Reservoir Node · Reservoir pH A/.test(panelAttn), "panel details: evidence and provenance kept");
  eq(count(panelAttn, '<details class="ngds-attention__details">'), worldMod.buildWorld("critical").attention.length, "panel: one details disclosure per episode");
  ok(panelAttn.indexOf("Needs action now") < panelAttn.indexOf("Recently closed"), "panel: current attention first");
  const panelGap = html(h(ds.AttentionPanel, { id: "p", open: true, hub: "connected", items: [], coverage: worldMod.buildWorld("missing").coverage, onClose: () => {} }));
  ok(/waiting for its first readings, so it can&#x27;t raise alerts yet/.test(panelGap), "panel: empty state states the monitoring gap");
  ok(/<section id="p"[^>]*hidden=""/.test(html(h(ds.AttentionPanel, { id: "p", open: false, hub: "connected", items: [], onClose: () => {} }))), "panel: closed panel stays addressable but hidden");

  const shell = html(h(ds.AppShell, {
    brandHref: "#/",
    dock: [{ id: "home", label: "Home", icon: null, href: "#/", current: true }, { id: "journal", label: "Journal", icon: null, unavailableNote: "arrives with P4" }],
    utility: null,
    children: "x",
  }));
  eq(count(shell, 'class="ngds-dock__button"'), 2, "dock renders both destinations");
  ok(/<a class="ngds-dock__button" href="#\/" aria-current="page">/.test(shell), "dock: working destination is a real link");
  ok(/<button type="button" class="ngds-dock__button" aria-disabled="true" data-unavailable="true">.*Journal.*arrives with P4/.test(shell), "dock: deferred destination is labelled, not a link");
  ok(/class="ngds-skip" href="#ngds-main"/.test(shell), "shell: skip link to main");
  ok(/<header class="ngds-shell__header"><a class="ngds-brand"[^]*?<\/a><div class="ngds-shell__track"><div class="ngds-shell__float">[^]*<\/header>/.test(html(h(ds.AppShell, { brandHref: "#/", dock: [], utility: h("div", { className: "ngds-capsule" }), overlay: h("section", { id: "p" }), children: "x" }))), "shell: capsule and overlay float in a layout-only layer inside the header landmark");

  const capsule = html(h(ds.UtilityCapsule, { hub: "unavailable", attention: { state: "unknown", label: "current assessment unavailable" }, panelId: "p", panelOpen: false, onBell: () => {}, theme: "dark", onTheme: () => {} }));
  ok(/Hub unavailable/.test(capsule) && /aria-label="Attention: current assessment unavailable"/.test(capsule) && /aria-expanded="false"/.test(capsule), "capsule: hub state as text, bell state in its name");
  ok(/<button type="button" class="ngds-capsule__hub" data-hub="unavailable" aria-expanded="false" aria-controls="[^"]+">/.test(capsule) && /Values shown are the last known state/.test(capsule), "capsule: connectivity is a control that discloses its details");
  ok(/aria-label="Switch to light theme"/.test(capsule), "capsule: theme control named by its action");

  const entry = html(h(ds.VisualAnchor, { name: "Terrace Garden", art: "garden_hydro", assessment: { state: "ok", reason: "r" }, size: "hero", href: "#/gardens/terrace", showAssessment: false }));
  ok(/<a class="ngds-anchor__hit" href="#\/gardens\/terrace" tabindex="-1" aria-hidden="true">/.test(entry), "anchor: art is a pointer-only duplicate entry");
  ok(/<a class="ngds-object-card__link" href="#\/gardens\/terrace">Terrace Garden<\/a>/.test(entry), "anchor: name is the accessible entry");
  ok(/ngds-anchor__aura/.test(entry) && !/No action needed/.test(entry), "anchor: aura kept, judgment shown in the copy column");

  const sysCard = worldMod.buildWorld("critical").systems.get("strawberry-tower").card;
  const rowCard = html(h(ds.ObjectCard, { object: sysCard, layout: "row" }));
  ok(/data-kind="system" data-layout="row"/.test(rowCard) && /Reservoir pH A/.test(rowCard) && /7\.42 · critical limit 7\.2/.test(rowCard), "System card: row layout with the episode's evidence");
  ok(/data-layout="stacked"/.test(html(h(ds.ObjectCard, { object: sysCard }))), "ObjectCard default stays the P1 stacked layout");
  const calmCard = html(h(ds.ObjectCard, { object: worldMod.buildWorld("normal").systems.get("strawberry-tower").card, layout: "row" }));
  ok(!/ngds-object-card__preview/.test(calmCard) && /3 nodes · 5 channels/.test(calmCard), "calm System card: facts and assessment, no picked reading");
  const opened = html(h(ds.MeasurementCard, { measurement: M("ph-a"), density: "compact", treatment: "instrument", openHref: "#/systems/strawberry-tower?tab=measurements&focus=ph-a" }));
  ok(/<a class="ngds-mc__expand ngds-mc__open" href="#\/systems\/strawberry-tower\?tab=measurements&amp;focus=ph-a" data-open-id="ph-a">/.test(opened) && /Open Reservoir pH A in Measurements/.test(opened), "Overview summary links to the channel's Focus");
  ok(!/ngds-mc__open/.test(html(h(ds.MeasurementCard, { measurement: M("ph-a"), density: "compact", treatment: "instrument" }))), "card without openHref unchanged");

  // Owner polish 4: Node Overview facts — everyday facts first, diagnostics on request.
  for (const scenario of ["attention", "hub_unavailable", "missing"]) {
    const w = worldMod.buildWorld(scenario);
    for (const node of w.nodes.values()) {
      const { facts, summary, details } = node.facts;
      eq([...summary, ...details].map((f) => `${f.label}=${f.value}`).sort(), facts.map((f) => `${f.label}=${f.value}`).sort(), `[${scenario}] ${node.id}: every fact and value kept across the split`);
      eq(summary.map((f) => f.label), ["Connectivity", "Last contact", "Power policy"], `[${scenario}] ${node.id}: connectivity, last contact and power stay visible`);
      ok(["Board", "Wi-Fi signal", "Firmware", "Node ID"].every((l) => details.some((f) => f.label === l)), `[${scenario}] ${node.id}: diagnostics under Technical details`);
    }
  }
  ok(worldMod.isSummaryFact({ label: "Firmware", value: "update failed", actionable: true }) && !worldMod.isSummaryFact({ label: "Firmware", value: "0.2.2" }), "an actionable technical problem is never placed behind the disclosure");
  const unknownNode = worldMod.buildWorld("hub_unavailable").nodes.get("reservoir-node").facts;
  const factsHtml = html(h(ds.TechnicalFacts, { title: "T", facts: unknownNode.summary, details: unknownNode.details }));
  ok(/<details class="ngds-facts__details"><summary>Technical details<\/summary>/.test(factsHtml) && !/<details[^>]* open/.test(factsHtml), "Technical details collapsed by default");
  ok(factsHtml.indexOf("Unknown (hub unavailable)") < factsHtml.indexOf("<details") && factsHtml.indexOf("Wi-Fi signal") > factsHtml.indexOf("<details"), "uncertainty kept: connectivity unknown visible, signal unknown in the details");
  ok(!/ngds-facts__details/.test(html(h(ds.TechnicalFacts, { title: "T", facts: unknownNode.facts }))), "TechnicalFacts without details unchanged (P1)");

  const travel = html(h(ds.SchematicArt, { art: "node", signal: "travel" }));
  ok(/class="ngds-circuit" data-signal="travel" aria-hidden="true"/.test(travel), "circuit overlay on a sensor board");
  ok(!/ngds-circuit/.test(html(h(ds.SchematicArt, { art: "node" }))), "no circuit without a Living Circuit state");
  ok(!/ngds-circuit/.test(html(h(ds.SchematicArt, { art: "node_camera", signal: "travel" }))), "no GPIO path drawn on a camera board");

  const terrace = worldMod.gardenOf(W, "terrace");
  const { groups, measurements } = worldMod.gardenBoard(W, terrace);
  const grouped = html(h(ds.MeasurementBoard, { label: "Terrace", measurements, groups, filters: true, compare: true, headingLevel: 2 }));
  eq([...grouped.matchAll(/class="ngds-board__group-title">([^<]+)</g)].map((m) => m[1]), ["Strawberry Tower", "NFT Lettuce", "Direct garden nodes"], "board: grouped by System, then direct nodes");
  ok(/role="group" aria-label="Filter Terrace"/.test(grouped), "board: filters offered on a large board");
  eq(count(grouped, 'class="ngds-mc__expand"'), measurements.length, "board: one card per channel, nothing merged");
  const filtered = html(h(ds.MeasurementBoard, { label: "T", measurements, filters: true, view: { quantity: "ph" } }));
  eq(count(filtered, 'class="ngds-mc__expand"'), 3, "board: quantity filter keeps the three pH channels");
  const actionOnly = html(h(ds.MeasurementBoard, { label: "T", measurements, filters: true, view: { needsAction: true } }));
  eq(count(actionOnly, 'class="ngds-mc__expand"'), 1, "board: needs-action filter uses the supplied judgment");
  const none = html(h(ds.MeasurementBoard, { label: "T", measurements: measurements.slice(0, 5), filters: true, view: { quantity: "humidity" } }));
  ok(/No channels match these filters/.test(none), "board: filtered empty is explicit");
  const p1Default = html(h(ds.MeasurementBoard, { label: "T", measurements }));
  ok(!/ngds-board__filters|ngds-board__group/.test(p1Default), "board: P1 default (no groups, no filters) unchanged");

  const focus = html(h(ds.MeasurementBoard, { label: "T", measurements, compare: true, view: { focusId: "ph-a" } }));
  ok(/data-focus-id="ph-a"/.test(focus) && /Compare with/.test(focus) && /Choose a second channel/.test(focus), "Focus offers an explicit second channel");
  ok(!/Export|Pin/.test(focus), "no unsupported export or pin");
  const noCompare = html(h(ds.MeasurementBoard, { label: "T", measurements, view: { focusId: "ph-a", compareId: "ph-b" } }));
  ok(!/ngds-compare-chart/.test(noCompare), "Compare only where the board offers it");
  const cmp = html(h(ds.MeasurementBoard, { label: "T", measurements, compare: true, timeZone: "UTC", view: { focusId: "ph-a", compareId: "ec-tower" } }));
  ok(/data-axes="separate"/.test(cmp) && /EC: dashed line, left axis/.test(cmp) && /Reservoir pH A: solid line, right axis/.test(cmp), "Compare: EC left, pH right, series by line pattern");
  eq(count(cmp, 'class="ngds-compare__slot"'), 2, "Compare: two independent, named channel slots");
  ok(!/class="ngds-mc"/.test(cmp), "Compare: compact header instead of two expanded cards");
  eq([count(cmp, "Source: </span>"), count(cmp, "Freshness: </span>"), count(cmp, 'class="ngds-status"')], [2, 2, 2], "Compare header: source, freshness and assessment for each channel");
  ok(/data-y-axes="2"/.test(cmp) && /on the left axis and pH on the right axis/.test(cmp), "Compare: two drawn axes described as two");
  ok(/<td>10:20<\/td><td>No sample<\/td><td>1\.43 mS\/cm<\/td>/.test(cmp), "Compare table: gap stays a gap at its real timestamp");
  ok(/no correlation or cause is implied/.test(cmp), "Compare: no causal conclusion");
  const self = html(h(ds.MeasurementBoard, { label: "T", measurements, compare: true, view: { focusId: "ph-a", compareId: "ph-a" } }));
  ok(!/ngds-compare-chart/.test(self), "Compare requires two distinct channels");

  // Review finding 4: numeric history survives whichever channel is chosen
  // first; a channel without numeric history is named as not drawn.
  for (const [a, b] of [["water-level", "ph-a"], ["ph-a", "water-level"]]) {
    const out = html(h(ds.CompareChart, { first: M(a), second: M(b), timeZone: "UTC" }));
    ok(/class="ngds-chart"/.test(out) && !/No interpreted history to compare/.test(out), `Compare ${a} → ${b}: chart kept for the numeric channel`);
    ok(/Reservoir low-water switch: no numeric history, not drawn/.test(out) && /low-water switch has no numeric history here, so it is not drawn/.test(out), `Compare ${a} → ${b}: switch named as not drawn`);
    const line = a === "ph-a" ? "solid line" : "dashed line";
    ok(new RegExp(`Reservoir pH A: ${line}, (left|right) axis`).test(out), `Compare ${a} → ${b}: pH keeps its selection-order identity (${line})`);
    const row = (t, v) => new RegExp(`<td>${t}</td>${a === "ph-a" ? `<td>${v}</td><td>—</td>` : `<td>—</td><td>${v}</td>`}`);
    ok(row("10:10", "6\\.33").test(out) && row("10:20", "No sample").test(out), `Compare ${a} → ${b}: real timestamps and the gap kept`);
  }
  const cmpSwitch = html(h(ds.MeasurementBoard, { label: "T", measurements, compare: true, view: { focusId: "water-level", compareId: "ph-a" } }));
  ok(/no numeric history, not drawn/.test(cmpSwitch) && count(cmpSwitch, 'class="ngds-compare__slot"') === 2, "Compare slot names the channel without a line");
  ok(/data-y-axes="1"/.test(cmpSwitch) && /, one pH axis on the (left|right)/.test(cmpSwitch) && !/on the left axis and/.test(cmpSwitch), "Compare: accessible name describes the single drawn axis (Codex note)");
  ok(/only Reservoir pH A has numeric history, so one axis is shown/.test(cmpSwitch) && !/separate axes, each labelled/.test(cmpSwitch), "Compare: helper text describes the single drawn axis");
  ok(/class="ngds-focus__title" tabindex="-1"/.test(focus), "Focus title can receive evidence focus");

  const mw = worldMod.buildWorld("missing");
  const hist = html(h(ds.CompareChart, { first: mw.measurements.get("ph-a"), second: mw.measurements.get("ph-b"), timeZone: "UTC" }));
  ok(/<td>07:35<\/td><td>6\.12<\/td><td>—<\/td>/.test(hist) && /<td>10:35<\/td><td>—<\/td><td>6\.18<\/td>/.test(hist), "historical window kept at its own timestamps, nothing aligned");
  ok(/do not overlap in time/.test(hist), "disjoint windows are stated");
}

/* ---------- 4. Isolation ---------- */
{
  const dailyDir = path.join(root, "reference/daily");
  const files = (await readdir(dailyDir)).filter((f) => /\.(ts|tsx)$/.test(f));
  const source = (await Promise.all(files.map((f) => readFile(path.join(dailyDir, f), "utf8")))).join("\n");
  ok(!/\bfetch\(|\/api\/|WebSocket|useQuery|XMLHttpRequest|localStorage/.test(source), "daily reference performs no data access or persistence");
  // Owner polish 2–3: no extra dock bar; object and breadcrumb links without
  // a permanent underline; inline text links keep theirs.
  const layoutCss = await readFile(path.join(root, "src/design-system/layout/layout.css"), "utf8");
  const productCss = await readFile(path.join(root, "src/design-system/product/product.css"), "utf8");
  const dailyCss = await readFile(path.join(root, "reference/daily/daily.css"), "utf8");
  ok(!/ngds-dock__button\[aria-current="page"\]::after/.test(layoutCss), "dock: no active bar besides the selected circle");
  ok(/\.ngds-object-card__link \{[^}]*text-decoration-line: none/.test(productCss) && /\.ngds-crumbs a \{[^}]*text-decoration-line: none/.test(layoutCss), "object names and breadcrumbs: no permanent underline");
  ok(/\.ngds-object-card__link:is\(:hover, :focus-visible\) \{ text-decoration-line: underline/.test(productCss) && /\.ngds-crumbs a:is\(:hover, :focus-visible\)/.test(layoutCss), "hover and focus still underline");
  ok(/\.ref-link \{[^}]*text-decoration: underline/.test(dailyCss) && /\.ngds-attention__link \{[^}]*text-decoration: underline/.test(layoutCss), "inline text links keep their underline");
  ok(/\.ngds-shell__header \{\n    position: static;/.test(layoutCss) && !/\.ngds-shell__header \{[^}]*background: var\(--bg-app\)/.test(layoutCss) && /\.ngds-shell__header\[data-hidden\] \.ngds-capsule \{[^}]*opacity: 0;[^}]*pointer-events: none;/.test(layoutCss), "mobile: brand row in flow without a full-width background; only the capsule fades");

  // Presentation components carry no configured object names (owner revision 3).
  for (const rel of ["src/design-system/layout/LivingWelcome.tsx", "src/design-system/layout/AttentionPanel.tsx", "src/design-system/layout/AppShell.tsx", "src/design-system/product/language.ts", "src/design-system/product/CompareChart.tsx", "reference/daily/pages.tsx"]) {
    const code = (await readFile(path.join(root, rel), "utf8")).replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
    ok(!/Terrace|Backyard|Strawberry|Raised Bed|Reservoir|NFT Lettuce/.test(code), `${rel}: no hardcoded Garden, System or channel names`);
  }
}

console.log(`PASS test-ds-v2-daily (${checks} checks; ${worldMod.WORLD_SCENARIOS.length} world scenarios)`);
