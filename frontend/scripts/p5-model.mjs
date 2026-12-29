import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { resolve } from "node:path";
import { runnerImport } from "vite";

// The Node runner loads the real world adapter without the browser stylesheet loader.
const styles = {
  name: "p5-model-styles", enforce: "pre",
  resolveId: id => id.endsWith(".css") ? "\0style.js" : null,
  load: id => id === "\0style.js" ? "export default {};" : null,
};
const load = async file => (await runnerImport(resolve("reference", file), { root: process.cwd(), plugins: [styles] })).module;
const { hub } = await load("first/hub.ts");
const { CAMERA_DEFAULTS } = await load("first/session.ts");
const { PLANNER_FIXTURES } = await load("first/fixtures/planner.ts");
const wiring = await load("first/model/wiring.ts");
const summary = [];
let aliases = 0, plain = 0, passive = 0, shared = 0;
for (const [key, { plan }] of Object.entries(PLANNER_FIXTURES)) {
  if (!plan) continue;
  const checks = wiring.requiredChecks(plan);
  summary.push([key, plan, checks.map(c => c.id)]);
  if (plan.shared_nets.some(n => n.distribution_required)) shared++;
  for (const device of plan.devices) {
    if (wiring.powerNote(device).includes("Passive") || !device.resolved_terminals.some(t => t.role === "power")) passive++;
    for (const t of device.resolved_terminals) {
      const v = wiring.terminalView(device, t);
      assert.equal(v.label, t.terminal);
      if (!v.supply && v.printedAliases.length === 0) plain++;
      if (v.supply) {
        if (v.printedAliases.length) aliases++;
        else assert.ok(!t.alt_labels.length);
      }
    }
  }
}
console.log("002 plan, fingerprint and check ID digest", summary.length, createHash("sha256").update(JSON.stringify(summary)).digest("hex"), { aliases, plain, passive, shared });
assert.ok(aliases && plain && passive && shared);
assert.equal(createHash("sha256").update(JSON.stringify(summary)).digest("hex"), "8e655a0913f30d4faf7e1aacd41e12462ff2bc74605af71ba99ccdbf7fb5fae0");
const reset = apply => hub.reset({ hardware: "camera", installation: "first_run", apply });
const camera = gardenId => ({ nodeId: "C4B7E2", metadata: { name: "P5", gardenId, systemId: null },
  sensors: null, camera: CAMERA_DEFAULTS, requestKey: "p5a" });
const facts = () => {
  const s = hub.get();
  return [s.installation, s.submissions, s.operations];
};
reset("response_lost");
const sent = camera(hub.createGarden("G"));
assert.equal(hub.submitConfig(sent).status, "network_error");
const accepted = facts();
hub.setConnectivity("unavailable");
hub.setConnectivity("connected");
assert.deepEqual(facts(), accepted);
assert.equal(Object.keys(hub.get().operations).length, 1);
console.log("001 lost after acceptance", Object.keys(hub.get().operations));
reset("immediate");
hub.setContext("demo");
const demoBefore = facts();
assert.equal(hub.createGarden("Blocked"), null);
assert.equal(hub.createSystem("g", "Blocked"), null);
assert.equal(hub.submitConfig(camera("g")).status, 403);
assert.deepEqual(facts(), demoBefore);
hub.setContext("install");
const garden = hub.createGarden("A");
assert.ok(garden && hub.createSystem(garden, "North"));
const before = facts();
hub.setConnectivity("unavailable");
const result = [hub.createGarden("B"), hub.createSystem(garden, "South"), hub.submitConfig(camera(garden)).status];
console.log("001 dispatch", result, hub.get().submissions, Object.keys(hub.get().operations));
assert.deepEqual(result, [null, null, "not_sent"]);
assert.deepEqual(facts(), before);
hub.setConnectivity("connected");
assert.deepEqual(facts(), before);
assert.equal(hub.submitConfig(camera(garden)).status, 201);
assert.equal(Object.keys(hub.get().operations).length, 1);
console.log("001 explicit retry", Object.keys(hub.get().operations));
const { JournalBook } = await load("manage/journalHub.ts");
const sample = new JournalBook("history", undefined, true);
for (const op of ["create", "patch", "remove"]) assert.throws(() => sample[op](), /read only/);
console.log("010 read-only adapter");
reset("failed_before_command");
const part = camera(hub.createGarden("Keep"));
assert.equal(hub.submitConfig(part).status, 422);
const placement = facts();
assert.equal(hub.get().installation.nodes.C4B7E2.gardenId, part.metadata.gardenId);
hub.setConnectivity("unavailable");
assert.equal(hub.submitConfig(part).status, "not_sent");
assert.deepEqual(facts(), placement);
console.log("001 retained placement", part.metadata.gardenId);
const wire = (await load("manage/fixtures/journal-authoring.json")).default;
const targets = new Map([["system:strawberry-tower", { context: wire.before.context }]]);
for (const scenario of ["history", "first", "connected", "partial", "focus", "slow"]) {
  const book = new JournalBook(scenario);
  const read = zone => book.month("2026-12", zone);
  const start = read("Europe/Berlin");
  const entry = book.create(wire.create, "Europe/Berlin", targets);
  assert.equal(entry.revision, 1);
  const after = book.patch(entry.item_id, { expected_revision: 1, title: "P5 text" }, "UTC", targets);
  assert.equal(after.revision, 2);
  assert.equal(book.create(wire.create, "UTC", targets), after);
  assert.equal(Date.parse(after.time.effective_at), Date.parse("2026-12-16T08:10:00Z"));
  const rows = read("UTC").items.filter(i => i.item_id === entry.item_id);
  assert.equal(rows.length, 1);
  assert.match(rows[0].time.effective_at, /T08:10/);
  assert.deepEqual(start.sources, read("UTC").sources);
  book.remove(after);
  assert.throws(() => book.create(wire.create, "UTC", targets), /deleted/);
  assert.ok(!read("Europe/Berlin").items.some(i => i.item_id === entry.item_id));
  console.log("003", scenario, entry.item_id, rows[0].time.effective_at, after.revision, start.sources);
}
const { buildInstallWorld } = await load("first/fixtures/installWorld.ts");
const welcome = () => buildInstallWorld(hub.get()).gardens[0].welcome;
reset("immediate");
const g = hub.createGarden("P5");
assert.match(welcome().explanation, /No nodes/);
hub.submitConfig(camera(g));
assert.match(welcome().explanation, /cameras only/);
hub.reset({ hardware: "identical", apply: "immediate", installation: "populated" });
assert.match(welcome().explanation, /No limits/);
hub.deliver(Object.keys(hub.get().installation.nodes)[0], "sensor_error");
assert.match(welcome().explanation, /reported an error/);
hub.setConnectivity("unavailable");
assert.match(welcome().explanation, /can't be confirmed/);
console.log("023 empty, camera, no limits, sensor failure, disconnected");

