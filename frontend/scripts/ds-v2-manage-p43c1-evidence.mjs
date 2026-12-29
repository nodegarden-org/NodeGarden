/** Living Calibration. Same static fixture server and Chromium controls as P4.3b. */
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
async function shot(p, name) {
  await p.evaluate(() => document.fonts.ready);
  await p.waitForTimeout(240);
  // Full-height capture keeps the fixed dock at the end of the page.
  // Hit-testing below always uses the original device viewport.
  const viewport = p.viewportSize();
  const height = await p.evaluate(() => {
    window.scrollTo(0, 0);
    return Math.max(innerHeight, Math.ceil(document.body.getBoundingClientRect().bottom));
  });
  await p.setViewportSize({ width: viewport.width, height });
  await p.screenshot({ path: path.join(out, name + ".png"), fullPage: true, animations: "disabled" });
  await p.setViewportSize(viewport);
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
async function test(name, run) {
  try { await run(); } catch (error) { check(false, name, String(error).slice(0, 350)); }
}

const target = (p, key = "ph_1") => p.locator("[data-calibration=" + key + "]");
const enter = async (p, key) => {
  await target(p, key).locator("button").click();
  await p.locator("#page-title").waitFor();
};
const text = async (p, s) => (await p.locator("body").innerText()).includes(s);
const tile = (p, value) => p.locator(".ref-ip__options button").filter({ hasText: value });
const choose = (p, value) => tile(p,value).click();
const advance = async (p, n) => { for (let i = 0; i < n; i++) await next(p); };
const capture = "Capture reference";
const start = "Start calibration";
const save = "Save and apply";
const back = (p) => p.getByRole("link", { name: "Back to Configuration" }).click();
async function visible(p, name, tag, el = button(p,name)) {
  await el.evaluate(b => b.scrollIntoView({ block: "center", behavior: "instant" }));
  check(await el.evaluate(b => {
    const r = b.getBoundingClientRect();
    return r.top >= 0 && r.bottom < innerHeight && r.height >= 44 && r.left >= 0 && r.right <= innerWidth &&
      document.documentElement.scrollWidth <= innerWidth && [r.top+2, r.bottom-2].every(y =>
        b.contains(document.elementFromPoint(r.x + r.width/2, y)));
  }), tag + " · " + name + " in viewport and clear of navigation");
}
// Rebuild comparison captures only against the saved pre-OE1 reference.
if (process.argv[4] === "before") {
  const p = await open(390, "dark");
  await shot(p, "uniform");
  await enter(p);
  await shot(p, "prepare");
  await click(p, start);
  await advance(p, 3);
  await shot(p, "empty");
  await p.locator("label.ngds-selection-card").filter({hasText:"4.00"}).click();
  await shot(p, "preset");
  await p.getByText("Use a different value").click();
  await p.locator(".ref-ip__options input:not([type=radio])").fill("6.86");
  await shot(p, "custom");
  await p.getByText("Technical information").click();
  await shot(p, "technical");
  await p.close();
  const mixed = await open(390, "dark", "5c02b7");
  await shot(mixed, "mixed");
  await mixed.close();
  await browser.close();
  server.close();
  if (errors.length) throw new Error(errors.join("\n"));
  process.exit(0);
}

for (const width of [320,360,390,430,1440]) for (const theme of ["light","dark"]) {
  const tag = width + "-" + theme;
  await test(tag, async () => {
    const p = await open(width, theme, "90723c", width === 320);
    const master = tag === "390-dark";
    const record = async name => { if (master) await shot(p, name); };
    check(await card(p, "Calibration & scaling").locator("button").count() === 1, tag + " · only pH actionable");
    await record("01-board");
    const entry = target(p).locator("button");
    if (width === 1440) { await entry.focus(); await p.keyboard.press("Enter"); }
    else await entry.tap();
    await button(p, start).waitFor();
    check(await p.locator("#page-title:focus").count() && await p.locator(".ref-ip__art").count(), tag + " · entry focus and art");
    await visible(p, start, tag);
    const prepare = await p.locator(".ref-ip__art").boundingBox();
    await shot(p,"prepare-" + tag);
    check((await p.locator(".ref-ip__prep p").allInnerTexts()).join("|") ===
      "Two buffers with different pH values.|Rinse and shake off excess water.|Keep your node connected.",
      tag + " · concise preparation");
    const instructions = p.getByText("Preparation instructions");
    await instructions.click();
    check(await text(p, "Rinse the probe with clean water"), tag + " · full rinse guidance");
    await instructions.click();
    await next(p);
    check(await button(p, start).isVisible(), tag + " · no automatic start");
    await click(p, start);
    check(await button(p, "Starting calibration…").isDisabled(), tag + " · start latch");
    await next(p);
    await record("03-awaiting-stream");
    const input = p.getByRole("textbox", { name: "Reference pH" });
    const summary = p.locator(".ref-ip__technical > summary");
    const selected = p.locator(".ref-ip__options [data-selected]");
    const signal = p.locator(".ref-ip__signal");
    const trace = signal.locator("polyline");
    const grid = p.locator(".ref-ip__options .ref-mgrid");
    const art = await p.locator(".ref-ip__art").boundingBox();
    check(art.width === prepare.width && art.height === prepare.height && !await p.locator(".ref-ip__position").count(),
      tag + " · identical art placement and no redundant heading");
    check(await text(p,"Waiting for the node.") && !await selected.count() && !await trace.count() &&
      await button(p,capture).isDisabled(), tag + " · honest waiting");
    check((await grid.locator("strong").allInnerTexts()).join("|") === "4.00|7.00|10.00|Custom" &&
      await grid.evaluate(el => getComputedStyle(el).gridTemplateColumns.split(" ").length === 2),tag + " · 2 by 2 P3 tiles");
    await next(p);
    await p.waitForTimeout(300);
    const observing = await signal.boundingBox();
    const large = await trace.evaluate(el => el.ownerSVGElement.getBoundingClientRect().width);
    check(await text(p,"Stabilizing your reading") && large > observing.width * 0.75 &&
      await trace.evaluate(el => el.points.length === 6),tag + " · recorded sample trace is prominent");
    await shot(p,"settling-" + tag);
    const preset = tile(p,"7.00");
    if (width === 1440) { await preset.focus(); await p.keyboard.press("Space"); }
    else await preset.tap();
    check(await preset.getAttribute("aria-pressed") === "true" && await button(p,capture).isDisabled(),
      tag + " · selection cannot bypass stability");
    const fourth = p.locator(".ref-ip__options li").last();
    const initial = await fourth.boundingBox();
    if (width === 1440) { await button(p,"Custom").focus(); await p.keyboard.press("Enter"); }
    else await button(p,"Custom").tap();
    const editing = await fourth.boundingBox();
    check(["x","width","height"].every(k => Math.abs(initial[k]-editing[k]) < 1) &&
      await input.evaluate(el => document.activeElement === el && !el.value && el.inputMode === "decimal") &&
      await selected.count() === 1,tag + " · fourth tile becomes focused empty field in place");
    await input.fill("6,86");
    const y = await p.evaluate(() => scrollY);
    await button(p,"Next hub response").evaluate(b => b.click());
    if (width === 320) check(await signal.evaluate(el => !el.getAnimations({subtree:true}).some(a => a.playState === "running")), tag + " · reduced motion");
    await p.waitForTimeout(330);
    check(await input.evaluate(el => document.activeElement === el && el.value === "6,86") &&
      Math.abs(await p.evaluate(() => scrollY)-y) < 2, tag + " · stability preserves focus and scroll");
    check(await text(p,"Reading stable") && await button(p,capture).isEnabled() &&
      (await signal.boundingBox()).height < observing.height &&
      await trace.evaluate((el, full) => {
        const box = el.ownerSVGElement.getBoundingClientRect();
        const status = el.closest(".ref-ip__wave").querySelector("[role=status]").getBoundingClientRect();
        return el.points.length === 12 && box.width < full/2 && box.left >= status.right;
      }, large),
      tag + " · compact stable trace");
    await shot(p,"custom-" + tag);
    for(const value of ["4.01","6.86","7.01","9.18","7.0001"]) {
      await input.fill(value);
      check(await input.inputValue() === value && await selected.count() === 1 && await button(p,capture).isEnabled(),
        tag + " · individual " + value);
    }
    await input.clear();
    check(await button(p,capture).isDisabled(),tag + " · empty custom");
    await choose(p,"7.00");
    check(!await input.count() && await preset.getAttribute("aria-pressed") === "true" && await selected.count() === 1,
      tag + " · one exact preset replaces custom");
    await record("stable");
    check(await summary.evaluate(el => {
      const d = el.parentElement, notice = d.previousElementSibling, end = notice.previousElementSibling;
      return !d.open && !d.nextElementSibling && notice.textContent.includes("Leaving does not end") &&
        end.textContent === "End session" && end.previousElementSibling.textContent === "Capture reference" &&
        getComputedStyle(d).borderTopWidth === "0px" && getComputedStyle(el).color === getComputedStyle(notice).color;
    }),tag + " · quiet evidence follows capture, end and lifecycle notice");
    await visible(p,"End session",tag);
    await visible(p,"Technical information",tag,summary);
    if(width < 1440) await summary.tap();
    else { await summary.focus(); await p.keyboard.press("Enter"); }
    await expandedEvidence(p);
    check(await text(p,"Raw ADC") && await text(p,"Samples") && await text(p,"Drift") && await fits(p),tag + " · technical evidence");
    await record("technical");
    await summary.click();
    await visible(p,capture,tag);
    await click(p,capture);
    check(await button(p,"Capturing reference…").isDisabled() && !await text(p,"Your second reference."),tag + " · wait for confirmed point");
    await next(p);
    check(await text(p,"Rinse the probe, then place it in your second solution.") && !await selected.count() &&
      await button(p,capture).isDisabled() && !await trace.count() && await tile(p,"7.00").isDisabled() &&
      await text(p,"Used"),tag + " · used preset disabled, new signal required");
    await record("second");
    await advance(p,2);
    await click(p,"Custom");
    await input.fill("7,000");
    check(await button(p,capture).isDisabled() && await text(p,"must differ") && await input.inputValue() === "7,000",
      tag + " · equivalent duplicate visible");
    await record("duplicate");
    await input.fill("4,0.1");
    check(await button(p,capture).isDisabled() && await text(p,"Enter a number."),tag + " · invalid input");
    const value = theme === "dark" ? "10.00" : "4.01";
    if(theme === "dark") await choose(p,value);
    else await input.fill("4,01");
    await click(p,capture);
    await next(p);
    const cards = p.locator(".ref-ip__point");
    check(await cards.count() === 2 && await p.locator("#page-title:focus").count() && await fits(p) &&
      !await p.locator(".ref-ip__chart").isVisible(), tag + " · cards first, graph collapsed");
    for (const [i,known] of ["7.00",value].entries()) {
      const c = cards.nth(i);
      check((await c.locator(".ref-ip__solution").innerText()).includes(known + " pH") &&
        (await c.locator(".ref-ip__readings strong").allTextContents()).join("|") ===
          [i ? "9.37" : "6.37", known + " pH"].join("|"),tag + " · current and preview for point " + i);
    }
    await visible(p,save,tag);
    await visible(p,"Start over",tag);
    await shot(p,"review-" + tag);
    await summary.click();
    await expandedEvidence(p);
    check(await p.locator(".ref-ip__chart").isVisible() && await p.locator(".ref-ip__chart line").count() === 2 &&
      await text(p,"Active slope") && await text(p,"Preview slope") && await text(p,"ADC 2250") && await text(p,"ADC 1300") &&
      await fits(p),tag + " · same captured points and both mappings under disclosure");
    await record("curves");
    await summary.click();
    await click(p,save);
    await record("12-saving");
    await next(p);
    check(await text(p,"Applying your calibration.") && !await text(p,"Your sensor is calibrated."),tag + " · candidate pending");
    await record("13-pending");
    await back(p);
    check(await text(p, "Pending application") && await text(p, "Nov"), tag + " · original still active");
    await record("14-pending-card");
    await click(p,"Simulate reload");
    await enter(p);
    check(await text(p,"Applying your calibration."),tag + " · resume");
    await next(p);
    check(await text(p,"Your sensor is calibrated."),tag + " · confirmed");
    await record("15-confirmed");
    await back(p);
    await board(p).waitFor();
    check(p.url().endsWith("/nodes/90723c?tab=configuration") && (await target(p).innerText()).includes("13 Dec"), tag + " · exact return");
    await record("16-return");
    await p.close();
  });
}

for (const mode of ["multiple","blocked","busy","first","missing","timeout","unstable","ended","stale","close",
  "lost_start","lost_capture","lost_abort","lost_save","pending","rejected","mismatch","unknown","active"]) {
  await test(mode, async () => {
    const p = await open(390, "light", "90723c", true, "&cal=" + mode);
    const leave = () => p.getByRole("link", { name: "Leave" }).click();
    const run = async () => {
      if (["multiple","busy","blocked"].includes(mode)) {
        await shot(p, mode);
        if (mode !== "multiple") {
          check(await target(p).locator("button").isDisabled(), mode + " · hub gate");
          if (mode === "busy") check(await target(p, "ph_2").locator("button").isEnabled(), "other session individually resumable");
          return;
        }
        check(await target(p, "ph_2").count() === 1 && await target(p).count() === 1, "separate targets");
        await enter(p,"ph_2");
        await click(p,start);
        await next(p);
        await leave();
        check(await target(p).locator("button").isDisabled() && (await target(p,"ph_2").innerText()).includes("Resume"), "single session per node");
        await enter(p,"ph_2");
        await click(p,"End session");
        await shot(p,"end");
        await click(p,"End and discard");
        await next(p);
        await p.getByRole("link",{ name:"Cancel" }).click();
        check(await target(p).locator("button").isEnabled(), "abort releases gate");
        return;
      }
      await enter(p);
      if (mode === "active") {
        await p.getByRole("link",{name:"Cancel"}).click();
        check((await target(p).innerText()).includes("Calibrate"), "cancel preparation");
        await enter(p);
      }
      await click(p,start);
      await advance(p,3);
      if (["timeout","unstable","ended","stale"].includes(mode)) {
        await shot(p,mode);
        check(await text(p, ({timeout:"Still waiting",unstable:"Stabilizing your reading",ended:"no longer a matching",stale:"interrupted"})[mode]), mode + " · no false readiness");
        return;
      }
      if (mode === "active") {
        await click(p,"Disconnect hub");
        await shot(p,"disconnected");
        await click(p,"Reconnect hub");
        check(!await text(p,"Ready to capture."), "stable window lost");
        await click(p,"Check session");
        await advance(p,2);
        check(await text(p,"Ready to capture."), "fresh signal");
        return;
      }
      if (mode === "lost_abort") {
        await click(p,"End session");
        await click(p,"End and discard");
        await next(p);
      }
      if (mode === "lost_start" || mode === "lost_abort") {
        check(await text(p,"Request outcome unknown."),mode + " · uncertainty");
        await click(p,"Check session");
        check(await text(p,mode === "lost_start" ? "Waiting for the node." : "Session ended."),mode + " · reconcile");
        return;
      }
      await choose(p,"4.00");
      await click(p,capture);
      await advance(p,3);
      if (mode === "lost_capture") {
        await shot(p,mode);
        await leave();
        await enter(p);
        check(await text(p,"Request outcome unknown.") && !await button(p,capture).count(), "unknown capture cannot resend");
        await click(p,"Check session");
        check(await text(p,"4 pH captured"),"correct point on re-entry");
        return;
      }
      await choose(p,"7.00");
      await click(p,capture);
      await next(p);
      if (mode === "close") {
        check(await text(p,"did not change enough") && await button(p,capture).isDisabled(),"refused point");
        await shot(p,mode);
        await advance(p,2);
        await click(p,capture);
        await next(p);
        check(await button(p,save).isEnabled(),"re-capture after fresh evidence");
        return;
      }
      if (mode === "first" || mode === "missing") {
        check(await text(p,mode === "first" ? "no active calibration" : "details are unavailable") &&
          !await p.locator(".ref-ip__readings").count() && await p.locator(".ref-ip__solution").count() === 2,
          mode + " · captured solutions without invented readings");
        await shot(p,mode);
        await p.getByText("Technical information").click();
        check(await p.locator(".ref-ip__chart line").count() === 1,mode + " · only preview");
        await p.getByText("Technical information").click();
        if (mode === "missing") {
          await click(p,"Start over");
          await click(p,"End and discard");
          await next(p);
          check(await button(p,start).isEnabled(), "restart is explicit");
          return;
        }
      }
      await click(p,save);
      await advance(p,2);
      await shot(p,mode + "-outcome");
      if (mode === "pending") {
        await click(p,"Invalidate pending calibration");
        await click(p,"Confirm invalidation");
        await next(p);
        check(await text(p,"Pending calibration discarded."),"explicit invalidate");
      } else if (mode === "rejected") {
        check(await text(p,"Calibration rejected.") && await text(p,"previous calibration is still active"),"rejected");
      } else if (mode === "first") check(await text(p,"Your sensor is calibrated."),"first calibration");
      else {
        check(await text(p,"Calibration outcome unknown.") && !await button(p,save).count(), mode + " · no false success or retry");
        if (mode !== "mismatch") {
          await click(p,"Check outcome");
          await next(p);
          check(await text(p,"Your sensor is calibrated."), mode + " · reconciled");
        }
      }
    };
    try { await run(); } finally { await p.close(); }
  });
}
await test("stability loss and re-entry", async () => {
  const p = await open(390,"dark","90723c",false,"&cal=loss");
  await enter(p);
  await click(p,start);
  await advance(p,3);
  await choose(p,"4.00");
  await p.waitForTimeout(300);
  const signal = p.locator(".ref-ip__signal");
  const h = (await signal.boundingBox()).height;
  check(await button(p,capture).isEnabled(),"stable selection enabled before movement");
  await next(p);
  check(await button(p,capture).isDisabled() && await text(p,"Stabilizing") &&
    await tile(p,"4.00").getAttribute("aria-pressed") === "true", "immediate loss guard retains selection");
  check(Math.abs((await signal.boundingBox()).height-h)<2,"transient movement does not immediately expand the card");
  await p.waitForTimeout(720);
  check((await signal.boundingBox()).height > h && await button(p,capture).isDisabled(),"sustained movement reopens trace without unlocking");
  await shot(p,"loss");
  await next(p);
  check(await button(p,capture).isEnabled(),"fresh evidence restores eligibility");
  await click(p,capture);
  await next(p);
  await p.getByRole("link",{name:"Leave"}).click();
  await enter(p);
  check(await tile(p,"4.00").isDisabled() && await text(p,"4 pH captured"),"resume the confirmed first reference");
  await p.close();
});

await test("enlarged text", async () => {
  const p = await open(320,"light","90723c",true);
  await p.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
  await enter(p);
  await visible(p,start,"enlarged");
  await shot(p,"enlarged-prepare");
  await click(p,start);
  await advance(p,3);
  await click(p,"Custom");
  await p.getByRole("textbox",{name:"Reference pH"}).fill("7,01");
  await visible(p,capture,"enlarged");
  check(await fits(p),"enlarged entry fits");
  await shot(p,"enlarged-entry");
  await click(p,capture);
  await advance(p,3);
  await choose(p,"10.00");
  await click(p,capture);
  await next(p);
  check(await fits(p),"enlarged review fits");
  await visible(p,save,"enlarged");
  await shot(p,"enlarged-review");
  await p.close();
});

const frequency = p => card(p, "Reading frequency");
const intervals = p => frequency(p).locator("[data-interval]");
const revisionPhase = p => board(p).getAttribute("data-phase");
async function expandedEvidence(p) {
  // A rotating chevron temporarily extends beyond its resting bounds.
  const details = p.locator(".ref-ip__technical[open]");
  await details.waitFor();
  await details.evaluate(el => Promise.all(el.getAnimations({subtree:true}).map(a => a.finished)));
}

function fits(p) { return p.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
  [...document.querySelectorAll(".ref-nc__intervals, .ref-nc__intervals *, .ref-freq, .ref-nc__request, .ref-ip__options, .ref-ip__point, .ref-ip__readings, .ref-ip__technical")]
    .filter(el => el.clientWidth).every(el => el.scrollWidth <= el.clientWidth + 1)); }

async function adjust(p) {
  await frequency(p).getByRole("button", {name:"Change"}).click();
  await frequency(p).getByText("Adjust per sensor").click();
  return frequency(p).locator("select");
}

for (const width of [320,390,1440]) for (const theme of ["light","dark"]) {
  const tag = "frequency-" + width + "-" + theme;
  await test(tag, async () => {
    const p = await open(width, theme);
    const master = width === 390 && theme === "dark";
    if (width === 320 && theme === "light") await p.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
    check(await intervals(p).innerText() === "30 seconds" && !await frequency(p).locator("details").count() &&
      await text(p,"Applied interval for every sensor") && await fits(p),tag + " · uniform without repetition");
    if (master) await shot(p, "uniform");
    let fields = await adjust(p);
    await fields.nth(1).selectOption("10");
    await click(p,"Cancel");
    check(await intervals(p).innerText() === "30 seconds" && await revisionPhase(p) === "in_sync",tag + " · cancel preserves uniform");
    fields = await adjust(p);
    await fields.nth(1).selectOption("10");
    await fields.nth(3).selectOption("900");
    await click(p,"Save");
    const request = frequency(p).locator(".ref-nc__request");
    check(await revisionPhase(p) === "pending_delivery" && await intervals(p).innerText() === "30 seconds" &&
      (await request.innerText()).includes("15 minutes"),tag + " · mixed request beside uniform");
    if (master) await shot(p,"pending-mixed");
    await next(p);
    await click(p,"Simulate reload");
    check(await revisionPhase(p) === "pending_ack" && await intervals(p).innerText() === "30 seconds" &&
      await button(p,"Change").isDisabled(),tag + " · uniform survives reload before ACK");
    await next(p);
    const names = await intervals(p).locator("dt").allTextContents();
    const values = await intervals(p).locator("dd").allTextContents();
    check(names.join("|") === "DS18B20|pH probe|Float switch" && values.join("|") === "10 seconds|30 seconds|15 minutes" &&
      await intervals(p).locator("dt svg").count() === 3 && await fits(p),tag + " · confirmed physical rows", {names,values});
    check(!await frequency(p).locator("summary").count() && !/Different per sensor|From every/.test(await frequency(p).innerText()) &&
      !await request.count() && await text(p,"confirmed revision 4"),tag + " · no redundant summary");
    await shot(p, tag);
    await click(p,"Change");
    await frequency(p).locator("select").first().selectOption("60");
    check(await intervals(p).locator("dt").count() === 3,tag + " · draft does not replace applied list");
    await click(p,"Save");
    await next(p);
    check(await revisionPhase(p) === "pending_ack" && await intervals(p).locator("dt").count() === 3 &&
      (await request.innerText()).includes("1 minute"),tag + " · uniform request beside mixed");
    if (master) await shot(p,"pending-uniform");
    await next(p);
    check(await intervals(p).innerText() === "1 minute" && !await request.count() &&
      !await frequency(p).locator("details").count() && await text(p,"confirmed revision 5"),tag + " · confirmed uniform");
    await p.close();
  });
}

for (const outcome of ["rejected","unknown","expired"]) await test("mixed " + outcome, async () => {
  const p = await open(390,"dark","5c02b7");
  if (outcome === "rejected") await shot(p,"mixed");
  const controls = p.locator(".ref-band__controls > summary");
  await controls.click();
  await p.getByLabel("Interval outcome",{exact:true}).selectOption(outcome);
  await controls.click();
  await click(p,"Change");
  await frequency(p).locator("select").first().selectOption("60");
  await click(p,"Save");
  await advance(p,2);
  check(await revisionPhase(p) === outcome && (await intervals(p).locator("dd").allInnerTexts()).join() === "30 seconds,45 seconds" &&
    (await frequency(p).locator(".ref-nc__request").innerText()).includes("1 minute"), "mixed retained · " + outcome);
  await shot(p,"mixed-" + outcome);
  await p.close();
});

await test("two instances",async () => {
  const p = await open(390,"light","90723c",true,"&cal=multiple");
  const fields = await adjust(p);
  await fields.nth(2).selectOption("60");
  await click(p,"Save");
  await advance(p,2);
  check((await intervals(p).locator("dt").allTextContents()).join() === "pH probe 1,pH probe 2" &&
    (await intervals(p).locator("dd").allTextContents()).join() === "30 seconds,1 minute","separate intervals for two physical probes");
  await shot(p,"two-probes");
  await p.close();
});

await test("multi-output physical device",async () => {
  const p = await open(390,"light","2b9d55");
  check(await card(p,"Sensors & wiring").locator("li").count() === 1 && await text(p,"BME280") &&
    await text(p,"Air temperature · Humidity · Air pressure") && await intervals(p).count() === 1 &&
    !await frequency(p).locator("details").count(), "three BME280 outputs share one applied interval");
  await click(p,"Change");
  check(await frequency(p).locator("select").count() === 1,"single BME280 editor");
  await p.close();
});

await test("long device names",async () => {
  const p = await open(320,"light","4f21a0");
  await p.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
  check(await text(p,"Soil moisture sensor") && await intervals(p).locator("dt").count() === 2 && await fits(p),
    "narrow and enlarged · real long name");
  await shot(p,"long-name");
  await p.close();
});

check(!errors.length, "no console errors or network data requests", errors);
const passed = checks.filter((c) => c.ok).length;
await writeFile(path.join(out, "results.json"), JSON.stringify({ chromium: browser.version(), passed, total: checks.length, checks }, null, 2) + "\n");
console.log(`P4.3c.1-OE2 · ${passed}/${checks.length}`);
await browser.close();
server.close();
if (passed !== checks.length) process.exitCode = 1;
