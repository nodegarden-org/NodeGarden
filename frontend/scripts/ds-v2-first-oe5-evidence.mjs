/**
 * P3-OE5 Completion Experience (2026-12-12): focused visual and
 * functional evidence for the Guided Wiring row polish, the "You did it."
 * completion, the floating First Reading notification and the Garden
 * entry points. NOT a CI test and not an exhaustive campaign; the model
 * semantics are pinned by scripts/test-ds-v2-first-oe3.mjs (group I) and
 * the R1/R2/final contracts. Earlier runners stay as the record of their
 * builds.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe5-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * "before" (the OE4 build) only captures the same screens; "after"
 * captures and runs the checks. Scope: Chromium, fixture hub, synthetic
 * interaction, deviceScaleFactor 1. Nothing here concerns real hardware.
 */
import { createServer } from "node:http";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [dist, outDir, label = "after"] = process.argv.slice(2);
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE ?? "playwright");
await mkdir(outDir, { recursive: true });

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2" };
const server = createServer(async (req, res) => {
  const file = path.join(dist, decodeURIComponent(new URL(req.url, "http://x").pathname));
  try {
    const body = await readFile(file);
    res.writeHead(200, { "content-type": TYPES[path.extname(file)] ?? "application/octet-stream" });
    res.end(body);
  } catch {
    res.writeHead(404);
    res.end();
  }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const base = `http://127.0.0.1:${server.address().port}/daily.html`;

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
const after = label === "after";
const results = { label, chromium: browser.version(), generatedAt: new Date().toISOString(), checks: [], failures: [], metrics: {} };
let group = "setup";
function check(ok, text, detail) {
  results.checks.push({ group, ok: !!ok, label: text, ...(detail === undefined ? {} : { detail }) });
  if (!ok) results.failures.push(`${group}: ${text}${detail === undefined ? "" : ` (${JSON.stringify(detail)})`}`);
}
async function guarded(name, fn) {
  if (process.env.ONLY && !name.startsWith(process.env.ONLY)) return; // focused rerun while iterating; evidence runs use no filter
  group = name;
  try { await fn(); } catch (e) { check(false, "completed without an exception", String(e).split("\n").slice(0, 5).join(" | ")); }
}

const SIZES = { 320: { width: 320, height: 568 }, 390: { width: 390, height: 844 }, 1440: { width: 1440, height: 900 } };
const errors = [];
async function open({ hw = "hub_usb", size = 390, theme = "light", reduced = false, pace = null, apply = null, inst = null, hash = "#/start" } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`${base}?journey=first&theme=${theme}&hw=${hw}${pace ? `&pace=${pace}` : ""}${apply ? `&apply=${apply}` : ""}${inst ? `&inst=${inst}` : ""}${hash}`);
  await page.waitForSelector("[data-ngds]");
  await page.waitForTimeout(300);
  return page;
}
const settle = (page, ms = 350) => page.waitForTimeout(ms);
async function tap(locator) {
  await locator.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await locator.page().waitForTimeout(150);
  await locator.click();
}
const shot = (page, name, full = true) => page.screenshot({ path: path.join(outDir, `${label}-${name}.png`), fullPage: full });
const h1 = async (page) => (await page.getByRole("heading", { level: 1 }).innerText()).replace(/\s+/g, " ").trim();
const noOverflow = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const text = async (loc) => (await loc.innerText()).replace(/\s+/g, " ").trim();
const body = (page) => text(page.locator("main, [data-ngds]").first());
const btn = (page, name) => page.getByRole("button", { name, exact: typeof name === "string" });
const hw = (page, m) => page.locator(`[data-hw="${m}"]`);
async function clearOfDock(page, locator) {
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await page.waitForTimeout(120);
  const box = await locator.boundingBox();
  const dock = await page.locator(".ngds-dock").boundingBox();
  await page.evaluate(() => window.scrollTo(0, 0));
  return { ok: !!box && (!dock || box.y + box.height <= dock.y), control: box && Math.round(box.y + box.height), dock: dock && Math.round(dock.y) };
}
/** Full width: the control spans its wizard column (±2 px). */
async function fullWidth(locator) {
  return locator.evaluate((el) => {
    const col = el.closest(".ref-wizard") ?? el.parentElement;
    const cs = getComputedStyle(col);
    const inner = col.getBoundingClientRect().width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    return { ok: el.getBoundingClientRect().width >= inner - 2, w: Math.round(el.getBoundingClientRect().width), col: Math.round(inner) };
  });
}
const trace = async (page) => {
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
  await page.locator(".ref-trace").evaluate((d) => { d.open = true; });
  const t = await page.locator('[data-testid="fixture-trace"]').innerText();
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; });
  return t;
};
const posts = async (page) => (await trace(page)).match(/POST \/api\/nodes\/[0-9A-F]+\/config/g)?.length ?? 0;
const nextHub = async (page, n = 1) => {
  for (let i = 0; i < n; i += 1) {
    await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
    await btn(page, "Next hub response").click();
    await page.waitForTimeout(80);
  }
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; });
};

/* Journey helpers: the accepted earlier screens, unchanged. */
async function hubToMeasure(page) {
  await page.locator(".ref-conn__card").first().click();
  await page.waitForSelector(".ref-boardtile");
  await page.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
  await settle(page);
  const consent = page.getByLabel("This matches my board.");
  await consent.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await consent.check();
  await settle(page);
  await tap(btn(page, "Erase & install NodeGarden"));
  await settle(page);
  await tap(btn(page, "Meet your node"));
  await settle(page);
  await page.getByLabel("Name your garden").fill("Kitchen Garden");
  await tap(btn(page, "Create garden"));
  await settle(page);
  await tap(btn(page, "Choose what to measure"));
  await settle(page);
}
const select = async (page, m) => tap(page.locator(`[data-tile="${m}"]`));
const confirmSensor = async (page) => { await tap(page.locator(".ref-identify button.ngds-button").filter({ hasText: /^Confirm/ }).first()); await settle(page); };
const back = async (page) => { if (await btn(page, "What to measure").count()) { await tap(btn(page, "What to measure")); await settle(page); } };
/** The accepted Measurement steps: BME280 (pre-selected, chip-reported) plus a DS18B20 confirmed in Sensor Focus. */
async function measurePair(page) {
  await hubToMeasure(page);
  await select(page, "water_temperature");
  await settle(page);
  await tap(hw(page, "water_temperature"));
  await settle(page);
  await confirmSensor(page);
  await back(page);
}

/** Through Preparation to the guided workbench (after build). */
async function toWorkbench(page) {
  await measurePair(page);
  await tap(page.locator("[data-continue]"));
  await settle(page);
  for (const b of await page.getByRole("button", { name: /^My .* matches$/ }).all()) { await tap(b); await settle(page); }
}
async function prepare(page) {
  await page.getByLabel("All power is disconnected.").first().check();
  await settle(page, 150);
  await tap(btn(page, "Everything's ready"));
  await settle(page);
}
async function orient(page) { await tap(btn(page, "I've found the connections")); await settle(page); }
async function connectAll(page, onStep = async () => {}) {
  let n = 0;
  while (await btn(page, "Connected").count() && n < 40) {
    await onStep(n, await h1(page));
    await tap(btn(page, "Connected"));
    await settle(page, 250);
    n += 1;
  }
  return n;
}
async function attest(page) { await tap(btn(page, "Everything is checked")); await settle(page); }
async function powerBack(page, paced = false) {
  if (await btn(page, "Continue to power up").count()) { await tap(btn(page, "Continue to power up")); await settle(page); }
  await tap(btn(page, "Power is back on"));
  await settle(page, 250);
  if (paced) await nextHub(page, 3);
  await page.getByText("Your node is back online.").waitFor({ timeout: 6000 });
}

/* ---------------- OE5 helpers ---------------- */
/** Guided wiring through Power up to Review (accepted OE4 screens, unchanged). */
async function toReview(page, paced = false) {
  await toWorkbench(page);
  await prepare(page);
  await orient(page);
  await connectAll(page);
  await attest(page);
  await powerBack(page, paced);
  await tap(btn(page, "Continue"));
  await settle(page);
}
async function submit(page) { await tap(btn(page, "Set up my node")); await settle(page, 400); }
async function untilDone(page, paced, max = 10) {
  for (let i = 0; i < max && await page.getByRole("heading", { name: "You did it." }).count() === 0; i += 1) {
    if (paced) await nextHub(page); else await page.waitForTimeout(600);
  }
  await page.getByRole("heading", { name: "You did it." }).waitFor({ timeout: 8000 });
  await settle(page, 200);
}
const opOf = (page) => page.evaluate(() => new URLSearchParams(window.location.hash.split("?")[1] ?? "").get("op"));
const event = async (page, name) => { await btn(page, name).evaluate((e) => e.click()); await page.waitForTimeout(250); };
const techSummary = (page) => page.locator(".ref-apply summary").filter({ hasText: "Technical details" }).first();
const toast = (page) => page.locator(".ref-toast");
const live = (page) => page.locator("[data-reward-live]").evaluate((e) => e.textContent.trim()).catch(() => null);
/** Document position of the Garden tabs: equal before, during and after the notification means no reflow. */
const anchorY = (page) => page.evaluate(() => { const t = document.querySelector('[role="tablist"]'); return t ? Math.round(t.getBoundingClientRect().top + window.scrollY) : null; });
const docH = (page) => page.evaluate(() => document.documentElement.scrollHeight);
const anim = (page, sel) => page.locator(sel).first().evaluate((e) => getComputedStyle(e).animationName);
async function boxes(page) {
  return page.evaluate(() => {
    const r = (s) => { const e = document.querySelector(s); if (!e) return null; const b = e.getBoundingClientRect(); return { x: b.x, y: b.y, w: b.width, h: b.height, bottom: b.bottom, right: b.right }; };
    return { toast: r(".ref-toast"), dock: r(".ngds-dock__list") ?? r(".ngds-dock"), capsule: r(".ngds-capsule") ?? r(".ngds-shell__float"), vw: window.innerWidth, vh: window.innerHeight, pos: document.querySelector(".ref-toast") && getComputedStyle(document.querySelector(".ref-toast")).position };
  });
}
const overlap = (a, b) => !!a && !!b && a.x < b.right && b.x < a.right && a.y < b.bottom && b.y < a.bottom;

/* ---------------- before: the OE4 build, captures only ---------------- */
if (!after) {
  await guarded("before", async () => {
    for (const size of [390, 1440]) {
      const page = await open({ size });
      await toWorkbench(page);
      await prepare(page);
      await orient(page);
      await tap(btn(page, "Connected"));
      await settle(page);
      await shot(page, `connect-active-${size}-light`);
      await connectAll(page);
      await attest(page);
      await powerBack(page);
      await tap(btn(page, "Continue"));
      await settle(page);
      await submit(page);
      await untilDone(page, false);
      await shot(page, `completion-${size}-light`);
      await tap(techSummary(page));
      await settle(page);
      await shot(page, `completion-technical-${size}-light`);
      await tap(btn(page, "Go to my garden"));
      await settle(page, 500);
      await event(page, "Event: sensor reading");
      await page.locator(".ref-reward").waitFor({ timeout: 3000 });
      await shot(page, `reward-${size}-light`, false);
      await page.waitForTimeout(4200);
      await shot(page, `garden-after-reward-${size}-light`);
      await page.context().close();
    }
    const pop = await open({ hw: "identical", inst: "populated", hash: "#/gardens/balcony-garden" });
    await settle(pop, 500);
    await shot(pop, "populated-garden-390-light");
    await pop.context().close();
    const empty = await open({});
    await tap(empty.getByRole("link", { name: "I'd rather create a garden first." }));
    await settle(empty);
    await empty.getByLabel("Garden name").fill("Herb Corner");
    await tap(btn(empty, "Create garden"));
    await settle(empty, 600);
    await shot(empty, "empty-garden-390-light");
    await empty.context().close();
  });
}

/* ---------------- after: OE5 checks and captures ---------------- */
if (after) {
  /* §2 Guided Wiring: no outer outline on the current row; geometry stable. */
  await guarded("wiring-row", async () => {
    for (const size of [390, 1440]) {
      const page = await open({ size });
      await toWorkbench(page);
      await prepare(page);
      await orient(page);
      await tap(btn(page, "Connected"));
      await settle(page);
      const rows = await page.locator(".ref-living__rows li").evaluateAll((lis) => lis.map((li) => {
        const row = li.querySelector(".ref-living__row");
        const cs = getComputedStyle(row);
        const b = row.getBoundingClientRect();
        const chip = li.querySelector(".ref-endchip");
        return { state: li.dataset.state, border: cs.borderTopColor, borderW: cs.borderTopWidth, x: Math.round(b.x), w: Math.round(b.width), h: Math.round(b.height), chip: chip && getComputedStyle(chip).borderTopColor, chipStyle: chip && getComputedStyle(chip).borderTopStyle };
      }));
      const cur = rows.find((r) => r.state === "current");
      const up = rows.find((r) => r.state === "upcoming");
      check(cur && cur.border === "rgba(0, 0, 0, 0)" && new Set(rows.map((r) => r.borderW)).size === 1, `${size}: the current row has no outer outline (transparent border of the same width as every row)`, cur);
      check(cur && up && cur.chip !== up.chip && cur.chipStyle === "solid" && up.chipStyle === "dashed", `${size}: endpoint highlighting stays on the current row`, { cur: cur?.chip, up: up?.chip });
      // Heights follow content (the current row shows its role glyph); position and width are shared.
      check(new Set(rows.map((r) => `${r.x}/${r.w}`)).size === 1, `${size}: every row keeps the same position and width`, rows.map((r) => `${r.state}:${r.x}/${r.w}/${r.h}`));
      results.metrics[`rows-${size}`] = rows.map((r) => `${r.state}:${r.x}/${r.w}/${r.h}`);
      check(/Connection 2 of/.test(await text(page.locator(".ref-living__where"))) && await page.locator(".ref-endline").count() > 0, `${size}: Connected still advances; the connection line is kept`);
      await shot(page, `connect-active-${size}-light`);
      // Correction semantics unchanged: a done connection can be reopened.
      await tap(btn(page, "Previous"));
      await settle(page);
      check(await btn(page, "Not connected yet").count() === 1, `${size}: a done connection can still be reopened`);
      await page.context().close();
    }
  });

  /* §3 Delayed success, seen live: blue operation aura hands over to green. */
  await guarded("completion-delayed", async () => {
    const page = await open({ size: 390, apply: "delayed", pace: "step" });
    await toReview(page, true);
    await submit(page);
    check(await h1(page) === "Bringing your node to life." && await page.locator('.ngds-anchor[data-operation="working"]').count() === 1, "working view unchanged (blue operation aura on the setup anchor)");
    await shot(page, "apply-working-390-light");
    await untilDone(page, true);
    const done = page.locator(".ref-done");
    check(await done.getAttribute("data-entry") === "transition", "live success: transition entry", await done.getAttribute("data-entry"));
    check(await anim(page, ".ref-done__aura--working") === "ref-done-out" && await anim(page, ".ref-done__check") === "ref-done-check", "blue aura fades out, the check appears");
    check(await page.locator(".ngds-anchor[data-operation]").count() === 0 && await page.locator(".ref-done__hero .ngds-art").count() === 1, "one centred board illustration replaces the operation anchor");
    const t = await text(done);
    check(/You did it\./.test(t) && /Your node is ready to grow with you\./.test(t), "headline and supporting text", t.slice(0, 120));
    check(await text(page.locator(".ref-done__place")) === "Kitchen Garden" && /Setup complete/.test(t), "node, garden and completion indication");
    check(await page.locator(".ref-done__readings").getAttribute("data-readings") === "pending" && /Your first readings will arrive automatically\./.test(t), "readings expected and pending: the will-arrive line");
    const p = await page.locator(".ref-done__actions .ngds-button").evaluateAll((l) => l.map((b) => { const r = b.getBoundingClientRect(); return { t: b.textContent.trim(), y: Math.round(r.y), w: Math.round(r.width) }; }));
    check(p.length === 2 && p[0].t === "Go to my garden" && p[1].t === "Set up another node" && p[0].y < p[1].y && p[0].w === p[1].w, "stacked actions: primary above secondary, same width", p);
    check((await fullWidth(btn(page, "Go to my garden"))).ok, "actions span the centred column");
    check(await page.locator(".ref-done__tech").evaluate((d) => !d.open) && !(await page.locator(".ref-done .ref-dl").isVisible()), "no technical summary card in the normal composition; details collapsed");
    check(await page.evaluate(() => document.activeElement?.id === "page-title"), "focus on the completion heading (announced politely)");
    await shot(page, "completion-transition-390-light");
    await tap(techSummary(page));
    await settle(page);
    const tech = await text(page.locator(".ref-done__techbody"));
    check(["Node identity", "Confirmed", "By your node's acknowledgement", "Command", "Config revision", "Registration generation", "Acknowledgement", "Config state", "Wiring plan"].every((k) => tech.includes(k)), "Technical details keep identity and confirmation provenance", tech.slice(0, 200));
    check(await posts(page) === 1, "one configuration request");
    await page.context().close();
  });

  /* §3 Immediate success, reopen, both actions. */
  await guarded("completion-immediate", async () => {
    const page = await open({ size: 390 });
    await toReview(page);
    await submit(page);
    await untilDone(page, false);
    check(await page.locator(".ref-done").getAttribute("data-entry") === "reveal", "immediate success: a single reveal, no handover");
    const op = await opOf(page);
    await tap(btn(page, "Go to my garden"));
    await settle(page, 500);
    check(/#\/gardens\/[^?]+/.test(page.url()), "Go to my garden opens the Garden", page.url());
    await page.goBack();
    await settle(page, 500);
    check(await page.locator(".ref-done").getAttribute("data-entry") === "settled" && await anim(page, ".ref-done__check") === "none", "reopened completion: settled, nothing replayed");
    await tap(btn(page, "Set up another node"));
    await settle(page, 400);
    check(/#\/start\?garden=/.test(page.url()) && /Let's connect a node\./.test(await h1(page)), "Set up another node opens node setup for this Garden", page.url());
    await page.evaluate((o) => { window.location.hash = `#/setup/apply?op=${o}`; }, op);
    await settle(page, 400);
    check(await page.locator(".ref-done").getAttribute("data-entry") === "settled", "opened again by its operation: still settled");
    await page.context().close();
  });

  /* §3.3 Observed-configuration success; replaced or re-registered operations never become success. */
  await guarded("completion-semantics", async () => {
    const page = await open({ size: 1440, apply: "lost_ack_observed" });
    await toReview(page);
    await submit(page);
    await untilDone(page, false, 20);
    await tap(techSummary(page));
    await settle(page);
    check(/By the configuration your node reported running/.test(await text(page.locator(".ref-done__techbody"))), "observed-configuration success names its confirmation source");
    await shot(page, "completion-observed-1440-light");
    await page.context().close();
    for (const [apply, head] of [["superseded", "A newer setup replaced this one."], ["generation_changed", "Your node started over."]]) {
      const p = await open({ size: 390, apply });
      await toReview(p);
      await submit(p);
      await p.getByRole("heading", { name: head }).waitFor({ timeout: 15000 });
      check(await p.locator(".ref-done").count() === 0 && await p.getByText("Setup complete").count() === 0, `${apply}: shown as ${head}, never as current success`);
      await p.context().close();
    }
  });

  /* §3.2 Reduced motion. */
  await guarded("completion-reduced", async () => {
    const page = await open({ size: 1440, apply: "delayed", pace: "step", reduced: true });
    await toReview(page, true);
    await submit(page);
    await untilDone(page, true);
    const names = await page.locator(".ref-done :is(.ref-done__aura, .ref-done__check)").evaluateAll((l) => l.map((e) => getComputedStyle(e).animationName));
    check(names.every((n) => n === "none"), "reduced motion: no aura or check animation", names);
    check(await page.locator(".ref-done__aura--working").evaluate((e) => getComputedStyle(e).opacity) === "0", "reduced motion: settled green state at once");
    await page.context().close();
  });

  /* §4 First Reading Reward: genuine reading, no reward for errors or unchanged events, lifecycle, no reflow. */
  await guarded("reward-reading", async () => {
    const page = await open({ size: 390 });
    await toReview(page);
    await submit(page);
    await untilDone(page, false);
    const op = await opOf(page);
    await tap(btn(page, "Go to my garden"));
    await settle(page, 500);
    const y0 = await anchorY(page);
    const h0 = await docH(page);
    await event(page, "Event: sensor error");
    await event(page, "Event without change");
    check(await toast(page).count() === 0 && !(await live(page)), "sensor error and unchanged event: no notification");
    const focusBefore = await page.evaluate(() => document.activeElement?.tagName);
    await event(page, "Event: sensor reading");
    await toast(page).waitFor({ timeout: 3000 });
    const tt = await text(toast(page));
    check(/Your first reading is in\./.test(tt) && /Received from Sensor Node\./.test(tt) && !/garden is live|is live/i.test(tt), "one notification naming the node", tt);
    check(await live(page) === "Your first reading is in. Received from Sensor Node.", "announced once through the polite status region", await live(page));
    check(await page.evaluate(() => !document.querySelector(".ref-toast").contains(document.activeElement)) && await page.evaluate(() => document.activeElement?.tagName) === focusBefore, "focus is not moved to the notification");
    const b = await boxes(page);
    check(b.pos === "fixed" && b.toast.bottom <= b.dock.y - 4 && b.toast.x >= 0 && b.toast.right <= b.vw, "floats above the dock, inside the viewport", b);
    check(!overlap(b.toast, b.capsule), "utility capsule (attention) stays clear");
    const hShown = await docH(page);
    check(await anchorY(page) === y0, "no content row inserted above the Garden content", { y0, y: await anchorY(page), h0, hShown });
    check(await page.getByRole("button", { name: /Add a node/ }).count() === 0, "populated Garden: no permanent Add-a-node action");
    await shot(page, "reward-390-light", false);
    // Keyboard: focus pauses the timer; Escape dismisses and returns focus to the page.
    await page.locator(".ref-toast__close").focus();
    await page.waitForTimeout(8000);
    check(await toast(page).count() === 1, "auto-dismiss paused while the notification has focus");
    await page.keyboard.press("Escape");
    await settle(page, 400);
    check(await toast(page).count() === 0 && !(await live(page)) && await page.evaluate(() => document.activeElement?.id === "ngds-main"), "Escape dismisses at once; focus returns to the page");
    check(await anchorY(page) === y0 && await docH(page) === hShown, "no reflow on dismissal (same position and page height)", { hShown, h: await docH(page) });
    await shot(page, "garden-after-reward-390-light");
    await event(page, "Event: sensor reading");
    await page.locator(".ngds-dock a").first().evaluate((a) => a.click());
    await settle(page, 400);
    await page.goBack();
    await settle(page, 500);
    check(await toast(page).count() === 0, "no repeat on a later reading, navigation or rerender");
    await page.evaluate((o) => { window.location.hash = `#/setup/apply?op=${o}`; }, op);
    await settle(page, 400);
    check(await page.locator(".ref-done__readings").getAttribute("data-readings") === "received" && /have arrived/.test(await text(page.locator(".ref-done__readings"))), "completion reopened after data: says the readings arrived, no promise");
    await page.context().close();
  });

  /* §4 Camera: ACK earns nothing; a stored snapshot does; automatic dismissal; desktop placement. */
  await guarded("reward-camera", async () => {
    const page = await open({ hw: "camera", size: 1440 });
    await page.locator('.ref-conn[data-path="running"] .ref-conn__card').click();
    await settle(page, 500);
    await tap(page.locator('.ref-nodecard[data-node="C4B7E2"] .ref-nodecard__card'));
    await settle(page, 500);
    await tap(btn(page, "Yes, that's my board"));
    await settle(page);
    if (await page.getByLabel("Name your garden").count()) { await page.getByLabel("Name your garden").fill("Kitchen Garden"); await tap(btn(page, "Create garden")); await settle(page); }
    await tap(btn(page, "Set up the camera"));
    await settle(page);
    await tap(btn(page, "Continue to review"));
    await settle(page, 500);
    await submit(page);
    await untilDone(page, false);
    check(await page.locator(".ref-done__readings").getAttribute("data-readings") === "snapshot_pending" && /first snapshot will arrive automatically/.test(await text(page.locator(".ref-done__readings"))), "camera-only: snapshot wording, no readings promise");
    check(await page.locator('.ref-done__hero [data-art="node_camera"], .ref-done__hero .ngds-art').count() >= 1, "camera board illustration");
    await shot(page, "completion-camera-1440-light");
    await tap(btn(page, "Go to my garden"));
    await settle(page, 500);
    await event(page, "Event: capture ACK");
    check(await toast(page).count() === 0, "capture ACK alone: no notification");
    await event(page, "Event: snapshot stored");
    await toast(page).waitFor({ timeout: 3000 });
    check(/Your first snapshot is in\./.test(await text(toast(page))) && await toast(page).getAttribute("data-kind") === "snapshot", "stored snapshot: snapshot notification");
    const b = await boxes(page);
    check(b.pos === "fixed" && !overlap(b.toast, b.dock) && !overlap(b.toast, b.capsule) && b.toast.right <= b.vw && b.toast.bottom <= b.vh, "desktop: lower right, clear of the side dock and the capsule", b);
    await shot(page, "reward-camera-1440-light", false);
    await page.mouse.move(5, 5);
    await page.waitForTimeout(7600);
    check(await toast(page).count() === 0, "dismisses itself after the reading interval");
    await page.context().close();
  });

  /* §4.5 Populated Garden: attribution to the new node only; manual dismissal; §5 no Add-a-node; Hardware entry. */
  await guarded("populated", async () => {
    const page = await open({ hw: "camera", inst: "populated", size: 390, hash: "#/gardens/balcony-garden" });
    await settle(page, 500);
    check(await page.getByRole("button", { name: /Add a node/ }).count() === 0 && await page.getByRole("tablist").count() === 1, "populated installation Garden: daily composition, no Add-a-node action");
    await shot(page, "populated-garden-390-light");
    const hwLink = page.locator(".ngds-dock a").filter({ hasText: "Hardware" });
    check(await hwLink.count() === 1, "Hardware in the dock is a real entry in the installation");
    await hwLink.evaluate((a) => a.click());
    await settle(page, 500);
    check(/Let's connect a node\./.test(await h1(page)), "Hardware opens node setup", await h1(page));
    await page.locator('.ref-conn[data-path="running"] .ref-conn__card').click();
    await settle(page, 500);
    await tap(page.locator('.ref-nodecard[data-node="C4B7E2"] .ref-nodecard__card'));
    await settle(page, 500);
    await tap(btn(page, "Yes, that's my board"));
    await settle(page);
    const balcony = page.getByRole("radio", { name: /Balcony Garden/ }).first();
    if (await balcony.count() && !(await balcony.isChecked())) { await balcony.click({ force: true }); await settle(page); }
    await tap(btn(page, "Set up the camera"));
    await settle(page);
    await tap(btn(page, "Continue to review"));
    await settle(page, 500);
    await submit(page);
    await untilDone(page, false);
    await tap(btn(page, "Go to my garden"));
    await settle(page, 500);
    const sel = page.getByLabel("Event node");
    const opts = await sel.locator("option").evaluateAll((o) => o.map((x) => x.value));
    const existing = opts.find((v) => v !== "C4B7E2");
    await sel.selectOption(existing);
    await settle(page, 200);
    await event(page, "Event: sensor reading");
    check(await toast(page).count() === 0, "the Garden's existing node reporting earns no reward for the new node");
    await sel.selectOption("C4B7E2");
    await settle(page, 200);
    await event(page, "Event: snapshot stored");
    await toast(page).waitFor({ timeout: 3000 });
    const name = await page.locator(".ref-toast").getAttribute("data-node");
    check(name === "C4B7E2" && !/Sensor Node/.test(await text(toast(page))), "attributed to the new camera node", await text(toast(page)));
    await shot(page, "reward-populated-390-light", false);
    await tap(page.getByRole("button", { name: "Dismiss notification" }));
    await settle(page, 400);
    check(await toast(page).count() === 0, "manual dismissal");
    await page.context().close();
  });

  /* §5.3 Empty Garden keeps a contextual Add a node; §5.4 running setups stay resumable, no duplicate. */
  await guarded("entry-points", async () => {
    const page = await open({ size: 390 });
    await tap(page.getByRole("link", { name: "I'd rather create a garden first." }));
    await settle(page);
    await page.getByLabel("Garden name").fill("Herb Corner");
    await tap(btn(page, "Create garden"));
    await settle(page, 600);
    check(await page.locator("[data-empty-garden]").count() === 1 && await btn(page, "Add a node").count() === 1, "empty Garden: contextual Add a node");
    await shot(page, "empty-garden-390-light");
    await tap(btn(page, "Add a node"));
    await settle(page, 400);
    check(/It will go into Herb Corner/.test(await body(page)), "Garden-first path continues into node setup for that Garden");
    await page.context().close();

    const run = await open({ size: 390, apply: "delayed", pace: "step" });
    await toReview(run, true);
    await submit(run);
    check(await h1(run) === "Bringing your node to life.", "setup running");
    await run.evaluate(() => { window.location.hash = "#/"; });
    await settle(run, 500);
    await run.evaluate(() => { const a = [...document.querySelectorAll("a")].find((x) => /#\/gardens\//.test(x.getAttribute("href") ?? "")); a?.click(); });
    await settle(run, 500);
    check(await run.getByRole("link", { name: "Check on this setup" }).count() === 1 && await run.getByRole("button", { name: /Add a node/ }).count() === 0, "running setup: its own resume link, no generic Add-a-node");
    await shot(run, "garden-running-setup-390-light");
    await tap(run.getByRole("link", { name: "Check on this setup" }));
    await settle(run, 400);
    check(await h1(run) === "Bringing your node to life.", "resume opens the same operation");
    await untilDone(run, true);
    check(await posts(run) === 1, "still one configuration request", await posts(run));
    await run.context().close();
  });

  /* Visual sweep: completion, technical details, notification, Garden after dismissal (390/1440, light/dark). */
  for (const size of [390, 1440]) for (const theme of ["light", "dark"]) {
    await guarded(`visual-${size}-${theme}`, async () => {
      const tag = `${size}-${theme}`;
      const page = await open({ size, theme });
      await toReview(page);
      await submit(page);
      await untilDone(page, false);
      await settle(page, 700);
      await shot(page, `completion-${tag}`);
      const flow = { completion: await noOverflow(page) };
      if (size !== 1440) flow.dock = await clearOfDock(page, btn(page, "Set up another node"));
      await tap(techSummary(page));
      await settle(page);
      await shot(page, `completion-technical-${tag}`);
      flow.technical = await noOverflow(page);
      await tap(btn(page, "Go to my garden"));
      await settle(page, 500);
      await event(page, "Event: sensor reading");
      await toast(page).waitFor({ timeout: 3000 });
      await settle(page, 400);
      await shot(page, `reward-${tag}`, false);
      const b = await boxes(page);
      flow.toast = size === 1440 ? !overlap(b.toast, b.dock) : b.toast.bottom <= b.dock.y - 4;
      await tap(page.getByRole("button", { name: "Dismiss notification" }));
      await settle(page, 400);
      await shot(page, `garden-after-reward-${tag}`);
      flow.garden = await noOverflow(page);
      check(Object.values(flow).every((v) => v === true || v?.ok === true), `${tag}: no overflow; actions and notification clear of the dock`, flow);
      await page.context().close();
    });
  }

  await guarded("runtime", async () => {
    check(errors.length === 0, "no page errors", errors.slice(0, 3));
  });
}

results.passed = results.checks.filter((c) => c.ok).length;
results.total = results.checks.length;
await writeFile(path.join(outDir, `oe5-${label}-results.json`), JSON.stringify(results, null, 2));
console.log(`${label}: ${results.passed}/${results.total}`);
for (const f of results.failures) console.log("FAIL", f);
await browser.close();
server.close();
