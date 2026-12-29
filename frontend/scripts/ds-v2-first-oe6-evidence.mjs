/**
 * P3-OE6 Camera Experience (2026-12-12): focused visual and functional
 * evidence for the camera-only journey: Camera setup, Camera Review,
 * Camera Completion, the optional positioning workspace (simulated
 * preview) and the First Snapshot notification. NOT a CI test and not an
 * exhaustive campaign; model semantics are pinned by
 * scripts/test-ds-v2-first-oe3.mjs (group J) and the R1/R2/final
 * contracts. Earlier runners stay as the record of their builds.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe6-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * "before" (the OE5 build) only captures the camera screens that existed;
 * "after" captures and runs the checks. Scope: Chromium, fixture hub,
 * synthetic interaction, deviceScaleFactor 1. The preview is a fixture:
 * no node, stream or network is involved, and nothing here concerns real
 * hardware.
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

/** The accepted shared steps up to Meet, on the already-running ESP32-CAM. Returns the progress seen at Meet. */
async function toMeet(page) {
  await page.locator('.ref-conn[data-path="running"] .ref-conn__card').click();
  await settle(page, 500);
  await tap(page.locator('.ref-nodecard[data-node="C4B7E2"] .ref-nodecard__card'));
  await settle(page, 500);
  const unconfirmed = await steps(page);
  await tap(btn(page, "Yes, that's my board"));
  await settle(page);
  const confirmed = await steps(page);
  if (await page.getByLabel("Name your garden").count()) { await page.getByLabel("Name your garden").fill("Terrace Garden"); await tap(btn(page, "Create garden")); await settle(page); }
  return { unconfirmed, confirmed };
}
async function toCamera(page) { const m = await toMeet(page); await tap(btn(page, "Set up the camera")); await settle(page); return m; }
async function toCompletion(page) {
  await toCamera(page);
  await tap(btn(page, "Continue to review"));
  await settle(page, 500);
  await submit(page);
  await untilDone(page);
}
async function startPreview(page) {
  await tap(btn(page, "Start preview"));
  await page.locator(".ref-view__stage[data-session]:not([data-session='starting']):not([data-session='idle'])").waitFor({ timeout: 6000 });
  await settle(page, 200);
}
const viewEntry = (page) => page.locator("a.ref-done__view");

if (!after) {
  /* ---------------- before: the OE5 build, captures only ---------------- */
  for (const [size, theme] of [[390, "light"], [1440, "dark"]]) {
    await guarded(`before-${size}-${theme}`, async () => {
      const tag = `${size}-${theme}`;
      const page = await open({ size, theme });
      await toCamera(page);
      await shot(page, `camera-setup-${tag}`);
      await tap(btn(page, "Continue to review"));
      await settle(page, 500);
      await shot(page, `camera-review-${tag}`);
      await submit(page);
      await untilDone(page);
      await settle(page, 700);
      await shot(page, `camera-completion-${tag}`);
      await tap(btn(page, "Go to my garden"));
      await settle(page, 500);
      await event(page, "Event: snapshot stored");
      await toast(page).waitFor({ timeout: 3000 });
      await settle(page, 400);
      await shot(page, `camera-reward-${tag}`, false);
      await page.context().close();
    });
  }
} else {
  /* §3–§5 Camera-only path, steps, setup, shared settings, Review, one submission. */
  await guarded("camera-path", async () => {
    const page = await open({ size: 390 });
    const m = await toCamera(page);
    check(/of 5/.test(m.unconfirmed) && /Step 2 of 4/.test(m.confirmed), "progress: four steps once the confirmed camera board establishes the path", m);
    check(await h1(page) === "Watch your garden grow." && /Step 3 of 4 · Camera/.test(await steps(page)), "camera setup: headline, step 3 of 4", await h1(page));
    const ids = await stepIds(page);
    check(ids.join("|") === "Find your node|Meet your node|Camera|Review", "no sensor selection or wiring modules", ids);
    const caps = await text(page.locator(".ref-cam__caps"));
    check(/Automatic snapshots Every 15 minutes · 800 × 600/.test(caps) && /Live view When you open it · 640 × 480/.test(caps) && /Stored on your hub/.test(caps), "actual defaults: 15 min SVGA snapshots, VGA live on demand, hub storage", caps);
    const all = await text(page.locator(".ref-cam"));
    check(!/What it will do|Set up, then working/.test(all) && !/fps|frames per second|SD card|compression/i.test(all), "verbose blocks gone; no unsupported promises");
    check(/Camera started · OV2640, reported by your node/.test(all), "runtime stated as the node's report, not a verification");
    check(await page.locator(".ref-cam__adjust").evaluate((d) => !d.open) && !(await page.getByLabel("Snapshot interval").isVisible()), "settings optional and collapsed");
    const fw = await fullWidth(btn(page, "Continue to review"));
    const dock = await clearOfDock(page, btn(page, "Continue to review"));
    check(fw.ok && dock.ok && await noOverflow(page), "full-width continue, clear of the dock, no overflow", { fw, dock });
    await shot(page, "camera-setup-390-light");
    await tap(page.locator(".ref-cam__adjust > summary"));
    await settle(page);
    const opts = async (label) => page.getByLabel(label, { exact: true }).locator("option").evaluateAll((o) => o.map((x) => x.value));
    const choices = { interval: await opts("Snapshot interval"), snapshot: await opts("Snapshot size"), live: await opts("Live view size") };
    check(choices.interval.join() === "300,600,900,1800,3600" && choices.snapshot.join() === "svga,vga" && choices.live.join() === "vga,qvga", "only supported choices", choices);
    await page.getByLabel("Snapshot interval", { exact: true }).selectOption("1800");
    await page.getByLabel("Live view size", { exact: true }).selectOption("qvga");
    await settle(page);
    check(/Every 30 minutes · 800 × 600/.test(await text(page.locator(".ref-cam__caps"))) && /320 × 240/.test(await text(page.locator(".ref-cam__caps"))), "summary follows the edited settings");
    await shot(page, "camera-settings-390-light");
    await tap(btn(page, "Continue to review"));
    await settle(page, 500);
    check(await h1(page) === "Ready to grow." && /Step 4 of 4 · Review/.test(await steps(page)), "review: step 4 of 4");
    const rv = await text(page.locator(".ref-rv"));
    check(/Your camera/.test(rv) && /Snapshots 800 × 600/.test(rv) && /Live view On demand · 320 × 240/.test(rv) && /Capture frequency 30 minutes/.test(rv), "review: illustrated cards and capture frequency from the same draft", rv.slice(0, 260));
    check(await page.locator("#rv-freq, [data-wiring], #rv-measure").count() === 0 && !/Wiring completed|Reading frequency|Your measurements/.test(rv), "no sensor measurements, intervals or wiring claim");
    await tap(page.locator(".ref-freq__adjust > summary"));
    await settle(page);
    const same = { interval: await page.getByLabel("Snapshot interval", { exact: true }).inputValue(), live: await page.getByLabel("Live view size", { exact: true }).inputValue() };
    check(same.interval === "1800" && same.live === "qvga", "review edits the same authoritative draft", same);
    await page.getByLabel("Snapshot size", { exact: true }).selectOption("vga");
    await settle(page);
    await shot(page, "camera-review-settings-390-light");
    await tap(page.getByRole("link", { name: "Change camera" }));
    await settle(page);
    check(/Every 30 minutes · 640 × 480/.test(await text(page.locator(".ref-cam__caps"))), "a change in Review shows in Camera setup", await text(page.locator(".ref-cam__caps")));
    await tap(btn(page, "Continue to review"));
    await settle(page, 500);
    await page.locator(".ref-rv summary").filter({ hasText: "Technical details" }).first().click();
    await settle(page);
    const sent = await text(page.locator(".ref-rv .ref-pre"));
    check(/"snapshot_resolution": "vga"/.test(sent) && /"stream_resolution": "qvga"/.test(sent) && /"snapshot_interval": 1800/.test(sent) && /"storage_mode": "hub"/.test(sent), "what will be sent carries exactly the reviewed settings", sent);
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot(page, "camera-review-390-light");
    check(await fullWidth(btn(page, "Set up my node")).then((x) => x.ok) && await noOverflow(page), "review: full-width primary action, no overflow");
    await submit(page);
    await untilDone(page);
    check(await posts(page) === 1, "one configuration submission");
    await page.evaluate(() => { window.location.hash = "#/setup/review"; });
    await settle(page, 500);
    check(/This setup was already sent/.test(await body(page)) && await btn(page, "Set up my node").count() === 0 && await posts(page) === 1, "reopening Review follows the attempt; no duplicate");
    await page.context().close();
  });

  /* §6–§7 Camera Completion, optional positioning, release on every exit, skipping. */
  await guarded("completion-preview", async () => {
    const page = await open({ size: 390 });
    await toCompletion(page);
    const lead = await text(page.locator(".ref-done .ref-title__lead"));
    check(lead === "A new perspective on your garden." && /Camera Node/.test(await text(page.locator(".ref-done__identity"))) && /Setup complete/.test(await body(page)), "camera completion: the OE5 moment with the camera's own lead", lead);
    const entry = await text(viewEntry(page));
    check(/Find the perfect view Use a live preview to position your camera\./.test(entry) && await viewEntry(page).getAttribute("data-camera") === "ready", "optional positioning entry", entry);
    const order = await page.evaluate(() => [".ref-done__view", ".ref-done__actions"].map((s) => document.querySelector(s)?.getBoundingClientRect().top ?? -1));
    check(order[0] > 0 && order[0] < order[1] && await btn(page, "Go to my garden").count() === 1 && await btn(page, "Set up another node").count() === 1 && await page.locator(".ref-done__tech").count() === 1, "entry, then both continuation actions; technical details kept", order);
    check(await page.locator(".ref-done__readings").getAttribute("data-readings") === "snapshot_pending", "first snapshot expected, not claimed");
    const ws = await page.locator(".ngds-steps").count();
    check(ws === 0, "no wizard step added after Apply");
    await shot(page, "camera-completion-390-light");
    await tap(viewEntry(page));
    await settle(page, 400);
    check(await h1(page) === "Find the perfect view." && await page.locator(".ref-view__stage img").count() === 0 && await btn(page, "Start preview").count() === 1, "workspace: explicit start, nothing streaming yet");
    await settle(page, 1800);
    check(await page.locator(".ref-view__stage img").count() === 0 && await leases(page) === 0 && !/camera\/stream/.test(await trace(page)), "the preview never starts by itself");
    check(await btn(page, "Do this later").count() === 1 && await btn(page, "I'm happy with the view").count() === 0, "skipping always offered; approval after a preview");
    await shot(page, "preview-idle-390-light");
    const snapsBefore = await snapshotsIn(page);
    await tap(btn(page, "Start preview"));
    await settle(page, 200);
    check(await page.locator('.ref-view__stage[data-session="starting"]').count() === 1, "starting state while the hub answers");
    await page.locator(".ref-view__stage img").waitFor({ timeout: 5000 });
    await settle(page, 200);
    const alt = await page.locator(".ref-view__stage img").getAttribute("alt");
    check(/Simulated preview frame \(reference fixture\), not a live image/.test(alt) && /Simulated preview · reference/.test(await text(page.locator(".ref-view__stage"))), "simulated preview labelled as reference behaviour", alt);
    check(await leases(page) === 1 && /lease granted/.test(await trace(page)) && /Showing a simulated preview/.test(await page.locator("[data-preview-status]").textContent()), "one simulated lease; status announced politely");
    check(await btn(page, "I'm happy with the view").count() === 1 && await noOverflow(page), "approval offered once a preview showed");
    await shot(page, "preview-live-390-light");
    check(await snapshotsIn(page) === snapsBefore && await posts(page) === 1 && await toast(page).count() === 0, "a preview creates no snapshot, submission or reward");
    await tap(page.locator(".ref-view__back"));
    await settle(page, 500);
    check(await leases(page) === 0 && /lease released/.test(await trace(page)) && await page.locator('.ref-done[data-entry="settled"]').count() === 1, "Back releases the preview; completion settled, no replay");
    await tap(viewEntry(page));
    await settle(page, 300);
    await startPreview(page);
    await page.locator(".ngds-dock a").filter({ hasText: "Home" }).first().evaluate((a) => a.click());
    await settle(page, 500);
    check(await leases(page) === 0, "navigating away releases the preview");
    await page.evaluate(() => window.history.back());
    await settle(page, 500);
    if (await h1(page) !== "Find the perfect view.") { await page.evaluate(() => window.history.back()); await settle(page, 500); }
    await startPreview(page);
    await tap(btn(page, "Stop preview"));
    await settle(page, 300);
    check(await leases(page) === 0 && await page.locator(".ref-view__stage img").count() === 0 && await btn(page, "Start preview").count() === 1, "Stop releases the preview");
    await tap(btn(page, "Do this later"));
    await settle(page, 600);
    check(/#\/gardens\//.test(await page.evaluate(() => window.location.hash)) && await leases(page) === 0 && await page.getByText("Waiting for first snapshot").count() >= 1, "Do this later: on to the Garden, nothing blocked, still waiting for a stored snapshot");
    await event(page, "Event: capture ACK");
    check(await toast(page).count() === 0, "capture ACK: no notification");
    await event(page, "Event: snapshot stored");
    await toast(page).waitFor({ timeout: 3000 });
    const t = await text(toast(page));
    check(/Your first snapshot is in\./.test(t) && /Received from Camera Node\. Stored on your hub\./.test(t) && await toast(page).getAttribute("data-node") === "C4B7E2" && await toast(page).getAttribute("data-kind") === "snapshot", "stored snapshot: one notification attributed to the camera node", t);
    await settle(page, 400);
    await shot(page, "camera-reward-390-light", false);
    await page.context().close();
  });

  /* §7 Preview states from the fixture: busy, live failure, failed camera, offline, unknown, hub gone. */
  await guarded("preview-states", async () => {
    const page = await open({ size: 390, theme: "dark" });
    await toCompletion(page);
    await tap(viewEntry(page));
    await settle(page, 400);
    await bandSelect(page, "Camera", "busy");
    await startPreview(page);
    check(await page.locator('.ref-view__stage[data-session="busy"]').count() === 1 && /already open elsewhere/.test(await text(page.locator(".ref-view__stage"))) && await btn(page, "Try again").count() === 1 && await leases(page) === 0, "busy: calm, distinct, retryable, no lease");
    await shot(page, "preview-busy-390-dark");
    await bandSelect(page, "Camera", "stream_failed");
    await tap(btn(page, "Try again"));
    await page.locator('.ref-view__stage[data-session="failed"]').waitFor({ timeout: 5000 });
    check(/couldn't be opened/.test(await text(page.locator(".ref-view__stage"))) && /Your setup is fine/.test(await text(page.locator(".ref-view__stage"))) && /attempt 2/.test(await trace(page)), "live failure: explained, setup untouched, a retry is a new attempt");
    await shot(page, "preview-failed-390-dark");
    for (const [id, re] of [["failed", /camera sensor wasn't detected/], ["offline", /node isn't reachable/], ["unknown", /hasn't reported yet/]]) {
      await bandSelect(page, "Camera", id);
      const st = await text(page.locator(".ref-view__stage"));
      check(re.test(st) && await btn(page, "Start preview").count() === 0 && await page.locator(".ref-view__stage").getAttribute("data-session") === "idle", `${id}: explained, no start offered`, st);
      if (id === "failed") await shot(page, "preview-camera-failed-390-dark");
    }
    await bandSelect(page, "Camera", "ready");
    await startPreview(page);
    await btn(page, "Disconnect hub").click();
    await settle(page, 400);
    check(await page.locator(".ref-view__stage img").count() === 0 && /hub isn't reachable/.test(await text(page.locator(".ref-view__stage"))) && await leases(page) === 0, "hub gone under an open preview: stopped and released, explained");
    await btn(page, "Reconnect hub").click();
    await settle(page, 300);
    await bandSelect(page, "Camera", "failed");
    await tap(page.locator(".ref-view__back"));
    await settle(page, 500);
    check(/Setup complete/.test(await body(page)) && await viewEntry(page).getAttribute("data-camera") === "failed" && !/Use a live preview/.test(await text(viewEntry(page))) && await page.locator(".ref-done__readings").getAttribute("data-readings") === "snapshot_blocked", "failed camera on Completion: success kept, runtime said truthfully, no promise");
    await shot(page, "camera-completion-failed-390-dark");
    await page.context().close();
  });

  /* Reduced motion: no spinner turning, completion settled. */
  await guarded("reduced", async () => {
    const page = await open({ size: 390, reduced: true });
    await toCompletion(page);
    await tap(viewEntry(page));
    await settle(page, 300);
    await tap(btn(page, "Start preview"));
    await settle(page, 150);
    const a = await page.locator(".ref-view__spin").evaluate((e) => getComputedStyle(e).animationName).catch(() => "none");
    check(a === "none", "reduced motion: the starting indicator is still", a);
    await page.context().close();
  });

  /* The normal Sensor Journey keeps its five steps and its completion. */
  await guarded("sensor-unchanged", async () => {
    const page = await open({ hw: "hub_usb", size: 390 });
    await page.locator(".ref-conn__card").first().click();
    await page.waitForSelector(".ref-boardtile");
    await page.locator('.ref-boardtile[data-board="bp_devkit30"]').click();
    await settle(page);
    check(/of 5/.test(await steps(page)), "sensor board: five steps", await steps(page));
    const consent = page.getByLabel("This matches my board.");
    await consent.evaluate((e) => e.scrollIntoView({ block: "center" }));
    await consent.check();
    await settle(page);
    await tap(btn(page, "Erase & install NodeGarden"));
    await settle(page);
    await tap(btn(page, "Meet your node"));
    await settle(page);
    check(/Step 2 of 5/.test(await steps(page)) && await btn(page, "Choose what to measure").count() === 1 && await btn(page, "Set up the camera").count() === 0, "sensor Meet unchanged: step 2 of 5, measurement path");
    await page.context().close();
  });

  /* Representative layouts: 320, 390, desktop; both themes. */
  for (const [size, theme] of [[320, "light"], [320, "dark"], [390, "dark"], [1440, "light"], [1440, "dark"]]) {
    await guarded(`visual-${size}-${theme}`, async () => {
      const tag = `${size}-${theme}`;
      const page = await open({ size, theme });
      await toCamera(page);
      const flow = { setup: await noOverflow(page), setupWidth: (await fullWidth(btn(page, "Continue to review"))).ok };
      if (size !== 1440) flow.setupDock = await clearOfDock(page, btn(page, "Continue to review"));
      await shot(page, `camera-setup-${tag}`);
      await tap(page.locator(".ref-cam__adjust > summary"));
      await settle(page);
      flow.settings = await noOverflow(page);
      if (size === 320 || size === 1440) await shot(page, `camera-settings-${tag}`);
      await tap(btn(page, "Continue to review"));
      await settle(page, 500);
      flow.review = await noOverflow(page);
      await shot(page, `camera-review-${tag}`);
      await submit(page);
      await untilDone(page);
      await settle(page, 700);
      flow.completion = await noOverflow(page);
      if (size !== 1440) flow.completionDock = await clearOfDock(page, btn(page, "Set up another node"));
      await shot(page, `camera-completion-${tag}`);
      await tap(viewEntry(page));
      await settle(page, 400);
      await startPreview(page);
      flow.preview = await noOverflow(page);
      if (size !== 1440) flow.previewDock = await clearOfDock(page, btn(page, "Do this later"));
      await shot(page, `preview-live-${tag}`);
      await tap(btn(page, "I'm happy with the view"));
      await settle(page, 600);
      flow.released = await leases(page) === 0;
      await event(page, "Event: snapshot stored");
      await toast(page).waitFor({ timeout: 3000 });
      await settle(page, 400);
      if (size === 1440) await shot(page, `camera-reward-${tag}`, false);
      check(Object.values(flow).every((v) => v === true || v?.ok === true), `${tag}: no overflow; actions full width and clear of the dock; preview released`, flow);
      await page.context().close();
    });
  }

  await guarded("runtime", async () => {
    check(errors.length === 0, "no page errors", errors.slice(0, 3));
  });
}

results.passed = results.checks.filter((c) => c.ok).length;
results.total = results.checks.length;
await writeFile(path.join(outDir, `oe6-${label}-results.json`), JSON.stringify(results, null, 2));
console.log(`${label}: ${results.passed}/${results.total}`);
for (const f of results.failures) console.log("FAIL", f);
await browser.close();
server.close();
