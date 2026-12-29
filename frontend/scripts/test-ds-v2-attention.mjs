/** P4.6 · management checks on real static module graph + independent wire fixture. */
export async function attentionContracts({ importModule, ok, eq, assert, world, installation, fixture }) {
  const { attentionWindow, closureLabel } = await importModule("../reference/manage/model/attention.ts");
  const { attentionSource, attentionView } = await importModule("../reference/manage/attentionHub.ts");
  const { measurementTarget } = await importModule("../reference/manage/model/journalLinks.ts");
  const view = (mode, host = { world, installation }, zone = "Europe/Berlin") =>
    attentionView(attentionSource(mode),host,zone);
  const normal = view("typical");
  eq(normal.summary.state,"attention","warning supplied by valid assessment");
  eq(normal.active[0].event,fixture.pages.single[0].items[0],"active wire item");
  const before = JSON.stringify(fixture);
  const paged = view("paged");
  eq(paged.active.map(i=>i.event),fixture.pages.many.flatMap(p=>p.items),"all active pages, including ties, in API order");
  eq(paged.active.length,12,"active has no display limit");
  eq(view("critical").summary.state,"critical","critical assessment");
  eq(view("quiet").summary.state,"none","complete empty evidence");
  eq(normal.active[0].context,["Terrace Garden","Strawberry Tower","Reservoir Node"],"snapshot location in spatial order");
  eq(normal.active[0].kind,"water_temperature","icon from the verified channel");
  eq(normal.closed[1].kind,undefined,"no guessed measurement from a retired probe");
  const clear=view("clear");
  ok(clear.clear && clear.closed.length===3 && !clear.active.length,"confirmed silence can include recent history");
  for(const m of ["critical","typical","failed","partial","cursor","monitoring","uncached"]) {
    ok(!view(m).clear,"no empty hero for "+m);
  }
  const missing=attentionSource("clear");
  missing.window.closedComplete=false;
  ok(!attentionView(missing,{world,installation},"UTC").clear,"an incomplete archive cannot show success");
  ok(!view("quiet",{world:{...world,hub:"unavailable"},installation}).clear,"last known empty is not an all-clear");
  const closed = view("closures");
  const retired=closed.closed.find(r=>r.event.closure_reason==="node_generation_changed");
  ok(!retired.href && retired.context.includes("Trial probe"),"historical generation cannot link to newly registered ID");
  eq(closed.closed.length,10,"exactly ten closures retained");
  const reasons = ["measurement_recovered","manual","rule_disabled","rule_changed","rule_deleted","node_removed",
    "node_moved","node_generation_changed","topology_changed","legacy_duplicate"];
  eq(closed.closed.map(r=>r.event.closure_reason).sort(),reasons.slice().sort(),"complete Hub closure vocabulary");
  for (const reason of reasons) {
    const text = closureLabel(reason);
    ok(text && /returned|recover/i.test(text)===(reason==="measurement_recovered"),reason+" physical vs administrative");
  }
  ok(/legacy/.test(closureLabel("manual")) && /duplicate/.test(closureLabel("legacy_duplicate")),"legacy distinctions");
  ok(!/returned|recover/i.test(closureLabel("unknown")),"unknown closure is not recovery");
  const limited = view("limit");
  eq([limited.recentCount,limited.closed.length,limited.closedComplete],[13,10,true],"7-day interval before display cap");
  eq(limited.closed.slice(0,2).map(i=>i.event.alert_event_id),["late-b","late-a"],"long-running and stable tie-break");
  const answer = (items, more=false, cursor=null) => ({items,has_more:more,next_cursor:cursor});
  const archive = fixture.pages.archive.flatMap(p=>p.items);
  const edge = archive.filter(e=>["boundary","outside"].includes(e.alert_event_id));
  const empty = answer([]);
  const checkArchive = rows => attentionWindow(fixture.now,s=>s==="resolved"?answer(rows):empty);
  eq(checkArchive(edge).closed.map(i=>i.alert_event_id),["boundary"],"cutoff inclusive, one second earlier excluded");
  const event = normal.active[0].event;
  for(const s of [0,201,0.5]) assert.throws(()=>attentionWindow(fixture.now,()=>empty,s),RangeError);
  assert.throws(()=>attentionWindow("not a clock",()=>empty),RangeError);
  const cursor = {before_triggered_at:event.triggered_at,before_alert_event_id:event.alert_event_id};
  for (const fail of [
    () => { throw new Error("transport"); }, () => undefined, ()=>answer([],true,cursor),
    ()=>answer([event],true), ()=>answer([event],true,{...cursor,before_alert_event_id:"another"}),
    ()=>answer([event],true,cursor), ()=>answer([event,event]), ()=>answer([{...event,triggered_at:"invalid"}]),
    ()=>answer([{...event,closure_reason:"manual"}]), ()=>answer([{...event,last_triggered_at:"2027-01-01T00:00:00Z"}]),
  ]) {
    const result=attentionWindow(fixture.now,s=>s==="open"?fail():empty);
    ok(!result.activeComplete && result.closedComplete,"failed/repeated/mismatched cursor or row cannot imply empty");
  }
  const lots=Array.from({length:204},(_,i)=>({...event,alert_event_id:String(204-i).padStart(3,"0")}));
  const requests=[];
  const full=attentionWindow(fixture.now,(s,limit,c)=>{
    if(s==="resolved")return empty;
    requests.push([limit,c]);
    return c?answer(lots.slice(limit)):answer(lots.slice(0,limit),true,{...cursor,before_alert_event_id:"005"});
  });
  eq(requests,[[200,undefined],[200,{...cursor,before_alert_event_id:"005"}]],"Hub cap and paired cursor");
  ok(full.activeComplete && full.active.length===204,"no loss across 200 boundary");
  const bad=attentionWindow(fixture.now,s=>s==="open"?answer([event])
    :answer([{...event,lifecycle_status:"resolved",resolved_at:fixture.now}]));
  ok(!bad.activeComplete && !bad.closedComplete && !bad.active.length && !bad.closed.length,"no contradictory lifecycle");
  ok(!checkArchive([{...archive[0],resolved_at:null}]).closedComplete,"missing end cannot rank");
  const partial=view("partial");
  eq([partial.activeComplete, partial.closedComplete,partial.active.length],[false,false,3],"retain earlier pages on interruption");
  eq(view("cursor").activeComplete,false,"missing cursor");
  const failed=view("failed");
  ok(failed.monitoring && !failed.active.length && !failed.activeComplete,"independent Hub monitoring reason");
  const disconnected = view("failed",{world:{...world,hub:"unavailable"},installation});
  ok(!disconnected.monitoring && disconnected.summary.state==="unknown","disconnected cannot retain current reason");
  const moved=structuredClone(installation);
  moved.nodes["71E4C9"].generation++;
  ok(!view("monitoring",{world,installation:moved}).monitoring,"stale assessment identity");
  const stale=attentionSource("monitoring");
  ok(!attentionView({...stale,assessment:{...stale.assessment,generated_at:"2026-12-01T00:00:00Z"}},
    {world,installation},"UTC").monitoring,"prior snapshot excluded");
  eq(attentionSource("uncached").book.month("2026-12","Europe/Berlin").sources.alerts,
    "unavailable","unbound history must not report a successful empty read");
  const retained=view("typical",{world:{...world,hub:"unavailable"},installation});
  ok(retained.active.length===1 && !retained.active[0].href && retained.summary.state==="unknown","offline historical only");
  ok(!view("uncached").activeComplete && !view("uncached").active.length,"no retained evidence");
  eq(normal.closed.map(i=>i.href?.split("?")[0]),["#/nodes/90723c","#/nodes/90723c",undefined],"node fallback or no link");
  ok(normal.closed[0].href.includes("focus=90723c-ph-1") && normal.closed[1].href==="#/nodes/90723c","exact binding only");
  eq(view("typical",undefined,"UTC").closed[0].history,
    "#/journal?scenario=attention&date=2026-12-15&event=alerts&episode=returned","UTC day of trigger");
  const copy=structuredClone(installation);
  copy.nodes[fixture.node].generation++;
  const changed=view("typical",{world,installation:copy});
  ok(!changed.active[0].href && !changed.current && changed.summary.state==="unknown","re-registration blocks fallback and current claim");
  const row=fixture.journal.find(i=>i.item_id==="alert:cold-001");
  const target=measurementTarget(row,{world,installation});
  eq(target.episodeUnit,"°C","bound water temperature");
  const returned=fixture.journal.find(i=>i.item_id==="alert:returned");
  eq(measurementTarget(returned,{world,installation}).episodeUnit,"pH","bound pH probe");
  eq(measurementTarget(row,{world,installation:copy}),undefined,"no unit from a new registration");
  for(const unit of ["","unknown","pH"]) {
    const measurements=new Map(world.measurements);
    measurements.set(target.focus,{...target.measurement,unit});
    eq(measurementTarget(row,{world:{...world,measurements},installation}).episodeUnit,null,"no unverified unit");
  }
  for(const change of [{trigger_value:5},{measurement_id:"ph_1"},{last_triggered_at:"2026-12-01T00:00:00Z"}]) {
    eq(measurementTarget({...row,alert_episode:{...row.alert_episode,...change}},{world,installation}),undefined,
      "never route a corrupted measurement identity");
  }
  const book=attentionSource("limit").book;
  eq(book.month("2026-12","Europe/Berlin").items.filter(i=>i.item_type==="alert").length,14,"Journal not panel-limited");
  eq(book.get(row.item_id),undefined,"no authored copy");
  eq(JSON.stringify(fixture),before,"reads preserve wire data");
}
