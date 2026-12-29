/**
 * WiringGuide under maximal plans — frontend contract.
 *
 * The guide is qualified on a realistic node in `test-wiring-guide.mjs`. This
 * one feeds it the biggest plans each board can physically hold: every
 * exclusive pin spent, sixteen OneWire probes each with their own resistor,
 * both I2C parts sharing one bus, and a ground net branching twenty ways.
 *
 * The plans are REAL planner output, regenerated and compared by
 * `hub/tests/test_wiring_planner_stress.py`. A hand-written "large plan" would
 * be a second, less accurate account of what the hub sends, and the renderer
 * would end up proven correct against something nobody ships.
 *
 * What must hold at any size:
 *
 *   1. Nothing is dropped     every device, terminal and part reaches the page
 *   2. Nothing is merged      six identical probes are six items
 *   3. Names distinguish      a card the user cannot tell from the next one is
 *                             an instruction they cannot follow
 *   4. Text is the fallback   the accessible list carries the whole plan
 *   5. Parts are per-device   sixteen probes need sixteen resistors
 *   6. No second authority    the guide reads the plan; it never derives a pin
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
globalThis.requestAnimationFrame = (fn) => setTimeout(fn, 0);
const stubStyles = {
  name: "test-stub-css",
  enforce: "pre",
  resolveId: (id) => (id.endsWith(".css") ? "\0stub-css" : null),
  load: (id) => (id === "\0stub-css" ? "export default {};" : null),
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root, plugins: [stubStyles] },
)).module;
const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");
const stripComments = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

const { buildVisualGuideModel, walkthroughDeviceKeys } = await importModule(
  "../src/features/wiringGuide/model.ts");
const { WiringGuide } = await importModule(
  "../src/features/wiringGuide/WiringGuide.tsx");

const PLANS = JSON.parse(await readFile(
  new URL("../src/api/__fixtures__/wiring-plans-maximal.json", import.meta.url),
  "utf8"));

const names = Object.keys(PLANS).sort();
assert.deepEqual(names, ["devkit30_mixed", "devkit30_onewire",
                         "devkit30_saturated", "firebeetle_saturated"]);

const countOf = (haystack, needle) => haystack.split(needle).length - 1;

// ===========================================================================
// 1. Every plan renders, and renders everything
// ===========================================================================

for (const name of names) {
  const plan = PLANS[name];
  const model = buildVisualGuideModel(plan);

  assert.equal(model.devices.length, plan.devices.length,
    `${name}: the model dropped or merged a device`);
  assert.equal(walkthroughDeviceKeys(model).length, plan.devices.length,
    `${name}: the walkthrough does not visit every device`);
  assert.deepEqual(
    model.devices.map((device) => device.instanceKey),
    plan.devices.map((device) => device.instance_key),
    `${name}: device order drifted from the plan`);

  // Terminals and parts survive the trip into the model.
  for (const [index, device] of model.devices.entries()) {
    const planned = plan.devices[index];
    assert.equal(device.terminals.length, planned.resolved_terminals.length,
      `${name}: ${planned.device_id} lost a terminal`);
    assert.equal(device.parts.length, planned.external_parts.length,
      `${name}: ${planned.device_id} lost an external part`);
  }

  const markup = renderToStaticMarkup(
    React.createElement(WiringGuide, { plan }));

  // One card per device, and one textual entry per device.
  assert.equal(countOf(markup, "wg-device-card"), plan.devices.length,
    `${name}: the diagram does not show one card per device`);
  assert.equal(countOf(markup, 'data-device-key='), plan.devices.length);
  for (const device of plan.devices) {
    assert.ok(markup.includes(`data-device-key="${device.instance_key}"`),
      `${name}: ${device.device_id} is missing from the diagram`);
  }

  // Every resolved GPIO reaches the page as its PRINTED label — which is the
  // only thing the user can find on the board.
  for (const device of plan.devices) {
    for (const terminal of device.resolved_terminals) {
      if (terminal.target.kind !== "gpio") continue;
      assert.ok(markup.includes(terminal.target.board_label),
        `${name}: printed label ${terminal.target.board_label} never rendered`);
    }
  }

  // Every required external part is shown, once per owning device.
  const parts = plan.devices.flatMap((device) => device.external_parts);
  assert.equal(countOf(markup, 'class="wg-part"'), parts.length,
    `${name}: expected ${parts.length} external parts on the page`);
}

// ===========================================================================
// 2. Identical hardware is still distinguishable
// ===========================================================================
//
// Sixteen DS18B20 probes all carry the recipe's beginner_label. Rendered
// verbatim, every card, every walkthrough step and every entry in the shared
// ground list reads the same — while each is telling the user a different pin.

for (const name of names) {
  const plan = PLANS[name];
  const model = buildVisualGuideModel(plan);
  const titles = model.devices.map((device) => device.title);

  assert.equal(new Set(titles).size, titles.length,
    `${name}: two devices share a title, so their cards are indistinguishable`);

  // Numbering appears only where it is needed to disambiguate.
  const labelCounts = new Map();
  for (const device of plan.devices) {
    labelCounts.set(device.beginner_label,
                    (labelCounts.get(device.beginner_label) ?? 0) + 1);
  }
  for (const [index, device] of plan.devices.entries()) {
    const title = titles[index];
    if (labelCounts.get(device.beginner_label) === 1) {
      assert.equal(title, device.beginner_label,
        `${name}: a unique device was needlessly numbered`);
    } else {
      assert.match(title, new RegExp(`^${
        device.beginner_label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\d+$`),
        `${name}: a repeated device was not numbered`);
    }
  }

  // Numbering is presentation only — it never becomes identity.
  assert.deepEqual(
    model.devices.map((device) => device.deviceId),
    plan.devices.map((device) => device.device_id));
  assert.deepEqual(
    model.devices.map((device) => device.instanceKey),
    plan.devices.map((device) => device.instance_key));
}

// The same names are used everywhere a device is mentioned, or the accessible
// list stops working as the diagram's fallback.
{
  const plan = PLANS.devkit30_onewire;
  const model = buildVisualGuideModel(plan);
  const titles = new Set(model.devices.map((device) => device.title));
  for (const net of model.nets) {
    for (const member of net.members) {
      assert.ok(titles.has(member.deviceName),
        `a shared net calls a device "${member.deviceName}", which no card does`);
    }
  }
  for (const bus of model.buses) {
    for (const memberName of bus.memberNames) {
      assert.ok(titles.has(memberName));
    }
  }
}

// ===========================================================================
// 3. The textual list carries the whole plan
// ===========================================================================

for (const name of names) {
  const plan = PLANS[name];
  const markup = renderToStaticMarkup(
    React.createElement(WiringGuide, { plan }));

  const listStart = markup.indexOf('class="wg-text-devices"');
  assert.ok(listStart > 0, `${name}: the accessible wiring list is missing`);
  const list = markup.slice(listStart);

  const model = buildVisualGuideModel(plan);
  for (const device of model.devices) {
    assert.ok(list.includes(device.title),
      `${name}: ${device.title} is missing from the accessible list`);
  }
  // One <li> per device in that list, before the shared section.
  const devicesList = list.slice(0, list.indexOf("wg-text-shared") + 1
    || undefined);
  assert.ok(countOf(devicesList, "<li>") >= plan.devices.length,
    `${name}: the accessible list is shorter than the plan`);

  // A branching rail says so in words, not only as an icon.
  for (const net of plan.shared_nets) {
    if (!net.distribution_required) continue;
    assert.ok(markup.includes("shared connection point")
      || markup.includes("Shared connection point"),
      `${name}: a branching rail is drawn but never explained`);
  }
}

// ===========================================================================
// 4. Shared power at maximum fanout
// ===========================================================================

{
  const plan = PLANS.devkit30_saturated;
  const model = buildVisualGuideModel(plan);
  const ground = model.nets.find((net) => net.kind === "ground");
  assert.ok(ground, "a saturated board still has a ground net");
  assert.equal(ground.fanout, ground.members.length);
  assert.equal(ground.fanout, plan.shared_nets.find(
    (net) => net.kind === "ground").fanout);
  assert.ok(ground.fanout >= 20,
    "the saturated fixture should exercise a large fanout");
  assert.equal(ground.distributionRequired, true);

  const markup = renderToStaticMarkup(
    React.createElement(WiringGuide, { plan }));
  // Every member of a twenty-way branch is named, so the branch is auditable
  // rather than a bundle of anonymous wires.
  for (const member of ground.members) {
    assert.ok(markup.includes(member.deviceName));
  }
  assert.ok(markup.includes(`branches to ${ground.fanout} wires`),
    "the fanout is stated as a number the user can count against");
}

// ===========================================================================
// 5. External-part multiplicity
// ===========================================================================

{
  const plan = PLANS.devkit30_onewire;
  const model = buildVisualGuideModel(plan);
  assert.equal(model.devices.length, 16);

  // One resistor per probe — never one drawn for all of them, which would
  // read as the OneWire multidrop bus this Alpha does not do.
  for (const device of model.devices) {
    assert.equal(device.parts.length, 1,
      `${device.title} does not have exactly one external part`);
  }
  const markup = renderToStaticMarkup(
    React.createElement(WiringGuide, { plan }));
  assert.equal(countOf(markup, 'class="wg-part"'), 16);
  assert.equal(countOf(markup, 'data-required="true"'), 16);

  // Each resistor is anchored to its OWN probe's pin.
  const pins = plan.devices.map((device) => device.external_parts[0]
    .endpoints.find((endpoint) => endpoint.kind === "sensor_terminal")
    .target.board_label);
  assert.equal(new Set(pins).size, 16, "resistors share an endpoint");
}

// ===========================================================================
// 6. Still no second electrical authority
// ===========================================================================

const modelCode = stripComments(
  await source("../src/features/wiringGuide/model.ts"));
const diagramCode = stripComments(
  await source("../src/features/wiringGuide/WiringDiagram.tsx"));
for (const code of [modelCode, diagramCode]) {
  for (const forbidden of [/standard_pinout/, /preferred_resources/,
                           /pin_map/, /\bGPIO\s*\d+/]) {
    assert.doesNotMatch(code, forbidden,
      "the guide must read the plan, never re-derive a pin");
  }
}
// Board geometry maps a printed LABEL to a coordinate. It never maps a GPIO
// number to one, which would be a pin authority wearing an artwork hat.
const geometryCode = stripComments(
  await source("../src/features/wiringGuide/boardGeometry.ts"));
assert.doesNotMatch(geometryCode, /gpio/i);

console.log("wiring guide stress contract OK");
