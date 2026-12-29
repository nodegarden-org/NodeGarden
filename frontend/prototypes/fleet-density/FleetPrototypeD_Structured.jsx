/*
  Fleet density prototype D — STRUCTURED BALANCED
  ===============================================
  Product-design prototype only. Not production. No API calls, no runtime
  node state, no routing. Copy/paste-able on its own: it ships its own demo
  data, its own icons and its own styles, and it falls back to the
  NodeGarden token values when the app stylesheet is not loaded.

  D carries the SAME density as prototype B. The experiment is no longer
  which facts belong in a row — it is where those facts live.

  Four semantic zones, laid out as a real grid so the two text lines align
  horizontally across every row:

      WHO / WHERE          TECHNICAL CONTEXT      DEVIATION / REASON     SEAM
      ------------------   --------------------   --------------------   ----
      Canopy Camera        Wired                  No contact              ›
      Test Garden·NFT Rack Last seen 24 min ago   Expected continuous…

  A normal node simply leaves the deviation zone empty — no placeholder, no
  "Operational", no green anything. Row geometry stays constant either way.

  Prototype-only props (the gallery drives these; defaults render standalone):
    showColumnHeadings  D1 = false (soft grid) · D2 = true (NODE/TECHNICAL/STATUS)
    fleet               "stress" = the A/B/C dataset · "calm" = a normal day
    showSetup           false hides the Setup section entirely
*/

import { useMemo, useState } from "react";

/* ============================================================
   Demo data — the same fleet as prototypes A, B and C.
   Identity, location, power and contact are untouched; only the
   deviation copy follows D's information mapping.
   ============================================================ */

const SETUP_NODES = [
  {
    id: "esp32-90723c",
    name: null,
    fallbackId: "ESP32 90723c",
    state: "Discovered",
    stateTone: "neutral",
    hardware: "ESP32 DevKit",
    location: null,
    lastSeen: "just now",
    action: "Continue setup",
  },
  {
    id: "bench-climate",
    name: "Bench Climate",
    fallbackId: null,
    state: "Config rejected",
    stateTone: "warning",
    hardware: "FireBeetle ESP32-E",
    location: "Test Garden · Reservoir",
    lastSeen: "2 min ago",
    action: "Resume setup",
  },
];

const OPERATIONAL_NODES = [
  {
    id: "backup-monitor",
    name: "Backup Monitor",
    fallbackId: null,
    garden: "Test Garden",
    system: "Garden-wide",
    power: "Backup",
    battery: null,
    lastContact: "just now",
    exception: {
      kind: "safe-mode",
      label: "Safe mode",
      tone: "danger",
      reason: "Limited operation until cleared",
    },
  },
  {
    id: "canopy-camera",
    name: "Canopy Camera",
    fallbackId: null,
    garden: "Test Garden",
    system: "NFT Rack",
    power: "Wired",
    battery: null,
    lastContact: "24 min ago",
    exception: {
      kind: "no-contact",
      label: "No contact",
      tone: "danger",
      reason: "Expected continuous connection",
    },
  },
  {
    id: "climate-node",
    name: "Climate Node",
    fallbackId: null,
    garden: "Greenhouse",
    system: "Climate",
    power: "Battery",
    battery: 64,
    lastContact: "7 min ago",
    exception: {
      kind: "firmware-outdated",
      label: "Firmware outdated",
      tone: "warning",
      reason: "Running 0.7.1 · current 0.8.0",
    },
  },
  {
    id: "dosing-controller",
    name: "Dosing Controller",
    fallbackId: null,
    garden: "Test Garden",
    system: "Nutrient System",
    power: "Wired",
    battery: null,
    lastContact: "just now",
    exception: {
      kind: "config-rejected",
      label: "Config rejected",
      tone: "danger",
      reason: "Latest configuration was rejected",
    },
  },
  {
    id: "propagation-sensor",
    name: "Propagation Sensor",
    fallbackId: null,
    garden: "Greenhouse",
    system: "Propagation",
    power: "Wired",
    battery: null,
    lastContact: "just now",
    exception: {
      kind: "measurements-missing",
      label: "2 expected measurements unavailable",
      tone: "warning",
      reason: "Node is online — expected data is not arriving",
    },
  },
  {
    id: "reservoir-controller",
    name: "Reservoir Controller",
    fallbackId: null,
    garden: "Test Garden",
    system: "Nutrient System",
    power: "Wired",
    battery: null,
    lastContact: "just now",
    exception: null,
  },
  {
    id: "root-zone-sensor",
    name: "Root Zone Sensor",
    fallbackId: null,
    garden: "Greenhouse",
    system: "Root Zone",
    power: "Battery",
    battery: 12,
    lastContact: "5 min ago",
    exception: {
      kind: "battery-low",
      label: "Battery low",
      tone: "warning",
      reason: "12% remaining",
    },
  },
  {
    id: "tower-climate",
    name: "Tower Climate",
    fallbackId: null,
    garden: "Balcony Garden",
    system: "Tower",
    power: "Battery",
    battery: 78,
    lastContact: "4 min ago",
    exception: null,
  },
];

const GARDENS = ["Balcony Garden", "Greenhouse", "Test Garden"];

/* A normal day on the same fleet: identity, power, location and contact are
   unchanged — only the presence of a deviation varies. */
const CALM_EXCEPTIONS = new Set(["canopy-camera", "root-zone-sensor"]);

function fleetData(fleet) {
  if (fleet !== "calm") return { setup: SETUP_NODES, operational: OPERATIONAL_NODES };
  return {
    setup: SETUP_NODES.slice(0, 1),
    operational: OPERATIONAL_NODES.map((node) =>
      CALM_EXCEPTIONS.has(node.id) ? node : { ...node, exception: null },
    ),
  };
}

/* ============================================================
   Presentation helpers
   ============================================================ */

/** Honest identity: a real name when we have one, the hardware ID when we don't. */
function displayName(node) {
  return node.name ?? node.fallbackId;
}

/**
 * Column B, line 1 — the routine power model, with charge where it exists.
 *
 * Root Zone Sensor shows "Battery · 12%" here AND "12% remaining" in the
 * deviation zone. Suppressing the percentage here was tested and rejected:
 * it makes the one battery node you care about the only one missing its
 * number, which breaks the column exactly where it matters. See EVALUATION.md.
 */
function powerLine(node) {
  return node.battery === null ? node.power : `${node.power} · ${node.battery}%`;
}

/**
 * Column B, line 2 — contact. "Last seen" for a node that stopped talking,
 * "Seen" for one that is still checking in. The grammar carries the meaning.
 */
function contactLine(node) {
  const prefix = node.exception?.kind === "no-contact" ? "Last seen" : "Seen";
  return `${prefix} ${node.lastContact}`;
}

/* ============================================================
   Icons — inlined so this file has no dependency beyond React.
   ============================================================ */

function Svg({ size = 14, children }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

function ChevronRightIcon() {
  return <Svg size={16}><path d="m9 18 6-6-6-6" /></Svg>;
}

function PlusIcon() {
  return <Svg size={15}><path d="M5 12h14" /><path d="M12 5v14" /></Svg>;
}

function SearchIcon() {
  return <Svg size={15}><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></Svg>;
}

function ExceptionIcon({ kind }) {
  switch (kind) {
    case "no-contact":
      return (
        <Svg>
          <path d="M12 20h.01" />
          <path d="M8.5 16.4a5 5 0 0 1 7 0" />
          <path d="M5 12.9a10 10 0 0 1 4.4-2.6" />
          <path d="M2 8.8a15 15 0 0 1 4.7-2.9" />
          <path d="M21.9 8.7A15 15 0 0 0 10 4.6" />
          <path d="m2 2 20 20" />
        </Svg>
      );
    case "config-rejected":
      return <Svg><circle cx="12" cy="12" r="9" /><path d="m15 9-6 6" /><path d="m9 9 6 6" /></Svg>;
    case "safe-mode":
      return (
        <Svg>
          <path d="M20 12.5c0 4.6-3.4 7-7.4 8.4a1.8 1.8 0 0 1-1.2 0C7.4 19.5 4 17.1 4 12.5V6.2a1 1 0 0 1 1-1c2 0 4.4-1.2 6.1-2.6a1.4 1.4 0 0 1 1.8 0C14.6 4 17 5.2 19 5.2a1 1 0 0 1 1 1Z" />
          <path d="M12 9v3.5" />
          <path d="M12 16h.01" />
        </Svg>
      );
    case "firmware-outdated":
      return <Svg><circle cx="12" cy="12" r="9" /><path d="M12 16.5V8" /><path d="m8.5 11.5 3.5-3.5 3.5 3.5" /></Svg>;
    case "battery-low":
      return (
        <Svg>
          <rect x="2" y="7.5" width="15" height="9" rx="2.5" />
          <path d="M20.5 11v2" />
          <path d="M5.5 11v2" />
        </Svg>
      );
    case "measurements-missing":
      return (
        <Svg>
          <circle cx="12" cy="12" r="9" />
          <path d="M9.2 9.3a3 3 0 0 1 5.8 1c0 2-3 2.5-3 2.5" />
          <path d="M12 16.5h.01" />
        </Svg>
      );
    default:
      return null;
  }
}

/* ============================================================
   Rows — same four zones in both sections.
   ============================================================ */

function SetupRow({ node, onContinue }) {
  return (
    <div className="fpd-srow">
      <span className={`fpd-srow__name${node.name ? "" : " fpd-mono"}`}>{displayName(node)}</span>
      <span className="fpd-srow__place">
        {node.location ?? (
          <>
            <span aria-hidden="true">—</span>
            <span className="fpd-sr">Not assigned to a garden yet</span>
          </>
        )}
      </span>

      <span className="fpd-srow__context">
        <span className="fpd-srow__hardware">{node.hardware}</span>
        <span className="fpd-srow__seen">Seen {node.lastSeen}</span>
      </span>

      <span className={`fpd-srow__state fpd-srow__state--${node.stateTone}`}>{node.state}</span>
      <button className="fpd-srow__action" type="button" onClick={() => onContinue(node)}>
        {node.action} →
      </button>
    </div>
  );
}

function OperationalRow({ node, onOpen }) {
  const tone = node.exception?.tone ?? "calm";

  return (
    <button
      className={`fpd-row fpd-row--${tone}`}
      type="button"
      onClick={() => onOpen(node)}
      aria-label={`Open node detail for ${displayName(node)}`}
    >
      {/* Zone A — who and where */}
      <span className={`fpd-row__name${node.name ? "" : " fpd-mono"}`}>{displayName(node)}</span>
      <span className="fpd-row__place">
        {node.garden} · {node.system}
      </span>

      {/* Zone B — routine technical context. `display: contents` on desktop so
          the two lines land in their own grid rows; a real flex box on mobile
          so they collapse onto one line. */}
      <span className="fpd-row__tech">
        <span className="fpd-row__power">{powerLine(node)}</span>
        <span className="fpd-row__contact">{contactLine(node)}</span>
      </span>

      {/* Zone C — deviation. Nothing at all when the node is normal.
          One cell spanning both rows: a long label wrapping grows the zone
          downwards instead of pushing zone A and B's second line out of
          alignment with the rest of the list. */}
      {node.exception && (
        <span className="fpd-row__issue">
          <span className={`fpd-row__exception fpd-row__exception--${tone}`}>
            <ExceptionIcon kind={node.exception.kind} />
            {node.exception.label}
          </span>
          <span className="fpd-row__reason">{node.exception.reason}</span>
        </span>
      )}

      {/* Zone D — detail seam */}
      <span className="fpd-row__chevron">
        <ChevronRightIcon />
      </span>
    </button>
  );
}

/* ============================================================
   Page
   ============================================================ */

export default function FleetPrototypeD_Structured({
  onOpenNode = () => {},
  onContinueSetup = () => {},
  showColumnHeadings = false,
  fleet = "stress",
  showSetup = true,
}) {
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState("all");
  const [garden, setGarden] = useState("all");

  const data = useMemo(() => fleetData(fleet), [fleet]);
  const attentionCount = data.operational.filter((node) => node.exception).length;

  const setupNodes = useMemo(
    () => (showSetup ? data.setup.filter((node) => matchesSetup(node, query, garden)) : []),
    [data, showSetup, query, garden],
  );

  const operationalNodes = useMemo(
    () => data.operational.filter((node) => matchesOperational(node, query, garden, scope)),
    [data, query, garden, scope],
  );

  const filtering = query.trim() !== "" || scope !== "all" || garden !== "all";
  const nothingLeft = setupNodes.length === 0 && operationalNodes.length === 0;

  return (
    <div className="fpd">
      <style>{STYLES}</style>

      <header className="fpd-header">
        <div>
          <h1 className="fpd-title">Nodes</h1>
          <p className="fpd-subtitle">
            The physical nodes this Hub manages — and anything that needs setup or technical
            attention.
          </p>
        </div>
        <button className="fpd-add" type="button">
          <PlusIcon /> Add node
        </button>
      </header>

      <div className="fpd-toolbar">
        <label className="fpd-search">
          <SearchIcon />
          <span className="fpd-sr">Search nodes</span>
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search nodes"
          />
        </label>

        <div className="fpd-seg" role="group" aria-label="Filter nodes">
          <button type="button" aria-pressed={scope === "all"} onClick={() => setScope("all")}>
            All
          </button>
          <button
            type="button"
            aria-pressed={scope === "attention"}
            onClick={() => setScope("attention")}
          >
            Needs attention <span className="fpd-seg__count">{attentionCount}</span>
          </button>
        </div>

        <label className="fpd-select">
          <span className="fpd-sr">Garden</span>
          <select value={garden} onChange={(event) => setGarden(event.target.value)}>
            <option value="all">All gardens</option>
            {GARDENS.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
      </div>

      {setupNodes.length > 0 && (
        <section className="fpd-section fpd-section--setup" aria-labelledby="fpd-setup-title">
          <div className="fpd-section__head">
            <h2 className="fpd-section__title" id="fpd-setup-title">
              Setup Nodes
            </h2>
          </div>
          <p className="fpd-section__lede">
            Discovered and in-progress nodes. Finish setup to add them to your fleet.
          </p>
          <div className="fpd-setup">
            {setupNodes.map((node) => (
              <SetupRow key={node.id} node={node} onContinue={onContinueSetup} />
            ))}
          </div>
        </section>
      )}

      {operationalNodes.length > 0 && (
        <section className="fpd-section fpd-section--fleet" aria-labelledby="fpd-your-title">
          <div className="fpd-section__head">
            <h2 className="fpd-section__title" id="fpd-your-title">
              Your Nodes
            </h2>
            {filtering && (
              <span className="fpd-section__note">
                {operationalNodes.length} of {data.operational.length} nodes
              </span>
            )}
          </div>
          <div className="fpd-list">
            {showColumnHeadings && (
              <div className="fpd-colhead" aria-hidden="true">
                <span>Node</span>
                <span>Technical</span>
                <span>Status</span>
                <span />
              </div>
            )}
            {operationalNodes.map((node) => (
              <OperationalRow key={node.id} node={node} onOpen={onOpenNode} />
            ))}
          </div>
        </section>
      )}

      {nothingLeft && (
        <div className="fpd-empty">
          <p>No nodes match this filter.</p>
          <button
            className="fpd-add"
            type="button"
            onClick={() => {
              setQuery("");
              setScope("all");
              setGarden("all");
            }}
          >
            Clear filters
          </button>
        </div>
      )}
    </div>
  );
}

function matchesSetup(node, query, garden) {
  const haystack = [displayName(node), node.hardware, node.location].filter(Boolean).join(" ").toLowerCase();
  const matchesQuery = query.trim() === "" || haystack.includes(query.trim().toLowerCase());
  const matchesGarden = garden === "all" || (node.location ?? "").startsWith(garden);
  return matchesQuery && matchesGarden;
}

function matchesOperational(node, query, garden, scope) {
  const haystack = [displayName(node), node.garden, node.system, node.exception?.label]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  const matchesQuery = query.trim() === "" || haystack.includes(query.trim().toLowerCase());
  const matchesGarden = garden === "all" || node.garden === garden;
  const matchesScope = scope === "all" || Boolean(node.exception);
  return matchesQuery && matchesGarden && matchesScope;
}

/* ============================================================
   Styles — NodeGarden tokens with standalone fallbacks.
   ============================================================ */

const STYLES = `
.fpd {
  --fp-surface: var(--bg-surface, #FFFFFF);
  --fp-soft: var(--bg-surface-soft, #F1F5EF);
  --fp-border: var(--border-subtle, #DDE5DD);
  --fp-border-strong: var(--border-strong, #BFCDBF);
  --fp-text: var(--text-primary, #183236);
  --fp-text-2: var(--text-secondary, #526764);
  --fp-muted: var(--text-muted, #64726D);
  --fp-danger: var(--status-danger, #C1463F);
  --fp-warning: var(--status-warning, #90671D);
  --fp-action: var(--brand-garden-on-surface, #4B7A4B);
  --fp-focus: var(--focus-ring, 0 0 0 4px rgba(107, 164, 107, 0.22));
  --fp-space-xs: var(--space-xs, 8px);
  --fp-space-sm: var(--space-sm, 12px);
  --fp-space-md: var(--space-md, 16px);
  --fp-space-lg: var(--space-lg, 24px);
  --fp-radius-sm: var(--radius-sm, 8px);
  --fp-radius-md: var(--radius-md, 12px);

  /* The shared four-zone geometry. Every grid on the page uses it, so the
     Setup section and the fleet list read as the same instrument. */
  --fp-grid: minmax(0, 1.35fr) minmax(130px, 0.85fr) minmax(170px, 1.05fr) 24px;
  --fp-line-1: 22px;
  --fp-line-2: 20px;

  /* The grid's constraint is how wide the CONTENT column is, not how wide the
     device is — at 1024px the app sidebar takes 260px of that away. A
     container query asks the right question; a media query would collapse the
     grid on a laptop that still had room for it, or keep it on one that did
     not. */
  container-type: inline-size;
  container-name: fpd;

  display: flex;
  flex-direction: column;
  gap: var(--space-xl, 32px);
  font-family: var(--font-sans, Inter, ui-sans-serif, system-ui, sans-serif);
  color: var(--fp-text);
}

:root[data-theme="dark"] .fpd {
  --fp-surface: var(--bg-surface, #172729);
  --fp-soft: var(--bg-surface-soft, #1E3331);
  --fp-border: var(--border-subtle, #2D4642);
  --fp-border-strong: var(--border-strong, #3F5D56);
  --fp-text: var(--text-primary, #EDF5EF);
  --fp-text-2: var(--text-secondary, #B8C9C1);
  --fp-muted: var(--text-muted, #889B93);
  --fp-danger: var(--status-danger, #D47F7B);
  --fp-warning: var(--status-warning, #D59A2F);
  --fp-action: var(--brand-garden, #6BA46B);
}

.fpd *, .fpd *::before, .fpd *::after { box-sizing: border-box; }

.fpd-sr {
  position: absolute;
  width: 1px; height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.fpd-mono { font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace); }

/* ---------- page chrome (shared with A/B/C) ---------- */

.fpd-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--fp-space-lg);
}

.fpd-title {
  margin: 0;
  font-size: 28px;
  line-height: 36px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--fp-text);
}

.fpd-subtitle {
  margin: var(--fp-space-xs) 0 0;
  max-width: 62ch;
  font-size: 15px;
  line-height: 23px;
  color: var(--fp-text-2);
}

.fpd-add {
  display: inline-flex;
  align-items: center;
  gap: var(--fp-space-xs);
  flex: 0 0 auto;
  min-height: 40px;
  padding: 0 var(--fp-space-md);
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-sm);
  background: var(--fp-surface);
  color: var(--fp-text);
  font: inherit;
  font-size: 14px;
  font-weight: 650;
  cursor: pointer;
  transition: border-color var(--motion-fast, 160ms) var(--ease-out, ease);
}

.fpd-add:hover { border-color: var(--fp-border-strong); }
.fpd-add:focus-visible { outline: none; box-shadow: var(--fp-focus); }

.fpd-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--fp-space-sm);
}

.fpd-search {
  display: flex;
  align-items: center;
  gap: var(--fp-space-xs);
  flex: 1 1 240px;
  max-width: 320px;
  min-height: 40px;
  padding: 0 var(--fp-space-sm);
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-sm);
  background: var(--fp-surface);
  color: var(--fp-muted);
}

.fpd-search:focus-within { border-color: var(--fp-border-strong); }

.fpd-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--fp-text);
  font: inherit;
  font-size: 14px;
}

.fpd-search input::placeholder { color: var(--fp-muted); }

.fpd-seg {
  display: inline-flex;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-sm);
  background: var(--fp-surface);
}

.fpd-seg button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 var(--fp-space-sm);
  min-height: 32px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--fp-text-2);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.fpd-seg button[aria-pressed="true"] {
  background: var(--fp-soft);
  color: var(--fp-text);
}

.fpd-seg button:focus-visible { outline: none; box-shadow: var(--fp-focus); }

.fpd-seg__count {
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--fp-muted);
}

.fpd-seg button[aria-pressed="true"] .fpd-seg__count { color: var(--fp-text-2); }

.fpd-select select {
  min-height: 40px;
  padding: 0 var(--fp-space-sm);
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-sm);
  background: var(--fp-surface);
  color: var(--fp-text);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.fpd-select select:focus-visible { outline: none; box-shadow: var(--fp-focus); }

/* ---------- sections ---------- */

.fpd-section { display: flex; flex-direction: column; }

.fpd-section__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--fp-space-sm);
}

.fpd-section__title {
  margin: 0;
  font-size: 18px;
  line-height: 26px;
  font-weight: 650;
  letter-spacing: -0.01em;
  color: var(--fp-text);
}

.fpd-section__note {
  font-size: 12px;
  font-weight: 500;
  color: var(--fp-muted);
  font-variant-numeric: tabular-nums;
}

.fpd-section__lede {
  margin: var(--space-2xs, 4px) 0 0;
  font-size: 13px;
  line-height: 20px;
  color: var(--fp-muted);
}

.fpd-section__head + .fpd-list,
.fpd-section__lede + .fpd-setup {
  margin-top: var(--fp-space-sm);
}

/* ---------- setup: same zones, different material ---------- */

.fpd-setup {
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-md);
  background: var(--fp-soft);
  overflow: hidden;
}

.fpd-srow {
  display: grid;
  grid-template-columns: var(--fp-grid);
  grid-template-areas:
    "who  hardware state  ."
    "where seen    action .";
  column-gap: var(--fp-space-lg);
  row-gap: 2px;
  padding: var(--fp-space-sm) var(--fp-space-md);
}

.fpd-srow + .fpd-srow { border-top: 1px solid var(--fp-border); }

.fpd-srow__name {
  grid-area: who;
  overflow: hidden;
  font-size: 15px;
  line-height: var(--fp-line-1);
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fpd-srow__place {
  grid-area: where;
  font-size: 13px;
  line-height: var(--fp-line-2);
  color: var(--fp-text-2);
}

/* Same trick as the fleet row: dissolves on desktop, collapses on mobile. */
.fpd-srow__context { display: contents; }

.fpd-srow__hardware {
  grid-area: hardware;
  font-size: 13px;
  line-height: var(--fp-line-1);
  color: var(--fp-text-2);
}

.fpd-srow__seen {
  grid-area: seen;
  font-size: 12px;
  line-height: var(--fp-line-2);
  color: var(--fp-muted);
}

.fpd-srow__state {
  grid-area: state;
  font-size: 13px;
  line-height: var(--fp-line-1);
  font-weight: 600;
  color: var(--fp-text-2);
}

.fpd-srow__state--warning { color: var(--fp-warning); }

.fpd-srow__action {
  grid-area: action;
  justify-self: start;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--fp-action);
  font: inherit;
  font-size: 13px;
  line-height: var(--fp-line-2);
  font-weight: 650;
  white-space: nowrap;
  cursor: pointer;
}

.fpd-srow__action:hover { text-decoration: underline; }
.fpd-srow__action:focus-visible {
  outline: none;
  border-radius: var(--radius-xs, 4px);
  box-shadow: var(--fp-focus);
}

/* ---------- fleet list ---------- */

.fpd-list {
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-md);
  background: var(--fp-surface);
  overflow: hidden;
}

/* D2 only — the restrained column headings under test. */
.fpd-colhead {
  display: grid;
  grid-template-columns: var(--fp-grid);
  column-gap: var(--fp-space-lg);
  padding: var(--fp-space-xs) var(--fp-space-md);
  border-bottom: 1px solid var(--fp-border);
  background: var(--fp-soft);
  color: var(--fp-muted);
  font-size: 11px;
  line-height: 16px;
  font-weight: 700;
  letter-spacing: 0.07em;
  text-transform: uppercase;
}

.fpd-row {
  position: relative;
  display: grid;
  grid-template-columns: var(--fp-grid);
  grid-template-areas:
    "who   tech    issue seam"
    "where contact issue seam";
  /* Line 1 is pinned. Everything in it is nowrap, so a wrapping deviation
     label spends its extra height on line 2 and never shifts the identity
     and context lines out of the list's shared rhythm. */
  grid-template-rows: var(--fp-line-1) auto;
  align-items: start;
  column-gap: var(--fp-space-lg);
  row-gap: 2px;
  width: 100%;
  padding: var(--fp-space-sm) var(--fp-space-md);
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background var(--motion-instant, 90ms) var(--ease-out, ease);
}

.fpd-row + .fpd-row { border-top: 1px solid var(--fp-border); }

.fpd-row:hover { background: var(--fp-soft); }

.fpd-row:focus-visible {
  outline: none;
  box-shadow: var(--fp-focus);
  z-index: 1;
}

/* Visual weight: danger rows keep the seam accent from A/B/C. */
.fpd-row--danger {
  background: color-mix(in srgb, var(--fp-danger) 4%, transparent);
  box-shadow: inset 3px 0 0 var(--fp-danger);
}

.fpd-row--danger:hover {
  background: color-mix(in srgb, var(--fp-danger) 7%, transparent);
}

/* Zone A */
.fpd-row__name {
  grid-area: who;
  overflow: hidden;
  font-size: 15px;
  line-height: var(--fp-line-1);
  font-weight: 650;
  color: var(--fp-text);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fpd-row__place {
  grid-area: where;
  overflow: hidden;
  font-size: 13px;
  line-height: var(--fp-line-2);
  color: var(--fp-text-2);
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* Zone B — the wrapper dissolves so its two lines become grid items. */
.fpd-row__tech { display: contents; }

.fpd-row__power {
  grid-area: tech;
  font-size: 13px;
  line-height: var(--fp-line-1);
  color: var(--fp-text-2);
  white-space: nowrap;
}

.fpd-row__contact {
  grid-area: contact;
  font-size: 12px;
  line-height: var(--fp-line-2);
  color: var(--fp-muted);
  white-space: nowrap;
}

/* Zone C — empty on a normal node, and that is the whole point. */
.fpd-row__issue {
  grid-area: issue;
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.fpd-row__exception {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 13px;
  line-height: var(--fp-line-1);
}

.fpd-row__exception svg { flex: 0 0 auto; margin-top: 4px; }

.fpd-row__exception--danger { color: var(--fp-danger); font-weight: 650; }
.fpd-row__exception--warning { color: var(--fp-warning); font-weight: 600; }

.fpd-row__reason {
  margin-top: 2px;
  font-size: 12px;
  line-height: var(--fp-line-2);
  color: var(--fp-text-2);
}

/* Zone D */
.fpd-row__chevron {
  grid-area: seam;
  align-self: center;
  justify-self: end;
  display: inline-flex;
  color: var(--fp-muted);
  transition: transform var(--motion-fast, 160ms) var(--ease-out, ease),
              color var(--motion-fast, 160ms) var(--ease-out, ease);
}

.fpd-row:hover .fpd-row__chevron {
  color: var(--fp-text-2);
  transform: translateX(2px);
}

/* ---------- empty ---------- */

.fpd-empty {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--fp-space-sm);
  padding: var(--space-xl, 32px);
  border: 1px dashed var(--fp-border-strong);
  border-radius: var(--fp-radius-md);
  color: var(--fp-text-2);
}

.fpd-empty p { margin: 0; }

/* ---------- narrow: the grid collapses, it does not shrink ----------
   660px of content is the point where zone A can no longer hold a node name
   and its location. Above it the grid stays, and long deviation labels wrap
   downwards inside their own zone. */

@container fpd (max-width: 660px) {
  .fpd { gap: var(--space-lg, 24px); }

  .fpd-header { flex-direction: column; }

  .fpd-search { max-width: none; flex-basis: 100%; }

  /* Column headings describe columns that no longer exist. */
  .fpd-colhead { display: none; }

  /* Operational row: identity, then context, then deviation if there is one.
     No empty vertical hole where the deviation column used to be. */
  .fpd-row {
    grid-template-columns: minmax(0, 1fr) 24px;
    grid-template-areas:
      "who   seam"
      "where seam"
      "tech  seam"
      "issue seam";
    row-gap: 0;
    column-gap: var(--fp-space-sm);
  }

  .fpd-srow {
    grid-template-columns: minmax(0, 1fr);
    grid-template-areas:
      "who"
      "where"
      "hardware"
      "state"
      "action";
    row-gap: 0;
  }

  .fpd-row__name,
  .fpd-row__place,
  .fpd-srow__name { white-space: normal; }

  /* Zone B reassembles into one line: "Battery · 78% · Seen 4 min ago". */
  .fpd-row__tech {
    grid-area: tech;
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 0 5px;
    margin-top: var(--fp-space-xs);
  }

  .fpd-row__power,
  .fpd-row__contact {
    font-size: 13px;
    line-height: var(--fp-line-2);
    color: var(--fp-text-2);
    white-space: normal;
  }

  .fpd-row__contact::before {
    content: "·";
    margin-right: 5px;
    color: var(--fp-border-strong);
  }

  /* Setup context does the same: "ESP32 DevKit · Seen just now". */
  .fpd-srow__context {
    grid-area: hardware;
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 0 5px;
    margin-top: var(--fp-space-xs);
  }

  .fpd-srow__hardware,
  .fpd-srow__seen {
    font-size: 13px;
    line-height: var(--fp-line-2);
    color: var(--fp-text-2);
  }

  .fpd-srow__seen::before {
    content: "·";
    margin-right: 5px;
    color: var(--fp-border-strong);
  }

  .fpd-row__issue,
  .fpd-srow__state { margin-top: var(--fp-space-xs); }

  .fpd-srow__action {
    margin-top: var(--fp-space-xs);
    min-height: 32px;
  }
}
`;
