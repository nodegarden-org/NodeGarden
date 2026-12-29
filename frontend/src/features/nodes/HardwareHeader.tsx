import type { InputHTMLAttributes, ReactNode, Ref } from "react";
import { Link, useLocation } from "react-router-dom";
import { useWorkshopScope } from "./useWorkshopScope";
import { Plus, Search, X } from "lucide-react";
import { ButtonLink } from "../../design-system/primitives/Button";
import type { FleetResponse } from "../../api/fleet";
import { plural } from "./workshopModel";
import "./NodeInventoryPage.css";

export type HardwareView = "nodes" | "firmware";

/** Nodes | Firmware: two views of the Hardware destination, as route tabs. */
function HardwareViews({ current, pressed }: { current: HardwareView; pressed: boolean }) {
  const scope = useWorkshopScope();
  const location = useLocation();
  const state = {
    workshopScope: scope,
    workshopAttention: current === "nodes" ? pressed : location.state?.workshopAttention,
  };
  return (
    <nav className="hw-views" aria-label="Hardware views">
      <Link className="ngds-tab" state={state} to="/nodes" aria-current={current === "nodes" ? "page" : undefined}>Nodes</Link>
      <Link className="ngds-tab" state={state} to="/firmware" aria-current={current === "firmware" ? "page" : undefined}>Firmware</Link>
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

export function HardwareHeader({ counts, historical = false, attention }: {
  /** The Fleet answer's counts; absent while there is no answer (no counts, no Add node). */
  counts?: FleetResponse["counts"];
  /** The counts are the last answer's: the latest request failed. */
  historical?: boolean;
  attention: AttentionControl;
}) {
  const view = attention.view;
  const pressed = attention.view === "nodes" && attention.pressed;
  return (
    <>
      <header className="hw-workshop__head" data-hwhead={view}>
        <div className="hw-workshop__titlerow">
          <div className="hw-title"><h1 id="page-title" tabIndex={-1} className="hw-title__h">Hardware</h1></div>
          {counts && <ButtonLink variant="primary" className="hw-workshop__add" href="/onboarding"><Plus aria-hidden="true" /><span>Add node</span></ButtonLink>}
        </div>
        {counts && (counts.operational > 0 || counts.setup > 0) && (
          <p className="hw-workshop__counts" data-counts data-historical={historical || undefined}>
            <span>{plural(counts.operational, "node", "nodes")}</span>
            {counts.needs_attention > 0 && (
              <>
                <span aria-hidden="true">·</span>
                {attention.view === "nodes"
                  ? (
                      <button
                        type="button"
                        className="hw-attn"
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
                        className="hw-attn"
                        href="/nodes?attention=true"
                        data-attention-link
                        aria-label={`Show the ${plural(counts.needs_attention, "node that needs", "nodes that need")} technical attention in Nodes`}
                      >
                        {plural(counts.needs_attention, "needs", "need")} attention
                      </a>
                    )}
              </>
            )}
            {historical && <span className="hw-workshop__asof">· last known</span>}
          </p>
        )}
      </header>
      <HardwareViews current={view} pressed={pressed} />
    </>
  );
}

export function HardwareToolbar({ label, placeholder, inputRef, search, action, children }: {
  label: string;
  /** The field's placeholder and accessible name. */
  placeholder: string;
  inputRef?: Ref<HTMLInputElement>;
  search: InputHTMLAttributes<HTMLInputElement>;
  /** The icon action beside the field (a .hw-filter control). */
  action: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="hw-tools" role="search" aria-label={label}>
      <div className="hw-tools__row">
        <label className="hw-search">
          <Search aria-hidden="true" className="hw-search__icon" />
          <span className="ngds-sr-only">{placeholder}</span>
          <input
            className="ngds-input hw-search__input"
            ref={inputRef}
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
