/**
 * P3-R2 Chromium reproductions of the defects the independent R1 recheck
 * left partially resolved (F4, F5).
 *
 * NOT a CI test. The same journeys run against two builds:
 *  - the R1 build (c8cbefa): each journey should FAIL, i.e. the defect
 *    reproduces in the real UI;
 *  - the corrected build: each journey should PASS.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-r2-evidence.mjs <base>/daily.html <out-dir> [label]
 *
 * F7 (waiting eligibility) is a projection rule: the reference has no UI
 * path that puts a node out of contact or makes its applied configuration
 * unknown, so it is verified at model level by test:ds-v2-first-r2.
 * Scope: Chromium, fixture hub, synthetic interaction.
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [baseUrl, outDir = "ds-v2-first-r2-evidence", label = "build"] = process.argv.slice(2);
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

/** Bring the submission area into view (the setup page scrolls inside its layout). */
const reveal = async (page, text) => { const t = page.getByText(text).first(); if (await t.count()) await t.scrollIntoViewIfNeeded(); };
const configPosts = async (page) => (await trace(page)).split("\n").filter((l) => /201 cmd-/.test(l) && /config/.test(l));

/* ---------------- F4 · exact-model evidence for one model, then another model ---------------- */
await guarded("F4-model-binding", async () => {
  const page = await open("hw=identical&apply=immediate", "/start");
  await toNode(page, "90A1F7"); // reports no chip: identification is the person's
  await btn(page, "Choose what to measure").click();
  await page.locator('[data-tile="light"]').click();
  await page.locator(".ref-hw").filter({ hasText: "BH1750" }).getByRole("button", { name: "This is what I have" }).click();
  const panel = page.locator(".ref-identify").first();
  await panel.getByRole("radio", { name: "I have this exact model" }).check();
  await panel.getByRole("radio", { name: "ROHM BH1750FVI", exact: true }).check();
  for (const box of await panel.getByRole("checkbox").all()) await tick(box);
  check(await panel.getByRole("button", { name: /^Confirm/ }).isEnabled(), "ROHM BH1750FVI: every check ticked, Confirm available");
  // The reproduction: another model is selected.
  await panel.getByRole("radio", { name: "Generic GY-302 breakout", exact: true }).check();
  await page.waitForTimeout(80);
  const identity = panel.locator('[data-checks="identity"]').getByRole("checkbox");
  check(await identity.count() === 1 && !(await identity.first().isChecked()), "the GY-302's identity check is not ticked by the ROHM answer");
  check(!(await panel.getByRole("button", { name: /^Confirm/ }).isEnabled()), "…so the GY-302 can't be confirmed from it");
  const fit = panel.locator('[data-checks="breakout"]').getByRole("checkbox");
  let fitTicked = 0;
  for (const box of await fit.all()) if (await box.isChecked()) fitTicked += 1;
  check(fitTicked === await fit.count() && fitTicked > 0, "labels and supply, which don't depend on the model, stay ticked", fitTicked);
  await shot(page, "f4-model-switched");
  await tick(identity.first());
  await panel.getByRole("button", { name: /^Confirm/ }).click();
  await page.waitForTimeout(80);
  check(/confirmed as Generic GY-302 breakout/.test(await body(page)), "confirmed as the model whose own check was ticked");
  await btn(page, "Check again").click();
  await page.waitForTimeout(80);
  const again = page.locator(".ref-identify").first();
  let stillTicked = 0;
  for (const box of await again.getByRole("checkbox").all()) if (await box.isChecked()) stillTicked += 1;
  check(stillTicked === 0, "Check again starts from nothing ticked", stillTicked);
  await page.close();
});

/* ---------------- F5 · successful setup, then 30 s → 60 s ---------------- */
await guarded("F5-edited-after-success", async () => {
  const page = await open("hw=identical&apply=immediate", "/start");
  await toNode(page, "90A1C4");
  await bmeToWiring(page);
  await wiringToReview(page);
  await btn(page, "Set up my node").click();
  await page.getByText("You did it.").waitFor({ timeout: 8000 });
  await go(page, "#/setup/review");
  await page.waitForTimeout(150);
  check(await btn(page, "Set up my node").count() === 0 && /See the result/.test(await body(page)), "unchanged: the existing outcome, no second submission");
  await page.getByText("Adjust per sensor").click();
  await page.locator(".ref-review select").first().selectOption("60");
  await page.waitForTimeout(100);
  check(await btn(page, "Apply these changes").count() === 1, "edited interval: an explicit 'Apply these changes'");
  check(/You changed this setup/.test(await body(page)), "…the earlier outcome is named as earlier");
  await reveal(page, /You changed this setup|This setup was already sent/);
  await shot(page, "f5-edited-after-success");
  if (await btn(page, "Apply these changes").count()) await btn(page, "Apply these changes").click();
  await page.waitForTimeout(200);
  const posts = await configPosts(page);
  check(posts.some((l) => /cmd-0002 v2/.test(l)), "a new configuration revision (cmd-0002, v2) was created for the change", posts.map((l) => l.slice(0, 80)));
  await go(page, "#/setup/review");
  await page.waitForTimeout(150);
  check(await btn(page, "Apply these changes").count() === 0 && await btn(page, "Set up again with these settings").count() === 0, "the applied change isn't offered again");
  await page.close();
});

/* ---------------- F5 · resumed 409 config_pending, completed, Review reopened ---------------- */
await guarded("F5-recovered-config-pending", async () => {
  const page = await open("hw=identical&apply=config_pending&pace=step", "/start");
  await toNode(page, "90A1C4");
  await bmeToWiring(page);
  await wiringToReview(page);
  await btn(page, "Set up my node").click();
  await page.waitForTimeout(150);
  check(/already running/.test(await body(page)), "409 config_pending: Apply follows the running attempt");
  await next(page, 3);
  await page.getByText("You did it.").waitFor({ timeout: 8000 });
  await go(page, "#/setup/review");
  await page.waitForTimeout(150);
  const offered = ["Set up my node", "Set up again with these settings", "Apply these changes"];
  let any = 0;
  for (const name of offered) any += await btn(page, name).count();
  check(any === 0, "unchanged Review after the recovered attempt offers no submission", any);
  check(/already sent/.test(await body(page)), "…it presents the recovered attempt's outcome");
  await reveal(page, /This setup was already sent|Set up my node/);
  await shot(page, "f5-recovered-review");
  for (const name of offered) if (await btn(page, name).count()) { await btn(page, name).click(); break; }
  await page.waitForTimeout(200);
  check(!(await configPosts(page)).some((l) => /cmd-0002/.test(l)), "no cmd-0002 is created");
  await page.close();
});

const total = Object.values(results.journeys).flat().length;
const failed = results.failures.length;
results.summary = { total, passed: total - failed, failed, journeysFailing: Object.entries(results.journeys).filter(([, c]) => c.some((x) => !x.ok)).map(([k]) => k) };
await writeFile(path.join(outDir, `r2-${label}-results.json`), `${JSON.stringify(results, null, 2)}\n`);
console.log(`${failed ? "FAIL" : "PASS"} ds-v2-first-r2-evidence [${label}]: ${total - failed}/${total} checks; journeys failing: ${results.summary.journeysFailing.join(", ") || "none"}`);
for (const f of results.failures) console.log(`  ✗ ${f.slice(0, 220)}`);
await browser.close();
process.exit(failed ? 1 : 0);
