/**
 * The one place that decides what Apply is doing right now.
 *
 * Onboarding used to answer this with a boolean. `setFinishRequested(true)`
 * ran the moment `POST /config` returned 201, and the screen it produced —
 * "Finishing setup..." — had exactly one way out: a first-reading handoff that
 * only armed for a garden that happened to be dormant when the user picked it.
 * A rejected config never reached it. An expired one never reached it. A
 * perfectly successful setup into a garden that already had a node reporting
 * never reached it either. The spinner simply stayed.
 *
 * The lesson is not "that condition was wrong". It is that HTTP acceptance and
 * node acceptance are different facts, and a UI holding only the first one has
 * nothing to resolve the screen with. So nothing here is inferred from the
 * request that started the operation:
 *
 *     Hub truth  ->  refresh  ->  presentation
 *
 * This module may translate backend states into product language. It may not
 * invent operational state, and it may not decide an operation succeeded from
 * anything other than the hub saying so about THIS attempt.
 *
 * Bound to one attempt
 * --------------------
 * Every phase is derived against the `ApplyAttempt` the user actually started
 * — a command id and the config version it carries. A node that was already
 * provisioned by an earlier revision is not evidence about this one, which is
 * the whole reason `succeeded` checks the applied version rather than reading
 * `provisioning_state` on its own.
 */

import type { NodeCommand } from "../../api/commands";
import type { NodeConfigStateFull } from "../../api/nodes";
import type { WiringPlan } from "../../api/wiringPlan";

/**
 * What this apply created, and the only thing about it worth remembering
 * locally. It lives in the URL so a refresh reconstructs the operation from
 * the hub instead of losing it — see `OnboardingWizard`.
 */
export type ApplyAttempt = {
  requestId?: string;
  commandId: string;
  configVersion: number;
};

/**
 * How far the operation has got. Ordered as the user experiences it, not as
 * the database enumerates it.
 *
 * `retrying` is deliberately distinct from `sending`: the hub retries config
 * delivery by itself, on a backoff, for as long as the command lives. Telling
 * the user it is still trying is honest; offering them a Retry button that
 * would race the hub's own attempt is not.
 */
export type ApplyPhase =
  /** The request that creates the command is in flight. No hub truth yet. */
  | { kind: "preparing" }
  /** A command exists and is queued for the node. */
  | { kind: "sending" }
  /** Delivered; the node has not answered yet. */
  | { kind: "waiting" }
  /** Delivered, unanswered, and the hub is trying again on its own. */
  | { kind: "retrying"; attempts: number }
  /** The node applied this exact revision. */
  | { kind: "succeeded" }
  /** The node answered and refused. */
  | { kind: "rejected"; reason: string | null }
  /** The command outlived its window without ever being acknowledged. */
  | { kind: "expired" }
  /** The node's firmware has no config command at all. */
  | { kind: "unsupported" }
  /** A newer config replaced this one before it landed. */
  | { kind: "superseded" }
  /**
   * The hub no longer has this command for this node's current registration.
   *
   * Commands are generation-scoped, so a node that reassociated mid-setup —
   * reflashed, or announcing itself fresh — makes the attempt unreadable
   * rather than failed. It must resolve to something the user can act on:
   * waiting forever on a command the hub will never answer about is the same
   * dead spinner in a new costume.
   */
  | { kind: "attempt_gone" }
  /** The plan changed between review and apply; nothing was sent. */
  | { kind: "plan_changed"; plan: WiringPlan | null }
  /** The attempt never produced a command. Nothing is running. */
  | { kind: "failed"; message: string };

export const TERMINAL_APPLY_KINDS = [
  "succeeded",
  "rejected",
  "expired",
  "unsupported",
  "superseded",
  "plan_changed",
  "attempt_gone",
  "failed",
] as const;

export type TerminalApplyKind = (typeof TERMINAL_APPLY_KINDS)[number];

const TERMINAL_SET: ReadonlySet<string> = new Set(TERMINAL_APPLY_KINDS);

/** Whether the hub has stopped working on this attempt. */
export function isTerminal(phase: ApplyPhase): boolean {
  return TERMINAL_SET.has(phase.kind);
}

/**
 * Whether the operation is still the hub's to finish.
 *
 * This is what "you can leave, setup continues" is allowed to claim, and what
 * stops the wizard letting the user edit the form underneath a live command.
 */
export function isRunning(phase: ApplyPhase): boolean {
  return !isTerminal(phase);
}

/** Whether a user-triggered retry may exist without racing the hub. */
export function retryAllowed(phase: ApplyPhase): boolean {
  return phase.kind === "rejected"
    || phase.kind === "expired"
    || phase.kind === "unsupported"
    || phase.kind === "attempt_gone"
    || phase.kind === "failed";
}

type Inputs = {
  attempt: ApplyAttempt | null;
  command: NodeCommand | null | undefined;
  configState: NodeConfigStateFull | null | undefined;
  provisioningState: string | null | undefined;
  /** A terminal client-side outcome: the push never produced a command. */
  localFailure?: Extract<
    ApplyPhase,
    { kind: "failed" } | { kind: "plan_changed" }
  > | null;
  /**
   * The hub answered 404 for this command. Commands are generation-scoped, so
   * this means the attempt belongs to a registration the node has moved on
   * from — not that the read failed.
   */
  attemptGone?: boolean;
};

/**
 * The current phase, derived from hub truth about one attempt.
 *
 * Order matters. A local failure is checked first because it means no command
 * was ever created — there is no hub truth to consult and nothing is running.
 */
export function applyPhase({
  attempt,
  command,
  configState,
  provisioningState,
  localFailure,
  attemptGone,
}: Inputs): ApplyPhase {
  if (localFailure) return localFailure;
  if (!attempt) return { kind: "preparing" };
  if (attemptGone) return { kind: "attempt_gone" };
  // The command id is known but the hub has not answered about it yet. This is
  // still `preparing` rather than an error: a slow or momentarily failing read
  // is not evidence that the operation went wrong.
  if (!command) return { kind: "preparing" };

  switch (command.delivery_status) {
    case "completed":
      return applied(attempt, command, configState, provisioningState);
    case "failed":
      if (command.failure_reason === "firmware_not_supported") {
        return { kind: "unsupported" };
      }
      return {
        kind: "rejected",
        reason: command.ack_reason ?? command.failure_reason ?? null,
      };
    case "expired":
      return { kind: "expired" };
    case "superseded":
      return { kind: "superseded" };
    case "sent":
      return { kind: "waiting" };
    case "pending":
      // The hub moves a command back to `pending` when an ack does not arrive
      // in time, and schedules the next attempt itself. `delivery_attempts`
      // counts what has already gone out, so anything above zero is a retry
      // rather than a first send.
      return command.delivery_attempts > 0
        || command.failure_reason === "ack_timeout"
        ? { kind: "retrying", attempts: command.delivery_attempts }
        : { kind: "sending" };
    default:
      return { kind: "sending" };
  }
}

/**
 * A completed command is not automatically a successful setup.
 *
 * The command completing says the node answered. What makes it success is that
 * the config state now records THIS revision as applied. Reading
 * `provisioning_state` alone would let an earlier successful setup vouch for a
 * later failed one — the node is still provisioned from before, and the
 * screen would congratulate the user on a config the node never took.
 */
function applied(
  attempt: ApplyAttempt,
  command: NodeCommand,
  configState: NodeConfigStateFull | null | undefined,
  provisioningState: string | null | undefined,
): ApplyPhase {
  if (command.ack_status === "rejected") {
    return { kind: "rejected", reason: command.ack_reason ?? null };
  }
  if (configState?.applied_version !== attempt.configVersion) {
    // Acked, but the config state has not caught up in this response yet. The
    // two are written in one transaction hub-side, so this is a read ordering
    // gap and not a failure; keep waiting rather than claiming either outcome.
    return { kind: "waiting" };
  }
  if (provisioningState !== "provisioned") {
    // The node applied the config but has not been promoted. The remaining
    // precondition is a garden assignment, which onboarding always makes — so
    // this is a moment in time, not a resting state.
    return { kind: "waiting" };
  }
  return { kind: "succeeded" };
}

// ---------------------------------------------------------------------------
// Presentation
// ---------------------------------------------------------------------------

/**
 * What the user is told, per phase.
 *
 * Backend enums never appear as primary copy. They remain available under
 * details, because "the node rejected it" without the reason is a dead end for
 * anyone who could actually act on it.
 */
export type ApplyPresentation = {
  title: string;
  body: string;
  /** True while the hub is still working — drives the busy indicator. */
  busy: boolean;
  /** Terminal and not success: the setup did not happen. */
  failed: boolean;
  /** The raw lifecycle fact, for the optional details disclosure. */
  detail: string | null;
};

export function applyPresentation(
  phase: ApplyPhase,
  elapsedMs: number = 0,
): ApplyPresentation {
  switch (phase.kind) {
    case "preparing":
      return {
        title: "Preparing setup…",
        body: "NodeGarden is putting your node's configuration together.",
        busy: true,
        failed: false,
        detail: null,
      };
    case "sending":
      return {
        title: "Sending configuration to your Node…",
        body: patient(
          elapsedMs,
          "The Hub is passing the settings to your node.",
        ),
        busy: true,
        failed: false,
        detail: "Config command queued for delivery.",
      };
    case "waiting":
      return {
        title: "Waiting for the Node to confirm…",
        body: patient(
          elapsedMs,
          "Your node has the configuration and is applying it.",
        ),
        busy: true,
        failed: false,
        detail: "Config command delivered; awaiting acknowledgement.",
      };
    case "retrying":
      return {
        title: "Still trying to reach your Node…",
        body:
          "Your node has not answered yet, so the Hub is trying again. "
          + "This is normal if the node is busy or briefly offline — you do "
          + "not need to do anything.",
        busy: true,
        failed: false,
        detail: `No acknowledgement yet. Delivery attempts: ${phase.attempts}.`,
      };
    case "succeeded":
      return {
        title: "Setup complete",
        body:
          "Your node has accepted its configuration. Wire the sensors as "
          + "shown if you have not already — readings appear on the "
          + "dashboard once the node reports.",
        busy: false,
        failed: false,
        detail: "Config acknowledged as applied; node provisioned.",
      };
    case "rejected":
      return {
        title: "Your Node could not use this setup",
        body:
          "The node received the configuration and turned it down, so "
          + "nothing was changed. Check your answers and try again.",
        busy: false,
        failed: true,
        detail: phase.reason
          ? `Node rejected the config: ${phase.reason}`
          : "Node rejected the config without giving a reason.",
      };
    case "expired":
      return {
        title: "The Hub couldn't finish setup with this Node",
        body:
          "The configuration was never confirmed. Make sure the node is "
          + "powered on and connected to your network, then try again.",
        busy: false,
        failed: true,
        detail: "Config command expired before it was acknowledged.",
      };
    case "unsupported":
      return {
        title: "This Node's firmware can't be set up here",
        body:
          "The node did not recognise the configuration command. It is "
          + "probably running firmware from before guided setup — reflash it "
          + "and it will appear here again.",
        busy: false,
        failed: true,
        detail: "Command rejected as unsupported by the node's firmware.",
      };
    case "superseded":
      return {
        title: "This setup was replaced",
        body:
          "A newer configuration for this node took over before this one "
          + "finished. Review the current setup to see what it has.",
        busy: false,
        failed: true,
        detail: "Config command superseded by a later revision.",
      };
    case "attempt_gone":
      return {
        title: "This Node started over",
        body:
          "The node announced itself as new while it was being set up, so "
          + "this setup no longer applies to it. Nothing was left half-done — "
          + "start again and it will pick up from a clean state.",
        busy: false,
        failed: true,
        detail:
          "The config command belongs to a previous registration generation.",
      };
    case "plan_changed":
      return {
        title: "Your wiring plan changed",
        body:
          "Something about this node changed while you were setting it up, "
          + "so the connections are no longer the ones you were shown. "
          + "Nothing was sent — review the updated wiring before continuing.",
        busy: false,
        failed: true,
        detail: "Apply recomputed a different wiring plan; no config created.",
      };
    case "failed":
      return {
        title: "Setup could not be started",
        body:
          "NodeGarden could not send the configuration. Nothing was changed "
          + "on your node.",
        busy: false,
        failed: true,
        detail: phase.message,
      };
  }
}

/**
 * Pending is not failure — but silence past a certain point reads as one.
 *
 * There is no progress percentage anywhere here on purpose. The hub reports
 * states, not fractions, and a bar moving to 62% for no reason is a claim
 * about how much is left that nobody can honour.
 */
const PATIENCE_MS = 15_000;

function patient(elapsedMs: number, base: string): string {
  if (elapsedMs < PATIENCE_MS) return base;
  return (
    `${base} This can take a moment — the Hub keeps going until the node `
    + "answers, and you can leave this page safely."
  );
}
