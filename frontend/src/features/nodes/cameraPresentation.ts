import type { Snapshot, Timelapse } from "../../api/camera";
import type {
  ActionAvailability,
  CameraFailureCode,
  CameraRuntimeState,
  ConnectivityStatus,
} from "../../api/nodeDetail";

/**
 * Camera presentation model.
 *
 * Every function here reads canonical camera facts and turns them into the
 * distinct states the frozen contract requires. None of them decides whether a
 * camera exists, whether an action may run, or whether a render has finished —
 * that truth belongs to the Applied Config capability, the Assessment action
 * availability, and the camera resource respectively.
 */

// ---------------------------------------------------------------------------
// Primary camera surface
// ---------------------------------------------------------------------------

export type CameraPrimaryState =
  /** No camera resource has answered yet. */
  | { kind: "loading" }
  /** The camera resource request failed and nothing was ever loaded. */
  | { kind: "unavailable" }
  /** Camera-capable node that has not produced a single frame yet. */
  | { kind: "waiting_first_frame" }
  /** A first capture exists but the Hub has not fetched the image yet. */
  | { kind: "first_fetch_pending"; attempt: Snapshot }
  /** The only capture attempts failed — no image was ever stored. */
  | { kind: "first_fetch_failed"; attempt: Snapshot }
  /** Frames existed but retention removed every one of them. */
  | { kind: "no_retained_image"; attempt: Snapshot }
  /** A stored image is displayable; a newer failed/pending attempt qualifies it. */
  | {
      kind: "image";
      snapshot: Snapshot;
      failed_latest: Snapshot | null;
      pending_latest: Snapshot | null;
    };

export type CameraPrimaryPresentation = {
  state: CameraPrimaryState;
  /** A refetch failed while previously loaded camera data stays on screen. */
  refresh_failed: boolean;
};

export function isStoredSnapshot(snapshot: Snapshot | null | undefined): boolean {
  return snapshot?.fetch_status === "stored";
}

/**
 * Decide what the dominant camera area shows.
 *
 * `latest_record` is the newest snapshot record of any status and `latest_stored`
 * the newest one that actually has an image. Keeping both apart is what makes
 * "no frame yet" and "the latest fetch failed" different states, and what keeps
 * a good older image on screen when the newest attempt failed.
 */
export function presentCameraPrimary(input: {
  latest_record: Snapshot | null;
  latest_stored: Snapshot | null;
  resolved: boolean;
  request_failed: boolean;
  has_cached_data: boolean;
}): CameraPrimaryPresentation {
  const refresh_failed = input.request_failed && input.has_cached_data;

  if (!input.resolved) {
    return {
      state: { kind: input.request_failed ? "unavailable" : "loading" },
      refresh_failed: false,
    };
  }

  const stored = isStoredSnapshot(input.latest_stored) ? input.latest_stored : null;
  const latest = input.latest_record;

  if (stored) {
    const newerThanStored = latest && latest.snapshot_id !== stored.snapshot_id
      && latest.captured_at >= stored.captured_at;
    return {
      state: {
        kind: "image",
        snapshot: stored,
        failed_latest: newerThanStored && latest.fetch_status === "fetch_failed" ? latest : null,
        pending_latest: newerThanStored && latest.fetch_status === "pending_fetch" ? latest : null,
      },
      refresh_failed,
    };
  }

  if (!latest) return { state: { kind: "waiting_first_frame" }, refresh_failed };
  if (latest.fetch_status === "fetch_failed") {
    return { state: { kind: "first_fetch_failed", attempt: latest }, refresh_failed };
  }
  if (latest.fetch_status === "pruned") {
    return { state: { kind: "no_retained_image", attempt: latest }, refresh_failed };
  }
  return { state: { kind: "first_fetch_pending", attempt: latest }, refresh_failed };
}

/**
 * The one-line qualification of a frame taken before the node's last reinstall.
 *
 * A reinstall repairs a node; it does not start a new plant. The frames from
 * before it are still this node's, so they stay on screen — but a picture from
 * before a repair must never read as evidence that the camera works NOW. This
 * says when it was taken and that it predates the repair, and stops there:
 * whether the camera is ready today is the runtime status's job, not this
 * caption's, and the two are never collapsed.
 */
export function reinstallQualifier(
  snapshot: Snapshot | null | undefined,
): string | null {
  if (!snapshot?.before_last_reinstall) return null;
  return `Captured ${formatAbsolute(snapshot.captured_at)} · before the last reinstall`;
}

/**
 * The one-line qualification of a node whose connectivity is not current.
 * A retained image stays visible; it is simply never presented as live.
 */
export function connectivityQualifier(status: ConnectivityStatus): string | null {
  if (status === "offline") return "The node is currently offline.";
  if (status === "stale") return "The node is currently stale.";
  if (status === "unknown") return "The node's contact status is unavailable.";
  return null;
}


// ---------------------------------------------------------------------------
// Camera runtime state
//
// Three separate facts, never collapsed: the BOARD may host a camera, the
// applied CONFIG asks for one, and the RUNTIME says whether one came up. Only
// the third may enable a live view, and a node being online has never meant
// its camera works.
// ---------------------------------------------------------------------------

export type CameraStatus =
  /** No camera runtime fact has been reported for this node yet. */
  | { kind: "unknown" }
  /** Configured and initialised. Live and capture are possible. */
  | { kind: "ready"; sensor: string | null; observed_at: string | null }
  /** Configured, and the camera could not be brought up. */
  | {
      kind: "failed";
      headline: string;
      explanation: string;
      next_step: string | null;
      failure_code: CameraFailureCode | null;
      sensor: string | null;
      observed_at: string | null;
    }
  /** The node is not reachable, so nothing current can be said about it. */
  | { kind: "offline"; last_known: CameraRuntimeState | null; observed_at: string | null }
  /** A configured camera on a board that reports it hosts none. */
  | { kind: "not_supported" };

/**
 * Grower language for a failure code, plus what to do about it.
 *
 * Deliberately conservative. No hardware existed when these were written, so
 * none of them claims a physical diagnosis it cannot support — "wasn't
 * detected" is what the node reported; "your ribbon cable is torn" is not.
 * The raw code stays available for technical details.
 */
export function cameraFailureCopy(code: CameraFailureCode | null | undefined): {
  headline: string;
  explanation: string;
  next_step: string | null;
} {
  if (code === "sensor_not_detected") {
    return {
      headline: "The camera sensor wasn't detected",
      explanation:
        "The node started, but its camera did not answer.",
      next_step:
        "Check that the camera module is seated firmly in its connector, then restart the node.",
    };
  }
  if (code === "psram_required") {
    return {
      headline: "The camera's memory requirement wasn't met",
      explanation:
        "This camera needs a node with PSRAM, and none was found on this one.",
      next_step:
        "This board cannot run the camera as fitted. A module with PSRAM is required.",
    };
  }
  if (code === "driver_init_failed") {
    return {
      headline: "The camera couldn't start",
      explanation:
        "The camera was found but refused to start.",
      next_step: "Restart the node. If it keeps failing, the module may be faulty.",
    };
  }
  if (code === "unsupported_profile") {
    return {
      headline: "This board isn't set up for a camera",
      explanation:
        "A camera was configured, but this board has no camera to configure.",
      next_step: "Check that the node is set to the right board.",
    };
  }
  return {
    headline: "The camera is unavailable",
    explanation: "The node reported that its camera is not working.",
    next_step: null,
  };
}

/**
 * What the Camera tab should say about the camera itself, right now.
 *
 * The order matters and encodes the frozen separation. Reachability is checked
 * BEFORE the camera state, because a node nobody can talk to has no current
 * camera state — reporting a stale `failed` as though it were current would
 * tell someone to go reseat a cable on a node that is merely unplugged.
 */
export function presentCameraStatus(input: {
  configured: boolean | null;
  capable: boolean | null;
  state: CameraRuntimeState | null;
  failure_code: CameraFailureCode | null;
  sensor: string | null;
  observed_at: string | null;
  connectivity: ConnectivityStatus;
}): CameraStatus {
  if (input.connectivity === "offline" || input.connectivity === "stale") {
    // Offline is NOT failed. It is a different axis with a different remedy.
    return {
      kind: "offline",
      last_known: input.state,
      observed_at: input.observed_at,
    };
  }
  if (input.state === "ready") {
    return {
      kind: "ready",
      sensor: input.sensor,
      observed_at: input.observed_at,
    };
  }
  if (input.state === "failed") {
    const copy = cameraFailureCopy(input.failure_code);
    return {
      kind: "failed",
      ...copy,
      failure_code: input.failure_code ?? null,
      sensor: input.sensor,
      observed_at: input.observed_at,
    };
  }
  if (input.state === "not_supported") return { kind: "not_supported" };
  // A configured camera that has never reported. Seeded and demo nodes land
  // here, and so does a node that has not checked in since the hub learned to
  // ask. "Unknown" is the honest answer; inferring `ready` from stored images
  // or from a board id is exactly the mistake this model exists to prevent.
  return { kind: "unknown" };
}

/** Whether the Camera tab may offer to open a live view at all. */
export function liveAvailable(status: CameraStatus): boolean {
  return status.kind === "ready";
}

// ---------------------------------------------------------------------------
// Live session
//
// The session is LOCAL state, on purpose: it describes this browser's request,
// not a fact about the node. It never writes camera truth, and the REST
// resource never reads from it.
// ---------------------------------------------------------------------------

export type LiveSession =
  | { kind: "idle" }
  | { kind: "starting"; attempt: number }
  | { kind: "live"; attempt: number }
  | { kind: "busy"; attempt: number }
  | { kind: "failed"; attempt: number; message: string };

export const IDLE_LIVE_SESSION: LiveSession = { kind: "idle" };

/**
 * Live failure copy, from the Hub's stable stream categories.
 *
 * `stream_in_use` is deliberately calm: another viewer is not a broken camera
 * and not an offline node, and calling it either would be a lie the rest of
 * the surface then has to live with.
 */
export function liveFailureMessage(category: string | null | undefined): string {
  if (category === "stream_in_use") return "Live view is already open elsewhere.";
  if (category === "camera_not_ready") return "The camera isn't ready for a live view.";
  if (category === "node_unreachable") return "The node isn't reachable right now.";
  if (category === "stream_timeout") return "The live view stopped responding.";
  if (category === "stream_invalid_response") return "The node didn't return a live view.";
  if (category === "stream_connect_failed") return "The live view couldn't be opened.";
  return "The live view ended.";
}

/**
 * Move the live session on.
 *
 * A pure reducer because the trapped-failure bug was a state bug: a one-way
 * `liveFailed` latch meant the only exit from a failed stream was unmounting
 * the tab. Every failure here has a way back to `idle`, and `attempt` rises so
 * a retry produces a genuinely new request rather than a cached one.
 */
export function liveSessionReducer(
  session: LiveSession,
  event:
    | { type: "start" }
    | { type: "connected" }
    | { type: "busy" }
    | { type: "failed"; category?: string | null }
    | { type: "stop" }
    | { type: "camera_lost" },
): LiveSession {
  switch (event.type) {
    case "start":
      // Retry is a start: it bumps the attempt so the <img> src changes and the
      // browser opens a new request instead of reusing a dead one.
      return { kind: "starting", attempt: attemptOf(session) + 1 };
    case "connected":
      return session.kind === "starting"
        ? { kind: "live", attempt: session.attempt }
        : session;
    case "busy":
      return { kind: "busy", attempt: attemptOf(session) };
    case "failed":
      return {
        kind: "failed",
        attempt: attemptOf(session),
        message: liveFailureMessage(event.category),
      };
    case "stop":
      return IDLE_LIVE_SESSION;
    case "camera_lost":
      // The camera left `ready` underneath an open view. Fall back to idle so
      // the stored image returns; the camera's own state explains why.
      return session.kind === "idle" ? session : IDLE_LIVE_SESSION;
  }
}

function attemptOf(session: LiveSession): number {
  return session.kind === "idle" ? 0 : session.attempt;
}

/** Is a live image actually being shown right now? */
export function liveShowing(session: LiveSession): boolean {
  return session.kind === "starting" || session.kind === "live";
}

/** Every failure state offers a way back. There is no dead end. */
export function liveRetryable(session: LiveSession): boolean {
  return session.kind === "failed" || session.kind === "busy";
}

// ---------------------------------------------------------------------------
// Action availability
// ---------------------------------------------------------------------------

export type CameraActionPresentation = {
  availability: ActionAvailability["availability"] | "unknown";
  activatable: boolean;
  queued: boolean;
  blocked: boolean;
  reason_code: string | null;
  reason: string | null;
};

/**
 * Read a camera action straight from the backend availability. A missing
 * assessment is reported as unavailable rather than silently blocked, and no
 * connectivity, runtime, power or safe-mode rule is applied here.
 */
export function presentCameraAction(
  action: ActionAvailability | null | undefined,
): CameraActionPresentation {
  if (!action) {
    return {
      availability: "unknown",
      activatable: false,
      queued: false,
      blocked: false,
      reason_code: null,
      reason: "Action availability is unavailable right now.",
    };
  }
  return {
    availability: action.availability,
    activatable:
      action.availability === "immediate"
      || action.availability === "queued_until_contact",
    queued: action.availability === "queued_until_contact",
    blocked: action.availability === "blocked",
    reason_code: action.reason_code,
    reason: action.reason_message,
  };
}

/**
 * Live view needs a stream right now, so only `immediate` opens it. The
 * contract's action matrix never queues `camera_live`.
 */
export function liveStreamOpens(action: ActionAvailability | null | undefined): boolean {
  return action?.availability === "immediate";
}

export function availabilityLabel(
  presentation: CameraActionPresentation,
): string {
  if (presentation.availability === "immediate") return "Available";
  if (presentation.availability === "queued_until_contact") return "Queued until contact";
  if (presentation.availability === "read_only") return "Read only";
  if (presentation.availability === "blocked") return "Not available";
  return "Availability unavailable";
}

// ---------------------------------------------------------------------------
// Timelapse
// ---------------------------------------------------------------------------

export type TimelapsePresentation = {
  status: "pending" | "rendering" | "completed" | "failed" | "unknown";
  label: string;
  tone: "neutral" | "attention" | "positive" | "danger";
  playable: boolean;
};

/** Only the four statuses the Hub persists — plus honest passthrough. */
export function presentTimelapseStatus(renderStatus: string): TimelapsePresentation {
  if (renderStatus === "completed") {
    return { status: "completed", label: "Ready", tone: "positive", playable: true };
  }
  if (renderStatus === "failed") {
    return { status: "failed", label: "Timelapse couldn't be created", tone: "danger", playable: false };
  }
  if (renderStatus === "rendering") {
    return { status: "rendering", label: "Rendering", tone: "attention", playable: false };
  }
  if (renderStatus === "pending") {
    return { status: "pending", label: "Queued for rendering", tone: "neutral", playable: false };
  }
  return { status: "unknown", label: renderStatus, tone: "neutral", playable: false };
}

/** A clip is named by the range it covers — never by an invented title. */
export function timelapseRangeLabel(timelapse: Timelapse): string {
  const start = new Date(timelapse.time_range_start);
  const end = new Date(timelapse.time_range_end);
  const day = (value: Date) =>
    value.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const time = (value: Date) =>
    value.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return day(start) === day(end)
    ? `${day(start)} · ${time(start)} – ${time(end)}`
    : `${day(start)} ${time(start)} – ${day(end)} ${time(end)}`;
}

// ---------------------------------------------------------------------------
// Accessible names
// ---------------------------------------------------------------------------

/** Describes provenance, never the picture's contents. */
export function primaryImageAltText(nodeName: string, capturedAt: string): string {
  return `Latest stored image from ${nodeName}, captured ${formatAbsolute(capturedAt)}`;
}

export function snapshotAccessibleName(snapshot: Snapshot): string {
  const when = formatAbsolute(snapshot.captured_at);
  if (snapshot.fetch_status === "stored") return `Stored image captured ${when}`;
  if (snapshot.fetch_status === "fetch_failed") return `Failed image fetch at ${when}`;
  if (snapshot.fetch_status === "pruned") return `Image removed by retention, captured ${when}`;
  if (snapshot.fetch_status === "pending_fetch") return `Image not fetched yet, captured ${when}`;
  return `Snapshot captured ${when}`;
}

export function formatAbsolute(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}
