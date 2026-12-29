/**
 * P3-OE4 Guided Wiring & Review (2026-12-12): focused visual and
 * functional evidence for the redesigned Measurement continuation, the
 * guided wiring workspace (Prepare, Orient, Connect, Check, Power up),
 * Full plan with its expert path, and Review with Reading frequency.
 * NOT a CI test and not an exhaustive campaign; the model semantics are
 * pinned by scripts/test-ds-v2-first-oe3.mjs (group H) and the R1/R2
 * contracts. The earlier runners stay as the record of their builds.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe4-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * "before" (the accepted OE3 Wizard Polish build) only captures the same
 * screens with that build's controls; "after" captures and runs the
 * checks. Scope: Chromium, fixture hub, synthetic interaction,
 * deviceScaleFactor 1. It says nothing about real wiring or hardware.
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
  try { await fn(); } catch (e) { check(false, "completed without an exception", String(e).split("\n").slice(0, 2).join(" | ")); }
}

const SIZES = { 320: { width: 320, height: 568 }, 390: { width: 390, height: 844 }, 1440: { width: 1440, height: 900 } };
const errors = [];
async function open({ hw = "hub_usb", size = 390, theme = "light", reduced = false, pace = null } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`${base}?journey=first&theme=${theme}&hw=${hw}${pace ? `&pace=${pace}` : ""}#/start`);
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
const phase = (page) => page.locator(".ref-guided").getAttribute("data-phase");
const tabTo = async (page, name) => { await tap(page.getByRole("tab", { name })); await settle(page); };

/* ---------------- after: the new screens ---------------- */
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

/** One full guided journey with captures; the visual sweep reruns it per size and theme. */
async function journey({ size, theme, capture, checks = false }) {
  const page = await open({ size, theme });
  const tag = `${size}-${theme}`;
  const flow = {};
  await measurePair(page);
  if (capture) await shot(page, `measure-${tag}`);
  flow.measure = await noOverflow(page);
  await tap(page.locator("[data-continue]"));
  await settle(page);
  if (capture) await shot(page, `preparation-${tag}`);
  for (const b of await page.getByRole("button", { name: /^My .* matches$/ }).all()) { await tap(b); await settle(page); }
  await tap(page.locator(".ref-material").nth(0));
  await tap(page.locator(".ref-material").nth(1));
  await page.getByLabel("All power is disconnected.").first().check();
  await settle(page, 150);
  if (capture) await shot(page, `prepare-${tag}`);
  flow.prepare = await noOverflow(page);
  if (size !== 1440) flow.prepareDock = await clearOfDock(page, btn(page, "Everything's ready"));
  await tap(btn(page, "Everything's ready"));
  await settle(page);
  if (capture) await shot(page, `orient-${tag}`);
  flow.orient = await noOverflow(page);
  await orient(page);
  flow.connect = true;
  await connectAll(page, async (n, head) => {
    if (n === 0 && capture) await shot(page, `connect-shared-${tag}`);
    if (n === 2 && capture) await shot(page, `connect-${tag}`);
    if (/resistor/i.test(head) && capture) await shot(page, `connect-resistor-${tag}`);
    flow.connect = flow.connect && await noOverflow(page);
  });
  if (capture) await shot(page, `check-${tag}`);
  flow.check = await noOverflow(page);
  if (size !== 1440) flow.checkDock = await clearOfDock(page, btn(page, "Everything is checked"));
  await attest(page);
  if (await btn(page, "Continue to power up").count()) { await tap(btn(page, "Continue to power up")); await settle(page); }
  if (capture) await shot(page, `power-${tag}`);
  flow.power = await noOverflow(page);
  await tap(btn(page, "Power is back on"));
  await settle(page, 150);
  if (capture) await shot(page, `waiting-${tag}`);
  await page.getByText("Your node is back online.").waitFor({ timeout: 6000 });
  if (capture) await shot(page, `back-${tag}`);
  await tap(btn(page, "Continue"));
  await settle(page);
  if (capture) await shot(page, `review-${tag}`);
  flow.review = await noOverflow(page);
  if (size !== 1440) flow.reviewDock = await clearOfDock(page, btn(page, "Set up my node"));
  await tap(page.locator(".ref-freq__adjust > summary"));
  await settle(page);
  if (capture) await shot(page, `review-frequency-${tag}`);
  await tap(page.locator(".ref-rv details, .ref-rv .ngds-disclosure summary").filter({ hasText: "Technical details" }).first()).catch(() => {});
  if (checks) {
    check(Object.entries(flow).every(([, v]) => v === true || v?.ok === true), `${tag}: no horizontal overflow; primary actions clear of the dock`, Object.fromEntries(Object.entries(flow).filter(([, v]) => !(v === true || v?.ok === true))));
  }
  await page.context().close();
}

if (!after) {
  /* ---------------- before: the accepted OE3 Polish build, same screens ---------------- */
  await guarded("before-captures", async () => {
    for (const size of [390, 1440]) {
      const page = await open({ size });
      const tag = `${size}-light`;
      await measurePair(page);
      for (const m of ["air_temperature"]) if (await page.locator("[data-continue]").isDisabled()) { await tap(hw(page, m)); await settle(page); await confirmSensor(page); await back(page); }
      await shot(page, `measure-${tag}`);
      await tap(page.locator("[data-continue]"));
      await settle(page, 500);
      await shot(page, `prepare-${tag}`);
      await page.getByLabel("The USB cable and every power source are disconnected from the board").check();
      await tap(btn(page, "Everything's ready"));
      await settle(page);
      await shot(page, `orient-${tag}`);
      await tap(btn(page, "I found every label"));
      await settle(page);
      let n = 0;
      while (await btn(page, "I've done this").count() && n < 40) {
        if (n === 0) await shot(page, `connect-shared-${tag}`);
        if (n === 2) await shot(page, `connect-${tag}`);
        if (/resistor/i.test(await page.locator("#task-title").innerText().catch(() => ""))) await shot(page, `connect-resistor-${tag}`);
        await tap(btn(page, "I've done this"));
        await settle(page, 250);
        n += 1;
      }
      await shot(page, `check-${tag}`);
      const unticked = page.getByRole("checkbox", { checked: false });
      for (let i = 0; i < 12 && await unticked.count(); i += 1) { await unticked.first().check(); await page.waitForTimeout(60); }
      await tap(btn(page, "Everything is checked"));
      await settle(page);
      await shot(page, `power-${tag}`);
      await tap(btn(page, "I've reconnected power"));
      await settle(page, 150);
      await shot(page, `waiting-${tag}`);
      await btn(page, "Continue to review").waitFor({ timeout: 6000 });
      await shot(page, `back-${tag}`);
      await tabTo(page, "Full plan");
      await shot(page, `fullplan-${tag}`);
      await tabTo(page, /Step by step/);
      await tap(btn(page, "Continue to review"));
      await settle(page);
      await shot(page, `review-${tag}`);
      await page.context().close();
    }
  });
} else {
  /* ---------------- §3 Measurement ---------------- */
  await guarded("measurement", async () => {
    const page = await open();
    await hubToMeasure(page);
    await select(page, "water_temperature");
    await settle(page);
    check(await page.locator(".ref-sensorlist").count() === 0, "no confirmed-sensors summary");
    check(await page.locator("#measure-blocked").count() === 1, "a real blocking issue (DS18B20 unconfirmed) still has its summary");
    check(await page.locator("[data-continue]").isDisabled(), "…and wiring stays closed");
    await tap(hw(page, "water_temperature"));
    await settle(page);
    await confirmSensor(page);
    await back(page);
    check(await hw(page, "air_temperature").count() === 1 && await page.locator(`.ref-mtile:has([data-tile="air_temperature"])`).getAttribute("data-hw-state") !== "confirmed", "the chip-reported BME280 is not marked confirmed");
    check(!(await page.locator("[data-continue]").isDisabled()) && await page.locator("#measure-blocked").count() === 0, "chip-reported sensor: no Sensor Focus required to continue");
    const named = await page.getByRole("button", { name: /BME280 detected by its chip; you check its board while preparing to wire/ }).count();
    const doubled = await page.getByRole("button", { name: /detected detected/ }).count();
    check(named === 3 && doubled === 0, "screen readers hear the remaining board check once, on each of its three output tiles", { named, doubled });
    const fw = await fullWidth(page.locator("[data-continue]"));
    check(fw.ok, "Continue to wiring is full width", fw);
    await tap(page.locator("[data-continue]"));
    await settle(page);
    check(await page.locator("[data-preparation]").count() === 1 && await page.getByRole("tab").count() === 0, "preparation opens before any plan exists");
    check(await page.locator(".ref-living, .ref-pcard, .ref-oterm").count() === 0, "…with no connection instruction");
    check(/Check your BME280 board/.test(await body(page)) && await page.locator('[data-chipcheck] [data-claim]').count() >= 2, "the BME280's board compatibility is asked here, row by row");
    check(/ESP32 DevKit 30-pin|30-pin/.test(await text(page.locator(".ref-materials"))), "materials named from the resolution");
    await tap(page.getByRole("link", { name: "Mine looks different" }));
    await settle(page, 500);
    check(/#\/setup\/measure/.test(page.url()) && await page.locator(".ref-identify").count() === 1, "“Mine looks different” opens that sensor's Focus");
    await back(page);
    await tap(page.locator("[data-continue]"));
    await settle(page);
    await tap(btn(page, "My BME280 matches"));
    await settle(page);
    check(await page.getByRole("tab").count() === 2 && await h1(page) === "Let's get ready.", "confirming exactly those rows requests the plan; the workbench opens");
    await page.context().close();
  });

  /* ---------------- §4–§5 progress line, Prepare ---------------- */
  await guarded("prepare", async () => {
    const page = await open();
    await toWorkbench(page);
    const steps = await page.locator(".ref-progress > li").evaluateAll((l) => l.map((x) => [x.innerText.replace(/\s+/g, " ").trim().split(",")[0], x.dataset.state]));
    check(JSON.stringify(steps.map((s) => s[0].replace(/ (current|done|upcoming).*$/i, ""))).includes("Prepare") && steps.length === 5, "segmented progress: five phases", steps);
    check(await page.locator(".ref-progress button").count() === 1, "only the reached phase is reachable: no gate bypass");
    const names = await page.locator(".ref-material__name").allInnerTexts();
    check(names.length === 6 && names.includes("ESP32 DevKit") && names.some((n) => /4\.7/.test(n)) && names.includes("Connecting wires") && names.includes("Shared connections"), "material grid from the plan: board, sensors, resistor, wires, shared point", names);
    check(/0 of 6 ready/.test(await text(page.locator(".ref-materials__count"))), "nothing marked yet");
    await tap(page.locator(".ref-material").nth(1));
    check(await page.locator(".ref-material").nth(1).getAttribute("aria-pressed") === "true" && /1 of 6 ready/.test(await text(page.locator(".ref-materials__count"))), "tap marks a part ready");
    check(await btn(page, "Everything's ready").isDisabled(), "power-off confirmation is mandatory");
    await page.locator(".ref-guided").getByLabel("All power is disconnected.").check();
    check(!(await btn(page, "Everything's ready").isDisabled()), "marking parts is optional: power-off alone opens the next step");
    const fw = await fullWidth(btn(page, "Everything's ready"));
    check(fw.ok, "Everything's ready is full width", fw);
    await tap(btn(page, "Everything's ready"));
    await settle(page);
    check(await h1(page) === "Find your connections.", "Orient follows");
    await page.context().close();
  });

  /* ---------------- §6 Orient ---------------- */
  await guarded("orient", async () => {
    const page = await open();
    await toWorkbench(page);
    await prepare(page);
    const all = await body(page);
    check(!/Board view isn't available/.test(all) && !/My board's labels look different/.test(all), "no board-view box and no standalone label-mismatch link");
    check(await page.locator(".ref-ogroup, [data-ogroup]").count() >= 4 || await page.locator(".ref-oterm").count() >= 10, "groups for the board, each sensor and the resistor");
    const vcc = await text(page.locator(".ref-oterm").filter({ hasText: /^VCC/ }).first());
    check(/VIN/.test(vcc) && /3V3/.test(vcc), "the BME280's printed aliases are kept", vcc);
    check(await page.locator(".ref-oterm[data-optional]").count() >= 2 && /Only on some modules/.test(all), "optional terminals marked distinctly");
    const dsTiles = await page.locator('[data-group-id^="water_temp"] .ref-oterm, .ref-ogroup:has-text("water") .ref-oterm').allInnerTexts();
    check(!dsTiles.some((t) => /\bor (RED|BLACK|YELLOW|red|black|yellow)\b/.test(t)), "DS18B20 wire colours are not shown as aliases", dsTiles);
    check(/Wire colours vary between makers/.test(all) && /documentation/.test(all), "the person is sent to the sensor's documentation");
    check(/Between DQ/.test(all), "the resistor's placement from the plan");
    check(/Don't guess/.test(all), "no guessing: go back and check");
    check((await fullWidth(btn(page, "I've found the connections"))).ok, "I've found the connections is full width");
    await page.context().close();
  });

  /* ---------------- §7 Connect ---------------- */
  await guarded("connect", async () => {
    const page = await open();
    await toWorkbench(page);
    await prepare(page);
    await orient(page);
    const first = await h1(page);
    check(first === "Make a shared 3V3 point", "the shared point comes first", first);
    check(await page.locator(".ref-living__ends .ref-living__end").count() === 2, "both endpoints side by side");
    check(await btn(page, "Next").count() === 0 && await btn(page, "Next connection").count() === 0, "no extra Next on an open step");
    const where1 = await text(page.locator(".ref-living__where"));
    await tap(btn(page, "Connected"));
    await settle(page);
    const where2 = await text(page.locator(".ref-living__where"));
    check(/Connection 1 of 9/.test(where1) && /Connection 2 of 9/.test(where2), "one press of Connected records and advances", [where1, where2]);
    const doneRows = await page.locator('.ref-living__rows li[data-state="done"]').count();
    // Revisit, then correct the previous step.
    await tap(page.getByRole("button", { name: /Previous/ }));
    await settle(page);
    check(await btn(page, "Next connection").count() === 1 && await page.locator("[data-reopen]").count() === 1, "a completed step can be revisited and corrected");
    await tap(page.locator("[data-reopen]"));
    await settle(page);
    check(await btn(page, "Connected").count() === 1, "Not connected yet reopens it");
    await tap(btn(page, "Connected"));
    await settle(page);
    // Reach the resistor: the part sits in the topology between its endpoints.
    let guard = 0;
    while (!/resistor/i.test(await h1(page)) && guard < 12) { await tap(btn(page, "Connected")); await settle(page, 200); guard += 1; }
    check(/Add the resistor/.test(await h1(page)) && await page.locator('.ref-living__ends[data-part] [data-end="part"]').count() === 1, "the resistor is a step of its own, drawn between the ends");
    check(await page.locator('.ref-living__rows li[data-state="done"]').count() >= 1 && await page.locator('.ref-living__rows li[data-state="current"]').count() === 1, "completed rows subdued, the current one highlighted");
    // Tab switch keeps progress.
    const before = await text(page.locator(".ref-living__where"));
    await tabTo(page, "Full plan");
    check(await page.locator("[data-expert]").count() === 1 || await btn(page, "Back to guided wiring").count() === 1, "Full plan reachable from the guided step");
    await tabTo(page, "Guided wiring");
    check(await text(page.locator(".ref-living__where")) === before, "switching tabs preserves progress", before);
    const anim = await page.locator(".ref-living").evaluate((el) => [...el.querySelectorAll("*")].map((x) => getComputedStyle(x).animationName).filter((n) => n && n !== "none"));
    check(anim.length === 0, "no energised animation on the connection", anim);
    void doneRows;
    await page.context().close();
  });

  /* ---------------- §9 Final check; correction invalidates ---------------- */
  await guarded("final-check", async () => {
    const page = await open();
    await toWorkbench(page);
    await prepare(page);
    await orient(page);
    await connectAll(page);
    check(await h1(page) === "One last look.", "final inspection after the last connection");
    check(await page.locator('.ref-progress button:has-text("Power up")').count() === 0, "Power up stays closed until the explicit check");
    const items = await page.locator(".ref-inspect [data-check]").allInnerTexts();
    check(items.some((t) => /4\.7 kΩ resistor/.test(t) && /Between DQ \(the wire to D4\) and your shared 3V3 point/.test(t)), "plan-derived items: the resistor with its placement", items.length);
    check(items.some((t) => /SDO and CSB/.test(t)), "free terminals named");
    check(/NodeGarden can't see wires: this is your check/.test(await body(page)), "the attestation is explained before the action");
    check((await fullWidth(btn(page, "Everything is checked"))).ok, "Everything is checked is full width");
    await attest(page);
    check(await h1(page) === "Power up your node.", "one deliberate attestation opens Power up");
    await tap(page.locator('.ref-progress button:has-text("Check")'));
    await settle(page);
    check(/Checked by you/.test(await body(page)) && await btn(page, "Continue to power up").count() === 1 && await btn(page, "Everything is checked").count() === 0, "revisited: recorded as checked by you, not asked twice");
    // Correct a step: the check and the power-up opening are withdrawn.
    await tap(page.locator('.ref-progress button:has-text("Connect")'));
    await settle(page);
    await tap(page.locator("[data-reopen]"));
    await settle(page);
    check(await page.locator('.ref-progress li[data-state="done"]:has-text("Check")').count() === 0, "a correction invalidates the final check");
    await tap(btn(page, "Connected"));
    await settle(page);
    let g = 0;
    while (await btn(page, /^(Next connection|Continue to final check)$/).count() && !/One last look/.test(await h1(page)) && g < 12) { await tap(btn(page, /^(Next connection|Continue to final check)$/)); await settle(page, 200); g += 1; }
    check(await h1(page) === "One last look." && await btn(page, "Everything is checked").count() === 1, "…and asks for it again");
    await page.context().close();
  });

  /* ---------------- §10 Power up: fresh announcement only (R1 F3 carried forward) ---------------- */
  await guarded("power", async () => {
    const page = await open({ pace: "step" });
    await toWorkbench(page);
    await prepare(page);
    await orient(page);
    await connectAll(page);
    await attest(page);
    check(await h1(page) === "Power up your node." && (await fullWidth(btn(page, "Power is back on"))).ok, "Power up: one full-width action");
    await tap(btn(page, "Power is back on"));
    await settle(page, 250);
    check(/Waiting for your node/.test(await body(page)) && !/back online/.test(await body(page)), "the node's earlier record is not taken as coming back");
    check(await btn(page, "Continue").count() === 0, "…so there is no Continue");
    check(!/%|[0-9]+ of [0-9]+ seconds/.test(await text(page.locator(".ref-power"))), "no invented progress");
    check(await page.locator(".ref-power details, .ref-power summary").count() >= 1, "contextual help while waiting");
    await nextHub(page, 3);
    await page.getByText("Your node is back online.").waitFor({ timeout: 6000 });
    const t = await body(page);
    check(/Your hub can communicate with it again/.test(t) && !/restarted|sensors work|wired correctly/i.test(t), "success says communication only: no restart, sensor or wiring claim");
    await page.context().close();
  });

  /* ---------------- §8 Full plan and the expert path ---------------- */
  await guarded("full-plan-expert", async () => {
    const page = await open();
    await toWorkbench(page);
    await tabTo(page, "Full plan");
    const all = await body(page);
    check(/Shared connections/.test(all) && await page.locator(".ref-pcard").count() >= 2, "compact cards: shared connections and each sensor");
    check(/SDO/.test(all) && /VIN/.test(all) && /4\.7 kΩ/.test(all) && /3\.3 V|3V3/.test(all), "exact labels, aliases, free terminals, parts and voltage kept");
    await shot(page, "fullplan-390-light");
    const go = btn(page, "Continue to final check");
    check(await go.isDisabled() && await page.locator("[data-expert]").getByLabel("All power is disconnected.").count() === 1, "expert path still requires power-off");
    check((await fullWidth(go)).ok, "Continue to final check is full width");
    await page.locator("[data-expert]").getByLabel("All power is disconnected.").check();
    await tap(go);
    await settle(page);
    check(await h1(page) === "One last look.", "…then the same final inspection");
    const progress = await page.locator(".ref-progress > li").evaluateAll((l) => l.map((x) => x.dataset.state));
    check(progress[3] === "current" && progress[4] === "upcoming", "power-up still ahead", progress);
    await tabTo(page, "Full plan");
    check(await btn(page, "Back to guided wiring").count() === 1, "Full plan records the expert completion once");
    await tabTo(page, "Guided wiring");
    await attest(page);
    await powerBack(page);
    await tap(btn(page, "Continue"));
    await settle(page);
    const wiring = page.locator("[data-wiring]");
    check(await wiring.getAttribute("data-wiring") === "full_plan" && /Wired from the full plan/.test(await text(wiring)), "Review names the expert path, not guided steps");
    await page.context().close();
  });

  /* ---------------- §11–§13 Review ---------------- */
  await guarded("review", async () => {
    const page = await open();
    await toWorkbench(page);
    await prepare(page);
    await orient(page);
    await connectAll(page);
    await attest(page);
    await powerBack(page);
    await tap(btn(page, "Continue"));
    await settle(page);
    check(await h1(page) === "Ready to grow.", "Ready to grow.");
    check(/Kitchen Garden/.test(await body(page)) && await page.getByText("System", { exact: true }).count() === 0, "Garden shown; no pseudo-System");
    const inst = await page.locator(".ref-rv-tile").evaluateAll((l) => l.map((x) => x.dataset.instance));
    check(inst.length === 4 && inst.filter((i) => /bme280/.test(i)).length === 3 && new Set(inst).size === 2, "four measurement tiles from two physical sensors", inst);
    check(/4 measurements from 2 sensors/.test(await body(page)), "the BME280 counted once");
    const w = await text(page.locator("[data-wiring]"));
    check(/Wiring completed/.test(w) && /Checked by you · Node communicating again/.test(w) && await page.locator('[data-wiring="guided"]').count() === 1, "concise guided wiring status", w);
    check(await page.locator(".ref-freq__value").innerText() === "30 seconds", "Reading frequency: the actual value");
    await tap(page.locator(".ref-freq__adjust > summary"));
    await settle(page);
    const selects = page.locator(".ref-freq__adjust select");
    check(await selects.count() === 2, "one control per physical sensor", await selects.count());
    await selects.first().selectOption({ index: 2 });
    await settle(page);
    check(await page.locator(".ref-freq__value").getAttribute("data-interval") === "mixed" && /Different per sensor/.test(await text(page.locator(".ref-freq"))), "differing intervals said accurately");
    check(await page.locator('[data-wiring="guided"]').count() === 1 && await btn(page, "Set up my node").count() === 1, "an interval edit keeps the wiring evidence");
    check(/What will be sent/.test(await body(page)) || await page.getByText("Technical details").count() === 1, "factual review in Technical details");
    check((await fullWidth(btn(page, "Set up my node"))).ok, "Set up my node is full width");
    // Single submission, no duplicate on reopen.
    await tap(btn(page, "Set up my node"));
    await settle(page, 500);
    check(await posts(page) === 1, "one configuration request");
    await page.evaluate(() => { window.location.hash = "#/setup/review"; });
    await settle(page, 500);
    check(await posts(page) === 1 && /already sent|once this one has finished/.test(await body(page)), "reopening Review does not resend", await posts(page));
    await page.context().close();
  });

  /* ---------------- Camera-only regression ---------------- */
  await guarded("camera", async () => {
    const page = await open({ hw: "camera" });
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
    const cam = { snapshot: await page.getByLabel("Snapshot size", { exact: true }).count(), freq: await page.locator("#rv-freq").count(), wiring: await page.locator("[data-wiring]").count(), h1: await h1(page) };
    check(cam.snapshot === 1 && cam.freq === 0 && cam.wiring === 0 && cam.h1 === "Ready to grow.", "camera path: camera settings, no sensor frequency or wiring", cam);
    await shot(page, "review-camera-390-light");
    await page.context().close();
  });

  /* ---------------- Keyboard, reduced motion ---------------- */
  await guarded("keyboard-motion", async () => {
    const page = await open({ size: 1440, reduced: true, pace: "step" });
    await toWorkbench(page);
    await prepare(page);
    check(await page.evaluate(() => document.activeElement?.id === "page-title"), "focus moves to the new phase heading");
    await orient(page);
    await btn(page, "Connected").focus();
    await page.keyboard.press("Enter");
    await settle(page);
    check(/Connection 2 of 9/.test(await text(page.locator(".ref-living__where"))), "keyboard: Enter on Connected advances");
    await connectAll(page);
    await attest(page);
    await tap(btn(page, "Power is back on"));
    await settle(page, 200);
    const dur = await page.locator(".ref-hero").evaluate((e) => [...e.querySelectorAll("*"), e].map((x) => getComputedStyle(x).animationDuration).filter((d) => d !== "0s"));
    check(dur.length === 0, "the waiting aura is still under reduced motion", dur);
    await page.context().close();
  });

  /* ---------------- Visual sweep: 320 / 390 / 1440, light and dark ---------------- */
  for (const size of [320, 390, 1440]) for (const theme of ["light", "dark"]) {
    await guarded(`visual-${size}-${theme}`, () => journey({ size, theme, capture: true, checks: true }));
  }

  await guarded("runtime", async () => {
    check(errors.length === 0, "no page errors", errors.slice(0, 3));
  });
}

results.passed = results.checks.filter((c) => c.ok).length;
results.total = results.checks.length;
await writeFile(path.join(outDir, `oe4-${label}-results.json`), JSON.stringify(results, null, 2));
console.log(`${label}: ${results.passed}/${results.total}`);
for (const f of results.failures) console.log("FAIL", f);
await browser.close();
server.close();
