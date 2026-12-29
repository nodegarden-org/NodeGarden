/** P4.3d • run against the built reference. No device or data transport. */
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

async function shot(p, name, el) {
  await p.waitForTimeout(280);
  if (el) {
    await el.evaluate(b => b.scrollIntoView({block:"center",behavior:"instant"}));
    await p.waitForTimeout(150);
  }
  await p.screenshot({ path: path.join(out, name + ".png"), animations: "disabled" });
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

async function visible(p, name, tag, el = button(p,name)) {
  await el.evaluate(b => b.scrollIntoView({ block: "center", behavior: "instant" }));
  check(await el.evaluate(b => {
    const r = b.getBoundingClientRect();
    return r.top >= 0 && r.bottom < innerHeight && r.height >= 44 && r.left >= 0 && r.right <= innerWidth &&
      document.documentElement.scrollWidth <= innerWidth && [r.top+2, r.bottom-2].every(y =>
        b.contains(document.elementFromPoint(r.x + r.width/2, y)));
  }), tag + " · " + name + " in viewport and clear of navigation");
}


const summary = (p,label) => board(p).locator("summary").filter({hasText: label}).first();
async function toggle(p,label) {
  const el = summary(p,label);
  await el.scrollIntoViewIfNeeded();
  await el.focus();
  await p.keyboard.press("Enter");
  await p.waitForTimeout(60);
}
const text = async p => board(p).innerText();
const remove = "Remove from Hub";
const confirm = p => p.getByRole("dialog").getByRole("button",{name: remove});
for (const width of [320,390,1440]) for (const theme of ["light","dark"]) {
  const tag = width + "-" + theme;
  await test(tag,async()=>{
    const p = await open(width,theme,"2b9d55",true);
    if (width === 320) await p.evaluate(()=>document.documentElement.style.zoom="1.5");
    const power = summary(p,"Power & runtime");
    check(await board(p).locator("details[open]").count()===0,tag+" collapsed");
    await shot(p,"collapsed-"+tag,power);
    if(width===390) await power.tap();
    else await toggle(p,"Power & runtime");
    check(await button(p,"Sleep").isDisabled() && await button(p,"Keep awake").isDisabled() &&
      /not supported by the current firmware/.test(await text(p)) && /82%/.test(await text(p)),tag+" blocked actions and battery evidence");
    await shot(p,"power-"+tag,button(p,"Sleep"));
    await toggle(p,"Diagnostics");
    check(await board(p).locator("time").evaluateAll(times=>new Set(times.map(t=>t.dateTime)).size>8),tag+" individual observation times");
    await shot(p,"diagnostics-"+tag,board(p).getByText("Hardware & runtime",{exact:true}));
    await toggle(p,"Battery history");
    await board(p).getByText("Raw samples").waitFor();
    await click(p,"7d");
    await board(p).getByText(/Downsampled/).waitFor();
    check(await board(p).locator(".ngds-spark").count()===2,tag+" hourly battery gauges");
    await shot(p,"battery-"+tag,board(p).getByText(/Downsampled/));
    check(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
      [...document.querySelectorAll(".ref-nc, .ref-tech,.ref-evidence,.ref-range")].every(el=>el.scrollWidth<=el.clientWidth+1)),tag+" fits");
    await visible(p,remove,tag);
    await click(p,remove);
    const dialog = p.getByRole("dialog");
    const body = await dialog.innerText();
    check(/snapshots and timelapses/i.test(body) && /previous reinstallations/.test(body) &&
      /rediscovery/.test(body) && body.includes(await p.locator("h1").first().innerText()),tag+" named node and lifecycle consequences",body);
    check(await dialog.evaluate(el => {
      const rect = el.getBoundingClientRect();
      return rect.top >= -1 && rect.bottom <= innerHeight+1 && el.scrollWidth <= el.clientWidth+1;
    }), tag+" dialog stays in viewport");
    await shot(p,"confirm-"+tag);
    await confirm(p).focus();
    check(await confirm(p).evaluate(el => {
      const rect = el.getBoundingClientRect();
      return rect.top >= -1 && rect.bottom <= innerHeight+1 &&
        el.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2));
    }),tag+" confirmation reachable by keyboard");
    if(width===320) await shot(p,"footer-"+tag);
    await p.keyboard.press("Escape");
    await dialog.waitFor({state:"hidden"});
    check(await button(p,remove).evaluate(el=>document.activeElement===el),tag+" cancel restores focus");
    await p.close();
  });
}
await test("partial and raw",async()=>{
  const p=await open(390,"dark");
  await p.locator(".ref-band__controls > summary").click();
  await p.getByLabel("History responses",{exact:true}).selectOption("partial");
  await p.locator(".ref-band__controls > summary").click();
  await click(p,"Change");
  await card(p,"Reading frequency").locator("select").first().selectOption("60");
  await click(p,"Save");
  await toggle(p,"Diagnostics");
  for(const name of ["Diagnostics history","Technical node events","Configuration revision history","Command history","Calibration history"]) await toggle(p,name);
  await button(p,"Retry").waitFor();
  check(/Revision 4 · Desired/.test(await text(p)) && /connectivity · info/.test(await text(p)) && /Free heap/.test(await text(p)),"isolated failure");
  await shot(p,"partial",button(p,"Retry"));
  await click(p,"Retry");
  await board(p).getByText("Raw samples").waitFor();
  await shot(p,"raw-history",board(p).getByText("Raw samples"));
  await click(p,"Hourly");
  await board(p).getByText(/Downsampled/).waitFor();
  await toggle(p,"Cumulative totals");
  check((await text(p)).includes("3 → 3") && (await text(p)).includes("0 → 0"),"counter reset starts new segment");
  await shot(p,"hourly",summary(p,"Cumulative totals"));
  for(const name of ["Public Node Snapshot","Applied configuration","Desired configuration"]) await toggle(p,name);
  const raw = () => board(p).locator("pre").evaluateAll(els=>els.map(el=>JSON.parse(el.textContent)));
  const [snapshot,applied,desired]=await raw();
  check(snapshot.node_id==="90723C" && snapshot.config.desired_version===4 && snapshot.config.applied_version===3 &&
    Object.values(applied.intervals).every(x=>x===30) && Object.values(desired.intervals).every(x=>x===60),"applied and desired public payloads");
  await p.context().grantPermissions(["clipboard-write","clipboard-read"]);
  await click(p,"Copy Desired configuration");
  check(await p.evaluate(()=>navigator.clipboard.readText()).then(x=>x===JSON.stringify(desired,null,2)).catch(()=>false) ||
    /Copy command/.test(await text(p)), "copy or native selection");
  await shot(p,"desired",summary(p,"Desired configuration"));
  await next(p);await next(p);
  const [,after,requested]=await raw();
  check(JSON.stringify(after)===JSON.stringify(requested),"same evidence after acknowledgement");
  await p.close();
});
for (const width of [320,390,1440]) for (const theme of ["light","dark"]) {
  const tag = width + "-" + theme;
  await test("firmware " + tag, async () => {
    const p = await open(width,theme,"7c1001",true,"&ws=update");
    if (width === 320) await p.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
    const fw = card(p,"Firmware");
    const update = fw.getByRole("link",{ name:"Update this node", exact:true });
    const edit = card(p,"Identity & placement").getByRole("button",{ name:"Edit", exact:true });
    const style = el => el.evaluate(link => {
      const s = getComputedStyle(link);
      return [s.color, s.fontSize, s.fontWeight, s.lineHeight, s.textDecorationLine, s.minHeight];
    });
    const appearance = await style(update);
    check(await update.innerText() === "Update" && appearance[4] === "none" &&
      JSON.stringify(appearance) === JSON.stringify(await style(edit)), tag+" Update matches Edit",appearance);
    check((await fw.innerText()).includes("9a01f3c5"),tag+" running build");
    await visible(p,"Update",tag,update);
    await shot(p,"update-"+tag,fw);
    if (width === 1440) {
      await update.focus();
      await p.keyboard.press("Shift+Tab");
      await p.keyboard.press("Tab");
      check(await update.evaluate(el => el.matches(":focus-visible") &&
        getComputedStyle(el).outlineStyle !== "none" && parseFloat(getComputedStyle(el).outlineWidth) > 0),
        tag+" visible keyboard focus");
      await shot(p,"focus-"+tag,fw);
      await p.keyboard.press("Enter");
    } else await update.tap();
    await button(p,"Update this node").waitFor();
    check(p.url().includes("/firmware/review?nodes=7C1001"),tag+" existing review without sending");
    await p.close();
  });
}
for (const scenario of ["running_one","closed","no_artifact"]) await test(scenario,async()=>{
  const p=await open(390,"dark","7c1001",false,"&ws=update&ota="+scenario);
  const firmware=card(p,"Firmware");
  check(!await firmware.getByRole("link",{name:"Update this node"}).count() &&
    (scenario!=="running_one" || (await firmware.innerText()).includes("Updating to")),scenario+" respects OTA gate",await firmware.innerText());
  await shot(p,"firmware-"+scenario,firmware);
  await p.close();
});
for(const mode of ["storage","refused","retained","lost","success"]) await test(mode,async()=>{
  const p=await open(390,"light",mode==="storage"?"c4a012":"71e4c9");
  await p.locator(".ref-band__controls > summary").click();
  await p.getByLabel("Removal response",{exact:true}).selectOption(mode);
  await p.locator(".ref-band__controls > summary").click();
  if(mode==="success"){
    await toggle(p,"Power & runtime");await toggle(p,"Diagnostics");
    await toggle(p,"Command history");
    await board(p).getByText("No entries in this history.").waitFor();
    check(/No entries/.test(await text(p)), "empty command list is explicit");
    check(/Last known/.test(await text(p)) && /Unknown/.test(await text(p)) && /Free heap/.test(await text(p)), "partial offline facts");
    await shot(p,"offline",summary(p,"Diagnostics"));
    await click(p,"Disconnect hub");
    check(await button(p,remove).isDisabled(),"hub must be reachable");
    await click(p,"Reconnect hub");
  }
  await click(p,remove); await click(p,"Cancel");
  check(await button(p,remove).isEnabled(),mode+" explicit cancel");
  await click(p,remove);await confirm(p).click();
  check(await button(p,remove).isDisabled() && /Removing/.test(await text(p)),mode+" stays until answer");
  await next(p);
  if(["lost","retained"].includes(mode)){
    await click(p,"Simulate reload");
    check(await button(p,remove).isDisabled() && /unknown/.test(await text(p)),mode+" re-entry without resend");
    await shot(p,"uncertain-"+mode,button(p,"Check registration"));
    await click(p,"Check registration");await next(p);
  }
  if(["success","lost"].includes(mode)){
    await p.getByText(/was removed from this hub/).waitFor();
    check(p.url().endsWith("#/hardware") && await p.locator('[data-node="71E4C9"]').count()===0,mode+" reconciled inventory");
    await shot(p,"removed-"+mode);
  }else{
    check(await button(p,remove).isEnabled() && (mode==="storage"?/already be permanently deleted/:/still active|remains active/).test(await text(p)),mode+" registration retained");
    await shot(p,mode,button(p,remove));
  }
  await p.close();
});
check(!errors.length, "no console errors or network data requests", errors);
const passed = checks.filter((c) => c.ok).length;
await writeFile(path.join(out, "results.json"), JSON.stringify({ chromium: browser.version(), passed, total: checks.length, checks }, null, 2) + "\n");
console.log(`P4.3d · ${passed}/${checks.length}`);
await browser.close();
server.close();
if (passed !== checks.length) process.exitCode = 1;
