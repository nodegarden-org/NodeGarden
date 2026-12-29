/**
 * Submitted configuration versus edited draft (P3-R2). Pure.
 *
 * A configuration's identity is its COMPLETE content as the hub receives
 * it: node, the physical-device request with every operational setting
 * (reading intervals included), the fingerprint of the plan it was
 * reviewed against, and the camera block. A plan fingerprint alone is not
 * this identity: it covers wiring, not intervals or camera settings, so an
 * interval change keeps the plan and its wiring review but is a different
 * configuration. Name, Garden and System are node metadata, saved apart
 * from the configuration, and are not part of it.
 *
 * The hub stamps each attempt with the identity it was created from, so a
 * recovered attempt (409 config_pending, a reconciled lost answer) carries
 * the configuration it really applies, not the one the page assumed.
 *
 * Review decides from three facts only: the attempt this draft is
 * associated with, that attempt's current outcome, and whether the
 * draft's configuration is still the one that attempt applies.
 */
import type { OperationRead } from "../fixtures/apply";
import type { ConfigSubmission, HubState, SubmitResult } from "../hub";
import { SENSOR_INTERVAL_DEFAULT, type Draft } from "../session";
import { isTerminalView, newAttemptAllowed, type ApplyView } from "./apply";
import { currentPlan, resolutionOf } from "./guard";
import { physicalSummary, plannerRequest } from "./resolve";

export type ConfigContent = Omit<ConfigSubmission, "requestKey">;

/** Stable JSON: object keys sorted, so equal content always gives one identity. */
export function canonical(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(canonical).join(",")}]`;
  if (v && typeof v === "object") {
    return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canonical((v as Record<string, unknown>)[k])}`).join(",")}}`;
  }
  return JSON.stringify(v ?? null);
}

/** The identity of one configuration: everything the hub applies, nothing else. */
export function configIdentity(c: Pick<ConfigSubmission, "nodeId" | "sensors" | "camera" | "edit">): string {
  const sensors = c.sensors
    ? { fingerprint: c.sensors.expectedFingerprint, request: [...c.sensors.request].sort((a, b) => a.instance_key.localeCompare(b.instance_key)) }
    : null;
  return canonical(c.edit ? [c.nodeId, sensors, c.camera, c.edit] : [c.nodeId, sensors, c.camera]);
}

/** The configuration this draft would send now, or null while Review isn't ready for it. */
export function draftContent(draft: Draft, state: HubState): ConfigContent | null {
  if (!draft.nodeId || !draft.gardenId) return null;
  const metadata = { name: draft.name.trim(), gardenId: draft.gardenId, systemId: draft.systemId };
  if (draft.intent === "camera") return { nodeId: draft.nodeId, metadata, sensors: null, camera: draft.camera };
  if (draft.intent !== "sensors") return null;
  const plan = currentPlan(draft, state);
  if (!plan) return null;
  const resolution = resolutionOf(draft, state);
  const interval = (key: string) => draft.intervals[key] ?? SENSOR_INTERVAL_DEFAULT;
  return {
    nodeId: draft.nodeId,
    metadata,
    ...(draft.edit && { edit: draft.edit }),
    sensors: {
      request: plannerRequest(resolution, draft.intervals, SENSOR_INTERVAL_DEFAULT),
      expectedFingerprint: plan.plan.plan_fingerprint,
      intervals: Object.fromEntries(physicalSummary(resolution).map((s) => [s.key, interval(s.key)])),
    },
    camera: null,
  };
}

/**
 * The attempt a submission leaves this draft associated with: the one it
 * created, the one the hub said was already running (409 config_pending),
 * or, when the answer was lost, the request key to reconcile. Answers that
 * created no attempt keep the earlier association.
 */
export function associate(prior: Draft["submission"], requestKey: string, result: SubmitResult): Draft["submission"] {
  if (result.status === 201) return { key: requestKey, commandId: result.attempt.commandId };
  if (result.status === 409 && result.error === "config_pending") return { key: requestKey, commandId: result.active.commandId };
  if (result.status === "network_error") return { key: requestKey, commandId: null };
  return prior;
}

export type SubmissionGate =
  /** Nothing sent from this draft yet. */
  | { kind: "start" }
  /** The answer to the last request was lost: check with the hub before anything is sent. */
  | { kind: "reconcile" }
  /** The associated attempt may still be running: never a second one. `edited`: the draft changed meanwhile. */
  | { kind: "in_progress"; edited: boolean }
  /** The draft is the configuration that attempt applied, and its outcome is final: show it, send nothing. */
  | { kind: "done" }
  /** An explicit new submission is allowed: the draft was edited, or the outcome invites another try. */
  | { kind: "again"; edited: boolean };

/**
 * What Review may offer. `prior` is the draft's associated attempt;
 * `applied` the configuration identity the HUB recorded for that attempt
 * (never the page's assumption); `view` its outcome read from the hub
 * now; `draftKey` the identity of what the draft would send now (null
 * while it can't send).
 */
export function submissionGate(prior: Draft["submission"], applied: string | null, view: ApplyView | null, draftKey: string | null): SubmissionGate {
  if (!prior) return { kind: "start" };
  if (!prior.commandId) return { kind: "reconcile" };
  const edited = draftKey !== null && applied !== null && draftKey !== applied;
  if (!view || !isTerminalView(view)) return { kind: "in_progress", edited };
  // A firmware that can't take the command can't take an edited one either.
  if (edited && view.kind !== "unsupported") return { kind: "again", edited: true };
  if (newAttemptAllowed(view)) return { kind: "again", edited: false };
  return { kind: "done" };
}

/**
 * What the node actually runs, from the hub's current read: its applied
 * revision in its current registration. A finished attempt is not an
 * applied one (a rejected first setup leaves nothing applied). Null when
 * the hub can't say.
 */
export type AppliedState = { kind: "none" } | { kind: "this"; version: number } | { kind: "other"; version: number };

export function appliedState(attempt: { configVersion: number; generation: number }, read: OperationRead | null): AppliedState | null {
  if (!read || read.reach !== "ok") return null;
  const v = read.config.applied_version;
  if (v === null) return { kind: "none" };
  return v === attempt.configVersion && read.node.registration_generation === attempt.generation ? { kind: "this", version: v } : { kind: "other", version: v };
}

/** One sentence about the node's applied configuration, from that evidence only. */
export function appliedCopy(applied: AppliedState | null): string {
  if (!applied) return "Your hub can't say right now which configuration your node runs.";
  if (applied.kind === "none") return "Nothing is applied on your node yet: the earlier attempt finished without being applied.";
  if (applied.kind === "this") return `Your node runs the earlier configuration (revision ${applied.version}).`;
  return `Your node runs configuration revision ${applied.version}, not the one the earlier attempt sent.`;
}
