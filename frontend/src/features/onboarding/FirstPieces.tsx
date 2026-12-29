import { useId, type ReactNode } from "react";
import { Check, ChevronDown, Info } from "lucide-react";
import { SchematicArt } from "../../design-system/product/SchematicArt";
import type { ArtKind } from "../../design-system/product/types";
import "./first.css";
export { Title, PAGE_TITLE_ID } from "./hardware/common";

export type PickOption = { value: string; label: string; detail?: string; art?: ArtKind; artwork?: ReactNode; icon?: ReactNode };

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
    <fieldset className="fe-pickset" aria-describedby={clearable ? hintId : undefined} data-clearable={clearable || undefined}>
      <legend className={hideLegend ? "ngds-sr-only" : "fe-pickset__legend"}>{legend}</legend>
      <div className="fe-pickgrid" data-size={size}>
        {options.map((o) => (
          <label key={o.value} className="fe-pick" data-kind={o.icon ? "action" : undefined}>
            <input type="radio" className="fe-pick__input" name={name} value={o.value} checked={value === o.value} onChange={() => onChange(o.value)}
              onClick={clearable ? () => { if (value === o.value) onChange(""); } : undefined}
              // Space on the already selected radio activates nothing natively: clear it here (keyup, as activation).
              onKeyDown={clearable ? (e) => { if (e.key === " " && value === o.value) e.preventDefault(); } : undefined}
              onKeyUp={clearable ? (e) => { if (e.key === " " && value === o.value) { e.preventDefault(); onChange(""); } } : undefined} />
            <span className="fe-pick__art" aria-hidden="true">{o.icon ?? o.artwork ?? (o.art ? <SchematicArt art={o.art} decorative /> : null)}</span>
            <span className="fe-pick__label">{o.label}</span>
            {o.detail && <span className="fe-pick__detail">{o.detail}</span>}
            {!o.icon && <span className="fe-pick__radio" aria-hidden="true"><Check /></span>}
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
export function NodeAnchor({ art, artwork, name, board, nodeId, status, action, details, children }: {
  art: ArtKind;
  artwork?: ReactNode;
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
    <section className="fe-nodeanchor" aria-labelledby={id}>
      <span className="fe-nodeanchor__art" aria-hidden="true">{artwork ?? <SchematicArt art={art} decorative />}</span>
      <div className="fe-nodeanchor__text">
        <p id={id} className="fe-nodeanchor__name">{name}</p>
        <p className="fe-nodeanchor__board"><span className="fe-nodeanchor__model">{board}</span></p>
        <p className="fe-nodeanchor__id"><span className="ngds-sr-only">Node ID </span><span className="fe-mono">{nodeId}</span></p>
        <div className="fe-nodeanchor__status">
          {/* role=status: a change (e.g. to "Board confirmed") is announced; the first render is not. */}
          <span role="status" className="fe-nodeanchor__state">{status}</span>
          {action}
        </div>
      </div>
      {children}
      {details && (
        <details className="fe-more fe-more--center fe-nodeanchor__more">
          <summary><Info aria-hidden="true" className="fe-more__icon" /> Identity details <ChevronDown aria-hidden="true" className="fe-more__chev" /></summary>
          {details}
        </details>
      )}
    </section>
  );
}
