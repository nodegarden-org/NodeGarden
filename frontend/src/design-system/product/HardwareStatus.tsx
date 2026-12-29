import type { ReactElement } from "react";
import { SchematicArt } from "./SchematicArt";
import type { ArtKind } from "./types";
import "./product.css";

/**
 * Technical status of one piece of hardware, as the hub reported it
 * (P4.1-OE1). The tone and symbol are chosen by the caller from the hub's
 * own state and reason; this component never judges. A green check is a
 * technical fact (the hub reports no deviation and the node is
 * connected), never a verdict on plants, values or configuration.
 */
export type HardwareStatusTone = "ok" | "warning" | "error" | "operation" | "info" | "neutral";
export type HardwareStatusSymbol = "check" | "alert" | "working" | "info" | "update" | "unknown" | "pending" | "history";
export type HardwareStatus = {
  tone: HardwareStatusTone;
  symbol: HardwareStatusSymbol;
  /** Short words for the state; the symbol never stands alone. */
  text: string;
  /** Further technical reasons the hub listed. */
  more?: number;
};

/** The ring with one sign, drawn like the accepted Living Apply symbols. */
export function HardwareStatusSymbolMark({ symbol, tone }: { symbol: HardwareStatusSymbol; tone: HardwareStatusTone }) {
  return (
    <svg className="ngds-hwstatus" data-symbol={symbol} data-tone={tone} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="10" />
      {symbol === "check" && <path d="M8 12.4l2.8 2.8L16.2 9.6" />}
      {symbol === "alert" && <><path d="M12 7.5v5" /><path d="M12 16.5h.01" /></>}
      {symbol === "working" && <g className="ngds-hwstatus__spin"><path d="M12 7a5 5 0 1 1-5 5" /></g>}
      {symbol === "info" && <><path d="M12 11v5" /><path d="M12 7.5h.01" /></>}
      {symbol === "update" && <><path d="M12 16.5v-9" /><path d="M8.5 11 12 7.5l3.5 3.5" /></>}
      {symbol === "unknown" && <><path d="M9.6 9.2a2.5 2.5 0 0 1 4.85.83c0 1.67-2.45 2.3-2.45 2.3" /><path d="M12 16.5h.01" /></>}
      {symbol === "pending" && <><path d="M8 12h.01" /><path d="M12 12h.01" /><path d="M16 12h.01" /></>}
      {symbol === "history" && <path d="M12 7.5V12l3 2" />}
    </svg>
  );
}

/**
 * The shared hardware status anchor: the accepted P3 board illustration
 * with the status ring overlapping its lower right, as in Living Apply.
 * Decorative: the status words beside it carry the meaning. The board
 * stays still; only an operation the hub reports as running moves.
 */
export function HardwareStatusAnchor({ art, status, historical = false }: { art: ArtKind | ReactElement; status: Pick<HardwareStatus, "tone" | "symbol"> | null; historical?: boolean }) {
  return (
    <span className="ngds-hwanchor" data-tone={status?.tone} data-historical={historical || undefined} aria-hidden="true">
      <span className="ngds-hwanchor__art">{typeof art === "string" ? <SchematicArt art={art} decorative /> : art}</span>
      {status && <HardwareStatusSymbolMark symbol={status.symbol} tone={status.tone} />}
    </span>
  );
}
