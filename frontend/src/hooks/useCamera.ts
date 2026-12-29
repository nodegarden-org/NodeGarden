import { settingsKeys } from "./useSettings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createTimelapse,
  deleteTimelapse,
  getCameraStorage,
  getSnapshots,
  getTimelapse,
  getTimelapses,
  requestManualSnapshot,
  type SnapshotListParams,
} from "../api/camera";
import { commandKeys } from "./useCommands";

/**
 * Camera query keys.
 *
 * `latest`, `snapshots`, `timelapses`, `timelapse` and `storage` are separate
 * families so a single camera event invalidates exactly the resource it
 * describes instead of refetching the whole surface.
 */
export const cameraKeys = {
  all: (nodeId: string) => ["camera", nodeId] as const,
  latest: (nodeId: string) => [...cameraKeys.all(nodeId), "latest"] as const,
  snapshots: (nodeId: string) => [...cameraKeys.all(nodeId), "snapshots"] as const,
  snapshotList: (nodeId: string, params?: SnapshotListParams) =>
    [...cameraKeys.snapshots(nodeId), params ?? null] as const,
  timelapses: (nodeId: string) => [...cameraKeys.all(nodeId), "timelapses"] as const,
  timelapse: (nodeId: string, timelapseId: string) =>
    [...cameraKeys.timelapses(nodeId), timelapseId] as const,
  storage: (nodeId: string) => [...cameraKeys.all(nodeId), "storage"] as const,
};

/**
 * The newest snapshot record of any status.
 *
 * It answers "what did the camera last do", which is what separates
 * `waiting for the first image` from `the latest fetch failed`.
 */
export function useLatestSnapshot(nodeId: string, enabled = true) {
  return useQuery({
    queryKey: cameraKeys.latest(nodeId),
    queryFn: () => getSnapshots(nodeId, { limit: 1 }),
    enabled: Boolean(nodeId) && enabled,
  });
}

export function useSnapshots(
  nodeId: string,
  params?: SnapshotListParams,
  enabled = true,
) {
  return useQuery({
    queryKey: cameraKeys.snapshotList(nodeId, params),
    queryFn: () => getSnapshots(nodeId, params),
    enabled: Boolean(nodeId) && enabled,
  });
}

export function useTakeSnapshot(nodeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => requestManualSnapshot(nodeId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: commandKeys.node(nodeId) });
    },
  });
}

export function useTimelapses(nodeId: string, enabled = true) {
  return useQuery({
    queryKey: cameraKeys.timelapses(nodeId),
    queryFn: () => getTimelapses(nodeId),
    enabled: Boolean(nodeId) && enabled,
  });
}

/** Loaded only when a single timelapse is actually opened. */
export function useTimelapseDetail(
  nodeId: string,
  timelapseId: string | null,
) {
  return useQuery({
    queryKey: cameraKeys.timelapse(nodeId, timelapseId ?? ""),
    queryFn: () => getTimelapse(nodeId, timelapseId!),
    enabled: Boolean(nodeId) && Boolean(timelapseId),
  });
}

/**
 * Starting a render only invalidates the timelapse resource. `pending` is not
 * `ready`: the rendered state arrives through `timelapse_ready` plus the REST
 * read, never through a local timer.
 */
export function useCreateTimelapse(nodeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (range: { start: string; end: string }) =>
      createTimelapse(nodeId, range),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: cameraKeys.timelapses(nodeId) });
    },
  });
}

export function useDeleteTimelapse(nodeId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (timelapseId: string) => deleteTimelapse(nodeId, timelapseId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: cameraKeys.timelapses(nodeId) });
      void queryClient.invalidateQueries({ queryKey: cameraKeys.storage(nodeId) });
      void queryClient.invalidateQueries({ queryKey: settingsKeys.mediaStorage() });
    },
  });
}

export function useCameraStorage(nodeId: string, enabled = true) {
  return useQuery({
    queryKey: cameraKeys.storage(nodeId),
    queryFn: () => getCameraStorage(nodeId),
    enabled: Boolean(nodeId) && enabled,
  });
}
