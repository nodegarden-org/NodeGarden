/**
 * Design System v2 — P3-R2: regression contract for the three findings
 * the independent R1 recheck left partially resolved. Runs without a
 * browser (CI), on the real modules of the reference, and drives the
 * reproduced transitions and their underlying invariants:
 *
 *  F4 hardware confirmation bound to instance, model and compatibility inputs
 *  F5 submitted configuration versus edited draft (the full small matrix)
 *  F7 complete waiting eligibility in the authoritative projection
 *
 * Each section fails against the R1 defect (see the targeted mutation run,
 * scripts/ds-v2-first-r2-mutations.mjs) and passes with the correction.
 * Browser reproductions are in scripts/ds-v2-first-r2-evidence.mjs.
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
const sourceOf = async (rel) => (await readFile(path.join(root, rel), "utf8")).replace(/\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm, "");

const ds = await importModule("../src/design-system/index.ts");
const planner = await importModule("../reference/first/fixtures/planner.ts");
const catalog = await importModule("../reference/first/fixtures/catalog.ts");
const R = await importModule("../reference/first/model/resolve.ts");
const wiring = await importModule("../reference/first/model/wiring.ts");
const applyM = await importModule("../reference/first/model/apply.ts");
const { hub } = await importModule("../reference/first/hub.ts");
const installWorld = await importModule("../reference/first/fixtures/installWorld.ts");
const guard = await importModule("../reference/first/model/guard.ts");
const session = await importModule("../reference/first/session.ts");
const sub = await importModule("../reference/first/model/submission.ts");
const review = await importModule("../reference/first/screens/Review.tsx");

const F = planner.PLANNER_FIXTURES;
const BME = "air_bme280_compatible";
const LIGHT = "light_bh1750_compatible";
const SOIL = "soil_capacitive_v12_compatible";
const FLOAT = "level_float_switch_2wire";
const BOSCH = { i2c: ["bme280"], onewire: {} };
const BMP = { i2c: ["bmp280"], onewire: {} };
const NONE = { i2c: [], onewire: {} };
const ROHM = { method: "exact_reference", manufacturer: "ROHM", model: "BH1750FVI" };
const GY = { method: "exact_reference", manufacturer: "Generic", model: "GY-302 breakout" };
let seq = 0;
const nextKey = () => `r2-${(seq += 1)}`;

const tickAll = (s, list) => list.reduce((x, c) => R.setCheck(x, c.id, true), s);
const lightPicked = () => R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "light"), "light", LIGHT);

/* ---------- F4 · Confirmation bound to the selected hardware ---------- */
{
  const key = `${LIGHT}#1`;
  let s = lightPicked();
  const rohm = R.requiredChecks(s, key, ROHM, NONE);
  const gy = R.requiredChecks(s, key, GY, NONE);
  ok(rohm.length >= 2 && gy.length === rohm.length, "both named models need an identity check and the breakout checks");

  // The reproduction: exact-model evidence for ROHM BH1750FVI, then the Generic GY-302 is selected.
  s = tickAll(s, rohm);
  ok(rohm.every((c) => s.checked.includes(c.id)), "every ROHM check ticked");
  eq(R.confirmInstance(s, key, GY, NONE).instances[0].match, null, "ROHM ticks can't confirm the GY-302: the model's identity check isn't answered");
  const idR = rohm.filter((c) => c.group === "identity");
  const idG = gy.filter((c) => c.group === "identity");
  ok(idR.length === 1 && idG.length === 1 && idR[0].id !== idG[0].id, "the identity check is bound to the named model");
  ok(/BH1750FVI/.test(idR[0].label) && /GY-302/.test(idG[0].label), "…and names it");
  ok(!idG.some((c) => s.checked.includes(c.id)), "after switching to the GY-302, its identity check shows unticked");
  ok(gy.filter((c) => c.group === "breakout").every((c) => s.checked.includes(c.id)), "unaffected evidence stays: labels and supply don't depend on the model");
  const gyDone = R.confirmInstance(tickAll(s, idG), key, GY, NONE);
  eq([gyDone.instances[0].match?.model, gyDone.choices.light.status], ["GY-302 breakout", "confirmed"], "ticking the GY-302's own identity check confirms the GY-302");
  ok(R.confirmInstance(s, key, ROHM, NONE).instances[0].match?.model === "BH1750FVI", "the ROHM claim with its own ticks still confirms the ROHM");

  // "Check again" withdraws the confirmation and the ticks it used.
  const confirmed = R.confirmInstance(s, key, ROHM, NONE);
  eq(confirmed.checked, [], "a confirmation uses its ticks up");
  const again = R.unconfirmInstance(confirmed, key);
  eq([again.instances[0].match, again.choices.light.status, again.checked], [null, "proposed", []], "Check again: no confirmation, nothing ticked");
  eq(R.confirmInstance(again, key, GY, NONE).instances[0].match, null, "…so the other model can't be confirmed from the earlier check");
  eq(R.confirmInstance(again, key, ROHM, NONE).instances[0].match, null, "…nor the same one without checking again");

  // The method is an input too.
  const visual = { method: "visual_match", visualProfile: "small_i2c_light_breakout" };
  const vis = R.requiredChecks(s, key, visual, NONE);
  ok(vis.filter((c) => c.group === "identity").every((c) => !s.checked.includes(c.id)), "another method: its identity check is unanswered");
  eq(R.confirmInstance(s, key, visual, NONE).instances[0].match, null, "…and can't be confirmed from model ticks");
  eq(R.confirmInstance(s, key, { method: "exact_reference", manufacturer: "Generic", model: "BH1750 clone" }, NONE).instances[0].match, null, "a model the recipe doesn't name can't be confirmed");
  eq(R.requiredChecks(s, key, { method: "exact_reference", manufacturer: "Generic", model: "BH1750 clone" }, NONE), [], "…and has nothing to check");

  // The physical instance is an input: a removed sensor's ticks never transfer, even to the same key.
  const before = s;
  let back = R.toggleMeasurement(R.toggleMeasurement(before, "light"), "light");
  back = R.proposeRecipe(back, "light", LIGHT);
  eq(back.instances[0].key, key, "the sensor chosen again has the same key");
  ok(back.instances[0].serial !== before.instances[0].serial, "…but is a new instance");
  eq(back.checked, [], "removing a sensor drops its ticks");
  eq(R.confirmInstance({ ...back, checked: before.checked }, key, ROHM, NONE).instances[0].match, null, "earlier ticks for a removed sensor never confirm the new one");

  // Every selection path: two copies are two instances.
  let soil = R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "soil_moisture"), "soil_moisture", SOIL);
  soil = R.proposeRecipe(soil, "soil_moisture", SOIL, true);
  const sv = { method: "visual_match", visualProfile: "capacitive_soil_pcb_v12" };
  soil = tickAll(soil, R.requiredChecks(soil, `${SOIL}#1`, sv, NONE));
  eq(R.confirmInstance(soil, `${SOIL}#2`, sv, NONE).instances[1].match, null, "ticks for probe 1 don't confirm probe 2");
  ok(R.confirmInstance(soil, `${SOIL}#1`, sv, NONE).instances[0].match, "…they confirm probe 1");

  // Seeded from discovery: detection is bound evidence; when it no longer holds, the confirmation doesn't either.
  let bme = R.seedFromDiscovery(R.emptyResolution(), "90A1C4", BOSCH);
  bme = R.confirmInstance(tickAll(bme, R.requiredChecks(bme, `${BME}#1`, { method: "auto_detected" }, BOSCH)), `${BME}#1`, { method: "auto_detected" }, BOSCH);
  ok(bme.instances[0].match, "seeded BME280 confirmed from the node's detection");
  ok(R.revalidate(bme, BOSCH) === bme, "same evidence: kept as it is");
  eq(R.revalidate(bme, NONE).instances[0].match, null, "detection gone: the auto-detected confirmation no longer counts");
  eq(R.revalidate(bme, BMP).choices.air_temperature.status, "proposed", "a BMP280 report: the BME280 is back to needing a check");
  let named = R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "air_temperature"), "air_temperature", BME);
  const bmeRef = { method: "exact_reference", manufacturer: "Bosch Sensortec", model: "BME280" };
  named = R.confirmInstance(tickAll(named, R.requiredChecks(named, `${BME}#1`, bmeRef, NONE)), `${BME}#1`, bmeRef, NONE);
  ok(named.instances[0].match, "named BME280 confirmed without detection");
  eq(R.revalidate(named, BMP).instances[0].match, null, "a later contradicting chip report invalidates it");
  const draft = { ...session.newDraft(), nodeId: "90A1C4", resolution: bme };
  const stateWith = (evidence) => ({ discovered: { "90A1C4": { nodeId: "90A1C4", board: { profileId: "bp_devkit30", source: "reported" }, discovered: evidence } } });
  eq(R.plannerRequest(guard.resolutionOf(draft, stateWith(BMP)), {}).length, 0, "the guard plans only with confirmations that hold on the node's current evidence");
  eq(R.plannerRequest(guard.resolutionOf(draft, stateWith(BOSCH)), {}).length, 1, "…and keeps them while they hold");

  // Resolved R1 behaviour preserved.
  eq(R.requiredChecks(R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "air_temperature"), "air_temperature", BME), `${BME}#1`, { method: "visual_match", visualProfile: "small_i2c_breakout_4pin" }, NONE), [], "BME280 by shape alone: still not a way to identify it");
  eq(R.identityMethods(catalog.recipe(BME), BMP), [], "a BMP280 report still leaves no way to claim a BME280");
  const fl = R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "water_level_switch"), "water_level_switch", FLOAT);
  const flChecks = R.requiredChecks(fl, `${FLOAT}#1`, { method: "visual_match", visualProfile: "float_switch_2wire" }, NONE);
  ok(flChecks.length > 0 && !flChecks.some((c) => /powered|null/i.test(c.label)), "the passive float switch: no supply to confirm");
}

/* ---------- F5 · Submitted configuration versus edited draft ---------- */
function bmeDraft(nodeId, gardenId) {
  let r = R.toggleMeasurement(R.emptyResolution(), "air_temperature");
  r = R.proposeRecipe(r, "air_temperature", BME);
  r = R.confirmInstance(tickAll(r, R.requiredChecks(r, `${BME}#1`, { method: "auto_detected" }, BOSCH)), `${BME}#1`, { method: "auto_detected" }, BOSCH);
  return { ...session.newDraft(), nodeId, name: "Basil Node", gardenId, boardChecked: true, intent: "sensors", resolution: r };
}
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
/** A draft at Review: current plan and a finished wiring review. */
function atReview(scenario, nodeId = "90A1C4") {
  hub.reset({ hardware: "identical", apply: scenario, installation: "first_run" });
  const g = hub.createGarden("Kitchen Garden");
  const d = bmeDraft(nodeId, g);
  const plan = guard.requestPlan(d, hub.get());
  return { ...d, plan, review: walked(plan.plan, nodeId) };
}
/** What Review's button does: send the draft's content with a new request key, record the association (the same model function). */
function send(d) {
  const content = sub.draftContent(d, hub.get());
  const requestKey = nextKey();
  const result = hub.submitConfig({ ...content, requestKey });
  return { result, draft: { ...d, submission: sub.associate(d.submission, requestKey, result) } };
}
const runToEnd = (commandId) => { for (let i = 0; i < 8; i += 1) hub.advance(commandId); };
const gateOf = (d) => {
  const s = hub.get();
  const a = d.submission?.commandId ? s.operations[d.submission.commandId]?.attempt ?? null : null;
  const view = a ? applyM.applyView({ attempt: a, read: hub.readOperation(a.commandId) }) : null;
  const content = sub.draftContent(d, s);
  return sub.submissionGate(d.submission, a?.configKey ?? null, view, content ? sub.configIdentity(content) : null);
};
const markup = (d) => renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(review.ReviewScreen, { state: hub.get(), draft: d, setDraft: () => {} })));
const ops = () => Object.keys(hub.get().operations).length;
const edit60 = (d) => ({ ...d, intervals: { [`${BME}#1`]: 60 } });
{
  // Identity: complete content, not the wiring fingerprint.
  let d = atReview("immediate");
  const k30 = sub.configIdentity(sub.draftContent(d, hub.get()));
  const k60 = sub.configIdentity(sub.draftContent(edit60(d), hub.get()));
  ok(k30 !== k60, "an interval change is a different configuration");
  eq(sub.draftContent(edit60(d), hub.get()).sensors.expectedFingerprint, sub.draftContent(d, hub.get()).sensors.expectedFingerprint, "…with the same wiring plan fingerprint");
  eq(sub.configIdentity(sub.draftContent({ ...d, name: "Another name" }, hub.get())), k30, "a name is node metadata, not configuration");
  ok(guard.guardStep("review", edit60(d), hub.get()).ok && wiring.reviewComplete(edit60(d).review, d.plan.plan, d.nodeId), "the wiring review still holds after a non-electrical change");

  // unchanged · start
  eq(gateOf(d).kind, "start", "nothing sent yet: start");
  ok(/Set up my node/.test(markup(d)), "…Review offers the first submission");

  // successful · unchanged
  ({ draft: d } = send(d));
  eq([ops(), hub.get().installation.nodes["90A1C4"].appliedVersion], [1, 1], "set up: cmd-0001 applied v1");
  eq(hub.get().operations["cmd-0001"].attempt.configKey, k30, "the hub records which configuration the attempt applies");
  eq(gateOf(d).kind, "done", "unchanged after success: present the outcome");
  let m = markup(d);
  ok(/already sent/.test(m) && /See the result/.test(m) && !/Set up my node|Set up again|Apply these changes/.test(m), "…no button that could send it again");

  // successful · edited (the first reproduction: 30 s → 60 s)
  hub.deliver("90A1C4", "sensor_reading");
  const readings = hub.get().installation.nodes["90A1C4"].channels.map((c) => [c.id, c.data.state]);
  const e = edit60(d);
  eq(gateOf(e), { kind: "again", edited: true }, "edited after success: an explicit new submission");
  m = markup(e);
  ok(/Apply these changes/.test(m) && /You changed this setup/.test(m) && !/This setup was already sent/.test(m), "…Review offers to apply the changes, not only 'See the result'");
  let { result, draft: e2 } = send(e);
  eq([result.status, result.attempt?.commandId, result.attempt?.configVersion], [201, "cmd-0002", 2], "the change is a new configuration revision");
  eq(hub.get().installation.nodes["90A1C4"].appliedVersion, 2, "…applied as v2");
  eq(hub.get().installation.nodes["90A1C4"].channels.map((c) => [c.id, c.data.state]), readings, "existing readings keep their identity across the revision");
  eq(gateOf(e2).kind, "done", "the edited configuration, once applied, is unchanged again");
  ok(!/Apply these changes|Set up again/.test(markup(e2)), "…and is not offered twice");
  eq(gateOf({ ...e2, intervals: {} }), { kind: "again", edited: true }, "going back to 30 s is an edit of the CURRENT configuration (v2), so it can be sent");
  ok(guard.guardStep("review", e2, hub.get()).ok, "no wiring review asked again for it");

  // Electrical edits still need the wiring step: no content without the current plan.
  let r2 = R.toggleMeasurement(e2.resolution, "soil_moisture");
  r2 = R.proposeRecipe(r2, "soil_moisture", SOIL);
  const sv = { method: "visual_match", visualProfile: "capacitive_soil_pcb_v12" };
  r2 = R.confirmInstance(tickAll(r2, R.requiredChecks(r2, `${SOIL}#1`, sv, BOSCH)), `${SOIL}#1`, sv, BOSCH);
  const wired = { ...e2, resolution: r2 };
  eq(sub.draftContent(wired, hub.get()), null, "another sensor: nothing can be sent before the new plan and its wiring review");
  ok(!guard.guardStep("review", wired, hub.get()).ok, "…Review is closed until then");
}
{
  // recovered config_pending · unchanged (the second reproduction)
  let d = atReview("config_pending");
  const { result, draft } = send(d);
  d = draft;
  eq([result.status, result.error], [409, "config_pending"], "409: a setup for this node is already running");
  eq(d.submission?.commandId, result.active.commandId, "the draft is associated with the running attempt");
  eq(result.active.configKey, sub.configIdentity(sub.draftContent(d, hub.get())), "the hub says it applies this draft's configuration");
  eq(gateOf(d), { kind: "in_progress", edited: false }, "while it runs: follow it");
  runToEnd(d.submission.commandId);
  eq(gateOf(d).kind, "done", "completed and unchanged: present its outcome");
  const m = markup(d);
  ok(!/Set up my node|Set up again|Apply these changes/.test(m) && /already sent/.test(m), "reopened Review offers no submission");
  eq(ops(), 1, "no cmd-0002");
  eq(gateOf(edit60(d)), { kind: "again", edited: true }, "recovered, then edited: an explicit new submission");
  const rsrc = await sourceOf("reference/first/screens/Review.tsx");
  ok((rsrc.match(/submission: associate\(prior, requestKey, result\)/g) ?? []).length === 3 && /submissionGate\(/.test(rsrc), "Review records every answer through the same association and decides through the gate");

  // recovered · edited while running: protected until the outcome is final
  let r = atReview("config_pending");
  r = send(r).draft;
  r = edit60(r);
  eq(gateOf(r), { kind: "in_progress", edited: true }, "edited while the recovered attempt runs: still protected");
  ok(/once this one has finished/.test(markup(r)) && !/Apply these changes/.test(markup(r)), "…and Review says when the change can be sent");
}
{
  // unresolved: lost answer, and a running attempt
  let d = atReview("response_lost");
  d = send(d).draft;
  eq(gateOf(d).kind, "reconcile", "lost answer: reconcile first");
  eq(gateOf(edit60(d)).kind, "reconcile", "…even after an edit");
  ok(!/Set up my node|Apply these changes|Set up again/.test(markup(edit60(d))), "…no submission offered");

  d = atReview("delayed");
  d = send(d).draft;
  eq(gateOf(edit60(d)), { kind: "in_progress", edited: true }, "running attempt, edited draft: no second Apply yet");
  ok(!/Apply these changes|Set up my node/.test(markup(edit60(d))), "…Review sends nothing");
  eq(ops(), 1, "one attempt");
  runToEnd(d.submission.commandId);
  eq(gateOf(edit60(d)), { kind: "again", edited: true }, "outcome final: the edit can be sent");
  eq(gateOf(d).kind, "done", "…the unchanged draft shows the outcome");

  // A rejection still invites an explicit retry of the same configuration.
  d = atReview("rejected");
  d = send(d).draft;
  runToEnd(d.submission.commandId);
  eq(gateOf(d), { kind: "again", edited: false }, "rejected: an explicit new attempt with the same settings");

  // Camera settings are configuration too; stored snapshots stay.
  hub.reset({ hardware: "camera", apply: "immediate", installation: "first_run" });
  const g = hub.createGarden("G");
  let c = { ...session.newDraft(), nodeId: "C4B7E2", name: "Cam", gardenId: g, boardChecked: true, intent: "camera" };
  c = send(c).draft;
  hub.deliver("C4B7E2", "snapshot_available");
  eq(gateOf(c).kind, "done", "camera set up and unchanged: outcome");
  const c2 = { ...c, camera: { ...c.camera, snapshot_interval: 1800 } };
  eq(gateOf(c2), { kind: "again", edited: true }, "a changed snapshot interval is a new configuration");
  send(c2);
  eq([hub.get().installation.nodes.C4B7E2.appliedVersion, hub.get().installation.nodes.C4B7E2.snapshots.length], [2, 1], "applied as v2; the stored snapshot stays");
}

/* ---------- F7 · Complete waiting eligibility ---------- */
{
  const setUp = (installation, nodes, fixture = `single:${BME}:auto_detected`, system = false) => {
    hub.reset({ hardware: "identical", apply: "immediate", installation });
    const g = installation === "populated" ? "balcony-garden" : hub.createGarden("Kitchen Garden");
    const sys = system ? hub.createSystem(g, "Bed") : null;
    for (const n of nodes) {
      // 90A1F7 reports no chip: it gets the plan recorded for a visually matched soil probe.
      const fx = n === "90A1F7" ? `single:${SOIL}:visual_match` : fixture;
      hub.submitConfig({ nodeId: n, requestKey: nextKey(), metadata: { name: `Node ${n}`, gardenId: g, systemId: sys }, sensors: { request: F[fx].request, expectedFingerprint: F[fx].plan.plan_fingerprint, intervals: {} }, camera: null });
    }
    ok(nodes.every((n) => hub.get().installation.nodes[n].provisioning === "provisioned"), `set up: ${nodes.join(", ")}`);
    return { g, sys };
  };
  /** The hub's state with one node changed (a fact the hub would hold: liveness, applied configuration). */
  const withNode = (nodeId, change) => {
    const s = hub.get();
    return { ...s, installation: { ...s.installation, nodes: { ...s.installation.nodes, [nodeId]: change(s.installation.nodes[nodeId]) } } };
  };
  const notWaiting = (garden, msg) => ok(garden.assessment.reason !== "Waiting for first readings" && !/Waiting for the first readings/.test(garden.welcome.explanation), msg);

  // Eligible baseline.
  setUp("first_run", ["90A1C4"]);
  let w = installWorld.buildInstallWorld(hub.get());
  eq(w.gardens[0].assessment.reason, "Waiting for first readings", "eligible: provisioned, expected > 0, all never reported, in contact, coverage known");

  // No contact (the reproduction).
  w = installWorld.buildInstallWorld(withNode("90A1C4", (n) => ({ ...n, contact: "no_contact" })));
  notWaiting(w.gardens[0], "no contact: the Garden is not 'waiting'");
  ok(/No contact with Node 90A1C4/.test(w.gardens[0].assessment.reason) && /no contact/i.test(w.gardens[0].welcome.explanation), "…it says what is known: no contact, state unknown");
  ok(w.nodes.get("90a1c4").assessment.reason !== "Waiting for first reading", "…the node isn't 'waiting' either");
  ok(!w.coverage.some((c) => /waiting for its first/.test(c)), "…and no waiting line is projected");
  eq(w.gardens[0].welcome.tone, "unknown", "…in the unknown tone, not the warm waiting one");

  // Unknown applied configuration (the reproduction).
  w = installWorld.buildInstallWorld(withNode("90A1C4", (n) => ({ ...n, appliedVersion: null })));
  notWaiting(w.gardens[0], "no applied revision: not 'waiting'");
  ok(/Expected readings unknown/.test(w.gardens[0].assessment.reason), "…expected readings are unknown");
  w = installWorld.buildInstallWorld(withNode("90A1C4", (n) => ({ ...n, applied: { sensors: 1, camera: null }, channels: [] })));
  ok(w.gardens[0].assessment.reason !== "Waiting for first readings", "an applied revision whose measurements aren't known: not 'waiting'");

  // Another node in the same Garden without a known applied configuration (re-registered).
  setUp("first_run", ["90A1C4", "90A1F7"]);
  w = installWorld.buildInstallWorld(withNode("90A1F7", (n) => ({ ...n, provisioning: "discovered", generation: 2, desiredVersion: null, appliedVersion: null, confirmation: null })));
  notWaiting(w.gardens[0], "a re-registered node with unknown coverage disqualifies Garden-wide waiting");
  eq(w.nodes.get("90a1c4").assessment.reason, "Waiting for first reading", "…the eligible node still waits, scoped to itself");
  ok(w.coverage.some((c) => /Node 90A1C4 in Kitchen Garden is waiting/.test(c)) && !w.coverage.some((c) => /Kitchen Garden is waiting for its first readings/.test(c)), "…coverage stays scoped");
  w = installWorld.buildInstallWorld(withNode("90A1F7", (n) => ({ ...n, contact: "no_contact" })));
  notWaiting(w.gardens[0], "one of two waiting nodes out of contact: not 'waiting' as a whole");
  ok(!w.coverage.some((c) => /Node 90A1F7 .*waiting/.test(c)), "…the node without contact is not listed as waiting");

  // System scope.
  setUp("first_run", ["90A1C4", "90A1F7"], `single:${BME}:auto_detected`, true);
  w = installWorld.buildInstallWorld(hub.get());
  const sys = [...w.systems.values()][0];
  eq(sys.assessment.reason, "Waiting for first readings", "a System where everything eligible waits");
  w = installWorld.buildInstallWorld(withNode("90A1F7", (n) => ({ ...n, contact: "no_contact" })));
  ok([...w.systems.values()][0].assessment.reason !== "Waiting for first readings", "…not with a node out of contact");

  // Populated Garden: scope preserved; a new node without contact adds no wait.
  setUp("populated", ["90A1C4"]);
  w = installWorld.buildInstallWorld(hub.get());
  notWaiting(w.gardens.find((x) => x.id === "balcony-garden"), "populated Garden: not waiting as a whole");
  eq(w.nodes.get("90a1c4").assessment.reason, "Waiting for first reading", "…the new node waits, scoped");
  w = installWorld.buildInstallWorld(withNode("90A1C4", (n) => ({ ...n, contact: "no_contact" })));
  ok(!w.coverage.some((c) => /90A1C4.*waiting/.test(c)) && w.nodes.get("90a1c4").assessment.reason !== "Waiting for first reading", "…a new node without contact is not 'waiting' anywhere");
  eq(w.gardens.find((x) => x.id === "balcony-garden").assessment.reason, "No limits configured yet", "…and the populated Garden stays populated");

  // Failures and an unavailable hub stay what they were.
  setUp("first_run", ["90A1C4"]);
  hub.deliver("90A1C4", "sensor_error");
  eq(installWorld.buildInstallWorld(hub.get()).gardens[0].assessment.state, "attention", "a sensor error: attention, never waiting");
  setUp("first_run", ["90A1C4"]);
  hub.setConnectivity("unavailable");
  eq(installWorld.buildInstallWorld(hub.get()).gardens[0].welcome.tone, "unknown", "hub unavailable: unknown, never waiting");
  hub.setConnectivity("connected");
}

console.log(`PASS test-ds-v2-first-r2 (${checks} checks)`);
