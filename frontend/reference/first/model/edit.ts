/** Inverse of P3's physical request, restricted to lossless Standard revisions. */
import type { PlannedDeviceRequest, WiringPlan } from "../../../src/api/wiringPlan";
import { RECIPES } from "../fixtures/catalog";
import type { DiscoveredNode } from "../fixtures/discovery";
import type { InstallNode } from "../fixtures/installation";
import { electricalKey, previewPlan, type Entry } from "../fixtures/planner";
import type { HubState } from "../hub";
import { newDraft, type Draft } from "../session";
import { emptyResolution, matchBasis, matchHolds, plannerRequest, type HardwareClaim,
  type MeasurementChoice, type PhysicalInstance, type Resolution } from "./resolve";
import { canonical } from "./submission";

type Settings = { power_policy: "wired"; sbm_enabled: boolean; power_io: null; battery_curve: null; camera: null };
export type StoredRevision = {
  generation: number; config_version: number; origin: string;
  body: Settings & { devices: WiringPlan["config_devices"]; intervals: Record<string, number> };
  wiring_plan: WiringPlan;
};
export type EditBase = {
  nodeId: string; generation: number; applied: number; desired: number;
  fingerprint: string; settings: Settings;
};
export type HardwareSource = {
  previews: (nodeId: string, base: string) => Record<string, Entry>;
  report: (id: string) => DiscoveredNode | null;
  refusal: (id: string) => string | null;
};

export const configurationHref = (id: string) => "#/nodes/" + id.toLowerCase() + "?tab=configuration";

export function storedPlan(n?: InstallNode) {
  const r = n?.revision;
  const p = r?.wiring_plan;
  if (!n || !r || !p || n.provisioning !== "provisioned" || n.generation !== r.generation ||
      n.appliedVersion !== r.config_version || p.node_id !== n.nodeId || !p.plan_fingerprint ||
      p.plan_schema_version !== 1 || p.planner_mode !== "standard" || !p.board || !p.devices?.length || !r.body?.devices || !r.body.intervals || canonical(r.body.devices) !== canonical(p.config_devices) ||
      canonical(r.body.intervals) !== canonical(p.config_intervals) ||
      p.devices.some(d => !RECIPES.some(x => x.recipe_id === d.recipe_id && x.recipe_version === d.recipe_version))) return null;
  return p;
}

/** Stored evidence never gets replanned for viewing. Preview and Apply
 * instead share the planner lookup scoped to the installed fingerprint. */
export function editPreview(state: HubState, base: EditBase, request: readonly PlannedDeviceRequest[], changed = false) {
  const n = state.discovered[base.nodeId];
  const entries = state.params.seed?.hardware?.previews(base.nodeId, base.fingerprint);
  if (!n || !entries || storedPlan(state.installation.nodes[base.nodeId])?.plan_fingerprint !== base.fingerprint)
    return { kind: "no_fixture" } as const;
  const board = changed ? { profileId: "bp_devkit38", source: "manual" } : n.board;
  const answer = previewPlan(board, request, n.discovered, entries);
  if (answer.kind !== "plan") return answer;
  const p = answer.plan;
  const intervals: Record<string, number> = {};
  for (const d of p.devices) {
    const seconds = request.find(x => x.instance_key === d.instance_key)?.operational_settings?.interval_seconds;
    if (!Number.isInteger(seconds) || !seconds || seconds < 5 || seconds > 4294967) return { kind: "no_fixture" } as const;
    intervals[d.device_id] = seconds;
  }
  if (p.node_id !== base.nodeId || p.devices.length !== request.length) return { kind: "no_fixture" } as const;
  return { ...answer, plan: { ...p, config_intervals: intervals } };
}

export function editConflict(state: HubState, base: EditBase) {
  const n = state.installation.nodes[base.nodeId];
  const identity = state.discovered[base.nodeId];
  const plan = storedPlan(n);
  if (!n || n.nodeId !== base.nodeId || !identity || identity.nodeId !== n.nodeId ||
      identity.registrationGeneration !== base.generation || n.generation !== base.generation ||
      n.appliedVersion !== base.applied || n.desiredVersion !== base.desired ||
      !plan || plan.plan_fingerprint !== base.fingerprint ||
      canonical(n.revision?.body) !== canonical({ ...base.settings, devices: plan.config_devices, intervals: plan.config_intervals })) return "The registration or configuration changed. Reopen Configuration to check the current revision.";
  if (state.context !== "install" || state.connectivity !== "connected") return "Reconnect to your hub before continuing.";
  return state.params.seed?.hardware?.refusal(n.nodeId) ?? (state.params.seed?.hardware ? null : "No hardware revision service.");
}

/** POST /config compares the canonical runtime payload before creating
 * a command. Even different EC recipes can yield the same payload. */
export function sameRuntime(state: HubState, base: EditBase, plan: WiringPlan, intervals: Readonly<Record<string, number>>) {
  const n = state.installation.nodes[base.nodeId];
  const desired = Object.values(state.operations).find(op => op.attempt.nodeId === base.nodeId &&
    op.attempt.generation === base.generation && op.attempt.configVersion === base.desired)?.plan;
  const before = desired ?? n.revision?.wiring_plan;
  const byDevice = Object.fromEntries(plan.devices.map(d => [d.device_id, intervals[d.instance_key]]));
  return !!before && canonical(before.config_devices) === canonical(plan.config_devices) &&
    canonical(before.config_intervals) === canonical(byDevice);
}

export function sameHardware(resolution: Resolution, n?: InstallNode) {
  const p = storedPlan(n);
  if (!p) return false;
  const request = plannerRequest(resolution, {});
  return request.length === p.devices.length && p.devices.every(d =>
    request.some(q => q.instance_key === d.instance_key && q.recipe_id === d.recipe_id &&
      q.recipe_version === d.recipe_version && q.match_provenance.match_method === d.match_provenance.match_method &&
      (q.match_provenance.visual_profile ?? null) === (d.match_provenance.match_evidence.visual_profile ?? null) &&
      (q.match_provenance.reference?.manufacturer ?? null) === (d.match_provenance.match_evidence.manufacturer ?? null) &&
      (q.match_provenance.reference?.manufacturer ?? null) === (d.match_provenance.match_evidence.manufacturer ?? null) &&
      (q.match_provenance.reference?.model ?? null) === (d.match_provenance.match_evidence.model ?? null)));
}

export function seedEdit(state: HubState, id: string): { reason: string } | { begin: () => Draft } {
  const n = state.installation.nodes[id];
  const plan = storedPlan(n);
  if (!plan || !n.revision || n.desiredVersion == null || n.appliedVersion == null)
    return { reason: "No supported stored wiring plan for the applied revision. The physical sensors cannot be identified safely." };
  const identity = state.discovered[id];
  if (!identity || identity.board.profileId !== n.boardProfileId || identity.board.profileId !== plan.board.board_profile_id ||
      identity.board.source !== plan.board.board_identity_source || identity.registrationGeneration !== n.generation)
    return { reason: "Check the board identity. A matching board report and registration are required before editing." };
  const { intervals, devices, ...settings } = n.revision.body;
  const unsupported = { reason: "This revision contains settings or hardware that the wizard cannot preserve. The applied configuration is unchanged." };
  if (Object.values(devices).some(d => d.params && ["analog_soil", "generic_analog"].includes(d.type))) return unsupported;
  if (n.applied?.camera || !n.confirmation || !n.applied || n.applied.sensors !== plan.devices.length ||
      canonical(settings) !== canonical({ power_policy: "wired", sbm_enabled: false, power_io: null, battery_curve: null, camera: null }) ||
      canonical(intervals) !== canonical(plan.config_intervals) || canonical(devices) !== canonical(plan.config_devices) ||
      plan.planner_version !== 1 || !n.gardenId || (n.systemId && !state.installation.systems.some(s => s.id === n.systemId && s.gardenId === n.gardenId))) return unsupported;
  const base: EditBase = { nodeId: id, generation: n.generation, applied: n.appliedVersion,
    desired: n.desiredVersion, fingerprint: plan.plan_fingerprint, settings };
  const reason = editConflict(state, base);
  if (reason) return { reason };
  const original = Object.values(state.params.seed!.hardware!.previews(id, base.fingerprint)).find(e => e.plan?.plan_fingerprint === base.fingerprint);
  if (!original || canonical({ ...original.plan, config_intervals: intervals }) !== canonical(plan) ||
      n.applied.expected.length !== plan.devices.flatMap(d => d.provides).length) return unsupported;
  const instances: PhysicalInstance[] = [];
  const choices: Record<string, MeasurementChoice> = {};
  const values: Record<string, number> = {};
  for (const d of plan.devices) {
    const r = RECIPES.find(x => x.recipe_id === d.recipe_id);
    const { match_method: method, match_evidence: e, recipe_id, recipe_version } = d.match_provenance;
    if (!r || recipe_id !== r.recipe_id || recipe_version !== r.recipe_version ||
        r.device_type !== d.device_type || devices[d.device_id]?.type !== d.device_type ||
        instances.some(i => i.key === d.instance_key) || !d.provides.length ||
        !Number.isInteger(intervals[d.device_id]) || intervals[d.device_id] < 5 || intervals[d.device_id] > 4294967) return unsupported;
    let claim: HardwareClaim;
    if (method === "visual_match" && typeof e.visual_profile === "string") claim = { method, visualProfile: e.visual_profile };
    else if (method === "exact_reference" && typeof e.manufacturer === "string" && typeof e.model === "string")
      claim = { method, manufacturer: e.manufacturer, model: e.model };
    else if (method === "auto_detected" && e.detected_device_type === d.device_type) claim = { method };
    else return unsupported;
    const i: PhysicalInstance = { key: d.instance_key, serial: instances.length + 1, recipeId: r.recipe_id, match: null };
    i.match = { ...claim, basis: matchBasis(i, r, claim, identity.discovered) };
    if (!matchHolds(i, identity.discovered)) return unsupported;
    instances.push(i);
    values[i.key] = intervals[d.device_id];
    for (const output of d.provides) {
      const m = output.measurement;
      if (!n.applied.expected.some(x => x.measurement === m && x.instanceKey === i.key && x.id === output.measurement_id)) return unsupported;
      choices[m] = { status: "confirmed", instanceKeys: [...(choices[m]?.instanceKeys ?? []), i.key] };
    }
  }
  const resolution = { ...emptyResolution(), choices, selected: Object.keys(choices), instances,
    installed: instances, serials: instances.length, seededFor: id };
  const request = plannerRequest(resolution, values);
  if (electricalKey(original.request) !== electricalKey(request)) return unsupported;
  return { begin: () => ({ ...newDraft(), edit: base, nodeId: id, name: n.name, gardenId: n.gardenId, systemId: n.systemId,
    path: "running", intent: "sensors", boardChecked: true, resolution, intervals: values }) };
}
