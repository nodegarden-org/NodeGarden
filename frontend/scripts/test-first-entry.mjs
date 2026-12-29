import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const load = async path => (await runnerImport(fileURLToPath(new URL("../src/" + path, import.meta.url)))).module;
const { getSetupState } = await load("api/setupState.ts");
const { installable, installKey, pathOptions, sameDiscovery, serialSupport } = await load("features/onboarding/connection.ts");

const blank = { first_run_completed_at: null, has_gardens: false, has_provisioned_nodes: false, show_first_run: true };
const oldNavigator = Object.getOwnPropertyDescriptor(globalThis, "navigator");
const oldFetch = globalThis.fetch;
const oldWindow = globalThis.window;
try {
  globalThis.window = { location: { origin: "http://hub.invalid" }, isSecureContext: false };
  const browser = {};
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: browser });
  assert.equal(serialSupport(), "insecure_context");
  globalThis.window.isSecureContext = true;
  assert.equal(serialSupport(), "unsupported");
  browser.serial = { requestPort: () => assert.fail("no automatic port chooser") };
  assert.equal(serialSupport(), "supported");

  let response;
  const requests = [];
  globalThis.fetch = async (url, options) => {
    requests.push([String(url), options.method]);
    return Response.json(response);
  };
  for (const existing of [{ has_gardens: true }, { has_provisioned_nodes: true }, { first_run_completed_at: "2026-01-01T01:02:03Z" }]) {
    response = { ...blank, ...existing, show_first_run: false };
    assert.deepEqual(await getSetupState(), response);
    response.show_first_run = true;
    await assert.rejects(getSetupState());
  }
  response = blank;
  assert.deepEqual(await getSetupState(), blank);
  for (const invalid of [null, {}, { show_first_run: true }, { ...blank, has_gardens: null }, { ...blank, show_first_run: false }]) {
    response = invalid;
    await assert.rejects(getSetupState());
  }
  for (const request of requests) assert.deepEqual(request, ["http://hub.invalid/api/setup-state", "GET"]);
} finally {
  globalThis.fetch = oldFetch;
  if (oldNavigator) Object.defineProperty(globalThis, "navigator", oldNavigator);
  else delete globalThis.navigator;
  if (oldWindow) globalThis.window = oldWindow;
  else delete globalThis.window;
}

const port = { port: "/dev/fixture0", serial: "one", description: "Test serial" };
const profile = { board_profile_id: "bp_devkit30", firmware_target: "generic" };
const context = {
  firmware_version: "1.0.0", firmware_build_hash: "first", hub_address: "hub.invalid",
  hub_usb_devices: [port],
  board_profiles: [profile, { ...profile, board_profile_id: "bp_esp32cam", firmware_target: "camera" },
    { ...profile, board_profile_id: "unknown" }],
  firmware_targets: [{ target_id: "generic", available: true }, { target_id: "camera", available: false }],
};
assert.deepEqual(installable(context), [profile]);
const options = pathOptions(context, "insecure_context", 1);
assert.deepEqual(options.map(o => [o.id, o.available, o.recommended]), [
  ["hub_usb", true, true], ["browser_usb", false, false], ["running", true, false],
]);
assert.equal(pathOptions(undefined, "supported", null).some(o => o.recommended), false);
assert.equal(pathOptions({ ...context, firmware_targets: [] }, "supported", 1).find(o => o.recommended).id, "running");
assert.equal(pathOptions({ ...context, hub_usb_devices: [] }, "supported", 0).find(o => o.recommended).id, "browser_usb");
const key = (changes = {}) => installKey({ ...context, ...changes }, profile.board_profile_id, port.port);
assert.ok(key());
assert.equal(key({ hub_usb_devices: [] }), null);
assert.equal(key({ hub_usb_devices: [port, port] }), null);
assert.equal(key({ board_profiles: [profile, profile] }), null);
assert.equal(key({ firmware_targets: [] }), null);
assert.equal(key({ firmware_build_hash: null }), null);
assert.notEqual(key(), key({ firmware_build_hash: "second" }));
assert.notEqual(key(), key({ hub_usb_devices: [{ ...port, serial: "replacement" }] }));
assert.equal(installKey(context, "bp_esp32cam"), null);

const first = { node_id: "a1b2c3", registration_id: "registration", board_profile_id: "bp_devkit30",
  board_identity_source: "reported", provisioning_state: "discovered" };
const another = { ...first, node_id: "a1b2c4", registration_id: "another" };
assert.equal(sameDiscovery(first, [another, first], first), true);
assert.equal(sameDiscovery(first, [another], first), false);
assert.equal(sameDiscovery(first, [first, { ...first, node_id: "A1B2C3" }], first), false);
for (const change of [{ node_id: "" }, { registration_id: null }, { registration_id: "replacement" },
  { board_profile_id: "bp_devkit38" }, { board_identity_source: "manual" }, { provisioning_state: "provisioned" }]) {
  const changed = { ...first, ...change };
  assert.equal(sameDiscovery(first, [first], changed), false);
  assert.equal(sameDiscovery(first, [changed], first), false);
}
console.log("First entry: read-only setup status, USB availability, consent identity and discovery checks passed.");

// A direct setup fragment requires a deliberate handoff, independent of Hub state.
const { examplePage } = await load("features/explore/exampleNavigation.ts");
for (const path of ["/start", "/setup/review", "/onboarding?garden_id=terrace"]) {
  assert.deepEqual(examplePage("#" + path), { kind: "guard", destination: "start" });
}
assert.deepEqual(examplePage("#/bootstrap"), { kind: "guard", destination: "hub" });
assert.deepEqual(examplePage("#/"), { kind: "home" });
