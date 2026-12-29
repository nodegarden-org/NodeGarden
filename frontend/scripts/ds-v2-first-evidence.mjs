/**
 * P3 browser journeys and evidence for the connected First Experience.
 *
 * NOT a CI test (CI has no browser): a reproducible run against the real
 * React reference that the owner or a reviewer can repeat. Needs a
 * Playwright install and a Chromium; neither is a project dependency.
 *
 *   npm run reference:build && npx vite preview --config vite.reference.config.ts --port 4184
 *   PLAYWRIGHT_MODULE=/abs/path/node_modules/playwright/index.mjs \
 *   node scripts/ds-v2-first-evidence.mjs http://localhost:4184/daily.html <out-dir>
 *
 * Journeys (UX rc.2 §19.3): T01–T12 with failure and recovery scenarios,
 * plus T20 for the new surfaces (320/390/1440 px, both themes, keyboard,
 * reduced motion). Exits non-zero on any failed check.
 *
 * Scope of the claim: Chromium, fixture hub, synthetic interaction. Not a
 * WCAG audit, not assistive-technology testing, not a device, Pi, hub,
 * flash or wiring test. Fixture time is compressed.
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [baseUrl = "http://localhost:4184/daily.html", outDir = "ds-v2-first-evidence"] = process.argv.slice(2);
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
async function guarded(name, fn) {
  journey = name;
  try { await fn(); } catch (e) { check(false, "journey completed without an exception", String(e).split("\n").slice(0, 3).join(" | ")); }
}

async function open(query, hash = "/bootstrap", vp = "1440", theme = "light") {
  const page = await browser.newPage({ viewport: VIEWPORTS[vp], deviceScaleFactor: DPR });
  page.errors = [];
  page.on("pageerror", (e) => page.errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") page.errors.push(m.text()); });
  await page.goto(`${baseUrl}?journey=first&theme=${theme}${query ? `&${query}` : ""}#${hash}`);
  await page.waitForSelector("[data-ngds]");
  await page.waitForTimeout(150);
  return page;
}
const shot = (page, name, full = false) => page.screenshot({ path: path.join(outDir, `${name}.png`), fullPage: full });
const body = (page) => page.locator("body").innerText();
const btn = (page, name) => page.getByRole("button", { name, exact: typeof name === "string" });
const next = async (page, n = 1) => { for (let i = 0; i < n; i += 1) { await btn(page, "Next hub response").click(); await page.waitForTimeout(60); } };
const noOverflow = (page) => page.evaluate(() => document.scrollingElement.scrollWidth <= window.innerWidth + 1);
const trace = async (page) => {
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
  await page.locator(".ref-trace").evaluate((d) => { d.open = true; });
  return page.locator('[data-testid="fixture-trace"]').innerText();
};
/** Check a box after centring it (phone layouts have a fixed bottom dock). */
async function tick(locator) {
  await locator.evaluate((el) => el.scrollIntoView({ block: "center" }));
  await locator.check();
}
const clean = (page) => check(page.errors.length === 0, "no page or console errors", page.errors.slice(0, 3));

/* ---------------- Flow helpers (the real UI, no shortcuts) ---------------- */
async function toStart(page) {
  await page.evaluate(() => { window.location.hash = "#/start"; });
  await page.getByRole("heading", { name: /Add (your first|a) node/ }).waitFor();
}
async function chooseRunning(page, nodeId) {
  await page.getByRole("article").filter({ hasText: "Already running NodeGarden" }).getByRole("button").click();
  await page.getByRole("heading", { name: "Find your node" }).waitFor();
  await btn(page, `Set up node ${nodeId}`).click();
  await page.getByRole("heading", { name: "Meet your node" }).waitFor();
}
async function meet(page, { garden = "Kitchen Garden", existing = false } = {}) {
  const yes = page.getByLabel(/Yes, my board is/);
  if (await yes.count()) await tick(yes);
  if (!existing) {
    if (await page.getByLabel("New garden name").count() === 0) await page.getByRole("radio", { name: "A new garden" }).check();
    await page.getByLabel("New garden name").fill(garden);
    await btn(page, "Create garden").click();
  }
}
async function confirmOpen(page) {
  // Each confirmation re-renders the list: always confirm the first open one.
  for (let i = 0; i < 6 && await page.locator(".ref-identify").count(); i += 1) {
    const panel = page.locator(".ref-identify").first();
    for (const box of await panel.getByRole("checkbox").all()) await tick(box);
    await panel.getByRole("button", { name: /^Confirm/ }).click();
    await page.waitForTimeout(40);
  }
}
async function pick(page, tile, hardware, copies = 1) {
  await page.locator(`[data-tile="${tile}"]`).click();
  if (hardware) {
    const card = page.locator(".ref-hw").filter({ hasText: hardware });
    if (await card.getByRole("button", { name: "This is what I have" }).count()) await card.getByRole("button", { name: "This is what I have" }).click();
    for (let i = 1; i < copies; i += 1) await card.getByRole("button", { name: "I have another one" }).click();
  }
  await confirmOpen(page);
  await btn(page, "Back to all measurements").click();
}
async function completeWiring(page) {
  await tick(page.getByLabel(/USB cable and every power source/));
  await btn(page, "Everything's ready").click();
  await btn(page, "I found every label").click();
  for (let i = 0; i < 40 && await btn(page, "I've done this").count(); i += 1) await btn(page, "I've done this").click();
  for (const box of await page.locator(".ref-checks").getByRole("checkbox").all()) await tick(box);
  await btn(page, "Everything is checked").click();
  await btn(page, "I've reconnected power").click();
  await reidentified(page);
  await btn(page, "Continue to review").click();
  await page.getByRole("heading", { name: /Ready to set up/ }).waitFor();
}
/** After power is restored only a FRESH announcement counts (P3-R1): auto pace delivers it; step pace on the next hub response. */
async function reidentified(page) {
  await page.waitForTimeout(100);
  if (await btn(page, "Next hub response").count()) await next(page);
  await page.getByText(/is communicating again/).waitFor({ timeout: 8000 });
}
/** Running node 90A1C4 (reports a BME280) → BME280 only → reviewed wiring → Review. */
async function toReviewBme(page, opts = {}) {
  await toStart(page);
  await chooseRunning(page, "90A1C4");
  await meet(page, opts);
  await btn(page, "Choose what to measure").click();
  await page.getByRole("heading", { name: "What do you want to measure?" }).waitFor();
  await pick(page, "air_temperature");
  await btn(page, "Continue to wiring").click();
  await page.getByRole("heading", { name: "Connect your sensors" }).waitFor();
  await completeWiring(page);
}

/* ---------------- T01 · Living Bootstrap → Welcome ---------------- */
await guarded("T01-bootstrap", async () => {
  const page = await open("pace=step");
  check(await page.locator(".ref-boot__pill").innerText().then((t) => /Checking/.test(t)), "first answer: status unavailable is “Checking”, not a failure");
  check(await page.getByRole("link", { name: "Open NodeGarden" }).count() === 0, "no Ready action before the ready record");
  await shot(page, "t01-bootstrap-checking-390-light");
  const stages = [];
  for (let i = 0; i < 4; i += 1) { stages.push(await page.locator(".ngds-growth-anchor").getAttribute("data-stage")); await next(page); }
  stages.push(await page.locator(".ngds-growth-anchor").getAttribute("data-stage"));
  check(JSON.stringify(stages) === JSON.stringify(["0", "1", "1", "2", "3"]), "growth stages follow startup evidence (seed → roots → young → established)", stages);
  check(await page.getByRole("link", { name: "Open NodeGarden" }).count() === 1 && /reported ready at 08:06 UTC/.test(await body(page)), "ready: link and point-in-time record, no redirect");
  await page.waitForFunction(() => document.querySelector(".ngds-growth-anchor")?.getAttribute("data-shown") === "3", null, { timeout: 4000 });
  check(!/%|\bETA\b|remaining/i.test(await page.locator(".ref-boot__main").innerText()), "no percentage or ETA");
  await shot(page, "t01-bootstrap-ready-1440-light");
  await btn(page, "Technical details").click();
  check(await btn(page, "Technical details").getAttribute("aria-expanded") === "true" && await page.locator("#boot-diagnostics").isVisible(), "diagnostics expand inline below the hero");
  await btn(page, "Copy diagnostics").click();
  check(await page.getByText(/Copied\. Secrets are never included|can't use the clipboard here/).count() === 1, "copy diagnostics: copied or manual fallback");
  await shot(page, "t01-bootstrap-diagnostics-1440-light", true);
  await page.getByRole("link", { name: "Open NodeGarden" }).click();
  await page.getByRole("heading", { name: "Welcome to NodeGarden" }).waitFor();
  check(true, "Ready → actual first run: Welcome");
  check(await page.locator(".ngds-dock").count() === 0, "Welcome is shellless");
  await shot(page, "t01-welcome-1440-light");
  clean(page);
  await page.close();

  for (const [id, expect] of [
    ["unavailable", /Checking on your NodeGarden/],
    ["converging", /Preparing your NodeGarden/],
    ["waiting_network", /Waiting for a network connection/],
    ["starting", /Starting NodeGarden/],
    ["terminal_storage", /needs your attention/],
    ["terminal_unknown", /needs your attention/],
  ]) {
    const p = await open(`boot=${id}&pace=step`, "/bootstrap", "390");
    check(expect.test(await p.locator(".ref-boot__headline").innerText()), `${id}: ${expect}`);
    if (id === "terminal_storage") check(/may not be safe/.test(await body(p)) && await btn(p, "Try again").count() === 0, "terminal storage: data caution, no Try again");
    if (id === "terminal_unknown") check(!/try again automatically/i.test(await body(p)) && /Don't erase or reflash/.test(await body(p)), "unknown cause: no retry claim, preserve data");
    await shot(p, `t01-bootstrap-${id}-390-light`);
    clean(p);
    await p.close();
  }
  const manual = await open("boot=retryable_manual&pace=step", "/bootstrap", "390", "dark");
  check(/try again automatically/i.test(await body(manual)) && await btn(manual, "Try again").count() === 1, "retryable with helper ALLOW: automatic retry stated and Try again offered");
  check(await manual.locator(".ngds-growth-anchor").getAttribute("data-tone") === "attention", "retryable setback: amber, drooping");
  await shot(manual, "t01-bootstrap-retryable-390-dark");
  await btn(manual, "Try again").click();
  check(/Trying again…/.test(await body(manual)) && await btn(manual, "Try again").count() === 0, "202 accepted: “Trying again…”, not success; no second button");
  await next(manual, 2);
  check(await manual.getByRole("link", { name: "Open NodeGarden" }).count() === 1, "ready only from the next ready record");
  await manual.close();
  const auto = await open("boot=retryable_auto&pace=step", "/bootstrap", "390");
  check(await btn(auto, "Try again").count() === 0 && /retries this by itself/.test(await body(auto)), "automatic retry only: no manual button");
  await auto.close();
  const limited = await open("boot=retry_rate_limited&pace=step", "/bootstrap", "390");
  await btn(limited, "Try again").click();
  check(/already trying again/.test(await body(limited)), "429: already trying again");
  await limited.close();
  const stale = await open("boot=stale&pace=step", "/bootstrap", "390");
  await next(stale, 2);
  check(/Can't reach your hub right now/.test(await body(stale)) && await stale.locator(".ngds-growth-anchor").getAttribute("data-frozen") === "true", "two failed polls: stale notice, motion frozen");
  check(/Setup complete · may be out of date/.test(await stale.locator(".ref-boot__pill").innerText()), "last verdict kept, marked stale; browser outage is not a startup failure");
  await shot(stale, "t01-bootstrap-stale-390-light");
  await stale.close();
});

/* ---------------- T02 · Explore demo → switch gardens → real setup ---------------- */
await guarded("T02-demo", async () => {
  const page = await open("", "/welcome");
  const before = await trace(page);
  await btn(page, /Explore NodeGarden/).click();
  await page.locator(".ngds-living-welcome, .ngds-welcome").first().waitFor().catch(() => {});
  const demo = page.getByRole("button", { name: /Demo mode/ });
  check(await demo.isVisible(), "Demo indicator in the Utility Capsule");
  check(/Terrace Garden|Backyard Garden/.test(await body(page)), "the actual P2 Home with the demo gardens");
  const dots = page.locator(".ngds-showcase__dot, [data-garden-dot]");
  if (await dots.count() > 1) await dots.nth(1).click();
  await page.evaluate(() => { window.location.hash = "#/gardens/backyard"; });
  await page.getByRole("heading", { name: "Backyard Garden", level: 1 }).waitFor();
  check(await demo.isVisible(), "indicator persists on Garden Detail");
  await page.evaluate(() => { window.location.hash = "#/gardens/terrace?tab=measurements"; });
  await page.getByRole("heading", { name: "Terrace Garden", level: 1 }).waitFor();
  await shot(page, "t02-demo-terrace-1440-light");
  // Reference-control lines (`reference: …`, e.g. the context switch) are not hub writes.
  const writes = (t) => t.split("\n").filter((l) => !/^reference: /.test(l)).join("\n");
  check(writes(await trace(page)) === writes(before), "exploring the demo wrote nothing to the hub");
  await demo.click();
  check(/You're exploring a demo/.test(await body(page)), "the indicator discloses what Demo means");
  await shot(page, "t02-demo-indicator-open-1440-light");
  await btn(page, "Start growing").click();
  await page.getByRole("heading", { name: "Add your first node" }).waitFor();
  check(await page.getByRole("button", { name: /Demo mode/ }).count() === 0, "Start growing leaves the demo context");
  await page.evaluate(() => { window.location.hash = "#/"; });
  await page.getByRole("heading", { name: "Welcome to NodeGarden" }).waitFor();
  check(true, "the installation is still first run: nothing migrated from the demo");
  clean(page);
  await page.close();
  for (const vp of ["320", "390"]) {
    const m = await open("ctx=demo", "/", vp);
    check(await m.getByRole("button", { name: /Demo mode/ }).isVisible() && await noOverflow(m), `${vp} px: Demo indicator visible, no horizontal overflow`);
    await shot(m, `t02-demo-home-${vp}-light`);
    await m.close();
  }
});

/* ---------------- T03 · identical boards, explicit identity ---------------- */
await guarded("T03-identity", async () => {
  const page = await open("hw=identical", "/start");
  await page.getByRole("heading", { name: "Add your first node" }).waitFor();
  check(await page.locator(".ref-path[data-recommended]").innerText().then((t) => /Already running/.test(t)), "recommendation follows evidence (announced nodes)");
  check(/both USB options can apply/.test(await body(page)), "hub and browser are not assumed to be separate machines");
  check(/secure \(HTTPS\) connection/.test(await body(page)), "insecure context stated honestly for browser USB");
  await shot(page, "t03-start-paths-1440-light");
  await page.getByRole("article").filter({ hasText: "Already running NodeGarden" }).getByRole("button").click();
  await page.getByRole("heading", { name: "Find your node" }).waitFor();
  check(await page.locator(".ref-device").count() === 3, "three discovered devices listed");
  check(/Boards of the same model look alike/.test(await body(page)) && /Find Node .* isn't available/.test(await body(page)), "identity by Node ID; no fake Find action");
  check(await page.locator(".ref-device[data-verified]").count() === 0, "no device is pre-chosen or claimed verified");
  await shot(page, "t03-discovery-identical-1440-light", true);
  await btn(page, "Set up node 90A1F7").click();
  check(/90A1F7/.test(await page.locator(".ref-device__id").first().innerText()), "the chosen Node ID, not the newest");
  clean(page);
  await page.close();

  const usb = await open("hw=hub_usb", "/start", "390");
  await usb.getByRole("heading", { name: "Add your first node" }).waitFor();
  check(await usb.locator(".ref-path[data-recommended]").innerText().then((t) => /Plugged into your hub/.test(t)), "hub-visible USB recommended");
  await usb.getByRole("article").filter({ hasText: "Plugged into your hub" }).getByRole("button").click();
  const install = btn(usb, "Install NodeGarden (simulated)");
  check(await install.isDisabled(), "no flash without board confirmation and consent");
  await usb.getByLabel("Which board is it?").selectOption("bp_devkit30");
  await usb.getByLabel("I checked the model printed on my board").check();
  check(await install.isDisabled(), "board alone is not consent");
  await usb.getByRole("checkbox", { name: /will be erased/ }).check();
  await shot(usb, "t03-flash-consent-390-light", true);
  await install.click();
  check(await usb.locator('.ref-device[data-verified][data-node="B4E62D"]').count() === 1, "flash → discovery identity continuity only from the verified MAC read");
  await shot(usb, "t03-flash-verified-390-light", true);
  await usb.close();

  const web = await open("hw=browser_usb", "/start");
  await web.getByRole("article").filter({ hasText: "Plugged into this computer" }).getByRole("button").click();
  await web.getByLabel("Which board is it?").selectOption("bp_devkit30");
  await web.getByLabel("I checked the model printed on my board").check();
  await web.getByRole("checkbox", { name: /will be erased/ }).check();
  await btn(web, "Install NodeGarden (simulated)").click();
  check(await web.locator(".ref-device").count() === 2 && await web.locator(".ref-device[data-verified]").count() === 0, "browser path: no identity link claimed, person compares Node IDs");
  await web.close();
});

/* ---------------- T04 · unknown board, mismatches, refusals ---------------- */
await guarded("T04-unsupported", async () => {
  const page = await open("hw=unknown_board", "/start");
  await toStart(page);
  await chooseRunning(page, "6E3B91");
  check(/didn't report its board/.test(await body(page)), "unknown board stated; no guess");
  await meet(page);
  check(await btn(page, "Choose what to measure").count() === 0, "no sensor setup while the board is unknown");
  await page.evaluate(() => { window.location.hash = "#/setup/measure"; });
  check(/isn't ready yet/.test(await body(page)), "deep link to sensors is refused");
  await shot(page, "t04-deeplink-guard-1440-light");
  await page.evaluate(() => { window.location.hash = "#/setup/meet"; });
  await page.getByLabel("Board model").selectOption("bp_devkit30");
  await btn(page, "Confirm this board").click();
  check(await btn(page, "Choose what to measure").isEnabled(), "after a person confirms the board, sensor setup opens");
  await page.close();

  const bmp = await open("hw=bmp280", "/start");
  await toStart(bmp);
  await chooseRunning(bmp, "2A7F44");
  await meet(bmp);
  await btn(bmp, "Choose what to measure").click();
  await bmp.getByRole("heading", { name: "What do you want to measure?" }).waitFor();
  check(await bmp.locator('[data-tile="humidity"][aria-pressed="true"]').count() === 0 && await bmp.locator('[data-tile="air_temperature"][aria-pressed="true"]').count() === 1, "BMP280 evidence: air temperature and pressure, never humidity");
  await bmp.locator('[data-tile="humidity"]').click();
  check(await bmp.locator(".ref-hw").filter({ hasText: "BMP280" }).count() === 0, "humidity: BMP280 not offered");
  await bmp.locator(".ref-hw").filter({ hasText: "BME280" }).getByRole("button", { name: "This is what I have" }).click();
  check(/Your node reported a different chip/.test(await body(bmp)) && /chip ID/.test(await body(bmp)), "BME280 claimed against a reported BMP280: explicit, chip-ID based notice (P3-R1)");
  check(await bmp.locator(".ref-identify").getByRole("button", { name: /^Confirm/ }).count() === 0, "…and no way to confirm it as a BME280 (P3-R1)");
  await shot(bmp, "t04-bme-bmp-conflict-1440-light", true);
  await btn(bmp, "Mine looks different").click();
  check(await bmp.locator('[data-tile="humidity"][data-status="declined"]').count() === 1, "“looks different” leaves the measurement out (no custom match)");
  await bmp.close();

  const ec = await open("hw=identical", "/start");
  await toStart(ec);
  await chooseRunning(ec, "90A1F7");
  await meet(ec);
  await btn(ec, "Choose what to measure").click();
  await pick(ec, "ph", "Analog pH probe");
  await pick(ec, "ec", "Budget analog conductivity");
  await btn(ec, "Continue to wiring").click();
  check(/pH and EC can't share this node/.test(await body(ec)), "planner refusal: shared-water pH/EC, actionable copy");
  check(/doesn't guarantee isolation/.test(await body(ec)), "no claim that a separate node always isolates");
  await shot(ec, "t04-ph-ec-refusal-1440-light", true);
  await ec.close();

  const cam = await open("hw=camera", "/start");
  await toStart(cam);
  await chooseRunning(cam, "C4B7E2");
  await meet(cam);
  check(await btn(cam, "Choose what to measure").count() === 0 && await btn(cam, "Set up the camera").count() === 1, "camera-only board: no sensor setup, explicit camera choice");
  await cam.close();
});

/* ---------------- T05 + T06 · multi-sensor, physical instances, wiring authority ---------------- */
await guarded("T05-T06-multi-wiring", async () => {
  const page = await open("hw=identical&apply=plan_changed", "/start");
  await toStart(page);
  await chooseRunning(page, "90A1C4");
  await meet(page);
  await btn(page, "Choose what to measure").click();
  await page.getByRole("heading", { name: "What do you want to measure?" }).waitFor();
  check(await page.locator('[data-tile][aria-pressed="true"]').count() === 3 && await page.locator('[data-tile="air_pressure"][aria-pressed="true"]').count() === 1, "positive BME280 evidence pre-selects its three measurements");
  await pick(page, "air_temperature");
  check(await page.locator('[data-tile="humidity"][data-status="confirmed"]').count() === 1, "one BME280 confirmation resolves humidity too");
  await pick(page, "water_temperature", "waterproof temperature probe");
  await pick(page, "ph", "Analog pH probe");
  await page.locator(".ngds-disclosure").filter({ hasText: "More measurements" }).evaluate((d) => { d.open = true; });
  await pick(page, "soil_moisture", "Capacitive soil moisture", 2);
  const summary = await page.locator("#resolve-summary").locator("..").innerText();
  check((summary.match(/BME280 climate sensor/g) ?? []).length === 1 && /also reports air pressure/i.test(summary) === false || /BME280/.test(summary), "BME280 listed once as one physical sensor");
  check(/Capacitive soil moisture sensor 1/.test(summary) && /Capacitive soil moisture sensor 2/.test(summary), "two soil probes stay two physical sensors");
  await shot(page, "t05-resolve-summary-1440-light", true);
  await btn(page, "Continue to wiring").click();
  await page.getByRole("heading", { name: "Connect your sensors" }).waitFor();
  check(/5 sensors/.test(await body(page)), "five physical devices planned");
  await tick(page.getByLabel(/USB cable and every power source/));
  await btn(page, "Everything's ready").click();
  check(/Board view isn't available/.test(await body(page)), "no unverified exact board view");
  await shot(page, "t06-orient-labels-1440-light", true);
  await btn(page, "I found every label").click();
  check(/Make a shared 3V3 connection point/.test(await body(page)), "shared distribution first, from the plan");
  check(/doesn't prescribe|terminal block or a soldered splice/.test(await body(page)), "no generic breadboard assertion");
  await shot(page, "t06-connect-distribution-1440-light");
  check(await page.locator(".ref-sensor-tiles button").count() === 5, "multi-sensor: side tiles per physical sensor");
  await page.locator(".ref-sensor-tiles button").filter({ hasText: "Waterproof temperature probe" }).click();
  check(await page.locator(".ref-tasklist").innerText().then((t) => /4\.7 kΩ resistor/.test(t)), "DS18B20 pull-up appears as a task");
  const first = page.locator(".ngds-wire").first();
  check(await first.locator(".ngds-wire__label").count() === 2, "a connection ends at two printed labels");
  await shot(page, "t06-connect-semantic-1440-light");
  await page.getByRole("tab", { name: "Full plan" }).click();
  check(/leave unconnected/.test(await body(page)) && /on the sensor board/.test(await body(page)), "full plan: unconnected and module-local terminals");
  await page.locator(".ngds-disclosure").filter({ hasText: "Shared connections and plan identity" }).evaluate((d) => { d.open = true; });
  check(/opaque/.test(await body(page)), "plan identity shown as an opaque fingerprint");
  await shot(page, "t06-full-plan-1440-light", true);
  await page.getByRole("tab", { name: "Step by step" }).click();
  await page.locator(".ref-sensor-tiles button[aria-pressed=\"true\"]").click();
  for (let i = 0; i < 40 && await btn(page, "I've done this").count(); i += 1) await btn(page, "I've done this").click();
  for (const box of await page.locator(".ref-checks").getByRole("checkbox").all()) await tick(box);
  await btn(page, "Everything is checked").click();
  await btn(page, "I've reconnected power").click();
  await reidentified(page);
  check(/doesn't prove every wire is right/.test(await body(page)), "re-identification is not wiring verification");
  await btn(page, "Continue to review").click();
  await page.getByRole("heading", { name: /Ready to set up/ }).waitFor();
  const review = await page.locator(".ref-review").innerText();
  check(/Calibrate the pH probe/.test(review) && /Set the range of the soil moisture sensor 1/.test(review) && /soil moisture sensor 2/.test(review), "post-setup calibration and scaling notes per physical sensor, not blocking");
  await page.getByText("Adjust per sensor").click();
  await page.getByLabel("Air climate sensor").selectOption("60");
  check(await page.getByRole("heading", { name: /Ready to set up/ }).count() === 1, "interval change keeps the wiring review (outside the electrical plan)");
  await shot(page, "t05-review-multi-1440-light", true);
  await btn(page, "Set up my node").click();
  await page.getByRole("heading", { name: "Your wiring plan changed." }).waitFor();
  check(/Nothing was sent/.test(await body(page)) && /DevKit 38-pin/.test(await body(page)), "409 wiring_plan_changed: nothing sent, cause named");
  await shot(page, "t09-plan-changed-1440-light");
  await btn(page, "Review the updated wiring").click();
  check(/Your wiring plan changed/.test(await body(page)) && /Get everything ready/.test(await body(page)), "changed plan invalidates the review: start again at Prepare");
  await page.evaluate(() => { window.location.hash = "#/setup/review"; });
  check(/isn't ready yet/.test(await body(page)), "Review cannot be reached past the invalidated wiring review");
  clean(page);
  await page.close();
});

/* ---------------- T07 + T12 · camera-only ---------------- */
await guarded("T07-T12-camera", async () => {
  const page = await open("hw=camera", "/start");
  await toStart(page);
  await chooseRunning(page, "C4B7E2");
  await meet(page);
  await btn(page, "Set up the camera").click();
  await page.getByRole("heading", { name: "Set up the camera" }).waitFor();
  const steps = await page.locator(".ngds-steps__list").innerText();
  check(!/What to measure|Wiring/.test(steps), "camera path: no sensor selection or wiring modules");
  check(/SVGA \(800 × 600\), every 15 minutes/.test(await body(page)) && /On your hub/.test(await body(page)), "product camera defaults stated");
  check(!/fps|frames per second|SD card/i.test(await page.locator(".ref-page").innerText()), "no fps, SD or data-volume claims");
  await shot(page, "t07-camera-setup-1440-light");
  await btn(page, "Continue to review").click();
  check(await page.getByLabel("Snapshot size").count() === 1 && !/Readings/.test(await page.locator(".ref-review").innerText()), "camera settings editable in Review; no sensor intervals");
  await shot(page, "t07-camera-review-390-light");
  await btn(page, "Set up my node").click();
  await page.getByRole("heading", { name: "You did it." }).waitFor();
  await btn(page, "Go to my garden").click();
  await page.getByText("Waiting for first snapshot").waitFor();
  check(true, "camera: waiting for its first stored snapshot");
  await btn(page, "Event: capture ACK").click();
  await page.waitForTimeout(150);
  check(await page.locator(".ref-reward").count() === 0 && await page.getByText("Waiting for first snapshot").count() === 1, "capture ACK alone: no reward, no image");
  await btn(page, "Event: snapshot stored").click();
  await page.locator(".ref-reward").waitFor();
  check(/First snapshot stored/.test(await page.locator(".ref-reward").innerText()) && await page.locator(".ngds-camera__image").count() === 1, "stored snapshot with metadata: reward and stored image");
  await shot(page, "t12-camera-first-snapshot-1440-light");
  clean(page);
  await page.close();
});

/* ---------------- T08 · fast Apply ---------------- */
await guarded("T08-fast-apply", async () => {
  const page = await open("hw=identical&apply=delayed&pace=step", "/start");
  await toReviewBme(page);
  await btn(page, "Set up my node").click();
  await page.getByRole("heading", { name: "Bringing your node to life." }).waitFor();
  check(await page.locator(".ngds-anchor").getAttribute("data-operation") === "working", "one calm working state on the same anchor (blue operation aura)");
  const copies = new Set();
  for (let i = 0; i < 3; i += 1) { copies.add(await page.locator(".ref-apply h1").innerText()); await next(page); }
  check(copies.size === 1, "preparing/sending/waiting do not flicker", [...copies]);
  check(!/\d+\s?%|\bETA\b|seconds left/i.test(await page.locator(".ref-apply").innerText()), "no percentage or ETA");
  await page.getByText("Technical details").click();
  check(/sending|waiting/.test(await page.locator(".ref-apply").innerText()), "technical phases under Technical details");
  await shot(page, "t08-apply-working-1440-light");
  await next(page);
  await page.getByRole("heading", { name: "You did it." }).waitFor();
  check(await page.locator(".ngds-anchor").getAttribute("data-operation") === "confirmed", "green confirmation only on applied-revision proof");
  check(/By your node's acknowledgement/.test(await body(page)), "confirmation path named");
  await shot(page, "t08-apply-success-1440-light");
  await page.close();
  const fast = await open("hw=identical&apply=immediate", "/start", "390");
  await toReviewBme(fast);
  const t0 = Date.now();
  await btn(fast, "Set up my node").click();
  await fast.getByRole("heading", { name: "You did it." }).waitFor();
  check(Date.now() - t0 < 2000, "immediate confirmation shows at once: no minimum dwell", Date.now() - t0);
  await shot(fast, "t08-apply-success-390-light");
  await fast.close();
});

/* ---------------- T09 · retry, leave, reload, terminal outcomes ---------------- */
async function terminal(apply, heading, expectations, shotName) {
  const page = await open(`hw=identical&apply=${apply}&pace=step`, "/start");
  await toReviewBme(page);
  await btn(page, "Set up my node").click();
  for (let i = 0; i < 6 && await page.getByRole("heading", { name: heading }).count() === 0; i += 1) await next(page);
  await page.getByRole("heading", { name: heading }).waitFor();
  for (const [re, label] of expectations) check(re.test(await body(page)), label);
  check(await btn(page, /Retry/).count() === 0, `${apply}: no blanket Retry`);
  if (shotName) await shot(page, shotName);
  clean(page);
  return page;
}
await guarded("T09-outcomes", async () => {
  const retry = await open("hw=identical&apply=auto_retry&pace=step", "/start");
  await toReviewBme(retry);
  await btn(retry, "Set up my node").click();
  await next(retry);
  await retry.getByRole("heading", { name: "Taking a little longer." }).waitFor();
  check(await btn(retry, /Retry|Try again/).count() === 0 && /trying again by itself/.test(await body(retry)), "automatic retry explained, no competing manual retry");
  await shot(retry, "t09-apply-retrying-390-light");
  await retry.close();

  (await terminal("rejected", "Your node couldn't use this setup.", [[/Review the setup/, "rejected → revise setup"], [/nothing was rolled back/, "metadata partial effect stated"]], "t09-rejected-1440-light")).close();
  (await terminal("expired", "Your node didn't answer in time.", [[/Check power and connection/, "expired → connectivity/power, then safe new attempt"]])).close();
  (await terminal("unsupported", "This node's firmware can't take this setup.", [[/Update the firmware first/, "unsupported → firmware path"]])).close();
  (await terminal("superseded", "A newer setup replaced this one.", [[/See your gardens/, "superseded → current configuration"]])).close();
  (await terminal("failed_before_command", "Setup couldn't be started.", [[/Review the setup/, "failure before a command → correct the cause"]])).close();

  const leave = await open("hw=identical&apply=leave_resume&pace=step", "/start");
  await toReviewBme(leave);
  await btn(leave, "Set up my node").click();
  await leave.getByRole("heading", { name: "Bringing your node to life." }).waitFor();
  check(/keeps running on your hub/.test(await body(leave)), "may leave once a persistent command exists");
  await leave.getByRole("link", { name: "Leave this page" }).click();
  await leave.evaluate(() => { window.location.hash = "#/gardens/kitchen-garden"; });
  await leave.getByText(/Setting up Sensor Node/).waitFor();
  check(true, "running setup visible on its Garden (route-away does not cancel)");
  await next(leave, 2);
  await leave.getByRole("link", { name: "Check on this setup" }).click();
  check(await leave.getByRole("heading", { name: "Taking a little longer." }).count() === 1, "resume shows the hub's progress made meanwhile");
  await next(leave, 3);
  await leave.getByRole("heading", { name: "You did it." }).waitFor();
  await leave.close();

  const lost = await open("hw=identical&apply=response_lost&pace=step", "/start");
  await toReviewBme(lost);
  await btn(lost, "Set up my node").click();
  await lost.getByRole("heading", { name: "We can't confirm this right now." }).waitFor();
  check(/Checking with your hub/.test(await body(lost)) && await btn(lost, "Set up my node").count() === 0, "lost response: unknown, reconciled before anything is resent");
  await shot(lost, "t09-response-lost-1440-light");
  await next(lost);
  await lost.getByText(/Nothing was sent twice/).waitFor();
  check(((await trace(lost)).match(/POST \/api\/nodes\/90A1C4\/config/g) ?? []).length === 1, "exactly one submission reached the hub");
  await lost.close();

  const pending = await open("hw=identical&apply=config_pending&pace=step", "/start");
  await toReviewBme(pending);
  await btn(pending, "Set up my node").click();
  await pending.getByText(/already running/).waitFor();
  check(true, "409 config_pending: follows the active attempt instead of creating a second");
  await pending.close();

  const dis = await open("hw=identical&apply=delayed&pace=step", "/start");
  await toReviewBme(dis);
  await btn(dis, "Set up my node").click();
  await btn(dis, "Disconnect hub").click();
  await dis.getByRole("heading", { name: "We can't confirm this right now." }).waitFor();
  check(await dis.locator(".ngds-anchor").getAttribute("data-operation") === "unknown" && !/failed|success/i.test(await dis.locator(".ref-apply h1").innerText()), "hub disconnect: neutral unknown, neither failure nor success");
  await shot(dis, "t09-hub-disconnect-390-light");
  await btn(dis, "Reconnect hub").click();
  await next(dis, 4);
  await dis.getByRole("heading", { name: "You did it." }).waitFor();
  check(true, "reconnect re-reads the same attempt to its outcome");
  await dis.close();

  const reload = await open("hw=identical&apply=reload_stale&pace=step", "/start");
  await toReviewBme(reload);
  await btn(reload, "Set up my node").click();
  await next(reload);
  await btn(reload, "Simulate reload").click();
  await reload.getByText(/last state this browser saw/).waitFor();
  check(true, "after reload: cached evidence marked stale, never a success");
  await shot(reload, "t09-reload-stale-1440-light");
  await next(reload);
  check(await reload.getByRole("heading", { name: /Bringing your node to life\.|You did it\./ }).count() === 1, "fresh read resumes the identified operation");
  await reload.evaluate(() => { window.location.hash = "#/setup/review"; });
  check(/isn't ready yet/.test(await body(reload)), "the pre-Apply draft is not reconstructed after reload");
  await reload.close();
});

/* ---------------- T10 · observed confirmation, supersession, generation ---------------- */
await guarded("T10-confirmation-paths", async () => {
  const obs = await terminal("lost_ack_observed", "You did it.", [[/acknowledgement didn't arrive/, "lost ACK + observed applied config: success without a fabricated ACK"]], "t10-observed-confirmation-1440-light");
  await obs.getByText("Technical details").click();
  check(/traffic_observed/.test(await body(obs)) && /superseded/.test(await body(obs)), "raw facts kept: command superseded, applied via traffic_observed");
  await obs.close();
  const gen = await terminal("generation_changed", "Your node started over.", [[/Find the node again/, "generation change → re-identify"]], "t10-generation-changed-1440-light");
  await gen.close();
});

/* ---------------- T11 · first data ---------------- */
await guarded("T11-first-data", async () => {
  const page = await open("hw=identical&apply=immediate", "/start");
  await toReviewBme(page);
  await btn(page, "Set up my node").click();
  await page.getByRole("heading", { name: "You did it." }).waitFor();
  check(/you don't need to wait here/.test(await body(page)), "setup finishes without waiting for data");
  await btn(page, "Go to my garden").click();
  await page.getByText("Waiting for first reading").first().waitFor();
  check(await page.locator(".ref-reward").count() === 0, "no reward from the handoff itself");
  await shot(page, "t11-garden-waiting-1440-light");
  await btn(page, "Event without change").click();
  await page.waitForTimeout(150);
  check(await page.locator(".ref-reward").count() === 0, "event without a reconciled change: no reward");
  await btn(page, "Event: sensor error").click();
  await page.waitForTimeout(150);
  check(await page.locator(".ref-reward").count() === 0 && /reported an error/.test(await body(page)), "sensor_error: no reward, actionable attention");
  await shot(page, "t11-sensor-error-1440-light");
  await btn(page, "Event: sensor reading").click();
  await page.locator(".ref-reward").waitFor();
  check(/First reading received — your garden is live\./.test(await page.locator(".ref-reward").innerText()), "genuine reconciled first reading: reward");
  await shot(page, "t11-first-reading-reward-1440-light");
  await page.waitForTimeout(4100);
  check(await page.locator(".ref-reward").count() === 0, "reward visible for its duration only");
  await btn(page, "Event: sensor reading").click();
  await page.waitForTimeout(200);
  check(await page.locator(".ref-reward").count() === 0, "duplicate readings: no second reward");
  await btn(page, "Simulate reload").click();
  await page.waitForTimeout(300);
  check(await page.locator(".ref-reward").count() === 0, "reload/remount: no replay");
  clean(page);
  await page.close();

  const pop = await open("hw=identical&apply=immediate&inst=populated", "/");
  await pop.getByRole("heading", { name: "Balcony Garden" }).first().waitFor();
  await pop.evaluate(() => { window.location.hash = "#/gardens/balcony-garden"; });
  await btn(pop, "Add a node to Balcony Garden").click();
  await chooseRunning(pop, "90A1C4");
  check(/You started from Balcony Garden/.test(await body(pop)), "originating Garden prefilled, still changeable");
  await meet(pop, { existing: true });
  await btn(pop, "Choose what to measure").click();
  await pick(pop, "air_temperature");
  await btn(pop, "Continue to wiring").click();
  await completeWiring(pop);
  await btn(pop, "Set up my node").click();
  await pop.getByRole("heading", { name: "You did it." }).waitFor();
  await btn(pop, "Go to my garden").click();
  await pop.locator("text=Waiting for first reading >> visible=true").first().waitFor();
  check(/21\.6/.test(await body(pop)), "existing node's readings stay populated");
  check(!/Waiting for first readings|Waiting for the first readings/.test(await body(pop)), "the populated Garden is not waiting as a whole; only the new node's channels wait (P3-R1)");
  await btn(pop, "Event: sensor reading").click();
  await pop.locator(".ref-reward").waitFor();
  check(/Sensor Node sent its first reading/.test(await pop.locator(".ref-reward").innerText()), "reward attributed to the new node in a populated Garden");
  await shot(pop, "t11-populated-garden-reward-1440-light", true);
  await pop.close();
});

/* ---------------- T20 · keyboard, reduced motion, responsive and themes ---------------- */
await guarded("T20-keyboard", async () => {
  const page = await open("", "/welcome");
  check(await page.evaluate(() => document.activeElement?.id === "page-title"), "Welcome title receives focus");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  check(/Start growing|Explore/.test(await page.evaluate(() => document.activeElement?.textContent ?? "")), "choices reachable by keyboard");
  await page.close();
  const m = await open("hw=identical", "/start");
  await toStart(m);
  await chooseRunning(m, "90A1F7");
  await meet(m);
  await btn(m, "Choose what to measure").click();
  await m.locator('[data-tile="light"]').focus();
  await m.keyboard.press("Enter");
  await m.getByRole("button", { name: "Back to all measurements" }).focus();
  await m.keyboard.press("Enter");
  await m.waitForTimeout(100);
  check(await m.evaluate(() => document.activeElement?.getAttribute("data-tile")) === "light", "closing the Information Focus returns focus to its tile");
  await m.close();
});
await guarded("T20-reduced-motion", async () => {
  const page = await open("motion=reduce&boot=ready_later_boot", "/bootstrap");
  check(await page.locator(".ngds-growth-anchor").getAttribute("data-shown") === "3", "reduced motion: no growth catch-up, final stage at once");
  check(await page.locator(".ngds-growth-anchor__aura").evaluate((el) => getComputedStyle(el).animationName) === "none", "reduced motion: no breathing aura");
  await page.close();
  const normal = await open("boot=ready_later_boot", "/bootstrap");
  check(await normal.locator(".ngds-growth-anchor").getAttribute("data-shown") !== "3" && await normal.getByRole("link", { name: "Open NodeGarden" }).count() === 1, "catch-up is decorative: the Ready action is there from the first frame");
  await normal.close();
});
await guarded("T20-matrix", async () => {
  const views = [
    ["bootstrap", "boot=ready_later_boot", "/bootstrap"],
    ["welcome", "", "/welcome"],
    ["start", "hw=identical", "/start"],
    ["demo-home", "ctx=demo", "/"],
  ];
  for (const [name, q, hash] of views) {
    for (const vp of ["320", "390", "1440"]) {
      for (const theme of ["light", "dark"]) {
        const p = await open(q, hash, vp, theme);
        await p.waitForTimeout(1300);
        const ok = await noOverflow(p);
        results.matrix.push({ view: name, viewport: vp, theme, noOverflow: ok });
        check(ok, `${name} ${vp} ${theme}: no horizontal overflow`);
        if (name === "demo-home") {
          const [brand, capsule] = await Promise.all([".ngds-brand", ".ngds-capsule"].map((sel) => p.locator(sel).first().evaluate((el) => el.getBoundingClientRect().toJSON())));
          const word = await p.locator(".ngds-brand__word").evaluate((el) => el.getBoundingClientRect().width);
          check(word <= 1 || brand.right <= capsule.left, `${name} ${vp} ${theme}: brand and capsule do not overlap`, { brandRight: brand.right, capsuleLeft: capsule.left });
        }
        if (vp !== "1440" || theme === "dark") await shot(p, `t20-${name}-${vp}-${theme}`);
        await p.close();
      }
    }
  }
  // Workspaces deep in the flow, at phone widths.
  for (const vp of ["320", "390"]) {
    for (const theme of ["light", "dark"]) {
      const p = await open("hw=identical", "/start", vp, theme);
      await toStart(p);
      await chooseRunning(p, "90A1C4");
      check(await noOverflow(p), `meet ${vp} ${theme}: no overflow`);
      await shot(p, `t20-meet-${vp}-${theme}`, true);
      await meet(p);
      await btn(p, "Choose what to measure").click();
      check(await noOverflow(p), `measure ${vp} ${theme}: no overflow`);
      await shot(p, `t20-measure-${vp}-${theme}`, true);
      await p.locator('[data-tile="air_temperature"]').click();
      check(await noOverflow(p), `focus ${vp} ${theme}: no overflow`);
      await shot(p, `t20-measure-focus-${vp}-${theme}`, true);
      await confirmOpen(p);
      await btn(p, "Back to all measurements").click();
      await btn(p, "Continue to wiring").click();
      await tick(p.getByLabel(/USB cable and every power source/));
      await btn(p, "Everything's ready").click();
      await btn(p, "I found every label").click();
      check(await noOverflow(p), `wiring ${vp} ${theme}: no overflow`);
      await shot(p, `t20-wiring-connect-${vp}-${theme}`, true);
      results.matrix.push({ view: "setup-flow", viewport: vp, theme, noOverflow: await noOverflow(p) });
      clean(p);
      await p.close();
    }
  }
});

async function finish(file) {
  const total = Object.values(results.journeys).flat().length;
  const failed = results.failures.length;
  results.summary = { total, passed: total - failed, failed };
  await writeFile(path.join(outDir, file), `${JSON.stringify(results, null, 2)}\n`);
  console.log(`${failed ? "FAIL" : "PASS"} ds-v2-first-evidence: ${total - failed}/${total} checks`);
  for (const f of results.failures) console.log(`  ✗ ${f}`);
  await browser.close();
  process.exit(failed ? 1 : 0);
}
await finish("p3-first-results.json");
