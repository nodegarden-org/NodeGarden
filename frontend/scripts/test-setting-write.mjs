// Exercise production field logic and API serialization using a local fetch double.
// This file also runs under test:settings-surface.
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { QueryClient } from "@tanstack/react-query";
import { runnerImport } from "vite";

const load = async name => (await runnerImport(fileURLToPath(
  new URL("../src/features/settings/" + name + ".ts", import.meta.url),
))).module;
const { writeSetting } = await load("settingWrite");
const { fieldState, runFieldOperation } = await load("useSettingFields");
const { numberSetting } = await load("settingsInventory");
const { initialFieldState, fieldReducer } = await load("settingsFieldModel");
const { credentialFor, formatMediaBytes, isMediaSummaryEmpty, livenessSentence, validSummary } = await load("settingsModel");

const snap = "snapshot_retention_days";
const video = "timelapse_retention_days";
const fps = "timelapse_fps";
const size = "timelapse_resolution";
const row = (setting_key, value) => ({ setting_key, value, updated_at: "now", description: "" });
const old = row(snap, 90), current = row(snap, 30);
const prior = { definition: numberSetting(snap), storedValue: 90 };
const { state } = fieldReducer(initialFieldState, { type: "select", value: "30" }, prior);
const dialog = fieldReducer(state, { type: "submit" }, prior);
assert.equal(dialog.effect, null);
assert.deepEqual(dialog.state.confirm, { from: 90, nextValue: 30 });
for (const event of ["cancel", "dismiss-confirm", "confirm"]) {
  const result = fieldReducer(dialog.state, { type: event }, { ...prior, storedValue: 180 });
  assert.equal(result.effect, null);
  assert.equal(result.state.confirm, null);
  assert.equal(result.state.draft, null);
}

for (const [m, g] of [[0,120], [11,120], [1.5,120], [2,29], [2,601], [2,"60"], [null,120]]) {
  assert.equal(livenessSentence(m, g), null);
}
assert.match(livenessSentence(1, 60), /1 interval plus 1 minute/);
assert.match(livenessSentence(2, 120), /stale after 2 intervals plus 2 minutes.*offline at 3× that window/);
const hub = { role: "hub_internal", status: "active", username: "hub", created_at: "2026-12-01T00:00:00Z" };
assert.equal(credentialFor(undefined, hub.role), undefined);
assert.equal(credentialFor([], hub.role), null);
assert.deepEqual(credentialFor([{ ...hub, extra: "ignored" }], hub.role), hub);
for (const invalid of [[hub, hub], [{ ...hub, status: "revoked" }], [{ ...hub, username: "" }], [null]]) {
  assert.equal(credentialFor(invalid, hub.role), undefined);
}

const empty = {
  snapshot_count: 0, snapshot_storage_bytes: 0,
  timelapse_count: 0, timelapse_storage_bytes: 0, total_media_bytes: 0,
};
assert.equal(validSummary(empty) && isMediaSummaryEmpty(empty), true);
const images = { ...empty, snapshot_count: 208, snapshot_storage_bytes: 1_503_238_553, total_media_bytes: 1_503_238_553 };
assert.equal(validSummary(images) && !isMediaSummaryEmpty(images), true);
assert.equal(formatMediaBytes(images.total_media_bytes), "1.50 GB");
assert.equal(formatMediaBytes(86_010_265), "86 MB");
assert.equal(formatMediaBytes(0), "0 B");
for (const bad of [undefined, { ...images, snapshot_count: 0 }, { ...images, total_media_bytes: 0 },
  { ...empty, snapshot_count: -1 }, { ...empty, timelapse_count: 1.5 }]) assert.equal(validSummary(bad), false);

const originalFetch = globalThis.fetch;
const originalWindow = globalThis.window;
const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
try {
  globalThis.window = { location: { origin: "http://test.invalid" } };
  // Record unexpected requests outside the double. Production code catches
  // transport errors, so an assertion inside fetch alone could be swallowed.
  async function probe(seen, value, confirmation, steps, kind, canCommit) {
    const requests = [];
    let readbacks = 0;
    globalThis.fetch = async (url, options) => {
      const step = steps[requests.length];
      requests.push([url.pathname, options.method, options.cache, options.body]);
      if (!step || step[1] === "lost") throw new TypeError("connection lost");
      return Response.json(step[1], { status: step[2] ?? 200 });
    };
    const result = await writeSetting(seen, value, confirmation, () => readbacks++, canCommit);
    assert.equal(result.kind, kind);
    assert.deepEqual(requests, steps.map(([method]) => [
      "/api/settings/" + seen.setting_key, method, method === "GET" ? "no-store" : undefined,
      method === "PATCH" ? JSON.stringify({
        value, expected_value: [snap, video].includes(seen.setting_key) ? seen.value : undefined,
      }) : undefined,
    ]));
    assert.equal(readbacks, Number(steps.some(([method]) => method === "PATCH") && kind !== "rejected"));
    return result;
  }
  for (const key of [snap, video]) {
    const start = row(key, 90), other = row(key, 365), desired = row(key, 180);
    const conflict = [["GET", start], ["PATCH", {}, 409]];
    const changed = await probe(start, 180, null, [...conflict, ["GET", other]], "changed");
    assert.deepEqual(changed.current, other);
    await probe(start, 180, null, [...conflict, ["GET", "lost"]], "conflict");
    // The old decision cannot cover the new pair in either direction.
    for (const decision of [null, { from: 90, to: 180 }, { from: 365, to: 30 }]) {
      await probe(other, 180, decision, [["GET", other]], "confirm");
    }
    const context = { definition: numberSetting(key), storedValue: 365 };
    const draft = fieldReducer(initialFieldState, { type: "select", value: "180" }, context);
    const pending = fieldReducer(draft.state, { type: "submit" }, context);
    assert.deepEqual(pending.state.confirm, { from: 365, nextValue: 180 });
    assert.equal(pending.effect, null);
    const cancelled = fieldReducer(pending.state, { type: "cancel" }, context);
    assert.equal(cancelled.effect, null);
    assert.equal(cancelled.state.confirm, null);
    await probe(other, 180, { from: 365, to: 180 },
      [["GET", other], ["PATCH", desired], ["GET", desired]], "confirmed");
    await probe(start, 180, null, [["GET", start], ["PATCH", desired], ["GET", desired]], "confirmed");
  }
  const readOld = ["GET", old], ack = ["PATCH", { ...current, warning: "next cleanup" }];
  const ok = { from: 90, to: 30 };
  await probe(old, 90, null, [], "unchanged");
  for (const pair of [null, { from: 60, to: 30 }, { from: 90, to: 45 }]) {
    await probe(old, 30, pair, [readOld], "confirm");
  }
  await probe(old, 30, ok, [["GET", row(snap, 180)]], "changed");
  await probe(old, 120, null, [["GET", row(snap, 180)]], "changed");
  await probe(row(video, 90), 30, ok, [["GET", row(video, 180)]], "changed");
  await probe(old, 30, ok, [["GET", "lost"]], "unavailable");
  await probe(old, 30, ok, [readOld], "unavailable", () => false);
  for (const [payload, kind] of [[current, "confirmed"], ["lost", "unknown"], [old, "changed"]]) {
    const result = await probe(old, 30, ok, [readOld, ack, ["GET", payload]], kind);
    assert.equal(result.warning, "next cleanup");
  }
  await probe(current, 90, null, [["GET", current], ["PATCH", old], readOld], "confirmed");
  const seven = row(fps, 7), ten = row(fps, 10), write = ["PATCH", ten], read = ["GET", ten];
  await probe(seven, 10, null, [write, read], "confirmed");
  await probe(row("retention_days_raw", 5), 10, null, [], "invalid");
  await probe(seven, "10", null, [], "invalid");
  await probe(seven, 10, null, [["PATCH", "lost"], read], "observed");
  await probe(seven, 10, null, [["PATCH", {}, 422]], "rejected");
  await probe(seven, 10, null, [["PATCH", {}, 503], ["GET", "lost"]], "unknown");
  await probe(seven, 10, null, [write, ["GET", row(fps, 20)]], "changed");
  await probe(seven, 10, null, [write, ["GET", row(snap, 10)]], "unknown");
  await probe(seven, 10, null, [["PATCH", row(snap, 10)], read], "observed");
  await probe(row(size, "old"), "unknown", null, [], "invalid");
  await probe(row("global_notifications_enabled", false), true, null, [], "invalid");

  // Two writes across route lifetimes share one synchronous lock per key.
  const listKey = ["settings", "list"];
  const legacy = row(size, "old"), hd = row(size, "1280x720");
  const before = { items: [seven, legacy, old], generation: 0 };
  client.setQueryData(listKey, before);
  const view = key => fieldState(key, client.getQueryData(listKey), client.getQueryData(["settings", "field-writes"]));
  const online = () => true;
  const calls = [];
  let finish;
  const pending = new Promise(resolve => { finish = resolve; });
  globalThis.fetch = async (url, { method }) => {
    const key = url.pathname.split("/").at(-1);
    calls.push([method, key]);
    if (key === fps && method === "GET") await pending;
    return Response.json(key === fps ? ten : hd);
  };
  await runFieldOperation(client, seven, () => false, { value: 10 });
  const first = runFieldOperation(client, seven, online, { value: 10 });
  await runFieldOperation(client, seven, online, { value: 12 });
  await runFieldOperation(client, legacy, online, { value: hd.value });
  assert.equal(view(fps).kind, "reading");
  assert.deepEqual(view(fps).current, seven);
  assert.deepEqual(view(size).current, hd);
  finish();
  await first;
  assert.equal(view(fps).kind, "confirmed");
  assert.deepEqual(view(size).current, hd);
  assert.deepEqual(calls.filter(([method]) => method === "PATCH"), [["PATCH", fps], ["PATCH", size]]);

  // A conflict is a known refusal even if the follow-up read fails.
  // Another Save stays blocked until a fresh value is available.
  calls.length = 0;
  const period = row(video, 90);
  client.setQueryData(listKey, { items: [...before.items, period], generation: 0 });
  globalThis.fetch = async (_, { method }) => {
    calls.push(method);
    if (method === "PATCH") return Response.json({}, { status: 409 });
    if (calls.length === 1) return Response.json(period);
    if (calls.length < 5) return Response.error();
    return Response.json(row(video, 365));
  };
  await runFieldOperation(client, period, online, { value: 180 });
  assert.equal(view(video).kind, "conflict");
  await runFieldOperation(client, period, online, { value: 180 });
  await runFieldOperation(client, period, online);
  assert.equal(view(video).kind, "conflict");
  await runFieldOperation(client, period, online);
  assert.equal(view(video).kind, "changed");
  assert.equal(view(video).current.value, 365);
  assert.equal(view(video).target, 180);
  assert.deepEqual(calls, ["GET", "PATCH", "GET", "GET", "GET"]);

  // Failed read-back locks the field until a GET succeeds. Never replay
  // the uncertain write, even if the component was recreated.
  calls.length = 0;
  globalThis.fetch = async (_, { method }) => {
    calls.push(method);
    if (calls.length === 3) return Response.error();
    return Response.json(calls.length === 1 ? old : ack[1]);
  };
  await runFieldOperation(client, old, online, { value: 30, confirmation: ok });
  assert.equal(view(snap).kind, "unknown");
  await runFieldOperation(client, old, online, { value: 30, confirmation: ok });
  await runFieldOperation(client, old, online);
  assert.deepEqual(calls, ["GET", "PATCH", "GET", "GET"]);
  assert.equal(view(snap).kind, "observed");
  assert.equal(view(snap).warning, "next cleanup");
  client.setQueryData(listKey, { ...before, generation: 1 });
  assert.deepEqual(view(fps).current, ten);
  assert.deepEqual(view(size).current, hd);
  assert.equal(view(snap).current.value, 30);
  // A new list can withdraw an already accepted dialog while the
  // preflight is still outstanding. No PATCH follows the old response.
  calls.length = 0;
  globalThis.fetch = async (_, { method }) => {
    calls.push(method);
    return Response.json(current);
  };
  const reducing = runFieldOperation(client, current, online, { value: 7, confirmation: { from: 30, to: 7 } });
  client.setQueryData(listKey, { ...before, generation: 100 });
  await reducing;
  assert.deepEqual(calls, ["GET"]);
  assert.equal(view(fps).kind, "changed");
  assert.deepEqual(view(fps).current, seven);
  assert.equal(view(snap).current.value, 90);
} finally {
  client.clear();
  globalThis.fetch = originalFetch;
  if (originalWindow === undefined) delete globalThis.window;
  else globalThis.window = originalWindow;
}
console.log("Settings writes, recovery, read ordering, liveness, broker and media checks passed.");
