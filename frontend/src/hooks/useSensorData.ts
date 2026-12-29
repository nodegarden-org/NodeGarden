import { useQuery } from "@tanstack/react-query";
import { getLatestReadings, getSensorHistory } from "../api/sensors";

// ---------------------------------------------------------------------------
// Query key factory
// ---------------------------------------------------------------------------

export const sensorKeys = {
  all:     ["sensors"] as const,
  latestRoot: () => [...sensorKeys.all, "latest"] as const,
  latest:  (scope?: Parameters<typeof getLatestReadings>[0]) =>
    [...sensorKeys.latestRoot(), scope ?? {}] as const,
  // Prefix key matching all history queries for a node (any measurement).
  // React Query invalidates by prefix, so invalidating this key
  // refetches every measurement chart for the node.
  historyNode: (nodeId: string) =>
    [...sensorKeys.all, "history", nodeId] as const,
  history: (params: Parameters<typeof getSensorHistory>[0]) =>
    [
      ...sensorKeys.historyNode(params.nodeId),
      {
        measurementId: params.measurementId ?? "all",
        start: params.start,
        end: params.end,
        resolution: params.resolution ?? "auto",
      },
    ] as const,
};

// ---------------------------------------------------------------------------
// Query hooks
// ---------------------------------------------------------------------------

export function useLatestReadings(scope?: Parameters<typeof getLatestReadings>[0]) {
  return useQuery({
    queryKey: sensorKeys.latest(scope),
    queryFn: () => getLatestReadings(scope),
  });
}

export function useSensorHistory(
  params: Parameters<typeof getSensorHistory>[0],
  options: {
    enabled: boolean;
    identity: string;
    /** Shift only a rolling window when the debounced node invalidation fires. */
    window: () => { start: string; end: string };
  },
) {
  return useQuery({
    queryKey: [...sensorKeys.history(params), options.identity],
    queryFn: async ({ signal }) => {
      const window = options.window();
      const response = await getSensorHistory({ ...params, ...window }, signal);
      return { response, window };
    },
    gcTime: 30_000,
    retry: false,
    enabled: options.enabled,
    // Default staleTime applies (30s). A WebSocket sensor_reading
    // event invalidates this query, which triggers a refetch so
    // open charts stay live. The 1s debounce on the event prevents
    // a refetch storm when many readings arrive together.
  });
}
