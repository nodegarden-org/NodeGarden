import type { ReactNode, RefObject } from "react";
import { ChevronDown, CircleCheck, CircleHelp, History, Info, Layers, Loader, RefreshCw, Sprout, TriangleAlert } from "lucide-react";
import { BoardIllustration } from "../illustrations/Illustration";
import "./OperationStage.css";
import type { BoardIdentity } from "../illustrations/catalog";

export type OperationTone = "working" | "checking" | "attention" | "neutral" | "confirmed";
export type OperationSymbol = "working" | "retrying" | "checking" | "attention" | "history" | "confirmed";
/** How a confirmed result first appears: handed over from a live operation, first seen here, or already shown. */
export type OperationEntry = "transition" | "reveal" | "settled";

/** The status symbol beside the board, drawn like the accepted check: a ring with one sign. */
function StatusSymbol({ symbol }: { symbol: Exclude<OperationSymbol, "confirmed"> }) {
  return (
    <svg className="hw-done__check hw-done__symbol" data-symbol={symbol} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="10" />
      {symbol === "working" && <g className="hw-done__spin"><path d="M12 7a5 5 0 1 1-5 5" /></g>}
      {symbol === "retrying" && <><path d="M17 12a5 5 0 1 1-1.5-3.55L17 10" /><path d="M17 6.5V10h-3.5" /></>}
      {symbol === "checking" && <><path d="M9.6 9.2a2.5 2.5 0 0 1 4.85.83c0 1.67-2.45 2.3-2.45 2.3" /><path d="M12 16.5h.01" /></>}
      {symbol === "attention" && <><path d="M12 7.5v5" /><path d="M12 16.5h.01" /></>}
      {symbol === "history" && <><path d="M12 7.5V12l3 2" /></>}
    </svg>
  );
}

const STATUS_ICON: Record<OperationSymbol, ReactNode> = {
  confirmed: <CircleCheck aria-hidden="true" />,
  working: <Loader aria-hidden="true" />,
  retrying: <RefreshCw aria-hidden="true" />,
  checking: <CircleHelp aria-hidden="true" />,
  attention: <TriangleAlert aria-hidden="true" />,
  history: <History aria-hidden="true" />,
};

/** The stage's circular status symbol alone, for compositions beside the stage (the P4.2 fleet heading). */
export function StageSymbol({ symbol }: { symbol: OperationSymbol }) {
  return symbol === "confirmed" ? <CircleCheck aria-hidden="true" className="hw-done__check" /> : <StatusSymbol key={symbol} symbol={symbol} />;
}

/**
 * One component for every state, so it stays mounted while the state
 * changes: the board keeps its size and place and only the aura, the
 * symbol and the words change. Success is the accepted completion; `entry`
 * only chooses its motion, and reduced motion shows the settled state at
 * once. The heading keeps the focus and polite announcement.
 */
export function OperationStage({ view, tone, symbol, entry, art, titleRef, headline, lead, nodeName, gardenName, systemName, status, readings, readingsKind, extra, actions, notes, technical }: {
  /** The caller's view name, for tests and evidence only (`data-view`). */
  view: string;
  tone: OperationTone;
  symbol: OperationSymbol;
  entry: OperationEntry | null;
  art: BoardIdentity;
  titleRef: RefObject<HTMLHeadingElement | null>;
  headline: string;
  lead: string;
  nodeName: string;
  gardenName: string | null;
  systemName: string | null;
  status: string;
  /** The first-data line on success; the guidance line otherwise. */
  readings: string | null;
  readingsKind?: string;
  /** Optional contextual element before the actions (camera positioning, P3-OE6; the firmware identity, P4.2). */
  extra?: ReactNode;
  actions: ReactNode;
  notes: ReactNode;
  technical: ReactNode;
}) {
  return (
    <div className="hw-workspace hw-wizard hw-done hw-apply" data-view={view} data-tone={tone} data-entry={entry ?? undefined}>
      <div className="hw-done__hero">
        <span className="hw-done__aura" aria-hidden="true" />
        <span className="hw-done__aura hw-done__aura--working" aria-hidden="true" />
        <span className="hw-done__aura hw-done__aura--tone" aria-hidden="true" />
        <span className="hw-done__art" aria-hidden="true"><BoardIllustration node={art} large /></span>
        {symbol === "confirmed" ? <CircleCheck aria-hidden="true" className="hw-done__check" /> : <StatusSymbol key={symbol} symbol={symbol} />}
      </div>
      <div className="hw-title hw-done__title">
        <h1 id="page-title" ref={titleRef} tabIndex={-1} className="hw-title__h" aria-live="polite">{headline}</h1>
        <p className="hw-title__lead">{lead}</p>
      </div>
      <div className="hw-done__identity">
        <p className="hw-done__node">{nodeName}</p>
        {gardenName && (
          <p className="hw-done__place">
            <Sprout aria-hidden="true" />
            <span>{gardenName}</span>
            {systemName && <><span aria-hidden="true">·</span><Layers aria-hidden="true" /><span><span className="ngds-sr-only">System </span>{systemName}</span></>}
          </p>
        )}
        <p className="hw-done__status" data-tone={tone}>{STATUS_ICON[symbol]} {status}</p>
      </div>
      {readings && <p className="hw-done__readings" data-readings={readingsKind}>{readings}</p>}
      {extra}
      {actions}
      {notes}
      <details className="hw-more hw-more--center hw-done__tech">
        <summary><Info aria-hidden="true" className="hw-more__icon" /> Technical details <ChevronDown aria-hidden="true" className="hw-more__chev" /></summary>
        <div className="hw-done__techbody">{technical}</div>
      </details>
    </div>
  );
}
