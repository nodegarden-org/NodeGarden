/** P4.4a • run against the built reference. No device or data transport. */
import { createServer } from "node:http";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";

const [dist, out, mode] = process.argv.slice(2);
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
const button = (p, name) => p.getByRole("button", { name, exact: true });
const click = (p, name) => button(p, name).click();
const shot = (p, name) => p.screenshot({ path: path.join(out, name + ".png"), animations: "disabled" });
const day = p => p.locator(".jn-day");
const date = (p, number) => p.locator('.jn-grid button:not([data-outside])').filter({ hasText: new RegExp("^" + number + "(?:\\+)?$") });
async function open(width, theme, scenario = "history", zoom = false) {
  const p = await browser.newPage({
    viewport: { width, height: width === 1440 ? 900 : width === 320 ? 640 : 844 },
    isMobile: width < 1000, hasTouch: width < 1000, reducedMotion: zoom ? "reduce" : "no-preference",
    timezoneId: "Pacific/Auckland",
  });
  p.setDefaultTimeout(5000);
  p.on("pageerror", e => errors.push(String(e)));
  p.on("console", m => { if (m.type() === "error") errors.push(m.text()); });
  p.on("request", r => { if (!r.url().startsWith("http://127.0.0.1:") || /\/api\//.test(r.url())) errors.push(r.url()); });
  await p.goto(`${base}&theme=${theme}#/journal?scenario=${scenario}`);
  await p.locator(".ref-journal").waitFor();
  await p.evaluate(() => document.fonts.ready);
  if (zoom) await p.evaluate(() => { document.documentElement.style.zoom = "1.5"; });
  await p.locator(".ngds-shell__header").evaluate(el => window.scrollBy(0, el.getBoundingClientRect().top));
  return p;
}
async function fits(p, name) {
  const result = await p.evaluate(() => ({
    viewport: innerWidth, width: document.documentElement.scrollWidth,
    outside: [...document.querySelectorAll(".ref-journal button,.ref-journal summary,.ref-journal select")].filter(el =>
      el.getBoundingClientRect().right > innerWidth + 1 || el.getBoundingClientRect().left < -1).map(el => el.innerText),
  }));
  check(result.width <= result.viewport + 1 && !result.outside.length, name + " fits", result);
}
async function center(el) {
  await el.evaluate(e => e.scrollIntoView({ block: "center", behavior: "instant" }));
}
async function reachable(el, name) {
  await center(el);
  check(await el.evaluate(e => {
    const r = e.getBoundingClientRect();
    return e.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
  }), name + " clear of floating controls");
}
// OE1 uses the same shell, timezone and browser checks. Run with
// focus-before on the evaluated build, focus-after on the refined build.
async function focusChecks(before) {
  const views = [[390,"light"],[390,"dark"],[1440,"light"],[1440,"dark"]];
  if (!before) views.push([320,"light",true],[320,"dark",true],[360,"light"],[430,"dark"]);
  for (const [width,theme,zoom] of views) {
    const p = await open(width,theme,"history",zoom);
    const tag = width + "-" + theme;
    const cases = [
      [16,"manual","Nutrient change",["Date","Time","Time zone","Garden","System"],"09:10"],
      [16,"recovered","pH above limit",["Date","Started","Recovered","Duration","Time zone","Garden","System","Node","Rule"],"11:42"],
      [19,"expected","First flowers",["Date","Garden","System"],"Expectation"],
      [4,"archived","Moved the seedlings",["Date","Garden","System","Node"],"Propagation Node (deleted)"],
      [8,"garden","Watered the beds",["Date","Time","Time zone","Garden"],"17:40"],
      [13,"closed","Previous pH limit",["Date","Started","Closed","Duration","Time zone","Garden","System","Node","Rule"],"Closed when rule was disabled"],
    ];
    if (!before) cases.push(
      [14,"node","Checked the reservoir",["Date","Garden","System","Node"],"Reservoir Node"],
      [15,"global","Winter growing notes",["Date"],"Global journal"],
      [12,"open","pH below limit",["Date","Started","Time zone","Garden","System","Node"],"Ongoing"],
    );
    for (const [number,kind,title,labels,fact] of cases) {
      if (number === 14) {
        await p.goto(base + "&theme=" + theme + "#/journal?scenario=focus");
        await p.locator(".jn-day").waitFor();
      }
      const name = kind + "-" + tag;
      await center(date(p,number));
      await date(p,number).click();
      const entry = day(p).locator("details").filter({hasText:title});
      const summary = entry.locator("summary");
      await center(summary);
      if (width === 1440 || zoom) {
        await summary.focus();
        await p.keyboard.press("Enter");
        check(await summary.evaluate(el => el === document.activeElement && el.matches(":focus-visible")), name+" keyboard focus");
      } else await summary.tap();
      await entry.locator(".jn-evidence").waitFor();
      if (width < 1000) await entry.evaluate(el => window.scrollBy(0,el.getBoundingClientRect().top - 110));
      else {
        await p.mouse.move(0, 0);
        await p.evaluate(() => window.scrollTo(0,0));
      }
      await fits(p,name);
      if (["manual","recovered","expected"].includes(kind) || (!before && (width === 390 || zoom))) {
        if (width < 1000 && !zoom) await p.waitForTimeout(400); // allow the native tap highlight to fade
        await shot(p,name);
      }
      if (!before) {
        const keys = await entry.locator("dt").allInnerTexts();
        check(keys.join("|") === labels.join("|"),name+" applicable facts only",keys);
        const copy = await entry.innerText();
        check(copy.includes(fact) && copy.includes(number+" December 2026"),name+" effective day and context",copy);
        const authored = !["recovered","closed","open"].includes(kind);
        check(await entry.locator("button,input,a:not(.jn-link)").count() === Number(authored) &&
          (!authored || await button(entry,"Edit").isVisible()),name+" only authored rows can edit");
        check(await entry.evaluate(el => el.scrollWidth <= el.clientWidth+1),name+" wraps");
        if (kind === "recovered" || kind === "closed") {
          check(copy.includes("10:25") && copy.includes("11:42") && copy.includes("1 h 17 min") &&
            copy.includes("Returned to target") === (kind === "recovered"),name+" honest closure");
        }
        if (kind === "global") check(copy.includes("spare pots under cover.") &&
          await entry.locator(".jn-note").evaluate(el=>el.textContent.length>240),name+" full note");
        if (kind === "archived") check(copy.includes("Trial Tower (now Strawberry Tower)"),name+" snapshot and current name");
        if (kind === "node") check(await entry.locator(".jn-note").count()===0,name+" no empty note");
        await reachable(entry.locator("dd").last(), name+" final fact");
        if (zoom && ["recovered","global"].includes(kind)) await shot(p,name+"-end");
        await reachable(summary,name+" summary");
      }
      await summary.focus();
      await p.keyboard.press("Space");
      check(await entry.evaluate(el => !el.open && document.activeElement===el.firstElementChild),name+" close keeps focus");
    }
    await p.close();
  }
}

async function workspaceChecks() {
  for (const theme of ["light", "dark"]) {
    for (const width of [320, 360, 390, 430, 1440]) {
      const p = await open(width, theme);
      const tag = width + "-" + theme;
      await fits(p, tag);
      check(await p.locator('.ngds-dock a[aria-current="page"][href="#/journal"]').count() === 1, tag + " global destination");
      check(await p.locator(".jn-grid button").count() === 42, tag + " six weeks");
      check(await p.locator('.jn-grid button[aria-current="date"]').innerText().then(s=>s.trim()==="16"), tag + " hub today");
      const [a,b] = await Promise.all([p.locator(".jn-calendar").boundingBox(), day(p).boundingBox()]);
      check(width === 1440 ? b.x >= a.x + a.width : b.y >= a.y + a.height, tag + " panel position");
      const ids = await day(p).locator("li").evaluateAll(els => els.map(el=>el.dataset.item));
      check(ids.length === 2 && ids[0].startsWith("je_") && ids[1] === "alert:ph-16", tag + " ordered identities", ids);
      await shot(p, "journal-" + tag);
      await reachable(button(p,"Today"), tag + " today");
      await reachable(day(p).locator("summary").last(), tag + " last row");
      if (width < 1000) {
        await shot(p, "day-" + tag);
        await center(date(p, 19));
        await date(p, 19).tap();
        check((await day(p).innerText()).includes("Expectation"), tag + " touch");
      }
      await p.close();
    }
    const p = await open(320, theme, "history", true);
    await fits(p, theme + " 150%");
    await center(date(p,16));
    await shot(p, "calendar-150-" + theme);
    await reachable(button(p,"Filters"), theme + " large filters");
    await click(p,"Filters");
    await fits(p, theme + " 150% filters");
    await center(p.locator(".jn-fields select").last());
    await p.locator(".jn-fields select").first().focus();
    for (let i=0; i<3; i++) await p.keyboard.press("Tab");
    await p.waitForTimeout(180);
    check(await p.locator(".jn-fields select").last().evaluate(el=>{
      const r=el.getBoundingClientRect();
      return el===document.activeElement && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }), theme+" zoom keyboard focus clear");
    await shot(p,"filters-150-" + theme);
    await reachable(day(p).locator("summary").last(), theme + " large last row");
    await shot(p,"day-150-" + theme);
    await p.close();
  }
  {
    const p = await open(1440,"dark");
    const text = () => day(p).innerText();
    const selected = p.locator('.jn-grid button[aria-pressed="true"]');
    const local = await p.evaluate(instant => new Date(instant).getDate(), "2026-12-16T22:55:00Z");
    check(local === 17 && (await text()).includes("16 Dec"), "M-JN-4 Auckland already tomorrow");
    await selected.focus();
    await p.keyboard.press("ArrowRight");
    check(await selected.evaluate(el => el === document.activeElement && el.matches(":focus-visible")) &&
      (await text()).includes("17 Dec") && await date(p,16).getAttribute("aria-current") === "date", "keyboard focus, today and selection independent");
    await click(p,"Next day");
    check((await text()).includes("18 Dec"), "next day");
    await click(p,"Previous day");
    check((await text()).includes("17 Dec"), "previous day");
    await date(p,19).click();
    check((await text()).includes("Expectation") && await day(p).locator("button:visible").count() === 2,"future, no task actions");
    await shot(p,"expectation-dark");
    await click(p,"Add entry");
    check((await p.getByRole("dialog").innerText()).includes("Only an expectation"), "future explained before writing");
    await p.keyboard.press("Escape");
    await p.getByRole("dialog").waitFor({state:"hidden"});
    check(await button(p,"Add entry").evaluate(el=>el===document.activeElement), "focus return");
    await date(p,13).click();
    check((await date(p,13).innerText()).includes("+") && await day(p).locator("li").count()===5, "multiple and overflow");
    check((await text()).includes("Closed when rule was disabled") && (await day(p).locator("li").last().innerText()).includes("Expectation"), "administrative close, untimed last");
    await shot(p,"multiple-dark");
    await date(p,4).click();
    await day(p).locator("summary").click();
    check((await text()).includes("Propagation Node (deleted)") && (await text()).includes("Trial Tower (now Strawberry Tower)") &&
      await day(p).locator('a[href^="#/nodes/"]').count()===0 &&
      await day(p).locator('a[href="#/systems/strawberry-tower"]').count()===1, "deleted node stays unlinked and renamed System keeps its route");
    await shot(p,"archived-dark");
    await click(p,"Today");
    await click(p,"Alerts");
    await day(p).locator("summary").click();
    check((await text()).includes("Read only") && !(await text()).includes("Nutrient change") &&
      await day(p).locator("li button").count()===0, "episodes read-only");
    await click(p,"Manual");
    check((await text()).includes("Nutrient change") && !(await text()).includes("pH above limit"),"manual only");
    await click(p,"All");
    await date(p,15).click();
    check((await text()).includes("No entries for this day"),"empty day");
    await shot(p,"empty-day-dark");
    await click(p,"Today");
    await click(p,"Next month");
    check((await text()).includes("Nothing recorded this month") && (await text()).includes("16 Jan"), "quiet month with history");
    await shot(p,"empty-month-dark");
    await click(p,"Today");
    await click(p,"Filters");
    const field = name => p.getByRole("combobox",{name,exact:true});
    await field("Garden").selectOption("terrace");
    await field("System").selectOption("strawberry-tower");
    await field("Node").selectOption("retired");
    await field("Entry type").selectOption("note");
    await click(p,"Filters");
    await click(p,"Previous month");
    check((await text()).includes("Nothing matches") && (await p.locator(".jn-bar.jn-muted").innerText()).includes("Propagation Node (deleted)") &&
      await button(p,"Manual").getAttribute("aria-pressed")==="true", "filters persist and remain visible");
    await shot(p,"filtered-dark");
    await click(p,"Filters");
    check(await field("Node").inputValue()==="retired","active option survives missing list");
    await click(p,"Clear filters");
    await date(p,17).click();
    check((await text()).includes("Planted strawberries"),"clear restores history");
    await click(p,"Today");
    await field("Entry type").selectOption("expectation");
    await date(p,19).click();
    check((await text()).includes("First flowers"),"manual expectation filter");
    await click(p,"Alerts");
    check(await field("Entry type").inputValue()==="all","alert selection clears incompatible subtype");
    await click(p,"Disconnect hub");
    check(await p.locator(".jn-grid").count()===0 && await button(p,"Add entry").isDisabled(),"hub unavailable");
    await shot(p,"disconnected-dark");
    await click(p,"Reconnect hub");
    check((await text()).includes("19 Dec"),"reconnect retains selection");
    await p.locator('.ngds-dock a[href="#/hardware"]').click();
    await p.locator(".ref-workshop").waitFor();
    await p.locator('.ngds-dock a[href="#/journal"]').click();
    await day(p).waitFor();
    check((await text()).includes("Nutrient change"),"hardware to global Journal");
    await p.close();
  }
  for (const scenario of ["partial","first","slow"]) {
    const p = await open(390,"light",scenario);
    if (scenario === "partial") {
      check((await p.locator(".ref-journal").innerText()).includes("Alert history unavailable") &&
        (await day(p).innerText()).includes("Nutrient change"),"M-JN-3 manual survives");
      await shot(p,"partial-notice-light");
      await center(day(p));
      await shot(p,"partial-light");
      await click(p,"Alerts");
      check((await day(p).innerText()).includes("unavailable"), "partial source never empty alerts");
    } else if (scenario === "first") {
      check((await day(p).innerText()).includes("Your growing story starts here"),"M-JN-2 first run");
      await center(day(p));
      await shot(p,"first-light");
    } else {
      await day(p).locator("li").first().waitFor();
      await click(p,"Previous month");
      await shot(p,"loading-light");
      check((await day(p).innerText()).includes("Loading November") &&
        await p.locator(".jn-marks i, .jn-marks svg, [data-item]").count()===0, "old month never relabelled");
      await click(p,"Previous month");
      await click(p,"Next month");
      await p.locator('.jn-grid[aria-busy="false"]').waitFor();
      check((await day(p).innerText()).includes("16 Nov") && await date(p,17).locator(".jn-marks i").count()===1 && await p.locator(".jn-marks svg").count()===0,"latest window wins");
    }
    await p.close();
  }
}

try {
  if (mode === "attention") {
    const { attentionChecks } = await import("./ds-v2-manage-p46-evidence.mjs");
    await attentionChecks({ browser, base, errors, check, shot, button });
  } else if (mode === "advanced") {
    const { advancedChecks } = await import("./ds-v2-manage-p45d-evidence.mjs");
    await advancedChecks({ browser, base, errors, check, shot, button });
  } else if (mode === "notifications") {
    const { notificationChecks } = await import("./ds-v2-manage-p45c-evidence.mjs");
    await notificationChecks({ browser, base, errors, check, shot, button });
  } else if (mode === "media") {
    const { mediaChecks } = await import("./ds-v2-manage-p45b-evidence.mjs");
    await mediaChecks({ browser, base, errors, check, shot, button });
  } else if (mode === "settings") {
    const { settingsChecks } = await import("./ds-v2-manage-p45a-evidence.mjs");
    await settingsChecks({ browser, base, errors, check, shot, button });
  } else if (mode === "connected") {
    const { connectedChecks } = await import("./ds-v2-manage-p44c-evidence.mjs");
    await connectedChecks({ open, day, check, shot, button, click, date, center, fits, reachable });
  } else if (mode === "author") {
    const { authorChecks } = await import("./ds-v2-manage-p44b-evidence.mjs");
    await authorChecks({ open, day, check, shot, button, click, date, center });
  } else if (mode === "focus-before" || mode === "focus-after") await focusChecks(mode === "focus-before");
  else await workspaceChecks();
  check(!errors.length, "static assets only, no browser errors", errors);
} finally {
  await browser.close();
  server.close();
}
await writeFile(path.join(out,"results.json"), JSON.stringify(checks,null,2)+"\n");
console.log(checks.filter(c=>c.ok).length, "/", checks.length);
if (checks.some(c=>!c.ok)) process.exitCode = 1;
