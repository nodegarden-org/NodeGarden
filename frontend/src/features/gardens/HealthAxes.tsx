import { Link } from "react-router-dom";
import type { AxesModel, ReasonModel } from "./gardenDetailModel";

/**
 * Renders the two axes of a garden or system.
 *
 * The Hub verdict leads. A data gap can accompany an open alert.
 * A node link requires an explicit source in the current snapshot.
 */
export function HealthAxes({ axes, idPrefix, stateLabel }: {
  axes: AxesModel;
  idPrefix: string;
  /** Bounded completeness state label, shown next to its canonical reason. */
  stateLabel?: string | null;
}) {
  const verdictId = `${idPrefix}-verdict`;
  const describedBy = [
    axes.healthReason ? `${idPrefix}-health-reason` : null,
    axes.completenessReason ? `${idPrefix}-completeness-reason` : null,
    axes.supportingCopy ? `${idPrefix}-supporting` : null,
  ].filter(Boolean).join(" ");

  return (
    <div className="gd-axes">
      <p
        className={`gd-verdict gd-verdict--${axes.state}`}
        id={verdictId}
        aria-describedby={describedBy || undefined}
      >
        <span className="gd-verdict-mark" aria-hidden="true" />
        {axes.verdict}
      </p>

      {axes.healthReason && (
        <Reason
          className="gd-reason gd-reason--health"
          id={`${idPrefix}-health-reason`}
          reason={axes.healthReason}
        />
      )}

      {axes.alertCounts.length > 0 && (
        <ul className="gd-alert-counts">
          {axes.alertCounts.map((count) => <li key={count}>{count}</li>)}
        </ul>
      )}

      {axes.completenessReason && (
        <Reason
          className="gd-reason gd-reason--completeness"
          id={`${idPrefix}-completeness-reason`}
          reason={axes.completenessReason}
          // The bounded label accompanies the canonical reason. When the
          // verdict already says the same word it adds nothing but noise.
          label={stateLabel && stateLabel !== axes.verdict ? stateLabel : null}
        />
      )}

      {axes.supportingCopy && (
        <p className="gd-supporting" id={`${idPrefix}-supporting`}>{axes.supportingCopy}</p>
      )}
    </div>
  );
}

function Reason({ reason, className, id, label }: {
  reason: ReasonModel;
  className: string;
  id: string;
  label?: string | null;
}) {
  const body = (
    <>
      {label && <span className="gd-reason-label">{label}</span>}
      <span className="gd-reason-message">{reason.message}</span>
    </>
  );
  if (!reason.nodeId) return <p className={className} id={id}>{body}</p>;
  return (
    <p className={className} id={id}>
      {body}
      <Link className="gd-reason-source" to={`/nodes/${reason.nodeId}`}>
        {reason.nodeName ?? "View node"}
      </Link>
    </p>
  );
}
