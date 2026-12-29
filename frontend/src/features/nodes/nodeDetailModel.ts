import { ApiClientError } from "../../api/client";
import type {
  ActionAvailability,
  AppliedRevisionIdentity,
  MeasurementInventoryResponse,
  NodeAssessmentResponse,
  NodeSnapshot,
} from "../../api/nodeDetail";

export type AppliedIdentitySource = "snapshot" | "inventory" | "assessment";
export type AppliedReconciliationState = "correlated" | "reconciling" | "insufficient_identity";
export type AppliedReconciliation = {
  state: AppliedReconciliationState;
  correlated_sources: AppliedIdentitySource[];
  unresolved_sources: AppliedIdentitySource[];
};

const UNKNOWN_IDENTITY: AppliedRevisionIdentity = {
  applied_revision_status: "unknown",
  applied_version: null,
};

export function snapshotAppliedIdentity(snapshot: NodeSnapshot): AppliedRevisionIdentity {
  return snapshot.config ?? UNKNOWN_IDENTITY;
}

function sameConclusiveIdentity(a: AppliedRevisionIdentity, b: AppliedRevisionIdentity): boolean {
  if (a.applied_revision_status === "unknown" || b.applied_revision_status === "unknown") return false;
  if (a.applied_revision_status !== b.applied_revision_status) return false;
  return a.applied_revision_status === "absent" || a.applied_version === b.applied_version;
}

export function reconcileAppliedRevisions(input: {
  snapshot: AppliedRevisionIdentity;
  inventory: AppliedRevisionIdentity;
  assessment: AppliedRevisionIdentity;
}): AppliedReconciliation {
  const entries = Object.entries(input) as [AppliedIdentitySource, AppliedRevisionIdentity][];
  const conclusive = entries.filter(([, identity]) => identity.applied_revision_status !== "unknown");
  const unresolved = entries
    .filter(([, identity]) => identity.applied_revision_status === "unknown")
    .map(([source]) => source);

  if (conclusive.length === 0) {
    return { state: "insufficient_identity", correlated_sources: [], unresolved_sources: unresolved };
  }

  const reference = conclusive[0][1];
  const conflict = conclusive.some(([, identity]) => !sameConclusiveIdentity(reference, identity));
  if (conflict) {
    return { state: "reconciling", correlated_sources: [], unresolved_sources: unresolved };
  }

  const snapshotUnknown = input.snapshot.applied_revision_status === "unknown";
  const evaluationPairAgrees = sameConclusiveIdentity(input.inventory, input.assessment);
  if (snapshotUnknown && evaluationPairAgrees) {
    return {
      state: "correlated",
      correlated_sources: ["inventory", "assessment"],
      unresolved_sources: ["snapshot"],
    };
  }

  // Inventory and Assessment are evaluation resources. If either cannot name
  // the Applied identity while another resource can, that response must be
  // reconciled; a known version is never copied into it in the client.
  if (
    input.inventory.applied_revision_status === "unknown"
    || input.assessment.applied_revision_status === "unknown"
  ) {
    return { state: "reconciling", correlated_sources: [], unresolved_sources: unresolved };
  }

  return {
    state: "correlated",
    correlated_sources: entries.map(([source]) => source),
    unresolved_sources: [],
  };
}

export type ResourcePresentationState =
  | "loading"
  | "current"
  | "stale_due_to_error"
  | "error_without_data"
  | "reconciling";

export function resourcePresentationState(input: {
  hasData: boolean;
  isPending: boolean;
  isError: boolean;
  isReconciling?: boolean;
}): ResourcePresentationState {
  if (input.isReconciling && input.hasData) return "reconciling";
  if (input.isPending && !input.hasData) return "loading";
  if (input.isError) return input.hasData ? "stale_due_to_error" : "error_without_data";
  return input.hasData ? "current" : "loading";
}

export type NodeTabId = "readings" | "camera" | "config" | "node-info";
export type NodeTabCapability = {
  id: NodeTabId;
  state: "usable" | "unavailable" | "absent";
  reason_code: string | null;
  reason_message: string | null;
};
export type NodeTabRoster = {
  capabilities: Record<NodeTabId, NodeTabCapability>;
  /** Absent capabilities are deliberately not part of the visible roster. */
  tabs: NodeTabCapability[];
};

const TAB_ORDER: NodeTabId[] = ["readings", "camera", "config", "node-info"];

type CapabilityResource<T> =
  | { state: "loading" }
  | { state: "error"; data?: T }
  | { state: "ready"; data: T };

export function buildNodeTabRoster(input: {
  provisioning_state: NodeSnapshot["provisioning_state"];
  inventory: CapabilityResource<MeasurementInventoryResponse>;
  applied_camera: CapabilityResource<"present" | "absent">;
}): NodeTabRoster {
  const readings = readingsCapability(input.inventory);
  const camera = cameraCapability(input.applied_camera);
  const provisioned = input.provisioning_state === "provisioned";
  const config = capability("config", provisioned ? "usable" : "absent");
  const nodeInfo = capability("node-info", provisioned ? "usable" : "absent");
  const capabilities = { readings, camera, config, "node-info": nodeInfo };
  return {
    capabilities,
    tabs: TAB_ORDER.map((id) => capabilities[id]).filter((tab) => tab.state !== "absent"),
  };
}

function readingsCapability(resource: CapabilityResource<MeasurementInventoryResponse>): NodeTabCapability {
  if (resource.state === "loading") {
    return capability("readings", "unavailable", "capability_loading", "Measurement capability is loading.");
  }
  if (resource.state === "error" && !resource.data) {
    return capability("readings", "unavailable", "inventory_unavailable", "Measurement capability is unavailable.");
  }
  const inventory = resource.data!;
  if (inventory.applied_revision_status === "absent") return capability("readings", "absent");
  if (inventory.coverage.status === "unknown") {
    return capability("readings", "unavailable", "coverage_unknown", "Applied measurement coverage is unavailable.");
  }
  return capability("readings", inventory.items.length > 0 ? "usable" : "absent");
}

function cameraCapability(resource: CapabilityResource<"present" | "absent">): NodeTabCapability {
  if (resource.state === "ready") {
    return capability("camera", resource.data === "present" ? "usable" : "absent");
  }
  if (resource.state === "error" && resource.data) {
    return capability("camera", resource.data === "present" ? "usable" : "absent");
  }
  return capability(
    "camera",
    "unavailable",
    resource.state === "loading" ? "capability_loading" : "applied_config_unavailable",
    resource.state === "loading" ? "Camera capability is loading." : "Applied camera capability is unavailable.",
  );
}

function capability(
  id: NodeTabId,
  state: NodeTabCapability["state"],
  reason_code: string | null = null,
  reason_message: string | null = null,
): NodeTabCapability {
  return { id, state, reason_code, reason_message };
}

export type TabSelectionResolution = {
  active_tab: NodeTabId;
  requested_tab_valid: boolean;
  needs_history_replace: boolean;
};

export function resolveNodeTabSelection(
  requested: NodeTabId | null,
  roster: NodeTabRoster,
  current: NodeTabId | null = null,
): TabSelectionResolution {
  const usable = roster.tabs.filter((tab) => tab.state === "usable").map((tab) => tab.id);
  const fallback = usable[0] ?? "node-info";

  // A current user selection wins over a newly-arriving earlier capability.
  if (current && usable.includes(current)) {
    return { active_tab: current, requested_tab_valid: requested === null || requested === current, needs_history_replace: false };
  }
  if (current) {
    const currentIndex = TAB_ORDER.indexOf(current);
    const next = [
      ...TAB_ORDER.slice(currentIndex + 1),
      ...TAB_ORDER.slice(0, currentIndex),
    ].find((id) => usable.includes(id)) ?? fallback;
    return {
      active_tab: next,
      requested_tab_valid: false,
      needs_history_replace: true,
    };
  }
  if (requested && usable.includes(requested)) {
    return { active_tab: requested, requested_tab_valid: true, needs_history_replace: false };
  }
  return {
    active_tab: fallback,
    requested_tab_valid: requested === null,
    needs_history_replace: requested !== null || current !== null,
  };
}

export type NodeRouteState =
  | { state: "loading" }
  | { state: "not_found" }
  | { state: "error" }
  | { state: "redirect_onboarding"; to: string }
  | { state: "detail" };

export function deriveNodeRouteState(input: {
  nodeId: string;
  snapshot?: NodeSnapshot;
  isPending: boolean;
  error: unknown;
}): NodeRouteState {
  if (input.isPending && !input.snapshot) return { state: "loading" };
  if (input.error) {
    const isNotFound = input.error instanceof ApiClientError
      ? input.error.kind === "not_found"
      : typeof input.error === "object"
        && input.error !== null
        && (input.error as { kind?: unknown }).kind === "not_found";
    if (isNotFound) return { state: "not_found" };
    if (!input.snapshot) return { state: "error" };
  }
  if (!input.snapshot) return { state: "loading" };
  if (input.snapshot.provisioning_state !== "provisioned") {
    return { state: "redirect_onboarding", to: `/onboarding/${encodeURIComponent(input.nodeId)}` };
  }
  return { state: "detail" };
}

export function isActionActivatable(
  action: ActionAvailability,
  kind: "command" | "read_only" = "command",
): boolean {
  if (kind === "read_only") return action.availability === "read_only";
  return action.availability === "immediate" || action.availability === "queued_until_contact";
}

export function actionWillQueue(action: ActionAvailability): boolean {
  return action.availability === "queued_until_contact";
}

// The same public node ID and Applied version can recur after replacement.
// Never attach a previous registration's facts to the new identity.
export function registrationConflict(
  snapshot?: NodeSnapshot,
  inventory?: MeasurementInventoryResponse,
  assessment?: NodeAssessmentResponse,
): boolean {
  return Boolean(snapshot && [inventory, assessment].some((read) => read && (
    read.node_id !== snapshot.node_id || read.registration_id !== snapshot.registration_id
  )));
}

export function identitiesForResources(input: {
  snapshot: NodeSnapshot;
  inventory: MeasurementInventoryResponse;
  assessment: NodeAssessmentResponse;
}) {
  return {
    snapshot: snapshotAppliedIdentity(input.snapshot),
    inventory: input.inventory,
    assessment: input.assessment,
  };
}
