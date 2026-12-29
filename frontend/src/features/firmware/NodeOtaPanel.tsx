import { useNavigate } from "react-router-dom";
import { useLivingCurrent } from "../../hooks/useLivingCurrent";
import { fwMemory, session } from "./firmwareMemory";
import type { ActionAvailability } from "../../api/nodeDetail";
import type { OtaStatus } from "../../api/firmware";
import { Chip } from "../../components/Chip";
import { useAssessmentFollowsOtaStatus, useOtaStatus } from "../../hooks/useFirmware";
import { OtaLifecycle } from "./OtaLifecycle";
import { OtaRecovery } from "./OtaRecovery";
import {
  currentArtifact,
  firmwareLabel,
  deviceAvailability,
  presentArtifactVerdict,
  presentReason,
  readinessSignature,
} from "./otaPresentation";
import type { OtaTargetArtifact } from "./otaRequestFlow";
import "./OtaUpdates.css";

/**
 * Single-node OTA on Node Detail. Mounted only while Node Info is open, so
 * its `GET /api/ota` poll runs only then.
 */
export function NodeOtaPanel({ nodeId, action }: { nodeId: string; action: ActionAvailability | null }) {
  const read = useOtaStatus({ live: true });
  const { data, isLoading, isError } = read;
  const live = useLivingCurrent(read) && read.isFetchedAfterMount;
  const navigate = useNavigate();
  // The assessment's `ota_update` has no event for hello-driven changes; the
  // polled status does. Refetch the assessment when that status moves.
  const node = data?.nodes.find((entry) => entry.node_id === nodeId) ?? null;
  useAssessmentFollowsOtaStatus(
    nodeId,
    node ? readinessSignature(node) : null,
    node !== null && data !== undefined
      && deviceAvailability(node, data).selectable !== (action?.availability === "immediate"),
  );
  if (isLoading) return <p className="ota-muted">Loading update status…</p>;
  if (isError || !data) {
    return <p className="ota-muted" role="alert">The hub's update status could not be loaded.</p>;
  }
  return (
    <NodeOtaView
      nodeId={nodeId}
      status={data}
      action={action}
      live={live}
      onRequest={(artifact) => {
        fwMemory.setFirmware(session, null);
        fwMemory.setSelected(session, artifact.sha256, [nodeId]);
        navigate("/firmware/review?" + new URLSearchParams({ nodes: nodeId, fw: artifact.sha256, source: "node" }));
      }}
    />
  );
}

export function NodeOtaView({
  nodeId,
  status,
  action,
  live = true,
  onRequest,
}: {
  nodeId: string;
  status: OtaStatus;
  /** The Node Detail assessment's `ota_update`; null when not current. */
  action: ActionAvailability | null;
  live?: boolean;
  onRequest: (artifact: OtaTargetArtifact) => void;
}) {
  const node = status.nodes.find((entry) => entry.node_id === nodeId) ?? null;
  const artifact = currentArtifact(status);
  const verdict = presentArtifactVerdict(status.current_firmware_ota_v1);

  if (!node) {
    return <p className="ota-muted">The hub reports no update status for this node.</p>;
  }

  const availability = deviceAvailability(node, status);
  // Both hub answers come from the same assessment; an update is offered only
  // while both agree, so a stale copy of either never offers one.
  const offered = live && availability.selectable && action?.availability === "immediate" && artifact !== null;
  const blocked = availability.reasons[0]
    ?? (action && action.availability !== "immediate" && action.reason_code
      ? presentReason(action.reason_code, action.reason_message)
      : null);


  return (
    <div className="ota-node">
      {!live && <p role="status">Last known update status. Waiting for your hub.</p>}
      <dl className="ota-facts">
        <div>
          <dt>Installed build</dt>
          <dd>{firmwareLabel(node.fw_version, node.fw_build_hash)}</dd>
        </div>
        <div>
          <dt>Available firmware</dt>
          <dd>
            {artifact ? (
              <>
                {firmwareLabel(artifact.version, artifact.build_hash)}{" "}
                <Chip tone={verdict.tone}>{verdict.label}</Chip>
              </>
            ) : verdict.message}
          </dd>
        </div>
        <div>
          <dt>Update</dt>
          <dd>
            {offered ? "Available" : blocked ? (
              <span title={blocked.code}>{blocked.message}</span>
            ) : "Not available"}
          </dd>
        </div>
      </dl>

      {offered && artifact && (
        <div className="ota-actions">
          <button
            type="button"
            className="ng-btn ng-btn--primary"
            onClick={() => onRequest(artifact)}
          >
            Update this node…
          </button>
        </div>
      )}

      <OtaLifecycle node={node} />
      {live && <OtaRecovery node={node} />}
      {(node.pending_ota || node.latest_terminal_ota) && (
        <a className="ng-btn ng-btn--ghost" href={`/firmware/node/${encodeURIComponent(nodeId)}`}>View update</a>
      )}
    </div>
  );
}
