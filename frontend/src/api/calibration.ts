import { apiJsonRequest } from "./client";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type CalibrationReferencePoint = {
  reference_value: number;
  raw_adc: number;
  stable_mean: number;
  stable_stddev: number;
  confirmed_at: string;
};

export type CalibrationStability = {
  is_stable: boolean;
  drift_percent: number;
  stable_since: string | null;
};

export type CalibrationSession = {
  session_id: string;
  device_id: string;
  sensor_class: string;
  status: "awaiting_stream" | "streaming" | "stable";
  current_raw: number | null;
  stability: CalibrationStability | null;
  reference_points: CalibrationReferencePoint[];
  samples_received: number;
  started_at: string;
  timeout_warning: boolean;
};

export type CalibrationSaveResult = {
  calibration_id: string;
  device_id: string;
  sensor_class: string;
  slope: number;
  offset: number;
  status: string;
  calibrated_at: string;
  command: {
    command_id: string;
    delivery_status: string;
  };
  reference_points: CalibrationReferencePoint[];
};

export type CalibrationRecordStatus =
  | "pending_apply"
  | "active"
  | "superseded"
  | "invalid";

export type CalibrationRecordSummary = {
  calibration_id: string;
  device_id: string;
  sensor_class: string;
  slope: number;
  offset: number;
  status: CalibrationRecordStatus;
  calibrated_at: string;
  created_at: string;
};

export type CalibrationRecordDetail = CalibrationRecordSummary & {
  reference_points: CalibrationReferencePoint[];
  session_context: {
    duration_seconds?: number;
    total_samples?: number;
    session_id?: string;
    [key: string]: unknown;
  } | null;
};

export type CalibrationHistoryResponse = {
  items: CalibrationRecordSummary[];
};

// ---------------------------------------------------------------------------
// Session lifecycle
// ---------------------------------------------------------------------------

export function startCalibrationSession(nodeId: string, deviceId: string) {
  return apiJsonRequest<CalibrationSession>(
    `/nodes/${nodeId}/calibration/sessions`,
    { method: "POST", body: { device_id: deviceId } },
  );
}

export function getActiveSession(nodeId: string) {
  return apiJsonRequest<CalibrationSession>(
    `/nodes/${nodeId}/calibration/sessions/active`,
  );
}

export function confirmReferencePoint(
  nodeId: string,
  sessionId: string,
  referenceValue: number,
) {
  return apiJsonRequest<CalibrationSession>(
    `/nodes/${nodeId}/calibration/sessions/${sessionId}/reference-points`,
    { method: "POST", body: { reference_value: referenceValue } },
  );
}

export function saveCalibration(nodeId: string, sessionId: string) {
  return apiJsonRequest<CalibrationSaveResult>(
    `/nodes/${nodeId}/calibration/sessions/${sessionId}/save`,
    { method: "POST" },
  );
}

export function abortCalibration(nodeId: string, sessionId: string) {
  return apiJsonRequest<{ session_id: string; status: string }>(
    `/nodes/${nodeId}/calibration/sessions/${sessionId}/abort`,
    { method: "POST" },
  );
}

/**
 * Discard a stuck `pending_apply` calibration record so a new session can
 * start for the device. Only valid while the record is `pending_apply`
 * (409 otherwise). This targets the persisted calibration record, not a
 * live session — there is no session to end here.
 */
export function invalidateCalibration(nodeId: string, calibrationId: string) {
  return apiJsonRequest<{ calibration_id: string; status: string }>(
    `/nodes/${nodeId}/calibration/${calibrationId}/invalidate`,
    { method: "POST" },
  );
}

export function getCalibrationHistory(nodeId: string) {
  return apiJsonRequest<CalibrationHistoryResponse>(
    `/nodes/${nodeId}/calibration`,
  );
}

export function getCalibrationRecord(nodeId: string, calibrationId: string) {
  return apiJsonRequest<CalibrationRecordDetail>(
    `/nodes/${nodeId}/calibration/${calibrationId}`,
  );
}

// Opt-in evidence supplements the legacy session shape. The Hub, not a
// locally inferred trend, owns the window for each individual reference.
export type ProcedureTarget = {
  expected_registration_id: string;
  expected_applied_version: number;
};
export type ProbeEvidence = CalibrationSession & {
  registration_id: string;
  applied_version: number | null;
  signal_samples: number[];
  stable_window: number | null;
  valid_for_ms: number;
};

export function getProbeEvidence(nodeId: string, signal: AbortSignal) {
  return apiJsonRequest<ProbeEvidence>(`/nodes/${nodeId}/calibration/sessions/active`, {
    params: { evidence: true }, signal,
  });
}

export function startProbe(nodeId: string, deviceId: string, target: ProcedureTarget) {
  return apiJsonRequest<CalibrationSession>(`/nodes/${nodeId}/calibration/sessions`, {
    method: "POST", body: { device_id: deviceId, ...target },
  });
}

export function captureProbe(nodeId: string, session: ProbeEvidence, reference: number) {
  return apiJsonRequest<CalibrationSession>(
    `/nodes/${nodeId}/calibration/sessions/${session.session_id}/reference-points`, {
      method: "POST",
      body: { reference_value: reference, expected_point: session.reference_points.length,
        expected_window: session.stable_window },
    });
}
