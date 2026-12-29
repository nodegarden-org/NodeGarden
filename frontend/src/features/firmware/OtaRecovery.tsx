import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiClientError } from "../../api/client";
import type { OtaNodeStatus } from "../../api/firmware";
import { ModalDialog } from "../../components/ModalDialog";
import { useReanchorOtaNode } from "../../hooks/useFirmware";
import { operationRecovery, presentReanchorRefusal } from "./otaPresentation";
import "./OtaUpdates.css";

/**
 * Recovery guidance for one node, only where the hub reports a need.
 *
 * Re-anchor is offered only while `ota_recovery.reanchor.available` says so,
 * and the hub decides again when it is asked: the confirmation below explains
 * consequences, it does not authorize anything. USB reinstall is pointed to
 * where it addresses the node-side cause; it is never said to clear a hold or
 * a counter that lives on the hub.
 */
export function OtaRecovery({ node }: { node: OtaNodeStatus }) {
  const recovery = operationRecovery(node);
  const reinstallHref = `/firmware?reinstall_node=${encodeURIComponent(node.node_id)}`;

  switch (recovery.kind) {
    case "none":
      return null;
    case "usb_reinstall":
      return (
        <div className="ota-recovery" role="note">
          <strong>Recovery</strong>
          <p>{recovery.reason.message}</p>
          <Link className="ng-btn ng-btn--ghost" to={reinstallHref}>Reinstall over USB</Link>
        </div>
      );
    case "reanchor_refused":
      return (
        <div className="ota-recovery" role="note">
          <strong>Recovery</strong>
          <p>{presentHold(node)} {recovery.reason.message}</p>
        </div>
      );
    case "reanchor":
      return <ReanchorAction node={node} />;
  }
}

function presentHold(node: OtaNodeStatus): string {
  return node.ota_authority.fenced
    ? "The hub has stopped over-the-air updates for this node."
    : "The node has stopped accepting over-the-air updates.";
}

function ReanchorAction({ node }: { node: OtaNodeStatus }) {
  const [confirming, setConfirming] = useState(false);
  const reanchor = useReanchorOtaNode(node.node_id);
  const refusal = reanchor.error instanceof ApiClientError
    ? presentReanchorRefusal(reanchor.error.code ?? null, reanchor.error.message)
    : reanchor.isError
      ? presentReanchorRefusal(null, "The hub did not answer. Check the node’s status before trying again.")
      : null;

  return (
    <div className="ota-recovery" role="note">
      <strong>Recovery</strong>
      <p>
        {presentHold(node)} If this node is running the firmware it should,
        you can re-anchor it: the hub then accepts its current firmware as the
        starting point for future updates.
      </p>
      {reanchor.isSuccess ? (
        <p role="status">
          The hub re-anchored this node and queued its configuration for
          delivery. Whether updates can continue depends on what the node
          reports next; this page shows that once the hub knows it.
        </p>
      ) : (
        <button
          type="button"
          className="ng-btn ng-btn--ghost"
          onClick={() => setConfirming(true)}
          disabled={reanchor.isPending}
        >
          {reanchor.isPending ? "Re-anchoring…" : "Re-anchor this node…"}
        </button>
      )}
      {refusal && <p className="ota-error" role="alert">{refusal.message}</p>}
      {confirming && (
        <ModalDialog
          title="Re-anchor this node?"
          description="This changes what the hub holds for this node. It does not install firmware."
          onClose={() => setConfirming(false)}
          footer={(
            <>
              <button type="button" className="ng-btn ng-btn--ghost" onClick={() => setConfirming(false)}>
                Cancel
              </button>
              <button
                type="button"
                className="ng-btn ng-btn--primary"
                disabled={reanchor.isPending}
                onClick={() => {
                  setConfirming(false);
                  if (!reanchor.isPending) reanchor.mutate();
                }}
              >
                Re-anchor
              </button>
            </>
          )}
        >
          <ul className="ota-consequences">
            <li>The hub accepts the firmware this node reports running now as its new starting point.</li>
            <li>Any older unresolved update for this node is closed without recording an installation result.</li>
            <li>The node is sent its current configuration again.</li>
            <li>No firmware is installed and no update is started.</li>
          </ul>
          <p className="ota-muted">
            The hub checks again whether the node can be re-anchored and may refuse.
          </p>
        </ModalDialog>
      )}
    </div>
  );
}
