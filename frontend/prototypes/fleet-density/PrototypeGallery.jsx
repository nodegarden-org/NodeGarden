/*
  Local preview wrapper for the fleet density prototypes.
  Review scaffolding only — it is not part of the app and nothing in the
  three prototype files depends on it. Each variant renders identically
  whether it is mounted here or pasted somewhere else.

  URL params (used for reproducible screenshots):
    ?variant=A|B|C|D     which prototype to show
    ?view=page|compare   full page, or the operational lists stacked
    ?theme=light|dark    forces the theme
    ?frame=bare          renders one variant with no gallery chrome

  D-only params (ignored by A/B/C, which are frozen):
    ?headings=1          D2 — restrained column headings
    ?fleet=calm          a normal day instead of the stress dataset
    ?setup=0             hides the Setup section
*/

import { useEffect, useState } from "react";
import FleetPrototypeA_Minimal from "./FleetPrototypeA_Minimal.jsx";
import FleetPrototypeB_Balanced from "./FleetPrototypeB_Balanced.jsx";
import FleetPrototypeC_Dense from "./FleetPrototypeC_Dense.jsx";
import FleetPrototypeD_Structured from "./FleetPrototypeD_Structured.jsx";

const VARIANTS = {
  A: { label: "A · Minimal", Component: FleetPrototypeA_Minimal },
  B: { label: "B · Balanced", Component: FleetPrototypeB_Balanced },
  C: { label: "C · Dense", Component: FleetPrototypeC_Dense },
  D: { label: "D · Structured", Component: FleetPrototypeD_Structured, structured: true },
};

/* B and D carry the same density, so they go next to each other. */
const COMPARE_ORDER = ["B", "D", "A", "C"];

const params = new URLSearchParams(window.location.search);

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
}

/** One variant, no gallery chrome — used for reproducible screenshots. */
export function BareVariant({
  variant = "A",
  theme = "light",
  structuredProps = {},
}) {
  useEffect(() => applyTheme(theme), [theme]);
  const meta = VARIANTS[variant] ?? VARIANTS.A;
  const { Component } = meta;
  return (
    <div className="pg-bare">
      <style>{GALLERY_STYLES}</style>
      <Component {...(meta.structured ? structuredProps : {})} />
    </div>
  );
}

export function PrototypeGallery() {
  const [variant, setVariant] = useState(() => (VARIANTS[params.get("variant")] ? params.get("variant") : "A"));
  const [view, setView] = useState(() => (params.get("view") === "compare" ? "compare" : "page"));
  const [theme, setTheme] = useState(() => (params.get("theme") === "dark" ? "dark" : "light"));
  const [toast, setToast] = useState(null);

  // D-only experiment switches.
  const [headings, setHeadings] = useState(() => params.get("headings") === "1");
  const [fleet, setFleet] = useState(() => (params.get("fleet") === "calm" ? "calm" : "stress"));
  const [showSetup, setShowSetup] = useState(() => params.get("setup") !== "0");

  useEffect(() => applyTheme(theme), [theme]);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = setTimeout(() => setToast(null), 2200);
    return () => clearTimeout(timer);
  }, [toast]);

  const handlers = {
    onOpenNode: (node) => setToast(`Node Detail → ${node.name ?? node.fallbackId}`),
    onContinueSetup: (node) => setToast(`Onboarding → ${node.name ?? node.fallbackId}`),
  };

  const meta = VARIANTS[variant];
  const structuredProps = { showColumnHeadings: headings, fleet, showSetup };
  const showStructuredControls = view === "compare" || meta.structured;

  function propsFor(key) {
    return VARIANTS[key].structured ? { ...handlers, ...structuredProps } : handlers;
  }

  return (
    <div className="pg">
      <style>{GALLERY_STYLES}</style>

      <div className="pg-bar">
        <span className="pg-bar__title">Fleet density prototypes</span>

        <div className="pg-tabs" role="group" aria-label="Prototype variant">
          {Object.entries(VARIANTS).map(([key, meta]) => (
            <button
              key={key}
              type="button"
              aria-pressed={variant === key}
              onClick={() => setVariant(key)}
              disabled={view === "compare"}
            >
              {meta.label}
            </button>
          ))}
        </div>

        <div className="pg-tabs" role="group" aria-label="View">
          <button type="button" aria-pressed={view === "page"} onClick={() => setView("page")}>
            Page
          </button>
          <button type="button" aria-pressed={view === "compare"} onClick={() => setView("compare")}>
            Compare rows
          </button>
        </div>

        <div className="pg-bar__spacer" />

        <button
          className="pg-theme"
          type="button"
          onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
        >
          {theme === "dark" ? "Light" : "Dark"}
        </button>
      </div>

      {showStructuredControls && (
        <div className="pg-dbar">
          <span className="pg-dbar__label">Prototype D switches</span>

          <div className="pg-tabs" role="group" aria-label="Column headings">
            <button type="button" aria-pressed={!headings} onClick={() => setHeadings(false)}>
              D1 · no headings
            </button>
            <button type="button" aria-pressed={headings} onClick={() => setHeadings(true)}>
              D2 · headings
            </button>
          </div>

          <div className="pg-tabs" role="group" aria-label="Dataset">
            <button type="button" aria-pressed={fleet === "stress"} onClick={() => setFleet("stress")}>
              Stress fleet
            </button>
            <button type="button" aria-pressed={fleet === "calm"} onClick={() => setFleet("calm")}>
              Calm fleet
            </button>
          </div>

          <div className="pg-tabs" role="group" aria-label="Setup section">
            <button type="button" aria-pressed={showSetup} onClick={() => setShowSetup(true)}>
              Show setup
            </button>
            <button type="button" aria-pressed={!showSetup} onClick={() => setShowSetup(false)}>
              No setup
            </button>
          </div>
        </div>
      )}

      <p className="pg-hint">
        Resize the browser to test responsive behaviour — the prototypes use real media queries
        (A/B/C go card-like below 640px, D collapses its grid below 720px). Desktop reference
        1440×900, mobile reference 390×844.
      </p>

      {view === "page" ? (
        <main className="pg-stage">
          <meta.Component {...propsFor(variant)} />
        </main>
      ) : (
        <main className="pg-stage pg-compare">
          {COMPARE_ORDER.map((key) => (
            <section className="pg-compare__block" key={key}>
              <h2 className="pg-compare__label">
                {VARIANTS[key].label}
                {fleet === "calm" && !VARIANTS[key].structured && (
                  <span className="pg-compare__note"> — stress fleet only (frozen prototype)</span>
                )}
              </h2>
              {(() => {
                const Variant = VARIANTS[key].Component;
                return <Variant {...propsFor(key)} />;
              })()}
            </section>
          ))}
        </main>
      )}

      {toast && <div className="pg-toast" role="status">{toast}</div>}
    </div>
  );
}

const GALLERY_STYLES = `
.pg {
  min-height: 100vh;
  padding: 0 0 var(--space-3xl, 64px);
  font-family: var(--font-sans, Inter, system-ui, sans-serif);
}

/* Same content column as .pg-stage, without the review chrome. */
.pg-bare {
  max-width: 1116px;
  margin: 0 auto;
  padding: var(--space-lg, 24px) var(--space-lg, 24px) var(--space-2xl, 48px);
}

.pg-bar {
  position: sticky;
  top: 0;
  z-index: 5;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-sm, 12px);
  padding: var(--space-sm, 12px) var(--space-lg, 24px);
  border-bottom: 1px solid var(--border-subtle);
  background: color-mix(in srgb, var(--bg-surface) 92%, transparent);
  backdrop-filter: blur(10px);
}

.pg-bar__title {
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.02em;
  color: var(--text-secondary);
}

.pg-bar__spacer { flex: 1; }

.pg-tabs {
  display: inline-flex;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
}

.pg-tabs button,
.pg-theme {
  padding: 5px 11px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.pg-tabs button[aria-pressed="true"] {
  background: var(--bg-surface-soft);
  color: var(--text-primary);
}

.pg-tabs button:disabled { opacity: 0.4; cursor: default; }

.pg-theme {
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
}

.pg-dbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-sm, 12px);
  max-width: 1116px;
  margin: var(--space-md, 16px) auto 0;
  padding: 0 var(--space-lg, 24px);
}

.pg-dbar__label {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.07em;
  text-transform: uppercase;
  color: var(--text-muted);
}

.pg-compare__note {
  font-weight: 500;
  letter-spacing: 0;
  text-transform: none;
}

.pg-hint {
  max-width: 1116px;
  margin: var(--space-md, 16px) auto 0;
  padding: 0 var(--space-lg, 24px);
  font-size: 12px;
  line-height: 18px;
  color: var(--text-muted);
}

/* Mirrors the real app content column: 1440px viewport minus the 260px
   sidebar and 32px gutters. */
.pg-stage {
  max-width: 1116px;
  margin: 0 auto;
  padding: var(--space-lg, 24px);
}

.pg-compare { display: flex; flex-direction: column; gap: var(--space-2xl, 48px); }

.pg-compare__label {
  margin: 0 0 var(--space-sm, 12px);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--text-muted);
}

/* Comparison view: strip the shared chrome and the Setup section so the
   operational row density can be read side by side. This lives in the
   gallery, never in the prototypes themselves. */
.pg-compare :is(.fpa-header, .fpb-header, .fpc-header, .fpd-header),
.pg-compare :is(.fpa-toolbar, .fpb-toolbar, .fpc-toolbar, .fpd-toolbar),
.pg-compare :is(.fpa-section, .fpb-section, .fpc-section):first-of-type,
.pg-compare .fpd-section--setup {
  display: none;
}

.pg-compare :is(.fpa-section__title, .fpb-section__title, .fpc-section__title, .fpd-section__title),
.pg-compare :is(.fpa-section__lede, .fpb-section__lede, .fpc-section__lede, .fpd-section__lede) {
  display: none;
}

.pg-toast {
  position: fixed;
  left: 50%;
  bottom: var(--space-lg, 24px);
  transform: translateX(-50%);
  padding: var(--space-xs, 8px) var(--space-md, 16px);
  border-radius: var(--radius-full, 999px);
  background: var(--brand-node, #1F3D45);
  color: var(--text-inverse, #F4F7F3);
  font-size: 13px;
  font-weight: 600;
  box-shadow: var(--elevation-md);
}

@media (max-width: 640px) {
  .pg-bar { padding: var(--space-xs, 8px) var(--space-sm, 12px); }
  .pg-bar__title { display: none; }
  .pg-stage,
  .pg-bare { padding: var(--space-md, 16px) var(--space-sm, 12px) var(--space-2xl, 48px); }
  .pg-hint { padding: 0 var(--space-sm, 12px); }
}
`;
