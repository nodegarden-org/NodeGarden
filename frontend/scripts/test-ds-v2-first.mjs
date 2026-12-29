/**
 * Design System v2 — P3 connected First Experience: regression contract.
 *
 * Runs without a browser (CI), on the real modules of the reference:
 *  1. Living Bootstrap: D4.4.1 precedence, stale handling, retry
 *     eligibility, growth semantics, sanitised diagnostics (UX W09A).
 *  2. Planner fixture adapter: lookup of real planner output, board
 *     refusals first, intervals outside the electrical projection (W09C.10).
 *  3. Select & Resolve: physical instances vs output channels, one-time
 *     positive seeding, explicit confirmation, BMP280 never humidity (W09C.05–06).
 *  4. Guided Wiring: tasks only from plan labels, fingerprint-bound review (W09C.07–10).
 *  5. Unified Apply: attempt identity, no success from HTTP acceptance,
 *     observed confirmation without a fabricated ACK, unknown stays
 *     unknown, no blanket retry (W09C.12–14, DS-M02).
 *  6. Fixture hub: duplicate submission guard, reconciliation after a lost
 *     response, metadata partial effect, generation change (W09C.14).
 *  7. First data: waiting qualification, attributed genuine rewards only,
 *     no duplicates or replays, camera stored-snapshot rule (W09C.15–16).
 *  8. Demo isolation, hardware recommendation, rendered DS components,
 *     no data access.
 * Browser journeys are in scripts/ds-v2-first-evidence.mjs (not CI).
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
/** The person ticks every check bound to this claim, then confirms (P3-R2: confirmation needs its own ticks). */
const confirmTicked = (M, s, key, claim, ev) => M.confirmInstance(M.requiredChecks(s, key, claim, ev).reduce((x, c) => M.setCheck(x, c.id, true), s), key, claim, ev);

const ds = await importModule("../src/design-system/index.ts");
const boot = await importModule("../reference/first/model/bootstrap.ts");
const bootFx = await importModule("../reference/first/fixtures/bootstrap.ts");
const planner = await importModule("../reference/first/fixtures/planner.ts");
const catalog = await importModule("../reference/first/fixtures/catalog.ts");
const resolve = await importModule("../reference/first/model/resolve.ts");
const wiring = await importModule("../reference/first/model/wiring.ts");
const applyM = await importModule("../reference/first/model/apply.ts");
const applyFx = await importModule("../reference/first/fixtures/apply.ts");
const hubMod = await importModule("../reference/first/hub.ts");
const firstData = await importModule("../reference/first/model/firstData.ts");
const installWorld = await importModule("../reference/first/fixtures/installWorld.ts");
const hardware = await importModule("../reference/first/model/hardware.ts");
const discovery = await importModule("../reference/first/fixtures/discovery.ts");
const guard = await importModule("../reference/first/model/guard.ts");
const session = await importModule("../reference/first/session.ts");
const world = await importModule("../reference/daily/world.ts");
const router = await importModule("../reference/daily/router.ts");
const { hub } = hubMod;

/* ---------- 1. Living Bootstrap (UX W09A) ---------- */
{
  const S = (state, extra = {}) => ({ schema: "nodegarden-appliance-status/1", state, reason: null, retryable: "false", action_required: "none", data_safe: "true", source: "converge", boot_id: "b", updated_utc: "2026-12-09T08:00:00Z", ...extra });
  const key = boot.presentationKey;
  eq(key(null), "status_unavailable", "no record: status unavailable");
  eq(key(S("unknown")), "status_unavailable", "unknown: status unavailable (never failure)");
  eq(key(S("preparing")), "convergence_in_progress", "preparing: convergence");
  eq(key(S("waiting")), "convergence_in_progress", "waiting is still convergence");
  eq(key(S("starting")), "starting", "starting without observation");
  eq(key(S("starting"), { state: "waiting_for_network", reason: "no_lan_address", attempts: 1, waiting_since: "x" }), "waiting_for_network", "starting + current observation: waiting for network");
  eq(key(S("preparing"), { state: "waiting_for_network", reason: "no_lan_address", attempts: 1, waiting_since: "x" }), "convergence_in_progress", "the observation refines only starting");
  eq(key(S("ready")), "ready", "ready");
  eq(key(S("failed", { retryable: "true", action_required: "none" })), "retryable_failure", "retryable failure needs retryable=true and action none");
  eq(key(S("failed", { retryable: "true", action_required: "required" })), "terminal_failure", "action required is not retryable presentation");
  eq(key(S("failed", { retryable: null, action_required: null })), "terminal_failure", "unknown retryability: terminal presentation");
  eq(Object.keys(boot.REASON_TEXT).sort(), [...bootFx.APPLIANCE_REASONS].sort(), "all eight reason codes keep their technical text");
  const terminal = boot.bootstrapView(S("failed", { reason: null, retryable: null, action_required: null, data_safe: "unknown" }));
  ok(!/try again automatically/i.test(terminal.explanation + terminal.next) && /Don't erase or reflash/.test(terminal.next), "unknown-cause failure: no retry claim, data-preserving fallback");
  ok(boot.bootstrapView(S("failed", { reason: "storage_readonly", data_safe: "false" })).caution === boot.DATA_NOT_SAFE, "data_safe=false adds the caution");
  const ready = boot.bootstrapView(S("ready"));
  ok(ready.tone === "done" && !/healthy|live/i.test(ready.explanation), "ready is a startup record, not live health");
  // Stale after two consecutive failed polls; last verdict kept.
  let p = boot.pollReducer({ last: null, consecutiveFailures: 0, lastSuccessAt: null }, { ok: true, status: S("ready"), service: {}, retryPredicate: "deny" }, 0);
  p = boot.pollReducer(p, { ok: false, error: "timeout" }, 1);
  ok(!boot.isStale(p), "one failed poll is not stale");
  p = boot.pollReducer(p, { ok: false, error: "timeout" }, 2);
  ok(boot.isStale(p) && p.last.status.state === "ready", "two failed polls: stale, last verdict retained");
  // Retry eligibility: helper predicate, not in flight, not stale.
  const rv = boot.bootstrapView(S("failed", { retryable: "true" }));
  const last = (pred) => ({ ok: true, status: S("failed", { retryable: "true" }), service: {}, retryPredicate: pred });
  ok(boot.manualRetryOffered(rv, last("allow"), false, false), "Try again offered when the helper allows");
  ok(!boot.manualRetryOffered(rv, last("deny"), false, false), "automatic retry alone: no manual button");
  ok(!boot.manualRetryOffered(rv, last("allow"), true, false) && !boot.manualRetryOffered(rv, last("allow"), false, true), "never while in flight or stale");
  ok(!boot.manualRetryOffered(boot.bootstrapView(S("failed", { retryable: "false" })), last("allow"), false, false), "terminal failure: no Try again");
  eq([boot.retryNote(202), boot.retryNote(409), boot.retryNote(429)], ["Trying again…", null, "NodeGarden is already trying again."], "retry bridge copy: 202 is not success, 409 silent");
  eq(boot.growthFor("retryable_failure", 2), { stage: 2, pose: "droop" }, "retryable setback droops at the stage reached");
  eq(boot.growthFor("terminal_failure", 1), { stage: 1, pose: "kink" }, "interruption kinks, not a dead plant");
  eq(boot.growthFor("terminal_failure", 0), { stage: 0, pose: "kink" }, "unknown preceding stage: deviation from the seed");
  eq([0, 1, 2, 3].map((n) => boot.growthFor(["status_unavailable", "convergence_in_progress", "starting", "ready"][n], 0).stage), [0, 1, 2, 3], "four stages, one identity");
  const text = boot.diagnosticsText({ view: rv, poll: p, stale: true, extra: { wifi_psk: "secret", api_token: "t", note: "kept" } });
  ok(!/secret|wifi_psk|api_token/.test(text) && /note: kept/.test(text) && /live_check: not performed/.test(text), "diagnostics drop credential-like keys and claim no live check");
  for (const s of bootFx.BOOTSTRAP_SCENARIOS) {
    for (const poll of s.polls) {
      if (poll.ok && poll.status.state === "unknown") ok(poll.status.data_safe === "unknown", `${s.id}: unknown carries data_safe unknown (D-6)`);
    }
  }
}

/* ---------- 2. Planner fixture adapter (UX W09C.10) ---------- */
{
  const F = planner.PLANNER_FIXTURES;
  const board = { profileId: "bp_devkit30", source: "reported" };
  for (const [name, entry] of Object.entries(F)) {
    if (entry.plan) ok(/^[0-9a-f]{64}$/.test(entry.plan.plan_fingerprint), `${name}: opaque 64-hex fingerprint from the hub`);
    if (name.startsWith("refusal_unknown") || name.startsWith("refusal_esp32cam") || name.startsWith("multi_interval_60")) continue;
    const answer = planner.previewPlan({ profileId: entry.board_profile_id, source: entry.board_identity_source }, entry.request, entry.discovered);
    eq(answer.kind === "plan" ? answer.plan : answer.errors, entry.plan ?? entry.refusal.errors, `${name}: the request returns exactly the recorded planner output`);
  }
  const multi = F.multi.request;
  const slower = multi.map((r) => ({ ...r, operational_settings: { interval_seconds: 300 } }));
  eq(planner.previewPlan(board, slower, F.multi.discovered).plan.plan_fingerprint, F.multi.plan.plan_fingerprint, "intervals are outside the electrical projection");
  eq(planner.previewPlan(board, F.refusal_bmp280_not_detected.request, { i2c: [] }).errors[0].code, "detected_only_not_detected", "BMP280 claimed without evidence: the planner's refusal");
  eq(planner.previewPlan(board, F.refusal_bmp280_not_detected.request, { i2c: ["bmp280"] }).kind, "plan", "BMP280 with positive evidence: planned");
  eq(F.multi_interval_60.plan.plan_fingerprint, F.multi.plan.plan_fingerprint, "the hub itself gives the same fingerprint for a changed interval");
  eq(planner.previewPlan({ profileId: null, source: "unknown" }, multi).errors[0].code, "board_identity_required", "unknown board refuses first");
  eq(planner.previewPlan({ profileId: "bp_esp32cam", source: "reported" }, multi).errors[0].code, "board_not_standard_plannable", "camera board refuses sensor planning");
  eq(planner.previewPlan(board, F.refusal_ph_ec_shared_water.request).errors[0].code, "recipe_compatibility_conflict", "pH with EC on one node is refused");
  eq(planner.previewPlan(board, [{ ...multi[0], instance_key: "x#9" }]).kind, "no_fixture", "unrecorded request: reference limitation, never a guessed plan");
  ok(planner.boardChangedPlan("multi").plan_fingerprint !== F.multi.plan.plan_fingerprint, "board change: a genuinely different plan");
  const src = await readFile(path.join(root, "reference/first/fixtures/planner.ts"), "utf8");
  ok(!/gpio\s*[:=]|board_label\s*:/.test(src.replace(/\/\*[\s\S]*?\*\//g, "")), "the adapter computes no pin or label");
}

/* ---------- 3. Select & Resolve (UX W09C.05–06) ---------- */
const BME = "air_bme280_compatible";
const SOIL = "soil_capacitive_v12_compatible";
{
  const R = resolve;
  const bosch = { i2c: ["bme280"], onewire: {} };
  const bmp = { i2c: ["bmp280"], onewire: {} };
  const none = { i2c: [], onewire: {} };
  let r = R.seedFromDiscovery(R.emptyResolution(), "n1", bosch);
  eq([...r.selected].sort(), ["air_pressure", "air_temperature", "humidity"], "positive BME280 evidence seeds its three measurements");
  eq(r.instances.length, 1, "…as ONE physical sensor");
  ok(r.instances[0].match === null && r.selected.every((m) => r.choices[m].status === "proposed"), "a proposal is not a confirmation");
  ok(!R.resolutionComplete(r).complete, "proposed hardware blocks wiring");
  const b = R.seedFromDiscovery(R.emptyResolution(), "n2", bmp);
  ok(!b.selected.includes("humidity") && b.selected.includes("air_pressure"), "BMP280 evidence never seeds humidity");
  ok(!R.offeredRecipes("humidity", bmp).some((o) => o.device_type === "bmp280"), "BMP280 is never offered for humidity");
  ok(R.offeredRecipes("air_temperature", bmp).some((o) => o.device_type === "bmp280"), "detected-only BMP280 offered on positive evidence");
  ok(!R.offeredRecipes("air_temperature", none).some((o) => o.device_type === "bmp280"), "…and never without it");
  eq(R.seedFromDiscovery(R.emptyResolution(), "n3", none).selected, [], "empty discovery seeds nothing (absence is not evidence)");
  let removed = R.toggleMeasurement(r, "air_pressure");
  removed = R.seedFromDiscovery(removed, "n1", bosch);
  ok(!removed.selected.includes("air_pressure"), "after seeding, the selection belongs to the person");
  ok(R.contradictingEvidence(catalog.recipe(BME), bmp) !== null, "a reported BMP280 contradicts a claimed BME280");
  ok(R.detectionSupports(catalog.recipe(BME), bosch) && !R.detectionSupports(catalog.recipe(SOIL), bosch), "auto_detected only where the recipe and evidence allow");
  // Confirm the BME280 once: all three measurements resolve, one device in the request.
  r = confirmTicked(R, r, r.instances[0].key, { method: "auto_detected" }, bosch);
  ok(R.resolutionComplete(r).complete, "one confirmation covers every output of the physical sensor");
  const req = R.plannerRequest(r, {});
  eq(req.length, 1, "one physical sensor, one planned device");
  eq(req[0].operational_settings.interval_seconds, 30, "the product default interval (30 s)");
  // Two soil probes stay two instances, each confirmed on its own.
  let s = R.toggleMeasurement(R.emptyResolution(), "soil_moisture");
  s = R.proposeRecipe(s, "soil_moisture", SOIL);
  s = R.proposeRecipe(s, "soil_moisture", SOIL, true);
  eq(s.instances.map((i) => i.key), [`${SOIL}#1`, `${SOIL}#2`], "a second copy is a second instance");
  s = confirmTicked(R, s, `${SOIL}#1`, { method: "visual_match", visualProfile: "capacitive_soil_pcb_v12" }, none);
  ok(!R.resolutionComplete(s).complete, "every copy needs its own confirmation");
  s = confirmTicked(R, s, `${SOIL}#2`, { method: "visual_match", visualProfile: "capacitive_soil_pcb_v12" }, none);
  eq(R.plannerRequest(s, { [`${SOIL}#2`]: 60 }).map((d) => [d.instance_key, d.match_provenance.match_method, d.operational_settings.interval_seconds]), [[`${SOIL}#1`, "visual_match", 30], [`${SOIL}#2`, "visual_match", 60]], "per-instance intervals and explicit visual matches");
  // Humidity after confirming air temperature reuses the same BME280.
  let h1 = R.toggleMeasurement(R.emptyResolution(), "air_temperature");
  h1 = R.proposeRecipe(h1, "air_temperature", BME);
  h1 = R.toggleMeasurement(h1, "humidity");
  h1 = R.proposeRecipe(h1, "humidity", BME);
  eq(h1.instances.length, 1, "a second output of the same sensor is not a second sensor");
  ok(h1.instances[0].match === null, "proposing never assigns a visual match");
  const d = R.declineMeasurement(R.toggleMeasurement(R.emptyResolution(), "ph"), "ph");
  ok(d.choices.ph.status === "declined" && R.plannerRequest(d, {}).length === 0 && !R.resolutionComplete(d).complete, "“looks different” withdraws, never a custom match; nothing left to plan");
  const u = R.markUncertain(R.toggleMeasurement(R.emptyResolution(), "ph"), "ph");
  eq(R.resolutionComplete(u).blocking, ["ph"], "“not sure” blocks wiring until settled");
  ok(R.visualChecks(catalog.recipe(BME)).some((c) => /3\.3 V/.test(c)) && R.visualChecks(catalog.recipe(BME)).some((c) => /VCC GND SCL SDA/.test(c)), "visual confirmation covers labels and supply voltage from the recipe");
  ok(R.notInStandard("ec", none).some((o) => o.support_level === "pro"), "Pro-only hardware is named, not offered");
}

/* ---------- 4. Guided Wiring (UX W09C.07–10) ---------- */
{
  const F = planner.PLANNER_FIXTURES;
  for (const name of ["multi", `single:${SOIL}:visual_match`, "single:water_temp_ds18b20_3wire:visual_match", "single:ph_gravity_v2_compatible:visual_match", `single:${BME}:auto_detected`]) {
    const plan = F[name].plan;
    const tasks = wiring.wiringTasks(plan);
    const labels = new Set(plan.devices.flatMap((dv) => dv.resolved_terminals.flatMap((t) => [t.target.board_label, ...(t.target.board_labels ?? [])])).filter(Boolean));
    ok(tasks.filter((t) => t.kind === "connect").every((t) => labels.has(t.boardLabel)), `${name}: every line ends at a label the plan prints`);
    ok(!tasks.some((t) => t.kind === "connect" && ["not_connected", "module_local"].includes(t.terminal.target.kind)), `${name}: unconnected and module-local terminals are notes, not wires`);
    eq(new Set(tasks.map((t) => t.id)).size, tasks.length, `${name}: stable unique task identities`);
  }
  const multi = F.multi.plan;
  const tasks = wiring.wiringTasks(multi);
  eq(tasks.filter((t) => t.kind === "distribution").map((t) => t.net.net_id).sort(), ["3v3", "gnd"], "shared nets needing distribution come first as their own tasks");
  ok(tasks[0].kind === "distribution", "distribution before anything lands on it");
  ok(tasks.some((t) => t.kind === "part" && /4\.7/.test(t.description)), "DS18B20 pull-up is a task from the plan");
  ok(wiring.requiredChecks(multi).some((c) => c.id.startsWith("part:")) && wiring.requiredChecks(multi).some((c) => c.id === "no5v"), "checks derive from plan content (parts, 3V3 supply)");
  let rv = wiring.emptyReview(multi.plan_fingerprint, "B4E62D");
  ok(!wiring.reviewComplete(rv, multi, "B4E62D"), "an empty review is not complete");
  rv = { ...rv, prepared: true, oriented: true, done: tasks.map((t) => t.id), checks: wiring.requiredChecks(multi).map((c) => c.id), checksConfirmed: true, powerMarker: 10, returned: null };
  ok(!wiring.reviewComplete(rv, multi, "B4E62D"), "without the same node coming back, review is not complete");
  rv = { ...rv, returned: { seq: 11, nodeId: "B4E62D" } };
  ok(wiring.reviewComplete(rv, multi, "B4E62D"), "every gate passed for this plan");
  const changed = planner.boardChangedPlan("multi");
  ok(!wiring.reviewComplete(rv, changed, "B4E62D") && wiring.reviewFor(rv, changed, "B4E62D").done.length === 0, "an electrical change invalidates the review");
  ok(wiring.changedConnections(multi, changed).length > 0, "the changed connections can be named");
  const draft = { ...session.newDraft(), nodeId: "B4E62D", name: "N", gardenId: "g", boardChecked: true, intent: "sensors" };
  const fakeState = { discovered: { B4E62D: discovery.HARDWARE_SCENARIOS[0].flashes[0].after[0] }, installation: { gardens: [{ id: "g" }], systems: [] } };
  eq(guard.guardStep("review", { ...draft, plan: { kind: "plan", plan: multi, fixture: "multi", input: guard.planInput(draft, fakeState) }, review: null }, fakeState).ok, false, "deep link to Review without a wiring review is refused");
  eq(guard.guardStep("wiring", session.newDraft(), fakeState).ok, false, "deep link without a draft is refused");
}

/* ---------- 5. Unified Apply (UX W09C.12–14) ---------- */
{
  const attempt = { commandId: "cmd-0001", configVersion: 1, generation: 1 };
  const views = (id) => applyFx.applyScenario(id).reads.map((step) => applyM.applyView({ attempt, read: applyFx.expandRead(step, { ...attempt, nodeId: "n" }) }));
  const kinds = (id) => views(id).map((v) => v.kind);
  eq(applyM.applyView({ attempt: null, read: null }).kind, "working", "request in flight: working, not success");
  eq(applyM.applyView({ attempt, read: null }), { kind: "working", phase: "preparing", persistent: true }, "HTTP 201 alone is not success");
  eq(kinds("immediate"), ["succeeded"], "immediate confirmed success");
  eq(views("immediate")[0].confirmation, "cmd_ack", "…by ACK");
  eq(kinds("delayed"), ["working", "working", "working", "working", "succeeded"], "preparing/sending/waiting are ONE visible state");
  ok(kinds("auto_retry").includes("retrying") && !views("auto_retry").filter((v) => v.kind === "retrying").some(applyM.newAttemptAllowed), "automatic retry: no competing manual retry");
  eq(kinds("rejected").at(-1), "rejected", "rejection");
  eq(kinds("expired").at(-1), "expired", "expiry");
  eq(kinds("unsupported").at(-1), "unsupported", "unsupported firmware");
  eq(kinds("superseded").at(-1), "superseded", "genuine supersession by a newer revision");
  eq(views("lost_ack_observed").at(-1), { kind: "succeeded", confirmation: "traffic_observed" }, "lost ACK, observed applied config: success without a fabricated ACK");
  ok(!kinds("lost_ack_observed").includes("superseded"), "confirmed_by_node supersession is not shown as replaced");
  const notYet = applyFx.expandRead({ delivery: "superseded", attempts: 1, failure: "confirmed_by_node", applied: "none" }, { ...attempt, nodeId: "n" });
  eq(applyM.applyView({ attempt, read: notYet }).kind, "working", "superseded by the node's own confirmation, applied not yet visible: still waiting, never “replaced”");
  eq(kinds("generation_changed").at(-1), "generation_changed", "registration generation change");
  ok(kinds("hub_disconnect").includes("unknown") && kinds("hub_disconnect").at(-1) === "succeeded", "disconnect is unknown, then the same attempt resolves");
  const step = applyFx.applyScenario("immediate").reads[0];
  eq(applyM.applyView({ attempt, read: applyFx.expandRead(step, { ...attempt, nodeId: "n" }), stale: true }).kind, "unknown", "stale cached evidence is never a terminal success");
  const other = applyFx.expandRead(step, { commandId: "cmd-0001", configVersion: 2, generation: 1, nodeId: "n" });
  ok(applyM.applyView({ attempt, read: other }).kind !== "succeeded", "a different revision's application is not this attempt's success");
  eq(applyM.applyView({ attempt: null, read: null, local: { kind: "ambiguous_submission" } }).kind, "unknown", "lost response: unknown until reconciled");
  for (const k of ["working", "retrying", "unknown"]) ok(!applyM.newAttemptAllowed({ kind: k }), `${k}: no new attempt (no duplicate submission)`);
  for (const k of ["rejected", "expired", "plan_changed", "failed_before_command", "generation_changed"]) ok(applyM.newAttemptAllowed({ kind: k }), `${k}: a corrected new attempt may follow`);
  eq(applyM.applyCopy({ kind: "working", phase: "waiting", persistent: true }, { nodeName: "N", gardenName: "G" }).headline, "Bringing your node to life.", "approved working copy");
  eq(applyM.applyCopy({ kind: "retrying", attempts: 2 }, { nodeName: "N", gardenName: "G" }).headline, "Taking a little longer.", "approved retry copy");
  eq(applyM.applyCopy({ kind: "succeeded", confirmation: "cmd_ack" }, { nodeName: "N", gardenName: "G" }).headline, "You did it.", "approved success copy");
  ok(!/leave/i.test(applyM.applyCopy({ kind: "working", phase: "preparing", persistent: false }, { nodeName: "N", gardenName: "G" }).body), "no background-continuation claim before a persistent command exists");
  ok(applyFx.APPLY_SCENARIOS.length >= 14, "every required Apply scenario is authored");
}

/* ---------- 6. Fixture hub (UX W09C.14) ---------- */
const PLAN = planner.PLANNER_FIXTURES[`single:${BME}:auto_detected`].plan;
let reqSeq = 0;
const sensorsFor = (name) => ({ request: planner.PLANNER_FIXTURES[name].request, expectedFingerprint: planner.PLANNER_FIXTURES[name].plan.plan_fingerprint, intervals: {} });
const submission = (nodeId, gardenId, requestKey = `t-${(reqSeq += 1)}`) => ({ nodeId, requestKey, metadata: { name: "Basil Node", gardenId, systemId: null }, sensors: sensorsFor(`single:${BME}:auto_detected`), camera: null });
{
  hub.reset({ hardware: "identical", apply: "delayed", installation: "first_run" });
  const g = hub.createGarden("Kitchen Garden");
  ok(hub.get().installation.gardens.length === 1, "a created Garden persists immediately");
  const first = hub.submitConfig(submission("90A1C4", g));
  eq(first.status, 201, "first submission creates one command");
  const again = hub.submitConfig(submission("90A1C4", g));
  ok(again.status === 409 && again.error === "config_pending" && again.active.commandId === first.attempt.commandId, "a second submission joins the active attempt");
  eq(Object.keys(hub.get().operations).length, 1, "no duplicate command");
  for (let i = 0; i < 6; i += 1) hub.advance(first.attempt.commandId);
  const n = hub.get().installation.nodes["90A1C4"];
  ok(n.provisioning === "provisioned" && n.channels.length === 3 && n.channels.every((c) => c.data.state === "never_reported"), "success: provisioned with expected, never-reported channels");
  eq(hub.get().installation.setupState, "completed", "setup state completes only on provisioning");

  hub.reset({ hardware: "identical", apply: "response_lost", installation: "first_run" });
  const g2 = hub.createGarden("G");
  eq(hub.submitConfig(submission("90A1C4", g2, "lost-1")).status, "network_error", "lost response is ambiguous to the page");
  ok(hub.reconcileSubmission("90A1C4", "lost-1").attempt !== null && Object.keys(hub.get().operations).length === 1, "reconciliation finds the one attempt the hub created");

  hub.reset({ hardware: "identical", apply: "failed_before_command", installation: "first_run" });
  const g3 = hub.createGarden("G");
  eq(hub.submitConfig(submission("90A1C4", g3)).status, 422, "refused before a command");
  ok(hub.get().installation.nodes["90A1C4"].name === "Basil Node" && Object.keys(hub.get().operations).length === 0, "metadata partial effect is real and stated; no command exists");

  hub.reset({ hardware: "identical", apply: "plan_changed", installation: "first_run" });
  const g4 = hub.createGarden("G");
  const changed = hub.submitConfig(submission("90A1C4", g4));
  ok(changed.status === 409 && changed.error === "wiring_plan_changed" && changed.plan.plan_fingerprint !== PLAN.plan_fingerprint, "409 wiring_plan_changed carries the recomputed plan");
  eq(Object.keys(hub.get().operations).length, 0, "plan changed: no revision, no command");

  hub.reset({ hardware: "identical", apply: "generation_changed", installation: "first_run" });
  const g5 = hub.createGarden("G");
  const gen = hub.submitConfig(submission("90A1C4", g5));
  hub.advance(gen.attempt.commandId);
  ok(hub.get().installation.nodes["90A1C4"].generation === 2 && hub.get().installation.nodes["90A1C4"].provisioning === "discovered", "re-registration: new generation, back to discovered");

  hub.reset({ hardware: "hub_usb", apply: "immediate", installation: "first_run" });
  ok(Object.keys(hub.get().discovered).length === 0, "before flashing nothing is discovered");
  hub.simulateFlash({ path: "hub_usb", board: "bp_devkit30" });
  ok(hub.get().discovered.B4E62D && hub.get().trace.some((t) => /SIMULATED flash/.test(t.call)), "flash is simulated and traced; the verified identity appears");
}

/* ---------- 7. First data (UX W09C.15–16) ---------- */
{
  const F = firstData;
  const setup = (installation = "first_run", apply = "immediate") => {
    hub.reset({ hardware: "identical", apply, installation });
    const g = installation === "populated" ? "balcony-garden" : hub.createGarden("Kitchen Garden");
    hub.submitConfig(submission("90A1C4", g));
    return F.newSession(hub.get().events.length);
  };
  const ev = () => Object.fromEntries(Object.values(hub.get().installation.nodes).map((n) => [n.nodeId, F.evidenceOf(n, hub.get().connectivity === "connected")]));
  let s = setup();
  ok(F.waitingQualifies(ev()["90A1C4"]), "provisioned, all expected never reported, contact ok: waiting qualifies");
  s = F.attribute(s, ev()["90A1C4"]);
  hub.deliver("90A1C4", "sensor_error");
  let r = F.observe(s, hub.get().events, ev());
  eq(r.rewards, [], "sensor_error never rewards");
  ok(!F.waitingQualifies(ev()["90A1C4"]), "a failed sensor disqualifies warm waiting");

  s = F.attribute(setup(), ev()["90A1C4"]);
  hub.deliver("90A1C4", "sensor_reading", { unreconcilable: true });
  r = F.observe(s, hub.get().events, ev());
  eq(r.rewards, [], "an event without a reconciled change does not reward");
  hub.deliver("90A1C4", "sensor_reading");
  r = F.observe(r.session, hub.get().events, ev());
  eq(r.rewards.map((x) => [x.nodeId, x.kind]), [["90A1C4", "reading"]], "a genuine, reconciled first reading rewards once");
  hub.deliver("90A1C4", "sensor_reading");
  eq(F.observe(r.session, hub.get().events, ev()).rewards, [], "duplicate readings never reward again");
  eq(F.observe(F.newSession(0), hub.get().events, ev()).rewards, [], "a new session (reload) replays nothing");

  s = setup();
  hub.deliver("90A1C4", "sensor_reading");
  s = F.attribute(s, ev()["90A1C4"]);
  eq(F.observe(s, hub.get().events, ev()).rewards, [], "data already present at handoff: no reward");

  s = setup();
  hub.deliver("90A1C4", "sensor_reading");
  eq(F.observe(s, hub.get().events, ev()).rewards, [], "a node this session did not hand off is not rewarded");

  s = F.attribute(setup("populated"), ev()["90A1C4"]);
  const herb = ev()["41D0A3"];
  ok(herb.neverReported === 0 && !F.waitingQualifies(herb), "the existing node in a populated Garden stays populated");
  hub.deliver("90A1C4", "sensor_reading");
  eq(F.observe(s, hub.get().events, ev()).rewards.map((x) => x.nodeId), ["90A1C4"], "reward for the new node inside a populated Garden, attributed to it");
  const w = installWorld.buildInstallWorld(hub.get());
  const balcony = w.gardens.find((g) => g.id === "balcony-garden");
  ok(balcony.directNodeIds.length === 2 && w.measurements.size === 6, "both nodes and all their channels appear in the populated Garden");

  // Calibration-required data is never shown as interpreted.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const PH = planner.PLANNER_FIXTURES["single:ph_gravity_v2_compatible:visual_match"].plan;
  const gp = hub.createGarden("G");
  hub.submitConfig({ ...submission("90A1C4", gp), sensors: sensorsFor("single:ph_gravity_v2_compatible:visual_match") });
  hub.deliver("90A1C4", "sensor_reading");
  const phCard = [...installWorld.buildInstallWorld(hub.get()).measurements.values()][0];
  ok(phCard.reading.status === "calibration_required" && /Calibrate/.test(phCard.assessment.reason), "pH raw signal stays visibly uncalibrated");

  // Camera: capture ACK alone never rewards; a validated stored snapshot does.
  hub.reset({ hardware: "camera", apply: "immediate", installation: "first_run" });
  const gc = hub.createGarden("G");
  let cs = F.newSession(hub.get().events.length);
  hub.submitConfig({ nodeId: "C4B7E2", requestKey: "cam-1", metadata: { name: "Cam", gardenId: gc, systemId: null }, sensors: null, camera: session.CAMERA_DEFAULTS });
  cs = F.attribute(cs, ev().C4B7E2);
  hub.deliver("C4B7E2", "capture_ack");
  let cr = F.observe(cs, hub.get().events, ev());
  eq(cr.rewards, [], "capture ACK alone is not a stored snapshot");
  hub.deliver("C4B7E2", "snapshot_available");
  cr = F.observe(cr.session, hub.get().events, ev());
  eq(cr.rewards.map((x) => x.kind), ["snapshot"], "stored snapshot with metadata rewards the camera");
  eq(F.REWARD_VISIBLE_MS, 3800, "reward visibility only (~3.8 s historical)");
}

/* ---------- 8. Isolation, hardware entry, components ---------- */
{
  // Demo and installation never share objects.
  const demo = world.buildWorld("normal");
  hub.reset({ hardware: "identical", apply: "immediate", installation: "populated" });
  const install = installWorld.buildInstallWorld(hub.get());
  const ids = (w) => new Set([...w.gardens.map((g) => g.id), ...w.nodes.keys(), ...w.systems.keys(), ...w.measurements.keys()]);
  const overlap = [...ids(demo)].filter((id) => ids(install).has(id));
  eq(overlap, [], "demo and installation share no object identity");
  const hubSrc = await readFile(path.join(root, "reference/first/hub.ts"), "utf8");
  const iwSrc = await readFile(path.join(root, "reference/first/fixtures/installWorld.ts"), "utf8");
  ok(!/daily\/world/.test(hubSrc), "the fixture hub never imports the demo world");
  ok(/import type \{[^}]*\} from "\.\.\/\.\.\/daily\/world"/.test(iwSrc) && !/import \{[^}]*buildWorld/.test(iwSrc), "the installation projection imports demo TYPES only");
  ok(!JSON.stringify(Object.keys(hub.get().installation.nodes)).match(/reservoir|terrace|backyard/i), "no synthetic demo records in the installation");

  // Hardware recommendation follows evidence.
  const conn = (o) => ({ hubUsb: { state: "none" }, browserSerial: "unsupported", announced: 0, ...o });
  eq(hardware.recommendedPath(conn({ hubUsb: { state: "device_present", port: "p", chip: "c" } }), 0), "hub_usb", "hub-visible USB is recommended");
  eq(hardware.recommendedPath(conn({ browserSerial: "supported" }), 2), "running", "announced nodes before browser flashing");
  eq(hardware.recommendedPath(conn({ browserSerial: "supported" }), 0), "browser_usb", "browser USB when it is the supported path");
  eq(hardware.recommendedPath(conn({}), 0), null, "no evidence, no recommendation");
  eq(hardware.pathOptions(conn({ browserSerial: "insecure_context" }), 0).map((o) => o.id), ["hub_usb", "browser_usb", "running"], "all three paths stay visible");
  ok(!hardware.pathOptions(conn({ browserSerial: "insecure_context" }), 0)[1].available, "insecure context: browser USB honestly unavailable");
  const twins = discovery.hardwareScenario("identical").discovered.filter((n) => n.board.profileId === "bp_devkit30");
  ok(twins.length === 2 && twins[0].nodeId !== twins[1].nodeId, "identical boards differ only by Node ID");
  ok(discovery.hardwareScenario("browser_usb").flashes.every((f) => f.result.identityLink === "unverified"), "browser flash path: no unverified identity link claimed");

  // Router: P3 routes only in the first journey; P2 parsing unchanged.
  eq(router.parseHash("#/welcome").route.page, "not_found", "P2 entry does not know P3 routes");
  eq(router.parseHash("#/setup/review", { firstJourney: true }).route, { page: "setup", step: "review" }, "setup route in the first journey");
  eq(router.parseHash("#/setup/apply?op=cmd-0001", { firstJourney: true }).params.op, "cmd-0001", "operation identity is the only Apply parameter");

  // Rendered DS components.
  const growth = html(h(ds.DesignSystemRoot, { theme: "light" }, h(ds.GrowthAnchor, { stage: 2, pose: "droop", tone: "attention", catchUp: false })));
  ok(/data-stage="2"/.test(growth) && /data-tone="attention"/.test(growth) && /young herb/.test(growth), "growth anchor states the supplied stage and tone");
  const frozen = html(h(ds.DesignSystemRoot, { theme: "light" }, h(ds.GrowthAnchor, { stage: 3, tone: "done", frozen: true })));
  ok(/data-frozen="true"/.test(frozen) && /data-shown="3"/.test(frozen), "stale growth is frozen at the stage (no catch-up)");
  const wire = html(h(ds.SemanticConnection, { from: { name: "Air climate sensor", label: "VCC", aliases: ["VIN", "3V3"] }, to: { name: "ESP32 DevKit 30-pin", label: "3V3" }, role: "power", state: "done" }));
  ok(/>VCC</.test(wire) && />3V3</.test(wire) && /also printed VIN, 3V3/.test(wire) && /Power connection/.test(wire), "semantic wiring: labels, aliases, role in text");
  ok(/can&#x27;t see wires/.test(wire), "a marked step says software did not verify it");
  const steps = html(h(ds.WizardSteps, { steps: [{ id: "a", label: "Meet", state: "done", href: "#/a" }, { id: "b", label: "Wiring", state: "current" }] }));
  ok(/aria-current="step"/.test(steps) && /Step 2 of 2/.test(steps) && !/%/.test(steps), "steps: current step, no percentage");
  const capsule = html(h(ds.DesignSystemRoot, { theme: "light" }, h(ds.UtilityCapsule, { hub: "connected", attention: { state: "none", label: "none" }, panelId: "p", panelOpen: false, onBell: () => {}, theme: "light", onTheme: () => {}, mode: { label: "Demo", description: "Demo mode: example gardens, not your hub", content: h("p", null, "x") } })));
  ok(/Demo mode: example gardens/.test(capsule) && />Demo</.test(capsule) && /aria-expanded="false"/.test(capsule), "capsule shows a persistent Demo indicator with a disclosure");
  const anchor = html(h(ds.VisualAnchor, { name: "N", art: "node", assessment: { state: "not_assessed", reason: "r" }, operation: "working" }));
  ok(/data-operation="working"/.test(anchor), "operation aura is a separate task-state attribute");
  ok(ds.welcomeExplanation({ reason: "readings_without_limits", place: "Kitchen Garden" }).includes("nothing is judged"), "no-limit readings are neutral in language too");

  // No data access, device access or persistence in the P3 reference.
  const firstDir = path.join(root, "reference/first");
  const walk = async (d) => (await Promise.all((await readdir(d, { withFileTypes: true })).map((e) => (e.isDirectory() ? walk(path.join(d, e.name)) : [path.join(d, e.name)])))).flat();
  const files = (await walk(firstDir)).filter((f) => /\.(ts|tsx)$/.test(f));
  for (const f of files) {
    const code = (await readFile(f, "utf8")).replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
    const rel = path.relative(root, f);
    ok(!/\bfetch\(|WebSocket|XMLHttpRequest|localStorage|sessionStorage|indexedDB|navigator\.serial|requestPort|esptool|mqtt/i.test(code), `${rel}: no data, device or storage access`);
    for (const m of code.matchAll(/import\s+(type\s+)?[^;]*?from\s+"([^"]*src\/api\/[^"]*)"/g)) {
      ok(!!m[1] || /__fixtures__\/[\w-]+\.json$/.test(m[2]), `${rel}: src/api import is type-only or an API fixture (${m[2]})`);
    }
  }
}

console.log(`PASS test-ds-v2-first (${checks} checks)`);
