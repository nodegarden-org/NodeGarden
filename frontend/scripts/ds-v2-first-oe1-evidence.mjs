/**
 * P3 owner experience revision 1 (OE1, incl. the final visual refinement
 * of 2026-12-11): focused visual and functional
 * evidence for the Welcome redesign, the Arrival overlay and the Living
 * Bootstrap refinement. NOT a CI test and not an exhaustive campaign.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe1-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * Serves the built reference (vite.reference.config.ts) from a local
 * static server. "before" (the 381133d build) only captures; "after"
 * captures and runs the checks. Scope: Chromium, fixture hub and demo
 * world, synthetic interaction, deviceScaleFactor 1.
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
const results = { label, chromium: browser.version(), generatedAt: new Date().toISOString(), checks: [], failures: [], timings: {} };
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
async function open(url, { size = 1440, theme = "light", reduced = false, touch = false } = {}) {
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  await page.goto(url.replace("THEME", theme));
  await page.waitForSelector("[data-ngds]");
  return page;
}
const first = (q, hash) => `${base}?journey=first&theme=THEME${q ? `&${q}` : ""}#${hash}`;
const shot = (page, name) => page.screenshot({ path: path.join(outDir, `${label}-${name}.png`) });
const visibleText = (page) => page.evaluate(() => document.body.innerText);

/* ---------------- A. Welcome ---------------- */
await guarded("welcome", async () => {
  for (const size of [320, 390, 1440]) {
    for (const theme of ["light", "dark"]) {
      const page = await open(first("", "/welcome"), { size, theme, touch: size !== 1440 });
      await page.waitForTimeout(300);
      await shot(page, `welcome-${size}-${theme}`);
      if (after) {
        const choices = page.getByRole("button", { name: /Explore NodeGarden|Start growing/ });
        check(await choices.count() === 2, `${size} ${theme}: both choices are buttons`);
        const boxes = await choices.evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
        check(boxes.every((b) => b.height >= 44 && b.width >= 44), `${size} ${theme}: touch targets ≥ 44 px`, boxes.map((b) => Math.round(b.height)));
        check(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${size} ${theme}: no horizontal overflow`);
        if (size === 1440) check(Math.abs(boxes[0].top - boxes[1].top) < 2 && Math.abs(boxes[0].height - boxes[1].height) < 2, "desktop: choices side by side and balanced", boxes.map((b) => [Math.round(b.left), Math.round(b.top), Math.round(b.height)]));
        if (size !== 1440) {
          check(boxes[1].top > boxes[0].bottom - 1, `${size} ${theme}: choices stacked vertically`);
          const art = await page.locator(".ref-choice__art").first().boundingBox();
          const title = await page.locator(".ref-choice__title").first().boundingBox();
          check(art.x + art.width <= title.x, `${size} ${theme}: illustration left of the text`);
        }
        if (size === 390) check(boxes[1].bottom <= SIZES[390].height, "390×844: both choices visible together", Math.round(boxes[1].bottom));
        if (size === 1440) check(boxes[1].bottom <= SIZES[1440].height, "1440×900: hero and both choices without scrolling", Math.round(boxes[1].bottom));
        results.timings[`welcome-${size}-${theme}-choices-bottom`] = Math.round(boxes[1].bottom);
        const outline = await page.evaluate(() => {
          const h = document.activeElement;
          return { tag: h?.tagName, style: getComputedStyle(h).outlineStyle };
        });
        check(outline.tag === "H1" && outline.style === "none", `${size} ${theme}: heading focused on entry, no ring without keyboard use`, outline);
      }
      await page.context().close();
    }
  }
  if (!after) return;
  // Keyboard: both choices reachable; a heading focused after keyboard use shows its ring.
  const page = await open(first("", "/welcome"));
  const names = [];
  for (let i = 0; i < 6; i += 1) {
    await page.keyboard.press("Tab");
    names.push(await page.evaluate(() => document.activeElement?.textContent?.slice(0, 20) ?? ""));
  }
  check(names.some((n) => n.startsWith("Explore NodeGarden")) && names.some((n) => n.startsWith("Start growing")), "keyboard reaches both choices", names);
  const ring = await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle);
  check(ring !== "none", "keyboard focus on a choice is visible", ring);
  await page.getByRole("button", { name: /Start growing/ }).focus();
  await page.keyboard.press("Enter");
  await page.waitForSelector("#page-title");
  const kb = await page.evaluate(() => ({ id: document.activeElement?.id, style: getComputedStyle(document.activeElement).outlineStyle }));
  check(kb.id === "page-title" && kb.style !== "none", "keyboard entry: the next page heading shows its focus ring", kb);
  await page.context().close();
  const touch = await open(first("", "/welcome"), { size: 390, touch: true });
  await touch.getByRole("button", { name: /Start growing/ }).tap();
  await touch.waitForSelector("#page-title");
  const tp = await touch.evaluate(() => ({ id: document.activeElement?.id, style: getComputedStyle(document.activeElement).outlineStyle }));
  check(tp.id === "page-title" && tp.style === "none", "touch entry: heading focused without a ring", tp);
  await touch.context().close();
});

/* ---------------- B. Arrival ---------------- */
async function arrivalTimeline(page) {
  const t0 = Date.now();
  await page.waitForSelector(".ngds-arrival", { timeout: 1000 }).catch(() => null);
  const seen = await page.locator(".ngds-arrival").count();
  await page.waitForSelector(".ngds-arrival", { state: "detached", timeout: 5000 }).catch(() => null);
  return { seen: seen > 0, ms: Date.now() - t0 };
}
await guarded("arrival", async () => {
  for (const [size, theme] of [[390, "light"], [390, "dark"], [1440, "light"], [1440, "dark"], [320, "light"]]) {
    const page = await open(first("", "/welcome"), { size, theme, touch: size !== 1440 });
    await page.getByRole("button", { name: /Explore NodeGarden/ }).click();
    await page.waitForTimeout(500);
    await shot(page, `arrival-demo-${size}-${theme}-t500`);
    await page.waitForTimeout(2000);
    await shot(page, `arrival-demo-${size}-${theme}-home`);
    await page.context().close();
  }
  if (!after) {
    // The P2 inline greeting, for comparison.
    const page = await open(first("inst=populated", "/"), { size: 390 });
    await page.waitForTimeout(400);
    await shot(page, "arrival-install-390-light-t400");
    await page.context().close();
    return;
  }
  // Demo entry: overlay over a Home that is already there.
  let page = await open(first("", "/welcome"));
  const clicked = Date.now();
  await page.getByRole("button", { name: /Explore NodeGarden/ }).click();
  await page.waitForSelector(".ngds-arrival");
  check(await page.locator(".ngds-arrival").getAttribute("aria-hidden") === "true", "overlay is decorative to assistive technology");
  check(await page.locator(".ngds-arrival__message").innerText() === "Good to have you here.", "demo arrival sentence");
  check(await page.getByRole("heading", { level: 1 }).count() === 1 && await page.locator(".ngds-welcome__headline").count() === 1, "Home headline already rendered underneath and exposed");
  check(await page.locator('button[aria-controls="attention-panel"]').isEnabled(), "attention bell present and enabled during the arrival");
  check(await page.locator(".ngds-arrival progress, .ngds-arrival [role=progressbar]").count() === 0, "no progress or loading indicator");
  await page.waitForSelector(".ngds-arrival", { state: "detached", timeout: 5000 });
  const total = Date.now() - clicked;
  results.timings.demoArrivalMs = total;
  check(total >= 1300 && total <= 2400, "total introduction ≈ 1.5–2 s", total);
  check(await page.locator(".ngds-welcome__greeting").count() === 0, "no inline greeting left on Home");
  // No replay: Garden switching, detail and back.
  await page.getByRole("button", { name: /^Show / }).last().click();
  await page.waitForTimeout(200);
  check(await page.locator(".ngds-arrival").count() === 0, "no replay on Garden switching");
  await page.evaluate(() => { window.location.hash = "#/gardens/terrace"; });
  await page.waitForTimeout(300);
  await page.evaluate(() => { window.location.hash = "#/"; });
  await page.waitForTimeout(300);
  check(await page.locator(".ngds-arrival").count() === 0, "no replay on return from a detail view");
  await page.context().close();

  // Immediate dismissal by keyboard: the key is not swallowed.
  page = await open(first("ctx=demo&demo=critical", "/"));
  await page.waitForSelector(".ngds-arrival");
  check(await page.locator(".ngds-arrival__message").innerText() === "Good to have you here.", "demo opened directly on Home arrives");
  const k0 = Date.now();
  await page.keyboard.press("Tab");
  await page.waitForSelector(".ngds-arrival", { state: "detached", timeout: 2000 });
  results.timings.keyboardDismissMs = Date.now() - k0;
  check(Date.now() - k0 < 600, "any key dismisses at once", Date.now() - k0);
  const focused = await page.evaluate(() => document.activeElement?.closest("[data-ngds]") && document.activeElement !== document.body);
  check(focused, "Tab already moved focus to a real control");
  await page.context().close();

  // Pointer dismissal, then critical attention is one click away.
  page = await open(first("ctx=demo&demo=critical", "/"));
  await page.waitForSelector(".ngds-arrival");
  await page.mouse.click(5, 300);
  await page.waitForSelector(".ngds-arrival", { state: "detached", timeout: 2000 });
  await page.locator('button[aria-controls="attention-panel"]').click();
  check(await page.locator("#attention-panel").isVisible(), "after dismissal the attention panel opens with one click");
  await page.context().close();

  // Reduced motion: no animation, short still hold, no transition.
  page = await open(first("ctx=demo", "/"), { reduced: true });
  await page.waitForSelector(".ngds-arrival");
  const anim = await page.evaluate(() => {
    const c = getComputedStyle(document.querySelector(".ngds-arrival__content"));
    const o = getComputedStyle(document.querySelector(".ngds-arrival"));
    return { animation: c.animationDuration, transition: o.transitionDuration };
  });
  check(anim.animation === "0s" && /^0s/.test(anim.transition), "reduced motion: no animation or fade", anim);
  const r = await arrivalTimeline(page);
  results.timings.reducedArrivalMs = r.ms;
  check(r.ms < 1500, "reduced motion: ends after a short still hold", r.ms);
  await page.context().close();

  // Installation Home: arrives once per visit, never on internal navigation.
  page = await open(first("inst=populated", "/"), { size: 390 });
  await page.waitForSelector(".ngds-arrival");
  check(await page.locator(".ngds-arrival__message").innerText() === "Welcome back.", "returning installation (hub setup completed): “Welcome back.”");
  await page.waitForTimeout(500);
  await shot(page, "arrival-install-390-light-t500");
  await page.waitForSelector(".ngds-arrival", { state: "detached", timeout: 5000 });
  await page.evaluate(() => { window.location.hash = "#/start"; });
  await page.waitForSelector("#page-title");
  await page.evaluate(() => { window.location.hash = "#/"; });
  await page.waitForTimeout(300);
  check(await page.locator(".ngds-arrival").count() === 0, "no replay after setup pages and back to Home");
  await page.context().close();

  // First entry: the hub still reports its first run (a Garden, no node yet).
  page = await open(first("", "/start/garden"), { size: 390 });
  await page.getByLabel("Garden name").fill("Kitchen Garden");
  await page.getByRole("button", { name: "Create garden" }).click();
  await page.waitForFunction(() => window.location.hash.startsWith("#/gardens/"));
  await page.waitForTimeout(200);
  check(await page.locator(".ngds-arrival").count() === 0, "first entry on a Garden page: no arrival");
  await page.evaluate(() => { window.location.hash = "#/"; });
  await page.waitForTimeout(200);
  check(await page.locator(".ngds-arrival").count() === 0, "…and none on reaching Home inside the same visit");
  await page.getByRole("button", { name: "Simulate reload" }).click();
  await page.waitForSelector(".ngds-arrival", { timeout: 1500 }).catch(() => null);
  const firstMsg = await page.locator(".ngds-arrival__message").count() ? await page.locator(".ngds-arrival__message").innerText() : null;
  check(firstMsg === "Good to have you here.", "reload on Home while the hub reports its first run: “Good to have you here.”", firstMsg);
  await page.context().close();

  // Opened on a detail page: no arrival.
  page = await open(first("inst=populated", "/gardens/balcony-garden"));
  await page.waitForTimeout(400);
  check(await page.locator(".ngds-arrival").count() === 0, "no arrival when the app opens on a detail page");
  await page.context().close();

  // P2 daily reference: the same shared overlay on Home.
  page = await open(`${base}?theme=THEME#/`);
  await page.waitForSelector(".ngds-arrival");
  check(await page.locator(".ngds-welcome__greeting").count() === 0, "daily reference: overlay instead of the inline greeting");
  check(await page.locator(".ngds-arrival__message").innerText() === "Welcome back.", "daily reference (returning): “Welcome back.”");
  await page.context().close();
});

/* ---------------- C. Living Bootstrap ---------------- */
await guarded("bootstrap", async () => {
  const cases = [
    ["first_boot", 390, "light"], ["starting", 390, "light"], ["starting", 1440, "dark"], ["converging", 390, "dark"],
    ["ready_later_boot", 390, "light"], ["waiting_network", 390, "light"], ["retryable_manual", 390, "light"],
    ["retryable_manual", 1440, "dark"], ["terminal_storage", 390, "light"], ["stale", 320, "light"],
  ];
  for (const [boot, size, theme] of cases) {
    const page = await open(first(`boot=${boot}&pace=step`, "/bootstrap"), { size, theme });
    if (boot === "stale") for (let i = 0; i < 3; i += 1) await page.evaluate(() => window.dispatchEvent(new Event("ngref:next-response")));
    await page.waitForTimeout(500);
    await shot(page, `bootstrap-${boot}-${size}-${theme}`);
    if (after) {
      const text = await visibleText(page);
      const box = await page.locator(".ref-boot__next").count();
      const ordinary = ["first_boot", "starting", "converging", "ready_later_boot", "stale"].includes(boot);
      check(ordinary ? box === 0 : box === 1, `${boot}: ${ordinary ? "no boxed guidance" : "prominent What to do"}`);
      check(await page.locator(".ref-boot__pill").count() === 0, `${boot}: no redundant status pill`);
      check(!/fixture status answer/i.test(text), `${boot}: no fixture counter in the hero`);
      if (boot === "stale") check(!/updates automatically/i.test(text), "stale: no update claim next to the stale notice");
      else if (boot === "ready_later_boot") check(/not a live health check/.test(text), "ready: discreet record note");
      else check(/updates automatically/i.test(text), `${boot}: discreet automatic-update line`);
      const hero = await page.locator(".ref-boot__hero p").count();
      check(hero <= 1, `${boot}: one supporting line under the headline`, hero);
      check(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${boot} ${size}: no horizontal overflow`);
      if (boot === "starting") check(/Bringing NodeGarden to life/.test(text) && /Keep your hub powered on/.test(text) && !/container runtime|services are starting/i.test(text), "starting: headline and one instruction; startup history only in Technical details");
      if (boot === "starting") check(/services are starting/.test(await page.locator("#boot-diagnostics").textContent()), "starting: history kept in Technical details");
      if (boot === "ready_later_boot") check(await page.getByRole("link", { name: "Open NodeGarden" }).isVisible() && /You're ready to grow/.test(text) && /finished starting up at \d\d:\d\d UTC/.test(text), "ready: action and point-in-time record");
      if (boot === "retryable_manual") check(await page.getByRole("button", { name: "Try again" }).isEnabled() && /services couldn't be started/.test(text), "retryable: actionable reason and Try again visible");
      if (boot === "waiting_network") check(/Waiting for a connection/.test(text) && /Ethernet cable/.test(text), "waiting for network: intervention visible");
      if (boot === "terminal_storage") check(/Something needs your attention/.test(text) && /stopped accepting changes/.test(text) && /What to do/.test(text) && /may not be safe/.test(text), "terminal: reason, guidance and data-safety caution");
      if (boot === "stale") check(/We lost touch with your hub/.test(text) && /You're ready to grow/.test(text), "stale: marked, last verdict kept");
      if (boot === "terminal_storage" || boot === "retryable_manual") {
        await page.getByRole("button", { name: /Technical details/ }).click();
        check(await page.getByRole("button", { name: "Copy diagnostics" }).isVisible(), `${boot}: diagnostics and Copy diagnostics reachable`);
        check(/Fixture answer/.test(await page.locator("#boot-diagnostics").textContent()), `${boot}: fixture counter kept in Technical details`);
        if (size === 390 && theme === "light") await shot(page, `bootstrap-${boot}-${size}-${theme}-details`);
      }
    }
    await page.context().close();
  }
});

await browser.close();
server.close();
results.summary = { checks: results.checks.length, failed: results.failures.length };
await writeFile(path.join(outDir, `oe1-${label}-results.json`), `${JSON.stringify(results, null, 2)}\n`);
console.log(`${label}: ${results.checks.length - results.failures.length}/${results.checks.length} checks passed`);
for (const f of results.failures) console.log(`FAIL ${f}`);
process.exit(results.failures.length ? 1 : 0);
