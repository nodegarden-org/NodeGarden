import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
  requestAnimationFrame: (callback) => callback(),
};
globalThis.requestAnimationFrame = (callback) => callback();
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)), { root },
)).module;
const source = async (relativePath) => readFile(new URL(relativePath, import.meta.url), "utf8");

const { buildVisualGuideModel, walkthroughDeviceKeys } = await importModule("../src/features/wiringGuide/model.ts");
const { BOARD_ARTWORKS, boardAnchor } = await importModule("../src/features/wiringGuide/boardGeometry.ts");
const { WiringGuide } = await importModule("../src/features/wiringGuide/WiringGuide.tsx");

const gpio = (number, label) => ({ kind: "gpio", gpio: number, board_label: label, role: "digital" });
const netTarget = (id, kind, label) => ({ kind: "shared_net", net_id: id, net_kind: kind, board_rail: id, board_labels: [label] });
const busTarget = (line, number, label) => ({ kind: "shared_bus_line", bus_id: "i2c_0", line, gpio: number, board_label: label });
const terminal = (name, target, required = true, alt = []) => ({ terminal: name, alt_labels: alt, role: "signal", binding: name.toLowerCase(), required, note: null, target });
const baseDevice = (overrides) => ({
  instance_key: overrides.instance_key,
  device_id: overrides.device_id,
  recipe_id: overrides.recipe_id,
  recipe_version: 1,
  device_type: overrides.device_type,
  display_name: overrides.title,
  beginner_label: overrides.title,
  interface: "test",
  match_provenance: { recipe_id: overrides.recipe_id, recipe_version: 1, match_method: "visual_match", match_evidence: {} },
  provides: [{ measurement: "test_measurement", output: null, measurement_id: overrides.device_id }],
  resolved_terminals: overrides.terminals,
  external_parts: overrides.parts ?? [],
});

const bme = baseDevice({
  instance_key: "air#1", device_id: "air_1", recipe_id: "air_bme280_compatible", device_type: "bme280", title: "Air climate sensor",
  terminals: [terminal("VCC", netTarget("3v3", "power", "3V3"), true, ["VIN"]), terminal("GND", netTarget("gnd", "ground", "GND")), terminal("SDA", busTarget("sda", 21, "D21")), terminal("SCL", busTarget("scl", 22, "D22")), terminal("SDO", { kind: "not_connected", reason: "standard_default" }, false), terminal("CSB", { kind: "not_connected", reason: "standard_default" }, false)],
});
const light = baseDevice({
  instance_key: "light#1", device_id: "light_1", recipe_id: "light_bh1750_compatible", device_type: "bh1750", title: "Light sensor",
  terminals: [terminal("VCC", netTarget("3v3", "power", "3V3")), terminal("GND", netTarget("gnd", "ground", "GND")), terminal("SDA", busTarget("sda", 21, "D21")), terminal("SCL", busTarget("scl", 22, "D22")), terminal("ADDR", { kind: "not_connected", reason: "standard_default" }, false)],
});
const water = baseDevice({
  instance_key: "water#1", device_id: "water_temp_1", recipe_id: "water_temp_ds18b20_3wire", device_type: "ds18b20", title: "Waterproof temperature probe",
  terminals: [terminal("VDD", netTarget("3v3", "power", "3V3"), true, ["RED"]), terminal("GND", netTarget("gnd", "ground", "GND"), true, ["BLACK"]), terminal("DQ", gpio(4, "D4"), true, ["DATA", "YELLOW", "WHITE"])],
  parts: [{
    part_id: "pullup_4k7", description: "4.7 kΩ resistor", required: true, placement_note: "between_data_and_supply",
    endpoints: [
      { kind: "sensor_terminal", instance_key: "water#1", device_id: "water_temp_1", terminal: "DQ", target: gpio(4, "D4") },
      { kind: "shared_net", net_id: "3v3", net_kind: "power", board_rail: "3v3", board_labels: ["3V3"] },
    ],
  }],
});
const ph = baseDevice({
  instance_key: "ph#1", device_id: "ph_1", recipe_id: "ph_gravity_v2_compatible", device_type: "analog_ph", title: "pH probe",
  terminals: [terminal("+", netTarget("3v3", "power", "3V3")), terminal("-", netTarget("gnd", "ground", "GND")), terminal("A", gpio(34, "D34")), terminal("BNC", { kind: "module_local", reason: "electrode_attachment" })],
});

const devices = [bme, light, water, ph];
const net = (id, kind, label, members, boardPinCount) => ({
  net_id: id, kind, board_rail: id, board_labels: [label], board_pin_count: boardPinCount,
  members, fanout: members.length, distribution_required: members.length > boardPinCount,
});
const PLAN = {
  plan_schema_version: 1, planner_version: 1, planner_mode: "standard", node_id: "n1",
  board: { board_profile_id: "bp_devkit30", board_identity_source: "reported", display_name: "ESP32 DevKit 30-pin", reference_layout: "DOIT ESP32 DEVKIT V1 (30-pin)" },
  devices,
  shared_buses: [{ bus_id: "i2c_0", kind: "i2c", lines: { sda: { gpio: 21, board_label: "D21" }, scl: { gpio: 22, board_label: "D22" } }, members: [{ instance_key: "air#1", device_id: "air_1", standard_address: "0x76", candidate_addresses: ["0x76", "0x77"], address_mode: "runtime_probed" }, { instance_key: "light#1", device_id: "light_1", standard_address: "0x23", candidate_addresses: ["0x23", "0x5c"], address_mode: "runtime_probed" }] }],
  shared_nets: [
    net("3v3", "power", "3V3", devices.map((device) => ({ instance_key: device.instance_key, device_id: device.device_id, terminal: device === water ? "VDD" : device === ph ? "+" : "VCC" })), 1),
    net("gnd", "ground", "GND", devices.map((device) => ({ instance_key: device.instance_key, device_id: device.device_id, terminal: device === ph ? "-" : "GND" })), 2),
  ],
  config_devices: { deliberately: { type: "must_not_be_read", pin: 99, rom: null } },
  config_intervals: {}, planner_facts: [],
};

function deepFreeze(value) {
  if (value && typeof value === "object" && !Object.isFrozen(value)) {
    Object.freeze(value);
    Object.values(value).forEach(deepFreeze);
  }
  return value;
}

deepFreeze(PLAN);
const model = buildVisualGuideModel(PLAN);
assert.deepEqual(walkthroughDeviceKeys(model), ["air#1", "light#1", "water#1", "ph#1"], "walkthrough follows stable physical plan order");
assert.equal(model.buses.length, 1, "two I2C modules form one visual shared connection");
assert.deepEqual(model.buses[0].memberNames, ["Air climate sensor", "Light sensor"]);
assert.equal(model.nets.find((entry) => entry.netId === "3v3").distributionRequired, true);
assert.equal(model.devices.find((entry) => entry.deviceId === "water_temp_1").parts[0].instruction, "Add the 4.7 kΩ resistor between DQ and 3V3.");
assert.equal(model.devices.find((entry) => entry.deviceId === "air_1").terminals.find((entry) => entry.terminal === "SDO").instruction, "Leave SDO unconnected.");
assert.equal(model.devices.find((entry) => entry.deviceId === "ph_1").terminals.find((entry) => entry.terminal === "BNC").instruction, "Attach the probe to BNC on this module.");
const dq = model.devices.find((entry) => entry.deviceId === "water_temp_1").terminals.find((entry) => entry.terminal === "DQ");
assert.equal(dq.targetLabel, "D4", "printed label is primary");
assert.equal(dq.technicalLabel, "GPIO4", "raw GPIO is secondary detail only");
assert.equal(JSON.stringify(PLAN).includes("VisualGuideModel"), false, "the frozen plan was not decorated or mutated");

const coverage = {
  "DOIT ESP32 DEVKIT V1 (30-pin)": ["D21", "D22", "D34", "D35", "D4", "D13", "3V3", "GND"],
  "Espressif ESP32-DevKitC V4 (38-pin)": ["IO21", "IO22", "IO34", "IO35", "IO4", "IO13", "3V3", "GND"],
  "DFRobot FireBeetle 2 ESP32-E (DFR0654)": ["A2", "A3", "D12", "D7", "SDA", "SCL", "3V3", "GND"],
};
for (const [layout, labels] of Object.entries(coverage)) {
  assert.ok(BOARD_ARTWORKS[layout], `${layout} has canonical art`);
  for (const label of labels) assert.ok(boardAnchor(layout, label), `${layout} has a geometry anchor for ${label}`);
}

const markup = renderToStaticMarkup(React.createElement(WiringGuide, { plan: PLAN }));
assert.equal((markup.match(/class="wg-diagram"/g) ?? []).length, 1, "Full Plan mounts one diagram renderer");
assert.match(markup, /Complete finished setup/);
assert.match(markup, /Walk me through it/);
assert.match(markup, /4\.7 kΩ resistor/);
assert.match(markup, /between DQ and 3V3/);
assert.match(markup, /Leave SDO unconnected/);
assert.match(markup, /Attach the probe to BNC/);
assert.match(markup, /Shared connection point/);
assert.match(markup, /Air climate sensor and Light sensor share D21 and D22/);
assert.doesNotMatch(markup, /must_not_be_read|"config_devices"/, "renderer does not expose config projection or backend JSON");

const guideFiles = ["model.ts", "WiringDiagram.tsx", "WiringGuide.tsx", "BoardArtwork.tsx", "boardGeometry.ts", "SensorArtwork.tsx"];
const guideSource = (await Promise.all(guideFiles.map((name) => source(`../src/features/wiringGuide/${name}`)))).join("\n");
for (const forbidden of ["standard_pinout", "preferred_resources", "pin_map", "configBuilder", "BoardProfile"]) {
  assert.doesNotMatch(guideSource, new RegExp(forbidden), `guide source does not read ${forbidden}`);
}
assert.doesNotMatch(guideSource, /config_devices\s*[.[]/, "production renderer never reads config_devices");
assert.doesNotMatch(guideSource, /\.gpio\s*=/, "production renderer never writes gpio");
assert.doesNotMatch(guideSource, /resolved_terminals\s*=/, "production renderer never rewrites resolved terminals");
assert.doesNotMatch(guideSource, /shared_buses\s*=/, "production renderer never rewrites shared buses");
assert.equal((guideSource.match(/function WiringDiagram/g) ?? []).length, 1, "Full and walkthrough have one renderer implementation");
assert.doesNotMatch(guideSource, /WalkthroughDiagram/, "no second walkthrough topology exists");

const hookSource = await source("../src/hooks/useWiringPlan.ts");
const wizardSource = await source("../src/features/onboarding/hardware/setupPlan.ts");
assert.match(hookSource, /preview\(nodeId, boardContextKey, requestKey/, "preview cache identity includes the server-resolved board");
assert.match(wizardSource, /board_profile_id[\s\S]{0,120}board_identity_source/, "board identity changes refresh the plan rather than patching it locally");

console.log("Visual wiring guide semantic and authority-boundary checks passed.");
