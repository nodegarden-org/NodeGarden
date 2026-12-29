import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { pushConfig, validateConfig, type ConfigPayload } from "../api/nodeConfig";
import { getNodeConfigRevision, getNodeConfigRevisions } from "../api/nodeDetail";
import { configStateKeys } from "./useAnalogScaling";
import { nodeDetailKeys } from "./nodeDetailKeys";
import { nodeKeys } from "./useNodes";

export function useValidateConfig(nodeId: string) {
  return useMutation({
    mutationFn: (config: ConfigPayload) => validateConfig(nodeId, config),
  });
}

export function useConfigRevisions(nodeId: string) {
  return useQuery({
    queryKey: nodeDetailKeys.configRevisions(nodeId),
    queryFn: () => getNodeConfigRevisions(nodeId),
    enabled: Boolean(nodeId),
  });
}

export function useConfigRevisionDetail(
  nodeId: string,
  version: number | null,
) {
  return useQuery({
    queryKey: nodeDetailKeys.configRevision(nodeId, version),
    queryFn: () => getNodeConfigRevision(nodeId, version!),
    enabled: Boolean(nodeId) && version !== null,
  });
}

export function usePushConfig(nodeId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (config: ConfigPayload) => pushConfig(nodeId, config),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: configStateKeys.detail(nodeId) });
      queryClient.invalidateQueries({ queryKey: nodeKeys.detail(nodeId) });
      queryClient.invalidateQueries({ queryKey: nodeDetailKeys.assessment(nodeId) });
      queryClient.invalidateQueries({ queryKey: nodeDetailKeys.inventory(nodeId) });
      queryClient.invalidateQueries({ queryKey: nodeDetailKeys.configRevisions(nodeId) });
      queryClient.invalidateQueries({ queryKey: nodeKeys.lists() });
    },
  });
}
