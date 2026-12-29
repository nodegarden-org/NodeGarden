import { useQuery } from "@tanstack/react-query";
import { getGardenHealth } from "../api/gardenHealth";

export const gardenHealthKeys = {
  all: ["gardenHealth"] as const,
  detail: () => [...gardenHealthKeys.all, "detail"] as const,
};

// Measurement liveness can become stale through time alone. Match the Hub's
// 30-second liveness evaluation cadence and the shared query staleTime with
// one bounded Overview-level revalidation timer.
export const GARDEN_HEALTH_REFETCH_INTERVAL_MS = 30_000;

export const gardenHealthQueryOptions = {
  queryKey: gardenHealthKeys.detail(),
  queryFn: getGardenHealth,
  // The frozen Overview contract is authoritative; do not recreate it from
  // nodes, alerts, config sync, or readings when this request is unavailable.
  retry: false,
  refetchInterval: GARDEN_HEALTH_REFETCH_INTERVAL_MS,
};

export function useGardenHealth() {
  return useQuery(gardenHealthQueryOptions);
}
