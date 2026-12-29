/** P4.3c.2–3. Same static fixture server and Chromium controls as P4.3b. */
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
  // Desktop scrolls the board independently of the page.
  if (viewport.width === 1440 && name.startsWith("frequency-")) {
    await card(p, "Reading frequency").evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
  }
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
  p.setDefaultTimeout(4000);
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

// Match the same card on this page, including under zoom and at narrow widths.
async function checkInterval(p, section, expected, tag) {
  const row = section.locator(".ref-nc__rows dd[data-interval]");
  const metrics = await row.evaluate(value => {
    const identity = document.querySelector(".ref-nc__card .ref-nc__rows dd");
    const measure = dd => {
      const dt = dd.previousElementSibling;
      const rect = el => el.getBoundingClientRect();
      const style = el => {
        const s = getComputedStyle(el);
        return [s.fontFamily, s.fontSize, s.fontWeight, s.lineHeight, s.letterSpacing, s.color, s.textAlign];
      };
      const container = getComputedStyle(dd.parentElement);
      return [style(dt), style(dd), container.columnGap, container.alignItems, container.justifyContent,
        Math.round(rect(dt).left), Math.round(rect(dd).right)];
    };
    return { actual: measure(value), identity: measure(identity) };
  });
  check(JSON.stringify(metrics.actual) === JSON.stringify(metrics.identity), tag + " matches identity row", metrics);
  check(await row.innerText() === expected && !await section.locator(".ref-freq__value, .ref-freq__icon").count(),
    tag + " compact applied value");
}

const camera = p => card(p,"Camera");
const range = p => p.locator("[data-range] button");
const leave = p => p.getByRole("link",{name:"Leave"}).click();
async function setOutcome(p,v) {
  const controls = p.locator(".ref-band__controls > summary");
  await controls.click();
  await p.getByLabel("Interval outcome",{exact:true}).selectOption(v);
  await controls.click();
}
const applied = p => camera(p).locator("[data-interval]").getAttribute("data-interval");
const openCase = (width,theme,node,mode) => open(width,theme,node,width===320,"&cal="+mode);
const fits = p => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
for (const [width,theme,zoom] of [[390,"dark"],[320,"light"],[1440,"light"],[390,"light"],[1440,"dark"],[320,"dark",true]]) {
  const tag = width + "-" + theme;
  const frame = async (node,mode) => {
    const p = await openCase(width,theme,node,mode);
    if (zoom) await p.evaluate(() => { document.documentElement.style.zoom="1.5"; });
    return p;
  };
  const record = async (p,name,always=false) => {
    check(await fits(p),tag+" "+name+" fits");
    if(always || tag==="390-dark") await shot(p,name+"-"+tag);
  };
  await test(tag+" EC",async()=>{
    const p = await frame("3a11f0","loss");
    await enter(p,"ec_1");
    check(await text(p,"EC probe") && await text(p,"temperature compensation"),tag+" EC guidance");
    await record(p,"ec-prepare");
    await click(p,start);
    await advance(p,2);
    check((await p.locator(".ref-ip__options strong").allInnerTexts()).join("|")==="1.413|2.760|Custom",tag+" exact presets");
    await choose(p,"1.413");
    check(await button(p,capture).isDisabled(),tag+" settling gate");
    await record(p,"ec-moving");
    await next(p);
    await visible(p,capture,tag);
    await record(p,"ec-stable",true);
    await next(p);
    check(await button(p,capture).isDisabled(),tag+" movement disables capture");
    await next(p);
    await click(p,capture);await next(p);
    await leave(p);await enter(p,"ec_1");
    await advance(p,2);
    check(await tile(p,"1.413").isDisabled(),tag+" disabled used shortcut");
    await click(p,"Custom");
    const value=p.locator(".ref-ip__entry input");
    await value.fill("1,413");
    check(await button(p,capture).isDisabled(),tag+" repeated solution blocked");
    await value.fill("2,760");
    await record(p,"ec-custom");
    await click(p,capture);await next(p);
    check(await text(p,"2.760 mS/cm") && await text(p,"1.413 mS/cm"),tag+" EC values in display units");
    await record(p,"ec-review",true);
    await p.locator(".ref-ip__technical summary").click();
    check(await text(p,"2760 µS/cm") && await text(p,"1413 µS/cm"),tag+" EC canonical values");
    await record(p,"ec-technical");
    await click(p,save);await next(p);await back(p);
    check(await text(p,"Pending application"),tag+" EC pending");
    await enter(p,"ec_1");await next(p);
    check(await text(p,"Your sensor is calibrated."),tag+" EC active");
    await p.close();
  });
  for(const mode of ["soil","generic"]) await test(tag+" "+mode,async()=>{
    const p=await frame("4f21a0",mode);
    const generic=mode==="generic";
    await range(p).click();
    await record(p,mode+"-prepare",true);
    if(generic) await p.getByRole("textbox").fill("cm");
    await click(p,"Start setting the range");
    const take="Capture reading";
    for (let j=0;j<2;j++) {
      check(await button(p,take).isDisabled() && !await text(p,"Reading stable") &&
        await text(p,"Waiting for the next reading"),tag+" "+mode+" waits for new reading "+j);
      await next(p);
      check(await text(p,"Fresh reading available") && !await p.locator(".ref-ip__signal polyline").count(),tag+" honest freshness "+j);
      if(generic){
        const field=p.getByRole("textbox");
        check(!await field.inputValue(),tag+" number starts empty");
        await field.fill(j?"80":"-10,25");
        if(!j){await leave(p);await range(p).click();check(await field.inputValue()==="-10,25",tag+" draft resumed");}
      }else check(!await p.getByRole("textbox").count(),tag+" fixed references");
      await visible(p,take,tag);
      await record(p,mode+"-point"+(j+1),j===0);
      await click(p,take);
      check(await button(p,take).isDisabled(),tag+" capture request latched");
      await next(p);
    }
    check(await p.locator(".ref-ip__point").count()===2 && !await p.locator(".ref-ip__readings").count(),tag+" first range has no invented old readings");
    await record(p,mode+"-review",true);
    await click(p,save);
    await record(p,mode+"-pending");
    await back(p);check(await text(p,"Pending delivery"),tag+" pending range retained");await range(p).click();
    await advance(p,2);
    check(await text(p,"Your range is applied."),tag+" confirmed range");
    await back(p);await record(p,mode+"-returned");
    await p.close();
  });
  await test(tag+" uniform interval", async () => {
    const p = await frame("90723c","active");
    const frequency = card(p,"Reading frequency");
    await checkInterval(p, frequency, "30 seconds", tag + " reading");
    await record(p,"frequency",true);
    await p.close();
  });
  await test(tag+" camera",async()=>{
    const p=await frame("c4a012","camera");
    check(await applied(p)==="300" && !await p.getByRole("tab",{name:"Measurements"}).count(),tag+" camera actual interval and tabs");
    await checkInterval(p, camera(p), "5 minutes", tag + " camera");
    check(await camera(p).locator("[data-cam]").count() === 2 &&
      await text(p,"Automatic snapshots · stored on your hub") &&
      !await camera(p).locator(".ref-nc__capture svg").count(),tag+" camera tiles, quiet storage and no metric icon");
    await record(p,"camera",true);
    const edit=button(p,"Edit camera");
    if(width===1440){await edit.focus();await p.keyboard.press("Enter");}else await edit.tap();
    const form=camera(p).locator("form");
    const summary=form.locator("summary");
    check(!await form.locator("details[open]").count() && await form.locator("select").first().evaluate(e=>document.activeElement===e),tag+" camera focus and collapsed preview");
    if(zoom)check(await form.locator(".ref-nc__draft-sizes").isVisible() &&
      await text(p,"Live view · 640 × 480"),"narrow form repeats full dimensions");
    await record(p,"camera-edit");
    await summary.click();await record(p,"camera-compare",true);
    await form.getByLabel("Snapshot interval").selectOption("900");
    await form.getByLabel("Snapshot size").selectOption("vga");
    await click(p,"Cancel");check(await applied(p)==="300" && !await form.count(),tag+" cancelled");
    await edit.click();
    await form.getByLabel("Snapshot interval").selectOption("900");
    await form.getByLabel("Live view size").selectOption("qvga");
    await visible(p,"Save changes",tag);
    await click(p,"Save changes");
    check(await applied(p)==="300" && await text(p,"15 minutes"),tag+" camera pending");
    await next(p);await record(p,"camera-pending");
    check(await applied(p)==="300" && await text(p,"Pending acknowledgement"),tag+" sent retains prior");
    await next(p);
    check(await applied(p)==="900" && await text(p,"320 × 240"),tag+" camera confirmed");
    await record(p,"camera-confirmed");await p.close();
  });
  if(process.env.QUICK)break;
}
if (!process.env.QUICK) {
  for (const mode of ["first","rejected","unknown"]) await test("EC "+mode,async()=>{
    const p=await openCase(390,"light","3a11f0",mode);
    await enter(p,"ec_1");await click(p,start);await advance(p,3);
    await choose(p,"1.413");await click(p,capture);await advance(p,3);
    if(mode==="first"){
      await click(p,"Custom");
      await p.locator(".ref-ip__entry input").fill("1,789");
    }else await choose(p,"2.760");
    await click(p,capture);await next(p);
    if(mode==="first")check(await text(p,"1.789 mS/cm"),"non-preset EC capture");
    check(await p.locator(".ref-ip__readings").count()===(mode==="first"?0:2),mode+" comparison evidence");
    if(mode==="first")await shot(p,"ec-first");
    await click(p,save);await advance(p,2);
    check(await text(p,mode==="first"?"Your sensor is calibrated.":mode==="rejected"?"Calibration rejected.":"Calibration outcome unknown."),"EC "+mode);
    await shot(p,"ec-result-"+mode);await p.close();
  });
  for (const mode of ["stale_reading","missing_reading","unsynced","increasing","equal","scaled","unit-change","rejected","unknown"]) await test("range "+mode,async()=>{
    const generic=mode==="scaled"||mode==="unit-change";
    const p=await openCase(390,"dark","4f21a0",generic?"scaled":mode);
    if(mode==="unsynced"){
      check(await range(p).getAttribute("aria-disabled")==="true" && await text(p,"in-sync configuration"),"refuse unsynchronised range");
    }else{
      if(["rejected","unknown"].includes(mode))await setOutcome(p,mode);
      await range(p).click();
      if(generic)await p.getByRole("textbox").fill(mode==="scaled"?"cm":"V");
      await click(p,"Start setting the range");await next(p);
      if(mode.endsWith("reading")){
        check(await text(p,mode==="stale_reading"?"Reading is stale":"Reading unavailable") &&
          await button(p,"Capture reading").isDisabled(),"range "+mode+" refused");
      }else{
        if(generic)await p.getByRole("textbox").fill("10");
        await click(p,"Capture reading");await advance(p,2);
        if(generic)await p.getByRole("textbox").fill("80");
        await click(p,"Capture reading");await next(p);
        if(mode==="equal")check(await button(p,save).isDisabled() && await text(p,"same raw value"),"raw equality blocks");
        if(generic)check(await p.locator(".ref-ip__readings").count()===(mode==="scaled"?2:0),"unit-safe comparison "+mode);
        if(mode==="increasing"){
          await p.locator(".ref-ip__technical summary").click();
          check(await text(p,'"out_min":0') && await text(p,'"out_max":100'),"increasing anchors paired");
        }
        if(["rejected","unknown"].includes(mode)){
          await click(p,save);await advance(p,2);await back(p);
          check(await text(p,"Range not set") && await text(p,mode==="rejected"?"Rejected":"Unknown outcome"),"range remains unapplied "+mode);
        }
      }
    }
    await shot(p,"range-"+mode);await p.close();
  });
  for (const mode of ["legacy","queued","failed","rejected","expired","unknown"]) await test("camera "+mode,async()=>{
    const p=await openCase(390,"light","c4a012",mode);
    if(["rejected","expired","unknown"].includes(mode))await setOutcome(p,mode);
    if(mode==="failed")check(await text(p,"failed to initialise") && await applied(p)==="300","runtime distinct from applied settings");
    await click(p,"Edit camera");
    const form=camera(p).locator("form");
    if(mode==="legacy"){
      check(await form.getByLabel("Snapshot size").inputValue()==="uxga" && await applied(p)==="720" &&
        await text(p,"Stored setting"),"retained legacy sizes and interval");
      await shot(p,"camera-legacy-edit");
      await click(p,"Cancel");await click(p,"Edit camera");
      check(await form.getByLabel("Snapshot size").inputValue()==="uxga","legacy retained across cancel");
    }
    await form.getByLabel("Snapshot interval").selectOption("900");
    await click(p,"Save changes");
    if(mode==="queued"){
      check(await text(p,"Queued until contact") && await applied(p)==="300","queue retains applied");
      await shot(p,"camera-queued");
    }
    await click(p,"Simulate reload");await board(p).waitFor();
    await advance(p,2);
    const success=["queued","legacy","failed"].includes(mode);
    check(await applied(p)===(success?"900":"300") && (mode!=="legacy" || await text(p,"UXGA") && !await text(p,"Stored setting")),
      "camera re-entry "+mode);
    if(!success)check(await text(p,({rejected:"Rejected",expired:"Expired",unknown:"Unknown outcome"})[mode]),"camera outcome "+mode);
    await shot(p,"camera-result-"+mode);await p.close();
  });
}
check(!errors.length, "no console errors or network data requests", errors);
const passed = checks.filter((c) => c.ok).length;
await writeFile(path.join(out, "results.json"), JSON.stringify({ chromium: browser.version(), passed, total: checks.length, checks }, null, 2) + "\n");
console.log(`P4.3c.2–3 · ${passed}/${checks.length}`);
await browser.close();
server.close();
if (passed !== checks.length) process.exitCode = 1;
