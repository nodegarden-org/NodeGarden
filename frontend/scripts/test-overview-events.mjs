import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const previousWindow = globalThis.window;
globalThis.window = {
  location: { protocol: "http:", host: "localhost" },
};
const { QueryClient, QueryObserver } = await import("@tanstack/query-core");

try {
  const importModule = async (relativePath) => {
    const modulePath = fileURLToPath(new URL(relativePath, import.meta.url));
    return (await runnerImport(modulePath, { root })).module;
  };
  const { WS_EVENT_MAP } = await importModule(
    "../src/providers/wsEventMap.ts",
  );
  const {
    GARDEN_HEALTH_REFETCH_INTERVAL_MS,
    gardenHealthQueryOptions,
  } = await importModule("../src/hooks/useGardenHealth.ts");
  const { applyQueryInvalidation, cancelAssessmentReads, clearQueryInvalidationTimers } =
    await importModule("../src/providers/queryInvalidation.ts");

  const gardenHealthKey = JSON.stringify(["gardenHealth", "detail"]);
  const reconciliationEvents = [
    "alert_triggered",
    "alert_resolved",
    "alert_rule_created",
    "alert_rule_updated",
    "alert_rule_removed",
    "calibration_sample",
    "node_connectivity_changed",
    "sensor_reading",
    "sensor_error",
    "node_provisioned",
    "node_updated",
    "node_removed",
    "config_sync_changed",
  ];

  for (const eventName of reconciliationEvents) {
    const factory = WS_EVENT_MAP[eventName];
    assert.equal(typeof factory, "function", `${eventName} must be mapped`);
    const rule = factory({ node_id: "node_1" });
    assert.ok(
      rule.queryKeys.some((key) => JSON.stringify(key) === gardenHealthKey),
      `${eventName} must invalidate Garden Health`,
    );
    assert.deepEqual(
      Object.keys(rule).sort(),
      rule.debounceMs === undefined
        ? ["queryKeys"]
        : ["debounceMs", "queryKeys"],
      `${eventName} may only select query keys and debounce`,
    );
  }

  assert.equal(typeof WS_EVENT_MAP.node_runtime_changed, "function");
  assert.equal(
    WS_EVENT_MAP.node_runtime_changed({ node_id: "node_1" }).queryKeys
      .some((key) => JSON.stringify(key) === gardenHealthKey),
    true,
    "runtime facts such as Safe Mode also affect Garden assessment",
  );
  assert.equal(WS_EVENT_MAP.node_deleted, undefined);
  for (const eventName of [
    "node_connectivity_changed",
    "sensor_reading",
    "sensor_error",
    "config_sync_changed",
  ]) {
    assert.equal(
      WS_EVENT_MAP[eventName]({ node_id: "node_1" }).debounceMs,
      1_000,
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
  const debounceTimers = new Map();
  const debouncedRule = {
    queryKeys: [["gardenHealth", "detail"]],
    debounceMs: 5,
  };
  applyQueryInvalidation(debouncedRule, fakeClient, debounceTimers);
  applyQueryInvalidation(debouncedRule, fakeClient, debounceTimers);
  assert.equal(revoked.length, 2, "each event immediately invalidates the previous evidence");
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(invalidations.length, 1, "a burst must coalesce to one invalidation");
  assert.equal(debounceTimers.size, 0);
  clearQueryInvalidationTimers(debounceTimers);

  assert.equal(GARDEN_HEALTH_REFETCH_INTERVAL_MS, 30_000);
  assert.equal(gardenHealthQueryOptions.refetchInterval, 30_000);

  // A confirmed WS reconnect must trigger a new GET even while the first
  // request is still pending. A late response may not overwrite the new one.
  const provider = await readFile(new URL("../src/providers/WebSocketProvider.tsx", import.meta.url), "utf8");
  assert.match(provider, /if \(wasReconnect\)[\s\S]*cancelAssessmentReads\(queryClient\)\.then\(\(\) => queryClient\.invalidateQueries\(\)\)/);
  for (const queryKey of [
    gardenHealthQueryOptions.queryKey,
    ["nodes", "detail", "n1"],
    ["nodes", "detail", "n1", "assessment"],
    ["nodes", "detail", "n1", "inventory"],
  ]) {
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: 0, retry: false } } });
    const first = Promise.withResolvers();
    const next = Promise.withResolvers();
    let requests = 0;
    const observed = [];
    const observer = new QueryObserver(client, {
      queryKey,
      queryFn: () => ++requests === 1 ? first.promise : next.promise,
    });
    const unsubscribe = observer.subscribe(({ data }) => { if (data) observed.push(data.status); });
    try {
      assert.equal(requests, 1);
      await cancelAssessmentReads(client);
      const refreshed = client.invalidateQueries();
      assert.equal(requests, 2, "an in-flight first request must not be reused");
      next.resolve({ status: "red" });
      await refreshed;
      first.resolve({ status: "green" });
      await new Promise((resolve) => setImmediate(resolve));
      assert.equal(client.getQueryData(queryKey).status, "red");
      assert.deepEqual(observed, ["red"], "no brief stale green after the connection gap");
    } finally {
      unsubscribe();
      client.clear();
    }
  }

  // Every new event supersedes even an initial request without cached data.
  // The network double deliberately ignores aborts and finishes out of order.
  for (const queryKey of [
    gardenHealthQueryOptions.queryKey,
    ["nodes", "detail", "n1", "inventory"],
    ["nodes", "detail", "n1", "assessment"],
  ]) {
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, staleTime: 30_000, retry: false } } });
    const requests = [];
    const observer = new QueryObserver(client, {
      queryKey,
      queryFn: () => {
        const request = Promise.withResolvers();
        requests.push(request);
        return request.promise;
      },
    });
    const accepted = [];
    const track = ({ data }) => {
      if (data && !client.getQueryState(queryKey).isInvalidated) accepted.push(data.status);
    };
    let stop = observer.subscribe(track);
    const timers = new Map();
    const fire = (name) => applyQueryInvalidation(WS_EVENT_MAP[name]({ node_id: "n1" }), client, timers);
    const turn = () => new Promise((resolve) => setImmediate(resolve));
    try {
      fire("sensor_reading");
      fire("alert_triggered");
      await turn();
      requests[0].resolve({ status: "green" });
      await turn();
      assert.deepEqual(accepted, [], "a late first response cannot briefly attest green");
      assert.equal(requests.length, 2);
      requests[1].resolve({ status: "red" });
      await turn();
      assert.deepEqual(accepted, ["red"]);

      // A warm refresh is overtaken by recovery, a new episode, then recovery.
      void observer.refetch();
      fire("alert_resolved");
      fire("alert_triggered");
      fire("alert_resolved");
      await turn();
      assert.equal(requests.length, 6);
      requests[5].resolve({ status: "green" });
      await turn();
      requests[4].resolve({ status: "red" });
      requests[3].resolve({ status: "green" });
      requests[2].resolve({ status: "red" });
      await turn();
      assert.equal(accepted.at(-1), "green");
      assert.equal(client.getQueryData(queryKey).status, "green");

      stop();
      fire("alert_triggered");
      stop = observer.subscribe(track);
      assert.equal(client.getQueryState(queryKey).isInvalidated, true, "inactive green stays unconfirmed on return");
      requests.at(-1).resolve({ status: "red" });
      await turn();
      assert.equal(accepted.at(-1), "red");
    } finally {
      clearQueryInvalidationTimers(timers);
      stop();
      client.clear();
    }
  }

  const originalSetInterval = globalThis.setInterval;
  const originalClearInterval = globalThis.clearInterval;
  const createdIntervals = [];
  const clearedIntervals = [];
  globalThis.setInterval = (callback, delay) => {
    const token = { callback, delay };
    createdIntervals.push(token);
    return token;
  };
  globalThis.clearInterval = (token) => {
    clearedIntervals.push(token);
  };
  try {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { gcTime: 0 } },
    });
    const observer = new QueryObserver(queryClient, {
      ...gardenHealthQueryOptions,
      queryFn: async () => ({}),
    });
    const unsubscribe = observer.subscribe(() => undefined);
    await Promise.resolve();
    const overviewTimer = createdIntervals.find(
      ({ delay }) => delay === GARDEN_HEALTH_REFETCH_INTERVAL_MS,
    );
    assert.ok(overviewTimer, "the Overview observer must install one revalidation timer");
    unsubscribe();
    assert.ok(
      clearedIntervals.includes(overviewTimer),
      "unmount must clear the React Query revalidation timer",
    );
  } finally {
    globalThis.setInterval = originalSetInterval;
    globalThis.clearInterval = originalClearInterval;
  }

  const dashboardSource = await readFile(
    new URL("../src/features/dashboard/DashboardPage.tsx", import.meta.url),
    "utf8",
  );
  assert.match(
    dashboardSource,
    /useChannel\(["']nodes["']\)/,
    "the Overview must subscribe to the global nodes channel",
  );

  console.log("Overview event reconciliation checks passed");
} finally {
  if (previousWindow === undefined) delete globalThis.window;
  else globalThis.window = previousWindow;
}
