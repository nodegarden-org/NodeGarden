/** W07.1–2. Run against the static reference build with the same Chromium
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
const frequency = (p) => card(p, "Reading frequency");
const field = (p, name) => p.getByLabel(name, { exact: true });
const button = (p, name) => p.getByRole("button", { name, exact: true });
const click = (p, name) => button(p, name).click();
const next = (p) => click(p, "Next hub response");
const text = (p) => board(p).innerText();
const value = (p) => board(p).locator("[data-interval]").getAttribute("data-interval");
const phase = (p) => board(p).getAttribute("data-phase");
const fits = (p) => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
  [...document.querySelectorAll(".ref-nc, .ref-nc__card, .ref-nc form, .ref-nc__head")].every((e) => e.scrollWidth <= e.clientWidth + 1));
async function controls(p, label, v) {
  const summary = p.locator(".ref-band__controls > summary");
  await summary.click();
  await field(p, label).selectOption(v);
  await summary.click();
}
async function shot(p, name) {
  await p.evaluate(() => document.fonts.ready);
  await p.waitForTimeout(240);
  await p.screenshot({ path: path.join(out, name + ".png"), fullPage: true, animations: "disabled" });
}
async function open(width, theme, id = "90723c", reduced = false) {
  const p = await browser.newPage({
    viewport: { width, height: width === 1440 ? 900 : width === 390 ? 844 : 568 },
    isMobile: width < 1000, hasTouch: width < 1000, reducedMotion: reduced ? "reduce" : "no-preference",
  });
  p.setDefaultTimeout(4500);
  p.on("pageerror", (e) => errors.push(String(e)));
  p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  p.on("request", (r) => { if (!r.url().startsWith("http://127.0.0.1:") || /\/api\//.test(r.url())) errors.push(r.url()); });
  await p.goto(`${base}&theme=${theme}#/nodes/${id}?tab=configuration`);
  await board(p).waitFor();
  await p.evaluate(() => document.fonts.ready);
  return p;
}
async function header(p) {
  await p.waitForTimeout(300);
  return p.evaluate(() => [".ref-node-anchor", ".ref-board-head", ".ngds-tablist"].map((sel) => {
    const el = document.querySelector(sel), b = el.getBoundingClientRect();
    return [el.innerText, Math.round(b.x + scrollX), Math.round(b.y + scrollY), Math.round(b.width), Math.round(b.height)];
  }));
}
async function tab(p, name) {
  await p.getByRole("tab", { name, exact: true }).click();
  await p.getByRole("tab", { name, selected: true }).waitFor();
}
async function test(name, run) {
  try { await run(); } catch (error) { check(false, name, String(error).slice(0, 600)); }
}
async function change(p, seconds) {
  await click(p, "Change");
  await frequency(p).locator("select").first().selectOption(String(seconds));
  await click(p, "Save");
}

for (const width of [320, 390, 1440]) for (const theme of ["light", "dark"]) {
  const tag = width + "-" + theme;
  await test(tag, async () => {
    const p = await open(width, theme);
    const before = await header(p);
    check(await phase(p) === "in_sync" && await value(p) === "30" && await fits(p), tag + " · applied");
    check(await board(p).locator("details[open]").count() === 0 && await card(p, "Sensors & wiring").locator("li").count() === 3, tag + " · compact cards");
    await shot(p, "board-" + tag);
    for (const name of ["Overview", "Measurements", "Configuration"]) {
      await tab(p, name);
      const after = await header(p);
      check(JSON.stringify(before) === JSON.stringify(after), tag + " · stable header on " + name, { before, after });
    }
    if (width === 1440) {
      await button(p, "Edit").focus();
      await p.keyboard.press("Enter");
    } else await button(p, "Edit").tap();
    await field(p, "Name").fill("Unconfirmed");
    check(await fits(p) && !(await p.locator("h1").innerText()).includes("Unconfirmed"), tag + " · draft stays local");
    if (theme === "light") await shot(p, "identity-" + tag);
    await click(p, "Cancel");
    check(!(await text(p)).includes("Unconfirmed"), tag + " · cancel");
    await p.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
    await click(p, "Change");
    await frequency(p).locator("summary").click();
    await p.waitForTimeout(120);
    check(await button(p, "Edit").evaluate((e) => e.offsetHeight < 55) &&
      await p.locator("h1").evaluate((e) => e.getBoundingClientRect().right <= innerWidth && e.clientWidth >= e.scrollWidth - 1 && e.clientWidth > 70), tag + " · enlarged header and action");
    check(await fits(p) && await frequency(p).locator("select").count() === 4, tag + " · enlarged per-device editor");
    if (theme === "dark") await shot(p, "enlarged-" + tag);
    await click(p, "Cancel");
    await click(p, "Edit");
    check(await fits(p), tag + " · enlarged identity");
    await click(p, "Cancel");
    await p.close();
  });
}
await test("metadata", async () => {
  const p = await open(390, "light");
  await click(p, "Edit");
  await field(p, "Name").fill("   ");
  check(await button(p, "Save").isDisabled(), "empty name");
  await field(p, "Name").fill("Water tank");
  await field(p, "Garden").selectOption("backyard");
  check(await field(p, "System").inputValue() === "" && !/Tower/.test(await field(p, "System").textContent()) &&
    /history moves/.test(await text(p)), "Garden clears incompatible assignment and explains retention");
  await field(p, "System").selectOption("raised-bed");
  await click(p, "Save");
  check(/Reservoir Node/.test(await text(p)) && !/Water tank/.test(await text(p)), "wait for snapshot");
  await next(p);
  check(/Water tank/.test(await p.locator("h1").innerText()) && /Raised Bed/.test(await p.locator(".ref-board-head").innerText()) &&
    await phase(p) === "in_sync" && !/POST/.test(await p.locator('[data-testid="configuration-trace"]').textContent()), "PATCH only, shared placement");
  await shot(p, "moved-390");
  await controls(p, "Identity response", "refused");
  await click(p, "Edit");
  await field(p, "Garden").selectOption("terrace");
  await field(p, "System").selectOption("nft-lettuce");
  await click(p, "Save");
  await next(p);
  check(/System does not belong/.test(await text(p)) && /Raised Bed/.test(await text(p)), "422 leaves the old snapshot");
  await shot(p, "refused-390");
  await controls(p, "Identity response", "lost");
  await click(p, "Edit");
  await field(p, "Name").fill("Pump");
  await click(p, "Save");
  await next(p);
  check(/No answer/.test(await text(p)) && await button(p, "Edit").isDisabled() && /Water tank/.test(await text(p)), "uncertain PATCH holds");
  await click(p, "Simulate reload");
  await next(p);
  check((await p.locator("h1").innerText()) === "Pump" && await value(p) === "30", "metadata read back after reload");
  await p.close();
});
await test("apply", async () => {
  const p = await open(390, "dark", "90723c", true);
  await change(p, 60);
  check(await phase(p) === "pending_delivery" && await value(p) === "30" && /1 minute/.test(await text(p)), "201 preserves applied");
  check(await button(p, "Change").isDisabled() && await p.locator(".ref-done__spin").evaluateAll((els) => els.length > 0 && els.every((el) => getComputedStyle(el).animationName === "none")), "busy and reduced motion");
  await shot(p, "pending-390");
  await next(p);
  await tab(p, "Overview");
  await tab(p, "Configuration");
  await click(p, "Simulate reload");
  check(await phase(p) === "pending_ack" && await value(p) === "30", "resume same pending ack");
  await shot(p, "ack-390");
  await click(p, "Disconnect hub");
  await next(p);
  check(await phase(p) === "historical" && await button(p, "Edit").isDisabled() && await value(p) === "30", "historical evidence");
  await shot(p, "historical-390");
  await click(p, "Reconnect hub");
  await next(p);
  check(await phase(p) === "in_sync" && await value(p) === "60" && /confirmed revision 4/.test(await text(p)), "only confirmed revision promoted");
  check((await p.locator('[data-testid="configuration-trace"]').textContent()).split("201").length === 2, "one accepted submission");
  await shot(p, "confirmed-390");
  await p.close();
});
for (const outcome of ["rejected", "unknown", "expired"]) await test(outcome, async () => {
  const p = await open(320, "light");
  await controls(p, "Interval outcome", outcome);
  await change(p, 60);
  await next(p);
  await next(p);
  check(await phase(p) === outcome && await value(p) === "30" && await fits(p), outcome + " · previous applied value");
  check((await button(p, "Change").isDisabled()) === (outcome === "unknown"), outcome + " · remedy");
  await shot(p, outcome + "-320");
  await p.close();
});
for (const id of ["2b9d55", "71e4c9"]) await test(id, async () => {
  const p = await open(390, "dark", id);
  check(await board(p).locator("li").count() === 1 && /BME280/.test(await text(p)), id + " · one device");
  await click(p, "Change");
  const select = frequency(p).locator("select");
  check(await select.count() === 1 && await select.locator("option").count() === 2, id + " · one battery interval");
  await select.selectOption("900");
  await click(p, "Save");
  check(await phase(p) === "queued" && await value(p) === "300", id + " · queued");
  await shot(p, "queued-" + id);
  await next(p);
  await next(p);
  check(await value(p) === "900", id + " · confirmed after simulated contact");
  await p.close();
});
await test("mixed", async () => {
  const p = await open(1440, "light", "5c02b7");
  check(await value(p) === "mixed", "different intervals");
  await click(p, "Change");
  await frequency(p).locator("summary").click();
  const fields = frequency(p).locator("select");
  check(await fields.nth(2).inputValue() === "45", "preserve custom interval");
  await fields.nth(1).selectOption("60");
  await frequency(p).evaluate((el) => el.scrollIntoView({ block: "center" }));
  await shot(p, "per-sensor-1440");
  await click(p, "Save");
  await next(p);
  await next(p);
  const applied = await frequency(p).locator("[data-interval=mixed] dd").allInnerTexts();
  check(applied[0] === "1 minute" && applied[1] === "45 seconds" && !await frequency(p).locator("summary").count(),
    "only one device changed, both values directly visible", applied);
  await p.close();
});
await test("camera", async () => {
  const p = await open(390, "dark", "c4a012");
  check(await p.getByRole("tab").count() === 2 && !/Reading frequency|Sensors & wiring/.test(await text(p)) &&
    /snapshots/.test(await text(p)), "camera-only tabs and facts");
  const cameraHeader = await header(p);
  await tab(p, "Overview");
  check(JSON.stringify(cameraHeader) === JSON.stringify(await header(p)), "camera header stable");
  await tab(p, "Configuration");
  await shot(p, "camera-390");
  await p.close();
});
await test("keyboard", async () => {
  const p = await open(1440, "dark");
  await button(p, "Change").focus();
  await p.keyboard.press("Enter");
  await p.waitForTimeout(140);
  check(await field(p, "All sensors").evaluate((el) => document.activeElement === el), "keyboard enters inline editor");
  await p.keyboard.press("ArrowDown");
  await p.keyboard.press("Tab");
  await p.keyboard.press("Enter");
  check(await frequency(p).locator("details").evaluate((el) => el.open), "keyboard disclosure");
  await button(p, "Cancel").focus();
  await p.keyboard.press("Space");
  await p.waitForTimeout(140);
  check(await button(p, "Change").evaluate((el) => document.activeElement === el) && await value(p) === "30", "keyboard cancel restores focus and interval");
  await p.close();
});
check(!errors.length, "no console errors or network data requests", errors);
const passed = checks.filter((c) => c.ok).length;
await writeFile(path.join(out, "results.json"), JSON.stringify({ chromium: browser.version(), passed, total: checks.length, checks }, null, 2) + "\n");
console.log(`P4.3a · ${passed}/${checks.length}`);
await browser.close();
server.close();
if (passed !== checks.length) process.exitCode = 1;
