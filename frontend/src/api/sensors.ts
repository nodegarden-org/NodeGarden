import { apiJsonRequest } from "./client";
import type { ListResponse, LatestReading, SensorHistoryResponse } from "./types";

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

export function getLatestReadings(scope?: {
  nodeId?: string;
  gardenId?: string;
  systemId?: string;
}) {
  return apiJsonRequest<ListResponse<LatestReading>>("/data/sensors/latest", {
    params: {
      node_id: scope?.nodeId,
      garden_id: scope?.gardenId,
      system_id: scope?.systemId,
    },
  });
}

export function getSensorHistory(params: {
  nodeId: string;
  start: string;
  end: string;
  measurementId?: string;
  resolution?: "raw" | "15m" | "auto";
}, signal?: AbortSignal) {
  return apiJsonRequest<SensorHistoryResponse>("/data/sensors", {
    signal,
    params: {
      node_id: params.nodeId,
      measurement_id: params.measurementId,
      start: params.start,
      end: params.end,
      resolution: params.resolution,
    },
  });
}
