import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { QueryClient, MutationObserver } from "@tanstack/react-query";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
globalThis.window = { location: { origin: "http://localhost" } };
const load = async (path) => (await runnerImport(root + path, { root })).module;
const { gardens, systems, motif, boardMotif } = await load("src/features/illustrations/catalog.ts");
const { imageMutation } = await load("src/features/illustrations/imageMutation.ts");
const { WS_EVENT_MAP } = await load("src/providers/wsEventMap.ts");

assert.equal(gardens.length, 9);
assert.equal(systems.length, 9);
const systemItems = systems.flatMap((item) => [item, ...item.plants ?? []]);
assert.equal(systemItems.length, 46);
for (const id of [null, undefined, "../../file", "https://example.org", "__proto__"]) {
  assert.equal(motif("garden", id).id, "garden.home");
  assert.equal(motif("system", id).id, "system.ground-bed.neutral");
}
for (const { id } of [...gardens, ...systemItems]) {
  const kind = id.split(".")[0];
  assert.equal(motif(kind, id).id, id);
  assert.notEqual(motif(kind === "garden" ? "system" : "garden", id).id, id);
}
assert.equal(motif("garden", "garden.default").label, "Garden arch");
assert.equal(motif("system", "system.default").label, "Leaves");
const form = "system.dutch-buckets.neutral";
const plant = "system.dutch-buckets.bell-pepper";
assert.equal(motif("system", form).plants.find((p) => p.id === plant).label, "Bell pepper");

const boards = ["board.default"];
for (const [board_profile_id, image] of [
  ["bp_devkit30", "board.esp32-devkit-30"], ["bp_devkit38", "board.esp32-devkit-38"],
  ["bp_esp32cam", "board.esp32-cam"], ["bp_firebeetle", "board.firebeetle-2-esp32-e"],
]) {
  boards.push(image);
  for (const board_identity_source of ["reported", "manual", "unknown", undefined]) {
    assert.equal(boardMotif({ board_profile_id, board_identity_source }).id,
      ["reported", "manual"].includes(board_identity_source) ? image : "board.default");
  }
}
assert.equal(boardMotif({ board_profile_id: "new_profile", board_identity_source: "manual" }).id, "board.default");
const ids = [...gardens, ...systemItems].map((item) => item.id).concat(boards);
for (const size of [192, 768]) {
  const folder = root + "public/illustrations/" + size;
  assert.deepEqual((await readdir(folder)).sort(), ids.map((id) => id + ".webp").sort());
  for (const id of ids) {
    const bytes = await readFile(folder + "/" + id + ".webp");
    assert.equal(bytes.toString("ascii", 8, 16), "WEBPVP8X");
    assert.ok(bytes[20] & 16);
    assert.equal(bytes.readUIntLE(24, 3) + 1, size);
    const wide = ["system.nft-channel.lettuce", "system.raised-bed.mixed"].includes(id);
    assert.equal(bytes.readUIntLE(27, 3) + 1 < size, wide);
  }
}

// Exercise the real request wrapper, TanStack scope and both cache shapes.
// The plant can be tapped while the first response is still outstanding.
const client = new QueryClient();
const garden = {
  garden_id: "g_1", name: "New name", description: "Concurrent edit", image_id: "future.garden",
  systems: [{ system_id: "s_1", name: "New system", image_id: "system.default" }],
};
const detail = ["gardens", "detail", "g_1"];
const list = ["gardens", "list"];
client.setQueryData(detail, { ...garden, nodes: [] });
client.setQueryData(list, { items: [garden] });
for (const type of ["garden_updated", "system_updated"]) {
  assert.deepEqual(WS_EVENT_MAP[type]({ garden_id: "g_1", system_id: "s_1", updated_fields: ["image_id"] }).queryKeys,
    [list, detail]);
}
const calls = [];
const first = Promise.withResolvers();
const started = Promise.withResolvers();
const systemPath = "/api/gardens/g_1/systems/s_1";
let mode = "normal";
globalThis.fetch = async (url, { method, body }) => {
  calls.push([url.pathname, method, body && JSON.parse(body)]);
  if (calls.length === 1) {
    started.resolve();
    await first.promise;
  }
  if (method === "GET") return Response.json({ ...garden, systems: [{ system_id: "s_1", image_id: plant }] });
  if (mode === "lost") throw new Error("reply lost");
  if (mode === "declined") return Response.json({}, { status: 422 });
  return Response.json({ ...JSON.parse(body), name: "Stale name", description: "Old" });
};

const save = (id) => new MutationObserver(client, imageMutation(client, "g_1", "s_1")).mutate(id);
const neutral = save(form);
await started.promise;
const followUp = save(plant);
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(calls, [[systemPath, "PATCH", { image_id: form }]]);
first.resolve();
await Promise.all([neutral, followUp]);
assert.deepEqual(calls[1], [systemPath, "PATCH", { image_id: plant }]);
const stored = () => client.getQueryData(detail).systems[0];
assert.equal(stored().image_id, plant);
assert.equal(stored().name, "New system");
assert.equal(client.getQueryData(list).items[0].systems[0].image_id, plant);
assert.equal(client.getQueryData(detail).image_id, "future.garden");
await save(form);
mode = "declined";
await assert.rejects(save(plant), /declined/);
assert.equal(stored().image_id, form);
mode = "lost";
await save(plant);
assert.deepEqual(calls.at(-1), ["/api/gardens/g_1", "GET", undefined]);
assert.equal(stored().image_id, plant);
await assert.rejects(save(form), /did not confirm/);
assert.equal(stored().image_id, plant);
mode = "normal";
await new MutationObserver(client, imageMutation(client, "g_1")).mutate("garden.default");
assert.deepEqual(calls.at(-1), ["/api/gardens/g_1", "PATCH", { image_id: "garden.default" }]);
assert.equal(client.getQueryData(detail).description, "Concurrent edit");
assert.equal(client.getQueryData(list).items[0].image_id, "garden.default");
client.clear();
console.log("PASS · 60 local motifs, 120 WebP variants, board identity, image-only writes, serial order, rejection, lost reply and cache updates");
