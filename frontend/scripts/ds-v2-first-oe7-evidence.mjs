/**
 * P3-OE7 Living Apply & Recovery (2026-12-12): focused visual and
 * functional evidence for every principal Living Apply presentation in
 * the shared completion composition (working, automatic retry, unknown
 * outcome, rejection, expiry and the other qualified states), the
 * transition into the accepted success, safe recovery without duplicate
 * submissions, simulated reload and historical evidence, the revised
 * Reference Controls (setup outcome, stepping, fresh setup) and data
 * events after a successful setup. NOT a CI test and not an exhaustive
 * campaign; presentation semantics are pinned by
 * scripts/test-ds-v2-first-oe3.mjs (group L) and the operation model by
 * the pinned P3 contracts. Earlier runners stay as the record of their
 * builds.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe7-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * "before" (the OE6 identity-polish build) captures the earlier
 * presentations; "after" captures and runs the checks.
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

const view = (page) => page.locator(".ref-apply").first().getAttribute("data-view");
const tone = (page) => page.locator(".ref-done").first().getAttribute("data-tone");
const statusText = async (page) => text(page.locator(".ref-done__status"));
const guide = async (page) => (await page.locator(".ref-done__readings").count()) ? text(page.locator(".ref-done__readings")) : "";
const actionNames = (page) => page.locator(".ref-done__actions .ngds-button").evaluateAll((b) => b.map((x) => x.textContent.trim()));
/** The board's box within the product workspace (the reference band above it grows a row once a node is provisioned). */
const heroBox = (page) => page.locator(".ref-done__hero").evaluate((e) => { const b = e.getBoundingClientRect(); const top = document.querySelector(".ngds-shell__brand, header")?.getBoundingClientRect().top ?? 0; return { x: Math.round(b.x), w: Math.round(b.width), y: Math.round(b.top - top) }; });
const opLine = async (page) => { await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; }); const t = await text(page.locator(".ref-band__opline")); await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; }); return t; };
async function untilView(page, kinds, paced, max = 12) {
  for (let i = 0; i < max && !kinds.includes(await view(page)); i += 1) { if (paced) await nextHub(page); else await page.waitForTimeout(500); }
  await settle(page, 250);
  return view(page);
}
/** Camera node (already running) to its Review, on the accepted screens. */
async function cameraToReview(page) {
  await page.locator('.ref-conn[data-path="running"] .ref-conn__card').click();
  await settle(page, 500);
  await tap(page.locator('.ref-nodecard[data-node="C4B7E2"] .ref-nodecard__card'));
  await settle(page, 500);
  await tap(btn(page, "Yes, it matches"));
  await settle(page);
  if (await page.getByLabel("Name your garden").count()) { await page.getByLabel("Name your garden").fill("Terrace Garden"); await tap(btn(page, "Create garden")); await settle(page); }
  await tap(btn(page, "Set up the camera"));
  await settle(page);
  await tap(btn(page, "Continue to review"));
  await settle(page, 500);
}
const NO_PROGRESS = /\d+\s?%|\bETA\b|seconds? left|minutes? left|almost done/;

if (!after) {
  /* ---------------- before: the OE6 identity-polish build, captures only ---------------- */
  for (const [apply, kind] of [["delayed", "working"], ["auto_retry", "retrying"], ["response_lost", "unknown"], ["rejected", "rejected"], ["expired", "expired"]]) {
    await guarded(`before-${apply}`, async () => {
      const page = await open({ apply, pace: "step" });
      await cameraToReview(page);
      await submit(page);
      for (let i = 0; i < 8 && (await page.locator(`.ref-apply[data-view="${kind}"]`).count()) === 0; i += 1) await nextHub(page);
      await settle(page, 400);
      await shot(page, `apply-${kind}-390-light`);
      await page.context().close();
    });
  }
} else {
  /* §2–§4 Working, then the accepted success; continuity; first data after setup. */
  await guarded("working-success", async () => {
    const page = await open({ hw: "hub_usb", apply: "delayed", pace: "step" });
    await toReview(page, true);
    await submit(page);
    check(await view(page) === "working" && await h1(page) === "Bringing your node to life." && await tone(page) === "working", "working: headline and calm blue operation tone", await h1(page));
    check(await statusText(page) === "Setting up" && /Your setup is in progress\./.test(await guide(page)) && await page.locator(".ref-done__symbol[data-symbol='working']").count() === 1, "working: status, guidance, operation symbol");
    const doneText = await text(page.locator(".ref-done"));
    check(!NO_PROGRESS.test(doneText) && (await actionNames(page)).length === 0, "no percentage, ETA or artificial progress; no competing action", doneText.match(NO_PROGRESS)?.[0]);
    check(await page.locator(".ref-done__leave").count() === 1, "may leave: a persistent hub command exists");
    check(await page.locator(".ref-done__aura--working").evaluate((e) => getComputedStyle(e).animationName) === "ngds-breathe", "breathing aura while working");
    check(/Delayed confirmation · hub response 1 of 5/.test(await opLine(page)), "reference band names this setup's own outcome and response", await opLine(page));
    const working = await heroBox(page);
    await shot(page, "apply-working-390-light");
    const kind = await untilView(page, ["succeeded"], true);
    const done = await heroBox(page);
    check(kind === "succeeded" && await h1(page) === "You did it." && await page.locator(".ref-done").getAttribute("data-entry") === "transition", "qualified success: the accepted completion, handed over from working");
    check(Math.abs(done.x - working.x) <= 1 && Math.abs(done.w - working.w) <= 1 && Math.abs(done.y - working.y) <= 1, "the board keeps its size and place from working to success", { working, done });
    check(await posts(page) === 1, "one submission");
    await shot(page, "apply-succeeded-390-light");
    await event(page, "Event: sensor error");
    check(await h1(page) === "You did it." && /sensor problem/.test(await guide(page)) && await view(page) === "succeeded", "a later sensor error doesn't turn the confirmed setup into a failure", await guide(page));
    await event(page, "Event: sensor reading");
    check(/first readings have arrived/.test(await guide(page)), "a sensor reading reaches the completion's first-data line", await guide(page));
    await page.context().close();
  });

  /* Automatic retry: blue, no terminal claim, no interaction. */
  await guarded("retry", async () => {
    const page = await open({ apply: "auto_retry", pace: "step", theme: "dark" });
    await cameraToReview(page);
    await submit(page);
    const kind = await untilView(page, ["retrying"], true);
    check(kind === "retrying" && await h1(page) === "Taking a little longer." && await tone(page) === "working", "retry: headline, blue operation tone", await h1(page));
    check(await statusText(page) === "Retrying automatically" && /trying again automatically/.test(await guide(page)) && (await actionNames(page)).length === 0, "trying again automatically; no Retry button");
    check(!/failed|unsuccessful|sorted/i.test(await text(page.locator(".ref-done__identity"))), "no terminal failure implied");
    await shot(page, "apply-retrying-390-dark");
    check(await untilView(page, ["succeeded"], true) === "succeeded" && await posts(page) === 1, "then confirmed, one submission");
    await page.context().close();
  });

  /* Lost response: unknown until reconciled with the existing attempt; nothing sent twice. */
  await guarded("unknown-lost", async () => {
    const page = await open({ apply: "response_lost", pace: "step" });
    await cameraToReview(page);
    await submit(page);
    check(await view(page) === "unknown" && await h1(page) === "Let's check on your node." && await tone(page) === "checking", "lost response: checking, not success or failure", await h1(page));
    check(/got lost/.test(await text(page.locator(".ref-title__lead"))) && await statusText(page) === "Checking status" && /Nothing will be sent again/.test(await guide(page)), "what is unknown and what is checked");
    check((await actionNames(page)).length === 0 && await page.locator(".ref-done__symbol[data-symbol='checking']").count() === 1, "no resend or retry action; checking symbol");
    await shot(page, "apply-unknown-390-light");
    await nextHub(page);
    await settle(page);
    check(/reconciled=1/.test(await page.evaluate(() => location.hash)), "reconciled against the existing attempt");
    check(await untilView(page, ["succeeded"], true) === "succeeded" && await posts(page) === 1 && /Nothing was sent twice/.test(await body(page)), "success, one submission, said so");
    await page.context().close();
  });

  /* Hub unreachable during the setup. */
  await guarded("unknown-hub", async () => {
    const page = await open({ apply: "delayed", pace: "step" });
    await cameraToReview(page);
    await submit(page);
    await page.locator(".ref-band__receipt").getByRole("button", { name: "Disconnect hub" }).click();
    await settle(page);
    check(await view(page) === "unknown" && await statusText(page) === "Waiting for your hub" && /isn't reachable/.test(await body(page)), "hub unreachable: waiting, nothing claimed");
    await shot(page, "apply-unknown-hub-390-light");
    await page.locator(".ref-band__receipt").getByRole("button", { name: "Reconnect hub" }).click();
    await settle(page);
    check(await view(page) === "working", "reconnected: back to working on the same setup");
    await page.context().close();
  });

  /* Simulated reload: stale evidence is historical, success is never replayed. */
  await guarded("reload-historical", async () => {
    const page = await open({ apply: "reload_stale", pace: "step" });
    await cameraToReview(page);
    await submit(page);
    await nextHub(page);
    await page.locator(".ref-band__receipt").getByRole("button", { name: "Simulate reload" }).click();
    await settle(page);
    check(await view(page) === "unknown" && /reloaded/.test(await body(page)), "after reload: checking, the cached read isn't current");
    await tap(page.locator(".ref-done__tech > summary"));
    await settle(page);
    const tech = await text(page.locator(".ref-done__techbody"));
    check(/Delivery \(historical\)/.test(tech) && /Config state \(historical\)/.test(tech), "historical information under Technical details, marked historical", tech.slice(0, 160));
    await shot(page, "apply-reload-historical-390-light");
    check(await untilView(page, ["succeeded"], true) === "succeeded", "fresh evidence: success");
    await page.locator(".ref-band__receipt").getByRole("button", { name: "Simulate reload" }).click();
    await settle(page);
    check(await view(page) === "unknown", "reloaded after success: stale cached success isn't shown as current");
    await nextHub(page);
    await settle(page);
    check(await view(page) === "succeeded" && await page.locator(".ref-done").getAttribute("data-entry") === "settled", "re-confirmed: settled, completion not replayed");
    check(await posts(page) === 1, "still one submission");
    await page.context().close();
  });

  /* Terminal rejection (sensor node): reason in words, the concrete next actions, no generic Retry. */
  await guarded("rejected-sensor", async () => {
    const page = await open({ hw: "hub_usb", apply: "rejected" });
    await toReview(page);
    await submit(page);
    check(await untilView(page, ["rejected"], false) === "rejected" && await h1(page) === "Let's get this sorted." && await tone(page) === "attention", "rejection: headline, restrained attention tone");
    check(/couldn't apply these settings/.test(await text(page.locator(".ref-title__lead"))) && await statusText(page) === "Setup unsuccessful", "lead and status");
    check(/It couldn't start the air climate sensor \(1\)\. Check its wiring/.test(await guide(page)), "the node's reason in understandable words", await guide(page));
    const names = await actionNames(page);
    check(names.join("|") === "Review settings|Check the wiring" && !names.some((n) => /^(Retry|Try again)$/.test(n)), "concrete next actions, no generic Retry", names);
    check((await fullWidth(btn(page, "Review settings"))).ok, "full-width primary");
    await tap(page.locator(".ref-done__tech > summary"));
    await settle(page);
    check(/sensor_init_failed: air_bme280_compatible#1/.test(await text(page.locator(".ref-done__techbody"))), "raw reason kept under Technical details");
    await tap(page.locator(".ref-done__tech > summary"));
    await shot(page, "apply-rejected-390-light");
    await tap(btn(page, "Review settings"));
    await settle(page, 400);
    check(/#\/setup\/review/.test(await page.evaluate(() => location.hash)) && await posts(page) === 1, "Review settings opens Review; nothing was resent");
    await page.context().close();
  });

  /* Wiring plan changed before Apply (sensor path only: the hub recomputes the plan): nothing sent, the concrete next step. */
  await guarded("plan-changed", async () => {
    const page = await open({ hw: "hub_usb", apply: "plan_changed" });
    await toReview(page);
    await submit(page);
    check(await untilView(page, ["plan_changed"], false) === "plan_changed" && await h1(page) === "Your wiring plan changed." && await statusText(page) === "Nothing sent" && await tone(page) === "attention", "plan changed: headline, status, attention tone", [await h1(page), await statusText(page)]);
    const names = await actionNames(page);
    check(names.join("|") === "Review the updated wiring" && !names.some((n) => /^(Retry|Try again)$/.test(n)), "plan changed: the updated wiring, no generic Retry", names);
    check(await posts(page) === 1 && await noOverflow(page), "one submission, no overflow");
    await shot(page, "apply-plan_changed-390-light");
    await page.context().close();
  });

  /* Rejection on a camera node: no sensor claimed. Expiry, and every other qualified terminal state. */
  const terminal = [
    ["rejected", "rejected", "Let's get this sorted.", "Setup unsuccessful", "attention", ["Review settings"]],
    ["expired", "expired", "Your node didn't answer.", "No answer from your node", "attention", ["Set up again"]],
    ["unsupported", "unsupported", "This node needs a firmware update.", "Firmware update needed", "attention", ["Back to home"]],
    ["superseded", "superseded", "A newer setup took over.", "Replaced by a newer setup", "neutral", ["See your gardens"]],
    ["generation_changed", "generation_changed", "Your node started over.", "Registered again", "attention", ["Find the node again"]],
    ["failed_before_command", "failed_before_command", "Let's get this sorted.", "Not started", "attention", ["Review settings"]],
  ];
  for (const [apply, kind, head, st, tn, acts] of terminal) {
    await guarded(`terminal-${apply}`, async () => {
      const page = await open({ apply });
      await cameraToReview(page);
      await submit(page);
      const got = await untilView(page, [kind], false);
      const names = await actionNames(page);
      check(got === kind && await h1(page) === head && await statusText(page) === st && await tone(page) === tn, `${apply}: headline, status and tone`, [got, await h1(page), await statusText(page), await tone(page)]);
      check(names.join("|") === acts.join("|") && !names.some((n) => /^(Retry|Try again)$/.test(n)), `${apply}: the allowed action only`, names);
      if (apply === "rejected") check(/Review your settings before trying again/.test(await guide(page)) && !/sensor/.test(await guide(page)), "camera rejection: no sensor claimed", await guide(page));
      check(await noOverflow(page) && await posts(page) <= 1, `${apply}: no overflow, no resubmission`);
      if (["expired", "superseded", "unsupported", "generation_changed", "failed_before_command"].includes(apply)) await shot(page, `apply-${apply}-390-light`);
      await page.context().close();
    });
  }

  /* Reference Controls: outcome of the next setup, stepping, fresh setup; a running setup is never switched. */
  await guarded("controls", async () => {
    const page = await open({ apply: "delayed", pace: "step" });
    await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
    check(await page.locator("[data-setup-outcome] legend").innerText() === "Setup outcome" && await page.getByLabel("Outcome of the next setup").isVisible() && /No setup sent yet/.test(await text(page.locator(".ref-band__opline"))), "a labelled setup-outcome section");
    await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; });
    await cameraToReview(page);
    await submit(page);
    await bandSelect(page, "Outcome of the next setup", "rejected");
    check(/Delayed confirmation · hub response 1 of 5/.test(await opLine(page)) && await view(page) === "working", "changing the outcome doesn't switch the running setup", await opLine(page));
    await nextHub(page);
    check(/hub response 2 of 5/.test(await opLine(page)), "one step = one hub response");
    check(await untilView(page, ["succeeded"], true) === "succeeded" && await posts(page) === 1, "the running setup ends with its own outcome");
    check(/apply=rejected/.test(await page.evaluate(() => location.search)), "the selected outcome is in the URL");
    await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
    await page.getByRole("button", { name: "Start a fresh setup with this outcome" }).click();
    await settle(page, 400);
    check(/#\/start/.test(await page.evaluate(() => location.hash)) && /No setup sent yet/.test(await text(page.locator(".ref-band__opline"))), "fresh setup: explicit, new fixture hub, from the start");
    await shot(page, "controls-open-390-light");
    await page.locator(".ref-band__controls").evaluate((d) => { d.open = false; });
    await cameraToReview(page);
    await submit(page);
    check(await untilView(page, ["rejected"], true) === "rejected" && /Rejected by the node/.test(await opLine(page)), "the next setup meets the selected outcome");
    await page.context().close();
  });

  /* Keyboard: focus follows the state change; actions reachable. */
  await guarded("keyboard", async () => {
    const page = await open({ size: 1440, apply: "rejected", pace: "step" });
    await cameraToReview(page);
    await submit(page);
    await untilView(page, ["rejected"], true);
    check(await page.evaluate(() => document.activeElement?.id) === "page-title", "the new state's heading has focus (announced politely)");
    let hit = false;
    for (let i = 0; i < 4 && !hit; i += 1) { await page.keyboard.press("Tab"); hit = await page.evaluate(() => document.activeElement?.textContent?.trim()) === "Review settings"; }
    check(hit, "Tab reaches Review settings");
    await page.keyboard.press("Enter");
    await settle(page, 400);
    check(/#\/setup\/review/.test(await page.evaluate(() => location.hash)), "Enter opens Review");
    await page.context().close();
  });

  /* Reduced motion. */
  await guarded("reduced", async () => {
    const page = await open({ apply: "delayed", pace: "step", reduced: true });
    await cameraToReview(page);
    await submit(page);
    check(await page.locator(".ref-done__aura--working").evaluate((e) => getComputedStyle(e).animationName) === "none" && await page.locator(".ref-done__spin").evaluate((e) => getComputedStyle(e).animationName) === "none", "no breathing aura, no spinning symbol");
    await untilView(page, ["succeeded"], true);
    check(await page.locator(".ref-done__check").evaluate((e) => getComputedStyle(e).animationName) === "none", "success settles without animation");
    await page.context().close();
  });

  /* Composition: phone and desktop, both themes. */
  for (const [size, theme] of [[320, "light"], [320, "dark"], [390, "dark"], [1440, "light"], [1440, "dark"]]) {
    await guarded(`visual-${size}-${theme}`, async () => {
      const tag = `${size}-${theme}`;
      const page = await open({ size, theme, apply: "rejected", pace: "step" });
      await cameraToReview(page);
      await submit(page);
      const flow = { working: await noOverflow(page) };
      const w = await heroBox(page);
      await shot(page, `apply-working-${tag}`);
      await untilView(page, ["rejected"], true);
      const r = await heroBox(page);
      flow.rejected = await noOverflow(page);
      flow.sameHero = Math.abs(w.w - r.w) <= 1 && Math.abs(w.x - r.x) <= 1 && Math.abs(w.y - r.y) <= 1;
      flow.primary = (await fullWidth(btn(page, "Review settings"))).ok;
      if (size !== 1440) flow.dock = (await clearOfDock(page, btn(page, "Review settings"))).ok;
      await shot(page, `apply-rejected-${tag}`);
      check(Object.values(flow).every(Boolean), `${tag}: no overflow; same hero from working to rejection; full-width primary`, flow);
      await page.context().close();
    });
  }

  await guarded("runtime", async () => {
    check(errors.length === 0, "no page errors", errors.slice(0, 3));
  });
}

results.passed = results.checks.filter((c) => c.ok).length;
results.total = results.checks.length;
await writeFile(path.join(outDir, `oe7-${label}-results.json`), JSON.stringify(results, null, 2));
console.log(`${label}: ${results.passed}/${results.total}`);
for (const f of results.failures) console.log("FAIL", f);
await browser.close();
server.close();
