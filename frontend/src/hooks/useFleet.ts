import { useContext, useEffect, useState } from "react";
import {
  onlineManager, queryOptions, useQuery, useQueryClient,
  type QueryState, type UseQueryResult,
} from "@tanstack/react-query";
import { getFleet, type FleetFilters, type FleetResponse } from "../api/fleet";
import { WSContext, type WSContextValue } from "../providers/WebSocketContext";
import { fleetKeys } from "./fleetKeys";
import { livingCurrent } from "./useLivingCurrent";

export function fleetQueryOptions(filters?: FleetFilters) {
  return queryOptions({
    queryKey: fleetKeys.list(filters),
    queryFn: ({ signal }) => getFleet(filters, signal),
    // Reconfirm on entry and filter changes, even when a list is cached.
    staleTime: 0,
    retry: false,
  });
}

export function fleetReadState(
  read: UseQueryResult<FleetResponse>,
  other: QueryState<FleetResponse> | undefined,
  connection: Pick<WSContextValue, "status" | "reconnectedAt"> | null,
  onlineSince: number | null,
  headerAtEntry?: number,
) {
  const unavailable = connection?.status === "reconnecting" || onlineSince === null
    || read.isPaused || read.isError;
  const connectedAt = Math.max(onlineSince ?? 0, connection?.reconnectedAt ?? 0);
  const current = connection !== null && onlineSince !== null && read.isFetchedAfterMount
    && livingCurrent(connection.status, connectedAt, [read]);

  // Only counts are Hub-wide. Never pretend the other list answers this filter.
  const latest = other?.data && other.dataUpdatedAt > read.dataUpdatedAt ? other : read;
  const counts = latest.data?.counts;
  const carried = !unavailable && read.isFetching && connection?.status === "connected"
    && headerAtEntry === latest.dataUpdatedAt && latest.dataUpdatedAt >= connectedAt
    && latest.dataUpdatedAt > Math.max(read.errorUpdatedAt, other?.errorUpdatedAt ?? 0);
  return {
    unavailable,
    historical: !!read.data && !current,
    counts,
    countsHistorical: !!counts && !carried && (latest !== read || !current),
  };
}

export function useFleet(filters?: FleetFilters) {
  const client = useQueryClient();
  const connection = useContext(WSContext);
  const [onlineSince, setOnlineSince] = useState<number | null>(() => onlineManager.isOnline() ? 0 : null);
  // An offline browser may leave the WebSocket open. React Query refreshes
  // active stale reads on return, but the cached answer must wait for REST.
  useEffect(() => onlineManager.subscribe(online => {
    if (!online) {
      void client.cancelQueries({ queryKey: fleetKeys.lists() });
      void client.invalidateQueries({ queryKey: fleetKeys.lists(), refetchType: "none" });
    }
    setOnlineSince(online ? Date.now() : null);
  }), [client]);

  const attention = !!filters?.attention;
  const otherKey = fleetKeys.list(attention ? undefined : { attention: true });
  const other = client.getQueryState<FleetResponse>(otherKey);
  // Nodes and Firmware share the same global counts. Keep a confirmed header
  // in place while opening the next tab, never across a failed refresh.
  const [entry] = useState(() => {
    const here = client.getQueryState<FleetResponse>(fleetKeys.list(filters));
    const latest = !here || (other && other.dataUpdatedAt > here.dataUpdatedAt) ? other : here;
    if (!latest?.data || latest.status !== "success" || latest.isInvalidated) return;
    return { attention, at: latest.dataUpdatedAt };
  });
  const read = useQuery(fleetQueryOptions(filters));
  const headerAtEntry = entry?.attention === attention ? entry.at : undefined;
  return { ...read, ...fleetReadState(read, other, connection, onlineSince, headerAtEntry) };
}
