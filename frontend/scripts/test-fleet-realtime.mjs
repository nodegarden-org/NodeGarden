import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const previousWindow = globalThis.window;
const previousFetch = globalThis.fetch;
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const { QueryClient, QueryObserver } = await import("@tanstack/react-query");

try {
  const importModule = async (relativePath) => {
    const modulePath = fileURLToPath(new URL(relativePath, import.meta.url));
    return (await runnerImport(modulePath, { root })).module;
  };
  const { fleetKeys } = await importModule("../src/hooks/fleetKeys.ts");
  const { firmwareKeys } = await importModule("../src/hooks/useFirmware.ts");
  const { nodeDetailKeys } = await importModule("../src/hooks/nodeDetailKeys.ts");
  const { WS_EVENT_MAP } = await importModule("../src/providers/wsEventMap.ts");
  const { applyQueryInvalidation, cancelAssessmentReads } = await importModule(
    "../src/providers/queryInvalidation.ts",
  );

  assert.deepEqual(fleetKeys.all, ["fleet"]);
  assert.deepEqual(fleetKeys.lists(), ["fleet", "list"]);
  assert.deepEqual(fleetKeys.list({ attention: true }), [
    "fleet", "list", { attention: true },
  ]);

  const fleetListKey = JSON.stringify(fleetKeys.lists());
  const payloads = {
    node_discovered: { node_id: "n1" },
    node_provisioned: { node_id: "n1", garden_id: "g1" },
    node_updated: { node_id: "n1" },
    node_removed: { node_id: "n1", garden_id: "g1" },
    node_connectivity_changed: { node_id: "n1" },
    node_runtime_changed: { node_id: "n1" },
    config_sync_changed: { node_id: "n1" },
    garden_updated: { garden_id: "g1", updated_fields: ["name"] },
    system_updated: { garden_id: "g1", system_id: "s1", updated_fields: ["name"] },
    system_removed: { garden_id: "g1", system_id: "s1" },
    firmware_artifact_changed: { version: "2.0.0", build_hash: "build-new" },
  };

  for (const [event, payload] of Object.entries(payloads)) {
    const rule = WS_EVENT_MAP[event](payload);
    assert.equal(
      rule.queryKeys.filter((key) => JSON.stringify(key) === fleetListKey).length,
      1,
      `${event} must invalidate the canonical Fleet list family exactly once`,
    );
  }

  const firmwareRule = WS_EVENT_MAP.firmware_artifact_changed(
    payloads.firmware_artifact_changed,
  );
  assert.ok(
    firmwareRule.queryKeys.some(
      (key) => JSON.stringify(key) === JSON.stringify(firmwareKeys.all),
    ),
    "an artifact change must reconcile the canonical Firmware queries too",
  );

  for (const event of ["sensor_reading", "sensor_error", "diagnostics_update"]) {
    const keys = WS_EVENT_MAP[event]({ node_id: "n1" }).queryKeys;
    assert.equal(
      keys.some((key) => JSON.stringify(key) === fleetListKey),
      false,
      `${event} must not cause per-reading Fleet reconciliation`,
    );
  }

  assert.ok(
    WS_EVENT_MAP.node_runtime_changed({ node_id: "n1" }).queryKeys.some(
      (key) => JSON.stringify(key) === JSON.stringify(nodeDetailKeys.assessment("n1")),
    ),
    "the Fleet addition must preserve Node Detail runtime invalidation",
  );

  for (const event of [
    "node_connectivity_changed",
    "node_runtime_changed",
    "config_sync_changed",
  ]) {
    assert.equal(
      WS_EVENT_MAP[event]({ node_id: "n1" }).debounceMs,
      1_000,
      `${event} must reuse the established coalescing window`,
    );
  }

  const invalidations = [];
  const revoked = [];
  const fakeClient = {
    cancelQueries: () => Promise.resolve(),
    invalidateQueries: ({ queryKey, refetchType }) => {
      (refetchType === "none" ? revoked : invalidations).push(queryKey);
      return Promise.resolve();
    },
  };
  const timers = new Map();
  const fleetRule = {
    queryKeys: [fleetKeys.lists()],
    debounceMs: 5,
  };
  applyQueryInvalidation(fleetRule, fakeClient, timers);
  applyQueryInvalidation(fleetRule, fakeClient, timers);
  assert.deepEqual(revoked, [fleetKeys.lists(), fleetKeys.lists()]);
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.deepEqual(invalidations, [fleetKeys.lists()]);

  // Exercise the production query options with a transport which ignores
  // aborts. Drop late answers after a filter change or a broken connection,
  // even when it was the very first request.
  const { fleetQueryOptions, fleetReadState } = await importModule("../src/hooks/useFleet.ts");
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, staleTime: 30_000 } } });
  const requests = [];
  globalThis.fetch = (url, { signal }) => {
    const { promise, resolve } = Promise.withResolvers();
    requests.push({ url, signal, answer: (body, status = 200) =>
      resolve(new Response(JSON.stringify(body), { status })) });
    return promise;
  };
  const all = fleetQueryOptions();
  const attention = fleetQueryOptions({ attention: true });
  const observer = new QueryObserver(client, all);
  const read = () => observer.getCurrentResult();
  const connected = { status: "connected", reconnectedAt: 0 };
  const state = (link = connected, onlineSince = 0) => fleetReadState(
    read(), client.getQueryState(observer.options.queryKey[2].attention
      ? all.queryKey : attention.queryKey), link, onlineSince,
  );
  const turn = () => new Promise(resolve => setImmediate(resolve));
  const full = { counts: { operational: 40, setup: 1, needs_attention: 3 }, items: ["all"] };
  const filtered = { counts: { ...full.counts, needs_attention: 2 }, items: ["attention"] };
  const stop = observer.subscribe(() => {});
  try {
    assert.equal(state().counts, undefined);
    await cancelAssessmentReads(client);
    assert.ok(requests[0].signal.aborted);
    const fresh = client.invalidateQueries();
    assert.equal(requests.length, 2);
    requests[1].answer(full);
    await fresh;
    requests[0].answer(filtered);
    await turn();
    assert.deepEqual(read().data, full);
    assert.equal(state().historical, false);
    assert.equal(state({ status: "reconnecting", reconnectedAt: 0 }).historical, true);
    assert.equal(state({ ...connected, reconnectedAt: read().dataUpdatedAt + 1 }).historical, true);
    assert.equal(state(connected, null).unavailable, true);
    assert.equal(state(connected, read().dataUpdatedAt + 1).historical, true);

    observer.setOptions(attention);
    assert.equal(requests[2].url.search, "?attention=true");
    assert.equal(read().data, undefined);
    assert.deepEqual(state().counts, full.counts);
    assert.equal(state().countsHistorical, true);
    observer.setOptions(all);
    assert.ok(requests[2].signal.aborted);
    assert.equal(state().historical, true, "a warm list needs confirmation on return");
    const atEntry = read().dataUpdatedAt;
    const header = (link, other) => fleetReadState(read(), other, link, 0, atEntry);
    assert.equal(header(connected).countsHistorical, false, "keep confirmed counts stable between tabs");
    assert.equal(header(connected).historical, true, "the cached rows still need their own confirmation");
    assert.equal(header({ ...connected, reconnectedAt: atEntry + 1 }).countsHistorical, true);
    assert.equal(header(connected, { errorUpdatedAt: atEntry + 1 }).countsHistorical, true,
      "a later failure on the other filter revokes even the shared counts");
    requests[2].answer(filtered);
    await turn();
    assert.equal(client.getQueryData(attention.queryKey), undefined);
    requests[3].answer(full);
    await turn();
    assert.equal(state().historical, false);

    observer.setOptions(attention);
    applyQueryInvalidation(WS_EVENT_MAP.node_discovered({}), client, timers);
    assert.ok(requests[4].signal.aborted);
    requests[5].answer(filtered);
    requests[4].answer(full);
    await turn();
    assert.deepEqual(read().data, filtered);
    assert.deepEqual(state().counts, filtered.counts);
    assert.equal(state().countsHistorical, false);
    const failed = observer.refetch();
    requests[6].answer({}, 503);
    await failed;
    assert.equal(state().unavailable, true);
    assert.equal(state().historical, true);
    assert.deepEqual(read().data, filtered);
    const recovered = observer.refetch();
    assert.equal(state().historical, true);
    requests[7].answer(filtered);
    await recovered;
    assert.equal(state().historical, false);
  } finally {
    stop();
    client.clear();
  }

  const providerSource = await readFile(
    new URL("../src/providers/WebSocketProvider.tsx", import.meta.url),
    "utf8",
  );
  assert.match(
    providerSource,
    /wasReconnect[\s\S]*queryClient\.invalidateQueries\(\)/,
    "reconnect must make every active query, including Fleet, eligible for REST reconciliation",
  );

  const firmwarePageSource = await readFile(
    new URL("../src/features/firmware/FirmwarePage.tsx", import.meta.url),
    "utf8",
  );
  assert.match(
    firmwarePageSource,
    /useChannel\(["']nodes["']\)/,
    "the Firmware surface must receive Hub-wide artifact change events",
  );

  const inventorySource = await readFile(
    new URL("../src/features/nodes/NodeInventoryPage.tsx", import.meta.url),
    "utf8",
  );
  assert.match(inventorySource, /useFleet/);
  assert.match(inventorySource, /useChannel\(["']nodes["']\)/);
  assert.doesNotMatch(inventorySource, /useChannel\(`data:|useChannel\(["']data:/);

  console.log("Fleet realtime invalidation checks passed");
} finally {
  globalThis.fetch = previousFetch;
  if (previousWindow === undefined) delete globalThis.window;
  else globalThis.window = previousWindow;
}
