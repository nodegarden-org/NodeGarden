/**
 * The Living Update of one node (UX W08.2, handoff §5 operation table):
 * the hub's OTA operation in the OperationStage composition (D-3).
 *
 * Tone, symbol, words and whether recovery may be offered come from the
 * operation's `state` / `state_class` / `installation_outcome` alone
 * (otaPresentation.ts `operationPhase`) and from the node's read-model
 * entry (`operationRecovery`). Success only from `succeeded`, with the identity
 * the node reports; an unknown outcome stays unknown and offers no retry;
 * a hub that does not answer shows the last answer as historical, never
 * as a failure or a success. Nothing here times, counts or estimates.
 */
import type { OtaNodeStatus, OtaOperationSummary } from "../../api/firmware";
import { firmwareLabel, operationRecovery, presentOperation, presentReason, type RecoveryPresentation } from "./otaPresentation";
import type { OperationSymbol, OperationTone } from "./OperationStage";
import { opPhase } from "./firmwareModel";

export type LivingOtaView =
  | "updating" | "succeeded" | "unknown" | "rolled_back" | "failed" | "declined" | "already_claim"
  | "expired" | "cancelled" | "abandoned" | "historical";

export type LivingOta = {
  view: LivingOtaView;
  tone: OperationTone;
  symbol: OperationSymbol;
  headline: string;
  lead: string;
  /** Beside the status symbol. */
  status: string;
  /** The line under the identity: target, confirmed identity or the hub's own words. */
  line: string | null;
  leaveSafe: boolean;
};

/** The hub's operation in the single-node composition. */
export function livingOta(op: OtaOperationSummary, ctx: { live: boolean; node: OtaNodeStatus | null }): LivingOta {
  const target = firmwareLabel(op.target_version, op.target_build_hash);
  const present = presentOperation(op);
  const phase = opPhase(op);
  if (!ctx.live) {
    return {
      view: "historical",
      tone: "neutral",
      symbol: "history",
      headline: "Your hub isn't answering.",
      lead: "This is the last we heard. It isn't current until your hub answers again.",
      status: `Last known: ${present.label.toLowerCase()}`,
      line: `${present.title}. Target ${target}.`,
      leaveSafe: phase === "waiting" || phase === "active",
    };
  }
  switch (phase) {
    case "waiting":
    case "active":
      // One stable composition from queued through verifying: the phase is a technical detail.
      return {
        view: "updating",
        tone: "working",
        symbol: "working",
        headline: "Updating firmware.",
        lead: "Your node restarts to install it; its readings may pause.",
        status: "Updating",
        line: `To firmware ${target}`,
        leaveSafe: true,
      };
    case "succeeded": {
      const running = ctx.node?.ota_session?.running;
      const reported = running && running.app_sha256 === op.artifact_sha256 && typeof running.fw_version === "string"
        ? firmwareLabel(running.fw_version, typeof running.fw_build_hash === "string" ? running.fw_build_hash : null)
        : null;
      return {
        view: "succeeded",
        tone: "confirmed",
        symbol: "confirmed",
        headline: "Firmware updated.",
        lead: reported ? "Your node is running the new firmware, and your hub confirmed it." : "Your hub confirmed this update.",
        status: "Confirmed by your hub",
        line: reported ? `Now running ${reported}` : `Confirmed update to ${target}`,
        leaveSafe: false,
      };
    }
    case "unknown":
      return {
        view: "unknown",
        tone: "checking",
        symbol: "checking",
        headline: "Let's check on your node.",
        lead: "We don't know yet whether the update was installed.",
        status: "Outcome unknown",
        line: `${whyUnknown(op) ?? op.explanation} Nothing is sent again until your hub knows what happened.`,
        leaveSafe: false,
      };
    case "rolled_back":
      return {
        view: "rolled_back",
        tone: "attention",
        symbol: "attention",
        headline: "Your node rolled back.",
        lead: `It didn't stay on ${op.target_version} and is running its previous firmware again.`,
        status: "Rolled back",
        line: whatHappened(op) ?? op.explanation,
        leaveSafe: false,
      };
    case "closed":
      return {
        view: "abandoned",
        tone: "neutral",
        symbol: "history",
        headline: "Update closed.",
        lead: "Your hub closed this update without an installation result.",
        status: "Closed without a result",
        line: whatHappened(op) ?? op.explanation,
        leaveSafe: false,
      };
    case "not_installed": {
      const view = op.state === "declined" && op.outcome_reason === "node_reports_already_current" ? "already_claim" : (op.state as "failed" | "declined" | "expired" | "cancelled");
      const words = NOT_INSTALLED[view];
      return {
        view,
        tone: "attention",
        symbol: "attention",
        headline: "Let's get this sorted.",
        lead: words.lead,
        status: words.status,
        line: whatHappened(op) ?? op.explanation,
        leaveSafe: false,
      };
    }
  }
}

/** The four "not installed" outcomes, told apart; none claims more than the hub recorded. */
const NOT_INSTALLED: Record<"failed" | "declined" | "already_claim" | "expired" | "cancelled", { lead: string; status: string }> = {
  failed: { lead: "The update failed, and it wasn't installed.", status: "Update failed" },
  declined: { lead: "Your node declined the update, so it wasn't installed.", status: "Declined by the node" },
  already_claim: { lead: "Your node says it already runs this firmware, so it didn't install it.", status: "Declined by the node" },
  expired: { lead: "The update was never sent: its time window ended first.", status: "Never sent" },
  cancelled: { lead: "The update was cancelled before it was sent.", status: "Cancelled" },
};

/**
 * What happened, in plain words, from the hub's recorded outcome reason
 * (OD-P42-2). Only reasons the hub records; anything else keeps the hub's
 * own explanation (null here). Never a guess about a cause.
 */
const OUTCOME_REASON: Readonly<Record<string, string>> = {
  rolled_back: "The new firmware didn't start properly, so your node went back to the firmware it ran before.",
  checksum_mismatch: "The file your node received didn't match the one your hub sent, so your node didn't install it.",
  battery_low: "Your node's battery was too low to install it safely.",
  node_reports_already_current: "Your node says it already runs this firmware. That's its own report; your hub hasn't verified it.",
  command_expired: "Your node didn't pick the update up before its time window ended.",
  firmware_not_supported: "Over-the-air updates weren't available for this node when it was due to be sent.",
  generation_replaced: "Your node was registered with your hub again while the update was open, so your hub closed it.",
};

export function whatHappened(op: OtaOperationSummary): string | null {
  return op.outcome_reason ? OUTCOME_REASON[op.outcome_reason] ?? null : null;
}

/** Why an outcome is unknown (OD-P42-3), from the hub's recorded `unknown_reason`. */
const UNKNOWN_REASON: Readonly<Record<string, string>> = {
  transport_expired_after_dispatch: "Your hub sent the update, but your node didn't answer before its time window ended, so your hub can't tell whether it was installed.",
};

export function whyUnknown(op: OtaOperationSummary): string | null {
  return op.unknown_reason ? UNKNOWN_REASON[op.unknown_reason] ?? null : null;
}

/** Why no new update can start while an outcome is unknown (the hub's rule: ota_outcome_unknown). */
export const UNKNOWN_BLOCKS = "Your hub won't start another update for this node until it knows what happened, because a second update could act on firmware nobody knows is there. It finds out when your node reports which firmware it runs, or when your node is registered with your hub again.";

/**
 * The next step genuinely available after an outcome (OD-P42-2): a new
 * update only where the hub's read model admits the node for the selected
 * firmware now; otherwise the hub's reason it can't. Recovery is offered
 * separately, only where the read model authorises it. An unknown outcome
 * and a success offer no update at all.
 */
export type NextStep =
  | { kind: "none" }
  | { kind: "new_update"; primary: boolean; target: string }
  | { kind: "not_now"; reason: string };

export function nextStep(view: LivingOtaView, admission: { selectable: boolean; reason: string | null; target: string | null }): NextStep {
  if (view === "updating" || view === "succeeded" || view === "unknown" || view === "historical") return { kind: "none" };
  if (admission.selectable && admission.target) {
    // Never sent: a new update is the natural next step. Installed and refused: it's one option among others.
    return { kind: "new_update", primary: view === "expired" || view === "cancelled", target: admission.target };
  }
  return admission.reason ? { kind: "not_now", reason: admission.reason } : { kind: "none" };
}

/**
 * Whether recovery may be offered on this page: only where the hub's read
 * model authorises it (`operationRecovery`), never while an update runs, never
 * after a success, never from a last-known answer.
 */
export function recoveryFor(node: OtaNodeStatus | null, op: OtaOperationSummary | null, live: boolean): RecoveryPresentation {
  if (!node || !live) return { kind: "none" };
  // A genuine hold is independent of the last result. An active
  // operation can show the hold, but cannot be interrupted here.
  if (node.ota_authority.fenced || node.ota_eligibility.reason_codes.includes("node_fenced")) {
    return operationRecovery(node);
  }
  if (node.pending_ota) {
    const phase = opPhase(node.pending_ota);
    if (phase !== "unknown") return { kind: "none" };
  }
  if (op && opPhase(op) === "succeeded" && op.operation_id === node.latest_terminal_ota?.operation_id && !node.pending_ota) {
    return { kind: "none" };
  }
  return operationRecovery(node);
}

/** The phases of one operation, for Technical details only (no checklist on the page). */
export function technicalPhase(op: OtaOperationSummary): string {
  return `${op.state} (${op.state_class}) · ${presentOperation(op).title}`;
}

/** What the node's newest reason says, for a node without any update. */
export function idleReason(node: OtaNodeStatus): string | null {
  const code = node.ota_eligibility.reason_codes[0] ?? node.ota_blocked_reason;
  return code ? presentReason(code).message : null;
}
