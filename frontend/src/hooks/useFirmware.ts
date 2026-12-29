import { useCallback, useEffect, useReducer, useRef } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getFlashContext,
  getOtaOperation,
  getOtaStatus,
  reanchorOtaNode,
  uploadFirmware,
  triggerOtaUpdate,
  type OtaUpdateRequest,
} from "../api/firmware";
import { nodeDetailKeys } from "./nodeDetailKeys";
import { OTA_STATUS_POLL_MS, shouldRefreshAssessment } from "../features/firmware/otaPresentation";
import {
  IDLE,
  buildUpdateRequest,
  classifyRequestError,
  newRequestKey,
  otaRequestReducer,
  type OtaTargetArtifact,
} from "../features/firmware/otaRequestFlow";

export const firmwareKeys = {
  all:   ["firmware"] as const,
  flash: () => [...firmwareKeys.all, "flash"] as const,
  ota:   () => [...firmwareKeys.all, "ota"] as const,
  operation: (operationId: string) => [...firmwareKeys.all, "operation", operationId] as const,
};

export function useFlashContext() {
  return useQuery({
    queryKey: firmwareKeys.flash(),
    queryFn: getFlashContext,
    refetchInterval: 3000,
    refetchOnWindowFocus: true,
    refetchOnMount: "always",
  });
}

/**
 * The OTA read model. `live` is for a view that shows OTA state: session,
 * eligibility and fence changes arrive from node hellos, which emit no
 * WebSocket event, so such a view polls (§4.8). Operation changes still
 * arrive as `ota_operation_changed` and refetch at once. React Query stops
 * the interval when no live observer is mounted and while the tab is hidden.
 */
export function useOtaStatus({ live = false }: { live?: boolean } = {}) {
  return useQuery({
    queryKey: firmwareKeys.ota(),
    queryFn: ({ signal }) => getOtaStatus(signal),
    staleTime: 0,
    retry: false,
    refetchInterval: live ? OTA_STATUS_POLL_MS : false,
  });
}

/** One operation's nested detail, fetched only when it is asked for. */
export function useOtaOperation(operationId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: firmwareKeys.operation(operationId ?? ""),
    queryFn: ({ signal }) => getOtaOperation(operationId!, signal),
    staleTime: 0,
    retry: false,
    enabled: Boolean(operationId) && enabled,
  });
}

export function useUploadFirmware() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      file,
      metadata,
    }: {
      file: File;
      metadata: Parameters<typeof uploadFirmware>[1];
    }) => uploadFirmware(file, metadata),
    retry: false,
    networkMode: "always",
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: firmwareKeys.all });
    },
  });
}

function invalidateNodes(qc: ReturnType<typeof useQueryClient>, nodeIds: readonly string[]) {
  void qc.invalidateQueries({ queryKey: firmwareKeys.ota() });
  for (const nodeId of nodeIds) {
    void qc.invalidateQueries({ queryKey: nodeDetailKeys.assessment(nodeId) });
    void qc.invalidateQueries({ queryKey: nodeDetailKeys.commands(nodeId) });
  }
}

/**
 * One confirmed update request at a time, from confirmation to the hub's
 * per-node answer (see `otaRequestFlow`). The request object is built once on
 * confirm; `retry` re-sends that same object, key and artifact unchanged.
 */
export function useOtaUpdateFlow(onConfirm: (request: OtaUpdateRequest) => void) {
  const qc = useQueryClient();
  const [flow, dispatch] = useReducer(otaRequestReducer, IDLE);
  // A synchronous guard: two clicks in one frame both see the old state.
  const inFlight = useRef(false);

  const mutation = useMutation({
    networkMode: "always",
    mutationFn: (request: OtaUpdateRequest) => triggerOtaUpdate(request),
    onSettled: (_data, _error, request) => invalidateNodes(qc, request.node_ids),
    // React Query never retries a mutation by itself; only the person does,
    // with the same request.
    retry: false,
  });
  const { mutate } = mutation;

  const send = useCallback((request: OtaUpdateRequest) => {
    inFlight.current = true;
    mutate(request, {
      onSuccess: (response) => dispatch({ type: "succeeded", response }),
      onError: (error) => dispatch({ type: "failed", error: classifyRequestError(error) }),
      onSettled: () => {
        inFlight.current = false;
      },
    });
  }, [mutate]);

  const open = useCallback((nodeIds: string[], artifact: OtaTargetArtifact) => {
    dispatch({ type: "open", nodeIds, artifact });
  }, []);

  const confirm = useCallback(() => {
    if (flow.phase !== "confirming" || inFlight.current) return;
    const request = buildUpdateRequest(flow.nodeIds, flow.artifact.sha256, newRequestKey());
    onConfirm(request);
    dispatch({ type: "confirm", request });
    send(request);
  }, [flow, onConfirm, send]);

  const retry = useCallback(() => {
    if (flow.phase !== "failed" || !flow.error.retryable || inFlight.current) return;
    dispatch({ type: "retry" });
    send(flow.request);
  }, [flow, send]);

  const cancel = useCallback(() => dispatch({ type: "cancel" }), []);
  const reset = useCallback(() => dispatch({ type: "reset" }), []);

  return { flow, open, confirm, retry, cancel, reset };
}

/**
 * Keeps Node Detail's assessment in step with the polled OTA status: a hello
 * that changes a node's readiness emits no event, so without this the
 * assessment's `ota_update` could stay blocked after the status unblocked.
 * Uses the existing assessment query; decides nothing itself.
 */
export function useAssessmentFollowsOtaStatus(nodeId: string, signature: string | null, disagrees: boolean) {
  const qc = useQueryClient();
  const seen = useRef<string | null>(null);
  useEffect(() => {
    if (signature === null) return;
    const previous = seen.current;
    seen.current = signature;
    if (shouldRefreshAssessment(previous, signature, disagrees)) {
      void qc.invalidateQueries({ queryKey: nodeDetailKeys.assessment(nodeId) });
    }
  }, [nodeId, signature, disagrees, qc]);
}

export function useReanchorOtaNode(nodeId: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: () => reanchorOtaNode(nodeId),
    retry: false,
    onSettled: () => invalidateNodes(qc, [nodeId]),
  });
}
