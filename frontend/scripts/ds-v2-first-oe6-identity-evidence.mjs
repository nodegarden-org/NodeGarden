/**
 * P3-OE6 final identity polish (2026-12-12): focused visual and
 * functional evidence for the board confirmation integrated into the
 * Node Visual Anchor on "Meet your node", for Sensor and Camera Nodes.
 * NOT a CI test and not an exhaustive campaign; markup and semantics are
 * pinned by scripts/test-ds-v2-first-oe3.mjs (group K) and the R1
 * contract (board change invalidates the plan). Earlier runners stay as
 * the record of their builds.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe6-identity-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * "before" (the OE6 Camera Experience build) captures Meet as it was;
 * "after" captures and runs the checks. Scope: Chromium, fixture hub,
 * synthetic interaction, deviceScaleFactor 1.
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
async function open({ hw = "camera", size = 390, theme = "light", reduced = false, pace = null, apply = null, inst = null, cam = null, hash = "#/start" } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`${base}?journey=first&theme=${theme}&hw=${hw}${pace ? `&pace=${pace}` : ""}${apply ? `&apply=${apply}` : ""}${inst ? `&inst=${inst}` : ""}${cam ? `&cam=${cam}` : ""}${hash}`);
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


const steps = async (page) => text(page.locator(".ngds-steps__compact"));
const stepIds = (page) => page.locator(".ngds-steps__list li").evaluateAll((l) => l.map((x) => x.textContent.trim()));
const leases = (page) => page.locator("[data-live-leases]").count();
const snapshotsIn = async (page) => (await trace(page)).match(/WS snapshot_available/g)?.length ?? 0;
async function bandSelect(page, label, value) {
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
  await page.getByLabel(label, { exact: true }).selectOption(value);
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; });
  await settle(page, 250);
}
async function submit(page) { await tap(btn(page, "Set up my node")); await settle(page, 400); }
async function untilDone(page, max = 12) {
  for (let i = 0; i < max && await page.getByRole("heading", { name: "You did it." }).count() === 0; i += 1) await page.waitForTimeout(600);
  await page.getByRole("heading", { name: "You did it." }).waitFor({ timeout: 8000 });
  await settle(page, 200);
}
const event = async (page, name) => { await btn(page, name).evaluate((e) => e.click()); await page.waitForTimeout(250); };
const toast = (page) => page.locator(".ref-toast");


const anchor = (page) => page.locator(".ref-nodeanchor");
const ask = (page) => page.locator(".ref-boardask");
const status = async (page) => text(page.locator(".ref-nodeanchor__state"));
const model = async (page) => text(page.locator(".ref-nodeanchor__model"));
const focused = (page) => page.evaluate(() => (document.activeElement?.textContent ?? "").replace(/\s+/g, " ").trim());
const visibleBtn = async (page, name) => (await btn(page, name).count()) > 0 && await btn(page, name).first().isVisible();

/** Already running: the chosen node's Meet. */
async function toMeet(page, nodeId) {
  await page.locator('.ref-conn[data-path="running"] .ref-conn__card').click();
  await settle(page, 500);
  await tap(page.locator(`.ref-nodecard[data-node="${nodeId}"] .ref-nodecard__card`));
  await settle(page, 500);
}
async function garden(page) {
  if (await page.getByLabel("Name your garden").count()) { await page.getByLabel("Name your garden").fill("Terrace Garden"); await tap(btn(page, "Create garden")); await settle(page); }
}
/** Hub USB: install the 30-pin DevKit, verified discovery, continue to Meet. */
async function verifiedInstallToMeet(page) {
  await page.locator(".ref-conn__card").first().click();
  await page.waitForSelector(".ref-boardtile");
  await page.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
  await page.getByLabel("This matches my board.").check();
  await settle(page);
  await tap(btn(page, "Erase & install NodeGarden"));
  await settle(page, 500);
  await tap(page.getByRole("button", { name: /Meet your node/ }));
  await settle(page, 500);
}
const tile = (page, id) => page.locator(`.ref-boardpick .ref-boardtile[data-board="${id}"]`);

if (!after) {
  /* ---------------- before: the OE6 Camera Experience build, captures only ---------------- */
  for (const [size, theme] of [[390, "light"], [390, "dark"], [1440, "dark"]]) {
    await guarded(`before-camera-${size}-${theme}`, async () => {
      const page = await open({ size, theme });
      await toMeet(page, "C4B7E2");
      await shot(page, `meet-camera-unconfirmed-${size}-${theme}`);
      await page.context().close();
    });
  }
  await guarded("before-sensor", async () => {
    const page = await open({ hw: "identical" });
    await toMeet(page, "90A1C4");
    await shot(page, "meet-sensor-unconfirmed-390-light");
    await page.context().close();
  });
  await guarded("before-install", async () => {
    const page = await open({ hw: "hub_usb" });
    await verifiedInstallToMeet(page);
    await shot(page, "meet-verified-install-390-light");
    await page.context().close();
  });
} else {
  /* §1–§2, §6 Camera Node: confirmation in the anchor, the transition, four steps. */
  await guarded("camera-confirm", async () => {
    const page = await open({ size: 390 });
    await toMeet(page, "C4B7E2");
    check(await page.locator(".ref-boardcheck").count() === 0 && !/Is this your|that's my board/.test(await body(page)), "no separate board-confirmation card");
    check(await model(page) === "ESP32-CAM · AI-Thinker" && await text(page.locator(".ref-nodeanchor__id")) === "Node ID C4B7E2" && await text(page.locator(".ref-nodeanchor__name")) === "Camera Node", "anchor: name, reported board model, Node ID line", await model(page));
    check(await status(page) === "Reported by your node", "concise reported status", await status(page));
    const q = page.getByRole("heading", { name: "Does this match your board?" });
    check(await q.isVisible() && await anchor(page).locator(".ref-boardask").count() === 1, "question below the anchor, inside the freestanding block");
    const yes = await btn(page, "Yes, it matches").boundingBox();
    const diff = await btn(page, "Different board").boundingBox();
    check(yes && diff && Math.abs(yes.y - diff.y) < 2 && Math.abs(yes.width - diff.width) < 2 && yes.x < diff.x, "two compact answers side by side", { yes, diff });
    const bg = await anchor(page).evaluate((e) => getComputedStyle(e).backgroundColor);
    check(/rgba\(0, 0, 0, 0\)|transparent/.test(bg), "no surrounding card", bg);
    check(/Step 2 of 5/.test(await steps(page)), "unconfirmed firmware report: camera path not inferred", await steps(page));
    check(await page.locator(".ref-nodeanchor__more").evaluate((d) => !d.open), "Identity details collapsed");
    await shot(page, "meet-camera-unconfirmed-390-light");
    await tap(page.locator(".ref-nodeanchor__more > summary"));
    await settle(page);
    const det = await text(page.locator(".ref-nodeanchor__more"));
    check(/How to check your board/.test(det) && /it should read “ESP32-CAM AI-Thinker”/.test(det) && /doesn't identify it/.test(det), "identification guidance before confirmation; art never identifies", det.slice(0, 160));
    check(/Reported by the node's firmware/.test(det) && /Installation Not installed during this setup/.test(det) && /Your confirmation Not confirmed yet/.test(det), "firmware report, installation and confirmation kept apart");
    await shot(page, "meet-camera-details-390-light");
    await tap(page.locator(".ref-nodeanchor__more > summary"));
    await settle(page);
    const nameTop = async () => Math.round((await page.locator(".ref-nodeanchor__name").boundingBox()).y + await page.evaluate(() => window.scrollY));
    const before = await nameTop();
    check(await ask(page).evaluate((e) => parseFloat(getComputedStyle(e).transitionDuration) > 0), "collapse is a transition (motion allowed)");
    await btn(page, "Yes, it matches").click();
    await settle(page, 500);
    check(await status(page) === "Board confirmed" && await page.locator('.ref-idstatus[data-identity="confirmed"] svg').count() === 1, "compact check and Board confirmed", await status(page));
    check(await ask(page).getAttribute("data-open") === "false" && !(await q.isVisible()) && !(await visibleBtn(page, "Yes, it matches")) && !(await visibleBtn(page, "Different board")), "question and both answers removed");
    check(await ask(page).evaluate((e) => e.inert && Math.round(e.getBoundingClientRect().height) === 0), "collapsed to nothing and inert");
    check(await visibleBtn(page, "Change board") && await focused(page) === "Change board", "secondary Change board, focus kept there", await focused(page));
    check(await nameTop() === before, "anchor stays in place (no layout jump above the question)");
    check(/Step 2 of 4 · Meet your node/.test(await steps(page)), "established camera-only path: Step 2 of 4", await steps(page));
    await shot(page, "meet-camera-confirmed-390-light");
    await garden(page);
    await tap(btn(page, "Set up the camera"));
    await settle(page);
    check(await h1(page) === "Watch your garden grow." && /Step 3 of 4/.test(await steps(page)), "camera progression continues");
    await page.context().close();
  });

  /* §4 Different board / Change board: shared board grid and Board Focus; correction. */
  await guarded("camera-correct", async () => {
    const page = await open({ size: 390 });
    await toMeet(page, "C4B7E2");
    await btn(page, "Different board").click();
    await settle(page);
    check(await focused(page) === "Which board is it?" && await page.locator(".ref-boardpick .ref-boardgrid .ref-boardtile").count() >= 4, "illustrative board grid, focus on its question");
    check(await page.locator(".ref-boardpick select, .ref-boardpick [type=radio]").count() === 0, "no technical selection form");
    check(await btn(page, /Choose what to measure|Set up the camera/).isDisabled(), "no continuing in the middle of a board choice");
    await shot(page, "meet-board-grid-390-light");
    await tile(page, "bp_devkit38").click();
    await settle(page);
    check(await model(page) === "ESP32 DevKit · 38-pin" && await status(page) === "Your choice · not confirmed yet", "Board Focus in the anchor: the chosen board, unconfirmed", [await model(page), await status(page)]);
    check(await focused(page) === "Does this match your board?" && await page.locator(".ref-boardpick .ref-cues li").count() >= 2 && await page.locator(".ref-boardpick .ref-help").count() === 1, "Board Focus cues and identification help reused");
    await shot(page, "meet-board-focus-390-light");
    await btn(page, "Different board").click();
    await settle(page);
    check(await focused(page) === "Which board is it?", "back to the grid");
    await tile(page, "bp_devkit38").click();
    await settle(page);
    await btn(page, "Yes, it matches").click();
    await settle(page, 500);
    check(await status(page) === "Board confirmed" && await model(page) === "ESP32 DevKit · 38-pin" && /PUT \/api\/nodes\/C4B7E2\/board-identity \{bp_devkit38\}/.test(await trace(page)), "a different board confirmed by the person, recorded on the hub");
    check(/Step 2 of 5/.test(await steps(page)) && await visibleBtn(page, "Choose what to measure"), "a sensor board: the sensor journey");
    await shot(page, "meet-board-changed-390-light");
    await btn(page, "Change board").click();
    await settle(page);
    await btn(page, "Cancel").click();
    await settle(page);
    check(await status(page) === "Board confirmed" && await model(page) === "ESP32 DevKit · 38-pin" && await focused(page) === "Change board", "cancel keeps the confirmed board");
    await btn(page, "Change board").click();
    await settle(page);
    await tile(page, "bp_esp32cam").click();
    await settle(page);
    await btn(page, "Yes, it matches").click();
    await settle(page, 500);
    check(await model(page) === "ESP32-CAM · AI-Thinker" && /Step 2 of 4/.test(await steps(page)) && await visibleBtn(page, "Set up the camera"), "corrected back to the camera: four steps, camera continuation");
    await page.context().close();
  });

  /* §5 Sensor Node: same presentation; five steps. */
  await guarded("sensor", async () => {
    const page = await open({ hw: "identical" });
    await toMeet(page, "90A1C4");
    check(await model(page) === "ESP32 DevKit · 30-pin" && await status(page) === "Reported by your node" && await visibleBtn(page, "Yes, it matches"), "sensor node: the same anchor confirmation");
    check(/Step 2 of 5/.test(await steps(page)), "five steps before");
    await shot(page, "meet-sensor-unconfirmed-390-light");
    await btn(page, "Yes, it matches").click();
    await settle(page, 500);
    check(await status(page) === "Board confirmed" && /Step 2 of 5/.test(await steps(page)), "five steps after: the sensor journey is unchanged");
    await garden(page);
    await tap(btn(page, "Choose what to measure"));
    await settle(page);
    check(await h1(page) === "What do you want to measure?", "sensor progression continues", await h1(page));
    await page.context().close();
  });

  /* §5 Previously verified installation: no redundant confirmation. */
  await guarded("verified-install", async () => {
    const page = await open({ hw: "hub_usb" });
    await verifiedInstallToMeet(page);
    check(await h1(page) === "Meet your node." && await status(page) === "Board confirmed" && !(await page.getByRole("heading", { name: "Does this match your board?" }).isVisible()), "verified install: confirmed, not asked again");
    check(await visibleBtn(page, "Change board") && await model(page) === "ESP32 DevKit · 30-pin", "Change board still available");
    await tap(page.locator(".ref-nodeanchor__more > summary"));
    await settle(page);
    const det = await text(page.locator(".ref-nodeanchor__more"));
    check(/Your confirmation Confirmed when NodeGarden was installed on it/.test(det) && /The hub read its MAC address/.test(det), "install provenance under Identity details");
    await shot(page, "meet-verified-install-390-light");
    await page.context().close();
  });

  /* §5 Unknown board: selection and confirmation path. */
  await guarded("unknown", async () => {
    const page = await open({ hw: "unknown_board" });
    await toMeet(page, "6E3B91");
    check(await model(page) === "Board unknown" && await status(page) === "Not reported by your node" && await page.getByRole("heading", { name: "Which board is this node?" }).isVisible(), "unknown: the board grid, nothing guessed");
    check(await page.locator(".ref-boardask").count() === 0 && await btn(page, "Choose what to measure").isDisabled(), "no confirmation question, no continuing");
    await shot(page, "meet-unknown-390-light");
    await tile(page, "bp_devkit30").click();
    await settle(page);
    await btn(page, "Yes, it matches").click();
    await settle(page, 500);
    check(await status(page) === "Board confirmed" && await model(page) === "ESP32 DevKit · 30-pin", "chosen and confirmed");
    await page.context().close();
  });

  /* Keyboard: native buttons, focus follows each replaced control. */
  await guarded("keyboard", async () => {
    const page = await open({ size: 1440 });
    await toMeet(page, "C4B7E2");
    await page.locator(".ref-nodeanchor__name").click();
    let reached = false;
    for (let i = 0; i < 12 && !reached; i += 1) { await page.keyboard.press("Tab"); reached = await focused(page) === "Different board"; }
    check(reached, "answers reachable by Tab");
    await page.keyboard.press("Enter");
    await settle(page);
    check(await focused(page) === "Which board is it?", "Enter opens the grid; focus on its question");
    await page.keyboard.press("Tab");
    check(/ESP32 DevKit/.test(await focused(page)), "Tab reaches the first board", await focused(page));
    await page.keyboard.press("Tab");
    await page.keyboard.press("Tab");
    check(/ESP32-CAM/.test(await focused(page)), "third board", await focused(page));
    await page.keyboard.press("Enter");
    await settle(page);
    check(await focused(page) === "Does this match your board?", "Enter opens Board Focus");
    let yes = false;
    for (let i = 0; i < 8 && !yes; i += 1) { await page.keyboard.press("Tab"); yes = await focused(page) === "Yes, it matches"; }
    await page.keyboard.press("Space");
    await settle(page, 500);
    check(yes && await status(page) === "Board confirmed" && await focused(page) === "Change board", "Space confirms; focus on Change board");
    const ring = await page.evaluate(() => getComputedStyle(document.activeElement).outlineStyle);
    check(ring !== "none", "visible focus indication", ring);
    await page.context().close();
  });

  /* Reduced motion: no collapse transition, no check animation. */
  await guarded("reduced", async () => {
    const page = await open({ reduced: true });
    await toMeet(page, "C4B7E2");
    check(await ask(page).evaluate((e) => parseFloat(getComputedStyle(e).transitionDuration) === 0), "no collapse transition");
    await btn(page, "Yes, it matches").click();
    await page.waitForTimeout(30);
    check(await ask(page).evaluate((e) => Math.round(e.getBoundingClientRect().height) === 0 && getComputedStyle(e).visibility === "hidden"), "collapsed at once");
    check(await page.locator(".ref-idstatus").evaluate((e) => getComputedStyle(e).animationName === "none"), "no confirmation animation");
    await page.context().close();
  });

  /* Composition: phone and desktop, both themes. */
  for (const [size, theme] of [[320, "light"], [320, "dark"], [390, "dark"], [1440, "light"], [1440, "dark"]]) {
    await guarded(`visual-${size}-${theme}`, async () => {
      const tag = `${size}-${theme}`;
      const page = await open({ size, theme });
      await toMeet(page, "C4B7E2");
      const fit = await page.locator(".ref-boardask__actions .ngds-button").evaluateAll((b) => b.every((x) => x.scrollWidth <= x.clientWidth + 1));
      const yes = await btn(page, "Yes, it matches").boundingBox();
      const diff = await btn(page, "Different board").boundingBox();
      // Side by side where both fit on one line; stacked on the narrowest phones.
      const oneLine = await page.locator(".ref-boardask__actions .ngds-button").evaluateAll((b) => b.every((x) => x.getBoundingClientRect().height <= parseFloat(getComputedStyle(x).minHeight) + 1));
      const layout = !!yes && !!diff && (size === 320 ? diff.y > yes.y && Math.abs(yes.width - diff.width) < 2 : Math.abs(yes.y - diff.y) < 2);
      const flow = { overflow: await noOverflow(page), fit, oneLine, layout };
      await shot(page, `meet-camera-unconfirmed-${tag}`);
      await tap(btn(page, "Yes, it matches"));
      await settle(page, 500);
      flow.confirmed = await status(page);
      flow.after = await noOverflow(page);
      await shot(page, `meet-camera-confirmed-${tag}`);
      check(Object.values(flow).every((v) => v === true || v === "Board confirmed"), `${tag}: no overflow; answers fit (side by side, stacked at 320); confirmed state`, flow);
      await page.context().close();
    });
  }

  await guarded("runtime", async () => {
    check(errors.length === 0, "no page errors", errors.slice(0, 3));
  });
}

results.passed = results.checks.filter((c) => c.ok).length;
results.total = results.checks.length;
await writeFile(path.join(outDir, `oe6-identity-${label}-results.json`), JSON.stringify(results, null, 2));
console.log(`${label}: ${results.passed}/${results.total}`);
for (const f of results.failures) console.log("FAIL", f);
await browser.close();
server.close();
