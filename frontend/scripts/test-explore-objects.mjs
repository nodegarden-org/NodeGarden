/** Exercise the actual shared views on every local scope and source pair. */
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
const load = async path => (await runnerImport(root + "src/features/explore/" + path, { root, plugins: [styles] })).module;
const { ExampleObject } = await load("ExampleObject.tsx");
const { examplePage, targetsFor } = await load("exampleNavigation.ts");
const { gardens, systems, nodes, exampleHistory, exampleTime } = await load("exampleBook.ts");

let visits = 0, links = 0;
function visit(hash) {
  const page = examplePage(hash);
  assert.ok(page.id, hash);
  const html = renderToStaticMarkup(createElement(ExampleObject, { page, homeHref: "#/" }));
  visits++;
  for (const [, href] of html.matchAll(/<a [^>]*href="([^"]+)"/g)) {
    assert.ok(href.startsWith("#/"), href);
    assert.notEqual(examplePage(href.replaceAll("&amp;", "&")).kind, "unavailable", href);
    links++;
  }
  assert.doesNotMatch(html, /<form|<video|<iframe|\/api\//);
  return html;
}

for (const [kind, objects] of Object.entries({ garden: gardens, system: systems, node: nodes })) {
  for (const obj of objects) {
    const path = "#/" + kind + "s/" + obj.id;
    const overview = visit(path);
    if (obj.camera) {
      assert.doesNotMatch(overview, /Measurements/);
      assert.match(overview, /data-camera="unavailable"/);
      assert.equal(examplePage(path + "?tab=measurements").kind, "unavailable");
    }
    if (kind === "node") {
      visit(path + "?tab=configuration");
      const motif = obj.camera ? "esp32-cam" : obj.id === "ec-node" ? "esp32-devkit-38"
        : obj.system ? "esp32-devkit-30" : "firebeetle-2-esp32-e";
      assert.ok(overview.includes("board." + motif + ".webp"), obj.id);
    }
    const channels = targetsFor(kind, obj.id).flatMap(node => node.channels);
    if (!channels.length) continue;
    const board = visit(path + "?tab=measurements");
    for (const channel of channels) {
      assert.ok(board.includes(`data-expand-id="${channel.id}"`));
      for (const period of ["1h", "6h", "24h"]) {
        const focused = visit(path + "?focus=" + channel.id + "&period=" + period);
        assert.ok(focused.includes(`data-focus-id="${channel.id}"`));
        if (!channel.history) {
          assert.doesNotMatch(focused, /ngds-chart/);
          continue;
        }
        const start = exampleTime - Number.parseInt(period, 10) * 3_600_000;
        const count = channel.history.points.filter(p => p.t >= start && p.v != null).length;
        assert.ok(focused.includes(count + " samples"), channel.id + " " + period);
      }
      for (const other of channels) {
        if (other === channel) continue;
        const comparison = visit(path + "?focus=" + channel.id + "&compare=" + other.id);
        assert.ok(comparison.includes(`data-compare-id="${other.id}"`));
        assert.ok(comparison.includes(`data-focus-id="${channel.id}"`));
      }
    }
  }
}
const format = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Berlin" });
for (const item of exampleHistory().filter(i => i.item_type === "alert")) {
  const ep = item.alert_episode;
  const evidence = visit("#/nodes/" + item.context.node.entity_id + "?focus=" + ep.measurement_id + "&episode=" + item.item_id);
  const panel = evidence.split("Current channel")[0];
  assert.ok(panel.includes(format.format(Date.parse(ep.triggered_at))));
  assert.ok(panel.includes(format.format(Date.parse(ep.resolved_at))));
}
console.log(`PASS Explore · ${visits} rendered object views, ${links} local targets, ranges, pairs and Berlin evidence`);
