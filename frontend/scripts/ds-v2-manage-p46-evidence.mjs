/** P4.6-OE1 · built entry, fixture assets only. */
export async function attentionChecks({ browser, base, check, shot, button, errors }) {
  const bell = p => p.locator('button[aria-controls="attention-panel"]');
  const panel = p => p.locator("#attention-panel");
  const row = (p, id) => panel(p).locator('[data-episode="' + id + '"]');
  const link = (p, name) => panel(p).getByRole("link", { name, exact:true });
  const open = async (mode, width = 390, theme = "dark", zoom = false, extra = "") => {
    const p = await browser.newPage({
      viewport:{width,height:width===320?640:width===1440?900:844},
      isMobile:width<1000, hasTouch:width<1000, timezoneId:"Pacific/Auckland",
      reducedMotion:zoom?"reduce":"no-preference",
    });
    p.on("pageerror", e => errors.push(String(e)));
    p.on("console", m => { if(m.type()==="error") errors.push(m.text()); });
    p.on("request", r => {
      if(!r.url().startsWith("http://127.0.0.1:") || /\/api\//.test(r.url()) || r.method()!=="GET") errors.push(r.url());
    });
    p.on("websocket", () => errors.push("unexpected subscription"));
    p.setDefaultTimeout(4500);
    await p.goto(base + "&theme=" + theme + "&attention=" + mode + extra + "#/settings");
    await bell(p).waitFor();
    await p.evaluate(() => document.fonts.ready);
    if(zoom) await p.evaluate(()=>{document.documentElement.style.zoom="1.5";});
    return p;
  };
  const show = async p => {
    await bell(p).click();
    await panel(p).waitFor();
  };
  const recent = p => panel(p).locator(".ap-recent");
  const settings = p => panel(p).locator(".ap-settings");
  const entry = (p,id) => row(p,id).locator("button.ap-entry");
  const expand = async (p,id) => {
    const target = entry(p,id);
    if (await target.getAttribute("aria-expanded") !== "true") await target.click();
    await row(p,id).locator(".ap-focus").waitFor();
  };
  const disclose = async (locator, desired = true) => {
    if (await locator.evaluate(el=>el.open) !== desired) await locator.locator(":scope > summary").click();
  };
  const checkBounds = async (p,tag) => {
    const bounds = await panel(p).evaluate(el=>{
      const box=el.getBoundingClientRect();
      const capsule=document.querySelector(".ngds-capsule").getBoundingClientRect();
      const dock=document.querySelector(".ngds-dock").getBoundingClientRect();
      return {top:box.top,bottom:box.bottom,capsule:capsule.bottom,
        floor:innerWidth<850?dock.top:innerHeight,excess:el.scrollWidth-el.clientWidth,
        viewport:document.documentElement.scrollWidth-innerWidth};
    });
    check(bounds.top>=bounds.capsule-1 && bounds.bottom<=bounds.floor+1 &&
      bounds.excess<=1 && bounds.viewport<=1,tag+" safe bounds",bounds);
  };
  const capture = async (p,tag) => {
    await checkBounds(p,tag);
    await shot(p,tag);
  };
  for (const width of [390,1440,320,360,430]) for (const theme of ["dark","light"]) {
    const tag = width+"-"+theme;
    const p = await open("critical",width,theme);
    const before = await p.locator("#ngds-main").boundingBox();
    if(width<1000) await bell(p).tap();
    else {await bell(p).focus(); await p.keyboard.press("Enter");}
    await panel(p).waitFor();
    if(width<1000) await p.waitForTimeout(400);
    const box=panel(p);
    await capture(p,"compact-"+tag);
    const text=await box.innerText();
    const first=entry(p,"cold-002");
    check(JSON.stringify(before)===JSON.stringify(await p.locator("#ngds-main").boundingBox()),tag+" no reflow");
    check(await p.locator("#attention-panel-title:focus").count()===1 && await bell(p).getAttribute("aria-expanded")==="true",tag+" keyboard entry");
    check(await button(p,"Close attention").isVisible() && await box.getByRole("heading",{name:"Active",exact:true}).isVisible() &&
      !await recent(p).evaluate(el=>el.open) && !await settings(p).evaluate(el=>el.open),tag+" compact header and collapsed sections");
    check(!/Show evidence|Details|Active list complete|Europe\/Berlin|Global rules|Delivery settings/.test(text) &&
      await link(p,"Alert history").isVisible(),tag+" overview keeps history direct and technical information secondary");
    const compact=await first.innerText();
    check(/Water below target/.test(compact) && /Reservoir Node/.test(compact) && /22:00/.test(compact) &&
      /Critical/.test(compact) && /19\.8/.test(compact) && /trigger/i.test(compact),tag+" retained reading labelled in compact row");
    check(await first.getAttribute("aria-expanded")==="false" &&
      !await row(p,"cold-002").getByRole("link").count(),tag+" one row interaction");
    if(width<1000) await first.tap();
    else {await first.focus(); await p.keyboard.press("Enter");}
    const focus=row(p,"cold-002").locator(".ap-focus");
    await focus.waitFor();
    if(width<1000) await p.waitForTimeout(400); // let native touch highlight fade before recording
    await capture(p,"expanded-"+tag);
    const facts=await focus.innerText();
    check(await first.getAttribute("aria-expanded")==="true" &&
      ["Water temperature","19.8","20.2","Lower limit","22:00","Terrace Garden","Strawberry Tower","Reservoir Node"].every(v=>facts.includes(v)) &&
      /reading at (last )?trigger/i.test(facts),tag+" retained trigger, limit, Hub time and placement",facts);
    const technical=focus.locator("details.ap-tech");
    check(!await technical.evaluate(el=>el.open) && !facts.includes("Europe/Berlin"),tag+" technical evidence starts closed");
    await disclose(technical);
    const detail=await technical.innerText();
    check(detail.includes("23:55") && detail.includes("Europe/Berlin") && detail.includes("water_temp_1"),
      tag+" exact last trigger metadata available",detail);
    await checkBounds(p,"technical-"+tag);
    if(width===390 && theme==="dark") await capture(p,"technical-"+tag);
    await disclose(technical,false);
    await expand(p,"cold-001");
    check(await first.getAttribute("aria-expanded")==="false" && await box.locator('button.ap-entry[aria-expanded="true"]').count()===1 &&
      await row(p,"cold-001").getByRole("link",{name:/View measurement/}).getAttribute("href")==="#/nodes/90723c?tab=measurements&focus=90723c-water-temp-1&episode=cold-001&date=2026-12-16&source=attention",
      tag+" switching focus retains the right episode and exact channel");
    await entry(p,"cold-001").click();
    check(!await box.locator('button.ap-entry[aria-expanded="true"]').count(),tag+" second activation collapses");
    if(width===390 || width===1440){
      await disclose(recent(p));
      check(await entry(p,"returned").isVisible() && await entry(p,"disabled").isVisible(),tag+" recently closed accessible");
      await capture(p,"recently-closed-"+tag);
      await disclose(recent(p),false);
      await disclose(settings(p));
      check(await link(p,"Delivery settings").isVisible() && await button(p,"Global rules").isVisible(),tag+" disclosed settings");
      await capture(p,"settings-"+tag);
    }
    await p.keyboard.press("Escape");
    check(!await panel(p).isVisible() && await bell(p).evaluate(el=>el===document.activeElement),tag+" Escape restores bell");
    await p.close();
  }
  const p=await open("typical",390,"dark",false,"&notifications=muted");
  await show(p);
  check(await bell(p).getAttribute("data-attention")==="attention","active warning independent of global delivery");
  const evidence=row(p,"cold-001").getByRole("link",{name:/View measurement/});
  await expand(p,"cold-001");
  await evidence.click();
  await p.locator(".jn-history").waitFor();
  check((await p.locator(".jn-history").innerText()).includes("19.8") &&
    p.url().includes("focus=90723c-water-temp-1") && !await panel(p).isVisible(),"retained water temperature trigger");
  check(!(await p.locator("#ngds-main").innerText()).includes("No limits configured yet"),"matched rule does not inherit the first-run placeholder");
  await shot(p,"trigger-390-dark");
  await show(p);
  await expand(p,"cold-001");
  await evidence.click();
  check(!await panel(p).isVisible() && await p.locator(".jn-history:focus").count()===1,
    "same route closes and refocuses retained episode");
  await show(p);
  await link(p,"Alert history").click();
  await p.locator('.jn-day [data-item="alert:cold-001"] details[open]').waitFor();
  check(await button(p,"Alerts").getAttribute("aria-pressed")==="true" &&
    p.url().includes("date=2026-12-16"),"Journal alert filter, day and exact identity");
  await p.getByRole("link",{name:"View measurement evidence"}).first().click();
  await p.locator(".jn-history").waitFor();
  await p.goBack();
  await p.locator('.jn-day [data-item="alert:cold-001"] details[open]').waitFor();
  check(await button(p,"Alerts").getAttribute("aria-pressed")==="true","Journal back restores episode and filters");
  await show(p);
  await disclose(recent(p));
  await expand(p,"returned");
  check((await row(p,"returned").innerText()).includes("Returned to target") &&
    await row(p,"returned").getByRole("link",{name:/View measurement/}).isVisible(),"recovery retains exact channel");
  await disclose(row(p,"returned").locator(".ap-tech"));
  await row(p,"returned").getByText("Episode in Journal").click();
  await p.locator('.jn-day [data-item="alert:returned"] details[open]').waitFor();
  check(p.url().includes("date=2026-12-16"),"Berlin trigger day despite Auckland browser");
  await show(p);
  await disclose(recent(p));
  await expand(p,"disabled");
  check(!await row(p,"disabled").getByRole("link",{name:/View measurement/}).count(),"no alias for former pH channel");
  await row(p,"disabled").getByText("View node").click();
  await p.waitForURL(/#\/nodes\/90723c$/);
  check(!await p.locator(".jn-history").count(),"unbound channel goes only to node");
  await show(p);
  await disclose(recent(p));
  await expand(p,"removed");
  check(!await row(p,"removed").getByText(/View measurement|View node/).count() &&
    (await row(p,"removed").innerText()).includes("removed"),"no link to retired node");
  await disclose(settings(p));
  await link(p,"Delivery settings").click();
  await p.waitForURL(/#\/settings\/notifications$/);
  check(await p.getByRole("switch",{name:/Send notifications/}).getAttribute("aria-checked")==="false" &&
    await bell(p).getAttribute("data-attention")==="attention","muting leaves attention intact");
  await show(p);
  await disclose(settings(p));
  await button(p,"Global rules").click();
  await p.getByRole("dialog").waitFor();
  await shot(p,"rules-390-dark");
  await button(p,"Edit Cool reservoir").click();
  await p.locator(".rsd-impact strong").waitFor();
  check((await p.locator(".rsd-impact").innerText()).includes("1 of 8"),"recorded Applied Config preview");
  await p.getByRole("textbox",{name:/^Name/}).fill("Not recorded");
  await button(p,"Save rule").click();
  await p.locator(".rsd-error").waitFor();
  check(await p.getByRole("textbox",{name:/^Name/}).inputValue()==="Not recorded","unsupported mutation refused in editor");
  await p.getByRole("textbox",{name:/^Name/}).fill("Cool reservoir");
  await button(p,"Advanced").click();
  await p.getByLabel("Send a notification when this fires").check();
  await button(p,"Save rule").click();
  await button(p,"Edit Cool reservoir").click();
  await button(p,"Advanced").click();
  check(await p.getByLabel("Send a notification when this fires").isChecked(),"shared editor, Notify replay and refetch");
  await p.keyboard.press("Escape");
  check(!await p.getByRole("dialog").count() && await bell(p).evaluate(el=>el===document.activeElement),"dialog Escape back to bell");
  await show(p);
  check(await row(p,"cold-001").count()===1,"rule metadata and muted delivery do not close alerts");
  await button(p,"Close attention").click();
  check(!await panel(p).isVisible() && await bell(p).evaluate(el=>el===document.activeElement),"close icon restores bell");
  await p.evaluate(()=>{location.hash="#/start";});
  await p.locator(".ngds-shell .ngds-capsule").waitFor();
  await show(p);
  check(p.url().endsWith("#/start") && await row(p,"cold-001").count()===1,"setup shell keeps underlying route");
  await p.keyboard.press("Escape");
  await p.close();

  const noHistory=await open("uncached");
  await show(noHistory);
  await link(noHistory,"Alert history").click();
  await noHistory.locator(".ref-journal").getByText("Alert history unavailable",{exact:true}).waitFor();
  check(await button(noHistory,"Alerts").getAttribute("aria-pressed")==="true",
    "no retained evidence stays unavailable in the Journal");
  await noHistory.close();

  const scenarios=["quiet","critical","paged","closures","limit","monitoring","failed","cursor","services","uncached"]
    .map(mode=>({mode,width:mode==="closures"?1440:390,theme:["paged","monitoring"].includes(mode)?"light":"dark",tag:mode}));
  for(const mode of ["clear","partial","offline"]) for(const width of [390,1440]) for(const theme of ["dark","light"]){
    scenarios.push({mode,width,theme,tag:mode+"-"+width+"-"+theme});
  }
  for(const {mode,width,theme,tag} of scenarios){
    const q=await open(mode,width,theme);
    if(["uncached","offline"].includes(mode)) await button(q,"Disconnect hub").click();
    await show(q);
    const box=panel(q);
    const text=await box.innerText();
    const tone=await bell(q).getAttribute("data-attention");
    const active=box.locator('[data-episode][data-status="active"]');
    const closed=box.locator('[data-episode][data-status="closed"]');
    const ids=group=>group.evaluateAll(items=>items.map(i=>i.dataset.episode));
    const empty=["quiet","clear","closures","limit"].includes(mode);
    check(await box.locator(".ap-empty").isVisible()===empty,tag+" empty illustration needs complete current evidence");
    if(empty) check(tone==="none" && text.includes("No active alerts") && !await active.count() &&
      !/healthy|all clear/.test(text),tag+" verified absence only");
    if(mode==="clear") check(await recent(q).evaluate(el=>el.open) && text.includes("Returned to target") &&
      text.includes("16 Dec"),tag+" default open recent history on clear");
    if(mode==="critical") check(tone==="critical" && (await ids(active)).join()==="cold-002,cold-001","active order and critical tone");
    if(mode==="paged") check(await active.count()===12 && tone==="critical" && !await recent(q).evaluate(el=>el.open),
      "all four pages, no active cap");
    if(mode==="closures") check(await closed.count()===10 && await box.locator('[data-closure="recovered"]').count()===1 &&
      text.includes("legacy duplicate") && text.includes("Closed manually (legacy)"),"only recovery gets recovery styling");
    if(mode==="limit") check((await ids(closed)).slice(0,2).join()==="late-b,late-a" && await closed.count()===10 &&
      text.includes("10 of 13"),"newest closures across all pages and window limit");
    if(mode==="monitoring"||mode==="failed") check(text.includes("Monitoring") && !await active.count() &&
      text.includes("Climate Node is offline"),"assessment distinct from episodes "+mode);
    if(mode==="partial"||mode==="cursor") check(text.includes("Partial active list") && await active.count()===3 &&
      (mode==="cursor"||text.includes("Partial results")),tag+" disclose cursor failure without expansion");
    if(mode==="failed"||mode==="partial"||mode==="cursor"||mode==="uncached"||mode==="offline")
      check(!/No active alerts|Nothing needs action/.test(text),tag+" cannot show empty success");
    if(mode==="uncached"||mode==="offline") check(tone==="unknown" && text.includes("Hub unavailable") &&
      (mode==="offline"?text.includes("Last known, unresolved"):text.includes("No retained episodes")),"disconnected "+tag);
    if(mode==="services") {
      await disclose(settings(q));
      const reason=await settings(q).innerText();
      check(!await button(q,"Global rules").count() && !await link(q,"Delivery settings").count() &&
        reason.includes("Global rules unavailable") && reason.includes("Delivery settings unavailable"),"settings and rule source unavailable");
    }
    await capture(q,tag);
    if(mode==="closures"){
      await expand(q,"prior-14");
      check((await row(q,"prior-14").innerText()).includes("Trial probe") &&
        !await row(q,"prior-14").getByText(/View node|View measurement/).count(),"never target the new generation");
    }
    if(mode==="monitoring"){
      const monitor=box.locator(".ap-monitoring");
      await monitor.locator("button.ap-entry").click();
      check(await monitor.getByRole("link",{name:/View node/}).isVisible() && !await monitor.getByRole("link",{name:/View measurement/}).count(),
        "monitoring leads only to its node");
    }
    if(mode==="offline"){
      await expand(q,"cold-001");
      check(!await row(q,"cold-001").getByRole("link",{name:/View node|View measurement/}).count(),tag+" last known has no live route");
    }
    if(mode==="paged") {
      await expand(q,"cold-001");
      const samePanel=await box.evaluate(el=>{
        const row=el.querySelector('button.ap-entry[aria-expanded="true"]').getBoundingClientRect();
        const panel=el.getBoundingClientRect();
        return row.top>=panel.top-1 && row.bottom<=panel.bottom+1 && el.scrollTop>0;
      });
      check(samePanel,"last row can expand inside the long list");
    }
    if(mode==="paged"||mode==="limit"){
      await link(q,"Alert history").focus();
      const visible=await box.evaluate(el=>{
        const r=document.activeElement.getBoundingClientRect(), b=el.getBoundingClientRect();
        return r.top>=b.top && r.bottom<=b.bottom && el.scrollTop>0;
      });
      check(visible,mode+" keyboard reaches footer within scroll area");
      await shot(q,mode+"-footer");
      if(mode==="paged"){
        await disclose(settings(q));
        await disclose(settings(q).locator(".ap-tech"));
        check((await settings(q).innerText()).includes("Active list complete"),"query completeness on demand");
      }
      if(mode==="limit"){
        await link(q,"Alert history").click();
        await q.locator('.jn-day [data-item="alert:late-b"] details[open]').waitFor();
        check(await q.locator('.jn-day [data-item="alert:outside"]').count()===1,"history outside closure window is still in Journal");
      }
    }
    await q.close();
  }
  for(const [width,theme] of [[320,"light"],[390,"dark"],[1440,"light"]]){
    const q=await open("critical",width,theme,true);
    await show(q);
    await expand(q,"cold-002");
    await capture(q,"enlarged-"+width);
    await link(q,"Alert history").focus();
    await q.keyboard.press("Tab");
    check(await settings(q).locator(":scope > summary").evaluate(el=>el===document.activeElement),"keyboard reaches settings "+width);
    await q.keyboard.press("Enter");
    check(await settings(q).evaluate(el=>el.open),"keyboard opens settings "+width);
    await q.keyboard.press("Tab");
    await q.keyboard.press("Tab");
    check(await button(q,"Global rules").evaluate(el=>el===document.activeElement),"ordered keyboard access to last action "+width);
    await q.keyboard.press("Enter");
    await q.getByRole("dialog").waitFor();
    check(await q.locator(".rsd-body").evaluate(el=>el.scrollWidth<=el.clientWidth+1),"editor fits "+width);
    await q.close();
  }
}
