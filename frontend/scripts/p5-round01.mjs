import assert from "node:assert/strict";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync, appendFileSync } from "node:fs";
import { extname, resolve, sep } from "node:path";

// Run from frontend. PW points at a separate Playwright package. No production transport.
const { chromium } = createRequire(import.meta.url)(process.env.PW || "playwright");
const [dist, out, pattern = ".", repeat = "1"] = process.argv.slice(2);
const root = resolve(dist);
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".png": "image/png" };
const server = createServer((req, res) => {
  const file = resolve(root, "." + new URL(req.url, "http://localhost").pathname);
  if (req.method === "GET" && file.startsWith(root + sep)) {
    try {
      const body = readFileSync(file);
      res.writeHead(200, { "Content-Type": types[extname(file)] || "application/octet-stream" });
      return res.end(body);
    } catch { /* report as failed request */ }
  }
  log({ missing: req.url });
  res.writeHead(404).end();
});
await new Promise(done => server.listen(0, "127.0.0.1", done));
const origin = "http://127.0.0.1:" + server.address().port;
mkdirSync(out, { recursive: true });
const log = data => appendFileSync(out + "/events.jsonl", JSON.stringify(data) + "\n");
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true });
const cases = [];
const test = (name, path, run, width = 390, theme = "light", reduced = false) =>
  cases.push({ name, path, run, width, theme, reduced });
const m = "journey=manage", f = "journey=first";
const role = (p, type, name) => p.getByRole(type, { name, exact: typeof name === "string" }).first();
const btn = (p, name) => role(p, "button", name);
const link = (p, name) => role(p, "link", name);
const click = async loc => { await loc.scrollIntoViewIfNeeded(); await loc.click(); };
const button = (p, name) => click(btn(p, name));
const label = (p, name) => p.getByLabel(name, { exact: true }).first();
const main = p => p.locator("main").first().innerText();
const route = async (p, hash) => {
  await p.evaluate(h => { location.hash = h; }, hash);
  await p.waitForURL(url => url.hash === hash);
};
const step = p => button(p, "Next hub response");
const field = async (p, name, value) => label(p, name).fill(value);
const journal = p => click(link(p, "Journal"));

test("002-wiring", f + "#/start", async (p, snap) => {
  await click(p.locator('[data-path=hub_usb] .ref-conn__card'));
  await click(p.locator(".ref-boardtile[data-board=bp_devkit30]"));
  await label(p, "This matches my board.").check();
  await button(p, "Erase & install NodeGarden");
  await button(p, "Meet your node");
  await field(p, "Name your garden", "P5 Basil");
  await button(p, "Create garden");
  await button(p, "Choose what to measure");
  await button(p, "Continue to wiring");
  for (const el of await p.getByRole("button", { name: /^My .* matches$/ }).all()) await click(el);
  await click(role(p, "tab", "Full plan"));
  const plan = await snap("plan", true);
  await click(role(p, "tab", /Guided/));
  await label(p, "All power is disconnected.").check();
  await button(p, "Everything's ready");
  await button(p, "I've found the connections");
  await btn(p, "Connected").waitFor();
  const wire = await snap("guided", true);
  assert.match(plan, /BME280/i);
  assert.match(wire, /VCC.*VIN/);
  for (let i = 0; i < 30 && await btn(p, "Connected").count(); i++) await button(p, "Connected");
  await btn(p, "Everything is checked").waitFor();
  const check = await snap("inspection", true);
  for (const text of [wire, plan, check]) {
    assert.match(text, /board side[^\n]*3V3[^\n]*5V or VIN/i);
    assert.match(text, /sensor side[^\n]*VIN/i);
  }
  await button(p, "Everything is checked");
  if (await btn(p, "Continue to power up").count()) await button(p, "Continue to power up");
  await button(p, "Power is back on");
  await button(p, "Continue");
  await button(p, "Set up my node");
  await p.waitForURL(/setup\/apply\?op=cmd-0001/);
});
const demo = async (p, snap, tag) => {
  await p.locator("main").first().waitFor();
  const text = await snap(tag);
  assert.equal(await btn(p, "Add entry").count(), 0, "writable Journal in demo");
  assert.match(text, /Demo · Read only/);
  assert.equal(new URL(p.url()).searchParams.get("ctx"), "demo");
  await btn(p, /Demo mode/).waitFor();
};
test("010-reload", m + "#/welcome", async (p, snap) => {
  await button(p, /Explore NodeGarden/);
  await journal(p);
  await p.getByText("Demo · Read only").waitFor();
  await demo(p, snap, "before");
  await p.reload();
  await demo(p, snap, "reload");
  await button(p, "Switch to dark theme");
  await button(p, "Simulate reload");
  await demo(p, snap, "simulated");
  await p.goBack();
  await btn(p, /Demo mode/).waitFor();
  await p.goForward();
  await demo(p, snap, "forward");
  await button(p, /Demo mode/);
  await button(p, "Leave the demo");
  await journal(p);
  await button(p, "Add entry");
  await button(p, "Note");
  await field(p, "Title", "Private basil");
  await button(p, "Save");
  await p.getByText("Private basil", { exact: true }).first().waitFor();
  await route(p, "#/welcome");
  await button(p, /Explore NodeGarden/);
  await journal(p);
  await p.getByText("Demo · Read only").waitFor();
  assert.doesNotMatch(await main(p), /Private basil/);
});
for (const mode of [m, f]) test("010-direct-" + mode.slice(8), mode + "&ctx=demo#/start", async (p, snap) => {
  await p.locator("main").first().waitFor();
  assert.match(await snap("blocked"), /Leave the demo and continue/);
  await route(p, "#/setup/review");
  await p.locator("[data-demo-guard]").waitFor();
  if (mode === m) {
    await route(p, "#/interpret?node=90723C");
    await btn(p, /Demo mode/).or(btn(p, "Leave the demo and continue")).first().waitFor();
    await route(p, "#/settings");
    await btn(p, /Demo mode/).waitFor();
    assert.equal(await link(p, "Notifications").count(), 0);
  }
  await route(p, "#/start");
  await button(p, "Leave the demo and continue");
  await p.locator("[data-path=running]").waitFor();
});
const disconnect = p => button(p, "Disconnect hub");
const reconnect = p => button(p, "Reconnect hub");
const cameraMeet = async p => {
  await button(p, /Start growing/);
  await click(p.locator("[data-path=running] .ref-conn__card"));
  await click(p.locator("[data-node=C4B7E2] .ref-nodecard__card"));
  await button(p, "Yes, it matches");
  await field(p, "Name your garden", "Offline A");
};
const blocked = async (p, snap, action, tag) => {
  assert.ok(await btn(p, action).isVisible());
  const text = await snap(tag, true);
  assert.ok(await btn(p, action).isDisabled(), action + " available with hub disconnected");
  assert.match(text, /not sent/i);
  const hash = new URL(p.url()).hash;
  await reconnect(p);
  assert.ok(await btn(p, action).isEnabled());
  assert.equal(new URL(p.url()).hash, hash);
};
for (const early of [true, false]) test("001-camera-" + (early ? "welcome" : "review"), f + "&hw=camera#/", async (p, snap) => {
  if (early) await disconnect(p);
  await cameraMeet(p);
  if (early) await blocked(p, snap, "Create garden", "meet");
  assert.equal(await label(p, "Name your garden").inputValue(), "Offline A");
  await button(p, "Create garden");
  await button(p, "Set up the camera");
  await button(p, "Continue to review");
  await btn(p, "Set up my node").waitFor();
  await disconnect(p);
  await blocked(p, snap, "Set up my node", "review");
  await button(p, "Set up my node");
  await p.waitForURL(/setup\/apply\?op=cmd-0001/);
  await snap("sent");
});
test("001-garden", m + "&ws=empty&spaces=first_run#/welcome", async (p, snap) => {
  await disconnect(p);
  await button(p, /Start growing/);
  await click(link(p, /create a garden first/i));
  await field(p, "Garden name", "My balcony");
  await blocked(p, snap, "Create garden", "garden");
  await button(p, "Create garden");
  await p.waitForURL(/gardens\/my-balcony/);
}, 320, "dark");
const critical = m + "&attention=critical";
const nodeConfig = "#/nodes/90723c?tab=configuration";
const bell = p => click(p.locator("[aria-controls=attention-panel]"));
const controls = async p => {
  const panel = p.locator(".ref-band__controls");
  if (!await panel.evaluate(e => e.open)) await click(panel.locator("summary").first());
};
async function episode(p) {
  await bell(p);
  await click(p.locator(".ap-entry").first());
  await click(p.locator(".ap-focus .ap-tech summary").first());
  await click(link(p, "Episode in Journal"));
  await p.locator("[data-item] details[open]").first().waitFor();
}
const add = async (p, title) => {
  await button(p, "Add entry");
  await button(p, "Observation");
  await field(p, "Title", title);
};
const row = (p, title) => p.locator("[data-item]").filter({ hasText: title });
const home = p => click(link(p, "Home"));
const all = p => button(p, "All");
const dayId = (p, title) => row(p, title).getAttribute("data-item");
const edit = async (p, title) => {
  const entry = row(p, title);
  if (!await entry.locator("details").evaluate(el => el.open)) await click(entry.locator("summary"));
  await click(entry.getByRole("button", { name: "Edit", exact: true }));
};
test("003-paths", critical + "#/", async (p, snap, record) => {
  const title = "Cold return P5";
  await episode(p);
  const source = p.locator("[data-item]:has(details[open])").first();
  const original = await source.getAttribute("data-item");
  const history = await source.locator("summary").textContent();
  assert.match(history, /Read only/i);
  await add(p, title);
  await label(p, "Context").selectOption("node:90723C");
  await button(p, "Save");
  await p.getByText(/^Entry added\./).waitFor();
  await all(p);
  const id = await dayId(p, title);
  record({ idSaved: id, episode: original, history });
  await snap("saved");
  await home(p);
  await journal(p);
  await all(p);
  await snap("dock");
  assert.equal(await row(p, title).count(), 1, "missing from Dock");
  assert.equal(await dayId(p, title), id);
  await edit(p, title);
  await field(p, "Title", title + " updated");
  await button(p, "Save");
  await p.getByText("Changes saved.", { exact: true }).waitFor();
  await home(p);
  await bell(p);
  await click(link(p, "Alert history"));
  await all(p);
  assert.equal(await dayId(p, title), id);
  assert.match(await row(p, title).innerText(), /updated/);
  assert.equal(await p.locator('[data-item="' + original + '"] summary').textContent(), history);
  await snap("bell");
  await edit(p, title);
  await button(p, "Delete entry");
  await role(p, "dialog", /Delete entry/).waitFor();
  await button(p, "Delete entry");
  await p.getByText("Entry deleted.", { exact: true }).waitFor();
  await home(p);
  await journal(p);
  await all(p);
  assert.equal(await row(p, title).count(), 0);
  await episode(p);
  await all(p);
  assert.equal(await row(p, title).count(), 0);
});
test("003-context", critical + nodeConfig, async (p, snap) => {
  await button(p, "Add journal entry");
  await button(p, "Care");
  await field(p, "Title", "Fresh mint");
  await button(p, "Save");
  await click(link(p, "View journal"));
  const id = await dayId(p, "Fresh mint");
  await episode(p);
  await all(p);
  await snap("context");
  assert.equal(await row(p, "Fresh mint").count(), 1);
  assert.equal(await dayId(p, "Fresh mint"), id);
});
const remove = async p => {
  await button(p, "Remove from Hub");
  await click(p.getByRole("dialog").getByRole("button", { name: "Remove from Hub" }));
};
const signal = p => p.evaluate(() => window.dispatchEvent(new Event("ngref:next-response")));
const answered = p => p.locator('[data-testid="manage-trace"] li').filter({ hasText: /Removed · 204|Registration absent/ }).waitFor({ state: "attached" });
for (const dest of ["journal", "settings", "origin", "reconcile", "reloaded", "other"]) {
  test("011-" + dest, critical + "&pace=step" + nodeConfig, async (p, snap) => {
    if (dest === "reconcile" || dest === "reloaded") {
      await controls(p);
      await label(p, "Removal response").selectOption("lost");
    }
    await remove(p);
    await p.getByText(/Removing .* from the hub/).waitFor();
    if (dest === "reconcile" || dest === "reloaded") {
      await step(p);
      if (dest === "reloaded") await button(p, "Simulate reload");
      await button(p, "Check registration");
    }
    if (["origin", "reconcile", "reloaded"].includes(dest)) {
      await step(p);
      await p.waitForURL(/#\/hardware$/);
      await p.getByText(/was removed from this hub/).waitFor();
      await step(p);
      assert.equal(await p.getByText(/was removed from this hub/).count(), 1);
      return;
    }
    if (dest === "journal") {
      await journal(p);
      await add(p, "Lanterns moved");
    } else if (dest === "settings") {
      await click(link(p, "Settings"));
      await click(link(p, /Notifications/));
      await click(link(p, "Add channel"));
      await field(p, "Channel name", "Beside the shed");
    } else {
      await route(p, "#/nodes/c4a012?tab=configuration");
      await btn(p, "Edit camera").waitFor();
    }
    await snap("draft");
    const url = p.url();
    const input = label(p, dest === "journal" ? "Title" : "Channel name");
    if (dest === "journal") await signal(p);
    else await step(p);
    await answered(p);
    await snap("response");
    assert.equal(p.url(), url, "response changed destination");
    assert.equal(await btn(p, "Discard changes").count(), 0);
    if (dest !== "other") {
      assert.equal(await input.inputValue(), dest === "journal" ? "Lanterns moved" : "Beside the shed");
      if (dest === "journal") assert.ok(await input.evaluate(e => e === document.activeElement));
      await input.press("End");
      await input.press("x");
      assert.match(await input.inputValue(), /x$/);
    }
  });
}
const back = p => p.goBack({ waitUntil: "commit" });
const forward = p => p.goForward({ waitUntil: "commit" });
const discard = p => btn(p, "Discard changes");
for (const mode of ["dirty", "context", "clean", "reverted", "pending", "lost"]) {
  test("004-" + mode, m + "#/settings", async (p, snap) => {
    if (mode === "context") {
      await route(p, nodeConfig);
      await button(p, "Add journal entry");
    } else {
      await journal(p);
      if (mode === "lost") {
        await controls(p);
        await label(p, "First response per editor").selectOption("lost");
      }
      await button(p, "Add entry");
    }
    const title = label(p, "Title");
    const here = p.url();
    const length = await p.evaluate(() => history.length);
    if (mode !== "clean") await title.fill("Keep basil");
    if (mode === "reverted") await title.fill("");
    if (mode === "pending" || mode === "lost") {
      await button(p, "Save");
      if (mode === "lost") await btn(p, /Retry same entry/).waitFor();
      await back(p);
      if (mode === "lost") await button(p, "Retry same entry");
      await p.getByText(/^Entry added\./).waitFor();
      assert.equal(await row(p, "Keep basil").count(), 1);
      assert.equal(p.url(), here);
      return;
    }
    if (mode === "clean" || mode === "reverted") {
      await back(p);
      await p.waitForURL(/#\/settings$/);
      assert.equal(await discard(p).count(), 0);
      return;
    }
    await p.keyboard.press("Escape");
    await discard(p).waitFor();
    await p.keyboard.press("Escape");
    await title.waitFor();
    assert.equal(await title.inputValue(), "Keep basil");
    await title.focus();
    await title.press("Home");
    await title.press("Shift+ArrowRight");
    await back(p);
    await discard(p).or(link(p, /Notifications/)).first().waitFor();
    await snap("decision");
    assert.ok(await discard(p).isVisible(), "Back bypassed the dirty dialog");
    await button(p, "Keep editing");
    await title.waitFor();
    assert.equal(p.url(), here);
    assert.equal(await title.inputValue(), "Keep basil");
    assert.deepEqual(await title.evaluate(e => [e === document.activeElement, e.selectionStart, e.selectionEnd]), [true, 0, 1]);
    await back(p);
    await discard(p).waitFor();
    await back(p);
    assert.equal(await p.getByRole("dialog").count(), 1);
    await button(p, "Discard changes");
    await p.waitForURL(/#\/settings$/);
    assert.equal(await p.evaluate(() => history.length), length);
    await forward(p);
    await p.waitForURL(here);
    assert.equal(await title.count(), 0);
    assert.doesNotMatch(await p.evaluate(() => location.href + JSON.stringify(history.state)), /Keep basil/);
    await snap("forward");
  });
}

test("004-forward", m + "#/journal", async (p, snap) => {
  await click(link(p, "Settings"));
  await back(p);
  await add(p, "Forward draft");
  await forward(p);
  await button(p, "Keep editing");
  assert.equal(await label(p, "Title").inputValue(), "Forward draft");
  await button(p, "Cancel");
  await button(p, "Keep editing");
  await button(p, "Save");
  await row(p, "Forward draft").waitFor();
  await snap("saved");
  await forward(p);
  await p.waitForURL(/#\/settings$/);
});
test("004-expectation", m + "#/settings", async (p, snap) => {
  await journal(p);
  await button(p, /19 December 2026/);
  await button(p, "Add entry");
  await field(p, "Title", "Harvest expected");
  await button(p, "Save");
  await row(p, "Harvest expected").waitFor();
  await edit(p, "Harvest expected");
  await field(p, "Title", "Harvest due");
  await back(p);
  await button(p, "Keep editing");
  assert.equal(await label(p, "Title").inputValue(), "Harvest due");
  await button(p, "Save");
  await row(p, "Harvest due").waitFor();
  await snap("saved");
});
for (const failure of ["refused", "storage", "retained"]) test("011-" + failure, m + "&pace=step" + nodeConfig, async (p, snap) => {
  await controls(p);
  await label(p, "Removal response").selectOption(failure);
  await remove(p);
  await step(p);
  if (failure === "retained") {
    await button(p, "Check registration");
    await step(p);
  }
  const message = await p.locator("#registration-status").innerText();
  assert.match(message, { refused: /refused/, storage: /files may already/, retained: /still active/ }[failure]);
  await snap("unremoved");
  assert.equal(new URL(p.url()).hash, nodeConfig);
});
test("011-auto", critical + nodeConfig, async (p, snap, record) => {
  await remove(p);
  await journal(p);
  await add(p, "Lanterns moved");
  const trace = p.locator('[data-testid="manage-trace"]');
  record({ before: await trace.textContent() });
  await answered(p);
  await snap("response");
  assert.equal(new URL(p.url()).hash, "#/journal");
  assert.equal(await label(p, "Title").inputValue(), "Lanterns moved");
});

test("002-stored", m + nodeConfig, async (p, snap) => {
  await click(link(p, "View wiring"));
  await p.waitForURL(/wiring\?stored=/);
  const text = await snap("stored", true);
  assert.match(text, /Board side · 3V3.*5V or VIN/);
  assert.match(text, /Sensor side/);
});
test("004-conflict", m + "#/settings", async (p, snap) => {
  await journal(p);
  await controls(p);
  await label(p, "First response per editor").selectOption("conflict");
  await edit(p, "Nutrient change");
  await field(p, "Title", "My edit");
  await button(p, "Save");
  await btn(p, "Load current version").waitFor();
  await back(p);
  await button(p, "Keep editing");
  await btn(p, "Load current version").waitFor();
  assert.equal(await label(p, "Title").inputValue(), "My edit");
  await snap("conflict");
});

const explanation = p => p.locator(".ngds-welcome__explanation");
const tab = (p, name) => click(role(p, "tab", name));
test("023-empty", m + "#/settings/gardens-systems", async (p, snap) => {
  await click(link(p, "Create garden"));
  await field(p, "Garden name", "Roof patch");
  await button(p, "Create garden");
  await label(p, "Garden name").waitFor({ state: "hidden" });
  await home(p);
  await button(p, /Show Roof patch/);
  await p.locator(".ngds-welcome__headline").filter({hasText:"Roof patch"}).waitFor();
  const text = await snap("new");
  assert.match(text, /0 nodes set up/);
  assert.match(await explanation(p).innerText(), /No nodes.*set up/i);
}, 320, "dark");
for (const reduced of [false, true]) test("023-critical-" + reduced, "scenario=critical#/", async (p, snap) => {
  await explanation(p).waitFor();
  assert.match(await explanation(p).innerText(), /pH|limit/i);
  await button(p, /Show Backyard/);
  await p.locator(".ngds-welcome__headline").filter({hasText:"Backyard"}).waitFor();
  const quiet = await explanation(p).innerText();
  await snap("backyard");
  await button(p, /Critical alert in Terrace/);
  await p.locator(".ngds-welcome__headline").filter({hasText:"Terrace"}).waitFor();
  await bell(p);
  await p.locator("#attention-panel").waitFor();
  await snap("alert");
  assert.equal(quiet, "No active alerts in this garden.");
}, 390, "light", reduced);
test("023-missing", "scenario=missing&autoplay=off#/", async (p, snap) => {
  await explanation(p).waitFor();
  assert.match(await explanation(p).innerText(), /overdue/);
  await button(p, /Show Backyard/);
  await p.locator(".ngds-welcome__headline").filter({hasText:"Backyard"}).waitFor();
  assert.match(await explanation(p).innerText(), /Waiting for the first/);
  await snap("waiting");
});
const cameraConfig = "#/nodes/c4a012?tab=configuration";
for (const outcome of ["applied", "expired", "unknown", "rejected"]) test("032-" + outcome, m + "&cal=queued&pace=step" + cameraConfig, async (p, snap, record) => {
  if (outcome !== "applied") {
    await controls(p);
    await label(p, "Interval outcome").selectOption(outcome);
  }
  const card = p.locator(".ref-nc[data-phase]");
  const phase = () => card.getAttribute("data-phase");
  const read = async tag => {
    const capture = await p.locator(".ref-nc__capture").first().innerText();
    const text = await card.innerText();
    record({ tag, phase: await phase(), capture, status: text.split("\n").filter(t => /queued|revision|confirm|expired|rejected|sent|response/i.test(t)) });
    await snap(tag, true);
    return { capture, text };
  };
  const initial = await read("start");
  assert.match(initial.capture, /5 min/i);
  await button(p, "Edit camera");
  await label(p, "Snapshot interval").selectOption("600");
  await button(p, "Save changes");
  const queued = await read("saved");
  assert.match(queued.capture, /5 min/i);
  assert.match(queued.text, /Requested · revision 4/);
  assert.equal(await phase(), "queued");
  await step(p);
  const first = await read("one");
  assert.match(first.capture, /5 min/i);
  if (outcome !== "expired") {
    assert.equal(await phase(), "pending_ack");
    await step(p);
  }
  const end = await read("outcome");
  assert.equal(await phase(), outcome === "applied" ? "in_sync" : outcome);
  assert.match(end.capture, outcome === "applied" ? /10 min/i : /5 min/i);
  await tab(p, "Overview");
  await tab(p, "Configuration");
  const reopened = await read("return");
  assert.equal(end.capture, reopened.capture);
  assert.doesNotMatch(initial.text, /Queued until this node/i);
  for (const result of [end, reopened]) {
    if (outcome === "applied") assert.match(result.text, /node confirmed revision 4/i);
    assert.doesNotMatch(result.text, /Queued until this node/i, "obsolete queue statement");
  }
});

test("023-rotation", "scenario=critical#/", async (p, snap) => {
  await explanation(p).waitFor();
  await p.locator(".ngds-welcome__headline").filter({hasText:"Backyard"}).waitFor({timeout:12000});
  assert.equal(await explanation(p).innerText(), "No active alerts in this garden.");
  await snap("automatic");
  await button(p, /Critical alert in Terrace/);
  await p.locator(".ngds-welcome__headline").filter({hasText:"Terrace"}).waitFor();
});

// Measure after fonts and finite transitions settle, without scrolling the target.
async function settled(p) {
  await p.evaluate(async () => {
    await document.fonts.ready;
    const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
    await frame();
    const finite = document.getAnimations().filter(a => a.playState === "running" && a.effect?.getComputedTiming().endTime < Infinity);
    await Promise.allSettled(finite.map(a => a.finished));
    await frame();
  });
}
const layout = async (p, record, size) => {
  await settled(p);
  const result = await p.evaluate(() => {
    const doc = document.documentElement;
    const w = doc.clientWidth;
    const targets = Array.from(document.querySelectorAll("main *")).filter(e => e instanceof HTMLElement && e.offsetWidth && !e.closest(".ngds-sr-only,[hidden]"));
    const excess = targets.map(e => {
      const r = e.getBoundingClientRect();
      return { node: e.className || e.tagName, right: Math.round(r.right), width: e.offsetWidth, inner: e.scrollWidth,
        min: getComputedStyle(e).minWidth, left: Math.round(r.left), text: e.innerText.slice(0, 30) };
    }).filter(r => r.right > w || r.left < 0 || r.inner > r.width + 1);
    const board = document.querySelector(".ngds-spatial__board");
    return { w, doc: doc.scrollWidth, font: getComputedStyle(doc).fontSize, board: board && [board.clientWidth, board.scrollWidth],
      scrollX, excess: excess.slice(0, 25) };
  });
  record({ size, ...result });
  return result;
};
const zoom = async (p, size) => p.evaluate(value => { document.documentElement.style.fontSize = value + "%"; }, size);
const widths = [320, 390, 430, 768, 1440];
const pages = { hardware: "#/hardware", firmware: "#/hardware/firmware", detail: "#/hardware/firmware/node/7C1001" };
for (const width of widths) for (const theme of ["light", "dark"]) for (const [page, hash] of Object.entries(pages)) {
  test("015-size-" + page + "-" + width + "-" + theme, m + "&ws=update&pace=step&ota=running_one" + hash, async (p, snap, record) => {
    const wide = [];
    await p.locator("main .ref-workspace").first().waitFor();
    for (const size of [100,125,150,175,200]) {
      await zoom(p, size);
      const r = await layout(p, record, size);
      assert.equal(r.w, width);
      assert.equal(r.font, 16 * size / 100 + "px");
      if (r.doc > width || r.board && r.board[1] > r.board[0]) wide.push([size, r.doc, r.board]);
      if ((size === 100 || size === 200) && [320,1440].includes(width)) await snap("size-" + size);
    }
    assert.deepEqual(wide, [], "width exceeded");
  }, width, theme, theme === "dark");
}
const geometry = target => target.evaluate(el => {
  const r = el.getBoundingClientRect();
  const points = [[r.x + r.width/2, r.y + r.height/2], [r.left+8, r.top+8], [r.right-8, r.bottom-8],
    [r.left+8, r.bottom-8], [r.right-8, r.top+8]].map(([x,y]) => {
      const hit = document.elementFromPoint(x,y);
      return { x, y, owns: el.contains(hit), hit: hit?.closest("nav,button,a,select,summary")?.className || hit?.className || hit?.tagName };
    });
  const dock = document.querySelector(".ngds-dock")?.getBoundingClientRect();
  const cap = document.querySelector(".ngds-shell__float")?.getBoundingClientRect();
  return { width:r.width, height:r.height, points, page:scrollY, board:el.closest(".ngds-spatial__board")?.scrollTop,
    dock:dock?.toJSON(), capsule:cap?.toJSON(), active:document.activeElement?.className };
});
for (const name of ["list", "filter", "library", "review", "batch"]) {
  const ws = name === "list" ? "&ws=fleet40" : name === "filter" ? "" : "&ws=update";
  const fw = name !== "list" && name !== "filter";
  test("015-action-" + name, m + ws + (["review", "batch"].includes(name) ? "&pace=step" : "") +
      (fw ? pages.firmware : pages.hardware), async (p, snap, record) => {
    await zoom(p, 200);
    await layout(p, record, "before");
    const press = async (buttonName, tag) => {
      const control = btn(p, buttonName);
      await control.waitFor();
      try { await control.click({timeout:3000}); }
      catch (e) {
        record({ blocked:tag, geometry:await geometry(control) });
        throw e;
      }
      const size = await layout(p, record, tag);
      await snap(tag);
      assert.equal(size.doc, 320);
    };
    if (name === "list") {
      await press("List view", name);
      assert.equal(await btn(p, "List view").getAttribute("aria-pressed"), "true");
      assert.equal(await p.locator('main .ngds-hwcard[data-layout="list"]').count(), 38);
      assert.equal(await p.locator('main .ref-continue__node').count(), 2);
    } else if (name === "filter") {
      await press(/Filter and arrange/, name);
      await p.locator("#hw-filters").waitFor();
      await p.keyboard.press("Tab");
      assert.ok(await p.evaluate(() => !!document.activeElement.closest("#hw-filters")));
    } else if (name === "library") {
      await press("Library", name);
      await p.locator("#fw-library").waitFor();
      await p.keyboard.press("Escape");
      await p.locator("#fw-library").waitFor({state:"hidden"});
    } else {
      await press("Select all ready", "selection");
      await press(/Review 4/, "review");
      await btn(p, /Update 4/).waitFor();
      if (name === "batch") {
        await press(/Update 4/, "dispatch");
        await p.locator("[data-sending]").waitFor();
        await step(p);
        await p.waitForURL(/firmware\/update/);
        await p.locator("[data-counts]").waitFor();
        const size = await layout(p, record, "batch");
        await snap("batch");
        assert.equal(size.doc, 320);
      }
    }
  }, 320, "dark", true);
}
for (const [width, alternate] of [[390],[430],[320],[768],[1440],[390,true],[430,true]]) for (const type of ["episode","compare"]) {
  const isEpisode = type === "episode";
  test("012-" + type + "-" + width + (alternate ? "-reduced" : ""), isEpisode ? critical + "#/" : "#/gardens/terrace?tab=measurements", async (p, snap, record) => {
    const opener = p.locator("[data-expand-id=ph-a]");
    if (isEpisode) await episode(p);
    else await click(opener);
    const target = isEpisode ? link(p, "View measurement evidence") : label(p, "Compare with");
    await target.waitFor();
    await settled(p);
    await snap("arrival");
    const g = await geometry(target);
    record({ geometry:g });
    const center = g.points[0];
    const before = p.url();
    if (center.x >= 0 && center.x < width && center.y >= 0 && center.y < p.viewportSize().height) {
      if (width === 1440) await p.mouse.click(center.x, center.y);
      else await p.touchscreen.tap(center.x, center.y);
    }
    assert.ok(g.points.every(pt => pt.owns), JSON.stringify(g.points));
    if (isEpisode) {
      await p.waitForURL(/focus=.*episode=/);
      await p.locator(".ngds-focus").waitFor();
      await snap("destination");
      await back(p);
      await p.waitForURL(before);
      await p.waitForFunction(() => document.activeElement?.matches(".jn-measure"));
      await settled(p);
      const returned = await geometry(target);
      record({ returned });
      assert.ok(returned.points[0].owns);
    } else {
      assert.ok(await target.evaluate(el => document.activeElement === el), "tap did not focus native selector");
      await p.keyboard.press("Escape");
      await target.selectOption("ph-b");
      await p.locator('[data-compare-id="ph-b"]').waitFor();
      await snap("selected");
      await p.keyboard.press("Escape");
      await opener.waitFor();
      assert.ok(await opener.evaluate(el => el === document.activeElement));
    }
    await home(p);
    await explanation(p).waitFor();
  }, width, alternate || width === 1440 ? "light" : "dark", !!alternate || [320,768].includes(width));
}

test("003-explicit", m + "#/journal?scenario=connected", async (p, snap) => {
  await add(p, "Separate bed");
  await button(p, "Save");
  await row(p, "Separate bed").waitFor();
  await route(p, "#/journal?scenario=partial&date=2026-12-16&event=alerts&episode=ae_0000000000000001");
  await p.locator("main").getByText("Alert history unavailable.", { exact:true }).first().waitFor();
  await all(p);
  await snap("partial");
  assert.equal(await row(p, "Separate bed").count(), 0);
  await home(p);
  await journal(p);
  await all(p);
  assert.equal(await row(p, "Separate bed").count(), 0);
  await route(p, "#/journal?scenario=connected");
  await row(p, "Separate bed").waitFor();
  assert.equal(await row(p, "Separate bed").count(), 1);
});
test("010-first", f + "#/welcome", async (p, snap) => {
  await button(p, /Explore NodeGarden/);
  await btn(p, /Demo mode/).waitFor();
  await button(p, "Switch to dark theme");
  await p.reload();
  await btn(p, /Demo mode/).waitFor();
  await snap("after");
  assert.equal(new URL(p.url()).searchParams.get("ctx"), "demo");
  assert.equal(await p.locator("[data-testid=fixture-trace]").count(), 0);
  await route(p, "#/bootstrap");
  await p.locator("[data-demo-guard]").waitFor();
  await back(p);
  await btn(p, /Demo mode/).waitFor();
  await forward(p);
  await button(p, "Leave the demo and continue");
  assert.equal(new URL(p.url()).searchParams.get("ctx"), null);
});
test("001-double", f + "&hw=camera&pace=step&apply=delayed#/", async (p,snap,record) => {
  await cameraMeet(p);
  await button(p,"Create garden");
  await button(p,"Set up the camera");
  await button(p,"Continue to review");
  const submit = btn(p, "Set up my node");
  await submit.scrollIntoViewIfNeeded();
  const center = (await geometry(submit)).points[0];
  assert.ok(center.owns);
  await p.touchscreen.tap(center.x, center.y);
  await p.touchscreen.tap(center.x, center.y);
  await p.waitForURL(/setup\/apply\?op=cmd-0001/);
  const log = p.locator("[data-testid=fixture-trace]");
  for (const phase of ["accepted","offline","reconnected"]) {
    if (phase === "offline") await disconnect(p);
    if (phase === "reconnected") await reconnect(p);
    const trace = await log.textContent();
    record({phase,trace});
    assert.equal(trace.match(/201 cmd-/g)?.length, 1);
  }
  await snap("one");
});
test("015-keyboard", m + "&ws=update#/hardware", async (p,snap,record) => {
  await zoom(p,200);
  const nodes = link(p,"Nodes"), firmware = link(p,"Firmware");
  await nodes.focus();
  await p.keyboard.press("Tab");
  await settled(p);
  assert.ok(await firmware.evaluate(el => el === document.activeElement));
  const g = await geometry(firmware);
  record({geometry:g});
  assert.ok(g.points.every(pt => pt.owns));
  await p.keyboard.press("Enter");
  await p.waitForURL(/#\/hardware\/firmware$/);
  await snap("keyboard");
  assert.equal(await firmware.getAttribute("aria-current"),"page");
},320,"light",true);
for (const width of [320,390,1440]) test("012-keyboard-" + width, "#/gardens/terrace?tab=measurements", async (p,snap,record) => {
  const opener = p.locator("[data-expand-id=ph-a]");
  await opener.focus();
  await settled(p);
  const initial = await geometry(opener);
  await p.keyboard.press("Enter");
  const compare = label(p,"Compare with");
  await compare.waitFor();
  await settled(p);
  const close = await geometry(p.locator(":focus"));
  await snap("close");
  record({initial,close});
  assert.ok(close.points[0].owns, "Close outside viewport");
  for (let i = 0; i < 30 && !await compare.evaluate(el => el === document.activeElement); i++) await p.keyboard.press("Tab");
  await settled(p);
  const focused = await geometry(compare);
  record({focused});
  assert.ok(await compare.evaluate(el => el === document.activeElement));
  assert.ok(focused.points[0].owns);
  await p.keyboard.press("Escape");
  await opener.waitFor();
  await settled(p);
  const returned = await geometry(opener);
  record({returned});
  assert.ok(await opener.evaluate(el => el === document.activeElement));
  assert.equal(returned.page,initial.page);
  assert.equal(returned.board,initial.board);
},width,"light",true);
test("003-zone", critical + "#/", async (p,snap,record) => {
  await episode(p);
  await add(p, "Morning check");
  await field(p, "Time (optional)", "09:10");
  await button(p, "Save");
  await p.getByText(/^Entry added\./).waitFor();
  await all(p);
  const id = await dayId(p, "Morning check");
  assert.match(await row(p, "Morning check").innerText(), /09:10/);
  await controls(p);
  await label(p, "Journal time zone").selectOption("UTC");
  await click(p.locator(".ref-band__controls > summary"));
  await edit(p, "Morning check");
  await field(p,"Title","Morning check edited");
  await button(p,"Save");
  await p.getByText("Changes saved.", {exact:true}).waitFor();
  await home(p);
  await journal(p);
  await all(p);
  await snap("utc");
  const item = row(p, "Morning check edited");
  record({ item:id, time: await item.innerText() });
  assert.equal(await item.getAttribute("data-item"),id);
  assert.match(await item.innerText(),/08:10/);
});
// N1: both inline names are local until an explicit, connected submission.
for (const kind of ["garden", "system"]) test("001-inline-" + kind, f + "&hw=camera#/", async (p, snap, record) => {
  await cameraMeet(p);
  const garden = kind === "garden";
  if (!garden) {
    await button(p, "Create garden");
    await click(p.locator('input[name=system][value=__new__]'));
    await field(p, "New system name", "Tomatoes");
  }
  const input = label(p, garden ? "Name your garden" : "New system name");
  const name = garden ? "Offline A" : "Tomatoes";
  const action = "Create " + kind;
  const trace = p.locator('[data-testid="fixture-trace"]');
  const posts = async () => (await trace.textContent()).match(/POST \/api\/gardens\b/g)?.length ?? 0;
  for (const phase of ["online","offline","reconnected"]) {
    if (phase === "offline") await disconnect(p);
    if (phase === "reconnected") await reconnect(p);
    const offline = phase === "offline";
    const hints = await p.locator(".ref-inline-create .ngds-helper:visible").allInnerTexts();
    record({ phase, hints, posts: await posts() });
    await snap(phase, true);
    assert.deepEqual(hints, [offline ? "Not sent. Reconnect, then choose " + action + "." : "Saved to your hub right away."]);
    assert.equal(await input.inputValue(), name);
    assert.equal(await btn(p, action).isDisabled(), offline);
    assert.equal(await posts(), garden ? 0 : 1);
  }
  await button(p, action);
  await input.waitFor({ state: "detached" });
  assert.equal(await posts(), garden ? 1 : 2);
  assert.match(await trace.textContent(), garden ? /201 offline-a/ : /201 tomatoes/);
});

const leaveDemoJournal = async p => {
  await button(p, /Explore NodeGarden/);
  await journal(p);
  await p.getByText("Demo · Read only").waitFor();
  await button(p, /Demo mode/);
  await button(p, "Leave the demo");
  await explanation(p).waitFor();
  assert.equal(new URL(p.url()).searchParams.get("ctx"), null);
};

test("010-exit-history", m + "#/welcome", async (p, snap, record) => {
  await leaveDemoJournal(p);
  const check = async (name, tag) => {
    await settled(p);
    const active = p.locator('.ngds-dock a[aria-current="page"]');
    record({ tag, url: p.url(), current: await active.allInnerTexts() });
    await snap(tag);
    assert.equal(new URL(p.url()).searchParams.get("ctx"), "demo");
    assert.equal(new URL(p.url()).hash, name === "Home" ? "#/" : "#/journal");
    assert.deepEqual(await active.allInnerTexts(), [name]);
    assert.ok(await btn(p, /Demo mode/).isVisible());
    assert.equal(await btn(p, "Add entry").count(), 0);
    assert.ok(name === "Home" ? await explanation(p).isVisible() : await p.getByText("Demo · Read only").isVisible());
  };
  await back(p);
  await check("Journal", "back");
  await forward(p);
  await check("Home", "forward");
  await tapControl(p, p.locator('.ngds-dock a[href="#/"]'), record, "Home");
  await check("Home", "dock");
  await journal(p);
  await p.reload();
  await p.locator("main").first().waitFor();
  await check("Journal", "reload");
});

for (const delta of [-2,-3]) test("004-demo-jump" + delta, m + "#/welcome", async (p, snap) => {
  await leaveDemoJournal(p);
  await journal(p);
  await add(p, "Own seedlings");
  const notes = p.locator("dialog[open] textarea");
  await notes.fill("P502 independent");
  const start = p.url();
  const jump = async () => {
    await p.evaluate(n => history.go(n), delta);
    await discard(p).waitFor();
    await p.waitForURL(start);
    assert.equal(await p.getByRole("dialog").count(), 1);
  };
  await jump();
  await button(p, "Keep editing");
  assert.equal(await label(p, "Title").inputValue(), "Own seedlings");
  assert.equal(await notes.inputValue(), "P502 independent");
  assert.ok(await notes.evaluate(el => el === document.activeElement));
  await snap("kept");
  await jump();
  await button(p, "Discard changes");
  await p.waitForURL(url => url.searchParams.get("ctx") === "demo" && url.hash === (delta === -2 ? "#/journal" : "#/"));
  await btn(p, /Demo mode/).waitFor();
  assert.equal(await p.getByRole("dialog").count(), 0);
  assert.equal(await btn(p, "Add entry").count(), 0);
  await snap("discarded");
});

for (const dest of ["Overview", "Measurements", "Return"]) {
  test("011-tab-" + dest, critical + "&pace=step" + nodeConfig, async (p, snap) => {
    await remove(p);
    await p.getByText(/Removing .* from the hub/).waitFor();
    await tab(p, dest === "Return" ? "Overview" : dest);
    if (dest === "Return") await tab(p, "Configuration");
    await snap("pending");
    await step(p);
    await answered(p);
    await settled(p);
    await snap("response");
    assert.equal(new URL(p.url()).hash, "#/hardware");
    assert.equal(await p.locator("main h1:focus").innerText(), "Hardware");
    assert.equal(await p.getByText(/Reservoir Node was removed from this hub/).count(), 1);
    await step(p);
    assert.equal(await p.getByText(/was removed from this hub/).count(), 1);
  }, 390, "dark");
}

// Real touch starting at the opener. Only a partially visible opener may
// use an inner corner. Never scroll an arrival target to make the tap pass.
async function tapControl(p, control, record, name, partial = false) {
  await control.waitFor();
  await p.waitForFunction(() => !document.querySelector(".ngds-shell :active"));
  await settled(p);
  const g = await geometry(control);
  const pt = partial ? g.points.find(v => v.owns) : g.points[0];
  record({ touch: name, geometry: g, point: pt });
  assert.ok(pt?.owns, name + " intercepted or outside viewport " + JSON.stringify(g.points[0]));
  await p.touchscreen.tap(pt.x, pt.y);
}

async function touchScroll(p, box, distance, page = false) {
  const session = await p.context().newCDPSession(p);
  try {
    const x = Math.round(box.x + box.width / 2);
    const y = Math.min(p.viewportSize().height - 110, Math.round(box.y + box.height * 0.8));
    const drag = (type, top) => session.send("Input.dispatchTouchEvent", {
      type, touchPoints: type === "touchEnd" ? [] : [{ x, y: top }],
    });
    const scroll = await p.evaluateHandle(() => {
      const gesture = { ended: false };
      document.addEventListener("scrollend", () => { gesture.ended = true; }, { capture: true, once: true });
      return gesture;
    });
    await drag("touchStart", y);
    for (let i = 1; i <= 16; i++) await drag("touchMove", y - Math.round(distance * (1 - (1 - i / 16) ** 2)));
    // Account for the browser's drag threshold before lifting the finger.
    if (page) {
      await settled(p);
      const remaining = distance - await p.evaluate(() => scrollY);
      if (remaining) await drag("touchMove", y - Math.round(distance + remaining));
    }
    await settled(p); // lift without a fling
    await drag("touchEnd");
    await p.waitForFunction(gesture => gesture.ended, scroll);
    await scroll.dispose();
  } finally { await session.detach(); }
}

// Journal arrivals must be visible without a locator scrolling to the target.
test("005-touch-entry", critical + nodeConfig, async (p, snap, record) => {
  const tap = (control, name) => tapControl(p, control, record, name);
  const ids = new Set();
  for (let i = 0; i < 2; i++) {
    if (i) await back(p);
    await tap(btn(p, "Add journal entry"), "Add journal entry");
    await tap(btn(p, "Care"), "Care");
    await tap(label(p, "Title"), "Title");
    await p.keyboard.insertText("Filter rinsed");
    await tap(btn(p, "Save"), "Save");
    const view = link(p, "View journal");
    const id = new URLSearchParams((await view.getAttribute("href")).split("?")[1]).get("entry");
    assert.ok(id && !ids.has(id));
    ids.add(id);
    await tap(view, "View journal");
    const card = p.locator('.jn-day [data-item="' + id + '"] details[open]');
    await card.waitFor();
    await p.waitForFunction(() => !document.querySelector(".ngds-shell :active"));
    await settled(p);
    assert.equal(await p.locator(".jn-day details[open]").count(), 1);
    assert.equal(await card.locator("strong").innerText(), "Filter rinsed");
    for (const el of [card.locator("summary"), link(card, "Reservoir Node")]) {
      const g = await geometry(el);
      record({ entry: id, arrival: g });
      assert.ok(g.points.every(point => point.owns));
    }
    await snap("entry-" + i);
  }
});

test("005-slow-scroll", m + "#/journal?scenario=slow&entry=je_0000000000000008", async p => {
  await p.locator('.jn-grid[aria-busy="true"]').waitFor();
  await touchScroll(p, { x: 0, y: 0, ...p.viewportSize() }, 180);
  const y = await p.evaluate(() => scrollY);
  await p.locator(".jn-day details[open]").waitFor();
  await settled(p);
  assert.equal(await p.evaluate(() => scrollY), y);
});

test("006-ph", critical + "#/journal?date=2026-12-16&episode=returned", async (p, snap, record) => {
  await tapControl(p, p.locator('[data-item="alert:returned"] .jn-measure'), record, "View measurement evidence");
  const history = await p.locator(".jn-history").innerText();
  assert.match(history, /7\.5 pH/);
  assert.match(history, /Above 7\.2 pH/);
  assert.doesNotMatch(history, /6\.12|°C/);
  await snap("ph");
});

test("030-missing", m + "#/journal?date=2026-12-16&entry=je_0000000000009999", async (p, snap, record) => {
  const notice = p.getByText("Entry unavailable", { exact: true });
  await settled(p);
  assert.ok((await geometry(notice)).points[0].owns);
  assert.equal(await p.locator(".jn-day details[open]").count(), 0);
  await snap("notice");
  await tapControl(p, p.locator(".jn-grid button").filter({ hasText: /^17$/ }), record, "17 December");
  await notice.waitFor({ state: "detached" });
  await route(p, "#/journal?scenario=partial&entry=je_0000000000000008&event=alerts");
  await p.locator(".ref-journal").getByText("Alert history unavailable", { exact: true }).waitFor();
  assert.equal(await notice.count(), 0);
  assert.equal(await p.locator(".jn-day [data-item]").count(), 0);
  await tapControl(p, btn(p, "Manual"), record, "Manual");
  await p.locator('[data-item="je_0000000000000008"]').waitFor();
  await settled(p);
  assert.ok((await geometry(btn(p, "Manual"))).points[0].owns);
});

test("009-ongoing", critical + "#/journal?date=2026-12-16", async (p, snap) => {
  const cold = p.locator('.jn-day [data-item^="alert:cold-"]');
  assert.equal(await cold.locator("details[open]").count(), 0);
  assert.deepEqual(await cold.locator("summary .jn-preview:visible").allInnerTexts(), ["Warning · Ongoing", "Critical · Ongoing"]);
  assert.match(await p.locator('[data-item="alert:returned"] summary').innerText(), /Returned to target/);
  await snap("status");
});

for (const width of [390,430,768]) for (const kind of ["episode","compare", ...(width === 390 ? ["center", "prescroll"] : [])]) {
  const evidence = kind === "episode";
  test("012-touch-" + kind + "-" + width, evidence ? critical + "#/" : "#/gardens/terrace?tab=measurements", async (p, snap, record) => {
    const tap = (locator, name, partial) => tapControl(p, locator, record, name, partial);
    if (evidence) {
      await p.locator(".ngds-arrival").waitFor({ state: "detached" });
      await tap(p.locator('button[aria-controls="attention-panel"]'), "Attention");
      await tap(p.locator("button.ap-entry").filter({hasText: "Water below target"}), "Water below target");
      await tap(p.locator(".ap-focus .ap-tech summary").first(), "Technical information");
      const episodeLink = link(p, "Episode in Journal");
      await episodeLink.waitFor();
      await settled(p);
      // Scroll only inside the preceding disclosure, before opening the Journal.
      if (!(await geometry(episodeLink)).points[0].owns) {
        const panel = await p.locator("#attention-panel").boundingBox();
        await touchScroll(p, panel, panel.height / 2);
      }
      await tap(episodeLink, "Episode in Journal");
      const target = p.locator('[data-item="alert:cold-002"] .jn-measure:visible');
      await target.waitFor();
      const from = p.url();
      await tap(target, "View measurement evidence");
      await p.locator('[data-focus-id="90723c-water-temp-1"]').waitFor();
      assert.equal(new URLSearchParams(new URL(p.url()).hash.split("?")[1]).get("episode"), "cold-002");
      const history = await p.locator(".jn-history").innerText();
      assert.match(history, /19\.8 °C/);
      assert.match(history, /Below 20\.2 °C/);
      await snap("evidence");
      await back(p);
      await p.waitForURL(from);
      await p.waitForFunction(() => document.activeElement?.matches(".jn-measure"));
      await settled(p);
      assert.ok((await geometry(target)).points[0].owns);
    } else {
      const opener = p.locator('[data-expand-id="ph-a"]');
      await opener.waitFor();
      await settled(p);
      if (kind === "prescroll" || kind === "center") {
        await touchScroll(p, {x:0,y:0,...p.viewportSize()}, kind === "prescroll" ? 395 : p.viewportSize().height / 6, true);
        await settled(p);
      }
      const start = await geometry(opener);
      if (kind === "prescroll") assert.ok(Math.abs(start.page - 395) < 25, "pre-scroll " + start.page);
      await tap(opener, "Reservoir pH A", kind === "compare");
      const select = label(p, "Compare with");
      await tap(select, "Compare with");
      assert.ok(await select.evaluate(el => el === document.activeElement));
      await p.waitForFunction(() => !document.querySelector(".ngds-shell :active"));
      // Chromium draws the native menu outside the document. Confirm its
      // first option via the browser, without assigning a value in the DOM.
      await p.keyboard.press("ArrowDown");
      await p.keyboard.press("Enter");
      const comparison = p.locator('[data-focus-id="ph-a"][data-compare-id="water-temp"]');
      await comparison.waitFor();
      assert.match(await comparison.locator(".ngds-focus__title").innerText(), /Water temperature/);
      const close = btn(comparison, "Close");
      assert.ok(await close.evaluate(el => el === document.activeElement));
      await snap("selected");
      await tap(close, "Close");
      await opener.waitFor();
      await settled(p);
      assert.ok(await opener.evaluate(el => el === document.activeElement));
      const returned = await geometry(opener);
      record({ returned });
      if (kind === "prescroll") {
        assert.equal(returned.page, start.page);
        assert.equal(returned.board, start.board);
      }
    }
    await tap(p.locator('.ngds-dock a[href="#/"]'), "Home");
    await explanation(p).waitFor();
    assert.equal(new URL(p.url()).hash, "#/");
  }, width, "dark");
}

let count = 0;
try {
  for (let turn = 1; turn <= Number(repeat); turn++) {
    for (const { name, path, run, width, theme, reduced } of cases.filter(c => new RegExp(pattern).test(c.name))) {
      const id = name + "-" + turn;
      const viewport = { width, height: ({320:568,390:844,430:932,768:1024,1440:900})[width] };
      const context = await browser.newContext({ viewport, isMobile: width < 1000, hasTouch: width < 1000,
        colorScheme: theme, reducedMotion: reduced ? "reduce" : "no-preference", serviceWorkers: "block" });
      const p = await context.newPage();
      p.setDefaultTimeout(5500);
      const errors = [];
      await context.route("**/*", route => {
        const req = route.request();
        if (req.method() === "GET" && req.url().startsWith(origin + "/")) return route.continue();
        errors.push("unexpected transport");
        return route.abort();
      });
      p.on("requestfailed", req => log({ id, failed: req.url(), reason: req.failure()?.errorText }));
      p.on("websocket", () => errors.push("unexpected websocket"));
      p.on("pageerror", e => errors.push(e.message));
      p.on("console", msg => { if (["warning", "error"].includes(msg.type())) log({ id, type: msg.type(), text: msg.text() }); });
      p.on("response", r => { if (r.status() >= 400) errors.push([r.url(), r.status()]); });
      const snap = async (tag, fullPage = false) => {
        const body = await p.locator("body").innerText();
        const file = out + "/" + id + "-" + tag;
        writeFileSync(file + ".txt", body);
        await p.screenshot({ path: file + ".jpg", quality: 86, fullPage });
        log({ id, tag, url: p.url() });
        return body;
      };
      count++;
      try {
        log({ id, path, viewport, theme, reduced, dist });
        await p.goto(origin + "/daily.html?theme=" + theme + "&" + path);
        await p.locator("main").first().waitFor();
        await p.evaluate(() => document.fonts.ready);
        await run(p, snap, data => log({ id, ...data }));
        assert.deepEqual(errors, []);
        console.log("PASS", id);
        log({ id, ok: true });
      } catch (e) {
        process.exitCode = 1;
        console.log("FAIL", id, e.message.slice(0, 245));
        log({ id, ok: false, failure: e.stack, errors });
        await snap("stop").catch(() => {});
      } finally { await context.close(); }
    }
  }
  assert.ok(count > 0);
} finally {
  await browser.close();
  server.close();
}

