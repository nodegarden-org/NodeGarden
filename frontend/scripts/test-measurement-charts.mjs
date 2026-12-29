/** P6.3 real measurement components with isolated data, including P5 §8.8 N2. */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const styles = {
  name: "stub-styles", enforce: "pre",
  resolveId: id => id.endsWith(".css") ? "\0styles.js" : null,
  load: id => id === "\0styles.js" ? "export default {};" : null,
};
const load = async path => (await runnerImport(root + path, { root, plugins: [styles] })).module;
const rules = await load("src/design-system/product/presentation.ts");
const { HistoryChart, HistoryCurve } = await load("src/design-system/product/HistoryChart.tsx");
const { CompareChart } = await load("src/design-system/product/CompareChart.tsx");
const { buildWorld } = await load("reference/daily/world.ts");
const render = (component, props) => renderToStaticMarkup(createElement(component, props));
const compare = (first, second) => render(CompareChart, { first, second, timeZone: "UTC" });

const start = Date.parse("2026-10-25T00:00:00Z");
const end = start + 2 * 86400000;
const raw = { resolution: "raw", label: "Two days", start, end, points: [{ t: start + 30007, v: 0 }] };
const a = { name: "pH", id: "a", kind: "ph", unit: "", precision: 2, history: raw, source: "North" };
const b = { ...a, id: "b", source: "South", history: { ...raw, points: [{ t: end - 1000, v: 6 }] } };
const ec = { ...a, name: "EC", id: "c", kind: "ec", unit: "µS/cm" };
const empty = m => ({ ...m, history: { ...raw, points: [{ t: start, v: null }] } });
const missing = buildWorld("missing").measurements;

for (const flip of [false, true]) {
  const pair = (first, second) => flip ? compare(second, first) : compare(first, second);
  for (const zero of [
    pair(missing.get("soil-temp"), missing.get("soil-moisture")),
    pair(empty(a), empty(b)), pair(empty(a), empty(ec)),
  ]) {
    assert.match(zero, /data-y-axes="0"/);
    assert.match(zero, /aria-label="Comparison of [^"]+no numeric history to compare/);
    assert.doesNotMatch(zero, /axis|axes[,. ]|class="ngds-chart"/i);
  }
  for (const one of [pair(a, empty(ec)), pair(a, empty(b))]) {
    assert.match(one, /data-y-axes="1"/);
    assert.match(one, /aria-label="Comparison of [^"]+one pH axis/);
    assert.match(one, /one axis is shown/);
    assert.doesNotMatch(one, /shared axis|separate axes/);
  }
  const shared = pair(a, b);
  assert.match(shared, /data-axes="shared" data-y-axes="1"/);
  assert.match(shared, /one shared pH axis/);
  for (const label of ["pH · North", "pH · South"]) assert.ok(shared.includes('<th scope="col">' + label + '</th>'));
  assert.match(shared, /25\/10\/2026, 00:00:30\.007 GMT(?:\+0)?<\/td>(<td>—<\/td>)?<td>0\.00<\/td>/);
  assert.match(shared, /26\/10\/2026, 23:59:59 GMT(?:\+0)?<\/td>(<td>—<\/td>)?<td>6\.00<\/td>/);
  const dual = pair(a, ec);
  assert.match(dual, /data-y-axes="2"/);
  assert.match(dual, /EC \(µS\/cm\) on the left axis and pH on the right axis/);
  assert.ok(dual.includes(flip ? "EC: solid line, left axis" : "EC: dashed line, left axis"));
  assert.match(pair(ec, { ...ec, id: "d", unit: "mS/cm" }), /data-y-axes="2"/);
  const generic = { ...a, kind: "generic", unit: "V" };
  assert.match(pair(generic, { ...generic, id: "b" }), /data-y-axes="2"/);
  assert.equal(rules.sameQuantity({ ...generic, quantity: "pressure", unit: "hPa" }, { ...generic, quantity: "pressure", unit: "hPa" }), true);
}

// Different offsets at the repeated 02:00 during the Berlin autumn transition.
const time = rules.historyTime([start, end], "Europe/Berlin", true);
assert.match(time.stamp(start), /25\/10\/2026, 02:00:00 GMT\+2/);
assert.match(time.stamp(start + 3600000), /25\/10\/2026, 02:00:00 GMT\+1/);
assert.deepEqual(rules.chartWindow(raw), [start, end]);
assert.deepEqual(rules.chartWindow({ ...raw, start: 0 }), [start + 30007, end]);
assert.equal(rules.tickPrecision([1370, 1680], 2), 0);
assert.equal(rules.tickPrecision([5.2, 6.05], 2), 2);
assert.equal(rules.encodingFor({ kind: "relative_humidity", unit: "%RH", reading: { status: "current", value: 0 } }).percent, 0);
assert.equal(rules.encodingFor({ kind: "generic", assessment: { state: "ok" }, unit: "%RH", reading: { status: "current", value: 0 } }).type, "none");

const samples = [{ t: 0, v: 6 }, { t: 1, v: 7 }, { t: 9, v: 8, breakBefore: true }, { t: 10, v: 6 }];
const spark = rules.sparklineSegments(samples, 106, 48);
assert.deepEqual(spark.map(segment => segment.map(([x]) => x)), [[3, 13], [93, 103]]);
assert.deepEqual(rules.sparklineSegments([{ t: 1, v: 0 }], 106, 48, 3, 0, 10), [[[13, 24]]]);
const path = render(HistoryCurve, { samples, points: samples.map(({ t, v }) => ({ x: t, y: v })), radius: 3 });
assert.match(path, /M0,6L1,7M9,8L10,6/);
const chart = history => render(HistoryChart, { ...ec, history, timeZone: "UTC" });
assert.match(chart(raw), /1 sample · Min 0\.00 µS\/cm · Max 0\.00 µS\/cm/);
assert.doesNotMatch(chart(empty(a).history), /Min |Max |<figure/);
const aggregates = { ...raw, resolution: "15m", points: [
  { t: start + 60000, until: start + 900000, v: 2, min: 0, max: 3, count: 4, fromRaw: true },
  { t: end - 900000, until: end, v: 4, min: 2, max: 8, count: 3, breakBefore: true },
] };
const summary = chart(aggregates);
assert.match(summary, /2 interval means · 7 samples · Min 0\.00 µS\/cm · Max 8\.00 µS\/cm/);
assert.match(summary, /Mean 2\.00 until 25\/10\/2026, 00:15:00 GMT(?:\+0)? · Min 0\.00 · Max 3\.00 · 4 samples · From individual readings/);
assert.match(summary, /After gap · Mean 4\.00/);
assert.doesNotMatch(summary, /\d+ missing samples?/);
assert.doesNotMatch(chart({ ...aggregates, points: [{ t: start, v: 2 }] }), /Min |Max |\d+ samples?/);
assert.match(compare({ ...ec, history: aggregates }, b), /Mean 2\.00 µS\/cm until/);
const long = { ...raw, points: Array.from({ length: 3000 }, (_, i) => ({ t: start + i * 1000, v: i })) };
assert.doesNotMatch(chart(long), /<tbody>/, "long table deferred until opened");
assert.doesNotMatch(compare({ ...a, history: long }, b), /<tbody>/);
console.log("PASS P6.3 chart axes (0, 1, 2 in both orders), identity, units, true time, DST, gaps, interval evidence and lazy tables");
