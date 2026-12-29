/**
 * WiringPlan — frontend contract.
 *
 * The frontend does not plan. This script's job is to prove that:
 *
 *   1. Types mirror the hub      no field exists here that the hub never sends
 *   2. No second authority       nothing rebuilds pins, buses or device ids
 *   3. Refusals are a union      every planner error code is representable
 *   4. Helpers read, never plan  they filter a plan; they do not produce one
 *   5. Config stays compatible   the existing ConfigPayload still works
 *
 * The plan payload itself is bound to the hub in
 * hub/tests/test_wiring_plan_api.py. A node script cannot import the Python
 * planner, so the value checks live on that side; the shape checks live here.
 *
 * There is deliberately no rendering under test. The WiringGuide is the next
 * pass, and a fixture-driven component now would fix a shape before anyone has
 * drawn the thing it is meant to feed.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = {
  location: { protocol: "http:", host: "localhost", origin: "http://localhost" },
};
const importModule = async (relativePath) => (await runnerImport(
  fileURLToPath(new URL(relativePath, import.meta.url)),
  { root },
)).module;
const source = async (path) => readFile(new URL(path, import.meta.url), "utf8");
/** Prose about a rejected design is not a use of it — judge the code. */
const stripComments = (text) => text
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

const wiring = await importModule("../src/api/wiringPlan.ts");
const apiSource = await source("../src/api/wiringPlan.ts");
const code = stripComments(apiSource);
const boardSource = await source("../src/api/boardProfiles.ts");
const configSource = await source("../src/api/nodeConfig.ts");

// ===========================================================================
// 1. The client talks to the real endpoints
// ===========================================================================

assert.equal(typeof wiring.previewWiringPlan, "function");
assert.equal(typeof wiring.getCurrentWiringPlan, "function");
assert.match(code, /`\/nodes\/\$\{nodeId\}\/wiring-plan`/);
assert.match(code, /`\/nodes\/\$\{nodeId\}\/wiring-plan\/current`/);

// ===========================================================================
// 2. Target kinds are the hub's five, and no more
// ===========================================================================

for (const kind of ["gpio", "shared_bus_line", "shared_net", "not_connected",
                    "module_local"]) {
  assert.match(code, new RegExp(`"${kind}"`), `target kind ${kind}`);
}

// A GPIO target carries the printed label, not only the number. On the 38-pin
// DevKit the pad printed "D2" is GPIO9 — a guide naming "pin 2" would be
// pointing at the SPI flash.
assert.match(code, /board_label: string/);
assert.match(code, /reference_layout/);

// Power and ground are ONE shape. Two would mean every consumer handling the
// same topology twice, and the one that got it wrong would be the diagram.
assert.doesNotMatch(code, /kind: "ground"/,
  "ground is a shared_net with net_kind, not a target kind of its own");
assert.doesNotMatch(code, /kind: "board_rail"/,
  "a power rail is a shared_net, not a target kind of its own");

// The branch is representable. Four sensors on a one-pin 3V3 header is not
// four connections to that pin.
assert.match(code, /distribution_required: boolean/);
assert.match(code, /fanout: number/);
assert.match(code, /board_pin_count: number/);

// ===========================================================================
// 3. No invented hardware truth
// ===========================================================================

// There is no confidence score anywhere in this contract. The METHOD is the
// provenance.
for (const invented of ["confidence", "score", "probability", "certainty"]) {
  assert.doesNotMatch(code, new RegExp(invented, "i"),
    `${invented} is not a fact anything measures`);
}

// The frontend states no pin, board or address of its own.
assert.doesNotMatch(code, /\bGPIO\s*\d/, "no literal GPIO in a frontend type");
assert.doesNotMatch(code, /0x[0-9A-Fa-f]{2}/, "no literal I2C address");
assert.doesNotMatch(code, /bp_devkit|bp_firebeetle|bp_esp32cam/,
  "no board id is branched on in the frontend");

// Address handling is modelled as what the runtime actually does, not as a
// field the config does not have.
assert.match(code, /"runtime_probed"/);
assert.match(code, /standard_address: string/);
assert.doesNotMatch(code, /\baddress: (string|number)\b/,
  "the device config has no address field; the plan must not invent one");

// ===========================================================================
// 4. Refusals are a closed union
// ===========================================================================

const PLANNER_ERROR_CODES = [
  "board_identity_required",
  "board_not_standard_plannable",
  "unknown_recipe",
  "recipe_version_mismatch",
  "recipe_not_standard_supported",
  "detected_only_not_detected",
  "invalid_recipe_contract",
  "invalid_match_provenance",
  "custom_hardware_requires_pro",
  "recipe_compatibility_conflict",
  "i2c_address_conflict",
  "resource_unavailable",
  "resource_exhausted",
  "duplicate_instance_key",
  "invalid_operational_setting",
  "empty_plan_request",
  "config_projection_invalid",
];
for (const errorCode of PLANNER_ERROR_CODES) {
  assert.match(code, new RegExp(`"${errorCode}"`), `error code ${errorCode}`);
}

// Absence has three meanings and they need different words on screen.
for (const status of ["present", "legacy_config_without_wiring_plan",
                      "no_applied_config"]) {
  assert.match(code, new RegExp(`"${status}"`), `current-plan status ${status}`);
}

// ===========================================================================
// 5. Helpers read a plan; they never build one
// ===========================================================================

const plan = {
  plan_schema_version: 1,
  planner_version: 1,
  planner_mode: "standard",
  node_id: "n1",
  board: {
    board_profile_id: "bp_x", board_identity_source: "reported",
    display_name: "Board", reference_layout: "Reference",
  },
  devices: [{
    instance_key: "air", device_id: "air_1",
    recipe_id: "air_x", recipe_version: 1, device_type: "bme280",
    display_name: "", beginner_label: "", interface: "i2c",
    match_provenance: {
      recipe_id: "air_x", recipe_version: 1,
      match_method: "auto_detected", match_evidence: { kind: "i2c_chip_id" },
    },
    provides: [],
    resolved_terminals: [
      { terminal: "SDA", alt_labels: [], role: "bus_data", binding: "i2c_sda",
        required: true, note: null,
        target: { kind: "shared_bus_line", bus_id: "i2c_0", line: "sda",
                  gpio: 21, board_label: "D21" } },
      { terminal: "VCC", alt_labels: [], role: "power", binding: "supply",
        required: true, note: null,
        target: { kind: "shared_net", net_id: "3v3", net_kind: "power",
                  board_rail: "3v3", board_labels: ["3V3"] } },
      { terminal: "SDO", alt_labels: [], role: "address_select",
        binding: "not_connected", required: false, note: null,
        target: { kind: "not_connected", reason: "standard_default" } },
      { terminal: "BNC", alt_labels: [], role: "signal",
        binding: "module_local", required: false, note: null,
        target: { kind: "module_local", reason: "electrode_attachment" } },
    ],
    external_parts: [],
  }],
  shared_buses: [],
  shared_nets: [
    { net_id: "3v3", kind: "power", board_rail: "3v3", board_labels: ["3V3"],
      board_pin_count: 1, members: [], fanout: 4, distribution_required: true },
    { net_id: "gnd", kind: "ground", board_rail: "gnd", board_labels: ["GND"],
      board_pin_count: 2, members: [], fanout: 1, distribution_required: false },
  ],
  config_devices: {},
  config_intervals: {},
  planner_facts: [],
};

// A wiring step is something the user physically connects. The unconnected and
// module-local pads stay in the document — the guide still has to account for
// them — but they are not steps.
const steps = wiring.wiringSteps(plan.devices[0]);
assert.deepEqual(steps.map((entry) => entry.terminal), ["SDA", "VCC"]);

assert.ok(wiring.isBusLineTarget(plan.devices[0].resolved_terminals[0].target));
assert.ok(!wiring.isGpioTarget(plan.devices[0].resolved_terminals[0].target));

const branching = wiring.netsNeedingDistribution(plan);
assert.deepEqual(branching.map((net) => net.net_id), ["3v3"]);

// Nothing here allocates. A helper that returned a pin would be the frontend
// planning.
assert.doesNotMatch(code, /preferred_resources/,
  "candidate ordering is the hub's; the frontend must not reorder pins");
assert.doesNotMatch(code, /function allocate|function assign|function choose/,
  "the frontend allocates nothing");

// ===========================================================================
// 6. Board and config contracts stay compatible
// ===========================================================================

// The board says whether it can be planned at all, so a UI does not have to
// POST a plan request to find out.
assert.match(boardSource, /standard_planning: StandardPlanning \| null/);
assert.match(boardSource, /internal_pull: boolean/);
// The pre-planner device→pin table is gone from board truth entirely — not
// deprecated-but-served. One automatic pin authority means one, and a type the
// client still declares is an invitation to read it again.
assert.doesNotMatch(boardSource, /standard_pinout|StandardPinoutEntry/);

// The planner-driven apply rides the EXISTING config endpoint. A separate
// "apply wiring" call would be a second config lifecycle.
assert.match(configSource, /wiring_request\?: WiringPlanRequest/);
assert.match(configSource, /wiring_plan/);
assert.doesNotMatch(stripComments(configSource), /wiring-plan\/apply/,
  "there is no separate wiring apply endpoint");

// The device payload type is unchanged for the legacy manual path.
assert.match(configSource, /devices: Record</);
assert.match(configSource, /intervals: Record<string, number>/);

console.log("Wiring plan contract checks passed.");
