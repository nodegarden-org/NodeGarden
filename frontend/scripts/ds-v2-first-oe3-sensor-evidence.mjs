/**
 * P3 OE3 final Sensor Interaction (2026-12-11): focused visual and
 * functional evidence for the simplified Sensor Focus (one deliberate
 * "Confirm sensor", no identification questionnaire, "Mine looks
 * different" ways out). It carries the Sensor Focus checks of the OE3
 * refinement runner forward against the reworked controls (none weakened)
 * and adds the final interaction's journeys. NOT a CI test and not an
 * exhaustive campaign; the model semantics are pinned by
 * scripts/test-ds-v2-first-oe3.mjs (group F). The earlier runners stay as
 * the record of their builds.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe3-sensor-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * Serves the built reference (vite.reference.config.ts) from a local
 * static server. "before" (the OE3 refinement build) only captures the
 * screens as they were; "after" captures and runs the checks. Scope:
 * Chromium, fixture hub, synthetic interaction, deviceScaleFactor 1.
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
async function open({ hw = "hub_usb", size = 390, theme = "light", reduced = false } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`${base}?journey=first&theme=${theme}&hw=${hw}#/start`);
  await page.waitForSelector("[data-ngds]");
  await page.waitForTimeout(300);
  return page;
}
const settle = (page, ms = 350) => page.waitForTimeout(ms);
/** Bring a control to the middle of the viewport first (a person scrolls it clear of the floating dock), then press it. */
async function tap(locator) {
  await locator.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await locator.page().waitForTimeout(150);
  await locator.click();
}
const shot = (page, name, full = false) => page.screenshot({ path: path.join(outDir, `${label}-${name}.png`), fullPage: full });
const hashOf = (page) => page.evaluate(() => window.location.hash);
const h1 = async (page) => (await page.getByRole("heading", { level: 1 }).innerText()).replace(/\s+/g, " ").trim();
const noOverflow = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const text = async (loc) => (await loc.innerText()).replace(/\s+/g, " ").trim();
const hwState = (page, m) => page.locator(`.ref-mtile:has([data-tile="${m}"])`).getAttribute("data-hw-state");
/** With the page scrolled to the bottom, a control sits fully above the floating dock (phones). */
async function clearOfDock(page, locator) {
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await page.waitForTimeout(120);
  const box = await locator.boundingBox();
  const dock = await page.locator(".ngds-dock").boundingBox();
  await page.evaluate(() => window.scrollTo(0, 0));
  return { ok: !!box && !!dock && box.y + box.height <= dock.y, control: box && Math.round(box.y + box.height), dock: dock && Math.round(dock.y) };
}

/* Journey helpers: the accepted earlier screens, unchanged. */
async function createFirstGarden(page, name = "Kitchen Garden") {
  await page.getByLabel("Name your garden").fill(name);
  await tap(page.getByRole("button", { name: "Create garden" }));
  await settle(page);
}
/** hub_usb: install the DevKit (verified B4E62D, reports a BME280 chip), meet it, open the workspace. */
async function hubToMeasure(page) {
  await page.locator(".ref-conn__card").first().click();
  await page.waitForSelector(".ref-boardtile");
  await page.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
  const consent = page.getByLabel("This matches my board.");
  await consent.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await consent.check();
  await settle(page);
  await tap(page.getByRole("button", { name: "Erase & install NodeGarden" }));
  await settle(page);
  await tap(page.getByRole("button", { name: /Meet your node/ }));
  await settle(page);
  await createFirstGarden(page);
  await tap(page.getByRole("button", { name: "Choose what to measure" }));
  await settle(page);
}
/** A running node (bmp280 / camera fixtures): pick it, confirm its board, open the workspace. */
async function runningToMeasure(page) {
  await page.locator(".ref-conn__card").nth(2).click();
  await page.locator(".ref-nodecard__card").first().click();
  await settle(page);
  await page.getByRole("button", { name: "Yes, that's my board" }).click();
  await createFirstGarden(page);
  await tap(page.getByRole("button", { name: "Choose what to measure" }));
  await settle(page);
}
const select = async (page, m) => tap(page.locator(`[data-tile="${m}"]`));
async function openFocus(page, m) {
  await tap(page.locator(`[data-hw="${m}"]`));
  await settle(page);
}
const back = async (page) => { await tap(page.getByRole("button", { name: "What to measure" })); await settle(page); };
/** Everything the old questionnaire asked: must be gone from Sensor Focus. */
async function noQuestionnaire(page) {
  const sf = page.locator(".ref-sfocus");
  return {
    checkboxes: await sf.locator('input[type="checkbox"]').count(),
    methodRadios: await sf.locator('input[type="radio"][name^="method-"], input[type="radio"][name^="ref-"]').count(),
    howDoYouKnow: await sf.getByText("How do you know it's this one?").count(),
    methodLabels: await sf.getByText(/^(It looks like this|I have this exact model|My node detected it)$/).count(),
  };
}
const clean = (q) => Object.values(q).every((n) => n === 0);

/* ---------------- Before: the OE3 refinement build, captures only ---------------- */
if (!after) {
  await guarded("before-captures", async () => {
    for (const [size, theme] of [[390, "dark"], [390, "light"], [1440, "light"]]) {
      const tag = `${size}-${theme}`;
      const page = await open({ size, theme });
      await hubToMeasure(page);
      await select(page, "water_temperature");
      await select(page, "ec");
      await settle(page);
      await shot(page, `grid-${tag}`, true);
      await openFocus(page, "humidity");
      await shot(page, `sensorfocus-bme280-${tag}`, true);
      await back(page);
      await openFocus(page, "water_temperature");
      if (await page.getByRole("button", { name: "Check this sensor" }).count()) { await tap(page.getByRole("button", { name: "Check this sensor" })); await settle(page); }
      await shot(page, `sensorfocus-ds18b20-${tag}`, true);
      await back(page);
      await openFocus(page, "ec");
      await shot(page, `sensorfocus-ec-${tag}`, true);
      await page.context().close();
    }
  });
}

if (after) {
  /* ---------------- Composition: three widths, both themes ---------------- */
  await guarded("composition", async () => {
    for (const size of [320, 390, 1440]) {
      for (const theme of ["light", "dark"]) {
        const tag = `${size}-${theme}`;
        const page = await open({ size, theme });
        await hubToMeasure(page);
        await select(page, "water_temperature");
        await select(page, "ec");
        await settle(page);
        check(await noOverflow(page), `${tag}: grid no horizontal overflow`);
        if (size === 390) {
          const lines = await page.locator('[data-hw="humidity"] .ref-mtile__hwname').evaluate((e) => Math.round(e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight)));
          check(lines === 1, `${tag}: "BME280 detected" on one line`, lines);
        }
        await shot(page, `grid-${tag}`, size !== 1440);

        await openFocus(page, "humidity");
        check(await noOverflow(page), `${tag}: Sensor Focus no horizontal overflow`);
        const order = await page.evaluate(() => ["#page-title", ".ref-sensor__art", ".ref-sensor__name", ".ref-sensor__type", ".ref-sensor__reported", ".ref-identify__q", ".ref-claims", ".ref-differ", ".ref-identify__note", ".ref-identify .ngds-button"]
          .map((s) => document.querySelector(s)?.getBoundingClientRect().top ?? -1));
        check(order.every((y, i) => y >= 0 && (i === 0 || y >= order[i - 1])), `${tag}: heading, art, name, type, indicator, question, rows, alternative, note, action in order`, order.map(Math.round));
        const centred = await page.locator(".ref-sensor__name").evaluate((e) => {
          const b = e.getBoundingClientRect();
          const w = e.closest(".ref-sfocus").getBoundingClientRect();
          return Math.round(Math.abs(b.left + b.width / 2 - (w.left + w.width / 2)));
        });
        check(centred <= 2, `${tag}: model name centred`, centred);
        if (size !== 1440) {
          const dock = await clearOfDock(page, page.getByRole("button", { name: "Confirm sensor" }));
          check(dock.ok, `${tag}: Confirm can scroll clear of the dock`, dock);
        }
        await shot(page, `sensorfocus-bme280-${tag}`, size !== 1440);
        await back(page);

        await openFocus(page, "water_temperature");
        await shot(page, `sensorfocus-ds18b20-${tag}`, size !== 1440);
        await back(page);

        await openFocus(page, "ec");
        const cards = await page.locator(".ref-sfocus .ref-pick").evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
        check(cards.length === 2 && Math.abs(cards[0].top - cards[1].top) < 2, `${tag}: candidates side by side`, cards.map((b) => [Math.round(b.left), Math.round(b.top)]));
        await shot(page, `sensorfocus-ec-${tag}`, size !== 1440);
        await tap(page.locator(".ref-sfocus .ref-pick").first());
        await settle(page, 900);
        await shot(page, `sensorfocus-ec-picked-${tag}`);
        await page.context().close();
      }
    }
  });

  /* ---------------- 1 + 2 · Detection: chip-only, never shown as resolved ---------------- */
  await guarded("chip-only-detection", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    for (const m of ["air_temperature", "humidity", "air_pressure"]) check(await hwState(page, m) === "detected_pending", `${m}: chip detected, details pending (not resolved)`);
    const hw = await text(page.locator('[data-hw="humidity"]'));
    check(/BME280 detected/.test(hw) && /Details to confirm/.test(hw) && !/Check BME280/.test(hw), "tile: 'BME280 detected' plus what remains; not 'Check BME280'", hw);
    check(/board details still to confirm/.test(await page.locator('[data-hw="humidity"] .ngds-sr-only').innerText()), "screen readers hear what remains");
    check(await page.locator('[data-hw-state="detected"]').count() === 0, "no tile claims full resolution: the fixture's chip report names the chip only");
    check(await page.getByRole("button", { name: "Continue to wiring" }).isDisabled(), "chip-only detection keeps wiring blocked");
    await openFocus(page, "humidity");
    check(clean(await noQuestionnaire(page)), "no method question, method options or checkboxes", await noQuestionnaire(page));
    check(await page.locator(".ref-sensor__reported").isVisible() && /Detected by your node/.test(await text(page.locator(".ref-sensor__reported"))), "detection indicator under the sensor");
    check(/BME280 chip identified by your node/.test(await text(page.locator('[data-established="chip"]'))), "chip identity shown as established, not asked");
    const kinds = await page.locator(".ref-claims li").evaluateAll((els) => els.map((e) => e.dataset.claim));
    check(JSON.stringify(kinds) === JSON.stringify(["labels", "supply"]), "only the remaining claims: printed labels and 3.3 V supply", kinds);
    check(/VCC GND SCL SDA/.test(await text(page.locator('[data-claim="labels"]'))), "labels row names the printed labels");
    const supply = await text(page.locator('[data-claim="supply"]'));
    check(/3\.3 V/.test(supply) && /next step/.test(supply) && !/is powered from|is connected/i.test(supply), "supply is compatibility; wiring is the next step", supply);
    await page.context().close();
  });

  /* ---------------- 3 · Single suggested sensor: no intermediate selection ---------------- */
  await guarded("single-suggested", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    await select(page, "water_temperature");
    check(await hwState(page, "water_temperature") === "suggested" && /Check DS18B20/.test(await text(page.locator('[data-hw="water_temperature"]'))), "only candidate proposed, not confirmed");
    await openFocus(page, "water_temperature");
    check(await page.locator(".ref-sfocus .ref-pick").count() === 0 && await page.getByRole("button", { name: "Check this sensor" }).count() === 0, "Focus opens on the proposed sensor directly");
    check(await text(page.locator(".ref-sensor__name")) === "DS18B20" && await text(page.locator(".ref-sensor__type")) === "Waterproof temperature probe", "model name and type");
    check(await text(page.locator(".ref-sensor__suggested")) === "Suggested sensor", "suggestion indicator");
    const kinds = await page.locator(".ref-claims li").evaluateAll((els) => els.map((e) => e.dataset.claim));
    check(JSON.stringify(kinds) === JSON.stringify(["form", "supply"]), "catalog claims: shape (three wires) and supply", kinds);
    check(/three wires/.test(await text(page.locator('[data-claim="form"]'))), "physical form row from the catalog");
    check(/aren't printed labels/.test(await text(page.locator(".ref-identify [data-wire-colours]"))) && await page.locator('.ref-claims [data-claim*="colour"]').count() === 0, "wire colours stated, never a claim");
    check(clean(await noQuestionnaire(page)), "no questionnaire", await noQuestionnaire(page));
    await page.context().close();
  });

  /* ---------------- 4 + 5 · Several candidates, More options, transition and scroll ---------------- */
  await guarded("candidates-transition", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    await select(page, "ec");
    check(/Choose sensor/.test(await text(page.locator('[data-hw="ec"]'))), "two candidates: unresolved, 'Choose sensor'");
    await openFocus(page, "ec");
    const grid = page.getByRole("group", { name: "Which sensor do you have?" });
    check(await grid.getByRole("radio").count() === 2, "two catalog candidates as tiles");
    check(JSON.stringify(await grid.locator(".ref-pick__label").allInnerTexts()) === JSON.stringify(["EC probe", "EC probe"]) && (await grid.locator(".ref-pick__detail").allInnerTexts()).every((d) => d.length > 0), "name and distinguishing subtitle", await grid.locator(".ref-pick__detail").allInnerTexts());
    check(await grid.locator(".ngds-art").count() === 2, "each tile illustrated");
    const more = page.locator("[data-more-sensors]");
    check(await more.locator("summary").isVisible() && !(await more.evaluate((d) => d.open)), "More options: centred disclosure, closed");
    await more.locator("summary").click();
    check(/Industrial continuous EC chain: not part of Standard setup/.test(await text(more)), "More options names the catalog's other entry, not selectable", await text(more));
    check(await more.locator("input").count() === 0, "…nothing invented, nothing to pick there");
    check(await page.locator(".ref-sensor").count() === 0, "no sensor shown before a pick");
    const yBefore = await page.evaluate(() => window.scrollY);
    await tap(grid.getByRole("radio").first().locator(".."));
    await settle(page, 1000);
    const hero = page.locator(".ref-sensor");
    const top = await hero.evaluate((e) => Math.round(e.getBoundingClientRect().top));
    check(await page.evaluate(() => window.scrollY) > yBefore && top >= 0 && top < 844 * 0.4, "the picked sensor is scrolled into view", { top, yBefore });
    check(await page.evaluate(() => document.activeElement?.classList.contains("ref-sensor__name")), "focus moves to the sensor's name");
    check(await hero.evaluate((e) => getComputedStyle(e).animationName) === "ref-focus-in", "restrained reveal");
    check(await grid.isVisible() && await grid.getByRole("radio").first().isChecked(), "tiles stay above: the choice can be changed in place");
    check(await page.locator(".ref-claims li").count() >= 2 && await page.getByRole("button", { name: "Confirm sensor" }).count() === 1, "claims and one action revealed beneath");
    await page.context().close();

    const empty = await open({ hw: "bmp280", size: 390 });
    await runningToMeasure(empty);
    await openFocus(empty, "air_temperature");
    check(await empty.locator('.ref-sensor[data-recipe="air_bmp280_detected"]').count() === 1, "the reported BMP280 is the proposal for air temperature");
    await tap(empty.getByRole("button", { name: "Choose different hardware" }));
    await settle(empty, 700);
    await tap(empty.locator("[data-more-sensors] summary"));
    check(/These are all the sensors NodeGarden supports for air temperature today\./.test(await text(empty.locator("[data-more-sensors]"))), "no further candidates: truthful empty state");
    check(/reported by your node/.test(await text(empty.getByRole("group", { name: "Which sensor do you have?" }))), "a reported chip is marked on its tile");
    await empty.context().close();
  });

  /* ---------------- 6 · Single deliberate confirmation; 10 · one BME280 for three outputs; 12 · return ---------------- */
  await guarded("confirm-once-return", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    await page.locator('[data-hw="humidity"]').evaluate((e) => e.scrollIntoView({ block: "center" }));
    await settle(page, 200);
    const y = await page.evaluate(() => window.scrollY);
    await page.locator('[data-hw="humidity"]').click();
    await settle(page);
    check(await h1(page) === "Humidity" && await page.evaluate(() => document.activeElement?.id === "page-title"), "Focus opens, focus on its heading");
    check(/Also your air temperature and air pressure sensor: you confirm it once/.test(await text(page.locator(".ref-sensor__also"))), "one physical sensor named for all its outputs");
    const confirm = page.getByRole("button", { name: "Confirm sensor" });
    check(await page.getByRole("button", { name: /^Confirm/ }).count() === 1 && await confirm.isEnabled(), "one primary confirmation");
    const note = await confirm.getAttribute("aria-describedby");
    check(note && /Confirm only if the details above match your sensor\./.test(await text(page.locator(`[id="${note}"]`))), "the action is described by what it confirms");
    const before = await page.locator(".ref-claims").evaluate((e) => e.getBoundingClientRect().bottom);
    check(before <= await confirm.evaluate((e) => e.getBoundingClientRect().top), "every claim is presented before the action");
    await tap(confirm);
    await settle(page);
    check(await h1(page) === "What do you want to measure?", "confirmation returns to the grid");
    check(Math.abs(await page.evaluate(() => window.scrollY) - y) <= 2, "scroll position restored", { y, now: await page.evaluate(() => window.scrollY) });
    check(await page.evaluate(() => document.activeElement?.getAttribute("data-hw") === "humidity"), "focus back on the tile's hardware action");
    for (const m of ["air_temperature", "humidity", "air_pressure"]) check(await hwState(page, m) === "confirmed", `${m}: confirmed by the one BME280`);
    check(/BME280/.test(await text(page.locator('[data-hw="humidity"]'))) && await page.locator('.ref-mtile[data-hw-state="confirmed"] .ref-mtile__hw svg.lucide-circle-check').count() === 3, "tiles: name with the confirmation indicator");
    check(await page.locator(".ref-sensorlist li").count() === 1 && /BME280/.test(await text(page.locator(".ref-sensorlist"))), "one physical sensor listed");
    check(await page.getByRole("button", { name: "Continue to wiring" }).isEnabled(), "confirmed: wiring unblocked");
    await tap(page.getByRole("button", { name: "Continue to wiring" }));
    await settle(page);
    check(await hashOf(page) === "#/setup/wiring", "confirmed hardware reaches Guided Wiring (unchanged)");
    await page.context().close();
  });

  /* ---------------- 7 · Different markings: contextual help, another supported sensor ---------------- */
  await guarded("mine-looks-different", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    await select(page, "ec");
    await openFocus(page, "ec");
    await tap(page.getByRole("group", { name: "Which sensor do you have?" }).getByRole("radio").first().locator(".."));
    await settle(page, 900);
    const differ = page.locator("[data-differ]");
    check(!(await differ.evaluate((d) => d.open)), "'Mine looks different' collapsed by default");
    await tap(differ.locator("summary"));
    const heads = await differ.locator(".ref-help__title").allInnerTexts();
    for (const h of ["Different connector or pin markings", "A different sensor", "Different electrical requirements", "Not sure which model it is", "Still doesn't match?"]) check(heads.includes(h), `help: ${h}`);
    check(/GND VCC AOUT/.test(await text(differ)) && /only works from 5 V isn't supported/.test(await text(differ)), "markings and the electrical requirement from the catalog");
    check(/NodeGarden also supports EC probe \(bnc k=1 analog ec probe\)/i.test(await text(differ)), "the other supported candidate named");
    check(/We couldn't safely match your sensor|we couldn't safely match your sensor/.test(await text(differ)) && await differ.getByRole("button", { name: "Remove EC from this setup" }).count() === 1, "friendly way out, explicit removal");
    await tap(differ.getByRole("button", { name: "Choose another sensor" }));
    await settle(page, 900);
    check(await page.evaluate(() => document.activeElement?.hasAttribute("data-candidates")), "'Choose another sensor' brings the tiles back into focus");
    await tap(page.getByRole("group", { name: "Which sensor do you have?" }).getByRole("radio").nth(1).locator(".."));
    await settle(page, 900);
    check(await page.locator('.ref-sensor[data-recipe="ec_bnc_k1_analog_compatible"]').count() === 1, "the other supported sensor and its own claims shown");
    await page.context().close();

    const bme = await open({ size: 390 });
    await hubToMeasure(bme);
    await openFocus(bme, "humidity");
    await tap(bme.locator("[data-differ] summary"));
    check(/BMP280 .*looks the same but is a different chip/.test(await text(bme.locator("[data-differ] [data-lookalike]"))), "look-alike explained from the catalog");
    check(/Bosch Sensortec BME280 \(verified reference\)/.test(await text(bme.locator("[data-differ] [data-references]"))) && /doesn't make another module electrically the same/.test(await text(bme.locator("[data-differ] [data-references]"))), "documented references, never equivalence by name or look");
    await bme.context().close();
  });

  /* ---------------- 8 · Unsupported hardware: no confirmation; explicit removal or unresolved ---------------- */
  await guarded("unsupported-remove", async () => {
    const page = await open({ hw: "bmp280", size: 390 });
    await runningToMeasure(page);
    await select(page, "humidity");
    check(/Choose sensor/.test(await text(page.locator('[data-hw="humidity"]'))), "BMP280 reported: no BME280 proposed for humidity");
    await openFocus(page, "humidity");
    check(await page.getByText("Your node reported a different chip").isVisible() && await page.getByRole("button", { name: /^Confirm/ }).count() === 0, "contradicting chip: no way to confirm");
    check(await page.locator(".ref-sensor__reported, .ref-sensor__suggested").count() === 0, "contradicted sensor is neither detected nor suggested");
    await tap(page.getByRole("button", { name: "Back to measurements (leave it unresolved)" }));
    await settle(page);
    check(await page.locator('[data-tile="humidity"]').getAttribute("aria-pressed") === "true" && /Choose sensor/.test(await text(page.locator('[data-hw="humidity"]'))), "back: still selected, unresolved");
    check(await page.getByRole("button", { name: "Continue to wiring" }).isDisabled() && /Humidity/.test(await text(page.locator("#measure-blocked"))), "13 · unresolved hardware blocks Standard wiring");
    await openFocus(page, "humidity");
    await tap(page.getByRole("button", { name: "Remove humidity from this setup" }));
    await settle(page);
    check(await h1(page) === "What do you want to measure?" && await page.locator('[data-tile="humidity"]').getAttribute("aria-pressed") === "false", "explicit removal deselects the measurement");
    check(await page.evaluate(() => document.activeElement?.getAttribute("data-tile") === "humidity"), "focus lands on the removed measurement's tile");
    check(await page.locator('[data-tile="air_temperature"]').getAttribute("aria-pressed") === "true", "other selections untouched");
    await page.context().close();
  });

  /* ---------------- 9 · Model change invalidates; 11 · two same-type sensors ---------------- */
  await guarded("invalidation-instances", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    await select(page, "ec");
    await openFocus(page, "ec");
    const grid = () => page.getByRole("group", { name: "Which sensor do you have?" });
    await tap(grid().getByRole("radio").first().locator(".."));
    await settle(page, 900);
    await tap(page.getByRole("button", { name: "Confirm sensor" }));
    await settle(page);
    check(await hwState(page, "ec") === "confirmed", "budget EC probe confirmed");
    await openFocus(page, "ec");
    check(await page.locator(".ref-confirmed").count() === 1 && await grid().count() === 0, "confirmed sensor shown; tiles behind 'Choose different hardware'");
    await tap(page.getByRole("button", { name: "Choose different hardware" }));
    await settle(page, 600);
    await tap(grid().getByRole("radio").nth(1).locator(".."));
    await settle(page, 900);
    check(await page.locator(".ref-confirmed").count() === 0 && await page.getByRole("button", { name: "Confirm sensor" }).count() === 1, "another model: needs its own confirmation");
    await tap(grid().getByRole("radio").first().locator(".."));
    await settle(page, 900);
    check(await page.locator(".ref-confirmed").count() === 0, "switching back: the earlier confirmation doesn't return");
    await back(page);
    check(await hwState(page, "ec") === "suggested" && await page.getByRole("button", { name: "Continue to wiring" }).isDisabled(), "grid: EC no longer confirmed, wiring blocked");

    await select(page, "water_temperature");
    await openFocus(page, "water_temperature");
    await tap(page.getByRole("button", { name: /I have another DS18B20/ }));
    await settle(page);
    check(await page.getByRole("heading", { name: "Does DS18B20 1 match your sensor?" }).count() === 1 && await page.getByRole("heading", { name: "Does DS18B20 2 match your sensor?" }).count() === 1, "two physical probes, each with its own claims");
    await tap(page.getByRole("button", { name: "Confirm DS18B20 1" }));
    await settle(page);
    check(await h1(page) === "Water temperature" && await page.locator(".ref-confirmed").count() === 1, "probe 1 confirmed; probe 2 still open, stays in Focus");
    await tap(page.getByRole("button", { name: "Confirm DS18B20 2" }));
    await settle(page);
    check(await h1(page) === "What do you want to measure?" && /2 × DS18B20/.test(await text(page.locator('[data-hw="water_temperature"]'))), "both confirmed: back to the grid, two instances");
    await page.context().close();
  });

  /* ---------------- Keyboard ---------------- */
  await guarded("keyboard", async () => {
    const page = await open({ size: 1440 });
    await hubToMeasure(page);
    await page.locator('[data-tile="ec"]').focus();
    await page.keyboard.press("Space");
    await page.keyboard.press("Tab");
    check(await page.evaluate(() => document.activeElement?.getAttribute("data-hw") === "ec"), "Tab reaches the tile's hardware action");
    await page.keyboard.press("Enter");
    await settle(page);
    check(await h1(page) === "EC", "Enter opens Sensor Focus");
    await page.getByRole("group", { name: "Which sensor do you have?" }).getByRole("radio").first().focus();
    await page.keyboard.press("ArrowRight");
    await settle(page, 900);
    check(await page.getByRole("group", { name: "Which sensor do you have?" }).getByRole("radio").nth(1).isChecked(), "candidate tiles are one radio group (arrow keys)");
    check(await page.evaluate(() => document.activeElement?.classList.contains("ref-sensor__name")), "a pick moves focus to the revealed sensor");
    await page.keyboard.press("Tab");
    await page.keyboard.press("Tab");
    const reached = [];
    for (let i = 0; i < 6 && !reached.includes("Confirm sensor"); i += 1) {
      reached.push(await page.evaluate(() => document.activeElement?.textContent?.trim() ?? ""));
      await page.keyboard.press("Tab");
    }
    check(reached.includes("Confirm sensor") || await page.evaluate(() => document.activeElement?.textContent?.trim() === "Confirm sensor"), "Tab reaches 'Confirm sensor' after the alternative", reached);
    await page.getByRole("button", { name: "Confirm sensor" }).focus();
    await page.keyboard.press("Enter");
    await settle(page);
    check(await h1(page) === "What do you want to measure?" && await page.evaluate(() => document.activeElement?.getAttribute("data-hw") === "ec"), "confirm by keyboard; focus returns to the tile's action");
    await shot(page, "grid-confirmed-1440-light");
    await page.context().close();
  });

  /* ---------------- Reduced motion ---------------- */
  await guarded("reduced-motion", async () => {
    const page = await open({ size: 390, reduced: true });
    await hubToMeasure(page);
    await select(page, "ec");
    await openFocus(page, "ec");
    await page.evaluate(() => { window.__ys = []; window.addEventListener("scroll", () => window.__ys.push(window.scrollY), { passive: true }); });
    await tap(page.getByRole("group", { name: "Which sensor do you have?" }).getByRole("radio").first().locator(".."));
    await settle(page, 500);
    const d = await page.locator(".ref-sensor").evaluate((e) => getComputedStyle(e).animationDuration);
    check(d === "0s", "reveal has no motion under reduced motion", d);
    const ys = await page.evaluate(() => window.__ys);
    check(ys.length > 0 && ys.length <= 3, "the jump is instant (no smooth scroll)", ys.length);
    await page.context().close();
  });

  /* ---------------- Preserved: camera-only setup ---------------- */
  await guarded("camera-only", async () => {
    const page = await open({ hw: "camera", size: 390 });
    await page.locator(".ref-conn__card").nth(2).click();
    await page.locator(".ref-nodecard__card").first().click();
    await settle(page);
    await page.getByRole("button", { name: "Yes, that's my board" }).click();
    await createFirstGarden(page);
    check(await page.getByRole("button", { name: "Set up the camera" }).isEnabled() && await page.getByRole("button", { name: "Choose what to measure" }).count() === 0, "camera board: camera setup, no sensor workspace");
    await page.context().close();
  });

  group = "runtime";
  check(errors.length === 0, "no page errors", errors.slice(0, 3));
}

await browser.close();
server.close();
const passed = results.checks.filter((c) => c.ok).length;
results.summary = `${passed}/${results.checks.length}`;
await writeFile(path.join(outDir, `oe3-sensor-${label}-results.json`), `${JSON.stringify(results, null, 2)}\n`);
console.log(`oe3 sensor ${label}: ${results.summary}${results.failures.length ? `\n${results.failures.join("\n")}` : ""}`);
process.exit(results.failures.length ? 1 : 0);
