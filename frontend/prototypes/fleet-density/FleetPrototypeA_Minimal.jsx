/*
  Fleet density prototype A — MINIMAL / SILENT
  ============================================
  Product-design prototype only. Not production. No API calls, no runtime
  node state, no routing. Copy/paste-able on its own: it ships its own demo
  data, its own icons and its own styles, and it falls back to the
  NodeGarden token values when the app stylesheet is not loaded.

  Question this variant tests:
    Is identity + deviation alone enough?

  Operational rows carry only:
    - node name (honest fallback ID when a node has no name)
    - Garden · System
    - the semantic technical exception, when there is one
    - one short line that explains that exception
    - a Node Detail affordance

  Power, battery, capability, firmware and last contact are NOT permanent.
  They appear only when they are the explanation for the exception.
*/

import { useMemo, useState } from "react";

/* ============================================================
   Demo data — identical in prototypes A, B and C.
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
    capability: null,
    firmware: "0.8.0",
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
    capability: "Camera",
    firmware: "0.8.0",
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
    capability: null,
    firmware: "0.7.1",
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
    capability: null,
    firmware: "0.8.0",
    lastContact: "just now",
    exception: {
      kind: "config-rejected",
      label: "Config rejected",
      tone: "danger",
      reason: "Node refused the last configuration",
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
    capability: null,
    firmware: "0.8.0",
    lastContact: "just now",
    exception: {
      kind: "measurements-missing",
      label: "2 expected measurements unavailable",
      tone: "warning",
      reason: "Node is online — the data is not arriving",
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
    capability: "3 sensors",
    firmware: "0.8.0",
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
    capability: null,
    firmware: "0.8.0",
    lastContact: "5 min ago",
    exception: {
      kind: "battery-low",
      label: "Battery low",
      tone: "warning",
      reason: "Replace or recharge soon",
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
    capability: "2 sensors",
    firmware: "0.8.0",
    lastContact: "4 min ago",
    exception: null,
  },
];

const GARDENS = ["Balcony Garden", "Greenhouse", "Test Garden"];

/* ============================================================
   Presentation helpers
   ============================================================ */

/** Honest identity: a real name when we have one, the hardware ID when we don't. */
function displayName(node) {
  return node.name ?? node.fallbackId;
}

/**
 * Variant A shows exactly one explanatory line per abnormal node, and it
 * pulls in the single fact that makes the exception legible — nothing else.
 */
function minimalReason(node) {
  const { exception } = node;
  if (!exception) return null;
  if (exception.kind === "no-contact") return `Last seen ${node.lastContact}`;
  if (exception.kind === "battery-low") return `${node.battery}% remaining`;
  return exception.reason;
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
   Rows
   ============================================================ */

function SetupRow({ node, onContinue }) {
  const context = [node.hardware, node.location, node.lastSeen ? `Seen ${node.lastSeen}` : null]
    .filter(Boolean)
    .join(" · ");

  return (
    <div className="fpa-setup-row">
      <div className="fpa-setup-row__body">
        <div className="fpa-setup-row__head">
          <span className={`fpa-setup-row__name${node.name ? "" : " fpa-mono"}`}>
            {displayName(node)}
          </span>
          <span className={`fpa-pill fpa-pill--${node.stateTone}`}>{node.state}</span>
        </div>
        <div className="fpa-setup-row__context">{context}</div>
      </div>
      <button className="fpa-setup-row__action" type="button" onClick={() => onContinue(node)}>
        {node.action} →
      </button>
    </div>
  );
}

function OperationalRow({ node, onOpen }) {
  const tone = node.exception?.tone ?? "calm";
  const reason = minimalReason(node);

  return (
    <button
      className={`fpa-row fpa-row--${tone}`}
      type="button"
      onClick={() => onOpen(node)}
      aria-label={`Open node detail for ${displayName(node)}`}
    >
      <span className="fpa-row__body">
        <span className="fpa-row__head">
          <span className={`fpa-row__name${node.name ? "" : " fpa-mono"}`}>
            {displayName(node)}
          </span>
          {node.exception && (
            <span className={`fpa-exception fpa-exception--${tone}`}>
              <ExceptionIcon kind={node.exception.kind} />
              {node.exception.label}
            </span>
          )}
        </span>
        <span className="fpa-row__place">
          {node.garden} · {node.system}
        </span>
        {reason && <span className="fpa-row__reason">{reason}</span>}
      </span>
      <span className="fpa-row__chevron">
        <ChevronRightIcon />
      </span>
    </button>
  );
}

/* ============================================================
   Page
   ============================================================ */

export default function FleetPrototypeA_Minimal({ onOpenNode = () => {}, onContinueSetup = () => {} }) {
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState("all");
  const [garden, setGarden] = useState("all");

  const attentionCount = OPERATIONAL_NODES.filter((node) => node.exception).length;

  const setupNodes = useMemo(
    () => SETUP_NODES.filter((node) => matchesSetup(node, query, garden)),
    [query, garden],
  );

  const operationalNodes = useMemo(
    () => OPERATIONAL_NODES.filter((node) => matchesOperational(node, query, garden, scope)),
    [query, garden, scope],
  );

  const filtering = query.trim() !== "" || scope !== "all" || garden !== "all";
  const nothingLeft = setupNodes.length === 0 && operationalNodes.length === 0;

  return (
    <div className="fpa">
      <style>{STYLES}</style>

      <header className="fpa-header">
        <div>
          <h1 className="fpa-title">Nodes</h1>
          <p className="fpa-subtitle">
            The physical nodes this Hub manages — and anything that needs setup or technical
            attention.
          </p>
        </div>
        <button className="fpa-add" type="button">
          <PlusIcon /> Add node
        </button>
      </header>

      <div className="fpa-toolbar">
        <label className="fpa-search">
          <SearchIcon />
          <span className="fpa-sr">Search nodes</span>
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search nodes"
          />
        </label>

        <div className="fpa-seg" role="group" aria-label="Filter nodes">
          <button type="button" aria-pressed={scope === "all"} onClick={() => setScope("all")}>
            All
          </button>
          <button
            type="button"
            aria-pressed={scope === "attention"}
            onClick={() => setScope("attention")}
          >
            Needs attention <span className="fpa-seg__count">{attentionCount}</span>
          </button>
        </div>

        <label className="fpa-select">
          <span className="fpa-sr">Garden</span>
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
        <section className="fpa-section" aria-labelledby="fpa-setup-title">
          <div className="fpa-section__head">
            <h2 className="fpa-section__title" id="fpa-setup-title">
              Setup Nodes
            </h2>
          </div>
          <p className="fpa-section__lede">
            Discovered and in-progress nodes. Finish setup to add them to your fleet.
          </p>
          <div className="fpa-setup">
            {setupNodes.map((node) => (
              <SetupRow key={node.id} node={node} onContinue={onContinueSetup} />
            ))}
          </div>
        </section>
      )}

      {operationalNodes.length > 0 && (
        <section className="fpa-section" aria-labelledby="fpa-your-title">
          <div className="fpa-section__head">
            <h2 className="fpa-section__title" id="fpa-your-title">
              Your Nodes
            </h2>
            {filtering && (
              <span className="fpa-section__note">
                {operationalNodes.length} of {OPERATIONAL_NODES.length} nodes
              </span>
            )}
          </div>
          <div className="fpa-list">
            {operationalNodes.map((node) => (
              <OperationalRow key={node.id} node={node} onOpen={onOpenNode} />
            ))}
          </div>
        </section>
      )}

      {nothingLeft && (
        <div className="fpa-empty">
          <p>No nodes match this filter.</p>
          <button
            className="fpa-add"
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
.fpa {
  --fp-surface: var(--bg-surface, #FFFFFF);
  --fp-soft: var(--bg-surface-soft, #F1F5EF);
  --fp-border: var(--border-subtle, #DDE5DD);
  --fp-border-strong: var(--border-strong, #BFCDBF);
  --fp-text: var(--text-primary, #183236);
  --fp-text-2: var(--text-secondary, #526764);
  --fp-muted: var(--text-muted, #64726D);
  --fp-danger: var(--status-danger, #C1463F);
  --fp-warning: var(--status-warning, #90671D);
  --fp-focus: var(--focus-ring, 0 0 0 4px rgba(107, 164, 107, 0.22));
  --fp-space-xs: var(--space-xs, 8px);
  --fp-space-sm: var(--space-sm, 12px);
  --fp-space-md: var(--space-md, 16px);
  --fp-radius-sm: var(--radius-sm, 8px);
  --fp-radius-md: var(--radius-md, 12px);

  display: flex;
  flex-direction: column;
  gap: var(--space-xl, 32px);
  font-family: var(--font-sans, Inter, ui-sans-serif, system-ui, sans-serif);
  color: var(--fp-text);
}

:root[data-theme="dark"] .fpa {
  --fp-surface: var(--bg-surface, #172729);
  --fp-soft: var(--bg-surface-soft, #1E3331);
  --fp-border: var(--border-subtle, #2D4642);
  --fp-border-strong: var(--border-strong, #3F5D56);
  --fp-text: var(--text-primary, #EDF5EF);
  --fp-text-2: var(--text-secondary, #B8C9C1);
  --fp-muted: var(--text-muted, #889B93);
  --fp-danger: var(--status-danger, #D47F7B);
  --fp-warning: var(--status-warning, #D59A2F);
}

.fpa *, .fpa *::before, .fpa *::after { box-sizing: border-box; }

.fpa-sr {
  position: absolute;
  width: 1px; height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.fpa-mono { font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace); }

/* ---------- page chrome ---------- */

.fpa-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-lg, 24px);
}

.fpa-title {
  margin: 0;
  font-size: 28px;
  line-height: 36px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--fp-text);
}

.fpa-subtitle {
  margin: var(--fp-space-xs) 0 0;
  max-width: 62ch;
  font-size: 15px;
  line-height: 23px;
  color: var(--fp-text-2);
}

.fpa-add {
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

.fpa-add:hover { border-color: var(--fp-border-strong); }
.fpa-add:focus-visible { outline: none; box-shadow: var(--fp-focus); }

.fpa-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--fp-space-sm);
}

.fpa-search {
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

.fpa-search:focus-within { border-color: var(--fp-border-strong); }

.fpa-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--fp-text);
  font: inherit;
  font-size: 14px;
}

.fpa-search input::placeholder { color: var(--fp-muted); }

.fpa-seg {
  display: inline-flex;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-sm);
  background: var(--fp-surface);
}

.fpa-seg button {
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

.fpa-seg button[aria-pressed="true"] {
  background: var(--fp-soft);
  color: var(--fp-text);
}

.fpa-seg button:focus-visible { outline: none; box-shadow: var(--fp-focus); }

.fpa-seg__count {
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--fp-muted);
}

.fpa-seg button[aria-pressed="true"] .fpa-seg__count { color: var(--fp-text-2); }

.fpa-select select {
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

.fpa-select select:focus-visible { outline: none; box-shadow: var(--fp-focus); }

/* ---------- sections ---------- */

.fpa-section { display: flex; flex-direction: column; }

.fpa-section__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--fp-space-sm);
}

.fpa-section__title {
  margin: 0;
  font-size: 18px;
  line-height: 26px;
  font-weight: 650;
  letter-spacing: -0.01em;
  color: var(--fp-text);
}

.fpa-section__note {
  font-size: 12px;
  font-weight: 500;
  color: var(--fp-muted);
  font-variant-numeric: tabular-nums;
}

.fpa-section__lede {
  margin: var(--space-2xs, 4px) 0 0;
  font-size: 13px;
  line-height: 20px;
  color: var(--fp-muted);
}

.fpa-section__head + .fpa-list,
.fpa-section__lede + .fpa-setup {
  margin-top: var(--fp-space-sm);
}

/* ---------- setup ---------- */

.fpa-setup {
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-md);
  background: var(--fp-soft);
  overflow: hidden;
}

.fpa-setup-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--fp-space-md);
  padding: var(--fp-space-sm) var(--fp-space-md);
}

.fpa-setup-row + .fpa-setup-row { border-top: 1px solid var(--fp-border); }

.fpa-setup-row__body { min-width: 0; }

.fpa-setup-row__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--fp-space-xs);
}

.fpa-setup-row__name {
  font-size: 15px;
  line-height: 22px;
  font-weight: 650;
  color: var(--fp-text);
}

.fpa-setup-row__context {
  margin-top: 2px;
  font-size: 12px;
  line-height: 18px;
  color: var(--fp-muted);
}

.fpa-setup-row__action {
  flex: 0 0 auto;
  min-height: 36px;
  padding: 0 var(--fp-space-sm);
  border: 1px solid var(--fp-border-strong);
  border-radius: var(--fp-radius-sm);
  background: var(--fp-surface);
  color: var(--fp-text);
  font: inherit;
  font-size: 13px;
  font-weight: 650;
  white-space: nowrap;
  cursor: pointer;
  transition: border-color var(--motion-fast, 160ms) var(--ease-out, ease);
}

.fpa-setup-row__action:hover { border-color: var(--fp-text-2); }
.fpa-setup-row__action:focus-visible { outline: none; box-shadow: var(--fp-focus); }

.fpa-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--fp-surface);
  color: var(--fp-text-2);
  font-size: 12px;
  line-height: 17px;
  font-weight: 600;
  white-space: nowrap;
}

.fpa-pill--warning {
  background: color-mix(in srgb, var(--fp-warning) 15%, var(--fp-surface));
  color: var(--fp-warning);
}

/* ---------- operational list ---------- */

.fpa-list {
  border: 1px solid var(--fp-border);
  border-radius: var(--fp-radius-md);
  background: var(--fp-surface);
  overflow: hidden;
}

.fpa-row {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 16px;
  align-items: center;
  gap: var(--fp-space-md);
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

.fpa-row + .fpa-row { border-top: 1px solid var(--fp-border); }

.fpa-row:hover { background: var(--fp-soft); }

.fpa-row:focus-visible {
  outline: none;
  box-shadow: var(--fp-focus);
  z-index: 1;
}

/* Visual weight: danger rows get a seam accent, warning rows rely on the
   toned exception text, normal rows carry nothing at all. */
.fpa-row--danger {
  background: color-mix(in srgb, var(--fp-danger) 4%, transparent);
  box-shadow: inset 3px 0 0 var(--fp-danger);
}

.fpa-row--danger:hover {
  background: color-mix(in srgb, var(--fp-danger) 7%, transparent);
}

.fpa-row__body { display: flex; flex-direction: column; min-width: 0; }

.fpa-row__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--fp-space-md);
}

.fpa-row__name {
  overflow: hidden;
  font-size: 15px;
  line-height: 22px;
  font-weight: 650;
  color: var(--fp-text);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fpa-row__place {
  margin-top: 1px;
  font-size: 13px;
  line-height: 20px;
  color: var(--fp-text-2);
}

.fpa-row__reason {
  margin-top: 2px;
  font-size: 13px;
  line-height: 19px;
  color: var(--fp-text-2);
}

.fpa-exception {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
  font-size: 13px;
  line-height: 20px;
  white-space: nowrap;
}

.fpa-exception svg { flex: 0 0 auto; }

.fpa-exception--danger { color: var(--fp-danger); font-weight: 650; }
.fpa-exception--warning { color: var(--fp-warning); font-weight: 600; }

.fpa-row__chevron {
  display: inline-flex;
  color: var(--fp-muted);
  transition: transform var(--motion-fast, 160ms) var(--ease-out, ease),
              color var(--motion-fast, 160ms) var(--ease-out, ease);
}

.fpa-row:hover .fpa-row__chevron {
  color: var(--fp-text-2);
  transform: translateX(2px);
}

/* ---------- empty ---------- */

.fpa-empty {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--fp-space-sm);
  padding: var(--space-xl, 32px);
  border: 1px dashed var(--fp-border-strong);
  border-radius: var(--fp-radius-md);
  color: var(--fp-text-2);
}

.fpa-empty p { margin: 0; }

/* ---------- narrow ---------- */

@media (max-width: 640px) {
  .fpa { gap: var(--space-lg, 24px); }

  .fpa-header { flex-direction: column; }

  .fpa-search { max-width: none; flex-basis: 100%; }

  /* Rows become card-like: the exception drops under the name instead of
     riding the right edge. Same hierarchy, one column. */
  .fpa-row__head {
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
  }

  .fpa-row__name { white-space: normal; }

  .fpa-exception { white-space: normal; }

  .fpa-setup-row {
    grid-template-columns: minmax(0, 1fr);
    gap: var(--fp-space-sm);
  }

  .fpa-setup-row__action { justify-self: stretch; }
}
`;
