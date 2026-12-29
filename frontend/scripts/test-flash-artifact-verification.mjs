/**
 * Web Serial verifies every flash artifact before the erase (issue #48, R4 F1).
 *
 * The defect this guards: a browser that cached the historical hub's static
 * otadata artifact (the UNDEFINED boot_app0.bin seed, served with
 * max-age=3600 at a role-only URL) handing those bytes to a corrected flash
 * plan after the hub upgrade, and Web Serial writing them after a full erase.
 *
 * Drives the production prepareFlashImages() (src/features/firmware/
 * flashArtifacts.ts, the function WebSerialFlash calls before writeFlash)
 * over a simulated browser HTTP cache populated from the historical hub, a
 * corrected hub, and tampered / truncated / mismatched / missing responses.
 * The erase is modelled by a loader whose writeFlash records that it ran: it
 * must never run unless every image verified.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createHash } from "node:crypto";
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

const { prepareFlashImages, FlashArtifactError } =
  await importModule("../src/features/firmware/flashArtifacts.ts");
const webSerial = await source("../src/features/firmware/WebSerialFlash.tsx");

const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
const repoFile = async (path) => new Uint8Array(await readFile(new URL(`../../${path}`, import.meta.url)));

// Real bytes: the historical seed and the corrected bundle's artifacts.
const seed = await repoFile("hub/tests/fixtures/otadata/boot_app0-seq1-undefined.bin");
const erased = await repoFile("hub/firmware_targets/esp32/ota_data_initial.bin");
const bootloader = await repoFile("hub/firmware_targets/esp32/bootloader.bin");
const table = await repoFile("hub/firmware_targets/esp32/partition-table.bin");
const application = new Uint8Array(4096).fill(0xe9, 0, 1);
const nvs = new Uint8Array(0x5000).fill(0xff);
assert.equal(sha(erased), "7d2c7ac4888bfd75cd5f56e8d61f69595121183afc81556c876732fd3782c62f");
assert.equal(sha(seed), "f94c5d786a7a8fab06ac5d10e33bf37711a6697636dc037559ea19cc410a17f0");

const base = "/api/flash/targets/esp32/artifacts";
const staticStep = (role, offset, bytes, filename) => ({
  role, offset, size: bytes.length, origin: "static", filename, sha256: sha(bytes),
  url: `${base}/${role}?sha256=${sha(bytes)}`,
});
// The corrected hub's plan (shape of GET /api/flash/plan).
const correctedPlan = () => ({
  board_profile_id: "bp_devkit30", target_id: "esp32", mcu_family: "esp32", chip: "esp32",
  flash_size: "4MB", flash_mode: "dio", flash_freq: "40m", erase_before_write: true,
  steps: [
    staticStep("bootloader", 0x1000, bootloader, "bootloader.bin"),
    staticStep("partition_table", 0x8000, table, "partition-table.bin"),
    { role: "nvs", offset: 0x9000, size: nvs.length, origin: "generated", filename: "nvs.bin",
      sha256: null, url: "/api/flash/nvs-image" },
    staticStep("ota_data_initial", 0xe000, erased, "ota_data_initial.bin"),
    staticStep("application", 0x10000, application, "firmware.bin"),
  ],
});
const corrected = new Map([
  ["bootloader", bootloader], ["partition_table", table],
  ["ota_data_initial", erased], ["application", application],
]);

// A browser HTTP cache keyed by URL, populated from the historical hub: its
// role-only otadata URL with the seed, fresh for an hour.
const historicalCache = () => new Map([[`${base}/ota_data_initial`, seed]]);

// The hub over a cache: a cached fresh entry wins, as in a browser.
function fetchers(cache, serve) {
  const fetched = [];
  return {
    fetched,
    fetchStatic: async (step) => {
      fetched.push(step.url);
      if (cache.has(step.url)) return cache.get(step.url);
      const bytes = serve(step);
      if (bytes === null) throw new Error("404 Not found");
      cache.set(step.url, bytes);
      return bytes;
    },
    fetchGenerated: async () => nvs,
  };
}
const correctedHub = (step) => corrected.get(step.role) ?? null;

// The erase-and-write: writeFlash erases first (eraseAll: plan.erase_before_write).
async function webSerialFlash(plan, f) {
  const loader = { erased: false, images: null };
  try {
    const images = await prepareFlashImages(plan, f);
    loader.erased = true;  // loader.writeFlash({ fileArray: images, eraseAll: true })
    loader.images = images;
  } catch (err) {
    return { loader, error: err };
  }
  return { loader, error: null };
}

let checks = 0;
const check = async (name, fn) => { await fn(); checks += 1; console.log(`  ok ${name}`); };

await check("historical cache + corrected plan: the seed is never consulted, erased otadata written", async () => {
  const cache = historicalCache();
  const f = fetchers(cache, correctedHub);
  const { loader, error } = await webSerialFlash(correctedPlan(), f);
  assert.equal(error, null);
  assert.ok(!f.fetched.includes(`${base}/ota_data_initial`), "a corrected plan never uses the role-only URL");
  const ota = loader.images.find((i) => i.address === 0xe000);
  assert.deepEqual(ota.data, erased);
  assert.notDeepEqual(ota.data, seed);
  assert.equal(loader.images.length, 5, "the complete artifact set");
});

await check("a stale seed cached at the corrected URL itself is refused before the erase", async () => {
  const plan = correctedPlan();
  const ota = plan.steps.find((s) => s.role === "ota_data_initial");
  const cache = new Map([[ota.url, seed]]);  // a poisoned / mis-keyed cache entry
  const { loader, error } = await webSerialFlash(plan, fetchers(cache, correctedHub));
  assert.ok(error instanceof FlashArtifactError, String(error));
  assert.match(error.message, /ota_data_initial.*Nothing was erased/s);
  assert.equal(loader.erased, false);
});

await check("an old plan (role-only URL, no digest) over the historical cache is refused", async () => {
  const plan = correctedPlan();
  for (const s of plan.steps) if (s.origin === "static") s.url = s.url.replace(/\?sha256=.*/, "");
  const { loader, error } = await webSerialFlash(plan, fetchers(historicalCache(), correctedHub));
  assert.ok(error instanceof FlashArtifactError);
  assert.match(error.message, /not bound to its checksum/);
  assert.equal(loader.erased, false);
});

for (const [name, mutate, pattern] of [
  ["tampered bytes (one bit)", (b) => { const c = b.slice(); c[17] ^= 1; return c; }, /does not match the flash plan/],
  ["truncated", (b) => b.slice(0, b.length - 1), /bytes; the flash plan says/],
  ["oversized", (b) => { const c = new Uint8Array(b.length + 1); c.set(b); return c; }, /bytes; the flash plan says/],
  // 8192 bytes: refused by checksum where the role is 8192 bytes, by length elsewhere.
  ["the historical seed served instead", () => seed, /does not match the flash plan|the flash plan says/],
]) {
  for (const role of ["bootloader", "partition_table", "ota_data_initial", "application"]) {
    await check(`${name}: ${role} refused before the erase`, async () => {
      const serve = (step) => (step.role === role ? mutate(corrected.get(role)) : correctedHub(step));
      const { loader, error } = await webSerialFlash(correctedPlan(), fetchers(new Map(), serve));
      assert.ok(error instanceof FlashArtifactError, `${role}: ${error}`);
      assert.match(error.message, pattern);
      assert.equal(loader.erased, false);
    });
  }
}

await check("a mismatched digest response (plan and URL disagree) is refused", async () => {
  const plan = correctedPlan();
  const ota = plan.steps.find((s) => s.role === "ota_data_initial");
  ota.url = `${base}/ota_data_initial?sha256=${sha(seed)}`;
  const { loader, error } = await webSerialFlash(plan, fetchers(historicalCache(), correctedHub));
  assert.ok(error instanceof FlashArtifactError);
  assert.equal(loader.erased, false);
});

await check("a plan step without a checksum or size is unverifiable", async () => {
  for (const field of ["sha256", "size"]) {
    const plan = correctedPlan();
    plan.steps.find((s) => s.role === "ota_data_initial")[field] = field === "size" ? 0 : null;
    const { loader, error } = await webSerialFlash(plan, fetchers(new Map(), correctedHub));
    assert.ok(error instanceof FlashArtifactError, field);
    assert.equal(loader.erased, false);
  }
});

await check("a missing artifact (404) is refused before the erase", async () => {
  const serve = (step) => (step.role === "partition_table" ? null : correctedHub(step));
  const { loader, error } = await webSerialFlash(correctedPlan(), fetchers(new Map(), serve));
  assert.ok(error instanceof FlashArtifactError);
  assert.match(error.message, /Could not fetch 'partition_table'.*Nothing was erased/s);
  assert.equal(loader.erased, false);
});

await check("a provisioning image of the wrong length is refused", async () => {
  const f = fetchers(new Map(), correctedHub);
  f.fetchGenerated = async () => nvs.slice(0, 100);
  const { loader, error } = await webSerialFlash(correctedPlan(), f);
  assert.ok(error instanceof FlashArtifactError);
  assert.equal(loader.erased, false);
});

await check("a plan without its configuration step is refused", async () => {
  const plan = correctedPlan();
  plan.steps = plan.steps.filter((s) => s.origin !== "generated");
  const { loader, error } = await webSerialFlash(plan, fetchers(new Map(), correctedHub));
  assert.ok(error instanceof FlashArtifactError);
  assert.equal(loader.erased, false);
});

// R4c F1: the plan itself must be a complete node. Codex R4b: omitting the
// otadata step from the plan reached the erase with four images.
for (const [name, edit, pattern] of [
  ["the otadata step omitted", (p) => { p.steps = p.steps.filter((s) => s.role !== "ota_data_initial"); },
   /without its 'ota_data_initial' step/],
  ["the bootloader step omitted", (p) => { p.steps = p.steps.filter((s) => s.role !== "bootloader"); },
   /without its 'bootloader' step/],
  ["the application step omitted", (p) => { p.steps = p.steps.filter((s) => s.role !== "application"); },
   /without its 'application' step/],
  ["a duplicated partition table", (p) => { p.steps.push({ ...p.steps.find((s) => s.role === "partition_table") }); },
   /with 2 'partition_table' steps/],
  ["an unknown role", (p) => { p.steps.find((s) => s.role === "ota_data_initial").role = "extra"; },
   /'extra' step this flasher does not write/],
  ["the provisioning step served as static", (p) => { p.steps.find((s) => s.role === "nvs").origin = "static"; },
   /'nvs' step is not generated/],
  ["the application generated", (p) => { p.steps.find((s) => s.role === "application").origin = "generated"; },
   /'application' step is not static/],
  ["a step without an address", (p) => { p.steps.find((s) => s.role === "bootloader").offset = null; },
   /no address for 'bootloader'/],
]) {
  await check(`incomplete plan, ${name}: refused before the erase`, async () => {
    const plan = correctedPlan();
    edit(plan);
    const f = fetchers(new Map(), correctedHub);
    const { loader, error } = await webSerialFlash(plan, f);
    assert.ok(error instanceof FlashArtifactError, `${name}: ${error}`);
    assert.match(error.message, pattern);
    assert.match(error.message, /Nothing was erased/);
    assert.equal(loader.erased, false);
    assert.deepEqual(f.fetched, [], "refused before any artifact was even fetched");
  });
}

await check("the complete plan keeps the hub's offsets and identities", async () => {
  const plan = correctedPlan();
  const { loader, error } = await webSerialFlash(plan, fetchers(new Map(), correctedHub));
  assert.equal(error, null);
  assert.deepEqual(loader.images.map((i) => i.address).sort((a, b) => a - b),
                   plan.steps.map((s) => s.offset).sort((a, b) => a - b));
});

await check("WebSerialFlash verifies through prepareFlashImages before writeFlash", async () => {
  const body = webSerial.slice(webSerial.indexOf("const handleFlash"));
  const prepare = body.indexOf("prepareFlashImages(plan");
  const write = body.indexOf("loader.writeFlash");
  assert.ok(prepare > -1 && write > prepare, "every image is verified before the erase-and-write");
  assert.match(body, /fileArray,/, "only the verified images are written");
  assert.match(body, /eraseAll: plan\.erase_before_write/);
  // The progress UX is unchanged.
  for (const msg of ["Fetching firmware artifacts from hub...", "Building node configuration...",
                     "Erasing flash...", "Writing firmware and provisioning..."]) {
    assert.ok(body.includes(msg), msg);
  }
});

console.log(`flash artifact verification: ${checks} checks OK`);
