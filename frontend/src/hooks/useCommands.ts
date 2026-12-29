import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getNodeCommand,
  getNodeCommands,
  retryCommand,
  type NodeCommandDetail,
} from "../api/commands";
import { nodeKeys } from "./useNodes";
import { nodeDetailKeys } from "./nodeDetailKeys";

export const commandKeys = {
  all: ["commands"] as const,
  node: (nodeId: string) => nodeDetailKeys.commands(nodeId),
  list: (nodeId: string, filters?: Parameters<typeof getNodeCommands>[1]) =>
    [...commandKeys.node(nodeId), "list", filters ?? {}] as const,
  detail: (nodeId: string, commandId: string) =>
    [...commandKeys.node(nodeId), "detail", commandId] as const,
};

export function useNodeCommands(
  nodeId: string,
  filters?: Parameters<typeof getNodeCommands>[1],
  enabled = true,
) {
  return useQuery({
    queryKey: commandKeys.list(nodeId, filters),
    queryFn: () => getNodeCommands(nodeId, filters),
    enabled,
  });
}

/**
 * Paged command history. Pages follow the hub's own composite cursor — the
 * client never re-sorts loaded pages or guesses the next one.
 */
export function useNodeCommandHistory(
  nodeId: string,
  filters?: Parameters<typeof getNodeCommands>[1],
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: commandKeys.list(nodeId, filters),
    queryFn: ({ pageParam }) => getNodeCommands(nodeId, {
      ...filters,
      beforeCreatedAt: pageParam?.before_created_at,
      beforeCommandId: pageParam?.before_command_id,
    }),
    initialPageParam: null as { before_created_at: string; before_command_id: string } | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
    enabled: Boolean(nodeId) && enabled,
  });
}

/**
 * Command payload/ack detail, loaded only for a command the user opened.
 *
 * `refetchInterval` is for callers watching a command they are waiting on.
 * Lifecycle changes already arrive as `command_status_changed` and invalidate
 * this key, so polling is a floor under a dropped socket rather than the
 * primary mechanism — pass `false` (the default) and the socket does the work.
 */
export function useNodeCommandDetail(
  nodeId: string,
  commandId: string | null,
  /**
   * A number, or a decision made from the command last loaded — which is how
   * a caller stops polling a command the hub has finished with, without
   * holding a second copy of its status to check against.
   */
  refetchInterval:
    | number
    | false
    | ((command: NodeCommandDetail | undefined) => number | false) = false,
) {
  return useQuery({
    queryKey: commandKeys.detail(nodeId, commandId ?? ""),
    queryFn: () => getNodeCommand(nodeId, commandId!),
    enabled: Boolean(nodeId) && Boolean(commandId),
    refetchInterval:
      typeof refetchInterval === "function"
        ? (query) => refetchInterval(query.state.data)
        : refetchInterval,
    // Commands are scoped to the node's registration generation, so a 404 is
    // an answer — "not for this node any more" — and retrying it only delays
    // the caller learning that.
    retry: (failureCount, error) =>
      (error as { status?: number } | null)?.status === 404
        ? false
        : failureCount < 3,
  });
}

export function useRetryCommand(nodeId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (commandId: string) => retryCommand(nodeId, commandId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: commandKeys.node(nodeId) });
      qc.invalidateQueries({ queryKey: nodeKeys.detail(nodeId) });
    },
  });
}
