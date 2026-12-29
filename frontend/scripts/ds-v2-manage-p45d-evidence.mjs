/** P4.5d · connected static reference. Use the P4.4a harness in advanced mode. */
export async function advancedChecks({browser, base, check, shot, button, errors}) {
  const route = "#/settings/advanced";
  const root = p => p.locator(".adv-workspace");
  const field = (p, i) => root(p).getByRole("combobox").nth(i);
  const explanation = p => root(p).locator(".adv-explanation").innerText();
  const network = p => root(p).locator(".adv-network");
  const stored = (p,i,value) => root(p).locator(".ms-field").nth(i).getByText("Stored · "+value,{exact:true}).waitFor();
  const center = el => el.evaluate(n=>n.scrollIntoView({block:"center",behavior:"instant"}));
  async function open(mode="typical",width=390,theme="dark",zoom=false) {
    const p=await browser.newPage({viewport:{width,height:width>=900?940:width<=320?640:844},
      isMobile:width<900,hasTouch:width<900,colorScheme:theme,reducedMotion:zoom?"reduce":"no-preference"});
    p.setDefaultTimeout(8000);
    p.on("pageerror",e=>errors.push(String(e)));
    p.on("console",m=>{if(m.type()==="error") errors.push(m.text());});
    p.on("request",r=>{if(!r.url().startsWith(new URL(base).origin+"/") || r.url().includes("/api/") || r.method()!=="GET") errors.push("unexpected transport");});
    await p.goto(base+"&advanced="+mode+route);
    await root(p).waitFor();
    await p.evaluate(()=>document.fonts.ready);
    if(zoom) await p.evaluate(()=>{
      document.documentElement.style.zoom="1.5";
      document.querySelector(".ngds-shell__header").scrollIntoView();
    });
    return p;
  }
  async function fits(p,tag) {
    const bad=await root(p).evaluate(root=>[document.documentElement,root,...root.querySelectorAll("input,select,button,.ms-field,dd,summary,section")]
      .filter(n=>n.scrollWidth>n.clientWidth+1).map(n=>n.tagName+" "+n.className));
    check(!bad.length,tag+" no clipped content",bad);
  }
  async function reach(el,tag) {
    await center(el);
    check(await el.evaluate(n=>{
      const r=n.getBoundingClientRect();
      return n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }),tag+" reachable clear of dock and capsule");
  }
  for(const width of [390,1440,320,360,430,1024,280,"320-zoom"]) for(const theme of ["dark","light"]) {
    const tag=width+"-"+theme, zoom=width==="320-zoom", size=zoom?320:width;
    const p=await open("typical",size,theme,zoom);
    check(await p.locator(".ref-daily").getAttribute("data-ngds-theme")===theme && await p.locator(".st-categories").isVisible()===(size>=900),tag+" route, theme and navigation");
    check(await field(p,0).inputValue()==="2" && await field(p,1).inputValue()==="120" && await field(p,2).inputValue()==="300",tag+" real defaults");
    check((await explanation(p)).includes("2 intervals plus 2 minutes") && (await explanation(p)).includes("3×"),tag+" relative threshold and offline boundary");
    const visible=await root(p).innerText();
    check(!/multiplier|_seconds|nodegarden_|hub_internal|node_shared|maintenance|rotation|diagnostic|danger zone|password|hash/i.test(visible)
      && !await root(p).locator("button,input").count(),tag+" no global save, technical leakage or operator controls");
    await fits(p,tag);
    await shot(p,"advanced-"+tag);
    for(let i=0;i<3;i++) await reach(field(p,i),tag+" field "+i);
    const details=network(p).locator("summary");
    await reach(details,tag+" technical details");
    check(await network(p).getByText("Configured",{exact:true}).count()===2 && !await network(p).locator("details[open]").count(),tag+" configured, metadata collapsed");
    if(size<900) await details.tap();
    else { await details.focus(); await details.press("Enter"); }
    await network(p).locator("details[open]").waitFor();
    await reach(network(p).locator("time").last(),tag+" final timestamp");
    await fits(p,tag+" expanded");
    check(await network(p).locator("time").count()===2 && (await network(p).innerText()).includes("node_shared"),tag+" public metadata");
    if([320,390,1440,"320-zoom"].includes(width)) {
      // Let the native tap highlight clear before recording the open state.
      await p.waitForTimeout(350);
      await shot(p,"status-"+tag);
    }
    await details.press("Space");
    check(!await network(p).locator("details[open]").count(),tag+" keyboard closes disclosure");
    await field(p,1).selectOption("__custom__");
    await reach(button(p,"Save"),tag+" custom save");
    await fits(p,tag+" custom");
    await button(p,"Cancel").click();
    check(await field(p,1).evaluate(n=>n===document.activeElement),tag+" cancellation restores focus");
    await p.close();
  }

  const p=await open("custom");
  check(await field(p,0).inputValue()==="3" && await field(p,1).inputValue()==="75" && await field(p,2).inputValue()==="125","custom values retained");
  const options=i=>field(p,i).locator("option").evaluateAll(opts=>opts.map(o=>o.value).join(","));
  check(await options(0)==="1,2,3,4,5,6,7,8,9,10" && await options(1)==="30,60,75,120,300,600,__custom__"
    && await options(2)==="60,120,125,300,600,900,1800,__custom__","exact inventory plus confirmed non-presets");
  await shot(p,"custom");
  for(const [i,min,max,prior,next] of [[1,30,600,75,91],[2,60,1800,125,301]]) {
    await field(p,i).selectOption("__custom__");
    const input=root(p).getByRole("textbox");
    check(await input.inputValue()===String(prior),"custom seeded "+i);
    for(const value of ["","1e2","90.5",String(min-1),String(max+1)]) {
      await input.fill(value);
      await input.press("Enter");
      check(await input.inputValue()===value && (await root(p).innerText()).includes("whole number of seconds"),"no coercion "+i+" "+value);
    }
    await button(p,"Cancel").tap();
    check(await field(p,i).inputValue()===String(prior),"cancel "+i);
    await field(p,i).selectOption("__custom__");
    await input.fill(String(next));
    await center(input);
    await shot(p,"edit-"+i);
    await input.press("Enter");
    await stored(p,i,next+" seconds");
    check(await field(p,i).inputValue()===String(next),"stored custom "+i);
  }
  await field(p,0).focus();
  await p.keyboard.press("ArrowUp");
  await stored(p,0,"2 intervals");
  check((await explanation(p)).includes("2 intervals plus 91 seconds"),"independent keyboard change updates confirmed explanation");
  await p.locator(".st-back").click();
  await p.locator(".st-advanced").tap();
  check(await field(p,2).inputValue()==="301","custom survives navigation");
  await p.goBack();
  await p.locator(".st-advanced").waitFor();
  check(p.url().endsWith("#/settings"),"browser back returns to overview");
  await p.close();

  for(const [mode,text] of [["empty","Not configured"],["partial","Not configured"],["unavailable","Unavailable"],["loading","Loading…"]]) {
    const m=await open(mode);
    const status=network(m);
    check(await status.getByText(text,{exact:true}).count()===(mode==="partial"?1:2) && await field(m,0).isEnabled(),mode+" independent credential status");
    await center(status);
    await shot(m,mode);
    if(mode==="unavailable") await button(m,"Retry status").tap();
    if(["unavailable","loading"].includes(mode)) {
      await status.locator(".adv-configured").first().waitFor();
      check(await status.locator(".adv-configured").count()===2,mode+" independent read recovery");
    }
    await m.close();
  }
  const legacy=await open("legacy");
  check(await field(legacy,1).inputValue()==="15" && (await explanation(legacy)).includes("Choose supported values"),"unsupported value not used for advice");
  await field(legacy,1).selectOption("60");
  await stored(legacy,1,"1 minute");
  check((await explanation(legacy)).includes("3 intervals plus 1 minute"),"explicit legacy correction");
  await legacy.close();

  for(const mode of ["failure","reject","lost"]) {
    const m=await open(mode);
    await field(m,1).selectOption("300");
    const lost=mode==="lost";
    await (lost?button(m,"Check stored value"):root(m).getByRole("alert")).waitFor();
    check(await field(m,1).inputValue()==="120" && await field(m,1).isDisabled()===lost
      && (await explanation(m)).includes("plus 2 minutes"),mode+" retains prior projection");
    await center(field(m,1));
    await shot(m,mode);
    if(lost) await button(m,"Check stored value").tap();
    else await field(m,1).selectOption("300");
    await stored(m,1,"5 minutes");
    check((await explanation(m)).includes("plus 5 minutes"),mode+" reconciles");
    await m.close();
  }
  const slow=await open("slow");
  await field(slow,0).selectOption("4");
  check(await field(slow,0).isDisabled() && await field(slow,1).isEnabled(),"independent pending state");
  await field(slow,2).selectOption("600");
  await slow.locator(".st-back").click();
  await slow.locator(".st-advanced").tap();
  await root(slow).getByText("Checking stored value…").first().waitFor();
  check(await field(slow,0).isDisabled() && (await explanation(slow)).includes("2 intervals"),"reading is not confirmation after re-entry");
  await stored(slow,0,"4 intervals");
  await stored(slow,2,"10 minutes");
  await field(slow,1).selectOption("600");
  await button(slow,"Disconnect hub").click();
  await root(slow).getByText(/Save outcome unknown/).waitFor();
  check(await root(slow).locator("select:disabled").count()===3 && (await network(slow).innerText()).includes("Last known"),"disconnected status and writes");
  await center(field(slow,1));
  await shot(slow,"disconnected");
  await button(slow,"Reconnect hub").click();
  await button(slow,"Check stored value").click();
  await stored(slow,1,"10 minutes");
  check((await explanation(slow)).includes("4 intervals plus 10 minutes"),"reconnect then read, no replay");
  await slow.close();

  // Carry independent confirmed changes through one connected installation.
  const journey=await open("typical",1440,"light");
  const category=async slug=>{
    await journey.locator('.st-categories a[href="#/settings/'+slug+'"]').click();
    await journey.waitForURL(url=>url.hash==="#/settings/"+slug);
    await journey.locator(".st-content h1").waitFor();
    const copy=await journey.locator(".st-content").innerText();
    check(!/maintenance|danger zone|rotate credentials|keep forever|ntp_interval|_retention_days|offline_grace_seconds|calibration_timeout_seconds|global_notifications_enabled|timelapse_fps|timelapse_resolution/i.test(copy),
      slug+" curated public surface");
  };
  await field(journey,1).selectOption("30");
  await stored(journey,1,"30 seconds");
  await category("appearance");
  await button(journey,"Dark").click();
  await button(journey,"Switch to light theme").waitFor();
  await category("gardens-systems");
  await journey.locator('.st-space[href="#/systems/strawberry-tower"]').waitFor();
  await category("data-storage");
  const media=journey.locator(".ms-workspace");
  await media.getByRole("combobox").first().selectOption("180");
  await media.getByText("Stored · 180 days",{exact:true}).waitFor();
  await category("timelapse");
  await media.getByRole("combobox").first().selectOption("12");
  await media.getByText("Stored · 12 fps",{exact:true}).waitFor();
  await category("notifications");
  const gate=journey.getByRole("switch",{name:"Send notifications",exact:true});
  await gate.click();
  await journey.getByRole("switch",{name:"Send notifications",checked:false}).waitFor();
  await category("advanced");
  check(await field(journey,1).inputValue()==="30" && (await explanation(journey)).includes("plus 30 seconds")
    && await journey.locator(".ref-daily").getAttribute("data-ngds-theme")==="dark","appearance and connectivity retained across categories");
  await category("data-storage");
  check(await media.getByRole("combobox").first().inputValue()==="180","independent retention");
  await category("timelapse");
  check(await media.getByRole("combobox").first().inputValue()==="12","independent render settings");
  await category("notifications");
  check(!await gate.isChecked(),"independent delivery setting");
  await journey.locator('.ngds-dock a[href="#/journal"]').click();
  await journey.locator(".ref-journal").waitFor();
  check(!/timelapse/i.test(await journey.locator(".ref-journal").innerText()),"no Journal gateway");
  await journey.locator('.ngds-dock a[href="#/settings"]').click();
  await journey.locator(".st-advanced[aria-expanded=false]").waitFor();
  check(!await journey.locator(".st-content").count(),"return to collapsed overview");
  await journey.close();
}
