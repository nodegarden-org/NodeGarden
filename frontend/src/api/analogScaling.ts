import { apiJsonRequest } from "./client";

// ---------------------------------------------------------------------------
// Types (per hub Step-5 contract)
// ---------------------------------------------------------------------------

export type ScalingAnchor = {
  raw: number;
  reading_time: string;
  captured_at: string;
} | null;

export type AnalogScalingStatus = {
  anchors: { dry: ScalingAnchor; wet: ScalingAnchor };
  captured: { dry: boolean; wet: boolean };
  ready_to_apply: boolean;
};

/** Result params after apply — raw-sorted (v_min <= v_max). */
export type ScalingParams = {
  v_min: number;
  v_max: number;
  out_min: number;
  out_max: number;
  unit: string;
};

export type ApplyResult = {
  params: ScalingParams;
  config_push: {
    sync_status: string;
    desired_version: number;
    [k: string]: unknown;
  };
};

/**
 * Apply body. generic_analog REQUIRES out_dry/out_wet/unit.
 * analog_soil accepts an empty body (preset dry=0, wet=100, unit="%").
 * Field names are out_dry/out_wet by contract — the target outputs at
 * the dry and wet anchors — NOT out_min/out_max (those are the sorted
 * result params).
 */
export type ApplyBody = {
  out_dry?: number;
  out_wet?: number;
  unit?: string;
};

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

const base = (nodeId: string, deviceId: string) =>
  `/nodes/${nodeId}/devices/${deviceId}/analog-scaling`;

export function getAnalogScalingStatus(nodeId: string, deviceId: string) {
  return apiJsonRequest<AnalogScalingStatus>(base(nodeId, deviceId));
}

export function captureAnchor(
  nodeId: string,
  deviceId: string,
  point: "dry" | "wet",
  maxAgeSeconds?: number,
) {
  return apiJsonRequest<AnalogScalingStatus>(
    `${base(nodeId, deviceId)}/capture`,
    {
      method: "POST",
      body:
        maxAgeSeconds != null
          ? { point, max_age_seconds: maxAgeSeconds }
          : { point },
    },
  );
}

export function applyScaling(
  nodeId: string,
  deviceId: string,
  body: ApplyBody,
) {
  return apiJsonRequest<ApplyResult>(`${base(nodeId, deviceId)}/apply`, {
    method: "POST",
    body,
  });
}

export function resetScaling(nodeId: string, deviceId: string) {
  return apiJsonRequest<void>(base(nodeId, deviceId), { method: "DELETE" });
}

export type RangeEvidence = AnalogScalingStatus & {
  registration_id: string;
  applied_version: number;
  anchor_version: number | null;
  device_id: string;
  node_id: string;
  device_type: string;
  latest: { raw: number; reading_time: string; age_seconds: number } | null;
};

export function getRangeEvidence(nodeId: string, deviceId: string, signal: AbortSignal) {
  return apiJsonRequest<RangeEvidence>(base(nodeId, encodeURIComponent(deviceId)), {
    params: { evidence: true }, signal,
  });
}

export function captureRangePoint(proof: RangeEvidence, point: "dry" | "wet") {
  return apiJsonRequest<{ device_id: string; node_id: string; raw: number; reading_time: string; point: string }>(
    `${base(proof.node_id, encodeURIComponent(proof.device_id))}/capture`, {
      method: "POST",
      body: { point, expected_registration_id: proof.registration_id, expected_applied_version: proof.applied_version,
        expected_reading_time: proof.latest?.reading_time, expected_raw: proof.latest?.raw },
    });
}

export function applyRange(proof: RangeEvidence, body: ApplyBody) {
  return apiJsonRequest<{ params: ScalingParams; config_push: import("./nodeConfig").ConfigPushResult }>(
    `${base(proof.node_id, encodeURIComponent(proof.device_id))}/apply`, {
      method: "POST",
      body: { ...body, expected_registration_id: proof.registration_id,
        expected_applied_version: proof.applied_version, expected_anchors: proof.anchors },
    });
}
