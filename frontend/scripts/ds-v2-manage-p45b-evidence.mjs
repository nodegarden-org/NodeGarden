/** P4.5b · static connected reference, mode "media" in the shared management harness. */
export async function mediaChecks({browser, base, check, shot, button, errors}) {
  const data = "#/settings/data-storage", video = "#/settings/timelapse";
  const root = p => p.locator(".ms-workspace");
  const field = (p,i) => root(p).locator("select").nth(i);
  async function open(route=data, mode="typical", width=390, theme="dark", zoom=false) {
    const p=await browser.newPage({viewport:{width,height:width>=900?940:width<=320?640:844},
      isMobile:width<900,hasTouch:width<900,colorScheme:theme,reducedMotion:zoom?"reduce":"no-preference"});
    p.setDefaultTimeout(6500);
    p.on("pageerror",e=>errors.push(String(e)));
    p.on("request",r=>{if(!r.url().startsWith(new URL(base).origin+"/") || r.url().includes("/api/") || r.method()!=="GET") errors.push(r.url());});
    await p.goto(base+"&media="+mode+route);
    await p.locator(".ms-workspace,.ref-journal").waitFor();
    await p.evaluate(()=>document.fonts.ready);
    if(zoom) await p.evaluate(()=>{
      document.documentElement.style.zoom="1.5";
      document.querySelector(".ngds-shell__header").scrollIntoView();
    });
    return p;
  }
  const fits=async(p,label)=>{
    const bad=await p.evaluate(()=>{
      const els=document.querySelectorAll(".ms-workspace :is(input,select,button,.ms-field),dialog[open],dialog[open] button");
      return [document.documentElement,...els].filter(el=>el.scrollWidth>el.clientWidth+1).map(n=>n.tagName+" "+n.className);
    });
    check(!bad.length,label+" no horizontal clipping",bad);
  };
  async function reach(el,label) {
    await el.evaluate(n=>n.scrollIntoView({block:"center",behavior:"instant"}));
    check(await el.evaluate(n=>{
      const r=n.getBoundingClientRect();
      return n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }),label+" reachable past dock and capsule");
  }
  const dialog=p=>p.getByRole("dialog");
  for (const width of [390,320,1440,360,430,1024,"320-zoom"]) for (const theme of ["dark","light"]) {
    const zoom=width==="320-zoom", tag=width+"-"+theme;
    const p=await open(data,"typical",zoom?320:width,theme,zoom);
    const capture=[390,320,1440,"320-zoom"].includes(width);
    await fits(p,tag+" media");
    check((await root(p).innerText()).includes("1.48 GB") && await field(p,0).inputValue()==="90",tag+" total and snapshot default");
    if(capture) await shot(p,"data-"+tag);
    await reach(field(p,1),tag+" timelapse retention");
    await field(p,0).selectOption("30");
    await dialog(p).waitFor();
    check((await dialog(p).innerText()).includes("cannot be recovered"),tag+" permanent consequence");
    await fits(p,tag+" confirmation");
    if(capture) await shot(p,"reduce-"+tag);
    await reach(button(p,"Keep 30 days"),tag+" confirm");
    await p.keyboard.press("Escape");
    await dialog(p).waitFor({state:"hidden"});
    check(await field(p,0).inputValue()==="90",tag+" Escape restores 90");
    await p.evaluate(path=>{location.hash=path;},video);
    await p.locator(".ms-compare summary").waitFor();
    if(capture) await shot(p,"video-"+tag);
    await p.locator(".ms-compare summary").click();
    await fits(p,tag+" output");
    const frames=await p.locator(".ms-frames span").evaluateAll(els=>els.map(e=>e.getBoundingClientRect().toJSON()));
    check(frames.every((f,i)=>Math.abs(f.width/frames[2].width-(i+1)/3)<0.01 &&
      Math.abs(f.width/f.height-(i===0?4/3:16/9))<0.03),tag+" output proportions",frames);
    await reach(p.locator(".ms-compare figcaption"),tag+" output explanation");
    if(capture) await shot(p,"compare-"+tag);
    await reach(field(p,1),tag+" resolution");
    await p.close();
  }
  const stored=async(p,i,value)=>{
    await root(p).locator(".ms-field").nth(i).getByText("Stored · "+value,{exact:true}).waitFor();
  };
  const chooseCustom=async(p,i,value)=>{
    await field(p,i).selectOption("__custom__");
    await root(p).locator("input").fill(value);
  };
  const save=p=>root(p).getByRole("button",{name:"Save",exact:true}).click();
  const p=await open();
  await field(p,1).selectOption("30");
  await dialog(p).waitFor();
  check((await dialog(p).innerText()).includes("365 days"),"video reduction old value");
  await button(p,"Cancel").tap();
  check(await field(p,1).inputValue()==="365" && !await root(p).locator(".ms-result").count(),"Cancel restores without PATCH");
  await field(p,0).selectOption("30");
  await button(p,"Keep 30 days").tap();
  check(await field(p,0).isDisabled() && await field(p,0).inputValue()==="90","previous authority while saving");
  await stored(p,0,"30 days");
  check((await root(p).innerText()).includes("Snapshot retention was reduced from 90 to 30 days.") &&
    (await root(p).innerText()).includes("1.48 GB"),"warning and media untouched");
  await reach(field(p,1),"after warning");
  await shot(p,"warning");
  await field(p,0).selectOption("180");
  await stored(p,0,"180 days");
  check(!await dialog(p).count() && !(await root(p).innerText()).includes("was reduced"),"increase direct, prior warning cleared");
  await chooseCustom(p,1,"3651");
  await save(p);
  await root(p).locator("[role=alert]").waitFor();
  check(!await dialog(p).count(),"out-of-range blocked locally");
  await root(p).locator("input").fill("45");
  await save(p);
  await button(p,"Keep 45 days").tap();
  await stored(p,1,"45 days");
  check((await root(p).innerText()).includes("Stored timelapses older than 45 days"),"custom video warning");
  await p.close();

  const custom=await open(video,"custom",390,"light");
  check(await field(custom,0).inputValue()==="7","7 fps retained");
  await chooseCustom(custom,0,"12.5");
  await save(custom);
  await root(custom).locator("[role=alert]").waitFor();
  await shot(custom,"custom");
  await root(custom).locator("input").fill("17");
  await root(custom).locator("input").press("Enter");
  await stored(custom,0,"17 fps");
  check(await field(custom,0).inputValue()==="17","custom integer refetched");
  await custom.close();

  const legacy=await open(video,"legacy");
  check(await field(legacy,1).inputValue()==="3840x2160" && (await root(legacy).innerText()).includes("1280 × 720 until"),"unsupported resolution and fallback");
  await shot(legacy,"legacy");
  await field(legacy,0).selectOption("30");
  await stored(legacy,0,"30 fps");
  check(await field(legacy,1).inputValue()==="3840x2160","legacy untouched");
  await field(legacy,1).selectOption("640x480");
  await stored(legacy,1,"640 × 480");
  check(!(await root(legacy).innerText()).includes("3840x2160"),"explicit correction");
  await legacy.close();

  for(const [mode,content] of [["empty","No stored"],["loading","Loading camera"],["unavailable","unavailable"],["stale","Last known"],["custom","45 days"]]){
    const m=await open(data,mode);
    check((await root(m).innerText()).includes(content),mode+" media state");
    if(["loading","unavailable"].includes(mode)) check(!await m.locator(".ms-total").count(),mode+" no false zero");
    await shot(m,mode+"-data");
    if(mode==="unavailable"){
      await button(m,"Refresh media").tap();
      await m.locator(".ms-total").waitFor();
      check(await field(m,1).inputValue()==="365","summary recovery independent of retention");
    }
    await m.close();
  }
  for(const fault of ["failure","reject","lost"]){
    const m=await open(video,fault);
    await field(m,0).selectOption("12");
    if(fault==="lost"){
      await button(m,"Check stored value").waitFor();
      check(await field(m,0).isDisabled() && await field(m,0).inputValue()==="24","unknown prevents blind retry");
      await shot(m,fault);
      await button(m,"Check stored value").tap();
    }else{
      await root(m).locator("[role=alert]").waitFor();
      check(await field(m,0).inputValue()==="24",fault+" keeps prior value");
      await shot(m,fault);
      await field(m,0).selectOption("12");
    }
    await stored(m,0,"12 fps");
    await m.close();
  }
  const slow=await open(video,"slow");
  await field(slow,0).selectOption("12");
  check(await field(slow,0).isDisabled() && await field(slow,1).isEnabled(),"fields independent");
  await field(slow,1).selectOption("1920x1080");
  await slow.locator(".st-back").click();
  await slow.locator('.st-category[href="#/settings/timelapse"]').tap();
  check(await field(slow,0).isDisabled(),"pending survives re-entry");
  await stored(slow,0,"12 fps");
  await stored(slow,1,"1920 × 1080 · Full HD");
  await button(slow,"Disconnect hub").click();
  await root(slow).getByText(/Hub disconnected/).waitFor();
  check(await field(slow,0).isDisabled() && await field(slow,1).isDisabled(),"offline read only");
  await button(slow,"Reconnect hub").click();
  await field(slow,0).selectOption("24");
  await slow.locator(".st-back").click();
  await button(slow,"Disconnect hub").click();
  await slow.locator('.st-category[href="#/settings/timelapse"]').click();
  await root(slow).getByText(/Save outcome unknown/).waitFor();
  await button(slow,"Reconnect hub").click();
  await button(slow,"Check stored value").click();
  await stored(slow,0,"24 fps");
  await slow.close();

  const offline=await open();
  await button(offline,"Disconnect hub").click();
  await root(offline).getByText(/Last known totals/).waitFor();
  check(await field(offline,0).isDisabled() && (await root(offline).innerText()).includes("1.48 GB"),"disconnected aggregate has provenance");
  await reach(field(offline,0),"last known");
  await shot(offline,"offline");
  await offline.close();
  // OE1 · Journal has no media context. Render settings stay in Settings.
  for (const width of [390,1440]) for (const theme of ["light","dark"]) {
    const tag=width+"-"+theme;
    const j=await open("#/journal?scenario=connected&date=2026-12-16","typical",width,theme);
    await button(j,"Alerts").click();
    const journal=j.locator(".ref-journal");
    const guide=journal.locator(".jn-help summary");
    await reach(guide,tag+" Journal guide");
    check(await button(j,"Alerts").getAttribute("aria-pressed")==="true" &&
      (await j.locator(".jn-day h2").innerText()).includes("16 Dec"),tag+" filtered Journal day");
    check(!await journal.locator('a[href*="timelapse" i],.ms-workspace').count() &&
      !/timelapse/i.test(await journal.textContent()),tag+" no gateway, guide hint or render controls");
    await shot(j,"journal-"+tag);
    await guide.press("Enter");
    check(await journal.locator(".jn-help[open]").count()===1,tag+" guide remains available");
    await j.locator('.ngds-dock a[href="#/settings"]').click();
    const category=j.locator('.st-category[href="#/settings/timelapse"]');
    await reach(category,tag+" Timelapse category");
    await category.press("Enter");
    await root(j).waitFor();
    check(j.url().endsWith(video) && await field(j,0).inputValue()==="24" &&
      await field(j,1).inputValue()==="1280x720",tag+" canonical Settings destination and defaults");
    await j.goBack();
    await j.locator(".ref-settings[data-overview]").waitFor();
    await j.goForward();
    await root(j).waitFor();
    await j.locator(".st-back").click();
    await j.locator(".ref-settings[data-overview]").waitFor();
    check(j.url().endsWith("#/settings"),tag+" Settings history and overview return");
    await j.close();
  }
}
