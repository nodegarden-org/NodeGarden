/**
 * The Hardware Workshop's one header (P4.2-OE2), shared by its two views,
 * Nodes and Firmware: the Hardware heading with Add node, the hub's node
 * and attention counts, then the Nodes | Firmware tabs. Both views render
 * this same composition from the same Fleet answer, so nothing above the
 * tabs moves when the person switches; only what lies beneath changes.
 *
 * Its words follow the hub's Fleet answer (GET /api/fleet) and its
 * semantics: no answer yet means no counts and no Add node (as P4.1); a
 * failed request keeps the last answer's counts, marked as last known.
 *
 * Beneath the tabs both views open with the same toolbar (P4.2-OE3): a
 * search field and one icon action beside it, the Nodes toolbar's own
 * markup and dimensions. Nodes: "Find a node" and Filter; Firmware: "Find
 * firmware" and Upload.
 */
import type { InputHTMLAttributes, ReactNode, Ref } from "react";
import { Plus, Search, X } from "lucide-react";
import { Button } from "../../../src/design-system";
import type { FleetResponse } from "../../../src/api/fleet";
import { go } from "../../first/nav";
import { Title } from "../../first/screens/common";
import { plural } from "../model/workshop";
import { remember } from "./memory";

export type HardwareView = "nodes" | "firmware";

/** Nodes | Firmware: two views of the Hardware destination, as route tabs. */
export function HardwareViews({ current }: { current: HardwareView }) {
  return (
    <nav className="ref-hwviews" aria-label="Hardware views">
      <a className="ngds-tab" href="#/hardware" aria-current={current === "nodes" ? "page" : undefined}>Nodes</a>
      <a className="ngds-tab" href="#/hardware/firmware" aria-current={current === "firmware" ? "page" : undefined}>Firmware</a>
    </nav>
  );
}

/**
 * The attention count stays actionable from both views. On Nodes it is the
 * quick filter itself (pressed while it applies); on Firmware it opens Nodes
 * with that same filter applied.
 */
export type AttentionControl =
  | { view: "nodes"; pressed: boolean; onToggle: () => void }
  | { view: "firmware" };

export function HardwareHeader({ view, counts, historical = false, attention, addNode, children }: {
  view: HardwareView;
  /** The Fleet answer's counts; absent while there is no answer (no counts, no Add node). */
  counts?: FleetResponse["counts"];
  /** The counts are the last answer's: the latest request failed. */
  historical?: boolean;
  attention: AttentionControl;
  addNode: () => void;
  /** Placed between the tabs and the view's content (nothing by default). */
  children?: ReactNode;
}) {
  const pressed = attention.view === "nodes" && attention.pressed;
  return (
    <>
      <header className="ref-workshop__head" data-hwhead={view}>
        <div className="ref-workshop__titlerow">
          <Title>Hardware</Title>
          {counts && <Button variant="primary" className="ref-workshop__add" icon={<Plus aria-hidden="true" />} onClick={addNode}>Add node</Button>}
        </div>
        {counts && (counts.operational > 0 || counts.setup > 0) && (
          <p className="ref-workshop__counts" data-counts data-historical={historical || undefined}>
            <span>{plural(counts.operational, "node", "nodes")}</span>
            {counts.needs_attention > 0 && (
              <>
                <span aria-hidden="true">·</span>
                {attention.view === "nodes"
                  ? (
                      <button
                        type="button"
                        className="ref-attn"
                        aria-pressed={pressed}
                        onClick={attention.onToggle}
                        aria-label={pressed ? "Show all nodes again" : `Show only the ${plural(counts.needs_attention, "node that needs", "nodes that need")} technical attention`}
                      >
                        {plural(counts.needs_attention, "needs", "need")} attention
                        {pressed && <X aria-hidden="true" />}
                      </button>
                    )
                  : (
                      <a
                        className="ref-attn"
                        href="#/hardware"
                        data-attention-link
                        onClick={(e) => { e.preventDefault(); remember({ attention: true }); go("#/hardware"); }}
                        aria-label={`Show the ${plural(counts.needs_attention, "node that needs", "nodes that need")} technical attention in Nodes`}
                      >
                        {plural(counts.needs_attention, "needs", "need")} attention
                      </a>
                    )}
              </>
            )}
            {historical && <span className="ref-workshop__asof">· last known</span>}
          </p>
        )}
      </header>
      <HardwareViews current={view} />
      {children}
    </>
  );
}

/**
 * The Hardware toolbar (P4.1's Nodes toolbar, shared since P4.2-OE3): one
 * search field and one icon action, then whatever opens beneath it (the
 * Nodes filters and chips; the Firmware Library).
 */
export function HardwareToolbar({ label, placeholder, search, inputRef, action, children }: {
  /** The search landmark's name ("Find nodes", "Find firmware"). */
  label: string;
  /** The field's placeholder and accessible name. */
  placeholder: string;
  search: InputHTMLAttributes<HTMLInputElement>;
  inputRef?: Ref<HTMLInputElement>;
  /** The icon action beside the field (a .ref-hwfilter control). */
  action: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="ref-hwtools" role="search" aria-label={label}>
      <div className="ref-hwtools__row">
        <label className="ref-hwsearch">
          <Search aria-hidden="true" className="ref-hwsearch__icon" />
          <span className="ngds-sr-only">{placeholder}</span>
          <input
            ref={inputRef}
            className="ngds-input ref-hwsearch__input"
            type="search"
            enterKeyHint="search"
            placeholder={placeholder}
            {...search}
          />
        </label>
        {action}
      </div>
      {children}
    </div>
  );
}
