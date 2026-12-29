// Use the built reference only. Password fields are evaluated as booleans.
// Never trace, capture fields, log their values or take pictures of that form.
import assert from "node:assert/strict";
import { run, tap, wait } from "./p5-r03-browser.mjs";

const config = "#/nodes/90723c?tab=configuration";
const create = "#/start/garden";
const add = "#/settings/notifications/add";
const spaces = "#/settings/gardens-systems";
const hardware = "#/hardware";
const button = (p, name) => p.getByRole("button", { name, exact: true });
const field = (p, name) => p.getByLabel(name, { exact: true });
const dock = p => p.locator('nav.ngds-dock a[href="#/hardware"]');
const identity = p => p.locator('section[aria-label="Identity & placement"]');
const decision = p => p.getByRole("dialog", { name: "Discard unsaved changes?" });
const edit = p => tap(p, button(identity(p), "Edit"));
const at = (p, hash) => p.waitForURL(url => url.hash === hash);

async function route(p, hash) {
  await p.evaluate(next => { location.hash = next; }, hash);
  await at(p, hash);
  await wait(300);
}

async function enter(p, target, text) {
  await tap(p, target);
  await p.keyboard.press("Control+A");
  await p.keyboard.press("Backspace");
  if (text) await p.keyboard.insertText(text);
}

async function confirmed(p, hash) {
  await decision(p).waitFor();
  await at(p, hash);
  assert.equal(await p.getByRole("dialog").count(), 1);
  assert(await button(p, "Keep editing").evaluate(el => el === document.activeElement));
}

async function noPrompt(p, hash) {
  await at(p, hash);
  await wait(250);
  assert.equal(new URL(p.url()).hash, hash);
  assert.equal(await decision(p).count(), 0);
}

await run(async ({ open, log, shot }) => {
  const mobile = hash => open("?journey=manage" + hash);
  for (const [key, hash, label, text, initial] of [
    ["identity", config, "Name", "Vanilla 8", "Reservoir Node"],
    ["garden", create, "Garden name", "New place", ""],
    ["channel", add, "Channel name", "New place", ""],
  ]) {
    const p = await mobile("#/settings");
    const target = field(p, label);
    for (const back of [false, true]) {
      await route(p, hash);
      if (hash === config) await edit(p);
      await enter(p, target, text);
      const start = await p.evaluate(() => navigation.currentEntry.index);
      const leave = () => back ? p.goBack() : tap(p, dock(p));
      await leave();
      await confirmed(p, hash);
      if (!back && hash !== add) await shot(p, key + "-decision");
      await tap(p, button(p, "Keep editing"), { scroll: false });
      assert.equal(await target.inputValue(), text);
      assert(await target.evaluate(el => document.activeElement === el));
      assert.equal(await p.evaluate(() => navigation.currentEntry.index), start);
      await leave();
      await confirmed(p, hash);
      await tap(p, button(p, "Discard"), { scroll: false });
      await noPrompt(p, back ? "#/settings" : hardware);
      const delta = await p.evaluate(() => navigation.currentEntry.index) - start;
      assert.equal(delta, back ? -1 : 1);
      if (!back) {
        await p.goBack();
        await noPrompt(p, hash);
        if (hash === config) await edit(p);
        assert.equal(await target.inputValue(), initial);
        await p.goBack();
        await noPrompt(p, "#/settings");
      }
      log({ case: "029-" + key, back, keptFocus: true, discardedDelta: delta });
    }
    await route(p, hash);
    if (hash === config) await edit(p);
    await enter(p, target, text);
    await enter(p, target, initial);
    await tap(p, dock(p));
    await noPrompt(p, hardware);
    log({ case: "029-" + key, reverted: true });
  }

  // A modal journal owns its own draft first. Keeping the underlying
  // placement must neither replay the journal nor abandon the node edit.
  const layered = await mobile("#/settings");
  await route(layered, config);
  await edit(layered);
  await enter(layered, field(layered, "Name"), "Vanilla 8");
  await tap(layered, button(layered, "Add journal entry"));
  await tap(layered, button(layered, "Care"));
  await layered.keyboard.insertText("Keep basil");
  await layered.goBack();
  await button(layered, "Discard changes").waitFor();
  assert.equal(await layered.getByRole("dialog").count(), 1);
  await tap(layered, button(layered, "Keep editing"));
  assert.equal(await field(layered, "Title").inputValue(), "Keep basil");
  await layered.goBack();
  await tap(layered, button(layered, "Discard changes"));
  await confirmed(layered, config);
  await tap(layered, button(layered, "Keep editing"));
  assert.equal(await field(layered, "Name").inputValue(), "Vanilla 8");
  assert(await field(layered, "Name").evaluate(el => el === document.activeElement));
  await tap(layered, button(layered, "Add journal entry"));
  await layered.goBack();
  await confirmed(layered, config);
  await tap(layered, button(layered, "Keep editing"));
  assert(await field(layered, "Name").evaluate(el => el === document.activeElement));
  await tap(layered, button(identity(layered), "Save"));
  await identity(layered).getByText("Saved on the hub.").waitFor();
  await layered.goBack();
  await noPrompt(layered, "#/settings");
  log({ case: "029-journal-overlay", singleDecision: true, saved: true });
  const p = await mobile(config);
  await edit(p);
  await enter(p, field(p, "Name"), "Vanilla 8");
  const tab = name => tap(p, p.getByRole("tab", { name, exact: true }));
  await tab("Overview");
  await noPrompt(p, "#/nodes/90723c");
  await tab("Configuration");
  assert.equal(await field(p, "Name").inputValue(), "Vanilla 8");
  await tab("Measurements");
  await tap(p, dock(p));
  await confirmed(p, "#/nodes/90723c?tab=measurements");
  await tap(p, button(p, "Keep editing"));
  await at(p, config);
  assert(await field(p, "Name").evaluate(el => el === document.activeElement));
  await tap(p, button(identity(p), "Cancel"));
  await tap(p, dock(p));
  await noPrompt(p, hardware);
  log({ case: "029-tabs-and-cancel" });

  // Run with DOM-only synthetic input. Disclose only success booleans.
  const c = await mobile(add);
  const privateFields = c.locator('input[type="password"]');
  async function enterPrivate(i, reset = false) {
    const target = privateFields.nth(i);
    await tap(c, target);
    await target.evaluate((el, clear) => {
      el.value = clear ? "" : crypto.randomUUID();
      el.dispatchEvent(new Event("input", { bubbles: true }));
    }, reset);
  }
  const privateFlags = () => privateFields.evaluateAll(list => list.map(el => !!el.value));
  for (const i of [0, 1]) {
    await enterPrivate(i);
    await tap(c, dock(c));
    await confirmed(c, add);
    await tap(c, button(c, "Keep editing"));
    assert(await privateFields.nth(i).evaluate(el => el === document.activeElement && !!el.value));
    await enterPrivate(i, true);
  }
  await tap(c, dock(c));
  await noPrompt(c, hardware);
  await route(c, add);
  await enterPrivate(0);
  await tap(c, c.getByRole("link", { name: "Cancel" }));
  await noPrompt(c, "#/settings/notifications");
  await route(c, add);
  assert.deepEqual(await privateFlags(), [false, false]);
  await enter(c, field(c, "Channel name"), "New place");
  await enterPrivate(0);
  await enterPrivate(1);
  await tap(c, button(c, "Add channel"), { delay: 50 });
  assert.deepEqual(await privateFlags(), [false, false]);
  await c.getByText("Channel added.", { exact: false }).first().waitFor();
  await tap(c, c.locator("main a.st-back"));
  await noPrompt(c, "#/settings/notifications");
  assert.equal(await c.getByText("New place", { exact: true }).count(), 1);
  log({ case: "029-private-fields", kept: true, cleared: true, oneChannel: true });

  const g = await mobile(spaces);
  for (const id of ["terrace-garden", "terrace-garden-2"]) {
    await tap(g, g.getByRole("link", { name: "Create garden" }));
    await enter(g, field(g, "Garden name"), "Terrace Garden");
    await tap(g, button(g, "Create garden"));
    await noPrompt(g, "#/gardens/" + id);
    await route(g, spaces);
  }
  const list = await g.locator('.st-space[href^="#/gardens/"]').evaluateAll(rows =>
    Object.fromEntries(rows.map(row => [row.hash.split("/").at(-1), row.querySelector("strong").innerText])));
  assert.equal(list.backyard, "Backyard Garden");
  const ids = ["terrace", "terrace-garden", "terrace-garden-2"];
  assert.equal(new Set(ids.map(id => list[id])).size, 3);
  assert(ids.every(id => list[id].includes("Terrace Garden")));
  await shot(g, "020-list");
  await route(g, config);
  await edit(g);
  const garden = field(g, "Garden"), system = field(g, "System");
  const options = loc => loc.evaluate(el => Object.fromEntries([...el.options].map(o => [o.value, o.label])));
  assert.deepEqual(await options(garden), list);
  assert.deepEqual(Object.keys(await options(system)), ["", "strawberry-tower", "nft-lettuce"]);
  await tap(g, garden);
  // As in the earlier comparison route, confirm the native menu by keyboard.
  await g.keyboard.press("End");
  await g.keyboard.press("Enter");
  const destination = "terrace-garden-2";
  assert.equal(await garden.inputValue(), destination);
  assert.deepEqual(Object.keys(await options(system)), [""]);
  await tap(g, button(identity(g), "Save"));
  await identity(g).getByText("Saved on the hub.").waitFor();
  assert((await identity(g).innerText()).includes(list[destination]));
  await edit(g);
  assert.equal(await garden.inputValue(), destination);
  assert.deepEqual(Object.keys(await options(system)), [""]);
  await shot(g, "020-saved");
  await tap(g, dock(g));
  await noPrompt(g, hardware);
  await tap(g, g.locator("button.ref-continue__action").first());
  const places = g.locator('input[name="garden"]');
  await places.first().waitFor({ state: "attached" });
  const setup = await places.evaluateAll(rows => Object.fromEntries(rows.filter(row => row.value !== "__new__")
    .map(row => [row.value, row.closest("label").querySelector(".ref-pick__label").innerText])));
  assert.deepEqual(setup, list);
  await tap(g, g.locator('label.ref-pick:has(input[name="garden"][value="terrace-garden-2"])'));
  assert.equal(await g.locator('input[name="garden"]:checked').inputValue(), destination);
  assert.equal(await g.locator('input[name="system"]:not([value="__new__"])').count(), 0);
  await shot(g, "020-setup");
  log({ case: "020", list, setup, selectedId: destination });

  const hardwareEdit = await open("?journey=manage" + config, { dark: true });
  await tap(hardwareEdit, button(hardwareEdit, "Edit sensors and wiring"));
  const ph = hardwareEdit.locator('[data-tile="ph"]');
  if (!await ph.isVisible()) await tap(hardwareEdit, hardwareEdit.locator(".ref-explore summary"));
  await tap(hardwareEdit, ph);
  const chosen = hardwareEdit.locator('[data-tile][aria-pressed=true]');
  assert.equal(await chosen.count(), 2);
  const prompts = [];
  hardwareEdit.on("dialog", async d => {
    prompts.push(d.type() === "confirm" && d.message().includes("Discard your hardware changes?"));
    await d.dismiss();
  });
  await hardwareEdit.goBack();
  await noPrompt(hardwareEdit, "#/setup/measure");
  assert.deepEqual(prompts, [true]);
  assert.equal(await chosen.count(), 2);
  await tap(hardwareEdit, button(hardwareEdit, "Cancel"));
  await tap(hardwareEdit, button(hardwareEdit, "Keep editing"));
  assert.equal(await chosen.count(), 2);
  await tap(hardwareEdit, button(hardwareEdit, "Cancel"));
  await tap(hardwareEdit, button(hardwareEdit, "Discard changes"));
  await noPrompt(hardwareEdit, config);
  assert.equal(await hardwareEdit.locator('section[aria-label="Sensors & wiring"] li').count(), 3);
  assert.deepEqual(prompts, [true]);
  log({ case: "029-hardware", keptDraft: true, appliedSensors: 3 });

  const demo = await open("?journey=manage&ctx=demo" + create);
  await demo.locator("[data-demo-guard]").waitFor();
  assert.equal(await field(demo, "Garden name").count(), 0);
  await route(demo, config);
  assert.equal(await identity(demo).count(), 0);
  await route(demo, add);
  assert.equal(await demo.locator('input[type=password]').count(), 0);
  assert.equal(await field(demo, "Channel name").count(), 0);
  await route(demo, "#/journal");
  await demo.getByText("Demo · Read only", { exact: true }).waitFor();
  assert.equal(await button(demo, "Add entry").count(), 0);
  assert.equal(await decision(demo).count(), 0);
  log({ case: "029-demo", readOnly: true });
});
