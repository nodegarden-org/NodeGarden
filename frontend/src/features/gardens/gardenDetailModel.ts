/**
 * Garden Detail presentation model.
 *
 * This module formats canonical facts. It never derives a health or
 * completeness judgement of its own:
 *
 * - Garden/System verdict, reason and alert counts come only from
 *   `GET /api/garden-health`.
 * - Systems, their order and every organisational count come only from
 *   `GET /api/gardens/{garden_id}`.
 * - Node rows, provisioning, camera eligibility and direct freshness come
 *   only from `GET /api/nodes?garden_id=...`.
 *
 * Alert events, latest readings, connectivity and the legacy `status` field
 * are deliberately absent — see GARDEN_DETAIL_CONTRACT.md §20.2.
 */

import { ApiClientError } from "../../api/client";
import type {
  GardenCompletenessAxis,
  GardenHealthGarden,
  GardenHealthNode,
  GardenHealthPrimaryReason,
  GardenHealthSystem,
} from "../../api/gardenHealth";
import type { GardenDetail, GardenNodeSummary, NodeListItem } from "../../api/types";
import {
  completenessCopy,
  isWaitingForFirstReading,
} from "../dashboard/dashboardModels";
import { presentLiving, type LivingAssessment } from "../../lib/livingAssessment";
import { formatRelativeTime } from "../../lib/formatters";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** Leading judgement of a garden header or system card. */
export type VerdictState =
  | "steady"
  | "attention"
  | "critical"
  | "readings-unavailable"
  | "setup"
  | "no-nodes"
  | "garden-ready"
  | "unavailable";

export type ReasonModel = {
  message: string;
  /** Source triage target — present only when the canonical reason names it. */
  nodeId: string | null;
  nodeName: string | null;
};

export type AxesModel = {
  state: VerdictState;
  verdict: string;
  /** Canonical assessment reason. */
  healthReason: ReasonModel | null;
  /** Separate, quieter completeness deviation. */
  completenessReason: ReasonModel | null;
  /** Total from the same assessment snapshot. */
  alertCounts: string[];
  /** Supporting setup/waiting copy that is not a canonical backend reason. */
  supportingCopy: string | null;
};

export type NodeRowModel = {
  nodeId: string;
  name: string;
  /** `Camera` is the only secondary role this contract allows. */
  role: string | null;
  livingLabel: string | null;
  connectivity: string | null;
  freshness: string | null;
  /** Whole-row target, chosen by provisioning state. */
  href: string;
  /** Separate camera target — provisioned camera nodes only. */
  cameraHref: string | null;
};

export type SystemCardModel = {
  systemId: string;
  name: string;
  axes: AxesModel;
  freshness: string | null;
  /** Organisational disclosure count from garden topology. */
  nodeCount: number;
  /** Provisioned share of `nodeCount`. Grammar only — never a classifier. */
  provisionedNodeCount: number;
  disclosureLabel: (expanded: boolean) => string;
  /** Exactly one provisioned camera node, or null — never a random pick. */
  cameraNodeId: string | null;
  nodes: NodeRowModel[];
  emptyState: EmptyStateModel | null;
};

export type EmptyStateModel = {
  headline: string;
  supporting: string | null;
  action: "add-node" | "new-system" | null;
};

export type GardenHeaderModel = {
  gardenId: string;
  name: string;
  description: string | null;
  counts: string[];
  freshness: string | null;
  axes: AxesModel;
};

export type GardenDetailModel = {
  header: GardenHeaderModel;
  systems: SystemCardModel[];
  gardenWideNodes: NodeRowModel[];
  /** Whole-page empty state; systems and tiers stay hidden while it shows. */
  emptyState: EmptyStateModel | null;
  /** Systems-area placeholder shown when the garden has nodes but no systems. */
  systemsEmptyState: EmptyStateModel | null;
};

export type NodeAvailability = "ready" | "pending" | "unavailable";

// ---------------------------------------------------------------------------
// Page model
// ---------------------------------------------------------------------------

export function createGardenDetailModel(
  topology: GardenDetail,
  health: GardenHealthGarden | undefined,
  nodes: NodeListItem[],
  nodeAvailability: NodeAvailability = "ready",
  current = true,
): GardenDetailModel {
  const summaries = topology.nodes;
  const provisioned = summaries.filter(isProvisioned);
  const onboarding = summaries.filter(isOnboarding);

  return {
    header: {
      gardenId: topology.garden_id,
      name: topology.name,
      description: topology.description?.trim() ? topology.description : null,
      counts: headerCounts(topology),
      freshness: freshnessCopy(
        health?.last_contact_at ?? null,
        provisioned.length,
        !current || health?.completeness.primary_reason?.type === "garden_no_contact",
      ),
      axes: gardenAxes(topology, health, provisioned.length, onboarding.length, current),
    },
    systems: topology.systems.map((system) => createSystemCardModel(
      system.system_id,
      system.name,
      summaries.filter((node) => node.system_id === system.system_id),
      health?.systems.find((item) => item.system_id === system.system_id),
      nodes,
      nodeAvailability,
      current,
    )),
    gardenWideNodes: nodeRows(
      summaries.filter((node) => node.system_id === null),
      nodes,
      nodeAvailability,
      health?.unassigned_nodes,
      current,
    ),
    emptyState: gardenEmptyState(topology),
    systemsEmptyState: systemsEmptyState(topology, provisioned.length, onboarding.length),
  };
}

// ---------------------------------------------------------------------------
// Garden header
// ---------------------------------------------------------------------------

/**
 * Organisational counts from garden topology only. They include visible
 * onboarding nodes and must never be read as health participants — the health
 * backend counts provisioned nodes alone.
 */
export function headerCounts(topology: GardenDetail): string[] {
  const gardenWide = topology.nodes.filter((node) => node.system_id === null).length;
  const counts = [
    countCopy(topology.systems.length, "system"),
    countCopy(topology.nodes.length, "node"),
  ];
  if (gardenWide > 0) counts.push(countCopy(gardenWide, "garden-wide node"));
  return counts;
}

function gardenAxes(
  topology: GardenDetail,
  health: GardenHealthGarden | undefined,
  provisionedCount: number,
  onboardingCount: number,
  current: boolean,
): AxesModel {
  const organisational = organisationalAxes(
    topology.nodes.length,
    provisionedCount,
    onboardingCount,
    "garden",
    topology.systems.length === 0,
  );
  if (organisational) return organisational;
  if (!health) return unavailableAxes();
  return canonicalAxes(health.living, health.completeness, provisionedCount, current);
}

// ---------------------------------------------------------------------------
// System card
// ---------------------------------------------------------------------------

export function createSystemCardModel(
  systemId: string,
  name: string,
  summaries: GardenNodeSummary[],
  health: GardenHealthSystem | undefined,
  nodes: NodeListItem[],
  nodeAvailability: NodeAvailability = "ready",
  current = true,
): SystemCardModel {
  const provisionedCount = summaries.filter(isProvisioned).length;
  const onboardingCount = summaries.filter(isOnboarding).length;
  const organisational = organisationalAxes(
    summaries.length,
    provisionedCount,
    onboardingCount,
    "system",
  );
  const axes = organisational
    ?? (health
      ? canonicalAxes(health.living, health.completeness, provisionedCount, current)
      : unavailableAxes());

  return {
    systemId,
    name,
    axes,
    freshness: organisational ? null : freshnessCopy(
      health?.last_contact_at ?? null,
      provisionedCount,
      !current || health?.completeness.primary_reason?.type === "system_no_contact",
    ),
    nodeCount: summaries.length,
    provisionedNodeCount: provisionedCount,
    disclosureLabel: (expanded: boolean) =>
      `${expanded ? "Hide" : "Show"} ${countCopy(summaries.length, "node")} in ${name}`,
    cameraNodeId: cameraCandidate(systemId, nodes, nodeAvailability),
    nodes: nodeRows(summaries, nodes, nodeAvailability, health?.nodes, current),
    emptyState: systemEmptyState(provisionedCount, onboardingCount),
  };
}

/**
 * A thumbnail is allowed only for exactly one provisioned camera node in the
 * system. Zero or several candidates means no request and no placeholder —
 * picking "the first" camera is forbidden.
 */
export function cameraCandidate(
  systemId: string | null,
  nodes: NodeListItem[],
  nodeAvailability: NodeAvailability = "ready",
): string | null {
  if (nodeAvailability !== "ready") return null;
  const candidates = nodes.filter((node) =>
    node.system_id === systemId
    && node.provisioning_state === "provisioned"
    && isCameraCapable(node));
  return candidates.length === 1 ? candidates[0].node_id : null;
}

/**
 * Whether this node's BOARD can host a camera.
 *
 * `camera_capable` comes from the board profile and is the same fact Node
 * Detail, onboarding and the live-view gate already use. The legacy
 * `has_camera` discovery flag is deliberately not consulted: the firmware
 * never publishes it, so it reads false on a genuine ESP32-CAM — which is
 * exactly how a real camera board ended up with no Camera role and no camera
 * shortcut on this page. One capability truth, or the surfaces disagree about
 * the same board.
 */
export function isCameraCapable(node: NodeListItem | undefined): boolean {
  return node?.camera_capable === true;
}

// ---------------------------------------------------------------------------
// Canonical axes
// ---------------------------------------------------------------------------

/** Only the Hub decides the verdict. Keep any additional gap separate. */
export function canonicalAxes(
  living: LivingAssessment | undefined,
  completeness: GardenCompletenessAxis,
  provisionedCount: number,
  current = true,
): AxesModel {
  const view = presentLiving(living, current);
  const waiting = current && living?.reason === "waiting" && isWaitingForFirstReading(completeness);
  const gap = completeness.primary_reason;
  const technical = living?.data_gap || completeness.is_complete || waiting || !gap
    ? null : reasonModel(gap, completenessCopy(gap));
  return {
    state: view.state === "ok" ? "steady"
      : view.state === "not_assessed" ? "readings-unavailable" : view.state,
    verdict: view.label,
    healthReason: view.state === "ok" || waiting ? null : {
      message: view.reason,
      nodeId: current ? living?.node_id ?? null : null,
      nodeName: null,
    },
    completenessReason: view.dataGap
      ? { message: view.dataGap, nodeId: null, nodeName: null }
      : technical && technical.message !== view.reason && current ? technical : null,
    alertCounts: view.alerts ? [view.alerts] : [],
    supportingCopy: waiting ? waitingCopy(provisionedCount) : null,
  };
}

/**
 * A scope present in topology but missing from the health response is a
 * request race or a partial read. The axes are explicitly unavailable — never
 * reconstructed from nodes, events or a legacy status.
 */
function unavailableAxes(): AxesModel {
  return {
    state: "unavailable",
    verdict: "Status unavailable",
    healthReason: null,
    completenessReason: null,
    alertCounts: [],
    supportingCopy: "NodeGarden could not load this status.",
  };
}

/**
 * Organisational states come from topology and provisioning alone. They run
 * before the health matrix because an empty or still-provisioning scope has no
 * monitoring verdict to report — and a failed or pending request is never one
 * of these states.
 */
function organisationalAxes(
  assignedCount: number,
  provisionedCount: number,
  onboardingCount: number,
  scope: "garden" | "system",
  bareGarden = false,
): AxesModel | null {
  if (provisionedCount > 0) return null;
  if (assignedCount === 0) {
    return bareGarden
      ? organisationalState("garden-ready", "This garden is ready")
      : organisationalState("no-nodes", "No nodes yet");
  }
  if (onboardingCount > 0) {
    return organisationalState(
      "setup",
      "Setup in progress",
      setupCopy(onboardingCount, scope),
    );
  }
  return organisationalState("no-nodes", "No nodes yet");
}

function organisationalState(
  state: VerdictState,
  verdict: string,
  supportingCopy: string | null = null,
): AxesModel {
  return {
    state,
    verdict,
    healthReason: null,
    completenessReason: null,
    alertCounts: [],
    supportingCopy,
  };
}

/**
 * Source triage exists only where the canonical reason names a node. A reason
 * without `node_id` stays plain text — no arbitrary node is ever chosen.
 */
function reasonModel(
  reason: GardenHealthPrimaryReason | null,
  message?: string,
): ReasonModel | null {
  if (!reason) return null;
  return {
    message: message ?? reason.message,
    nodeId: reason.node_id,
    nodeName: reason.node_name,
  };
}

// ---------------------------------------------------------------------------
// Completeness state labels
// ---------------------------------------------------------------------------

/**
 * Bounded state label that may accompany — never replace — the canonical
 * `primary_reason.message`. `garden_no_contact` is deliberately absent: it is
 * a garden-level fact and must not surface on a system card.
 */
export function completenessStateLabel(
  reason: GardenHealthPrimaryReason | null,
  completeness: GardenCompletenessAxis,
  provisionedCount: number,
  living: LivingAssessment | undefined,
): string | null {
  if (!reason || living?.data_gap) return null;
  switch (reason.type) {
    case "system_no_contact": return "No contact";
    case "offline_node": return "Node offline";
    case "measurement_failed": return "Reading failed";
    case "measurement_never_reported":
      // Never-reported alone is not waiting. The same canonical basis that
      // gates the verdict gates the label, so a stale or offline scope is
      // never dressed up as a node that is merely waiting for its first value.
      return living?.reason === "waiting" && isWaitingForFirstReading(completeness)
        ? "Waiting for readings"
        : "Readings unavailable";
    case "measurement_stale":
    case "node_stale": return "Readings stale";
    case "measurement_unknown":
    case "node_unknown": return "Readings unavailable";
    case "unknown":
      return provisionedCount === 0 ? "No nodes yet" : "Readings unavailable";
    default: return null;
  }
}

// ---------------------------------------------------------------------------
// Empty and setup states
// ---------------------------------------------------------------------------

function gardenEmptyState(topology: GardenDetail): EmptyStateModel | null {
  if (topology.systems.length > 0 || topology.nodes.length > 0) return null;
  return {
    headline: "This garden is ready",
    supporting: "Add a node to start monitoring it. You can create systems now or organize your nodes later.",
    action: "add-node",
  };
}

function systemsEmptyState(
  topology: GardenDetail,
  provisionedCount: number,
  onboardingCount: number,
): EmptyStateModel | null {
  if (topology.systems.length > 0 || topology.nodes.length === 0) return null;
  if (provisionedCount === 0 && onboardingCount > 0) {
    return {
      headline: "Setup in progress",
      supporting: setupCopy(onboardingCount, "garden"),
      action: null,
    };
  }
  return {
    headline: "No systems yet",
    supporting: "Systems group nodes that work together in one growing setup.",
    action: "new-system",
  };
}

function systemEmptyState(
  provisionedCount: number,
  onboardingCount: number,
): EmptyStateModel | null {
  if (provisionedCount > 0) return null;
  if (onboardingCount > 0) {
    return {
      headline: "Setup in progress",
      supporting: setupCopy(onboardingCount, "system"),
      action: null,
    };
  }
  return {
    headline: "No nodes yet",
    supporting: "This system is ready for its first node.",
    action: "add-node",
  };
}

export function setupCopy(count: number, scope: "garden" | "system"): string {
  if (count === 1) {
    return scope === "garden"
      ? "Your node is still being provisioned."
      : "This node is still being provisioned.";
  }
  return `${count} nodes are still being provisioned.`;
}

/**
 * The provisioned node count supplies grammar only. It never classifies the
 * waiting state — that comes from the canonical completeness facts.
 */
export function waitingCopy(provisionedCount: number): string {
  return provisionedCount === 1
    ? "Your node is set up — waiting for its first reading."
    : `${provisionedCount} nodes are set up — waiting for their first readings.`;
}

// ---------------------------------------------------------------------------
// Freshness
// ---------------------------------------------------------------------------

/**
 * Visible freshness comes from `last_contact_at` alone — never from
 * `generated_at`, a latest reading or the client fetch time.
 */
export function freshnessCopy(
  lastContactAt: string | null,
  provisionedCount: number,
  noContact: boolean,
): string | null {
  if (provisionedCount === 0) return null;
  if (!lastContactAt) return "No contact yet";
  const relative = formatRelativeTime(lastContactAt);
  return noContact ? `Last seen ${relative}` : `Updated ${relative}`;
}

// ---------------------------------------------------------------------------
// Node rows
// ---------------------------------------------------------------------------

/**
 * Rows follow topology order and are enriched by the node list. Board names,
 * firmware and config-derived capabilities are deliberately excluded: the only
 * secondary role this contract allows is `Camera`.
 */
export function nodeRows(
  summaries: GardenNodeSummary[],
  nodes: NodeListItem[],
  nodeAvailability: NodeAvailability = "ready",
  assessedNodes: GardenHealthNode[] = [],
  current = true,
): NodeRowModel[] {
  const assessments = new Map(assessedNodes.map((node) => [node.node_id, node.living]));
  const byId = new Map(nodes.map((node) => [node.node_id, node]));
  return summaries.map((summary) => {
    const live = nodeAvailability === "ready" ? byId.get(summary.node_id) : undefined;
    const provisioningState = live?.provisioning_state ?? summary.provisioning_state;
    const provisioned = provisioningState === "provisioned";
    const hasCamera = isCameraCapable(live);
    return {
      nodeId: summary.node_id,
      name: summary.name ?? live?.name ?? summary.node_id.slice(0, 8),
      role: hasCamera ? "Camera" : null,
      livingLabel: provisioned ? presentLiving(assessments.get(summary.node_id), current).label : null,
      connectivity: live && current ? live.connectivity_status : null,
      freshness: live?.last_seen_at ? formatRelativeTime(live.last_seen_at) : null,
      href: provisioned
        ? `/nodes/${summary.node_id}`
        : `/onboarding/${summary.node_id}`,
      cameraHref: provisioned && hasCamera
        ? `/nodes/${summary.node_id}/camera`
        : null,
    };
  });
}

// ---------------------------------------------------------------------------
// Shared helpers
// ---------------------------------------------------------------------------

export function countCopy(count: number, singular: string): string {
  return `${count} ${count === 1 ? singular : `${singular}s`}`;
}

export function errorText(error: unknown, fallback: string): string {
  return error instanceof ApiClientError ? error.message : fallback;
}

function isProvisioned(node: GardenNodeSummary): boolean {
  return node.provisioning_state === "provisioned";
}

function isOnboarding(node: GardenNodeSummary): boolean {
  return node.provisioning_state === "onboarding"
    || node.provisioning_state === "discovered";
}

/** The Hub's topology and inventory order take precedence over response
 * arrival order. A move cannot leak a channel into another parent. */
export function scopeMembers(garden: GardenDetail, systemId?: string) {
  const provisioned = garden.nodes.filter(node => node.provisioning_state === "provisioned");
  const owners: (string | null)[] = garden.systems.map(system => system.system_id);
  if (systemId === undefined) owners.push(null);
  return owners.filter(id => systemId === undefined || systemId === id)
    .flatMap(id => provisioned.filter(node => node.system_id === id));
}
