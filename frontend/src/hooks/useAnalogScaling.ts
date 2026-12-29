import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getAnalogScalingStatus,
  captureAnchor,
  applyScaling,
  resetScaling,
  type ApplyBody,
} from "../api/analogScaling";
import { getNodeConfigState } from "../api/nodes";
import { nodeKeys } from "./useNodes";
import { nodeDetailKeys } from "./nodeDetailKeys";

// ---------------------------------------------------------------------------
// Query keys
// ---------------------------------------------------------------------------

export const scalingKeys = {
  all: ["analogScaling"] as const,
  status: (nodeId: string, deviceId: string) =>
    [...scalingKeys.all, nodeId, deviceId] as const,
};

export const configStateKeys = {
  detail: (nodeId: string) => nodeDetailKeys.config(nodeId),
};

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

export function useNodeConfigState(nodeId: string) {
  return useQuery({
    queryKey: configStateKeys.detail(nodeId),
    queryFn: () => getNodeConfigState(nodeId),
  });
}

export function useAnalogScalingStatus(
  nodeId: string,
  deviceId: string,
  enabled = true,
) {
  return useQuery({
    queryKey: scalingKeys.status(nodeId, deviceId),
    queryFn: () => getAnalogScalingStatus(nodeId, deviceId),
    enabled,
  });
}

// ---------------------------------------------------------------------------
// Mutations
// ---------------------------------------------------------------------------

export function useCaptureAnchor(nodeId: string, deviceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (point: "dry" | "wet") => captureAnchor(nodeId, deviceId, point),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: scalingKeys.status(nodeId, deviceId) });
    },
  });
}

export function useApplyScaling(nodeId: string, deviceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ApplyBody) => applyScaling(nodeId, deviceId, body),
    onSuccess: () => {
      // Apply pushes a new config → node leaves in_sync until it acks.
      qc.invalidateQueries({ queryKey: scalingKeys.status(nodeId, deviceId) });
      qc.invalidateQueries({ queryKey: configStateKeys.detail(nodeId) });
      qc.invalidateQueries({ queryKey: nodeKeys.detail(nodeId) });
      qc.invalidateQueries({ queryKey: nodeDetailKeys.assessment(nodeId) });
      qc.invalidateQueries({ queryKey: nodeDetailKeys.inventory(nodeId) });
      qc.invalidateQueries({ queryKey: nodeDetailKeys.configRevisions(nodeId) });
    },
  });
}

export function useResetScaling(nodeId: string, deviceId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => resetScaling(nodeId, deviceId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: scalingKeys.status(nodeId, deviceId) });
    },
  });
}
