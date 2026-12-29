/**
 * Design System v2 — P4.0/P4.1 Management foundation and Hardware
 * Workshop, P4.2 Firmware & OTA: regression contract.
 *
 * Runs without a browser (CI), on the real modules:
 *  1. Fixture authority: for every seed and every hub condition, the
 *     reference's Fleet answer is exactly what the real hub serves for
 *     that seed (fleet-hub.json, written by
 *     hub/tests/test_alpha_p4_reference_fixtures.py), including the
 *     `?attention=true` filter, counts and the hub's stable order.
 *  2. Lifecycle: a node the P3 flow sets up is answered from the hub's
 *     own templates at every stage, and a seeded node that changes is
 *     no longer answered from its stale seed item.
 *  3. Workshop presentation (UX W08.1, FLEET_CONTRACT.md §9–§10, §25,
 *     §30): sections only from the hub, no severity sort, quiet nodes
 *     silent, evidence tab only where it exists, grouping and sorting
 *     stable, Technical grouping does not move cards on live change,
 *     search and attention filters.
 *  4. Markup: HardwareCard (one DOM for Gallery and List) carries no assessment and no aura; the page
 *     renders loading, empty, historical and failed states truthfully.
 *  5. Isolation: the management reference performs no data access, the
 *     P2/P3 hooks stay inert without it.
 *  6. Firmware & OTA (P4.2, UX W08.2, T16): every OTA answer is the hub's
 *     (ota-hub.json, hub/tests/test_alpha_p4_ota_fixtures.py) rebound only;
 *     groups from the hub's eligibility; selection explicit, revalidated,
 *     never extended, 1–64; the SHA the review shows is the SHA sent and
 *     answered; one key per confirmation, the same key on retry (replayed),
 *     conflicts refused whole; every outcome in the OperationStage
 *     composition, no percentage or ETA, success only from `succeeded`,
 *     unknown blocks; recovery only where the read model authorises it;
 *     closed gate and missing firmware; reload and hub loss re-enter from
 *     the hub; OperationStage is presentation only (D-3).
 * Browser journeys are in scripts/ds-v2-manage-evidence.mjs and
 * scripts/ds-v2-manage-p42-evidence.mjs (not CI).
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
let checks = 0;
const ok = (cond, msg) => { assert.ok(cond, msg); checks += 1; };
const eq = (a, b, msg) => { assert.deepEqual(a, b, msg); checks += 1; };

// One module graph for everything, so the P3 hub singleton is shared.
const all = await importModule("./manage-contract-entry.ts");
const { ds, p3, manageHub, fleet, workshop, seeds, installWorld, world: worldMod, router, screens, resetWorkshopMemory, preferences, DOCK_LABEL_SHOW_MS, DOCK_LABEL_FADE_MS } = all;
const hubJson = JSON.parse(await readFile(path.join(root, "reference/manage/fixtures/fleet-hub.json"), "utf8"));
const seedFile = JSON.parse(await readFile(path.join(root, "reference/manage/fixtures/workshop-seeds.json"), "utf8"));

const CONDITIONS = [
  { measurements: "available", artifact: "present" },
  { measurements: "unavailable", artifact: "present" },
  { measurements: "available", artifact: "absent" },
  { measurements: "unavailable", artifact: "absent" },
];

/** A fresh fixture hub for a Workshop scenario, as ManageExperience prepares it. */
function start(scenario, apply = "immediate") {
  p3.reset({ hardware: "hub_usb", apply, installation: "first_run", camera: "ready", seed: seeds.hubSeedOf(scenario) });
  manageHub.setAnswers("prompt");
  manageHub.setEvidence(CONDITIONS[0]);
  manageHub.start(scenario);
  return manageHub.get().initial;
}
const compose = (scenario, evidence, attention = false) =>
  fleet.composeFleet({ state: p3.get(), scenario, evidence, initial: manageHub.get().initial, attention });
const worldOf = (seedId) => worldMod.withRuntime(installWorld.buildInstallWorld(p3.get()), p3.get(), seeds.runtimeOf(seedId), manageHub.get().initial);
const ctxOf = (seedId, generatedAt) => ({ state: p3.get(), world: worldOf(seedId), generatedAt, firmwareOf: (id) => seeds.runtimeOf(seedId).get(id)?.firmwareVersion ?? null });

/* ---------- 1. Fixture authority ---------- */
{
  eq(Object.keys(hubJson.responses).sort(), seedFile.seeds.map((x) => x.id).sort(), "every seed has hub answers");
  for (const scenario of seeds.WORKSHOP_SCENARIOS.filter((s) => !("setup" in s))) {
    start(scenario.id);
    for (const evidence of CONDITIONS) {
      const key = fleet.conditionKey(evidence);
      const full = compose(scenario.id, evidence);
      eq(full.gaps, [], `${scenario.id} ${key}: no node without a hub answer`);
      eq(full.response, hubJson.responses[scenario.seed][key], `${scenario.id} ${key}: the Fleet answer is the hub's`);
      eq(compose(scenario.id, evidence, true).response, hubJson.attention[scenario.seed][key], `${scenario.id} ${key}: ?attention=true is the hub's filter`);
      eq(fleet.hubOrder(full.response.items).map((i) => i.node_id), full.response.items.map((i) => i.node_id), `${scenario.id} ${key}: reference order is the hub's sort key`);
    }
  }
  // Scenario meaning (the binding test checks the same on the hub side).
  start("household");
  const hh = compose("household", CONDITIONS[0]).response;
  eq(hh.counts, { setup: 1, operational: 8, needs_attention: 3 }, "household: one setup, eight operational, three need attention");
  const byId = new Map(hh.items.map((i) => [i.node_id, i]));
  eq(byId.get("71E4C9").technical_context.connectivity_status, "offline", "Climate Node is offline");
  ok(byId.get("71E4C9").operator.needs_attention, "an offline node needs attention");
  eq(byId.get("5C02B7").operator.primary_reason?.code, "firmware_outdated", "NFT Node runs older firmware");
  eq(byId.get("90724A").operator.primary_reason?.code, "config_rejected", "pH Node B rejected its configuration");
  eq(byId.get("90723C").operator.primary_reason, null, "Reservoir Node is quiet");
  eq(byId.get("5E19C0").section, "setup", "the discovered node is a setup item");
  eq(byId.get("5E19C0").technical_context.connectivity_status, null, "setup items carry no connectivity status (§8)");
  start("fleet40");
  const f40 = compose("fleet40", CONDITIONS[0]).response;
  eq([f40.counts.setup, f40.counts.operational], [2, 38], "fleet40: two setup items, 38 operational");
  start("empty");
  eq(compose("empty", CONDITIONS[0]).response.items, [], "empty: no items");
  start("household");
  const absent = compose("household", CONDITIONS[2]).response;
  ok(absent.items.every((i) => i.operator?.primary_reason?.code !== "firmware_outdated"), "without a hub artifact no node is called outdated");
  const unavailable = compose("household", CONDITIONS[1]).response;
  ok(unavailable.evidence.measurements === "unavailable", "telemetry degradation is stated by the hub");
}

/* ---------- 2. Lifecycle from hub templates ---------- */
{
  const stagesOf = (scenario, apply) => {
    start(scenario, apply);
    const stages = [];
    let lastSig = null;
    for (let i = 0; i < 12; i += 1) {
      const { response, gaps } = compose(scenario, CONDITIONS[0]);
      eq(gaps, [], `${scenario} step ${i}: every node answered`);
      const item = response.items.find((x) => x.node_id === "C4B7E2");
      const key = item ? `${item.section}:${item.section === "setup" ? item.setup.stage : item.operator.primary_reason?.code ?? "quiet"}` : "absent";
      // The page asks again only when a node's signature changes (Workshop `relevance`), so every new stage must change it.
      const sig = fleet.signatureOf(p3.get(), "C4B7E2");
      if (stages.at(-1) !== key) {
        if (stages.length) ok(sig !== lastSig, `${scenario}: the stage ${key} changes the node's signature, so the Workshop asks again`);
        stages.push(key);
      }
      lastSig = sig;
      // "Next hub response", as the reference band steps it.
      Object.keys(p3.get().operations).forEach((id) => p3.advance(id));
      p3.tick();
    }
    return stages;
  };
  const running = stagesOf("setup_running");
  ok(running.length >= 3, `setup_running moves through stages: ${running.join(" → ")}`);
  ok(running[0].startsWith("setup:") && running.at(-1).startsWith("operational:"), "a delayed setup ends operational");
  const rejected = stagesOf("setup_rejected");
  ok(rejected.at(-1).startsWith("setup:"), `a rejected setup stays in setup: ${rejected.join(" → ")}`);
  const last = compose("setup_rejected", CONDITIONS[0]).response.items.find((x) => x.node_id === "C4B7E2");
  eq(fleet.lifecycleOf(p3.get(), "C4B7E2"), "setup:config_rejected", "the rejected setup is the hub's config_rejected template");
  ok(last && last.section === "setup", "rejected setup is still listed as setup");

  // A seeded node that changes is answered from templates, not from its stale seed item.
  start("household");
  const before = compose("household", CONDITIONS[0]).response.items.find((x) => x.node_id === "5E19C0");
  p3.submitConfig({
    nodeId: "5E19C0",
    requestKey: "contract-1",
    metadata: { name: "Shed Node", gardenId: "backyard", systemId: null },
    sensors: null,
    camera: null,
  });
  const after = compose("household", CONDITIONS[0]).response.items.find((x) => x.node_id === "5E19C0");
  ok(fleet.signatureOf(p3.get(), "5E19C0") !== manageHub.get().initial.get("5E19C0"), "a setup changes the node's signature");
  ok(after && before && JSON.stringify(after) !== JSON.stringify(before), "a changed node is answered anew");
  eq(after?.identity.display_name, "Shed Node", "the answer carries the saved name");
}

/* ---------- 3. Workshop presentation ---------- */
{
  start("household");
  const res = compose("household", CONDITIONS[0]).response;
  const ctx = ctxOf("household", res.generated_at);
  const a = workshop.arrange(res.items, workshop.DEFAULT_VIEW, ctx);
  eq(a.setup.map((c) => c.id), res.items.filter((i) => i.section === "setup").map((i) => i.node_id), "setup cards are the hub's setup section");
  eq(a.groups.flatMap((g) => g.cards.map((c) => c.id)), res.items.filter((i) => i.section === "operational").map((i) => i.node_id), "default view keeps the hub's order (never severity)");
  for (const card of a.groups.flatMap((g) => g.cards)) {
    const item = res.items.find((i) => i.node_id === card.id);
    const reason = item.operator.primary_reason;
    if (!reason) eq([card.status.text, card.status.symbol, card.status.tone], ["Connected", "check", "ok"], `${card.id}: no reason and online: "Connected" with the check`);
    else eq(card.status.text, reason.title, `${card.id}: the status words are the hub's reason`);
    eq(card.status.more, item.operator.secondary_reasons.length, `${card.id}: further reasons are counted`);
    eq(card.attention, item.operator.needs_attention, `${card.id}: attention is the hub's flag`);
    ok(card.action.kind === "open" && card.action.href.startsWith("#/nodes/"), `${card.id}: opens the existing Node Detail`);
  }
  const byId = (arr, id) => arr.groups.flatMap((g) => g.cards).find((c) => c.id === id);
  const climate = byId(a, "71E4C9");
  eq([climate.contact, climate.power, climate.garden, climate.place, climate.firmware, climate.board], ["Last seen 3 h ago", "Battery · 64%", "Terrace Garden", "Garden-wide", "0.2.3", "FireBeetle 2 ESP32-E · DFRobot"], "list facts: contact against the hub's answer time, power, placement, firmware, board");
  eq([byId(a, "90723C").place, byId(a, "5C02B7").firmware], ["Strawberry Tower", "0.2.2"], "System placement and the node's own firmware version");
  const camera = res.items.find((i) => i.node_id === "C4A012");
  eq(workshop.evidenceTab({ ...camera, operator: { ...camera.operator, primary_reason: { ...(camera.operator.primary_reason ?? {}), evidence_tab: "readings" } } }, ctx.world), undefined, "a camera-only node is never sent to a Measurements tab it lacks (O04, §25)");
  const ph = res.items.find((i) => i.node_id === "90724A");
  eq(workshop.evidenceTab(ph, ctx.world), "configuration", "a rejected configuration opens Configuration");
  eq([a.setup[0].action.kind, a.setup[0].setupKind], ["continue", "pending"], "a discovered node is a pending setup that continues in P3");

  // Status anchor: the hub's precedence and severity, over every answer the fixtures hold.
  const TONE = { error: "error", warning: "warning", info: "info" };
  const UNKNOWN = new Set(["connectivity_unknown", "firmware_unknown", "applied_coverage_unknown", "assessment_unavailable"]);
  let mapped = 0;
  const items = [
    ...Object.values(hubJson.responses).flatMap((s) => Object.values(s).flatMap((r) => r.items)),
    ...Object.values(hubJson.templates).flatMap((c) => Object.values(c).map((t) => ({ ...t, node_id: "T", technical_context: { connectivity_status: "online", expected_contact: t.expected_contact } }))),
  ];
  for (const item of items) {
    if (item.section === "setup") {
      const s = workshop.setupStatus(item);
      const want = { config_sending: "working", config_awaiting_confirmation: "working", config_rejected: "alert" }[item.setup.stage] ?? "pending";
      if (s.symbol !== want || s.text !== item.setup.title) eq([s.symbol, s.text], [want, item.setup.title], `setup ${item.setup.stage}: symbol and the hub's title`);
      if (s.symbol === "check" || s.tone === "ok") ok(false, `setup ${item.setup.stage} is never shown as confirmed`);
    } else {
      const s = workshop.operationalStatus(item);
      const r = item.operator.primary_reason;
      const tone = r ? (UNKNOWN.has(r.code) && r.severity === "info" ? "neutral" : TONE[r.severity]) : item.technical_context.connectivity_status === "online" ? "ok" : "neutral";
      if (s.tone !== tone) eq(s.tone, tone, `${item.node_id} ${r?.code}: tone follows the hub's severity`);
      if (s.symbol === "check" && (r || item.operator.needs_attention)) ok(false, `${item.node_id}: a green check only without any reason`);
      if (r && UNKNOWN.has(r.code) && s.symbol !== "unknown") ok(false, `${item.node_id} ${r.code}: unknown evidence shows the question mark`);
      const h = workshop.historicalStatus(s);
      if (h.symbol !== "history" || h.tone !== "neutral" || !h.text.startsWith("Last known: ")) ok(false, "historical status is always last known, never current");
    }
    mapped += 1;
  }
  const anyQuiet = res.items.find((i) => i.section === "operational" && !i.operator.primary_reason);
  for (const conn of ["stale", "offline", "unknown", null]) {
    const s = workshop.operationalStatus({ ...anyQuiet, technical_context: { ...anyQuiet.technical_context, connectivity_status: conn } });
    eq([s.symbol, s.tone, s.text], ["unknown", "neutral", "No reported deviation"], `no reason but connectivity ${conn}: no green check, no claim`);
  }
  ok(mapped === items.length && mapped >= 280, `status mapping checked for ${mapped} hub items (every scenario, condition and template)`);
  checks += mapped;

  // Edge cases: long names, missing facts, several issues, two pending setups.
  start("edge");
  const edge = compose("edge", CONDITIONS[0]).response;
  const ea = workshop.arrange(edge.items, workshop.DEFAULT_VIEW, { ...ctxOf("edge", edge.generated_at), firmwareOf: (id) => seeds.runtimeOf("edge").get(id)?.firmwareVersion ?? null });
  eq(byId(ea, "E10001").name, "Greenhouse North Wall Nutrient Reservoir Monitor", "a long name is kept whole");
  eq([byId(ea, "E10002").firmware, byId(ea, "E10002").status.symbol], [null, "unknown"], "missing firmware is said as missing (Not reported), with the hub's unknown reason");
  eq(byId(ea, "E10003").power, "Battery", "a battery without a reported level shows no invented percentage");
  eq([byId(ea, "E10004").status.text, byId(ea, "E10004").status.tone, byId(ea, "E10004").status.more], ["No contact", "error", 2], "several issues: the hub's primary reason plus a count");
  eq([byId(ea, "E10005").status.symbol, byId(ea, "E10005").status.tone], ["unknown", "neutral"], "unknown connectivity: neutral question mark");
  eq(ea.setup.map((c) => [c.id, c.setupKind, c.action.label]), [["E10007", "pending", "Resume setup"], ["E10006", "pending", "Continue setup"]], "two pending setups, each with its own action");

  // Setup continuation words: singular/plural, kinds told apart, never reassuring about a failure.
  const named = (n) => Array.from({ length: n }, (_, i) => ({ name: `Node ${i}`, setupDetail: "The Node refused the configuration it was sent." }));
  eq(workshop.continuationCopy("pending", named(1), false), { title: "Let's finish setting up.", lead: "1 node is waiting for you." }, "one pending node");
  eq(workshop.continuationCopy("pending", named(2), false).lead, "2 nodes are waiting for you. Choose one to continue.", "several pending nodes: the person chooses");
  const rej = workshop.continuationCopy("rejected", named(1), false);
  ok(/wasn't set up/.test(rej.title) && rej.lead === "The Node refused the configuration it was sent." && !/finish|success|ready|all set|nothing else/i.test(rej.title + rej.lead), "a rejected setup is said as rejected, with the hub's words only");
  ok(/^Setting up /.test(workshop.continuationCopy("running", named(1), false).title), "a running setup is said as running");
  ok(/unknown/.test(workshop.continuationCopy("running", named(1), true).title) && /isn't known/.test(workshop.continuationCopy("pending", named(2), true).lead), "hub unavailable: the setup outcome is unknown, not assumed");

  // Small: no setup section.
  start("small");
  const small = compose("small", CONDITIONS[0]).response;
  eq(workshop.arrange(small.items, workshop.DEFAULT_VIEW, ctxOf("small", small.generated_at)).setup, [], "no setup section when the hub lists none");

  // Grouping and sorting are stable and independent.
  start("fleet40");
  const big = compose("fleet40", CONDITIONS[0]).response;
  const bctx = ctxOf("fleet40", big.generated_at);
  for (const groupBy of ["none", "garden", "system", "technical"]) {
    for (const sortBy of ["name", "placement"]) {
      const view = { ...workshop.DEFAULT_VIEW, groupBy, sortBy };
      const one = workshop.arrange(big.items, view, bctx, workshop.technicalSnapshot(big.items));
      const two = workshop.arrange([...big.items].reverse().reverse(), view, bctx, workshop.technicalSnapshot(big.items));
      eq(one, two, `${groupBy}/${sortBy}: deterministic`);
      eq(one.groups.flatMap((g) => g.cards).length, 38, `${groupBy}/${sortBy}: every operational node shown once`);
      eq(new Set(one.groups.flatMap((g) => g.cards.map((c) => c.id))).size, 38, `${groupBy}/${sortBy}: no duplicates`);
      if (groupBy === "none" && sortBy === "name") eq(one.groups.flatMap((g) => g.cards.map((c) => c.id)), big.items.filter((i) => i.section === "operational").map((i) => i.node_id), "Name sort is the hub order");
    }
  }
  const tech = workshop.arrange(big.items, { ...workshop.DEFAULT_VIEW, groupBy: "technical" }, bctx, workshop.technicalSnapshot(big.items));
  eq(tech.groups.map((g) => g.label), ["Needs technical attention", "For information", "No reported deviation"].filter((l) => tech.groups.some((g) => g.label === l)), "technical groups in a fixed order");

  // A live status change under Technical grouping updates in place and is announced, never moved.
  const snapshot = workshop.technicalSnapshot(big.items);
  const quiet = big.items.find((i) => i.section === "operational" && workshop.technicalGroupOf(i) === "quiet");
  const flipped = big.items.map((i) => (i.node_id === quiet.node_id ? { ...i, operator: { ...i.operator, needs_attention: true, primary_reason: hubJson.responses.household[fleet.conditionKey(CONDITIONS[0])].items.find((x) => x.node_id === "71E4C9").operator.primary_reason } } : i));
  const held = workshop.arrange(flipped, { ...workshop.DEFAULT_VIEW, groupBy: "technical" }, bctx, snapshot);
  const groupOf = (arr, id) => arr.groups.find((g) => g.cards.some((c) => c.id === id))?.label;
  eq(groupOf(held, quiet.node_id), "No reported deviation", "the changed node stays where the person grouped it");
  eq(held.groups.flatMap((g) => g.cards).find((c) => c.id === quiet.node_id).status.text, "No contact", "its card shows the new reason in place");
  eq(held.moved, [quiet.node_id], "the change is announced for regrouping");
  const regrouped = workshop.arrange(flipped, { ...workshop.DEFAULT_VIEW, groupBy: "technical" }, bctx, workshop.technicalSnapshot(flipped));
  eq(groupOf(regrouped, quiet.node_id), "Needs technical attention", "Regroup moves it");
  eq(regrouped.moved, [], "nothing pending after regrouping");
  const flat = workshop.arrange(flipped, workshop.DEFAULT_VIEW, bctx);
  eq(flat.groups.flatMap((g) => g.cards.map((c) => c.id)), workshop.arrange(big.items, workshop.DEFAULT_VIEW, bctx).groups.flatMap((g) => g.cards.map((c) => c.id)), "a status change never reorders the default view");

  // Search (presentation filter) and the counts.
  const searched = workshop.arrange(big.items, { ...workshop.DEFAULT_VIEW, search: "6a9e01" }, bctx);
  eq([searched.setup.map((c) => c.id), searched.groups.flatMap((g) => g.cards).length, searched.shown], [["6A9E01"], 0, 1], "search finds a node by its id");
  const none = workshop.arrange(big.items, { ...workshop.DEFAULT_VIEW, search: "zzzz-no-such-node" }, bctx);
  eq([none.setup.length, none.shown, none.total], [0, 0, 38], "a search without matches keeps the total");
  ok(/38/.test(workshop.countsLine(big.counts)) && /2/.test(workshop.countsLine(big.counts)), `counts line states the hub counts: ${workshop.countsLine(big.counts)}`);
}

/* ---------- 4. Markup ---------- */
{
  const status = { tone: "error", symbol: "alert", text: "No contact", more: 1 };
  const card = { id: "71E4C9", name: "Climate Node", art: "node_board", garden: "Terrace Garden", place: "Garden-wide", status, firmware: "0.2.3", power: "Battery · 64%", contact: "Last seen 3 h ago", model: "FireBeetle" };
  const g = html(h(ds.HardwareCard, { card, href: "#/nodes/71e4c9", layout: "gallery" }));
  const l = html(h(ds.HardwareCard, { card, href: "#/nodes/71e4c9", layout: "list" }));
  eq(g.replace('data-layout="gallery"', ""), l.replace('data-layout="list"', ""), "HardwareCard: one DOM for both layouts (focus and identity survive a switch)");
  ok(!/ngds-assessment|aura|ngds-object-card/.test(l), "HardwareCard: no assessment, no aura");
  ok(l.includes('data-tone="error"') && l.includes('data-symbol="alert"') && l.includes("No contact") && l.includes('href="#/nodes/71e4c9"'), "HardwareCard: the status anchor, its words and one target");
  ok(/\+1 issue/.test(l) && /and 1 more technical reason/.test(l), "HardwareCard: further issues are counted, visibly and for assistive technology");
  eq((l.match(/<a /g) ?? []).length, 1, "HardwareCard: a single link");
  ok(/Firmware<\/dt><dd>0\.2\.3/.test(l) && /Power<\/dt><dd>Battery · 64%/.test(l) && /Last seen 3 h ago/.test(l) && /FireBeetle/.test(l), "HardwareCard: firmware, power, last contact and board");
  const missing = html(h(ds.HardwareCard, { card: { ...card, firmware: null, power: null }, href: "#/x", layout: "list" }));
  eq((missing.match(/data-missing="true">Not reported/g) ?? []).length, 2, "HardwareCard: missing facts are said as not reported");
  ok(!/ngds-hwstatus__spin/.test(l) && /ngds-hwstatus__spin/.test(html(h(ds.HardwareStatusAnchor, { art: "node_board", status: { tone: "operation", symbol: "working" } }))), "only a running operation moves");
  ok(/aria-hidden="true"/.test(html(h(ds.HardwareStatusAnchor, { art: "node_board", status: { tone: "ok", symbol: "check" } }))), "the anchor is decorative; the words carry the status");

  const page = (scenario, prep) => {
    start(scenario);
    resetWorkshopMemory();
    prep?.();
    const s = p3.get();
    const args = { location: router.parseHash("#/hardware", { firstJourney: true }), state: s, world: worldOf(seeds.workshopScenario(scenario).seed), continueSetup: () => {}, addNode: () => {} };
    return html(h(screens.WorkshopPage, { args }));
  };
  const loading = page("household");
  ok(/aria-busy="true"|Loading|Asking your hub/i.test(loading), "before the hub answers: loading, no invented cards");
  ok(!/data-node=/.test(loading), "loading shows no node cards");
  const answered = page("household", () => manageHub.request(false));
  ok(/data-node="71E4C9"/.test(answered) && /Let&#x27;s finish setting up\./.test(answered) && /1 node is waiting for you\./.test(answered) && /Continue setup/.test(answered), "answered: the friendly setup continuation and the node cards");
  ok(/ref-workshop__grid" data-layout="gallery"/.test(answered), "Gallery is the default layout");
  ok(/aria-pressed="true" aria-label="Gallery view"/.test(answered) && /aria-pressed="false" aria-label="List view"/.test(answered), "the layout switch states which view is on");
  ok(/Add node/.test(answered) && />8 nodes</.test(answered) && /aria-pressed="false"[^>]*>3 need attention/.test(answered), "header: Add node, the count and the hub's attention count as a quick filter");
  ok(/href="#\/hardware\/firmware"[^>]*>Firmware</.test(answered) && !/next P4 step|arrives in/i.test(answered), "Firmware is its own destination; no development notes on the Nodes page");
  ok(/aria-expanded="false" aria-controls="hw-filters"/.test(answered) && !/id="hw-filters"/.test(answered), "grouping, sorting and filters sit behind the filter control");
  const edgePage = page("edge", () => manageHub.request(false));
  ok(/2 nodes are waiting for you\. Choose one to continue\./.test(edgePage) && (edgePage.match(/class="ref-continue__action"/g) ?? []).length === 2, "several pending setups: an explicit choice per node");
  const rejectedPage = page("setup_rejected", () => {
    for (let i = 0; i < 12 && fleet.lifecycleOf(p3.get(), "C4B7E2") !== "setup:config_rejected"; i += 1) {
      Object.keys(p3.get().operations).forEach((id) => p3.advance(id));
      p3.tick();
    }
    manageHub.request(false);
  });
  ok(/wasn&#x27;t set up/.test(rejectedPage) && /href="#\/setup\/apply\?op=[^"]+"[^>]*>.*See what happened/.test(rejectedPage), "a rejected setup: said as rejected, with the P3 recovery path");
  const empty = page("empty", () => manageHub.request(false));
  ok(/Add your first node/.test(empty) && !/data-node=/.test(empty), "empty hub: an invitation, no cards");
  const failing = page("household", () => { manageHub.setAnswers("failing"); manageHub.request(false); });
  ok(!/data-node=/.test(failing) && /Try again|Retry/i.test(failing), "a failed first answer: no cards, a retry");
  const historical = page("household", () => {
    manageHub.request(false);
    p3.setConnectivity("unavailable");
    manageHub.request(false);
  });
  ok(/data-node="71E4C9"/.test(historical), "hub gone after an answer: the last answer stays visible");
  ok(/showing the last list/.test(historical) && /Nothing here is current/.test(historical) && /data-historical="true"/.test(historical), "…stated as historical");
  ok(!/data-tone="ok"|data-symbol="check"|>Connected</.test(historical) && /Last known: Connected/.test(historical) && /Setup status unknown/.test(historical), "…and never as confirmed current health");
}

/* ---------- 5. Isolation, preference and the dock label ---------- */
{
  const files = [];
  const walk = async (dir) => {
    for (const e of await readdir(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) await walk(p);
      else if (/\.(ts|tsx)$/.test(e.name)) files.push(p);
    }
  };
  await walk(path.join(root, "reference/manage"));
  for (const f of files) {
    const code = (await readFile(f, "utf8")).replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
    ok(!/\bfetch\(|WebSocket|EventSource|XMLHttpRequest|sessionStorage|useQuery/.test(code), `${path.relative(root, f)}: no data access`);
    if (!f.endsWith("preferences.ts")) ok(!/localStorage/.test(code), `${path.relative(root, f)}: no browser storage outside the preference module`);
  }
  const prefs = await readFile(path.join(root, "reference/manage/preferences.ts"), "utf8");
  ok((prefs.match(/localStorage\.\w+Item\(LAYOUT_KEY/g) ?? []).length === 2 && /catch/.test(prefs), "layout stays in the preference module, with storage failure fallback");
  eq([preferences.LAYOUT_KEY, preferences.readLayout()], ["nodegarden.hardware.layout", "gallery"], "Gallery when nothing is stored (or storage is unavailable)");
  ok(preferences.LAYOUT_TRANSITION_MS >= 250 && preferences.LAYOUT_TRANSITION_MS <= 300, "Gallery ⇄ List transition within the owner's 250–300 ms");
  const workshopSrc = await readFile(path.join(root, "reference/manage/screens/Workshop.tsx"), "utf8");
  ok(/if \(!root \|\| reducedMotion \|\| !\("startViewTransition" in document\)\) \{\s*apply\(\);\s*return;/.test(workshopSrc), "reduced motion (or no View Transitions) switches instantly");
  ok(/updateTiming\(\{ duration: LAYOUT_TRANSITION_MS, easing \}\)/.test(workshopSrc) && /--ease-out/.test(workshopSrc), "transition timing comes from the constant and the --ease-out token, not a root stylesheet");
  const card = await readFile(path.join(root, "src/design-system/product/HardwareCard.tsx"), "utf8") + await readFile(path.join(root, "src/design-system/product/HardwareStatus.tsx"), "utf8");
  ok(!/reference\/|fixtures|severity|needs_attention/.test(card), "the DS hardware components neither reach into the reference nor judge");
  eq([DOCK_LABEL_SHOW_MS, DOCK_LABEL_FADE_MS], [1800, 250], "dock label: about 1.8 s after a touch, then a ~250 ms fade");
  const layoutCss = await readFile(path.join(root, "src/design-system/layout/layout.css"), "utf8");
  const hoverAt = layoutCss.search(/@media \(hover: hover\) \{\s*\[data-ngds\] \.ngds-dock__button:hover \.ngds-dock__label \{/);
  ok(hoverAt > 0 && layoutCss.indexOf(":hover .ngds-dock__label") > hoverAt, "dock label: hover shows it only where a pointer can hover (no sticky label after a tap)");
  ok(/data-label="fading"\]:not\(:focus-visible\) \.ngds-dock__label \{ opacity: 0; \}/.test(layoutCss) && /transition: opacity var\(--motion-base\)/.test(layoutCss), "dock label: fades on the motion token (instant with reduced motion); keyboard focus keeps it");
  const shell = await readFile(path.join(root, "src/design-system/layout/AppShell.tsx"), "utf8");
  ok(/if \(pointerDown\.current\) return;/.test(shell) && /onPointerDownCapture=/.test(shell), "dock clearance: focus is not scrolled while a pointer is pressed (the press is not lost)");
  ok(/pointerType === "mouse"\) return/.test(shell) && /clear\(\);\s*setFlash/.test(shell) && /useEffect\(\(\) => clear, \[\]\)/.test(shell), "dock label: touch only, one timer at a time, cleared on unmount");
  const daily = await readFile(path.join(root, "reference/daily/DailyApp.tsx"), "utf8");
  ok(/journey === "manage"/.test(daily) || /"manage"/.test(daily), "the manage journey is selected explicitly");
  const p3hub = await readFile(path.join(root, "reference/first/hub.ts"), "utf8");
  ok(/params\.seed\?\.installation \?\? initialInstallation/.test(p3hub), "P3 hub: seed hook falls back to the accepted installation");
  const viteProd = await readFile(path.join(root, "vite.config.ts"), "utf8");
  ok(!/reference/.test(viteProd.replace(/\/\/.*$/gm, "")), "production build config does not include the reference");
}

/* ---------- 6. Firmware & OTA (P4.2, UX W08.2, T16) ---------- */
{
  const { otaHub, otaModel, fwModel, otaLiving, otaScenarios, firmwareScreens, resetFirmwareMemory, otaFlow, otaPresent, stage } = all;
  const { OTA_FIXTURE } = otaModel;
  const otaStart = (id, plan = "success") => {
    const sc = otaScenarios.otaScenario(id);
    p3.reset({ hardware: "hub_usb", apply: "immediate", installation: "first_run", camera: "ready", seed: seeds.hubSeedOf(sc.workshop) });
    manageHub.start(sc.workshop);
    resetFirmwareMemory();
    otaHub.start(id, plan, seeds.workshopScenario(sc.workshop).seed);
    return sc;
  };
  const read = () => { const a = otaHub.read(); assert.ok(a.ok, "the fixture hub answers"); return a.body; };
  const nodesOf = (status) => fwModel.firmwareNodes(status, (id) => fwModel.lookOf(p3.get(), id));
  const fwPage = (hash, session = {}) => html(h(firmwareScreens.FirmwarePage, { args: { location: router.parseHash(hash, { firstJourney: true }), state: p3.get(), world: null, continueSetup: () => {}, addNode: () => {}, browserSession: session } }));
  const runAll = () => { for (let i = 0; i < 8; i += 1) otaHub.tick(); };
  /** The words a person sees (no artwork, no attributes). */
  const visible = (markup) => markup.replace(/<svg[\s\S]*?<\/svg>/g, " ").replace(/<[^>]+>/g, " ");
  const NO_PROGRESS = /\d\s*%|percent|\bETA\b|remaining|minutes? left|left to go|\bestimated\b/;

  /* 6.1 Fixture authority (D-9): every answer is a hub answer, rebound only. */
  const proj = (n) => JSON.stringify([n.ota_eligible, n.ota_eligibility, n.ota_capability, n.ota_authority, n.ota_recovery, n.held_commands]);
  const nodeTemplates = new Set([
    ...Object.values(OTA_FIXTURE.nodes),
    ...Object.values(OTA_FIXTURE.operations).flatMap((o) => [o.node, o.node_after_report].filter(Boolean)),
    OTA_FIXTURE.status.closed_gate.nodes[0],
  ].map(proj));
  const opProj = (o) => JSON.stringify([o.state, o.state_class, o.installation_outcome, o.explanation, o.outcome_class, o.outcome_reason, o.unknown_reason, o.protocol_v, o.delivery_status]);
  const opTemplates = new Set(Object.values(OTA_FIXTURE.operations).flatMap((o) => [o.node.pending_ota, o.node.latest_terminal_ota]).filter(Boolean).map(opProj));
  const hubWide = (s) => JSON.stringify([s.current_firmware_state, s.current_firmware_ota_v1, s.artifact_store ?? null, s.current_firmware && { ...s.current_firmware, uploaded_at: null }]);
  for (const sc of otaScenarios.OTA_SCENARIOS) {
    otaStart(sc.id, "mixed");
    const bad = [];
    let seen = 0;
    for (let t = 0; t < 8; t += 1) {
      const s = read();
      const v = OTA_FIXTURE.status[sc.condition];
      if (hubWide(s) !== hubWide({ ...v, current_firmware: v.current_firmware })) bad.push(`hub-wide @${t}`);
      if (JSON.stringify(s.ota_support) !== JSON.stringify(sc.gate ? v.ota_support : OTA_FIXTURE.status.closed_gate.ota_support)) bad.push(`gate @${t}`);
      for (const n of s.nodes) {
        seen += 1;
        if (!nodeTemplates.has(proj(n))) bad.push(`${n.node_id} readiness @${t}`);
        for (const op of [n.pending_ota, n.latest_terminal_ota].filter(Boolean)) if (!opTemplates.has(opProj(op))) bad.push(`${n.node_id} op ${op.state} @${t}`);
      }
      const order = s.nodes.map((n) => `${Number(n.is_current)}|${n.name}`);
      if (JSON.stringify(order) !== JSON.stringify([...order].sort((a, b) => Number(a[0]) - Number(b[0]) || a.slice(2).localeCompare(b.slice(2))))) bad.push(`order @${t}`);
      otaHub.tick();
    }
    eq(bad, [], `${sc.id}: every readiness, reason, operation state and explanation is the hub's recorded answer (${seen} node answers)`);
  }
  eq(Object.keys(OTA_FIXTURE.operations).sort(), ["abandoned", "cancelled", "declined", "declined_already_current", "dispatched", "downloading", "expired", "failed", "installed", "queued", "rolled_back", "succeeded", "unknown", "verifying"], "the hub test drove every lifecycle state, and the node's own already-current claim");
  ok(Object.values(otaModel.OUTCOME_SCRIPTS).every((script) => script.every((st) => st in OTA_FIXTURE.operations)), "every outcome script walks recorded hub states only");

  /* 6.2 Firmware on this hub: honest, never "latest". */
  const views = Object.fromEntries(["ota_ready", "usb_only", "absent", "store_degraded", "store_failed"].map((c) => [c, fwModel.artifactView(OTA_FIXTURE.status[c])]));
  eq([views.ota_ready.state, views.ota_ready.badge?.text, views.ota_ready.version, views.ota_ready.target?.sha256], ["ota", "OTA ready", "0.2.3", OTA_FIXTURE.status.ota_ready.current_firmware.sha256], "OTA ready from the hub's verdict, with its identity bound");
  eq([views.usb_only.state, views.usb_only.badge?.text, views.usb_only.target], ["usb_only", "USB only", null], "USB only from the hub's verdict; nothing to update to over the air");
  eq([views.absent.state, views.store_degraded.state, views.store_failed.state], ["none", "store_degraded", "store_failed"], "no file, a degraded and a failed store are told apart");
  ok([views.absent, views.store_degraded, views.store_failed].every((v) => v.version === null && v.target === null && v.badge === null), "…none of them shows a version or offers an update");

  /* 6.3 Groups: the hub's eligibility, never Fleet severity or version comparison. */
  const fwSrc = await readFile(path.join(root, "reference/manage/model/firmware.ts"), "utf8");
  const livingSrc = await readFile(path.join(root, "reference/manage/model/otaLiving.ts"), "utf8");
  const screenSrc = await readFile(path.join(root, "reference/manage/screens/Firmware.tsx"), "utf8");
  for (const [name, src] of [["firmware.ts", fwSrc], ["otaLiving.ts", livingSrc], ["Firmware.tsx", screenSrc]]) {
    const code = src.replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
    ok(!/severity|needs_attention|model\/fleet|model\/workshop"|fw_version\s*[<>]|semver|compareVersion|percent|\bETA\b|eta\b|toFixed\(/.test(code), `${name}: no severity, version comparison, percentage or ETA`);
  }
  otaStart("mixed");
  let status = read();
  let nodes = nodesOf(status);
  const ids = (g) => nodes.filter((n) => n.group === g).map((n) => n.id).sort();
  eq([ids("ready"), ids("updating"), ids("other")], [["7C1001", "7C1002", "7C1003", "7C1005"], [], ["7C1004", "7C1006", "7C1007"]], "mixed fleet: four ready, three others");
  ok(nodes.every((n) => (n.group === "ready") === otaPresent.nodeUpdateAvailability(n.entry, status).selectable), "ready = the production nodeUpdateAvailability on the hub's answer");
  const other = Object.fromEntries(nodes.filter((n) => n.group === "other").map((n) => [n.id, n]));
  eq([other["7C1004"].reasons[0].code, other["7C1006"].reasons[0].code, other["7C1007"].reasons[0].code], ["already_current", "power_policy_not_eligible", "node_ota_unsupported"], "each other node with its real reason (the hub's code, presentReason's words)");
  ok(otaPresent.runsTargetArtifact(other["7C1004"].entry, status.current_firmware) && other["7C1004"].status.symbol === "check", "already current by the bytes the node reports");
  const mixedPage = fwPage("#/hardware/firmware");
  ok(!/Keep your nodes growing|Choose the firmware you want|ref-fwintro|ref-hero/.test(mixedPage), "overview (P4.2-OE3): no hero; the toolbar, then the selected firmware");
  ok(/Selected firmware/.test(mixedPage) && /data-version="true">0\.2\.3<\/p>/.test(mixedPage) && /data-build="true">b7e41c2a</.test(mixedPage) && /Your hub&#x27;s current firmware/.test(mixedPage), "…the version dominant; its build beneath it (P4.2-OE2); the hub's current firmware by default");
  ok(/data-row="install" data-kind="ota"/.test(mixedPage) && /Installs over the air/.test(mixedPage), "…how it installs, from the hub's verdict");
  ok(/<button(?=[^>]*class="ref-sectionaction ref-fwlibtoggle")(?=[^>]*aria-expanded="false")(?=[^>]*aria-controls="fw-library")[^>]*>Library</.test(mixedPage) && !/id="fw-library"/.test(mixedPage), "…one Library toggle beside the heading; the library opens only in context");
  ok(/data-row="technical"/.test(mixedPage) && new RegExp(`data-sha="true">${OTA_FIXTURE.status.ota_ready.current_firmware.sha256}<`).test(mixedPage), "the full SHA-256 under Technical information");
  ok(/<a(?=[^>]*class="ref-hwfilter")(?=[^>]*aria-label="Upload firmware")(?=[^>]*href="#\/hardware\/firmware\/upload")/.test(mixedPage) && (mixedPage.match(/aria-label="Upload firmware"/g) ?? []).length === 1 && !/ref-fwupload-entry|ref-fwact/.test(mixedPage), "Upload firmware: the toolbar's icon action, the only Upload on the page");
  ok(!/Advanced|Firmware on this hub|Full identity/.test(visible(mixedPage)), "no Advanced section, no old hub card");
  ok(!/\b(latest|newest)\b/i.test(visible(mixedPage)), "the file is never presented as the latest or newest release");
  ok(!NO_PROGRESS.test(visible(mixedPage)), "no percentage or ETA anywhere on the overview");

  // Selection kept in this page load, revalidated against the hub, never extended.
  const sel = fwModel.revalidate(["7C1001", "7C1002"], nodes);
  eq(sel, { kept: ["7C1001", "7C1002"], dropped: [] }, "revalidation keeps ready nodes in the person's order");
  ok(!sel.kept.includes("7C1003"), "…and never adds a node that is ready but unselected");
  const cap = fwModel.selectAllReady(Array.from({ length: 70 }, (_, i) => ({ id: `N${i}`, group: "ready" })));
  eq([cap.ids.length, cap.capped, fwModel.MAX_UPDATE_NODES], [64, true, 64], "Select all ready stops at the hub's 64 per request");
  eq([fwModel.reviewLabel(1), fwModel.reviewLabel(3), fwModel.confirmLabel(1), fwModel.confirmLabel(3)], ["Review 1 node", "Review 3 nodes", "Update this node", "Update 3 nodes"], "Review / Update labels count the nodes");
  assert.throws(() => otaFlow.buildUpdateRequest([], status.current_firmware.sha256, "ui-x"), /at least one/); checks += 1;
  assert.throws(() => otaFlow.buildUpdateRequest(Array.from({ length: 65 }, (_, i) => `N${i}`), status.current_firmware.sha256, "ui-x"), /At most 64/); checks += 1;

  /* 6.4 Review → request → result: one SHA, one key per confirmation. */
  const target = fwModel.artifactView(status).target;
  let flow = otaFlow.otaRequestReducer(otaFlow.IDLE, { type: "open", nodeIds: ["7C1001", "7C1002"], artifact: target });
  const key1 = otaFlow.newRequestKey();
  const req1 = otaFlow.buildUpdateRequest(flow.nodeIds, flow.artifact.sha256, key1);
  flow = otaFlow.otaRequestReducer(flow, { type: "confirm", request: req1 });
  const again = otaFlow.otaRequestReducer(flow, { type: "confirm", request: otaFlow.buildUpdateRequest(["7C1001"], target.sha256, otaFlow.newRequestKey()) });
  ok(again === flow && flow.request === req1, "a second Update (double click) is a no-op: one request per confirmation");
  const before = otaHub.get().seq;
  const ans1 = otaHub.update(flow.request);
  ok(ans1.ok && ans1.body.artifact_sha256 === target.sha256, "the SHA the review showed is the SHA sent and the SHA answered");
  ok(ans1.body.results.every((r) => r.status === "created" && r.operation.artifact_sha256 === target.sha256), "…and each created operation targets it");
  const d1 = otaHub.operation(ans1.body.results[0].operation_id);
  ok(d1.ok && d1.body.request_key === key1 && d1.body.artifact.sha256 === target.sha256, "the hub's operation keeps the request key and the SHA");
  eq(otaHub.get().seq - before, 2, "two nodes, two operations");
  const replay = otaHub.update(req1);
  ok(replay.ok && replay.body.results.every((r) => r.status === "replayed") && otaHub.get().seq - before === 2, "the same request again is replayed: nothing created twice");
  ok(otaFlow.newRequestKey() !== otaFlow.newRequestKey() && /^ui-[0-9a-f]{32}$/.test(key1), "a fresh 128-bit key for each new confirmation");
  status = read();
  nodes = nodesOf(status);
  eq(ids("updating"), ["7C1001", "7C1002"], "updating: nodes whose pending operation the hub reports");
  const drop = fwModel.revalidate(["7C1001", "7C1003"], nodes);
  eq([drop.kept, drop.dropped.map((d) => [d.id, d.why])], [["7C1003"], [["7C1001", "An update is already running on it."]]], "a selected node that started updating leaves the selection, said why");
  const busy = otaHub.update(otaFlow.buildUpdateRequest(["7C1001"], target.sha256, otaFlow.newRequestKey()));
  eq([busy.body.results[0].status, busy.body.results[0].reason_code], ["rejected", "ota_in_progress"], "an update while one runs: the hub refuses it per node");

  // Lost answer: retry keeps the key and the request; the hub replays.
  otaStart("replayed");
  status = read();
  const reqL = otaFlow.buildUpdateRequest(["7C1001", "7C1003"], status.current_firmware.sha256, otaFlow.newRequestKey());
  let lf = otaFlow.otaRequestReducer(otaFlow.otaRequestReducer(otaFlow.IDLE, { type: "open", nodeIds: reqL.node_ids, artifact: fwModel.artifactView(status).target }), { type: "confirm", request: reqL });
  const lost = otaHub.update(lf.request);
  const lostErr = otaFlow.classifyRequestError(lost.ok ? null : lost.error);
  ok(!lost.ok && lostErr.retryable && lostErr.code === null, "a lost answer is a retryable network failure (classified by the production flow)");
  lf = otaFlow.otaRequestReducer(lf, { type: "failed", error: lostErr });
  lf = otaFlow.otaRequestReducer(lf, { type: "retry" });
  ok(lf.phase === "submitting" && lf.request === reqL && lf.attempt === 2, "retry sends the same request object (same key, same SHA)");
  const retried = otaHub.update(lf.request);
  ok(retried.ok && retried.body.results.every((r) => r.status === "replayed"), "…and the hub answers replayed: the lost answer had created the operations");
  eq(otaHub.get().seq, 2, "two operations in all, none twice");

  // Key conflict: refused whole, not retryable; a new review gets a new key.
  otaStart("conflict");
  status = read();
  const conflict = otaHub.update(otaFlow.buildUpdateRequest(["7C1001"], status.current_firmware.sha256, otaFlow.newRequestKey()));
  const cErr = otaFlow.classifyRequestError(conflict.ok ? null : conflict.error);
  eq([conflict.ok, cErr.code, cErr.retryable], [false, "idempotency_conflict", false], "idempotency conflict: refused whole, never retried with the same bytes");
  eq(otaHub.get().seq, 0, "…and nothing was created");

  // Partial acceptance: a node becomes busy; per-node results.
  otaStart("partial");
  status = read();
  const part = otaHub.update(otaFlow.buildUpdateRequest(["7C1001", "7C1002", "7C1003"], status.current_firmware.sha256, otaFlow.newRequestKey()));
  eq(part.body.results.map((r) => [r.node_id, r.status, r.reason_code]), [["7C1001", "created", null], ["7C1002", "rejected", "config_pending"], ["7C1003", "created", null]], "partial acceptance: per-node results in request order");
  eq(otaFlow.countResults(part.body), { created: 2, replayed: 0, already_current: 0, rejected: 1 }, "…counted as the hub answered");
  ok(/configuration change is still being delivered/.test(otaPresent.presentResult(part.body.results[1]).message), "…with the hub's reason in words");

  // Firmware changes during review: the confirmation is withdrawn.
  otaStart("artifact_change");
  status = read();
  const bound = fwModel.artifactView(status).target;
  otaHub.reviewOpened();
  otaHub.tick();
  const changed = read();
  ok(otaFlow.artifactChanged(bound, otaPresent.currentArtifact(changed)) && changed.current_firmware.version === "0.2.4", "a new upload during review changes the hub's artifact (detected by artifactChanged)");
  const next = otaHub.update(otaFlow.buildUpdateRequest(["7C1001"], changed.current_firmware.sha256, otaFlow.newRequestKey()));
  ok(next.ok && next.body.results[0].operation.target_version === "0.2.4" && next.body.results[0].operation.artifact_sha256 === changed.current_firmware.sha256, "a request for the new firmware targets exactly its SHA and version");

  /* 6.5 Review markup */
  otaStart("mixed");
  const rv = fwPage("#/hardware/firmware/review?nodes=7C1001,7C1003");
  ok(/Ready when you are\./.test(rv) && /2 nodes will update to firmware 0\.2\.3\./.test(rv), "review: “Ready when you are.” with how many nodes and the target");
  ok(rv.includes(`data-review-sha="true">${OTA_FIXTURE.status.ota_ready.current_firmware.sha256}<`) || new RegExp(`data-review-sha[^>]*>${OTA_FIXTURE.status.ota_ready.current_firmware.sha256}<`).test(rv), "…the exact full SHA-256");
  ok(/Build <span class="ref-mono">b7e41c2a/.test(rv) && /0\.2\.2 \(9a01f3c5\)/.test(rv), "…the target build and each node's current firmware");
  ok(/Each node restarts to install; readings may pause\./.test(rv), "…each node restarts; readings may pause");
  ok(/>Update 2 nodes</.test(rv) && />Not now</.test(rv), "Update N nodes / Not now");
  eq(otaHub.get().seq, 0, "opening the review sends nothing");
  const rv1 = fwPage("#/hardware/firmware/review?nodes=7C1001,7C1004");
  ok(/>Update this node</.test(rv1) && /Left out: Bed Node/.test(rv1) && /Already running this firmware/.test(rv1), "a node no longer ready is left out with its reason; one node: Update this node");
  const rvNone = fwPage("#/hardware/firmware/review?nodes=7C1004");
  ok(/No node to update\./.test(rvNone) && !/>Update/.test(rvNone), "no ready node: nothing to confirm");

  /* 6.6 Living Update: every outcome in the OperationStage composition. */
  const EXPECT_OUT = {
    success: ["succeeded", "confirmed", "Firmware updated."],
    unknown: ["unknown", "checking", "Let&#x27;s check on your node."],
    rolled_back: ["rolled_back", "attention", "Your node rolled back."],
    failed: ["failed", "attention", "Let&#x27;s get this sorted."],
    declined: ["declined", "attention", "Let&#x27;s get this sorted."],
    already_claim: ["already_claim", "attention", "Let&#x27;s get this sorted."],
    expired: ["expired", "attention", "Let&#x27;s get this sorted."],
    cancelled: ["cancelled", "attention", "Let&#x27;s get this sorted."],
    abandoned: ["abandoned", "neutral", "Update closed."],
  };
  for (const [plan, [view, tone, headline]] of Object.entries(EXPECT_OUT)) {
    otaStart("mixed", plan);
    status = read();
    const created = otaHub.update(otaFlow.buildUpdateRequest(["7C1001"], status.current_firmware.sha256, otaFlow.newRequestKey()));
    const opId = created.body.results[0].operation_id;
    const pages = [];
    for (let i = 0; i < 8; i += 1) { pages.push(fwPage(`#/hardware/firmware/update?ops=${opId}`)); otaHub.tick(); }
    const active = pages.filter((p) => /data-view="updating"/.test(p));
    ok(active.length >= 1 && active.every((p) => /data-tone="working"/.test(p) && /Updating firmware\./.test(p) && /You can <a class="ref-link"[^>]*>leave this page<\/a>; your hub keeps going\./.test(p)), `${plan}: one stable active composition (blue, “Updating firmware.”, you can leave)`);
    ok(active.every((p) => !/Reconnect to your hub|Reinstall over USB|Review the update again|Try again/.test(p)), `${plan}: no recovery or retry while it runs`);
    const end = pages[pages.length - 1];
    ok(end.includes(`data-view="${view}" data-tone="${tone}"`) && end.includes(headline), `${plan}: ${view} → ${tone}, “${headline.replace(/&#x27;/g, "'")}”`);
    ok(!NO_PROGRESS.test(visible(pages.join(""))), `${plan}: no percentage or ETA in any phase`);
    if (plan !== "success") ok(!/data-tone="confirmed"|Firmware updated\./.test(end), `${plan}: never shown as a success`);
    if (plan === "success") ok(/Now running 0\.2\.3 \(b7e41c2a\)/.test(end) && !/Reconnect|Reinstall|Review the update again/.test(end), "success: the identity the node reports, and no recovery after success");
    if (plan === "unknown") {
      ok(!/Review the update again|Try again|Reconnect|Reinstall/.test(end) && /Nothing is sent again until your hub knows what happened\./.test(end), "unknown: static, no blind retry");
      const blocked = otaHub.update(otaFlow.buildUpdateRequest(["7C1001"], status.current_firmware.sha256, otaFlow.newRequestKey()));
      eq(blocked.body.results[0].reason_code, "ota_outcome_unknown", "unknown blocks a new request (the hub's refusal)");
    }
  }
  const phaseOrder = otaModel.OUTCOME_SCRIPTS.success.map((st) => otaLiving.livingOta({ ...OTA_FIXTURE.operations[st].node.pending_ota ?? OTA_FIXTURE.operations[st].node.latest_terminal_ota }, { live: true, node: null }).view);
  eq(phaseOrder, ["updating", "updating", "updating", "updating", "updating", "succeeded"], "queued through verifying is one composition; the phase is a technical detail");
  ok(otaModel.OUTCOME_SCRIPTS.success.slice(0, -1).every((st) => otaLiving.livingOta(OTA_FIXTURE.operations[st].node.pending_ota, { live: true, node: null }).tone === "working"), "…blue throughout");
  const hist = otaLiving.livingOta(OTA_FIXTURE.operations.downloading.node.pending_ota, { live: false, node: null });
  eq([hist.view, hist.tone, hist.symbol], ["historical", "neutral", "history"], "hub unavailable: the last answer, historical, never failure or success");

  // Several nodes: real counts, no fleet success while any target is unresolved or unsuccessful.
  otaStart("running_many");
  const opsMany = read().nodes.filter((n) => n.pending_ota).map((n) => n.pending_ota.operation_id);
  const fleetPages = [];
  for (let i = 0; i < 7; i += 1) { fleetPages.push(fwPage(`#/hardware/firmware/update?ops=${opsMany.join(",")}`)); otaHub.tick(); }
  ok(fleetPages.every((p) => /data-firmware="fleet"/.test(p) && /data-counts/.test(p)), "several nodes: the fleet composition with counts");
  ok(fleetPages.every((p) => !/Firmware updated\./.test(p)), "no fleet success while any target is unresolved, rolled back or unknown");
  const lastFleet = fleetPages[fleetPages.length - 1];
  ok(/2 updated/.test(lastFleet) && /1 unknown/.test(lastFleet) && /1 rolled back/.test(lastFleet) && /Needs a look/.test(lastFleet), "mixed outcomes: real counts and the affected nodes named");
  eq((lastFleet.match(/class="ref-fwmini"/g) ?? []).length, 4, "one compact card per node, each opening its own Living Update");
  eq(fwModel.batchHeadline({ updating: 0, confirmed: 3, unknown: 0, rolled_back: 0, not_installed: 0, closed: 0, missing: 0 }).headline, "Firmware updated.", "fleet success only when every operation succeeded");
  eq(fwModel.batchHeadline({ updating: 0, confirmed: 3, unknown: 0, rolled_back: 0, not_installed: 0, closed: 1, missing: 0 }).headline, "Update closed.", "…a closed operation is not a success");
  eq(fwModel.batchHeadline({ updating: 0, confirmed: 3, unknown: 0, rolled_back: 0, not_installed: 0, closed: 0, missing: 1 }).headline, "Let's check on your nodes.", "…an operation the hub no longer lists is not a success");

  // Large fleet: bounded, compact.
  otaStart("large_running");
  const opsLarge = read().nodes.filter((n) => n.pending_ota).map((n) => n.pending_ota.operation_id);
  eq(opsLarge.length, 20, "large fleet: twenty updates running");
  const largePage = fwPage(`#/hardware/firmware/update?ops=${opsLarge.join(",")}`);
  eq((largePage.match(/class="ref-fwmini"/g) ?? []).length, 20, "…one compact card each");
  otaStart("large");
  const largeOverview = fwPage("#/hardware/firmware");
  eq((largeOverview.match(/class="ref-fwcard ref-fwcard--select"/g) ?? []).length, 23, "large fleet overview: 23 selectable ready cards");

  /* 6.7 Recovery: only where the hub's read model authorises it. */
  otaStart("recovery");
  const rec = (id) => fwPage(`#/hardware/firmware/node/${id}`);
  const r3 = rec("7C1003");
  ok(/Reconnect to your hub/.test(r3) && !/Reinstall over USB/.test(r3), "re-anchor offered where ota_recovery.reanchor.available");
  const r2 = rec("7C1002");
  ok(!/Reconnect to your hub/.test(r2) && /Recovery isn&#x27;t available right now/.test(r2) && /must be connected to recover it/.test(r2), "re-anchor refused: the hub's reason, no action");
  const r5 = rec("7C1005");
  ok(/Reinstall over USB/.test(r5) && /href="#\/hardware\/firmware\/node\/7C1005\/reinstall"/.test(r5), "USB reinstall where the remedy is usb_reinstall");
  const accepted = otaHub.reanchor("7C1003");
  ok(accepted.ok && accepted.body.reanchored === true && accepted.body.node_id === "7C1003", "re-anchor: intent only; the hub decides and answers");
  const refused = otaHub.reanchor("7C1002");
  eq([refused.ok, refused.error.code], [false, "no_live_session"], "…and refuses with its own code");
  status = read();
  ok(status.nodes.find((n) => n.node_id === "7C1003").ota_eligibility.reason_codes.includes("association_mismatch"), "after re-anchor the node waits to report from its new generation (no claim of recovery)");
  otaHub.tick(); otaHub.tick();
  ok(read().nodes.find((n) => n.node_id === "7C1003").ota_eligible, "…once it reports, the hub can update it again");
  const usbRefused = fwPage("#/hardware/firmware/node/7C1003/reinstall");
  ok(/A reinstall isn&#x27;t needed here\./.test(usbRefused) && !/ref-conn__card/.test(usbRefused), "USB reinstall: admitted only where the hub's read model asks for it");
  const usb = fwPage("#/hardware/firmware/node/7C1005/reinstall");
  ok(/Let&#x27;s reinstall Backyard Camera\./.test(usb) && /class="ref-conn__card"/.test(usb) && /ref-hwentry/.test(usb) && !/Connected over Wi-Fi|data-path="running"/.test(usb), "USB reinstall reuses the P3 Hardware Entry (USB paths only, reinstall intent; D-6)");
  otaStart("mixed", "success");
  status = read();
  const op = otaHub.update(otaFlow.buildUpdateRequest(["7C1001"], status.current_firmware.sha256, otaFlow.newRequestKey())).body.results[0];
  ok(otaLiving.recoveryFor(read().nodes.find((n) => n.node_id === "7C1001"), op.operation, true).kind === "none", "no recovery during an active operation");
  runAll();
  const doneNode = read().nodes.find((n) => n.node_id === "7C1001");
  eq([doneNode.latest_terminal_ota.state, otaLiving.recoveryFor(doneNode, doneNode.latest_terminal_ota, true).kind], ["succeeded", "none"], "no recovery after success");
  ok(otaLiving.recoveryFor(OTA_FIXTURE.nodes.fenced_reanchor, null, false).kind === "none", "no recovery from a last-known answer");
  const fencedRunning = { ...OTA_FIXTURE.nodes.fenced_reanchor, pending_ota: OTA_FIXTURE.operations.downloading.node.pending_ota };
  eq([otaPresent.nodeRecovery(fencedRunning).kind, otaLiving.recoveryFor(fencedRunning, fencedRunning.pending_ota, true).kind], ["reanchor", "none"], "…not even where the hub would offer it: never while an update runs");
  const fencedDone = { ...OTA_FIXTURE.nodes.fenced_reanchor, latest_terminal_ota: OTA_FIXTURE.operations.succeeded.node.latest_terminal_ota };
  eq(otaLiving.recoveryFor(fencedDone, fencedDone.latest_terminal_ota, true).kind, "none", "…and never on the page of a success");

  /* 6.8 Closed gate and missing firmware: no update path. */
  otaStart("closed");
  status = read();
  nodes = nodesOf(status);
  ok(nodes.every((n) => n.group === "other" && n.reasons[0].code === "firmware_not_supported") && fwModel.gateNotice(status), "OTA disabled: said once, every node with the hub's reason, nothing selectable");
  const closedPage = fwPage("#/hardware/firmware");
  ok(!/data-group="ready"/.test(closedPage) && /Over-the-air updates aren&#x27;t enabled on this hub/.test(closedPage), "…no ready group");
  for (const id of ["no_artifact", "usb_only", "store_degraded", "store_failed"]) {
    otaStart(id);
    const p = fwPage("#/hardware/firmware");
    ok(!/ref-fwcard--select/.test(p) && !/data-group="ready"/.test(p), `${id}: nothing to select`);
  }

  /* 6.9 Reload and hub loss: re-entry from the hub. */
  otaStart("running_one");
  const opOne = read().nodes.find((n) => n.node_id === "7C1001").pending_ota.operation_id;
  const s1 = {};
  ok(/data-view="updating"/.test(fwPage("#/hardware/firmware/node/7C1001", s1)), "re-entry by node: the Living Update from pending_ota");
  ok(/data-view="updating"/.test(fwPage(`#/hardware/firmware/update?ops=${opOne}`, {})), "re-entry by address in a new page load (no browser record needed)");
  p3.setConnectivity("unavailable");
  const down = fwPage("#/hardware/firmware/node/7C1001", s1);
  ok(/data-view="historical"/.test(down) && /Your hub isn&#x27;t answering\./.test(down) && !/data-tone="confirmed"|data-tone="attention"/.test(down), "hub gone: last known answer, historical, neither failure nor success");
  const coldDown = fwPage("#/hardware/firmware", {});
  ok(/Hub unavailable/.test(coldDown) && !/ref-fwcard/.test(coldDown), "a new page load with no hub: nothing about firmware is shown");
  const downUpdate = otaHub.update(otaFlow.buildUpdateRequest(["7C1003"], OTA_FIXTURE.status.ota_ready.current_firmware.sha256, otaFlow.newRequestKey()));
  ok(!downUpdate.ok && otaFlow.classifyRequestError(downUpdate.error).retryable, "an update while the hub is unreachable: nothing arrives, retryable");
  p3.setConnectivity("connected");

  /* 6.10 D-3: OperationStage is presentation only, shared by P3 Living Apply. */
  const applySrc = await readFile(path.join(root, "reference/first/screens/Apply.tsx"), "utf8");
  const stageSrc = await readFile(path.join(root, "reference/shared/OperationStage.tsx"), "utf8");
  ok(/import \{ OperationStage, type OperationEntry \} from "\.\.\/\.\.\/shared\/OperationStage"/.test(applySrc) && !/function LivingApply/.test(applySrc), "P3 Living Apply renders the shared OperationStage");
  ok(!/hub|fetch|useState|useEffect|otaPresentation|living\.ts/.test(stageSrc.replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "").replace(/import[^;]+;/g, "")), "OperationStage holds no state machine and no domain logic");
  ok(typeof stage.OperationStage === "function" && typeof stage.StageSymbol === "function", "OperationStage and its symbol are exported");
  ok(/livingOta/.test(screenSrc) && /<OperationStage/.test(screenSrc), "the OTA Living Update uses the same composition");

  /* 6.11 P4.2-OE1: the Firmware Library, upload, cross-view consistency, next steps. */
  {
    const { libraryModel: L, libraryNow, firmwareFacts, fwMemory } = all;
    const LIB = OTA_FIXTURE.library;
    const SHA = Object.fromEntries(LIB.artifacts.map((a) => [`${a.manifest.version}|${a.manifest.build_hash}`, a.manifest.sha256]));
    const CUR = SHA["0.2.3|b7e41c2a"], REBUILD = SHA["0.2.3|5e0f9a13"], OLDER = SHA["0.2.2|4a7d19e3"], USB_OLDER = SHA["0.2.1|0c3b8f52"];
    eq(LIB.current_sha256, CUR, "the library fixture: the hub's own current file");
    ok([CUR, REBUILD, OLDER, USB_OLDER].every((x) => /^[0-9a-f]{64}$/.test(x)) && new Set([CUR, REBUILD, OLDER, USB_OLDER]).size === 4, "four stored files, each its own SHA-256");

    otaStart("mixed");
    status = read();
    const lib = libraryNow();
    eq(lib.entries.map((e) => e.sha256), [CUR, REBUILD, OLDER, USB_OLDER], "library: the current file first, then the others newest upload first");
    ok(lib.listable && lib.entries.filter((e) => e.current).length === 1 && lib.entries[0].current, "…exactly one current file");
    const byLabel = (v, b) => lib.entries.find((e) => e.version === v && e.build_hash === b);
    ok(byLabel("0.2.3", "b7e41c2a").sha256 !== byLabel("0.2.3", "5e0f9a13").sha256, "two builds of 0.2.3 stay distinguishable by SHA-256");
    eq(lib.entries.map((e) => [e.verdictSource, e.verdict?.compatible ?? null]), [["current", true], ["upload", true], ["upload", true], ["upload", false]], "verdicts: the read model's for the current file, each upload's own answer otherwise (never the current file's)");
    eq(L.selectedOf(lib, null).entry.sha256, CUR, "default selection: the hub's current firmware");
    eq([L.selectedOf(lib, OLDER).entry.sha256, L.selectedOf(lib, OLDER).explicit], [OLDER, true], "an explicit choice by SHA-256");
    eq([L.selectedOf(lib, "f".repeat(64)).entry.sha256, L.selectedOf(lib, "f".repeat(64)).gone], [CUR, true], "a choice the library no longer lists: said gone, back to the current file");
    const cards = Object.fromEntries([["cur", CUR], ["rebuild", REBUILD], ["older", OLDER], ["usb", USB_OLDER]].map(([k, x]) => [k, L.firmwareCard(status, lib, L.selectedOf(lib, x).entry)]));
    eq(Object.values(cards).map((c) => [c.install.kind, c.older, c.target?.sha256 ?? null]), [["ota", false, CUR], ["ota", false, REBUILD], ["ota", true, OLDER], ["usb_only", true, null]], "card: OTA vs USB, older release, and the exact target");
    eq([cards.cur.context, cards.older.context, cards.rebuild.context], ["Your hub's current firmware", "Uploaded earlier · an older release", "Uploaded earlier · not your hub's current firmware"], "card: current vs previously uploaded, in words");

    // Selected-file readiness: the hub's per-node eligibility, the label rule for "already running".
    const forEntry = (x) => fwModel.firmwareNodes(status, (id) => fwModel.lookOf(p3.get(), id), L.selectedOf(lib, x).entry);
    const grp = (ns, g) => ns.filter((n) => n.group === g).map((n) => n.id).sort();
    const olderNodes = forEntry(OLDER);
    eq([grp(olderNodes, "ready"), grp(olderNodes, "other")], [["7C1001", "7C1002", "7C1003", "7C1004", "7C1005"], ["7C1006", "7C1007"]], "selected 0.2.2: Bed Node (on 0.2.3) becomes ready for it; the others keep their hub reasons");
    eq(grp(forEntry(USB_OLDER), "ready"), [], "selected USB-only file: nothing selectable over the air");
    ok(forEntry(USB_OLDER).every((n) => n.group === "other"), "…every node says why");
    eq(grp(forEntry(CUR), "ready"), ["7C1001", "7C1002", "7C1003", "7C1005"], "selected current file: the P4.2 groups, unchanged");
    const labelled = { ...status.nodes.find((n) => n.node_id === "7C1004"), fw_version: "0.2.3", fw_build_hash: "b7e41c2a", is_current: true };
    eq([L.nodeFor(labelled, byLabel("0.2.3", "b7e41c2a")).is_current, L.nodeFor(labelled, byLabel("0.2.3", "5e0f9a13")).is_current, L.nodeFor({ ...labelled, fw_version: "0.2.2", fw_build_hash: "4a7d19e3", is_current: false }, byLabel("0.2.2", "4a7d19e3")).is_current], [true, false, true], "already running: the hub's label rule against the selected file (version and build), never the current file's");

    // Choosing changes nothing on the hub.
    const seq0 = otaHub.get().seq, cur0 = read().current_firmware.sha256, trace0 = otaHub.get().trace.length;
    L.selectedOf(lib, OLDER); L.firmwareCard(status, lib, byLabel("0.2.2", "4a7d19e3")); forEntry(OLDER);
    eq([otaHub.get().seq, read().current_firmware.sha256, otaHub.get().trace.length], [seq0, cur0, trace0], "choosing a file: no request, no operation, the hub's current firmware unchanged");

    // The hub's create path for a stored, non-current file (LIB.requests).
    const older = otaHub.update(otaFlow.buildUpdateRequest(["7C1004"], OLDER, otaFlow.newRequestKey()));
    ok(older.ok && older.body.artifact_sha256 === OLDER && older.body.results[0].status === "created" && older.body.results[0].operation.target_version === "0.2.2", "an older stored file: the hub creates the update for exactly its SHA (no downgrade rule)");
    eq(read().current_firmware.sha256, CUR, "…and the hub's current firmware stays its own");
    const usbReq = otaHub.update(otaFlow.buildUpdateRequest(["7C1001", "7C1007"], USB_OLDER, otaFlow.newRequestKey()));
    eq(usbReq.ok ? usbReq.body.results.map((r) => [r.node_id, r.status, r.reason_code]) : null, [["7C1001", "rejected", "artifact_identity_missing"], ["7C1007", "rejected", "node_ota_unsupported"]], "a USB-only stored file: refused per node with the hub's codes");
    const unknown = otaHub.update(otaFlow.buildUpdateRequest(["7C1001"], "e".repeat(64), otaFlow.newRequestKey()));
    eq([unknown.ok, unknown.ok ? null : unknown.error.status], [false, 404], "a SHA-256 the hub doesn't hold: 404");

    // Selection invalidation: a node selection belongs to the file it was made for.
    otaStart("mixed");
    const keep = {};
    fwMemory.setSelected(keep, CUR, ["7C1001"]);
    const kept = fwPage("#/hardware/firmware", keep);
    ok((kept.match(/aria-pressed="true"/g) ?? []).length === 1 && !/Your node selection was cleared/.test(kept), "a selection for the selected file is kept within the page load");
    const moved = {};
    fwMemory.setSelected(moved, CUR, ["7C1001", "7C1002"]);
    fwMemory.setFirmware(moved, OLDER);
    const movedPage = fwPage("#/hardware/firmware", moved);
    ok(/Your node selection was cleared/.test(movedPage) && !/aria-pressed="true"/.test(movedPage) && /data-version="true">0\.2\.2</.test(movedPage), "another file selected: the selection is cleared, said aloud, nothing reselected");
    ok(/Uploaded earlier · an older release/.test(movedPage) && /Choose the nodes to update to 0\.2\.2 \(4a7d19e3\)/.test(movedPage), "…the page speaks of the chosen file");
    eq(otaHub.get().seq, 0, "…and nothing was sent");

    // Review of a stored older file: exact identity, the downgrade said.
    const rvOld = fwPage(`#/hardware/firmware/review?nodes=7C1004,7C1001&fw=${OLDER}`);
    ok(new RegExp(`data-review-sha[^>]*>${OLDER}<`).test(rvOld) && /Uploaded earlier · your hub&#x27;s current firmware is 0\.2\.3 \(b7e41c2a\)/.test(rvOld), "review: the stored file's exact SHA-256, and that it isn't the hub's current file");
    ok(/data-older="true"/.test(rvOld) && /This installs an older release/.test(rvOld) && /1 of these nodes runs newer firmware than 0\.2\.2/.test(rvOld) && />Install on 2 nodes</.test(rvOld), "…the node on newer firmware marked older and explained");
    const rvOne = fwPage(`#/hardware/firmware/review?nodes=7C1004&fw=${OLDER}`);
    ok(/Bed Node will go back to firmware 0\.2\.2/.test(rvOne) && />Install older firmware</.test(rvOne), "one node going back: said plainly, with its own confirm label");
    const rvGone = fwPage(`#/hardware/firmware/review?nodes=7C1001&fw=${"e".repeat(64)}`);
    ok(!/>Update/.test(rvGone) && /Back to firmware/.test(rvGone), "a review for a file the hub doesn't list can't be confirmed");
    const fresh = fwPage(`#/hardware/firmware/review?nodes=7C1004&fw=${OLDER}`, {});
    ok(!/The firmware on your hub changed|You selected different firmware/.test(fresh) && />Install older firmware</.test(fresh), "a new page load keeps the file its address names (no choice was made here)");
    const rechosen = {};
    fwMemory.markChosen(rechosen);
    fwMemory.setFirmware(rechosen, null);
    const rePage = fwPage(`#/hardware/firmware/review?nodes=7C1004&fw=${OLDER}`, rechosen);
    ok(/You selected different firmware/.test(rePage) && /<button disabled=""[^>]*>(?:<[^>]+>)*Install older firmware/.test(rePage), "another file chosen in this page load: the review is withdrawn");

    // Upload: the real contract (the file becomes current); existing operations keep their file.
    otaStart("running_one");
    const opBefore = read().nodes.find((n) => n.node_id === "7C1001").pending_ota;
    otaHub.setUploadAnswer("compatible");
    const up = otaHub.upload({ changelog: LIB.after_upload.compatible.status.current_firmware.changelog });
    ok(up.ok && up.body.version === "0.2.4" && up.body.ota_v1.compatible && up.body.previous_version === "0.2.3", "upload (compatible): the hub's recorded answer");
    const afterUp = read();
    eq(afterUp.current_firmware.sha256, up.body.sha256, "…the uploaded file is now the hub's current firmware");
    eq(hubWide(afterUp), hubWide(LIB.after_upload.compatible.status), "…the hub-wide read is the hub's own after that upload");
    const opAfter = afterUp.nodes.find((n) => n.node_id === "7C1001").pending_ota;
    eq([opAfter.operation_id, opAfter.artifact_sha256, opAfter.target_version], [opBefore.operation_id, opBefore.artifact_sha256, opBefore.target_version], "a running update keeps the file it named");
    eq(libraryNow().entries[0].sha256, up.body.sha256, "the library lists the new file first, as current");
    otaStart("mixed");
    otaHub.setUploadAnswer("usb_only");
    const upUsb = otaHub.upload({ changelog: LIB.after_upload.usb_only.status.current_firmware.changelog });
    ok(upUsb.ok && !upUsb.body.ota_v1.compatible && hubWide(read()) === hubWide(LIB.after_upload.usb_only.status), "upload (USB only): accepted, current, and said USB only");
    for (const [choice, code] of [["identity_conflict", "firmware_identity_conflict"], ["invalid_firmware", "invalid_firmware"], ["too_large", "firmware_too_large"]]) {
      otaStart("mixed");
      otaHub.setUploadAnswer(choice);
      const r = otaHub.upload({ changelog: null });
      ok(!r.ok && r.error.code === code && read().current_firmware.sha256 === CUR, `upload refused (${code}): nothing changed on the hub`);
    }
    otaStart("store_failed");
    otaHub.setUploadAnswer("compatible");
    const sf = otaHub.upload({ changelog: null });
    eq([sf.ok, sf.ok ? null : sf.error.code], [false, "firmware_store_unverified"], "a failed store check refuses every upload");
    otaStart("mixed");
    const upPage = fwPage("#/hardware/firmware/upload");
    ok(/Add firmware to your hub\./.test(upPage) && /No file chosen/.test(upPage) && /Version/.test(upPage) && /Build/.test(upPage) && /Release notes \(optional\)/.test(upPage) && />Upload and check</.test(upPage), "upload page: file, required labels, optional notes, one action");
    ok(/Reference: no file is read\./.test(upPage), "…and says no file is read");

    // What's new: illustrative notes marked; none said unobtrusively.
    ok(/Illustrative reference notes/.test(fwPage("#/hardware/firmware")), "release notes marked illustrative");
    otaStart("usb_only");
    ok(/data-notes="none"/.test(fwPage("#/hardware/firmware")) && /No release notes for this firmware\./.test(fwPage("#/hardware/firmware")), "no notes: said in one quiet line");

    // Cross-view: the Workshop's Fleet answer follows the OTA hub's firmware (the hub's own words).
    const seedOf = (id) => seedFile.seeds.find((x) => x.id === id);
    const factsFor = (seedId, artifact, relabel) => {
      const nodesById = new Map(seedOf(seedId).nodes.map((n) => [n.nodeId, n]));
      return { artifact, running: (id) => { const n = nodesById.get(id); return n?.fw ? (relabel ?? { version: n.fw, build: n.fwBuild }) : n ? { version: null, build: null } : null; } };
    };
    for (const id of ["update", "update40"]) {
      start(id);
      for (const evidence of CONDITIONS.filter((c) => c.artifact === "present")) {
        const r = fleet.composeFleet({ state: p3.get(), scenario: id, evidence, initial: manageHub.get().initial, firmware: factsFor(seedOf(id).id, seedFile.artifact) });
        eq(r.response, hubJson.responses[seedOf(id).id][fleet.conditionKey(evidence)], `${id} ${fleet.conditionKey(evidence)}: with the seed's own firmware, the Fleet answer is unchanged`);
      }
    }
    start("update");
    for (const [key, artifact, relabel] of [["update@0.2.4|c51d8e07", { version: "0.2.4", build_hash: "c51d8e07" }], ["update@0.2.4|e2f7b0c4", { version: "0.2.4", build_hash: "e2f7b0c4" }], ["update+0.2.2|4a7d19e3@0.2.3|b7e41c2a", seedFile.artifact, { version: "0.2.2", build: "4a7d19e3" }]]) {
      const r = fleet.composeFleet({ state: p3.get(), scenario: "update", evidence: CONDITIONS[0], initial: manageHub.get().initial, firmware: factsFor("update", artifact, relabel) });
      eq(r.response, hubJson.firmware.served[key], `${key}: the Fleet answer is the hub's for that firmware`);
    }
    otaStart("mixed");
    otaHub.setUploadAnswer("compatible");
    otaHub.upload({ changelog: null });
    const facts = firmwareFacts();
    eq([facts.artifact, facts.running("7C1004")], [{ version: "0.2.4", build_hash: "c51d8e07" }, { version: "0.2.3", build: "b7e41c2a" }], "after an upload the Workshop sees the hub's new current firmware, and what each node still runs");

    // OD-P42-2/3: the next step is the hub's admission, never invented.
    const adm = (selectable) => ({ selectable, reason: selectable ? null : "Battery powered", target: selectable ? "0.2.3 (b7e41c2a)" : null });
    eq(["updating", "succeeded", "unknown", "historical"].map((v) => otaLiving.nextStep(v, adm(true)).kind), ["none", "none", "none", "none"], "no new update while running, after success, when unknown, or from a last-known answer");
    eq([otaLiving.nextStep("expired", adm(true)), otaLiving.nextStep("rolled_back", adm(true)).primary], [{ kind: "new_update", primary: true, target: "0.2.3 (b7e41c2a)" }, false], "a new update only where the hub admits one (primary when nothing was installed)");
    eq(otaLiving.nextStep("failed", adm(false)), { kind: "not_now", reason: "Battery powered" }, "otherwise the hub's reason, no action");
    ok(/won&#x27;t start another update|won't start another update/.test(otaLiving.UNKNOWN_BLOCKS), "unknown: why another update is blocked");
  }

  /* 6.12 P4.2-OE2: one Hardware header on both views; the refined selected-firmware card. */
  {
    const wsPage = (scenario) => html(h(screens.WorkshopPage, { args: { location: router.parseHash("#/hardware", { firstJourney: true }), state: p3.get(), world: worldOf(seeds.workshopScenario(scenario).seed), continueSetup: () => {}, addNode: () => {} } }));
    const headOf = (markup) => /<header class="ref-workshop__head"[\s\S]*?<\/nav>/.exec(markup)?.[0] ?? "";
    // The views differ only in which tab is current and in what the attention count does (filter vs. open Nodes filtered).
    const shape = (head) => head
      .replace(/ data-hwhead="[a-z]+"/, "")
      .replace(/ aria-current="page"/g, "")
      .replace(/<(button|a) [^>]*class="ref-attn"[^>]*>([\s\S]*?)<\/\1>/, "<ATTN>$2</ATTN>");
    for (const id of ["mixed", "large"]) {
      const sc = otaStart(id);
      manageHub.request(false);
      const counts = manageHub.get().fleet.last.response.counts;
      const nodesHead = headOf(wsPage(sc.workshop));
      const fwHead = headOf(fwPage("#/hardware/firmware"));
      ok(nodesHead.length > 0 && fwHead.length > 0, `${id}: both views open with the Hardware header and tabs`);
      eq(shape(fwHead), shape(nodesHead), `${id}: the Firmware header is the Nodes header (same heading, Add node, counts and tabs, same order)`);
      ok(/data-hwhead="firmware"/.test(fwHead) && /href="#\/hardware\/firmware" aria-current="page"/.test(fwHead) && /data-hwhead="nodes"/.test(nodesHead) && /href="#\/hardware" aria-current="page"/.test(nodesHead), `${id}: only the current tab differs`);
      ok(new RegExp(`<span>${counts.operational} nodes?</span>`).test(fwHead) && /Add node/.test(fwHead), `${id}: the Firmware header counts the hub's Fleet answer (${counts.operational} nodes) and offers Add node`);
      if (counts.needs_attention > 0) {
        ok(/<a(?=[^>]*class="ref-attn")(?=[^>]*href="#\/hardware")(?=[^>]*data-attention-link)[^>]*aria-label="Show the [^"]*technical attention in Nodes"/.test(fwHead) && !/aria-pressed/.test(fwHead), `${id}: from Firmware the attention count opens Nodes (a link, not a toggle)`);
        ok(/<button(?=[^>]*class="ref-attn")(?=[^>]*aria-pressed="false")/.test(nodesHead), `${id}: on Nodes it stays the quick filter`);
      }
      ok(id !== "large" || counts.needs_attention === 5, "the large fleet has nodes that need attention, so the link is exercised");
    }
    // The attention link lands on Nodes with the filter applied: the memory the Nodes view opens with.
    otaStart("large");
    resetWorkshopMemory();
    all.remember({ attention: true });
    manageHub.request(true);
    const filtered = wsPage("update40");
    ok(/class="ref-attn" aria-pressed="true"/.test(filtered), "Nodes opened after the Firmware attention link shows the attention filter applied");
    resetWorkshopMemory();

    // No answer yet: neither view invents counts or Add node.
    otaStart("mixed");
    const fwNone = headOf(fwPage("#/hardware/firmware"));
    ok(fwNone.length > 0 && !/data-counts/.test(fwNone) && !/Add node/.test(fwNone), "before the Fleet answer: the Firmware header has no counts and no Add node (as Nodes)");
    eq(shape(fwNone), shape(headOf(wsPage("mixed"))), "…and is the same as the Nodes header without an answer");
    // A failed request keeps the last answer's counts, marked last known on both views.
    manageHub.request(false);
    manageHub.setAnswers("failing");
    manageHub.request(false);
    const fwLast = headOf(fwPage("#/hardware/firmware"));
    const nodesLast = headOf(wsPage("mixed"));
    ok(/data-counts="true" data-historical="true"/.test(fwLast) && /last known/.test(fwLast), "failed request: the Firmware header keeps the last counts, marked last known");
    eq(shape(fwLast), shape(nodesLast), "…exactly as the Nodes header does");
    manageHub.setAnswers("prompt");

    // The card: one icon rail, the version first; informational since OE3 (no actions inside).
    otaStart("mixed");
    const card = /<div class="ref-fwsel"[\s\S]*?<\/section>/.exec(fwPage("#/hardware/firmware"))?.[0] ?? "";
    const rows = card.match(/class="ref-fwsel__row[^"]*"/g) ?? [];
    eq((card.match(/class="ref-fwsel__icon"/g) ?? []).length, rows.length, "every card row has exactly one icon in the rail");
    eq(rows.length, 4, "…selected firmware, how it installs, What's new, Technical information");
    ok(/<div class="ref-fwsel__body"><p class="ref-fwsel__version" data-version="true">0\.2\.3<\/p><p class="ref-fwsel__context" data-context="true">Your hub&#x27;s current firmware<\/p><p class="ref-fwsel__build">Build <span class="ref-mono" data-build="true">b7e41c2a<\/span><\/p><\/div>/.test(card), "the version dominant, then current vs uploaded earlier, then the build (subordinate)");
    ok(!/<button|<a |ref-fwact|ArrowLeftRight|lucide-arrow-left-right/.test(card), "the card holds no action: no switch, no Upload (OE3 clarification)");
    ok(/<summary><span class="ref-fwsel__icon" aria-hidden="true">[\s\S]*?<\/span><span class="ref-fwsel__title">What&#x27;s new<\/span>/.test(card) && /<summary><span class="ref-fwsel__icon" aria-hidden="true">[\s\S]*?<\/span><span class="ref-fwsel__title">Technical information<\/span>/.test(card), "What's new and Technical information: disclosures on the same rail");
    const css = await readFile(path.join(root, "reference/manage/manage.css"), "utf8");
    const rule = (sel) => new RegExp(`\\[data-ngds\\] ${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\{([^}]*)\\}`).exec(css)?.[1] ?? "";
    const iconRule = rule(".ref-fwsel__icon");
    ok(iconRule && /width: var\(--icon-lg\)/.test(iconRule) && !/background|border-radius/.test(iconRule) && /color: var\(--info\)/.test(iconRule), "icons: a fixed rail, cyan, no circular backdrop");
    ok(/\.ref-fwsel__row,\n\[data-ngds\] \.ref-fwsel__more > summary \{[^}]*grid-template-columns: var\(--icon-lg\) minmax\(0, 1fr\)/.test(css) && /\[data-ngds\] \.ref-fwsel__more > summary \{\n  grid-template-columns: var\(--icon-lg\) minmax\(0, 1fr\) auto;/.test(css), "rows and disclosures share the rail column, so text starts on one axis");
    ok(/padding: 0 var\(--space-md\) var\(--space-md\) calc\(var\(--space-md\) \+ var\(--icon-lg\) \+ var\(--space-sm\)\)/.test(css), "an opened disclosure's body starts on the same text axis");
    const narrow = /@media \(max-width: 419\.98px\) \{([\s\S]*?)\n\}/.exec(css)?.[1] ?? "";
    ok(/grid-template-columns: var\(--icon-md\) minmax\(0, 1fr\);/.test(narrow) && /summary \{ grid-template-columns: var\(--icon-md\) minmax\(0, 1fr\) auto; \}/.test(narrow) && /\.ref-fwsel__icon \{ width: var\(--icon-md\); \}/.test(narrow) && /calc\(var\(--space-sm\) \+ var\(--icon-md\) \+ var\(--space-xs\)\)/.test(narrow), "narrow screens: one narrower rail for icons, rows, disclosures and their bodies alike");
    ok(!/ref-fwsel__change|ref-fwupload-entry|ref-fwact/.test(css), "no Change button, in-card icon actions or separate Upload button styles remain");
  }

  /* 6.13 P4.2-OE3: one Hardware toolbar; the Firmware Library found by search; no hero. */
  {
    const { libraryModel: L, libraryNow } = all;
    const LIB = OTA_FIXTURE.library;
    const SHA = Object.fromEntries(LIB.artifacts.map((a) => [`${a.manifest.version}|${a.manifest.build_hash}`, a.manifest.sha256]));
    const CUR = SHA["0.2.3|b7e41c2a"], REBUILD = SHA["0.2.3|5e0f9a13"], OLDER = SHA["0.2.2|4a7d19e3"], USB_OLDER = SHA["0.2.1|0c3b8f52"];
    const wsPage = (scenario) => html(h(screens.WorkshopPage, { args: { location: router.parseHash("#/hardware", { firstJourney: true }), state: p3.get(), world: worldOf(seeds.workshopScenario(scenario).seed), continueSetup: () => {}, addNode: () => {} } }));
    // The toolbar row, its words and the view's own input handlers set aside.
    const toolbarOf = (markup) => /<div class="ref-hwtools" role="search" aria-label="[^"]+"><div class="ref-hwtools__row">[\s\S]*?<\/label>/.exec(markup)?.[0] ?? "";
    const toolShape = (t) => t
      .replace(/aria-label="Find (nodes|firmware)"/, 'aria-label="FIND"')
      .replace(/>(Find a node|Find firmware)</, ">FIND<")
      .replace(/<input ([^>]*)\/?>/, (_, attrs) => `<input ${(attrs.match(/(class|type|enterKeyHint|placeholder)="[^"]*"/g) ?? []).join(" ").replace(/placeholder="[^"]*"/, 'placeholder="FIND"')}/>`);
    otaStart("mixed");
    manageHub.request(false);
    const nodesMarkup = wsPage("update");
    const fwMarkup = fwPage("#/hardware/firmware");
    const nodesTools = toolbarOf(nodesMarkup), fwTools = toolbarOf(fwMarkup);
    ok(nodesTools.length > 0 && fwTools.length > 0, "both views open on a Hardware toolbar beneath the tabs");
    eq(toolShape(fwTools), toolShape(nodesTools), "the Firmware toolbar is the Nodes toolbar: same landmark, search field and markup");
    ok(/placeholder="Find a node"/.test(nodesTools) && /placeholder="Find firmware"/.test(fwTools), "…Find a node / Find firmware");
    ok(/<\/label><button type="button" class="ref-hwfilter"[^>]*aria-controls="hw-filters"/.test(nodesMarkup) && /<\/label><a class="ref-hwfilter" data-action="upload" href="#\/hardware\/firmware\/upload" aria-label="Upload firmware"/.test(fwMarkup), "…with one icon action beside it: Filter on Nodes, Upload on Firmware");
    ok(/<\/nav><div class="ref-hwtools"/.test(fwMarkup), "Firmware: the toolbar follows the tabs directly (no hero, nothing in between)");
    const at = (re) => fwMarkup.search(re);
    ok(at(/class="ref-hwtools"/) < at(/data-group="selected"/) && at(/data-group="selected"/) < at(/data-group="ready"/) && at(/data-group="ready"/) < at(/data-group="other"/), "order: toolbar, selected firmware, Ready to update, Other nodes");
    ok(/<h2 id="fw-sel-title" class="ref-section__title" tabindex="-1">Selected firmware<\/h2><button type="button" class="ref-sectionaction ref-fwlibtoggle"/.test(fwMarkup), "the Library toggle sits beside the Selected firmware heading");
    ok(/<h2 id="fw-ready" class="ref-section__title">Ready to update <span class="ngds-helper">4<\/span><\/h2><button type="button" class="ref-sectionaction" data-action="select-all">Select all ready<\/button>/.test(fwMarkup) && !/ngds-button[^"]*"[^>]*>Select all ready/.test(fwMarkup), "Select all ready: the same compact section action as Library, beside Ready to update (no secondary button)");
    const keepSel = {};
    all.fwMemory.setSelected(keepSel, CUR, ["7C1001"]);
    const oneSel = fwPage("#/hardware/firmware", keepSel);
    ok(/<button type="button" class="ref-sectionaction" data-action="clear">Clear selection<\/button>/.test(oneSel) && !/>Select all ready</.test(oneSel), "…with one node selected it becomes Clear selection, in the same place and style");
    for (const [name, src] of [["Workshop.tsx", "screens/Workshop.tsx"], ["Firmware.tsx", "screens/Firmware.tsx"]]) {
      const code = await readFile(path.join(root, "reference/manage", src), "utf8");
      ok(/<HardwareToolbar/.test(code) && !/className="ref-hwtools"/.test(code), `${name}: renders the one HardwareToolbar (no copy of its markup)`);
    }
    ok(!/ref-fwintro|SchematicArt art="node"/.test(/function Overview[\s\S]*?\n}\n/.exec(await readFile(path.join(root, "reference/manage/screens/Firmware.tsx"), "utf8"))?.[0] ?? "x"), "the overview draws no hero, board or aura");

    // Searching: version, build, full or partial SHA-256; never a selection.
    otaStart("mixed");
    const lib = libraryNow();
    const shas = (q) => L.searchLibrary(lib, q).map((m) => m.entry.sha256);
    const by = (q) => L.searchLibrary(lib, q).map((m) => m.by);
    eq(shas(""), [CUR, REBUILD, OLDER, USB_OLDER], "an empty search lists every stored file, in the library's order");
    eq(shas("   "), shas(""), "…whitespace is an empty search");
    eq([shas("0.2.3"), by("0.2.3")], [[CUR, REBUILD], ["version", "version"]], "by version: both builds of 0.2.3");
    eq(shas("v0.2.2"), [OLDER], "…a leading v is ignored");
    eq([shas("5E0F9A13"), by("5e0f")], [[REBUILD], ["build"]], "by build identity, case ignored, partial");
    eq([shas(OLDER), by(OLDER)], [[OLDER], ["sha"]], "by the full SHA-256");
    eq(shas(`sha256:${USB_OLDER}`), [USB_OLDER], "…with a sha256: prefix");
    eq([shas(OLDER.slice(0, 10)), shas(OLDER.slice(30, 38))], [[OLDER], [OLDER]], "by a partial SHA-256 (its start or any part)");
    eq(shas("0.2.3 (5e0f9a13)"), [REBUILD], "a firmware label (version and build) finds that one build");
    const short = OLDER.slice(40, 43);
    eq(shas(short), lib.entries.filter((e) => e.version.includes(short) || e.build_hash.includes(short)).map((e) => e.sha256), `fewer than ${L.SHA_SEARCH_MIN} hex digits never match a SHA-256 by chance`);
    eq([shas("zzzz"), shas("0.9"), shas("latest")], [[], [], []], "no match: nothing, never an outside release");
    eq(L.shaMatch(OLDER, OLDER.slice(30, 38)), { start: 30, end: 38 }, "the matched part of a SHA-256 is located for display");
    eq(lib.entries.map((e) => e.sha256), [CUR, REBUILD, OLDER, USB_OLDER], "searching leaves the library as it was");

    // The library's markup: P3 pick treatment, builds told apart, honest empty states.
    const libPage = (query, library = lib, selected = CUR) => html(h(firmwareScreens.FirmwareLibrary, { library, query, selected, focusOnOpen: false, onChoose: () => {}, onClearSearch: () => {}, onLeave: () => {}, onDismiss: () => {} }));
    const allLib = libPage("");
    eq((allLib.match(/data-fwopt="true"/g) ?? []).length, 4, "library open with an empty search: all four stored files");
    ok(/id="fw-library" role="region" aria-label="Firmware library"/.test(allLib) && /aria-live="polite"[^>]*>Firmware on your hub · 4 files</.test(allLib), "…a labelled region whose count is announced");
    eq((allLib.match(/aria-current="true"/g) ?? []).length, 1, "…exactly one file marked selected");
    ok(new RegExp(`data-sha="${CUR}" data-current="true" data-by="all" aria-current="true"`).test(allLib) && /0\.2\.3<span class="ngds-sr-only">, selected<\/span>/.test(allLib), "…the selected file says so to assistive technology");
    eq((allLib.match(/data-kind="builds">2 builds of 0\.2\.3</g) ?? []).length, 2, "two builds of one version: each says so");
    ok(/data-twin="true">Build <span class="ref-mono">b7e41c2a<\/span>/.test(allLib) && /data-twin="true">Build <span class="ref-mono">5e0f9a13<\/span>/.test(allLib), "…and shows its build identity first");
    eq([(allLib.match(/data-kind="current">Current on your hub</g) ?? []).length, (allLib.match(/data-kind="uploaded">Uploaded \d+ [A-Z][a-z]{2} \d{4}</g) ?? []).length], [1, 3], "the current hub file and the previously uploaded ones, with their dates");
    ok(/data-kind="usb"/.test(allLib) && (allLib.match(/data-kind="ota"/g) ?? []).length === 3 && (allLib.match(/data-kind="older">Older release</g) ?? []).length === 2, "compatibility and older releases, per file");
    ok(/Only firmware stored on your hub is listed\./.test(allLib) && !/\b(latest|newest|download|available online|internet)\b/i.test(visible(allLib)), "only the hub's own files; no outside release implied");
    const reSel = libPage("", lib, OLDER);
    ok(new RegExp(`data-sha="${OLDER}"[^>]*aria-current="true"`).test(reSel) && (reSel.match(/aria-current="true"/g) ?? []).length === 1, "the mark follows the selected SHA-256");
    const shaLib = libPage(OLDER.slice(30, 38));
    eq((shaLib.match(/data-fwopt="true"/g) ?? []).length, 1, "a SHA-256 search: the one file");
    ok(new RegExp(`data-sha-match="true">${OLDER.slice(0, 30)}<mark>${OLDER.slice(30, 38)}</mark>${OLDER.slice(38)}<`).test(shaLib) && /1 file matches “/.test(shaLib), "…its full SHA-256 shown, the match marked");
    const none = libPage("zzzz");
    ok(/data-empty="search"/.test(none) && /No firmware matches “zzzz”/.test(none) && />Clear search</.test(none) && !/data-fwopt/.test(none), "no match: one compact empty state with Clear search");
    ok(/data-empty="library"/.test(libPage("", { listable: true, entries: [] }, null)) && /isn&#x27;t listing its stored firmware/.test(libPage("", { listable: false, entries: [] }, null)), "an empty or unlisted library says why");

    // Choosing by SHA-256 (the same file keeps the node selection; another clears it) is
    // exercised in the browser (ds-v2-manage-p42-evidence.mjs, groups oe3-*).
    const css = await readFile(path.join(root, "reference/manage/manage.css"), "utf8");
    const rule = (sel) => new RegExp(`\\[data-ngds\\] ${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\{([^}]*)\\}`).exec(css)?.[1] ?? "";
    ok(/border-color: var\(--selection-indicator\)/.test(rule('.ref-fwlib__item[aria-current="true"]')) && /background: var\(--selection-bg\)/.test(rule('.ref-fwlib__item[aria-current="true"]')), "the selected file wears the P3 selection treatment");
    ok(/min-height: var\(--touch-target-min\)/.test(rule(".ref-sectionaction")) && /min-height: var\(--touch-target-min\)/.test(rule(".ref-fwlib__item")) && /width: var\(--touch-target-min\)/.test(rule(".ref-hwfilter")), "Library, each file and Upload keep the minimum touch target");
    ok(!/\.ref-fwintro \{|\.ref-fwintro__title/.test(css), "no hero layout remains for the overview");
    ok(/:is\([^)]*\.ref-fwlibtoggle__chev[^)]*\) \{ transition: none; \}/.test(css), "reduced motion: the Library chevron turns without transition");
  }
}

/* ---------- 7. Living Node Configuration (W07.1–2) ---------- */
{
  const { configurationHub: config, configModel: model } = all;
  const id = "90723C";
  const node = () => p3.get().installation.nodes[id];
  const read = (key = id) => config.get().nodes[key];
  const intervals = () => read().profile.body.intervals;
  const fleetItem = (key) => compose("household", CONDITIONS[0]).response.items.find((i) => i.node_id === key);
  const recorded = JSON.parse(await readFile(path.join(root, "reference/manage/fixtures/configuration-hub.json"), "utf8"));
  for (const seed of seedFile.seeds) {
    start(seed.id);
    for (const n of seed.nodes.filter((x) => x.provisioning === "provisioned")) {
      const r = read(n.nodeId);
      const profile = recorded.profiles[recorded.installations[seed.id][n.nodeId]];
      eq(r.profile, profile, n.nodeId + " · actual actions and revision");
      eq(Object.keys(profile.keys), [...new Set(n.channels.map((c) => c.instanceKey))], n.nodeId + " · physical roster");
      eq(Object.keys(profile.body.intervals), Object.values(profile.keys), n.nodeId + " · exactly one interval per device");
      eq(r.phase, n.sync, n.nodeId + " · technical state from configuration evidence");
    }
  }
  start("household");
  const target = { name: "Tank", gardenId: "backyard", systemId: "raised-bed" };
  const original = node();
  ok(!config.patch(id, { ...target, name: " " }, "saved") && !config.patch(id, { ...target, name: "a".repeat(101) }, "saved"), "name validation");
  ok(!config.patch(id, { ...target, gardenId: "terrace" }, "saved"), "cross-Garden system rejected");
  ok(config.patch(id, target, "refused") && !config.patch(id, target, "saved"), "one metadata request");
  config.tick();
  eq(node(), original, "refusal retains authoritative metadata");
  ok(config.patch(id, target, "lost"), "response lost");
  config.tick();
  eq(node(), original, "no optimistic mutation");
  ok(read().patch.state === "unknown" && !config.patch(id, target, "saved"), "no blind PATCH retry");
  config.tick();
  eq(node(), { ...original, ...target }, "new snapshot, same applied revision and channels");
  eq(fleetItem(id).placement.system_id, target.systemId, "Fleet uses the confirmed placement");
  eq(Object.keys(p3.get().operations), [], "metadata has no setup attempt");
  eq(read().op, undefined, "metadata has no command");
  const offline = "71E4C9";
  const technical = fleetItem(offline).technical_context;
  ok(config.patch(offline, target, "saved"), "metadata remains immediate on an offline node");
  config.tick();
  eq(fleetItem(offline).technical_context, technical, "moving preserves power and contact");
  eq(read(offline).phase, "in_sync", "offline is not a sync verdict");
  eq(model.intervalOptions("battery", { air_1: 300 }), [300, 900], "battery-safe presets");
  eq(model.intervalOptions("wired", { a: 45 }), [10, 30, 45, 60, 300, 900], "custom interval retained");
  ok(!config.change(offline, 3, { air_1: 60 }, "applied"), "battery minimum enforced in adapter");
  ok(!config.change("C4A012", 3, { air_1: 60 }, "applied"), "no sensor change for camera");
  const requested = { ...intervals(), ph_1: 60 };
  ok(!config.change(id, 3, { ph_1: 60 }, "applied"), "no partial device set");
  ok(!config.change(id, 3, { ...requested, ph_1: 0 }, "applied"), "unsupported value");
  ok(config.change(id, 3, requested, "applied"), "submit interval-only change");
  const op = read().op;
  ok(!config.change(id, 3, requested, "applied") && !config.change(id, 4, { ...requested, ph_1: 300 }, "applied"), "duplicate and conflicting changes blocked");
  eq([read().phase, read().desired, read().applied, intervals().ph_1], ["pending_delivery", 4, 3, 30], "HTTP success is not applied");
  p3.setConnectivity("unavailable");
  config.tick();
  ok(!config.patch(id, target, "saved") && read().phase === "pending_delivery", "hub loss freezes evidence");
  p3.setConnectivity("connected");
  config.tick();
  eq([read().phase, intervals().ph_1], ["pending_ack", 30], "delivery alone is not confirmation");
  config.tick();
  eq([read().phase, read().applied, intervals()], ["in_sync", 4, requested], "applied revision read");
  eq(read().profile.body.devices, recorded.profiles[0].body.devices, "physical configuration preserved");
  eq(read().op.commandId, op.commandId, "operation identity stable");
  const confirmed = read().read;
  eq(model.reconcile(op, confirmed, 3), "in_sync", "matched evidence");
  for (const [label, alter] of Object.entries({
    command: (r) => { r.command.command_id += "-older"; },
    node: (r) => { r.command.node_id = offline; },
    generation: (r) => { r.generation++; },
    kind: (r) => { r.command.cmd_type = "ota"; },
    version: (r) => { r.command.config_version--; },
    sent: (r) => { r.state.sent_version--; },
    applied: (r) => { r.state.applied_version--; },
    revision: (r) => { r.revision.config_version--; },
    payload: (r) => { r.revision.intervals.ph_1 = 10; },
    ack: (r) => { r.command.ack_status = null; },
    source: (r) => { r.state.confirmation_source = null; },
    superseded: (r) => { r.command.delivery_status = "superseded"; },
    newer: (r) => { r.state.desired_version++; },
  })) {
    const stale = structuredClone(confirmed);
    alter(stale);
    eq(model.reconcile(op, stale, 3), ["superseded", "newer"].includes(label) ? "superseded" : "unknown", label + " mismatch never promotes");
  }
  for (const outcome of ["rejected", "expired", "unknown"]) {
    start("household");
    ok(config.change(id, 3, requested, outcome), outcome + " accepted");
    config.tick();
    config.tick();
    eq([read().phase, read().applied, intervals().ph_1], [outcome, 3, 30], outcome + " retains prior revision");
    const held = registration => all.fwModel.lookOf(p3.get(), id, registration).configurationUnknown;
    eq(held(read()), outcome === "unknown", outcome + " · qualify only an unconfirmed configuration");
    if (outcome === "unknown") {
      ok(!held({ ...read(), generation: read().generation + 1 }), "exclude another registration");
      ok(!held({ ...read(), op: { ...read().op, nodeId: "OTHER" } }), "exclude a foreign operation");
      ok(!held({ ...read(), op: { ...read().op, version: 3 } }), "exclude a previous revision");
    }
    ok(!config.change(id, 4, requested, "applied"), outcome + " prevents identical desired resubmission");
    if (outcome === "rejected") eq(fleetItem(id).operator.primary_reason.code, "config_rejected", "Fleet reflects rejection");
    eq(config.change(id, 4, { ...requested, ph_1: 300 }, "applied"), outcome !== "unknown", outcome + " admission of a distinct edit");
    config.tick();
    config.tick();
    if (outcome !== "unknown") eq(read().applied, 5, "newer revision can confirm after " + outcome);
  }
  start("update");
  const updateId = "7C1001";
  const edit = { ...read(updateId).profile.body.intervals, ph_1: 60 };
  all.otaHub.start("blocked", "success", "update");
  ok(!config.change("7C1002", 3, { ec_1: 60 }, "applied"), "another client's config blocks submission");
  all.otaHub.start("running_one", "success", "update");
  ok(config.change(updateId, 3, edit, "applied"), "unresolved firmware admits a held change");
  config.tick();
  eq(read(updateId).phase, "pending_delivery", "firmware hold prevents delivery");
  start("update");
  all.otaHub.start("mixed", "success", "update");
  ok(config.change(updateId, 3, edit, "applied"), "new configuration accepted");
  eq(all.statusNow().nodes.find((n) => n.node_id === updateId).ota_blocked_reason, "config_pending", "active config also blocks OTA");
}

// P4.3b — exact applied revision → P3 session → full review → original registration.
{
  const { guard, wiring, submission, edit, resolve, configurationHub: config } = all;
  const id = "90723C";
  function open(apply = "delayed", scenario = "household", mode = "stored") {
    const seed = all.withHardware(seeds.hubSeedOf(scenario), scenario, mode, all.hardwareRefusal);
    p3.reset({ hardware: "hub_usb", apply, installation: "first_run", camera: "ready", seed });
    manageHub.start(scenario);
    return p3.get();
  }
  const installed = () => p3.get().installation.nodes[id];
  const begin = (nodeId = id) => edit.seedEdit(p3.get(), nodeId).begin();
  const initial = open();
  const original = installed();
  const draft = begin();
  const { wiring_plan: plan, body } = original.revision;
  const rendered = html(h(all.StoredWiring, { state: initial, id }));
  ok(rendered.includes(plan.plan_fingerprint) && rendered.includes("Applied revision 3"), "inspect stored fingerprint and provenance");
  ok(!/Apply changes|Everything.s ready|Power up your node/.test(rendered), "inspection offers no edit gates");
  ok(p3.get() === initial && !draft.review && !draft.plan, "inspecting or seeding never writes or attests");
  eq([draft.nodeId, draft.edit.generation, draft.name, draft.gardenId, draft.systemId],
    [id, original.generation, original.name, original.gardenId, original.systemId], "original identity and placement");
  eq(draft.resolution.instances.map(i => i.key), plan.devices.map(d => d.instance_key), "exact physical keys");
  eq(draft.intervals, Object.fromEntries(plan.devices.map(d => [d.instance_key, body.intervals[d.device_id]])), "intervals by instance");
  ok(Object.values(begin("4F21A0").intervals).includes(45), "retained non-preset interval");
  ok(edit.sameHardware(draft.resolution, original) && guard.guardStep("measure", draft, initial).ok, "unchanged starting point");
  ok(!guard.guardStep("review", draft, initial).ok && !submission.draftContent(draft, initial), "no shortcut from stored plan");
  for (const [caseName, mutate] of Object.entries({
    generation: n => n.generation++,
    applied: n => n.appliedVersion++,
    node: n => { n.revision.wiring_plan.node_id = "4F21A0"; },
    recipe: n => n.revision.wiring_plan.devices[0].recipe_version++,
    instance: n => { n.revision.wiring_plan.devices[0].instance_key = "unknown"; },
    calibration: n => { n.revision.body.calibration = { offset: 2 }; },
    interval: n => { n.revision.body.intervals.ph_1 = 800; },
    version: n => n.revision.wiring_plan.planner_version++,
    provenance: n => { n.revision.wiring_plan.devices[0].match_provenance.match_evidence = {}; },
    unknown: n => { n.revision.body.new_field = true; },
  })) {
    const n = structuredClone(original);
    mutate(n);
    const state = { ...initial, installation: { ...initial.installation, nodes: { ...initial.installation.nodes, [id]: n } } };
    ok("reason" in edit.seedEdit(state, id), caseName + " cannot seed a lossy edit");
  }
  for (const mode of ["manual", "missing", "conflict", "legacy"]) {
    const state = open("delayed", "household", mode);
    ok("reason" in edit.seedEdit(state, id), mode + " refuses direct entry");
    if (mode === "manual") ok(html(h(all.StoredWiring, { state, id })).includes("Stored plan unavailable"), "no fallback planner");
  }
  open("delayed", "small");
  const air = begin("41D0A3");
  eq([air.resolution.selected.length, air.resolution.instances.length], [3, 1], "BME280 is one resolution");
  const less = resolve.toggleMeasurement(air.resolution, "humidity");
  ok(edit.sameHardware(less, p3.get().installation.nodes[air.nodeId]), "shared device still present");
  eq(resolve.physicalSummary(less)[0].also, ["humidity"], "additional output disclosed");

  function reviewed(apply) {
    open(apply);
    const d = begin();
    d.resolution = resolve.toggleMeasurement(d.resolution, "water_level_switch");
    d.plan = guard.requestPlan(d, p3.get());
    const proposed = d.plan.plan;
    const prepared = wiring.wireFromPlan({ ...wiring.emptyReview(proposed.plan_fingerprint, id), prepared: true });
    const checked = wiring.attestInspection(prepared, proposed, wiring.inspectionItems(proposed).map(i => i.id));
    const powerMarker = p3.powerRestored(id);
    p3.tick();
    d.review = { ...checked, powerMarker, returned: p3.announcementAfter(id, powerMarker) };
    ok(guard.guardStep("review", d, p3.get()).ok, apply + " valid shared P3 review");
    const content = submission.draftContent(d, p3.get());
    return { d, post: { ...content, requestKey: all.newRequestKey(d) } };
  }
  const { d, post } = reviewed("delayed");
  const invalid = [
    { ...d, boardChecked: false }, { ...d, name: "Different" },
    { ...d, review: { ...d.review, fingerprint: plan.plan_fingerprint } },
    { ...d, review: { ...d.review, returned: { ...d.review.returned, seq: 9999 } } },
    { ...d, review: { ...d.review, checks: [] } },
    { ...d, resolution: resolve.toggleMeasurement(d.resolution, "ph") },
  ];
  for (const bad of invalid) {
    ok(!guard.guardStep("review", bad, p3.get()).ok, "stale or incomplete evidence blocks Review");
    eq(p3.submitConfig(post, bad).status, 422, "also enforced at the fixture boundary");
  }
  eq(p3.submitConfig(post).status, 422, "no post without review");
  eq(p3.submitConfig({ ...post, sensors: { ...post.sensors, intervals: {} } }, d).status, 422, "interval mismatch");
  eq(Object.keys(p3.get().operations).length, 0, "no operation for invalid evidence");
  const { attempt } = p3.submitConfig(post, d);
  eq(attempt.configKey, submission.configIdentity(post), "one identity for base, request, intervals and plan");
  eq([installed().desiredVersion, installed().appliedVersion, installed().applied.sensors], [4, 3, 3], "requested ≠ applied");
  eq(installed().revision, original.revision, "stored plan unchanged while pending");
  ok(!p3.get().trace.some(t => t.call.startsWith("PATCH")), "no registration metadata writes");
  ok("reason" in edit.seedEdit(p3.get(), id), "pending blocks new edit");
  eq(p3.submitConfig(post, d).status, 422, "no duplicate on re-entry");
  eq(p3.submitConfig({ ...post, requestKey: all.newRequestKey(d) }, d).status, 422, "no bypass with fresh key");
  eq(Object.keys(p3.get().operations), [attempt.commandId], "one command");
  for (let i = 0; i < 4; i++) p3.advance(attempt.commandId);
  const read = p3.readOperation(attempt.commandId);
  eq(all.applyView({ attempt, read }).kind, "succeeded", "authoritative success");
  for (const changed of [{ command_id: "other" }, { config_version: 8 }, { generation: 4 }]) {
    const stale = { ...read, command: { ...read.command, ...changed } };
    ok(all.applyView({ attempt, read: stale }).kind !== "succeeded", "wrong command identity cannot confirm");
  }
  eq(all.applyView({ attempt, read, stale: true }).kind, "unknown", "no success from cache");
  eq(installed().revision.wiring_plan.plan_fingerprint, post.sensors.expectedFingerprint, "correct plan promoted");
  eq([installed().applied.sensors, begin().edit.applied], [2, 4], "reopen on confirmed revision");
  eq([installed().name, installed().gardenId, installed().systemId, installed().generation],
    [original.name, original.gardenId, original.systemId, original.generation], "no new registration or assignment");
  for (const outcome of ["rejected", "expired", "superseded", "hub_disconnect", "response_lost", "config_pending"]) {
    const x = reviewed(outcome);
    const result = p3.submitConfig(x.post, x.d);
    const op = Object.values(p3.get().operations)[0];
    if (outcome === "response_lost") {
      eq(result.status, "network_error", "lost response");
      eq(p3.reconcileSubmission(id, "wrong").attempt, null, "no unrelated adoption");
      eq(p3.reconcileSubmission(id, x.post.requestKey).attempt, op.attempt, "recover exact request");
    }
    if (outcome === "config_pending") eq(result.active, op.attempt, "adopt prior operation");
    for (let i = 0; i < 5; i++) p3.advance(op.attempt.commandId);
    const view = all.applyView({ attempt: op.attempt, read: p3.readOperation(op.attempt.commandId) });
    if (["expired", "superseded", "rejected"].includes(outcome)) eq(view.kind, outcome, "terminal outcome");
    eq(installed().applied.sensors, view.kind === "succeeded" ? 2 : 3, outcome + " preserves applied truth");
  }
  const changed = reviewed("plan_changed");
  eq(p3.submitConfig(changed.post, changed.d).error, "wiring_plan_changed", "planner recomputes at submission");
  eq([installed().desiredVersion, Object.keys(p3.get().operations).length], [3, 0], "409 no revision or command");
  ok(!guard.guardStep("review", changed.d, p3.get()).ok, "old review invalid");
  const race = reviewed("delayed");
  ok(config.change(id, 3, { ...installed().revision.body.intervals, ph_1: 60 }, "applied"), "concurrent interval change");
  config.tick();
  eq(p3.submitConfig(race.post, race.d).status, 422, "stale base cannot overwrite newer revision");
}

// P4.3c.1. Drive the same management store as the browser, including
// split request / response and independently observed measurement inventory.
{
  const { cal, calModel: model, calFixtures: fixtures } = all;
  const service = cal.calibrationHub;
  const row = (key = "ph_1") => service.get()["90723C/" + key];
  const startCase = (mode = "active") => {
    const seed = fixtures.installationFor(seeds.hubSeedOf("household"), mode);
    p3.reset({ hardware: "hub_usb", apply: "immediate", installation: "first_run", camera: "ready", seed });
    manageHub.start("household", mode);
  };
  const send = (kind, input) => service.request(row(), kind, input);
  const advance = (count = 1) => { for (let i = 0; i < count; i++) service.tick(); };
  const begin = (mode) => { startCase(mode); ok(send("start"), "explicit start " + mode); advance(3); };
  const review = (mode) => {
    begin(mode);
    ok(send("capture", "4"), "point A");
    advance(3);
    ok(send("capture", "7"), "point B");
    advance();
  };
  const save = (mode) => { review(mode); ok(send("save"), "submit fit"); advance(); };
  eq(model.ph.reference.presets, [4, 7, 10], "recipe values");
  startCase("blocked");
  ok(!send("start") && cal.blocker(row()).includes("on-demand"), "battery refusal");
  startCase("busy");
  ok(!send("start") && cal.calibrating(row("ph_2")), "single session even across devices");
  startCase("multiple");
  const other = row("ph_2");
  ok(other.target.instance !== row().target.instance && !other.active, "separate physical targets");
  ok(!row().session && !send("capture", "4"), "opening is inert");
  ok(send("start") && !send("start") && !service.request(other, "start"), "start latch across devices");
  advance();
  ok(!send("capture", "4") && !service.request(other, "start"), "awaiting stream");
  ok(!cal.calibrating({ ...row(), workflow: undefined }), "no exemption without inventory workflow");
  ok(!cal.calibrating({ ...row(), workflow: { ...row().workflow, session_id: "other" } }), "wrong session");
  const before = installWorld.buildInstallWorld(p3.get());
  const target = installWorld.channelRouteId("90723C", "ph_1");
  const projected = cal.projection(before, service.get());
  eq(projected.measurements.get(target).freshness, "Calibration in progress", "target exempt in session");
  ok([...before.measurements].every(([id, m]) => id === target || projected.measurements.get(id)?.freshness !== "Calibration in progress" && m), "no other exemption");
  advance();
  ok(!send("capture", "4"), "samples alone");
  advance();
  const { target: t, session: s, observation: obs } = row();
  for (const change of [{ node: "another" }, { device: "ph_2" }, { generation: 8 }, { instance: "new" },
    { revision: -1 }, { index: 1 }, { session: "old" }, { samples: -1 }]) {
    ok(!model.validateCapture(t, s, { ...obs, ...change }, "4", false).enabled, "stale " + JSON.stringify(change));
  }
  for (const change of [{ stability: null }, { status: "streaming" }, { device_id: "ph_2" }, { sensor_class: "analog_ec" }])
    ok(!model.validateCapture(t, { ...s, ...change }, obs, "4", false).enabled, "contradiction " + JSON.stringify(change));
  ok(!send("capture", "") && !send("capture", "NaN") && !send("capture", "Infinity"), "explicit finite reference");
  eq(model.referenceOptions(model.ph.reference).map(o => o.value), ["4.00", "7.00", "10.00"], "only recipe shortcuts");
  for (const [entered, expected] of [["4.01",4.01], ["6,86",6.86], ["7.01",7.01], ["9.18",9.18], ["7.0001",7.0001]]) {
    const result = model.validateCapture(t, s, obs, entered, false);
    ok(result.enabled && result.value.canonical === expected, "explicit decimal " + entered);
    eq(model.referenceDigits(String(expected), model.ph.reference), String(expected), "display preserves " + entered);
    ok(!model.validateCapture(t, s, undefined, entered, false).enabled, "custom needs evidence " + entered);
  }
  for (const invalid of [" ", "4,0.1", "6,8,6", "7abc", "0x4", "4 1", "1e999"])
    ok(!send("capture",invalid), "refuse malformed or non-finite " + invalid);
  ok(send("capture", "4,01") && !send("capture", "7") && !row().session.reference_points.length, "custom value waits for response");
  advance();
  eq(row().session.reference_points[0].reference_value, 4.01, "confirmed canonical point");
  ok(!send("capture", "7") && !send("save"), "old stable flag cannot unlock next point");
  advance(2);
  ok(!send("capture", "4.010") && !send("capture", "4,010") && send("capture", "7"), "distinct solution");
  advance();
  const points = row().session.reference_points;
  ok(!model.preview([points[0], { ...points[1], stable_mean: points[0].stable_mean }]), "singular fit");
  const chart = model.comparison(points, row().active);
  eq([chart.left, chart.right], [1300, 2250], "intersection only");
  ok(Math.abs(chart.next[1] - 4.01) < 1e-8 && chart.current[0] === 1300 * row().active.detail.slope + row().active.detail.offset, "preview and old mapping");
  const outside = { ...row().active, detail: { ...row().active.detail,
    reference_points: points.map(p => ({ ...p, stable_mean: p.stable_mean + 3000 })) } };
  ok(!model.comparison(points, outside), "no extrapolation outside common raw domain");
  // OE2 cards stay in capture order even when the graph runs the other way.
  const original = row().active;
  for (const pair of [points, points.slice().reverse(), points.map((p,i) => ({ ...p, reference_value: i ? 4 : 10 }))]) {
    const readings = model.referenceReadings(t, pair, original);
    for (const [i,r] of readings.entries()) {
      eq(r.point, pair[i], "card bound to confirmed reference " + i);
      eq(r.current, original.detail.slope * pair[i].stable_mean + original.detail.offset, "current at captured signal");
      ok(Math.abs(r.next - pair[i].reference_value) < 1e-10, "preview at same signal");
    }
  }
  for (const bad of [undefined, outside, { ...original, detail: undefined }, ...[
    { calibration_id: "unrelated" }, { status: "pending_apply" }, { device_id: "ph_2" }, { sensor_class: "analog_ec" },
    { slope: Infinity }, { offset: NaN }, { reference_points: [] },
  ].map(change => ({ ...original, detail: { ...original.detail, ...change } }))]) {
    ok(model.referenceReadings(t,points,bad).every(r => r.current === null && r.next !== null), "no invented or extrapolated previous value");
  }
  const partial = model.referenceReadings(t,[points[0],{ ...points[1],stable_mean: 900 }],original);
  ok(partial[0].current !== null && partial[1].current === null, "individual support limited to active domain");
  const previous = row().active;
  ok(send("save") && !send("save") && !row().candidate, "no optimistic candidate");
  advance();
  const { candidate, record } = row();
  ok(cal.pending(row()) && !cal.calibrating(row()) && row().active === previous && !send("start"), "pending blocks restart without exemption");
  eq(cal.projection(before, service.get()).measurements.get(target), before.measurements.get(target), "pending alone no exemption");
  const id = candidate.saved.calibration_id;
  const active = { ...record, status: "active" };
  for (const change of [{ calibration_id: "other" }, { device_id: "ph_2" }, { session_context: {} }, { slope: 0 },
    { reference_points: points.slice().reverse() }, { status: "superseded" }])
    eq(model.outcome(t, candidate, { ...active, ...change }, id), "unknown", "wrong record " + Object.keys(change));
  eq(model.outcome(t, candidate, active, "old"), "unknown", "active inventory must agree");
  eq(model.outcome({ ...t, generation: -1 }, candidate, active, id), "unknown", "wrong registration");
  advance();
  eq([row().result, row().active.calibration_id], ["confirmed", id], "exact promotion");
  service.dismiss(row());
  eq(cal.projection(before, service.get()).measurements.get(target).reading.status, "waiting", "old samples never relabelled");
  ok(service.request(other, "start") && !row().session, "independent devices");
  startCase();
  const retained = row().active;
  const existing = all.configurationHub.get().nodes[t.node];
  ok(all.configurationHub.change(t.node, existing.applied, { ...existing.profile.body.intervals, ph_1: 60 }, "applied"), "interval edit");
  ok(!send("start"), "wait for confirmed applied device");
  manageHub.respond();
  manageHub.respond();
  ok(row().active === retained && cal.current(row()) && send("start"), "same device after interval-only change");
  review("first");
  ok(!row().active && !model.comparison(row().session.reference_points).current, "no invented old mapping");
  review("missing");
  ok(row().active && !model.comparison(row().session.reference_points, row().active), "no guessed coefficients");
  ok(send("abort") && !send("abort"), "abort latch");
  advance();
  ok(!row().session && row().active, "discard keeps active");
  review("close");
  ok(row().notice.includes("enough") && row().session.reference_points.length === 1 && !send("save"), "422 needs recapture");
  advance(2);
  ok(send("capture", "7"), "new signal may retry");
  begin("loss");
  const locked = row();
  ok(model.validateCapture(locked.target,locked.session,locked.observation,"6,86",false).enabled, "ready before movement");
  advance();
  ok(!service.request(locked,"capture","6,86") && !send("capture","6,86"), "loss closes both stale and fresh requests immediately");
  eq(row().session.session_id, locked.session.session_id, "same session through movement");
  advance();
  ok(send("capture","6,86"), "new stable evidence re-enables capture");
  for (const mode of ["unstable", "timeout", "ended", "stale"]) {
    begin(mode);
    ok(!send("capture", "7"), "no capture " + mode);
    if (mode === "timeout") ok(row().session.timeout_warning && cal.calibrating(row()), "warning keeps session");
  }
  begin();
  p3.setConnectivity("unavailable");
  ok(!send("capture", "7"), "offline");
  p3.setConnectivity("connected");
  ok(!send("capture", "7"), "connection alone cannot restore stability");
  service.check(row());
  advance(2);
  ok(send("capture", "7"), "fresh observation after check");
  for (const mode of ["rejected", "pending", "unknown", "mismatch", "lost_save"]) {
    save(mode);
    const old = row().active;
    advance();
    ok(row().active === old && !send("save"), "retain previous " + mode);
    if (mode === "rejected") eq(row().result, "invalid", "rejected candidate");
    if (mode === "mismatch") eq(row().result, "unknown", "mismatched candidate");
    if (mode === "pending") {
      ok(send("invalidate") && !send("invalidate"), "explicit invalidate");
      advance();
      ok(row().invalidated && row().active === old, "previous unchanged");
    }
    if (mode === "unknown" || mode === "lost_save") {
      ok(!send("start"), "uncertain result never retries");
      service.check(row());
      advance();
      eq(row().result, "confirmed", "recover exact candidate");
    }
  }
  for (const kind of ["start", "capture", "abort"]) {
    begin("lost_" + kind);
    if (kind !== "start") { ok(send(kind, "7"), "send " + kind); advance(); }
    const stale = row();
    ok(stale.lost === kind && !send(kind, "7"), "unknown " + kind);
    service.check(stale);
    ok(!row().lost && !service.request(stale, kind, "7"), "late callback refused");
  }
}

// The same device and revision must survive every boundary of the two
// interpretation paths. A successful POST alone cannot promote either.
{
  const { cal, calModel: model, calFixtures, ranges, configurationHub: config, configModel } = all;
  const open = (mode) => {
    const seed = all.withHardware(seeds.hubSeedOf("household"), "household", "stored", all.hardwareRefusal);
    p3.reset({ hardware: "hub_usb", apply: "immediate", installation: "first_run", camera: "ready",
      seed: calFixtures.installationFor(seed, mode) });
    manageHub.start("household", mode);
  };
  const service = cal.calibrationHub;
  const probe = () => service.get()["3A11F0/ec_1"];
  const spec = model.ec.reference;
  eq(model.referenceOptions(spec).map(o => o.value), ["1.413","2.760"], "EC shortcuts");
  for (const value of [1413, 2760, 1789]) {
    eq(spec.toCanonical(Number(spec.formatDisplay(value))), value, "EC round trip");
  }
  open("first");
  ok(!probe().active && service.request(probe(),"start"), "EC first");
  for (let i = 0; i < 3; i++) service.tick();
  ok(service.request(probe(),"capture","1,413") && !service.request(probe(),"capture","2.76"), "EC latch");
  for (let i = 0; i < 3; i++) service.tick();
  eq(probe().session.reference_points[0].reference_value,1413,"EC canonical capture");
  ok(!service.request(probe(),"capture","1.4130"), "EC duplicate canonical value");
  ok(service.request(probe(),"capture","2.760"), "distinct EC reference");
  service.tick();
  eq(probe().session.reference_points[1].reference_value,2760,"EC second");
  open("active");
  const mixed = service.get();
  ok(!!probe().active && service.request(mixed["5C02B7/ec_1"],"start") &&
    !service.request(mixed["5C02B7/ph_1"],"start"), "one session per mixed node");

  const { bed, terrace } = calFixtures;
  const registration = (id = bed) => config.get().nodes[id];
  const guide = () => registration().range;
  function capture(input) {
    config.tick();
    const d = guide();
    ok(d.phase === "fresh" && !ranges.freshReading(d,d.sample.received + 61000), "bounded LAST");
    const expired = ranges.nextRange(d,d.sample.received + 61000);
    eq(ranges.nextRange({ ...expired, phase:"waiting" },d.sample.received + 62000).phase,"stale","no replay");
    ok(config.range(bed, registration(), { ...d, phase: "capturing", input }), "request anchor");
    config.tick();
  }
  open("unsynced");
  ok(!config.range(bed,registration(),ranges.newRange(bed,"soil_1",registration())), "no unsynced anchors");
  for (const mode of ["soil","increasing","generic","equal"]) {
    open(mode);
    const generic = mode === "generic";
    const device = generic ? "analog_1" : "soil_1";
    const base = registration();
    const draft = ranges.newRange(bed,device,base);
    for (const patch of [{generation:99},{revision:999},{instance:"wrong"},{device:"ph_1"}]) {
      ok(!config.range(bed,base,{ ...draft,...patch }),"mismatched range " + JSON.stringify(patch));
    }
    ok(config.range(bed,base,{ ...draft,phase:"waiting",unit:generic ? "cm" : "%" }), "start");
    capture("-10,25");
    capture("80");
    const d = guide();
    const params = ranges.applyRange(d);
    if (mode === "equal") {
      ok(!params && !config.scale(bed,registration(),"applied"), "identical anchors");
      continue;
    }
    eq([params.v_min,params.v_max,params.out_min,params.out_max], [1200,3200,
      generic ? -10.25 : mode === "soil" ? 100 : 0, generic ? 80 : mode === "soil" ? 0 : 100], "direction " + mode);
    ok(!ranges.applyRange({ ...d,points:d.points.slice().reverse() }), "wrong reading order");
    eq(ranges.previousOutput(params,1200,"V"),null,"no misleading comparison");
    eq(ranges.previousOutput(params,1200,params.unit),String(params.out_min),"lower bound");
    const prev = registration();
    ok(config.scale(bed,prev,"applied") && !config.scale(bed,prev,"applied"), "one push");
    config.tick();
    eq(registration().profile.body, base.profile.body,"pending retains base");
    config.tick();
    const { op, read, profile, phase } = registration();
    eq(phase,"in_sync","confirmed params");
    eq(profile.body.devices[device].params,params,"actual params");
    eq(profile.body.intervals,base.profile.body.intervals,"unchanged timing");
    eq(configModel.reconcile(op,{ ...read,revision:{ ...read.revision,body:base.profile.body } },base.applied),
      "unknown","wrong body despite matching command");
    ok(!config.range(bed,registration(),d),"no old draft replay");
  }
  open("camera");
  const initial = registration(terrace);
  const request = { ...initial.profile.body.camera, snapshot_interval:900 };
  ok(config.camera(terrace,initial,request,"rejected"),"send camera");
  config.tick();
  config.tick();
  ok(!config.camera(terrace,registration(terrace),request,"applied"),"no identical desired revision");
  for (const mode of ["legacy","camera","queued"]) {
    open(mode);
    const base = registration(terrace);
    const camera = base.profile.body.camera;
    const save = patch => config.camera(terrace,base,{...camera,storage_mode:"hub",...patch},"applied");
    ok(!save({}) && !save({snapshot_interval:111}) && !save({stream_resolution:"invalid"}),"invalid or unchanged");
    ok(save({ snapshot_interval:900 }) && !save({ snapshot_interval:600 }),"camera latch");
    eq(registration(terrace).phase,mode === "queued" ? "queued" : "pending_delivery","delivery");
    config.tick();
    eq(registration(terrace).profile.body.camera,camera,"no promotion on delivery");
    config.tick();
    if (mode === "queued") {
      const { op, read } = registration(terrace);
      const result = override => configModel.reconcile(op, { ...read, ...override }, base.applied);
      eq(result({}), "in_sync", "P5-032 camera confirmation");
      eq(result({ generation: op.generation + 1 }), "unknown", "P5-032 foreign registration");
      for (const patch of [{ command_id: "other" }, { node_id: "OTHER" }, { config_version: op.version - 1 }]) {
        eq(result({ command: { ...read.command, ...patch } }), "unknown", "P5-032 foreign or late command");
      }
      eq(result({ revision: { ...read.revision, body: base.profile.body } }), "unknown", "P5-032 stale content");
      eq(result({ state: { ...read.state, desired_version: op.version + 1 } }), "superseded", "P5-032 newer request");
    }
    eq(registration(terrace).profile.body,{ ...base.profile.body,camera:{ ...camera,storage_mode:"hub",snapshot_interval:900 } },
      "confirmed camera only");
  }
}

// P4.3d · authorization, delayed replies, generation isolation and dependent stores.
{
  const { technical, configurationHub: config, cal, otaHub, statusNow } = all;
  const id = "90723C";
  start("household");
  otaHub.start("mixed", "success", "household");
  const record = technical.technicalRecord("household", id, 1);
  ok(!technical.technicalRecord("household", id, 2), "a replacement has no inherited technical record");
  for (const key of ["enter_on_demand_mode","enter_sleep_mode"]) {
    const action = record.actions[key];
    eq([action.availability, action.reason_code], ["blocked","firmware_not_supported"], key + " stays blocked");
  }
  eq(record.schedule.sleep_schedule, "not_expected", "continuous wired schedule");
  const battery = technical.technicalRecord("household", "2B9D55", 1);
  eq([battery.schedule.sleep_phase, battery.schedule.next_expected_contact_at], ["unknown",null], "no inferred sleep or wake time");
  ok(!manageHub.remove(id, 2, "success"), "wrong generation refused before removal");
  ok(manageHub.remove(id, 1, "storage"), "hub accepts removal request");
  ok(!manageHub.remove(id, 1, "success"), "no duplicate");
  manageHub.respond();
  ok(manageHub.get().removal.phase === "storage" && config.get().nodes[id], "storage refusal preserves registration");
  manageHub.remove(id, 1, "lost");
  manageHub.respond();
  const unknown = manageHub.get().removal;
  eq(technical.removalAnswer({...unknown,phase:"checking"}, 2, true), "changed", "late answer cannot retire another generation");
  ok(!manageHub.remove(id, 1, "success") && p3.get().installation.nodes[id], "unconfirmed registration retained");
  manageHub.checkRemoval(unknown);
  manageHub.respond();
  ok(!config.get().nodes[id] && !Object.values(cal.calibrationHub.get()).some(row=>row.target.node === id) &&
    !p3.get().installation.nodes[id] && !p3.get().discovered[id] && !statusNow().nodes.some(n=>n.node_id===id), "confirmed removal reconciles dependent views");
  ok(!compose("household", CONDITIONS[0]).response.items.some(n=>n.node_id===id), "seeded Fleet cannot restore removed node");
  start("household");
  const seed = seeds.hubSeedOf("household");
  manageHub.remove(id,1,"success");
  const installation = seed.installation;
  p3.reset({ hardware:"hub_usb", apply:"immediate", installation:"first_run", seed: { ...seed, installation:
    { ...installation, nodes:{...installation.nodes, [id]:{...installation.nodes[id], generation:2}} } } });
  manageHub.respond();
  manageHub.checkRemoval(unknown);
  const replacement = p3.get();
  p3.deliver(id, "sensor_error", { generation: 1 });
  ok(replacement === p3.get(), "old device events cannot update the replacement");
  eq([manageHub.get().removal.phase,p3.get().installation.nodes[id].generation],["changed",2],"a queued old result and a stale reconciliation leave generation two alone");
}

// P4.4a · Direct comparisons with the hub's filtered reads, including
// deleted scope and Episode identity. Mutated ranges must fail closed.
{
  const j = await importModule("../reference/manage/model/journal.ts");
  const u = await importModule("../src/features/journal/journalUtils.ts");
  const fixture = j.journalFixture(null);
  const raw = JSON.parse(await readFile(path.join(root, "reference/manage/fixtures/journal-hub.json"), "utf8"));
  eq(fixture.state.today, "2026-12-16", "Berlin, even when the browser has reached the 17th");
  for (const month of ["2026-11", "2026-12", "2027-01"]) {
    const result = j.readMonth(fixture, month);
    eq(u.calendarDays(month).length, 42, "six full weeks");
    eq(Object.values(u.groupItemsByDate(result.items)).flat(), result.items, "same order as the API");
    eq(new Set(result.items.map(item => item.item_id)).size, result.items.length, "one projection per identity");
  }
  const { items, options } = j.readMonth(fixture, "2026-12");
  for (const { filters, ids } of raw.checks) {
    const state = { ...j.initial, eventType: filters.event_type ?? "all", subtype: filters.subtype ?? "all" };
    for (const key of j.scopes) {
      const id = filters[key + "_id"];
      if (id) state[key] = options[key + "s"].find(option => option.entity_id === id);
    }
    eq(items.filter(item => j.matches(item, state)).map(item => item.item_id), ids, JSON.stringify(filters));
  }
  for (const item of items) {
    if (u.isFutureDate(item.time.effective_date, fixture.state.today)) eq(item.subtype, "expectation", "future");
    if (item.item_type === "alert") eq(item.allowed_actions, ["open"], "derived only");
  }
  eq(j.moveMonth("2028-01-31", 1), "2028-02-29", "leap day");
  eq(j.moveMonth("2026-12-16", 1), "2027-01-16", "keep selected day");
  const partial = j.readMonth(j.journalFixture("partial"), "2026-12");
  eq(partial.sources.alerts, "unavailable", "partial answer");
  eq(partial.items, items.filter(i => i.item_type === "entry"), "all manual rows survive");
  ok(!j.journalFixture("first").state.has_any_items && fixture.state.has_any_items, "hub decides first run");
  // OE1: only a matching revision can supply full authored text.
  const focus = j.readMonth(j.journalFixture("focus"), "2026-12");
  const global = focus.items.find(row => row.title.startsWith("Winter growing notes"));
  ok(j.authoredNote(global).length > global.body_preview.length, "full detail past the list limit");
  for (const change of [{ item_id: "different" }, { revision: global.revision + 1 }]) {
    eq(j.authoredNote(global, { ...global, ...change, body: "wrong" }), global.body_preview, "ignore mismatched detail");
  }
  const alert = items.find(row => row.item_id === "alert:ph-16");
  const closed = (start, end) => j.closedInterval({
    ...alert, time: { ...alert.time, effective_at: start, end_at: end },
    alert_episode: { ...alert.alert_episode, triggered_at: start, resolved_at: end },
  });
  eq(j.closedInterval(alert).duration, "1 h 17 min", "offset timestamps agree with UTC evidence");
  eq(closed("2026-10-25T02:50:00+02:00", "2026-10-25T02:10:00+01:00").duration, "20 min", "DST repeats one hour");
  eq(closed("2026-12-15T23:58:50Z", "2026-12-16T00:02:10Z").duration, "3 min 20 s", "midnight crossing");
  eq(closed("2026-12-16T09:30:00Z", "2026-12-16T08:30:00Z"), null, "no negative durations");
  for (const patch of [{ lifecycle_status: "open" }, { resolved_at: null }, { resolved_at: "2026-12-16T10:40:00Z" }]) {
    eq(j.closedInterval({ ...alert, alert_episode: { ...alert.alert_episode, ...patch } }), null, "no unsupported interval");
  }
  const stale = structuredClone(fixture);
  stale.windows["2027-01"] = stale.windows["2026-12"];
  assert.throws(() => j.readMonth(stale, "2027-01"), /Mismatched Journal window/);
}
// P4.4b. Match the requests and results exercised against the actual Hub.
{
  const author = await importModule("../reference/manage/model/journalAuthor.ts");
  const { JournalBook, hubClock, hubDay } = await importModule("../reference/manage/journalHub.ts");
  const wire = JSON.parse(await readFile(path.join(root, "reference/manage/fixtures/journal-authoring.json"), "utf8"));
  const { editEntry, patchRequest, createRequest, newEntry, invalidDraft } = author;
  const berlin = hubClock("Europe/Berlin");
  const today = hubDay(berlin.zone);
  const openAt = (day, instant, zone = berlin.zone) => newEntry(day, day, undefined, { instant, zone });
  const fresh = newEntry(today, today, undefined, berlin);
  eq([fresh.subtype, fresh.time], ["note", "23:55"], "fixture opening uses the hub minute");
  eq(newEntry(today, today, undefined, hubClock("UTC")).time, "22:55", "same instant in UTC");
  for (const [date, subtype] of [["2026-12-15","note"],["2026-12-17","expectation"]]) {
    const other = newEntry(date, today, undefined, berlin);
    eq([other.subtype, other.time], [subtype,""], "only today's Note gets a time");
  }
  const beforeMidnight = openAt(today, "2026-12-16T22:59:59Z");
  eq(beforeMidnight.time, "23:59", "never round into tomorrow");
  const midnight = "2026-12-16T23:00:00Z";
  eq(openAt("2026-12-17", midnight).time, "00:00", "midnight is an exact time");
  eq(openAt(today, midnight, "UTC").time, "23:00", "UTC is still yesterday");
  eq(openAt(today, midnight).time, "", "inconsistent day and instant fail closed");
  eq(openAt("2026-07-01", "2026-06-30T22:00:00Z").time, "00:00", "summer offset at midnight");
  eq(openAt("2027-01-01", "2026-12-31T23:01:00Z").time, "00:01", "new year in hub zone");
  eq(createRequest(beforeMidnight, "later").effective, {date:today,time:"23:59"}, "submission retains opening sample");
  eq(newEntry(today,today).time, "", "day without clock is date-only");
  for (const clock of [{}, {instant:berlin.instant}, {...berlin, zone:"Invalid/Zone"}, {...berlin, instant:"badZ"}, {...berlin, instant:today+"Z"},
    {...berlin, instant:"2026-12-16T22:55:00"}]) {
    eq(newEntry(today,today,undefined,clock).time,"","no browser fallback for unusable clock");
  }
  const initial = editEntry(wire.before);
  eq(createRequest(initial, "winter"), wire.create, "exact Hub creation request");
  const book = new JournalBook("first");
  const targets = new Map([["system:strawberry-tower", { context: wire.before.context }]]);
  const row = book.create(wire.create, "Europe/Berlin", targets);
  eq({ ...row, item_id: wire.before.item_id }, wire.before, "timed create uses Berlin");
  eq(new Date(row.time.effective_at).toISOString(), "2026-12-16T08:10:00.000Z", "winter instant");
  eq(book.create(wire.create, "Europe/Berlin", targets), row, "idempotent replay");
  assert.throws(() => book.create({ ...wire.create, title: "Different" }, "Europe/Berlin", targets), /different content/);
  const draft = { ...initial, body: wire.patch.body };
  const patch = patchRequest(row, draft);
  eq(patch, wire.patch, "notes-only PATCH omits effective, scope and unchanged text");
  book.patch(row.item_id, patch, "UTC", targets);
  const reloaded = book.get(row.item_id);
  eq({ ...reloaded, item_id: wire.after.item_id }, wire.after, "GET after zone change preserves the whole original time");
  eq(book.month("2026-12", "UTC").items.length, 1, "replay leaves exactly one row");
  assert.throws(() => book.patch(row.item_id, patch, "UTC", targets), /changed/);
  assert.throws(() => book.remove(row), /changed/);
  eq(book.get(row.item_id), reloaded, "stale operations cannot mutate current");
  const changed = { ...draft, date: "2026-12-15", time: "11:20" };
  const explicit = patchRequest(reloaded, changed);
  eq(explicit, { expected_revision: 2, effective: { date: changed.date, time: changed.time } }, "only deliberate changes normalize");
  eq(book.patch(row.item_id, explicit, "UTC", targets).time, wire.explicit, "explicit changes use current zone");
  eq(patchRequest(row, { ...changed, ...initial, title: "  " + initial.title }), null, "reverting every field is a no-op");
  eq(patchRequest(reloaded, { ...draft, time: "", body: "" }),
    { expected_revision: 2, effective: { date: draft.date, time: null }, body: null }, "explicit clears");
  for (const [day, time] of Object.entries(wire.dst)) {
    const point = book.create({ ...wire.create, client_request_id: day,
      effective: { date: time.effective_date, time: "09:10" } }, "Europe/Berlin", targets);
    eq(point.time, time, day + " matches zoneinfo");
    eq(book.patch(point.item_id, { expected_revision: 1, title: "Seasonal" }, "UTC", targets).time, time, day + " historical");
  }
  const archived = new JournalBook("history").get("je_0000000000000002");
  const old = editEntry(archived);
  eq(old.time, "", "no exact time invented");
  eq(old.scope, { type: "node", id: "retired" }, "historical target retained");
  eq(patchRequest(archived, { ...old, title: "Update" }), { expected_revision: 1, title: "Update" }, "do not rewrite retired node or renamed system");
  eq(patchRequest(archived, { ...old, scope: { type: "global" } }), { expected_revision: 1, scope: { type: "global" } }, "deliberate reassignment");
  const future = newEntry("2026-12-19", "2026-12-16", wire.create.scope);
  eq(future.subtype, "expectation", "future starts as expectation");
  const expectation = book.create(createRequest({ ...future, title: "Bloom" }, "expect"), "UTC", targets);
  ok(invalidDraft({ ...future, subtype: "care" }, "2026-12-16", expectation), "prevent future ordinary edit");
  assert.throws(() => book.patch(expectation.item_id, { expected_revision: 1, subtype: "care" }, "UTC", targets), /expectations/);
  const moved = book.patch(expectation.item_id, { expected_revision: 1, subtype: "care", effective: { date: "2026-11-01" } }, "UTC", targets);
  eq(moved.time.effective_at, null, "date-only conversion");
  ok(!book.month("2026-12", "UTC").items.some(i => i.item_id === moved.item_id), "old window cleared");
  ok(book.month("2026-11", "UTC").items.some(i => i.item_id === moved.item_id), "new window updated");
  book.remove(moved);
  eq(book.get(moved.item_id), undefined, "deleted detail gone");
  assert.throws(() => book.remove(moved), /no longer available/);
}

// P4.4c · the public episode is the evidence. A quantity name, another
// registration or a similar channel route is never sufficient.
{
  const links = await importModule("../reference/manage/model/journalLinks.ts");
  const { JournalBook } = await importModule("../reference/manage/journalHub.ts");
  const wire = JSON.parse(await readFile(path.join(root, "reference/manage/fixtures/journal-connected.json"), "utf8"));
  start("household");
  const book = new JournalBook("connected");
  const world = worldOf("household");
  const installation = p3.get().installation;
  const topology = { world, installation };
  const settings = { book, world, zone: "Europe/Berlin", mode: "normal" };
  const id = "ae_0000000000000001";
  const day = "2026-12-16";
  const item = links.episodeRead(settings, day, id);
  eq(item, wire.december.items.find(i => i.item_id==="alert:"+id), "episode wire identity");
  eq(book.get(item.item_id), undefined, "no copy in authored store");
  eq(links.episodeRead(settings, "2026-12-15", id), undefined, "no start on wrong hub day");
  const utc = links.episodeRead({...settings,zone:"UTC"}, "2026-12-15", id);
  eq(utc, wire.utcAlerts.find(row=>row.item_id===item.item_id), "same instant, previous UTC day");
  for (const invalid of ["2026-02-31","2026-12-16T00:00:00Z","bad",""]) {
    eq(links.episodeRead(settings, invalid, id), undefined, "invalid date rejected");
  }
  eq(links.episodeRead({...settings,book:new JournalBook("partial")},day,id), undefined, "missing source");
  eq(links.measurementTarget(item,topology)?.href, "#/nodes/90723c?tab=measurements&focus=90723c-ph-1&episode="+id+"&date="+day, "exact evidence link");
  for (const row of wire.december.items.filter(r=>r.item_type==="alert" && r.item_id!==item.item_id)) {
    eq(links.measurementTarget(row,topology), undefined, "unavailable or retired channel");
  }
  for (const mutate of [
    r=>r.alert_episode.trigger_value=6.12, r=>r.alert_episode.last_triggered_at=r.alert_episode.triggered_at,
    r=>r.alert_episode.measurement_id="ph_a", r=>r.alert_episode.trigger_value=null,
    r=>r.alert_episode.alert_event_id="different", r=>r.context.node.availability="deleted",
    r=>r.context.node.entity_id="retired", r=>r.time.effective_at=null,
    r=>r.context.garden.entity_id="backyard", r=>r.context.system=null,
  ]) {
    const copy=structuredClone(item);
    mutate(copy);
    eq(links.measurementTarget(copy,topology),undefined,"reject mismatched episode evidence");
  }
  for (const mutate of [
    n=>n.applied=null, n=>n.applied.expected[1].instanceKey="replaced",
    n=>n.generation++, n=>n.channels=[], n=>n.channels.find(c=>c.id==="ph_1").instanceKey="analog_ph#2",
    n=>n.channels.push({...n.channels[1],id:"ph-1"}), n=>n.systemId=null,
  ]) {
    const copy=structuredClone(installation);
    mutate(copy.nodes[wire.node]);
    eq(links.measurementTarget(item,{world,installation:copy}),undefined,"registration, instance, topology and alias checks");
  }
  eq(links.measurementTarget(item,{...topology,world:{...world,owner:new Map()}}),undefined,"missing provenance");
  const archived = book.get("je_0000000000000002").context;
  eq(links.contextTarget(topology,archived.system), {label:"Trial Tower (now Strawberry Tower)",href:"#/systems/strawberry-tower"}, "D-7 follows System ID");
  eq(links.contextTarget(topology,archived.node).href,undefined,"deleted context has no destination");
  eq(links.contextTarget(topology,wire.moved.context.garden).href,"#/gardens/backyard","original garden");
  eq(links.contextTarget(topology,wire.moved.context.node).href,"#/nodes/90723c","same node at new location");
  eq(links.contextTarget({...topology,world:{...world,nodes:new Map()}},wire.moved.context.node).href,undefined,"removed from inventory");
}
// P4.5a · category routes, browser-only appearance and current topology.
{
  const { Settings } = await importModule("../reference/manage/screens/Settings.tsx");
  const render = (world, page = "") => html(h(Settings, {
    world, path: "/settings" + page, appearance: { choice: "system", theme: "light", temporary: false, select() {} },
  }));
  start("household");
  const world = worldOf("household");
  const overview = render(world);
  eq([...overview.matchAll(/href="#\/settings\/([a-z-]+)"/g)].map(m=>m[1]),
    ["appearance","gardens-systems","data-storage","notifications","timelapse","advanced"],"O10c overview order");
  ok(overview.includes('aria-expanded="false"') && !/st-content|aria-pressed/.test(overview), "no implicit category or expanded advanced");
  for (const slug of ["missing"]) {
    const markup=render(world,"/"+slug);
    ok(!/<button|<input|<select|<form|Danger Zone|Maintenance|retention_days/.test(markup),slug+" offers no unsupported control");
    ok(markup.includes('href="#/settings"') && /unavailable/i.test(markup),slug+" explicit status and exit");
  }
  const appearance=render(world,"/appearance");
  eq((appearance.match(/aria-pressed=/g)??[]).length,3,"shared selection controls");
  ok(appearance.includes("Match system") && !appearance.includes("Save"),"no global save");
  eq(preferences.themeChoice("dark"),"dark","dark");
  eq(preferences.themeChoice("light"),"light","light");
  for (const value of ["system",null,"","auto","unexpected"]) eq(preferences.themeChoice(value),"system","system or invalid preference");
  const prefs=await readFile(path.join(root,"reference/manage/preferences.ts"),"utf8");
  eq((prefs.match(/localStorage\./g)??[]).length,4,"only layout and appearance read/write storage");
  eq((prefs.match(/localStorage\.\w+Item\(THEME_KEY/g)??[]).length,2,"appearance key only");
  for (const seed of seedFile.seeds) {
    start(seed.id);
    const w=worldOf(seed.id);
    const markup=render(w,"/gardens-systems");
    const links=[...markup.matchAll(/href="#\/(gardens|systems)\/([a-z0-9-]+)"/g)].map(m=>m[2]);
    eq(links,seed.gardens.flatMap(g=>[g.id,...seed.systems.filter(s=>s.gardenId===g.id).map(s=>s.id)]),seed.id+" canonical gateway membership");
    ok(!/<input|<form|Delete|Rename/.test(markup),"no competing editor");
  }
  const gateway = w => render(w,"/gardens-systems");
  const renamed = structuredClone(world);
  renamed.gardens[0].name="New Terrace";
  renamed.systems.get("strawberry-tower").name="New Tower";
  const changed=gateway(renamed);
  ok(changed.includes("New Tower") && changed.includes("New Terrace") && changed.includes('#/systems/strawberry-tower') && changed.includes('#/gardens/terrace'),"rename keeps both routes");
  renamed.systems.get("strawberry-tower").gardenId="backyard";
  ok(!gateway(renamed).includes("#/systems/strawberry-tower"),"moved System cannot link from stale membership");
  renamed.systems.delete("strawberry-tower");
  ok(gateway(renamed).includes("System unavailable") && !gateway(renamed).includes("#/systems/strawberry-tower"),"missing context");
  ok(!gateway({...world,hub:"unavailable"}).includes("#/start/garden"),"no creation when offline");
  ok(gateway({...world,gardens:[]}).includes("No gardens yet"),"genuine empty topology");
  ok(!gateway({...world,gardens:[],hub:"unavailable"}).includes("No gardens yet"),"unknown is distinct from empty");
}
// P4.5b · contract projections, independent writes and authoritative read-back.
{
  const { MediaHub, validSummary } = await importModule("../reference/manage/mediaHub.ts");
  const { MediaSettings } = await importModule("../reference/manage/screens/MediaSettings.tsx");
  const snapshot="snapshot_retention_days", video="timelapse_retention_days", fps="timelapse_fps", size="timelapse_resolution";
  const hub=new MediaHub(), data=hub.summary;
  const render=(mode,video=false)=>html(h(MediaSettings,{hub:new MediaHub(mode),offline:false,video}));
  ok(validSummary(data) && validSummary(new MediaHub("empty").summary),"Hub media projections");
  for(const mutation of [{total_media_bytes:0},{snapshot_count:-1},{timelapse_count:0},{snapshot_storage_bytes:undefined}])
    ok(!validSummary({...data,...mutation}),"invalid media cannot substitute zero");
  ok(render("empty").includes("No stored camera media") && !render("empty").includes("ms-bar"),"empty media");
  for(const mode of ["loading","unavailable"]) ok(!render(mode).includes("ms-total"),mode+" no invented total");
  ok(render("stale").includes("Last known"),"stale summary labelled");
  ok(render("legacy",true).includes("3840x2160") && render("legacy",true).includes("1280 × 720 until"),"legacy fallback");
  ok(render("custom",true).includes("7 fps") && render("custom").includes("45 days"),"custom values preserved");
  ok(!/capacity|free space|disk usage|days until|forever|never delete/i.test(render("typical")),"composition only");
  const untouched=hub.read();
  await hub.patch(snapshot,30);
  await hub.patch(snapshot,30,180);
  await hub.patch(video,30);
  await hub.patch(fps,24);
  eq(hub.read(),untouched,"no bypass of reduction confirmation or no-op write");
  for(const [key,bad] of [[snapshot,6],[snapshot,366],[video,3651],[video,-1],[fps,0],[fps,61],[fps,1.5],[size,"3840x2160"]]){
    const h=new MediaHub();
    await h.patch(key,bad,h.read()[key].value);
    eq(h.read()[key].outcome,"error","reject unsupported "+bad);
    eq(h.read()[key].value,untouched[key].value,"stored authority intact");
  }
  const writes=[hub.patch(snapshot,30,90),hub.patch(video,3650),hub.patch(fps,60),hub.patch(size,"640x480")];
  await hub.patch(snapshot,7,90);
  eq(hub.read()[snapshot].value,90,"no optimistic value");
  eq(hub.read()[snapshot].outcome,"saving","single pending save");
  await Promise.all(writes);
  eq([snapshot,video,fps,size].map(key=>hub.read()[key].value),[30,3650,60,"640x480"],"only committed independent fields change");
  ok(hub.read()[snapshot].message.includes("from 90 to 30 days")&&!hub.read()[video].message,"warning on reduction only");
  eq(hub.summary.total_media_bytes,1480000000,"no simulated prune");
  const legacy=new MediaHub("legacy");
  await legacy.patch(fps,1);
  eq(legacy.read()[size].value,"3840x2160","unrelated change cannot normalize legacy");
  let online=true;
  const interrupted=new MediaHub("typical",()=>online);
  const pending=interrupted.patch(video,7,365);
  online=false;
  await pending;
  interrupted.refetch(video);
  eq(interrupted.read()[video].outcome,"unknown","cannot claim success while disconnected");
  online=true;
  await interrupted.patch(video,180,365);
  eq(interrupted.read()[video].value,365,"unknown outcome blocks resend");
  interrupted.refetch(video);
  eq(interrupted.read()[video].value,7,"GET confirms stored value");
  ok(interrupted.read()[video].message.includes("Stored timelapses older than 7 days"),"preserve reduction warning");
}
// P4.5c · only a public read model survives the synchronous credential boundary.
{
  const {NotificationHub,credentialError,notificationTime}=await importModule("../reference/manage/notificationHub.ts");
  const {Notifications}=await importModule("../reference/manage/screens/Notifications.tsx");
  const render=(hub,sub="")=>html(h(Notifications,{path:"/settings/notifications"+sub,hub,offline:false}));
  const data=JSON.parse(await readFile(path.join(root,"reference/manage/fixtures/notification-hub.json"),"utf8"));
  const clean=x=>!/(bot_token|chat_id|secret_blob|secret_id|api\.telegram\.org)/.test(JSON.stringify(x));
  ok(clean(data),"only public projections in fixture");
  eq(notificationTime(data.sentAt), "2026-12-16T22:55:00Z", "test anchored at the journal instant");
  eq(data.multiple.items.map(item => notificationTime(item.last_sent_at)),
    ["2026-12-16T20:55:00Z", null], "preserve earlier delivery and never-sent channel");
  for(const mode of ["empty","typical","multiple","muted","disabled","missing"]){
    const hub=new NotificationHub(mode);
    eq(hub.read().items,data[mode].items,mode+" public items");
    eq(hub.read().global_notifications_enabled,data[mode].global_notifications_enabled,mode+" master switch");
    const page=render(hub);
    ok(!/global_notifications_enabled|Delivering alerts|Danger Zone|Maintenance/.test(page),mode+" no internal keys or unverified delivery claim");
    ok(page.includes("Alerts still trigger"),mode+" no alert suppression");
  }
  const hub=new NotificationHub("empty");
  const create={kind:"create",label:" Garden ",enabled:false};
  const a="x".repeat(512),b="y".repeat(128);
  const valid=(model,action)=>model.credentials(action,a,b);
  for(const [token,chat] of [["","x"],["x"," "],[a+"x",b],[a,b+"x"]]){
    ok(typeof hub.credentials(create,token,chat)==="string","reject incomplete or oversized credential");
    eq(hub.read().items.length,0,"no write on invalid input");
  }
  ok(!credentialError(" "+a,b+" "),"trim before validating limits");
  const pending=valid(hub,create);
  eq(hub.read().items.length,0,"wait for hub before adding");
  ok(!JSON.stringify(hub).includes(a) && !JSON.stringify(hub).includes(b),"pending has no secret payload");
  await valid(hub,create);
  const {created:id}=await pending;
  eq(hub.read().items.length,1,"create locked against repeats");
  const item=()=>hub.read().items[0];
  eq([item().channel_id,item().label,item().enabled,item().last_sent_at],[id,"Garden",false,null],"trim, disabled, no implicit test");
  const before=item();
  await valid(hub,{kind:"replace",id});
  eq(item(),before,"replacement preserves public identity and metadata");
  ok(clean(hub),"no credential fields retained");
  const multiple=new NotificationHub("multiple");
  await Promise.all([multiple.change({kind:"global",enabled:false}),
    multiple.change({kind:"toggle",id,enabled:false}),multiple.change({kind:"test",id})]);
  eq(multiple.read().items[0],{...data.typical.items[0],enabled:false},"conflicting channel operation blocked");
  eq(multiple.read().items[1],data.multiple.items[1],"other channel preserved");
  eq(multiple.read().global_notifications_enabled,false,"independent global gate");
  await multiple.change({kind:"test",id});
  eq(multiple.read().items[0].last_sent_at,data.sentAt,"explicit test bypasses mute and disabled");
  const missing=new NotificationHub("missing");
  await missing.change({kind:"test",id});
  eq(missing.read().results[id].phase,"error","missing credentials cannot send");
  await valid(missing,{kind:"replace",id});
  ok(missing.read().items[0].configured,"complete replacement repairs detached channel");
  for(const kind of ["global","create","toggle","rename","replace","test","delete"]){
    const op={global:{kind,enabled:false},create,rename:{kind,id,label:"New name"},toggle:{kind,id,enabled:false}}[kind]??{kind,id};
    const send=m=>kind==="replace"||kind==="create"?valid(m,op):m.change(op);
    const key=["global","create"].includes(kind)?kind:id;
    for(const fault of ["failure","lost"]){
      const m=new NotificationHub(fault);
      await send(m);
      eq(m.read().items,data.typical.items,kind+" "+fault+" retains last known channel");
      ok(m.read().global_notifications_enabled,kind+" "+fault+" no optimistic gate");
      if(fault==="failure"){
        eq(m.read().results[key].phase,"error",kind+" server failure");
        continue;
      }
      await send(m);
      eq(m.read().results[key].phase,"unknown",kind+" prevents blind retry");
      m.check(key);
      eq(m.read().results[key].phase,"done",kind+" read back");
      if(kind==="replace"||kind==="test") ok(/cannot be verified|unknown/.test(m.read().results[key].message),kind+" public GET cannot prove operation");
      if(kind==="delete"||kind==="create") eq(m.read().items.length,kind==="create"?2:0,kind+" refresh exactly once");
    }
  }
}
// P4.5d · public projection, liveness boundaries and shared save model.
{
  const { AdvancedHub, connectivitySummary, credentialFor, missed, grace, warning } =
    await importModule("../reference/manage/advancedHub.ts");
  const { AdvancedSettings } = await importModule("../reference/manage/screens/AdvancedSettings.tsx");
  const { SETTING_KEYS, GLOBAL_NOTIFICATIONS_KEY } = await importModule("../src/features/settings/settingsInventory.ts");
  const { MediaHub } = await importModule("../reference/manage/mediaHub.ts");
  const hub = new AdvancedHub();
  const render = (hub, offline=false) => html(h(AdvancedSettings,{hub,offline}));
  const keys = [...Object.keys(new MediaHub().read()), ...Object.keys(hub.read()), GLOBAL_NOTIFICATIONS_KEY];
  eq(keys.length,8,"closed Settings inventory");
  eq(keys.sort(),[...SETTING_KEYS].sort(),"public choices across all four slices");
  eq(Object.keys(hub.read()).sort(),[missed.key,grace.key,warning.key].sort(),"three advanced keys");
  const markup = render(hub);
  ok(!/Maintenance|Danger Zone|rotat|password|hash|secret|diagnostic|<button/i.test(markup),"read only credential surface, no global save");
  ok(SETTING_KEYS.every(key => !markup.includes(key)), "no internal key copy");
  ok(!/hub_internal|node_shared|nodegarden_nodes/.test(markup.split("<details")[0]),"metadata disclosed only");
  ok(/2 intervals plus 2 minutes/.test(markup) && markup.includes("3×"),"default reporting window and offline boundary");
  ok(/3 intervals plus 75 seconds/.test(render(new AdvancedHub("custom"))),"custom reading");
  eq(connectivitySummary(1,30),"Contact becomes stale after 1 interval plus 30 seconds of grace. The hub marks the node offline at 3× that window.","singular");
  for (const [count,seconds] of [[0,60],[11,60],[1,601],[1,29],[1,30.5],[1,"30"],[null,60]]) {
    eq(connectivitySummary(count,seconds),null,"invalid input has no derived interval");
  }
  const role="hub_internal", item=hub.credentials.find(c=>c.role===role);
  eq(credentialFor([],role),null,"empty public result");
  eq(credentialFor([item,item],role),undefined,"duplicate role is not configured evidence");
  eq(credentialFor([{...item,status:"other"}],role),undefined,"unknown status unavailable");
  eq(credentialFor([{...item,privateField:"discard"}],role),item,"technical allowlist");
  for (const mode of ["loading","unavailable","empty"]) {
    const html=render(new AdvancedHub(mode));
    ok(!html.includes("<details") && !html.includes("adv-configured"),mode+" no invented credential");
  }
  const legacy=new AdvancedHub("legacy");
  ok(render(legacy).includes("outside the supported range") && !render(legacy).includes("Contact becomes stale"),"legacy stays visible without fabricated window");
  eq(legacy.read()[grace.key].value,15,"no coercion");
  for (const d of [missed,grace,warning]) {
    const before=hub.read()[d.key].value;
    for (const bad of [d.min-1,d.max+1,d.min+0.5,String(d.min),false]) {
      await hub.patch(d.key,bad);
      eq(hub.read()[d.key].outcome,"error",d.key+" invalid");
      eq(hub.read()[d.key].value,before,d.key+" preserves stored value");
    }
    for (const limit of [d.min,d.max]) {
      const save=hub.patch(d.key,limit);
      eq(hub.read()[d.key].outcome,"saving","own pending");
      await hub.patch(d.key,before);
      await save;
      eq(hub.read()[d.key].value,limit,"boundary confirmed, double change ignored");
    }
  }
  let connected=true;
  const pending=new AdvancedHub("typical",()=>connected);
  const phases=[];
  const unsubscribe=pending.subscribe(()=>phases.push(pending.read()[grace.key].outcome));
  const save=pending.patch(grace.key,90);
  connected=false;
  await save;
  pending.refetch(grace.key);
  eq(phases,["saving","reading","unknown"],"offline read cannot recover");
  ok(render(pending,true).includes("2 intervals plus 2 minutes"),"last confirmed window while offline");
  connected=true;
  await pending.patch(grace.key,300);
  pending.refetch(grace.key);
  eq(phases,["saving","reading","unknown","saved"],"recovery by GET only");
  ok(render(pending).includes("2 intervals plus 90 seconds"),"authoritative recalculation");
  unsubscribe();
}
{
  const { attentionContracts } = await import("./test-ds-v2-attention.mjs");
  start("household");
  await attentionContracts({ importModule, ok, eq, assert, world: worldOf("household"), installation: p3.get().installation,
    fixture: JSON.parse(await readFile(path.join(root,"reference/manage/fixtures/attention-hub.json"),"utf8")) });
}
console.log(`PASS test-ds-v2-manage (${checks} checks; ${seeds.WORKSHOP_SCENARIOS.length} scenarios × ${CONDITIONS.length} hub conditions)`);
