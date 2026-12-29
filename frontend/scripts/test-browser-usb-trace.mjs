// #46: drive both production entry points through esptool-js, including
// compression, command framing, SLIP, ACK/error handling and disconnect.
// Only the UI hooks, hub, chip handshake and serial device are simulated.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { getEventListeners } from "node:events";
import { inflateSync } from "node:zlib";
import { QueryCache, MutationCache } from "@tanstack/react-query";
import { runnerImport } from "vite";

const board = "bp_devkit30";
const context = {
  firmware_version: "1.0.0", firmware_build_hash: "test-build", hub_address: "hub.invalid",
  board_profiles: [{ board_profile_id: board, firmware_target: "esp32" }],
  firmware_targets: [{ target_id: "esp32", available: true }],
  hub_usb_devices: [{ port: "test-port" }],
};
const ssid = "test-network-" + randomUUID().slice(0, 8);
const password = "test-wifi-" + randomUUID();
const nvs = Buffer.alloc(0x5000, 0xff);
nvs.write([ssid, password, "test-mqtt-" + randomUUID()].join("\0"));
const artifact = Uint8Array.of(1, 2, 3, 4);
const sha256 = createHash("sha256").update(artifact).digest("hex");
const plan = {
  board_profile_id: board, target_id: "esp32", chip: "esp32", erase_before_write: true,
  flash_size: "4MB", flash_mode: "dio", flash_freq: "40m",
  steps: [
    ...["bootloader", "partition_table", "ota_data_initial", "application"].map((role, i) => ({
      role, origin: "static", offset: [0x1000, 0x8000, 0xe000, 0x10000][i],
      size: artifact.length, sha256, url: "/api/flash/" + role + "?sha256=" + sha256,
    })),
    { role: "nvs", origin: "generated", offset: 0x9000, size: nvs.length },
  ],
};

// Shallow render the route components and retain the flash component's
// state across callbacks. No test-only exports or switches in production.
let search, cursor, slots, cleanup;
globalThis.usbHooks = {
  useSearchParams: () => [new URLSearchParams(search)],
  useFlashContext: () => ({ data: context, isSuccess: true, isFetchedAfterMount: true }),
  useFleet: () => ({}),
  useOtaRead: () => ({ live: true, status: { nodes: [{ node_id: "abc123" }] } }),
  useState(initial) {
    const i = cursor++;
    if (!(i in slots)) slots[i] = initial;
    return [slots[i], value => { slots[i] = value; }];
  },
  useRef(initial) { return slots[cursor++] ??= { current: initial }; },
  useCallback: fn => fn,
  useEffect(fn) { cleanup ??= fn(); },
};
const { module: { Onboarding, UsbInstall, WebSerialFlash, HubDirectFlash, ESPLoader } } =
  await runnerImport("virtual:usb", {
    environments: { inline: { resolve: { noExternal: ["esptool-js"] } } },
    plugins: [{
      name: "usb-fixtures", enforce: "pre",
      transform(code, id) {
        if (id.endsWith("/WebSerialFlash.tsx")) return code.replace('from "react"', 'from "virtual:hooks"');
        if (/\/(OnboardingPage|UsbInstall)\.tsx$/.test(id)) {
          return code.replace('from "react-router-dom"', 'from "virtual:hooks"');
        }
      },
      resolveId(id) {
        if (id === "virtual:usb") return "\0usb.js";
        if (id.endsWith(".css")) return "\0style.js";
        if (id === "virtual:hooks" || /\/(useFirmware|useFleet|firmwareMemory)$/.test(id)) return "\0hooks.js";
      },
      load(id) {
        if (id === "\0style.js") return "export default {}";
        if (id === "\0hooks.js") return "export const { " + Object.keys(globalThis.usbHooks).join(",") + " } = globalThis.usbHooks";
        if (id === "\0usb.js") return `
          export { default as Onboarding } from "/src/features/onboarding/OnboardingPage";
          export { UsbInstall } from "/src/features/firmware/UsbInstall";
          export { WebSerialFlash } from "/src/features/firmware/WebSerialFlash";
          export { HubDirectFlash } from "/src/features/firmware/HubDirectFlash";
          export { ESPLoader } from "esptool-js";`;
      },
    }],
  });

function elements(node) {
  if (Array.isArray(node)) return node.flatMap(elements);
  return node?.props ? [node, ...elements(node.props.children)] : [];
}

const problems = new Set();
const blocked = () => { problems.add("storage or diagnostic export"); };
const storage = new Proxy({ setItem: blocked }, { set: () => { blocked(); return true; } });
globalThis.window = globalThis;
Object.assign(globalThis, {
  location: new URL("https://hub.invalid"), isSecureContext: true,
  localStorage: storage, sessionStorage: storage, indexedDB: { open: blocked },
  caches: { open: blocked }, showSaveFilePicker: blocked,
});
// This path posts directly. Neither the request nor the generated image
// belongs in a query or mutation cache.
QueryCache.prototype.add = MutationCache.prototype.add = blocked;
URL.createObjectURL = blocked;
navigator.clipboard = { write: blocked, writeText: blocked };
const serial = navigator.serial = new EventTarget();

search = "path=hub_usb";
const hub = Onboarding();
const direct = elements(hub.type(hub.props));
assert.ok(direct.some(e => e.type === HubDirectFlash && !e.props.reinstallNodeId));
assert.ok(!direct.some(e => e.type === WebSerialFlash));
search = "reinstall_node=abc123";
const repair = elements(UsbInstall());
assert.ok(!repair.some(e => e.type === WebSerialFlash));
const reinstall = repair.find(e => e.type.name === "Reinstall");
const target = reinstall.type(reinstall.props);
assert.equal(target.type, HubDirectFlash);
assert.equal(target.props.reinstallNodeId, "abc123");

search = "path=browser_usb";
const install = Onboarding();
const onboarding = elements(install.type(install.props)).find(e => e.type === WebSerialFlash);
search = "";
const firmware = elements(UsbInstall());
assert.ok(firmware.some(e => e.type === HubDirectFlash));
const browser = firmware.find(e => e.type === WebSerialFlash);
assert.equal(onboarding.props.discover, "/onboarding?path=running");
assert.equal(browser.props.discover, undefined);

// Permit only the library's non-payload metadata. Even compressed dumps,
// structured logs and errors must fail without printing their contents.
const sizeTrace = /^TRACE [\d.]+ Flash size (string 4MB|in bytes 4194304)$/;
const allowed = [
  sizeTrace,
  /^(esptool\.js|Serial port |Leaving\.\.\.)$/,
  /^Erasing flash \(this may take a while\)\.\.\.$/,
  /^Chip erase completed successfully in [\d.]+s$/,
  /^Compressed \d+ bytes to \d+\.\.\.$/,
  /^Writing at 0x[\da-f]+\.\.\. \(\d+%\)$/,
  /^Wrote \d+ bytes \(\d+ compressed\) at 0x[\da-f]+ in [\d.]+ seconds\.$/,
];
const output = console;
globalThis.console = new Proxy({}, { get: () => (...args) => {
  if (args.length !== 1 || typeof args[0] !== "string" || !allowed.some(pattern => pattern.test(args[0]))) {
    problems.add("console");
  }
} });

async function exercise(entry, scenario) {
  slots = [];
  cleanup = undefined;
  let loader, requested = 0, posted = 0, received = 0, closed = 0, frames = 0;
  let progress = false;
  const render = () => { cursor = 0; return elements(entry.type(entry.props)).map(e => e.props); };
  const button = label => render().find(p => p.children === label);
  const port = {
    getInfo: () => ({}),
    close() { closed++; },
    writable: new WritableStream({ write(frame) {
      // One compressed block per synthetic image. Decode the SLIP packet
      // after its command and data headers to prove NVS reached the writer.
      frames++;
      const op = frame[2];
      let status = 0;
      if (op === loader.ESP_FLASH_DEFL_DATA) {
        const packet = Buffer.from(frame).toString("latin1").slice(1, -1)
          .replaceAll("\xdb\xdc", "\xc0").replaceAll("\xdb\xdd", "\xdb");
        if (inflateSync(Buffer.from(packet.slice(24), "latin1")).equals(nvs)) {
          received++;
          progress = render().some(p => p.className === "fp-progress-msg" &&
            p.children === "Writing firmware and provisioning... 0%");
          if (scenario === "failure") status = 1;
        }
      }
      loader.transport.buffer = Uint8Array.of(0xc0, 1, op, 2, 0, 0, 0, 0, 0, status, 0, 0xc0);
    } }),
  };
  serial.requestPort = async () => {
    requested++;
    if (scenario === "cancel") throw new Error("No port selected");
    return port;
  };
  serial.getPorts = async () => scenario === "revoked" ? [] : [port];
  ESPLoader.prototype.main = async function () {
    loader = this;
    this.chip = { CHIP_NAME: "ESP32" };
    this.IS_STUB = true;
    if (this.transport.tracing !== false) problems.add("transport tracing enabled");
  };
  globalThis.fetch = async (url, { method, body }) => {
    const path = url.origin === location.origin && url.pathname + url.search;
    if (method === "GET") {
      if (path === "/api/flash") return Response.json(context);
      if (path === "/api/flash/plan?board_profile_id=" + board) return Response.json(plan);
      if (plan.steps.some(s => s.url === path)) return new Response(artifact);
    }
    if (method === "POST" && path === "/api/flash/nvs-image") {
      const request = JSON.parse(body);
      if (request.wifi_password === password && request.wifi_ssid === ssid && request.board_profile_id === board) posted++;
      return new Response(nvs, { headers: { "Cache-Control": "no-store" } });
    }
    problems.add("unexpected request");
    throw new Error("Unexpected request");
  };

  await button("Connect to ESP32").onClick();
  assert.equal(requested, 1);
  if (scenario === "cancel") {
    assert.ok(!loader && !posted && button("Connect to ESP32"));
    cleanup();
    assert.equal(getEventListeners(serial, "disconnect").length, 0);
    return;
  }
  assert.ok(render().some(p => p.className === "fp-status fp-status--ok"));
  if (entry === onboarding) render().find(p => p.onInstall).select(board);
  else render().find(p => p["aria-label"] === "Board Profile").onChange({ target: { value: board } });
  for (const [id, value] of [["serial-ssid", ssid], ["serial-password", password]]) {
    render().find(p => p.id === id).onChange({ target: { value } });
  }
  if (entry === onboarding) {
    const confirm = render().find(p => p.onInstall);
    assert.ok(confirm.canFlash);
    await confirm.onInstall();
  } else {
    const confirm = button("Erase & install NodeGarden");
    assert.ok(!confirm.disabled);
    await confirm.onClick();
  }
  assert.equal(posted, 1);
  if (scenario === "revoked") {
    assert.equal(frames, 0);
  } else {
    assert.equal(received, 1);
    assert.ok(progress);
  }
  if (scenario === "success") {
    assert.ok(render().some(p => p.className === "fp-progress-msg" && p.children.startsWith("Flash complete!")));
    assert.ok(render().some(p => p.className === "fp-progress-pct" && p.children.join("") === "100%"));
    await button("Flash Another").onClick();
  } else {
    const message = scenario === "revoked"
      ? "USB access changed. Reconnect and confirm this board again."
      : "Failed to write compressed data to flash after seq 0 failed with status 1,0";
    assert.ok(render().some(p => p.className === "fp-error" && p.children === message));
    await button("Try Again").onClick();
  }
  assert.ok(button("Connect to ESP32"));
  cleanup();
  assert.equal(getEventListeners(serial, "disconnect").length, 0);
  assert.equal(closed, 1);
  assert.equal(port.writable.locked, false);
  if (loader.transport.traceLog.split("\n").some(line => line && !sizeTrace.test(line))) problems.add("retained trace");
}

for (const entry of [onboarding, browser]) {
  for (const scenario of ["success", "failure", "cancel", "revoked"]) {
    await exercise(entry, scenario);
    output.log(entry === onboarding ? "onboarding" : "firmware", scenario, "checked");
  }
}
globalThis.console = output;
assert.equal(problems.size, 0, [...problems].join(", "));
console.log("Browser USB: both routes, synthetic NVS, trace protection, error, cancellation, cleanup and hub routing passed.");
