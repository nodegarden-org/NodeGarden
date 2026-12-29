import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiClientError } from "../api/client";
import { useChannelEvent } from "../providers/useWebSocket";
import {
  abortCalibration,
  confirmReferencePoint,
  getActiveSession,
  getCalibrationHistory,
  getCalibrationRecord,
  invalidateCalibration,
  saveCalibration,
  startCalibrationSession,
  type CalibrationSession,
  type CalibrationStability,
} from "../api/calibration";
import { nodeDetailKeys } from "./nodeDetailKeys";

// ---------------------------------------------------------------------------
// Query keys
// ---------------------------------------------------------------------------

export const calibrationKeys = {
  all: ["calibration"] as const,
  activeSession: (nodeId: string) =>
    nodeDetailKeys.calibration(nodeId),
  history: (nodeId: string) => nodeDetailKeys.calibrationHistory(nodeId),
  record: (nodeId: string, calibrationId: string) =>
    nodeDetailKeys.calibrationRecord(nodeId, calibrationId),
};

export function useCalibrationHistory(nodeId: string, enabled = true) {
  return useQuery({
    queryKey: calibrationKeys.history(nodeId),
    queryFn: () => getCalibrationHistory(nodeId),
    enabled: Boolean(nodeId) && enabled,
  });
}

export function useCalibrationRecord(
  nodeId: string,
  calibrationId: string | null,
) {
  return useQuery({
    queryKey: calibrationId
      ? calibrationKeys.record(nodeId, calibrationId)
      : [...calibrationKeys.history(nodeId), "none"],
    queryFn: () => getCalibrationRecord(nodeId, calibrationId!),
    enabled: Boolean(nodeId) && Boolean(calibrationId),
  });
}

// ---------------------------------------------------------------------------
// WebSocket payload shapes (fixed by the backend — see EXTRACTION_BRIEF_4a /
// docs/api_endpoints.md). These arrive on the `calibration:${nodeId}` channel.
// ---------------------------------------------------------------------------

/** `calibration_sample` — the live raw ADC value, ~1/s while streaming. */
type CalibrationSamplePayload = {
  node_id: string;
  session_id: string;
  device_id: string;
  raw: number;
  time: string;
};

/**
 * `calibration_stability` — emitted ONLY when `is_stable` flips, not per
 * sample. Treat the last received object as current; do not assume it ticks
 * every sample.
 */
type CalibrationStabilityPayload = {
  node_id: string;
  is_stable: boolean;
  drift_percent: number;
  stable_since: string | null;
  stable_mean: number;
  stable_stddev: number;
};

// ---------------------------------------------------------------------------
// Session hook
// ---------------------------------------------------------------------------

/**
 * Live view of a two-point calibration session for a node.
 *
 * Unifies three sources into one state:
 *   1. REST session (source of truth) — initial load + refetch after each
 *      mutation. A 404 means "no active session" and is treated as `null`,
 *      not an error to surface.
 *   2. `calibration_sample` WS event → live `current_raw` between REST calls.
 *   3. `calibration_stability` WS event → live `stability` between REST calls.
 *
 * The two WS streams are written straight into local state via the provider's
 * direct-listener hook (`useChannelEvent`) — NOT React-Query invalidation.
 * The stream ticks ~1/s and already carries the value, so refetching over REST
 * on every tick would be wasteful. REST is truth; WS is the live supplement.
 */
export function useCalibrationSession(nodeId: string) {
  const qc = useQueryClient();

  // 1. REST truth: the active session (initial load + refresh recovery).
  const sessionQuery = useQuery({
    queryKey: calibrationKeys.activeSession(nodeId),
    queryFn: async () => {
      try {
        return await getActiveSession(nodeId);
      } catch (err) {
        // 404 = no active session for this node. Normal state, not an error.
        if (err instanceof ApiClientError && err.kind === "not_found") {
          return null;
        }
        throw err;
      }
    },
    enabled: Boolean(nodeId),
    // Defensive: the 404 is already caught above, but never retry a not_found
    // so a missing session can't spam the endpoint.
    retry: (failureCount, err) => {
      if (err instanceof ApiClientError && err.kind === "not_found") {
        return false;
      }
      return failureCount < 3;
    },
  });

  // 2. Live overlays from WS, held in plain local state (not query cache).
  const [liveRaw, setLiveRaw] = useState<number | null>(null);
  const [liveStability, setLiveStability] = useState<CalibrationStability | null>(
    null,
  );

  const channel = `calibration:${nodeId}`;

  useChannelEvent(channel, "calibration_sample", (payload) => {
    const sample = payload as unknown as CalibrationSamplePayload;
    if (sample.session_id !== sessionQuery.data?.session_id) return;
    setLiveRaw(typeof sample.raw === "number" ? sample.raw : null);
  });

  useChannelEvent(channel, "calibration_stability", (payload) => {
    const s = payload as unknown as CalibrationStabilityPayload;
    setLiveStability({
      is_stable: Boolean(s.is_stable),
      drift_percent: Number(s.drift_percent),
      stable_since: s.stable_since ?? null,
    });
  });

  // Clear overlays whenever the node changes or the active session changes
  // (new session started, or session ended → id becomes null). A stable
  // session_id across mutation refetches keeps the live values in place.
  // Done during render via the "store previous value" pattern rather than an
  // effect, so a stale raw value can't bleed across sessions for even one
  // render (and to satisfy react-hooks/set-state-in-effect).
  const sessionId = sessionQuery.data?.session_id ?? null;
  const resetKey = `${nodeId}::${sessionId ?? ""}`;
  const [prevResetKey, setPrevResetKey] = useState(resetKey);
  if (resetKey !== prevResetKey) {
    setPrevResetKey(resetKey);
    setLiveRaw(null);
    setLiveStability(null);
  }

  // 3. Merge: prefer live WS values, fall back to the REST session object.
  const restSession = sessionQuery.data ?? null;
  const currentRaw = liveRaw ?? restSession?.current_raw ?? null;
  const stability = liveStability ?? restSession?.stability ?? null;
  const session: CalibrationSession | null = restSession
    ? { ...restSession, current_raw: currentRaw, stability }
    : null;

  // 4. Mutations — each refetches the REST session afterwards, since the hub
  //    returns the new session/result and REST remains the source of truth.
  //    confirmPoint/save/abort act on the hook's own active session, so they
  //    derive its session_id internally rather than taking it from the caller.
  const clearOverlays = () => {
    setLiveRaw(null);
    setLiveStability(null);
  };
  const refetchSession = () =>
    qc.invalidateQueries({ queryKey: calibrationKeys.activeSession(nodeId) });
  const reconcileCalibration = () => Promise.all([
    qc.invalidateQueries({ queryKey: calibrationKeys.activeSession(nodeId) }),
    qc.invalidateQueries({ queryKey: calibrationKeys.history(nodeId) }),
    qc.invalidateQueries({ queryKey: nodeDetailKeys.inventory(nodeId) }),
    qc.invalidateQueries({ queryKey: nodeDetailKeys.node(nodeId) }),
    qc.invalidateQueries({ queryKey: nodeDetailKeys.commands(nodeId) }),
  ]);
  const requireSessionId = () => {
    const id = sessionQuery.data?.session_id;
    if (!id) {
      throw new Error("No active calibration session");
    }
    return id;
  };

  const start = useMutation({
    mutationFn: (deviceId: string) => startCalibrationSession(nodeId, deviceId),
    onSuccess: (data) => {
      // New session → drop any overlay from a previous one, seed the truth.
      clearOverlays();
      qc.setQueryData(calibrationKeys.activeSession(nodeId), data);
      void refetchSession();
    },
  });

  const confirmPoint = useMutation({
    mutationFn: (referenceValue: number) =>
      confirmReferencePoint(nodeId, requireSessionId(), referenceValue),
    onSuccess: (data) => {
      // Same session continues — seed the updated points, keep live overlays.
      qc.setQueryData(calibrationKeys.activeSession(nodeId), data);
      void refetchSession();
    },
  });

  const save = useMutation({
    mutationFn: () => saveCalibration(nodeId, requireSessionId()),
    onSuccess: () => {
      // Hub destroys the session on save → active session becomes null.
      clearOverlays();
      qc.setQueryData(calibrationKeys.activeSession(nodeId), null);
      void reconcileCalibration();
    },
  });

  const abort = useMutation({
    mutationFn: () => abortCalibration(nodeId, requireSessionId()),
    onSuccess: () => {
      // Hub destroys the session on abort → active session becomes null.
      clearOverlays();
      qc.setQueryData(calibrationKeys.activeSession(nodeId), null);
      void reconcileCalibration();
    },
  });

  const invalidate = useMutation({
    mutationFn: (calibrationId: string) =>
      invalidateCalibration(nodeId, calibrationId),
    onSuccess: () => {
      // Unblocks a stuck pending_apply record; no live session to touch.
      void reconcileCalibration();
    },
  });

  return {
    session,
    currentRaw,
    stability,
    start,
    confirmPoint,
    save,
    abort,
    invalidate,
    isLoading: sessionQuery.isLoading,
    error: sessionQuery.error,
    refetch: sessionQuery.refetch,
  };
}
