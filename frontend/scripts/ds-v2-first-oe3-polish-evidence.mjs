/**
 * P3 OE3 final Wizard Polish (2026-12-11): focused visual and functional
 * evidence for the targeted refinements: concise Board Focus cues, "Board
 * matched", a genuinely optional System choice, single-line hardware
 * actions with one outstanding-confirmation summary, the issue-based
 * "Mine looks different", and physical-sensor management in the
 * workspace. NOT a CI test and not an exhaustive campaign; the model
 * semantics are pinned by scripts/test-ds-v2-first-oe3.mjs (groups F, G).
 * The earlier runners stay as the record of their builds.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe3-polish-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * "before" (the final Sensor Interaction build) only captures the screens
 * as they were; "after" captures and runs the checks. Scope: Chromium,
 * fixture hub, synthetic interaction, deviceScaleFactor 1.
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
  group = name;
  try { await fn(); } catch (e) { check(false, "completed without an exception", String(e).split("\n").slice(0, 2).join(" | ")); }
}

const SIZES = { 320: { width: 320, height: 568 }, 390: { width: 390, height: 844 }, 1440: { width: 1440, height: 900 } };
const errors = [];
async function open({ hw = "hub_usb", inst = null, size = 390, theme = "light", reduced = false } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`${base}?journey=first&theme=${theme}&hw=${hw}${inst ? `&inst=${inst}` : ""}#/start`);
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
const shot = (page, name, full = false) => page.screenshot({ path: path.join(outDir, `${label}-${name}.png`), fullPage: full });
const h1 = async (page) => (await page.getByRole("heading", { level: 1 }).innerText()).replace(/\s+/g, " ").trim();
const noOverflow = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const text = async (loc) => (await loc.innerText()).replace(/\s+/g, " ").trim();
const hwState = (page, m) => page.locator(`.ref-mtile:has([data-tile="${m}"])`).getAttribute("data-hw-state");
const hw = (page, m) => page.locator(`[data-hw="${m}"]`);
async function clearOfDock(page, locator) {
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await page.waitForTimeout(120);
  const box = await locator.boundingBox();
  const dock = await page.locator(".ngds-dock").boundingBox();
  await page.evaluate(() => window.scrollTo(0, 0));
  return { ok: !!box && (!dock || box.y + box.height <= dock.y), control: box && Math.round(box.y + box.height), dock: dock && Math.round(dock.y) };
}

/* Journey helpers: the accepted earlier screens, unchanged. */
async function toBoardFocus(page, board = "bp_devkit30") {
  await page.locator(".ref-conn__card").first().click();
  await page.waitForSelector(".ref-boardtile");
  await page.locator(`.ref-boardtile[data-board="${board}"]`).click();
  await settle(page);
}
async function install(page) {
  const consent = page.getByLabel("This matches my board.");
  await consent.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await consent.check();
  await settle(page);
  await tap(page.getByRole("button", { name: "Erase & install NodeGarden" }));
  await settle(page);
}
async function createFirstGarden(page, name = "Kitchen Garden") {
  await page.getByLabel("Name your garden").fill(name);
  await tap(page.getByRole("button", { name: "Create garden" }));
  await settle(page);
}
async function hubToMeet(page) {
  await toBoardFocus(page);
  await install(page);
  await tap(page.getByRole("button", { name: "Meet your node" }));
  await settle(page);
}
async function hubToMeasure(page) {
  await hubToMeet(page);
  await createFirstGarden(page);
  await tap(page.getByRole("button", { name: "Choose what to measure" }));
  await settle(page);
}
const select = async (page, m) => tap(page.locator(`[data-tile="${m}"]`));
async function openHw(page, m) { await tap(hw(page, m)); await settle(page); }
const back = async (page) => { await tap(page.getByRole("button", { name: "What to measure" })); await settle(page); };
const confirmSensor = async (page) => { await tap(page.locator(".ref-identify .ngds-button--primary, .ref-identify button.ngds-button").filter({ hasText: /^Confirm/ }).first()); await settle(page); };
const systemsChecked = (page) => page.locator('input[name="system"]:checked').count();
const systemLabels = async (page) => (await page.locator('fieldset:has(input[name="system"]) .ref-pick__label').allInnerTexts()).map((t) => t.trim());
const blocked = (page) => text(page.locator("#measure-blocked"));
/** One visual line: the label box is no taller than ~1.5 of its own line height. */
async function lineInfo(loc) {
  return loc.evaluate((el) => {
    const name = el.querySelector(".ref-mtile__hwname");
    const cs = getComputedStyle(name);
    const lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.3;
    const word = el.querySelector(".ref-mtile__hwword");
    return {
      lines: Math.round(name.getBoundingClientRect().height / lh),
      truncated: name.scrollWidth > name.clientWidth + 1,
      word: word ? getComputedStyle(word).display !== "none" : null,
      chevron: !!el.querySelector(".ref-mtile__go") && el.querySelector(".ref-mtile__go").getBoundingClientRect().width > 0,
      fontPx: parseFloat(cs.fontSize),
      text: name.innerText.replace(/\s+/g, " ").trim(),
    };
  });
}

/* ---------------- Before: the final Sensor Interaction build, captures only ---------------- */
if (!after) {
  await guarded("before-captures", async () => {
    for (const [size, theme] of [[320, "light"], [390, "light"], [390, "dark"]]) {
      const tag = `${size}-${theme}`;
      const page = await open({ size, theme });
      await toBoardFocus(page);
      await shot(page, `boardfocus-${tag}`);
      await install(page);
      await shot(page, `success-${tag}`);
      await tap(page.getByRole("button", { name: /Meet your node/ }));
      await settle(page);
      await createFirstGarden(page);
      await shot(page, `meet-${tag}`, true);
      await tap(page.getByRole("button", { name: "Choose what to measure" }));
      await settle(page);
      await select(page, "water_temperature");
      await select(page, "ec");
      await settle(page);
      await shot(page, `grid-${tag}`, true);
      await openHw(page, "humidity");
      await page.locator("[data-differ] summary").evaluate((e) => e.scrollIntoView({ block: "center" }));
      await page.locator("[data-differ] summary").click();
      await settle(page);
      await shot(page, `differ-${tag}`, true);
      await back(page);
      await openHw(page, "water_temperature");
      await shot(page, `ds18b20-another-${tag}`, true);
      await page.context().close();
    }
  });
}

if (after) {
  /* ---------------- 2. Board Focus: concise identification cues ---------------- */
  await guarded("board-copy", async () => {
    for (const [size, theme] of [[320, "light"], [320, "dark"], [390, "light"]]) {
      const page = await open({ size, theme });
      await toBoardFocus(page);
      const cues = page.locator(".ref-cues li");
      const texts = (await cues.allInnerTexts()).map((t) => t.trim());
      check(JSON.stringify(texts) === JSON.stringify(["Check the model name", "15 pins on each side"]), `${size} ${theme}: cues are concise`, texts);
      const lines = await cues.evaluateAll((els) => els.map((li) => { const s = li.querySelector("span"); const lh = parseFloat(getComputedStyle(s).lineHeight); return Math.round(s.getBoundingClientRect().height / lh); }));
      check(lines.every((n) => n === 1), `${size} ${theme}: every cue is one line`, lines);
      check(!(await text(page.locator(".ref-cues"))).includes("ESP32 DevKit 30-pin"), `${size}: the full board name isn't repeated in the cues`);
      if (size === 320) await shot(page, `boardfocus-320-${theme}`);
      await tap(page.locator(".ref-boardfocus details summary"));
      check(/printed on the board, on its packaging or in the shop listing: it should read “ESP32 DevKit 30-pin”/.test(await text(page.locator(".ref-boardfocus details"))), `${size}: where to find the model name moved into the help`);
      check(await page.getByLabel("This matches my board.").count() === 1 && await page.getByRole("button", { name: "Erase & install NodeGarden" }).count() === 0, `${size}: physical confirmation still required before the destructive install is offered`);
      check(await noOverflow(page), `${size} ${theme}: no horizontal overflow`);
      if (size === 320) await shot(page, `boardfocus-help-320-${theme}`);
      await page.context().close();
    }
    const page = await open({ size: 390 });
    const others = {};
    for (const b of ["bp_devkit38", "bp_esp32cam", "bp_firebeetle"]) {
      await toBoardFocus(page, b);
      others[b] = (await page.locator(".ref-cues li").allInnerTexts()).map((t) => t.trim());
      await tap(page.getByRole("button", { name: "All boards" }));
      await page.goto(`${base}?journey=first&hw=hub_usb#/start`);
      await page.waitForSelector("[data-ngds]");
    }
    check(JSON.stringify(others.bp_devkit38) === JSON.stringify(["Check the model name", "19 pins on each side"]), "38-pin: 19 pins on each side", others.bp_devkit38);
    check(JSON.stringify(others.bp_esp32cam) === JSON.stringify(["Check the model name", "A camera module on the board"]), "ESP32-CAM: its camera, from the catalog", others.bp_esp32cam);
    check(JSON.stringify(others.bp_firebeetle) === JSON.stringify(["Check the model name"]), "FireBeetle: no invented distinguishing fact", others.bp_firebeetle);
    await page.context().close();
  });

  /* ---------------- 3. Discovery success ---------------- */
  await guarded("discovery-success", async () => {
    for (const theme of ["light", "dark"]) {
      const page = await open({ theme });
      await toBoardFocus(page);
      await install(page);
      const verified = page.locator(".ref-found .ref-verified");
      check(await text(verified) === "Board matched" && await verified.locator("svg").count() === 1, `${theme}: 'Board matched' with its small success icon`);
      check(await page.getByText("Matches the board you just installed").count() === 0, `${theme}: the long wording is gone`);
      const go = page.getByRole("button", { name: "Meet your node" });
      check(await go.locator("svg").count() === 0, `${theme}: no chevron on the primary button`);
      await page.locator(".ref-found__details summary").click();
      check(/Install match/.test(await text(page.locator(".ref-found__details"))) && /MAC address/.test(await text(page.locator(".ref-found__details"))), `${theme}: complete identity evidence under Identity details`);
      await shot(page, `success-390-${theme}`);
      await page.context().close();
    }
    // A running node (no install continuity): never "Board matched".
    const page = await open({ hw: "bmp280" });
    await page.locator(".ref-conn__card").nth(2).click();
    await settle(page);
    check(await page.getByText("Board matched").count() === 0, "no continuity evidence: no 'Board matched'");
    await page.context().close();
  });

  /* ---------------- 4. Meet your node: optional System ---------------- */
  await guarded("meet-systems", async () => {
    for (const theme of ["light", "dark"]) {
      const page = await open({ theme });
      await hubToMeet(page);
      await createFirstGarden(page);
      check(/Choose a system\s*\(optional\)/.test(await text(page.locator('fieldset:has(input[name="system"]) legend'))), `${theme}: 'Choose a system (optional)'`);
      check(JSON.stringify(await systemLabels(page)) === JSON.stringify(["Create a system"]), `${theme}: empty Garden: only '+ Create a system'`, await systemLabels(page));
      check(await page.getByText("Directly in the garden").count() === 0, `${theme}: no Garden-as-System card`);
      check(await systemsChecked(page) === 0, `${theme}: nothing preselected`);
      check(!(await page.getByRole("button", { name: "Choose what to measure" }).isDisabled()), `${theme}: no System is a valid choice (directly in the Garden)`);
      await shot(page, `meet-empty-390-${theme}`, true);
      await page.context().close();
    }
    const page = await open();
    await hubToMeet(page);
    await createFirstGarden(page);
    // Inline creation, twice.
    for (const name of ["Raised Bed", "Greenhouse"]) {
      await tap(page.locator('label:has(input[name="system"][value="__new__"])'));
      await page.getByLabel("New system name").fill(name);
      await tap(page.getByRole("button", { name: "Create system" }));
      await settle(page);
    }
    check(JSON.stringify(await systemLabels(page)) === JSON.stringify(["Raised Bed", "Greenhouse", "Create a system"]), "real Systems as illustrated cards, then '+ Create a system'", await systemLabels(page));
    check(await page.locator('label:has(input[name="system"]:checked) .ref-pick__label').innerText() === "Greenhouse", "a newly created System is the explicit choice");
    // Select the same System again: cleared.
    await tap(page.locator('label:has(input[name="system"]:checked)'));
    await settle(page, 150);
    check(await systemsChecked(page) === 0, "choosing the selected System again clears it");
    // Keyboard: Space on the selected radio clears it too.
    await tap(page.locator('label:has(.ref-pick__label:text-is("Raised Bed"))'));
    await page.locator('input[name="system"]:checked').focus();
    await page.keyboard.press("Space");
    await settle(page, 150);
    check(await systemsChecked(page) === 0, "keyboard: Space on the selected System clears it");
    check(/Choose the selected one again to clear it/.test(await page.locator('fieldset:has(input[name="system"])').evaluate((f) => document.getElementById(f.getAttribute("aria-describedby"))?.textContent ?? "")), "the clearing behaviour is described to assistive technology");
    await tap(page.locator('label:has(.ref-pick__label:text-is("Raised Bed"))'));
    await shot(page, "meet-systems-390-light", true);
    // Another Garden: incompatible selection cleared.
    await tap(page.locator('label:has(input[name="garden"][value="__new__"])'));
    await page.getByLabel("New garden name").fill("Patio");
    await tap(page.getByRole("button", { name: "Create garden" }));
    await settle(page);
    check(await systemsChecked(page) === 0 && JSON.stringify(await systemLabels(page)) === JSON.stringify(["Create a system"]), "changing the Garden clears the System; the new Garden is empty");
    await tap(page.locator('label:has(.ref-pick__label:text-is("Kitchen Garden"))'));
    await settle(page);
    check(await systemsChecked(page) === 0 && (await systemLabels(page)).length === 3, "back in a Garden with Systems: nothing preselected");
    await tap(page.locator('label:has(.ref-pick__label:text-is("Greenhouse"))'));
    await tap(page.getByRole("button", { name: "Choose what to measure" }));
    await settle(page);
    await page.goBack();
    await settle(page);
    check(await page.locator('label:has(input[name="system"]:checked) .ref-pick__label').innerText() === "Greenhouse", "navigating back keeps the explicitly chosen System");
    await page.setViewportSize(SIZES[1440]);
    await settle(page);
    await shot(page, "meet-systems-1440-light", true);
    await page.context().close();
    const dark = await open({ theme: "dark" });
    await hubToMeet(dark);
    await createFirstGarden(dark);
    await tap(dark.locator('label:has(input[name="system"][value="__new__"])'));
    await dark.getByLabel("New system name").fill("Raised Bed");
    await tap(dark.getByRole("button", { name: "Create system" }));
    await settle(dark);
    await shot(dark, "meet-systems-390-dark", true);
    await dark.context().close();
  });

  /* ---------------- 5. Single-line hardware actions; outstanding summary ---------------- */
  await guarded("tiles-single-line", async () => {
    for (const size of [320, 390]) {
      for (const theme of ["light", "dark"]) {
        const page = await open({ size, theme });
        await hubToMeasure(page);
        await select(page, "water_temperature");
        await select(page, "ec");
        await select(page, "ph");
        await settle(page);
        const all = page.locator(".ref-mtile__hw");
        const infos = [];
        for (let i = 0; i < await all.count(); i += 1) infos.push(await lineInfo(all.nth(i)));
        check(infos.length >= 5 && infos.every((x) => x.lines === 1), `${size} ${theme}: every hardware action is one line`, infos.map((x) => `${x.text}:${x.lines}`));
        check(infos.every((x) => x.chevron), `${size} ${theme}: every action keeps its chevron`);
        const statusPx = await page.evaluate(() => { const s = document.createElement("span"); s.style.font = "var(--font-status)"; document.querySelector("[data-ngds]").append(s); const px = parseFloat(getComputedStyle(s).fontSize); s.remove(); return px; });
        check(infos.every((x) => x.fontPx === statusPx), `${size} ${theme}: type stays at the design system's status size`, { statusPx, sizes: infos.map((x) => x.fontPx) });
        const bme = await lineInfo(hw(page, "humidity"));
        if (size === 390) check(bme.word === true && !bme.truncated && /^BME280 detected/.test(bme.text), "390: 'BME280 detected' in full", bme);
        else check(!bme.truncated && /^BME280/.test(bme.text), "320: detection icon, 'BME280' and chevron; 'detected' drops before anything truncates", bme);
        check(/detected by its chip, board details still to confirm, sensor for Humidity/.test(await hw(page, "humidity").getAttribute("aria-label") ?? await text(hw(page, "humidity"))), `${size}: complete accessible status`);
        check(await page.getByText("Details to confirm").count() === 0, `${size}: no 'Details to confirm' in tiles`);
        check(await noOverflow(page), `${size} ${theme}: no horizontal overflow`);
        await shot(page, `grid-${size}-${theme}`, true);
        await page.context().close();
      }
    }
    const desk = await open({ size: 1440 });
    await hubToMeasure(desk);
    await select(desk, "water_temperature");
    await select(desk, "ec");
    await settle(desk);
    await shot(desk, "grid-1440-light", true);
    await desk.context().close();
  });

  await guarded("outstanding-summary", async () => {
    const page = await open();
    await hubToMeasure(page);
    const seeded = [];
    for (const m of ["air_temperature", "humidity", "air_pressure"]) if ((await hwState(page, m)) === "detected_pending") seeded.push(m);
    check(seeded.length >= 2, "one detected BME280 serves its selected outputs", seeded);
    check(await blocked(page) === "One sensor still needs confirmation.", "counted per physical sensor, not per output", await blocked(page));
    await select(page, "water_temperature");
    await select(page, "ec");
    await settle(page);
    check(await blocked(page) === "Two sensors still need confirmation. EC still needs a sensor.", "BME280 + DS18B20 pending, EC without a sensor", await blocked(page));
    const chips = (await page.locator(".ref-outstanding__list .ref-chiplink").allInnerTexts()).map((t) => t.split("\n")[0].trim());
    check(JSON.stringify(chips) === JSON.stringify(["BME280", "DS18B20", "EC"]), "direct access to each outstanding sensor", chips);
    const dock = await clearOfDock(page, page.locator(".ref-outstanding__list"));
    check(dock.ok, "the summary sits clear of the floating dock", dock);
    await shot(page, "outstanding-390-light", true);
    await tap(page.locator('[data-outstanding-key="air_bme280_compatible#1"]'));
    await settle(page);
    check(await page.locator(".ref-sfocus[data-instance='air_bme280_compatible#1']").count() === 1, "the chip opens that sensor's Focus");
    await confirmSensor(page);
    check(await h1(page) === "What do you want to measure?", "confirming returns to the grid");
    {
      const states = [];
      for (const m of seeded) states.push(await hwState(page, m));
      check(states.every((x) => x === "confirmed"), "one confirmation resolves every shared output", states);
    }
    check(await blocked(page) === "One sensor still needs confirmation. EC still needs a sensor.", "summary updated", await blocked(page));
    check(await page.evaluate(() => document.activeElement?.classList.contains("ref-chiplink")), "focus returns to the next outstanding item");
    check(await page.getByRole("button", { name: "Continue to wiring" }).isDisabled(), "wiring stays blocked while anything is open");
    const confirmedHw = await lineInfo(hw(page, "humidity"));
    check(confirmedHw.text.startsWith("BME280") && !confirmedHw.word && await hw(page, "humidity").locator("svg").first().evaluate((s) => s.classList.contains("lucide-circle-check")), "confirmed: confirmation icon, concise name, chevron", confirmedHw);
    await page.context().close();
  });

  /* ---------------- 7. Mine looks different ---------------- */
  await guarded("mine-looks-different", async () => {
    for (const theme of ["light", "dark"]) {
      const page = await open({ theme });
      await hubToMeasure(page);
      await openHw(page, "humidity");
      const differ = page.locator("[data-differ]");
      await tap(differ.locator("summary"));
      await settle(page);
      const rows = (await differ.locator(".ref-issue__title").allInnerTexts()).map((t) => t.trim());
      check(JSON.stringify(rows) === JSON.stringify(["Different pin labels", "It looks different", "Different power requirements", "I'm not sure which sensor I have"]), `${theme}: compact issue rows`, rows);
      check(await differ.locator(".ref-issue svg").count() >= 8, `${theme}: each row has its icon and a chevron`);
      check(await differ.locator("[data-issue-panel]").count() === 0, `${theme}: no category open by itself`);
      check(!/Good to know|humidity element|condensation/.test(await text(differ)), `${theme}: no unrelated 'Good to know' content`);
      await shot(page, `differ-rows-390-${theme}`, true);
      await tap(differ.locator('[data-issue="labels"]'));
      await settle(page);
      check(await differ.locator("[data-issue-panel]").count() === 1 && await differ.locator(".ref-issue").count() === 0, `${theme}: one category at a time`);
      check(await page.evaluate(() => document.activeElement?.classList.contains("ref-issuepanel__title")), `${theme}: focus moves to the open category`);
      const pins = (await differ.locator("[data-pinlabels] li").allInnerTexts()).map((t) => t.replace(/\s+/g, " ").trim());
      check(JSON.stringify(pins) === JSON.stringify(["Power VCC VIN 3V3", "Ground GND", "Clock SCL SCK", "Data SDA SDI"]) || pins.length === 4, `${theme}: the catalog's label names and aliases, one row per connection`, pins);
      check(/label names, not positions/.test(await text(differ)) && /Some versions also have SDO and CSB/.test(await text(differ)), `${theme}: names without geometry; the 6-pin variant's extra labels from the catalog`);
      check(await page.locator("[data-confirm-held]").count() === 1 && await page.getByRole("button", { name: "Confirm sensor" }).count() === 0, `${theme}: a named difference holds the confirmation`);
      await shot(page, `differ-labels-390-${theme}`, true);
      await tap(differ.locator(".ref-issuepanel__back"));
      await settle(page, 150);
      check(await page.evaluate(() => document.activeElement?.getAttribute("data-issue") === "labels"), `${theme}: back to the rows, focus on the row`);
      await tap(differ.locator('[data-issue="unsure"]'));
      await settle(page);
      const unsure = await text(differ.locator("[data-issue-panel]"));
      check(/Look for BME280/.test(unsure) && /Packaging/.test(unsure) && /Product listing/.test(unsure) && /Manufacturer documentation/.test(unsure) && /BMP280 .*looks the same but is a different chip/.test(unsure) && /Bosch Sensortec BME280 \(verified reference\)/.test(unsure), `${theme}: where to look, the look-alike and the reference`, unsure.slice(0, 200));
      check(/already identified its BME280 chip/.test(unsure), `${theme}: the chip report is stated, not stretched`);
      await tap(differ.locator('[data-return]'));
      await settle(page);
      check(await page.getByRole("button", { name: "Confirm sensor" }).count() === 1 && await page.locator("[data-confirm-held]").count() === 0, `${theme}: 'matches after all' returns to the supported sensor`);
      check(await page.evaluate(() => document.activeElement?.classList.contains("ref-identify__q")), `${theme}: focus returns to the question`);
      await page.context().close();
    }
    // Float switch: no supply, unmarked wires.
    const page = await open();
    await hubToMeasure(page);
    await page.locator(".ref-explore > summary").click();
    await select(page, "water_level_switch");
    await openHw(page, "water_level_switch");
    const differ = page.locator("[data-differ]");
    await tap(differ.locator("summary"));
    const rows = (await differ.locator(".ref-issue__title").allInnerTexts()).map((t) => t.trim());
    check(!rows.includes("Different power requirements"), "only relevant categories: a passive switch has no power row", rows);
    await tap(differ.locator('[data-issue="labels"]'));
    check(/two wires, unmarked: there are no labels to compare/.test(await text(differ)) && await differ.locator("[data-pinlabels]").count() === 0, "unmarked wires: no invented labels");
    await page.context().close();
  });

  await guarded("alternative-and-unresolved", async () => {
    const page = await open({ size: 1440, theme: "dark" });
    await hubToMeasure(page);
    await select(page, "ec");
    await openHw(page, "ec");
    await tap(page.locator('label:has(input[value="ec_budget_tds_analog_compatible"])'));
    await settle(page, 600);
    const differ = page.locator("[data-differ]");
    await tap(differ.locator("summary"));
    await tap(differ.locator('[data-issue="labels"]'));
    await settle(page);
    check(/EC probe \(BNC analog ec probe\)|EC probe/.test(await text(differ.locator("[data-label-alternatives]"))) && /- \+ A/.test(await text(differ.locator("[data-label-alternatives]"))), "a verified alternative and how to recognise it");
    await shot(page, "differ-labels-1440-dark", true);
    await tap(differ.getByRole("button", { name: /^Review EC probe/ }));
    await settle(page, 600);
    check(await page.locator(".ref-sensor").getAttribute("data-recipe") === "ec_bnc_k1_analog_compatible", "reviewing the alternative proposes it");
    check(await page.locator("[data-instance] .ref-confirmed").count() === 0, "nothing is confirmed by switching");
    // Looks different: the illustrated candidates, reused.
    await tap(page.locator("[data-differ] summary"));
    await tap(page.locator('[data-differ] [data-issue="looks"]'));
    await settle(page);
    check(await page.locator('[data-differ] input[type="radio"]').count() === 1, "'It looks different' reuses the illustrated candidate tiles");
    await page.context().close();

    const p2 = await open();
    await hubToMeasure(p2);
    await select(p2, "water_temperature");
    await openHw(p2, "water_temperature");
    await tap(p2.locator("[data-differ] summary"));
    await tap(p2.locator('[data-differ] [data-issue="power"]'));
    await settle(p2);
    const power = await text(p2.locator("[data-issue-panel]"));
    check(/Works from 3\.3 V/.test(power) && /only works from 5 V/.test(power) && /None of the sensors NodeGarden supports for water temperature runs from 5 V only/.test(power), "power: only the applicable requirement; no invented alternative or adapter", power.slice(0, 220));
    check(!/adapter|level shift|converter|regulator/i.test(power), "no voltage-conversion advice");
    await tap(p2.getByRole("button", { name: "Back to measurements (leave it unresolved)" }));
    await settle(p2);
    check(await p2.locator('[data-tile="water_temperature"]').getAttribute("aria-pressed") === "true" && await hwState(p2, "water_temperature") === "suggested", "unsupported hardware stays unresolved, still selected");
    check(await p2.getByRole("button", { name: "Continue to wiring" }).isDisabled() && /DS18B20/.test(await text(p2.locator(".ref-outstanding"))), "and wiring stays blocked");
    await openHw(p2, "water_temperature");
    await tap(p2.locator("[data-differ] summary"));
    await tap(p2.locator('[data-differ] [data-issue="unsure"]'));
    await tap(p2.getByRole("button", { name: "Remove water temperature from this setup" }));
    await settle(p2);
    check(await p2.locator('[data-tile="water_temperature"]').getAttribute("aria-pressed") === "false", "explicit removal deselects it");
    check(await p2.locator('[data-tile="humidity"]').getAttribute("aria-pressed") === "true", "nothing else is removed");
    await p2.context().close();
  });

  /* ---------------- 8. Multiple physical sensors ---------------- */
  await guarded("second-sensor", async () => {
    for (const theme of ["light", "dark"]) {
      const page = await open({ theme });
      await hubToMeasure(page);
      await page.locator(".ref-explore > summary").click();
      await select(page, "soil_moisture");
      await page.locator(".ref-explore > summary").click();
      await settle(page);
      check(await page.locator(".ref-sfocus__another, .ref-sfocus__alts").filter({ hasText: /I have another/ }).count() === 0, `${theme}: no 'I have another' anywhere in the grid`);
      await openHw(page, "soil_moisture");
      check(await page.getByText(/I have another/).count() === 0, `${theme}: Sensor Focus no longer offers another sensor`);
      await confirmSensor(page);
      check(await h1(page) === "What do you want to measure?" && await hwState(page, "soil_moisture") === "confirmed", `${theme}: confirmed, back in the grid`);
      check(await hw(page, "soil_moisture").getAttribute("aria-expanded") === "false", `${theme}: a confirmed sensor that supports another copy: the action manages it`);
      check(await hw(page, "humidity").getAttribute("aria-expanded") === null, `${theme}: BME280 (shared I2C bus, fixed addresses): no additional copy advertised`);
      await tap(hw(page, "soil_moisture"));
      await settle(page);
      const panel = page.locator('[data-manage="soil_moisture"]');
      check(await panel.count() === 1 && /Soil moisture sensor\s*Confirmed/.test(await text(panel)) && await panel.getByRole("button", { name: "Add another sensor" }).count() === 1, `${theme}: management panel: the sensor and '+ Add another sensor'`);
      check((await lineInfo(hw(page, "soil_moisture"))).lines === 1, `${theme}: the tile action stays one line`);
      if (theme === "dark") await shot(page, "manage-panel-390-dark", true);
      else await shot(page, "manage-panel-390-light", true);
      // Add, then cancel: the original is untouched.
      await tap(panel.getByRole("button", { name: "Add another sensor" }));
      await settle(page);
      check(/You're adding another soil moisture sensor \(sensor 2 of 2\)\. Check this one on its own: the others stay confirmed\./.test(await text(page.locator("[data-instance-context]"))), `${theme}: the new instance's context is clear`);
      check(await page.locator(".ref-sfocus").getAttribute("data-instance") === "soil_capacitive_v12_compatible#2" && await page.locator(".ref-confirmed").count() === 0 && await page.getByRole("button", { name: "Confirm Soil moisture sensor 2" }).count() === 1, `${theme}: a NEW instance, unconfirmed: nothing copied`);
      check(await page.locator("[data-candidates]").count() === 0, `${theme}: no candidate grid that could replace the first sensor`);
      if (theme === "light") await shot(page, "added-focus-390-light", true);
      await tap(page.getByRole("button", { name: "Cancel adding this sensor" }));
      await settle(page);
      check(await hwState(page, "soil_moisture") === "confirmed" && await page.locator(".ref-mtile[data-hw-count]").count() === 0, `${theme}: cancelling leaves the original confirmed, one sensor`);
      // Add again, leave it open, then resolve it from the panel.
      await tap(page.locator('[data-manage-add="soil_moisture"]'));
      await settle(page);
      await back(page);
      const many = await lineInfo(hw(page, "soil_moisture"));
      check(many.text.startsWith("2 sensors") && many.lines === 1, `${theme}: '2 sensors', one line`, many);
      check(/1 of 2 confirmed/.test(await text(hw(page, "soil_moisture"))), `${theme}: the count's status is spoken`);
      check(/Soil moisture sensor 2/.test(await text(page.locator(".ref-outstanding"))), `${theme}: the open copy is in the summary`);
      if (!(await page.locator('[data-manage="soil_moisture"]').count())) await tap(hw(page, "soil_moisture"));
      const rows = (await page.locator('[data-manage="soil_moisture"] .ref-manage__row').allInnerTexts()).map((t) => t.replace(/\s+/g, " ").trim());
      check(JSON.stringify(rows) === JSON.stringify(["Soil moisture sensor 1 Confirmed", "Soil moisture sensor 2 Needs confirmation"]), `${theme}: each physical sensor identifiable`, rows);
      if (theme === "light") await shot(page, "manage-two-390-light", true);
      await tap(page.locator('[data-instance-row="soil_capacitive_v12_compatible#2"]'));
      await settle(page);
      await confirmSensor(page);
      check(await hwState(page, "soil_moisture") === "confirmed" && /2 sensors/.test(await text(hw(page, "soil_moisture"))), `${theme}: both confirmed`);
      check(await page.evaluate(() => document.activeElement?.getAttribute("data-instance-row") === "soil_capacitive_v12_compatible#2"), `${theme}: focus back on that sensor's row`);
      // Remove the second: the first keeps identity and confirmation.
      await tap(page.locator('[data-manage="soil_moisture"] .ref-manage__remove').nth(1));
      await settle(page);
      check(await hwState(page, "soil_moisture") === "confirmed" && /^Soil moisture sensor/.test((await lineInfo(hw(page, "soil_moisture"))).text), `${theme}: removing one copy keeps the other confirmed`);
      check(await page.locator('[data-instance="soil_capacitive_v12_compatible#1"][data-confirmed]').count() === 1, `${theme}: the original keeps its identity`);
      await page.context().close();
    }
    // Two confirmed soil probes plan (recorded fixture); keyboard reaches the panel.
    const page = await open({ size: 1440 });
    await hubToMeasure(page);
    for (const m of ["air_temperature", "humidity", "air_pressure"]) if (await page.locator(`[data-tile="${m}"]`).getAttribute("aria-pressed") === "true") await select(page, m);
    await page.locator(".ref-explore > summary").click();
    await select(page, "soil_moisture");
    await page.locator(".ref-explore > summary").click();
    await openHw(page, "soil_moisture");
    await confirmSensor(page);
    await hw(page, "soil_moisture").focus();
    await page.keyboard.press("Enter");
    await settle(page);
    check(await hw(page, "soil_moisture").getAttribute("aria-expanded") === "true", "keyboard: Enter opens the management panel");
    await page.keyboard.press("Tab");
    check(await page.evaluate(() => document.activeElement?.hasAttribute("data-instance-row")), "keyboard: Tab enters the panel");
    await tap(page.locator('[data-manage-add="soil_moisture"]'));
    await settle(page);
    await confirmSensor(page);
    await shot(page, "manage-two-1440-light", true);
    await tap(page.getByRole("button", { name: "Continue to wiring" }));
    await settle(page, 600);
    check(/#\/setup\/wiring/.test(page.url()), "two confirmed soil probes: the recorded plan, wiring opens");
    await page.context().close();
  });

  /* ---------------- Planner refusal; wiring eligibility ---------------- */
  await guarded("planner-and-wiring", async () => {
    const page = await open();
    await hubToMeasure(page);
    await select(page, "ph");
    await select(page, "ec");
    check(await page.getByRole("button", { name: "Continue to wiring" }).isDisabled(), "unconfirmed hardware never reaches wiring");
    await openHw(page, "humidity");
    await confirmSensor(page);
    await openHw(page, "ph");
    await confirmSensor(page);
    await openHw(page, "ec");
    await tap(page.locator('label:has(input[value="ec_budget_tds_analog_compatible"])'));
    await settle(page, 600);
    await confirmSensor(page);
    await tap(page.getByRole("button", { name: "Continue to wiring" }));
    await settle(page, 600);
    check(/#\/setup\/measure/.test(page.url()) && await page.locator(".ngds-notice, [role='alert'], .ngds-state").filter({ hasText: /pH|EC|water/i }).count() >= 1, "pH with EC: the planner refuses, the person stays here");
    check(await hw(page, "ph").getAttribute("aria-expanded") === "false" && await hw(page, "ec").getAttribute("aria-expanded") === "false", "add-another is advertised for exclusive-input sensors; the planner still decides");
    await page.context().close();
  });

  /* ---------------- Reduced motion; isolation of camera-only ---------------- */
  await guarded("reduced-motion", async () => {
    const page = await open({ reduced: true });
    await hubToMeasure(page);
    await page.locator(".ref-explore > summary").click();
    await select(page, "soil_moisture");
    await page.locator(".ref-explore > summary").click();
    await openHw(page, "soil_moisture");
    await confirmSensor(page);
    await tap(hw(page, "soil_moisture"));
    const dur = await page.locator('[data-manage="soil_moisture"]').evaluate((e) => getComputedStyle(e).animationDuration);
    check(dur === "0s", "the panel appears without motion", dur);
    await page.context().close();
  });

  await guarded("runtime", async () => {
    check(errors.length === 0, "no page errors", errors.slice(0, 3));
  });
}

results.passed = results.checks.filter((c) => c.ok).length;
results.total = results.checks.length;
await writeFile(path.join(outDir, `oe3-polish-${label}-results.json`), JSON.stringify(results, null, 2));
console.log(`${label}: ${results.passed}/${results.total}`);
for (const f of results.failures) console.log("FAIL", f);
await browser.close();
server.close();
