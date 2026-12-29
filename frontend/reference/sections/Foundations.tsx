import { useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { Button, useDsEnvironment, type DsTheme } from "../../src/design-system";

const ROLE_GROUPS: Array<{ title: string; note: string; roles: Array<[string, string]> }> = [
  {
    title: "Surfaces, borders and text",
    note: "Structural borders are decorative; control borders carry the functional boundary.",
    roles: [
      ["Canvas", "--bg-app"], ["Surface", "--bg-surface"], ["Soft surface", "--bg-surface-soft"],
      ["Structural border", "--border-subtle"], ["Control border", "--border-strong"],
      ["Primary text", "--text-primary"], ["Secondary text", "--text-secondary"], ["Muted text", "--text-muted"],
    ],
  },
  {
    title: "Brand",
    note: "Identity only. Brand green is not a status and not automatically a button fill.",
    roles: [["Botanical brand accent", "--brand-garden"], ["Technical brand identity", "--brand-node"]],
  },
  {
    title: "Action",
    note: "One dominant primary action per task; destructive uses its own role.",
    roles: [["Primary action", "--action-bg"], ["Primary hover", "--action-hover"], ["Action text", "--action-text"], ["Destructive", "--danger-fill"], ["Destructive text", "--danger-on"]],
  },
  {
    title: "Selection and focus",
    note: "Selected is an interaction state, never a health verdict.",
    roles: [["Selection indicator", "--selection-indicator"], ["Selection fill", "--selection-bg"], ["Focus", "--focus-color"]],
  },
  {
    title: "Assessment (KISS)",
    note: "Four states, always with text and shape. Not assessed is not technical offline.",
    roles: [["No action needed", "--assessment-ok"], ["Needs attention", "--assessment-attention"], ["Critical", "--assessment-critical"], ["Not assessed", "--assessment-not-assessed"]],
  },
  {
    title: "Information and data",
    note: "Information is a process role, not a fifth assessment. Series colour is independent of status.",
    roles: [["Information", "--info"], ["Data series", "--data-series-1"], ["Limit line", "--data-limit"], ["Configured band", "--data-band"]],
  },
];

const TYPE_ROLES: Array<[string, string, string]> = [
  ["Page title · 28/36 · 700", "--font-page", "Terrace Garden"],
  ["Section title · 18/26 · 650", "--font-section", "Measurements"],
  ["Card title · 15/22 · 650", "--font-card", "Reservoir Node"],
  ["Metric · 32/38 · 700", "--font-metric", "6.84"],
  ["Instrument metric · 36/42 · 700", "--font-metric-standard", "21.8"],
  ["Compact metric · 29/36 · 700", "--font-metric-compact", "1.42"],
  ["Body · 14/22 · 400", "--font-body", "Explore the readings from your garden."],
  ["Helper · 12/17 · 500", "--font-helper", "Last reading 12 seconds ago"],
];

function toHex(rgb: string): string {
  const match = rgb.match(/[\d.]+/g);
  if (!match || match.length < 3) return rgb;
  const [r, g, b] = match.slice(0, 3).map((n) => Math.round(Number(n) <= 1 && rgb.startsWith("color(") ? Number(n) * 255 : Number(n)));
  return `#${[r, g, b].map((n) => n.toString(16).padStart(2, "0")).join("").toUpperCase()}`;
}

function Swatch({ name, token, theme }: { name: string; token: string; theme: DsTheme }) {
  const ref = useRef<HTMLDivElement>(null);
  const [value, setValue] = useState("");
  useLayoutEffect(() => {
    if (ref.current) setValue(toHex(getComputedStyle(ref.current).backgroundColor));
  }, [theme, token]);
  return (
    <div className="gallery-swatch">
      <div ref={ref} className="gallery-swatch__chip" style={{ "--swatch": `var(${token})` } as CSSProperties} />
      <strong className="gallery-swatch__name">{name}</strong>
      <code className="gallery-swatch__token">{token}</code>
      <span className="gallery-swatch__value">{value}</span>
    </div>
  );
}

export function FoundationsSection({ theme }: { theme: DsTheme }) {
  const { reducedMotion } = useDsEnvironment();
  const [moved, setMoved] = useState(false);
  return (
    <section className="gallery-section" id="foundations" aria-labelledby="foundations-title">
      <div className="gallery-section__head">
        <span className="ngds-eyebrow">DS-F01–F04 · DS-A01</span>
        <h2 id="foundations-title" className="gallery-section__title">Foundations</h2>
        <p className="ngds-helper">Values resolve from <code>src/design-system/tokens.css</code>, the single v2 token source.</p>
      </div>

      <div className="gallery-grid gallery-grid--wide">
        {ROLE_GROUPS.map((group) => (
          <article key={group.title} className="ngds-panel">
            <h3 className="ngds-panel__title">{group.title}</h3>
            <div className="gallery-swatches">
              {group.roles.map(([name, token]) => <Swatch key={token} name={name} token={token} theme={theme} />)}
            </div>
            <p className="ngds-helper">{group.note}</p>
          </article>
        ))}
      </div>

      <div className="gallery-grid">
        <article className="ngds-panel">
          <h3 className="ngds-panel__title">Type roles · Inter Variable</h3>
          {TYPE_ROLES.map(([label, token, sample]) => (
            <div key={token} className="gallery-type">
              <span className="ngds-eyebrow">{label}</span>
              <span className="gallery-type__sample" style={{ font: `var(${token})` }}>{sample}</span>
            </div>
          ))}
        </article>
        <article className="ngds-panel">
          <h3 className="ngds-panel__title">Spacing · 4-based, rhythm 8</h3>
          {["2xs", "xs", "sm", "md", "lg", "xl", "2xl", "3xl"].map((step) => (
            <div key={step} className="gallery-space">
              <code>--space-{step}</code>
              <span className="gallery-space__bar" style={{ width: `var(--space-${step})` }} />
            </div>
          ))}
          <h3 className="ngds-panel__title">Radius</h3>
          <div className="gallery-radii">
            {["xs", "sm", "md", "lg", "full"].map((step) => (
              <div key={step} className="gallery-radius">
                <span className="gallery-radius__sample" style={{ borderRadius: `var(--radius-${step})` }} />
                <code>{step}</code>
              </div>
            ))}
          </div>
        </article>
        <article className="ngds-panel">
          <h3 className="ngds-panel__title">Elevation and motion</h3>
          <div className="gallery-floating">
            <strong>Floating layer</strong>
            <p className="ngds-helper">Overlays, docks and capsules only. Resting cards have no shadow.</p>
          </div>
          <p className="ngds-helper">
            UI timing 90 / 160 / 240 / 400 ms; event role <code>--motion-circuit</code> 1100 ms (candidate, reserved for
            Living Circuit in P2). Reduced motion: <strong>{reducedMotion ? "on — no travel" : "off"}</strong>.
          </p>
          <div className="gallery-motion" data-moved={moved}>
            <span className="gallery-motion__dot" />
          </div>
          <Button onClick={() => setMoved((value) => !value)}>Play base transition</Button>
        </article>
      </div>
    </section>
  );
}
