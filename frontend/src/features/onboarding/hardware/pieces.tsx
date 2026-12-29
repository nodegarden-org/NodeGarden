import { SchematicArt } from "../../../design-system/product/SchematicArt";
import type { ArtKind } from "../../../design-system/product/types";
import { useId, type ReactNode } from "react";
import { ArrowDownToLine, Check, Droplets, FlaskConical, Gauge, Sprout, Sun, Thermometer, Waves, Zap } from "lucide-react";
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
    <fieldset className="sw-pickset" aria-describedby={clearable ? hintId : undefined} data-clearable={clearable || undefined}>
      <legend className={hideLegend ? "ngds-sr-only" : "sw-pickset__legend"}>{legend}</legend>
      <div className="sw-pickgrid" data-size={size}>
        {options.map((o) => (
          <label key={o.value} className="sw-pick" data-kind={o.icon ? "action" : undefined}>
            <input type="radio" className="sw-pick__input" name={name} value={o.value} checked={value === o.value} onChange={() => onChange(o.value)}
              onClick={clearable ? () => { if (value === o.value) onChange(""); } : undefined}
              // Space on the already selected radio activates nothing natively: clear it here (keyup, as activation).
              onKeyDown={clearable ? (e) => { if (e.key === " " && value === o.value) e.preventDefault(); } : undefined}
              onKeyUp={clearable ? (e) => { if (e.key === " " && value === o.value) { e.preventDefault(); onChange(""); } } : undefined} />
            <span className="sw-pick__art" aria-hidden="true">{o.icon ?? (o.art ? <SchematicArt art={o.art} decorative /> : null)}</span>
            <span className="sw-pick__label">{o.label}</span>
            {o.detail && <span className="sw-pick__detail">{o.detail}</span>}
            {!o.icon && <span className="sw-pick__radio" aria-hidden="true"><Check /></span>}
          </label>
        ))}
      </div>
      {clearable && <p id={hintId} className="ngds-sr-only">Optional. Choose the selected one again to clear it.</p>}
    </fieldset>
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
