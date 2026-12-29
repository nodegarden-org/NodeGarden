import { apiJsonRequest } from "./client";
import type { PaginatedResponse } from "./types";
import type { ActionAvailability } from "./nodeDetail";

export type NodeCommand = {
  command_id: string;
  node_id: string;
  cmd_type: string;
  delivery_status: "pending" | "sent" | "completed" | "failed" | "expired" | "superseded";
  ack_status: "applied" | "rejected" | "started" | "already_current" | "captured" | null;
  ack_reason: string | null;
  origin: string;
  expects_ack: boolean;
  restart_expected: boolean;
  config_version: number | null;
  retry_count: number;
  retry_of_command_id: string | null;
  delivery_attempts: number;
  failure_reason: string | null;
  created_at: string;
  last_sent_at: string | null;
  acked_at: string | null;
  terminal_at: string | null;
  expires_at: string | null;
  retry: ActionAvailability;
};

/**
 * Command detail adds the request and acknowledgement payloads the hub stored
 * for this command. Both are canonical wire evidence, not a database row dump.
 */
export type NodeCommandDetail = NodeCommand & {
  payload: Record<string, unknown> | null;
  ack_payload: Record<string, unknown> | null;
};

export type CommandCursor = {
  before_created_at: string;
  before_command_id: string;
};

export function getNodeCommands(
  nodeId: string,
  params?: {
    cmdType?: string;
    deliveryStatus?: string;
    active?: boolean;
    limit?: number;
    beforeCreatedAt?: string;
    beforeCommandId?: string;
  },
) {
  return apiJsonRequest<PaginatedResponse<NodeCommand, CommandCursor>>(
    `/nodes/${nodeId}/commands`,
    {
      params: {
        cmd_type: params?.cmdType,
        delivery_status: params?.deliveryStatus,
        active: params?.active,
        limit: params?.limit,
        before_created_at: params?.beforeCreatedAt,
        before_command_id: params?.beforeCommandId,
      },
    },
  );
}

export function getNodeCommand(nodeId: string, commandId: string) {
  return apiJsonRequest<NodeCommandDetail>(
    `/nodes/${nodeId}/commands/${commandId}`,
  );
}

export function retryCommand(nodeId: string, commandId: string) {
  return apiJsonRequest<NodeCommand>(
    `/nodes/${nodeId}/commands/${commandId}/retry`,
    { method: "POST" },
  );
}
