import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const load = async (module) => (await runnerImport(root + "src/" + module, { root })).module;
const { boardChannels, presentChannel, configuredLimits, rulesForChannel } = await load("features/nodes/measurementBoard.ts");
const { channelHistory, measurementCsv, windowForRange, hourlyCells } = await load("features/nodes/measurementHistory.ts");
const { historyStats } = await load("design-system/product/presentation.ts");
const { numericHistoryApplies } = await load("features/nodes/nodeDetailPresentation.ts");
const { getSensorHistory } = await load("api/sensors.ts");

const end = new Date("2026-10-25T12:02:00Z");
const day = windowForRange("24h", end);
assert.equal(Date.parse(day.end) - Date.parse(day.start), 86400000);
assert.equal(windowForRange("all", end).start, "1970-01-01T00:00:00.000Z");
assert.equal(windowForRange("30d", end).start, "2026-09-25T12:02:00.000Z");
const week = windowForRange("7d", end);
const revision = { applied_version: 4, applied_revision_status: "known" };
function supply(node_id, garden_id, system_id) {
  const ids = { node_id, registration_id: node_id + "-generation" };
  const item = {
    measurement_id: "ph", device_id: "probe", display_name: "pH", semantic_type: "acidity", unit: "pH",
    latest: { timestamp: day.start, value: 0 }, has_reported: true, interpretation: "READY", state: "ok",
    living: { status: "neutral", reason: "no_limits", message: "No limits", data_gap: null, open_alert_count: 0, node_id, measurement_id: "ph" },
    open_episodes: [],
  };
  return {
    node: { ...ids, name: "Reservoir", garden_id, system_id, config: revision, provisioning_state: "provisioned" },
    inventory: { ...ids, ...revision, items: [item], coverage: { status: "known" } },
    config: { config_version: 4, body: { intervals: { probe: 30 } } },
    current: true,
  };
}
const a = supply("a", "g", "s"), b = supply("b", "g", "s"), c = supply("c", "g", null);
const sources = [a, b, c, a, supply("d", "other", "x"), supply("e", "g", "s2")];
const board = (kind, id) => boardChannels({ kind, id }, sources);
assert.deepEqual([...board("node", "a").channels.keys()], ["ph"]);
assert.deepEqual([...board("system", "s").channels.keys()], ["a:ph", "b:ph"]);
const garden = board("garden", "g");
assert.deepEqual(garden.groups.map(g => g.measurementIds), [["a:ph", "b:ph"], ["c:ph"], ["e:ph"]]);
const channel = garden.channels.get("a:ph");
assert.notEqual(channel.source, garden.channels.get("b:ph").source);
assert.equal(boardChannels({ kind: "node", id: "a" }, [{ ...a, inventory: b.inventory }]).channels.size, 0);
assert.deepEqual(presentChannel(channel).reading, { status: "current", value: 0, display: "0" });
const last = presentChannel({ ...channel, current: false });
assert.equal(last.reading.lastKnown.display, "0");
assert.equal(last.assessment.state, "not_assessed");
const item = channel.item;
const show = (changes) => presentChannel({ ...channel, item: { ...item, ...changes } });
assert.equal(show({ latest: null, has_reported: false }).reading.status, "waiting");
assert.equal(show({ state: "stale" }).reading.status, "overdue");
assert.equal(show({ state: "failed" }).reading.status, "unavailable");
for (const interpretation of ["SCALING_REQUIRED", "CALIBRATION_REQUIRED"]) {
  const raw = { interpretation, latest: { value: null, raw: 0 } };
  assert.equal(numericHistoryApplies({ ...item, ...raw }), false);
  assert.match(show(raw).assessment.reason, /Raw signal 0 ADC/);
  assert.equal(show(raw).unit, "");
}
const binary = { semantic_type: "state", latest: { value: false } };
assert.equal(numericHistoryApplies({ ...item, ...binary }), false);
assert.equal(show(binary).reading.display, "False");
assert.equal(show(binary).unit, "");
const rules = [["node","b"], ["node","a"], ["garden","other"], ["system","s"], ["garden","g"], ["global",null]]
  .map(([scope_type,scope_id]) => ({ scope_type, scope_id, enabled: true, measurement_id: "ph" }));
assert.deepEqual(rulesForChannel(channel, rules).map(r => r.scope_id), ["a","s","g",null]);
assert.deepEqual(rulesForChannel(garden.channels.get("c:ph"), rules).map(r => r.scope_id), ["g",null]);
assert.equal(configuredLimits([{ severity: "info", operator: "lt", threshold_value: 3 }]), undefined);
assert.equal(configuredLimits([{ severity: "critical", operator: "gt", threshold_value: 8 }]).criticalHigh, 8);

const identity = { node_id: "a", measurement_id: "ph", unit: "pH", registration_id: "a-generation", applied_version: 4 };
const raw = (points, change) => ({ source: "raw", resolution: "raw", series: [{ ...identity, points, ...change }] });
const point = (seconds, value) => ({ time: new Date(Date.parse(day.start) + seconds * 1000).toISOString(), value, raw: 1421 });
const values = [point(180, 3), point(0, 0), point(30, 1), point(86400, 4), point(-1, 42), { time: "bad", value: 7 }];
for (const change of [{ unit: "V" }, { measurement_id: "pH" }, { node_id: "b" }]) {
  assert.deepEqual(channelHistory(raw(values, change), channel, day, "24h").points, []);
}
for (const change of [{ registration_id: "retired" }, { applied_version: 2 }, { registration_id: undefined }]) {
  assert.equal(channelHistory(raw(values, change), channel, day, "24h"), undefined);
}
assert.equal(channelHistory(raw([...values, { time: day.start, mean_value: 9 }]), channel, day, "24h"), undefined);
const response = raw(values);
response.series.unshift({ ...identity, unit: "V", points: [point(1, 123)] });
const detail = channelHistory(response, channel, day, "24h");
assert.deepEqual(detail.points.map(p => p.v), [0, 1, 3]);
assert.equal(detail.points[2].breakBefore, true);
assert.equal(presentChannel(channel, detail).reading.value, 0);
assert.equal(measurementCsv(channel, day, detail).split("\r\n").length, 4);
const invalid = [point(0, null), point(1, Infinity), { ...point(2, 12), uncalibrated: true }, { ...point(3, 3), unscaled: true }];
assert.equal(historyStats(channelHistory(raw(invalid), channel, day, "24h").points), undefined);
const bucket = { time: week.start, mean_value: 3, min_value: 0, max_value: 11, sample_count: 4, mean_raw: 2001, from_raw: true };
const rolled = { source: "downsampled", resolution: "15m", series: [{ ...identity, points: [
  bucket, { ...bucket, time: "2026-10-18T12:15:00Z", mean_value: 8, sample_count: 1, min_value: 8, max_value: 8 },
  { ...bucket, time: "2026-10-25T12:00:00Z", mean_value: null, sample_count: null },
] }] };
const series = channelHistory(rolled, channel, week, "7d");
assert.equal(series.points[0].until, Date.parse("2026-10-18T12:15:00Z"));
assert.equal(series.points[2].until, end.getTime());
assert.equal(series.points[2].v, null);
assert.deepEqual(historyStats(series.points, "15m"), { min: 0, max: 11, count: 2, gaps: 1, samples: 5 });
assert.equal(hourlyCells(series.points).find(c => c.value != null).value, 4);
const csv = measurementCsv(channel, week, series);
assert.match(csv, /interval_start,interval_end_exclusive,mean,min,max,count,mean_raw,from_raw/);
assert.match(csv, /"3","0","11","4","2001","true"/);
assert.doesNotMatch(csv, /"123"/);

globalThis.window = { location: { origin: "http://localhost" } };
const abort = new AbortController();
globalThis.fetch = async (url, options) => {
  assert.equal(url.pathname, "/api/data/sensors");
  assert.equal(options.method, "GET");
  assert.equal(options.signal, abort.signal);
  assert.deepEqual(Object.fromEntries(url.searchParams), { node_id: "a", measurement_id: "ph", ...week, resolution: "auto" });
  return Response.json(rolled);
};
assert.deepEqual(await getSensorHistory({ nodeId: "a", measurementId: "ph", ...week, resolution: "auto" }, abort.signal), rolled);
console.log("PASS measurement scopes, inventory, time windows, registration, raw and aggregate evidence, heatmap, CSV and abortable GET");
