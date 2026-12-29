/** P4.4c · use the same static-only browser harness and fixture controls as P4.4a/b. */
export async function connectedChecks({ open, day, check, shot, button, click, date, center, fits, reachable }) {
  const id = "ae_0000000000000001";
  const route = "connected&date=2026-12-16&event=alerts&episode=" + id;
  const row = (p, key) => day(p).locator('[data-item="alert:' + key + '"]');
  const go = (p, hash) => p.evaluate(next => { location.hash = next; }, hash);
  const focus = p => row(p, id).locator("details[open]");
  const evidence = p => focus(p).getByRole("link", { name: "View measurement evidence" });
  const pressed = async (p, name) => await button(p, name).getAttribute("aria-pressed") === "true";
  const href = "#/nodes/90723c?tab=measurements&focus=90723c-ph-1&episode=" + id + "&date=2026-12-16";
  for (const [width, theme, zoom] of [[390,"dark"],[390,"light"],[1440,"dark"],[1440,"light"],[320,"dark",true],[360,"light"],[430,"dark"]]) {
    const p = await open(width, theme, route, zoom);
    const tag = width + "-" + theme;
    await evidence(p).waitFor();
    await fits(p,tag);
    check(await pressed(p,"Alerts") && await day(p).locator("li").count()===2 &&
      await day(p).locator("li").first().getAttribute("data-item")==="alert:"+id, tag+" hub day, filter and chronological identity");
    const text = await focus(p).innerText();
    check(["Critical","Read only","00:25","01:42","1 h 17 min","Returned to target"].every(s=>text.includes(s))
      && !await focus(p).locator("button,input").count(),tag+" episode lifecycle without mutation");
    check(await evidence(p).getAttribute("href")===href,tag+" exact node, measurement, day and episode");
    await reachable(evidence(p), tag+" evidence");
    if (zoom) await shot(p,"zoom-link");
    await center(focus(p));
    await shot(p,"episode-"+tag);
    if (width===1440 || zoom) {
      await evidence(p).focus();
      await p.keyboard.press("Enter");
    } else await evidence(p).tap();
    const panel = p.locator(".jn-history");
    await panel.waitFor();
    await p.locator('.ngds-focus[data-focus-id="90723c-ph-1"]').waitFor();
    const history = await panel.innerText();
    check(p.url().endsWith(href) && history.includes("00:30") && history.includes("7.5") && history.includes("7.2")
      && !history.includes("6.12") && history.includes("No signal history"), tag+" last trigger independent of live channel");
    check(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && document.documentElement.scrollWidth<=innerWidth+1),tag+" history fits");
    await center(panel);
    await shot(p,"measurement-"+tag);
    await p.goBack();
    await evidence(p).waitFor();
    await p.waitForFunction(()=>document.activeElement?.classList.contains("jn-measure"));
    check(await pressed(p,"Alerts") && await focus(p).isVisible(),tag+" Back restores focus and filter");
    await click(p,"All");
    check(await day(p).locator("li").count()===3 && (await date(p,16).innerText()).includes("+"),tag+" both alerts and manual marker");
    const manual = day(p).locator("details").filter({hasText:"Nutrient change"});
    await manual.locator("summary").click();
    await center(manual);
    await shot(p,"context-"+tag);
    check(await manual.locator('a[href="#/systems/strawberry-tower"]').count()===1 &&
      await manual.locator('a[href="#/gardens/terrace"]').count()===1,tag+" D-7 and Garden");
    await p.close();
  }

  const p=await open(390,"dark","connected");
  await date(p,11).click();
  await day(p).locator("summary").click();
  const moved = await day(p).innerText();
  check(moved.includes("Trial Node (now Reservoir Node)") && moved.includes("Backyard Garden") && !moved.includes("Strawberry Tower"),"original placement");
  await center(day(p));
  await shot(p,"moved");
  for (const path of ["gardens/backyard","nodes/90723c"]) {
    await day(p).locator('a[href="#/'+path+'"]').click();
    await button(p,"Add journal entry").waitFor();
    check(p.url().endsWith("#/"+path),"canonical "+path);
    await p.goBack();
    await day(p).locator("details[open]").waitFor();
  }
  await date(p,9).click();
  await row(p,"retired-09").locator("summary").click();
  check((await day(p).innerText()).includes("Closed when node was removed") &&
    !await day(p).locator('a[href^="#/nodes/"]').count(),"retired node has neither route nor evidence action");
  await center(day(p));
  await shot(p,"retired");
  await date(p,13).click();
  await row(p,"ph-13").locator("summary").click();
  check((await row(p,"ph-13").innerText()).includes("Closed when rule was disabled") &&
    !await row(p,"ph-13").locator(".jn-measure").count(),"legacy channel never aliases ph_1");
  await date(p,4).click();
  await click(p,"Filters");
  await p.getByRole("combobox",{name:"System",exact:true}).selectOption("strawberry-tower");
  await click(p,"Filters");
  await day(p).locator("summary").click();
  await day(p).getByRole("link",{name:"Trial Tower (now Strawberry Tower)"}).click();
  await button(p,"Add journal entry").waitFor();
  check(p.url().endsWith("#/systems/strawberry-tower"),"rename resolves exact System");
  await p.goBack();
  await day(p).locator("details[open]").waitFor();
  await click(p,"Previous month");
  check((await p.locator(".jn-bar.jn-muted").innerText()).includes("Strawberry Tower") &&
    (await day(p).innerText()).includes("4 Nov"),"restore selected date and filter through Back and month change");
  await go(p,"#/journal?scenario=connected&event=alerts&date=2026-12-13&episode="+id);
  await p.getByText("Episode unavailable",{exact:true}).waitFor();
  check(!await day(p).locator("details[open]").count(),"no unrelated fallback");
  await go(p,href.replace("90723c-ph-1","90723c-water-temp-1"));
  await p.getByText("Measurement evidence unavailable",{exact:true}).waitFor();
  check(!await p.locator(".ngds-focus").count(),"stale route cannot present different channel");
  await go(p,"#/journal?scenario=partial&event=alerts&date=2026-12-16&episode="+id);
  await day(p).waitFor();
  check((await day(p).innerText()).includes("unavailable"),"partial Alert source distinguished");
  await click(p,"Manual");
  check((await day(p).innerText()).includes("Nutrient change"),"partial source leaves manual intact");
  await p.close();

  const q=await open(390,"light",route);
  const controls=q.locator(".ref-band__controls > summary");
  await controls.click();
  await q.getByLabel("Journal time zone",{exact:true}).selectOption("UTC");
  await controls.click();
  await q.getByText("Episode unavailable",{exact:true}).waitFor();
  check(!await row(q,id).count(),"old hub day cannot still contain the same episode");
  await go(q,"#/journal?scenario=connected&date=2026-12-15&event=alerts&episode="+id);
  await evidence(q).waitFor();
  const utc=await focus(q).innerText();
  check(utc.includes("23:25") && utc.includes("00:42") && utc.includes("16 December") &&
    utc.includes("UTC") && utc.includes("1 h 17 min"),"same episode crosses UTC midnight in Auckland browser");
  await center(focus(q));
  await shot(q,"utc");
  await evidence(q).click();
  await q.locator(".jn-history").waitFor();
  check((await q.locator(".jn-history").innerText()).includes("23:30"),"last trigger on UTC clock");
  await q.goBack();
  await evidence(q).waitFor();
  await click(q,"All");
  await date(q,19).click();
  await click(q,"Add entry");
  const dialog=q.getByRole("dialog");
  const field=dialog.getByLabel("Title",{exact:true});
  await field.fill("Fruit ripening");
  await click(q,"Save");
  const added=day(q).locator("li").filter({hasText:"Fruit ripening"});
  await added.waitFor();
  const key=await added.getAttribute("data-item");
  check((await added.innerText()).includes("Expectation") && !await added.locator("a").count(),"future global Expectation, no spatial link");
  await button(added,"Edit").click();
  await field.fill("Fruit ripening soon");
  await dialog.getByLabel("Context",{exact:true}).selectOption("garden:terrace");
  await click(q,"Save entry");
  await added.locator('a[href="#/gardens/terrace"]').waitFor();
  check(key===await added.getAttribute("data-item") && (await added.innerText()).includes("soon"),"explicit reassignment updates link and retains item");
  await button(added,"Edit").click();
  await click(q,"Delete entry");
  await click(q,"Delete entry");
  await added.waitFor({state:"detached"});
  check(await date(q,19).locator(".jn-marks i").count()===1 && (await day(q).innerText()).includes("First flowers"),"confirmed delete removes only new Expectation");
  await q.close();
  const demo=await open(390,"dark");
  await go(demo,"#/welcome");
  await demo.getByRole("button",{name:/Explore NodeGarden/}).click();
  await demo.locator('.ngds-dock a[href="#/journal"]').click();
  await day(demo).waitFor();
  await day(demo).locator("summary").first().click();
  check((await day(demo).innerText()).includes("Nutrient change") && !await button(demo,"Add entry").count() &&
    !await button(demo,"Edit").count() && !await demo.locator(".jn-measure").count(),"isolated, read-only Demo Journal");
  await shot(demo,"demo");
  await demo.close();
}
