/** Exercise the same evidence gates used by Meet, Select, Wiring and Review. */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const root = fileURLToPath(new URL("..", import.meta.url));
const load = async path => (await runnerImport(root + "src/features/" + path + ".ts", {root})).module;
const fixture = async name => JSON.parse(await readFile(root + "src/api/__fixtures__/" + name + ".json", "utf8"));
const {sensorCatalog} = await load("onboarding/hardware/sensorCatalog");
const {wiringCatalog} = await load("onboarding/hardware/wiringCatalog");
const {sensorStep, powerMarker, freshContact, currentSensorDraft, updateSensorDraft} = await load("onboarding/hardware/setupPlan");
const {seedHardware, hardwarePayload} = await load("nodes/HardwareEditModel");
const {gardenLabel} = await load("nodes/configurationModel");
const {setupCapability, initialPlacement, saveAnswers, readAnswers, clearAnswers, proposedName} = await load("onboarding/setupDraft");
const board = await fixture("board-profile-devkit30");
const node = {
  node_id:"n1", registration_id:"registration-5", name:"NodeGarden-n1", provisioning_state:"discovered",
  board_profile_id:board.board_profile_id, board_identity_source:"reported", camera_capable:false,
  discovered_hardware:{i2c:["bme280"], onewire:{}}, garden_id:null, system_id:null, config:null,
};
const cameraBoard = {...board, board_profile_id:"bp_esp32cam", has_camera:true, standard_planning:{enabled:false}};
const camera = {...node, board_profile_id:cameraBoard.board_profile_id, camera_capable:true, has_camera:false};
assert.equal(setupCapability(node, board), "measure");
assert.equal(setupCapability(camera, cameraBoard), "camera");
assert.equal(setupCapability({...node, board_identity_source:"unknown"}, board), null);
assert.equal(setupCapability({...node, registration_id:""}, board), null);
assert.equal(setupCapability({...camera, camera_capable:false, has_camera:true}, cameraBoard), null);
assert.equal(setupCapability({...node, camera_capable:true}, board), null);
assert.equal(setupCapability(camera, {...cameraBoard, standard_planning:{enabled:true}}), null);
assert.equal(setupCapability(node, {...board, standard_planning:null}), null);
assert.equal(proposedName(node, [{name:"Sensor Node"}]), "Sensor Node 2");
assert.equal(proposedName(camera, []), "Camera Node");
const gardens = ["back-a", "back-b"].map((garden_id, i) =>
  ({garden_id, name:"Backyard", systems:[{system_id:"bed-"+i, name:"Bed"}], node_count:0}));
const peers = gardens.map(g => ({id:g.garden_id,name:g.name}));
assert.notEqual(gardenLabel(peers[0], peers), gardenLabel(peers[1], peers));
const url = new URLSearchParams("garden_id=back-b&system_id=bed-1&boardChecked=true&step=review");
assert.equal(initialPlacement(node, gardens, url, null).systemId, "bed-1");
let store;
globalThis.sessionStorage = { getItem:() => store, setItem:(_, value) => { store = value; }, removeItem:() => {store = null;} };
saveAnswers(node, "entry", {name:"My herb", gardenId:"back-a", systemId:"bed-1",
  password:"secret", checked:true, hardware:{sensorFreeChoice:true}, plan:{fingerprint:"fingerprint"}});
assert.deepEqual(Object.keys(JSON.parse(store)).sort(), ["entry","gardenId","identity","name","systemId"]);
const answer = readAnswers(node, "entry", true);
assert.equal(answer.name, "My herb");
assert.equal(initialPlacement(node, gardens, url, answer).gardenId, "back-a");
assert.equal(initialPlacement(node, gardens, url, answer).systemId, null, "cross-garden System");
assert.equal(initialPlacement(node, gardens.slice(1), url, answer).gardenId, null, "removed Garden");
assert.equal(readAnswers(camera, "entry", true), null, "profile changed");
assert.equal(readAnswers({...node, node_id:"other"}, "entry", true), null);
assert.equal(readAnswers({...node, registration_id:"next"}, "entry", true), null);
assert.equal(readAnswers(node, "another", true), null);
assert.equal(readAnswers(node, "entry", false), null);
clearAnswers();
assert.equal(readAnswers(node, "entry", true), null);
store = "{bad JSON";
assert.equal(readAnswers(node, "entry", true), null);
console.log("PASS Meet, placement, restoration allowlist, board capability");

const sensors = sensorCatalog((await fixture("measurements")).items, (await fixture("sensor-recipes")).items);
const wiring = wiringCatalog(sensors);
const catalog = {sensors, wiring};
const seeded = seedHardware(node, null, sensors);
const {evidence} = seeded;
const r = seeded.resolution;
assert.equal(r.instances.length, 1);
assert.equal(r.selected.length, 3);
assert.equal(sensors.resolutionComplete(r).complete, false);
assert.equal(sensorStep("review", seeded, catalog), "wiring", "chip report still requires breakout preparation");
const [chip] = sensors.chipIdentified(r, evidence);
assert.ok(chip.checks.some(c => c.kind === "labels") && chip.checks.some(c => c.kind === "supply"));
const checks = chip.checks.map(c => c.id);
assert.equal(sensors.confirmPresented(r, chip.key, chip.claim, checks.slice(1), evidence), r);
const bmp = {i2c:["bmp280"], onewire:{}};
assert.equal(sensors.confirmationClaim(chip.recipe, bmp), null);
assert.equal(sensors.confirmPresented(r, chip.key, chip.claim, checks, bmp), r);
assert.ok(!sensors.identityMethods(chip.recipe, {i2c:[], onewire:{}}).some(m => m.value === "visual_match"));
const air = sensors.confirmPresented(r, chip.key, chip.claim, checks, evidence);
assert.ok(sensors.resolutionComplete(air).complete);
assert.equal(sensors.plannerRequest(air, {}).length, 1);
assert.equal(sensorStep("review", {...seeded, resolution:air}, catalog), "measure", "no plan");
let soil = sensors.selectMeasurement(air, "soil_moisture", evidence);
assert.equal(sensors.resolutionComplete(soil).complete, false, "a visual suggestion cannot confirm");
const probe = soil.instances.at(-1);
const claim = sensors.confirmationClaim(sensors.recipe(probe.recipeId), evidence);
const required = (draft, key) => sensors.requiredChecks(draft, key, claim, evidence).map(c => c.id);
const first = required(soil, probe.key);
soil = sensors.confirmPresented(soil, probe.key, claim, first, evidence);
assert.ok(sensors.resolutionComplete(soil).complete);
const pair = sensors.proposeRecipe(soil, "soil_moisture", probe.recipeId, true);
const second = pair.instances.at(-1).key;
assert.equal(sensors.confirmPresented(pair, second, claim, first, evidence), pair);
assert.equal(sensors.resolutionComplete(pair).complete, false);
const confirmed = sensors.confirmPresented(pair, second, claim, required(pair, second), evidence);
const intervals = {[probe.key]:60, [second]:300};
assert.deepEqual(sensors.plannerRequest(confirmed, intervals).map(d => d.operational_settings.interval_seconds), [30,60,300]);
const together = {...seeded, resolution:confirmed, intervals};
const corrected = currentSensorDraft(together, {...node, discovered_hardware:bmp}, catalog);
assert.equal(corrected.resolution.instances[0].match, null);
assert.deepEqual(corrected.resolution.instances.slice(1), confirmed.instances.slice(1));
assert.equal(currentSensorDraft(together, {...node, registration_id:"changed"}, catalog), null);
const remove = sensors.removeInstance(confirmed, second);
const replace = sensors.proposeRecipe(remove, "soil_moisture", probe.recipeId, true);
const replaced = updateSensorDraft(together, {...together, resolution:replace}, catalog);
assert.equal(replaced.intervals[second], undefined);
assert.equal(replaced.intervals[probe.key], 60);
console.log("PASS BME/BMP, chip and breakout, matching per instance, output and interval identity");

const time = "2026-02-25T02:00:00Z";
const marker = {node_id:node.node_id, generated_at:time, registration_id:node.registration_id,
  status:"no_applied_config", config_version:null, wiring_plan:null};
const since = powerMarker(seeded, marker);
assert.equal(since, Date.parse(time));
assert.equal(powerMarker(seeded, {...marker,registration_id:"previous"}), null);
assert.equal(powerMarker(seeded, {...marker,config_version:3}), null);
const later = {...node, last_seen_at:"2026-02-25T02:00:01Z", connectivity_status:"online"};
for (const invalid of [{last_seen_at:time},{node_id:"other"},{registration_id:"other"},
    {board_profile_id:"other"},{connectivity_status:"stale"},{config:{desired_version:1}}]) {
  assert.equal(freshContact(node, {...later, ...invalid}, since), null);
}
const returned = freshContact(node, later, since);
assert.equal(returned.nodeId, node.node_id);
const plan = (await fixture("wiring-plans-maximal")).devkit30_mixed;
const device = {...node, ...plan.board, provisioning_state:"provisioned", garden_id:"g",
  config:{desired_version:1, applied_version:1, confirmation_source:"cmd_ack", sync_status:"in_sync"}};
const original = seedHardware(device, plan, sensors);
const full = wiring.wireFromPlan({...wiring.emptyReview(plan.plan_fingerprint, node.node_id), prepared:true});
const attested = wiring.attestInspection(full, plan, wiring.inspectionItems(plan).map(i => i.id));
const draft = {...original, node, edit:null, plan, review:{...attested,powerMarker:since,returned}};
assert.equal(sensorStep("review", {...draft,review:attested}, catalog), "wiring");
assert.equal(sensorStep("review", draft, catalog), "review");
assert.equal(sensorStep("review", {...draft, plan:{...plan,plan_fingerprint:"changed"}}, catalog), "wiring");
assert.equal(sensorStep("review", {...draft, plan:{...plan, board:{...plan.board,board_profile_id:"bp_devkit38"}}}, catalog), "measure");
const timed = updateSensorDraft(draft, {...draft,intervals:{...draft.intervals,air:300}}, catalog);
assert.equal(timed.review, draft.review);
assert.equal(sensorStep("review", timed, catalog), "review");
const tasks = wiring.wiringTasks(plan);
const connections = tasks.filter(t => t.kind === "connect");
assert.ok(tasks.some(t => t.kind === "part"));
assert.ok(tasks.some(t => t.kind === "distribution"));
assert.ok(connections.some(t => t.viaDistribution));
for (const task of connections) {
  assert.equal(wiring.boardLabelOf(task.terminal), task.boardLabel);
  assert.equal(wiring.terminalView(task.device,task.terminal).label, task.terminal.terminal);
}
const supply = wiring.requiredChecks(plan).find(c => c.id === "no5v").label;
assert.match(supply, /Board side · 3V3/);
assert.match(supply, /Sensor side · /);
console.log("PASS wiring prerequisites, sensor and board labels, shared nets, required parts, changed plan and fresh contact", tasks.length, "tasks");

// Render the production pages with the same planner fixtures as the hardware
// editor. A second board is important because GPIO numbers are not labels.
const {module:{SensorContext, SetupStepsContext, IdentifyStep, boardProfileKeys, WiringScreen, StoredWiring, ReviewScreen}} = await runnerImport(
  root + "scripts/setup-views.mjs", {root, plugins:[{
    name:"omit-styles-in-node", enforce:"pre",
    resolveId:id=>id.endsWith(".css") ? "\0stub-css" : null,
    load:id=>id === "\0stub-css" ? "export default {};" : null,
  }]});
const {createElement:h} = await import("react");
const {renderToStaticMarkup} = await import("react-dom/server");
const {MemoryRouter} = await import("react-router-dom");
const render = (component, props) => renderToStaticMarkup(
  h(MemoryRouter, {}, h(SensorContext.Provider, {value:catalog}, h(component, props))));
// The displayed route is independent of confirmation. The forward action is not.
const {QueryClient, QueryClientProvider} = await import("@tanstack/react-query");
const hub = new QueryClient({defaultOptions:{queries:{enabled:false, gcTime:Infinity}}});
hub.setQueryData(boardProfileKeys.list(), {items:[board, cameraBoard]});
for (const device of [camera, node]) {
  const capability = setupCapability(device, device === camera ? cameraBoard : board);
  const path = {camera:capability === "camera", href:step=>"/onboarding?step=" + step};
  const meet = (confirmed, systemId) => renderToStaticMarkup(
    h(QueryClientProvider, {client:hub}, h(MemoryRouter, {},
      h(SetupStepsContext.Provider, {value:{...path, camera:confirmed && path.camera}}, h(IdentifyStep, {
        node:device, capability, confirmed, gardens, connected:true,
        data:{name:"Herbs", gardenId:"back-a", systemId},
      })))));
  const before = meet(false, null);
  const after = meet(true, "bed-0");
  const action = html => html.match(/<button([^>]*)><span>(Set up the camera|Choose what to measure)<\/span>/)?.[1];
  assert.match(before, /class="ngds-steps__back" href="[^"]*step=discover"/);
  assert.match(before, new RegExp("Step 2 of " + (device === camera ? 4 : 5)));
  assert.match(before, /<h1[^>]*>Meet your node.*?fe-nodeanchor.*?name="garden"/s);
  assert.match(action(before), /disabled/);
  assert.doesNotMatch(before, /Clear selection/);
  assert.match(after, /Clear selection/);
  assert.doesNotMatch(action(after), /disabled/);
}
hub.clear();
console.log("PASS Meet reading order, compact navigation, confirmation and optional system controls");

const plans = await fixture("wiring-plans-maximal");
for (const p of [plans.devkit30_mixed, plans.firebeetle_saturated]) {
  const n = {...device, node_id:p.node_id, board_display_name:p.board.display_name, ...p.board};
  const subject = {...seedHardware(n,p,sensors), plan:p, edit:null};
  const tasks = wiring.wiringTasks(p);
  const workbench = review => render(WiringScreen, {draft:{...subject, review}, live:true});
  const start = {...wiring.emptyReview(p.plan_fingerprint, n.node_id),prepared:true};
  const orient = workbench(start);
  const saved = render(StoredWiring,{plan:p,node:n,historical:false});
  // Full plan is a tab on both pages. Compare the actual endpoint and part
  // text of every rendered card, ignoring only the locally generated IDs.
  const rows = html => Array.from(html.matchAll(/<li class="sw-pcard__row"[^>]*>(.*?)<\/li>/gs),
    m => m[1].replace(/<[^>]*>/g, " ").replace(/\s+/g," ").trim());
  const cards = rows(orient);
  assert.ok(cards.length >= tasks.length);
  assert.deepEqual(cards, rows(saved));
  assert.match(orient, /Match each marking by its name/);
  const guided = {...start, oriented:true};
  const stepAt = i => workbench({...guided,done:tasks.slice(0,i).map(t=>t.id)}).split('class="sw-fullplan"')[0];
  const final = stepAt(tasks.length);
  assert.match(final, /Board side · 3V3/);
  assert.match(final, /Sensor side · /);
  for (const kind of ["distribution","part","connect"]) {
    const index = tasks.findIndex(t=>t.kind===kind);
    if (index < 0) continue;
    const t = tasks[index];
    const page = stepAt(index);
    if (kind === "distribution") {
      assert.match(page, /shared point/);
      assert.ok(cards.some(row=>row.includes("Joins " + t.net.fanout + " wires")));
    } else if (kind === "part") {
      assert.ok(page.includes(t.description));
      assert.ok(cards.some(row=>row.includes("Required: " + t.description)));
    } else {
      assert.ok(page.includes(t.terminal.terminal) && page.includes(t.boardLabel));
      assert.match(page, /Sensor side · /);
    }
  }
  const review = render(ReviewScreen, {draft:{...subject,review:wiring.wireFromPlan(start)}, live:true});
  assert.ok(review.includes(p.plan_fingerprint.slice(0,12)));
  const cardByInstance = new Map([...orient.matchAll(/<section class="sw-pcard"[^>]+data-device="([^"]+)">(.*?)<\/section>/gs)]
    .map(([,key,html])=>[key, rows(html)]));
  const table = [...review.matchAll(/<tr>(.*?)<\/tr>/gs)].map(m=>m[1]);
  for (const t of tasks.filter(t=>t.kind==="connect")) {
    const label = t.terminal.terminal;
    assert.ok(orient.includes(">"+label+"<"), label+" in orientation");
    const card = cardByInstance.get(t.device.instance_key);
    assert.ok(card.some(row=>row.startsWith(label+" ") && row.includes(" "+t.boardLabel+" ")), label+" to "+t.boardLabel);
    const row = table.find(row=>row.includes(">"+t.device.device_id+"<"));
    assert.ok(row.includes(">"+label+" → "+t.boardLabel+(t.viaDistribution ? " shared point" : "")+"<"));
  }
  console.log("PASS rendered orientation, guided wiring, final check, full plan, review, stored plan", p.board.board_profile_id, cards.length, "rows");
}

// Review numbers refer to the checked wiring plan. Keys survive removing a
// probe, and request order need not match the order in that plan.
const {buildConfigPayload} = await load("../lib/configBuilder");
const confirmProbe = (r, key = r.instances.at(-1).key) =>
  sensors.confirmPresented(r, key, claim, required(r, key), evidence);
const addProbe = r => confirmProbe(sensors.proposeRecipe(r, "soil_moisture", probe.recipeId, true));
const single = confirmProbe(sensors.selectMeasurement(sensors.emptyResolution(), "soil_moisture", evidence));
const regular = addProbe(single);
const readded = addProbe(sensors.removeInstance(regular, probe.key));
assert.deepEqual(readded.instances.map(i => i.key), [second, probe.recipeId + "#3"]);
const probes = plan.devices.filter(d => d.recipe_id === probe.recipeId);
const probePlan = keys => ({...plan, devices:keys.map((instance_key,i) => ({...probes[i], instance_key}))});
for (const resolution of [single, readded, regular]) {
  const keys = resolution.instances.map(i => i.key);
  for (const order of [keys, keys.toReversed()]) {
    const checked = probePlan(order);
    for (const seconds of [30, 60]) {
      const intervals = {[order.at(-1)]:seconds};
      const devices = sensors.plannerRequest(resolution, intervals);
      const setup = buildConfigPayload({powerPolicy:"wired"}, false, {devices}, checked.plan_fingerprint);
      for (const edit of [null, plan]) {
        const subject = {...draft, node:device, resolution, intervals, plan:checked, edit};
        const payload = edit ? hardwarePayload(subject, sensors, setup) : setup;
        const page = render(ReviewScreen, {draft:subject, live:true});
        assert.ok(page.includes(edit ? "Apply changes" : "Set up my node"));
        const fields = [...page.matchAll(/<label [^>]*>([^<]+)<\/label>.*?<select [^>]*>(.*?)<\/select>/gs)];
        for (const d of checked.devices) {
          const label = wiring.deviceName(checked, d);
          const field = fields.filter(m => m[1] === label);
          assert.equal(field.length, 1, label);
          const expected = intervals[d.instance_key] ?? 30;
          assert.ok(field[0][2].includes('value="' + expected + '" selected=""'), label);
          const sent = payload.wiring_request.devices.filter(q => q.instance_key === d.instance_key && q.recipe_id === d.recipe_id);
          assert.equal(sent.length, 1);
          assert.equal(sent[0].operational_settings.interval_seconds, expected);
        }
      }
    }
  }
}
const good = probePlan([probe.key, second]);
for (const devices of [[good.devices[0]], [good.devices[0], good.devices[0]],
  [good.devices[0], {...good.devices[1], recipe_id:"different"}]]) {
  const page = render(ReviewScreen, {draft:{...draft, resolution:regular, plan:{...good, devices}}, live:true});
  assert.doesNotMatch(page, /Set up my node|Apply changes/);
}
console.log("PASS checked plan numbers, per-instance intervals and setup/workshop payloads, ambiguous plan refused");
