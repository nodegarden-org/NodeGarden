/**
 * P3-R1 Chromium reproductions of the independent review's findings.
 *
 * NOT a CI test. The same journeys run against two builds:
 *  - the reviewed P3 build (8fdbcb8): each journey should FAIL, i.e. the
 *    reviewed defect reproduces in the real UI;
 *  - the corrected build: each journey should PASS.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-r1-evidence.mjs <base>/daily.html <out-dir> [label]
 *
 * F6 (operation identity) is covered at model level by test:ds-v2-first-r1;
 * its UI path is the unchanged Apply page. Scope: Chromium, fixture hub,
 * synthetic interaction. Not a device, hub, flash or wiring test.
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [baseUrl, outDir = "ds-v2-first-r1-evidence", label = "build"] = process.argv.slice(2);
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE ?? "playwright");
await mkdir(outDir, { recursive: true });
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
const results = { baseUrl, label, chromium: browser.version(), generatedAt: new Date().toISOString(), journeys: {}, failures: [] };
let journey = "setup";
function check(ok, text, detail) {
  (results.journeys[journey] ??= []).push({ ok: !!ok, label: text, ...(detail === undefined ? {} : { detail }) });
  if (!ok) results.failures.push(`${journey}: ${text}${detail === undefined ? "" : ` (${JSON.stringify(detail)})`}`);
}
async function guarded(name, fn) {
  journey = name;
  try { await fn(); } catch (e) { check(false, "journey completed without an exception", String(e).split("\n").slice(0, 2).join(" | ")); }
}
async function open(query, hash) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  await page.goto(`${baseUrl}?journey=first&theme=light${query ? `&${query}` : ""}#${hash}`);
  await page.waitForSelector("[data-ngds]");
  await page.waitForTimeout(150);
  return page;
}
const shot = (page, name) => page.screenshot({ path: path.join(outDir, `${label}-${name}.png`), fullPage: true });
const body = (page) => page.locator("body").innerText();
const btn = (page, name) => page.getByRole("button", { name, exact: typeof name === "string" });
const go = (page, hash) => page.evaluate((h) => { window.location.hash = h; }, hash);
const next = async (page, n = 1) => { for (let i = 0; i < n; i += 1) { await btn(page, "Next hub response").click(); await page.waitForTimeout(60); } };
async function tick(locator) { await locator.evaluate((el) => el.scrollIntoView({ block: "center" })); await locator.check(); }
const trace = async (page) => {
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
  await page.locator(".ref-trace").evaluate((d) => { d.open = true; });
  return page.locator('[data-testid="fixture-trace"]').innerText();
};

/* Flow helpers over the real UI, written to work on both builds. */
async function toNode(page, nodeId, garden = "Kitchen Garden") {
  await go(page, "#/start");
  await page.getByRole("heading", { name: /Add (your first|a) node/ }).waitFor();
  await page.getByRole("article").filter({ hasText: "Already running NodeGarden" }).getByRole("button").click();
  await btn(page, `Set up node ${nodeId}`).click();
  await page.getByRole("heading", { name: "Meet your node" }).waitFor();
  const yes = page.getByLabel(/Yes, my board is/);
  if (await yes.count()) await tick(yes);
  if (await page.getByLabel("New garden name").count() === 0 && await page.getByRole("radio", { name: "A new garden" }).count()) await page.getByRole("radio", { name: "A new garden" }).check();
  if (await page.getByLabel("New garden name").count()) {
    await page.getByLabel("New garden name").fill(garden);
    await btn(page, "Create garden").click();
  }
}
async function confirmFirstOpen(page) {
  for (let i = 0; i < 4 && await page.locator(".ref-identify").count(); i += 1) {
    const panel = page.locator(".ref-identify").first();
    for (const box of await panel.getByRole("checkbox").all()) await tick(box);
    await panel.getByRole("button", { name: /^Confirm/ }).click();
    await page.waitForTimeout(40);
  }
}
async function bmeToWiring(page) {
  await btn(page, "Choose what to measure").click();
  await page.locator('[data-tile="air_temperature"]').click();
  await confirmFirstOpen(page);
  await btn(page, "Back to all measurements").click();
  await btn(page, "Continue to wiring").click();
  await page.getByRole("heading", { name: "Connect your sensors" }).waitFor();
}
async function toCheck(page) {
  await tick(page.getByLabel(/USB cable and every power source/));
  await btn(page, "Everything's ready").click();
  await btn(page, "I found every label").click();
  for (let i = 0; i < 40 && await btn(page, "I've done this").count(); i += 1) await btn(page, "I've done this").click();
  for (const box of await page.locator(".ref-checks").getByRole("checkbox").all()) await tick(box);
}
async function powerBack(page) {
  await btn(page, "I've reconnected power").click();
  await page.waitForTimeout(100);
  if (await btn(page, "Check again").count()) await btn(page, "Check again").click();
  else if (await btn(page, "Next hub response").count()) await next(page);
  await page.getByText(/is back with the same ID|is communicating again/).waitFor({ timeout: 8000 });
}
async function wiringToReview(page) {
  await toCheck(page);
  await btn(page, "Everything is checked").click();
  await powerBack(page);
  await btn(page, "Continue to review").click();
  await page.getByRole("heading", { name: /Ready to set up/ }).waitFor();
}

/* ---------------- F1 · 30-pin → 38-pin after the wiring review ---------------- */
await guarded("F1-plan-identity", async () => {
  const page = await open("hw=identical&apply=immediate", "/start");
  await toNode(page, "90A1C4");
  await bmeToWiring(page);
  await wiringToReview(page);
  // The reviewed transition: back to Meet, the board is actually the 38-pin DevKit.
  await go(page, "#/setup/meet");
  await btn(page, "It's a different board").click();
  await page.getByLabel("Board model").selectOption({ label: "ESP32 DevKit 38-pin" });
  await btn(page, "Confirm this board").click();
  // As reviewed: the person continues with sensors again, then reaches Review by the stepper or a link.
  await btn(page, "Choose what to measure").click();
  await page.getByRole("heading", { name: "What do you want to measure?" }).waitFor();
  await go(page, "#/setup/review");
  await page.waitForTimeout(200);
  check(!(await btn(page, "Set up my node").count()), "Review of the 30-pin plan doesn't open for the 38-pin board");
  check(/changed since this wiring plan/.test(await body(page)), "the person is told the plan no longer applies");
  await shot(page, "f1-review-after-board-change");
  await go(page, "#/setup/wiring");
  await page.waitForTimeout(150);
  check(await page.getByRole("heading", { name: "Connect your sensors" }).count() === 0, "Guided Wiring of the old plan is closed too");
  await go(page, "#/setup/measure");
  await page.getByRole("heading", { name: "What do you want to measure?" }).waitFor({ timeout: 5000 });
  check(/needs updating/.test(await body(page)), "Select & Resolve asks for the updated plan");
  await btn(page, "Continue to wiring").click();
  await page.getByRole("heading", { name: "Connect your sensors" }).waitFor();
  check(/ESP32 DevKit 38-pin/.test(await body(page)) && /Your wiring plan changed/.test(await body(page)), "the 38-pin plan from the real planner, changed connections named");
  check(!/POST \/api\/nodes\/90A1C4\/config/.test(await trace(page)), "no configuration was sent for the stale plan");
  await page.close();
});

/* ---------------- F2 · browser USB path where only a hub-USB outcome exists ---------------- */
await guarded("F2-flash-path", async () => {
  const page = await open("hw=hub_usb", "/start");
  await page.getByRole("heading", { name: /Add (your first|a) node/ }).waitFor();
  await page.getByRole("article").filter({ hasText: "Plugged into this computer" }).getByRole("button").click();
  await page.getByRole("heading", { name: "Find your node" }).waitFor();
  await page.getByLabel("Which board is it?").selectOption({ label: "ESP32 DevKit 30-pin" });
  await tick(page.getByLabel("I checked the model printed on my board"));
  await tick(page.getByRole("checkbox", { name: /Install NodeGarden on this board/ }));
  await btn(page, "Install NodeGarden (simulated)").click();
  await page.waitForTimeout(150);
  const text = await body(page);
  check(!/This board is Node B4E62D/.test(text) && !/Matches the board you just installed/.test(text), "no verified identity from another path's fixture");
  check(/Reference limit: no simulated install/.test(text), "the missing combination is stated as a reference limitation");
  await shot(page, "f2-browser-path-limitation");
  await page.close();
  const consent = await open("hw=hub_usb", "/start");
  await consent.getByRole("article").filter({ hasText: "Plugged into your hub" }).getByRole("button").click();
  await consent.getByLabel("Which board is it?").selectOption({ label: "ESP32 DevKit 30-pin" });
  await tick(consent.getByLabel("I checked the model printed on my board"));
  await tick(consent.getByRole("checkbox", { name: /Install NodeGarden on this board/ }));
  await consent.getByLabel("Which board is it?").selectOption({ label: "ESP32 DevKit 38-pin" });
  check(!(await consent.getByRole("checkbox", { name: /Install NodeGarden on this board/ }).isChecked()), "consent belongs to one board: another board asks again");
  await consent.close();
});

/* ---------------- F3 · final check and post-power evidence ---------------- */
await guarded("F3-wiring-gates", async () => {
  const page = await open("hw=identical&pace=step", "/start");
  await toNode(page, "90A1C4");
  await bmeToWiring(page);
  await toCheck(page);
  // Every box ticked, "Everything is checked" not pressed: the stepper must not open Power up.
  check(await page.locator(".ref-phases").getByRole("button", { name: "Power up" }).count() === 0, "Power up stays closed until the final check is finished explicitly");
  await btn(page, "Everything is checked").click();
  await btn(page, "I've reconnected power").click();
  await page.waitForTimeout(150);
  if (await btn(page, "Check again").count()) { await btn(page, "Check again").click(); await page.waitForTimeout(100); }
  check(!/is back with the same ID|is communicating again/.test(await body(page)), "the node's earlier discovery record is not taken as coming back");
  check(await btn(page, "Continue to review").count() === 0, "…so Review stays closed");
  await shot(page, "f3-waiting-for-fresh-announcement");
  await next(page);
  await page.getByText(/is communicating again/).waitFor({ timeout: 5000 });
  check(!/restarted/.test(await body(page)), "a fresh announcement is reported as communication, not as a proven restart");
  await page.close();
});

/* ---------------- F4 · BME280 identity, passive float switch, optional terminals ---------------- */
await guarded("F4-resolution", async () => {
  const page = await open("hw=identical", "/start");
  await toNode(page, "90A1F7"); // reports no chip
  await btn(page, "Choose what to measure").click();
  await page.locator('[data-tile="humidity"]').click();
  await page.locator(".ref-hw").filter({ hasText: "BME280" }).getByRole("button", { name: "This is what I have" }).click();
  check(await page.getByRole("radio", { name: "It looks like this" }).count() === 0 && !/It looks like this:/.test(await page.locator(".ref-identify").innerText()), "shape, labels and voltage are not offered as BME280 identity");
  check(/looks the same but is a different chip/.test(await body(page)), "the look-alike is named from the catalog");
  await shot(page, "f4-bme280-identity");
  await btn(page, "Back to all measurements").click();
  await page.locator('summary', { hasText: "More measurements" }).click();
  await page.locator('[data-tile="water_level_switch"]').click();
  await page.locator(".ref-hw").filter({ hasText: "Low-water switch" }).getByRole("button", { name: "This is what I have" }).click();
  const panel = await page.locator(".ref-identify").innerText();
  check(!/null/.test(panel) && !/powered from/i.test(panel), "no null supply rendered as something to confirm");
  check(/Takes no power/.test(panel), "the float switch is stated as an unpowered contact");
  await page.close();

  const wiring = await open("hw=identical", "/start");
  await toNode(wiring, "90A1C4");
  await bmeToWiring(wiring);
  await tick(wiring.getByLabel(/USB cable and every power source/));
  await btn(wiring, "Everything's ready").click();
  check(await wiring.locator("[data-optional]").count() > 0 && /Only on some modules/.test(await body(wiring)), "orientation does not ask for SDO/CSB the 4-pin module lacks");
  check(/VCC \(or VIN, 3V3\)/.test(await body(wiring)), "aliases shown in orientation, as in guided connection");
  await shot(wiring, "f4-orientation-optional");
  await wiring.close();
});

/* ---------------- F5 · lost response, route away, background completion ---------------- */
await guarded("F5-ambiguous-submission", async () => {
  const page = await open("hw=identical&apply=response_lost&pace=step", "/start");
  await toNode(page, "90A1C4");
  await bmeToWiring(page);
  await wiringToReview(page);
  await btn(page, "Set up my node").click();
  await page.waitForTimeout(150);
  const reconcileUrl = page.url();
  await go(page, "#/"); // route away before the hub answers
  await page.waitForTimeout(150);
  await next(page, 4); // the hub finishes in the background
  await page.goto(reconcileUrl); // browser navigation back to the reconciliation
  await page.waitForSelector("[data-ngds]");
  await next(page);
  await page.waitForTimeout(200);
  const text = await body(page);
  check(!/never arrived/.test(text), "a finished attempt is not reported as 'never arrived'");
  check(/You did it\./.test(text), "reconciliation finds the attempt that completed in the background");
  await shot(page, "f5-reconciled-after-background");
  await go(page, "#/setup/review");
  await page.waitForTimeout(200);
  check(await btn(page, "Set up my node").count() === 0, "reopening Review offers no duplicate submission");
  check(/already sent/.test(await body(page)), "…it presents the existing setup instead");
  const posts = (await trace(page)).split("\n").filter((l) => /^POST \/api\/nodes\/90A1C4\/config/.test(l));
  check(posts.length === 1, "exactly one configuration submission reached the hub", posts.length);
  await page.close();
});

/* ---------------- F7 · reward after an error; populated Garden scope ---------------- */
await guarded("F7-first-data", async () => {
  const page = await open("hw=identical&apply=immediate", "/start");
  await toNode(page, "90A1C4");
  await bmeToWiring(page);
  await wiringToReview(page);
  await btn(page, "Set up my node").click();
  await page.getByRole("heading", { name: "You did it." }).waitFor();
  await btn(page, "Go to my garden").click();
  await page.waitForTimeout(200);
  await btn(page, "Event: sensor error").click();
  await page.waitForTimeout(150);
  await btn(page, "Event without change").click();
  await page.waitForTimeout(200);
  check(await page.locator(".ref-reward").count() === 0, "an unchanged event after a sensor error: no reward");
  await btn(page, "Event: sensor reading").click();
  await page.locator(".ref-reward").waitFor({ timeout: 3000 });
  check(/First reading received/.test(await page.locator(".ref-reward").innerText()), "the genuine reading after the error rewards");
  await page.close();
  const pop = await open("hw=identical&apply=immediate&inst=populated", "/gardens/balcony-garden");
  await btn(pop, "Add a node to Balcony Garden").click();
  await pop.getByRole("article").filter({ hasText: "Already running NodeGarden" }).getByRole("button").click();
  await btn(pop, "Set up node 90A1C4").click();
  await pop.getByRole("heading", { name: "Meet your node" }).waitFor();
  await tick(pop.getByLabel(/Yes, my board is/));
  await bmeToWiring(pop);
  await wiringToReview(pop);
  await btn(pop, "Set up my node").click();
  await pop.getByRole("heading", { name: "You did it." }).waitFor();
  await go(pop, "#/gardens/balcony-garden");
  await pop.waitForTimeout(250);
  check(!/Waiting for first readings|Waiting for the first readings/.test(await body(pop)), "the populated Garden is not 'waiting' as a whole for the new node");
  await shot(pop, "f7-populated-garden-scope");
  await pop.close();
});

/* ---------------- F8 · demo context: direct routes and browser navigation ---------------- */
await guarded("F8-demo-isolation", async () => {
  const page = await open("ctx=demo", "/start/garden");
  await page.waitForTimeout(150);
  check(await page.getByLabel("Garden name").count() === 0 && /Leave the demo first/.test(await body(page)), "direct link to a setup route in the demo: explicit exit required");
  await shot(page, "f8-demo-guard");
  await go(page, "#/");
  await page.waitForTimeout(150);
  await go(page, "#/setup/discover");
  await page.waitForTimeout(150);
  await page.goBack();
  await page.goForward();
  await page.waitForTimeout(150);
  check(await page.getByRole("heading", { name: "Find your node" }).count() === 0, "browser navigation into setup from the demo: still guarded");
  check(!/POST \/api\/gardens/.test(await trace(page)), "no installation change from the demo context");
  await btn(page, "Leave the demo and continue").click();
  await page.waitForTimeout(150);
  check(await page.getByRole("heading", { name: "Find your node" }).count() === 1, "after the explicit exit the setup route opens");
  await page.close();
});

/* ---------------- F9 · Bootstrap scenario change ---------------- */
await guarded("F9-bootstrap-scenario", async () => {
  const page = await open("boot=ready_later_boot&pace=step", "/bootstrap");
  check(/NodeGarden is set up/.test(await body(page)), "scenario A: Ready");
  await page.locator(".ref-band__controls").evaluate((d) => { d.open = true; });
  await page.getByLabel("Bootstrap status").selectOption("terminal_storage");
  await page.waitForTimeout(200);
  const text = await body(page);
  check(!/NodeGarden is set up/.test(text) && /needs your attention/.test(text), "scenario B shows its own verdict, not A's Ready");
  check(/fixture status answer 1 of/.test(text), "a new polling sequence started");
  await shot(page, "f9-bootstrap-scenario-change");
  await page.close();
});

const total = Object.values(results.journeys).flat().length;
const failed = results.failures.length;
results.summary = { total, passed: total - failed, failed, journeysFailing: Object.entries(results.journeys).filter(([, c]) => c.some((x) => !x.ok)).map(([k]) => k) };
await writeFile(path.join(outDir, `r1-${label}-results.json`), `${JSON.stringify(results, null, 2)}\n`);
console.log(`${failed ? "FAIL" : "PASS"} ds-v2-first-r1-evidence [${label}]: ${total - failed}/${total} checks; journeys failing: ${results.summary.journeysFailing.join(", ") || "none"}`);
for (const f of results.failures) console.log(`  ✗ ${f.slice(0, 220)}`);
await browser.close();
process.exit(failed ? 1 : 0);
