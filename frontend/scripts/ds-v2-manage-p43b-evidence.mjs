/** P4.3b · Shared P3 editing and read-only wiring. Run against the static reference build with the same Chromium
 * and Playwright settings as ds-v2-manage-p42-evidence.mjs. */
import { createServer } from "node:http";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [dist, out] = process.argv.slice(2);
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE ?? "playwright");
await mkdir(out, { recursive: true });
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2" };
const server = createServer(async (req, res) => {
  const name = new URL(req.url, "http://localhost").pathname;
  if (name === "/favicon.ico") return res.writeHead(204).end();
  try {
    const body = await readFile(path.join(dist, name));
    res.writeHead(200, { "content-type": types[path.extname(name)] }).end(body);
  } catch { res.writeHead(404).end(); }
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
const base = `http://127.0.0.1:${server.address().port}/daily.html?journey=manage&pace=step`;
const checks = [], errors = [];
function check(ok, label, detail) {
  checks.push({ label, ok: !!ok, ...(!ok && { detail }) });
  if (!ok) console.error("FAIL", label, detail);
}
const board = (p) => p.locator(".ref-nc");
const card = (p, name) => board(p).getByRole("region", { name });
const button = (p, name) => p.getByRole("button", { name, exact: true });
const click = (p, name) => button(p, name).click();
const next = (p) => click(p, "Next hub response");
const text = (p) => board(p).innerText();
const value = (p) => board(p).locator("[data-interval]").getAttribute("data-interval");
const phase = (p) => board(p).getAttribute("data-phase");
const fits = (p) => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
  [...document.querySelectorAll(".ref-nc, .ref-nc__card, .ref-nc form, .ref-nc__head")].every((e) => e.scrollWidth <= e.clientWidth + 1));

async function shot(p, name) {
  await p.evaluate(() => document.fonts.ready);
  await p.waitForTimeout(240);
  await p.screenshot({ path: path.join(out, name + ".png"), fullPage: true, animations: "disabled" });
}
async function open(width, theme, id = "90723c", reduced = false, options = "") {
  const p = await browser.newPage({
    viewport: { width, height: width === 1440 ? 900 : width === 390 ? 844 : 568 },
    isMobile: width < 1000, hasTouch: width < 1000, reducedMotion: reduced ? "reduce" : "no-preference",
  });
  p.setDefaultTimeout(6000);
  p.on("pageerror", (e) => { errors.push(String(e)); console.error(e); });
  p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  p.on("request", (r) => { if (!r.url().startsWith("http://127.0.0.1:") || /\/api\//.test(r.url())) errors.push(r.url()); });
  await p.goto(`${base}&theme=${theme}${options}#/nodes/${id}?tab=configuration`);
  await board(p).waitFor();
  await p.evaluate(() => document.fonts.ready);
  return p;
}
async function tab(p, name) {
  await p.getByRole("tab", { name, exact: true }).click();
  await p.getByRole("tab", { name, selected: true }).waitFor();
}
async function test(name, run) {
  try { await run(); } catch (error) { check(false, name, String(error).slice(0, 350)); }
}
const edit = async p => {await click(p, "Edit sensors and wiring");
  await p.locator(".ref-measure").waitFor()};
async function remove(p) {
  await edit(p);
  await toggle(p, "water_level_switch");
  await click(p, "Continue to wiring");
}
async function wire(p, identical = false) {
  await tab(p, "Full plan");
  await p.locator('.ref-fullplan').getByLabel("All power is disconnected.").first().check();
  await click(p, "Continue to final check");
  await click(p, "Everything is checked");
  await click(p, "Power is back on");
  await next(p);
  await click(p, "Continue");
  await (identical ? p.getByText("No new device settings") : button(p, "Apply changes")).waitFor();
}
const gotoPlan = async p => { await p.getByText("View wiring", { exact: true }).click(); await p.locator("[data-stored-plan]").waitFor(); };
const applied = p => card(p, "Sensors & wiring").locator("li");
const title = p => p.locator("#page-title");
const chosen = p => p.locator('[data-tile][aria-pressed=true]');
const apply = async p => { await click(p, "Apply changes"); await p.locator(".ref-apply").waitFor(); };
const back = async p => { await p.getByText("Back to Configuration", { exact: true }).click(); await board(p).waitFor(); };
const stage = (p, view) => p.locator('.ref-apply[data-view="' + view + '"]').waitFor();
const fit = p => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
  [...document.querySelectorAll(".ref-workspace, .ref-workspace > :not(.ref-hero, .ref-done__hero), .ref-mgrid, .ref-pcard, .ref-living")].every(e => e.scrollWidth <= e.clientWidth + 1));
async function toggle(p, name) {
  const item = p.locator('[data-tile="' + name + '"]');
  if (!await item.isVisible()) await p.locator(".ref-explore summary").click();
  await item.click();
}
async function confirm(p) {
  await p.getByRole("button", { name: /^Confirm (sensor|soil|capacitive)/i }).first().click();
  await p.locator("[data-continue]").waitFor();
}
async function grid(p, measurement) {
  const item = p.locator('[data-hw="' + measurement + '"]');
  await item.click();
  if (await p.locator("[data-instance-row]").isVisible()) await p.locator("[data-instance-row]").first().click();
}
async function guided(p) {
  await p.locator(".ref-guided").getByLabel("All power is disconnected.").check();
  await click(p, "Everything's ready");
  check((await p.getByRole("link", { name: "your board", exact: true }).getAttribute("href")).includes("90723c?tab=configuration"), "board check stays in the registration");
  await click(p, "I've found the connections");
  let n = 0;
  while (await button(p, "Connected").isVisible() && n++ < 40) await click(p, "Connected");
  check(n > 1 && n < 40, "complete guided connection sequence", n);
  await click(p, "Everything is checked");
  await click(p, "Power is back on");
  check(!await button(p, "Continue").isVisible(), "fresh announcement required");
  await next(p);
  await click(p, "Continue");
  await button(p, "Apply changes").waitFor();
}

for (const width of [320,390,1440]) for (const theme of ["light", "dark"]) {
  const tag = width + "-" + theme;
  await test(tag, async () => {
    const p = await open(width,theme, "90723c",true, "&apply=delayed");
    const config = card(p, "Sensors & wiring");
    check(await fits(p) && await applied(p).count() === 3 && await config.locator("a,button").count() === 2,tag+" · compact entry");
    await shot(p, "board-"+tag);
    await gotoPlan(p);
    check(await fit(p) && await p.locator(".ref-fullplan [data-device]").count() === 3 &&
      await p.locator(".ref-fullplan [data-role=part]").count() === 1 && !await p.locator("input[type=checkbox]:visible").count(),tag+" · full stored plan, resistor, no attestation");
    if (width === 390 || theme === "dark") await shot(p, "stored-"+tag);
    await tab(p, "Connections");
    await click(p, "Next connection");
    check(await fit(p) && await p.locator(".ref-living").count() === 1 && !await button(p, "Connected").count(),tag+" · inspect without marking connected");
    if (theme === "light") await shot(p, "inspect-"+tag);
    await p.locator("[data-stored-plan] > a").click();
    check(await phase(p) === "in_sync" && !(await p.locator("[data-testid=configuration-trace]").textContent()).includes("POST"), tag+" · applied revision unchanged by inspection");
    const entry = button(p, "Edit sensors and wiring");
    if (width === 1440) { await entry.focus(); await p.keyboard.press("Enter"); }
    else await entry.tap();
    await title(p).waitFor();
    check(await chosen(p).count() === 3 && await p.locator("[data-continue]").isDisabled() &&
      await fit(p) && await title(p).evaluate(e => e === document.activeElement),tag+" · selected, no-op, focus");
    await shot(p, "measure-"+tag);
    await toggle(p, "water_level_switch");
    await click(p, "Continue to wiring");
    check(await fit(p) && await button(p, "Everything's ready").isDisabled(),tag+" · power guard");
    if (width === 390 && theme === "light") await guided(p);
    else await wire(p);
    check(await fit(p) && /Remove/.test(await p.locator(".ref-rv").innerText()) && !await p.locator('a[href="#/setup/meet"]').count(),tag+" · Review removal in place");
    if (theme === "light") await shot(p, "review-"+tag);
    await apply(p);
    await stage(p, "working");
    check(await fit(p) && await p.locator(".ref-done__aura").evaluateAll(els => els.length === 3 && els.every(e => !e.getAnimations().length)),tag+" · reduced motion Apply");
    if (theme === "dark") await shot(p, "apply-"+tag);
    await back(p);
    check(!await p.getByText(/Setting up Reservoir/).count(), tag + " · no registration notice");
    check(await phase(p) === "pending_delivery" && await applied(p).count() === 3 && await button(p, "Change").isDisabled(), tag+" · last confirmed while pending");
    await p.getByText("Resume Apply").click();
    const op = p.url().split("op=")[1];
    await click(p, "Simulate reload");
    await next(p);
    await stage(p, "working");
    check(p.url().includes("op="+op),tag+" · same operation on reload");
    for(let i=0;i<3;i++) await next(p);
    await stage(p, "succeeded");
    if (width === 390) await shot(p, "confirmed-"+tag);
    await back(p);
    check(p.url().endsWith("/90723c?tab=configuration") && await phase(p) === "in_sync" && await applied(p).count() === 2 &&
      (await text(p)).includes("revision 4") && await value(p) === "30",tag+" · same node, confirmed change");
    await gotoPlan(p);
    check(await p.locator(".ref-fullplan [data-device]").count() === 2,tag+" · applied plan replaced");
    await p.close();
  });
}

await test("discard", async () => {
  const p = await open(390, "dark");
  await edit(p);
  await toggle(p, "ph");
  const prompt = p.waitForEvent("dialog").then(async d => {
    const message = d.message();
    await d.dismiss();
    return message;
  });
  await p.evaluate(() => history.back());
  check(/Discard your hardware changes/.test(await prompt), "Back prompts before discarding");
  await p.waitForURL(/setup\/measure/);
  check(await chosen(p).count() === 2, "dismissal keeps the draft");
  await click(p, "Cancel");
  await click(p, "Keep editing");
  check(await chosen(p).count() === 2, "cancel can keep draft");
  await click(p, "Cancel");
  await click(p, "Discard changes");
  await board(p).waitFor();
  check(await applied(p).count() === 3 && await phase(p) === "in_sync", "discard leaves original three sensors");
  await edit(p);
  await click(p, "Cancel");
  await board(p).waitFor();
  check(!/POST/.test(await p.locator("[data-testid=configuration-trace]").textContent()), "no-op cancels without writes");
  await p.close();
});
await test("multi-output", async () => {
  const p = await open(390, "light", "41d0a3",true, "&ws=small");
  check(await applied(p).count() === 1, "one BME280");
  await edit(p);
  check(await chosen(p).count() === 3, "three selected outputs");
  await toggle(p, "humidity");
  check(await p.locator("[data-continue]").isDisabled() && /still reports/.test(await p.locator(".ref-measure").innerText()), "one output cannot silently drop shared hardware");
  await toggle(p, "humidity");
  await toggle(p, "soil_moisture");
  await grid(p, "soil_moisture");
  await confirm(p);
  await click(p, "Continue to wiring");
  await wire(p);
  check(await p.locator(".ref-rv-tile").count() === 4 && await p.locator(".ref-freq select").count() === 2, "added sensor and retained three BME280 outputs");
  await shot(p, "added-390");
  await apply(p);
  await stage(p, "succeeded");
  await back(p);
  check(await applied(p).count() === 2, "addition confirmed");
  await p.close();
});
await test("copies", async () => {
  const p = await open(1440, "light", "4f21a0");
  await edit(p);
  await p.locator('[data-hw="soil_moisture"]').click();
  await p.locator('[data-manage-add="soil_moisture"]').click();
  await confirm(p);
  await click(p, "Continue to wiring");
  await wire(p);
  await p.locator(".ref-freq summary").click();
  const inputs = p.locator(".ref-freq select");
  const values = await inputs.evaluateAll(nodes=>nodes.map(n=>n.value));
  check(values.sort().join(",") === "30,30,45", "custom interval retained beside new default",values);
  await shot(p, "duplicates-1440");
  await apply(p);
  await stage(p, "succeeded");
  await back(p);
  check(await applied(p).count() === 3 && await value(p) === "mixed" && await board(p).locator('[data-instance$="#2"]').count() === 1, "two distinct soil devices");
  await edit(p);
  check(await p.locator('[data-hw-count="2"]').count() === 1, "duplicate instances round trip");
  await p.close();
});
await test("model", async () => {
  const p = await open(390, "dark", "3a11f0");
  await edit(p);
  await grid(p, "ec");
  await click(p, "Choose different hardware");
  await p.locator('label:has(input[value="ec_budget_tds_analog_compatible"])').click();
  if (await p.locator("[data-continue]").isVisible()) await grid(p, "ec");
  await confirm(p);
  check(await chosen(p).count() === 1 && await p.locator("[data-continue]").isEnabled(), "same measurement, new model");
  await click(p, "Continue to wiring");
  await wire(p,true);
  const summary = await p.getByRole("region",{name:"Hardware changes"}).innerText();
  check(/Add/.test(summary) && /Remove/.test(summary), "replacement names old and new devices",summary);
  check(!await button(p, "Apply changes").count() && /No new device settings/.test(await p.locator(".ref-rv").innerText()), "model-only identical runtime payload cannot create revision");
  await shot(p, "replacement-390");
  await p.locator(".ref-freq summary").click();
  await p.locator(".ref-freq select").first().selectOption("60");
  await apply(p);
  await stage(p, "succeeded");
  await back(p);
  check(await applied(p).first().getAttribute("data-instance") === "ec_budget_tds_analog_compatible#1", "replacement has new physical identity");
  await p.close();
});
await test("conflict", async () => {
  const p = await open(390, "light", "3a11f0");
  await edit(p);
  await toggle(p, "ph");
  await grid(p, "ph");
  await confirm(p);
  await click(p, "Continue to wiring");
  await p.getByText("Technical details",{exact:true}).first().waitFor();
  check(p.url().includes("/setup/measure") && /recipe_compatibility_conflict/.test(await p.locator(".ref-measure").textContent()), "planner refuses pH and EC");
  await shot(p, "conflict-390");
  await p.close();
});
for (const mode of ["manual", "missing", "conflict", "legacy"]) await test("evidence-"+mode, async () => {
  const p = await open(390, "dark", "90723c",true, "&plans="+mode);
  if (mode === "missing"||mode === "conflict") {
    await click(p, "Edit sensors and wiring");
    await title(p).waitFor();
    check(!await p.locator(".ref-measure").count() && /Check your board/.test(await title(p).innerText()),mode+" · board resolution required");
    if (mode === "missing") {
      await click(p, "Check for a fresh board report");
      await click(p, "Yes, that’s my board");
      await p.locator(".ref-measure").waitFor();
      check(await chosen(p).count() === 3, "new matching report permits edit after confirmation");
    } else check(!await button(p, "Yes, that’s my board").count(), "contradiction cannot be overridden");
  } else {
    check(await button(p, "Edit sensors and wiring").isDisabled() && (mode === "manual" ? !await p.locator(".ref-nc__wiring").getAttribute("href") : /cannot preserve/.test(await text(p))),mode+" · no unsafe edit");
  }
  if (mode!=="missing") await shot(p, "evidence-"+mode);
  await p.close();
});

for (const [scenario, end, steps] of [
  ["response_lost", "succeeded",2],["config_pending", "succeeded",1],["rejected", "rejected",1],
  ["expired", "expired",2],["superseded", "superseded",1],["hub_disconnect", "unknown",1],["lost_ack_observed", "succeeded",2]
]) await test(scenario, async () => {
  const p = await open(390, "dark", "90723c",true, "&apply="+scenario);
  await remove(p);
  await wire(p);
  await apply(p);
  if (scenario === "response_lost") {
    await stage(p, "unknown");
    check(p.url().includes("reconcile=90723C") && p.url().includes("req="), "lost response holds request key");
    await shot(p, "lost-response");
    await click(p, "Simulate reload");
    await stage(p, "unknown");
  }
  if (scenario === "config_pending") check(p.url().includes("resumed=1"), "409 adopts running attempt");
  for(let i=0;i<steps;i++) await next(p);
  await stage(p,end);
  if (scenario === "response_lost") check(p.url().includes("reconciled=1"), "reload finds persisted operation after lost response");
  if (end!=="succeeded") await shot(p,scenario);
  await back(p);
  const phaseNow = await phase(p);
  check(phaseNow === (end === "succeeded"?"in_sync":end) && await applied(p).count() === (end === "succeeded"?2:3),scenario+" · applied revision evidence",phaseNow);
  check(!await p.locator('[data-band-operation="cmd-0002"]').count(),scenario+" · no duplicate");
  await p.close();
});
await test("changed fingerprint", async () => {
  const p = await open(390, "light", "90723c",true, "&apply=plan_changed");
  await remove(p);
  await wire(p);
  await apply(p);
  await stage(p, "plan_changed");
  check(await p.locator("[data-band-operation]").count() === 0, "409 creates no operation");
  await click(p, "Review the updated wiring");
  await p.getByRole("button",{name:/My board matches/}).click();
  check(await button(p, "Everything's ready").isDisabled(), "changed fingerprint requires new power-off and review");
  await shot(p, "changed-plan");
  await wire(p);
  await apply(p);
  await stage(p, "working");
  for(let i=0;i<4;i++)await next(p);
  await stage(p, "succeeded");
  await back(p);
  check((await text(p)).includes("revision 4"), "one new revision after complete re-review");
  await p.close();
});
await test("historical", async () => {
  const p = await open(390, "light");
  await click(p, "Disconnect hub");
  await gotoPlan(p);
  check(/Historical plan/.test(await p.locator("[data-stored-plan]").innerText()), "historical plan explicitly labelled");
  await shot(p, "historical");
  await p.close();
});
check(!errors.length, "no console errors or network data requests", errors);
const passed = checks.filter((c) => c.ok).length;
await writeFile(path.join(out, "results.json"), JSON.stringify({ chromium: browser.version(), passed, total: checks.length, checks }, null, 2) + "\n");
console.log(`P4.3b · ${passed}/${checks.length}`);
await browser.close();
server.close();
if (passed !== checks.length) process.exitCode = 1;
