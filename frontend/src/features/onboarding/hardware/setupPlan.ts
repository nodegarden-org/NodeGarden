import type { NodeSnapshot } from "../../../api/nodeDetail";
import { previewWiringPlan, type CurrentWiringPlan } from "../../../api/wiringPlan";
import { sameBase, sameHardware, sameRegistration } from "../../nodes/HardwareEditModel";
import type { Catalog, Draft } from "./context";

export type SensorStep = "measure" | "wiring" | "review";

/** The URL is a request. Chip reports can reach breakout preparation, but a
 * follow-up review needs the entire plan, inspection and post-power contact. */
export function sensorStep(request: SensorStep, draft: Draft, {sensors, wiring}: Catalog): SensorStep {
  if (request === "measure") return request;
  if (!draft.plan) return sensors.preparationPending(draft.resolution, draft.evidence) ? "wiring" : "measure";
  const {plan, node} = draft;
  if (plan.node_id !== node.node_id || plan.board.board_profile_id !== node.board_profile_id ||
      plan.board.board_identity_source !== node.board_identity_source || !plan.plan_fingerprint ||
      sensors.revalidate(draft.resolution, draft.evidence) !== draft.resolution ||
      !sensors.resolutionComplete(draft.resolution).complete ||
      !sameHardware(sensors.plannerRequest(draft.resolution, draft.intervals), plan)) return "measure";
  return request === "review" && wiring.reviewComplete(draft.review, plan, draft.nodeId) ? "review" : "wiring";
}

/** Preserve independent answers when one physical match stops being supported.
 * Rechecking a different identity, even with the same short ID, starts clean. */
export function currentSensorDraft(previous: Draft, node: NodeSnapshot, {sensors}: Catalog): Draft | null {
  if (!sameRegistration(previous.node, node)) return null;
  const evidence = node.discovered_hardware ?? {i2c:[], onewire:{}};
  const resolution = sensors.revalidate(previous.resolution, evidence);
  if (resolution === previous.resolution) return previous;
  return {...previous, evidence, resolution, changedFrom:previous.plan ?? previous.changedFrom, plan:null, review:null};
}

/** Changing just the selected outputs of an already confirmed sensor changes
 * no connection. Reused ordinals never transfer an old interval or review. */
export function updateSensorDraft(previous: Draft, next: Draft, {sensors}: Catalog): Draft {
  const retained = next.resolution.instances.filter(i =>
    previous.resolution.instances.some(p => p.key === i.key && p.serial === i.serial));
  const intervals = Object.fromEntries(retained.filter(i => Object.hasOwn(next.intervals, i.key))
    .map(i => [i.key, next.intervals[i.key]]));
  if (!previous.plan || next.plan) return {...next, intervals};
  const devices = sensors.plannerRequest(next.resolution, intervals);
  const same = sensors.resolutionComplete(next.resolution).complete && retained.length === next.resolution.instances.length && sameHardware(devices, previous.plan);
  return {...next, intervals, ...(same
    ? {plan:previous.plan, review:previous.review}
    : {changedFrom:previous.plan, review:null})};
}

export function powerMarker(draft: Draft, current: CurrentWiringPlan) {
  const time = Date.parse(current.generated_at ?? "");
  if (!Number.isFinite(time) || current.node_id !== draft.nodeId ||
      current.registration_id !== draft.node.registration_id ||
      current.config_version !== (draft.node.config?.applied_version ?? null) ||
      (draft.edit ? current.wiring_plan?.plan_fingerprint !== draft.edit.plan_fingerprint
        : current.status !== "no_applied_config" || current.wiring_plan !== null)) return null;
  return time;
}

export function freshContact(node: NodeSnapshot, latest: NodeSnapshot | undefined, since: number | null) {
  const seen = Date.parse(latest?.last_seen_at ?? "");
  return since !== null && latest && sameBase(node, latest) &&
    latest.connectivity_status === "online" && seen > since ? {nodeId:node.node_id, seq:seen} : null;
}

/** Same Hub preview in first setup and hardware edits. The response must
 * identify the exact board and all selected physical instances. */
export async function previewDraft(next: Draft, catalog: Catalog, power = "wired"): Promise<Draft> {
  const {node, nodeId, edit, resolution, intervals} = next;
  const devices = catalog.sensors.plannerRequest(resolution, intervals);
  const preview = await previewWiringPlan(nodeId, {devices, preserve_existing:!!edit, power_policy:power});
  if (preview.node_id !== nodeId || !preview.plan_fingerprint || preview.board.board_profile_id !== node.board_profile_id ||
      preview.board.board_identity_source !== node.board_identity_source || !sameHardware(devices, preview))
    throw new Error("The plan no longer matches this board and selection. Check the current configuration.");
  const prior = next.plan ?? next.changedFrom;
  const before = prior && prior.plan_fingerprint !== preview.plan_fingerprint ? prior : null;
  return {...next, plan:preview, changedFrom:before, review:before ? null : next.review};
}
