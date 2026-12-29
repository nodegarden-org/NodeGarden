import { apiJsonRequest, apiStreamUrl } from "./client";
import type { NodeCommand } from "./commands";

// ---------------------------------------------------------------------------
// Types
//
// Every field below is one the Hub camera resource actually returns. Fields the
// UI would like but the wire does not carry (a timelapse name, a poster still,
// a render error string) are deliberately absent — Pass E presents camera truth
// the Hub can prove and invents nothing on top of it.
// ---------------------------------------------------------------------------

/** `stored` is the only status with a retrievable image. */
export type SnapshotFetchStatus =
  | "stored"
  | "pending_fetch"
  | "fetch_failed"
  | "pruned";

export type Snapshot = {
  snapshot_id: string;
  capture_id: string | null;
  trigger_type: string;
  fetch_status: SnapshotFetchStatus | string;
  resolution: string | null;
  file_size: number | null;
  mime_type: string | null;
  last_error: string | null;
  retry_count: number | null;
  captured_at: string;
  stored_at: string | null;
  retention_until: string | null;
  /**
   * This frame was captured by the same logical node, before its last
   * reinstall. Media follows a node across a repair, so a recovered node still
   * shows what it saw beforehand — and says so, rather than passing an old
   * picture off as a current one. Never a generation id: the internal
   * provenance stays internal.
   */
  before_last_reinstall?: boolean;
};

export type SnapshotCursor = {
  before_captured_at: string;
  before_snapshot_id: string;
};

export type SnapshotListResponse = {
  items: Snapshot[];
  has_more: boolean;
  next_cursor?: SnapshotCursor | null;
};

/** Render statuses the Hub persists for a timelapse asset. */
export type TimelapseRenderStatus =
  | "pending"
  | "rendering"
  | "completed"
  | "failed";

export type Timelapse = {
  timelapse_id: string;
  time_range_start: string;
  time_range_end: string;
  render_status: TimelapseRenderStatus | string;
  file_size: number | null;
  snapshot_count: number | null;
  failure_code: string | null;
  created_at: string;
  updated_at: string | null;
};

/** The detail resource adds the source frame count for the rendered range. */
export type TimelapseDetail = Timelapse & {
  snapshot_count: number | null;
};

export type CameraStorage = {
  snapshot_count: number;
  snapshot_storage_bytes: number;
  oldest_snapshot: string | null;
  newest_snapshot: string | null;
  timelapse_count: number;
  timelapse_storage_bytes: number;
  total_storage_bytes: number;
  retention_days: number;
  estimated_daily_bytes: number;
};

// ---------------------------------------------------------------------------
// Live stream
//
// The Hub proxies MJPEG from the node. Route existence is not firmware support:
// callers must gate this on `assessment.actions.camera_live`.
// ---------------------------------------------------------------------------

export function getCameraStreamUrl(nodeId: string, attempt = 0): string {
  const url = apiStreamUrl(`/nodes/${nodeId}/camera/stream`);
  // `attempt` makes a retry a genuinely new URL. Without it the browser may
  // reuse the dead response for an <img> whose src did not change, and the
  // retry silently does nothing.
  return attempt > 0 ? `${url}?attempt=${attempt}` : url;
}

/** Why a live view can or cannot start, without opening one. */
export type LiveAvailability = {
  available: boolean;
  reason: string | null;
  message: string | null;
};

/**
 * Ask whether live is possible before opening an `<img>`.
 *
 * An `<img>` reports failure as one untyped error event, so without this the
 * UI could only ever say "the live view failed" — turning "someone else is
 * watching", which resolves itself and has an obvious retry, into what reads
 * as a broken camera. The probe takes no stream lease and contacts no node.
 */
export function getLiveAvailability(nodeId: string) {
  return apiJsonRequest<LiveAvailability>(`/nodes/${nodeId}/camera/live`);
}

// ---------------------------------------------------------------------------
// Snapshots
// ---------------------------------------------------------------------------

export type SnapshotListParams = {
  registrationId?: string;
  limit?: number;
  fetchStatus?: string;
  beforeCapturedAt?: string;
  beforeSnapshotId?: string;
};

/** Canonically ordered newest first by the Hub (`captured_at DESC`). */
export function getSnapshots(nodeId: string, params?: SnapshotListParams) {
  return apiJsonRequest<SnapshotListResponse>(
    `/nodes/${nodeId}/camera/snapshots`,
    {
      params: {
        limit: params?.limit,
        fetch_status: params?.fetchStatus,
        registration_id: params?.registrationId,
        before_captured_at: params?.beforeCapturedAt,
        before_snapshot_id: params?.beforeSnapshotId,
      },
    },
  );
}

/** Canonical image URL. The client never builds a file path of its own. */
export function getSnapshotImageUrl(nodeId: string, snapshotId: string): string {
  return apiStreamUrl(`/nodes/${nodeId}/camera/snapshots/${snapshotId}/image`);
}

/**
 * Create a normal current-generation command. Acceptance is not stored-media
 * success; the caller follows the command Ack and then snapshot_available.
 */
export function requestManualSnapshot(nodeId: string) {
  return apiJsonRequest<NodeCommand>(`/nodes/${nodeId}/camera/snapshots`, {
    method: "POST",
  });
}

// ---------------------------------------------------------------------------
// Timelapse
// ---------------------------------------------------------------------------

export function getTimelapses(nodeId: string) {
  return apiJsonRequest<{ items: Timelapse[] }>(
    `/nodes/${nodeId}/camera/timelapse`,
  );
}

export function getTimelapse(nodeId: string, timelapseId: string) {
  return apiJsonRequest<TimelapseDetail>(
    `/nodes/${nodeId}/camera/timelapse/${timelapseId}`,
  );
}

/**
 * Server-side render from retained frames — not a device command. The Hub
 * validates the concrete source selection (frame count, active render) and its
 * response is the only authority on whether a render can start.
 */
export function createTimelapse(
  nodeId: string,
  range: { start: string; end: string },
) {
  return apiJsonRequest<TimelapseDetail>(`/nodes/${nodeId}/camera/timelapse`, {
    method: "POST",
    body: range,
  });
}

export function getTimelapseVideoUrl(nodeId: string, timelapseId: string): string {
  return apiStreamUrl(`/nodes/${nodeId}/camera/timelapse/${timelapseId}/video`);
}

export function deleteTimelapse(nodeId: string, timelapseId: string) {
  return apiJsonRequest<void>(
    `/nodes/${nodeId}/camera/timelapse/${timelapseId}`,
    { method: "DELETE" },
  );
}

// ---------------------------------------------------------------------------
// Storage
// ---------------------------------------------------------------------------

export function getCameraStorage(nodeId: string) {
  return apiJsonRequest<CameraStorage>(`/nodes/${nodeId}/camera/storage`);
}
