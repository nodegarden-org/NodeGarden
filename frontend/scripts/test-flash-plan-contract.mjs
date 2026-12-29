/**
 * Flash plan contract — Web Serial must execute the hub's plan.
 *
 * The defect this guards: a flash path that erases the whole chip and then
 * writes only the application and the provisioning image. An erased ESP32 has
 * no bootloader and no partition table, so such a node never boots. The hub
 * publishes one canonical plan; every executor writes all of it.
 *
 * Frontend-side that means: no offset constants here, no hand-built file list,
 * and the erase decision taken from the plan rather than assumed.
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

const firmwareApi = await importModule("../src/api/firmware.ts");
const webSerial = await source("../src/features/firmware/WebSerialFlash.tsx");
// Web Serial fetches and verifies the plan's artifacts through this module
// before the erase (issue #48, R4 F1).
const flashArtifacts = await source("../src/features/firmware/flashArtifacts.ts");
const hubDirect = await source("../src/features/firmware/HubDirectFlash.tsx");
const firmwareApiSource = await source("../src/api/firmware.ts");

// ---------------------------------------------------------------------------
// The plan is fetched, not assembled
// ---------------------------------------------------------------------------

assert.equal(typeof firmwareApi.getFlashPlan, "function",
  "the frontend must be able to fetch the hub's canonical flash plan");
assert.equal(typeof firmwareApi.downloadFlashArtifact, "function",
  "plan steps must be fetchable by the URL the plan reports");

assert.match(webSerial, /getFlashPlan\(/,
  "Web Serial must resolve the hub's flash plan before flashing");
assert.match(webSerial, /prepareFlashImages\(plan,/,
  "Web Serial must write the images prepared from the hub's plan");
assert.match(flashArtifacts, /for \(const step of plan\.steps\)/,
  "Web Serial must iterate the plan's steps rather than a hand-built list");
assert.match(flashArtifacts, /address: step\.offset/,
  "every static write must take its offset from the plan");
assert.match(flashArtifacts, /address: nvsStep\.offset/,
  "the provisioning image's offset comes from the plan too");

// ---------------------------------------------------------------------------
// No client-side offsets (§7)
// ---------------------------------------------------------------------------

for (const [name, text] of [["WebSerialFlash.tsx", webSerial],
                            ["flashArtifacts.ts", flashArtifacts],
                            ["HubDirectFlash.tsx", hubDirect]]) {
  for (const magic of [/0x1000\b/, /0x8000\b/, /0x9000\b/, /0xe000\b/i,
                       /0x10000\b/]) {
    assert.doesNotMatch(text, magic,
      `${name} hardcodes a flash offset; offsets come from the hub's plan`);
  }
}

assert.doesNotMatch(webSerial, /context\.app_partition_offset/,
  "the application offset now comes from the plan, not the flash context");
assert.doesNotMatch(webSerial, /context\.nvs_partition_offset/,
  "the provisioning offset now comes from the plan, not the flash context");

// ---------------------------------------------------------------------------
// Factory semantics: a full erase writes a complete chip (§24, §43)
// ---------------------------------------------------------------------------

assert.match(webSerial, /eraseAll: plan\.erase_before_write/,
  "Web Serial must take the erase decision from the plan, so it can never " +
  "erase a chip it is only going to half-write");
assert.doesNotMatch(webSerial, /eraseAll: false/,
  "a fixed eraseAll:false would silently rely on boot artifacts that a " +
  "factory flash is supposed to replace");

// Both static artifacts and the generated image must be in hand before the
// write begins — a fetch failure after the erase strands the node.
const flashBody = webSerial.slice(webSerial.indexOf("const handleFlash"));
const fetchIndex = flashBody.indexOf("downloadFlashArtifact");
const nvsIndex = flashBody.indexOf("downloadNvsImage");
const writeIndex = flashBody.indexOf("loader.writeFlash");
assert.ok(fetchIndex > -1 && nvsIndex > -1 && writeIndex > -1,
  "Web Serial must fetch artifacts, build the config, then write");
assert.ok(fetchIndex < writeIndex && nvsIndex < writeIndex,
  "every artifact must be fetched before the erase-and-write starts");

// ---------------------------------------------------------------------------
// Secret boundary (§34)
// ---------------------------------------------------------------------------

assert.match(firmwareApiSource, /origin: "static" \| "generated"/,
  "the plan must distinguish cacheable release artifacts from the " +
  "per-device provisioning image");
assert.match(flashArtifacts, /step\.origin !== "static"/,
  "only static artifacts may be fetched through the cacheable route");
assert.match(webSerial, /downloadNvsImage\(/,
  "the provisioning image must still come from its own no-store endpoint");

// ---------------------------------------------------------------------------
// Board profile carries its firmware target (§9)
// ---------------------------------------------------------------------------

assert.match(firmwareApiSource, /firmware_target\?: string \| null/,
  "board profiles must expose the firmware target they map to");
assert.match(firmwareApiSource, /app_partition_offset: number \| null/,
  "the flat application offset is only meaningful while every installed " +
  "target agrees, so it must be nullable");

console.log("flash plan contract: OK");
