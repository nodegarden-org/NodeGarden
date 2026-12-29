import { ChevronDown } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import type { ChipTone } from "./Chip";
import "./DataRow.css";

type DataRowProps = {
  label: ReactNode;
  value: ReactNode;
  unit?: ReactNode;
  statusTone?: ChipTone;
  statusLabel?: string;
  valueTone?: ChipTone;
  middle?: ReactNode;
  stats?: ReactNode;
  band?: ReactNode;
  children?: ReactNode;
  defaultExpanded?: boolean;
  expanded?: boolean;
  onExpandedChange?: (expanded: boolean) => void;
};

export function DataRow({
  label,
  value,
  unit,
  statusTone = "neutral",
  statusLabel,
  valueTone = "neutral",
  middle,
  stats,
  band,
  children,
  defaultExpanded = false,
  expanded,
  onExpandedChange,
}: DataRowProps) {
  const bodyId = useId();
  const [internalExpanded, setInternalExpanded] = useState(defaultExpanded);
  const canExpand = children !== undefined && children !== null;
  const isExpanded = canExpand && (expanded ?? internalExpanded);

  function toggle() {
    if (!canExpand) return;
    const next = !isExpanded;
    if (expanded === undefined) setInternalExpanded(next);
    onExpandedChange?.(next);
  }

  const summary = (
    <>
      <span
        className={`ng-data-row__dot ng-data-row__dot--${statusTone}`}
        role="img"
        aria-label={statusLabel ?? statusTone}
      />
      <span className="ng-data-row__label">{label}</span>
      <span className={`ng-data-row__value ng-data-row__value--${valueTone}`}>
        <strong>{value}</strong>
        {unit && <small>{unit}</small>}
      </span>
      <span className="ng-data-row__middle">{middle}</span>
      <span className="ng-data-row__right">
        {stats && <span className="ng-data-row__stats">{stats}</span>}
        {band && <span className="ng-data-row__band">{band}</span>}
        {canExpand && (
          <ChevronDown
            className={`ng-data-row__chevron ${isExpanded ? "ng-data-row__chevron--open" : ""}`}
            size={18}
            aria-hidden="true"
          />
        )}
      </span>
    </>
  );

  return (
    <article className={`ng-data-row ${isExpanded ? "ng-data-row--expanded" : ""}`}>
      {canExpand ? (
        <button
          className="ng-data-row__summary"
          type="button"
          onClick={toggle}
          aria-expanded={isExpanded}
          aria-controls={bodyId}
        >
          {summary}
        </button>
      ) : (
        <div className="ng-data-row__summary">{summary}</div>
      )}
      {isExpanded && (
        <div className="ng-data-row__body" id={bodyId}>
          {children}
        </div>
      )}
    </article>
  );
}
