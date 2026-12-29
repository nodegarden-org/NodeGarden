/** P4.4b uses the P4.4a loopback harness, browser time zone and runtime guards. */
export async function authorChecks({ open, day, check, shot, button, click, date, center }) {
  const dialog = p => p.getByRole("dialog");
  const field = (p, label) => dialog(p).getByLabel(label, { exact: true });
  const notes = p => field(p, "Notes (optional)");
  const title = p => field(p, "Title");
  const time = p => field(p, "Time (optional)");
  const row = (p, name) => day(p).locator("li").filter({ hasText: name });
  const control = async (p, label, value) => {
    const summary = p.locator(".ref-band__controls > summary");
    await summary.click();
    await p.getByLabel(label, { exact: true }).selectOption(value);
    await summary.click();
    await p.locator(".ngds-shell__header").evaluate(el => window.scrollBy(0,el.getBoundingClientRect().top));
  };
  async function ready(p) {
    await dialog(p).waitFor();
    await p.waitForFunction(() => document.activeElement?.matches(".jn-actions button:first-child"));
  }
  async function start(p) {
    await click(p, "Add entry");
    await ready(p);
  }
  async function edit(p, name) {
    const target = row(p, name);
    if (!await target.locator("details").evaluate(el=>el.open)) {
      await center(target.locator("summary"));
      await target.locator("summary").click();
    }
    await center(button(target,"Edit"));
    await click(target,"Edit");
    await ready(p);
  }
  async function saved(p, label = "Save") {
    await click(dialog(p), label);
    await dialog(p).waitFor({ state: "hidden" });
  }
  async function fits(p, label) {
    check(await dialog(p).evaluate(el => {
      const box = el.getBoundingClientRect();
      const body = el.querySelector(".jn-scroll");
      return box.top >= -1 && box.bottom <= innerHeight+1 && box.right <= innerWidth+1 &&
        body.scrollWidth <= body.clientWidth+1 && el.scrollWidth <= el.clientWidth+1 &&
        [...el.querySelectorAll("header button")].every(b=>{
          const r=b.getBoundingClientRect();
          return b.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
        });
    }), label + " · width and fixed header reachable");
  }
  const type = async (p, name) => {
    if (await p.locator(".jn-chosen").count()) await click(dialog(p),"Change");
    await click(dialog(p),name);
    await p.locator(".jn-chosen").waitFor();
  };
  const lower = async (p, tag) => {
    const save = button(dialog(p),"Save entry");
    await save.scrollIntoViewIfNeeded();
    check(await save.evaluate(b => {
      const r=b.getBoundingClientRect();
      return r.top>=0 && r.bottom<=innerHeight+1 && b.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }),tag+" · bottom action unobscured");
    await fits(p,"scrolled "+tag);
  };
  async function folded(p) {
    await p.locator(".jn-chosen").waitFor();
    await p.locator(".jn-types").evaluate(async el => {
      await Promise.all(el.getAnimations().map(animation => animation.finished));
    });
  }
  // The browser is in Auckland on the 17th. The fixture is still on the 16th.
  for (const [width,theme] of [[390,"dark"],[1440,"light"]]) {
    const p=await open(width,theme,"first");
    const setDate = day => field(p,"Date").fill("2026-12-"+day);
    await start(p);
    check(await time(p).inputValue()==="23:55",theme+" · today uses Berlin opening time");
    await title(p).fill("Today in Berlin");
    await folded(p);
    await shot(p,"today-"+theme);
    await saved(p);
    await edit(p,"Today in Berlin");
    check(await time(p).inputValue()==="23:55" && await button(p,"Save").isDisabled(),theme+" · automatic minute stored once");
    await click(p,"Cancel");
    await start(p);
    await title(p).fill("No precise time");
    await folded(p);
    await setDate("15");
    check(!await time(p).inputValue(),theme+" · moving to past drops automatic minute");
    await setDate("16");
    check(await time(p).inputValue()==="23:55",theme+" · date revert restores untouched opening minute");
    await setDate("17");
    check(!await time(p).inputValue(),theme+" · moving ahead drops automatic minute");
    await setDate("16");
    await click(p,"Clear time");
    await setDate("15");
    await setDate("16");
    await notes(p).fill("Date only");
    check(!await time(p).inputValue(),theme+" · explicit clear survives date return and other edits");
    await shot(p,"cleared-"+theme);
    await saved(p,"Save entry");
    await edit(p,"No precise time");
    check(!await time(p).inputValue(),theme+" · today's date-only entry reopens blank");
    await notes(p).fill("Still date only");
    await saved(p);
    await edit(p,"No precise time");
    check(!await time(p).inputValue(),theme+" · text edit preserves date precision");
    await click(p,"Cancel");
    await start(p);
    check(await time(p).inputValue()==="23:55",theme+" · fresh opening after clear");
    await time(p).fill("07:35");
    await setDate("14");
    check(await time(p).inputValue()==="07:35",theme+" · deliberate minute follows date");
    await time(p).fill("23:55");
    await setDate("16");
    await setDate("15");
    check(await time(p).inputValue()==="23:55",theme+" · retyped default is deliberate");
    await click(p,"Cancel");
    await click(p,"Discard changes");
    await control(p,"Journal time zone","UTC");
    await start(p);
    check(await time(p).inputValue()==="22:55",theme+" · next opening samples UTC");
    await click(p,"Cancel");
    await edit(p,"Today in Berlin");
    check(await time(p).inputValue()==="23:55",theme+" · original minute survives zone switch");
    await setDate("13");
    check(await time(p).inputValue()==="23:55",theme+" · stored minute is never automatic on edit");
    await p.close();
  }
  // Keep the title input and native editing session through two folds.
  for (const theme of ["light","dark"]) {
    const p=await open(390,theme,"first");
    await start(p);
    const input = await title(p).elementHandle();
    await input.evaluate(el => {
      el.addEventListener("blur", () => el.dataset.blurred = "true", {once:true});
    });
    await title(p).tap();
    await p.keyboard.insertText("First flowers spotted");
    await folded(p);
    check(await input.evaluate(el => document.activeElement===el && !el.dataset.blurred &&
      el.selectionStart===21 && el.selectionEnd===21),theme+" · typing during collapse preserves input and caret");
    await click(dialog(p),"Change");
    await button(dialog(p),"Note").waitFor();
    check(await button(dialog(p),"Note").getAttribute("aria-pressed")==="true",theme+" · Change reopens default");
    await input.evaluate(el => {
      delete el.dataset.blurred;
      el.addEventListener("blur", () => el.dataset.blurred = "true", {once:true});
      el.focus();
      el.setSelectionRange(6,13);
    });
    await folded(p);
    check(await input.evaluate(el=>document.activeElement===el && !el.dataset.blurred &&
      el.selectionStart===6 && el.selectionEnd===13 && el.value==="First flowers spotted"),theme+" · refocus keeps selection and text");
    await p.keyboard.insertText("buds");
    check(await title(p).inputValue()==="First buds spotted",theme+" · replacement goes to retained range");
    await p.setViewportSize({width:390,height:375});
    await fits(p,theme+" quick Note keyboard viewport");
    await shot(p,"quick-short-"+theme);
    await button(p,"Save").tap();
    await row(p,"First buds spotted").waitFor();
    await p.close();
  }
  // A reduced viewport exercises reachability, not a device keyboard.
  for (const theme of ["dark","light"]) {
    const p=await open(390,theme);
    await start(p);
    await button(dialog(p),"Nutrient change").tap();
    check(await title(p).evaluate(el=>el===document.activeElement),theme+" · first deliberate tile offers empty title focus");
    await title(p).fill("Replaced nutrient solution");
    await p.setViewportSize({width:390,height:375});
    await fits(p,theme+" short viewport");
    check(await title(p).evaluate(el => el.getBoundingClientRect().bottom<=innerHeight),theme+" · focused title visible");
    await shot(p,"short-"+theme);
    await lower(p,theme+" short viewport");
    await p.setViewportSize({width:390,height:844});
    // Exercise a panned visual viewport without resizing the layout viewport.
    const visible = await dialog(p).evaluate(el => {
      const view = window.visualViewport;
      try {
        Object.defineProperties(view, {height:{value:344, configurable:true}, offsetTop:{value:125, configurable:true}});
        view.dispatchEvent(new Event("scroll"));
        const box = el.getBoundingClientRect();
        const save = el.querySelector("header [type=submit]").getBoundingClientRect();
        return Math.abs(box.top-125)<1 && Math.abs(box.bottom-469)<1 && save.top>=125 && save.bottom<=469;
      } finally {
        delete view.height;
        delete view.offsetTop;
        view.dispatchEvent(new Event("resize"));
      }
    });
    check(visible,theme+" · simulated keyboard pan keeps Save in the visible viewport");
    await field(p,"Context").selectOption("system:strawberry-tower");
    await notes(p).fill("Rinsed the reservoir before refilling.");
    await time(p).fill("09:10");
    await click(dialog(p),"Change");
    check(await button(dialog(p),"Nutrient change").getAttribute("aria-pressed")==="true",theme+" · Change keeps selection");
    await type(p,"Care");
    await type(p,"Nutrient change");
    check(await title(p).inputValue()==="Replaced nutrient solution" && await notes(p).inputValue()==="Rinsed the reservoir before refilling." &&
      await time(p).inputValue()==="09:10" && await field(p,"Context").inputValue()==="system:strawberry-tower" &&
      await field(p,"Date").inputValue()==="2026-12-16" && !await title(p).evaluate(el=>el===document.activeElement),
      theme+" · changing type preserves all fields and avoids a keyboard jump");
    await lower(p,theme+" detailed");
    await shot(p,"nutrient-"+theme);
    await button(dialog(p),"Save entry").tap();
    await dialog(p).waitFor({state:"hidden"});
    const detail = await row(p,"Replaced nutrient solution").innerText();
    check(detail.includes("Nutrient change") && detail.includes("Strawberry Tower") && detail.includes("09:10"),theme+" · detailed lower save");
    await p.close();
  }
  // Issue both clicks and an immediate form submission in one event loop turn.
  // Count the fixture response boundaries too. One visible row alone could
  // conceal a second idempotent request.
  for (const bottomFirst of [false,true]) {
    const p=await open(320,"light","first");
    await start(p);
    await title(p).fill("Once only");
    const rapid = async () => {
      const result = await dialog(p).evaluate(async (el,reverse) => {
        const form=el.querySelector("form");
        const buttons=[...form.querySelectorAll('button[type="submit"]')];
        if (reverse) buttons.reverse();
        const original=window.setTimeout;
        let attempts=0;
        try {
          window.setTimeout=(callback,ms,...args)=>{
            if(ms===200) attempts++;
            return original(callback,ms,...args);
          };
          for (const b of buttons) b.click();
          form.requestSubmit();
          await Promise.resolve();
          return { attempts, busy:buttons.filter(b=>b.getAttribute("aria-busy")==="true").length };
        } finally { window.setTimeout=original; }
      },bottomFirst);
      check(result.attempts===1 && result.busy===2,"one pending mutation on both controls, bottom first "+bottomFirst,result);
      await dialog(p).waitFor({state:"hidden"});
    };
    await rapid();
    check(await row(p,"Once only").count()===1,"rapid create produces one item");
    await edit(p,"Once only");
    await notes(p).fill("One update");
    await rapid();
    check((await row(p,"Once only").innerText()).includes("One update"),"rapid edit reconciles once");
    await p.close();
  }
  for (const width of [280,320,360,390,430,1440]) for (const theme of ["light","dark"]) {
    const p = await open(width,theme,"first",width===320);
    const tag = width+"-"+theme;
    await date(p,8).click();
    await start(p);
    check(await field(p,"Date").inputValue()==="2026-12-08" && !await time(p).inputValue(),tag+" · selected date, no inferred time");
    check(await button(p,"Save").isDisabled() && await button(p,"Save entry").isDisabled(),tag+" · empty title blocks both actions");
    await fits(p,tag);
    const grid = p.locator("#jn-compose .ref-mgrid");
    check(await grid.getByRole("button").count()===8 && await button(grid,"Note").getAttribute("aria-pressed")==="true",tag+" · eight choices, Note selected");
    if (width>=360) {
      const [columns,height] = await grid.evaluate(el=>[getComputedStyle(el).gridTemplateColumns.split(" ").length,el.firstChild.getBoundingClientRect().height]);
      check(columns===(width===1440?4:2) && height>=80 && height<=90,tag+" · selection dimensions",[columns,height]);
    }
    if ([320,390,1440].includes(width)) await shot(p,"new-"+tag);
    check(await grid.evaluate(el=>el.getBoundingClientRect().bottom<=el.closest("form").querySelector('input[type=text]').getBoundingClientRect().top),
      tag+" · title follows full grid");
    const headerY = (await button(p,"Save").boundingBox()).y;
    if (width===1440) {
      for (let index=0;index<9;index++) await p.keyboard.press("Tab");
    } else {
      if (width>=360) check(await title(p).evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight),tag+" · title initially visible");
      await title(p).tap();
    }
    await folded(p);
    check(await title(p).evaluate(el=>document.activeElement===el && el.getBoundingClientRect().top>=el.closest("form").querySelector("header").getBoundingClientRect().bottom) &&
      (await p.locator(".jn-chosen").innerText()).includes("Note"),tag+" · focus folds Note with no selection step");
    await p.keyboard.insertText("Trimmed leaves");
    check(Math.abs((await button(p,"Save").boundingBox()).y-headerY)<1 && await button(p,"Save").evaluate(el=>{
      const r=el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }),tag+" · upper Save stays reachable before any save scroll");
    if ([320,390,1440].includes(width)) await shot(p,"quick-"+tag);
    if (width===1440) await p.keyboard.press("Enter");
    else await button(p,"Save").tap();
    await dialog(p).waitFor({state:"hidden"});
    const entry=row(p,"Trimmed leaves");
    check(await entry.count()===1 && !await entry.locator("dt").filter({hasText:"Time"}).count(),tag+" · date only");
    check((await date(p,8).getAttribute("aria-label")).includes("Manual entry"),tag+" · marker added");
    await edit(p,"Trimmed leaves");
    check(await button(p,"Save entry").isDisabled(),tag+" · no empty PATCH");
    await title(p).fill("Trimmed again");
    await title(p).fill("Trimmed leaves");
    check(await button(p,"Save entry").isDisabled(),tag+" · reverted edits");
    await notes(p).fill("Bright green");
    check(await p.locator(".jn-chosen").count()===1 && !await grid.isVisible(),tag+" · edit initially collapsed");
    await lower(p,tag);
    await saved(p,"Save entry");
    check((await entry.innerText()).includes("Bright green"),tag+" · focus reconciled");
    await p.close();
  }
  {
    const p=await open(390,"dark");
    await start(p);
    await type(p,"Note");
    check(await title(p).evaluate(el=>document.activeElement===el),"explicit first selection focuses untouched title");
    await title(p).fill("Winter water check");
    await time(p).fill("09:10");
    await field(p,"Context").selectOption("system:strawberry-tower");
    await lower(p,"timed");
    await shot(p,"timed-create");
    await saved(p);
    await center(row(p,"Winter water check"));
    await shot(p,"manual-focus");
    await control(p,"Journal time zone","UTC");
    await edit(p,"Winter water check");
    check(await time(p).inputValue()==="09:10" && (await dialog(p).innerText()).includes("Europe/Berlin"),"Berlin original shown while UTC active");
    await notes(p).fill("Water level unchanged.");
    await shot(p,"zone-edit");
    await saved(p,"Save entry");
    await click(p,"Simulate reload");
    await row(p,"Winter water check").waitFor();
    await edit(p,"Winter water check");
    check(await notes(p).inputValue()==="Water level unchanged." && await time(p).inputValue()==="09:10" &&
      await field(p,"Date").inputValue()==="2026-12-16" && (await dialog(p).innerText()).includes("Recorded in Europe/Berlin"),"re-entry preserves time, zone and notes");
    await time(p).fill("11:20");
    await field(p,"Date").fill("2026-12-15");
    await field(p,"Context").selectOption("global:");
    await saved(p,"Save entry");
    const content=await row(p,"Winter water check").innerText();
    check(content.includes("UTC") && content.includes("11:20") && content.includes("Global journal"),"deliberate UTC change and reassignment");
    await date(p,16).click();
    check(await row(p,"Winter water check").count()===0,"old day cleared");
    await start(p);
    await title(p).fill("Late");
    await time(p).fill("23:00");
    await click(p,"Save entry");
    await p.getByText(/Only expectations can be ahead/).waitFor();
    check(await title(p).inputValue()==="Late","Hub same-day future refusal retains draft");
    await click(p,"Cancel");
    await click(p,"Discard changes");
    await date(p,19).click();
    await start(p);
    check(await button(dialog(p),"Expectation").getAttribute("aria-pressed")==="true","future defaults to expectation");
    check(!await time(p).inputValue(),"future Expectation starts without time");
    await title(p).tap();
    await folded(p);
    check((await p.locator(".jn-chosen").innerText()).includes("Expectation"),"future title focus retains Expectation");
    await title(p).fill("New buds");
    await shot(p,"expectation");
    await saved(p);
    await edit(p,"New buds");
    await type(p,"Observation");
    check(await button(p,"Save entry").isDisabled(),"future conversion blocked");
    await lower(p,"future refusal");
    await shot(p,"future-refusal");
    await field(p,"Date").fill("2026-12-11");
    await saved(p,"Save entry");
    check((await row(p,"New buds").innerText()).includes("Observation"),"moves and converts once valid");
    await date(p,4).click();
    await edit(p,"Moved the seedlings");
    check(await field(p,"Context").inputValue()==="node:retired","deleted context stays selected");
    await notes(p).fill("New notes");
    await saved(p,"Save entry");
    const archive=await row(p,"Moved the seedlings").innerText();
    check(archive.includes("Trial Tower (now Strawberry Tower)") && archive.includes("Propagation Node (deleted)"),"snapshot retained");
    await p.close();
  }
  for (const [route,scope,width] of [["gardens/terrace","garden:terrace",390],["systems/strawberry-tower","system:strawberry-tower",1440],["nodes/90723c","node:90723C",390]]) {
    const p=await open(width,"light");
    await p.evaluate(path=>{location.hash="#/"+path;},route);
    await button(p,"Add journal entry").waitFor();
    await p.locator(".ngds-shell__header").evaluate(el => window.scrollBy(0,el.getBoundingClientRect().top));
    await shot(p,"detail-"+scope.split(":")[0]);
    await click(p,"Add journal entry");
    await ready(p);
    check(await field(p,"Context").inputValue()===scope && await field(p,"Date").inputValue()==="2026-12-16",scope+" · contextual prefill, hub today");
    check(await time(p).inputValue()==="23:55",scope+" · contextual opening samples the hub minute");
    await type(p,"Planting");
    await title(p).fill("New growth");
    await shot(p,"context-"+scope.split(":")[0]);
    await saved(p);
    await p.getByText("View journal",{exact:true}).click();
    await row(p,"New growth").waitFor();
    await edit(p,"New growth");
    check(await field(p,"Context").inputValue()===scope,scope+" · shared entry visible in Journal");
    await p.close();
  }
  for (const mode of ["lost","conflict","refused","offline"]) {
    const p=await open(390,"light");
    await control(p,"First response per editor",mode);
    if (mode==="conflict") {
      await edit(p,"Nutrient change");
      await notes(p).fill("My unsaved notes");
      await click(p,"Save entry");
      await button(p,"Load current version").waitFor();
      await shot(p,"conflict");
      check(await notes(p).inputValue()==="My unsaved notes","conflict retains draft");
      await click(p,"Load current version");
      check(await title(p).inputValue()==="Updated on another device" && await button(p,"Save entry").isDisabled(),"conflict loads authoritative current");
      await dialog(p).locator("summary").click();
      check((await dialog(p).innerText()).includes("My unsaved notes"),"previous draft still available");
      await notes(p).fill("Reconciled");
      await saved(p,"Save entry");
      check((await day(p).innerText()).includes("Reconciled"),"explicit save with new revision");
    } else {
      await start(p);
      await title(p).fill("Humidity note");
      await time(p).fill(mode==="offline" ? "" : "07:03");
      await click(p,"Save");
      await p.locator(".jn-feedback").waitFor();
      await shot(p,mode);
      check(await title(p).inputValue()==="Humidity note",mode+" · draft retained");
      check(await time(p).inputValue()===(mode==="offline"?"":"07:03"),mode+" · recovery retains deliberate time or clear");
      if (mode==="offline") {
        await click(p,"Reconnect");
        await p.waitForTimeout(350);
        check(await dialog(p).isVisible() && await row(p,"Humidity note").count()===0,"reconnecting never sends");
      }
      await saved(p,mode==="lost"?"Retry same entry":"Save");
      check(await row(p,"Humidity note").count()===1,mode+" · one record");
      if (mode==="lost") {
        await edit(p,"Humidity note");
        check(await time(p).inputValue()==="07:03","idempotent replay keeps submitted minute");
        await notes(p).fill("Changed after recovery");
        await click(p,"Save entry");
        await button(p,"Check journal").waitFor();
        check(!await button(p,"Save entry").count(),"uncertain PATCH requires readback");
        await saved(p,"Check journal");
        check((await row(p,"Humidity note").innerText()).includes("Changed after recovery"),"uncertain PATCH reconciled");
      }
      await edit(p,"Humidity note");
      await click(p,"Delete entry");
      await click(p,"Cancel");
      check(await title(p).inputValue()==="Humidity note",mode+" · delete cancelled");
      await click(p,"Delete entry");
      if (mode==="refused") await shot(p,"delete-confirm");
      await click(p,"Delete entry");
      await p.locator(".jn-feedback").waitFor();
      if (mode==="lost") await saved(p,"Check journal");
      else {
        if (mode==="offline") await click(p,"Reconnect");
        check(await row(p,"Humidity note").count()===1,mode+" · refused deletion preserves row");
        await click(p,"Delete entry");
        await saved(p,"Delete entry");
      }
      check(await row(p,"Humidity note").count()===0,mode+" · absence reconciled");
    }
    await p.close();
  }
  {
    const p=await open(1440,"dark","partial");
    await click(p,"Alerts");
    await start(p);
    await title(p).fill("Filtered note");
    await saved(p);
    check(await row(p,"Filtered note").count()===0 && (await p.locator(".ref-journal").innerText()).includes("Hidden by your filters"),"active filters retained");
    await click(p,"Manual");
    check(await row(p,"Filtered note").count()===1,"manual usable during partial failure");
    await p.close();
  }
  {
    const p = await open(390,"light","focus");
    await date(p,15).click();
    await edit(p,"Winter growing notes");
    check((await notes(p).inputValue()).endsWith("spare pots under cover."),"edit reads full detail past 240 characters");
    await field(p,"Context").selectOption("garden:terrace");
    await field(p,"Context").selectOption("global:");
    check(await button(p,"Save entry").isDisabled(),"reverted scope is a no-op");
    await p.keyboard.press("Escape");
    await dialog(p).waitFor({state:"hidden"});
    await start(p);
    await title(p).fill("  ");
    check(await button(p,"Save").isDisabled(),"blank title rejected");
    await title(p).fill("x".repeat(161));
    check(await button(p,"Save").isDisabled() && await p.getByText(/160 characters/).isVisible(),"trimmed title limit");
    await lower(p,"validation");
    await shot(p,"validation");
    await title(p).fill("Keep this draft");
    await p.keyboard.press("Escape");
    await click(p,"Keep editing");
    check(await title(p).inputValue()==="Keep this draft" &&
      await title(p).evaluate(el => el === document.activeElement),"cancel discard retains input and title focus");
    await click(p,"Cancel");
    await click(p,"Discard changes");
    check(!await row(p,"Keep this draft").count(),"discard has no mutation");
    await p.close();
  }
  {
    const p=await open(390,"dark");
    await control(p,"First response per editor","conflict");
    await edit(p,"Nutrient change");
    await click(p,"Delete entry");
    await click(p,"Delete entry");
    await button(p,"Load current version").waitFor();
    check((await dialog(p).innerText()).includes("Updated on another device"),"pre-delete guard surfaces newer revision");
    await click(p,"Load current version");
    await click(p,"Cancel");
    check(await row(p,"Updated on another device").count()===1,"stale delete never removes the newer entry");
    await p.close();
  }
}
