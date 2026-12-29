import type { ConfigPayload } from "../../api/nodeConfig";
import type { NodeSnapshot } from "../../api/nodeDetail";
import type { CurrentWiringPlan, PlannedDeviceRequest, WiringPlan } from "../../api/wiringPlan";
import type { Draft } from "../onboarding/hardware/context";
import type { HardwareClaim, MeasurementChoice, PhysicalInstance, SensorCatalog } from "../onboarding/hardware/sensorCatalog";

/** Exact content comparison, independent of the order of object keys in a response. */
function canonical(value: unknown) {
  return JSON.stringify(value, (_, item) => item && typeof item === "object" && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]])) : item);
}

function deviceSettings(devices: ConfigPayload["devices"]) {
  return Object.fromEntries(Object.entries(devices).map(([key, d]) =>
    [key, {...d, rom:d.rom ?? null, params:d.params ?? null}]));
}

export function matchedPlan(node: NodeSnapshot, current: CurrentWiringPlan | undefined,
                            applied: ConfigPayload | null | undefined): WiringPlan | null {
  const p = current?.wiring_plan;
  if (!current || current.status !== "present" || !p || !applied || !node.registration_id ||
      current.registration_id !== node.registration_id || current.node_id !== node.node_id ||
      node.provisioning_state !== "provisioned" || node.config?.applied_revision_status !== "known" ||
      current.config_version !== node.config.applied_version || p.node_id !== node.node_id ||
      !p.plan_fingerprint || p.plan_schema_version !== 1 || p.planner_mode !== "standard" ||
      !p.board || !p.devices?.length || !applied.devices || !p.config_devices ||
      canonical(deviceSettings(applied.devices)) !== canonical(deviceSettings(p.config_devices)) ||
      canonical(applied.intervals) !== canonical(p.config_intervals)) return null;
  return p;
}

export function hardwareIssue(node: NodeSnapshot, plan: WiringPlan | null): string | null {
  if (!plan || plan.planner_version !== 1 || !node.config?.confirmation_source ||
      node.config.desired_version == null || node.config.applied_version == null)
    return "No supported stored wiring plan for the applied revision. The physical sensors cannot be identified safely.";
  if (plan.board.board_profile_id !== node.board_profile_id ||
      plan.board.board_identity_source !== node.board_identity_source ||
      !["manual", "reported"].includes(plan.board.board_identity_source))
    return "Check the board identity. A matching board report and registration are required before editing.";
  if (!node.garden_id || (node.system_id && !node.system_name)) return "Check placement before editing the hardware.";
  if (node.config.sync_status.startsWith("pending"))
    return "Wait for the outstanding configuration to be resolved before changing hardware.";
  return null;
}

export function hardwareAttemptUrl(node: NodeSnapshot, commandId: string, version: number, fingerprint?: string) {
  const query = new URLSearchParams({command:commandId, cv:String(version), registration:node.registration_id});
  if (fingerprint) query.set("plan", fingerprint);
  return `/nodes/${node.node_id}/config/hardware?${query}`;
}

export function sameRegistration(a: NodeSnapshot,b: NodeSnapshot) {
  return a.node_id === b.node_id && !!a.registration_id && a.registration_id === b.registration_id &&
    a.board_profile_id === b.board_profile_id && a.board_identity_source === b.board_identity_source;
}

export function sameBase(a: NodeSnapshot, b: NodeSnapshot) {
  return sameRegistration(a,b) && a.garden_id === b.garden_id && a.system_id === b.system_id &&
    a.name === b.name && a.config?.applied_version === b.config?.applied_version &&
    a.config?.desired_version === b.config?.desired_version;
}

export function sameHardware(request: readonly PlannedDeviceRequest[], p: WiringPlan) {
  return request.length === p.devices.length && p.devices.every(d =>
    request.some(q => q.instance_key === d.instance_key && q.recipe_id === d.recipe_id &&
      q.recipe_version === d.recipe_version && q.match_provenance.match_method === d.match_provenance.match_method &&
      (q.match_provenance.visual_profile ?? null) === (d.match_provenance.match_evidence.visual_profile ?? null) &&
      (q.match_provenance.reference?.manufacturer ?? null) === (d.match_provenance.match_evidence.manufacturer ?? null) &&
      (q.match_provenance.reference?.model ?? null) === (d.match_provenance.match_evidence.model ?? null)));
}

/** Inverse of a Standard request. Require one unambiguous source for every
 * physical instance, including probes sharing a recipe and multi-output chips. */
export function seedHardware(node: NodeSnapshot, plan: WiringPlan | null, model: SensorCatalog): Draft | null {
  const evidence = node.discovered_hardware ?? { i2c: [], onewire: {} };
  const base = {node, name:node.name, nodeId:node.node_id, evidence, edit:plan, plan:null,
    changedFrom:null, review:null, intervals:{}};
  if (!plan) return {...base, resolution:model.seedFromDiscovery(model.emptyResolution(), node.node_id, evidence)};
  if (hardwareIssue(node, plan)) return null;
  const instances: PhysicalInstance[] = [];
  const choices: Record<string, MeasurementChoice> = {};
  const intervals: Record<string, number> = {};
  const ids = new Set<string>();
  const outputs = new Set<string>();
  for (const d of plan.devices) {
    const r = model.findRecipe(d.recipe_id);
    const provenance = d.match_provenance;
    const seconds = plan.config_intervals[d.device_id];
    if (!r || !provenance?.match_evidence || !d.instance_key || ids.has(d.device_id) ||
        r.recipe_version !== d.recipe_version || provenance.recipe_id !== r.recipe_id ||
        provenance.recipe_version !== r.recipe_version || r.device_type !== d.device_type ||
        plan.config_devices[d.device_id]?.type !== d.device_type ||
        instances.some(i => i.key === d.instance_key) || d.provides.length !== r.provides.length ||
        !d.provides.length || !Number.isInteger(seconds) || seconds < 5 || seconds > 4294967) return null;
    ids.add(d.device_id);
    const {match_method: method, match_evidence: e} = provenance;
    let claim: HardwareClaim;
    if (method === "visual_match" && typeof e.visual_profile === "string") claim = {method, visualProfile:e.visual_profile};
    else if (method === "exact_reference" && typeof e.manufacturer === "string" && typeof e.model === "string")
      claim = {method, manufacturer:e.manufacturer, model:e.model};
    else if (method === "auto_detected" && e.detected_device_type === d.device_type) claim = {method};
    else return null;
    const i: PhysicalInstance = {key:d.instance_key, serial:instances.length + 1, recipeId:r.recipe_id, match:null};
    i.match = {...claim, basis:model.matchBasis(i,r,claim,evidence)};
    if (!model.matchHolds(i,evidence)) return null;
    instances.push(i);
    intervals[i.key] = seconds;
    for (const output of d.provides) {
      const m = output.measurement;
      if (!model.hasMeasurement(m) || !output.measurement_id || outputs.has(output.measurement_id) ||
          choices[m]?.instanceKeys.includes(i.key) ||
          !r.provides.some(o => o.measurement === m && output.output === o.output)) return null;
      outputs.add(output.measurement_id);
      choices[m] = {status:"confirmed", instanceKeys:[...(choices[m]?.instanceKeys ?? []),i.key]};
    }
  }
  const resolution = {...model.emptyResolution(), choices, selected:Object.keys(choices), instances,
    installed:instances, serials:instances.length, seededFor:node.node_id};
  if (ids.size !== Object.keys(plan.config_devices).length || ids.size !== Object.keys(plan.config_intervals).length ||
      !sameHardware(model.plannerRequest(resolution,intervals),plan)) return null;
  return {...base, resolution, intervals};
}

export function sameRuntime(plan: WiringPlan, intervals: Draft["intervals"], desired: ConfigPayload) {
  const byDevice = Object.fromEntries(plan.devices.map(d=>[d.device_id,intervals[d.instance_key] ?? 30]));
  return canonical(deviceSettings(plan.config_devices)) === canonical(deviceSettings(desired.devices)) &&
    canonical(byDevice) === canonical(desired.intervals);
}

export function hardwarePayload(draft: Draft, model: SensorCatalog, applied: ConfigPayload): ConfigPayload {
  const n = draft.node;
  if (!draft.plan || !draft.edit || !n.board_profile_id || n.config?.applied_version == null ||
      !n.board_identity_source || hardwareIssue(n,draft.edit)) throw new Error("Check the applied revision.");
  return {...applied, devices:{}, intervals:{}, edit:{
    section:"hardware", registration_id:n.registration_id,
    applied_version:n.config.applied_version, desired_version:n.config.desired_version,
    garden_id:n.garden_id, system_id:n.system_id,
    board_profile_id:n.board_profile_id, board_identity_source:n.board_identity_source,
  }, wiring_request:{devices:model.plannerRequest(draft.resolution,draft.intervals),
    power_policy:applied.power_policy,preserve_existing:true}, expected_plan_fingerprint:draft.plan.plan_fingerprint};
}
