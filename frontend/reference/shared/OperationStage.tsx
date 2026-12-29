/**
 * OperationStage: the accepted Living Apply composition (P3-OE6/OE7),
 * shared as PRESENTATION only (P4 decision D-3).
 *
 * Extracted unchanged from reference/first/screens/Apply.tsx so the P4
 * Living Update (OTA) and the P3 Living Apply render one composition: the
 * board keeps its size and place, and only the aura, the status symbol and
 * the words change. It holds no domain state and decides nothing: every
 * caller derives tone, symbol, copy and the allowed action from its own
 * authority (P3: ../first/model/living.ts on the setup operation; P4.2:
 * ../manage/model/otaLiving.ts on the hub's OTA read model). The P3
 * output is proven identical by the OE7 runner and a pixel comparison
 * (docs/evidence/frontend/alpha-p4/p42).
 *
 * Its styles stay in reference/first/first.css (`.ref-done*`), which both
 * journeys load. Tone is an operation's state, never plant health: working
 * (blue, breathing), checking (neutral, steady), attention (restrained
 * amber), neutral (quiet) and confirmed (the accepted green success).
 */
import type { ReactNode, RefObject } from "react";
import { ChevronDown, CircleCheck, CircleHelp, History, Info, Layers, Loader, RefreshCw, Sprout, TriangleAlert } from "lucide-react";
import { SchematicArt } from "../../src/design-system";
import type { ArtKind } from "../../src/design-system/product/types";

export type OperationTone = "working" | "checking" | "attention" | "neutral" | "confirmed";
export type OperationSymbol = "working" | "retrying" | "checking" | "attention" | "history" | "confirmed";
/** How a confirmed result first appears: handed over from a live operation, first seen here, or already shown. */
export type OperationEntry = "transition" | "reveal" | "settled";

/** The status symbol beside the board, drawn like the accepted check: a ring with one sign. */
function StatusSymbol({ symbol }: { symbol: Exclude<OperationSymbol, "confirmed"> }) {
  return (
    <svg className="ref-done__check ref-done__symbol" data-symbol={symbol} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="10" />
      {symbol === "working" && <g className="ref-done__spin"><path d="M12 7a5 5 0 1 1-5 5" /></g>}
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
  return symbol === "confirmed" ? <CircleCheck aria-hidden="true" className="ref-done__check" /> : <StatusSymbol key={symbol} symbol={symbol} />;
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
  art: ArtKind;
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
    <div className="ref-workspace ref-wizard ref-done ref-apply" data-view={view} data-tone={tone} data-entry={entry ?? undefined}>
      <div className="ref-done__hero">
        <span className="ref-done__aura" aria-hidden="true" />
        <span className="ref-done__aura ref-done__aura--working" aria-hidden="true" />
        <span className="ref-done__aura ref-done__aura--tone" aria-hidden="true" />
        <span className="ref-done__art" aria-hidden="true"><SchematicArt art={art} decorative /></span>
        {symbol === "confirmed" ? <CircleCheck aria-hidden="true" className="ref-done__check" /> : <StatusSymbol key={symbol} symbol={symbol} />}
      </div>
      <div className="ref-title ref-done__title">
        <h1 id="page-title" ref={titleRef} tabIndex={-1} className="ref-title__h" aria-live="polite">{headline}</h1>
        <p className="ref-title__lead">{lead}</p>
      </div>
      <div className="ref-done__identity">
        <p className="ref-done__node">{nodeName}</p>
        {gardenName && (
          <p className="ref-done__place">
            <Sprout aria-hidden="true" />
            <span>{gardenName}</span>
            {systemName && <><span aria-hidden="true">·</span><Layers aria-hidden="true" /><span><span className="ngds-sr-only">System </span>{systemName}</span></>}
          </p>
        )}
        <p className="ref-done__status" data-tone={tone}>{STATUS_ICON[symbol]} {status}</p>
      </div>
      {readings && <p className="ref-done__readings" data-readings={readingsKind}>{readings}</p>}
      {extra}
      {actions}
      {notes}
      <details className="ref-more ref-more--center ref-done__tech">
        <summary><Info aria-hidden="true" className="ref-more__icon" /> Technical details <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
        <div className="ref-done__techbody">{technical}</div>
      </details>
    </div>
  );
}
