/**
 * P2 browser journeys and evidence for the connected Daily Experience.
 *
 * NOT a CI test (CI has no browser): a reproducible run against the real
 * React reference that the owner or a reviewer can repeat. Needs a
 * Playwright install and a Chromium; neither is a project dependency.
 *
 *   npm run reference:build && npm run reference:preview      # serves :4174
 *   PLAYWRIGHT_MODULE=/abs/path/node_modules/playwright/index.mjs \
 *   CHROMIUM=/abs/path/to/chromium \
 *   node scripts/ds-v2-daily-evidence.mjs http://localhost:4174/daily.html <out-dir>
 *
 * Journeys (UX rc.2 §19.3, P2 scope): T13 hierarchy and provenance, T13a
 * Home v3, T14 Focus/Compare, T15 canonical assessment vs technical facts,
 * T19 Attention Panel, T20 responsive/theme/keyboard/reduced motion, plus
 * Living Circuit (DS-M01). Exits non-zero on any failed check.
 *
 * Scope of the claim: Chromium, fixture data, synthetic interaction. Not a
 * WCAG audit, not assistive-technology testing, not a device or Pi test.
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [baseUrl = "http://localhost:4174/daily.html", outDir = "ds-v2-daily-evidence", mode] = process.argv.slice(2);
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE ?? "playwright");
await mkdir(outDir, { recursive: true });
const DPR = Number(process.env.DS_EVIDENCE_DPR ?? 1);
const VIEWPORTS = { 1440: { width: 1440, height: 900 }, 390: { width: 390, height: 844 }, 320: { width: 320, height: 780 } };

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
const results = { baseUrl, deviceScaleFactor: DPR, chromium: browser.version(), generatedAt: new Date().toISOString(), journeys: {}, matrix: [], failures: [] };

let journey = "setup";
function check(ok, label, detail) {
  (results.journeys[journey] ??= []).push({ ok: !!ok, label, ...(detail === undefined ? {} : { detail }) });
  if (!ok) results.failures.push(`${journey}: ${label}${detail === undefined ? "" : ` (${JSON.stringify(detail)})`}`);
}

async function open(query, hash = "/", vp = "1440", { clock = false, touch = false, viewport } = {}) {
  const page = await browser.newPage({ viewport: viewport ?? VIEWPORTS[vp], deviceScaleFactor: DPR, hasTouch: touch });
  if (clock) await page.clock.install();
  page.errors = [];
  page.on("pageerror", (e) => page.errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") page.errors.push(m.text()); });
  await page.goto(`${baseUrl}?${query}#${hash}`);
  await page.waitForSelector(".ngds-shell");
  await page.waitForTimeout(150);
  return page;
}
const text = (page, sel) => page.locator(sel).first().innerText();
const rect = (page, sel) => page.locator(sel).first().evaluate((el) => { const r = el.getBoundingClientRect(); return { x: r.x, y: r.y, w: r.width, h: r.height }; });
const focused = (page) => page.evaluate(() => {
  const el = document.activeElement;
  return { tag: el?.tagName, text: (el?.getAttribute("aria-label") || el?.textContent || "").trim().slice(0, 80), id: el?.id, expand: el?.dataset?.expandId };
});
const shot = (page, name, full = false) => page.screenshot({ path: path.join(outDir, `${name}.png`), fullPage: full });
const evidenceFocus = (page) => page.evaluate(() => ({
  title: !!document.activeElement?.classList.contains("ngds-focus__title"),
  text: document.activeElement?.textContent?.trim(),
}));
/** A real touch gesture through the Chromium input pipeline (pointer events, touch-action). */
async function swipe(page, from, to, steps = 10) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: from.x, y: from.y }] });
  for (let i = 1; i <= steps; i += 1) {
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: from.x + ((to.x - from.x) * i) / steps, y: from.y + ((to.y - from.y) * i) / steps }] });
  }
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await page.waitForTimeout(120);
}
const settle = (page) => page.waitForTimeout(500); // slide transition (--motion-slow 400 ms)
const near = (a, b) => Math.abs(a.x - b.x) <= 1 && Math.abs(a.y - b.y) <= 1 && Math.abs(a.w - b.w) <= 1 && Math.abs(a.h - b.h) <= 1;

if (mode === "--floating-capsule") {
  await floatingCapsule();
  await finish("p2-floating-capsule-results.json");
}

if (mode === "--owner-polish") {
  await ownerPolish();
  await finish("p2-owner-polish-results.json");
}

/* ---------------- T13a · Living Welcome v3 ---------------- */
journey = "T13a-home";
{
  const page = await open("scenario=critical&theme=light&autoplay=off");
  const main = page.locator("#ngds-main");
  check(await main.locator(".ngds-mc").count() === 0, "no Measurement Cards on Home");
  check(await main.locator(".ngds-object-card, .ngds-spark, .recharts-wrapper, table").count() === 0, "no object cards, sparklines, charts or tables on Home");
  const homeText = await main.innerText();
  check(!/Explore|All Gardens|7\.42|6\.84|mS\/cm|°C/.test(homeText), "no Explore button, All Gardens list or measurement values", homeText.slice(0, 200));
  check(await page.locator(".ngds-dots__dot").count() === 2, "dot selector with one dot per Garden");
  check(await page.locator('.ngds-dots__dot[aria-pressed="true"]').getAttribute("aria-label") === "Show Terrace Garden", "critical Garden first in priority order");
  check(/Your garden needs you/.test(await text(page, ".ngds-welcome__headline")), "direct critical headline");
  check(/^The Reservoir pH A reading in your Strawberry Tower is above your critical limit\. Check your reservoir now\.$/.test(await text(page, ".ngds-welcome__explanation")), "natural, context-specific explanation from the templates");
  check(await page.locator('.ngds-welcome__action a[href="#/nodes/reservoir-node?tab=measurements&focus=ph-a"]').count() === 1, "one supported next step: the evidence");
  check(await page.locator(".ngds-welcome__pills li").count() <= 2, "a small number of supporting pills");
  const sizes = await page.evaluate(() => ["ngds-welcome__headline", "ngds-anchor__name", "ngds-welcome__explanation"].map((c) => parseFloat(getComputedStyle(document.querySelector(`.${c}`)).fontSize)));
  check(sizes[0] > sizes[1] && sizes[1] > sizes[2], "hierarchy: headline dominant, Garden name secondary, explanation after", sizes);
  check(await page.evaluate(() => getComputedStyle(document.querySelector(".ngds-anchor__name a")).textDecorationLine) === "none", "Garden name is a quiet entry, not a default hyperlink");
  check(!/Good to see you/.test(await main.innerText()), "no permanent greeting line");
  check(/critical/i.test(await page.locator(".ngds-capsule__button").first().getAttribute("aria-label")), "bell names critical attention");
  await shot(page, "t13a-home-critical-terrace-1440-light");

  await page.click('button[aria-label="Show Backyard Garden"]');
  await settle(page);
  check(/Looking good/.test(await text(page, ".ngds-welcome__headline")), "calm Garden selected by dot: calm headline");
  check(/Backyard Garden/.test(await text(page, ".ngds-anchor__name")), "anchor follows the dot selection");
  const hint = page.locator(".ref-hint");
  check(await hint.count() === 1 && /Critical alert in Terrace Garden/.test(await hint.innerText()), "global hint keeps the other Garden's critical alert discoverable");
  check(/critical/i.test(await page.locator(".ngds-capsule__button").first().getAttribute("aria-label")), "bell stays critical while a calm Garden is selected");
  check(!/all gardens|everything is fine/i.test(await main.innerText()), "no claim that all Gardens are fine");
  await shot(page, "t13a-home-calm-selected-other-critical-1440-light");

  const homeArt = await rect(page, ".ngds-spatial__anchor .ngds-anchor__art");
  await page.evaluate(() => { window.__anchor = document.querySelector(".ngds-spatial__anchor"); window.__section = document.querySelector(".ngds-spatial__anchor .ngds-anchor"); });
  await page.click(".ngds-anchor__name a");
  await page.waitForSelector(".ref-board-head");
  const detailArt = await rect(page, ".ngds-spatial__anchor .ngds-anchor__art");
  check(near(homeArt, detailArt), "Home → Garden: anchor art keeps position and geometry", { homeArt, detailArt });
  check(await page.evaluate(() => document.querySelector(".ngds-spatial__anchor") === window.__anchor && document.querySelector(".ngds-spatial__anchor .ngds-anchor") === window.__section), "Home → Garden: same anchor DOM element (no remount)");
  check((await focused(page)).id === "page-title", "focus moves to the Garden title on entry");
  await shot(page, "t13a-garden-entry-backyard-1440-light");

  await page.click('.ngds-crumbs a[href="#/"]');
  await page.waitForSelector(".ngds-welcome");
  check(await page.locator('.ngds-dots__dot[aria-pressed="true"]').getAttribute("aria-label") === "Show Backyard Garden", "return Home preserves the selected Garden");
  check(/Backyard Garden/.test((await focused(page)).text), "focus returns to the Garden entry link", await focused(page));
  await page.click(".ref-hint");
  check(/Terrace Garden/.test(await text(page, ".ngds-anchor__name")), "hint switches to the Garden that needs attention");
  check((await focused(page)).id === "page-title", "hint moves focus to the new headline");
  check(page.errors.length === 0, "no page errors", page.errors);
  await page.close();

  const unknown = await open("scenario=hub_unavailable&theme=dark&autoplay=off");
  check(/Out of touch/.test(await text(unknown, ".ngds-welcome__headline")), "hub unavailable: honest unknown headline");
  check(/can't be confirmed/.test(await text(unknown, ".ngds-welcome__explanation")), "hub unavailable: explanation states the uncertainty");
  check(/Hub unavailable/.test(await text(unknown, ".ngds-capsule__hub")), "capsule reports hub unavailable");
  check(!/Looking good|No action needed/.test(await unknown.locator("#ngds-main").innerText()), "unknown never looks calm");
  check(await unknown.locator(".ngds-capsule__badge[data-attention=unknown]").count() === 1, "bell badge marks unknown, distinct shape");
  await shot(unknown, "t13a-home-hub-unavailable-1440-dark");
  await unknown.close();
}

/* ---------------- Welcome entrance ---------------- */
journey = "T13a-entrance";
{
  const page = await open("scenario=critical&theme=light&autoplay=off", "/", "1440", { clock: true });
  const greeting = page.locator(".ngds-welcome__greeting");
  check(await greeting.count() === 1 && /Welcome back\./.test(await greeting.innerText()), "initial Home entry greets: Welcome back");
  check(await page.locator(".ngds-welcome__headline").isVisible() && /Your garden needs you/.test(await text(page, ".ngds-welcome__headline")), "critical headline readable from the first frame (no splash)");
  check(await page.locator('button[aria-controls="attention-panel"]').isEnabled() && await page.locator(".ngds-welcome__action a").isVisible(), "bell and evidence action usable during the entrance");
  check(await page.evaluate(() => !document.querySelector(".ngds-welcome__greeting").closest("[aria-live]")), "greeting is not announced as a live change");
  await shot(page, "home-entrance-greeting-1440-light");
  await page.clock.runFor(1_500);
  check(await greeting.count() === 1, "greeting stays briefly (1.5 s)");
  await page.clock.runFor(1_600);
  check(await greeting.count() === 0, "then folds away into the Home composition (≈3 s)");
  await page.click(".ngds-anchor__name a");
  await page.waitForSelector(".ref-board-head");
  await page.click('.ngds-crumbs a[href="#/"]');
  await page.waitForSelector(".ngds-welcome");
  check(await page.locator(".ngds-welcome__greeting").count() === 0, "no replay on return from a detail page");
  check(page.errors.length === 0, "no page errors", page.errors);
  await page.close();

  const deep = await open("scenario=critical&theme=light&autoplay=off", "/gardens/terrace");
  await deep.click('.ngds-crumbs a[href="#/"]');
  await deep.waitForSelector(".ngds-welcome");
  check(await deep.locator(".ngds-welcome__greeting").count() === 0, "no entrance when the app opened on a detail page");
  await deep.close();

  const reduced = await open("scenario=critical&theme=light&autoplay=off&motion=reduce", "/", "1440", { clock: true });
  const anim = await reduced.evaluate(() => getComputedStyle(document.querySelector(".ngds-welcome__greeting")).animationDuration);
  check(anim === "0s", "reduced motion: the greeting does not animate", anim);
  await reduced.clock.runFor(6_000);
  check(await reduced.locator(".ngds-welcome__greeting").count() === 1, "reduced motion: no timed layout change; the greeting stays for this visit");
  await reduced.close();
}

/* ---------------- Showcase: one pass, pauses, swipe, reduced motion ---------------- */
journey = "T13a-showcase";
{
  // The page clock is advanced explicitly; dwell is the 6 s owner-review candidate.
  const page = await open("scenario=critical&theme=light", "/", "1440", { clock: true });
  const pressed = (p = page) => p.locator('.ngds-dots__dot[aria-pressed="true"]').getAttribute("aria-label");
  check(await pressed() === "Show Terrace Garden", "starts with the highest-priority Garden");
  await page.mouse.move(5, 895);
  await page.clock.runFor(5_000);
  check(await pressed() === "Show Terrace Garden", "no advance before the dwell ends (5 s)");
  await page.clock.runFor(1_600);
  check(await pressed() === "Show Backyard Garden", "advances after the equal 6 s dwell");
  await page.clock.runFor(6_000);
  check(await pressed() === "Show Terrace Garden", "one complete pass returns to the first Garden");
  await page.clock.runFor(20_000);
  check(await pressed() === "Show Terrace Garden", "then stays stationary");
  check(await page.locator('button[aria-label="Play garden showcase"]').count() === 1, "at rest the control offers Play");
  await page.click('button[aria-label="Play garden showcase"]');
  await page.mouse.move(5, 895);
  await page.locator("body").evaluate(() => document.activeElement?.blur());
  await page.clock.runFor(6_600);
  check(await pressed() === "Show Backyard Garden", "Play starts another pass");
  await page.hover(".ngds-welcome__headline");
  await page.clock.runFor(7_000);
  check(await pressed() === "Show Backyard Garden", "pointer over the showcase pauses rotation");
  await page.click('button[aria-label="Pause garden showcase"]');
  await page.mouse.move(5, 895);
  await page.locator("body").evaluate(() => document.activeElement?.blur());
  await page.clock.runFor(13_000);
  check(await pressed() === "Show Backyard Garden", "manual pause holds the selection");
  await page.close();

  const manual = await open("scenario=critical&theme=light", "/", "1440", { clock: true });
  await manual.click('button[aria-label="Show Backyard Garden"]');
  await manual.mouse.move(5, 895);
  await manual.locator("body").evaluate(() => document.activeElement?.blur());
  await manual.clock.runFor(13_000);
  check(await pressed(manual) === "Show Backyard Garden" && await manual.locator('button[aria-label="Play garden showcase"]').count() === 1, "a manual dot choice stops automatic advancement");
  await manual.close();

  const back = await open("scenario=critical&theme=light", "/", "1440", { clock: true });
  await back.mouse.move(5, 895);
  await back.clock.runFor(6_600);
  check(await pressed(back) === "Show Backyard Garden", "mid-pass on Backyard");
  await back.click(".ngds-anchor__name a");
  await back.waitForSelector(".ref-board-head");
  await back.clock.runFor(10_000);
  await back.click('.ngds-crumbs a[href="#/"]');
  await back.waitForSelector(".ngds-welcome");
  await back.mouse.move(5, 895);
  await back.locator("body").evaluate(() => document.activeElement?.blur());
  await back.clock.runFor(13_000);
  check(await pressed(back) === "Show Backyard Garden", "return from a detail page keeps the selection and does not restart the showcase");
  await back.close();

  const reduced = await open("scenario=critical&theme=light&motion=reduce", "/", "1440", { clock: true });
  await reduced.mouse.move(5, 895);
  await reduced.clock.runFor(13_000);
  check(await pressed(reduced) === "Show Terrace Garden", "reduced motion: no autoplay by default");
  check(await reduced.locator('button[aria-label="Play garden showcase"]').count() === 1, "reduced motion: Play is available");
  await reduced.close();

  // Touch swipe at 390 px, through Chromium's real touch → pointer pipeline.
  const touch = await open("scenario=critical&theme=light&autoplay=off", "/", "390", { touch: true });
  await touch.waitForTimeout(3_200); // after the entrance
  const art = await rect(touch, ".ngds-spatial__anchor .ngds-anchor__art");
  const mid = { x: art.x + art.w / 2, y: art.y + art.h / 2 };
  await swipe(touch, { x: mid.x + 90, y: mid.y }, { x: mid.x - 90, y: mid.y + 10 });
  await settle(touch);
  check(await pressed(touch) === "Show Backyard Garden", "swipe left shows the next Garden");
  check(new URL(touch.url()).hash === "#/", "a swipe that starts on the illustration does not enter the Garden", touch.url());
  check(await touch.locator(".ngds-welcome__slide[data-slide=next]").count() === 1, "subtle horizontal transition in the swipe direction");
  await swipe(touch, { x: mid.x - 90, y: mid.y }, { x: mid.x + 90, y: mid.y });
  await settle(touch);
  check(await pressed(touch) === "Show Terrace Garden", "swipe right shows the previous Garden");
  await swipe(touch, { x: mid.x + 20, y: mid.y }, { x: mid.x - 20, y: mid.y });
  check(await pressed(touch) === "Show Terrace Garden", "a short horizontal movement is not a swipe");
  await swipe(touch, { x: mid.x, y: mid.y + 120 }, { x: mid.x + 30, y: mid.y - 120 });
  check(await pressed(touch) === "Show Terrace Garden" && await touch.evaluate(() => window.scrollY) > 0, "a vertical gesture scrolls the page and never switches Gardens");
  await touch.evaluate(() => window.scrollTo(0, 0));
  await touch.tap(".ngds-anchor__name a");
  await touch.waitForSelector(".ref-board-head");
  check(/#\/gardens\/terrace/.test(touch.url()), "a tap on the name still enters the Garden");
  check(touch.errors.length === 0, "no page errors", touch.errors);
  await touch.close();
}

/* ---------------- T13 · hierarchy, direct nodes, provenance ---------------- */
journey = "T13-hierarchy";
{
  const page = await open("scenario=attention&theme=light&autoplay=off", "/gardens/terrace");
  const direct = page.locator('section[aria-label="Direct garden nodes"] .ngds-object-card__name');
  check(JSON.stringify(await direct.allInnerTexts()) === JSON.stringify(["Climate Node", "Terrace Camera"]), "direct Garden nodes are first-class, without a System", await direct.allInnerTexts());
  const cards = await page.locator('section[aria-label="Systems"] .ngds-object-card, section[aria-label="Direct garden nodes"] .ngds-object-card').evaluateAll((els) => els.map((el) => {
    const r = el.getBoundingClientRect(); const a = el.querySelector(".ngds-object-card__art").getBoundingClientRect();
    return { layout: el.dataset.layout, h: Math.round(r.height), artW: Math.round(a.width), artBesideInfo: a.right <= el.querySelector(".ngds-object-card__name").getBoundingClientRect().left };
  }));
  check(cards.length === 4 && cards.every((c) => c.layout === "row" && c.artBesideInfo && c.artW <= 112 && c.h <= 240), "compact row cards: illustration beside the information", cards);
  check(await page.locator('section[aria-label="Systems"] .ngds-object-card').first().evaluate((el, w) => el.getBoundingClientRect().width < w / 2 + 1, await page.locator(".ngds-spatial__board").evaluate((el) => el.clientWidth)), "cards share the board width (adaptive grid)");
  const tower = page.locator('.ngds-object-card:has(a[href="#/systems/strawberry-tower"])');
  check(/Reservoir pH A/.test(await tower.innerText()) && /6\.84 · upper limit 6\.5/.test(await tower.innerText()), "System needing action shows the episode's evidence (O03 policy)");
  const nft = page.locator('.ngds-object-card:has(a[href="#/systems/nft-lettuce"])');
  check(await nft.locator(".ngds-object-card__preview").count() === 0 && /1 node · 2 channels/.test(await nft.innerText()), "calm System shows facts and assessment, no picked reading");
  await shot(page, "garden-overview-cards-1440-light");
  await page.click('a[href="#/systems/strawberry-tower"]');
  await page.waitForSelector('.ngds-crumbs [aria-current="page"]');
  check(await text(page, '.ngds-crumbs [aria-current="page"]') === "Strawberry Tower", "Garden → System");
  check(JSON.stringify(await page.locator('.ngds-crumbs li').allInnerTexts()) === JSON.stringify(["Home", "Terrace Garden", "Strawberry Tower"]), "breadcrumbs expose the hierarchy");
  await page.click('section[aria-label="Nodes"] a[href="#/nodes/ph-node-b"]');
  await page.waitForSelector('.ngds-anchor__name:has-text("pH Node B")');
  check(JSON.stringify(await page.locator('.ngds-crumbs li').allInnerTexts()) === JSON.stringify(["Home", "Terrace Garden", "Strawberry Tower", "pH Node B"]), "System → Node");
  await page.click('.ngds-crumbs a[href="#/systems/strawberry-tower"]');
  await page.waitForSelector('.ngds-anchor__name:has-text("Strawberry Tower")');
  check((await focused(page)).text === "pH Node B", "return to System focuses the Node it came from", await focused(page));
  await page.click('.ngds-crumbs a[href="#/gardens/terrace"]');
  await page.waitForSelector('.ngds-anchor__name:has-text("Terrace Garden")');
  check((await focused(page)).text === "Strawberry Tower", "return to Garden focuses the System it came from", await focused(page));

  // Overview measurement summaries open the existing Measurements Focus.
  await page.click('a[href="#/systems/strawberry-tower"]');
  await page.waitForSelector('.ngds-anchor__name:has-text("Strawberry Tower")');
  const anchorEl = await page.evaluate(() => { window.__sysAnchor = document.querySelector(".ngds-spatial__anchor .ngds-anchor"); return true; });
  await page.click('section[aria-label="Key readings"] a[data-open-id="ph-b"]');
  await page.waitForSelector('.ngds-focus[data-focus-id="ph-b"]');
  check(/\/systems\/strawberry-tower\?tab=measurements&focus=ph-b/.test(page.url()), "Overview reading opens the Measurements tab with its Focus");
  check(await page.locator('[role="tab"][aria-selected="true"]').innerText() === "Measurements" && await page.locator(".ngds-focus").count() === 1, "one Focus, on the Measurements board (no second workspace)");
  check(anchorEl && await page.evaluate(() => document.querySelector(".ngds-spatial__anchor .ngds-anchor") === window.__sysAnchor), "object context and Visual Anchor kept");
  check((await focused(page)).text === "Close", "focus moves into Focus");
  await page.goBack();
  await page.waitForSelector('section[aria-label="Key readings"]');
  check(await page.locator('[role="tab"][aria-selected="true"]').innerText() === "Overview", "Back restores the originating Overview");
  check(await page.evaluate(() => document.activeElement?.dataset?.openId) === "ph-b", "Back returns focus to the reading that was opened");
  await page.click('section[aria-label="Key readings"] a[data-open-id="ph-a"]');
  await page.waitForSelector('.ngds-focus[data-focus-id="ph-a"]');
  await page.click('.ngds-focus button:has-text("Close")');
  check(await page.locator('[role="tab"][aria-selected="true"]').innerText() === "Measurements" && await page.locator(".ngds-focus").count() === 0, "closing Focus restores the Measurements board");
  check((await focused(page)).expand === "ph-a", "focus lands on the channel's card in the board", await focused(page));
  await page.goto(`${baseUrl}?scenario=attention&theme=light&autoplay=off#/nodes/reservoir-node`);
  await page.waitForSelector('section[aria-label="Readings"]');
  await page.click('section[aria-label="Readings"] a[data-open-id="water-temp"]');
  await page.waitForSelector('.ngds-focus[data-focus-id="water-temp"]');
  check(/\/nodes\/reservoir-node\?tab=measurements&focus=water-temp/.test(page.url()), "Node Overview readings behave the same way");
  await page.goto(`${baseUrl}?scenario=attention&theme=light&autoplay=off#/gardens/terrace`);
  await page.waitForSelector('.ngds-anchor__name:has-text("Terrace Garden")');

  await page.click('role=tab[name="Measurements"]');
  const groups = await page.locator(".ngds-board__group-title").allInnerTexts();
  check(JSON.stringify(groups) === JSON.stringify(["Strawberry Tower", "NFT Lettuce", "Direct garden nodes"]), "Garden measurements grouped by System, then direct nodes", groups);
  const phA = page.locator('.ngds-mc:has(.ngds-mc__name:text-is("Reservoir pH A"))');
  const phB = page.locator('.ngds-mc:has(.ngds-mc__name:text-is("Reservoir pH B"))');
  check(/6\.84/.test(await phA.innerText()) && /6\.18/.test(await phB.innerText()), "same-type channels stay separate (pH A 6.84, pH B 6.18)");
  check(/Reservoir Node · Strawberry Tower/.test(await phA.innerText()) && /pH Node B · Strawberry Tower/.test(await phB.innerText()), "each channel keeps its own source");
  check(!/average|mean|combined/i.test(await page.locator(".ngds-board").innerText()), "no averaged or combined value");
  await shot(page, "t13-garden-measurements-grouped-1440-light");

  await page.goto(`${baseUrl}?scenario=attention&theme=light&autoplay=off#/nodes/terrace-camera`);
  await page.waitForSelector('.ngds-anchor__name:has-text("Terrace Camera")');
  const tabs = await page.locator('[role="tab"]').allInnerTexts();
  check(JSON.stringify(tabs) === JSON.stringify(["Overview", "Configuration"]), "camera-only node: no Measurements tab or sensor controls", tabs);
  check(await page.locator(".ngds-camera").count() === 1 && /Not a live view/.test(await text(page, ".ngds-camera")), "camera media shown as stored evidence");
  check(await page.locator("button:has-text('Simulate reading receipt')").isDisabled(), "no receipt simulation on a camera board");
  check(await page.locator(".ngds-circuit").count() === 0, "no circuit drawn on a camera board");
  await shot(page, "t13-camera-node-1440-light");

  await page.goto(`${baseUrl}?scenario=attention&theme=light&autoplay=off#/nodes/climate-node`);
  await page.waitForSelector('.ngds-anchor__name:has-text("Climate Node")');
  await page.click(".ngds-facts__details > summary");
  check(/Board\s+Not reported/.test(await page.locator(".ngds-facts").first().innerText()), "unknown board stays 'Not reported' (generic art), under Technical details");
  check(page.errors.length === 0, "no page errors", page.errors);
  await page.close();
}

/* ---------------- T14 · Focus and Compare ---------------- */
journey = "T14-focus-compare";
{
  const page = await open("scenario=attention&theme=light&autoplay=off", "/gardens/terrace?tab=measurements");
  await page.selectOption('select:near(:text("Quantity"))', "ph");
  const visibleNames = await page.locator(".ngds-mc__name").allInnerTexts();
  check(JSON.stringify(visibleNames) === JSON.stringify(["Reservoir pH A", "Reservoir pH B", "NFT pH"]), "quantity filter: the three pH channels", visibleNames);
  const board = page.locator(".ngds-spatial__board");
  await board.evaluate((el) => { el.scrollTop = 120; });
  const scrollBefore = await board.evaluate((el) => el.scrollTop);
  await page.click('button[aria-label="Expand Reservoir pH B"]');
  check(await page.locator('.ngds-focus[data-focus-id="ph-b"]').count() === 1, "Focus opens inside the board");
  check(await page.locator(".ngds-spatial__anchor .ngds-anchor__name").innerText() === "Terrace Garden", "anchor and shell remain during Focus");
  check((await focused(page)).text === "Close", "focus moves to Close");
  check(/focus=ph-b/.test(page.url()), "Focus is addressable in the URL");

  await page.selectOption('select:near(:text("Compare with"))', "ph-a");
  const compare = page.locator(".ngds-compare-chart");
  check(await compare.getAttribute("data-axes") === "shared", "same quantity: shared Y-axis");
  check(await compare.locator(".recharts-yAxis").count() === 1, "one Y-axis drawn");
  const slots = page.locator(".ngds-compare__slot");
  check(await slots.count() === 2 && await page.locator(".ngds-compare__cards .ngds-mc").count() === 0, "compact analysis header replaces the two stacked cards");
  const slotText = await slots.allInnerTexts();
  check(slotText.every((t) => /\d\.\d\d/.test(t) && /Source:\s+\S.* · Strawberry Tower/.test(t) && /Freshness:\s+\S/.test(t)) && await page.locator(".ngds-compare__slot .ngds-status").count() === 2, "each channel keeps value, assessment, source and freshness", slotText);
  const [s1, s2] = [await rect(page, ".ngds-compare__slot >> nth=0"), await rect(page, ".ngds-compare__slot >> nth=1")];
  check(Math.abs(s1.y - s2.y) < 1 && s2.x > s1.x, "channel summaries side by side");
  const header = await rect(page, ".ngds-compare__cards");
  const chartBox = await rect(page, ".ngds-compare-chart .ngds-chart");
  check(header.h < chartBox.h, "the shared chart stays the prominent element", { header: header.h, chart: chartBox.h });
  const dashes = await compare.locator(".recharts-line-curve").evaluateAll((els) => els.map((e) => e.getAttribute("stroke-dasharray")));
  check(dashes.length === 2 && !dashes[0] && !!dashes[1], "series differ by line pattern, not by status colour", dashes);
  const strokes = await compare.locator(".recharts-line-curve").evaluateAll((els) => els.map((e) => getComputedStyle(e).stroke));
  const statusColours = await page.evaluate(() => ["--assessment-attention", "--assessment-critical", "--assessment-ok"].map((v) => { const s = document.createElement("span"); s.style.color = `var(${v})`; document.querySelector("[data-ngds]").append(s); const c = getComputedStyle(s).color; s.remove(); return c; }));
  check(strokes.every((s) => !statusColours.includes(s)), "series colours are not assessment colours", { strokes, statusColours });
  await page.locator("summary:has-text('Both channels as a table')").click();
  const table = await page.locator(".ngds-compare-chart table").innerText();
  check(/No sample/.test(table), "missing sample of pH A stays a gap (no interpolation)");
  check(/10:00/.test(table) && /10:35/.test(table), "real shared timestamps");
  await shot(page, "t14-compare-shared-axis-1440-light");

  await page.selectOption('select:near(:text("Second channel"))', "ec-tower");
  check(await compare.getAttribute("data-axes") === "separate", "different quantities: separate axes");
  check(await compare.locator(".recharts-yAxis").count() === 2, "two labelled Y-axes");
  const axisLabels = await compare.locator(".recharts-label").allTextContents();
  check(/EC/.test(axisLabels[0] ?? "") && /pH/.test(axisLabels[1] ?? ""), "EC left, pH right", axisLabels);
  check(!/correlat|because|caus(es|ed) /i.test((await compare.innerText()).replace(/no correlation or cause is implied/i, "")), "no causal conclusion");
  await shot(page, "t14-compare-ec-left-ph-right-1440-light");

  await page.keyboard.press("Escape");
  check(await page.locator(".ngds-focus").count() === 0, "Escape closes Focus/Compare");
  check(await page.locator('select:near(:text("Quantity"))').inputValue() === "ph", "filter restored");
  check(Math.abs(await board.evaluate((el) => el.scrollTop) - scrollBefore) <= 1, "board scroll restored", { scrollBefore, after: await board.evaluate((el) => el.scrollTop) });
  check((await focused(page)).expand === "ph-b", "focus restored to the card that opened Focus", await focused(page));
  check(!/focus=/.test(page.url()), "URL no longer addresses Focus");
  await page.close();

  const missing = await open("scenario=missing&theme=dark&autoplay=off", "/systems/strawberry-tower?tab=measurements&focus=ph-a&compare=ph-b");
  const mc = missing.locator(".ngds-compare-chart");
  check(/do not overlap in time/.test(await mc.innerText()), "historical window kept: overdue pH A and current pH B do not overlap");
  await missing.locator(".ngds-compare-chart summary:has-text('Both channels as a table')").click();
  const t = await missing.locator(".ngds-compare-chart table").innerText();
  check(/07:35/.test(t) && /10:35/.test(t), "both windows on one real time axis (07:35 and 10:35)");
  check(/Last known/.test(await missing.locator(".ngds-compare__cards").innerText()), "overdue channel labelled Last known, no current value");
  await shot(missing, "t14-compare-historical-window-1440-dark");
  check(missing.errors.length === 0, "no page errors", missing.errors);
  await missing.close();

  // Review finding 4: the numeric channel keeps its line whichever was chosen first.
  for (const [first, second] of [["water-level", "ph-a"], ["ph-a", "water-level"]]) {
    const p = await open("scenario=attention&theme=light&autoplay=off", `/gardens/terrace?tab=measurements&focus=${first}&compare=${second}`);
    const chart = p.locator(".ngds-compare-chart");
    await p.waitForSelector(".ngds-compare-chart .recharts-line-curve");
    check(await chart.locator(".recharts-line-curve").count() === 1 && await chart.locator(".recharts-yAxis").count() === 1, `${first} → ${second}: pH history drawn with its axis`);
    const legend = await chart.locator(".ngds-compare-legend").innerText();
    check(/Reservoir low-water switch: no numeric history, not drawn/.test(legend) && /Reservoir pH A: (solid|dashed) line/.test(legend), `${first} → ${second}: switch named as not drawn`, legend);
    const dash = await chart.locator(".recharts-line-curve").getAttribute("stroke-dasharray");
    check(first === "ph-a" ? !dash : !!dash, `${first} → ${second}: line pattern follows selection order`, dash);
    check(/not drawn/.test(await p.locator(".ngds-compare__cards").innerText()), `${first} → ${second}: channel slot names the missing line`);
    const label = await chart.locator(".ngds-chart").getAttribute("aria-label");
    check(/one pH axis on the (left|right)/.test(label) && !/left axis and/.test(label) && await chart.getAttribute("data-y-axes") === "1", `${first} → ${second}: accessible name describes the one drawn Y-axis`, label);
    check(/only Reservoir pH A has numeric history, so one axis is shown/.test(await chart.innerText()), `${first} → ${second}: helper text describes one axis`);
    await p.locator("summary:has-text('Both channels as a table')").click();
    check(/No sample/.test(await chart.locator("table").innerText()), `${first} → ${second}: pH gap kept in the table`);
    if (first === "water-level") await shot(p, "t14-compare-no-numeric-history-1440-light");
    check(p.errors.length === 0, "no page errors", p.errors);
    await p.close();
  }
}

{
  const phone = await open("scenario=attention&theme=light&autoplay=off", "/gardens/terrace?tab=measurements&focus=ph-a&compare=ec-tower", "390");
  const [a, b] = [await rect(phone, ".ngds-compare__slot >> nth=0"), await rect(phone, ".ngds-compare__slot >> nth=1")];
  check(Math.abs(a.y - b.y) < 1 && a.x + a.w <= b.x + 1, "390 px: both channel summaries side by side", { a, b });
  await shot(phone, "t14-compare-header-390-light");
  await phone.close();
}

/* ---------------- T15 · canonical assessment vs technical facts ---------------- */
journey = "T15-assessment";
{
  const page = await open("scenario=critical&theme=light&autoplay=off", "/nodes/reservoir-node");
  check(/Critical/.test(await text(page, ".ngds-anchor .ngds-assessment")), "node anchor shows the supplied critical assessment");
  check(/Online/.test(await text(page, ".ngds-facts")), "technical facts stay separate: node online with a critical reading");
  check(!/Critical|Needs attention|No action needed/.test(await text(page, ".ngds-facts")), "facts carry no verdict");
  await shot(page, "t15-node-critical-online-1440-light");
  await page.goto(`${baseUrl}?scenario=hub_unavailable&theme=light&autoplay=off#/gardens/terrace?tab=measurements`);
  await page.waitForSelector(".ngds-board");
  check(/Hub unavailable · showing last known evidence/.test(await page.locator("#ngds-main").innerText()), "hub unavailable notice on detail pages");
  check(await page.locator('.ngds-mc[data-reading="current"]').count() === 0, "no current reading while the hub is unavailable");
  check(/Last known: 6\.84/.test(await page.locator('.ngds-mc:has(.ngds-mc__name:text-is("Reservoir pH A"))').innerText()), "unresolved alert value kept as last known");
  check(await page.locator(".ngds-anchor .ngds-assessment__historical").count() === 1, "anchor marks the judgment as last known");
  await shot(page, "t15-garden-hub-unavailable-1440-light");
  await page.goto(`${baseUrl}?scenario=missing&theme=light&autoplay=off#/gardens/backyard?tab=measurements`);
  await page.waitForSelector(".ngds-board");
  check(await page.locator('.ngds-mc[data-reading="waiting"]').count() === 4, "waiting Garden: every expected channel waiting, em dash, not zero");
  check(!/\b0(\.0+)?\s*(°C|%)/.test(await page.locator(".ngds-board").innerText()), "absent is not zero");
  await page.close();
}

/* ---------------- T19 · global attention ---------------- */
journey = "T19-attention";
{
  const page = await open("scenario=critical&theme=light&autoplay=off");
  await page.click('button[aria-label="Show Backyard Garden"]');
  const before = await rect(page, ".ngds-spatial");
  const bell = page.locator('button[aria-controls="attention-panel"]');
  await bell.click();
  check(await page.locator("#attention-panel").isVisible(), "panel opens beneath the bell");
  check((await focused(page)).id === "attention-panel-title", "focus moves into the panel");
  check(await bell.getAttribute("aria-expanded") === "true", "bell exposes expanded state");
  check(near(before, await rect(page, ".ngds-spatial")), "opening the panel does not reflow the page");
  const panelText = await page.locator("#attention-panel").innerText();
  check(/Reservoir pH A above critical limit/.test(panelText) && /Terrace Garden/.test(panelText), "active attention from another Garden, independent of the selection");
  check(/Strawberry Tower · Terrace Garden/.test(panelText) && /Since 10:35 UTC/.test(panelText), "overview: short reason, affected object and time");
  check(!/7\.42 · critical limit 7\.2|Reservoir Node · Reservoir pH A/.test(panelText), "overview: thresholds and provenance not shown at once", panelText);
  check(panelText.toLowerCase().indexOf("needs action now") < panelText.toLowerCase().indexOf("recently closed"), "current attention first, closed episodes after");
  check(/Recovered/.test(panelText) && /Closed: rule disabled, not a recovery/.test(panelText), "recovery and rule closure read differently at a glance");
  const actions = await page.locator("#attention-panel").locator("button, a").allInnerTexts();
  check(actions.every((a) => /^(Close|Show evidence)/.test(a)), "only Close and evidence links: no acknowledge, snooze, read or resolve action", actions);
  await shot(page, "t19-attention-panel-critical-1440-light");
  await page.click('#attention-panel [data-status="active"] summary');
  const detailText = await page.locator('#attention-panel [data-status="active"] .ngds-attention__details').innerText();
  check(/7\.42 · critical limit 7\.2/.test(detailText) && /Terrace Garden · Strawberry Tower · Reservoir Node · Reservoir pH A/.test(detailText) && /above upper limit since 10:25 UTC/.test(detailText), "Details disclose value, threshold, provenance and timestamps");
  await page.click('#attention-panel [data-closure="rule_disabled"] summary');
  check(/Rule disabled\. This is not evidence that the condition recovered/.test(await page.locator('#attention-panel [data-closure="rule_disabled"]').innerText()), "rule closure explained in its details");
  await shot(page, "t19-attention-panel-details-1440-light");
  const panelOpenText = await page.locator("#attention-panel").innerText();
  await page.keyboard.press("Escape");
  check(!(await page.locator("#attention-panel").isVisible()), "Escape closes the panel");
  check((await focused(page)).text.startsWith("Attention:"), "focus returns to the bell");
  await bell.click();
  check(await page.locator("#attention-panel").innerText() === panelOpenText, "reopening shows identical content: nothing mutated");
  check(await page.locator('.ngds-dots__dot[aria-pressed="true"]').getAttribute("aria-label") === "Show Backyard Garden", "selected Garden unchanged by the panel");
  await page.click('#attention-panel a:has-text("Show evidence"):near(:text("Reservoir pH A above critical limit"))');
  await page.waitForSelector('.ngds-focus[data-focus-id="ph-a"]');
  check(/\/nodes\/reservoir-node/.test(page.url()), "evidence opens the owning Node");
  check(await page.locator('[role="tab"][aria-selected="true"]').innerText() === "Measurements", "evidence opens the Measurements view");
  check(!(await page.locator("#attention-panel").isVisible()), "panel closes on navigation");
  let ev = await evidenceFocus(page);
  check(ev.title && ev.text === "Reservoir pH A", "focus lands on the evidence (Focus title)", ev);
  await shot(page, "t19-evidence-focus-1440-light");

  // Review finding 1: the evidence is already open (same route and query).
  await bell.click();
  await page.click('#attention-panel a:has-text("Show evidence"):near(:text("Reservoir pH A above critical limit"))');
  await page.waitForTimeout(150);
  check(!(await page.locator("#attention-panel").isVisible()) && await bell.getAttribute("aria-expanded") === "false", "same route: Show evidence closes the panel");
  ev = await evidenceFocus(page);
  check(ev.title && ev.text === "Reservoir pH A", "same route: focus moves to the evidence", ev);
  // Same Node, only the query changes (Overview → Measurements Focus).
  await page.click('[role="tab"]:has-text("Overview")');
  await bell.click();
  await page.click('#attention-panel a:has-text("Show evidence"):near(:text("Reservoir pH A above critical limit"))');
  await page.waitForSelector('.ngds-focus[data-focus-id="ph-a"]');
  check(!(await page.locator("#attention-panel").isVisible()), "same Node, query change: Show evidence closes the panel");
  ev = await evidenceFocus(page);
  check(ev.title && ev.text === "Reservoir pH A", "same Node, query change: focus moves to the evidence", ev);

  // Review finding 2: cross-Garden evidence (Terrace) leaves Home on Backyard.
  await page.click('.ngds-crumbs a:has-text("Terrace Garden")');
  await page.waitForSelector(".ref-board-head");
  await page.click('a.ngds-dock__button[href="#/"]');
  await page.waitForSelector(".ngds-welcome");
  check(await page.locator('.ngds-dots__dot[aria-pressed="true"]').getAttribute("aria-label") === "Show Backyard Garden", "Home keeps its Garden after cross-Garden attention navigation");
  check(/Backyard Garden/.test(await text(page, ".ngds-anchor__name")) && /Looking good/.test(await text(page, ".ngds-welcome__headline")), "Home anchor and headline still show the selected Garden");
  check(page.errors.length === 0, "no page errors", page.errors);
  await page.close();

  const normal = await open("scenario=normal&theme=dark&autoplay=off");
  await normal.click('button[aria-controls="attention-panel"]');
  const t = await normal.locator("#attention-panel").innerText();
  check(/Nothing needs action right now/.test(t) && /not a statement about plant health/.test(t), "empty: no active alerts, not a health claim");
  check(/Recently closed/i.test(t), "historical context still available");
  await shot(normal, "t19-attention-panel-normal-1440-dark");
  await normal.close();

  const unknown = await open("scenario=hub_unavailable&theme=light&autoplay=off", "/", "390");
  await unknown.click('button[aria-controls="attention-panel"]');
  const u = await unknown.locator("#attention-panel").innerText();
  check(/Current alerts can't be confirmed/.test(u) && /Open at last contact/i.test(u) && !/Nothing needs action/.test(u), "hub unavailable is not an empty success");
  check(await unknown.locator('#attention-panel [data-status="last_known"]').count() === 2 && /Soil temperature above configured limit/.test(u), "both Gardens' unresolved alerts listed as last known (fixture consistency)");
  const pr = await rect(unknown, "#attention-panel");
  check(pr.x >= 0 && pr.x + pr.w <= 390, "panel reflows within a phone viewport", pr);
  await shot(unknown, "t19-attention-panel-hub-unavailable-390-light");
  await unknown.close();

  const gap = await open("scenario=missing&theme=light&autoplay=off", "/", "390");
  await gap.click('button[aria-controls="attention-panel"]');
  check(/Backyard Garden is waiting for its first readings, so it can't raise alerts yet/.test(await gap.locator("#attention-panel").innerText()), "monitoring gap stated truthfully");
  await gap.close();
}

/* ---------------- Living Circuit (DS-M01) ---------------- */
journey = "DS-M01-living-circuit";
{
  const page = await open("scenario=attention&theme=dark&autoplay=off", "/nodes/reservoir-node");
  const anchor = page.locator(".ngds-spatial__anchor .ngds-anchor");
  const box = page.locator(".ref-node-anchor");
  check(await anchor.getAttribute("data-signal") === "idle", "idle without a receipt: no fake activity");
  await page.waitForTimeout(1500);
  check(await anchor.getAttribute("data-signal") === "idle", "no timer-driven pulse");
  await page.click("button:has-text('Simulate reading receipt')");
  check(await anchor.getAttribute("data-signal") === "travel", "explicit receipt starts one travelling pulse");
  const anim = await page.locator(".ngds-circuit__travel").evaluate((el) => { const s = getComputedStyle(el); return { name: s.animationName, duration: s.animationDuration, iterations: s.animationIterationCount }; });
  check(anim.name === "ngds-circuit" && anim.duration === "1.1s" && anim.iterations === "1", "finite ~1100 ms pulse", anim);
  const aura = await page.locator(".ngds-anchor__aura").evaluate((el) => getComputedStyle(el).animationName);
  check(aura === "none", "assessment aura is independent and static");
  await shot(page, "dsm01-circuit-travel-1440-dark");
  await page.waitForTimeout(1300);
  check(await anchor.getAttribute("data-signal") === "idle", "returns to idle");
  await page.click("button:has-text('Simulate burst')");
  await page.waitForTimeout(1600);
  check(await box.getAttribute("data-circuit-pulses") === "2" && await box.getAttribute("data-circuit-coalesced") === "2", "burst of three coalesces into one pulse", { pulses: await box.getAttribute("data-circuit-pulses"), coalesced: await box.getAttribute("data-circuit-coalesced") });
  await page.click('.ngds-crumbs a[href="#/systems/strawberry-tower"]');
  await page.click('section[aria-label="Nodes"] a[href="#/nodes/reservoir-node"]');
  await page.waitForTimeout(300);
  check(await page.locator(".ngds-spatial__anchor .ngds-anchor").getAttribute("data-signal") === "idle" && await page.locator(".ref-node-anchor").getAttribute("data-circuit-pulses") === "0", "earlier receipts do not replay on revisit");
  await page.close();

  const reduced = await open("scenario=attention&theme=light&autoplay=off&motion=reduce", "/nodes/reservoir-node");
  await reduced.click("button:has-text('Simulate reading receipt')");
  const a2 = reduced.locator(".ngds-spatial__anchor .ngds-anchor");
  check(await a2.getAttribute("data-signal") === "glow", "reduced motion: static glow instead of travel");
  check(await reduced.locator(".ngds-circuit__travel").evaluate((el) => getComputedStyle(el).animationName) === "none", "reduced motion: no travelling animation");
  check(await reduced.locator(".ngds-circuit__glow").evaluate((el) => getComputedStyle(el).opacity) !== "0", "reduced motion: trace briefly illuminated");
  await shot(reduced, "dsm01-circuit-reduced-motion-glow-1440-light");
  await reduced.waitForTimeout(1300);
  check(await a2.getAttribute("data-signal") === "idle", "reduced motion: glow ends");
  await reduced.close();

  const off = await open("scenario=hub_unavailable&theme=light&autoplay=off", "/nodes/reservoir-node");
  check(await off.locator("button:has-text('Simulate reading receipt')").isDisabled(), "hub unavailable: no simulated receipt");
  await off.close();
  const waiting = await open("scenario=missing&theme=light&autoplay=off", "/nodes/bed-node");
  check(await waiting.locator("button:has-text('Simulate reading receipt')").isDisabled(), "no current reading: no simulated receipt");
  await waiting.close();
}

/* ---------------- T20 · keyboard journey ---------------- */
journey = "T20-keyboard";
{
  const page = await open("scenario=attention&theme=light&autoplay=off");
  await page.keyboard.press("Tab");
  check(/Skip to content/.test((await focused(page)).text), "first Tab reaches the skip link");
  await page.keyboard.press("Enter");
  check((await focused(page)).id === "ngds-main", "Enter on the skip link focuses the main content");
  check(new URL(page.url()).hash === "#/" && await page.locator(".ngds-welcome").count() === 1, "skip link leaves the Home route intact", page.url());
  const detail = await open("scenario=attention&theme=light&autoplay=off", "/gardens/terrace?tab=measurements");
  await detail.keyboard.press("Tab");
  await detail.keyboard.press("Enter");
  check((await focused(detail)).id === "ngds-main" && new URL(detail.url()).hash === "#/gardens/terrace?tab=measurements", "skip link on a detail route keeps route and query", detail.url());
  check(await detail.locator(".ref-board-head").count() === 1 && await detail.locator('[role="tab"][aria-selected="true"]').innerText() === "Measurements", "detail view still rendered after skip");
  await detail.keyboard.press("Tab");
  check(await detail.evaluate(() => document.getElementById("ngds-main").contains(document.activeElement)), "next Tab continues inside the main content");
  await detail.close();
  let found = false;
  for (let i = 0; i < 25 && !found; i += 1) {
    await page.keyboard.press("Tab");
    const f = await focused(page);
    found = f.tag === "A" && f.text === "Terrace Garden";
  }
  check(found, "Garden entry is keyboard reachable");
  await shot(page, "t20-keyboard-home-entry-1440-light");
  await page.keyboard.press("Enter");
  await page.waitForSelector(".ref-board-head");
  for (let i = 0; i < 10; i += 1) {
    await page.keyboard.press("Tab");
    if ((await page.evaluate(() => document.activeElement?.getAttribute("role"))) === "tab") break;
  }
  await page.keyboard.press("ArrowRight");
  check(await page.locator('[role="tab"][aria-selected="true"]').innerText() === "Measurements", "arrow key switches tabs");
  let expand = false;
  for (let i = 0; i < 12 && !expand; i += 1) {
    await page.keyboard.press("Tab");
    expand = !!(await focused(page)).expand;
  }
  check(expand, "Tab reaches an expand action");
  const opener = (await focused(page)).expand;
  await page.keyboard.press("Enter");
  check((await focused(page)).text === "Close", "Enter opens Focus with focus on Close");
  await page.keyboard.press("Escape");
  check((await focused(page)).expand === opener, "Escape returns focus to the opener");
  await shot(page, "t20-keyboard-focus-return-1440-light");
  const dockLabel = await page.locator('.ngds-dock button[data-unavailable] .ngds-dock__label').first().innerText();
  check(/arrives with P4/.test(dockLabel), "deferred destinations are labelled, not fake routes", dockLabel);
  check(await page.locator('.ngds-dock a').count() === 1, "only Home is a working dock link");
  await page.close();

  const mobile = await open("scenario=attention&theme=dark&autoplay=off", "/gardens/terrace?tab=measurements", "390");
  const dock = await rect(mobile, ".ngds-dock");
  let obscured = 0;
  let underHeader = 0;
  for (let i = 0; i < 40; i += 1) {
    await mobile.keyboard.press("Tab");
    // Focusable content in main (not the dock itself, not a whole tab panel).
    const r = await mobile.evaluate(() => { const el = document.activeElement; if (!el || !document.getElementById("ngds-main")?.contains(el) || el.getAttribute("role") === "tabpanel") return null; const b = el.getBoundingClientRect(); const header = document.querySelector(".ngds-shell__header"); const h = document.querySelector(".ngds-shell__float").getBoundingClientRect(); return { top: b.top, bottom: b.bottom, headerBottom: header.hasAttribute("data-hidden") ? 0 : h.bottom }; });
    if (r && r.bottom > dock.y && r.top < dock.y + dock.h) obscured += 1;
    if (r && r.top < r.headerBottom - 1 && r.bottom > 0) underHeader += 1;
  }
  check(obscured === 0, "390 px: focused content is never under the bottom dock", { obscured });
  check(underHeader === 0, "390 px: focused content is never under the floating capsule row", { underHeader });
  await mobile.close();
}

/* ---------------- Mobile-first AppShell ---------------- */
journey = "AppShell-mobile";
{
  for (const [vp, theme, scenario] of [["320", "light", "attention"], ["390", "dark", "hub_unavailable"]]) {
    const page = await open(`scenario=${scenario}&theme=${theme}&autoplay=off`, "/", vp);
    const hub = page.locator(".ngds-capsule__hub");
    const expected = scenario === "hub_unavailable" ? "Hub unavailable" : "Hub connected";
    check(await page.getByRole("button", { name: new RegExp(`^${expected}`) }).count() === 1, `${vp} px: compact hub control keeps its state in its accessible name`);
    const hr = await rect(page, ".ngds-capsule__hub");
    check(hr.w >= 43.5 && hr.h >= 43.5 && hr.w <= 48, `${vp} px: hub is a compact 44 px control`, hr);
    check(await page.locator(`.ngds-capsule__hub svg.lucide-${scenario === "hub_unavailable" ? "cloud-off" : "wifi"}`).count() === 1, `${vp} px: icon shape carries the state`);
    await hub.click();
    const details = page.locator(".ngds-capsule__details");
    check(await details.isVisible() && new RegExp(expected).test(await details.innerText()) && /nodegarden\.local/.test(await details.innerText()), `${vp} px: connectivity details are discoverable`);
    const dr = await rect(page, ".ngds-capsule__details");
    check(dr.x >= 0 && dr.x + dr.w <= Number(vp), `${vp} px: details stay within the viewport`, dr);
    if (vp === "390") await shot(page, "appshell-hub-details-390-dark");
    await page.keyboard.press("Escape");
    check(!(await details.isVisible()) && await hub.getAttribute("aria-expanded") === "false", `${vp} px: Escape closes the details`);
    if (vp === "320") await shot(page, "appshell-top-row-320-light");
    check(page.errors.length === 0, "no page errors", page.errors);
    await page.close();
  }
  const wide = await open("scenario=attention&theme=light&autoplay=off");
  check(/Hub connected · nodegarden\.local/.test(await wide.locator(".ngds-capsule__hub").innerText()), "desktop: state text and instance stay visible");
  await wide.close();
  for (const viewport of [{ width: 844, height: 390 }, { width: 1280, height: 720 }, { width: 1920, height: 1080 }]) {
    const page = await open("scenario=critical&theme=light&autoplay=off", "/", "1440", { viewport });
    await page.waitForTimeout(3_300);
    const art = await rect(page, ".ngds-spatial__anchor .ngds-anchor__art");
    const head = await rect(page, ".ngds-welcome__headline");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    check(overflow <= 0 && Math.abs(art.w / art.h - 1.125) < 0.02, `${viewport.width}×${viewport.height}: hero scales without distortion or overflow`, { art, overflow });
    const mid = head.y + head.h / 2;
    if (viewport.width > 850) check(mid > art.y && mid < art.y + art.h, `${viewport.width}×${viewport.height}: headline sits beside the art, not above or below it`, { art, head });
    await shot(page, `home-${viewport.width}x${viewport.height}-light`);
    await page.close();
  }
}

/* ---------------- Floating Utility Capsule (owner experiment, PROVISIONAL) ---------------- */
async function floatingCapsule() {
  journey = "Floating-capsule";
  const capsuleStyle = (page) => page.locator(".ngds-capsule").evaluate((el) => { const cs = getComputedStyle(el); return { opacity: Number(cs.opacity), transform: cs.transform, events: cs.pointerEvents, duration: cs.transitionDuration, property: cs.transitionProperty }; });
  const inView = (r, vw, vh) => r.x >= 0 && r.y >= 0 && r.x + r.w <= vw && r.y + r.h <= vh;

  // 390 px, long Garden page, reference band above the row.
  const page = await open("scenario=attention&theme=light&autoplay=off", "/gardens/terrace", "390");
  const header = page.locator(".ngds-shell__header");
  const isHidden = async () => (await header.getAttribute("data-hidden")) !== null;
  const scrollTo = async (y) => { await page.evaluate((top) => window.scrollTo(0, top), y); await page.waitForTimeout(60); };
  const topBrand = await rect(page, ".ngds-brand");
  const topCapsule = await rect(page, ".ngds-capsule");
  const topHeader = await rect(page, ".ngds-shell__header");
  check(topBrand.x + topBrand.w <= topCapsule.x && Math.abs((topBrand.y + topBrand.h / 2) - (topCapsule.y + topCapsule.h / 2)) < 1 && Math.abs(topCapsule.y - topHeader.y - 12) < 1 && Math.abs(topHeader.h - 78) < 1,
    "top of page: brand and capsule keep the current one-row arrangement", { topBrand, topCapsule, topHeader });
  const shell = await page.evaluate(() => {
    const h = document.querySelector(".ngds-shell__header");
    return { position: getComputedStyle(h).position, bg: getComputedStyle(h).backgroundColor, floatBg: getComputedStyle(document.querySelector(".ngds-shell__float")).backgroundColor, inHeader: h.contains(document.querySelector(".ngds-capsule")) && h.contains(document.getElementById("attention-panel")) };
  });
  check(shell.position === "static" && shell.bg === "rgba(0, 0, 0, 0)" && shell.floatBg === "rgba(0, 0, 0, 0)", "brand row in normal flow, no full-width background", shell);
  check(shell.inHeader, "capsule and Attention Panel stay inside the header landmark");
  await page.evaluate(() => { window.__toggles = 0; new MutationObserver(() => { window.__toggles += 1; }).observe(document.querySelector(".ngds-shell__header"), { attributes: true, attributeFilter: ["data-hidden"] }); });
  const cards = page.locator('section[aria-label="Systems"]');
  const docTop = () => cards.evaluate((el) => Math.round(el.getBoundingClientRect().top + window.scrollY));
  const before = await docTop();

  await scrollTo(150);
  const brand150 = await rect(page, ".ngds-brand");
  const cap150 = await rect(page, ".ngds-capsule");
  check(!(await isHidden()) && brand150.y < topBrand.y - 140 && Math.abs(cap150.y - 12) < 1, "small scroll: the brand scrolls with the page, the capsule floats at the top", { brand150, cap150 });
  for (let y = 160; y <= 700; y += 10) await scrollTo(y);
  check(await isHidden(), "capsule hides after meaningful downward scrolling");
  await page.waitForTimeout(300);
  const hiddenStyle = await capsuleStyle(page);
  const hiddenCap = await rect(page, ".ngds-capsule");
  check(hiddenStyle.opacity === 0 && hiddenStyle.events === "none", "hidden capsule is fully faded and lets taps through", hiddenStyle);
  check(await page.evaluate(({ x, y }) => !document.elementFromPoint(x, y)?.closest(".ngds-shell__header"), { x: hiddenCap.x + hiddenCap.w / 2, y: hiddenCap.y + hiddenCap.h / 2 }), "content under the hidden capsule receives the tap");
  check((await rect(page, ".ngds-shell__header")).y + topHeader.h <= 0 && (await rect(page, ".ngds-brand")).y + topBrand.h <= 0, "brand and row are out of view");
  check(await docTop() === before, "no layout jump", { before, after: await docTop() });
  check(await page.evaluate(() => window.__toggles) === 1, "one change for a long downward scroll: no flicker", await page.evaluate(() => window.__toggles));
  check(await page.locator(".ngds-dock").isVisible() && (await rect(page, ".ngds-dock")).y < 844, "bottom dock stays available");

  await scrollTo(699);
  check(!(await isHidden()), "the first upward pixel brings the capsule back");
  await page.waitForTimeout(40);
  const mid = await capsuleStyle(page);
  check(mid.opacity > 0 && mid.opacity < 1, "it returns with a fade, not a jump", mid);
  await page.waitForTimeout(260);
  const back = await rect(page, ".ngds-capsule");
  const backStyle = await capsuleStyle(page);
  check(backStyle.opacity === 1 && Math.abs(back.y - 12) < 1 && Math.abs(back.x + back.w - (390 - 16)) < 1, "returns floating at the top right", { back, backStyle });
  check(/opacity/.test(backStyle.property) && /transform/.test(backStyle.property) && backStyle.duration.split(", ").every((d) => d === "0.16s"), "motion: short rise and fade, 160 ms (--motion-fast)", backStyle);
  check((await rect(page, ".ngds-brand")).y + topBrand.h <= 0, "the brand does not come back with it");
  check(await page.evaluate(() => !document.elementFromPoint(120, 40)?.closest(".ngds-shell__header")), "page content shows beside the capsule: no full-width bar");
  await shot(page, "floating-capsule-returns-390-light");

  await scrollTo(746);
  check(!(await isHidden()), "47 px of downward travel after a reversal keeps it visible");
  await scrollTo(747);
  check(await isHidden(), "48 px of downward travel after a reversal hides it");
  await scrollTo(1100);
  await page.waitForTimeout(300);
  await shot(page, "floating-capsule-hidden-390-light");

  // Keyboard: Shift+Tab from the dock reaches the capsule and brings it back.
  await page.locator(".ngds-dock a").first().focus();
  const y0 = await page.evaluate(() => window.scrollY);
  await page.keyboard.press("Shift+Tab");
  const theme = await rect(page, ".ngds-capsule__button >> nth=1");
  const themeStyle = await capsuleStyle(page);
  check(!(await isHidden()) && themeStyle.opacity === 1 && inView(theme, 390, 844) && /theme/.test((await focused(page)).text), "keyboard focus reveals the capsule at once, control fully visible", { theme, themeStyle, focus: await focused(page) });
  check(await page.evaluate(() => window.scrollY) === y0, "focusing the floating capsule does not scroll the page");
  await scrollTo(1150);
  await scrollTo(1250);
  check(!(await isHidden()), "stays visible while keyboard focus is in it");
  await page.evaluate(() => document.activeElement.blur());

  // Disclosures open from the floating capsule and keep it visible.
  await scrollTo(1000);
  await page.locator(".ngds-capsule__hub").click();
  await page.locator(".ngds-capsule__hub").evaluate((el) => el.blur());
  await scrollTo(1100);
  await scrollTo(1300);
  const details = await rect(page, ".ngds-capsule__details");
  const dockR = await rect(page, ".ngds-dock");
  check(!(await isHidden()) && inView(details, 390, 844) && details.y > 12 + 54 && details.y + details.h < dockR.y, "connectivity details open below the floating capsule and keep it visible", details);
  await page.locator(".ngds-capsule__hub").focus();
  await page.keyboard.press("Escape");
  await page.locator('button[aria-controls="attention-panel"]').click();
  await page.evaluate(() => document.activeElement.blur());
  await scrollTo(1400);
  const panel = await rect(page, "#attention-panel");
  check(!(await isHidden()) && Math.abs(panel.x - 16) < 1 && Math.abs(panel.x + panel.w - 374) < 1 && panel.y >= 12 + 54 - 8 && panel.y + panel.h <= dockR.y, "Attention Panel opens under the floating capsule, between it and the dock", { panel, dockR });
  await shot(page, "floating-capsule-attention-open-390-light");
  await page.locator("#attention-panel-title").focus();
  await page.keyboard.press("Escape");
  check(await page.locator("#attention-panel").isHidden() && await page.evaluate(() => document.activeElement?.getAttribute("aria-controls")) === "attention-panel", "Escape closes the panel and returns focus to the bell");

  // Keyboard sweep through main: nothing focused under the capsule row or the dock.
  await scrollTo(0);
  check(!(await isHidden()) && near(await rect(page, ".ngds-capsule"), topCapsule) && near(await rect(page, ".ngds-brand"), topBrand), "top of the page: the original arrangement again");
  await page.locator("#ngds-main").focus();
  let obscured = 0;
  for (let i = 0; i < 30; i += 1) {
    await page.keyboard.press("Tab");
    const r = await page.evaluate(() => { const el = document.activeElement; if (!el || !document.getElementById("ngds-main")?.contains(el) || el.getAttribute("role") === "tabpanel") return null; const b = el.getBoundingClientRect(); const c = document.querySelector(".ngds-capsule").getBoundingClientRect(); const d = document.querySelector(".ngds-dock").getBoundingClientRect(); const capVisible = !document.querySelector(".ngds-shell__header").hasAttribute("data-hidden"); const overlaps = (o) => b.left < o.right && b.right > o.left && b.top < o.bottom && b.bottom > o.top; return (capVisible && overlaps(c)) || overlaps(d); });
    if (r) obscured += 1;
  }
  check(obscured === 0, "keyboard focus in main is never under the capsule or the dock", { obscured });
  check(page.errors.length === 0, "no page errors", page.errors);
  await page.close();

  // 320 px, dark, real touch scrolling.
  const narrow = await open("scenario=attention&theme=dark&autoplay=off", "/gardens/terrace", "320", { touch: true });
  const nb = await rect(narrow, ".ngds-brand");
  const nc = await rect(narrow, ".ngds-capsule");
  check(nb.x + nb.w <= nc.x && Math.abs((nb.y + nb.h / 2) - (nc.y + nc.h / 2)) < 2, "320 px: brand and capsule share one row at the top");
  await swipe(narrow, { x: 150, y: 600 }, { x: 150, y: 150 });
  await narrow.touchscreen.tap(4, 400);
  await narrow.waitForTimeout(300);
  check(await narrow.evaluate(() => window.scrollY > 200 && !!document.querySelector(".ngds-shell__header[data-hidden]")), "320 px: a native touch scroll down hides the capsule");
  await swipe(narrow, { x: 150, y: 300 }, { x: 150, y: 380 });
  await narrow.touchscreen.tap(4, 400);
  await narrow.waitForTimeout(300);
  const nBack = await rect(narrow, ".ngds-capsule");
  check(await narrow.evaluate(() => !document.querySelector(".ngds-shell__header[data-hidden]")) && Math.abs(nBack.y - 8) < 1 && Math.abs(nBack.x + nBack.w - (320 - 12)) < 1 && (await rect(narrow, ".ngds-brand")).y + nb.h <= 0, "320 px: a touch scroll up brings back only the capsule, top right", nBack);
  await shot(narrow, "floating-capsule-returns-320-dark");
  // Landscape: essential access only.
  await narrow.setViewportSize({ width: 844, height: 390 });
  await narrow.waitForTimeout(300);
  await narrow.evaluate(() => window.scrollBy(0, -1));
  await narrow.waitForTimeout(300);
  await narrow.locator('button[aria-controls="attention-panel"]').tap();
  const lp = await rect(narrow, "#attention-panel");
  const ld = await rect(narrow, ".ngds-dock");
  check(lp.y >= 0 && lp.y + lp.h <= ld.y && ld.y + ld.h <= 390, "landscape: the panel opens from the floating capsule and leaves the dock reachable", { lp, ld });
  await shot(narrow, "floating-capsule-landscape-844-dark");
  check(narrow.errors.length === 0, "no page errors (320 px, landscape)", narrow.errors);
  await narrow.close();

  // Reduced motion: no animation, the state still changes.
  const reduced = await open("scenario=attention&theme=light&autoplay=off&motion=reduce", "/gardens/terrace", "390");
  for (let y = 0; y <= 700; y += 20) await reduced.evaluate((top) => window.scrollTo(0, top), y);
  await reduced.waitForTimeout(60);
  const rs = await capsuleStyle(reduced);
  check(rs.duration.split(", ").every((d) => d === "0s") && rs.opacity === 0 && ["none", "matrix(1, 0, 0, 1, 0, 0)"].includes(rs.transform), "reduced motion: the capsule hides without animation or movement", rs);
  await reduced.evaluate(() => window.scrollBy(0, -1));
  await reduced.waitForTimeout(60);
  check((await capsuleStyle(reduced)).opacity === 1, "reduced motion: it returns at once");
  await reduced.close();

  // Desktop AppShell: wrappers are layout-only, header row unchanged.
  const desk = await open("scenario=attention&theme=light&autoplay=off", "/gardens/terrace");
  const dk = await desk.evaluate(() => ({ wrappers: [".ngds-shell__frame", ".ngds-shell__track", ".ngds-shell__float"].map((s) => getComputedStyle(document.querySelector(s)).display), position: getComputedStyle(document.querySelector(".ngds-shell__header")).position }));
  check(dk.wrappers.every((d) => d === "contents") && dk.position === "relative", "desktop: layout-only wrappers, header row unchanged", dk);
  await desk.close();
}

/* ---------------- Final owner polish ---------------- */
await ownerPolish();
async function ownerPolish() {
  journey = "Owner-polish";
  // 1. Mobile header: superseded by the floating-capsule experiment (own journey).
  await floatingCapsule();
  journey = "Owner-polish";
  const desk = await open("scenario=attention&theme=light&autoplay=off", "/gardens/terrace");
  await desk.locator(".ngds-spatial__board").evaluate((el) => { el.scrollTop = 600; });
  await desk.waitForTimeout(100);
  check(await desk.locator(".ngds-shell__header").evaluate((el) => getComputedStyle(el).position) === "relative" && await desk.locator(".ngds-shell__header[data-hidden]").count() === 0, "desktop header unchanged (no auto-hide)");

  // 2. Navigation indicator: the selected circle only.
  const home = desk.locator('.ngds-dock a[aria-current="page"], .ngds-dock a[data-section]').first();
  const dockStyle = await home.evaluate((el) => ({ after: getComputedStyle(el, "::after").content, bg: getComputedStyle(el).backgroundColor, ring: getComputedStyle(el).boxShadow }));
  check(dockStyle.after === "none" && dockStyle.bg !== "rgba(0, 0, 0, 0)" && dockStyle.ring !== "none", "dock: selected circle kept, no extra bar", dockStyle);
  await desk.goto(`${baseUrl}?scenario=attention&theme=light&autoplay=off#/`);
  await desk.waitForSelector(".ngds-welcome");
  check(await desk.locator('.ngds-dock a[aria-current="page"]').count() === 1, "dock: current page semantics kept");
  await desk.locator(".ngds-dock a").focus();
  await desk.keyboard.press("Shift+Tab");
  await desk.keyboard.press("Tab");
  check(await desk.locator(".ngds-dock a").evaluate((el) => el.matches(":focus-visible") && getComputedStyle(el).outlineStyle !== "none"), "dock: keyboard focus ring kept");

  // 3. Object navigation styling.
  await desk.goto(`${baseUrl}?scenario=attention&theme=light&autoplay=off#/systems/strawberry-tower`);
  await desk.waitForSelector(".ngds-crumbs");
  const deco = (sel) => desk.locator(sel).first().evaluate((el) => getComputedStyle(el).textDecorationLine);
  check(await deco(".ngds-object-card__link") === "none" && await deco(".ngds-crumbs a") === "none", "object names and breadcrumbs: no permanent underline");
  await desk.hover(".ngds-object-card__link >> nth=0");
  check(await deco(".ngds-object-card__link") === "underline", "object name underlines on hover");
  await desk.locator(".ngds-crumbs a").first().focus();
  await desk.keyboard.press("Shift+Tab");
  await desk.keyboard.press("Tab");
  check(await deco(".ngds-crumbs a") === "underline" && await desk.locator(".ngds-crumbs a").first().evaluate((el) => getComputedStyle(el).outlineStyle !== "none"), "breadcrumb focus: underline and focus ring");
  check(await desk.locator(".ngds-object-card a[href], .ngds-crumbs a[href]").count() >= 4, "link semantics kept");
  await desk.goto(`${baseUrl}?scenario=attention&theme=light&autoplay=off#/gardens/terrace`);
  await desk.waitForSelector(".ref-page .ref-link");
  check(await desk.locator(".ref-page .ref-link").evaluate((el) => getComputedStyle(el).textDecorationLine) === "underline", "inline text link keeps its underline");
  await desk.close();

  // 4. Node Overview hierarchy.
  for (const [vp, scenario] of [["390", "attention"], ["1440", "hub_unavailable"]]) {
    const node = await open(`scenario=${scenario}&theme=light&autoplay=off`, "/nodes/reservoir-node", vp);
    const facts = node.locator(".ngds-facts").first();
    const visible = await node.locator("#ngds-main").innerText();
    const order = await node.evaluate(() => ["section[aria-label=Readings]", ".ngds-facts"].map((s) => document.querySelector(s).getBoundingClientRect().top));
    check(order[0] < order[1], `${vp} px: readings come before technical facts`);
    check(/Connectivity/.test(visible) && /Last contact/.test(visible) && /Power policy\s+Wired/.test(visible), `${vp} px: connectivity, last contact and power visible`);
    check(scenario !== "hub_unavailable" || /Unknown \(hub unavailable\)/.test(visible), `${vp} px: connectivity uncertainty stays visible`);
    check(!/dBm|Firmware|90723C|ESP32 DevKit/.test(visible) && await node.locator(".ngds-facts__details").first().getAttribute("open") === null, `${vp} px: diagnostics collapsed under Technical details`, visible);
    if (vp === "390") await shot(node, "node-overview-readings-390-light");
    const summary = node.getByText("Technical details", { exact: true });
    await summary.focus();
    if (vp === "390") {
      await node.waitForTimeout(350);
      await shot(node, "node-overview-facts-collapsed-390-light");
    }
    await node.keyboard.press("Enter");
    const all = await facts.innerText();
    check(/Wi-Fi signal\s+(−62 dBm|Unknown)/.test(all) && /Firmware\s+0\.2\.2 \(fixture\)/.test(all) && /Node ID\s+90723C/.test(all) && /Board\s+ESP32 DevKit \(reported\)/.test(all), `${vp} px: every diagnostic value available on request`);
    if (vp === "1440") {
      await facts.locator("dd").last().scrollIntoViewIfNeeded();
      await shot(node, "node-overview-technical-details-1440-light");
    }
    await node.keyboard.press("Space");
    check(await summary.evaluate((el) => !el.parentElement.open && el === document.activeElement), `${vp} px: Space collapses diagnostics and retains keyboard focus`);
    check(node.errors.length === 0, "no page errors", node.errors);
    await node.close();
  }
}

/* ---------------- T20 · responsive and theme matrix ---------------- */
journey = "T20-matrix";
const MATRIX = [
  { id: "home", hash: "/", scenario: "critical" },
  { id: "garden", hash: "/gardens/terrace", scenario: "attention" },
  { id: "garden-measurements", hash: "/gardens/terrace?tab=measurements", scenario: "attention" },
  { id: "system", hash: "/systems/strawberry-tower", scenario: "attention" },
  { id: "node", hash: "/nodes/reservoir-node", scenario: "attention" },
  { id: "compare", hash: "/gardens/terrace?tab=measurements&focus=ph-a&compare=ec-tower", scenario: "attention" },
  { id: "camera-node", hash: "/nodes/terrace-camera", scenario: "attention" },
  { id: "node-config", hash: "/nodes/reservoir-node?tab=configuration", scenario: "missing" },
];
const CURATED = new Set([
  "home-390-light", "home-390-dark", "home-320-light", "home-1440-dark",
  "garden-390-light", "garden-1440-dark", "garden-measurements-320-dark", "garden-measurements-1440-light",
  "system-1440-light", "system-390-dark", "node-390-light", "node-1440-light",
  "compare-390-light", "compare-320-dark", "camera-node-390-dark", "node-config-1440-dark",
]);
for (const view of MATRIX) for (const vp of Object.keys(VIEWPORTS)) for (const theme of ["light", "dark"]) {
  const page = await open(`scenario=${view.scenario}&theme=${theme}&autoplay=off`, view.hash, vp);
  await page.waitForTimeout(view.id === "home" ? 3_300 : 150); // Home: after the entrance
  const probe = await page.evaluate(() => {
    const doc = document.documentElement;
    const offenders = [...document.querySelectorAll(".ngds-shell__main *")]
      .filter((el) => el.getBoundingClientRect().right > doc.clientWidth + 1 && getComputedStyle(el).position !== "fixed")
      .slice(0, 3).map((el) => el.className?.baseVal ?? el.className);
    const b = document.querySelector(".ngds-brand").getBoundingClientRect();
    const c = document.querySelector(".ngds-capsule").getBoundingClientRect();
    const headerRow = Math.abs((b.top + b.bottom) / 2 - (c.top + c.bottom) / 2) <= 4 && doc.clientWidth - c.right <= 25;
    const small = [...document.querySelectorAll(".ngds-dock__button, .ngds-capsule__button, .ngds-capsule__hub, .ngds-dots__dot, .ngds-dots__pause, .ngds-mc__expand, .ngds-crumbs a, [role=tab]")]
      .filter((el) => el.offsetParent !== null)
      .map((el) => el.getBoundingClientRect())
      .filter((r) => r.width < 44 - 0.5 || r.height < 44 - 0.5).length;
    return { overflow: doc.scrollWidth - doc.clientWidth, offenders, small, headerRow, theme: document.querySelector("[data-ngds]")?.getAttribute("data-ngds-theme") };
  });
  const name = `${view.id}-${vp}-${theme}`;
  const ok = probe.overflow <= 0 && probe.small === 0 && probe.headerRow && probe.theme === theme && page.errors.length === 0;
  results.matrix.push({ name, ...probe, errors: page.errors });
  check(ok, `${name}: no overflow, brand and capsule on one row, 44 px targets, theme applied, no errors`, ok ? undefined : { ...probe, errors: page.errors });
  if (CURATED.has(name)) {
    // Viewport captures, as a person sees them: a full-page capture would
    // paint the fixed bottom dock over the middle of the page.
    await shot(page, `matrix-${name}`);
    if (vp !== "1440") {
      await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      await page.waitForTimeout(100);
      await shot(page, `matrix-${name}-end`);
    }
  }
  await page.close();
}

await finish("p2-daily-results.json");

async function finish(filename) {
  await browser.close();
  results.summary = {
    checks: Object.values(results.journeys).flat().length,
    failed: results.failures.length,
    matrixViews: results.matrix.length,
  };
  await writeFile(path.join(outDir, filename), `${JSON.stringify(results, null, 2)}\n`);
  console.log(`P2 daily evidence: ${results.summary.checks} checks, ${results.summary.failed} failed, ${results.summary.matrixViews} matrix views → ${outDir}`);
  for (const f of results.failures) console.log(`  FAIL ${f}`);
  process.exit(results.failures.length ? 1 : 0);
}
