/** P4.5a · run through the management static server with mode "settings". */
export async function settingsChecks({ browser, base, errors, check, shot, button }) {
  const route = "#/settings";
  const dock = '.ngds-dock a[href="#/settings"]';
  const link = (p, path) => p.locator('.st-category[href="#/settings/'+path+'"]');
  const pref = "nodegarden.reference.appearance";
  const pressed = async (p, name) => await button(p,name).getAttribute("aria-pressed")==="true";
  async function open(width, theme, hash=route, options="", zoom=false, blocked=false) {
    const context=await browser.newContext({
      viewport:{width,height:width>=900?900:width<=320?640:844},
      hasTouch:width<900,isMobile:width<900,colorScheme:theme,reducedMotion:zoom?"reduce":"no-preference",
    });
    const p=await context.newPage();
    p.setDefaultTimeout(8000);
    p.on("pageerror",e=>errors.push(String(e)));
    p.on("request",r=>{if(!r.url().startsWith(new URL(base).origin+"/") || r.url().includes("/api/") || r.method()!=="GET") errors.push(r.url());});
    p.on("console",m=>{if(m.type()==="error") errors.push(m.text());});
    if(blocked) await p.addInitScript(()=>Object.defineProperty(window,"localStorage",{get(){throw new DOMException("Unavailable","SecurityError");}}));
    await p.goto(base+options+hash);
    await p.locator(".ref-settings h1").waitFor();
    await p.evaluate(()=>document.fonts.ready);
    if(zoom) await p.evaluate(()=>{document.documentElement.style.zoom="1.5";});
    if(zoom) await p.locator(".ngds-shell__header").evaluate(e=>e.scrollIntoView({block:"start"}));
    return p;
  }
  async function fits(p,label) {
    const result=await p.locator(".ref-settings").evaluate(el=>{
      const nodes=[...el.querySelectorAll("a,summary,button")].filter(x=>x.getClientRects().length);
      return {wide:document.documentElement.scrollWidth>innerWidth+1,
        clipped:nodes.filter(n=>n.scrollWidth>n.clientWidth+1 || n.getBoundingClientRect().height<44).map(n=>n.innerText)};
    });
    check(!result.wide&&!result.clipped.length,label+" width, text and touch targets",result);
  }
  async function reach(el,label) {
    await el.evaluate(n=>n.scrollIntoView({block:"center",behavior:"instant"}));
    check(await el.evaluate(n=>{
      const r=n.getBoundingClientRect();
      return n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }),label+" reachable past dock and capsule");
  }
  const themeOf=p=>p.locator(".ref-daily").getAttribute("data-ngds-theme");
  const title=async (p, name)=>p.getByRole("heading",{name,exact:true,level:1}).waitFor();
  const activate=async (el,touch)=>{if(touch) await el.tap();else{await el.focus();await el.press("Enter");}};
  for (const width of [390,1440,280,320,360,430,1024,"320-zoom"]) for (const theme of ["light","dark"]) {
    const zoom=width==="320-zoom", size=zoom?320:width;
    const p=await open(size,theme,route,"",zoom), tag=width+"-"+theme, touch=size<900;
    const capture=[390,1440,320].includes(size);
    await title(p,"Settings");
    check(await p.locator(".st-category").count()===5 && !await p.locator(".st-content,.st-advanced[aria-expanded=true]").count(),tag+" overview first");
    check(await p.locator(dock).getAttribute("aria-current")==="page" && await themeOf(p)===theme,tag+" Settings dock and OS");
    await fits(p,"overview "+tag);
    check(await p.evaluate(()=>{
      const a=document.querySelector(".ngds-brand").getBoundingClientRect();
      const b=document.querySelector(".ngds-capsule").getBoundingClientRect();
      return a.right<=b.left;
    }),tag+" brand clear of floating utility controls");
    if(capture) await shot(p,"overview-"+tag);
    const advanced=p.locator(".st-advanced");
    await reach(advanced,tag+" advanced");
    await activate(advanced,touch);
    await title(p,"Advanced settings");
    check(await p.locator(".adv-workspace select").count()===3,tag+" explicit Advanced entry");
    await activate(p.locator(".st-back"),touch);
    await title(p,"Settings");
    await activate(link(p,"appearance"),touch);
    await title(p,"Appearance");
    await fits(p,"appearance "+tag);
    check(await pressed(p,"Match system") && await p.locator(".st-categories").isVisible()===!touch,tag+" system selection and responsive nav");
    if(capture) await shot(p,"appearance-"+tag);
    const other=theme==="light"?"Dark":"Light";
    await reach(button(p,other),tag+" theme");
    await activate(button(p,other),touch);
    check(await pressed(p,other) && await themeOf(p)===other.toLowerCase(),tag+" instant choice");
    await activate(button(p,"Match system"),touch);
    await activate(p.locator(".st-back"),touch);
    await title(p,"Settings");
    await activate(link(p,"gardens-systems"),touch);
    await title(p,"Gardens & Systems");
    await fits(p,"spaces "+tag);
    if(capture) await shot(p,"spaces-"+tag);
    check(await p.locator(".st-garden").count()===2 && await p.locator(".st-space").count()===5,tag+" exact household");
    await reach(p.locator(".st-create"),tag+" create");
    await activate(p.locator(dock),touch);
    await title(p,"Settings");
    check(p.url().endsWith(route),tag+" dock always opens overview");
    await p.context().close();
  }
  const p=await open(390,"light",route+"/appearance");
  await button(p,"Dark").tap();
  await p.reload();
  await title(p,"Appearance");
  check(await pressed(p,"Dark") && await themeOf(p)==="dark","explicit choice survives reload");
  await shot(p,"dark-choice");
  await button(p,"Switch to light theme").tap();
  check(await pressed(p,"Light") && await p.evaluate(k=>localStorage.getItem(k),pref)==="light","capsule shares storage and tile selection");
  await p.emulateMedia({colorScheme:"dark"});
  await button(p,"Match system").tap();
  await p.reload();
  await title(p,"Appearance");
  check(await themeOf(p)==="dark" && await pressed(p,"Match system"),"system preference survives reload without pinning resolved theme");
  await p.emulateMedia({colorScheme:"light"});
  await p.locator('.ref-daily[data-ngds-theme="light"]').waitFor();
  check(await pressed(p,"Match system") && await p.evaluate(k=>localStorage.getItem(k),pref)==="system","follows OS without changing stored choice");
  await p.evaluate(()=>{location.hash="#/journal";});
  await p.locator(".ref-journal").waitFor();
  await button(p,"Switch to dark theme").tap();
  await p.locator(dock).tap();
  await link(p,"appearance").tap();
  check(await pressed(p,"Dark"),"choice from Journal capsule used by Appearance");
  const sibling=await p.context().newPage();
  await sibling.goto(base+"&theme=light"+route+"/appearance");
  await title(sibling,"Appearance");
  check(await pressed(sibling,"Dark"),"stored choice wins over a conflicting URL seed");
  await button(sibling,"Light").click();
  await p.locator('.ref-daily[data-ngds-theme="light"]').waitFor();
  check(await pressed(p,"Light"),"browser tabs share the same appearance preference");
  await p.context().close();

  const q=await open(1440,"light",route+"/appearance","",false,true);
  await button(q,"Dark").click();
  check(await themeOf(q)==="dark" && (await q.locator(".st-content").innerText()).includes("this visit"),"storage refusal applies for visit and reports limitation");
  await q.context().close();

  for(const [seed,expected] of [["empty","No systems"],["edge","Vertical Strawberry Tower West"],["empty&spaces=first_run","No gardens yet"],["fleet40","Greenhouse"]]){
    const s=await open(390,"dark",route+"/gardens-systems","&ws="+seed);
    await s.getByText(expected,{exact:true}).first().waitFor();
    await fits(s,seed);
    await shot(s,seed.includes("&")?"first-run":seed);
    if(seed.includes("&")){
      await s.locator(".st-create").tap();
      await s.getByLabel("Garden name",{exact:true}).fill("Herb terrace");
      await button(s,"Create garden").tap();
      await s.waitForURL(url=>url.hash==="#/gardens/herb-terrace");
      await s.locator(dock).tap();
      await link(s,"gardens-systems").tap();
      check(await s.locator('.st-space[href="#/gardens/herb-terrace"]').count()===1,"shared Garden creation updates gateway");
    }
    await s.context().close();
  }
  const g=await open(390,"light",route+"/gardens-systems");
  for(const path of ["gardens/terrace","systems/strawberry-tower","systems/raised-bed"]){
    await g.locator('.st-space[href="#/'+path+'"]').tap();
    await button(g,"Add journal entry").waitFor();
    check(g.url().endsWith("#/"+path),"canonical detail "+path);
    await g.goBack();
    await title(g,"Gardens & Systems");
  }
  await button(g,"Disconnect hub").click();
  await g.getByText("Hub disconnected",{exact:true}).first().waitFor();
  check(!await g.locator(".st-create").count() && (await g.locator(".st-spaces").innerText()).includes("last known"),"offline historical spaces");
  await shot(g,"offline");
  await g.locator(".st-back").click();
  await link(g,"appearance").click();
  await button(g,"Dark").tap();
  check(await themeOf(g)==="dark","local appearance remains usable while disconnected");
  await g.context().close();

  const k=await open(390,"light");
  for(let i=0;i<6;i++) {
    await k.keyboard.press("Tab");
    check(await k.evaluate(()=>{
      const a=document.activeElement,r=a.getBoundingClientRect();
      return a.matches(".st-category, .st-advanced") && a.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }),"keyboard sequence and clearance "+i);
  }
  for(const slug of ["invalid"]){
    await k.evaluate(path=>{location.hash=path;},route+"/"+slug);
    await k.locator(".st-content").waitFor();
    check(!await k.locator(".ref-settings :is(input,button,select)").count() && /unavailable/i.test(await k.locator(".st-content").innerText()),slug+" has an honest status");
    await k.locator(".st-back").click();
    await title(k,"Settings");
  }
  await link(k,"notifications").click();
  await k.getByRole("switch",{name:"Send notifications"}).waitFor();
  check(await k.locator(".nt-workspace").isVisible(),"Notifications opens its own controls");
  await k.locator(".st-back").click();
  await title(k,"Settings");
  // P4.5b replaces only these two placeholder checks with live destinations.
  for(const slug of ["data-storage","timelapse"]){
    await link(k,slug).click();
    await k.locator(".ms-workspace").waitFor();
    check(await k.locator(".ms-workspace select").count()===2,slug+" opens its own controls");
    await k.locator(".st-back").click();
    await title(k,"Settings");
  }
  await k.context().close();
}
