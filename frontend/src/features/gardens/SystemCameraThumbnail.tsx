import { useState } from "react";
import { Link } from "react-router-dom";
import { getSnapshotImageUrl } from "../../api/camera";
import { useSnapshots } from "../../hooks/useCamera";

/**
 * Optional camera thumbnail for a system.
 *
 * Mounted only when exactly one provisioned camera node exists, so the
 * snapshot request never fires for zero or several candidates. A system whose
 * camera is currently offline may still show its last stored snapshot — the
 * image is history, not a liveness claim. Any failure stays on the image
 * surface: the card axes are untouched and no space is reserved.
 */
export function SystemCameraThumbnail({ nodeId, systemName }: {
  nodeId: string;
  systemName: string;
}) {
  const snapshots = useSnapshots(nodeId, { fetchStatus: "stored", limit: 1 });
  const [broken, setBroken] = useState(false);
  const snapshot = snapshots.data?.items?.[0];
  if (!snapshot || broken) return null;

  return (
    <Link className="gd-camera" to={`/nodes/${nodeId}/camera`} aria-label={`Open the ${systemName} camera`}>
      <img
        src={getSnapshotImageUrl(nodeId, snapshot.snapshot_id)}
        alt=""
        loading="lazy"
        onError={() => setBroken(true)}
      />
    </Link>
  );
}
