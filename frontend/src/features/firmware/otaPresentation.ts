import type { ChipTone } from "../../components/Chip";
import type {
  OtaNodeStatus,
  OtaOperationSummary,
  OtaStatus,
  OtaUpdateResult,
  OtaV1Verdict,
} from "../../api/firmware";

/**
 * What the OTA surfaces may say, derived only from the hub's contract
 * (`docs/OTA_HUB_PRODUCT_INTEGRATION.md` §4).
 *
 * Every phase comes from `state` / `state_class` / `installation_outcome`;
 * nothing is inferred from time, from a version string or from the request
 * having been accepted. There is no progress percentage, ETA or countdown,
 * because the hub has none: it knows phases only. Success is shown only for
 * `succeeded`, and an unknown outcome stays unknown.
 */

/** Poll interval for `GET /api/ota` while an OTA view is open (§4.8). */
export const OTA_STATUS_POLL_MS = 30_000;

export type OtaPhase =
  | "waiting"        // queued / dispatched: the node has not taken it up
  | "active"         // downloading / installed / verifying
  | "succeeded"      // installed and verified
  | "rolled_back"
  | "not_installed"  // failed / declined / expired / cancelled
  | "unknown";       // unresolved, or closed without an installation result

export function operationPhase(op: Pick<OtaOperationSummary, "state" | "state_class" | "installation_outcome">): OtaPhase {
  if (op.state_class === "active") {
    return op.state === "queued" || op.state === "dispatched" ? "waiting" : "active";
  }
  if (op.state_class === "unresolved") return "unknown";
  switch (op.installation_outcome) {
    case "installed_and_verified":
      return op.state === "succeeded" ? "succeeded" : "unknown";
    case "rolled_back":
      return "rolled_back";
    case "not_installed":
      return "not_installed";
    default:
      return "unknown";
  }
}

const STATE_TITLES: Record<string, string> = {
  queued: "Waiting to be sent to the node",
  // Recorded before the publish: not proof that the command left the hub.
  dispatched: "Dispatch recorded — it may not have reached the node yet",
  downloading: "The node is downloading the firmware",
  installed: "Installed — waiting for the node to restart onto it",
  verifying: "Running the new firmware — confirming it stays healthy",
  unknown: "Outcome unknown",
  succeeded: "Updated and confirmed",
  rolled_back: "Rolled back — the previous firmware is running",
  failed: "Update failed — not installed",
  declined: "The node declined the update — not installed",
  expired: "Never sent — the update window ended",
  cancelled: "Cancelled before it was sent",
  abandoned: "Closed without a result — outcome unknown",
};

const PHASE_TONES: Record<OtaPhase, ChipTone> = {
  waiting: "neutral",
  active: "neutral",
  succeeded: "ok",
  rolled_back: "warning",
  not_installed: "danger",
  unknown: "warning",
};

const PHASE_LABELS: Record<OtaPhase, string> = {
  waiting: "Waiting for node",
  active: "Updating",
  succeeded: "Confirmed",
  rolled_back: "Rolled back",
  not_installed: "Not installed",
  unknown: "Unknown",
};

export type OperationPresentation = {
  phase: OtaPhase;
  label: string;
  tone: ChipTone;
  title: string;
  /** The hub's own words for this state, verbatim. */
  explanation: string;
  target: string;
};

export function presentOperation(op: OtaOperationSummary): OperationPresentation {
  const phase = operationPhase(op);
  return {
    phase,
    label: PHASE_LABELS[phase],
    tone: PHASE_TONES[phase],
    title: STATE_TITLES[op.state] ?? PHASE_LABELS[phase],
    explanation: op.explanation,
    target: firmwareLabel(op.target_version, op.target_build_hash),
  };
}

/** The hub's current artifact, as a request would name it. */
export function currentArtifact(status: Pick<OtaStatus, "current_firmware">): {
  sha256: string;
  version: string;
  build_hash: string;
} | null {
  const fw = status.current_firmware;
  return fw ? { sha256: fw.sha256, version: fw.version, build_hash: fw.build_hash } : null;
}

export function nodeNames(nodes: readonly OtaNodeStatus[]): ReadonlyMap<string, string> {
  return new Map(nodes.map((node) => [node.node_id, node.name ?? node.node_id]));
}

export function firmwareLabel(version: string | null | undefined, buildHash: string | null | undefined): string {
  if (!version) return "Unknown firmware";
  return buildHash ? `${version} (${buildHash})` : version;
}

export function shortSha(sha256: string): string {
  return `${sha256.slice(0, 12)}…`;
}

// ---------------------------------------------------------------------------
// Reasons
// ---------------------------------------------------------------------------

/**
 * What a person can do about a refusal.
 *
 * `usb_reinstall` is offered only where reinstalling firmware addresses the
 * node-side cause. Hub-side holds — a fence or an exhausted counter — are
 * never promised to clear by a USB reinstall.
 */
export type OtaRemedy = "none" | "wait" | "reanchor" | "usb_reinstall" | "finish_setup" | "hub";

export type PresentedReason = { code: string; message: string; remedy: OtaRemedy };

const REASONS: Record<string, { message: string; remedy: OtaRemedy }> = {
  // Hub-wide
  firmware_not_supported: { message: "Over-the-air updates are not enabled on this hub.", remedy: "hub" },
  node_not_found: { message: "This node is not known to the hub.", remedy: "none" },
  node_not_provisioned: { message: "This node has not finished setup.", remedy: "finish_setup" },
  // Capability
  node_ota_unsupported: { message: "The firmware on this node cannot be updated over the air; it updates over USB.", remedy: "none" },
  executor_not_accepted: { message: "This hub does not accept over-the-air updates for this node's firmware yet.", remedy: "hub" },
  // Readiness
  session_snapshot_stale: { message: "The node has not reported recently. Updates resume once it reconnects.", remedy: "wait" },
  journal_not_ready: { message: "The node reports that its update record is not ready. Reinstall over USB.", remedy: "usb_reinstall" },
  running_image_unconfirmed: { message: "The node has not confirmed the firmware it is running. Reinstall over USB.", remedy: "usb_reinstall" },
  association_mismatch: { message: "The node's report does not match what the hub holds for it. Wait for it to reconnect.", remedy: "wait" },
  grant_not_active: { message: "The node is not registered as active on the hub. Finish its setup or recovery first.", remedy: "finish_setup" },
  authority_fenced: { message: "The hub has stopped updates for this node until it is recovered.", remedy: "reanchor" },
  node_fenced: { message: "The node reports that it stopped accepting updates until it is recovered.", remedy: "reanchor" },
  op_seq_exhausted: { message: "This node has used up its update counter on this hub. Over-the-air updates cannot continue for it.", remedy: "none" },
  // Common
  ota_in_progress: { message: "An update is already in progress on this node.", remedy: "wait" },
  ota_outcome_unknown: { message: "The outcome of the last update is unknown. It must be resolved before another update.", remedy: "wait" },
  target_unknown: { message: "The hub does not know which firmware target this node uses.", remedy: "none" },
  target_mismatch: { message: "This firmware is built for a different board target.", remedy: "none" },
  power_policy_not_eligible: { message: "Only a wired node can be updated over the air.", remedy: "none" },
  config_pending: { message: "A configuration change is still being delivered. Try again once it is applied.", remedy: "wait" },
  ota_transport_active: { message: "An earlier update command is still being delivered.", remedy: "wait" },
  command_pending: { message: "Another command for this node is still pending.", remedy: "wait" },
  // Per request
  already_current: { message: "Already running this firmware.", remedy: "none" },
  artifact_not_checked: { message: "The firmware could not be checked for over-the-air installation.", remedy: "none" },
  artifact_too_large: { message: "The firmware is too large for the node's update slot.", remedy: "none" },
  artifact_not_esp32_image: { message: "The file is not an ESP32 firmware image.", remedy: "none" },
  artifact_identity_missing: { message: "The firmware has no over-the-air identity record. It can be installed over USB only.", remedy: "none" },
  artifact_identity_mismatch: { message: "The firmware's version or build label does not match the identity inside the file.", remedy: "none" },
  artifact_target_mismatch: { message: "The firmware is built for a different board target.", remedy: "none" },
  artifact_protocol_unsupported: { message: "The firmware was built without over-the-air update support.", remedy: "none" },
  artifact_dv_missing: { message: "The firmware cannot check itself after an update, so it cannot be installed over the air.", remedy: "none" },
  artifact_unavailable: { message: "The firmware's bytes on the hub no longer match its SHA-256.", remedy: "none" },
  artifact_unreadable: { message: "The hub could not read the firmware right now.", remedy: "wait" },
  artifact_not_found: { message: "The firmware is no longer on the hub.", remedy: "none" },
  hub_url_not_v1: { message: "The hub's download address cannot be sent to nodes. Check the hub address setting.", remedy: "hub" },
  labels_not_v1: { message: "The firmware's version or build label cannot be sent to nodes.", remedy: "none" },
  invalid_artifact: { message: "The firmware reference was refused as malformed.", remedy: "none" },
  idempotency_conflict: { message: "This request key was already used for a different request.", remedy: "none" },
};

export function presentReason(code: string, fallback?: string | null): PresentedReason {
  const known = REASONS[code];
  if (known) return { code, ...known };
  return { code, message: fallback ?? "The hub refused this for a reason this page does not describe.", remedy: "none" };
}

// ---------------------------------------------------------------------------
// Artifact
// ---------------------------------------------------------------------------

/**
 * What the hub's read of the artifact established:
 * - `ota`: intact, and an OTA v1 candidate — installs over the air and USB;
 * - `usb_only`: intact, but not an OTA v1 candidate — installs over USB;
 * - `unavailable`: the hub could not read it now — nothing is established;
 * - `invalid`: the bytes failed their integrity check — nothing installs it.
 * A read or integrity failure is never shown as USB compatibility.
 */
export type ArtifactKind = "none" | "ota" | "usb_only" | "unavailable" | "invalid";

export type ArtifactPresentation = {
  kind: ArtifactKind;
  /** null: no artifact is available to judge. */
  compatible: boolean | null;
  /** Short chip text; null when there is no artifact. */
  label: string | null;
  tone: ChipTone;
  message: string;
  reason: PresentedReason | null;
};

/** The hub's binding refusals: the read itself failed, not the v1 check. */
const ARTIFACT_READ_FAILURES: Record<string, Exclude<ArtifactKind, "none" | "ota" | "usb_only">> = {
  artifact_unreadable: "unavailable",
  artifact_not_found: "unavailable",
  artifact_unavailable: "invalid",
  invalid_artifact: "invalid",
};

export function presentArtifactVerdict(verdict: OtaV1Verdict | null | undefined): ArtifactPresentation {
  if (!verdict) {
    return { kind: "none", compatible: null, label: null, tone: "neutral", message: "No firmware artifact is available on the hub.", reason: null };
  }
  if (verdict.compatible) {
    return { kind: "ota", compatible: true, label: "Over the air and USB", tone: "ok", message: "Can be installed over the air and over USB.", reason: null };
  }
  const reason = presentReason(verdict.reason_code ?? "artifact_not_checked");
  switch (ARTIFACT_READ_FAILURES[reason.code]) {
    case "unavailable":
      return { kind: "unavailable", compatible: false, label: "Not readable now", tone: "warning", message: `${reason.message} Nothing is known about it until the hub can read it.`, reason };
    case "invalid":
      return { kind: "invalid", compatible: false, label: "Failed integrity check", tone: "danger", message: `${reason.message} It cannot be installed until it is uploaded again.`, reason };
    default:
      return { kind: "usb_only", compatible: false, label: "USB only", tone: "warning", message: `USB only. ${reason.message}`, reason };
  }
}

// ---------------------------------------------------------------------------
// Node selection
// ---------------------------------------------------------------------------

export type NodeUpdateAvailability = {
  selectable: boolean;
  /** The reasons the hub gave, first one first; empty when selectable. */
  reasons: PresentedReason[];
};

/**
 * Whether the node already runs the target artifact.
 *
 * OTA v1 identifies firmware by its bytes: a node with a live session reports
 * the SHA-256 of the image it runs, and the hub never suppresses a v1 update
 * on matching version labels (§10.5) — a rebuilt image under the same labels
 * is a different artifact. So that report decides whenever it exists; the
 * label comparison (`is_current`) only stands in for a node without one.
 */
export function runsTargetArtifact(
  node: OtaNodeStatus,
  artifact: { sha256: string } | null | undefined,
): boolean {
  const reported = node.ota_session?.running?.app_sha256;
  if (typeof reported === "string") return artifact != null && reported === artifact.sha256;
  return node.is_current;
}

/**
 * Whether a node can be put in an update request now: the hub's assessment of
 * the node (`ota_eligible`, its reason codes) and the hub's verdict on the
 * artifact. The browser decides nothing on its own beyond combining the two.
 */
export function nodeUpdateAvailability(
  node: OtaNodeStatus,
  status: Pick<OtaStatus, "ota_support" | "current_firmware_ota_v1"> & { current_firmware: { sha256: string } | null },
): NodeUpdateAvailability {
  if (!status.ota_support.enabled) {
    return { selectable: false, reasons: [presentReason(status.ota_support.reason_code ?? "firmware_not_supported")] };
  }
  if (runsTargetArtifact(node, status.current_firmware)) {
    return { selectable: false, reasons: [presentReason("already_current")] };
  }
  if (!node.ota_eligible) {
    const codes = node.ota_eligibility.reason_codes.length > 0
      ? node.ota_eligibility.reason_codes
      : [node.ota_blocked_reason ?? "firmware_not_supported"];
    return { selectable: false, reasons: codes.map((code) => presentReason(code)) };
  }
  const artifact = status.current_firmware_ota_v1;
  if (!artifact?.compatible) {
    return { selectable: false, reasons: [presentReason(artifact?.reason_code ?? "artifact_not_checked")] };
  }
  return { selectable: true, reasons: [] };
}

/**
 * The facts of a node's OTA status that Node Detail's assessment is derived
 * from too. Hellos change them without a WebSocket event, so the polled
 * status is the first to see the change; when this signature changes, the
 * assessment is refetched rather than left to disagree.
 */
export function readinessSignature(node: OtaNodeStatus): string {
  return JSON.stringify([
    node.ota_eligible,
    node.ota_eligibility.reason_codes,
    node.is_current,
    node.fw_version,
    node.fw_build_hash,
    node.ota_session?.running?.app_sha256 ?? null,
    node.pending_ota?.operation_id ?? null,
    node.pending_ota?.state ?? null,
    node.ota_authority.fenced,
  ]);
}

/**
 * Whether Node Detail's assessment must be refetched: the readiness changed
 * since it was last seen, or — on first sight — the assessment already
 * disagrees with the status. Once per signature, so it never loops.
 */
export function shouldRefreshAssessment(previous: string | null, current: string, disagrees: boolean): boolean {
  return previous === null ? disagrees : previous !== current;
}

// ---------------------------------------------------------------------------
// Request results
// ---------------------------------------------------------------------------

export type ResultPresentation = { label: string; tone: ChipTone; message: string };

/** A result says what the hub recorded for the request — never an install. */
export function presentResult(result: OtaUpdateResult): ResultPresentation {
  switch (result.status) {
    case "created":
      return { label: "Requested", tone: "neutral", message: "The hub accepted the request and created an update for this node. This says nothing yet about installation." };
    case "replayed":
      return { label: "Already requested", tone: "neutral", message: "This same request had already created the update; nothing new was created." };
    case "already_current":
      return { label: "Already current", tone: "ok", message: "The hub records this node as already running this firmware. Nothing was created." };
    case "rejected": {
      const reason = presentReason(result.reason_code ?? "", result.reason);
      return { label: "Not requested", tone: "danger", message: reason.message };
    }
  }
}

// ---------------------------------------------------------------------------
// Recovery
// ---------------------------------------------------------------------------

/**
 * Whether the re-anchor action is offered at all. Pending owner decision R-1
 * (`docs/OTA_HUB_PRODUCT_INTEGRATION.md` §2): the hub route is reachable by
 * anyone on the LAN, and a confirmation here is not an authorization. If the
 * route is removed, set this to false and fenced nodes show the refusal.
 */
export const REANCHOR_EXPOSED = true;

export type RecoveryPresentation =
  | { kind: "none" }
  | { kind: "reanchor" }
  | { kind: "reanchor_refused"; reason: PresentedReason }
  | { kind: "usb_reinstall"; reason: PresentedReason };

const REANCHOR_REFUSALS: Record<string, string> = {
  not_fenced: "The node is not held, so there is nothing to recover.",
  no_live_session: "The node must be connected to recover it. It will be offered once it reconnects.",
  no_reported_configuration: "The node has not reported its configuration yet. Wait for it to reconnect.",
  no_configuration: "The hub has no configuration to send this node.",
  node_not_provisioned: "This node has not finished setup.",
  node_not_found: "This node is not known to the hub.",
  generation_exhausted: "This node's recovery counter on the hub is exhausted, so it cannot be recovered here. Over-the-air updates cannot continue for it.",
  config_version_exhausted: "This node's configuration counter on the hub is exhausted, so it cannot be recovered here. Over-the-air updates cannot continue for it.",
  ota_sessions_unavailable: "The hub's update service is not running. Try again shortly.",
  reanchor_not_offered: "This node needs recovery on the hub, which this page does not offer. A USB reinstall installs firmware but does not clear the hub's hold.",
};

export function presentReanchorRefusal(code: string | null, fallback?: string): PresentedReason {
  const key = code ?? "";
  return {
    code: key,
    message: REANCHOR_REFUSALS[key] ?? fallback ?? "The hub refused recovery for this node.",
    remedy: "none",
  };
}

/**
 * Recovery guidance for one node: re-anchor where the hub says it is
 * available; USB reinstall where the node-side cause is one a reinstall
 * addresses; otherwise the hub's refusal as it stands.
 */
export function nodeRecovery(node: OtaNodeStatus, reanchorExposed = REANCHOR_EXPOSED): RecoveryPresentation {
  if (reanchorExposed && node.ota_recovery.reanchor.available) return { kind: "reanchor" };
  if (node.ota_authority.fenced || node.ota_eligibility.reason_codes.includes("node_fenced")) {
    const code = node.ota_recovery.reanchor.available ? "reanchor_not_offered" : node.ota_recovery.reanchor.reason_code;
    return { kind: "reanchor_refused", reason: presentReanchorRefusal(code) };
  }
  const usb = node.ota_eligibility.reason_codes.map((code) => presentReason(code))
    .find((reason) => reason.remedy === "usb_reinstall");
  return usb ? { kind: "usb_reinstall", reason: usb } : { kind: "none" };
}

/** On Device, an unresolved operation takes precedence over transient
 * boot/journal observations and the reported build (#53). */
export function deviceAvailability(node: OtaNodeStatus, status: OtaStatus): NodeUpdateAvailability {
  if (node.pending_ota) {
    const unknown = operationPhase(node.pending_ota) === "unknown";
    return { selectable: false, reasons: [presentReason(unknown ? "ota_outcome_unknown" : "ota_in_progress")] };
  }
  return nodeUpdateAvailability(node, status);
}

/** Keep authority holds visible while an update runs. A trial image or
 * busy journal cannot justify another installation during an open operation. */
export function operationRecovery(node: OtaNodeStatus): RecoveryPresentation {
  const recovery = nodeRecovery(node, REANCHOR_EXPOSED && node.pending_ota?.state_class !== "active");
  return node.pending_ota && recovery.kind === "usb_reinstall" ? { kind: "none" } : recovery;
}
