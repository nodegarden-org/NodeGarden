import type { FleetResponse } from "../../api/fleet";
import type { OtaNodeStatus, OtaOperationDetail, OtaOperationSummary, OtaStatus } from "../../api/firmware";
import type { HardwareStatus } from "../../design-system/product/HardwareStatus";
import type { BoardIdentity } from "../illustrations/catalog";
import {
  firmwareLabel,
  operationRecovery,
  nodeUpdateAvailability,
  operationPhase,
  presentReason,
  type OtaPhase,
  type OtaRemedy,
  type PresentedReason,
  type RecoveryPresentation,
} from "./otaPresentation";
import { MAX_UPDATE_NODES } from "./otaRequestFlow";
import type { LibraryEntry } from "./library";

export { MAX_UPDATE_NODES };
export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The hub-wide gate, said once on the page (null when open). */
export function gateNotice(status: OtaStatus): { title: string; body: string } | null {
  if (status.ota_support.enabled) return null;
  const reason = presentReason(status.ota_support.reason_code ?? "firmware_not_supported");
  return {
    title: "Over-the-air updates aren't enabled on this hub",
    body: `${reason.message} Nodes keep the firmware they run, and a node can still be reinstalled over USB from its own page.`,
  };
}

/* ---------------- Nodes and groups ---------------- */

export type FirmwareGroup = "ready" | "updating" | "other";

export type FirmwareNode = {
  id: string;
  name: string;
  art: BoardIdentity;
  configurationUnknown: boolean;
  garden: string | null;
  system: string | null;
  group: FirmwareGroup;
  /** The card's anchor: the node's firmware status, never its selection. */
  status: HardwareStatus;
  /** What it runs, as the hub labels it. */
  from: string;
  /** Where it goes, where that is authoritative: the hub's file (ready) or the operation's target (updating). */
  to: string | null;
  /** One short line: why it is in its group. */
  line: string;
  reasons: PresentedReason[];
  remedy: OtaRemedy | null;
  /** The node's unresolved operation, else its newest finished one. */
  op: OtaOperationSummary | null;
  recovery: RecoveryPresentation;
  entry: OtaNodeStatus;
};

/** Fleet supplies only placement and confirmed board identity. The OTA
 * response owns every decision, including unconfirmed configuration. */
export function lookOf(fleet: FleetResponse | undefined, nodeId: string, status?: OtaStatus | null) {
  const item = fleet?.items.find((n) => n.node_id === nodeId);
  const art: BoardIdentity = {
    board_identity_source: item?.identity.board_identity_source ?? "unknown",
    board_profile_id: item?.identity.board_profile_id ?? null,
  };
  return {
    art,
    garden: item?.placement.garden_name ?? null,
    system: item?.placement.system_name ?? null,
    configurationUnknown: status?.library?.config_unconfirmed_node_ids.includes(nodeId) ?? false,
  };
}

export type Look = (nodeId: string) => ReturnType<typeof lookOf>;

/** Short words for the card's status (the full reason is the line). */
const SHORT: Record<string, string> = {
  already_current: "Runs this firmware",
  firmware_not_supported: "Over the air is off",
  node_ota_unsupported: "Updates over USB",
  executor_not_accepted: "Updates over USB",
  power_policy_not_eligible: "Battery powered",
  session_snapshot_stale: "Not reporting",
  association_mismatch: "Reconnecting",
  journal_not_ready: "Needs a USB reinstall",
  running_image_unconfirmed: "Needs a USB reinstall",
  authority_fenced: "Needs reconnecting",
  node_fenced: "Needs reconnecting",
  op_seq_exhausted: "Update counter used up",
  generation_exhausted: "Recovery counter used up",
  config_pending: "Busy with a change",
  command_pending: "Busy with a command",
  ota_transport_active: "Busy with a command",
  grant_not_active: "Not active on the hub",
  node_not_provisioned: "Not set up",
  ota_in_progress: "Updating",
  ota_outcome_unknown: "Outcome unknown",
  no_firmware: "Nothing to install",
};

function shortOf(reason: PresentedReason): string {
  if (SHORT[reason.code]) return SHORT[reason.code];
  return reason.code.startsWith("artifact_") ? "Firmware can't go over the air" : "Not available now";
}

function otherStatus(reason: PresentedReason, more: number): HardwareStatus {
  const text = shortOf(reason);
  if (reason.code === "already_current") return { tone: "ok", symbol: "check", text };
  if (reason.remedy === "reanchor" || reason.remedy === "usb_reinstall") return { tone: "warning", symbol: "alert", text, more };
  if (reason.remedy === "wait") return { tone: "neutral", symbol: "pending", text, more };
  return { tone: "neutral", symbol: "info", text, more };
}

/** A card's status for an operation's phase (no percentage; the phase only). */
export function phaseStatus(phase: OtaPhase): HardwareStatus {
  switch (phase) {
    case "waiting": return { tone: "operation", symbol: "pending", text: "Waiting for the node" };
    case "active": return { tone: "operation", symbol: "working", text: "Updating" };
    case "succeeded": return { tone: "ok", symbol: "check", text: "Firmware updated" };
    case "rolled_back": return { tone: "warning", symbol: "alert", text: "Rolled back" };
    case "not_installed": return { tone: "warning", symbol: "alert", text: "Not installed" };
    case "unknown": return { tone: "neutral", symbol: "unknown", text: "Outcome unknown" };
  }
}

/** Abandoned is administrative: closed without a result, never a failure claim. */
export function opPhase(op: Pick<OtaOperationSummary, "state" | "state_class" | "installation_outcome">): OtaPhase | "closed" {
  return op.state === "abandoned" ? "closed" : operationPhase(op);
}

export function opStatus(op: OtaOperationSummary): HardwareStatus {
  const phase = opPhase(op);
  if (phase === "closed") return { tone: "neutral", symbol: "history", text: "Update closed" };
  if (op.state === "declined") return { tone: "warning", symbol: "alert", text: "Declined" };
  if (op.state === "expired") return { tone: "warning", symbol: "alert", text: "Never sent" };
  if (op.state === "cancelled") return { tone: "warning", symbol: "alert", text: "Cancelled" };
  return phaseStatus(phase);
}

/**
 * A stored file is selectable only for the nodes the hub just assessed for
 * that exact SHA. A missing, different or stale assessment cannot borrow the
 * current file's verdict, even if its version and build labels match.
 */
export function firmwareNodes(status: OtaStatus, look: Look, selected?: LibraryEntry | null): FirmwareNode[] {
  const library = status.library;
  const artifact = selected === undefined ? library?.entries.find((e) => e.current) : selected;
  const assessed = !!artifact && artifact.sha256 === library?.selected_sha256;
  const ready = new Set(assessed ? library.ready_node_ids : []);
  const current = new Set(assessed ? library.current_node_ids : []);
  return status.nodes.map((n) => {
    const base = {
      id: n.node_id,
      name: n.name ?? n.node_id,
      ...look(n.node_id),
      from: firmwareLabel(n.fw_version, n.fw_build_hash),
      op: n.pending_ota ?? n.latest_terminal_ota,
      recovery: operationRecovery(n),
      entry: n,
    };
    if (n.pending_ota) {
      const op = n.pending_ota;
      const unknown = operationPhase(op) === "unknown";
      return {
        ...base,
        group: "updating" as const,
        status: opStatus(op),
        to: firmwareLabel(op.target_version, op.target_build_hash),
        line: unknown ? "We don't know yet whether it was installed." : `Updating to ${op.target_version}`,
        reasons: [],
        remedy: null,
      };
    }
    if (!artifact) {
      const reason: PresentedReason = { code: "no_firmware", message: "Your hub has no firmware it can offer right now.", remedy: "none" };
      return { ...base, group: "other" as const, status: otherStatus(reason, 0), to: null, line: reason.message, reasons: [reason], remedy: "none" as const };
    }
    const availability = nodeUpdateAvailability(
      { ...n, is_current: current.has(n.node_id) },
      {
        ota_support: status.ota_support,
        current_firmware: artifact,
        current_firmware_ota_v1: assessed ? artifact.verdict : null,
      },
    );
    if (availability.selectable && ready.has(n.node_id) && !base.configurationUnknown) {
      return {
        ...base,
        group: "ready" as const,
        status: { tone: "info", symbol: "update", text: "Ready to update" },
        to: firmwareLabel(artifact.version, artifact.build_hash),
        line: "Ready to update over the air",
        reasons: [],
        remedy: null,
      };
    }
    const blocked = availability.reasons.length ? availability.reasons
      : [presentReason(base.configurationUnknown ? "config_pending" : library?.blocked_reason ?? "artifact_not_checked")];
    const reasons = base.configurationUnknown ? blocked.map(reason =>
      reason.code === "config_pending"
        ? { ...reason, message: "Configuration not confirmed. Check the node’s configuration before updating." }
        : reason) : blocked;
    const [first, ...rest] = reasons;
    const unconfirmed = base.configurationUnknown && first.code === "config_pending";
    return {
      ...base,
      group: "other" as const,
      status: unconfirmed ? { tone: "neutral", symbol: "unknown", text: "Update blocked", more: rest.length }
        : otherStatus(first, rest.length),
      to: null,
      line: first.message,
      reasons,
      remedy: first.remedy,
    };
  });
}

export function grouped(nodes: readonly FirmwareNode[]): Record<FirmwareGroup, FirmwareNode[]> {
  return {
    ready: nodes.filter((n) => n.group === "ready"),
    updating: nodes.filter((n) => n.group === "updating"),
    other: nodes.filter((n) => n.group === "other"),
  };
}

/** A finished update worth a look on the card (never a success, which the status already says). */
export function lastOutcome(node: FirmwareNode): OtaOperationSummary | null {
  const last = node.entry.latest_terminal_ota;
  if (!last || node.entry.pending_ota) return null;
  return opPhase(last) === "succeeded" ? null : last;
}

/* ---------------- Selection (D-2) ---------------- */

/**
 * Revalidate a selection against the hub's current answer: keep only nodes
 * still ready, in the person's order; say which dropped out and why. Never
 * adds a node, even one that became ready meanwhile.
 */
export function revalidate(selected: readonly string[], nodes: readonly FirmwareNode[]): { kept: string[]; dropped: Array<{ id: string; name: string; why: string }> } {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const kept: string[] = [];
  const dropped: Array<{ id: string; name: string; why: string }> = [];
  for (const id of [...new Set(selected)]) {
    const n = byId.get(id);
    if (n?.group === "ready") kept.push(id);
    else dropped.push({ id, name: n?.name ?? id, why: !n ? "Your hub no longer lists it." : n.group === "updating" ? "An update is already running on it." : n.line });
  }
  return { kept, dropped };
}

/** "Select all ready": every ready node, up to the hub's bound of 64 per request. */
export function selectAllReady(nodes: readonly FirmwareNode[]): { ids: string[]; capped: boolean } {
  const ready = nodes.filter((n) => n.group === "ready").map((n) => n.id);
  return { ids: ready.slice(0, MAX_UPDATE_NODES), capped: ready.length > MAX_UPDATE_NODES };
}

export const reviewLabel = (n: number) => (n === 1 ? "Review 1 node" : `Review ${n} nodes`);
export const confirmLabel = (n: number) => (n === 1 ? "Update this node" : `Update ${n} nodes`);

/* ---------------- One update request, as the hub keeps it ---------------- */

/** An operation's summary from its detail (when the node's read model has moved on to a newer one). */
export function summaryFromDetail(d: OtaOperationDetail): OtaOperationSummary {
  return {
    operation_id: d.operation_id,
    command_id: d.command_id,
    node_generation: d.node_generation,
    protocol_v: d.protocol.protocol_v,
    delivery_status: typeof d.transport.delivery_status === "string" ? d.transport.delivery_status : null,
    state: d.state,
    state_class: d.state_class,
    installation_outcome: d.installation_outcome,
    explanation: d.explanation,
    outcome_class: d.outcome.class,
    outcome_reason: d.outcome.reason,
    unknown_reason: d.unknown_reason,
    artifact_sha256: d.artifact.sha256,
    target_version: d.artifact.version,
    target_build_hash: d.artifact.build_hash,
    created_at: d.timestamps.created_at ?? "",
    phase_deadline_at: d.timestamps.phase_deadline_at ?? null,
    terminal_at: d.timestamps.terminal_at ?? null,
  };
}

export type BatchKind = "updating" | "confirmed" | "unknown" | "rolled_back" | "not_installed" | "closed" | "missing";

export function batchKind(op: OtaOperationSummary | null): BatchKind {
  if (!op) return "missing";
  const phase = opPhase(op);
  if (phase === "waiting" || phase === "active") return "updating";
  if (phase === "succeeded") return "confirmed";
  return phase;
}

export type BatchCounts = Record<BatchKind, number>;

export function batchCounts(ops: ReadonlyArray<OtaOperationSummary | null>): BatchCounts {
  const counts: BatchCounts = { updating: 0, confirmed: 0, unknown: 0, rolled_back: 0, not_installed: 0, closed: 0, missing: 0 };
  for (const op of ops) counts[batchKind(op)] += 1;
  return counts;
}

/**
 * The fleet heading: still updating while any target is; "updated" only
 * when every operation of the request succeeded; otherwise the outcome
 * that needs a look. Counts only, never a percentage.
 */
export function batchHeadline(c: BatchCounts): { headline: string; tone: "working" | "confirmed" | "checking" | "attention" | "neutral" } {
  const total = Object.values(c).reduce((a, b) => a + b, 0);
  if (c.updating > 0) return { headline: "Updating firmware.", tone: "working" };
  if (total > 0 && c.confirmed === total) return { headline: "Firmware updated.", tone: "confirmed" };
  if (c.rolled_back + c.not_installed > 0) return { headline: "Let's get this sorted.", tone: "attention" };
  if (c.unknown + c.missing > 0) return { headline: "Let's check on your nodes.", tone: "checking" };
  return { headline: "Update closed.", tone: "neutral" };
}

export function batchSummary(c: BatchCounts): string[] {
  const parts: string[] = [];
  if (c.updating) parts.push(`${c.updating} updating`);
  if (c.confirmed) parts.push(`${c.confirmed} updated`);
  if (c.unknown) parts.push(`${c.unknown} unknown`);
  if (c.rolled_back) parts.push(`${c.rolled_back} rolled back`);
  if (c.not_installed) parts.push(`${c.not_installed} not installed`);
  if (c.closed) parts.push(`${c.closed} closed without a result`);
  if (c.missing) parts.push(`${c.missing} not found on your hub`);
  return parts;
}
