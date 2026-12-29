/**
 * Design System v2 — P3 final narrow corrections: regression contract for
 * the two findings left after P3-R2 (baseline `0b6f4f4`). Runs without a
 * browser (CI), on the real modules of the reference:
 *
 *  N1 Review wording after a rejected first setup: a finished attempt is not
 *     an applied configuration (authoritative applied-state evidence).
 *  N2 Expected measurement coverage from the applied configuration,
 *     reconciled with the channel inventory; camera-only needs explicit
 *     capability and configuration evidence.
 */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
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

const ds = await importModule("../src/design-system/index.ts");
const planner = await importModule("../reference/first/fixtures/planner.ts");
const R = await importModule("../reference/first/model/resolve.ts");
const wiring = await importModule("../reference/first/model/wiring.ts");
const applyM = await importModule("../reference/first/model/apply.ts");
const { hub } = await importModule("../reference/first/hub.ts");
const installWorld = await importModule("../reference/first/fixtures/installWorld.ts");
const guard = await importModule("../reference/first/model/guard.ts");
const session = await importModule("../reference/first/session.ts");
const sub = await importModule("../reference/first/model/submission.ts");
const firstData = await importModule("../reference/first/model/firstData.ts");
const review = await importModule("../reference/first/screens/Review.tsx");

const F = planner.PLANNER_FIXTURES;
const BME = "air_bme280_compatible";
const BOSCH = { i2c: ["bme280"], onewire: {} };
let seq = 0;
const nextKey = () => `fin-${(seq += 1)}`;
const tickAll = (s, list) => list.reduce((x, c) => R.setCheck(x, c.id, true), s);

/* ---------- N1 · A finished attempt is not an applied configuration ---------- */
function atReview(scenario) {
  hub.reset({ hardware: "identical", apply: scenario, installation: "first_run" });
  const g = hub.createGarden("Kitchen Garden");
  let r = R.proposeRecipe(R.toggleMeasurement(R.emptyResolution(), "air_temperature"), "air_temperature", BME);
  r = R.confirmInstance(tickAll(r, R.requiredChecks(r, `${BME}#1`, { method: "auto_detected" }, BOSCH)), `${BME}#1`, { method: "auto_detected" }, BOSCH);
  const d = { ...session.newDraft(), nodeId: "90A1C4", name: "Basil Node", gardenId: g, boardChecked: true, intent: "sensors", resolution: r };
  const plan = guard.requestPlan(d, hub.get());
  const review = {
    ...wiring.emptyReview(plan.plan.plan_fingerprint, "90A1C4"),
    prepared: true, oriented: true,
    done: wiring.wiringTasks(plan.plan).map((t) => t.id),
    checks: wiring.requiredChecks(plan.plan).map((c) => c.id),
    checksConfirmed: true, powerMarker: 1, returned: { seq: 2, nodeId: "90A1C4" },
  };
  return { ...d, plan, review };
}
const send = (d) => {
  const requestKey = nextKey();
  const result = hub.submitConfig({ ...sub.draftContent(d, hub.get()), requestKey });
  return { ...d, submission: sub.associate(d.submission, requestKey, result) };
};
const runToEnd = (id) => { for (let i = 0; i < 8; i += 1) hub.advance(id); };
const attemptOf = (d) => hub.get().operations[d.submission.commandId].attempt;
const gateOf = (d) => {
  const a = attemptOf(d);
  const view = applyM.applyView({ attempt: a, read: hub.readOperation(a.commandId) });
  return sub.submissionGate(d.submission, a.configKey, view, sub.configIdentity(sub.draftContent(d, hub.get())));
};
const markup = (d) => renderToStaticMarkup(h(ds.DesignSystemRoot, { theme: "light" }, h(review.ReviewScreen, { state: hub.get(), draft: d, setDraft: () => {} })));
const edit60 = (d) => ({ ...d, intervals: { [`${BME}#1`]: 60 } });
{
  // The reproduction: rejected first setup, no applied revision, then an interval edit.
  let d = send(atReview("rejected"));
  runToEnd(d.submission.commandId);
  eq(hub.get().installation.nodes["90A1C4"].appliedVersion, null, "rejected first setup: no applied revision");
  eq(applyM.applyView({ attempt: attemptOf(d), read: hub.readOperation(d.submission.commandId) }).kind, "rejected", "the attempt finished (rejected)");
  eq(sub.appliedState(attemptOf(d), hub.readOperation(d.submission.commandId)), { kind: "none" }, "applied-state evidence: nothing applied");
  const e = edit60(d);
  eq(gateOf(e), { kind: "again", edited: true }, "the edit can still be sent explicitly (eligibility unchanged)");
  const m = markup(e);
  ok(/Nothing is applied on your node yet/.test(m), "Review says nothing is applied");
  ok(!/has the earlier configuration|runs the earlier configuration/.test(m), "…and never claims an earlier applied configuration");
  ok(/Apply these changes/.test(m), "…the explicit new submission stays offered");
  eq(gateOf(d), { kind: "again", edited: false }, "unchanged after the rejection: the explicit retry stays as before");
  ok(sub.configIdentity(sub.draftContent(e, hub.get())) !== attemptOf(d).configKey, "configuration identity still tells the edit apart");

  // Valid counterpart: an applied first setup is named as applied.
  d = send(atReview("immediate"));
  eq(sub.appliedState(attemptOf(d), hub.readOperation(d.submission.commandId)), { kind: "this", version: 1 }, "successful setup: revision 1 is applied");
  ok(/Your node runs the earlier configuration \(revision 1\)/.test(markup(edit60(d))), "…and Review says so after an edit");
  eq(gateOf(d).kind, "done", "unchanged after success: outcome only (duplicate protection unchanged)");

  // Still running: protected, whatever the wording.
  d = send(atReview("delayed"));
  eq(gateOf(edit60(d)), { kind: "in_progress", edited: true }, "a running attempt still blocks a second Apply");

  // Another revision is current: named as such, from the read.
  const read = (v) => ({ reach: "ok", command: null, config: { generation_id: 1, desired_version: 2, applied_version: v, sync_status: "in_sync", confirmation_source: "cmd_ack" }, node: { provisioning_state: "provisioned", registration_generation: 1 } });
  eq(sub.appliedState({ configVersion: 1, generation: 1 }, read(2)), { kind: "other", version: 2 }, "a different applied revision is not this attempt's");
  eq(sub.appliedState({ configVersion: 1, generation: 1 }, { reach: "unreachable" }), null, "an unreachable hub says nothing about what is applied");
  ok(/can't say/.test(sub.appliedCopy(null)), "…and the wording says so");
}

/* ---------- N2 · Expected coverage from the applied configuration ---------- */
{
  const setUp = (nodeId, fixture, garden = "Kitchen Garden") => {
    hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
    const g = hub.createGarden(garden);
    hub.submitConfig({ nodeId, requestKey: nextKey(), metadata: { name: `Node ${nodeId}`, gardenId: g, systemId: null }, sensors: { request: F[fixture].request, expectedFingerprint: F[fixture].plan.plan_fingerprint, intervals: {} }, camera: null });
    ok(hub.get().installation.nodes[nodeId].provisioning === "provisioned", `${fixture} set up on ${nodeId}`);
    return g;
  };
  const withNode = (nodeId, change) => {
    const s = hub.get();
    return { ...s, installation: { ...s.installation, nodes: { ...s.installation.nodes, [nodeId]: change(s.installation.nodes[nodeId]) } } };
  };

  // Two expected soil channels.
  setUp("90A1F7", "pair_soil_soil");
  const node = hub.get().installation.nodes["90A1F7"];
  eq(node.applied.expected.length, 2, "the applied configuration names two expected soil measurements");
  eq(node.applied.expected.map((e) => `${e.instanceKey}|${e.id}`), node.channels.map((c) => `${c.instanceKey}|${c.id}`), "…and the inventory holds exactly them after setup");
  let w = installWorld.buildInstallWorld(hub.get());
  eq(w.gardens[0].assessment.reason, "Waiting for first readings", "valid: both present, never reported → waiting");
  eq(w.nodes.get("90a1f7").assessment.reason, "Waiting for first reading", "…the node waits");

  // The reproduction: only one of the two present.
  w = installWorld.buildInstallWorld(withNode("90A1F7", (n) => ({ ...n, channels: n.channels.slice(0, 1) })));
  ok(w.gardens[0].assessment.reason !== "Waiting for first readings" && !/Waiting for the first readings/.test(w.gardens[0].welcome.explanation), "one expected channel missing: the Garden is not waiting");
  ok(/Expected readings missing for Node 90A1F7/.test(w.gardens[0].assessment.reason) && /no channel for 1 of them/.test(w.gardens[0].welcome.explanation), "…it names the missing expected reading");
  ok(w.nodes.get("90a1f7").assessment.reason !== "Waiting for first reading", "…the node is not waiting either");
  ok(!w.coverage.some((c) => /waiting for its first/.test(c)), "…no waiting coverage line");

  // Sensor-only configuration with zero available channels.
  w = installWorld.buildInstallWorld(withNode("90A1F7", (n) => ({ ...n, channels: [] })));
  ok(!/Camera only/.test(w.gardens[0].assessment.reason) && !/Camera only/.test(w.nodes.get("90a1f7").assessment.reason), "an empty inventory with expected sensors is not camera-only");
  ok(w.gardens[0].assessment.reason !== "Waiting for first readings", "…and not waiting");
  ok(/Expected readings missing/.test(w.gardens[0].assessment.reason), "…expected readings are missing");
  eq(w.nodes.get("90a1f7").camera, false, "the node record is not a camera node");

  // System scope follows the same rule.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "first_run" });
  const g = hub.createGarden("Kitchen Garden");
  const sys = hub.createSystem(g, "Bed");
  hub.submitConfig({ nodeId: "90A1F7", requestKey: nextKey(), metadata: { name: "Node 90A1F7", gardenId: g, systemId: sys }, sensors: { request: F.pair_soil_soil.request, expectedFingerprint: F.pair_soil_soil.plan.plan_fingerprint, intervals: {} }, camera: null });
  eq([...installWorld.buildInstallWorld(hub.get()).systems.values()][0].assessment.reason, "Waiting for first readings", "System: waiting when complete");
  ok([...installWorld.buildInstallWorld(withNode("90A1F7", (n) => ({ ...n, channels: n.channels.slice(1) }))).systems.values()][0].assessment.reason !== "Waiting for first readings", "System: not waiting with a channel missing");

  // Valid camera-only: camera-capable board, applied camera block, no expected measurements.
  hub.reset({ hardware: "camera", apply: "immediate", installation: "first_run" });
  const gc = hub.createGarden("Greenhouse");
  hub.submitConfig({ nodeId: "C4B7E2", requestKey: nextKey(), metadata: { name: "Cam", gardenId: gc, systemId: null }, sensors: null, camera: session.CAMERA_DEFAULTS });
  w = installWorld.buildInstallWorld(hub.get());
  eq(hub.get().installation.nodes.C4B7E2.applied.expected, [], "camera setup: no expected measurements");
  ok(/Camera only/.test(w.gardens[0].assessment.reason) && /Camera only/.test(w.nodes.get("c4b7e2").assessment.reason) && w.nodes.get("c4b7e2").camera === true, "camera-only from capability and configuration evidence");
  ok(installWorld.cameraOnly(hub.get().installation.nodes.C4B7E2), "…cameraOnly holds");
  ok(!installWorld.cameraOnly({ ...hub.get().installation.nodes.C4B7E2, boardProfileId: "bp_devkit30" }), "no camera capability: not camera-only");
  ok(!installWorld.cameraOnly({ ...hub.get().installation.nodes.C4B7E2, applied: { ...hub.get().installation.nodes.C4B7E2.applied, camera: null } }), "no applied camera block: not camera-only");
  ok(!installWorld.cameraOnly({ ...hub.get().installation.nodes.C4B7E2, applied: { sensors: 0, camera: session.CAMERA_DEFAULTS } }), "an applied configuration that doesn't state its measurements: not camera-only");

  // Preserved: populated Garden, failures, first-data reward.
  hub.reset({ hardware: "identical", apply: "immediate", installation: "populated" });
  w = installWorld.buildInstallWorld(hub.get());
  eq(w.gardens[0].assessment.reason, "No limits configured yet", "populated Garden unchanged");
  setUp("90A1C4", `single:${BME}:auto_detected`);
  hub.deliver("90A1C4", "sensor_error");
  eq(installWorld.buildInstallWorld(hub.get()).gardens[0].assessment.state, "attention", "a sensor error still needs attention");
  setUp("90A1C4", `single:${BME}:auto_detected`);
  const ev = () => firstData.evidenceOf(hub.get().installation.nodes["90A1C4"], true);
  const s0 = firstData.attribute(firstData.newSession(hub.get().events.length), ev());
  hub.deliver("90A1C4", "sensor_reading");
  eq(firstData.observe(s0, hub.get().events, { "90A1C4": ev() }).rewards.map((x) => x.kind), ["reading"], "the first-data reward is unchanged");
}

console.log(`PASS test-ds-v2-first-final (${checks} checks)`);
