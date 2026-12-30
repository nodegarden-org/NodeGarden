import { apiJsonRequest } from "./client";
import type {
  ListResponse,
  NodeListItem,
  DiscoveredNodeItem,
  CommandAcceptedResponse,
} from "./types";
import type { NodeSnapshot } from "./nodeDetail";
import type { ConfigPayload } from "./nodeConfig";

// ---------------------------------------------------------------------------
// Config state (with device list)
// ---------------------------------------------------------------------------

export type ConfiguredDevice = {
  pin: number | null;
  type: string;
  rom?: string | null;
  params?: Record<string, unknown> | null;
};

export type NodeConfigStateFull = {
  sync_status: "no_config" | "unknown" | "pending_delivery" | "pending_ack" | "in_sync" | "rejected";
  desired_version: number | null;
  sent_version: number | null;
  applied_version: number | null;
  rejected_version: number | null;
  confirmation_source: string | null;
  reject_reason?: string | null;
  desired_config: ConfigPayload | null;
};

/** Full desired-config state. Applied payloads are loaded by immutable revision. */
export function getNodeConfigState(nodeId: string) {
  return apiJsonRequest<NodeConfigStateFull>(`/nodes/${nodeId}/config`);
}

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

export function getNodes(filters?: {
  gardenId?: string;
  systemId?: string;
  provisioningState?: string;
  connectivityStatus?: string;
  unassigned?: boolean;
}) {
  return apiJsonRequest<ListResponse<NodeListItem>>("/nodes", {
    params: {
      garden_id: filters?.gardenId,
      system_id: filters?.systemId,
      provisioning_state: filters?.provisioningState,
      connectivity_status: filters?.connectivityStatus,
      unassigned: filters?.unassigned ? "true" : undefined,
    },
  });
}

export function getNode(nodeId: string) {
  return apiJsonRequest<NodeSnapshot>(`/nodes/${nodeId}`);
}

export function getDiscoveredNodes() {
  return apiJsonRequest<ListResponse<DiscoveredNodeItem>>("/nodes/discovered");
}

// ---------------------------------------------------------------------------
// Mutations
// ---------------------------------------------------------------------------

export function patchNode(
  nodeId: string,
  update: {
    expected_registration_id?: string;
    expected_identity?: Pick<NodeSnapshot,"name" | "garden_id" | "system_id">;
    name?: string;
    garden_id?: string;
    system_id?: string | null;
    /**
     * Establishes the board by hand, and only that way: the hub records the
     * identity as `manual` and refuses the change outright on a node that
     * reported its own board. It is the fallback for firmware too old to
     * report one, never an override.
     */
    board_profile_id?: string;
  },
) {
  return apiJsonRequest<NodeSnapshot>(`/nodes/${nodeId}`, {
    method: "PATCH",
    body: update,
  });
}

export type MediaRemovals = {
  cleanup_pending: number;
  recovery_pending: number;
  items: Array<{
    node_id: string;
    registration_id: string;
    state: "media_removal_started" | "media_restore_pending" | "media_removal_cancelled";
  }>;
};

export function getMediaRemovals(signal?: AbortSignal) {
  return apiJsonRequest<MediaRemovals>("/nodes/removal/media", { cache: "no-store", signal });
}

export function deleteNode(nodeId: string, registrationId: string) {
  return apiJsonRequest<void | { media_state: "media_cleanup_pending" }>(`/nodes/${nodeId}`, {
    method: "DELETE", params: { expected_registration_id: registrationId },
  });
}

export function findNode(nodeId: string) {
  return apiJsonRequest<CommandAcceptedResponse>(
    `/nodes/${nodeId}/commands/find`,
    { method: "POST" },
  );
}
