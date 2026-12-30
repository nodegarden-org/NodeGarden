/** Executable P6.6 guards, using the product transport, without a device. */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const load = async name => (await runnerImport(root+"src/features/onboarding/"+name+".ts",{root})).module;
globalThis.window = {location:{origin:"http://127.0.0.1",protocol:"http:",host:"127.0.0.1"}};
Object.defineProperty(globalThis.navigator, "onLine", {value:true, configurable:true});
const {setupPhase, stageText} = await load("setupPhase");
const {readingState, matchesFirst, armFirstData, firstFor, consumeFirst, reconcileFirst, readFirstData} = await load("firstData");
const {submitSetup} = await load("submission");
const node = {node_id:"abc",registration_id:"new",name:"Mint",garden_id:"garden",system_id:null,
  provisioning_state:"provisioned",board_identity_source:"reported",board_profile_id:"bp_devkit30",
  config:{desired_version:7,applied_version:7},connectivity_status:"online"};
const attempt = {requestId:"ab".repeat(16),commandId:"cmd",configVersion:7};
const config = {intervals:{air:30},camera:null};
const command = {command_id:"cmd",node_id:"abc",cmd_type:"config",last_sent_at:"2026-01-01",config_version:7,origin:"user",delivery_status:"completed",ack_status:"applied"};
const read = {...node,origin:"onboarding",request_id:attempt.requestId,command,desired_config:config,applied_config:config,
  sync_status:"in_sync",desired_version:7,applied_version:7,confirmed:true,confirmation_source:"cmd_ack"};
const check = (over,kind,n=node,a=attempt) => assert.equal(setupPhase(n,a,{...read,...over}).kind,kind);
check({},"succeeded");
check({},"succeeded",node,{requestId:attempt.requestId,commandId:"",configVersion:0});
check({},"unknown",node,{commandId:"",configVersion:0});
for (const over of [{confirmed:false},{request_id:"another"},{confirmation_source:null},{origin:"user_edit"},
  {applied_version:6},{name:"Different"},{garden_id:"elsewhere"},{system_id:"moved"},
  {applied_config:{...config,intervals:{air:60}}},{applied_config:{...config,camera:{snapshot_interval:900}}},
  {provisioning_state:"discovered"},{command:{...command,node_id:"other"}},{command:{...command,ack_status:null}},
  {sync_status:"pending_ack"}]) check(over,"unknown");
check({command:{...command,last_sent_at:null}},"unknown");
check({command:{...command,delivery_status:"superseded",failure_reason:"other"},confirmation_source:"traffic_observed"},"superseded");
check({registration_id:"old"},"attempt_gone");
check({command:{...command,command_id:"different"}},"superseded");
check({command:{...command,delivery_status:"superseded",failure_reason:"newer_revision",ack_status:null},confirmed:false},"superseded");
for (const delivery_status of ["expired","failed","superseded"]) {
  const historical = {...command,delivery_status,failure_reason:"confirmed_by_node",last_sent_at:"2026-01-01",ack_status:null};
  check({command:historical,confirmation_source:"traffic_observed"},"succeeded");
  check({command:{...historical,last_sent_at:null},confirmation_source:"traffic_observed"},delivery_status==="failed"?"rejected":"unknown");
  assert.equal(historical.ack_status,null);
}
for (const [status,kind] of [["failed","rejected"],["pending","retrying"],["sent","waiting"]])
  check({command:{...command,delivery_status:status,delivery_attempts:1,ack_status:null},confirmed:false},kind);
check({command:{...command,delivery_status:"failed",failure_reason:"nvs_write_uncertain"},confirmed:false},"unknown");
assert.doesNotMatch(stageText({kind:"rejected",reason:"sensor_error"},true).guidance,/sensor/i);

// Only a checked, unsent expiry may offer the deliberate retry action.
const {resumeSetup} = await load("resumeSetup");
const onboarding = {...node,provisioning_state:"onboarding",config:{desired_version:7,applied_version:null}};
const expired = {...command,delivery_status:"expired",delivery_attempts:0,last_sent_at:null,ack_status:null};
const retryable = {...read,command:expired,confirmed:false,can_retry_setup:true,provisioning_state:"onboarding",
  applied_version:null,applied_config:null,confirmation_source:null,sync_status:"pending_delivery"};
assert.deepEqual(resumeSetup("abc",retryable,expired),{commandId:"cmd",configVersion:7});
check(retryable,"expired",onboarding);
assert.match(stageText(setupPhase(onboarding,attempt,retryable),false).lead,/never sent/);
for (const over of [{can_retry_setup:false},{can_retry_setup:undefined},
  {command:{...expired,delivery_attempts:1}},{command:{...expired,last_sent_at:"2026-01-01"}}])
  check({...retryable,...over},"unknown",onboarding);
check(retryable,"unknown",{...onboarding,config:{desired_version:8}});
check({...retryable,command:{...expired,command_id:"replacement"}},"superseded",onboarding);
check({...retryable,command:{...expired,delivery_status:"pending"},can_retry_setup:false},"sending",onboarding);

const inventory = {node_id:"abc",registration_id:"new",applied_revision_status:"known",applied_version:7,
  coverage:{status:"known",applied_config_loaded:true},items:[]};
const channel = {measurement_id:"air",state:"ok",latest:null,has_reported:false,semantically_assessable:true};
const time = "2026-12-25T08:00:00Z";
const value = {...channel,has_reported:true,latest:{timestamp:time,value:23}};
const observed = {...inventory,items:[value]};
const event = {node_id:"abc",registration_id:"new",measurement_id:"air",time};
assert.equal(readingState(node,inventory).kind,"unknown");
const waiting = readingState(node,{...inventory,items:[channel]});
assert.equal(waiting.kind,"waiting");
assert.equal(readingState(node,{...inventory,items:[{...channel,state:"failed",error:{}}]}).kind,"problem");
assert.equal(readingState(node,{...observed,registration_id:"old"}).kind,"unknown");
const raw = readingState(node,{...inventory,items:[{...value,latest:{timestamp:time,value:null,raw:2022,unscaled:true}}]});
assert.equal(raw.kind,"raw");
assert.ok(matchesFirst(node,event,raw));
for (const over of [{node_id:"other"},{measurement_id:"water"},{registration_id:"old"},{time:"2025-01-01"},
    {reading_time:"2026-12-25T08:00:00.123Z"}]) assert.equal(matchesFirst(node,{...event,...over},raw),false);
assert.ok(!matchesFirst(node,{...event,reading_time:"2026-12-25T08:00:00.000000001Z"},raw));
assert.ok(matchesFirst(node,{...event,reading_time:"2026-12-25T08:00:00.000000000Z"},raw));
armFirstData(node,raw);
assert.equal(firstFor("garden"),undefined);
armFirstData(node,waiting);
assert.equal(firstFor("elsewhere"),undefined);
assert.equal(firstFor("garden"),node);
consumeFirst(node);
assert.equal(firstFor("garden"),undefined);
globalThis.fetch = async url => Response.json(url.pathname.endsWith("inventory") ? observed : node);
assert.equal((await reconcileFirst(node,event)).id,"air");
assert.equal(await reconcileFirst(node,event),null);
const camera = {...node,camera_configured:true,camera_state:"ready"};
const photo = {before_last_reinstall:false,snapshot_id:"p",capture_id:"cap",stored_at:time,captured_at:time,fetch_status:"stored",file_size:4};
for (const [patch,imageCode,expected] of [[{before_last_reinstall:true},200,"unknown"],[{},404,"unknown"],[{file_size:null},200,"unknown"],[{},200,"snapshot"]]) {
  globalThis.fetch = async url => String(url).endsWith("/image") ?
    new Response(new Uint8Array([255,216,255,217]),{status:imageCode,headers:{"Content-Type":"image/jpeg"}}) :
    Response.json({items:[{...photo,...patch}]});
  const state = await readFirstData(camera);
  assert.equal(state.kind,expected);
  assert.equal(matchesFirst(camera,{...event,captured_at:time,snapshot_id:"p"},state),expected==="snapshot");
  assert.equal(matchesFirst(camera,{...event,captured_at:time,snapshot_id:"old"},state),false);
}

// No PATCH and at most one write, even for two submissions from one render.
// A dropped response leaves a read key, including after a completed command.
for (const mode of ["invalid","offline","changed","conflict","pending","success","dropped","retry","retry-dropped"]) {
  const calls=[];
  const retry = mode.startsWith("retry");
  const n={...(retry?onboarding:node),node_id:mode};
  const input={node:n,retryOf:retry ? "expired-id" : undefined,payload:{camera:{snapshot_interval:900}},placement:{name:"Mint",garden_id:"garden",system_id:null,power_marker:null},
    current:()=>mode!=="changed" || !calls.some(c=>c.endsWith("validate"))};
  globalThis.fetch=async (url,init)=>{
    const step=url.pathname.split("/").at(-1);
    calls.push(init.method+" "+step);
    if(step===mode)return Response.json(n);
    const body=JSON.parse(init.body);
    assert.equal(body.onboarding.retry_of_command_id,retry ? "expired-id" : undefined);
    if(step==="validate"){
      if(mode==="offline")throw new Error("offline");
      return Response.json({valid:mode!=="invalid",normalized:body});
    }
    if(mode.endsWith("dropped"))throw new Error("lost");
    if(mode==="conflict"||mode==="pending")return Response.json({detail:{error:mode==="pending"?"config_pending":"hardware_changed"}},{status:409});
    return Response.json({request_id:body.onboarding.request_id,registration_id:"new",desired_version:7,command});
  };
  if(retry || ["success","dropped"].includes(mode)){
    const [a,b]=await Promise.all([submitSetup(input),submitSetup(input)]);
    assert.ok(a.requestId && a.requestId===b.requestId);
    assert.equal((await submitSetup(input)).requestId,a.requestId);
    assert.equal(a.commandId,mode.endsWith("dropped")?"":"cmd");
  }else{
    await assert.rejects(submitSetup(input),e=>mode==="pending"?e.code==="config_pending":mode==="conflict"?e.code==="hardware_changed":true);
  }
  assert.equal(calls.some(c=>c.startsWith("PATCH")),false);
  assert.equal(calls.filter(c=>c==="POST config").length,["invalid","changed","offline"].includes(mode)?0:1);
}
console.log("First setup admission, command identity, recovery, first signal and media checks passed.");
