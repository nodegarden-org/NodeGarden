import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const model = async name => (await runnerImport(
  fileURLToPath(new URL("../src/features/journal/" + name + ".ts", import.meta.url)), { root },
)).module;
const { createRequest, editEntry, intentFor, invalidDraft, newEntry, patchRequest, scopeKey } = await model("journalAuthor");
const { destinations } = await model("journalDestinations");
const { recoverDraft, saveDraft } = await model("journalRecovery");

const today = "2024-03-01";
const clock = { zone: "Europe/Berlin", instant: "2024-02-29T23:12:46Z" };
const node = { entity_type: "node", entity_id: "Node:1", registration_id: "retired",
  availability: "deleted", snapshot_name: "Basil" };
const item = { item_id: "je_a", item_type: "entry", title: "Changed nutrients", subtype: "note", revision: 4,
  body: "z".repeat(360), body_preview: "z".repeat(240), context: { node },
  time: { effective_date: today, effective_at: "2024-03-01T00:12+01:00", timezone: clock.zone } };

for (const zone of ["Pacific/Auckland", "America/New_York"]) {
  process.env.TZ = zone;
  const current = newEntry(today, today, undefined, clock);
  assert.equal(current.time, "00:12");
  assert.equal(current.subtype, "note");
  assert.equal(newEntry(today, today).time, "");
  for (const unavailable of [{ ...clock, zone: "UTC" }, { ...clock, zone: "Invalid/Zone" },
    { ...clock, instant: "2024-03-01T00:12" }, { ...clock, instant: "2024-03-01T23:12Z" }]) {
    assert.equal(newEntry(today, today, undefined, unavailable).time, "");
  }
  for (const offset of ["+02:00", "+01:00"]) {
    const day = "2026-10-25";
    const sample = newEntry(day, day, undefined, { zone: clock.zone, instant: day + "T02:12:30" + offset });
    assert.equal(sample.time, "02:12");
    assert.equal(createRequest(sample, "k", clock.zone).effective.offset, offset);
    assert.equal(createRequest({ ...sample, time: "" }, "k", clock.zone).effective.offset, undefined);
  }
  const past = newEntry("2024-02-29", today, undefined, clock);
  assert.equal(past.time, "");
  assert.equal(past.subtype, "note");
  const future = newEntry("2024-03-02", today, undefined, clock);
  assert.equal(future.subtype, "expectation");
  assert.equal(future.time, "");
  assert.equal(invalidDraft(future, today), "");
  assert.match(invalidDraft({ ...future, subtype: "note" }, today), /expectation/);

  const draft = editEntry(item);
  assert.equal(draft.time, "00:12");
  const dateOnly = { ...item, time: { ...item.time, effective_at: null } };
  assert.equal(editEntry(dateOnly).time, "");
  assert.equal(invalidDraft({ ...editEntry(dateOnly), title: "Changed" }, "2024-02-29", dateOnly), "");
  assert.match(invalidDraft({ ...editEntry(dateOnly), subtype: "care" }, "2024-02-29", dateOnly), /expectation/);
  assert.equal(draft.body.length, 360);
  assert.equal(patchRequest(item, draft, "UTC"), null);
  const patch = change => patchRequest(item, { ...draft, ...change }, "UTC");
  assert.deepEqual(patch({ body: "Changed" }), { expected_revision: 4, body: "Changed" });
  assert.deepEqual(patch({ title: " Changed " }), { expected_revision: 4, title: "Changed" });
  assert.deepEqual(patch({ time: "" }), { expected_revision: 4, effective: { date: today, time: null, timezone: "UTC" } });
  assert.deepEqual(patch({ time: "12:34" }).effective, { date: today, time: "12:34", timezone: "UTC" });
  assert.equal(patch({ body: "" }).body, null);
  assert.equal(patch({ scope: { type: "system", id: "a:b" } }).scope.id, "a:b");
  assert.equal(invalidDraft({ ...draft, body: "Changed" }, "2024-02-29", item), "");
  assert.match(invalidDraft({ ...draft, date: "2024-03-02" }, today, item), /expectation/);
  console.log("Journal opening clock, calendar precision, revision and semantic edits passed in " + zone);
}

const gardens = ["one", "two"].map(garden_id => ({ name: "Terrace", garden_id, systems: [] }));
const choices = destinations(gardens, [
  { node_id: node.entity_id, registration_id: "replacement", name: node.snapshot_name, provisioning_state: "provisioned" },
  { node_id: "unverified", provisioning_state: "provisioned" },
], item);
assert.notEqual(choices.get("garden:one").label, choices.get("garden:two").label);
assert.equal(choices.size, 5);
const draft = editEntry(item);
const replacement = { ...draft.scope, expected_registration_id: "replacement" };
assert.notEqual(scopeKey(draft.scope), scopeKey(replacement));
assert.match(choices.get(scopeKey(draft.scope)).label, /deleted/);
assert.equal(choices.get(scopeKey(replacement)).scope.expected_registration_id, "replacement");
assert.deepEqual(patchRequest(item, { ...draft, scope: replacement }).scope, replacement);
console.log("Duplicate garden labels and retired registration isolation passed");

// Private HTTP still supplies getRandomValues. The client has no randomUUID.
Object.defineProperty(globalThis, "crypto", {
  configurable: true, value: { getRandomValues: webcrypto.getRandomValues.bind(webcrypto) },
});
const intent = intentFor(draft, "UTC");
const sent = { draft, intent };
assert.match(intent.key, /^req_[0-9a-f]{32}$/);
assert.equal(intentFor({ ...draft }, "UTC", sent).key, intent.key);
for (const change of [{ title: "New" }, { scope: replacement }, { time: "" }, { body: "New" }]) {
  assert.notEqual(intentFor({ ...draft, ...change }, "UTC", sent).key, intent.key);
}
assert.notEqual(intentFor(draft, "Europe/Berlin", sent).key, intent.key);

const storage = new Map();
globalThis.sessionStorage = {
  setItem: (key, value) => storage.set(key, value),
  removeItem: key => storage.delete(key),
  getItem: key => storage.get(key) ?? null,
};
const origin = "/nodes/a.key";
assert.equal(saveDraft({ origin, today, zone: "UTC", draft, attempt: intent }), true);
assert.equal(recoverDraft("/journal.key"), undefined);
assert.equal(recoverDraft().attempt.key, intent.key);
const resumed = recoverDraft(origin);
assert.deepEqual(createRequest(resumed.draft, resumed.attempt.key, resumed.attempt.zone),
  createRequest(draft, intent.key, "UTC"));
assert.equal(saveDraft(), true);
assert.equal(storage.size, 0);
globalThis.sessionStorage.setItem = () => { throw new Error("No storage"); };
assert.equal(saveDraft({ origin, draft }), false);
console.log("Private HTTP request identity, changed intent, same-entry recovery and cleanup passed");
