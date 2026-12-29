/**
 * P3 owner experience revision 3 (OE3, Find your node, Meet your node,
 * Select & Resolve, 2026-12-11): focused visual and functional evidence
 * for the redesigned journey. NOT a CI test and not an exhaustive campaign.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe3-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * Serves the built reference (vite.reference.config.ts) from a local
 * static server. "before" (the accepted OE2 build) only captures the
 * three steps as they were; "after" captures and runs the checks. Scope:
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
async function open({ hw = "hub_usb", inst = null, size = 390, theme = "light", reduced = false, hash = "/start" } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`${base}?journey=first&theme=${theme}&hw=${hw}${inst ? `&inst=${inst}` : ""}#${hash}`);
  await page.waitForSelector("[data-ngds]");
  await page.waitForTimeout(300);
  return page;
}
const settle = (page) => page.waitForTimeout(350);
/** Bring a control to the middle of the viewport first (a person scrolls it clear of the floating dock), then press it. */
async function tap(locator) {
  await locator.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await locator.page().waitForTimeout(150);
  await locator.click();
}
const shot = (page, name, full = false) => page.screenshot({ path: path.join(outDir, `${label}-${name}.png`), fullPage: full });
const hashOf = (page) => page.evaluate(() => window.location.hash);
const h1 = async (page) => (await page.getByRole("heading", { level: 1 }).innerText()).replace(/\s+/g, " ").trim();
const flashes = (page) => page.locator('[data-testid="fixture-trace"]').evaluate((el) => (el.textContent.match(/SIMULATED flash/g) ?? []).length);
const noOverflow = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const heights = (loc) => loc.evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().height)));
/** With the page scrolled to the bottom, a control sits fully above the floating dock (phones). */
async function clearOfDock(page, locator) {
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await page.waitForTimeout(120);
  const box = await locator.boundingBox();
  const dock = await page.locator(".ngds-dock").boundingBox();
  await page.evaluate(() => window.scrollTo(0, 0));
  return { ok: !!box && !!dock && box.y + box.height <= dock.y, control: box && Math.round(box.y + box.height), dock: dock && Math.round(dock.y) };
}

/* Journey helpers (after build). */
async function toBoardGrid(page) {
  await page.locator(".ref-conn__card").first().click();
  await page.waitForSelector(".ref-boardtile");
}
async function installDevKit30(page) {
  await page.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
  await page.getByLabel(/The board I connected is the ESP32 DevKit 30-pin/).check();
  await page.getByRole("button", { name: "Erase & install NodeGarden" }).click();
  await settle(page);
}
async function createFirstGarden(page, name = "Kitchen Garden") {
  await page.getByLabel("Name your garden").fill(name);
  await page.getByRole("button", { name: "Create garden" }).click();
  await settle(page);
}
async function hubToMeasure(page) {
  await toBoardGrid(page);
  await installDevKit30(page);
  await page.getByRole("button", { name: /Meet your node/ }).click();
  await settle(page);
  await createFirstGarden(page);
  await page.getByRole("button", { name: "Choose what to measure" }).click();
  await settle(page);
}

/* ---------------- Before: the accepted OE2 build, captures only ---------------- */
if (!after) {
  await guarded("before-captures", async () => {
    for (const [size, theme] of [[390, "light"], [390, "dark"], [1440, "light"]]) {
      const page = await open({ size, theme });
      await page.locator(".ref-conn__card").first().click();
      await settle(page);
      await shot(page, `discover-${size}-${theme}`, true);
      await page.getByLabel("Which board is it?").selectOption("bp_devkit30");
      await page.getByLabel("I checked the model printed on my board").check();
      await page.getByRole("checkbox", { name: /Anything on it now will be erased/ }).check();
      await page.getByRole("button", { name: /Install NodeGarden \(simulated\)/ }).click();
      await settle(page);
      await shot(page, `found-${size}-${theme}`, true);
      await page.getByRole("button", { name: /Set up node B4E62D/ }).click();
      await settle(page);
      await shot(page, `meet-${size}-${theme}`, true);
      await page.getByLabel(/Yes, my board is/).check();
      await page.getByLabel("New garden name").fill("Kitchen Garden");
      await page.getByRole("button", { name: "Create garden" }).click();
      await page.getByRole("button", { name: "Choose what to measure" }).click();
      await settle(page);
      await shot(page, `measure-${size}-${theme}`, true);
      await tap(page.locator('[data-tile="humidity"]'));
      await settle(page);
      await shot(page, `sensor-${size}-${theme}`, true);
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
        await toBoardGrid(page);
        await settle(page);
        check(await h1(page) === "Find your node.", `${tag}: board grid heading`);
        const tiles = page.locator(".ref-boardtile");
        const names = await page.locator(".ref-boardtile__model").allInnerTexts();
        check(JSON.stringify(names) === JSON.stringify(["ESP32 DevKit", "ESP32 DevKit", "ESP32-CAM", "FireBeetle ESP32"]), `${tag}: four catalog boards, preferred families`, names);
        const boxes = await tiles.evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
        if (size === 1440) check(Math.abs(boxes[0].top - boxes[3].top) < 2, `${tag}: board tiles in one row`);
        else check(Math.abs(boxes[0].top - boxes[1].top) < 2 && boxes[2].top >= boxes[0].bottom, `${tag}: two-column board grid`, boxes.map((b) => [Math.round(b.left), Math.round(b.top)]));
        check((await heights(tiles)).every((h) => h >= 44), `${tag}: board tiles ≥ 44 px`);
        check(await noOverflow(page), `${tag}: grid no horizontal overflow`);
        if (size === 390 || size === 1440 || theme === "light") await shot(page, `grid-${tag}`, size !== 1440);

        await page.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
        await settle(page);
        check(await noOverflow(page), `${tag}: Board Focus no horizontal overflow`);
        if (size !== 1440) {
          const dock = await clearOfDock(page, page.getByRole("button", { name: "Erase & install NodeGarden" }));
          check(dock.ok, `${tag}: install action can scroll clear of the dock`, dock);
        }
        await shot(page, `boardfocus-${tag}`, size !== 1440);
        await page.getByLabel(/The board I connected is/).check();
        await page.getByRole("button", { name: "Erase & install NodeGarden" }).click();
        await settle(page);
        await shot(page, `found-${tag}`, size !== 1440);
        await page.getByRole("button", { name: /Meet your node/ }).click();
        await settle(page);
        await createFirstGarden(page);
        check(await noOverflow(page), `${tag}: Meet no horizontal overflow`);
        check((await heights(page.locator(".ref-pick"))).every((h) => h >= 44), `${tag}: garden and system cards ≥ 44 px`);
        if (size !== 1440) {
          const dock = await clearOfDock(page, page.getByRole("button", { name: "Choose what to measure" }));
          check(dock.ok, `${tag}: Meet continue can scroll clear of the dock`, dock);
        }
        await shot(page, `meet-${tag}`, size !== 1440);
        await page.getByRole("button", { name: "Choose what to measure" }).click();
        await settle(page);
        const mt = page.locator(".ref-mgrid").first().locator(".ref-mtile__toggle");
        const mb = await mt.evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
        if (size !== 1440) check(Math.abs(mb[0].top - mb[1].top) < 2 && mb[2].top >= mb[0].bottom - 1, `${tag}: two-column measurement grid`, mb.slice(0, 3).map((b) => [Math.round(b.left), Math.round(b.top)]));
        else check(Math.abs(mb[0].top - mb[3].top) < 2, `${tag}: four measurement columns on desktop`);
        check((await heights(mt)).every((h) => h >= 44) && (await heights(page.locator(".ref-mtile__hw"))).every((h) => h >= 44), `${tag}: measurement tiles and hardware actions ≥ 44 px`);
        check(await noOverflow(page), `${tag}: measurement workspace no horizontal overflow`);
        if (size !== 1440) {
          const dock = await clearOfDock(page, page.getByRole("button", { name: "Continue to wiring" }));
          check(dock.ok, `${tag}: Continue to wiring can scroll clear of the dock`, dock);
        }
        await shot(page, `measure-${tag}`, size !== 1440);
        await tap(page.locator('[data-hw="humidity"]'));
        await settle(page);
        check(await noOverflow(page), `${tag}: Sensor Focus no horizontal overflow`);
        if (size !== 1440) {
          const dock = await clearOfDock(page, page.getByRole("button", { name: "Confirm BME280" }));
          check(dock.ok, `${tag}: Confirm can scroll clear of the dock`, dock);
        }
        await shot(page, `sensorfocus-${tag}`, size !== 1440);
        await page.context().close();
      }
    }
  });

  /* ---------------- Hub path: board, confirmation, consent, verified discovery ---------------- */
  await guarded("hub-install", async () => {
    const page = await open({ size: 390 });
    await toBoardGrid(page);
    check(await page.getByText("Choose the board you've connected to your hub.").isVisible(), "supporting copy names the hub path");
    check(await page.locator("select").count() === 0 || !(await page.getByLabel("Which board is it?").count()), "no board dropdown as the primary selection");
    check(await page.getByText("More boards").count() === 0, "no empty 'More boards' (the catalog has four profiles, all shown)");
    await page.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
    await settle(page);
    check(await h1(page) === "ESP32 DevKit 30-pin", "tile opens Board Focus for that board", await h1(page));
    check(await page.evaluate(() => document.activeElement?.id === "page-title"), "focus moves to the Board Focus heading");
    const install = page.getByRole("button", { name: "Erase & install NodeGarden" });
    check(await install.isDisabled(), "install disabled until the physical model is confirmed");
    check(await flashes(page) === 0, "choosing a tile and opening Focus installed nothing");
    const warnId = await install.getAttribute("aria-describedby");
    check(!!warnId && /erases everything/.test(await page.locator(`[id="${warnId}"]`).innerText()), "data-loss warning is adjacent and describes the action");
    check(await page.getByRole("checkbox").count() === 1, "one checkbox: the physical model (no separate erase-consent checkbox)");
    await page.getByLabel(/The board I connected is/).check();
    check(await install.isEnabled() && await flashes(page) === 0, "confirming the model enables the action but installs nothing");
    // Changing the board drops the model check (and consent).
    await page.getByRole("button", { name: "All boards" }).click();
    await page.locator('.ref-boardtile[data-board="bp_devkit38"]').click();
    await settle(page);
    check(!(await page.getByLabel(/The board I connected is the ESP32 DevKit 38-pin/).isChecked()) && await page.getByRole("button", { name: "Erase & install NodeGarden" }).isDisabled(), "another board: model check cleared, install disabled again");
    await page.getByRole("button", { name: "All boards" }).click();
    await installDevKit30(page);
    check(await flashes(page) === 1, "only the explicit action ran one simulated install");
    check(await h1(page) === "We found your node.", "verified discovery: warm result", await h1(page));
    const found = page.locator(".ref-found");
    check(await found.locator(".ref-found__model").innerText() === "ESP32 DevKit" && /30-pin/.test(await found.locator(".ref-found__variant").innerText()), "board model and variant are the main identity");
    check(/B4E62D/.test(await found.locator(".ref-found__id").innerText()) && (await found.locator(".ref-found__id").evaluate((e) => getComputedStyle(e).fontSize)) < (await found.locator(".ref-found__model").evaluate((e) => getComputedStyle(e).fontSize)), "Node ID shown as secondary information");
    check(await page.getByText("Verified: the board you just installed").isVisible(), "concise verified-match indication");
    check(!(await page.getByText(/MAC address/).isVisible()), "MAC explanation not in the main composition");
    await found.locator("details > summary", { hasText: "Identity details" }).click();
    check(await page.getByText(/MAC address \(…E6:2D\)/).isVisible(), "complete evidence under Identity details");
    check(await hashOf(page) === "#/setup/discover", "nothing navigates or selects automatically");
    await shot(page, "found-390-light-details-open", true);
    await page.getByRole("button", { name: /Meet your node/ }).click();
    await settle(page);
    check(await hashOf(page) === "#/setup/meet" && await h1(page) === "Meet your node.", "continue to Meet your node");
    check(await page.getByText("Board confirmed when you installed it").isVisible(), "board identity confirmed by the install, shown on the anchor");
    check(await page.getByText(/Is this your/).count() === 0 && await page.getByRole("button", { name: "Yes, that's my board" }).count() === 0, "no redundant board question after a verified install");
    check(await page.locator(".ref-nodeanchor__model").innerText() === "ESP32 DevKit · 30-pin" && /B4E62D/.test(await page.locator(".ref-nodeanchor__id").innerText()), "anchor: model main, Node ID secondary");
    await page.context().close();
  });

  /* ---------------- Reference limit: a board with no recorded install ---------------- */
  await guarded("hub-no-fixture", async () => {
    const page = await open({ size: 390 });
    await toBoardGrid(page);
    await page.locator('.ref-boardtile[data-board="bp_firebeetle"]').click();
    await page.getByLabel(/The board I connected is/).check();
    await page.getByRole("button", { name: "Erase & install NodeGarden" }).click();
    await settle(page);
    check(await page.getByText("Reference limit: no simulated install for this combination").isVisible() && await page.locator(".ref-found, .ref-nodecard").count() === 0, "no recorded install: stated limitation, no identity, no node offered");
    await page.context().close();
  });

  /* ---------------- Browser path and the already-running path ---------------- */
  await guarded("browser-path", async () => {
    const page = await open({ hw: "browser_usb", size: 390 });
    await page.locator(".ref-conn__card").nth(1).click();
    await settle(page);
    check(await page.getByText("Choose the board you've connected to this computer.").isVisible(), "supporting copy adapts to the browser path");
    await installDevKit30(page);
    check(await h1(page) === "Which one is your board?" && await page.locator(".ref-found").count() === 0, "browser install: no verified identity claimed");
    const ids = await page.locator(".ref-nodecard").evaluateAll((els) => els.map((e) => e.dataset.node));
    check(ids.length === 2 && ids.includes("7C11A9") && ids.includes("3F02D8"), "every discovered node offered, none preselected", ids);
    check(await hashOf(page) === "#/setup/discover", "no automatic latest-device selection");
    await page.locator('.ref-nodecard[data-node="7C11A9"] .ref-nodecard__card').click();
    await settle(page);
    check(await page.getByRole("heading", { name: "Is this your ESP32 DevKit 30-pin?" }).isVisible(), "unlinked install: board confirmation still required");
    check(await page.getByRole("button", { name: "Choose what to measure" }).isDisabled(), "continue blocked until confirmed");
    check(/check the board shown matches yours/.test(await page.locator(".ref-blocked").innerText()), "blocked reason is specific");
    await page.getByRole("button", { name: "Yes, that's my board" }).click();
    await createFirstGarden(page);
    check(await page.getByText("Board confirmed by you").isVisible() && await page.getByRole("button", { name: "Choose what to measure" }).isEnabled(), "confirmed by the person: continue enabled");
    await page.context().close();
  });

  await guarded("identical-boards", async () => {
    const page = await open({ hw: "identical", size: 390 });
    await page.locator(".ref-conn__card").nth(2).click();
    await settle(page);
    check(await h1(page) === "Find your node." && await page.locator(".ref-found").count() === 0, "running path: no installed-node claim");
    const cards = page.locator(".ref-nodecard");
    check(await cards.count() === 3, "all three nodes listed");
    const twins = await page.locator(".ref-nodecard[data-twin]").evaluateAll((els) => els.map((e) => e.dataset.node));
    check(JSON.stringify(twins.sort()) === JSON.stringify(["90A1C4", "90A1F7"]), "identical boards flagged", twins);
    const twinId = page.locator('.ref-nodecard[data-node="90A1C4"] .ref-nodecard__id .ref-mono');
    const plainId = page.locator('.ref-nodecard[data-node="5D2E10"] .ref-nodecard__id .ref-mono');
    check(await twinId.isVisible() && parseFloat(await twinId.evaluate((e) => getComputedStyle(e).fontSize)) > parseFloat(await plainId.evaluate((e) => getComputedStyle(e).fontSize)), "Node ID more prominent where it distinguishes identical boards");
    check(/check the Node ID/.test(await page.locator('.ref-nodecard[data-node="90A1C4"] .ref-nodecard__hint').innerText()), "twin hint names the Node ID");
    check(!(await page.getByText(/Find Node/).isVisible()), "Find Node explanation not in the main composition");
    await page.getByText("How do I tell them apart?").click();
    check(await page.getByText(/Find Node\) isn't available/).isVisible(), "Find Node limitation explained in context");
    // The card is the action; its details sit beside it and never choose.
    await page.locator('.ref-nodecard[data-node="90A1F7"] .ref-conn__details > summary').click();
    await settle(page);
    check(await hashOf(page) === "#/setup/discover" && await page.locator('.ref-nodecard[data-node="90A1F7"] .ref-conn__details').evaluate((d) => d.open), "Identity details open without choosing");
    check(await page.locator(".ref-nodecard__card button, .ref-nodecard__card a, .ref-nodecard__card summary").count() === 0, "no nested interactive controls in node cards");
    await shot(page, "discover-identical-390-light", true);
    await page.locator('.ref-nodecard[data-node="90A1C4"] .ref-nodecard__card').focus();
    await page.keyboard.press("Enter");
    await settle(page);
    check(await hashOf(page) === "#/setup/meet", "keyboard Enter chooses a node");
    check(await page.getByRole("heading", { name: /Is this your/ }).isVisible(), "running node: board confirmation required");
    await page.getByRole("button", { name: "It's a different board" }).click();
    await page.getByRole("radio", { name: /38-pin/ }).check();
    await page.getByRole("button", { name: "Confirm this board" }).click();
    await settle(page);
    check(await page.locator(".ref-nodeanchor__model").innerText() === "ESP32 DevKit · 38-pin" && await page.getByText("Board confirmed by you").isVisible(), "edited board identity confirmed by the person");
    await page.context().close();
  });

  await guarded("unknown-board", async () => {
    const page = await open({ hw: "unknown_board", size: 390 });
    await page.locator(".ref-conn__card").nth(2).click();
    await page.locator(".ref-nodecard__card").first().click();
    await settle(page);
    check(await page.getByText(/didn't report its board, and NodeGarden won't guess/).isVisible(), "unknown board: no guess");
    await createFirstGarden(page);
    check(await page.getByRole("button", { name: "Choose what to measure" }).isDisabled() && /confirm which board this is/.test(await page.locator(".ref-blocked").innerText()), "unknown board blocks continuing");
    check(await page.getByRole("button", { name: "Confirm this board" }).isDisabled(), "confirming needs an explicit board choice");
    await page.getByRole("radio", { name: /30-pin/ }).check();
    await page.getByRole("button", { name: "Confirm this board" }).click();
    await settle(page);
    check(await page.getByRole("button", { name: "Choose what to measure" }).isEnabled(), "confirmed board: continue available");
    await page.context().close();
  });

  /* ---------------- Garden and System selection ---------------- */
  await guarded("garden-system", async () => {
    const page = await open({ hw: "identical", inst: "populated", size: 390 });
    await page.locator(".ref-conn__card").nth(2).click();
    await page.locator('.ref-nodecard[data-node="5D2E10"] .ref-nodecard__card').click();
    await settle(page);
    const gardens = page.getByRole("group", { name: "Garden" });
    check(await gardens.getByRole("radio", { name: "Balcony Garden" }).isChecked(), "existing Garden preselected as a card");
    check(await gardens.locator(".ref-pick .ngds-art").count() >= 1, "Garden card shows the Garden's visual anchor art");
    const systems = page.getByRole("group", { name: "System (optional)" });
    check(await systems.getByRole("radio", { name: /Directly in the garden/ }).isChecked(), "System optional: directly in the Garden by default");
    await systems.getByRole("radio", { name: "Create a system" }).check();
    check(await page.getByRole("button", { name: "Choose what to measure" }).isDisabled(), "a half-started System creation blocks continuing");
    await page.getByLabel("New system name").fill("Raised Bed");
    check(await page.getByText("Saved to your hub right away.").first().isVisible(), "immediate creation explained concisely");
    await page.getByRole("button", { name: "Create system" }).click();
    await settle(page);
    check(await systems.getByRole("radio", { name: "Raised Bed" }).isChecked(), "created System selected");
    await gardens.getByRole("radio", { name: "Create a garden" }).check();
    check(await page.getByRole("group", { name: "System (optional)" }).count() === 0, "no Systems shown without a Garden");
    await page.getByLabel("New garden name").fill("Greenhouse");
    await page.getByRole("button", { name: "Create garden" }).click();
    await settle(page);
    check(await gardens.getByRole("radio", { name: "Greenhouse" }).isChecked(), "created Garden selected");
    const sysNames = await page.getByRole("group", { name: "System (optional)" }).locator(".ref-pick__label").allInnerTexts();
    check(!sysNames.includes("Raised Bed"), "Systems of another Garden are not shown", sysNames);
    // Keyboard: arrow keys move within the Garden radio group.
    await gardens.getByRole("radio", { name: "Greenhouse" }).focus();
    await page.keyboard.press("ArrowLeft");
    check(await gardens.getByRole("radio", { name: "Balcony Garden" }).isChecked(), "Garden cards are one radio group (arrow keys)");
    await page.getByRole("button", { name: "Yes, that's my board" }).click();
    await shot(page, "meet-populated-390-light", true);
    await page.context().close();
  });

  /* ---------------- Select & Resolve ---------------- */
  await guarded("measure", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    check(await h1(page) === "What do you want to measure?", "workspace heading");
    const detect = page.locator(".ref-detect");
    check(await detect.count() === 1 && !(await detect.evaluate((d) => d.open)) && /We've detected a sensor/.test(await detect.locator("summary").innerText()) && /BME280/.test(await detect.locator("summary").innerText()), "detection: collapsed row with the device name");
    await detect.locator("summary").click();
    check(/Still to confirm/.test(await detect.innerText()) && /proves nothing/.test(await detect.innerText()), "detection details: what's open and that absence proves nothing");
    const state = async (m) => page.locator(`.ref-mtile:has([data-tile="${m}"])`).getAttribute("data-hw-state");
    check(await state("air_temperature") === "suggested" && await state("humidity") === "suggested" && await state("air_pressure") === "suggested", "seeded measurements are suggested, not confirmed");
    check(await page.locator('[data-tile="air_pressure"]').isVisible(), "suggested less-common measurement stays visible up front");
    check(/Check BME280/.test(await page.locator('[data-hw="humidity"]').innerText()), "hardware action names the suggested sensor");
    // Primary tap selects/deselects only.
    await tap(page.locator('[data-tile="light"]'));
    await settle(page);
    check(await page.locator('[data-tile="light"]').getAttribute("aria-pressed") === "true" && await h1(page) === "What do you want to measure?" && await hashOf(page) === "#/setup/measure", "selecting a tile doesn't navigate");
    check(/Check BH1750/.test(await page.locator('[data-hw="light"]').innerText()), "the only supported candidate is proposed, not confirmed");
    check(await page.getByRole("button", { name: "Continue to wiring" }).isDisabled() && /Still to confirm/.test(await page.locator("#measure-blocked").innerText()), "unresolved hardware blocks wiring");
    await tap(page.locator('[data-tile="light"]'));
    check(await page.locator('[data-tile="light"]').getAttribute("aria-pressed") === "false" && await page.locator('[data-hw="light"]').count() === 0, "tapping again deselects");
    check(await page.locator(".ref-mtile__toggle button, .ref-mtile__toggle a").count() === 0, "no nested interactive controls in tiles");
    // Sensor Focus: one level, confirm once for one physical BME280.
    await page.locator('[data-hw="humidity"]').evaluate((e) => e.scrollIntoView({ block: "center" }));
    await page.waitForTimeout(150);
    const y0 = await page.evaluate(() => window.scrollY);
    await page.locator('[data-hw="humidity"]').click();
    await settle(page);
    check(await h1(page) === "Humidity" && await page.evaluate(() => document.activeElement?.id === "page-title"), "hardware action opens Sensor Focus, focus on its heading");
    check(await page.getByRole("button", { name: /Not sure|Don't measure this|Back to all measurements|This is what I have/ }).count() === 0, "no Not sure / Don't measure / Back-to-all / nested hardware page actions");
    check(await page.getByText("Your node reported this chip").isVisible() && /check it once/.test(await page.locator(".ref-sensor__also").innerText()), "reuse of one physical sensor is explained");
    const confirm = page.getByRole("button", { name: "Confirm BME280" });
    check(await confirm.isDisabled(), "confirmation needs the catalog checks");
    for (const box of await page.locator('.ref-identify input[type="checkbox"]').all()) await box.check();
    await confirm.click();
    await settle(page);
    check(await h1(page) === "What do you want to measure?", "confirmation returns directly to the grid");
    const y1 = await page.evaluate(() => window.scrollY);
    check(Math.abs(y1 - y0) < 4, "scroll position kept", { y0, y1 });
    check(await page.evaluate(() => document.activeElement?.getAttribute("data-hw") === "humidity"), "focus returns to the tile's hardware action");
    check(await state("air_temperature") === "confirmed" && await state("humidity") === "confirmed" && await state("air_pressure") === "confirmed", "one confirmed BME280 answers temperature, humidity and pressure");
    check(await page.locator(".ref-sensorlist li").count() === 1, "one physical sensor in the summary");
    await shot(page, "measure-confirmed-390-light", true);
    // Distinct physical instances: two soil probes, each confirmed.
    await page.locator("details.ref-explore > summary").click();
    await tap(page.locator('[data-tile="soil_moisture"]'));
    await tap(page.locator('[data-hw="soil_moisture"]'));
    await settle(page);
    await page.getByRole("button", { name: /I have another Soil moisture sensor/ }).click();
    check(await page.locator(".ref-identify").count() === 2, "a second physical probe is a separate instance with its own checks");
    for (const box of await page.locator('.ref-identify').first().locator('input[type="checkbox"]').all()) await box.check();
    await page.getByRole("button", { name: "Confirm Soil moisture sensor 1" }).click();
    await settle(page);
    check(await h1(page) === "Soil moisture" && await page.locator(".ref-confirmed").count() === 1, "first probe confirmed; Focus stays for the second");
    for (const box of await page.locator('.ref-identify').first().locator('input[type="checkbox"]').all()) await box.check();
    await page.getByRole("button", { name: "Confirm Soil moisture sensor 2" }).click();
    await settle(page);
    check(await h1(page) === "What do you want to measure?" && /2 × Soil moisture sensor/.test(await page.locator('[data-hw="soil_moisture"]').innerText()), "both probes confirmed: back to the grid, two instances shown");
    check(await page.locator('details.ref-explore').evaluate((d) => d.open) && await page.locator('details.ref-explore [data-tile="soil_moisture"]').count() === 1, "Explore stays open and the tile stays in place");
    await tap(page.locator('details.ref-explore > summary'));
    check(await page.locator('.ref-mgrid').first().locator('[data-tile="soil_moisture"]').count() === 1, "a selected measurement stays visible up front once Explore closes");
    await page.context().close();
  });

  await guarded("model-switch", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    await tap(page.locator('[data-tile="ec"]'));
    check(/Choose sensor/.test(await page.locator('[data-hw="ec"]').innerText()), "two candidates: nothing proposed, 'Choose sensor'");
    await tap(page.locator('[data-hw="ec"]'));
    await settle(page);
    const pick = page.getByRole("group", { name: "Which sensor do you have?" });
    check(await pick.getByRole("radio").count() === 2, "candidates are compact choices inside the same Focus");
    await pick.getByRole("radio", { name: /EC probe \(budget\)/ }).check();
    await settle(page);
    for (const box of await page.locator('.ref-identify input[type="checkbox"]').all()) await box.check();
    check(await page.getByRole("button", { name: /^Confirm / }).isEnabled(), "budget probe: all checks ticked");
    await pick.getByRole("radio", { name: /EC probe \(BNC\)/ }).check();
    await settle(page);
    check(await h1(page) === "EC" && await page.locator('.ref-identify input[type="checkbox"]:checked').count() === 0, "switching model updates in place and drops the old ticks");
    await pick.getByRole("radio", { name: /EC probe \(budget\)/ }).check();
    await settle(page);
    check(await page.locator('.ref-identify input[type="checkbox"]:checked').count() === 0 && await page.getByRole("button", { name: /^Confirm / }).isDisabled(), "switching back: earlier ticks don't come back");
    await page.getByText("Help me identify my sensor").click();
    check(await page.getByText(/Hobby-grade hardware/).isVisible(), "longer guidance lives in the identification help");
    // Wire colours are not presented as printed labels (DS18B20).
    await page.getByRole("button", { name: "What to measure" }).click();
    await settle(page);
    check(await page.evaluate(() => document.activeElement?.getAttribute("data-hw") === "ec"), "leaving Focus returns focus to the tile");
    await tap(page.locator('[data-tile="water_temperature"]'));
    await tap(page.locator('[data-hw="water_temperature"]'));
    await settle(page);
    const facts = await page.locator(".ref-facts").innerText();
    const labels = await page.locator(".ref-identify .ngds-choice").allInnerTexts();
    check(!/Printed labels/.test(facts) && !labels.some((t) => /labels read red/.test(t)), "DS18B20: wire colours never shown as printed labels or as a check", labels);
    check(/aren't printed labels/.test(await page.locator("[data-wire-colours]").innerText()), "wire colours stated as non-identifying");
    await page.context().close();
  });

  await guarded("bmp280", async () => {
    const page = await open({ hw: "bmp280", size: 390 });
    await page.locator(".ref-conn__card").nth(2).click();
    await page.locator(".ref-nodecard__card").first().click();
    await settle(page);
    await page.getByRole("button", { name: "Yes, that's my board" }).click();
    await createFirstGarden(page);
    await page.getByRole("button", { name: "Choose what to measure" }).click();
    await settle(page);
    await tap(page.locator('[data-tile="humidity"]'));
    check(/Choose sensor/.test(await page.locator('[data-hw="humidity"]').innerText()), "BMP280 reported: BME280 not proposed for humidity");
    await tap(page.locator('[data-hw="humidity"]'));
    await settle(page);
    check(await page.getByText("Your node reported a different chip").isVisible() && await page.getByRole("button", { name: /^Confirm / }).count() === 0, "contradicting chip: no way to confirm");
    await page.context().close();
  });

  await guarded("keyboard", async () => {
    const page = await open({ size: 1440 });
    await page.locator(".ref-conn__card").first().focus();
    await page.keyboard.press("Enter");
    await page.waitForSelector(".ref-boardtile");
    check(await h1(page) === "Find your node." && await page.evaluate(() => document.activeElement?.id === "page-title"), "Hardware Entry card by keyboard opens the board grid, focus on its heading");
    await page.locator('.ref-boardtile[data-board="bp_devkit30"]').focus();
    await page.keyboard.press("Enter");
    await settle(page);
    check(await h1(page) === "ESP32 DevKit 30-pin", "board tile opens Focus with Enter");
    await page.getByLabel(/The board I connected is/).focus();
    await page.keyboard.press("Space");
    await page.getByRole("button", { name: "Erase & install NodeGarden" }).focus();
    await page.keyboard.press("Enter");
    await settle(page);
    check(await h1(page) === "We found your node.", "install by keyboard");
    await page.getByRole("button", { name: /Meet your node/ }).focus();
    await page.keyboard.press("Enter");
    await settle(page);
    await createFirstGarden(page);
    await page.getByRole("button", { name: "Choose what to measure" }).focus();
    await page.keyboard.press("Enter");
    await settle(page);
    await page.locator('[data-tile="light"]').focus();
    await page.keyboard.press("Space");
    check(await page.locator('[data-tile="light"]').getAttribute("aria-pressed") === "true", "Space toggles a measurement");
    await page.keyboard.press("Tab");
    check(await page.evaluate(() => document.activeElement?.getAttribute("data-hw") === "light"), "Tab reaches the tile's hardware action next");
    await page.keyboard.press("Enter");
    await settle(page);
    check(await h1(page) === "Light", "Enter opens Sensor Focus");
    await shot(page, "sensorfocus-light-1440-light");
    await page.context().close();
  });

  await guarded("camera-only", async () => {
    const page = await open({ hw: "camera", size: 390 });
    await page.locator(".ref-conn__card").nth(2).click();
    await page.locator(".ref-nodecard__card").first().click();
    await settle(page);
    await page.getByRole("button", { name: "Yes, that's my board" }).click();
    await createFirstGarden(page);
    check(await page.getByRole("button", { name: "Set up the camera" }).isEnabled() && await page.getByRole("button", { name: "Choose what to measure" }).count() === 0, "camera board: the action names the camera module");
    await page.getByRole("button", { name: "Set up the camera" }).click();
    await settle(page);
    check(await hashOf(page) === "#/setup/camera", "camera-only path continues to camera setup");
    await page.context().close();
  });

  await guarded("wiring-handoff", async () => {
    const page = await open({ size: 390 });
    await hubToMeasure(page);
    await tap(page.locator('[data-hw="air_temperature"]'));
    await settle(page);
    for (const box of await page.locator('.ref-identify input[type="checkbox"]').all()) await box.check();
    await page.getByRole("button", { name: "Confirm BME280" }).click();
    await settle(page);
    await page.getByRole("button", { name: "Continue to wiring" }).click();
    await settle(page);
    check(await hashOf(page) === "#/setup/wiring", "confirmed hardware reaches Guided Wiring (unchanged)");
    await page.context().close();
  });

  await guarded("garden-first", async () => {
    const page = await open({ size: 390 });
    await page.getByRole("link", { name: "I'd rather create a garden first." }).click();
    await page.getByRole("heading", { name: "Create a garden" }).waitFor();
    check(await hashOf(page) === "#/start/garden", "Garden-first option unchanged");
    await page.context().close();
  });

  await guarded("reduced-motion", async () => {
    const page = await open({ size: 390, reduced: true });
    await toBoardGrid(page);
    await page.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
    const d = await page.locator(".ref-boardfocus__hero").evaluate((e) => getComputedStyle(e).animationDuration);
    check(d === "0s", "Focus entry has no motion under reduced motion", d);
    await page.context().close();
    const moving = await open({ size: 390 });
    await toBoardGrid(moving);
    await moving.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
    const m = await moving.locator(".ref-boardfocus__hero").evaluate((e) => getComputedStyle(e).animationDuration);
    check(m !== "0s", "restrained Focus entry otherwise", m);
    await moving.context().close();
  });

  group = "runtime";
  check(errors.length === 0, "no page errors", errors.slice(0, 3));
}

await browser.close();
server.close();
const passed = results.checks.filter((c) => c.ok).length;
results.summary = `${passed}/${results.checks.length}`;
await writeFile(path.join(outDir, `oe3-${label}-results.json`), `${JSON.stringify(results, null, 2)}\n`);
console.log(`oe3 ${label}: ${results.summary}${results.failures.length ? `\n${results.failures.join("\n")}` : ""}`);
process.exit(results.failures.length ? 1 : 0);
