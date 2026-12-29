import { useState } from "react";
import type { OtaNodeStatus, OtaOperationSummary } from "../../api/firmware";
import { Chip } from "../../components/Chip";
import { JsonEvidence } from "../../components/JsonEvidence";
import { useOtaOperation } from "../../hooks/useFirmware";
import { formatTimestamp } from "../../lib/formatters";
import { presentOperation } from "./otaPresentation";
import "./OtaUpdates.css";

/**
 * A node's OTA lifecycle: the unresolved operation and the newest finished
 * one, side by side and each read from the hub on every refetch, so both are
 * there after a reload and neither hides the other.
 */
export function OtaLifecycle({ node, compact = false }: { node: OtaNodeStatus; compact?: boolean }) {
  if (!node.pending_ota && !node.latest_terminal_ota) {
    return <p className="ota-muted">No over-the-air update has been recorded for this node.</p>;
  }
  return (
    <div className="ota-lifecycle">
      {node.pending_ota && (
        <OtaOperationCard heading="Current update" operation={node.pending_ota} compact={compact} />
      )}
      {node.latest_terminal_ota && (
        <OtaOperationCard heading="Last finished update" operation={node.latest_terminal_ota} compact={compact} />
      )}
    </div>
  );
}

export function OtaOperationCard({
  heading,
  operation,
  compact = false,
}: {
  heading: string;
  operation: OtaOperationSummary;
  compact?: boolean;
}) {
  const view = presentOperation(operation);
  const [open, setOpen] = useState(false);

  return (
    <article className={`ota-operation ota-operation--${view.phase}`} aria-label={`${heading}: ${view.label}`}>
      <header className="ota-operation-head">
        <span className="ota-operation-heading">{heading}</span>
        <Chip tone={view.tone}>{view.label}</Chip>
      </header>
      <strong className="ota-operation-title">{view.title}</strong>
      <span className="ota-operation-meta">
        Target {view.target} · requested {formatTimestamp(operation.created_at)}
        {operation.terminal_at && <> · finished {formatTimestamp(operation.terminal_at)}</>}
      </span>
      {!compact && <p className="ota-operation-explanation">{view.explanation}</p>}
      {view.phase === "unknown" && (
        <p className="ota-operation-explanation">
          NodeGarden does not know whether this firmware was installed. It will not guess.
        </p>
      )}
      <button
        type="button"
        className="ota-disclosure"
        aria-expanded={open}
        onClick={() => setOpen((shown) => !shown)}
      >
        {open ? "Hide technical details" : "Technical details"}
      </button>
      {open && <OperationTechnicalDetails operation={operation} />}
    </article>
  );
}

function OperationTechnicalDetails({ operation }: { operation: OtaOperationSummary }) {
  const detail = useOtaOperation(operation.operation_id, true);
  return (
    <div className="ota-technical">
      <dl className="ota-facts">
        <div><dt>Operation</dt><dd><code>{operation.operation_id}</code></dd></div>
        <div><dt>State</dt><dd><code>{operation.state}</code></dd></div>
        {operation.outcome_class && (
          <div><dt>Outcome</dt><dd><code>{operation.outcome_class}</code>{operation.outcome_reason && <> · <code>{operation.outcome_reason}</code></>}</dd></div>
        )}
        {operation.unknown_reason && (
          <div><dt>Unknown because</dt><dd><code>{operation.unknown_reason}</code></dd></div>
        )}
        <div><dt>Firmware SHA-256</dt><dd><code>{operation.artifact_sha256}</code></dd></div>
        {operation.delivery_status && (
          <div><dt>Message delivery</dt><dd><code>{operation.delivery_status}</code> (transport only, not an installation result)</dd></div>
        )}
      </dl>
      {detail.isLoading && <p className="ota-muted">Loading the operation record…</p>}
      {detail.isError && <p className="ota-muted" role="alert">The operation record could not be loaded.</p>}
      {detail.data && <JsonEvidence label="Operation record" value={detail.data} />}
    </div>
  );
}
