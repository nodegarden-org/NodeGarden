import { canonical } from "../../first/model/submission";
import type { ScalingParams } from "../../../src/api/analogScaling";
import type { InstallNode } from "../../first/fixtures/installation";
import type { NodeCommand } from "../../../src/api/commands";
import type { NodeActionAvailabilityMap } from "../../../src/api/nodeDetail";
import type { NodeConfigStateFull } from "../../../src/api/nodes";
import { configActionCanRun, configLifecycleCopy } from "../../../src/features/nodes/configPresentation";
import { SENSOR_INTERVAL_MIN, SENSOR_INTERVAL_PRESETS } from "../../first/session";
import type { OperationSymbol } from "../../shared/OperationStage";

export type Intervals = Record<string, number>;
export type Identity = { name: string; gardenId: string; systemId: string | null };
export type ConfigState = Omit<NodeConfigStateFull, "desired_config">;
export type Actions = Pick<NodeActionAvailabilityMap, "config_push" | "config_validate" | "rename_node" | "move_node">;
type Command = Pick<NodeCommand, "command_id" | "node_id" | "cmd_type" | "config_version" | "delivery_status" | "ack_status" | "ack_reason" | "failure_reason" | "restart_expected">;
export type CameraBlock = NonNullable<NonNullable<InstallNode["applied"]>["camera"]>;
export type ConfigBody = {
  power_policy: string; intervals: Intervals; camera?: CameraBlock | null;
  devices: Record<string, { type: string; params?: Record<string, unknown> }>;
};
export type Change = { kind: "camera"; camera: CameraBlock } |
  { kind: "scaling"; device: string; params: ScalingParams };

export function patchBody(body: ConfigBody, change: Change): ConfigBody {
  if (change.kind === "camera") return { ...body, camera: { ...change.camera } };
  const { device, params } = change;
  return { ...body, devices: { ...body.devices, [device]: { ...body.devices[device], params: { ...params } } } };
}

export type Attempt = {
  change?: Change;
  expected?: ConfigBody;
  nodeId: string;
  generation: number;
  commandId: string;
  version: number;
  requested: Intervals;
};
export type Evidence = {
  generation: number;
  command: Command;
  state: ConfigState;
  revision: { config_version: number; intervals: Intervals; body?: ConfigBody };
};
export type Phase = "in_sync" | "pending_delivery" | "pending_ack" | "queued" | "rejected" | "expired" | "superseded" | "unknown" | "historical" | "unavailable";
export const STATUS: Record<Phase, [string, OperationSymbol]> = {
  in_sync: ["In sync", "confirmed"],
  pending_delivery: ["Pending delivery", "working"],
  pending_ack: ["Pending acknowledgement", "working"],
  queued: ["Queued until contact", "history"],
  rejected: ["Rejected", "attention"],
  expired: ["Expired", "attention"],
  superseded: ["Superseded", "history"],
  unknown: ["Unknown outcome", "checking"],
  historical: ["Historical evidence", "history"],
  unavailable: ["Configuration unavailable", "checking"],
};

export function sameIntervals(a: Intervals, b: Intervals) {
  return Object.keys(a).length === Object.keys(b).length && Object.keys(a).every((k) => a[k] === b[k]);
}

/** A command alone never promotes a draft. Join it with the config read
 * and the immutable applied revision, scoped to this registration. */
export function reconcile(op: Attempt, read: Evidence, prior: number): Phase {
  const { command: c, state: s, revision } = read;
  if (read.generation !== op.generation || c.node_id !== op.nodeId || c.cmd_type !== "config" ||
      c.command_id !== op.commandId || c.config_version !== op.version || op.version <= prior) return "unknown";
  if (c.delivery_status === "superseded" || (s.desired_version ?? 0) > op.version) return "superseded";
  if (s.desired_version !== op.version || revision.config_version !== s.applied_version) return "unknown";
  if (op.change && s.applied_version === op.version && (!op.expected || !revision.body ||
      canonical(op.expected) !== canonical(revision.body))) return "unknown";
  if (s.sync_status === "in_sync" && s.sent_version === op.version && s.applied_version === op.version && s.confirmation_source === "cmd_ack" &&
      c.delivery_status === "completed" && c.ack_status === "applied" && sameIntervals(revision.intervals, op.requested)) return "in_sync";
  if (s.applied_version !== prior) return "unknown";
  if (c.delivery_status === "expired") return "expired";
  if (s.sync_status === "rejected" && s.rejected_version === op.version && c.delivery_status === "failed" && c.ack_status === "rejected") return "rejected";
  if (s.sync_status === "pending_delivery" && c.delivery_status === "pending") return "pending_delivery";
  if (s.sync_status === "pending_ack" && s.sent_version === op.version && c.delivery_status === "sent") return "pending_ack";
  return "unknown";
}

export function intervalOptions(power: string, applied: Intervals) {
  const min = power === "wired" ? SENSOR_INTERVAL_MIN : 300;
  // Offer only P3 presets plus legitimate values already in this revision.
  return [...new Set([...SENSOR_INTERVAL_PRESETS, ...Object.values(applied)])]
    .filter((n) => Number.isInteger(n) && n >= min && n <= Math.floor(0xffffffff / 1000)).sort((a, b) => a - b);
}

export function mayChange(phase: Phase, actions: Actions) {
  return (phase === "in_sync" || phase === "rejected" || phase === "expired") &&
    actions.config_validate.availability === "immediate" && configActionCanRun(actions.config_push);
}

export function explanation(phase: Phase, reason?: string | null) {
  switch (phase) {
    case "queued": return reason;
    case "pending_ack":
    case "pending_delivery":
    case "rejected": return configLifecycleCopy(phase)?.message;
    case "unknown": return "The hub cannot confirm the result. Keep the last confirmed values until fresh evidence arrives.";
    case "expired": return "The command expired without confirmation. The last confirmed values are shown.";
    case "superseded": return "A newer change replaced this request. Its result is unavailable.";
    case "historical": return "The hub is disconnected. Values and requests are last known.";
    case "unavailable": return "The hub has no current configuration evidence for this node.";
    default: return null;
  }
}
