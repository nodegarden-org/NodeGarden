/** Configuration requires evidence that belongs to this registration and exact request. */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const {module:m} = await runnerImport(root+"src/features/nodes/configurationModel.ts",{root});
const initial = {devices:{a:{pin:1,type:"analog_ph"}},intervals:{a:45}};
const next = {...initial,intervals:{a:60}};
const old = {config_version:3,body:initial};
const applied = {config_version:4,body:next};
const receipt = {version:4,commandId:"C",registration:"R",expected:next};
const command = {node_id:"N",command_id:"C",cmd_type:"config",config_version:4,delivery_status:"completed",ack_status:"applied"};
const result = {applied_version:4,desired_version:4,sent_version:4,sync_status:"in_sync",confirmation_source:"cmd_ack",
  command,applied_config:next,desired_config:next,registration_id:"R"};
const run = (read,revision=applied,live=true,config=read) =>
  m.configPhase({node_id:"N",registration_id:"R",config},revision,read,live,receipt);
assert.equal(run(result),"in_sync");
for (const diff of [{node_id:"X"},{command_id:"X"},{cmd_type:"find"},{config_version:3},{delivery_status:"failed"},{ack_status:"rejected"}])
  assert.equal(run({...result,command:{...command,...diff}}),"unknown");
for(const diff of [{sent_version:3},{command:null},{desired_config:initial},{confirmation_source:null}])
  assert.equal(run({...result,...diff}),"unknown");
assert.equal(run({...result,registration_id:"X"}),"unavailable");
assert.equal(run({...result,applied_config:initial}),"unavailable");
assert.equal(run(result,applied,false),"historical");
assert.equal(run({...result,desired_version:5}),"superseded");
const pending = {...result,applied_config:initial,applied_version:3,sync_status:"pending_delivery",sent_version:3,
  command:{...command,delivery_status:"pending",ack_status:null}};
assert.equal(run(pending,old),"pending_delivery");
assert.equal(run(pending,old,true,{...pending,sync_status:"in_sync"}),"unknown");
const sent = {...pending,sent_version:4,sync_status:"pending_ack",command:{...pending.command,delivery_status:"sent"}};
assert.equal(run(sent,old),"pending_ack");
assert.equal(run({...sent,command:{...sent.command,delivery_status:"expired"}},old),"expired");
const refused = {...sent,sync_status:"rejected",rejected_version:4,command:{...command,delivery_status:"failed",ack_status:"rejected"}};
assert.equal(run(refused,old),"rejected");
assert.equal(run({...refused,rejected_version:2},old),"unknown");
const twins=[{name:"Basil",id:"abc-1"},{name:" BASIL ",id:"def-1"}];
assert.notEqual(...twins.map(t=>m.gardenLabel(t,twins)));
assert.equal(m.gardenLabel(twins[0],[twins[0]]),"Basil");
assert.deepEqual(m.intervalOptions("wired",{a:45,b:3,c:5,d:4294968}),[5,10,30,45,60,300,900]);
assert.deepEqual(m.intervalOptions("battery",{a:600,b:45}),[300,600,900]);
const camera={storage_mode:"both",snapshot_resolution:"uxga",stream_resolution:"vga",snapshot_interval:720};
const draft={...camera,storage_mode:"hub"};
assert(!m.validCameraChange(camera,draft));
assert(m.validCameraChange(camera,{...draft,stream_resolution:"qvga"}));
assert(!m.validCameraChange(camera,{...draft,snapshot_interval:721}));
const {module:{cameraBase,resumeCamera}} = await runnerImport(root+"src/features/nodes/useCameraEdit.ts",{root});
const camNode = {registration_id:"old",config:{applied_revision_status:"known",applied_version:1,desired_version:2}};
const revision = {config_version:1,body:{camera}};
const guard = cameraBase(camNode,revision);
camNode.config.desired_version = 3;
camNode.registration_id = "replacement";
assert.deepEqual(guard,{registration_id:"old",applied_version:1,desired_version:2,section:"camera"});
assert.equal(cameraBase(camNode,{...revision,config_version:3}),null);
assert.equal(cameraBase({...camNode,registration_id:""},revision),null);
const latest = {...camera,snapshot_interval:900};
const resolution = {...draft,snapshot_resolution:"vga"};
const merged = resumeCamera(latest,{initial:camera,draft:resolution});
assert.equal(merged.snapshot_interval,900);
assert.equal(merged.snapshot_resolution,"vga");
assert.deepEqual(resumeCamera(resolution,{initial:camera,draft:latest}),merged);
const config={...initial,token:"secret",camera:{...camera,password:"secret"},
  devices:{a:{...initial.devices.a,params:{unit:"%",v_min:34,ssid:"secret",pull:{key:"secret"}}}}};
const evidence = JSON.stringify(m.publicConfiguration(config));
assert(!evidence.includes("secret"));
assert(evidence.includes('"v_min":34'));
console.log("PASS registration, receipt, revisions, acceptance, late/missing ACK, outcome, custom settings, duplicate names, public evidence");
