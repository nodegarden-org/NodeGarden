/** Standard sensors are physical instances. Never rebuild an applied plan from measurement names. */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const load = async path => (await runnerImport(root + "src/features/" + path + ".ts",{root})).module;
const fixture = async file => JSON.parse(await readFile(root + "src/api/__fixtures__/" + file + ".json","utf8"));
const edit = await load("nodes/HardwareEditModel");
const {sensorCatalog} = await load("onboarding/hardware/sensorCatalog");
const {wiringCatalog} = await load("onboarding/hardware/wiringCatalog");
const model = sensorCatalog((await fixture("measurements")).items,(await fixture("sensor-recipes")).items);
const wiring = wiringCatalog(model);
const plans = Object.values(await fixture("wiring-plans-maximal"));
let devices = 0;
for (const plan of plans) {
  const node = {
    node_id:plan.node_id, registration_id:"registration-3", name:"Probes",
    garden_id:"a", system_id:null, provisioning_state:"provisioned",
    config:{applied_revision_status:"known",applied_version:4,desired_version:4,
      confirmation_source:"cmd_ack",sync_status:"in_sync"},
    discovered_hardware:{i2c:["bme280"],onewire:{}}, ...plan.board,
  };
  const current = {node_id:node.node_id, registration_id:node.registration_id,
    config_version:4, status:"present", wiring_plan:plan};
  const config = {power_policy:"wired",sbm_enabled:true,power_io:null,battery_curve:null,camera:null,
    devices:plan.config_devices,intervals:plan.config_intervals};
  const first = plan.devices[0];
  config.intervals[first.device_id] = 237;
  assert.equal(edit.matchedPlan(node,current,config),plan);
  assert.equal(edit.matchedPlan(node,{...current,registration_id:"earlier"},config),null);
  assert.equal(edit.matchedPlan(node,{...current,config_version:2},config),null);
  assert.equal(edit.matchedPlan(node,current,{...config,devices:{}}),null);
  assert.equal(edit.matchedPlan(node,current,{...config,intervals:{}}),null);
  assert.equal(edit.sameBase(node,{...node,system_id:"another"}),false);
  assert.equal(edit.sameBase(node,{...node,config:{...node.config,desired_version:5}}),false);
  assert.equal(edit.sameBase(node,{...node,registration_id:"another"}),false);
  assert.equal(edit.seedHardware({...node,board_profile_id:"another"},plan,model),null);
  assert.equal(edit.seedHardware({...node,board_identity_source:"unknown"},plan,model),null);
  assert.equal(edit.seedHardware(node,{...plan,devices:[first,...plan.devices]},model),null);
  for (const invalid of [{recipe_version:99},{recipe_id:"gone"},{device_id:"unknown"},
    {match_provenance:{...first.match_provenance,match_evidence:{}}},{provides:[]}]) {
    assert.equal(edit.seedHardware(node,{...plan,devices:[{...first,...invalid},...plan.devices.slice(1)]},model),null);
  }
  const draft = edit.seedHardware(node,plan,model);
  assert.ok(draft,plan.board.board_profile_id);
  assert.equal(draft.intervals[first.instance_key],237);
  assert.equal(edit.sameRuntime(plan,draft.intervals,config),true);
  assert.equal(edit.sameRuntime(plan,{...draft.intervals,[first.instance_key]:300},config),false);
  const request = edit.hardwarePayload({...draft,plan},model,config);
  assert.deepEqual(request.devices,{});
  assert.deepEqual(request.intervals,{});
  assert.ok(request.sbm_enabled);
  assert.equal(request.edit.registration_id,node.registration_id);
  assert.equal(request.edit.applied_version,4);
  assert.equal(request.edit.desired_version,4);
  assert.equal(request.wiring_request.preserve_existing,true);
  assert.equal(request.expected_plan_fingerprint,plan.plan_fingerprint);
  assert.equal(request.wiring_request.devices.length,plan.devices.length);
  assert.ok(edit.sameHardware(request.wiring_request.devices,plan));
  assert.equal(request.wiring_request.devices[0].operational_settings.interval_seconds,237);
  const review = wiring.reviewFor(null,plan,node.node_id);
  const wired = wiring.wireFromPlan({...review,prepared:true});
  const checked = wiring.attestInspection(wired,plan,wiring.inspectionItems(plan).map(item=>item.id));
  const ready = {...checked,powerMarker:1,returned:{nodeId:node.node_id,seq:2}};
  assert.equal(wiring.reviewComplete(checked,plan,node.node_id),false);
  assert.equal(wiring.reviewComplete(ready,plan,node.node_id),true);
  assert.equal(wiring.reviewComplete({...ready,powerMarker:2},plan,node.node_id),false);
  assert.equal(wiring.reviewComplete(ready,plan,"another"),false);
  assert.equal(wiring.reviewComplete(ready,{...plan,plan_fingerprint:"changed"},node.node_id),false);
  for (const d of plan.devices.filter(d=>d.provides.length>1)) {
    const changed = model.toggleMeasurement(draft.resolution,d.provides[0].measurement);
    assert.ok(edit.sameHardware(model.plannerRequest(changed,draft.intervals),plan));
  }
  devices += plan.devices.length;
}
console.log("PASS lossless hardware editing, registration, revision, discovery, physical identity, intervals, fingerprint and contact gates",plans.length,"plans",devices,"devices");
