/** P4.5c. Only empty credential fields are eligible for screenshots. */
export async function notificationChecks({ browser, base, check, shot, button, errors }) {
  const root = "#/settings/notifications";
  const card = p => p.locator(".nt-workspace");
  const toggle = (p,name) => p.getByRole("switch",{name, exact:true});
  const link = (p,name) => p.getByRole("link",{name, exact:true});
  const detail = p => p.locator(".nt-channel a").first();
  const secrets = p => card(p).locator('input[type="password"]');
  const sent = p => card(p).locator("time");
  const ready = async p => {
    await p.locator(".nt-workspace h1").waitFor();
    await p.evaluate(() => document.fonts.ready);
  };
  async function open(mode="typical",width=390,theme="dark",zoom=false) {
    const p=await browser.newPage({viewport:{width,height:width>=900?960:width<=320?640:844},
      isMobile:width<900,hasTouch:width<900,colorScheme:theme,reducedMotion:zoom?"reduce":"no-preference"});
    p.setDefaultTimeout(5500);
    p.on("pageerror",()=>errors.push("notification runtime error"));
    p.on("request",r=>{
      if(!r.url().startsWith(new URL(base).origin+"/") || r.url().includes("/api/") || r.method()!=="GET")
        errors.push("unexpected network activity");
    });
    await p.goto(base+"&notifications="+mode+root);
    await ready(p);
    if(zoom) await p.evaluate(()=>{
      document.documentElement.style.zoom="1.5";
      document.querySelector(".ngds-shell__header").scrollIntoView();
    });
    return p;
  }
  async function capture(p,name) {
    if(await secrets(p).evaluateAll(fields=>fields.some(f=>f.value))) throw Error("Unsafe screenshot");
    await shot(p,name);
  }
  async function layout(p,label,target) {
    const bad=await p.evaluate(()=>[document.documentElement,...document.querySelectorAll(
      ".nt-workspace, .nt-workspace :is(button, input, a, summary, .ref-nc__card), dialog[open]")].some(n=>n.scrollWidth>n.clientWidth+1));
    check(!bad,label+" no clipping");
    await target.evaluate(n=>n.scrollIntoView({block:"center",behavior:"instant"}));
    check(await target.evaluate(n=>{
      const r=n.getBoundingClientRect();
      return n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }),label+" reachable past floating controls");
  }
  const setup = async p => {
    await link(p,"Add channel").click();
    await button(p,"Add channel").waitFor();
  };
  const enter = async p => {
    await detail(p).click();
    await button(p,"Send test message").waitFor();
  };
  const pair = async p => {
    // Generate synthetic input inside Chromium. No credential enters Playwright logs.
    await secrets(p).evaluateAll(fields=>fields.forEach((f,i)=>{f.value="fixture-only-"+i+"-"+crypto.randomUUID();}));
  };
  const feedback = async (p,text) => card(p).locator(".nt-feedback").filter({hasText:text}).first().waitFor();
  for(const width of [390,1440,320,360,430,1024,"320-zoom"]) for(const theme of ["dark","light"]) {
    const tag=width+"-"+theme, zoom=width==="320-zoom", save=[390,1440,320,"320-zoom"].includes(width);
    const p=await open("typical",zoom?320:width,theme,zoom);
    if(save) await capture(p,"overview-"+tag);
    await layout(p,"overview "+tag,button(p,"Send test"));
    await enter(p);
    if(save) await capture(p,"detail-"+tag);
    await layout(p,"detail "+tag,button(p,"Delete channel"));
    await link(p,"Notifications").click();
    await setup(p);
    if(save) await capture(p,"setup-"+tag);
    if(width===390) check(await button(p,"Add channel").evaluate(b=>{
      const r=b.getBoundingClientRect();
      return b.contains(document.elementFromPoint(r.x+r.width/2,r.bottom-1));
    }),tag+" setup CTA fully clear at entry");
    check(await secrets(p).count()===2 && await toggle(p,"Enable channel").isChecked(),tag+" masked pair and enabled default");
    await layout(p,"setup "+tag,button(p,"Add channel"));
    if(save && (zoom || width===320)) await capture(p,"setup-end-"+tag);
    await p.locator(".nt-form summary").first().click();
    await p.locator(".nt-form summary").last().click();
    await layout(p,"help "+tag,p.locator(".nt-form summary").last());
    if(width===390) await capture(p,"guidance-"+tag);
    await p.close();
  }

  const p=await open("empty");
  check(await card(p).getByText("No channels yet").isVisible(),"helpful empty state");
  await capture(p,"empty");
  await link(p,"Add channel").focus();
  await p.keyboard.press("Enter");
  await button(p,"Add channel").waitFor();
  check(await p.evaluate(()=>document.activeElement.tagName==="H1"),"keyboard entry focuses setup heading");
  await p.keyboard.press("Tab");
  check(await p.getByLabel("Channel name").evaluate(el=>el===document.activeElement),"keyboard reaches name");
  await p.getByLabel("Channel name").fill("Terrace");
  await toggle(p,"Enable channel").tap();
  await button(p,"Add channel").click();
  await card(p).getByText(/Enter both/).waitFor();
  check(!await toggle(p,"Enable channel").isChecked(),"invalid form preserves disabled choice");
  await pair(p);
  const leakage=[];
  await p.exposeFunction("flagLeak",()=>leakage.push(true));
  await p.evaluate(()=>{
    const inputs=[...document.querySelectorAll('input[type=password]')].map(i=>i.value);
    const log=console.log;
    console.log=(...args)=>{
      if(inputs.some(v=>args.some(a=>String(a).includes(v)))) window.flagLeak();
      else log(...args);
    };
    window.hasLeak=()=>inputs.some(v=>[location.href,document.body.innerText,
      JSON.stringify(localStorage),JSON.stringify(sessionStorage)].some(s=>s.includes(v)));
  });
  await button(p,"Add channel").evaluate(b=>{b.click();b.click();});
  check(await secrets(p).evaluateAll(fs=>fs.every(f=>!f.value)),"sensitive input cleared on submit");
  await toggle(p,"Channel enabled").waitFor();
  check(!await toggle(p,"Channel enabled").isChecked() && await sent(p).count()===0,"disabled creation, no automatic send");
  check(!await p.evaluate(()=>window.hasLeak()) && !leakage.length,"no credential echo in page, URL, storage or console");
  await button(p,"Send test message").click();
  await feedback(p,"Test message sent");
  const id=p.url(), when=await sent(p).getAttribute("datetime");
  await button(p,"Edit name").click();
  await p.getByLabel("Channel name").fill("Garden gateway");
  await button(p,"Save name").click();
  await card(p).getByRole("heading",{name:"Garden gateway"}).waitFor();
  await link(p,"Replace credentials").click();
  await button(p,"Replace credentials").waitFor();
  await capture(p,"replace");
  await pair(p);
  await link(p,"Cancel").click();
  await link(p,"Replace credentials").click();
  check(await secrets(p).evaluateAll(fs=>fs.length===2&&fs.every(f=>!f.value)),"cancel and reopen clears pair");
  await pair(p);
  await button(p,"Replace credentials").click();
  await toggle(p,"Channel enabled").waitFor();
  check(p.url()===id && await sent(p).getAttribute("datetime")===when && !await toggle(p,"Channel enabled").isChecked()
    && (await card(p).innerText()).includes("Garden gateway"),"replacement preserves identity, name, gate and history");
  await link(p,"Notifications").click();
  await detail(p).waitFor();
  check(await p.locator(".nt-channel a").count()===1,"double submit created a single channel");
  await enter(p);
  await button(p,"Delete channel").click();
  const dialog=p.getByRole("dialog");
  await dialog.waitFor();
  await capture(p,"delete");
  await p.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
  check(await button(p,"Delete channel").evaluate(el=>el===document.activeElement),"cancel returns focus");
  await button(p,"Delete channel").click();
  await button(dialog,"Delete channel").click();
  await card(p).getByText("No channels yet").waitFor();
  check(p.url().endsWith(root),"confirmed deletion returns to overview");
  await p.close();

  for(const mode of ["muted","missing","test-failed","transport","disabled","multiple"]) {
    const q=await open(mode,390,"light");
    const test=button(q,"Send test").first();
    if(mode==="missing"){
      check(await test.isDisabled(),"no usable credentials block send");
      await enter(q);
      check(await link(q,"Replace credentials").isVisible(),"repair remains available");
    } else {
      await test.click();
      if(mode==="transport"){
        await feedback(q,"No response");
        check(await test.isDisabled(),"unknown test prevents immediate resend");
        await button(q,"Check channels").click();
        await feedback(q,"still unknown");
      } else if(mode==="test-failed"){
        await feedback(q,"not delivered");
        check((await sent(q).first().innerText())==="2026-12-16 20:55:00 UTC","HTTP success false leaves previous send intact");
      } else {
        await feedback(q,"Test message sent");
        check((await sent(q).first().innerText())==="2026-12-16 22:55:00 UTC",mode+" explicit test updates send time");
        if(mode==="muted") check(!await toggle(q,"Send notifications").isChecked() &&
          (await detail(q).innerText()).includes("Disabled"),"test bypasses both switches without flipping them");
      }
    }
    await capture(q,mode);
    await q.close();
  }

  for(const mode of ["reject","failure","lost"]) {
    const q=await open(mode);
    if(mode==="failure") {await enter(q);await link(q,"Replace credentials").click();}
    else {await setup(q);await q.getByLabel("Channel name").fill("Patio");}
    await pair(q);
    await button(q,mode==="failure"?"Replace credentials":"Add channel").click();
    if(mode==="lost") {
      await feedback(q,"Outcome unknown");
      check(await button(q,"Add channel").isDisabled(),"unknown creation prevents blind retry");
      await button(q,"Check channels").click();
      await q.locator(".nt-channel").nth(1).waitFor();
      check(await q.locator(".nt-channel").count()===2,"read back created channel exactly once");
    } else {
      await feedback(q,mode==="failure"?"unchanged":"rejected");
      check(await secrets(q).evaluateAll(fs=>fs.every(f=>!f.value)),mode+" clears secret fields");
      await capture(q,mode);
      await link(q,"Cancel").click();
      if(mode==="failure") check((await card(q).innerText()).includes("Configured"),"failed replacement preserves configured channel");
    }
    await q.close();
  }

  const slow=await open("slow");
  const gate=toggle(slow,"Send notifications");
  await gate.click();
  check(await gate.isDisabled() && await gate.isChecked(),"global gate waits for confirmation");
  await button(slow,"Disconnect hub").click();
  await feedback(slow,"Outcome unknown");
  check(await button(slow,"Send test").isDisabled() && !await link(slow,"Add channel").count(),"offline is read-only");
  await capture(slow,"offline");
  await button(slow,"Reconnect hub").click();
  await button(slow,"Check channels").click();
  check(!await gate.isChecked(),"read back after reconnect");
  await enter(slow);
  await toggle(slow,"Channel enabled").click();
  await link(slow,"Notifications").click();
  await feedback(slow,"Changes saved");
  await card(slow).getByText("Telegram · Disabled").waitFor();
  check(await gate.isEnabled(),"channel update survives route changes");
  await slow.close();
}
