import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { QueryClient } from "@tanstack/react-query";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const { NotificationOperations, credentialError, visibleResults } = (await runnerImport(
  root + "src/features/settings/notificationsOperations.ts", { root },
)).module;

const before = new Map(["window", "sessionStorage", "fetch"].map(k => [k, Object.getOwnPropertyDescriptor(globalThis, k)]));
const memory = new Map();
const requests = [];
const query = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
const key = ["settings", "notifications"];
const id = "nc_one";
const channel = { channel_id: id, channel_type: "telegram", enabled: false,
  label: "Same name", configured: true, last_sent_at: null, config_version: 1,
  last_test_id: null, last_sent_current: false };
const test = { kind: "test", id, configVersion: channel.config_version };
const attempt = { channel_id: id, config_version: 1, test_id: "a".repeat(32), success: true, message: "Sent" };
const tested = { ...channel, last_test_id: attempt.test_id, last_sent_current: true, last_sent_at: "2026-12-25T10:00:00Z" };
const second = { ...channel, channel_id: "nc_two" };
let list = { items: [channel, second], global_notifications_enabled: false };
const create = { kind: "create", label: channel.label, enabled: false };
const pair = { bot_token: crypto.randomUUID(), chat_id: crypto.randomUUID() };
const reply = (body, status = 200) => Response.json(body, { status });

try {
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
    getItem: k => memory.get(k), setItem: (k, v) => memory.set(k, v), removeItem: k => memory.delete(k),
  } });
  globalThis.window = { location: { origin: "http://localhost" } };
  let respond;
  let failRead = false;
  let readCache;
  let shape, postedVersion;
  globalThis.fetch = async (url, options) => {
    requests.push(options.method + " " + url.pathname);
    if (options.method === "GET") {
      readCache = options.cache;
      if (failRead) throw new Error("disconnected");
      return reply({ ...list, items: list.items.map(row => ({ ...row, config: pair, last_error: pair.bot_token })) });
    }
    const body = options.body && JSON.parse(options.body);
    postedVersion = body?.config_version;
    // Inspect sensitive values only during the request, never print them on failure.
    shape = { fields: Object.keys(body ?? {}).sort(), enabled: body?.enabled,
      complete: body?.config?.bot_token === pair.bot_token && body?.config?.chat_id === pair.chat_id };
    return respond();
  };

  const clean = operations => {
    const data = JSON.stringify([query.getQueryCache().getAll().map(q => q.state), [...memory], [...operations.read()], requests]);
    assert.ok(!data.includes(pair.bot_token) && !data.includes(pair.chat_id));
    assert.equal(query.getMutationCache().getAll().length, 0);
  };
  assert.ok(credentialError(" ", "a"));
  assert.ok(credentialError("a", "a".repeat(129)));
  assert.ok(credentialError("a".repeat(513), "a"));
  assert.equal(credentialError("t".repeat(512), "c".repeat(128)), undefined);

  // The channel first becomes visible via a list refresh while POST create
  // is still waiting for its 201. Its late ACK must not own the test slot.
  const pendingCreate = new NotificationOperations();
  let releaseCreation, releaseTest;
  respond = () => new Promise(resolve => { releaseCreation = () => resolve(reply(channel, 201)); });
  const creation = pendingCreate.change(query, create, pair);
  respond = () => reply({ global_notifications_enabled: false });
  await pendingCreate.change(query, { kind: "global", enabled: false });
  respond = () => new Promise(resolve => { releaseTest = () => resolve(reply(attempt)); });
  const testing = pendingCreate.change(query, test);
  list = { ...list, items: [tested, second] };
  releaseCreation();
  await creation;
  assert.equal(pendingCreate.read().get(id)?.phase, "pending", "late create must not unlock the test");
  assert.deepEqual(JSON.parse([...memory.values()][0]), [[id, "test"]]);
  assert.equal(pendingCreate.change(query, { kind: "replace", id }, pair), undefined);
  assert.equal(pendingCreate.change(query, test), undefined);
  assert.deepEqual(shape.fields, ["config_version"]);
  assert.equal(postedVersion, channel.config_version);
  releaseTest();
  assert.equal((await testing).phase, "done");
  clean(pendingCreate);
  requests.length = 0;
  list = { ...list, items: [channel, second] };

  let operations = new NotificationOperations();
  assert.equal(operations.change(query, create), undefined);
  assert.equal(requests.length, 0);
  respond = () => reply(second, 201);
  const created = await operations.change(query, create, pair);
  assert.equal(created.created, second.channel_id);
  assert.deepEqual(shape, { fields: ["channel_type", "config", "enabled", "label"], enabled: false, complete: true });
  assert.deepEqual(requests, ["POST /api/settings/notifications", "GET /api/settings/notifications"]);
  assert.equal(readCache, "no-store");
  assert.deepEqual(query.getQueryData(key), list);
  clean(operations);

  // Each metadata mutation must send only the field deliberately changed.
  respond = () => reply({ ...channel, enabled: true });
  const changed = await operations.change(query, { kind: "toggle", id, enabled: true });
  assert.equal(changed.phase, "error", "public list disagrees with acknowledgement");
  assert.deepEqual(shape.fields, ["enabled"]);
  assert.equal(requests.at(-2), "PATCH /api/settings/notifications/" + id);
  const renamed = { ...channel, label: "Renamed" };
  list = { ...list, items: [renamed, second] };
  respond = () => reply(renamed);
  assert.equal((await operations.change(query, { kind: "rename", id, label: renamed.label })).phase, "done");
  assert.deepEqual(shape.fields, ["label"]);
  respond = () => reply({ global_notifications_enabled: false });
  assert.equal((await operations.change(query, { kind: "global", enabled: false })).phase, "done");
  assert.equal(requests.at(-2), "PATCH /api/settings/notifications/global");

  assert.equal(visibleResults(operations.read(), list).get(id)?.phase, "done");
  const later = { global_notifications_enabled: true, items: [channel, second] };
  assert.equal(visibleResults(operations.read(), later).has(id), false);
  assert.equal(visibleResults(operations.read(), later).has("global"), false);

  respond = () => reply({ message: pair.bot_token, detail: pair.chat_id }, 422);
  const failedCreate = await operations.change(query, create, pair);
  assert.equal(failedCreate.phase, "error");
  assert.equal(memory.size, 0);
  clean(operations);
  const rejected = await operations.change(query, { kind: "replace", id }, pair);
  assert.equal(rejected.phase, "error");
  assert.deepEqual(shape, { fields: ["config"], enabled: undefined, complete: true });
  assert.equal(memory.size, 0);
  list = { ...list, items: [{ ...renamed, last_test_id: attempt.test_id }, second] };
  respond = () => reply({ ...attempt, success: false, message: pair.bot_token });
  const negative = await operations.change(query, test);
  assert.equal(negative.phase, "error");
  assert.match(negative.message, /Test message not confirmed/i);
  clean(operations);

  for (const action of [create, { kind: "replace", id }, test]) {
    const at = requests.length;
    const slot = action.id ?? "create";
    respond = () => { throw new Error(pair.bot_token); };
    const pending = operations.change(query, action, action.kind !== "test" ? pair : undefined);
    assert.equal(operations.read().get(slot).phase, "pending");
    assert.equal(new NotificationOperations().read().get(slot).phase, "unknown");
    assert.deepEqual(JSON.parse([...memory.values()][0]), [[slot, action.kind]]);
    clean(operations);
    assert.equal(operations.change(query, action, pair), undefined);
    assert.equal((await pending).phase, "unknown");
    operations = new NotificationOperations();
    assert.equal(operations.change(query, action, pair), undefined);
    failRead = true;
    assert.equal((await operations.check(query, slot)).phase, "unknown");
    failRead = false;
    const checked = await operations.check(query, slot);
    assert.match(checked.message, /may have been added|cannot be verified|outcome unknown/i);
    assert.equal(requests.slice(at).filter(s => !s.startsWith("GET ")).length, 1);
    assert.equal(memory.size, 0);
    clean(operations);
  }

  // A delayed public list must never overwrite a newer, confirmed operation.
  let release;
  const stale = query.fetchQuery({ queryKey: key, queryFn: () => new Promise(r => { release = r; }) }).catch(() => {});
  list = { ...list, items: [tested, second] };
  respond = () => reply(attempt);
  assert.equal((await operations.change(query, test)).phase, "done");
  release({ items: [] });
  await stale;
  assert.deepEqual(query.getQueryData(key), list);
  clean(operations);
  // A second client can start a newer test on the same configuration or
  // replace it entirely. UTC and channel ID are deliberately unchanged.
  const newer = { ...tested, last_test_id: "b".repeat(32) };
  const replaced = { ...tested, config_version: 2, last_sent_current: false, last_test_id: null };
  for (const items of [[newer, second], [replaced, second], [second]]) {
    assert.equal(visibleResults(operations.read(), { ...list, items }).has(id), false);
  }
  for (const secondFirst of [true, false]) {
    const clientA = new NotificationOperations(), clientB = new NotificationOperations();
    let ackA, ackB;
    list = { ...list, items: [tested, second] };
    respond = () => new Promise(resolve => { ackA = () => resolve(reply(attempt)); });
    const a = clientA.change(query, test);
    const next = { ...replaced, last_test_id: newer.last_test_id };
    list = { ...list, items: [next, second] };
    respond = () => new Promise(resolve => {
      ackB = () => resolve(reply({ ...attempt, config_version: 2, test_id: next.last_test_id, success: false, message: "Send failed" }));
    });
    const b = clientB.change(query, { ...test, configVersion: 2 });
    assert.equal(postedVersion, 2);
    if (secondFirst) { ackB(); await b; }
    ackA();
    assert.notEqual((await a).phase, "done");
    if (!secondFirst) ackB();
    assert.match((await b).message, /Test message not confirmed/);
    assert.equal(visibleResults(clientB.read(), query.getQueryData(key)).get(id)?.phase, "error");
    clean(clientA);
    clean(clientB);
  }

  // Deleted, superseded on the same version, or a mismatched acknowledgement.
  for (const [items, result] of [
    [[second], attempt], [[newer, second], attempt], [[replaced, second], attempt],
    [[tested, second], { ...attempt, channel_id: second.channel_id }],
    [[tested, second], { ...attempt, config_version: 2 }],
  ]) {
    let deliver;
    respond = () => new Promise(resolve => { deliver = () => resolve(reply(result)); });
    const pending = operations.change(query, test);
    list = { ...list, items };
    deliver();
    assert.equal((await pending).phase, "error");
  }
  for (const status of [409, 404]) {
    const at = requests.length;
    respond = () => reply({}, status);
    assert.equal((await operations.change(query, test)).phase, "error");
    assert.deepEqual(requests.slice(at).map(req => req.split(" ")[0]), ["POST", "GET"]);
  }
  failRead = true;
  respond = () => reply(attempt);
  assert.equal((await operations.change(query, test)).phase, "unknown");
  failRead = false;
  await operations.check(query, id);
  clean(operations);
  console.log("Notification test identity, late creation, second client, deletion and response order passed.");
  list = { ...list, items: [second] };
  respond = () => new Response(null, { status: 204 });
  const deleted = await operations.change(query, { kind: "delete", id });
  assert.equal(deleted.phase, "done");
  assert.equal(requests.at(-2), "DELETE /api/settings/notifications/" + id);
  assert.equal(visibleResults(operations.read(), later).has(id), false);
  console.log("Notification payloads, gates, recovery and read order passed.");
} finally {
  query.clear();
  for (const [key, descriptor] of before) {
    if (descriptor) Object.defineProperty(globalThis, key, descriptor);
    else delete globalThis[key];
  }
}
