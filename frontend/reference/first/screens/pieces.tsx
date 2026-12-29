/**
 * Shared Wizard pieces (owner revision P3-OE3 and its visual refinement):
 * illustrative pick cards, the freestanding Node Visual Anchor, the
 * shared board selection pieces and the identity evidence list. Built from the existing design-system
 * primitives and tokens; no new system.
 */
import { useId, type ReactNode } from "react";
import { ArrowDownToLine, Camera, Check, ChevronDown, Droplets, FlaskConical, Gauge, GripVertical, Info, Sprout, Sun, Tag, Thermometer, Waves, Zap } from "lucide-react";
import { SchematicArt, type ArtKind } from "../../../src/design-system";
import type { BoardProfileId, DiscoveredNode } from "../fixtures/discovery";
import { boardChoices, type BoardTile } from "../model/boards";
import { detectedTypes } from "../model/resolve";

export type PickOption = { value: string; label: string; detail?: string; art?: ArtKind; icon?: ReactNode };

/**
 * A single choice as illustrative cards: a native radio group (arrow keys,
 * one tab stop), the radio visually hidden, the card showing the state
 * with its own indicator. An action option (e.g. Create a garden) is a
 * full-width dashed row. Choosing never navigates.
 *
 * `clearable` (final polish) makes the choice genuinely optional: nothing
 * is preselected, and choosing the selected card again (click, tap or
 * Space) clears it, reported as "". Arrow keys still move and select.
 */
export function PickGrid({ legend, name, options, value, onChange, hideLegend = false, size = "standard", clearable = false }: {
  legend: ReactNode;
  name: string;
  options: readonly PickOption[];
  value: string;
  onChange: (value: string) => void;
  hideLegend?: boolean;
  size?: "standard" | "compact";
  clearable?: boolean;
}) {
  const hintId = useId();
  return (
    <fieldset className="ref-pickset" aria-describedby={clearable ? hintId : undefined} data-clearable={clearable || undefined}>
      <legend className={hideLegend ? "ngds-sr-only" : "ref-pickset__legend"}>{legend}</legend>
      <div className="ref-pickgrid" data-size={size}>
        {options.map((o) => (
          <label key={o.value} className="ref-pick" data-kind={o.icon ? "action" : undefined}>
            <input type="radio" className="ref-pick__input" name={name} value={o.value} checked={value === o.value} onChange={() => onChange(o.value)}
              onClick={clearable ? () => { if (value === o.value) onChange(""); } : undefined}
              // Space on the already selected radio activates nothing natively: clear it here (keyup, as activation).
              onKeyDown={clearable ? (e) => { if (e.key === " " && value === o.value) e.preventDefault(); } : undefined}
              onKeyUp={clearable ? (e) => { if (e.key === " " && value === o.value) { e.preventDefault(); onChange(""); } } : undefined} />
            <span className="ref-pick__art" aria-hidden="true">{o.icon ?? (o.art ? <SchematicArt art={o.art} decorative /> : null)}</span>
            <span className="ref-pick__label">{o.label}</span>
            {o.detail && <span className="ref-pick__detail">{o.detail}</span>}
            {!o.icon && <span className="ref-pick__radio" aria-hidden="true"><Check /></span>}
          </label>
        ))}
      </div>
      {clearable && <p id={hintId} className="ngds-sr-only">Optional. Choose the selected one again to clear it.</p>}
    </fieldset>
  );
}

/**
 * Freestanding Node Visual Anchor (OE3 refinement; P3-OE6 identity
 * polish): board art beside the node's current name, the board as the
 * anchor names it, the Node ID as a secondary line and the identity
 * status. The board confirmation itself (`children`) sits directly under
 * it, inside the same freestanding block: no enclosing card.
 * Supplementary identity evidence and identification guidance sit in
 * `details`, collapsed under "Identity details".
 */
export function NodeAnchor({ art, name, board, nodeId, status, action, details, children }: {
  art: ArtKind;
  name: string;
  board: string;
  nodeId: string;
  /** The identity status line: what the board identity rests on, and its contextual action. */
  status: ReactNode;
  /** A small contextual action beside the status (e.g. Change board). */
  action?: ReactNode;
  details?: ReactNode;
  /** The confirmation question or the board choice, under the anchor. */
  children?: ReactNode;
}) {
  const id = useId();
  return (
    <section className="ref-nodeanchor" aria-labelledby={id}>
      <span className="ref-nodeanchor__art" aria-hidden="true"><SchematicArt art={art} decorative /></span>
      <div className="ref-nodeanchor__text">
        <p id={id} className="ref-nodeanchor__name">{name}</p>
        <p className="ref-nodeanchor__board"><span className="ref-nodeanchor__model">{board}</span></p>
        <p className="ref-nodeanchor__id"><span className="ngds-sr-only">Node ID </span><span className="ref-mono">{nodeId}</span></p>
        <div className="ref-nodeanchor__status">
          {/* role=status: a change (e.g. to "Board confirmed") is announced; the first render is not. */}
          <span role="status" className="ref-nodeanchor__state">{status}</span>
          {action}
        </div>
      </div>
      {children}
      {details && (
        <details className="ref-more ref-more--center ref-nodeanchor__more">
          <summary><Info aria-hidden="true" className="ref-more__icon" /> Identity details <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
          {details}
        </details>
      )}
    </section>
  );
}

/* ---------------- Board selection (shared by Find your node and Meet your node) ---------------- */

/** One illustrative board tile; opening it chooses nothing else. */
export function BoardTileButton({ board, onOpen }: { board: BoardTile; onOpen: () => void }) {
  return (
    <li>
      <button type="button" className="ref-boardtile" data-board={board.id} onClick={onOpen}>
        <span className="ref-boardtile__art" aria-hidden="true"><SchematicArt art={board.art} decorative /></span>
        <span className="ref-boardtile__model">{board.model}</span>
        <span className="ref-boardtile__variant">{board.variant}</span>
      </button>
    </li>
  );
}

/** The illustrative board grid: preferred families, every other catalog profile under "More options". */
export function BoardCatalog({ onOpen }: { onOpen: (id: BoardProfileId) => void }) {
  const { prominent, more } = boardChoices();
  return (
    <>
      <ul className="ref-boardgrid" aria-label="Boards NodeGarden supports">
        {prominent.map((b) => <BoardTileButton key={b.id} board={b} onOpen={() => onOpen(b.id)} />)}
      </ul>
      {/* The extension point for further catalog profiles; never a placeholder board. */}
      <details className="ref-more ref-more--center" data-more-boards>
        <summary>More options <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
        {more.length > 0
          ? <ul className="ref-boardgrid">{more.map((b) => <BoardTileButton key={b.id} board={b} onOpen={() => onOpen(b.id)} />)}</ul>
          : <p className="ngds-helper ref-more__empty">These are all the boards NodeGarden supports today.</p>}
      </details>
    </>
  );
}

const CUE_ICON = { name: <Tag aria-hidden="true" />, pins: <GripVertical aria-hidden="true" />, camera: <Camera aria-hidden="true" /> } as const;

/** Board Focus: the glanceable cues for checking the physical board. */
export function BoardCues({ board }: { board: BoardTile }) {
  return (
    <ul className="ref-cues" aria-label="What to look for">
      {board.cues.map((c) => <li key={c.kind} data-cue={c.kind}>{CUE_ICON[c.kind]}<span>{c.text}</span></li>)}
    </ul>
  );
}

/** How a person tells this board from the others; the illustration never identifies it. */
export function BoardIdentifyList({ board }: { board: BoardTile }) {
  return (
    <ul className="ref-list">
      {board.identify.map((t) => <li key={t}>{t}</li>)}
      <li>The illustration is simplified: it isn't a photo of your board and doesn't identify it.</li>
    </ul>
  );
}

/** Board Focus: "Help me identify my board", collapsed. */
export function BoardHelp({ board }: { board: BoardTile }) {
  return (
    <details className="ref-help ref-help--center">
      <summary>Help me identify my board</summary>
      <BoardIdentifyList board={board} />
    </details>
  );
}

/** The complete identity evidence of one discovered node, for "Identity details". */
export function IdentityList({ node, extra }: { node: DiscoveredNode; extra?: ReactNode }) {
  const detected = detectedTypes(node.discovered);
  return (
    <dl className="ref-dl">
      <dt>Node ID</dt><dd className="ref-mono">{node.nodeId}</dd>
      <dt>Board</dt><dd>{node.board.source === "reported" ? "Reported by the node's firmware" : node.board.source === "manual" ? "Confirmed by a person" : "Not reported"}</dd>
      <dt>First seen</dt><dd>{node.firstSeen}</dd>
      <dt>Last seen</dt><dd>{node.lastSeen}</dd>
      <dt>Firmware</dt><dd>{node.firmware}</dd>
      <dt>Registration</dt><dd>Generation {node.registrationGeneration}</dd>
      <dt>Wi-Fi signal</dt><dd>{node.rssi ?? "—"} dBm (not an identity)</dd>
      <dt>Sensors it reported</dt><dd>{detected.length ? detected.map((d) => d.toUpperCase()).join(", ") : "None reported (that doesn't mean none are attached)"}</dd>
      <dt>Evidence</dt><dd>{node.evidence.join(" · ")}</dd>
      {extra}
    </dl>
  );
}

const MEASUREMENT_ICONS: Record<string, ReactNode> = {
  air_temperature: <Thermometer aria-hidden="true" />,
  humidity: <Droplets aria-hidden="true" />,
  water_temperature: <Waves aria-hidden="true" />,
  ph: <FlaskConical aria-hidden="true" />,
  ec: <Zap aria-hidden="true" />,
  light: <Sun aria-hidden="true" />,
  air_pressure: <Gauge aria-hidden="true" />,
  water_level_switch: <ArrowDownToLine aria-hidden="true" />,
  soil_moisture: <Sprout aria-hidden="true" />,
};

/** The familiar icon of a measurement (Measurement workspace, Review). */
export function MeasurementIcon({ id }: { id: string }) {
  return <>{MEASUREMENT_ICONS[id] ?? null}</>;
}
