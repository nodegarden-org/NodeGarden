import { useContext, useSyncExternalStore } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { nodeDetailKeys } from "./nodeDetailKeys";
import { gardenHealthKeys } from "./useGardenHealth";
import { WSContext, type ConnectionStatus } from "../providers/WebSocketContext";

type Read = {
  isSuccess: boolean;
  isPaused: boolean;
  failureCount: number;
  dataUpdatedAt: number;
};

// Compare REST cache writes with the connection boundary only. The Hub
// determines measurement freshness, including any deliberate pauses.
export function livingCurrent(status: ConnectionStatus, reconnectedAt: number, reads: Read[]) {
  return status === "connected" && reads.length > 0 && reads.every((read) =>
    read.isSuccess && !read.isPaused && read.failureCount === 0
    && read.dataUpdatedAt >= reconnectedAt);
}

export function useLivingCurrent(...reads: Read[]) {
  return useNodeLivingCurrent(undefined, ...reads);
}

export function useNodeLivingCurrent(nodeId: string | undefined, ...reads: Read[]) {
  const connection = useContext(WSContext);
  const client = useQueryClient();
  // An explicit invalidation survives navigation. An ordinary interval
  // refresh or an expired staleTime alone does not revoke Hub evidence.
  const keys = nodeId === undefined
    ? [gardenHealthKeys.detail()]
    : [nodeDetailKeys.node(nodeId), nodeDetailKeys.inventory(nodeId), nodeDetailKeys.assessment(nodeId)];
  const invalidated = () => keys.some((key) => client.getQueryState(key)?.isInvalidated);
  const pending = useSyncExternalStore(client.getQueryCache().subscribe, invalidated, invalidated);
  return connection !== null && !pending && livingCurrent(connection.status, connection.reconnectedAt, reads);
}
