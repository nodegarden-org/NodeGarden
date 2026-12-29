/**
 * P4.1-OE1 Living Hardware Views (2026-12-13; first written for P4.0/P4.1):
 * visual and functional browser evidence for the connected reference
 * (`daily.html?journey=manage#/hardware`). NOT a CI test; presentation
 * semantics and the fixture authority are pinned by
 * scripts/test-ds-v2-manage.mjs and hub/tests/test_alpha_p4_reference_fixtures.py.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-manage-evidence.mjs <reference-dist> <out-dir>
 *
 * The P4.1 evidence in docs/evidence/frontend/alpha-p4/p41 was written by
 * the version of this runner before OE1; it is kept as evaluated.
 *
 * Every scenario is reached through the Reference controls (no URL
 * editing), at 320, 390 and 1440 px, light and dark, in Gallery and List,
 * with keyboard, touch, text enlargement and reduced-motion checks, the
 * layout switch, the dock label and the connected P3 flows.
 */
import { createServer } from "node:http";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [dist, outDir] = process.argv.slice(2);
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE ?? "playwright");
await mkdir(outDir, { recursive: true });

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2" };
const requests = [];
const server = createServer(async (req, res) => {
  requests.push(req.url);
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
const results = { chromium: browser.version(), generatedAt: new Date().toISOString(), checks: [], failures: [] };
let group = "setup";
function check(ok, text, detail) {
  results.checks.push({ group, ok: !!ok, label: text, ...(detail === undefined ? {} : { detail }) });
  if (!ok) results.failures.push(`${group}: ${text}${detail === undefined ? "" : ` (${JSON.stringify(detail)})`}`);
}
async function guarded(name, fn) {
  if (process.env.ONLY && !name.startsWith(process.env.ONLY)) return;
  group = name;
  try { await fn(); } catch (e) { check(false, "completed without an exception", String(e).split("\n").slice(0, 5).join(" | ")); }
}

const SIZES = { 320: { width: 320, height: 568 }, 390: { width: 390, height: 844 }, 1440: { width: 1440, height: 900 } };
const errors = [];
const apiCalls = [];
/** Opens the plain management entry; scenarios are chosen in the Reference controls afterwards. */
async function open({ size = 390, theme = "light", reduced = false, pace = null, hash = "#/hardware", layout = null } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("request", (r) => { if (/\/api\//.test(r.url())) apiCalls.push(r.url()); });
  if (layout) await page.addInitScript((l) => { if (!sessionStorage.getItem("oe1-seeded")) { localStorage.setItem("nodegarden.hardware.layout", l); sessionStorage.setItem("oe1-seeded", "1"); } }, layout);
  await page.goto(`${base}?journey=manage&theme=${theme}${pace ? `&pace=${pace}` : ""}${hash}`);
  await page.waitForSelector("[data-ngds]");
  await page.waitForTimeout(300);
  return page;
}
const settle = (page, ms = 350) => page.waitForTimeout(ms);
const shot = (page, name, full = true) => page.screenshot({ path: path.join(outDir, `oe1-${name}.png`), fullPage: full });
const noOverflow = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const text = async (loc) => (await loc.innerText()).replace(/\s+/g, " ").trim();
const main = (page) => page.locator("main").first();
const btn = (page, name) => page.getByRole("button", { name, exact: typeof name === "string" });
const cards = (page) => page.locator(".ref-workshop [data-node]");
const cardIds = (page) => cards(page).evaluateAll((els) => els.map((e) => e.getAttribute("data-node")));
async function band(page, fn) {
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
  await fn();
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; });
  await settle(page);
}
const bandSelect = (page, label, value) => band(page, () => page.getByLabel(label, { exact: true }).selectOption(value));
async function scenario(page, id) {
  await bandSelect(page, "Installation", id);
  await page.waitForSelector(".ref-workshop");
  await settle(page, 500);
}
async function tap(locator) {
  await locator.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await locator.page().waitForTimeout(120);
  await locator.click();
}
/** The P3 band's "Next hub response" (pace=step). */
const nextResponse = (page) => btn(page, "Next hub response").click().then(() => settle(page, 250));


const EXPECT = {
  household: { setup: 1, operational: 8 },
  setup_running: { setup: 2, operational: 8 },
  setup_rejected: { setup: 2, operational: 8 },
  small: { setup: 0, operational: 1 },
  empty: { setup: 0, operational: 0 },
  fleet40: { setup: 2, operational: 38 },
  edge: { setup: 2, operational: 5 },
};
const opCards = (page) => page.locator(".ref-workshop .ngds-hwcard[data-node]");
const opIds = (page) => opCards(page).evaluateAll((els) => els.map((e) => e.getAttribute("data-node")));
const setupRows = (page) => page.locator('[data-section="setup"] [data-node]');
/** Switch layout with the real control and wait until the cards are in it. */
const choose = async (page, layout) => {
  await page.locator(`[data-layout-choice="${layout}"]`).click();
  await page.waitForSelector(`.ref-workshop__grid[data-layout="${layout}"] .ngds-hwcard[data-layout="${layout}"]`, { timeout: 5000 });
  await settle(page, 450);
};
const pressed = (page) => page.locator(".ref-viewswitch [aria-pressed=true]").getAttribute("data-layout-choice");
/** Every card name and fact fully visible (nothing clipped), and nothing wider than the screen. */
const unclipped = (page) => page.evaluate(() => [...document.querySelectorAll(".ngds-hwcard :is(.ngds-hwcard__name, .ngds-hwcard__garden, .ngds-hwcard__place, .ngds-hwcard__status, .ngds-hwcard__facts dd, .ngds-hwcard__foot)")]
  .filter((e) => e.getClientRects().length && (e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 1)).map((e) => e.textContent.slice(0, 40)));

/* ---------- Reference controls: every scenario, repeatable, no URL editing ---------- */
await guarded("controls", async () => {
  const page = await open();
  for (const [id, want] of Object.entries(EXPECT)) {
    await scenario(page, id);
    const setup = await setupRows(page).count();
    const op = await opCards(page).count();
    check(setup === want.setup && op === want.operational, `${id}: ${want.setup} waiting setups and ${want.operational} node cards from the hub answer`, { setup, op });
    const url = new URL(page.url());
    check((url.searchParams.get("ws") ?? "household") === id, `${id}: the choice is kept in the address, so a reload repeats it`, url.search);
  }
  await scenario(page, "fleet40");
  await page.reload();
  await page.waitForSelector(".ref-workshop");
  await settle(page, 500);
  check((await opCards(page).count()) === 38, "reload repeats the last scenario (fleet40)");
  await scenario(page, "household");
  const first = await cardIds(page);
  await scenario(page, "fleet40");
  await scenario(page, "household");
  check(JSON.stringify(await cardIds(page)) === JSON.stringify(first), "choosing a scenario again gives the same Workshop");
  const trace = await page.locator('[data-testid="manage-trace"]').evaluate((e) => e.textContent);
  check(/GET \/api\/fleet/.test(trace) && /200 · 9 items · 3 need attention/.test(trace), "the fixture trace records the Fleet request and the hub's answer", trace.slice(-160));
  await page.context().close();
});

/* ---------- Composition: sizes × themes × layouts ---------- */
const COLS = { gallery: { 320: 2, 390: 2, 1440: 6 }, list: { 320: 1, 390: 1, 1440: 2 } };
for (const [size, theme] of [[320, "light"], [320, "dark"], [390, "light"], [390, "dark"], [1440, "light"], [1440, "dark"]]) {
  await guarded(`visual-${size}-${theme}`, async () => {
    const page = await open({ size, theme });
    await scenario(page, "household");
    check(await pressed(page) === "gallery", `${size}-${theme}: Gallery is the first-time default`);
    for (const layout of ["gallery", "list"]) {
      if (layout === "list") await choose(page, "list");
      const tag = `${layout}-${size}-${theme}`;
      const m = await page.evaluate(() => {
        const cs = [...document.querySelectorAll(".ref-workshop .ngds-hwcard[data-node]")].map((c) => c.getBoundingClientRect());
        return {
          heights: cs.map((r) => Math.round(r.height)),
          widths: cs.map((r) => Math.round(r.width)),
          cols: new Set(cs.map((r) => Math.round(r.x))).size,
          anchors: document.querySelectorAll(".ngds-hwcard .ngds-hwanchor .ngds-art").length,
          rings: document.querySelectorAll(".ngds-hwcard .ngds-hwanchor .ngds-hwstatus").length,
          facts: [...document.querySelectorAll(".ngds-hwcard__facts")].filter((e) => e.getClientRects().length).length,
        };
      });
      check(await noOverflow(page), `${tag}: no horizontal overflow`);
      check(m.anchors === 8 && m.rings === 8, `${tag}: every card has the P3 board with its status ring`, m);
      check(m.cols === COLS[layout][size], `${tag}: ${COLS[layout][size]} column(s)`, m.cols);
      check(Math.max(...m.heights) - Math.min(...m.heights) <= 1 && Math.max(...m.widths) - Math.min(...m.widths) <= 1, `${tag}: uniform cards`, { h: [...new Set(m.heights)], w: [...new Set(m.widths)] });
      check(layout === "gallery" ? m.facts === 0 : m.facts === 8, `${tag}: ${layout === "gallery" ? "no diagnostics in the Gallery" : "firmware and power in the List"}`, m.facts);
      check((await unclipped(page)).length === 0, `${tag}: nothing clipped`, await unclipped(page));
      check(!(await page.locator(".ref-workshop .ngds-assessment, .ref-workshop [class*='aura']").count()), `${tag}: no assessment or aura on hardware cards`);
      await shot(page, `w01-household-${tag}`);
    }
    if (size !== 390) {
      await scenario(page, "fleet40");
      for (const layout of ["list", "gallery"]) {
        await choose(page, layout);
        check(await noOverflow(page), `fleet40 ${layout}-${size}-${theme}: no overflow`);
        if (theme === "light") await shot(page, `w02-fleet40-${layout}-${size}-${theme}`, false);
      }
    }
    await page.context().close();
  });
}

/* ---------- Edge cases: long names, missing facts, several issues; text enlargement ---------- */
await guarded("edge", async () => {
  for (const size of [320, 390]) {
    const page = await open({ size });
    await scenario(page, "edge");
    for (const layout of ["gallery", "list"]) {
      await choose(page, layout);
      const tag = `${layout}-${size}`;
      check(await noOverflow(page), `edge ${tag}: no overflow`);
      check((await unclipped(page)).length === 0, `edge ${tag}: long names and placements are never clipped`, await unclipped(page));
      check(/Greenhouse North Wall Nutrient Reservoir Monitor/.test(await text(page.locator('.ngds-hwcard[data-node="E10001"]'))), `edge ${tag}: the long name is shown whole`);
      check(/\+2 issues/.test(await text(page.locator('.ngds-hwcard[data-node="E10004"]'))), `edge ${tag}: several issues are counted, not listed`);
      if (layout === "list") {
        check(/Firmware\s*Not reported/.test(await text(page.locator('.ngds-hwcard[data-node="E10002"]'))), "missing firmware: said as not reported");
        const soil = await text(page.locator('.ngds-hwcard[data-node="E10003"]'));
        check(/Power\s*Battery/.test(soil) && !/%/.test(soil), "battery without a reported level: no invented percentage", soil);
      }
      const symbols = await page.evaluate(() => Object.fromEntries([...document.querySelectorAll(".ngds-hwcard[data-node]")].map((c) => [c.dataset.node, c.querySelector(".ngds-hwstatus").dataset.symbol])));
      check(symbols.E10005 === "unknown" && symbols.E10002 === "unknown" && symbols.E10004 === "alert" && symbols.E10003 === "check", `edge ${tag}: unknown evidence shows the question mark`, symbols);
      await shot(page, `w03-edge-${tag}`);
    }
    await page.context().close();
  }
  // Text enlargement: 150 % page zoom on a phone.
  const big = await open({ size: 390 });
  await scenario(big, "edge");
  for (const layout of ["gallery", "list"]) {
    await choose(big, layout);
    await big.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
    await settle(big, 300);
    check(await noOverflow(big), `150 % text, ${layout}: no horizontal overflow`);
    check((await unclipped(big)).length === 0, `150 % text, ${layout}: nothing clipped`, await unclipped(big));
    if (layout === "list") await shot(big, "w04-edge-list-390-zoom150");
    await big.evaluate(() => { document.documentElement.style.zoom = ""; });
  }
  await big.context().close();
});

/* ---------- Status truth on the cards ---------- */
await guarded("status", async () => {
  const page = await open({ size: 1440, layout: "list" });
  await scenario(page, "household");
  const t = async (id) => text(page.locator(`.ngds-hwcard[data-node="${id}"]`));
  const sym = (id) => page.locator(`.ngds-hwcard[data-node="${id}"] .ngds-hwstatus`).evaluate((e) => `${e.dataset.symbol}/${e.dataset.tone}`);
  check(/No contact/.test(await t("71E4C9")) && /\+1 issue/.test(await t("71E4C9")) && /Last seen 3 h ago/.test(await t("71E4C9")) && await sym("71E4C9") === "alert/error", "offline Climate Node: the hub's reason, error ring, further issue counted, last seen", await t("71E4C9"));
  check(/Battery · 64\s?%/.test(await t("71E4C9")), "battery power and level are technical facts");
  check(/Firmware outdated/.test(await t("5C02B7")) && /Firmware\s*0\.2\.2/.test(await t("5C02B7")) && await sym("5C02B7") === "update/info", "older firmware: informational treatment and the node's version");
  check(/Config rejected/.test(await t("90724A")) && await sym("90724A") === "alert/error", "a rejected configuration: error treatment");
  check(/Contact stale/.test(await t("2B9D55")) && await sym("2B9D55") === "alert/warning", "stale contact: amber attention");
  check(/Connected/.test(await t("90723C")) && await sym("90723C") === "check/ok", "no reason and online: Connected with the green check");
  check(/Strawberry Tower/.test(await t("90723C")) && /ESP32 DevKit/.test(await t("90723C")), "placement and board are shown");
  await bandSelect(page, "Reading store", "unavailable");
  check(/Readings can't be checked right now/.test(await text(main(page))), "telemetry down: stated once, explicitly");
  check(/Assessment unavailable/.test(await t("90723C")) && await sym("90723C") === "unknown/warning", "…and the node shows unknown evidence, not a green check", await t("90723C"));
  await shot(page, "w05-readings-unavailable-list-1440-light");
  await bandSelect(page, "Reading store", "available");
  await bandSelect(page, "Firmware file on the hub", "absent");
  check(await page.locator("[data-firmware-absent]").count() === 1, "no hub firmware file: stated");
  check(!/Firmware outdated/.test(await t("5C02B7")) && /Firmware\s*0\.2\.2/.test(await t("5C02B7")), "…no comparison, while the node's own version is still a fact", await t("5C02B7"));
  await shot(page, "w06-artifact-absent-list-1440-light");
  await bandSelect(page, "Firmware file on the hub", "present");
  await page.context().close();
});

/* ---------- Loading, failing, historical ---------- */
await guarded("states", async () => {
  const page = await open({ size: 390, pace: "step" });
  await scenario(page, "household");
  await bandSelect(page, "Fleet answers", "slow");
  await scenario(page, "small");
  check(await page.locator("[data-loading]").count() === 1 && (await cards(page).count()) === 0, "slow first answer: loading, no invented cards");
  await shot(page, "w07-loading-390-light");
  await nextResponse(page);
  check((await opCards(page).count()) === 1 && !(await page.locator("[data-loading]").count()), "the hub's answer replaces the loading state");
  await bandSelect(page, "Fleet answers", "failing");
  await scenario(page, "household");
  check(/Couldn't load your hardware/.test(await text(main(page))) && (await cards(page).count()) === 0, "failed first answer: an error, nothing shown as current");
  await bandSelect(page, "Fleet answers", "prompt");
  await tap(btn(page, "Try again"));
  await settle(page);
  check((await opCards(page).count()) === 8 && (await setupRows(page).count()) === 1, "Try again loads the list");
  await btn(page, "Disconnect hub").click();
  await settle(page, 500);
  const body = await text(main(page));
  check(/Hub unavailable · showing the last list/.test(body) && (await opCards(page).count()) === 8, "hub gone: the last answer stays, marked as historical", body.slice(0, 160));
  check(await page.locator(".ref-workshop[data-historical]").count() === 1 && await page.locator(".ngds-hwcard[data-historical]").count() === 8, "the page and every card are marked historical");
  const hist = await page.evaluate(() => [...document.querySelectorAll(".ref-workshop .ngds-hwstatus")].map((e) => e.dataset.symbol));
  check(hist.length === 9 && hist.every((s) => s === "history"), "no green check or current status while the hub is unavailable", hist);
  check(/Last known: Connected/.test(body) && /Setup status unknown/.test(body), "…the cards say last known, the setup says unknown");
  await shot(page, "w08-historical-gallery-390-light");
  await choose(page, "list");
  await shot(page, "w08-historical-list-390-light");
  await choose(page, "gallery");
  await btn(page, "Reconnect hub").click();
  await settle(page, 500);
  check(!(await page.locator("[data-historical]").count()), "reconnecting refreshes the list");
  await scenario(page, "empty");
  check(/Add your first node/.test(await text(main(page))) && (await cards(page).count()) === 0 && !(await page.locator(".ref-viewswitch").count()), "empty hub: an invitation to add the first node (no layout switch)");
  await shot(page, "w09-empty-390-light");
  await page.context().close();
  const cold = await open({ size: 390, pace: "step" });
  await bandSelect(cold, "Fleet answers", "slow");
  await scenario(cold, "small");
  await cold.getByRole("button", { name: "Disconnect hub" }).click();
  await nextResponse(cold);
  check(/Hub unavailable/.test(await text(main(cold))) && (await cards(cold).count()) === 0, "no earlier answer and no hub: nothing about the hardware is shown");
  await cold.context().close();
});

/* ---------- Compact toolbar: search, filter disclosure, attention quick filter ---------- */
await guarded("toolbar", async () => {
  const page = await open({ size: 390 });
  await scenario(page, "household");
  const tools = await page.locator(".ref-hwtools").boundingBox();
  check(tools.height <= 48, "phone: the toolbar is one compact row", tools.height);
  check(!(await page.getByLabel("Group", { exact: true }).count()), "grouping, sorting and filters are behind the filter control");
  check(!/next P4 step|arrives in/i.test(await text(main(page))), "no development notes on the Nodes page");
  const attn = page.locator(".ref-attn");
  check(/3 need attention/.test(await attn.innerText()) && await attn.getAttribute("aria-pressed") === "false", "the hub's attention count is a quick filter");
  await tap(attn);
  await settle(page, 400);
  check(await attn.getAttribute("aria-pressed") === "true" && (await opCards(page).count()) === 3, "…which shows the hub's three nodes", await opCards(page).count());
  check(await page.locator('[data-chip="attention"]').count() === 1 && await page.locator(".ref-hwfilter__badge").innerText() === "1", "the active filter is visible as a chip and on the filter control");
  await shot(page, "w10-attention-quick-filter-390-light");
  await tap(page.locator('[data-chip="attention"]'));
  await settle(page, 400);
  check(await attn.getAttribute("aria-pressed") === "false" && (await opCards(page).count()) === 8, "the chip clears it");
  await tap(page.locator(".ref-hwfilter"));
  check(await page.locator(".ref-hwfilter").getAttribute("aria-expanded") === "true" && await page.getByLabel("Group", { exact: true }).isVisible(), "the filter control discloses group, sort and the attention filter");
  await page.getByLabel("Group", { exact: true }).selectOption("garden");
  await page.getByLabel("Sort", { exact: true }).selectOption("placement");
  await settle(page);
  await shot(page, "w11-filters-open-390-light");
  await tap(btn(page, "Done"));
  await settle(page);
  check(await page.locator(".ref-hwchip").count() === 2 && (await page.locator(".ref-workshop__group-title").count()) === 2, "closed again: grouping stays, shown as chips", await page.locator(".ref-hwchip").allInnerTexts());
  await page.context().close();

  const wide = await open({ size: 1440 });
  await scenario(wide, "fleet40");
  const before = await opIds(wide);
  await wide.locator(".ref-hwfilter").click();
  await wide.getByLabel("Group", { exact: true }).selectOption("technical");
  await settle(wide);
  const tech = (await wide.locator(".ref-workshop__group-title").allInnerTexts()).map((s) => s.replace(/\s*\d+$/, ""));
  check(tech[0] === "Needs technical attention", "Technical grouping puts attention first, as groups — not as a sort", tech);
  await shot(wide, "w12-group-technical-1440-light", false);
  await wide.getByLabel("Group", { exact: true }).selectOption("none");
  await wide.getByLabel("Sort", { exact: true }).selectOption("placement");
  await settle(wide);
  const placed = await opIds(wide);
  check(placed.length === before.length && placed.join() !== before.join(), "Sort by placement reorders and keeps every node");
  await wide.getByLabel("Sort", { exact: true }).selectOption("name");
  await settle(wide);
  check((await opIds(wide)).join() === before.join(), "back to Name sort: the hub's order again");
  await wide.getByLabel("Find a node").fill("6a9e02");
  await settle(wide);
  check((await cardIds(wide)).join() === "6A9E02", "search by node id finds the waiting setup", await cardIds(wide));
  await wide.getByLabel("Find a node").fill("no-such-node");
  await settle(wide);
  check(/No nodes match/.test(await text(main(wide))), "a search without matches says so, with Clear search");
  await btn(wide, "Clear search").click();
  await wide.context().close();

  const small = await open({ size: 390 });
  await scenario(small, "small");
  await tap(small.locator(".ref-hwfilter"));
  await small.getByLabel(/Only nodes that need technical attention/).check();
  await settle(small);
  check(/No nodes need technical attention/.test(await text(main(small))), "attention filter with no matches: says so and offers all nodes");
  await small.context().close();
});

/* ---------- Gallery ⇄ List: state, order, focus, scroll, motion, persistence ---------- */
await guarded("switch", async () => {
  const page = await open({ size: 390 });
  await scenario(page, "fleet40");
  await tap(page.locator(".ref-hwfilter"));
  await page.getByLabel("Group", { exact: true }).selectOption("garden");
  await page.getByLabel("Sort", { exact: true }).selectOption("placement");
  await page.getByLabel(/Only nodes that need technical attention/).check();
  await tap(btn(page, "Done"));
  await page.getByLabel("Find a node").fill("node");
  await settle(page, 400);
  const state = async () => ({ ids: await opIds(page), groups: await page.locator(".ref-workshop__group-title").allInnerTexts(), chips: await page.locator(".ref-hwchip").allInnerTexts(), search: await page.getByLabel("Find a node").inputValue() });
  const s1 = await state();
  await choose(page, "list");
  const s2 = await state();
  check(JSON.stringify(s1) === JSON.stringify(s2) && s1.ids.length > 0, "switching keeps search, filter, grouping, sort and the order", { s1: s1.ids.length, s2: s2.ids.length, chips: s2.chips });
  await choose(page, "gallery");
  check(JSON.stringify(await state()) === JSON.stringify(s1), "…in both directions");
  while (await page.locator(".ref-hwchip").count()) { await page.locator(".ref-hwchip").first().click(); await settle(page, 200); }
  await page.getByLabel("Find a node").fill("");
  await settle(page, 300);

  // Focus stays on the same card; scroll keeps the card the person was looking at in place.
  const target = page.locator('.ngds-hwcard[data-node]').nth(9);
  await target.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await settle(page, 200);
  await target.locator(".ngds-hwcard__link").focus();
  const id = await target.getAttribute("data-node");
  const top0 = (await target.boundingBox()).y;
  await page.locator('[data-layout-choice="list"]').evaluate((b) => b.click());
  await settle(page, 500);
  const after = page.locator(`.ngds-hwcard[data-node="${id}"]`);
  check(await page.evaluate(() => document.activeElement?.closest(".ngds-hwcard")?.dataset.node) === id, "focus stays on the same card across the switch", id);
  const top1 = (await after.boundingBox()).y;
  check(Math.abs(top1 - top0) <= 2, "the focused card keeps its place on screen", { top0, top1 });
  await page.locator('[data-layout-choice="gallery"]').focus();
  await page.keyboard.press("Enter");
  await settle(page, 500);
  check(await pressed(page) === "gallery" && await page.evaluate(() => document.activeElement?.dataset.layoutChoice) === "gallery", "keyboard: the switch works with Enter and keeps focus");

  // Motion: a native view transition, bounded to the cards on screen, ~280 ms.
  await page.evaluate(() => {
    window.__vt = [];
    const orig = document.startViewTransition.bind(document);
    document.startViewTransition = (cb) => {
      const entry = {};
      window.__vt.push(entry);
      const transition = orig(() => {
        cb();
        entry.named = [...document.querySelectorAll(".ngds-hwcard")].filter((e) => e.style.viewTransitionName).length;
      });
      // Read a frame later, once the page has set its own timing.
      transition.ready.then(() => requestAnimationFrame(() => {
        const vt = document.getAnimations().filter((a) => a.effect?.pseudoElement?.startsWith("::view-transition"));
        entry.duration = vt.length ? [...new Set(vt.map((a) => `${a.effect.getTiming().duration}ms`))].join(",") : "none";
      }));
      return transition;
    };
  });
  await page.locator('[data-layout-choice="list"]').click();
  await settle(page, 150);
  const during = await page.evaluate(() => window.__vt[0]);
  await settle(page, 700);
  const visible = await page.evaluate(() => [...document.querySelectorAll(".ngds-hwcard")].filter((e) => { const r = e.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight; }).length);
  check(during && during.named > 0 && during.named <= 2 * visible + 2 && during.named < 38, "the transition takes only the cards on screen (bounded for 40 nodes)", { during, visible });
  check(during && during.duration === "280ms", "transition duration ≈ 280 ms", during?.duration);
  check(!(await page.evaluate(() => [...document.querySelectorAll(".ngds-hwcard")].some((e) => e.style.viewTransitionName))), "nothing is left named after the transition");

  // Persistence: this browser remembers; a new browser starts with the Gallery.
  await page.reload();
  await page.waitForSelector(".ref-workshop .ngds-hwcard");
  await settle(page, 400);
  check(await pressed(page) === "list", "the chosen layout is remembered in this browser after a reload");
  await page.context().close();
  const fresh = await open({ size: 390 });
  check(await pressed(fresh) === "gallery", "a browser without a stored choice starts with the Gallery");
  await fresh.context().close();

  const calm = await open({ size: 390, reduced: true });
  await scenario(calm, "fleet40");
  await calm.evaluate(() => { window.__vtCalls = 0; const o = document.startViewTransition.bind(document); document.startViewTransition = (cb) => { window.__vtCalls += 1; return o(cb); }; });
  await choose(calm, "list");
  check(await calm.evaluate(() => window.__vtCalls) === 0 && await pressed(calm) === "list", "reduced motion: the layout changes at once, without a transition");
  await calm.context().close();
});

/* ---------- Setup continuation and connected flows into accepted P2/P3 ---------- */
await guarded("flows", async () => {
  const page = await open({ size: 390 });
  await scenario(page, "household");
  const cont = await text(page.locator(".ref-continue"));
  check(/Let's finish setting up\./.test(cont) && /1 node is waiting for you\./.test(cont) && /Continue setup/.test(cont), "one waiting node: the friendly continuation", cont);
  await shot(page, "w13-continuation-390-light", false);
  await tap(page.locator(".ngds-hwcard[data-node=\"71E4C9\"] .ngds-hwcard__link"));
  await settle(page, 500);
  check(/#\/nodes\/71e4c9/.test(page.url()), "a card opens the existing Node Detail", page.url());
  check(/No current reading · last reported 07:35 UTC/.test(await text(main(page))), "Node Detail tells the same truth (offline: no current reading)");
  await page.goBack();
  await settle(page, 500);
  check(await page.evaluate(() => document.activeElement?.closest(".ngds-hwcard")?.getAttribute("data-node")) === "71E4C9", "back: focus returns to the card the person opened");
  await tap(page.locator('.ngds-hwcard[data-node="C4A012"] .ngds-hwcard__link'));
  await settle(page, 500);
  const nav = await page.locator(".ngds-tab").allInnerTexts();
  check(!nav.some((t) => /Measurements/.test(t)) && nav.some((t) => /Configuration/.test(t)), "camera-only node: Overview and Configuration, no Measurements (O04)", nav);
  await page.goBack();
  await settle(page, 400);
  await tap(page.locator(".ref-continue__action").first());
  await settle(page, 500);
  check(/#\/setup\/meet/.test(page.url()), "Continue setup enters the accepted P3 setup", page.url());
  await page.goto(`${base}?journey=manage&theme=light#/hardware`);
  await settle(page, 600);
  await tap(btn(page, "Add node").first());
  await settle(page, 500);
  check(/#\/start/.test(page.url()), "Add node enters the accepted P3 Hardware Entry", page.url());
  check((await page.locator('[aria-current="page"]').allInnerTexts()).some((t) => /Hardware/.test(t)), "the dock keeps Hardware current during setup");
  await page.context().close();

  // Several waiting nodes: the person chooses; the chosen node is the one set up.
  const edge = await open({ size: 390 });
  await scenario(edge, "edge");
  const ec = await text(edge.locator(".ref-continue"));
  check(/2 nodes are waiting for you\. Choose one to continue\./.test(ec) && (await edge.locator(".ref-continue__action").count()) === 2, "two waiting nodes: an explicit choice for each", ec);
  await shot(edge, "w14-continuation-two-390-light", false);
  for (const [nodeId, label] of [["E10007", "Resume setup"], ["E10006", "Continue setup"]]) {
    await tap(edge.locator(`.ref-continue__node[data-node="${nodeId}"] .ref-continue__action`));
    await settle(edge, 500);
    const meet = await text(main(edge));
    check(/#\/setup\/meet/.test(edge.url()) && meet.includes(nodeId), `${label} for ${nodeId} continues exactly that node`, meet.slice(0, 120));
    await edge.goto(`${base}?journey=manage&theme=light&ws=edge#/hardware`);
    await settle(edge, 600);
  }
  await edge.context().close();

  // Running and rejected setups, stepped through the hub's responses.
  const step = await open({ size: 390, pace: "step" });
  await scenario(step, "setup_running");
  const stages = [];
  let spins = false;
  for (let i = 0; i < 7; i += 1) {
    const row = step.locator('.ref-continue__node[data-node="C4B7E2"]');
    const s = (await row.count()) ? `${await row.evaluate((e) => e.closest(".ref-continue").dataset.kind)}:${(await text(row.locator(".ref-continue__stage"))).split(" · ")[0]}` : (await step.locator('.ngds-hwcard[data-node="C4B7E2"]').count()) ? "card" : "absent";
    if (!spins && (await row.count())) spins = await row.locator(".ngds-hwstatus__spin").evaluate((e) => getComputedStyle(e).animationName !== "none").catch(() => false);
    if (stages.at(-1) !== s) stages.push(s);
    if (i === 0) await shot(step, "w15-setup-running-390-light", false);
    await nextResponse(step);
  }
  check(stages[0] === "running:Sending config" && stages.includes("running:Awaiting confirmation") && stages.at(-1) === "card", "a running setup is told as running, then the node joins the cards", stages);
  check(spins, "only the running operation's ring moves");
  await scenario(step, "setup_rejected");
  for (let i = 0; i < 7 && !(await step.locator('.ref-continue[data-kind="rejected"]').count()); i += 1) await nextResponse(step);
  const rej = await text(step.locator('.ref-continue[data-kind="rejected"]'));
  check(/wasn't set up/.test(rej) && /refused the configuration/.test(rej) && /See what happened/.test(rej) && !/finish setting up/i.test(rej), "a rejected setup is said as rejected, never reassuring", rej);
  await shot(step, "w16-setup-rejected-390-light", false);
  await tap(step.locator('.ref-continue[data-kind="rejected"] .ref-continue__action'));
  await settle(step, 600);
  check(/#\/setup\/apply\?op=/.test(step.url()), "…with the accepted P3 operation view and its recovery", step.url());
  await step.context().close();
});

/* ---------- Firmware destination (P4.2 replaced the P4.1 placeholder; scripts/ds-v2-manage-p42-evidence.mjs covers it) ---------- */
await guarded("firmware", async () => {
  const page = await open({ size: 390 });
  await tap(page.getByRole("link", { name: "Firmware" }));
  await settle(page, 500);
  const t = await text(main(page));
  check(/#\/hardware\/firmware/.test(page.url()) && !/Keep your nodes growing/.test(t) && /Find firmware/.test(t) && /Selected firmware/.test(t), "Firmware is a destination that states the selected firmware, under the shared toolbar (P4.2-OE3)", t.slice(0, 120));
  check(await page.locator('.ref-fwcard--select[aria-pressed="true"]').count() === 0 && !(await page.locator(".ref-fwbar").count()), "…and nothing is selected or offered for update until the person chooses");
  await page.context().close();
});

/* ---------- Dock label (shared AppShell, owner-authorised) and dock clearance ---------- */
await guarded("dock", async () => {
  const label = (page, i) => page.locator(".ngds-dock__button").nth(i).evaluate((b) => {
    const l = b.querySelector(".ngds-dock__label");
    const r = l.getBoundingClientRect();
    return { state: b.dataset.label ?? null, shown: r.width > 4 && getComputedStyle(l).clipPath === "none", opacity: Number(getComputedStyle(l).opacity), current: b.getAttribute("aria-current") };
  });
  const page = await open({ size: 390 });
  await scenario(page, "household");
  const items = await page.locator(".ngds-dock__button").count();
  await page.locator(".ngds-dock__button").nth(0).tap({ force: true });
  await settle(page, 150);
  const a = await label(page, 0);
  await page.waitForTimeout(1300);
  const b = await label(page, 0);
  await page.waitForTimeout(800);
  const c = await label(page, 0);
  check(a.shown && a.opacity === 1 && b.shown && b.opacity === 1, "touch: the label appears and stays about 1.8 s", { a, b });
  check(!c.shown && c.state === null && c.current === "page", "…then it is gone, while the destination stays highlighted", c);
  await page.locator(".ngds-dock__button").nth(1).tap({ force: true });
  await page.waitForTimeout(200);
  await page.locator(".ngds-dock__button").nth(2).tap({ force: true });
  await page.waitForTimeout(200);
  const many = await page.locator(".ngds-dock__button[data-label]").count();
  check(many === 1 && (await label(page, 2)).shown, "rapid taps: only the latest label is shown", many);
  await page.waitForTimeout(2300);
  check(await page.locator(".ngds-dock__button[data-label]").count() === 0, "…and no label or timer is left behind");
  // Fade: between 1.8 s and 2.05 s the label is fading.
  await page.locator(".ngds-dock__button").nth(2).tap({ force: true });
  await page.waitForTimeout(1900);
  const f = await label(page, 2);
  check(f.state === "fading" && f.opacity < 1, "the label fades out (≈250 ms)", f);
  await page.waitForTimeout(500);
  await page.context().close();

  const calm = await open({ size: 390, reduced: true });
  await calm.locator(".ngds-dock__button").nth(0).tap({ force: true });
  await calm.waitForTimeout(1880);
  const r = await label(calm, 0);
  check(r.opacity === 0 || !r.shown, "reduced motion: no fade, the label simply goes", r);
  await calm.context().close();

  const desk = await open({ size: 1440 });
  await desk.locator(".ngds-dock__button").nth(1).hover();
  await settle(desk, 200);
  check((await label(desk, 1)).shown, "desktop: hover shows the label");
  await desk.mouse.move(700, 700);
  await settle(desk, 200);
  check(!(await label(desk, 1)).shown, "…and moving away hides it");
  await desk.locator(".ngds-dock__button").nth(2).click();
  await settle(desk, 300);
  check(await desk.locator(".ngds-dock__button[data-label]").count() === 0, "a mouse click does not start the touch label");
  await desk.keyboard.press("Tab");
  let guard = 0;
  while (!(await desk.evaluate(() => !!document.activeElement?.closest(".ngds-dock"))) && guard++ < 40) await desk.keyboard.press("Tab");
  const focused = await desk.evaluate(() => [...document.querySelectorAll(".ngds-dock__button")].indexOf(document.activeElement));
  await desk.waitForTimeout(2300);
  check(focused >= 0 && (await label(desk, focused)).shown, "keyboard focus keeps its label (not on a timer)");
  await desk.context().close();

  // A press on a control beside the dock is not lost to a focus scroll.
  const press = await open({ size: 390 });
  await scenario(press, "fleet40");
  const sw = press.locator('[data-layout-choice="list"]');
  await sw.evaluate((b) => { const dock = document.querySelector(".ngds-dock").getBoundingClientRect(); window.scrollBy(0, b.getBoundingClientRect().top - dock.top - 8); });
  await settle(press, 200);
  const box = await sw.boundingBox();
  const dockTop = await press.evaluate(() => document.querySelector(".ngds-dock").getBoundingClientRect().top);
  await press.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await settle(press, 500);
  check(box.y + box.height > dockTop && await pressed(press) === "list", "a press on a control beside the dock is not lost (no scroll while pressed)", { y: Math.round(box.y), dockTop: Math.round(dockTop) });
  await press.context().close();

  // Clearance: the floating dock never covers the end of the list.
  for (const [ws, layout] of [["household", "gallery"], ["household", "list"], ["fleet40", "list"]]) {
    const p = await open({ size: 390, layout });
    await scenario(p, ws);
    await p.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await settle(p, 400);
    const m = await p.evaluate(() => {
      const last = [...document.querySelectorAll(".ref-workshop .ngds-hwcard")].at(-1).getBoundingClientRect();
      const dock = document.querySelector(".ngds-dock").getBoundingClientRect();
      return { lastBottom: Math.round(last.bottom), dockTop: Math.round(dock.top) };
    });
    check(m.lastBottom <= m.dockTop - 4, `dock clearance: the last card of ${ws} (${layout}) ends above the dock`, m);
    if (ws === "household") await shot(p, `w17-dock-clearance-${layout}-390-light`, false);
    await p.context().close();
  }
  check(items >= 4, "the dock keeps its destinations", items);
});

/* ---------- Keyboard, touch, reduced motion ---------- */
await guarded("keyboard", async () => {
  const page = await open({ size: 1440 });
  await scenario(page, "household");
  await page.getByLabel("Find a node").focus();
  const order = [];
  for (let i = 0; i < 6; i += 1) {
    await page.keyboard.press("Tab");
    order.push(await page.evaluate(() => {
      const e = document.activeElement;
      return e?.closest(".ngds-hwcard")?.dataset.node ?? e?.closest(".ref-continue__node")?.dataset.node ?? e?.getAttribute("aria-label") ?? e?.textContent?.trim().slice(0, 30);
    }));
  }
  check(/^Filter and arrange/.test(order[0]) && order[1] === "5E19C0" && order[2] === "Gallery view" && order[3] === "List view" && /^[0-9A-F]{6}$/.test(order[4]), "Tab: search, filter, the waiting setup, the layout switch, then the nodes", order);
  check(await page.evaluate(() => getComputedStyle(document.activeElement.closest(".ngds-hwcard")).outlineStyle !== "none"), "the focused card shows a focus ring");
  await shot(page, "w18-keyboard-focus-1440-light", false);
  const id = await page.evaluate(() => document.activeElement.closest(".ngds-hwcard").dataset.node);
  await page.keyboard.press("Enter");
  await settle(page, 500);
  check(page.url().includes(`#/nodes/${id.toLowerCase()}`), "Enter opens the focused node", page.url());
  await page.goBack();
  await settle(page, 500);
  check(await page.evaluate(() => document.activeElement?.closest(".ngds-hwcard")?.dataset.node) === id, "back: focus is on the same card");
  await page.context().close();
});

await guarded("touch", async () => {
  for (const layout of ["gallery", "list"]) {
    const page = await open({ size: 390, layout });
    await scenario(page, "household");
    await tap(page.locator(".ref-attn"));
    await tap(page.locator(".ref-hwfilter"));
    await settle(page);
    const small = await page.locator(".ref-workshop :is(.ngds-hwcard__link, button, input, select, a)").evaluateAll((els) =>
      els.filter((e) => e.getClientRects().length).map((e) => {
        const target = e.closest(".ngds-hwcard") ?? (e.type === "checkbox" ? e.closest("label") : null) ?? e;
        const r = target.getBoundingClientRect();
        return { t: (e.getAttribute("aria-label") ?? e.textContent ?? e.tagName).trim().slice(0, 24), h: Math.round(r.height), w: Math.round(r.width) };
      }).filter((x) => x.h < 44 || x.w < 44));
    check(small.length === 0, `${layout}: touch targets are at least 44 × 44 px`, small);
    await tap(page.locator(".ref-attn"));
    await settle(page, 300);
    const art = await page.locator('.ngds-hwcard[data-node="90723C"] .ngds-hwanchor').evaluate((e) => { e.scrollIntoView({ block: "center" }); const r = e.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; });
    await page.touchscreen.tap(art.x, art.y);
    await settle(page, 500);
    check(page.url().includes("#/nodes/90723c"), `${layout}: a tap anywhere on the card (here the board) opens the node`);
    await page.context().close();
  }
});

await guarded("reduced-motion", async () => {
  const page = await open({ size: 390, reduced: true, theme: "dark", pace: "step" });
  await scenario(page, "setup_running");
  const motion = await page.evaluate(() => [...document.querySelectorAll(".ref-workshop *")].filter((e) => {
    const s = getComputedStyle(e);
    return (s.animationName !== "none" && parseFloat(s.animationDuration) > 0.01) || parseFloat(s.transitionDuration) > 0.01;
  }).map((e) => String(e.className?.baseVal ?? e.className)).slice(0, 5));
  check(motion.length === 0, "reduced motion: nothing animates, not even the running operation's ring", motion);
  check(await page.locator(".ngds-hwstatus[data-symbol=working]").count() >= 1, "…which still shows its symbol and words");
  await shot(page, "w19-reduced-motion-390-dark", false);
  await page.context().close();
});

await guarded("runtime", async () => {
  check(errors.length === 0, "no page or console errors", errors.slice(0, 3));
  check(apiCalls.length === 0, "the reference makes no network data requests", apiCalls.slice(0, 3));
});

results.passed = results.checks.filter((c) => c.ok).length;
results.total = results.checks.length;
await writeFile(path.join(outDir, "p41-oe1-results.json"), JSON.stringify(results, null, 2));
console.log(`p41-oe1: ${results.passed}/${results.total}`);
for (const f of results.failures) console.log("FAIL", f);
await browser.close();
server.close();
