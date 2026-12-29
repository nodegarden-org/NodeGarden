import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { getSnapshotImageUrl } from "../../api/camera";
import { CameraCard } from "../../design-system/product/ObjectViews";
import { ReadingSummary } from "./DetailSections";
import { useAlertRules } from "../../hooks/useAlerts";
import { useSnapshots } from "../../hooks/useCamera";
import { useReadingPreviews } from "./useReadingPreviews";
import { ReadingEvents } from "./ReadingsTab";
import { readingsHref } from "./detailViewModel";
import { useChannel } from "../../providers/useWebSocket";
import { boardChannels, configuredLimits, presentChannel, rulesForChannel, type BoardSource, type Scope } from "./measurementBoard";
export { Section } from "./DetailSections";

export function OverviewReadings({ scope, sources }: { scope: Scope; sources: BoardSource[] }) {
  const { channels } = boardChannels(scope, sources);
  const { pathname, search } = useLocation();
  const rules = useAlertRules({ enabled: true });
  const node = scope.kind === "node";
  const readings = [...channels.values()].slice(0, node ? undefined : 4);
  const [now] = useState(() => new Date());
  const { preview, received } = useReadingPreviews(readings, now, true);
  if (!readings.length) return null;
  const path = node ? `/nodes/${encodeURIComponent(scope.id)}` : pathname;
  const measurements = readings.map(channel => {
    const limits = rules.isSuccess ? configuredLimits(rulesForChannel(channel, rules.data.items)) : undefined;
    return presentChannel(channel, preview(channel), limits);
  });
  return (
    <ReadingSummary node={node} measurements={measurements} href={id => readingsHref(path, search, id, node)}>
      {sources.map(({ node }) => <ReadingEvents key={node.node_id} node={node} received={() => received(node.node_id)} />)}
    </ReadingSummary>
  );
}

/** Read a stored frame only. Live video, commands and image history
 * continue to use CameraTab with its normal capability checks. */
export function StoredCamera({ nodeId, name, context }: { nodeId: string; name: string; context: string }) {
  useChannel(`camera:${nodeId}`);
  const snapshots = useSnapshots(nodeId, { fetchStatus: "stored", limit: 1 });
  const frame = snapshots.data?.items[0];
  return (
    <>
      <CameraCard camera={{
        name, context,
        state: frame ? {
          status: "stored", src: getSnapshotImageUrl(nodeId, frame.snapshot_id),
          alt: `Stored snapshot from ${name}`,
          capturedLabel: new Date(frame.captured_at).toLocaleString() + (frame.before_last_reinstall ? " · Before last reinstall" : ""),
        } : snapshots.isSuccess ? { status: "waiting" } : {
          status: "unavailable", reason: snapshots.isError ? "Stored snapshots could not be loaded." : "Checking stored snapshots…",
        },
      }} />
      <p><Link className="detail-link" to={`/nodes/${encodeURIComponent(nodeId)}/camera`}>Open camera and image history</Link></p>
    </>
  );
}
