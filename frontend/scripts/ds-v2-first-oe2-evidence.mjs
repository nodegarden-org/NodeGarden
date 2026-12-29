/**
 * P3 owner experience revision 2 (OE2, Hardware Entry, 2026-12-11):
 * focused visual and functional evidence for the landing-style hardware
 * entry. NOT a CI test and not an exhaustive campaign.
 *
 *   PLAYWRIGHT_MODULE=… CHROMIUM=… node scripts/ds-v2-first-oe2-evidence.mjs <reference-dist> <out-dir> <before|after>
 *
 * Serves the built reference (vite.reference.config.ts) from a local
 * static server. "before" (the pre-OE2 build) only captures; "after"
 * captures and runs the checks. Scope: Chromium, fixture hub,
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
  group = name;
  try { await fn(); } catch (e) { check(false, "completed without an exception", String(e).split("\n").slice(0, 2).join(" | ")); }
}

const SIZES = { 320: { width: 320, height: 568 }, 390: { width: 390, height: 844 }, 1440: { width: 1440, height: 900 } };
async function open(hw, { size = 1440, theme = "light", reduced = false, hash = "/start" } = {}) {
  const touch = size !== 1440;
  const ctx = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, reducedMotion: reduced ? "reduce" : "no-preference", hasTouch: touch, isMobile: touch });
  const page = await ctx.newPage();
  await page.goto(`${base}?journey=first&theme=${theme}&hw=${hw}#${hash}`);
  await page.waitForSelector("[data-ngds]");
  await page.waitForTimeout(350);
  return page;
}
const shot = (page, name, full = false) => page.screenshot({ path: path.join(outDir, `${label}-${name}.png`), fullPage: full });
const hash = (page) => page.evaluate(() => window.location.hash);
const TITLES = ["Connected to your hub", "Connected to this computer", "Already running NodeGarden"];
const cards = (page) => page.locator(".ref-conn__card");
const card = (page, title) => page.locator(".ref-conn").filter({ has: page.locator(".ref-conn__title", { hasText: title }) });

/* ---------------- Composition, both themes, three widths ---------------- */
await guarded("composition", async () => {
  for (const size of [320, 390, 1440]) {
    for (const theme of ["light", "dark"]) {
      const page = await open("hub_usb", { size, theme });
      await shot(page, `start-${size}-${theme}`);
      if (!after) { await page.context().close(); continue; }
      const h1 = await page.getByRole("heading", { level: 1 }).innerText();
      check(h1.replace(/\s+/g, " ") === "Let's connect your first node.", `${size} ${theme}: headline`, h1);
      check(await page.getByText("How would you like to get started?").isVisible(), `${size} ${theme}: supporting line`);
      check(await page.locator(".ref-hwentry__art .ngds-art").count() === 1 && await page.locator(".ref-hwentry__art").getAttribute("aria-hidden") === "true", `${size} ${theme}: decorative board illustration`);
      const names = await page.locator(".ref-conn__title").allInnerTexts();
      check(JSON.stringify(names) === JSON.stringify(TITLES), `${size} ${theme}: three paths in order`, names);
      check(await page.getByRole("list", { name: "How is your board connected?" }).getByRole("listitem").count() === 3, `${size} ${theme}: paths are one labelled list`);
      check(await page.getByRole("button", { name: /Use this connection|Find running nodes/ }).count() === 0, `${size} ${theme}: no repeated connection buttons`);
      const boxes = await cards(page).evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
      const sums = await page.locator(".ref-conn__details > summary").evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON()));
      check([...boxes, ...sums].every((b) => b.height >= 44), `${size} ${theme}: card and details targets ≥ 44 px high`, [...boxes, ...sums].map((b) => Math.round(b.height)));
      check(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${size} ${theme}: no horizontal overflow`);
      if (size === 1440) {
        check(Math.abs(boxes[0].top - boxes[2].top) < 2 && boxes[1].left > boxes[0].right, "desktop: three cards side by side", boxes.map((b) => [Math.round(b.left), Math.round(b.top)]));
        const pageBox = await page.locator(".ref-hwentry").boundingBox();
        const main = await page.locator("#ngds-main").boundingBox();
        results.metrics.desktopVertical = { entryTop: Math.round(pageBox.y), entryBottom: Math.round(pageBox.y + pageBox.height), mainBottom: Math.round(main.y + main.height) };
      } else {
        check(boxes[1].top >= boxes[0].bottom && boxes[2].top >= boxes[1].bottom, `${size} ${theme}: cards stacked vertically`);
        const icon = await page.locator(".ref-conn__icon").first().boundingBox();
        const title = await page.locator(".ref-conn__title").first().boundingBox();
        const chev = await page.locator(".ref-conn__chevron").first().boundingBox();
        check(icon.x + icon.width <= title.x && chev.x >= title.x, `${size} ${theme}: horizontal card (icon, text, chevron)`);
      }
      if (size === 390) {
        const dock = await page.locator(".ngds-dock").boundingBox();
        const titles = await page.locator(".ref-conn__title").evaluateAll((els) => els.map((e) => e.getBoundingClientRect().bottom));
        results.metrics[`phone390-${theme}`] = { dockTop: Math.round(dock.y), titleBottoms: titles.map(Math.round) };
        check(titles.every((b) => b <= dock.y), `390 ${theme}: all three option titles visible above the dock (reference band included)`, { dockTop: dock.y, titles });
      }
      await page.context().close();
    }
  }
});

/* ---------------- Recommendation and indicators follow evidence only ---------------- */
await guarded("evidence", async () => {
  if (!after) return;
  const usb = await open("hub_usb", { size: 390 });
  check(await usb.locator(".ref-conn[data-recommended]").count() === 1 && await card(usb, TITLES[0]).getAttribute("data-recommended") === "true", "hub USB device: hub path suggested");
  check(await card(usb, TITLES[0]).locator(".ref-conn__indicator").innerText() === "USB device detected", "hub USB device: factual indicator");
  const faces = (await cards(usb).allInnerTexts()).join(" ");
  check(!/ESP32|DevKit|board detected|identified|CP2102|ttyUSB/i.test(faces), "card faces never claim the board is identified", faces);
  check(await usb.locator(".ref-conn__tag").innerText() === "Suggested", "suggestion is stated in text, not colour alone");
  const desc = await card(usb, TITLES[0]).locator(".ref-conn__card").evaluate((b) => b.getAttribute("aria-describedby").split(" ").map((id) => document.getElementById(id)?.textContent).join(" | "));
  check(/Suggested/.test(desc) && /USB device detected/.test(desc), "suggestion and indicator reach assistive technology", desc);
  await usb.context().close();

  const ident = await open("identical", { size: 390 });
  check(await card(ident, TITLES[2]).getAttribute("data-recommended") === "true" && await ident.locator(".ref-conn[data-recommended]").count() === 1, "announced nodes: running path suggested");
  check(await card(ident, TITLES[2]).locator(".ref-conn__indicator").innerText() === "3 nodes waiting on your network", "announced nodes: count indicator");
  const web = card(ident, TITLES[1]);
  check(await web.getAttribute("data-available") === "false" && await web.locator(".ref-conn__card").getAttribute("aria-disabled") === "true", "insecure context: browser path marked unavailable");
  check(await web.locator(".ref-conn__indicator").innerText() === "Needs a secure (HTTPS) connection", "insecure context: prerequisite visible on the card face");
  await web.locator(".ref-conn__card").click({ force: true });
  check(await hash(ident) === "#/start", "unavailable path does not navigate");
  await ident.context().close();

  const none = await open("none", { size: 390, theme: "dark" });
  check(await none.locator(".ref-conn[data-recommended]").count() === 0, "no evidence: nothing suggested");
  check(await card(none, TITLES[1]).locator(".ref-conn__indicator").innerText() === "Not available in this browser", "unsupported browser: stated on the card face");
  check(await none.locator(".ref-conn__indicator").count() === 1, "no evidence: no other indicators", await none.locator(".ref-conn__indicator").allInnerTexts());
  await shot(none, "start-390-dark-nothing-connected");
  await none.context().close();
});

/* ---------------- Progressive disclosure ---------------- */
await guarded("disclosure", async () => {
  if (!after) return;
  const page = await open("hub_usb", { size: 390 });
  check(await page.locator(".ref-conn__card :is(a, button, summary, details, input, select, [tabindex])").count() === 0, "no interactive element nested inside a card");
  check(await page.locator(".ref-conn__card details, .ref-conn__details .ref-conn__card").count() === 0, "card and details are siblings");
  const summaries = page.locator(".ref-conn__details > summary");
  const sumNames = await summaries.evaluateAll((els) => els.map((e) => e.textContent));
  check(sumNames.every((n, i) => n === `Connection details: ${TITLES[i]}`), "each details control is named for its path", sumNames);
  const details = page.locator(".ref-conn__details");
  check(await details.evaluateAll((els) => els.every((d) => !d.open)), "details start collapsed");
  await summaries.nth(0).click();
  await page.waitForTimeout(100);
  check(await details.nth(0).evaluate((d) => d.open) && await hash(page) === "#/start", "touch/click on details expands without navigating");
  const hubText = await details.nth(0).innerText();
  check(/\/dev\/ttyUSB0/.test(hubText) && /CP2102/.test(hubText), "USB device path and chip moved into details", hubText);
  check(/reads the board's identity itself/.test(hubText) && /Suggested because your hub sees a USB device/.test(hubText), "explanation and reason for the suggestion in details");
  check(/Nothing is installed until you confirm the board and agree/.test(hubText), "no-install-without-consent statement kept");
  await shot(page, "start-390-light-details-open", true);
  await summaries.nth(0).click();
  check(await details.nth(0).evaluate((d) => !d.open), "details collapse again");
  // Keyboard: Tab order is card, details, card, details, …; Enter/Space toggle details only.
  await summaries.nth(1).focus();
  await page.keyboard.press("Enter");
  check(await details.nth(1).evaluate((d) => d.open) && await hash(page) === "#/start", "keyboard Enter toggles details without selecting");
  await page.keyboard.press(" ");
  check(await details.nth(1).evaluate((d) => !d.open) && await hash(page) === "#/start", "keyboard Space toggles details without selecting");
  await details.nth(1).evaluate((d) => { d.open = true; });
  const webText = await details.nth(1).innerText();
  check(/secure \(HTTPS\) connection/.test(webText) && /both USB options can apply/.test(webText), "browser requirements and same-machine note in details", webText);
  await cards(page).nth(0).focus();
  await page.keyboard.press("Tab");
  check(await page.evaluate(() => document.activeElement?.matches(".ref-conn__details > summary")), "Tab moves from a card to its details control");
  await page.context().close();

  const desk = await open("identical", { size: 1440 });
  for (const s of await desk.locator(".ref-conn__details > summary").all()) await s.click();
  await desk.waitForTimeout(100);
  const deskText = await desk.locator(".ref-conn__details").allInnerTexts();
  check(/HTTPS/.test(deskText[1]) && /3 nodes are waiting to be set up/.test(deskText[2]), "desktop: evidence per path in details");
  check(await desk.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "desktop: details open without overflow");
  await shot(desk, "start-1440-light-details-open", true);
  await desk.context().close();
});

/* ---------------- Selection and the three paths ---------------- */
await guarded("selection", async () => {
  if (!after) return;
  // Hub USB, keyboard.
  const usb = await open("hub_usb", { size: 390 });
  await cards(usb).nth(0).focus();
  await usb.keyboard.press("Enter");
  await usb.getByRole("heading", { name: "Find your node" }).waitFor();
  check(await hash(usb) === "#/setup/discover", "hub path: Enter on the card moves to discovery");
  check(/your hub's USB port/.test(await usb.locator(".ref-title__lead").innerText()), "hub path: discovery bound to the hub's USB port");
  const install = usb.getByRole("button", { name: "Install NodeGarden (simulated)" });
  check(await install.isDisabled(), "hub path: nothing installs on selection (install waits for board and consent)");
  check(!(await usb.getByLabel(/Anything on it now will be erased/).isChecked()) && !(await usb.getByLabel("I checked the model printed on my board").isChecked()), "hub path: consent and board check start unticked");
  check(await usb.getByText(/^Installed\./).count() === 0, "hub path: no install outcome without consent");
  await usb.context().close();

  // Browser USB, pointer (scenario where this browser supports USB serial).
  const web = await open("browser_usb", { size: 1440 });
  check(await card(web, TITLES[1]).getAttribute("data-available") === "true", "browser path available when the browser supports USB serial");
  await card(web, TITLES[1]).locator(".ref-conn__card").click();
  await web.getByRole("heading", { name: "Find your node" }).waitFor();
  check(/this computer's USB port/.test(await web.locator(".ref-title__lead").innerText()), "browser path: discovery bound to this computer's USB port");
  check(await web.getByRole("button", { name: "Install NodeGarden (simulated)" }).isDisabled(), "browser path: nothing installs on selection");
  await web.context().close();

  // Already running, touch tap.
  const run = await open("identical", { size: 390, theme: "dark" });
  await card(run, TITLES[2]).locator(".ref-conn__card").tap();
  await run.getByRole("heading", { name: "Find your node" }).waitFor();
  check(/Found 3 nodes/.test(await run.locator("#found-title").innerText()), "running path: discovery lists the announced nodes");
  check(await run.getByRole("button", { name: "Install NodeGarden (simulated)" }).count() === 0, "running path: no install step");
  await run.context().close();

  // Garden-first stays available.
  const gf = await open("hub_usb", { size: 390 });
  const link = gf.getByRole("link", { name: "I'd rather create a garden first." });
  check(await link.isVisible(), "garden-first option visible");
  await link.click();
  await gf.getByRole("heading", { name: "Create a garden" }).waitFor();
  check(await hash(gf) === "#/start/garden", "garden-first option opens Create a garden");
  await gf.context().close();
});

/* ---------------- Motion ---------------- */
await guarded("motion", async () => {
  if (!after) return;
  const moving = await open("hub_usb", { size: 1440 });
  check(await moving.locator(".ref-hwentry__float").evaluate((e) => getComputedStyle(e).animationName) === "ref-conn-float", "board floats gently");
  await moving.context().close();
  const still = await open("hub_usb", { size: 1440, reduced: true, theme: "dark" });
  await still.waitForTimeout(600);
  const t = await still.locator(".ref-hwentry__float").evaluate((e) => getComputedStyle(e).transform);
  check(t === "none" || t === "matrix(1, 0, 0, 1, 0, 0)", "reduced motion: the board stays still", t);
  await still.context().close();
});

await browser.close();
server.close();
const passed = results.checks.filter((c) => c.ok).length;
results.summary = { passed, failed: results.checks.length - passed, total: results.checks.length };
await writeFile(path.join(outDir, `oe2-${label}-results.json`), `${JSON.stringify(results, null, 2)}\n`);
console.log(`${label}: ${passed}/${results.checks.length}${results.failures.length ? `\n${results.failures.join("\n")}` : ""}`);
process.exitCode = results.failures.length ? 1 : 0;
