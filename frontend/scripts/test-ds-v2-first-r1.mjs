/**
 * Design System v2 — P3-R1: regression contract for the nine findings of
 * the independent P3 review (BLOCKED). Runs without a browser (CI), on the
 * real modules of the reference, and drives the TRANSITIONS the review
 * reproduced, not isolated happy paths:
 *
 *  F1 wiring plan identity: 30-pin → 38-pin, manual vs reported, Apply check
 *  F2 flash path and identity continuity
 *  F3 wiring completion and post-power reconnect gates
 *  F4 sensor resolution (BME280/BMP280, breakout vs chip) and plan presentation
 *  F5 ambiguous submission, background completion, duplicate Apply
 *  F6 current registration vs historical operation identity
 *  F7 first-data reward and populated-Garden projection
 *  F8 demo isolation at the adapter boundary
 *  F9 Bootstrap scenario changes
 *
 * Each section fails against the reviewed defect (see the mutation run in
 * docs/evidence/frontend/alpha-p3/R1.md) and passes with the correction.
 * Browser reproductions are in scripts/ds-v2-first-r1-evidence.mjs.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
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

let checks = 0;
const ok = (cond, msg) => { assert.ok(cond, msg); checks += 1; };
const eq = (a, b, msg) => { assert.deepEqual(a, b, msg); checks += 1; };
/** The person ticks every check bound to this claim, then confirms (P3-R2: confirmation needs its own ticks). */
const confirmTicked = (M, s, key, claim, ev) => M.confirmInstance(M.requiredChecks(s, key, claim, ev).reduce((x, c) => M.setCheck(x, c.id, true), s), key, claim, ev);
const sourceOf = async (rel) => (await readFile(path.join(root, rel), "utf8")).replace(/\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm, "");

const ds = await importModule("../src/design-system/index.ts");
const planner = await importModule("../reference/first/fixtures/planner.ts");
const catalog = await importModule("../reference/first/fixtures/catalog.ts");
const resolve = await importModule("../reference/first/model/resolve.ts");
const wiring = await importModule("../reference/first/model/wiring.ts");
const applyM = await importModule("../reference/first/model/apply.ts");
const applyFx = await importModule("../reference/first/fixtures/apply.ts");
const { hub } = await importModule("../reference/first/hub.ts");
const firstData = await importModule("../reference/first/model/firstData.ts");
const installWorld = await importModule("../reference/first/fixtures/installWorld.ts");
const hardware = await importModule("../reference/first/model/hardware.ts");
const guard = await importModule("../reference/first/model/guard.ts");
const session = await importModule("../reference/first/session.ts");
const boot = await importModule("../reference/first/model/bootstrap.ts");
const bootFx = await importModule("../reference/first/fixtures/bootstrap.ts");
const review = await importModule("../reference/first/screens/Review.tsx");

const F = planner.PLANNER_FIXTURES;
const BME = "air_bme280_compatible";
const SOIL = "soil_capacitive_v12_compatible";
const FLOAT = "level_float_switch_2wire";
const BOSCH = { i2c: ["bme280"], onewire: {} };
const BMP = { i2c: ["bmp280"], onewire: {} };
const NONE = { i2c: [], onewire: {} };
let key = 0;
const nextKey = () => `r1-${(key += 1)}`;

/** A draft for node `nodeId` with one confirmed BME280 detected by the node (the reviewed path). */
function bmeDraft(nodeId, gardenId) {
  let r = resolve.toggleMeasurement(resolve.emptyResolution(), "air_temperature");
  r = resolve.proposeRecipe(r, "air_temperature", BME);
  r = confirmTicked(resolve, r, `${BME}#1`, { method: "auto_detected" }, BOSCH);
  return { ...session.newDraft(), nodeId, name: "Basil Node", gardenId, boardChecked: true, intent: "sensors", resolution: r };
}
/** A review that passed every gate for `plan` on `nodeId`, power evidence included. */
function walked(plan, nodeId) {
  return {
    ...wiring.emptyReview(plan.plan_fingerprint, nodeId),
    prepared: true,
    oriented: true,
    done: wiring.wiringTasks(plan).map((t) => t.id),
    checks: wiring.requiredChecks(plan).map((c) => c.id),
    checksConfirmed: true,
    powerMarker: 1,
    returned: { seq: 2, nodeId },
  };
}
const submitFor = (draft, plan, requestKey = nextKey()) => ({
  nodeId: draft.nodeId,
  requestKey,
  metadata: { name: draft.name, gardenId: draft.gardenId, systemId: null },
  sensors: { request: resolve.plannerRequest(draft.resolution, draft.intervals), expectedFingerprint: plan.plan_fingerprint, intervals: {} },
  camera: null,
});
const runToEnd = (commandId) => { for (let i = 0; i < 8; i += 1) hub.advance(commandId); };

/* ---------- F1 · Wiring plan identity and invalidation (§2) ---------- */
{
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g = hub.createGarden("Kitchen Garden");
  let draft = bmeDraft("90A1C4", g);
  const p30 = guard.requestPlan(draft, hub.get());
  eq([p30.kind, p30.plan.board.board_profile_id, p30.plan.board.board_identity_source], ["plan", "bp_devkit30", "reported"], "reported 30-pin: the 30-pin plan");
  draft = { ...draft, plan: p30, review: walked(p30.plan, "90A1C4") };
  ok(guard.guardStep("review", draft, hub.get()).ok, "a walked review of the current plan opens Review");

  // The reviewed transition: the person says it's the 38-pin DevKit.
  hub.confirmBoard("90A1C4", "bp_devkit38");
  const s38 = hub.get();
  ok(guard.currentPlan(draft, s38) === null, "board 30 → 38: the 30-pin plan is no longer current");
  for (const step of ["wiring", "review"]) ok(!guard.guardStep(step, draft, s38).ok, `board 30 → 38: ${step} is closed until a new plan is requested`);
  ok(/changed since this wiring plan/.test(guard.guardStep("wiring", draft, s38).reason), "…and the person is told why");
  const p38 = guard.requestPlan(draft, s38);
  eq([p38.kind, p38.plan.board.board_profile_id, p38.plan.board.board_identity_source, p38.fixture], ["plan", "bp_devkit38", "manual", `single:${BME}:auto_detected@bp_devkit38`], "the 38-pin plan is the recorded real-planner output for the manual 38-pin identity");
  ok(p38.plan.plan_fingerprint !== p30.plan.plan_fingerprint, "a genuinely different plan, by the hub's fingerprint");
  ok(!wiring.reviewComplete(draft.review, p38.plan, "90A1C4") && wiring.reviewFor(draft.review, p38.plan, "90A1C4").done.length === 0, "the old wiring review does not carry over");

  // Simulated Apply with the stale fingerprint against the hub's current (38) plan.
  const before = Object.keys(hub.get().operations).length;
  const stale = hub.submitConfig(submitFor(draft, p30.plan));
  ok(stale.status === 409 && stale.error === "wiring_plan_changed" && stale.plan.plan_fingerprint === p38.plan.plan_fingerprint && stale.fixture === p38.fixture, "Apply with the reviewed 30-pin fingerprint: 409, with the hub's current plan");
  eq(Object.keys(hub.get().operations).length, before, "…no command");
  eq(hub.get().installation.nodes["90A1C4"].desiredVersion, null, "…and no configuration revision");
  const forged = hub.submitConfig(submitFor(draft, { plan_fingerprint: "f".repeat(64) }));
  ok(forged.status === 409 && Object.keys(hub.get().operations).length === before, "a fingerprint the hub didn't produce for this input is refused, no command");
  ok(hub.submitConfig(submitFor(draft, p38.plan)).status === 201, "the updated plan's fingerprint is accepted");

  // Manual vs reported on the SAME board: a different planner input.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g2 = hub.createGarden("G");
  let d2 = bmeDraft("90A1C4", g2);
  d2 = { ...d2, plan: guard.requestPlan(d2, hub.get()) };
  const inputReported = guard.planInput(d2, hub.get());
  hub.confirmBoard("90A1C4", "bp_devkit30");
  ok(guard.planInput(d2, hub.get()) !== inputReported && guard.currentPlan(d2, hub.get()) === null, "same board confirmed by a person: a new input, the reported plan is not reused");
  eq(guard.requestPlan(d2, hub.get()).kind, "no_fixture", "…no recorded manual 30-pin output: a reference limitation, never the reported plan");
  eq(planner.previewPlan({ profileId: "bp_devkit30", source: "manual" }, F[`single:${BME}:auto_detected`].request, BOSCH).kind, "no_fixture", "the adapter binds the identity source");
  eq(planner.previewPlan({ profileId: "bp_devkit38", source: "reported" }, F[`single:${BME}:auto_detected`].request, BOSCH).kind, "no_fixture", "…in both directions");
  ok(hub.submitConfig(submitFor(d2, d2.plan.plan)).status === 409, "Apply of the reported-identity plan after a manual confirmation: refused");

  // Non-electrical changes keep the plan and its review.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g3 = hub.createGarden("G");
  let d3 = bmeDraft("90A1C4", g3);
  d3 = { ...d3, plan: guard.requestPlan(d3, hub.get()) };
  d3 = { ...d3, review: walked(d3.plan.plan, "90A1C4") };
  const renamed = { ...d3, name: "Mint Node", intervals: { [`${BME}#1`]: 300 }, systemId: null };
  ok(guard.currentPlan(renamed, hub.get()) !== null && guard.guardStep("review", renamed, hub.get()).ok, "name and reading interval changes keep the plan and the review");
  ok(hub.submitConfig(submitFor(renamed, d3.plan.plan)).status === 201, "…and Apply accepts the reviewed fingerprint with a changed interval");
  // An electrical change to the request (another sensor) is a new input.
  const more = { ...d3, resolution: confirmTicked(resolve, resolve.proposeRecipe(resolve.toggleMeasurement(d3.resolution, "soil_moisture"), "soil_moisture", SOIL), `${SOIL}#1`, { method: "visual_match", visualProfile: "capacitive_soil_pcb_v12" }, BOSCH) };
  ok(guard.currentPlan(more, hub.get()) === null, "another physical sensor: the plan is no longer current");
  // Evidence binding: an auto_detected claim against other evidence finds no plan.
  eq(planner.previewPlan({ profileId: "bp_devkit30", source: "reported" }, F[`single:${BME}:auto_detected`].request, NONE).kind, "no_fixture", "detected claim without the evidence: not the detected plan");
}

/* ---------- F2 · Flash path and identity continuity (§3) ---------- */
{
  const flashDraft = (path, board, seq) => ({ ...session.newDraft(), path, flashBoard: board, flashConsent: true, flashSeq: seq });
  hub.reset({ hardware: "hub_usb", apply: "immediate", installation: "first_run" });
  // Reviewed defect: the browser path in this scenario reused the hub-USB verified result.
  const browser = hub.simulateFlash({ path: "browser_usb", board: "bp_devkit30" });
  eq(browser.result, null, "browser path where only a hub-USB outcome is authored: no fixture, nothing installed");
  ok(!hub.get().discovered.B4E62D, "…no node appears");
  eq(hardware.flashEvidence(hub.get(), flashDraft("browser_usb", "bp_devkit30", browser.seq)).kind, "no_fixture", "…and the page states the limitation, with no identity");
  const wrongBoard = hub.simulateFlash({ path: "hub_usb", board: "bp_esp32cam" });
  eq(hardware.flashEvidence(hub.get(), flashDraft("hub_usb", "bp_esp32cam", wrongBoard.seq)).kind, "no_fixture", "hub USB with another board: no fixture, no identity");
  ok(!hub.get().discovered.B4E62D, "…the 30-pin result is not reused for the camera board");
  const right = hub.simulateFlash({ path: "hub_usb", board: "bp_devkit30" });
  const ev = hardware.flashEvidence(hub.get(), flashDraft("hub_usb", "bp_devkit30", right.seq));
  eq([ev.kind, ev.verifiedNodeId], ["installed", "B4E62D"], "hub USB + the confirmed 30-pin board: verified Node ID");
  ok(hub.get().discovered.B4E62D.announcedSeq > right.seq, "…from an announcement after the flash");
  eq(hardware.flashEvidence(hub.get(), flashDraft("browser_usb", "bp_devkit30", right.seq)).kind, "none", "the record is not evidence for another selected path");
  eq(hardware.flashEvidence(hub.get(), flashDraft("hub_usb", "bp_devkit38", right.seq)).kind, "none", "…nor for another selected board");
  eq(hardware.flashEvidence(hub.get(), flashDraft("hub_usb", "bp_devkit30", null)).kind, "none", "…nor for a new draft that flashed nothing");
  // A successful flash answer alone is not a verified discovery match.
  const s = hub.get();
  const silent = { ...s, discovered: { ...s.discovered, B4E62D: { ...s.discovered.B4E62D, announcedSeq: undefined } } };
  eq(hardware.flashEvidence(silent, flashDraft("hub_usb", "bp_devkit30", right.seq)).verifiedNodeId, null, "verified MAC read but no announcement since: not verified");
  const other = { ...s, discovered: { ...s.discovered, B4E62D: { ...s.discovered.B4E62D, board: { profileId: "bp_devkit38", source: "reported" } } } };
  eq(hardware.flashEvidence(other, flashDraft("hub_usb", "bp_devkit30", right.seq)).verifiedNodeId, null, "announced, but reporting another board: not verified");
  hub.reset({ hardware: "browser_usb", apply: "immediate", installation: "first_run" });
  const b = hub.simulateFlash({ path: "browser_usb", board: "bp_devkit30" });
  eq(hardware.flashEvidence(hub.get(), flashDraft("browser_usb", "bp_devkit30", b.seq)).verifiedNodeId, null, "browser path: installed, never a verified identity");
  const disc = await sourceOf("reference/first/screens/Discover.tsx");
  ok(/flashConsent: false/.test(disc) && /flashEvidence\(state, draft\)/.test(disc), "Discover asks consent again for another board and reads only this draft's flash");
}

/* ---------- F3 · Wiring completion and reconnect gates (§4) ---------- */
{
  const plan = F.multi.plan;
  const full = walked(plan, "90A1C4");
  ok(wiring.reviewComplete(full, plan, "90A1C4"), "all gates, in order: complete");
  ok(!wiring.reviewComplete({ ...full, checksConfirmed: false }, plan, "90A1C4"), "every box ticked but the final check not finished: incomplete");
  const reopened = wiring.withChecks(full, full.checks.slice(1));
  ok(!reopened.checksConfirmed && reopened.powerMarker === null && reopened.returned === null, "changing a check reopens it and drops the power evidence that followed");
  ok(!wiring.reviewComplete(wiring.withChecks(full, full.checks), plan, "90A1C4"), "re-ticking alone doesn't finish it again");
  ok(!wiring.reviewComplete(full, plan, "90A1F7"), "a review walked for another node doesn't count");

  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const cached = hub.get().discovered["90A1C4"];
  ok(cached && !hub.announcementAfter("90A1C4", 0), "the node is known from discovery before power-up (cached record)");
  const marker = hub.powerRestored("90A1C4");
  const r = { ...full, powerMarker: marker, returned: null };
  ok(!wiring.reviewComplete(r, plan, "90A1C4") && hub.announcementAfter("90A1C4", marker) === null, "after power-up the cached record is not evidence: incomplete, no announcement yet");
  ok(!wiring.returnQualifies(r, { seq: marker - 1, nodeId: "90A1C4" }), "an announcement from before the marker doesn't qualify");
  hub.setConnectivity("unavailable");
  hub.tick();
  ok(hub.announcementAfter("90A1C4", marker) === null, "hub unreachable: nothing arrives");
  hub.setConnectivity("connected");
  hub.tick();
  const fresh = hub.announcementAfter("90A1C4", marker);
  ok(fresh && fresh.seq > marker && wiring.returnQualifies(r, fresh), "a fresh announcement after the marker qualifies");
  ok(!wiring.returnQualifies(r, { ...fresh, nodeId: "90A1F7" }), "…only for the selected node");
  ok(wiring.reviewComplete({ ...r, returned: { seq: fresh.seq, nodeId: "90A1C4" } }, plan, "90A1C4"), "complete with fresh post-power evidence");
  const draft = { ...bmeDraft("90A1C4", "g"), plan: { kind: "plan", plan, fixture: "multi", input: "" } };
  ok(!guard.guardStep("review", { ...draft, review: { ...full, checksConfirmed: false } }, hub.get()).ok, "a deep link or retained state without the final check can't open Review");
  const w = await sourceOf("reference/first/screens/Wiring.tsx");
  ok(!/restarted|same ID\. That tells you/.test(w), "no restart is claimed from an announcement");
  ok(/marked done by you/.test(await sourceOf("reference/first/screens/Review.tsx")), "physical wiring stays the person's testimony in Review");
}

/* ---------- F4 · Sensor resolution and plan presentation (§5) ---------- */
{
  const R = resolve;
  const bme = catalog.recipe(BME);
  eq(R.lookAlikes(bme).map((x) => x.interpretation.device_type), ["bmp280"], "the catalog lists the BMP280 as the BME280's look-alike");
  ok(!R.identityMethods(bme, NONE).some((m) => m.value === "visual_match"), "shape, generic labels and voltage can't identify a BME280: no visual match offered");
  eq(R.identityMethods(bme, NONE).map((m) => m.value), ["exact_reference"], "without detection: only the named model");
  eq(R.identityMethods(bme, BOSCH).map((m) => m.value), ["auto_detected", "exact_reference"], "with the node's BME280 chip ID: detection or the named model");
  eq(R.identityMethods(bme, BMP), [], "a reported BMP280 leaves no way to claim a BME280");
  ok(/chip ID/.test(R.contradictingEvidence(bme, BMP)) && !/Check the marking/.test(R.contradictingEvidence(bme, BMP)), "the contradiction names the chip ID, no marking check");
  let r = R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "humidity"), "humidity", BME);
  eq(confirmTicked(R, r, `${BME}#1`, { method: "visual_match", visualProfile: "small_i2c_breakout_4pin" }, NONE).instances[0].match, null, "a visual BME280 match is refused by the model too");
  eq(confirmTicked(R, r, `${BME}#1`, { method: "auto_detected" }, BMP).instances[0].match, null, "…and any claim against a BMP280 report");
  ok(confirmTicked(R, r, `${BME}#1`, { method: "exact_reference", manufacturer: "Bosch Sensortec", model: "BME280" }, NONE).instances[0].match, "the named model identifies it");
  ok(/not a BMP280/.test(R.identityChecks(bme, "exact_reference")[0]), "the model check names what it rules out");
  eq(R.identityChecks(bme, "auto_detected"), [], "detection is the chip identity…");
  ok(R.breakoutChecks(bme).some((c) => /VCC GND SCL SDA/.test(c)) && R.breakoutChecks(bme).some((c) => /3\.3 V/.test(c)), "…breakout labels and supply are separate checks");
  ok(R.identityMethods(catalog.recipe("light_bh1750_compatible"), NONE).some((m) => m.value === "visual_match"), "no look-alike: visual match stays available");
  const float = catalog.recipe(FLOAT);
  eq(R.supplyChecks(float), [], "passive float switch: no supply confirmation");
  ok(![...R.visualChecks(float), ...R.breakoutChecks(float)].some((c) => /null|powered from/i.test(c)), "no null supply rendered as something to confirm");
  ok(/takes no power/i.test(R.supplyFact(float)), "it is stated as an unpowered contact");

  const fp = F[`single:${FLOAT}:visual_match`].plan;
  const fd = fp.devices[0];
  const w1 = wiring.terminalView(fd, fd.resolved_terminals[0]);
  eq([w1.printedAliases, w1.otherNames, w1.supply], [[], ["either wire"], null], "unmarked wires: the plan alias kept, not shown as a printed label; no supply");
  ok(/Passive dry contact/.test(wiring.powerNote(fd)), "Full Plan and orientation call it an unpowered dry contact");
  ok(!wiring.requiredChecks(fp).some((c) => c.id === "no5v"), "no 3V3 check for a part that takes no power");
  const mp = F.multi.plan;
  const air = mp.devices.find((d) => d.recipe_id === BME);
  const views = Object.fromEntries(air.resolved_terminals.map((t) => [t.terminal, wiring.terminalView(air, t)]));
  eq([views.VCC.printedAliases, views.SDO.optional, views.CSB.optional, views.VCC.optional], [["VIN", "3V3"], true, true, false], "aliases and optional flags come from the plan");
  ok(/3\.3 V only/.test(views.VCC.supply), "the supply restriction travels with the terminal");
  const wsrc = await sourceOf("reference/first/screens/Wiring.tsx");
  ok((wsrc.match(/terminalView\(/g) ?? []).length >= 4 && /data-optional/.test(wsrc), "orientation, guided connection, leave-alone notes and Full Plan read the same terminal view");
  ok(/Only on some modules/.test(wsrc) && !/I found every label<\/Button>[\s\S]{0,40}optional/.test(wsrc), "optional terminals are not something to find");
  eq(wiring.measuresOf(air).length, 3, "one BME280: one device, three measurements");
  const soils = mp.devices.filter((d) => d.recipe_id === SOIL);
  ok(soils.length === 2 && soils[0].instance_key !== soils[1].instance_key && wiring.deviceName(mp, soils[0]) !== wiring.deviceName(mp, soils[1]), "two soil probes stay two named instances");
}

/* ---------- F5 · Ambiguous submission and duplicate Apply (§6) ---------- */
{
  hub.reset({ hardware: "identical", apply: "response_lost", installation: "first_run" });
  const g = hub.createGarden("G");
  const d = { ...bmeDraft("90A1C4", g) };
  const p = guard.requestPlan(d, hub.get());
  eq(hub.submitConfig(submitFor(d, p.plan, "lost-a")).status, "network_error", "response lost");
  const cmd = Object.keys(hub.get().operations)[0];
  runToEnd(cmd); // the page went away; the hub finished in the background
  ok(hub.isTerminal(cmd), "the attempt completed in the background (no active attempt left)");
  const found = hub.reconcileSubmission("90A1C4", "lost-a");
  eq([found.reach, found.attempt?.commandId], ["ok", cmd], "reconciliation finds the finished attempt by its request key: not 'never arrived'");
  hub.setConnectivity("unavailable");
  eq(hub.reconcileSubmission("90A1C4", "lost-a").reach, "unreachable", "hub unreachable: still unknown");
  hub.setConnectivity("connected");
  eq(hub.reconcileSubmission("90A1C4", "never-sent").attempt, null, "only a reachable hub holding no attempt for the key answers 'never arrived'");
  eq(Object.keys(hub.get().operations).length, 1, "reconciliation sent nothing");

  // Reopening Review with the associated, completed attempt: no second configuration.
  const state = hub.get();
  const reviewed = { ...d, plan: p, review: walked(p.plan, "90A1C4"), submission: { key: "lost-a", commandId: cmd } };
  const markup = renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(review.ReviewScreen, { state, draft: reviewed, setDraft: () => {} })));
  ok(/already sent/.test(markup) && !/Set up my node/.test(markup) && !/Set up again/.test(markup), "reopened Review presents the existing outcome; no Apply button");
  ok(/setup\/apply\?op=cmd-/.test(markup), "…and links to that attempt");
  const unknown = renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(review.ReviewScreen, { state, draft: { ...reviewed, submission: { key: "lost-a", commandId: null } }, setDraft: () => {} })));
  ok(/Check with your hub/.test(unknown) && /reconcile=90A1C4&amp;req=lost-a/.test(unknown) && !/Set up my node/.test(unknown), "an unresolved submission is reconciled from Review, never resubmitted");

  // An explicit new attempt after an allowed outcome stays possible; existing data stays.
  hub.reset({ hardware: "identical", apply: "rejected", installation: "first_run" });
  const g2 = hub.createGarden("G");
  const d2 = bmeDraft("90A1C4", g2);
  const p2 = guard.requestPlan(d2, hub.get());
  const rej = hub.submitConfig(submitFor(d2, p2.plan, "rej-1"));
  runToEnd(rej.attempt.commandId);
  const again = renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(review.ReviewScreen, { state: hub.get(), draft: { ...d2, plan: p2, review: walked(p2.plan, "90A1C4"), submission: { key: "rej-1", commandId: rej.attempt.commandId } }, setDraft: () => {} })));
  ok(/Set up again with these settings/.test(again), "after a rejection an explicit new attempt is offered");

  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g3 = hub.createGarden("G");
  const d3 = bmeDraft("90A1C4", g3);
  const p3 = guard.requestPlan(d3, hub.get());
  hub.submitConfig(submitFor(d3, p3.plan));
  hub.deliver("90A1C4", "sensor_reading");
  const readingsBefore = hub.get().installation.nodes["90A1C4"].channels.map((c) => c.data.state);
  ok(readingsBefore.every((x) => x === "reported"), "readings arrived");
  hub.submitConfig(submitFor(d3, p3.plan)); // explicit new attempt, same sensors
  eq(hub.get().installation.nodes["90A1C4"].appliedVersion, 2, "the explicit new configuration applied (v2)");
  eq(hub.get().installation.nodes["90A1C4"].channels.map((c) => c.data.state), readingsBefore, "existing measurement state is not reset by applying again");
  hub.reset({ hardware: "camera", apply: "immediate", installation: "first_run" });
  const gc = hub.createGarden("G");
  const cam = (k) => ({ nodeId: "C4B7E2", requestKey: k, metadata: { name: "Cam", gardenId: gc, systemId: null }, sensors: null, camera: session.CAMERA_DEFAULTS });
  hub.submitConfig(cam("c1"));
  hub.deliver("C4B7E2", "snapshot_available");
  hub.submitConfig(cam("c2"));
  eq(hub.get().installation.nodes.C4B7E2.snapshots.length, 1, "stored snapshots survive a later configuration");
}

/* ---------- F6 · Current registration and operation identity (§7) ---------- */
{
  const A = { commandId: "cmd-0001", configVersion: 1, generation: 1 };
  const read = (over = {}) => ({
    reach: "ok",
    command: { command_id: "cmd-0001", config_version: 1, generation: 1, delivery_status: "completed", ack_status: "applied", ack_reason: null, failure_reason: null, delivery_attempts: 1, ...over.command },
    config: { generation_id: 1, desired_version: 1, applied_version: 1, sync_status: "in_sync", confirmation_source: "cmd_ack", ...over.config },
    node: { provisioning_state: "provisioned", registration_generation: 1, ...over.node },
  });
  eq(applyM.applyView({ attempt: A, read: read() }), { kind: "succeeded", confirmation: "cmd_ack" }, "ACK of this command, this revision applied: success by ACK");
  ok(applyM.applyView({ attempt: A, read: read({ config: { confirmation_source: null } }) }).kind !== "succeeded", "applied with no confirmation source: not success, no ACK assumed");
  ok(applyM.applyView({ attempt: A, read: read({ command: { ack_status: null } }) }).kind !== "succeeded", "cmd_ack source without this command's ACK: not success");
  eq(applyM.applyView({ attempt: A, read: read({ command: { delivery_status: "superseded", ack_status: null, failure_reason: "confirmed_by_node" }, config: { confirmation_source: "traffic_observed" } }) }), { kind: "succeeded", confirmation: "traffic_observed" }, "observed configuration: success named as observed");
  eq(applyM.applyView({ attempt: A, read: read({ command: { command_id: "cmd-0009" } }) }), { kind: "unknown", why: "mismatched_evidence" }, "another command's record: unknown");
  eq(applyM.applyView({ attempt: A, read: read({ command: { config_version: 2 } }) }).kind, "unknown", "another revision's record: unknown");
  eq(applyM.applyView({ attempt: A, read: read({ node: { registration_generation: 2 }, config: { generation_id: 2 } }) }).kind, "generation_changed", "another registration: never this attempt's success");
  eq(applyM.applyView({ attempt: A, read: read({ config: { desired_version: 2, applied_version: 2 } }) }), { kind: "superseded", landed: true }, "applied earlier, a newer revision current now: history, not success");
  const fx = applyFx.expandRead({ delivery: "completed", ack: "applied", applied: "this", provisioned: true }, { ...A, nodeId: "n" });
  eq(fx.config.confirmation_source, null, "the fixture never defaults a missing source to cmd_ack");

  // Re-registration: the old attempt's success does not stand for the new registration.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g = hub.createGarden("G");
  const d = bmeDraft("90A1C4", g);
  const p = guard.requestPlan(d, hub.get());
  const first = hub.submitConfig(submitFor(d, p.plan));
  eq(applyM.applyView({ attempt: first.attempt, read: hub.readOperation(first.attempt.commandId) }).kind, "succeeded", "v1 succeeded in generation 1");
  hub.setApplyScenario("generation_changed");
  const second = hub.submitConfig(submitFor(d, p.plan));
  hub.advance(second.attempt.commandId);
  const node = hub.get().installation.nodes["90A1C4"];
  eq([node.generation, node.provisioning, node.appliedVersion], [2, "discovered", null], "re-registration: generation 2, no current configuration");
  eq(applyM.applyView({ attempt: first.attempt, read: hub.readOperation(first.attempt.commandId) }).kind, "generation_changed", "the old v1 success is history: it can't prove the current registration");
  ok(!installWorld.buildInstallWorld(hub.get()).nodes.has("90a1c4"), "the daily pages no longer show the node as set up");
  hub.setApplyScenario("immediate");
  const third = hub.submitConfig(submitFor(d, p.plan));
  eq([third.attempt.generation, third.attempt.configVersion], [2, 1], "a new attempt belongs to generation 2");
  eq(applyM.applyView({ attempt: third.attempt, read: hub.readOperation(third.attempt.commandId) }).kind, "succeeded", "…and only it is current success");

  // Stale results: a later configuration makes v1 history.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g2 = hub.createGarden("G");
  const v1 = hub.submitConfig(submitFor(d, guard.requestPlan(d, hub.get()).plan));
  hub.submitConfig(submitFor(d, guard.requestPlan(d, hub.get()).plan));
  eq(applyM.applyView({ attempt: v1.attempt, read: hub.readOperation(v1.attempt.commandId) }), { kind: "superseded", landed: true }, "stale v1 result reads as replaced history once v2 applied");
  void g2;

  // Actual supersession is current hub state, and observed confirmation keeps its source.
  hub.reset({ hardware: "identical", apply: "superseded", installation: "first_run" });
  hub.createGarden("G");
  const sup = hub.submitConfig(submitFor(d, guard.requestPlan(d, hub.get()).plan));
  runToEnd(sup.attempt.commandId);
  eq(hub.get().installation.nodes["90A1C4"].desiredVersion, 2, "supersession: the hub's current desired revision is newer");
  eq(applyM.applyView({ attempt: sup.attempt, read: hub.readOperation(sup.attempt.commandId) }), { kind: "superseded", landed: false }, "superseded before it landed");
  hub.reset({ hardware: "identical", apply: "lost_ack_observed", installation: "first_run" });
  hub.createGarden("G");
  const obs = hub.submitConfig(submitFor(d, guard.requestPlan(d, hub.get()).plan));
  runToEnd(obs.attempt.commandId);
  eq(hub.get().installation.nodes["90A1C4"].confirmation, "traffic_observed", "observed confirmation is recorded as observed");
  eq(applyM.applyView({ attempt: obs.attempt, read: hub.readOperation(obs.attempt.commandId) }), { kind: "succeeded", confirmation: "traffic_observed" }, "…and never shown as an ACK");
}

/* ---------- F7 · First-data reward and assessment (§8) ---------- */
{
  const FD = firstData;
  const ev = () => Object.fromEntries(Object.values(hub.get().installation.nodes).map((n) => [n.nodeId, FD.evidenceOf(n, hub.get().connectivity === "connected")]));
  const setup = (installation = "first_run", nodes = ["90A1C4"], fixture = `single:${BME}:auto_detected`) => {
    hub.reset({ hardware: "identical", apply: "immediate", installation });
    const g = installation === "populated" ? "balcony-garden" : hub.createGarden("Kitchen Garden");
    const s0 = FD.newSession(hub.get().events.length);
    for (const n of nodes) hub.submitConfig({ nodeId: n, requestKey: nextKey(), metadata: { name: `Node ${n}`, gardenId: g, systemId: null }, sensors: { request: F[fixture].request, expectedFingerprint: F[fixture].plan.plan_fingerprint, intervals: {} }, camera: null });
    return s0;
  };
  // The reviewed defect: an error reduces "never reported"; an event without change then rewarded.
  let s = FD.attribute(setup(), ev()["90A1C4"]);
  hub.deliver("90A1C4", "sensor_error");
  let r = FD.observe(s, hub.get().events, ev());
  ok(ev()["90A1C4"].neverReported < ev()["90A1C4"].expected, "after a sensor error fewer channels are 'never reported'");
  hub.deliver("90A1C4", "sensor_reading", { unreconcilable: true });
  r = FD.observe(r.session, hub.get().events, ev());
  eq(r.rewards, [], "an unchanged event after a sensor error: no reward");
  hub.deliver("90A1C4", "sensor_reading");
  r = FD.observe(r.session, hub.get().events, ev());
  eq(r.rewards.map((x) => [x.nodeId, x.kind, x.raw]), [["90A1C4", "reading", false]], "the first valid reading after the error rewards once");

  // A repeated identical report changes nothing and is not an event with change.
  hub.deliver("90A1C4", "sensor_reading");
  ok(!hub.get().events.at(-1).changedState, "the same canonical data again is recorded as no change");

  // Raw signal: rewarded as data, never as calibration success.
  s = FD.attribute(setup("first_run", ["90A1C4"], "single:ph_gravity_v2_compatible:visual_match"), ev()["90A1C4"]);
  hub.deliver("90A1C4", "sensor_reading");
  r = FD.observe(s, hub.get().events, ev());
  eq(r.rewards.map((x) => x.raw), [true], "a raw pH signal is the first data, marked raw");
  const copy = FD.rewardCopy(r.rewards[0], "pH Node");
  ok(!/reading received|is live/i.test(copy.title) && /calibrat/i.test(copy.body), "raw reward copy implies no calibration success");

  // Unrelated node events.
  s = setup("first_run", ["90A1C4", "90A1F7"]);
  s = FD.attribute(s, ev()["90A1C4"]);
  hub.deliver("90A1F7", "sensor_reading");
  eq(FD.observe(s, hub.get().events, ev()).rewards, [], "another node's reading never rewards the attributed node");

  // Populated Garden receiving a new node: waiting is scoped to the new node.
  setup("populated");
  const w = installWorld.buildInstallWorld(hub.get());
  const balcony = w.gardens.find((x) => x.id === "balcony-garden");
  ok(balcony.assessment.reason !== "Waiting for first readings" && !/Waiting for the first readings/.test(balcony.welcome.explanation), "the Garden with a reporting node is not 'waiting' as a whole");
  eq(w.nodes.get("90a1c4").assessment.reason, "Waiting for first reading", "the new node waits");
  ok(w.nodes.get("41d0a3").assessment.reason !== "Waiting for first reading", "the existing node does not");
  ok(w.coverage.some((c) => /Node 90A1C4 in Balcony Garden is waiting for its first reading/.test(c)), "coverage names the waiting node, scoped");
  setup("first_run");
  const lone = installWorld.buildInstallWorld(hub.get()).gardens[0];
  eq(lone.assessment.reason, "Waiting for first readings", "a Garden where nothing has reported yet still waits as a whole");
}

/* ---------- F8 · Demo isolation (§9) ---------- */
{
  hub.reset({ hardware: "hub_usb", apply: "immediate", installation: "populated" });
  hub.setContext("demo");
  const before = JSON.stringify({ installation: hub.get().installation, discovered: hub.get().discovered, operations: hub.get().operations, flashes: hub.get().flashes });
  eq(hub.createGarden("Demo Garden"), null, "demo: creating a Garden is refused at the adapter");
  eq(hub.createSystem("balcony-garden", "Bed"), null, "demo: creating a System is refused");
  eq(hub.simulateFlash({ path: "hub_usb", board: "bp_devkit30" }), null, "demo: flashing is refused");
  eq(hub.confirmBoard("41D0A3", "bp_devkit38"), false, "demo: board identity changes are refused");
  eq(hub.submitConfig({ nodeId: "41D0A3", requestKey: "demo", metadata: { name: "x", gardenId: "balcony-garden", systemId: null }, sensors: null, camera: null }).status, 403, "demo: configuration is refused before any partial effect");
  eq(hub.powerRestored("41D0A3"), null, "demo: power testimony is not recorded");
  hub.deliver("41D0A3", "sensor_error");
  eq(JSON.stringify({ installation: hub.get().installation, discovered: hub.get().discovered, operations: hub.get().operations, flashes: hub.get().flashes }), before, "no demo-context action changed the installation");
  ok(hub.get().trace.filter((t) => /refused: demo context/.test(t.answer)).length >= 7, "every refusal is traced");
  hub.setContext("install");
  ok(hub.createGarden("Real Garden"), "after an explicit exit the installation can change");
  const fe = await sourceOf("reference/first/FirstExperience.tsx");
  ok(/demo && \(route\.page === "start" \|\| route\.page === "start_garden" \|\| route\.page === "setup"\)/.test(fe) && /Leave the demo and continue/.test(fe), "setup routes in the demo context need an explicit exit (direct links and browser navigation alike)");
  ok(/hub\.setContext\(first\.context\)/.test(fe), "the page context reaches the adapter boundary");
}

/* ---------- F9 · Bootstrap scenario changes (§10) ---------- */
{
  const A = bootFx.bootstrapScenario("ready_later_boot");
  const B = bootFx.bootstrapScenario("terminal_storage");
  const a = boot.startBoot("ready_later_boot", A.polls);
  eq(boot.presentationKey(a.poll.last.status), "ready", "scenario A reaches Ready");
  const b = boot.startBoot("terminal_storage", B.polls);
  eq([b.count, boot.presentationKey(b.poll.last.status)], [1, "terminal_failure"], "scenario B starts a new sequence: its own first answer, not A's verdict");
  const late = boot.bootReceive(b, "ready_later_boot", A.polls, 0);
  ok(late === b, "a late answer from scenario A is ignored and cannot restore Ready");
  const stale = boot.bootReceive(boot.bootReceive(b, "terminal_storage", [{ ok: false, error: "timeout" }], 0), "terminal_storage", [{ ok: false, error: "timeout" }], 0);
  ok(boot.isStale(stale.poll) && boot.presentationKey(stale.poll.last.status) === "terminal_failure", "ordinary stale handling is kept within a scenario");
  const fe = await sourceOf("reference/first/FirstExperience.tsx");
  const bs = await sourceOf("reference/first/screens/Bootstrap.tsx");
  ok(/<BootstrapScreen key=\{first\.bootstrap\}/.test(fe) && /\[pace, scenarioId\]/.test(bs), "the page remounts per scenario and its polling is tagged with it");
}

console.log(`PASS test-ds-v2-first-r1 (${checks} checks)`);
