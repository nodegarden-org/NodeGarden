import { fleetKeys } from "./fleetKeys";
import {
  useQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import {
  getNodes,
  getNode,
  getDiscoveredNodes,
  patchNode,
  findNode,
} from "../api/nodes";
import { gardenKeys } from "./useGardens";
import { alertKeys } from "./useAlerts";
import { gardenHealthKeys } from "./useGardenHealth";
import { nodeDetailKeys } from "./nodeDetailKeys";

// ---------------------------------------------------------------------------
// Query key factory
// ---------------------------------------------------------------------------

type NodeFilters = Parameters<typeof getNodes>[0];

export const nodeKeys = {
  all:        ["nodes"] as const,
  lists:      () => [...nodeKeys.all, "list"] as const,
  list:       (f?: NodeFilters) => [...nodeKeys.lists(), f ?? {}] as const,
  detail:     (id: string) => nodeDetailKeys.node(id),
  discovered: () => [...nodeKeys.all, "discovered"] as const,
};

// ---------------------------------------------------------------------------
// Query hooks
// ---------------------------------------------------------------------------

export function useNodes(filters?: NodeFilters) {
  return useQuery({
    queryKey: nodeKeys.list(filters),
    queryFn: () => getNodes(filters),
  });
}

export function useNode(nodeId: string, verifyRegistration = false) {
  return useQuery({
    queryKey: nodeKeys.detail(nodeId),
    refetchOnMount: verifyRegistration ? "always" : true,
    queryFn: () => getNode(nodeId),
  });
}

export function useDiscoveredNodes() {
  return useQuery({
    queryKey: nodeKeys.discovered(),
    queryFn: getDiscoveredNodes,
    refetchOnMount: "always",
    retry: false,
    refetchInterval: 5_000,
  });
}

// ---------------------------------------------------------------------------
// Mutation hooks
// ---------------------------------------------------------------------------

export function usePatchNode(options?: { networkMode: "always"; retry: false }) {
  const qc = useQueryClient();
  return useMutation({
    ...options,
    mutationFn: ({
      nodeId,
      update,
    }: {
      nodeId: string;
      update: Parameters<typeof patchNode>[1];
    }) => patchNode(nodeId, update),
    onSuccess: (_data, { nodeId }) => {
      qc.invalidateQueries({queryKey:fleetKeys.all});
      qc.invalidateQueries({ queryKey: nodeKeys.lists() });
      qc.invalidateQueries({ queryKey: nodeKeys.detail(nodeId) });
      qc.invalidateQueries({ queryKey: gardenKeys.all });
      qc.invalidateQueries({ queryKey: gardenHealthKeys.detail() });
      qc.invalidateQueries({ queryKey: alertKeys.rules() });
      qc.invalidateQueries({ queryKey: alertKeys.impactPreviews() });
    },
  });
}

export function useFindNode() {
  return useMutation({
    mutationFn: (nodeId: string) => findNode(nodeId),
  });
}
