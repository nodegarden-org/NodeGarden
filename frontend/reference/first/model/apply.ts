/**
 * Unified Living Apply (UX W09C.12–14, DS-M02). Pure.
 *
 * One attempt is `commandId + configVersion + registration generation`.
 * Every view is derived from hub truth about THAT attempt; nothing is
 * inferred from the HTTP request that started it. The normal technical
 * phases (preparing, sending, waiting) are one visible state; they stay
 * available under Technical details.
 *
 * Reference reconciliation of a source-supported discrepancy (O08): the
 * production `applyModel.ts` maps every `superseded` command to "This
 * setup was replaced". The hub's `confirm_config_observed` supersedes an
 * in-flight command with `confirmed_by_node` after it recorded THIS
 * version as applied from the node's own report (`traffic_observed`).
 * Here, applied-revision proof for the attempt wins over the command's
 * delivery status, and the confirmation path is named as it happened:
 * no ACK is manufactured. Backend behaviour is unchanged.
 *
 * Current state and history stay apart: a read is evidence about an
 * attempt only when it carries that attempt's command, revision and
 * registration generation, and only the node's CURRENT registration and
 * applied revision can make an attempt successful.
 */
import type { OperationRead } from "../fixtures/apply";

export type ApplyAttempt = { commandId: string; configVersion: number; generation: number };

export type LocalOutcome =
  | { kind: "plan_changed" }
  | { kind: "failed_before_command"; message: string }
  /** The submission response was lost and no attempt has been reconciled yet. */
  | { kind: "ambiguous_submission" };

export type ApplyView =
  /** Preparing/sending/waiting: one calm state. `persistent` once a command is known to exist. */
  | { kind: "working"; phase: "preparing" | "sending" | "waiting"; persistent: boolean }
  /** The hub retries delivery itself. No competing manual retry. */
  | { kind: "retrying"; attempts: number }
  /** Outcome not knowable now. Never success, never failure. */
  | { kind: "unknown"; why: "hub_unreachable" | "ambiguous_submission" | "stale_cache" | "mismatched_evidence" }
  | { kind: "succeeded"; confirmation: "cmd_ack" | "traffic_observed" }
  | { kind: "rejected"; reason: string | null }
  | { kind: "expired" }
  | { kind: "unsupported" }
  /** A different, newer revision is current. `landed`: this one was applied earlier (history, not current state). */
  | { kind: "superseded"; landed: boolean }
  | { kind: "generation_changed"; generation: number }
  | { kind: "plan_changed" }
  | { kind: "failed_before_command"; message: string };

export const TERMINAL_VIEWS = new Set<ApplyView["kind"]>([
  "succeeded", "rejected", "expired", "unsupported", "superseded", "generation_changed", "plan_changed", "failed_before_command",
]);

/**
 * The read is evidence about THIS attempt only when the command it carries
 * is this attempt's command, revision and registration generation.
 */
export function readBelongsTo(attempt: ApplyAttempt, read: Extract<OperationRead, { reach: "ok" }>): boolean {
  const c = read.command;
  return !!c && c.command_id === attempt.commandId && c.config_version === attempt.configVersion && c.generation === attempt.generation;
}

export function applyView(input: {
  attempt: ApplyAttempt | null;
  read: OperationRead | null;
  local?: LocalOutcome | null;
  /** The read is a cached one from before a reload, not yet refreshed. */
  stale?: boolean;
}): ApplyView {
  const { attempt, read, local, stale } = input;
  if (local?.kind === "plan_changed") return { kind: "plan_changed" };
  if (local?.kind === "failed_before_command") return { kind: "failed_before_command", message: local.message };
  if (local?.kind === "ambiguous_submission") return { kind: "unknown", why: "ambiguous_submission" };
  if (!attempt) return { kind: "working", phase: "preparing", persistent: false };
  if (!read) return { kind: "working", phase: "preparing", persistent: true };
  if (read.reach !== "ok") return { kind: "unknown", why: "hub_unreachable" };
  if (stale) return { kind: "unknown", why: "stale_cache" };

  // The node's CURRENT registration decides; an operation of an older one
  // is history and never current provisioning proof.
  if (read.node.registration_generation !== attempt.generation || read.config.generation_id !== attempt.generation) {
    return { kind: "generation_changed", generation: read.node.registration_generation };
  }
  // A command record for another command, revision or generation is not
  // evidence about this attempt: neither success nor failure.
  if (!readBelongsTo(attempt, read)) return { kind: "unknown", why: "mismatched_evidence" };
  const c = read.command!;

  // Applied-revision proof for THIS attempt, with a qualifying confirmation:
  // the node's ACK of this command, or its own report of the running
  // revision. Anything else is not confirmation, and no ACK is assumed.
  const appliedThis = read.config.applied_version === attempt.configVersion && read.node.provisioning_state === "provisioned";
  if (appliedThis && read.config.confirmation_source === "traffic_observed") return { kind: "succeeded", confirmation: "traffic_observed" };
  if (appliedThis && read.config.confirmation_source === "cmd_ack" && c.ack_status === "applied") return { kind: "succeeded", confirmation: "cmd_ack" };

  const newer = read.config.desired_version > attempt.configVersion;
  switch (c.delivery_status) {
    case "completed":
      if (c.ack_status === "rejected") return { kind: "rejected", reason: c.ack_reason };
      // Applied once, but a newer revision is current now: history, not success.
      if (c.ack_status === "applied" && newer) return { kind: "superseded", landed: true };
      return { kind: "working", phase: "waiting", persistent: true };
    case "failed":
      if (c.failure_reason === "firmware_not_supported") return { kind: "unsupported" };
      return { kind: "rejected", reason: c.ack_reason ?? c.failure_reason };
    case "expired":
      return { kind: "expired" };
    case "superseded":
      // Superseded by a DIFFERENT newer revision is a real replacement; a
      // node confirmation not yet visible as applied is still waiting.
      return newer ? { kind: "superseded", landed: false } : { kind: "working", phase: "waiting", persistent: true };
    case "sent":
      return { kind: "working", phase: "waiting", persistent: true };
    case "pending":
      return c.delivery_attempts > 0 || c.failure_reason === "ack_timeout"
        ? { kind: "retrying", attempts: c.delivery_attempts }
        : { kind: "working", phase: "sending", persistent: true };
    default:
      return { kind: "working", phase: "sending", persistent: true };
  }
}

export const isTerminalView = (v: ApplyView) => TERMINAL_VIEWS.has(v.kind);

/** May a NEW attempt be started from this view (after the stated correction)? Never while one may be running. */
export function newAttemptAllowed(v: ApplyView): boolean {
  return v.kind === "rejected" || v.kind === "expired" || v.kind === "failed_before_command" || v.kind === "generation_changed" || v.kind === "plan_changed";
}

export type ApplyCopy = { headline: string; body: string; aura: "working" | "confirmed" | "unknown" | "none" };

export function applyCopy(v: ApplyView, ctx: { nodeName: string; gardenName: string }): ApplyCopy {
  // Owner revision P3-OE7: one headline and one short sentence per state;
  // status, guidance and actions are in ./living.ts.
  switch (v.kind) {
    case "working":
      return {
        headline: "Bringing your node to life.",
        body: v.persistent ? "We're getting your node ready." : `We're getting the setup for ${ctx.nodeName} ready.`,
        aura: "working",
      };
    case "retrying":
      return { headline: "Taking a little longer.", body: "Your node hasn't responded yet.", aura: "working" };
    case "unknown":
      return {
        headline: "Let's check on your node.",
        body: v.why === "hub_unreachable"
          ? "Your hub isn't reachable from this page, so we can't see how your setup is going."
          : v.why === "stale_cache"
            ? "This page reloaded, so what it saw last may be out of date. We're asking your hub."
            : v.why === "mismatched_evidence"
              ? "Your hub's answer belongs to a different setup. We're checking again for this one."
              : "The answer to your setup request got lost. We're asking your hub whether it started.",
        aura: "unknown",
      };
    case "succeeded":
      return { headline: "You did it.", body: `${ctx.nodeName} is set up in ${ctx.gardenName}.`, aura: "confirmed" };
    case "rejected":
      return { headline: "Let's get this sorted.", body: "Your node couldn't apply these settings.", aura: "none" };
    case "expired":
      return { headline: "Your node didn't answer.", body: "Your hub tried for as long as this setup was valid.", aura: "none" };
    case "unsupported":
      return { headline: "This node needs a firmware update.", body: "Its firmware can't take this setup.", aura: "none" };
    case "superseded":
      return v.landed
        ? { headline: "A newer setup took over.", body: "This setup reached your node earlier, but a newer one is current now.", aura: "none" }
        : { headline: "A newer setup took over.", body: "A different, newer setup was sent before this one arrived.", aura: "none" };
    case "generation_changed":
      return { headline: "Your node started over.", body: "It registered again, for example after a reflash.", aura: "none" };
    case "plan_changed":
      return { headline: "Your wiring plan changed.", body: "Your hub recalculated the wiring after your review. Nothing was sent.", aura: "none" };
    case "failed_before_command":
      return { headline: "Let's get this sorted.", body: "Your hub couldn't accept these settings.", aura: "none" };
  }
}

/** Technical phase names, preserved under Technical details. */
export function technicalPhase(v: ApplyView): string {
  switch (v.kind) {
    case "working": return v.phase;
    case "retrying": return `retrying (delivery attempts: ${v.attempts})`;
    case "unknown": return `unknown (${v.why})`;
    case "succeeded": return `succeeded (${v.confirmation === "traffic_observed" ? "confirmed by the node's report of its applied configuration; no ACK received" : "confirmed by the node's ACK"})`;
    default: return v.kind;
  }
}
