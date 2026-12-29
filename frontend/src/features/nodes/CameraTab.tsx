import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Camera,
  CameraOff,
  ChevronLeft,
  ChevronRight,
  Download,
  Film,
  HardDrive,
  Radio,
  Settings2,
  Trash2,
} from "lucide-react";
import {
  getCameraStreamUrl,
  getLiveAvailability,
  getSnapshotImageUrl,
  getTimelapseVideoUrl,
  type Snapshot,
  type Timelapse,
} from "../../api/camera";
import type {
  ConfigRevision,
  NodeActionAvailabilityMap,
  NodeSnapshot,
} from "../../api/nodeDetail";
import type { ConfigPayload } from "../../api/nodeConfig";
import { CAMERA_CONFLICT, type CameraEditor } from "./useCameraEdit";
import { usePushConfig } from "../../hooks/useNodeConfig";
import { chooseConfigEditBase } from "./configPresentation";
import {
  useCameraStorage,
  useCreateTimelapse,
  useDeleteTimelapse,
  useLatestSnapshot,
  useSnapshots,
  useTakeSnapshot,
  useTimelapses,
} from "../../hooks/useCamera";
import { useNodeCommandDetail } from "../../hooks/useCommands";
import { ModalDialog } from "../../components/ModalDialog";
import { formatFileSize, formatRelativeTime } from "../../lib/formatters";
import {
  availabilityLabel,
  connectivityQualifier,
  formatAbsolute,
  IDLE_LIVE_SESSION,
  liveRetryable,
  liveSessionReducer,
  liveShowing,
  presentCameraAction,
  presentCameraPrimary,
  reinstallQualifier,
  presentCameraStatus,
  presentTimelapseStatus,
  primaryImageAltText,
  snapshotAccessibleName,
  timelapseRangeLabel,
  type CameraActionPresentation,
  type CameraStatus,
} from "./cameraPresentation";
import "./CameraTab.css";

/** How many snapshot records the history surface reads. */
const HISTORY_LIMIT = 24;

type Props = {
  cameraEditor: CameraEditor;
  node: NodeSnapshot;
  /** Node-level availability from the Assessment; null when it is not current. */
  actions: NodeActionAvailabilityMap | null;
  /** The exact revision the node applied — the base every settings edit starts
   *  from, so a camera change never rewrites a measurement it did not read. */
  appliedRevision?: ConfigRevision | null;
};

/**
 * The node's camera workspace.
 *
 * The tab itself exists because the Applied Config proves a camera capability —
 * this component never re-decides that, and never reads the hardware discovery
 * flag. It renders only what the camera resource and the Assessment availability
 * can prove, and each resource keeps its own loading, empty and error boundary.
 *
 * Realtime is Pass B plumbing: Node Detail already holds the `camera:{node_id}`
 * subscription, and `snapshot_available`, `snapshot_fetch_failed` and
 * `timelapse_ready` invalidate these queries so REST stays the truth.
 */
export function CameraTab({ cameraEditor, node, actions, appliedRevision = null }: Props) {
  const nodeId = node.node_id;

  const latest = useLatestSnapshot(nodeId);
  const history = useSnapshots(nodeId, { limit: HISTORY_LIMIT });
  const timelapses = useTimelapses(nodeId);
  const takeSnapshot = useTakeSnapshot(nodeId);

  // The live session is LOCAL: it describes this browser's request, never the
  // camera. It writes no camera truth and the REST resource never reads it.
  const [live, dispatchLive] = useReducer(liveSessionReducer, IDLE_LIVE_SESSION);
  const [viewerIndex, setViewerIndex] = useState<number | null>(null);
  const [playing, setPlaying] = useState<Timelapse | null>(null);
  const [composing, setComposing] = useState(false);
  const [manualCommandId, setManualCommandId] = useState<string | null>(null);
  const manualCommand = useNodeCommandDetail(
    nodeId,
    manualCommandId,
    (command) => command && ["completed", "failed", "expired", "superseded"].includes(command.delivery_status)
      ? false
      : 2_000,
  );

  const liveAction = presentCameraAction(actions?.camera_live);
  const snapshotAction = presentCameraAction(actions?.snapshot_request);

  // What the CAMERA is, as opposed to what this browser is doing about it.
  const cameraStatus = presentCameraStatus({
    configured: node.camera_configured,
    capable: node.camera_capable,
    state: node.camera_state,
    failure_code: node.camera_failure_code,
    sensor: node.camera_sensor,
    observed_at: node.camera_observed_at,
    connectivity: node.connectivity_status,
  });

  const historyItems = useMemo(() => history.data?.items ?? [], [history.data]);
  const storedItems = useMemo(
    () => historyItems.filter((item) => item.fetch_status === "stored"),
    [historyItems],
  );

  // The Hub orders snapshots newest first; the first stored record is therefore
  // the newest retained image without any client-side sorting.
  const latestRecord = latest.data?.items[0] ?? null;
  const latestStored = latestRecord?.fetch_status === "stored"
    ? latestRecord
    : storedItems[0] ?? null;

  const manualCaptureId = typeof manualCommand.data?.ack_payload?.capture_id === "string"
    ? manualCommand.data.ack_payload.capture_id
    : null;
  const manualSnapshot = manualCaptureId ? [
    ...(latest.data?.items ?? []),
    ...historyItems,
  ].find((item) => item.capture_id === manualCaptureId) : undefined;
  const manualSaved = manualSnapshot?.fetch_status === "stored";
  const manualActive = takeSnapshot.isPending
    // A command exists but its first read has not landed yet. Without this the
    // control re-enables for one render between the request resolving and the
    // command being read back, offering a second capture the Hub refuses.
    || (manualCommandId !== null && manualCommand.data === undefined
        && !manualCommand.isError)
    || manualCommand.data?.delivery_status === "pending"
    || manualCommand.data?.delivery_status === "sent";
  const manualStorageFailure = manualSnapshot?.fetch_status === "fetch_failed"
    ? manualSnapshotStorageFailure(manualSnapshot.last_error)
    : null;
  const manualSaving = manualCommand.data?.delivery_status === "completed"
    && !manualSaved
    && !manualStorageFailure;
  const manualFailure = manualStorageFailure ?? manualSnapshotFailure(
    takeSnapshot.error,
    manualCommand.data?.delivery_status,
    manualCommand.data?.ack_reason ?? manualCommand.data?.failure_reason,
  );

  function requestSnapshot() {
    setManualCommandId(null);
    takeSnapshot.reset();
    takeSnapshot.mutate(undefined, {
      onSuccess: (command) => setManualCommandId(command.command_id),
    });
  }

  // History is only needed to answer the primary area when the newest record is
  // not itself a stored image — that is the case where an older good frame has
  // to be found before the surface can say anything.
  const needsHistoryForPrimary = latestRecord !== null && latestRecord.fetch_status !== "stored";

  const primary = presentCameraPrimary({
    latest_record: latestRecord,
    latest_stored: latestStored,
    resolved: Boolean(latest.data) && (!needsHistoryForPrimary || Boolean(history.data)),
    request_failed: latest.isError || (needsHistoryForPrimary && history.isError),
    has_cached_data: Boolean(latest.data) || Boolean(history.data),
  });

  // The viewer walks stored frames newest first. A latest image that is newer
  // than the loaded history window still opens instead of silently doing nothing.
  const viewerFrames = useMemo(() => {
    if (!latestStored) return storedItems;
    return storedItems.some((item) => item.snapshot_id === latestStored.snapshot_id)
      ? storedItems
      : [latestStored, ...storedItems];
  }, [latestStored, storedItems]);

  const connectivityNote = connectivityQualifier(node.connectivity_status);

  // Whether STARTING a live view is worth offering. Deliberately not whether
  // one is running: a live view is only ever user-initiated, because it takes
  // the node's camera for as long as it is open.
  const canStartLive = cameraStatus.kind === "ready"
    && liveAction.availability === "immediate";
  const showingLive = liveShowing(live);

  // Guards a late probe answer from a session the user has already moved on
  // from — a stale "busy" landing on a running stream would be a lie.
  const liveAttempt = useRef(0);

  /**
   * Ask the Hub whether live is possible, then open it.
   *
   * The probe exists because an `<img>` reports failure as one untyped error
   * event. Without it "someone else is watching" — calm, self-resolving,
   * obviously retryable — is indistinguishable from a broken camera.
   */
  const startLive = useCallback(async () => {
    dispatchLive({ type: "start" });
    const attempt = ++liveAttempt.current;
    try {
      const availability = await getLiveAvailability(nodeId);
      if (attempt !== liveAttempt.current) return;
      if (availability.available) return;   // the <img> takes it from here
      if (availability.reason === "stream_in_use") {
        dispatchLive({ type: "busy" });
        return;
      }
      dispatchLive({ type: "failed", category: availability.reason });
    } catch {
      if (attempt !== liveAttempt.current) return;
      dispatchLive({ type: "failed", category: "stream_connect_failed" });
    }
  }, [nodeId]);

  const stopLive = useCallback(() => {
    liveAttempt.current++;   // abandon any probe still in flight
    dispatchLive({ type: "stop" });
  }, []);

  /**
   * The `<img>` failed. Re-probe rather than guess.
   *
   * The probe is the only way to tell a stream that was refused because another
   * viewer took the lease in the race between probe and request from one that
   * simply ended, and those need different words.
   */
  const onLiveError = useCallback(async () => {
    const attempt = ++liveAttempt.current;
    try {
      const availability = await getLiveAvailability(nodeId);
      if (attempt !== liveAttempt.current) return;
      if (availability.reason === "stream_in_use") {
        dispatchLive({ type: "busy" });
        return;
      }
      dispatchLive({ type: "failed", category: availability.reason });
    } catch {
      if (attempt !== liveAttempt.current) return;
      dispatchLive({ type: "failed", category: null });
    }
  }, [nodeId]);

  // A camera that leaves `ready` underneath an open live view closes it, and
  // the stored image comes back. The camera's own state explains why, so the
  // live session does not invent a second explanation.
  useEffect(() => {
    if (cameraStatus.kind !== "ready" && showingLive) {
      dispatchLive({ type: "camera_lost" });
    }
  }, [cameraStatus.kind, showingLive]);

  function openViewer(snapshotId: string) {
    const index = viewerFrames.findIndex((item) => item.snapshot_id === snapshotId);
    if (index >= 0) setViewerIndex(index);
  }

  return (
    <div className="cam">
      <CameraStatusPanel status={cameraStatus} nodeName={node.name} />

      <section className="cam-stage" aria-label={`Camera image for ${node.name}`}>
        <div className="cam-frame">
          {showingLive ? (
            <LiveFrame
              /* Keyed by attempt so a retry really is a new element and a new
                 request, rather than a browser reusing a dead response. */
              key={`live-${live.kind === "idle" ? 0 : live.attempt}`}
              nodeName={node.name}
              src={getCameraStreamUrl(nodeId, live.kind === "idle" ? 0 : live.attempt)}
              onConnected={() => dispatchLive({ type: "connected" })}
              onFailed={() => { void onLiveError(); }}
            />
          ) : (
            <PrimaryFrame
              nodeId={nodeId}
              nodeName={node.name}
              primary={primary.state}
              onRetry={() => { void latest.refetch(); void history.refetch(); }}
              onOpen={openViewer}
            />
          )}

          {/* The badge only claims what is already established — while the
              resource is still loading it says nothing at all. */}
          {showingLive ? (
            <span className="cam-badge cam-badge--live">
              <Radio size={13} aria-hidden="true" /> Live stream
            </span>
          ) : primary.state.kind === "image" ? (
            <span className="cam-badge">
              Latest snapshot · {formatRelativeTime(primary.state.snapshot.captured_at)}
            </span>
          ) : primary.state.kind === "loading" ? null : (
            <span className="cam-badge">No image</span>
          )}
        </div>

        <div className="cam-stage-foot">
          <PrimaryCaption
            primary={primary}
            showingLive={showingLive}
            connectivityNote={connectivityNote}
          />
          {showingLive && (
            <button type="button" className="cam-btn" onClick={stopLive}>
              Stop live view
            </button>
          )}
        </div>

        {/* One concise live region for the session. Separate from the image on
            purpose: the picture changes constantly and its status rarely. */}
        <p className="cam-live-status" role="status" aria-live="polite">
          {liveStatusText(live, node.name)}
        </p>

        {liveRetryable(live) && (
          <div className="cam-live-recovery" role="group" aria-label="Live view">
            <p className="cam-live-recovery-text">
              {live.kind === "failed"
                ? `${live.message} The stored image above is unchanged.`
                : "Live view is already open elsewhere. The stored image above is unchanged."}
            </p>
            <button type="button" className="cam-btn" onClick={() => { void startLive(); }}>
              Try live view again
            </button>
          </div>
        )}
      </section>

      <section className="cam-controls" aria-label="Camera controls">
        <ControlRow
          icon={<Radio size={16} aria-hidden="true" />}
          name="Live view"
          presentation={liveAction}
          description="A low-frame-rate look at what the camera sees right now. It uses the node's camera while it is open, so it only runs when you ask for it."
          action={canStartLive ? (
            showingLive ? (
              <button type="button" className="cam-btn" onClick={stopLive}>
                Stop live view
              </button>
            ) : (
              <button
                type="button"
                className="cam-btn cam-btn--primary"
                onClick={() => { void startLive(); }}
                disabled={live.kind === "starting"}
              >
                {live.kind === "starting" ? "Starting…" : "Start live view"}
              </button>
            )
          ) : null}
        />
        <ControlRow
          icon={<Camera size={16} aria-hidden="true" />}
          name="Take snapshot"
          presentation={snapshotAction}
          description="Capture one stored image through the same Camera and Hub path as scheduled snapshots."
          note={showingLive
            ? "Stop the live view before taking a snapshot."
            : manualFailure ?? (manualSaved ? "Snapshot saved." : null)}
          noteRole={manualFailure ? "alert" : "status"}
          action={snapshotAction.availability === "immediate" ? (
            <button
              type="button"
              className="cam-btn cam-btn--primary"
              onClick={requestSnapshot}
              disabled={showingLive || manualActive || manualSaving}
            >
              {manualActive
                ? "Taking snapshot…"
                : manualSaving ? "Saving snapshot…" : "Take snapshot"}
            </button>
          ) : null}
        />
        <ControlRow
          icon={<Settings2 size={16} aria-hidden="true" />}
          name="Camera settings"
          presentation={null}
          description="How often the node takes a snapshot, and at what size."
          action={
            <button
              type="button"
              className="cam-btn"
              onClick={cameraEditor.open}
            >
              Change settings
            </button>
          }
        />
        <ControlRow
          icon={<Film size={16} aria-hidden="true" />}
          name="Timelapse"
          presentation={null}
          description="Rendered by the hub from stored frames. The hub checks the selected range when the render starts."
          action={
            <button
              type="button"
              className="cam-btn cam-btn--primary"
              onClick={() => setComposing(true)}
              disabled={storedItems.length === 0}
            >
              Create timelapse
            </button>
          }
        />
      </section>

      <SnapshotHistory
        nodeId={nodeId}
        items={historyItems}
        isPending={history.isPending}
        isError={history.isError}
        hasData={Boolean(history.data)}
        onRetry={() => void history.refetch()}
        onOpen={openViewer}
      />

      <TimelapseLibrary
        nodeId={nodeId}
        items={timelapses.data?.items ?? []}
        isPending={timelapses.isPending}
        isError={timelapses.isError}
        hasData={Boolean(timelapses.data)}
        onRetry={() => void timelapses.refetch()}
        onPlay={setPlaying}
      />

      <StorageLine nodeId={nodeId} />

      {viewerIndex !== null && viewerFrames[viewerIndex] && (
        <SnapshotViewer
          nodeId={nodeId}
          nodeName={node.name}
          frames={viewerFrames}
          index={viewerIndex}
          onIndex={setViewerIndex}
          onClose={() => setViewerIndex(null)}
        />
      )}

      {playing && (
        <TimelapsePlayer
          nodeId={nodeId}
          timelapse={playing}
          onClose={() => setPlaying(null)}
        />
      )}

      {composing && (
        <TimelapseComposer
          nodeId={nodeId}
          frames={storedItems}
          onClose={() => setComposing(false)}
        />
      )}

      {cameraEditor.edit && (
        <CameraSettingsDialog
          nodeId={nodeId}
          appliedConfig={appliedRevision?.body ?? null}
          actions={actions}
          editor={cameraEditor}
          onClose={() => cameraEditor.close(cameraEditor.stale)}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Primary frame
// ---------------------------------------------------------------------------

function PrimaryFrame({
  nodeId,
  nodeName,
  primary,
  onRetry,
  onOpen,
}: {
  nodeId: string;
  nodeName: string;
  primary: ReturnType<typeof presentCameraPrimary>["state"];
  onRetry: () => void;
  onOpen: (snapshotId: string) => void;
}) {
  const [brokenImage, setBrokenImage] = useState<string | null>(null);

  if (primary.kind === "loading") {
    return <div className="cam-frame-state cam-frame-state--loading" role="status">Loading the latest image…</div>;
  }
  if (primary.kind === "unavailable") {
    return (
      <div className="cam-frame-state" role="alert">
        <CameraOff size={26} aria-hidden="true" />
        <strong>Camera data could not be loaded</strong>
        <p>The camera resource did not answer. The rest of this node is unaffected.</p>
        <button type="button" className="cam-btn" onClick={onRetry}>Retry</button>
      </div>
    );
  }
  if (primary.kind === "waiting_first_frame") {
    return (
      <div className="cam-frame-state">
        <Camera size={26} aria-hidden="true" />
        <strong>Waiting for the first image</strong>
        <p>This node has a configured camera. Its first stored frame appears here as soon as the hub captures one.</p>
      </div>
    );
  }
  if (primary.kind === "first_fetch_pending") {
    return (
      <div className="cam-frame-state">
        <Camera size={26} aria-hidden="true" />
        <strong>Waiting for the first image</strong>
        <p>A capture from {formatAbsolute(primary.attempt.captured_at)} has not been fetched by the hub yet.</p>
      </div>
    );
  }
  if (primary.kind === "first_fetch_failed") {
    return (
      <div className="cam-frame-state cam-frame-state--error" role="alert">
        <CameraOff size={26} aria-hidden="true" />
        <strong>The latest image fetch failed</strong>
        <p>
          The capture from {formatAbsolute(primary.attempt.captured_at)} could not be retrieved, and no
          earlier image is stored.
          {primary.attempt.last_error ? ` Reported reason: ${primary.attempt.last_error}` : ""}
        </p>
      </div>
    );
  }
  if (primary.kind === "no_retained_image") {
    return (
      <div className="cam-frame-state">
        <Camera size={26} aria-hidden="true" />
        <strong>No retained image</strong>
        <p>Every stored frame for this node has been removed by retention.</p>
      </div>
    );
  }

  const snapshot = primary.snapshot;
  if (brokenImage === snapshot.snapshot_id) {
    return (
      <div className="cam-frame-state">
        <CameraOff size={26} aria-hidden="true" />
        <strong>Image could not be displayed</strong>
        <p>The browser could not render this stored image. The hub still reports it as stored.</p>
      </div>
    );
  }

  return (
    <button
      type="button"
      className="cam-frame-open"
      onClick={() => onOpen(snapshot.snapshot_id)}
      aria-label={`Open ${snapshotAccessibleName(snapshot)} in a larger view`}
    >
      <img
        className="cam-media"
        src={getSnapshotImageUrl(nodeId, snapshot.snapshot_id)}
        alt={primaryImageAltText(nodeName, snapshot.captured_at)}
        onError={() => setBrokenImage(snapshot.snapshot_id)}
      />
    </button>
  );
}

function PrimaryCaption({
  primary,
  showingLive,
  connectivityNote,
}: {
  primary: ReturnType<typeof presentCameraPrimary>;
  showingLive: boolean;
  connectivityNote: string | null;
}) {
  const lines: string[] = [];
  const state = primary.state;

  if (showingLive) {
    // No frame rate is promised anywhere: none has been measured.
    lines.push("Live view from the node's camera — a low-frame-rate grow check, sent as the node manages it.");
  } else if (state.kind === "image") {
    // A frame from before a repair is still this node's, and is labelled as
    // what it is. It never stands in for a current view, and the runtime
    // status beside it keeps saying what the camera can do today.
    const historical = reinstallQualifier(state.snapshot);
    lines.push(
      historical
        ? `${historical}. This is the newest image the hub still holds for this node.`
        : `Stored snapshot, captured ${formatAbsolute(state.snapshot.captured_at)}.`,
    );
    if (state.failed_latest) {
      lines.push(
        `A newer capture at ${formatAbsolute(state.failed_latest.captured_at)} failed to fetch${
          state.failed_latest.last_error ? ` — ${state.failed_latest.last_error}` : ""
        }. The image above is the last one stored successfully.`,
      );
    } else if (state.pending_latest) {
      lines.push(
        `A newer capture at ${formatAbsolute(state.pending_latest.captured_at)} has not been fetched yet.`,
      );
    }
    if (connectivityNote) lines.push(connectivityNote);
  }

  if (primary.refresh_failed) {
    lines.push("Refreshing the camera resource failed — this is the last camera data loaded successfully.");
  }

  if (lines.length === 0) return <span className="cam-caption" />;
  return (
    <span className="cam-caption">
      {lines.map((line) => <span key={line}>{line}</span>)}
    </span>
  );
}



/**
 * The live image, and the teardown that makes "Stop" mean stop.
 *
 * Removing an `<img>` from the DOM does NOT reliably end an in-flight
 * multipart load. Measured in Chrome against the real stack: after the user
 * pressed Stop, the Hub still held its per-node stream lease more than 24
 * seconds later, because the browser had not closed the connection — so the
 * node's camera stayed held by a stream nobody was watching, and a second
 * viewer was told the camera was busy when it was not.
 *
 * Clearing `src` on the way out aborts the load, which closes the connection,
 * which lets the Hub release the lease and the node release its camera. It is
 * done in a cleanup rather than at the click, so it covers every exit: Stop,
 * a retry, the camera failing underneath, and navigating away from the tab.
 */
function LiveFrame({
  nodeName,
  src,
  onConnected,
  onFailed,
}: {
  nodeName: string;
  src: string;
  onConnected: () => void;
  onFailed: () => void;
}) {
  const frame = useRef<HTMLImageElement | null>(null);

  useEffect(() => {
    const element = frame.current;
    return () => {
      if (!element) return;
      // Assigning an empty src and then removing the attribute is what
      // actually cancels a pending multipart response; unmounting alone does
      // not, and neither does removing the attribute on its own.
      element.src = "";
      element.removeAttribute("src");
    };
  }, []);

  return (
    <img
      ref={frame}
      className="cam-media"
      src={src}
      /* Names the source, not the picture: describing every changing frame to a
         screen reader would be noise, and the stream's status is announced in
         its own region below. */
      alt={`Live view from ${nodeName}`}
      onLoad={onConnected}
      onError={onFailed}
    />
  );
}

// ---------------------------------------------------------------------------
// Camera state
// ---------------------------------------------------------------------------

/**
 * What the camera itself is doing, above everything else on the tab.
 *
 * Present for a CONFIGURED camera whatever its state, including failed and
 * offline — that is the whole point. A tab that disappears when the camera
 * breaks takes the explanation and the stored history with it, exactly when
 * someone needs both.
 *
 * A ready camera says nothing here. Silence is the correct amount of chrome
 * for "working".
 */
function CameraStatusPanel({
  status,
  nodeName,
}: {
  status: CameraStatus;
  nodeName: string;
}) {
  const [showTechnical, setShowTechnical] = useState(false);

  if (status.kind === "ready") return null;

  if (status.kind === "offline") {
    return (
      <section className="cam-status cam-status--offline" aria-label="Camera status">
        <CameraOff size={20} aria-hidden="true" />
        <div className="cam-status-body">
          <strong>{nodeName} is offline</strong>
          <p>
            Live view isn't available while the node is out of contact. Stored
            snapshots and timelapses below are unaffected.
          </p>
          {status.last_known && (
            <p className="cam-status-aside">
              When it was last in contact its camera was {
                status.last_known === "ready" ? "working" : status.last_known.replace("_", " ")
              }
              {status.observed_at ? ` (${formatAbsolute(status.observed_at)})` : ""}.
              That is the last thing it reported, not its state now.
            </p>
          )}
        </div>
      </section>
    );
  }

  if (status.kind === "failed") {
    return (
      <section className="cam-status cam-status--failed" role="alert" aria-label="Camera status">
        <CameraOff size={20} aria-hidden="true" />
        <div className="cam-status-body">
          <strong>{status.headline}</strong>
          <p>{status.explanation}</p>
          {status.next_step && <p className="cam-status-step">{status.next_step}</p>}
          <p className="cam-status-aside">
            Snapshots and timelapses already stored stay available below.
          </p>
          <button
            type="button"
            className="cam-linkish"
            aria-expanded={showTechnical}
            onClick={() => setShowTechnical((open) => !open)}
          >
            Technical details
          </button>
          {showTechnical && (
            <dl className="cam-status-technical">
              <dt>Reported reason</dt>
              <dd>{status.failure_code ?? "not reported"}</dd>
              <dt>Expected sensor</dt>
              <dd>{status.sensor ?? "not reported"}</dd>
              <dt>Last reported</dt>
              <dd>{status.observed_at ? formatAbsolute(status.observed_at) : "unknown"}</dd>
            </dl>
          )}
        </div>
      </section>
    );
  }

  if (status.kind === "not_supported") {
    return (
      <section className="cam-status cam-status--failed" role="alert" aria-label="Camera status">
        <CameraOff size={20} aria-hidden="true" />
        <div className="cam-status-body">
          <strong>This node reports no camera</strong>
          <p>
            A camera is configured for {nodeName}, but the node says it has none.
            Check that it is set to the right board.
          </p>
        </div>
      </section>
    );
  }

  return (
    <section className="cam-status" aria-label="Camera status">
      <Camera size={20} aria-hidden="true" />
      <div className="cam-status-body">
        <strong>Camera status unavailable</strong>
        <p>
          This node hasn't reported whether its camera started. Stored snapshots
          below are still shown; live view stays unavailable until it does.
        </p>
      </div>
    </section>
  );
}

/** One short sentence about the live session, for the status region. */
function liveStatusText(live: ReturnType<typeof liveSessionReducer>, nodeName: string): string {
  if (live.kind === "starting") return `Starting live view from ${nodeName}…`;
  if (live.kind === "live") return `Live view from ${nodeName} is open.`;
  if (live.kind === "busy") return "Live view is already open elsewhere.";
  if (live.kind === "failed") return live.message;
  return "";
}

// ---------------------------------------------------------------------------
// Camera settings
// ---------------------------------------------------------------------------

/** Standard Alpha snapshot sizes. UXGA is not offered; a stored one is kept. */
const SNAPSHOT_SIZES = [
  { value: "svga", label: "SVGA — 800 × 600", desc: "The default. A good balance of detail and file size." },
  { value: "vga", label: "VGA — 640 × 480", desc: "Smaller files." },
];

/** Standard Alpha live sizes. No frame rate is quoted: none is measured. */
const LIVE_SIZES = [
  { value: "vga", label: "VGA — 640 × 480", desc: "The default." },
  { value: "qvga", label: "QVGA — 320 × 240", desc: "Less data over the network." },
];

const SNAPSHOT_INTERVALS = [
  { value: 300, label: "Every 5 minutes" },
  { value: 600, label: "Every 10 minutes" },
  { value: 900, label: "Every 15 minutes" },
  { value: 1800, label: "Every 30 minutes" },
  { value: 3600, label: "Every hour" },
  { value: 21600, label: "Every 6 hours" },
];

/**
 * Ongoing camera settings, through the ordinary config authority.
 *
 * It edits the APPLIED revision and pushes it as a normal config revision, so
 * the hub validates it, versions it, and the node acknowledges it exactly as it
 * does every other setting. There is no camera settings store, no direct write
 * to the node, and no local state that outlives the push.
 */
function CameraSettingsDialog({
  editor,
  nodeId,
  appliedConfig,
  actions,
  onClose,
}: {
  nodeId: string;
  editor: CameraEditor;
  appliedConfig: ConfigPayload | null;
  actions: NodeActionAvailabilityMap | null;
  onClose: () => void;
}) {
  const base = useMemo(
    () => chooseConfigEditBase(null, appliedConfig),
    [appliedConfig],
  );
  const current = base.camera;
  const edit = editor.edit!;
  const { snapshot_interval: snapshotInterval, snapshot_resolution: snapshotSize,
    stream_resolution: liveSize } = edit.draft;
  const setSnapshotInterval = (snapshot_interval: number) => editor.change({ snapshot_interval });
  const setSnapshotSize = (snapshot_resolution: string) => editor.change({ snapshot_resolution });
  const setLiveSize = (stream_resolution: string) => editor.change({ stream_resolution });

  const push = usePushConfig(nodeId);
  const pushAction = presentCameraAction(actions?.config_push);
  const canPush = pushAction.activatable;

  // A stored value the Standard list no longer offers — a legacy UXGA, say — is
  // shown rather than silently rewritten. Choosing anything replaces it.
  const legacySnapshot = current?.snapshot_resolution
    && !SNAPSHOT_SIZES.some((size) => size.value === current.snapshot_resolution)
    ? current.snapshot_resolution : null;
  const legacyLive = current?.stream_resolution
    && !LIVE_SIZES.some((size) => size.value === current.stream_resolution)
    ? current.stream_resolution : null;
  const legacyStorage = current?.storage_mode && current.storage_mode !== "hub"
    ? current.storage_mode : null;

  const changed = current !== null && (
    snapshotInterval !== current.snapshot_interval
    || snapshotSize !== current.snapshot_resolution
    || liveSize !== current.stream_resolution
  );

  function save() {
    if (!canPush || editor.stale || push.isPending || !changed) return;
    push.mutate(
      {
        ...base,
        edit: edit.guard,
        camera: {
          // Storage is not a choice in Alpha: the hub is the one place a
          // snapshot goes. A legacy sd/both value is normalised on save
          // rather than preserved as a promise nothing keeps.
          storage_mode: "hub",
          snapshot_interval: snapshotInterval,
          snapshot_resolution: snapshotSize,
          stream_resolution: liveSize,
        },
      },
      { onSuccess: () => onClose() },
    );
  }

  return (
    <ModalDialog title="Camera settings" onClose={onClose}>
      <div className="cam-settings">
        <fieldset className="cam-field">
          <legend>Snapshot every</legend>
          <div className="cam-choices">
            {SNAPSHOT_INTERVALS.map((option) => (
              <label key={option.value} className="cam-choice">
                <input
                  type="radio"
                  name="cam-interval"
                  value={option.value}
                  checked={snapshotInterval === option.value}
                  onChange={() => setSnapshotInterval(option.value)}
                />
                <span>{option.label}</span>
              </label>
            ))}
          </div>
        </fieldset>

        <fieldset className="cam-field">
          <legend>Snapshot size</legend>
          <div className="cam-choices cam-choices--stacked">
            {SNAPSHOT_SIZES.map((option) => (
              <label key={option.value} className="cam-choice">
                <input
                  type="radio"
                  name="cam-snapshot-size"
                  value={option.value}
                  checked={snapshotSize === option.value}
                  onChange={() => setSnapshotSize(option.value)}
                />
                <span>
                  <strong>{option.label}</strong>
                  <em>{option.desc}</em>
                </span>
              </label>
            ))}
          </div>
          {legacySnapshot && (
            <p className="cam-field-note">
              This node is currently set to {legacySnapshot.toUpperCase()}, which
              is kept from an earlier setup. Choosing a size above replaces it.
            </p>
          )}
        </fieldset>

        <fieldset className="cam-field">
          <legend>Live view size</legend>
          <div className="cam-choices cam-choices--stacked">
            {LIVE_SIZES.map((option) => (
              <label key={option.value} className="cam-choice">
                <input
                  type="radio"
                  name="cam-live-size"
                  value={option.value}
                  checked={liveSize === option.value}
                  onChange={() => setLiveSize(option.value)}
                />
                <span>
                  <strong>{option.label}</strong>
                  <em>{option.desc}</em>
                </span>
              </label>
            ))}
          </div>
          {legacyLive && (
            <p className="cam-field-note">
              This node is currently set to {legacyLive.toUpperCase()}, kept from
              an earlier setup. Choosing a size above replaces it.
            </p>
          )}
        </fieldset>

        <div className="cam-field">
          <strong>Where snapshots are kept</strong>
          <p className="cam-field-note">
            On the hub. This is the only storage NodeGarden supports today.
            {legacyStorage
              ? ` This node's configuration still says "${legacyStorage}", which was never implemented; saving these settings sets it to hub storage.`
              : ""}
          </p>
        </div>

        {!canPush && (
          <p className="cam-field-note" role="status">
            {pushAction.reason ?? "Configuration changes can't be sent right now."}
          </p>
        )}
        {(editor.stale || push.isError) && (
          <p className="cam-inline-error" role="alert">
            {editor.stale ? CAMERA_CONFLICT : "The settings could not be saved. Nothing was changed on the node."}
          </p>
        )}

        <div className="cam-settings-actions">
          <button type="button" className="cam-btn" onClick={onClose}>Cancel</button>
          <button
            type="button"
            className="cam-btn cam-btn--primary"
            onClick={save}
            disabled={!canPush || editor.stale || !changed || push.isPending}
          >
            {push.isPending ? "Saving…" : "Save settings"}
          </button>
        </div>
        <p className="cam-field-note">
          Saved settings become a new configuration revision. The node applies it
          when it next accepts one — this screen never changes the node directly.
        </p>
      </div>
    </ModalDialog>
  );
}

// ---------------------------------------------------------------------------
// Controls
// ---------------------------------------------------------------------------

/**
 * One camera control. A backend `blocked` state is a readable row with its
 * reason rather than a grey button with nothing to say, and a button only
 * appears when the action can genuinely run.
 */
function ControlRow({
  icon,
  name,
  presentation,
  description,
  note,
  noteRole,
  action,
}: {
  icon: React.ReactNode;
  name: string;
  presentation: CameraActionPresentation | null;
  description?: string;
  note?: string | null;
  noteRole?: "status" | "alert";
  action?: React.ReactNode;
}) {
  const reason = presentation?.reason ?? description ?? null;
  return (
    <div className="cam-control">
      <span className="cam-control-icon" aria-hidden="true">{icon}</span>
      <div className="cam-control-body">
        <strong>{name}</strong>
        {presentation && (
          <span className={`cam-availability cam-availability--${presentation.availability}`}>
            {availabilityLabel(presentation)}
          </span>
        )}
        {reason && <p>{reason}</p>}
        {note && <p className="cam-control-note" role={noteRole}>{note}</p>}
      </div>
      {action ?? null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Snapshot history
// ---------------------------------------------------------------------------

function SnapshotHistory({
  nodeId,
  items,
  isPending,
  isError,
  hasData,
  onRetry,
  onOpen,
}: {
  nodeId: string;
  items: Snapshot[];
  isPending: boolean;
  isError: boolean;
  hasData: boolean;
  onRetry: () => void;
  onOpen: (snapshotId: string) => void;
}) {
  return (
    <section className="cam-section" aria-labelledby="cam-history-title">
      <div className="cam-section-head">
        <h3 id="cam-history-title">Snapshot history</h3>
        {isError && hasData && (
          <span className="cam-section-note">Refresh failed — showing the last loaded history.</span>
        )}
      </div>

      {isPending && !hasData ? (
        <p className="cam-muted" role="status">Loading snapshot history…</p>
      ) : isError && !hasData ? (
        <div className="cam-inline-error" role="alert">
          <span>Snapshot history could not be loaded.</span>
          <button type="button" className="cam-btn" onClick={onRetry}>Retry</button>
        </div>
      ) : items.length === 0 ? (
        <p className="cam-muted">No snapshots have been recorded for this node yet.</p>
      ) : (
        <ul className="cam-gallery">
          {items.map((item) => (
            <li key={item.snapshot_id}>
              {item.fetch_status === "stored" ? (
                <button
                  type="button"
                  className="cam-thumb"
                  onClick={() => onOpen(item.snapshot_id)}
                  aria-label={snapshotAccessibleName(item)}
                >
                  <img
                    src={getSnapshotImageUrl(nodeId, item.snapshot_id)}
                    alt=""
                    loading="lazy"
                    decoding="async"
                  />
                  <span className="cam-thumb-time">{formatRelativeTime(item.captured_at)}</span>
                </button>
              ) : (
                <div className={`cam-thumb cam-thumb--fact cam-thumb--${item.fetch_status}`}>
                  <span className="cam-thumb-fact">{snapshotFactLabel(item)}</span>
                  <span className="cam-thumb-time">{formatRelativeTime(item.captured_at)}</span>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function snapshotFactLabel(snapshot: Snapshot): string {
  if (snapshot.fetch_status === "fetch_failed") return "Fetch failed";
  if (snapshot.fetch_status === "pruned") return "Removed by retention";
  if (snapshot.fetch_status === "pending_fetch") return "Not fetched yet";
  return snapshot.fetch_status;
}

// ---------------------------------------------------------------------------
// Timelapses
// ---------------------------------------------------------------------------

function TimelapseLibrary({
  nodeId,
  items,
  isPending,
  isError,
  hasData,
  onRetry,
  onPlay,
}: {
  nodeId: string;
  items: Timelapse[];
  isPending: boolean;
  isError: boolean;
  hasData: boolean;
  onRetry: () => void;
  onPlay: (timelapse: Timelapse) => void;
}) {
  const remove = useDeleteTimelapse(nodeId);
  const [pendingDelete, setPendingDelete] = useState<Timelapse | null>(null);

  return (
    <section className="cam-section" aria-labelledby="cam-timelapse-title">
      <div className="cam-section-head">
        <h3 id="cam-timelapse-title">Timelapses</h3>
        {isError && hasData && (
          <span className="cam-section-note">Refresh failed — showing the last loaded list.</span>
        )}
      </div>

      {isPending && !hasData ? (
        <p className="cam-muted" role="status">Loading timelapses…</p>
      ) : isError && !hasData ? (
        <div className="cam-inline-error" role="alert">
          <span>Timelapses could not be loaded.</span>
          <button type="button" className="cam-btn" onClick={onRetry}>Retry</button>
        </div>
      ) : items.length === 0 ? (
        <p className="cam-muted">No timelapses have been rendered for this node yet.</p>
      ) : (
        <ul className="cam-clips">
          {items.map((timelapse) => {
            const status = presentTimelapseStatus(timelapse.render_status);
            const label = timelapseRangeLabel(timelapse);
            return (
              <li key={timelapse.timelapse_id} className="cam-clip">
                <div className="cam-clip-body">
                  <strong>{label}</strong>
                  <span className={`cam-clip-status cam-clip-status--${status.tone}`}>
                    {status.label}
                    {status.status === "completed" && timelapse.file_size != null
                      && ` · ${formatFileSize(timelapse.file_size)}`}
                  </span>
                  {status.status === "failed" && (
                    <span className="cam-muted" role="alert">
                      {timelapseFailureReason(timelapse.failure_code)} You can create a new timelapse to retry.
                    </span>
                  )}
                  <span className="cam-muted">Created {formatAbsolute(timelapse.created_at)}</span>
                </div>
                <div className="cam-clip-actions">
                  <button
                    type="button"
                    className="cam-btn"
                    onClick={() => onPlay(timelapse)}
                    disabled={!status.playable}
                  >
                    Play
                  </button>
                  {status.playable ? (
                    <a
                      className="cam-btn"
                      href={getTimelapseVideoUrl(nodeId, timelapse.timelapse_id)}
                      download={`${label}.mp4`}
                    >
                      <Download size={14} aria-hidden="true" /> Download
                    </a>
                  ) : (
                    <button type="button" className="cam-btn" disabled>
                      <Download size={14} aria-hidden="true" /> Download
                    </button>
                  )}
                  <button
                    type="button"
                    className="cam-btn cam-btn--danger"
                    disabled={remove.isPending || status.status === "rendering"}
                    onClick={() => setPendingDelete(timelapse)}
                    aria-label={`Delete timelapse ${label}`}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {remove.isError && (
        <p className="cam-inline-error" role="alert">
          {errorMessage(remove.error, "The timelapse could not be deleted.")}
        </p>
      )}

      {/* The shared dialog rather than the browser's native confirmation: that
          one steps outside the app's focus management, cannot be styled to
          match, and leaves a screen reader in a different context from the
          page it was called from. */}
      {pendingDelete && (
        <ModalDialog title="Delete this timelapse?" onClose={() => setPendingDelete(null)}>
          <div className="cam-settings">
            <p className="cam-field-note">
              {timelapseRangeLabel(pendingDelete)} will be removed, along with the
              rendered video file. The snapshots it was made from are not affected.
            </p>
            <div className="cam-settings-actions">
              <button
                type="button"
                className="cam-btn"
                onClick={() => setPendingDelete(null)}
              >
                Keep it
              </button>
              <button
                type="button"
                className="cam-btn cam-btn--danger"
                disabled={remove.isPending}
                onClick={() => {
                  remove.mutate(pendingDelete.timelapse_id, {
                    onSettled: () => setPendingDelete(null),
                  });
                }}
              >
                {remove.isPending ? "Deleting…" : "Delete timelapse"}
              </button>
            </div>
          </div>
        </ModalDialog>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Dialogs
// ---------------------------------------------------------------------------

function SnapshotViewer({
  nodeId,
  nodeName,
  frames,
  index,
  onIndex,
  onClose,
}: {
  nodeId: string;
  nodeName: string;
  frames: Snapshot[];
  index: number;
  onIndex: (index: number) => void;
  onClose: () => void;
}) {
  const frame = frames[index];
  return (
    <ModalDialog
      title="Stored snapshot"
      description={`${snapshotAccessibleName(frame)} · ${index + 1} of ${frames.length}`}
      onClose={onClose}
      size="wide"
      footer={
        <div className="cam-viewer-bar">
          <button
            type="button"
            className="cam-btn"
            onClick={() => onIndex(index + 1)}
            disabled={index >= frames.length - 1}
          >
            <ChevronLeft size={16} aria-hidden="true" /> Older
          </button>
          <button
            type="button"
            className="cam-btn"
            onClick={() => onIndex(index - 1)}
            disabled={index <= 0}
          >
            Newer <ChevronRight size={16} aria-hidden="true" />
          </button>
        </div>
      }
    >
      <img
        className="cam-viewer-img"
        src={getSnapshotImageUrl(nodeId, frame.snapshot_id)}
        alt={primaryImageAltText(nodeName, frame.captured_at)}
      />
    </ModalDialog>
  );
}

function TimelapsePlayer({
  nodeId,
  timelapse,
  onClose,
}: {
  nodeId: string;
  timelapse: Timelapse;
  onClose: () => void;
}) {
  return (
    <ModalDialog
      title="Timelapse"
      description={timelapseRangeLabel(timelapse)}
      onClose={onClose}
      size="wide"
    >
      {/* The hub renders MP4; the browser plays it with its own controls. */}
      <video
        className="cam-video"
        src={getTimelapseVideoUrl(nodeId, timelapse.timelapse_id)}
        controls
        preload="metadata"
        playsInline
      />
    </ModalDialog>
  );
}

/**
 * Choosing the source range for a render. Start and end are the only parameters
 * the canonical endpoint takes, and both are picked from stored frames — the
 * hub validates the selection and its answer is what the user sees.
 */
function TimelapseComposer({
  nodeId,
  frames,
  onClose,
}: {
  nodeId: string;
  frames: Snapshot[];
  onClose: () => void;
}) {
  const create = useCreateTimelapse(nodeId);
  // Frames arrive newest first; oldest first reads like a range selection.
  const ordered = useMemo(() => [...frames].reverse(), [frames]);
  const [start, setStart] = useState(() => ordered[0]?.captured_at ?? "");
  const [end, setEnd] = useState(() => ordered[ordered.length - 1]?.captured_at ?? "");

  function submit(event: React.FormEvent) {
    event.preventDefault();
    create.mutate({ start, end }, { onSuccess: onClose });
  }

  return (
    <ModalDialog
      title="Create timelapse"
      description="The hub renders the video from the frames it has stored in this range."
      onClose={onClose}
      footer={
        <div className="cam-viewer-bar">
          <button type="button" className="cam-btn" onClick={onClose}>Cancel</button>
          <button
            type="submit"
            form="cam-composer"
            className="cam-btn cam-btn--primary"
            disabled={create.isPending}
          >
            {create.isPending ? "Starting render…" : "Start render"}
          </button>
        </div>
      }
    >
      <form id="cam-composer" className="cam-composer" onSubmit={submit}>
        <label>
          <span>From</span>
          <select value={start} onChange={(event) => setStart(event.target.value)}>
            {ordered.map((frame) => (
              <option key={frame.snapshot_id} value={frame.captured_at}>
                {formatAbsolute(frame.captured_at)}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>To</span>
          <select value={end} onChange={(event) => setEnd(event.target.value)}>
            {ordered.map((frame) => (
              <option key={frame.snapshot_id} value={frame.captured_at}>
                {formatAbsolute(frame.captured_at)}
              </option>
            ))}
          </select>
        </label>
        <p className="cam-muted">
          A started render is queued, not finished. The list updates when the hub reports the render as ready.
        </p>
        {create.isError && (
          <p className="cam-inline-error" role="alert">
            {errorMessage(create.error, "The render could not be started.")}
          </p>
        )}
      </form>
    </ModalDialog>
  );
}

// ---------------------------------------------------------------------------
// Storage
// ---------------------------------------------------------------------------

function StorageLine({ nodeId }: { nodeId: string }) {
  const storage = useCameraStorage(nodeId);
  if (!storage.data) return null;
  const data = storage.data;
  return (
    <p className="cam-storage">
      <HardDrive size={15} aria-hidden="true" />
      <span>
        {data.snapshot_count} stored snapshots · {data.timelapse_count} timelapses ·{" "}
        {formatFileSize(data.total_storage_bytes)} on disk · {data.retention_days}-day retention
      </span>
      <Link to="/settings">Storage settings</Link>
    </p>
  );
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

function manualSnapshotFailure(
  requestError: unknown,
  deliveryStatus: string | undefined,
  reason: string | null | undefined,
): string | null {
  if (requestError instanceof Error) return requestError.message;
  if (!["failed", "expired", "superseded"].includes(deliveryStatus ?? "")) return null;
  if (reason === "camera_busy") return "The Camera is busy. Stop Live and try again.";
  if (reason === "camera_not_ready") return "The Camera isn't ready to take a snapshot.";
  if (reason === "capture_failed") return "The Camera couldn't take that snapshot. Try again.";
  if (deliveryStatus === "expired") return "The snapshot request expired before the node accepted it.";
  if (deliveryStatus === "superseded") return "This snapshot request belongs to an earlier setup.";
  return "The snapshot couldn't be taken. Try again.";
}

function manualSnapshotStorageFailure(reason: string | null): string {
  if (reason === "fetch_timeout" || reason === "connection_failed" || reason === "runtime_ip_unavailable") {
    return "The Camera took the snapshot, but the Hub couldn't retrieve it. Try again.";
  }
  if (reason === "storage_failed") {
    return "The Camera took the snapshot, but the Hub couldn't save it.";
  }
  if (reason === "too_large") {
    return "The Camera took the snapshot, but the image was too large for the Hub to store safely.";
  }
  return "The Camera took the snapshot, but the Hub couldn't store a valid image. Try again.";
}

function timelapseFailureReason(code: string | null): string {
  if (code === "not_enough_frames") return "There weren't enough stored snapshots in that range.";
  if (code === "invalid_range") return "The selected date range wasn't valid.";
  if (code === "source_missing") return "One of the selected snapshots is no longer available.";
  if (code === "source_invalid") return "One of the selected snapshots could not be read safely.";
  if (code === "hub_restarted") return "The Hub restarted while it was working.";
  if (code === "storage_failed") return "The Hub couldn't save the finished video.";
  return "The Hub couldn't finish rendering the video.";
}
