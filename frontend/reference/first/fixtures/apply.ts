/**
 * FIXTURE ADAPTER — configuration operation and applied-revision evidence
 * (UX W09C.12–14, DS-M02).
 *
 * Shapes follow the hub's backend truth (ONBOARDING_ALPHA_CONTRACT.md §7):
 *
 *   node_commands.delivery_status   pending → sent → completed | failed | expired | superseded
 *   node_config_state.sync_status   pending_delivery → pending_ack → in_sync | rejected
 *   nodes.provisioning_state        discovered → onboarding → provisioned
 *
 * Each scenario is an authored script: what `POST /config` answers, then
 * the sequence of reads about that one attempt. The hub's automatic retry
 * (30 s ack deadline, 5/15/30/60/300 s backoff, 7-day TTL) is represented
 * by its recorded effects only; nothing here is a progress promise.
 * Nothing is sent to a node.
 */

export type DeliveryStatus = "pending" | "sent" | "completed" | "failed" | "expired" | "superseded";

export type CommandRead = {
  command_id: string;
  config_version: number;
  /** Registration generation the command belongs to. */
  generation: number;
  delivery_status: DeliveryStatus;
  ack_status: "applied" | "rejected" | null;
  ack_reason: string | null;
  failure_reason: string | null;
  delivery_attempts: number;
};

export type ConfigStateRead = {
  generation_id: number;
  desired_version: number;
  applied_version: number | null;
  sync_status: "pending_delivery" | "pending_ack" | "in_sync" | "rejected";
  /** How the applied version was confirmed: an ACK, or the node's own report of what it runs. */
  confirmation_source: "cmd_ack" | "traffic_observed" | null;
};

export type NodeRead = {
  provisioning_state: "discovered" | "onboarding" | "provisioned";
  registration_generation: number;
};

/**
 * One read about one attempt. `command: null` is a 404 for this generation.
 * The fixture hub composes it from the attempt's own command record and
 * the node's CURRENT registration and configuration state.
 */
export type OperationRead =
  | { reach: "ok"; command: CommandRead | null; config: ConfigStateRead; node: NodeRead }
  | { reach: "unreachable" };

export type SubmitAnswer =
  /** 201: a persistent command exists. Not success. */
  | { kind: "created" }
  /** 409 wiring_plan_changed: no revision, no command. */
  | { kind: "plan_changed" }
  /** 409 config_pending: an attempt for this node is already active. */
  | { kind: "config_pending" }
  /** The response never arrived; the hub did create the command. */
  | { kind: "response_lost" }
  /** Refused before any command existed (validation). */
  | { kind: "failed_before_command"; status: 422; message: string };

export type ApplyScenario = {
  id: string;
  label: string;
  submit: SubmitAnswer;
  /** Reads after submission (or after reconciliation), one per poll. The last repeats. */
  reads: ReadonlyArray<ReadStep>;
  /** For reload: the read a browser cache still holds from before. */
  cachedBeforeReload?: ReadStep;
};

/** Compact authoring of one read, expanded against the attempt by `expandRead`. */
export type ReadStep =
  | { unreachable: true }
  | {
      delivery: DeliveryStatus | "gone";
      attempts?: number;
      ack?: "applied" | "rejected";
      ackReason?: string;
      failure?: string;
      applied?: "this" | "none" | "newer";
      desired?: "this" | "newer";
      source?: "cmd_ack" | "traffic_observed";
      provisioned?: boolean;
      /** The node re-registered: a newer generation. */
      generationMoved?: boolean;
    };

const sent: ReadStep = { delivery: "sent", attempts: 1 };
const done: ReadStep = { delivery: "completed", attempts: 1, ack: "applied", applied: "this", source: "cmd_ack", provisioned: true };

export const APPLY_SCENARIOS: readonly ApplyScenario[] = [
  { id: "immediate", label: "Immediate confirmed success", submit: { kind: "created" }, reads: [done] },
  { id: "delayed", label: "Delayed confirmation", submit: { kind: "created" }, reads: [{ delivery: "pending", attempts: 0 }, sent, sent, sent, done] },
  {
    id: "auto_retry",
    label: "Automatic retry, then confirmed",
    submit: { kind: "created" },
    reads: [sent, { delivery: "pending", attempts: 1, failure: "ack_timeout" }, { delivery: "pending", attempts: 2, failure: "ack_timeout" }, { delivery: "sent", attempts: 3 }, { ...done, attempts: 3 }],
  },
  {
    id: "rejected",
    label: "Rejected by the node",
    submit: { kind: "created" },
    reads: [sent, { delivery: "failed", attempts: 1, ack: "rejected", ackReason: "sensor_init_failed: air_bme280_compatible#1" }],
  },
  {
    id: "expired",
    label: "Expired without acknowledgement",
    submit: { kind: "created" },
    reads: [sent, { delivery: "pending", attempts: 5, failure: "ack_timeout" }, { delivery: "expired", attempts: 6, failure: "ttl_expired" }],
  },
  { id: "plan_changed", label: "Wiring plan changed before Apply (409)", submit: { kind: "plan_changed" }, reads: [] },
  {
    id: "unsupported",
    label: "Firmware can't take this configuration",
    submit: { kind: "created" },
    reads: [sent, { delivery: "failed", attempts: 1, failure: "firmware_not_supported" }],
  },
  {
    id: "superseded",
    label: "Superseded by a different newer revision",
    submit: { kind: "created" },
    reads: [sent, { delivery: "superseded", attempts: 1, desired: "newer", applied: "none" }],
  },
  {
    id: "lost_ack_observed",
    label: "Lost ACK, then confirmed by the node's own report",
    submit: { kind: "created" },
    reads: [
      sent,
      { delivery: "pending", attempts: 1, failure: "ack_timeout" },
      { delivery: "superseded", attempts: 1, failure: "confirmed_by_node", applied: "this", source: "traffic_observed", provisioned: true },
    ],
  },
  {
    id: "generation_changed",
    label: "Node re-registered (generation changed)",
    submit: { kind: "created" },
    reads: [sent, { delivery: "gone", generationMoved: true }],
  },
  {
    id: "response_lost",
    label: "HTTP response lost, attempt reconciled",
    submit: { kind: "response_lost" },
    reads: [sent, sent, done],
  },
  {
    id: "config_pending",
    label: "Second submission answered 409 config_pending",
    submit: { kind: "config_pending" },
    reads: [sent, done],
  },
  {
    id: "hub_disconnect",
    label: "Hub disconnects, then reconnects",
    submit: { kind: "created" },
    reads: [sent, { unreachable: true }, { unreachable: true }, sent, done],
  },
  {
    id: "leave_resume",
    label: "Leave and resume a running operation",
    submit: { kind: "created" },
    reads: [sent, sent, { delivery: "pending", attempts: 1, failure: "ack_timeout" }, sent, sent, done],
  },
  {
    id: "reload_stale",
    label: "Reload with stale cached evidence",
    submit: { kind: "created" },
    reads: [sent, sent, sent, done],
    cachedBeforeReload: sent,
  },
  {
    id: "failed_before_command",
    label: "Refused before any command existed",
    submit: { kind: "failed_before_command", status: 422, message: "intervals.soil_capacitive_v12_compatible#1: Minimum 5s (wired)" },
    reads: [],
  },
];

export const applyScenario = (id: string | null | undefined) => APPLY_SCENARIOS.find((s) => s.id === id) ?? APPLY_SCENARIOS[0];

/** Expands an authored step into the full read for one attempt. */
export function expandRead(step: ReadStep, attempt: { commandId: string; configVersion: number; generation: number }): OperationRead {
  if ("unreachable" in step) return { reach: "unreachable" };
  const generation = step.generationMoved ? attempt.generation + 1 : attempt.generation;
  const applied = step.applied === "this" ? attempt.configVersion : null;
  const desired = step.desired === "newer" ? attempt.configVersion + 1 : attempt.configVersion;
  const command: CommandRead | null = step.delivery === "gone" ? null : {
    command_id: attempt.commandId,
    config_version: attempt.configVersion,
    generation: attempt.generation,
    delivery_status: step.delivery,
    ack_status: step.ack ?? null,
    ack_reason: step.ackReason ?? null,
    failure_reason: step.failure ?? null,
    delivery_attempts: step.attempts ?? 0,
  };
  return {
    reach: "ok",
    command,
    config: {
      generation_id: generation,
      desired_version: desired,
      applied_version: applied,
      sync_status: applied === desired ? "in_sync" : step.ack === "rejected" ? "rejected" : step.delivery === "sent" ? "pending_ack" : "pending_delivery",
      // Only what the script records: a missing source is never read as an ACK.
      confirmation_source: applied ? step.source ?? null : null,
    },
    node: { provisioning_state: step.provisioned ? "provisioned" : "onboarding", registration_generation: generation },
  };
}
