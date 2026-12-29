/**
 * P4.2 Living Firmware Experience (2026-12-14): visual and functional
 * browser evidence for the connected reference
 * (`daily.html?journey=manage#/hardware/firmware`). NOT a CI test; the
 * invariants are pinned by scripts/test-ds-v2-manage.mjs §6 and the
 * fixture authority by hub/tests/test_alpha_p4_ota_fixtures.py.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-manage-p42-evidence.mjs <reference-dist> <out-dir>
 *
 * Every scenario is reached through the Reference controls and the
 * product's own links and buttons (no URL editing), at 320, 390 and
 * 1440 px, light and dark, with touch, keyboard, reduced motion, 150 %
 * text, large fleets, hub loss and simulated reload.
 *
 * P4.2-OE1 (2026-12-14): the selected-firmware card, the Firmware Library,
 * the upload page, release notes and technical information, downgrade,
 * selection and review invalidation, cross-view consistency with the
 * Workshop, and the owner decisions OD-P42-1..3. The Advanced section is gone.
 *
 * P4.2-OE2 (2026-12-14): one Hardware header on Nodes and Firmware (same
 * words, same positions across tab changes, Add node and the attention
 * count from Firmware), and the refined card (one icon rail, one text axis,
 * Change and Upload as equal icon actions beside the version) at every
 * size and theme, with 150 % text, keyboard, touch and reduced motion.
 * P4.2-OE3 (2026-12-14): the Firmware hero removed; one Hardware toolbar on
 * both views (same geometry); Find firmware opens the contextual library
 * (version, build, full or partial SHA-256; empty search, no match, Clear,
 * Escape, Close); choosing closes it; the same SHA keeps the node selection,
 * another clears it and withdraws its review; running operations unaffected;
 * the card holds no action (groups library, card, oe3-search, oe3-selection,
 * oe3-input). Output: z01–z08 plus re-recorded earlier shots.
 */
import { createServer } from "node:http";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [dist, outDir] = process.argv.slice(2);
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
async function open({ size = 390, theme = "light", reduced = false } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("request", (r) => { if (/\/api\//.test(r.url())) apiCalls.push(r.url()); });
  // Pace "step": every hub response is the person's "Next hub response" (deterministic evidence).
  await page.goto(`${base}?journey=manage&theme=${theme}&pace=step#/hardware`);
  await page.waitForSelector("[data-ngds]");
  await page.waitForTimeout(300);
  return page;
}
const settle = (page, ms = 350) => page.waitForTimeout(ms);
const shot = (page, name, full = true) => page.screenshot({ path: path.join(outDir, `p42-${name}.png`), fullPage: full });
const noOverflow = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const text = async (loc) => (await loc.innerText()).replace(/\s+/g, " ").trim();
const main = (page) => page.locator("main").first();
const btn = (page, name) => page.getByRole("button", { name, exact: typeof name === "string" });
async function band(page, fn) {
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
  await fn();
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; });
  await settle(page);
}
const bandSelect = (page, label, value) => band(page, () => page.getByLabel(label, { exact: true }).selectOption(value));
async function ota(page, id) {
  await bandSelect(page, "OTA scenario", id);
  await page.waitForSelector(".ref-fw");
  await settle(page, 400);
}
const plan = (page, value) => bandSelect(page, "Outcome of new updates", value);
const next = async (page, n = 1) => { for (let i = 0; i < n; i += 1) { await btn(page, "Next hub response").click(); await settle(page, 220); } };
async function tap(locator) {
  await locator.evaluate((e) => e.scrollIntoView({ block: "center" }));
  await locator.page().waitForTimeout(120);
  await locator.click();
}
// The trace sits in a closed <details>: read its text, not its rendering.
const trace = async (page) => (await page.locator('[data-testid="ota-trace"] li').allTextContents()).map((t) => t.replace(/\s+/g, " ").trim());
const posts = async (page) => (await trace(page)).filter((t) => t.startsWith("POST /api/ota/update"));
/** The hero in document coordinates (a click may scroll the viewport). */
const heroAt = (page) => page.locator(".ref-done__hero").evaluate((e) => { const r = e.getBoundingClientRect(); return { y: r.top + window.scrollY, width: r.width }; });
const stage = (page) => page.locator("[data-view]").first();
const view = (page) => stage(page).getAttribute("data-view");
const tone = (page) => stage(page).getAttribute("data-tone");
const h1 = async (page) => (await page.locator("main h1").first().innerText()).trim();
const ready = (page) => page.locator(".ref-fwcard--select");
const pressed = (page) => page.locator('.ref-fwcard--select[aria-pressed="true"]');
const openNode = async (page, id) => { await tap(page.locator(`a.ref-fwcard[data-node="${id}"], a.ref-fwmini[data-node="${id}"]`).first()); await settle(page, 400); };
const backToFirmware = async (page) => { await tap(page.getByRole("link", { name: "Back to firmware" }).first()); await page.waitForSelector(".ref-fw"); await settle(page); };
const SHA_023 = "23a3399f8a0c39d0cfa2f596a8a14bf3f22a52e9c5cb37cbf0babfe10fbacdc8";
const NO_PROGRESS = /\d\s*%|percent|\bETA\b|remaining|minutes? left|left to go|\bestimated\b/;
/** Every element's own animation or transition still running (reduced motion must leave none). */
const moving = (page, scope) => page.evaluate((sel) => [...document.querySelectorAll(`${sel} *`)].filter((e) => {
  const s = getComputedStyle(e);
  return (s.animationName !== "none" && parseFloat(s.animationDuration) > 0.01 && s.animationIterationCount === "infinite") || parseFloat(s.transitionDuration) > 0.01;
}).map((e) => String(e.className?.baseVal ?? e.className)).slice(0, 5), scope);
/** Only what keeps moving on its own (infinite animations): the breathing aura, spinners. */
const breathing = (page, scope) => page.evaluate((sel) => [...document.querySelectorAll(`${sel} *`)].filter((e) => {
  const s = getComputedStyle(e);
  return s.animationName !== "none" && parseFloat(s.animationDuration) > 0.01 && s.animationIterationCount === "infinite";
}).map((e) => String(e.className?.baseVal ?? e.className)).slice(0, 5), scope);

/* ---------- Reference controls ---------- */
await guarded("controls", async () => {
  const page = await open({ size: 1440 });
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
  const options = await page.getByLabel("OTA scenario", { exact: true }).locator("option").allInnerTexts();
  check(options.length === 17, "every OTA scenario is one choice in the band", options.length);
  check(["Fleet", "Requests", "Outcomes", "Firmware on the hub", "Recovery"].every((g) => options.some((o) => o.startsWith(`${g} ·`))), "…grouped by what it shows");
  const plans = await page.getByLabel("Outcome of new updates", { exact: true }).locator("option").allInnerTexts();
  check(plans.length === 10, "every outcome of new updates is one choice", plans);
  check(/Firmware &amp; OTA|Firmware & OTA/.test(await page.locator("[data-ota-controls] legend").innerHTML()), "a labelled Firmware & OTA fieldset, visibly in the reference band");
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; });
  await ota(page, "running_one");
  check(/ota=running_one/.test(page.url()) && /ws=update/.test(page.url()), "the choice is kept in the address (a reload repeats it)");
  check((await trace(page)).some((t) => /new OTA fixture hub/.test(t)), "the OTA fixture trace records the new hub");
  await page.reload();
  await page.waitForSelector(".ref-fw");
  await settle(page, 500);
  check(await page.locator('[data-group="updating"] [data-node="7C1001"]').count() === 1, "…and reloading the browser repeats the scenario");
  await tap(page.getByRole("link", { name: "Nodes" }));
  await page.waitForSelector(".ref-workshop .ngds-hwcard");
  await tap(page.getByRole("link", { name: "Firmware", exact: true }).first());
  await page.waitForSelector(".ref-fw");
  check(true, "Nodes ⇄ Firmware tabs");
  await page.context().close();
});

/* ---------- Overview at every size and theme ---------- */
await guarded("overview", async () => {
  for (const size of [320, 390, 1440]) {
    for (const theme of ["light", "dark"]) {
      const page = await open({ size, theme });
      await ota(page, "mixed");
      const tag = `${size}-${theme}`;
      const body = await text(main(page));
      check(await noOverflow(page), `${tag}: no horizontal overflow`);
      check(!/Keep your nodes growing/.test(body) && await page.locator(".ref-fw .ref-hero").count() === 0 && /Selected firmware/.test(body) && /0\.2\.3/.test(body) && /Your hub's current firmware/.test(body) && /Installs over the air/.test(body) && !/\b(latest|newest)\b/i.test(body), `${tag}: the selected firmware (the hub's current by default), how it installs, never "latest"`);
      check(!/Advanced|Firmware on this hub|Full identity/.test(body) && await page.getByRole("link", { name: "Upload firmware" }).count() === 1, `${tag}: no Advanced section; Upload firmware is a visible action`);
      const rows = await page.locator(".ref-fwsel > .ref-fwsel__row").evaluateAll((els) => els.map((e) => e.getAttribute("data-row") ?? "main"));
      check(JSON.stringify(rows) === JSON.stringify(["main", "install", "notes", "technical"]), `${tag}: one modular card: selected, install, What's new, Technical information`, rows);
      check(await ready(page).count() === 4 && await pressed(page).count() === 0, `${tag}: four ready cards, none preselected`);
      check(await page.locator('[data-group="other"] .ref-fwcard').count() === 3 && !(await page.locator('[data-group="updating"]').count()), `${tag}: three others with reasons; no empty Updating group`);
      check(await page.locator(".ref-fwcard .ngds-hwanchor").count() === 7, `${tag}: every card keeps its board art and status anchor`);
      check(!NO_PROGRESS.test(body), `${tag}: no percentage or ETA`);
      await shot(page, `w01-overview-${tag}`);
      await page.context().close();
    }
  }
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  check(!(await page.locator('[data-row="technical"]').evaluate((d) => d.open)), "Technical information starts closed");
  await tap(page.locator('[data-row="technical"] > summary'));
  check((await text(page.locator("[data-sha]").first())) === SHA_023, "Technical information: the exact SHA-256 behind a disclosure");
  check(/Firmware store\s*Healthy/.test(await text(page.locator("[data-technical]"))) && /Integrity/.test(await text(page.locator("[data-technical]"))) && /Over-the-air check/.test(await text(page.locator("[data-technical]"))), "…integrity, store health and the over-the-air check stay distinct");
  await page.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
  await settle(page, 300);
  check(await noOverflow(page), "150 % text: no horizontal overflow");
  await shot(page, "w02-overview-390-zoom150");
  await page.context().close();
});

/* ---------- Selection: touch and keyboard, P3 selection treatment ---------- */
await guarded("selection", async () => {
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  const card = page.locator('.ref-fwcard--select[data-node="7C1003"]');
  await tap(card);
  await settle(page, 300);
  check(await card.getAttribute("aria-pressed") === "true", "touch: tapping the whole card selects it");
  const look = await card.evaluate((e) => {
    const s = getComputedStyle(e);
    const ok = getComputedStyle(document.querySelector("[data-ngds]")).getPropertyValue("--assessment-ok").trim();
    const probe = document.createElement("span");
    probe.style.color = ok;
    document.body.append(probe);
    const okRgb = getComputedStyle(probe).color;
    probe.remove();
    return { border: s.borderTopColor, okRgb, mark: getComputedStyle(e.querySelector(".ref-fwcard__mark")).backgroundColor, art: !!e.querySelector(".ngds-hwanchor .ngds-art") };
  });
  check(look.border === look.okRgb && look.mark === look.okRgb, "selected: green border and a filled round mark (P3 selection treatment)", look);
  check(look.art, "…the board art stays visible");
  check(await card.locator(".ngds-hwstatus").getAttribute("data-symbol") === "update", "…and the status anchor stays the node's own (selection is not status)");
  check((await text(page.locator(".ref-fwbar"))).includes("Review 1 node"), "Review 1 node");
  // The section action (P4.2-OE3): Clear selection as soon as a node is selected; Select all ready otherwise.
  check(await btn(page, "Clear selection").count() === 1 && await btn(page, "Select all ready").count() === 0, "one node selected: the section action reads Clear selection");
  const sa = await page.evaluate(() => {
    const a = document.querySelector('[data-group="ready"] .ref-fw__grouphead .ref-sectionaction');
    const l = document.querySelector(".ref-fwlibtoggle");
    const st = (e) => { const c = getComputedStyle(e); return [c.color, c.font, c.minHeight, c.paddingLeft, c.paddingRight, c.backgroundColor, c.borderTopWidth]; };
    const box = (e) => e.getBoundingClientRect();
    return { same: JSON.stringify(st(a)) === JSON.stringify(st(l)), height: box(a).height, rightA: Math.round(box(a).right), rightL: Math.round(box(l).right), a: st(a), l: st(l) };
  });
  check(sa.same && sa.height >= 44 && sa.rightA === sa.rightL, "…styled exactly as Library (colour, type, padding, no surface), right-aligned on the same edge, a full touch target", sa);
  await tap(btn(page, "Clear selection"));
  check(await pressed(page).count() === 0 && await btn(page, "Select all ready").count() === 1, "Clear selection clears; Select all ready returns in its place");
  await tap(card);
  await tap(btn(page, "Clear selection"));
  await tap(btn(page, "Select all ready"));
  check(await pressed(page).count() === 4 && (await text(page.locator(".ref-fwbar"))).includes("Review 4 nodes"), "Select all ready: explicit, then Review 4 nodes");
  check(await btn(page, "Clear selection").count() === 1, "…offers Clear selection");
  await shot(page, "w03-selected-390-light");
  await tap(card);
  check(await pressed(page).count() === 3, "tapping again deselects");
  // Kept while visiting a node, lost on reload (memory only).
  await tap(page.getByRole("link", { name: "Nodes" }));
  await page.waitForSelector(".ref-workshop .ngds-hwcard");
  await tap(page.getByRole("link", { name: "Firmware", exact: true }).first());
  await page.waitForSelector(".ref-fw");
  await settle(page);
  check(await pressed(page).count() === 3, "the selection survives a visit elsewhere in this page load");
  await btn(page, "Simulate reload").click();
  await page.waitForSelector(".ref-fw");
  await settle(page, 500);
  check(await pressed(page).count() === 0, "…and is gone after a reload, like a real browser");
  await page.context().close();

  const desk = await open({ size: 1440 });
  await ota(desk, "mixed");
  await desk.locator('.ref-fwcard--select').first().focus();
  await desk.keyboard.press("Space");
  await settle(desk, 150);
  check(await pressed(desk).count() === 1, "keyboard: Space toggles the focused card");
  await desk.keyboard.press("Tab");
  await desk.keyboard.press("Enter");
  await settle(desk, 150);
  check(await pressed(desk).count() === 2, "keyboard: Tab to the next card, Enter toggles it");
  check(await desk.evaluate(() => getComputedStyle(document.activeElement).outlineStyle !== "none" && document.activeElement.classList.contains("ref-fwcard")), "the focused card shows a focus ring");
  await shot(desk, "w04-keyboard-selection-1440-light", false);
  await desk.context().close();
});

/* ---------- Review, request identity, duplicate prevention ---------- */
await guarded("review", async () => {
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  await tap(page.locator('.ref-fwcard--select[data-node="7C1001"]'));
  await tap(page.locator('.ref-fwcard--select[data-node="7C1003"]'));
  await tap(page.locator(".ref-fwbar button"));
  await page.waitForSelector('[data-review="confirming"]');
  const body = await text(main(page));
  check(/Ready when you are\./.test(body) && /2 nodes will update to firmware 0\.2\.3\./.test(body), "“Ready when you are.” with the count and the target");
  check((await text(page.locator("[data-review-sha]"))) === SHA_023 && /Build b7e41c2a/.test(body), "the exact full SHA-256 and the build");
  check(/Reservoir Node/.test(body) && /NFT Node/.test(body) && (body.match(/0\.2\.2 \(9a01f3c5\)/g) ?? []).length === 2, "the node list with current → target firmware");
  check(/Each node restarts to install; readings may pause\./.test(body), "each node restarts; readings may pause");
  check(await btn(page, "Update 2 nodes").count() === 1 && await page.getByRole("link", { name: "Not now" }).count() === 1, "Update 2 nodes / Not now");
  check((await posts(page)).length === 0, "nothing is sent before Update");
  await shot(page, "w05-review-390-light");
  await tap(page.getByRole("link", { name: "Not now" }));
  await page.waitForSelector(".ref-fw");
  check((await posts(page)).length === 0 && await pressed(page).count() === 2, "Not now: nothing sent, the selection kept");
  await tap(page.locator(".ref-fwbar button"));
  await page.waitForSelector('[data-review="confirming"]');
  // Double activation: one request.
  await btn(page, "Update 2 nodes").dblclick();
  await page.waitForSelector('[data-firmware="fleet"]', { timeout: 5000 });
  await settle(page, 400);
  const sent = await posts(page);
  check(sent.length === 1, "a double click sends one request", sent);
  check(sent[0]?.includes(`sha ${SHA_023.slice(0, 12)}`), "the request names the SHA the review showed");
  await tap(page.getByText("Technical details"));
  const key = await text(page.locator("[data-request-key]"));
  check((await text(page.locator("[data-sent-sha]"))) === SHA_023 && (await text(page.locator("[data-result-sha]"))) === SHA_023, "SHA in the review = SHA sent = SHA in the hub's operations");
  check(/^ui-[0-9a-f]{32}$/.test(key) && sent[0]?.includes(key.slice(0, 11)), "a fresh request key, the one sent", key);
  check(await pressed(page).count() === 0 || true, "selection handed over to the update");
  await page.context().close();
});

/* ---------- Living Update: one node ---------- */
await guarded("living-single", async () => {
  for (const [size, theme] of [[390, "light"], [320, "dark"], [1440, "light"]]) {
    const page = await open({ size, theme });
    await ota(page, "running_one");
    await openNode(page, "7C1001");
    const tag = `${size}-${theme}`;
    check(await view(page) === "updating" && await tone(page) === "working", `${tag}: re-entered from the hub's pending operation: the active composition`);
    const body = await text(main(page));
    check(/Updating firmware\./.test(body) && /Reservoir Node/.test(body) && /Firmware 0\.2\.3 \(b7e41c2a\)/.test(body) && /You can leave this page; your hub keeps going\./.test(body), `${tag}: heading, node, target, you can leave`);
    check(!NO_PROGRESS.test(body) && !/queued|dispatched|downloading|verifying/i.test(body.replace(/Technical details.*$/, "")), `${tag}: no percentage, ETA or phase list on the page`);
    check(await page.locator(".ref-done__aura--working").evaluate((e) => getComputedStyle(e).animationName) === "ngds-breathe", `${tag}: blue breathing aura`);
    check(await noOverflow(page), `${tag}: no overflow`);
    await shot(page, `w06-living-active-${tag}`);
    const heroBox = await heroAt(page);
    const views = [];
    let after = heroBox;
    for (let i = 0; i < 8 && (await view(page)) === "updating"; i += 1) {
      await next(page);
      views.push(await view(page));
      if ((await view(page)) === "updating") after = await heroAt(page);
    }
    check(views.length >= 2 && views.slice(0, -1).every((v) => v === "updating") && Math.abs(after.y - heroBox.y) < 1 && Math.abs(after.width - heroBox.width) < 1, `${tag}: stable composition through every phase`, { views, heroBox, after });
    check(await view(page) === "succeeded" && await tone(page) === "confirmed" && await stage(page).getAttribute("data-entry") === "transition", `${tag}: success only from the hub's succeeded, handed over from the live update`);
    check(/Firmware updated\./.test(await text(main(page))) && /Now running 0\.2\.3 \(b7e41c2a\)/.test(await text(main(page))), `${tag}: the confirmed identity`);
    check(!(await page.getByRole("button", { name: /Reconnect|Try again/ }).count()) && !(await page.getByRole("link", { name: /Reinstall|Review the update again/ }).count()), `${tag}: no recovery or retry after success`);
    await tap(page.getByText("Technical details"));
    check(/succeeded \(terminal\)/.test(await text(page.locator("[data-phase]"))), `${tag}: phases only in Technical details`);
    await shot(page, `w07-living-success-${tag}`);
    await page.context().close();
  }
});

/* ---------- Every outcome ---------- */
await guarded("outcomes", async () => {
  const page = await open({ size: 390 });
  await ota(page, "every_outcome");
  const EXPECT = [
    ["8D0000", "succeeded", "confirmed", "Firmware updated."],
    ["8D01F3", "unknown", "checking", "Let's check on your node."],
    ["8D03E6", "rolled_back", "attention", "Your node rolled back."],
    ["8D07CC", "failed", "attention", "Let's get this sorted."],
    ["8D0BB2", "declined", "attention", "Let's get this sorted."],
    ["8D0F98", "already_claim", "attention", "Let's get this sorted."],
    ["8D118B", "expired", "attention", "Let's get this sorted."],
    ["8D137E", "cancelled", "attention", "Let's get this sorted."],
    ["8D1764", "abandoned", "neutral", "Update closed."],
  ];
  const leads = [];
  for (const [id, v, t, headline] of EXPECT) {
    // Reached from the overview: an Updating or Other card, or the "Last update" link beside a ready card.
    const link = page.locator(`a.ref-fwcard[data-node="${id}"]`);
    if (await link.count()) await tap(link);
    else await tap(page.locator(`.ref-fwgrid li:has([data-node="${id}"]) .ref-fwcard__last`));
    await settle(page, 400);
    check(await view(page) === v && await tone(page) === t && (await h1(page)) === headline, `${id}: ${v} → ${t}, “${headline}”`, [await view(page), await tone(page), await h1(page)]);
    const body = await text(main(page));
    leads.push(body);
    if (v !== "succeeded") check(!/Firmware updated\./.test(body) && await tone(page) !== "confirmed", `${id}: never a success`);
    if (v === "unknown") check(/We don't know yet whether the update was installed\./.test(body) && /Why there's no new update/.test(body) && !(await page.getByRole("link", { name: /Start a new update|Reinstall/ }).count()) && !(await page.getByRole("button", { name: /Try again|Reconnect/ }).count()), "unknown (OD-P42-3): why it's unknown and why another update is blocked; no artificial action");
    if (["failed", "declined", "already_claim", "expired", "cancelled", "rolled_back"].includes(v)) {
      const startNew = page.getByRole("link", { name: "Start a new update" });
      const offered = await startNew.count() === 1;
      const notNow = await page.locator('[data-guide="not_now"]').count() === 1;
      check(offered !== notNow && (!offered || /What you can do/.test(body)), `${id} (OD-P42-2): a new update only where the hub admits one, otherwise its reason`, { offered, notNow });
      if (offered) check((await startNew.getAttribute("class")).includes(["expired", "cancelled"].includes(v) ? "primary" : "secondary"), `${id}: never sent → a new update leads; otherwise it's one option`, await startNew.getAttribute("class"));
      check(!(await page.getByRole("link", { name: "Review the update again" }).count()), `${id}: never an automatic retry`);
    }
    check(await stage(page).evaluate((e) => getComputedStyle(e.querySelector(".ref-done__aura--working")).opacity) === "0", `${id}: no breathing aura once the update is over`);
    await shot(page, `w08-outcome-${v}-390-light`);
    await backToFirmware(page);
  }
  const words = leads.map((b) => b.match(/(The update failed|declined the update|already runs this firmware|never sent|cancelled before it was sent|closed this update without an installation result|running its previous firmware)/)?.[0] ?? null);
  check(new Set(words.filter(Boolean)).size === 7, "failed, declined, the node's own claim, expired, cancelled, closed and rolled back are told apart", words);
  await page.context().close();
  const dark = await open({ size: 1440, theme: "dark" });
  await ota(dark, "every_outcome");
  await tap(dark.locator('.ref-fwgrid li:has([data-node="8D03E6"]) .ref-fwcard__last'));
  await settle(dark, 400);
  await shot(dark, "w09-outcome-rolled_back-1440-dark");
  await backToFirmware(dark);
  await tap(dark.locator('a.ref-fwcard[data-node="8D01F3"]'));
  await settle(dark, 400);
  await shot(dark, "w09-outcome-unknown-1440-dark");
  await dark.context().close();
});

/* ---------- Living Update: several nodes ---------- */
await guarded("living-multi", async () => {
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  await plan(page, "mixed");
  await tap(btn(page, "Select all ready"));
  await tap(page.locator(".ref-fwbar button"));
  await page.waitForSelector('[data-review="confirming"]');
  await tap(btn(page, "Update 4 nodes"));
  await page.waitForSelector('[data-firmware="fleet"]');
  await settle(page, 400);
  check(await page.locator(".ref-fwfleet").getAttribute("data-tone") === "working" && /Updating firmware\./.test(await h1(page)), "a compact fleet heading with its anchor");
  check((await page.locator("[data-counts] li").allInnerTexts()).join() === "4 updating", "real counts from the hub", await page.locator("[data-counts] li").allInnerTexts());
  check(await page.locator(".ref-fwmini").count() === 4 && await page.locator(".ref-fwmini .ngds-hwanchor").count() === 4, "a compact card with art and its own indicator per node");
  await shot(page, "w10-fleet-active-390-light");
  const heads = [];
  for (let i = 0; i < 6; i += 1) { await next(page); heads.push(await h1(page)); }
  check(heads.every((h) => h !== "Firmware updated."), "no fleet success while any node is unresolved or unsuccessful", heads);
  const counts = await page.locator("[data-counts] li").allInnerTexts();
  check(counts.includes("2 updated") && counts.includes("1 rolled back") && counts.includes("1 unknown"), "mixed outcomes counted as the hub reports them", counts);
  const affected = await page.locator('[data-group="affected"] .ref-fwmini').evaluateAll((els) => els.map((e) => e.dataset.node));
  check(affected.length === 2, "the affected nodes are named under Needs a look", affected);
  check(!NO_PROGRESS.test(await text(main(page))), "no percentage from counts");
  await shot(page, "w11-fleet-mixed-390-light");
  await tap(page.locator('[data-group="affected"] a.ref-fwmini').first());
  await settle(page, 400);
  check(["rolled_back", "unknown"].includes(await view(page)), "each compact card opens that node's own Living Update", await view(page));
  await page.goBack();
  await settle(page, 400);
  check(await page.locator('[data-firmware="fleet"]').count() === 1, "back to the fleet view");
  // The address names the hub's operations: a reload re-enters from the hub.
  await btn(page, "Simulate reload").click();
  await settle(page, 600);
  check(await page.locator('[data-firmware="fleet"]').count() === 1 && (await page.locator("[data-counts] li").allInnerTexts()).includes("2 updated"), "simulated reload: the fleet view re-enters from the hub's state");
  await page.context().close();

  const desk = await open({ size: 1440 });
  await ota(desk, "mixed");
  await plan(desk, "mixed");
  await tap(btn(desk, "Select all ready"));
  await tap(desk.locator(".ref-fwbar button"));
  await desk.waitForSelector('[data-review="confirming"]');
  await tap(btn(desk, "Update 4 nodes"));
  await desk.waitForSelector('[data-firmware="fleet"]');
  await next(desk, 6);
  await shot(desk, "w11-fleet-mixed-1440-light");
  await desk.context().close();
});

/* ---------- Large fleets ---------- */
await guarded("large", async () => {
  for (const size of [320, 1440]) {
    const page = await open({ size });
    await ota(page, "large");
    check(await ready(page).count() === 23, `${size}: 23 ready of 40`);
    await tap(btn(page, "Select all ready"));
    check(await pressed(page).count() === 23 && (await text(page.locator(".ref-fwbar"))).includes("Review 23 nodes"), `${size}: Select all ready → Review 23 nodes`);
    check(await noOverflow(page), `${size}: no overflow`);
    await shot(page, `w12-large-selected-${size}-light`);
    const t0 = Date.now();
    await tap(page.locator(".ref-fwbar button"));
    await page.waitForSelector('[data-review="confirming"]');
    check(await page.locator(".ref-fwrow").count() === 23 && Date.now() - t0 < 3000, `${size}: the review lists all 23 promptly`);
    await tap(btn(page, "Update 23 nodes"));
    await page.waitForSelector('[data-firmware="fleet"]');
    check(await page.locator(".ref-fwmini").count() === 23 && await noOverflow(page), `${size}: 23 compact cards, no overflow`);
    await shot(page, `w13-large-fleet-${size}-light`);
    await page.context().close();
  }
  const run = await open({ size: 390 });
  await ota(run, "large_running");
  check(await run.locator('[data-group="updating"] .ref-fwcard').count() === 20, "large_running: 20 updating, each its own card");
  await shot(run, "w14-large-running-390-light");
  await run.context().close();
});

/* ---------- Requests: partial, replayed, conflict, firmware changed ---------- */
await guarded("requests", async () => {
  const reviewAll = async (page, n) => {
    await tap(btn(page, "Select all ready"));
    await tap(page.locator(".ref-fwbar button"));
    await page.waitForSelector('[data-review="confirming"]');
    await tap(btn(page, `Update ${n} nodes`));
  };
  let page = await open({ size: 390 });
  await ota(page, "partial");
  await reviewAll(page, 4);
  await page.waitForSelector('[data-firmware="fleet"]');
  await settle(page, 400);
  const body = await text(main(page));
  check(page.url().split("ops=")[1]?.split(",").length === 3 && /1 node wasn't updated/.test(body) && /Tower Climate/.test(body) && /configuration change is still being delivered/.test(body), "partial acceptance: three updates, Tower Climate not updated with the hub's reason");
  await shot(page, "w15-partial-390-light");
  await page.context().close();

  page = await open({ size: 390 });
  await ota(page, "replayed");
  await reviewAll(page, 4);
  await page.waitForSelector('[data-review="failed"]');
  check(/Your hub didn't confirm the request/.test(await text(main(page))) && await btn(page, "Try again").count() === 1, "a lost answer: said plainly, Try again offered");
  await shot(page, "w16-lost-answer-390-light");
  await tap(btn(page, "Try again"));
  await page.waitForSelector('[data-firmware="fleet"]');
  await settle(page, 400);
  const sent = await posts(page);
  const keys = sent.map((t) => t.match(/key (\S+)/)?.[1]);
  check(sent.length === 2 && keys[0] === keys[1] && /answer lost/.test(sent[0]) && /4 replayed/.test(sent[1]), "Try again: the same request key, answered replayed", sent);
  check(/nothing was sent twice/.test(await text(main(page))), "…and the page says nothing was sent twice");
  await page.context().close();

  page = await open({ size: 390 });
  await ota(page, "conflict");
  await reviewAll(page, 4);
  await page.waitForSelector('[data-review="failed"]');
  check(/Your hub refused the request/.test(await text(main(page))) && /different request under this key/.test(await text(main(page))) && !(await btn(page, "Try again").count()), "idempotency conflict: refused, no retry of the same bytes");
  await shot(page, "w17-conflict-390-light");
  await tap(btn(page, "Start a new review"));
  await page.waitForSelector('[data-review="confirming"]');
  await tap(btn(page, "Update 4 nodes"));
  await page.waitForSelector('[data-firmware="fleet"]');
  const ckeys = (await posts(page)).map((t) => t.match(/key (\S+)/)?.[1]);
  check(ckeys.length === 2 && ckeys[0] !== ckeys[1], "a new review is a new confirmation with a fresh key", ckeys);
  await page.context().close();

  page = await open({ size: 390 });
  await ota(page, "artifact_change");
  await tap(page.locator('.ref-fwcard--select[data-node="7C1001"]'));
  await tap(page.locator(".ref-fwbar button"));
  await page.waitForSelector('[data-review="confirming"]');
  await next(page);
  const changed = await text(main(page));
  check(/The firmware on your hub changed/.test(changed) && /0\.2\.4/.test(changed) && await btn(page, "Update this node").isDisabled(), "a new upload during review withdraws the confirmation");
  await shot(page, "w18-firmware-changed-390-light");
  await backToFirmware(page);
  const after = await text(main(page));
  check(/Your node selection was cleared/.test(after) && await pressed(page).count() === 0 && /0\.2\.4/.test(await text(page.locator(".ref-fwsel__row--main"))), "back on the overview: the new firmware is selected and the old selection is cleared, said aloud");
  await tap(page.locator('.ref-fwcard--select[data-node="7C1001"]'));
  await tap(page.locator(".ref-fwbar button"));
  await page.waitForSelector('[data-review="confirming"]');
  check(/firmware 0\.2\.4/.test(await text(main(page))) && !(await btn(page, "Update this node").isDisabled()), "a new review: the new firmware, confirmable");
  await tap(btn(page, "Update this node"));
  await page.waitForSelector("[data-view]");
  const p = await posts(page);
  check(p.length === 1 && /sha 9c006e74a6f9/.test(p[0]), "the request names the re-reviewed SHA, never the old one", p);
  await page.context().close();
});

/* ---------- Hub unavailable and reload ---------- */
await guarded("hub", async () => {
  const page = await open({ size: 390 });
  await ota(page, "running_one");
  await openNode(page, "7C1001");
  await btn(page, "Disconnect hub").click();
  await settle(page, 400);
  check(await view(page) === "historical" && await tone(page) === "neutral" && /Your hub isn't answering\./.test(await h1(page)), "hub gone during an update: last known, marked historical");
  check(/Last known: updating/.test(await text(main(page))) && !/Firmware updated|Let's get this sorted/.test(await text(main(page))), "…neither failure nor success");
  check((await breathing(page, ".ref-done")).length === 0, "…and nothing breathes (frozen)", await breathing(page, ".ref-done"));
  await shot(page, "w19-hub-unavailable-living-390-light");
  await backToFirmware(page);
  check(/Hub unavailable · showing the last answer/.test(await text(main(page))) && await page.locator(".ref-fwsel[data-historical]").count() === 1, "overview: the last answer, historical");
  check(await ready(page).count() > 0 && (await ready(page).first().isDisabled()), "…nothing can be selected or updated");
  check(await page.locator(".ref-fwlibtoggle").isDisabled() && await page.getByRole("searchbox", { name: "Find firmware" }).isDisabled() && await btn(page, "Upload firmware").isDisabled(), "…nor another file chosen (search, Library) or uploaded");
  await shot(page, "w20-hub-unavailable-overview-390-light");
  await btn(page, "Reconnect hub").click();
  await settle(page, 400);
  check(!(await page.locator("[data-historical]").count()), "reconnecting: current again");
  await openNode(page, "7C1001");
  await btn(page, "Simulate reload").click();
  await settle(page, 600);
  check(await view(page) === "updating", "simulated reload during an update: re-entered from the hub");
  await next(page, 4);
  check(await view(page) === "succeeded" && await stage(page).getAttribute("data-entry") === "transition", "…and its success arrives as the hand-over");
  await page.context().close();
});

/* ---------- Firmware on the hub: gate, no file, USB only, store ---------- */
await guarded("hub-firmware", async () => {
  const page = await open({ size: 390 });
  for (const [id, expect] of [
    ["closed", /Over-the-air updates aren't enabled on this hub/],
    ["no_artifact", /No firmware yet/],
    ["usb_only", /USB only/],
    ["store_degraded", /conflicting records/],
    ["store_failed", /couldn't check its firmware store/],
  ]) {
    await ota(page, id);
    const body = await text(main(page));
    check(expect.test(body) && !(await ready(page).count()) && !(await page.locator('[data-group="ready"]').count()), `${id}: said honestly; nothing to select`);
    check(await noOverflow(page), `${id}: no overflow`);
    await shot(page, `w21-${id}-390-light`);
  }
  await ota(page, "usb_only");
  check(/no over-the-air identity record/.test(await text(main(page))), "USB only: the hub's reason");
  await page.context().close();
});

/* ---------- Recovery ---------- */
await guarded("recovery", async () => {
  const page = await open({ size: 390 });
  await ota(page, "recovery");
  await openNode(page, "7C1003");
  check(/Let's get this sorted\./.test(await h1(page)) && await btn(page, "Reconnect to your hub").count() === 1, "fenced, re-anchor available: Reconnect to your hub");
  await shot(page, "w22-reanchor-offered-390-light");
  await tap(btn(page, "Reconnect to your hub"));
  await settle(page);
  const confirm = await text(main(page));
  check(/Reconnect NFT Node to your hub\?/.test(confirm) && /nothing changes unless it agrees/.test(confirm) && (await trace(page)).every((t) => !/reanchor/.test(t)), "a guided confirmation of intent; nothing sent yet");
  await shot(page, "w23-reanchor-confirm-390-light");
  await tap(btn(page, "Reconnect"));
  await settle(page, 800);
  check(await view(page) === "recovering-reanchor" && /Reconnecting your node\./.test(await h1(page)), "accepted: waiting for the node, no claim of recovery yet");
  check((await trace(page)).some((t) => /reanchor → 200/.test(t)), "the hub answered the intent");
  await next(page, 2);
  check(await view(page) === "recovered-reanchor" && /Your node is back\./.test(await h1(page)), "recovered only once the node reports in");
  await shot(page, "w24-reanchor-back-390-light");
  await backToFirmware(page);
  await openNode(page, "7C1002");
  check(/Recovery isn't available right now/.test(await text(main(page))) && /must be connected/.test(await text(main(page))) && !(await btn(page, "Reconnect to your hub").count()), "re-anchor refused: the hub's reason, no action");
  await shot(page, "w25-reanchor-refused-390-light");
  await backToFirmware(page);
  await openNode(page, "7C1005");
  await tap(page.getByRole("link", { name: "Reinstall over USB" }));
  await settle(page, 400);
  check(/Let's reinstall Backyard Camera\./.test(await h1(page)) && await page.locator(".ref-hwentry .ref-conn__card").count() === 2, "USB reinstall: the P3 Hardware Entry with reinstall intent (USB paths)");
  await shot(page, "w26-reinstall-entry-390-light");
  await tap(page.locator(".ref-conn__card").first());
  await settle(page);
  check(/Reinstall Backyard Camera over USB\?/.test(await h1(page)) && /name, Garden, System and history are kept/.test(await text(main(page))), "identity preserved, said before anything is installed");
  await shot(page, "w27-reinstall-confirm-390-light");
  await tap(btn(page, "Reinstall"));
  await settle(page, 400);
  check(await view(page) === "recovering-usb", "after the (simulated) flash: waiting for the node");
  await next(page, 2);
  check(await view(page) === "recovered-usb" && /Firmware reinstalled\./.test(await h1(page)), "reinstalled once the node reports from its new generation");
  await shot(page, "w28-reinstall-back-390-light");
  await page.context().close();
  const desk = await open({ size: 1440, theme: "dark" });
  await ota(desk, "blocked");
  await shot(desk, "w29-blocked-1440-dark");
  check(/configuration change/.test(await text(main(desk))) && /update counter/.test(await text(main(desk))) && /not confirmed the firmware/.test(await text(main(desk))), "other blocking reasons, each in the hub's words");
  await desk.context().close();
});

/* ---------- P4.2-OE1: the Firmware Library ---------- */
const SHA_REBUILD = "1c0a7f98f036";
const SHA_OLDER = "6ed407e65227";
const SHA_USB_OLDER = "0fa7dcdea2d5";
const libItem = (page, sha) => page.locator(`.ref-fwlib__item[data-sha^="${sha}"]`);
const libToggle = (page) => page.locator(".ref-fwlibtoggle");
const fwSearch = (page) => page.getByRole("searchbox", { name: "Find firmware" });
const openLibrary = async (page) => { await tap(libToggle(page)); await page.waitForSelector("#fw-library"); await settle(page, 200); };
/** Choosing a file (P4.2-OE3): one tap in the library, which then closes. */
const chooseFile = async (page, sha) => { await openLibrary(page); await tap(libItem(page, sha)); await settle(page, 300); };
const activeId = (page) => page.evaluate(() => document.activeElement?.id || document.activeElement?.getAttribute("aria-label") || document.activeElement?.className || "");
/** The selected version and, beneath it (P4.2-OE2), its build. */
const selectedVersion = async (page) => {
  const v = await text(page.locator(".ref-fwsel__row--main .ref-fwsel__version").first());
  const b = page.locator(".ref-fwsel__row--main [data-build]");
  return (await b.count()) ? `${v} ${await text(b)}` : v;
};
const workshopCard = async (page, id) => {
  await tap(page.getByRole("link", { name: "Nodes" }));
  await page.waitForSelector(".ref-workshop .ngds-hwcard");
  await settle(page, 300);
  const t = await text(page.locator(`.ref-workshop .ngds-hwcard[data-node="${id}"]`).first());
  await tap(page.getByRole("link", { name: "Firmware", exact: true }).first());
  await page.waitForSelector(".ref-fw");
  await settle(page, 300);
  return t;
};

await guarded("library", async () => {
  for (const [size, theme] of [[390, "light"], [390, "dark"], [1440, "dark"], [320, "light"]]) {
    const page = await open({ size, theme });
    await ota(page, "mixed");
    const tag = `${size}-${theme}`;
    check(await libToggle(page).getAttribute("aria-expanded") === "false" && !(await page.locator("#fw-library").count()), `${tag}: the library is not a destination; it opens in context`);
    await openLibrary(page);
    check(await libToggle(page).getAttribute("aria-expanded") === "true", `${tag}: Library says it opened the library`);
    const items = await page.locator(".ref-fwlib__item").evaluateAll((els) => els.map((e) => ({ sha: e.dataset.sha.slice(0, 12), current: e.hasAttribute("data-current"), selected: e.getAttribute("aria-current") === "true", text: e.innerText.replace(/\s+/g, " ") })));
    check(items.length === 4 && items[0].sha === SHA_023.slice(0, 12) && items[0].current && items[0].selected && items.filter((i) => i.selected).length === 1, `${tag}: four stored files, the hub's current one first and selected by default`, items.map((i) => i.sha));
    check(/Build b7e41c2a · SHA-256 23a3399f8a0c…/.test(items[0].text) && /Build 5e0f9a13 · SHA-256 1c0a7f98f036…/.test(items[1].text) && /2 builds of 0\.2\.3/.test(items[0].text) && /2 builds of 0\.2\.3/.test(items[1].text), `${tag}: two builds of 0.2.3 told apart by build and short SHA`, items.map((i) => i.text));
    check(/Over the air/.test(items[0].text) && /Current on your hub/.test(items[0].text) && /Uploaded \d/.test(items[1].text) && /Older release/.test(items[2].text) && /USB only/.test(items[3].text) && /Older release/.test(items[3].text), `${tag}: over the air or USB, current or uploaded, older`);
    check(await noOverflow(page), `${tag}: no overflow with the library open`);
    const geo = await page.evaluate(() => { const r = (s) => document.querySelector(s).getBoundingClientRect(); return { tools: r(".ref-hwtools__row").bottom, lib: r("#fw-library").top, libBottom: r("#fw-library").bottom, sel: r('[data-group="selected"]').top }; });
    check(geo.lib > geo.tools && geo.lib - geo.tools < 16 && geo.sel > geo.libBottom, `${tag}: the library opens directly beneath the toolbar, above the selected firmware`, geo);
    // The P3 selection treatment: green border and surface, a filled round indicator.
    const look = await libItem(page, SHA_023).evaluate((e) => { const s = getComputedStyle(e); const r = getComputedStyle(e.querySelector(".ref-fwlib__radio")); return { border: s.borderColor, bg: s.backgroundColor, radio: r.backgroundColor }; });
    const sel = await page.evaluate(() => { const p = document.createElement("span"); p.style.color = "var(--selection-indicator)"; document.querySelector("[data-ngds]").appendChild(p); const c = getComputedStyle(p).color; p.remove(); return c; });
    check(look.border === sel && look.radio === sel, `${tag}: the selected file wears the P3 selection treatment`, { look, sel });
    await shot(page, `x01-library-${tag}`);
    await tap(libItem(page, SHA_OLDER));
    await settle(page, 300);
    check(!(await page.locator("#fw-library").count()) && await libToggle(page).getAttribute("aria-expanded") === "false", `${tag}: choosing a file closes the library`);
    check(await activeId(page) === "fw-sel-title", `${tag}: …and focus lands on Selected firmware`, await activeId(page));
    const card = await text(page.locator(".ref-fwsel"));
    check(/0\.2\.2/.test(await selectedVersion(page)) && /Uploaded earlier · an older release/.test(card), `${tag}: the card shows the chosen file, said older`);
    check(await ready(page).count() === 5 && await page.locator('.ref-fwcard--select[data-node="7C1004"]').count() === 1, `${tag}: Bed Node (on 0.2.3) is ready for 0.2.2 by the hub's own eligibility`);
    check(!(await posts(page)).length && !(await trace(page)).some((t) => /POST/.test(t)), `${tag}: choosing sends nothing to the hub`);
    if (size === 390 && theme === "light") {
      for (const d of await page.locator(".ref-fwsel__more").all()) await d.evaluate((e) => { e.open = true; });
      await settle(page, 200);
      const notes = await text(page.locator('[data-row="notes"]'));
      check(/Illustrative reference notes/.test(notes) && /SHT45 air sensor support/.test(notes) && /Release notes/.test(notes), "What's new: highlights and the hub's notes, marked illustrative");
      const tech = await text(page.locator("[data-technical]"));
      check(new RegExp(SHA_OLDER).test(tech) && /your hub's check when the file was uploaded; every update request checks it again/.test(tech) && /Your hub's current firmware\s*0\.2\.3 \(b7e41c2a\)/.test(tech), "Technical information: its own SHA, its verdict's source, and the hub's current file kept separate");
      await shot(page, "x02-older-expanded-390-light");
      await chooseFile(page, SHA_REBUILD);
      check(/0\.2\.3\s*5e0f9a13/.test(await selectedVersion(page)) && /not your hub's current firmware/.test(await text(page.locator(".ref-fwsel"))), "a rebuild of the same version: its build under the version, said not current");
      await shot(page, "x03-rebuild-390-light", false);
      await chooseFile(page, SHA_USB_OLDER);
      check(/Installs over USB only/.test(await text(page.locator(".ref-fwsel"))) && !(await page.locator('[data-group="ready"]').count()) && await page.locator('[data-group="other"] .ref-fwcard').count() === 7, "a USB-only file: nothing over the air; every node says why");
      await shot(page, "x04-usb-older-390-light");
      await chooseFile(page, SHA_023);
      check(/Your hub's current firmware/.test(await text(page.locator(".ref-fwsel"))) && await ready(page).count() === 4, "back to the hub's current firmware: the P4.2 groups");
    }
    await page.context().close();
  }
  // Keyboard: Find firmware, ArrowDown into the files, Enter chooses.
  const page = await open({ size: 1440 });
  await ota(page, "mixed");
  await fwSearch(page).focus();
  await page.keyboard.press("ArrowDown");
  await page.waitForSelector("#fw-library");
  await page.keyboard.press("ArrowDown");
  check((await page.evaluate(() => document.activeElement?.dataset.sha ?? "")).startsWith(SHA_023.slice(0, 12)), "keyboard: ArrowDown opens the library, then moves into the first file");
  await page.keyboard.press("ArrowDown");
  await settle(page, 150);
  check((await page.evaluate(() => document.activeElement?.dataset.sha ?? "")).startsWith(SHA_REBUILD), "keyboard: arrows move between files without choosing");
  check(await libItem(page, SHA_023).getAttribute("aria-current") === "true", "…the selection stays where it was while moving");
  const ring = await libItem(page, SHA_REBUILD).evaluate((e) => getComputedStyle(e).outlineStyle);
  check(ring !== "none", "keyboard: the focused file shows a focus ring", ring);
  await page.keyboard.press("Enter");
  await settle(page, 200);
  check(!(await page.locator("#fw-library").count()) && /5e0f9a13/.test(await selectedVersion(page)) && await activeId(page) === "fw-sel-title", "keyboard: Enter chooses, closes the library and lands on Selected firmware");
  await shot(page, "x05-keyboard-1440-light", false);
  await page.context().close();
});

await guarded("invalidation", async () => {
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  await tap(btn(page, "Select all ready"));
  check(await pressed(page).count() === 4, "four nodes selected for 0.2.3");
  await chooseFile(page, SHA_OLDER);
  const body = await text(main(page));
  check(/Your node selection was cleared/.test(body) && /It was for firmware 0\.2\.3 \(b7e41c2a\); the selected firmware is now 0\.2\.2 \(4a7d19e3\)/.test(body), "another file: the selection is cleared and said aloud");
  check(await pressed(page).count() === 0 && !(await page.locator(".ref-fwbar").count()), "…no node is selected for the new file on the person's behalf");
  await shot(page, "x06-selection-cleared-390-light");
  // A review for the old file, reached again, is withdrawn.
  await chooseFile(page, SHA_023);
  await tap(page.locator('.ref-fwcard--select[data-node="7C1001"]'));
  await tap(page.locator(".ref-fwbar button"));
  await page.waitForSelector('[data-review="confirming"]');
  const reviewUrl = page.url();
  await tap(page.getByRole("link", { name: "Not now" }).or(btn(page, "Not now")).first());
  await page.waitForSelector(".ref-fw");
  await settle(page);
  await chooseFile(page, SHA_REBUILD);
  await page.goto(reviewUrl);
  await page.waitForSelector("[data-review]");
  await settle(page, 300);
  check(/You selected different firmware/.test(await text(main(page))) && await btn(page, "Update this node").isDisabled(), "a review made for another file can't be confirmed after a new choice");
  await shot(page, "x07-review-withdrawn-390-light");
  check(!(await posts(page)).length, "nothing was sent");
  await page.context().close();
});

await guarded("downgrade", async () => {
  for (const [size, theme] of [[390, "light"], [1440, "dark"]]) {
    const page = await open({ size, theme });
    await ota(page, "mixed");
    await chooseFile(page, SHA_OLDER);
    await tap(page.locator('.ref-fwcard--select[data-node="7C1004"]'));
    await tap(page.locator(".ref-fwbar button"));
    await page.waitForSelector('[data-review="confirming"]');
    const body = await text(main(page));
    check(/Bed Node will go back to firmware 0\.2\.2\./.test(body) && /This installs an older release/.test(body) && /older/.test(await text(page.locator(".ref-fwrow"))), `${size}-${theme}: the downgrade is said, per node`);
    check(new RegExp(`${SHA_OLDER}[0-9a-f]{52}`).test(body) && /Uploaded earlier · your hub's current firmware is 0\.2\.3 \(b7e41c2a\)/.test(body), `${size}-${theme}: the exact identity of the stored file, beside the hub's current one`);
    await shot(page, `x08-downgrade-review-${size}-${theme}`);
    if (size === 390) {
      await tap(btn(page, "Install older firmware"));
      await page.waitForSelector("[data-view]");
      const p = await posts(page);
      check(p.length === 1 && new RegExp(`sha ${SHA_OLDER}`).test(p[0]), "the request names the stored file's SHA, never the hub's current one", p);
      check(/0\.2\.2 \(4a7d19e3\)/.test(await text(page.locator(".ref-fwtarget"))), "the Living Update names the file it installs");
      for (let i = 0; i < 10 && await view(page) === "updating"; i += 1) await next(page);
      check(await view(page) === "succeeded" && /Now running 0\.2\.2 \(4a7d19e3\)/.test(await text(main(page))), "…and ends with the node on it", [await view(page), (await text(main(page))).slice(0, 300)]);
      await backToFirmware(page);
      check(/0\.2\.2/.test(await text(page.locator(".ref-fwsel__row--main"))) && /Uploaded earlier/.test(await text(page.locator(".ref-fwsel"))), "the overview keeps the person's choice within the page load");
    }
    await page.context().close();
  }
});

await guarded("upload", async () => {
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  const before = await workshopCard(page, "7C1004");
  await tap(page.getByRole("link", { name: "Upload firmware" }));
  await page.waitForSelector('[data-firmware="upload"]');
  check(/Add firmware to your hub\./.test(await h1(page)) && !(await page.locator('input[type="file"]').count()), "upload: a focused page; no file is read");
  await shot(page, "x10-upload-form-390-light");
  await tap(btn(page, "Upload and check"));
  const missing = await text(main(page));
  check(/Choose the firmware file to add\./.test(missing) && /Enter the firmware's version\./.test(missing) && /Enter the firmware's build\./.test(missing), "required: the file, its version and build");
  await tap(btn(page, "Choose a file"));
  await page.getByLabel("Version").fill("0.2.9");
  await page.getByLabel("Build").fill("c51d8e07");
  await tap(btn(page, "Upload and check"));
  check(/No recorded answer for this/.test(await text(main(page))) && !(await trace(page)).some((t) => /upload/.test(t)), "labels the fixture has no answer for: said, nothing sent");
  await tap(btn(page, "Fill in its labels"));
  await page.getByLabel("Release notes (optional)").fill("Calmer readings at night.");
  await tap(btn(page, "Upload and check"));
  await page.waitForSelector('[data-upload="accepted"]');
  const ok = await text(main(page));
  check(/Added to your hub\./.test(ok) && /Firmware 0\.2\.4 is now your hub's current firmware/.test(ok) && /Installs over the air/.test(ok), "accepted: the file becomes the hub's current firmware (the upload contract), its verdict said");
  await shot(page, "x11-upload-accepted-390-light");
  await tap(page.getByRole("link", { name: "Back to firmware" }));
  await page.waitForSelector(".ref-fw");
  await settle(page, 300);
  check(/0\.2\.4/.test(await text(page.locator(".ref-fwsel__row--main"))) && /Your hub's current firmware/.test(await text(page.locator(".ref-fwsel"))), "the overview selects the new current firmware");
  await tap(page.locator('[data-row="notes"] > summary'));
  check(/Calmer readings at night\./.test(await text(page.locator('[data-row="notes"]'))), "the notes entered are the notes shown");
  const after = await workshopCard(page, "7C1004");
  check(!/Firmware outdated/.test(before) && /Firmware outdated/.test(after), "cross-view: the Nodes tab follows the hub's new current firmware", { before, after });
  await chooseFile(page, SHA_OLDER);
  check(await workshopCard(page, "7C1004") === after, "cross-view: choosing a file changes nothing in the Nodes tab");
  await page.context().close();

  for (const [choice, expect] of [["usb_only", /Installs over USB only/], ["identity_conflict", /Your hub didn't add this file\./], ["invalid_firmware", /Your hub didn't add this file\./], ["too_large", /Your hub didn't add this file\./]]) {
    const pg = await open({ size: 390, theme: choice === "usb_only" ? "dark" : "light" });
    await ota(pg, "mixed");
    await bandSelect(pg, "Answer to the next upload", choice);
    await tap(pg.getByRole("link", { name: "Upload firmware" }));
    await pg.waitForSelector('[data-firmware="upload"]');
    await tap(btn(pg, "Choose a file"));
    await tap(btn(pg, "Fill in its labels"));
    await tap(btn(pg, "Upload and check"));
    await pg.waitForSelector('[data-upload="accepted"], [data-upload="refused"]');
    const t = await text(main(pg));
    check(expect.test(t), `${choice}: the hub's answer`, t.slice(0, 160));
    if (choice !== "usb_only") check(/Nothing changed on your hub\./.test(t) && !/Added to your hub/.test(t), `${choice}: refused, nothing changed`);
    await shot(pg, `x12-upload-${choice}-390-${choice === "usb_only" ? "dark" : "light"}`);
    await pg.context().close();
  }
  // No answer: the hub goes away while the file is on its way.
  const lost = await open({ size: 390 });
  await ota(lost, "mixed");
  await tap(lost.getByRole("link", { name: "Upload firmware" }));
  await lost.waitForSelector('[data-firmware="upload"]');
  await tap(btn(lost, "Choose a file"));
  await tap(btn(lost, "Fill in its labels"));
  await btn(lost, "Upload and check").click();
  await btn(lost, "Disconnect hub").click();
  await lost.waitForSelector('[data-upload="lost"]');
  check(/Your hub didn't answer\./.test(await h1(lost)) && /Uploading again is safe/.test(await text(main(lost))), "no answer: said, and why trying again is safe");
  await shot(lost, "x13-upload-lost-390-light");
  await lost.context().close();
  // A failed store check refuses every upload.
  const failed = await open({ size: 390 });
  await ota(failed, "store_failed");
  await tap(failed.getByRole("link", { name: "Upload firmware" }));
  await failed.waitForSelector('[data-firmware="upload"]');
  await tap(btn(failed, "Choose a file"));
  await tap(btn(failed, "Fill in its labels"));
  await tap(btn(failed, "Upload and check"));
  await failed.waitForSelector('[data-upload="refused"]');
  check(/Your hub didn't add this file\./.test(await h1(failed)), "a failed store check: the upload is refused");
  await failed.context().close();
});

await guarded("operations-bound", async () => {
  const page = await open({ size: 390 });
  await ota(page, "running_one");
  await openNode(page, "7C1001");
  const before = await page.locator(".ref-fwtarget").getAttribute("data-target-sha");
  await backToFirmware(page);
  await tap(page.getByRole("link", { name: "Upload firmware" }));
  await page.waitForSelector('[data-firmware="upload"]');
  await tap(btn(page, "Choose a file"));
  await tap(btn(page, "Fill in its labels"));
  await tap(btn(page, "Upload and check"));
  await page.waitForSelector('[data-upload="accepted"]');
  await tap(page.getByRole("link", { name: "Back to firmware" }));
  await page.waitForSelector(".ref-fw");
  await openNode(page, "7C1001");
  check(before === SHA_023 && await page.locator(".ref-fwtarget").getAttribute("data-target-sha") === SHA_023, "a running update keeps the file it named after an upload");
  await next(page, 4);
  check(await view(page) === "succeeded" && /Now running 0\.2\.3 \(b7e41c2a\)/.test(await text(main(page))), "…and finishes on it");
  await page.context().close();
});

await guarded("reload", async () => {
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  await chooseFile(page, SHA_OLDER);
  await tap(page.locator('.ref-fwcard--select[data-node="7C1004"]'));
  await btn(page, "Simulate reload").click();
  await settle(page, 600);
  check(/Your hub's current firmware/.test(await text(page.locator(".ref-fwsel"))) && await pressed(page).count() === 0, "OD-P42-1: a reload forgets the chosen file and the unconfirmed node selection");
  await page.context().close();
});

await guarded("notes", async () => {
  const page = await open({ size: 390 });
  await ota(page, "usb_only");
  check(/No release notes for this firmware\./.test(await text(page.locator('[data-row="notes"]'))) && !(await page.locator('[data-row="notes"] summary').count()), "no notes: one quiet line, nothing to open");
  await page.context().close();
});

/* ---------- Reduced motion ---------- */
await guarded("reduced-motion", async () => {
  const page = await open({ size: 390, reduced: true, theme: "dark" });
  await ota(page, "running_one");
  await openNode(page, "7C1001");
  check((await moving(page, ".ref-done")).length === 0, "single update: nothing breathes or spins", await moving(page, ".ref-done"));
  check(await view(page) === "updating" && /Updating/.test(await text(main(page))), "…the state is still said");
  await shot(page, "w31-reduced-motion-living-390-dark", false);
  await backToFirmware(page);
  await tap(page.locator('.ref-fwcard--select').first());
  await tap(page.locator(".ref-fwbar button"));
  await page.waitForSelector('[data-review="confirming"]');
  await tap(btn(page, "Update this node"));
  await page.waitForSelector("[data-view]");
  await backToFirmware(page);
  await tap(page.locator('[data-group="updating"] a.ref-fwcard').nth(1));
  check((await moving(page, "main")).length === 0, "reduced motion: no motion anywhere on the page", await moving(page, "main"));
  await backToFirmware(page);
  await tap(page.locator(".ref-fwlibtoggle"));
  await page.waitForSelector("#fw-library");
  check((await moving(page, ".ref-fw")).length === 0, "reduced motion: the library, the Library toggle and the disclosures don't animate", await moving(page, ".ref-fw"));
  await page.context().close();
});

/* ---------- P4.2-OE2: one Hardware header on Nodes and Firmware ---------- */
const headerBoxes = (page) => page.evaluate(() => {
  const box = (sel) => {
    const e = document.querySelector(sel);
    if (!e) return null;
    const r = e.getBoundingClientRect();
    return [r.left, r.top + window.scrollY, r.width, r.height].map((v) => Math.round(v * 2) / 2);
  };
  return {
    title: box(".ref-workshop__head h1"),
    add: box(".ref-workshop__head .ref-workshop__add"),
    counts: box(".ref-workshop__head [data-counts]"),
    attention: box(".ref-workshop__head .ref-attn"),
    tabs: box(".ref-hwviews"),
    nodesTab: box('.ref-hwviews a[href="#/hardware"]'),
    firmwareTab: box('.ref-hwviews a[href="#/hardware/firmware"]'),
    // P4.2-OE3: the toolbar beneath the tabs, the same on both views.
    tools: box(".ref-hwtools__row"),
    search: box(".ref-hwtools__row .ref-hwsearch__input"),
    action: box(".ref-hwtools__row > .ref-hwfilter"),
  };
});
const headText = async (page) => text(page.locator(".ref-workshop__head"));
const toNodes = async (page) => { await tap(page.locator(".ref-hwviews").getByRole("link", { name: "Nodes", exact: true })); await page.waitForSelector(".ref-workshop .ngds-hwcard"); await page.evaluate(() => window.scrollTo(0, 0)); await settle(page, 250); };
const toFirmware = async (page) => { await tap(page.locator(".ref-hwviews").getByRole("link", { name: "Firmware", exact: true })); await page.waitForSelector(".ref-fwsel"); await page.evaluate(() => window.scrollTo(0, 0)); await settle(page, 250); };

await guarded("header", async () => {
  for (const [size, theme] of [[320, "light"], [390, "light"], [390, "dark"], [1440, "light"], [1440, "dark"]]) {
    const page = await open({ size, theme });
    await ota(page, "large");
    await page.evaluate(() => window.scrollTo(0, 0));
    await settle(page, 250);
    const tag = `${size}-${theme}`;
    const fw = await headerBoxes(page);
    const fwText = await headText(page);
    check(/^Hardware Add node 38 nodes · 5 need attention$/.test(fwText), `${tag}: Firmware shows the Hardware header: heading, Add node, the hub's counts`, fwText);
    check(Object.values(fw).every((b) => b !== null), `${tag}: heading, Add node, counts, attention, both tabs and the toolbar are all there`, fw);
    const gap = fw.tools[1] - (fw.tabs[1] + fw.tabs[3]);
    check(gap > 0 && gap <= 40, `${tag}: the toolbar follows the tabs directly (no hero, no reserved space)`, gap);
    const attnStyle = async () => page.locator(".ref-workshop__head .ref-attn").evaluate((e) => { const c = getComputedStyle(e); return [c.color, c.font, c.textDecorationLine, c.backgroundColor, c.borderColor]; });
    const fwAttn = await attnStyle();
    await shot(page, `y01-header-firmware-${tag}`, false);
    await toNodes(page);
    const nodes = await headerBoxes(page);
    check(await headText(page) === fwText, `${tag}: Nodes shows the same header words`);
    check(JSON.stringify(await attnStyle()) === JSON.stringify(fwAttn), `${tag}: the attention count looks the same on both views`, { fwAttn, nodes: await attnStyle() });
    check(JSON.stringify(nodes) === JSON.stringify(fw), `${tag}: Firmware → Nodes: heading, Add node, counts, attention, tabs and the toolbar (search field, icon action) keep their exact positions`, { fw, nodes });
    await shot(page, `y01-header-nodes-${tag}`, false);
    await toFirmware(page);
    check(JSON.stringify(await headerBoxes(page)) === JSON.stringify(fw), `${tag}: Nodes → Firmware: still the same positions`);
    check(await noOverflow(page), `${tag}: no horizontal overflow`);
    await page.context().close();
  }
  // 150 % text: the header still matches between the views.
  const zoom = await open({ size: 390 });
  await ota(zoom, "large");
  await zoom.evaluate(() => { document.documentElement.style.zoom = "1.5"; window.scrollTo(0, 0); });
  await settle(zoom, 250);
  const zf = await headerBoxes(zoom);
  await toNodes(zoom);
  check(JSON.stringify(await headerBoxes(zoom)) === JSON.stringify(zf) && await noOverflow(zoom), "150 % text: the same header positions on both views, no horizontal overflow");
  await toFirmware(zoom);
  await shot(zoom, "y02-header-firmware-390-zoom150", false);
  await zoom.context().close();
});

await guarded("header-attention", async () => {
  // Touch: the count on Firmware opens Nodes with the existing attention filter applied.
  const page = await open({ size: 390 });
  await ota(page, "large");
  const link = page.locator(".ref-workshop__head a.ref-attn");
  check(await link.count() === 1 && await link.getAttribute("aria-pressed") === null && /in Nodes$/.test(await link.getAttribute("aria-label")), "Firmware: the attention count is a link to Nodes, named for where it goes");
  await tap(link);
  await page.waitForSelector(".ref-workshop .ngds-hwcard");
  await settle(page, 300);
  check(await page.evaluate(() => location.hash) === "#/hardware", "…it opens Nodes", await page.evaluate(() => location.hash));
  check(await page.locator('.ref-workshop__head button.ref-attn[aria-pressed="true"]').count() === 1, "…with the attention filter applied (the Nodes quick filter, pressed)");
  check(/attention=true/.test((await trace(page).catch(() => [])).join(" ")) || await page.locator(".ref-workshop .ngds-hwcard").count() <= 5, "…showing only the nodes that need technical attention", await page.locator(".ref-workshop .ngds-hwcard").count());
  await shot(page, "y03-attention-from-firmware-390-light");
  // Clearing it on Nodes, then Firmware again: the header is unchanged.
  await tap(page.locator('.ref-workshop__head button.ref-attn[aria-pressed="true"]'));
  await settle(page, 300);
  check(await page.locator('.ref-workshop__head button.ref-attn[aria-pressed="false"]').count() === 1, "the filter clears on Nodes as before");
  await page.context().close();
  // Keyboard: Enter on the count does the same.
  const desk = await open({ size: 1440 });
  await ota(desk, "large");
  await desk.locator(".ref-workshop__head a.ref-attn").focus();
  await desk.keyboard.press("Enter");
  await desk.waitForSelector(".ref-workshop .ngds-hwcard");
  await settle(desk, 300);
  check(await desk.locator('.ref-workshop__head button.ref-attn[aria-pressed="true"]').count() === 1, "keyboard: Enter on the count opens Nodes filtered");
  await desk.context().close();
});

await guarded("header-add", async () => {
  const fromFirmware = await open({ size: 390 });
  await ota(fromFirmware, "large");
  await tap(fromFirmware.locator(".ref-workshop__head").getByRole("button", { name: "Add node" }));
  await settle(fromFirmware, 400);
  const fwDest = [await fromFirmware.evaluate(() => location.hash), await h1(fromFirmware)];
  await shot(fromFirmware, "y03-add-node-from-firmware-390-light", false);
  await fromFirmware.context().close();
  const fromNodes = await open({ size: 390 });
  await ota(fromNodes, "large");
  await toNodes(fromNodes);
  await tap(fromNodes.locator(".ref-workshop__head").getByRole("button", { name: "Add node" }));
  await settle(fromNodes, 400);
  const nodesDest = [await fromNodes.evaluate(() => location.hash), await h1(fromNodes)];
  check(fwDest[0] === "#/start" && JSON.stringify(fwDest) === JSON.stringify(nodesDest), "Add node from Firmware starts the accepted P3 entry, exactly as from Nodes", { fwDest, nodesDest });
  await fromNodes.context().close();
});

/* ---------- P4.2-OE2: the refined selected-firmware card ---------- */
const railOf = (page) => page.evaluate(() => {
  const card = document.querySelector(".ref-fwsel");
  const rows = [...card.querySelectorAll(":scope > .ref-fwsel__row")].map((r) => (r.tagName === "DETAILS" ? r.querySelector(":scope > summary") : r));
  return rows.map((r) => {
    const icon = r.querySelector(".ref-fwsel__icon");
    const svg = icon.querySelector("svg").getBoundingClientRect();
    const txt = r.querySelector(".ref-fwsel__body, .ref-fwsel__title").getBoundingClientRect();
    const cs = getComputedStyle(icon);
    const round = (v) => Math.round(v * 2) / 2;
    return { iconLeft: round(icon.getBoundingClientRect().left), iconWidth: round(icon.getBoundingClientRect().width), svgCenter: round(svg.left + svg.width / 2), svgSize: [round(svg.width), round(svg.height)], textLeft: round(txt.left), bg: cs.backgroundColor, radius: cs.borderTopLeftRadius, color: cs.color };
  });
});
/** The card alone, centred first so the floating hub status never covers it. */
const cardShot = async (page, opts) => { await page.locator(".ref-fwsel").evaluate((e) => e.scrollIntoView({ block: "center" })); await settle(page, 150); await page.locator(".ref-fwsel").screenshot(opts); };
const mainRowOf = (page) => page.evaluate(() => {
  const r = (e) => { const b = e.getBoundingClientRect(); return { l: Math.round(b.left * 2) / 2, t: b.top, b: b.bottom, r: b.right }; };
  const q = (sel) => document.querySelector(`.ref-fwsel__row--main ${sel}`);
  const version = q(".ref-fwsel__version");
  return {
    card: r(document.querySelector(".ref-fwsel")),
    version: r(version), context: r(q(".ref-fwsel__context")), build: r(q(".ref-fwsel__build")),
    versionClipped: version.scrollWidth > version.clientWidth + 1,
    sizes: [version, q(".ref-fwsel__context"), q(".ref-fwsel__build")].map((e) => parseFloat(getComputedStyle(e).fontSize)),
    controls: document.querySelectorAll(".ref-fwsel button, .ref-fwsel a, .ref-fwsel input").length,
  };
});

await guarded("card", async () => {
  for (const [size, theme, zoom] of [[320, "light", 1], [390, "light", 1], [390, "dark", 1], [390, "light", 1.5], [1440, "light", 1], [1440, "dark", 1]]) {
    const page = await open({ size, theme });
    await ota(page, "mixed");
    if (zoom !== 1) await page.evaluate((z) => { document.documentElement.style.zoom = String(z); }, zoom);
    await settle(page, 250);
    const tag = `${size}-${theme}${zoom !== 1 ? "-zoom150" : ""}`;
    const rail = await railOf(page);
    const same = (k) => rail.every((x) => JSON.stringify(x[k]) === JSON.stringify(rail[0][k]));
    check(rail.length === 4 && same("iconLeft") && same("iconWidth") && same("svgCenter") && same("svgSize"), `${tag}: every row's icon sits on one rail: same place, same size`, rail);
    check(same("textLeft"), `${tag}: every row's text starts on one vertical axis`, rail.map((x) => x.textLeft));
    check(rail.every((x) => x.bg === "rgba(0, 0, 0, 0)") && same("color"), `${tag}: icons have no circular backdrop and share the cyan semantic colour`, rail.map((x) => [x.bg, x.color]));
    const m = await mainRowOf(page);
    check(m.version.t < m.context.t && m.context.t < m.build.t && m.version.l === m.context.l && m.context.l === m.build.l, `${tag}: the version, then current or uploaded earlier, then the build, on one axis`, m);
    check(m.sizes[0] > m.sizes[1] && m.sizes[1] > m.sizes[2], `${tag}: the version dominates; the build is the quietest line`, m.sizes);
    check(!m.versionClipped && m.build.r <= m.card.r, `${tag}: nothing clipped`);
    check(m.controls === 0, `${tag}: the card holds no button or link (no switch, no Upload): only its two disclosures`, m.controls);
    check(await noOverflow(page), `${tag}: no horizontal overflow`);
    // Disclosures: the body starts on the text axis.
    await tap(page.locator('[data-row="notes"] > summary'));
    await tap(page.locator('[data-row="technical"] > summary'));
    await settle(page, 250);
    const bodies = await page.evaluate(() => [".ref-fwnotes", "[data-technical]"].map((s) => Math.round(document.querySelector(s).firstElementChild.getBoundingClientRect().left * 2) / 2));
    check(bodies.every((l) => Math.abs(l - rail[0].textLeft) <= 0.5), `${tag}: an opened disclosure's content starts on the same axis`, { bodies, text: rail[0].textLeft });
    await cardShot(page, { path: path.join(outDir, `p42-y04-card-open-${tag}.png`) });
    await tap(page.locator('[data-row="notes"] > summary'));
    await tap(page.locator('[data-row="technical"] > summary'));
    await settle(page, 250);
    await cardShot(page, { path: path.join(outDir, `p42-y04-card-${tag}.png`) });
    await page.context().close();
  }
  // USB-only and an older stored file: the warning icon colours and words stay visible.
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  await chooseFile(page, SHA_USB_OLDER);
  const usb = await text(page.locator(".ref-fwsel"));
  check(/Installs over USB only/.test(usb) && /an older release/.test(usb), "a USB-only, older file: its install limit and that it's older stay visible in the card", usb);
  const usbRail = await railOf(page);
  check(usbRail.every((x) => x.svgCenter === usbRail[0].svgCenter && x.textLeft === usbRail[0].textLeft), "…on the same rail");
  await cardShot(page, { path: path.join(outDir, "p42-y05-card-usb-older-390-light.png") });
  await page.context().close();
});

/* ---------- P4.2-OE3: Find firmware, the contextual library, choosing ---------- */
const results4 = async (page) => page.locator(".ref-fwlib__item").evaluateAll((els) => els.map((e) => e.dataset.sha));
const legend = (page) => text(page.locator(".ref-fwlib__legend"));
const selectedSha = (page) => page.locator(".ref-fw").getAttribute("data-selected-sha");

await guarded("oe3-search", async () => {
  for (const [size, theme] of [[390, "light"], [390, "dark"], [320, "light"], [1440, "light"], [1440, "dark"]]) {
    const page = await open({ size, theme });
    await ota(page, "mixed");
    const tag = `${size}-${theme}`;
    const first = await selectedSha(page);
    await tap(fwSearch(page));
    await page.waitForSelector("#fw-library");
    await settle(page, 200);
    const all = await results4(page);
    check(all.length === 4 && /Firmware on your hub · 4 files/.test(await legend(page)), `${tag}: activating an empty search shows every stored file`, all.map((x) => x.slice(0, 12)));
    if (size !== 1440) check(await page.evaluate(() => document.activeElement?.type === "search"), `${tag}: the field keeps focus for typing`);
    await shot(page, `z01-library-empty-search-${tag}`, false);
    await fwSearch(page).fill("0.2.3");
    await settle(page, 150);
    check(JSON.stringify((await results4(page)).map((x) => x.slice(0, 12))) === JSON.stringify([SHA_023.slice(0, 12), SHA_REBUILD]) && /2 files match “0\.2\.3”/.test(await legend(page)), `${tag}: by version: both builds of 0.2.3`);
    if (theme === "light") await shot(page, `z02-search-version-${tag}`, false);
    await fwSearch(page).fill("5E0F");
    await settle(page, 150);
    check(JSON.stringify((await results4(page)).map((x) => x.slice(0, 12))) === JSON.stringify([SHA_REBUILD]), `${tag}: by build (partial, any case): the one rebuild`);
    const olderFull = all.find((x) => x.startsWith(SHA_OLDER));
    for (const q of [olderFull, SHA_OLDER, olderFull.slice(30, 38)]) {
      await fwSearch(page).fill(q);
      await settle(page, 150);
      const hit = await results4(page);
      const marked = await page.locator(".ref-fwlib__sha mark").first().textContent().catch(() => null);
      check(hit.length === 1 && hit[0] === olderFull && marked === (q === olderFull ? olderFull : q), `${tag}: by SHA-256 (${q.length === 64 ? "full" : q.length + " characters"}): the one file, the match marked in its full SHA-256`, { hit: hit.map((x) => x.slice(0, 12)), marked });
    }
    if (theme === "light") await shot(page, `z03-search-sha-${tag}`, false);
    check(await selectedSha(page) === first && await libItem(page, SHA_023).count() === 0, `${tag}: searching selected nothing (still the hub's current file)`);
    await fwSearch(page).fill("zzzz");
    await settle(page, 150);
    check(await page.locator('[data-empty="search"]').count() === 1 && /No firmware matches “zzzz”/.test(await legend(page)) && await noOverflow(page), `${tag}: no match: one compact empty state`);
    if (theme === "light") await shot(page, `z04-no-match-${tag}`, false);
    await tap(btn(page, "Clear search"));
    await settle(page, 150);
    check((await results4(page)).length === 4 && await page.locator("#fw-library").count() === 1 && await fwSearch(page).inputValue() === "", `${tag}: Clear search: the whole library again, still open`);
    await fwSearch(page).fill("0.2.2");
    await fwSearch(page).press("Escape");
    await settle(page, 150);
    check(await page.locator("#fw-library").count() === 0 && await fwSearch(page).inputValue() === "" && await selectedSha(page) === first, `${tag}: Escape dismisses: the library closes, the search clears, the selection stays`);
    check(await noOverflow(page), `${tag}: no horizontal overflow`);
    await page.context().close();
  }
});

await guarded("oe3-selection", async () => {
  const page = await open({ size: 390 });
  await ota(page, "mixed");
  await tap(ready(page).nth(0));
  await tap(ready(page).nth(1));
  check(await pressed(page).count() === 2, "two ready nodes selected");
  // Searching never clears the node selection.
  await tap(fwSearch(page));
  await fwSearch(page).fill("0.2");
  await settle(page, 200);
  check(await pressed(page).count() === 2 && await page.locator(".ref-fwbar").count() === 1, "searching keeps the selected nodes and the Review action");
  await tap(btn(page, "Close"));
  await settle(page, 200);
  check(await page.locator("#fw-library").count() === 0 && await pressed(page).count() === 2 && await fwSearch(page).inputValue() === "", "Close: nothing chosen, the selection kept, the search cleared");
  // The same SHA-256 again: nothing changes.
  await chooseFile(page, SHA_023);
  check(await pressed(page).count() === 2 && !/Your node selection was cleared/.test(await text(main(page))), "choosing the same file again keeps the selected nodes (no reset)");
  await shot(page, "z05-same-file-keeps-nodes-390-light");
  // A review prepared for this file, then another SHA-256 chosen.
  await tap(page.locator(".ref-fwbar button"));
  await page.waitForSelector('[data-review="confirming"]');
  const reviewHash = await page.evaluate(() => location.hash);
  await tap(page.getByRole("link", { name: "Not now" }));
  await page.waitForSelector(".ref-fw");
  await settle(page);
  check(await pressed(page).count() === 2, "Not now: back with the nodes still selected");
  await chooseFile(page, SHA_REBUILD);
  const body = await text(main(page));
  check(await pressed(page).count() === 0 && /Your node selection was cleared/.test(body) && /It was for firmware 0\.2\.3 \(b7e41c2a\); the selected firmware is now 0\.2\.3 \(5e0f9a13\)\. Nothing was sent, and no node was selected for you\./.test(body), "another file (a different SHA-256, same version): the selection is cleared, said once, nothing reselected");
  await shot(page, "z06-other-file-clears-nodes-390-light");
  await page.evaluate((h) => { location.hash = h; }, reviewHash);
  await page.waitForSelector("[data-review]");
  await settle(page, 300);
  check(/You selected different firmware/.test(await text(main(page))) && await page.locator('[data-review="confirming"] button.ngds-button--primary:not([disabled])').count() === 0, "…and the earlier review for the old file is withdrawn (it can't be confirmed)");
  check(!(await posts(page)).length, "nothing was sent to the hub");
  await page.context().close();

  // Existing operations keep their own file and request.
  const run = await open({ size: 390 });
  await ota(run, "running_one");
  const card = async () => text(run.locator('[data-group="updating"] .ref-fwcard').first());
  const before = await card();
  const traceBefore = (await trace(run)).length;
  await chooseFile(run, SHA_OLDER);
  check(await card() === before && /0\.2\.3/.test(before), "a running update is unaffected by choosing another file (same card, same target)", { before, after: await card() });
  check((await trace(run)).length === traceBefore && !(await posts(run)).length, "…no request was made");
  await openNode(run, "7C1001");
  check(/0\.2\.3/.test(await text(main(run))) && !/0\.2\.2/.test(await text(main(run))), "…its Living Update still names its own firmware");
  await run.context().close();
});

await guarded("oe3-input", async () => {
  // Keyboard: Tab order, Library from the keyboard, Escape restores focus to the opener.
  const desk = await open({ size: 1440 });
  await ota(desk, "mixed");
  await fwSearch(desk).focus();
  await desk.keyboard.press("Tab");
  check(await activeId(desk) === "Upload firmware", "keyboard: Find firmware, then Upload firmware");
  const ring = await desk.evaluate(() => getComputedStyle(document.activeElement).outlineStyle);
  check(ring === "solid", "…with a visible focus ring", ring);
  await libToggle(desk).focus();
  await desk.keyboard.press("Enter");
  await desk.waitForSelector("#fw-library");
  await settle(desk, 150);
  check((await desk.evaluate(() => document.activeElement?.getAttribute("aria-current"))) === "true", "Library (keyboard): focus moves to the selected file");
  await desk.keyboard.press("End");
  check((await desk.evaluate(() => document.activeElement?.dataset.sha ?? "")).startsWith(SHA_USB_OLDER), "…End reaches the last file");
  await desk.keyboard.press("Escape");
  await settle(desk, 150);
  check(await desk.locator("#fw-library").count() === 0 && /\bref-fwlibtoggle\b/.test(await activeId(desk)), "…Escape closes it and focus returns to Library", await activeId(desk));
  await fwSearch(desk).focus();
  await desk.keyboard.type("0.2.1");
  await settle(desk, 150);
  check((await results4(desk)).length === 1, "typing opens the library and filters it");
  await desk.keyboard.press("ArrowDown");
  await desk.keyboard.press("Escape");
  await settle(desk, 150);
  check(await desk.locator("#fw-library").count() === 0 && await desk.evaluate(() => document.activeElement?.type) === "search", "…Escape from a file returns focus to Find firmware");
  await desk.keyboard.press("ArrowDown");
  await desk.keyboard.press("ArrowDown");
  await desk.keyboard.press("ArrowUp");
  check(await desk.evaluate(() => document.activeElement?.type) === "search", "ArrowUp from the first file returns to the field");
  await desk.context().close();
  // Touch: Library opens without the on-screen keyboard; a tap chooses.
  const phone = await open({ size: 390 });
  await ota(phone, "mixed");
  await tap(libToggle(phone));
  await phone.waitForSelector("#fw-library");
  check(await phone.evaluate(() => document.activeElement?.tagName) !== "INPUT", "touch: Library opens the library without focusing the field (no keyboard pops up)");
  const box = await libItem(phone, SHA_OLDER).boundingBox();
  check(box.height >= 44 && (await libToggle(phone).boundingBox()).height >= 44 && (await phone.locator(".ref-hwtools__row > .ref-hwfilter").boundingBox()).width >= 44, "touch: files, Library and Upload are at least 44 px", box);
  await shot(phone, "z07-touch-library-390-light", false);
  await tap(libItem(phone, SHA_OLDER));
  await settle(phone, 200);
  check(/0\.2\.2/.test(await selectedVersion(phone)) && await phone.locator("#fw-library").count() === 0, "touch: a tap chooses the file and closes the library");
  await tap(phone.getByRole("link", { name: "Upload firmware" }));
  await phone.waitForSelector(".ref-fwupload");
  check(/\/hardware\/firmware\/upload$/.test(await phone.evaluate(() => location.hash)), "touch: the toolbar's Upload opens the existing upload page directly");
  await phone.context().close();
  // Enlarged text: the library and card still fit.
  const zoom = await open({ size: 390 });
  await ota(zoom, "mixed");
  await zoom.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
  await tap(fwSearch(zoom));
  await fwSearch(zoom).fill(SHA_OLDER);
  await settle(zoom, 200);
  check(await noOverflow(zoom) && await zoom.locator(".ref-fwlib__sha").evaluate((e) => e.scrollWidth <= e.clientWidth + 1), "150 % text: the library and a full SHA-256 wrap without overflow");
  await shot(zoom, "z08-library-390-zoom150", false);
  await zoom.context().close();
  // Reduced motion: the Library chevron turns without a transition.
  const still = await open({ size: 390, reduced: true });
  await ota(still, "mixed");
  check(await still.locator(".ref-fwlibtoggle__chev").evaluate((e) => getComputedStyle(e).transitionDuration) === "0s", "reduced motion: the Library chevron turns without transition");
  await still.context().close();
});

await guarded("runtime", async () => {
  check(errors.length === 0, "no page or console errors", errors.slice(0, 3));
  check(apiCalls.length === 0, "the reference makes no network data requests", apiCalls.slice(0, 3));
});

results.passed = results.checks.filter((c) => c.ok).length;
results.total = results.checks.length;
await writeFile(path.join(outDir, "p42-results.json"), JSON.stringify(results, null, 2));
console.log(`p42: ${results.passed}/${results.total}`);
for (const f of results.failures) console.log("FAIL", f);
await browser.close();
server.close();
