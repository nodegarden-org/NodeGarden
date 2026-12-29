import type { ReactNode, ReactElement } from "react";
import { Thermometer, Droplets, Waves, FlaskConical, Zap, Sun, Gauge, ArrowDownToLine, Sprout, ChevronDown, Clock } from "lucide-react";
import { SelectField } from "../../design-system/primitives/Field";
import { Button } from "../../design-system/primitives/Button";
import type { TechnicalFact } from "../../design-system/product/types";

export const SENSOR_INTERVAL_DEFAULT = 30;
import { intervalLabel, intervalValue, SENSOR_INTERVAL_PRESETS } from "./configurationModel";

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

type Sensor = { key: string; label: string };
type Values = Record<string, number>;

export function ReadingFrequency({ sensors, values, editor, appliedIntervals }: {
  sensors: readonly Sensor[];
  values: Values;
  editor?: { draft: Values; set: (next: Values) => void; options?: readonly number[] };
  /** Node Detail renders a compact applied row or, for mixed values, device rows. */
  appliedIntervals?: (seconds: number | null) => ReactElement;
}) {
  const applied = !!appliedIntervals;
  const intervals = sensors.map((s) => values[s.key]);
  const uniform = new Set(intervals).size === 1;
  const draft = editor?.draft ?? values;
  const common = new Set(sensors.map((s) => draft[s.key])).size === 1;
  const options = (editor?.options ?? SENSOR_INTERVAL_PRESETS).map((v) => ({
    value: String(v), label: `${intervalLabel(v)}${v === SENSOR_INTERVAL_DEFAULT ? " (default)" : ""}`,
  }));
  return (
    <div className="nc-freq">
      {appliedIntervals ? appliedIntervals(uniform ? intervals[0] : null) : (
        <div className="nc-freq__now">
          <Clock aria-hidden="true" className="nc-freq__icon" />
          <div>
            <strong className="nc-freq__value" data-interval={uniform ? intervals[0] : "mixed"}>{uniform ? intervalValue(intervals[0]) : "Different per sensor"}</strong>
            <span className="nc-freq__label">{uniform ? `Reading interval${sensors.length > 1 ? " for every sensor" : ""}` : `From ${intervalLabel(Math.min(...intervals))} to ${intervalLabel(Math.max(...intervals))}`}</span>
          </div>
        </div>
      )}
      {applied && editor && (
        <SelectField label={sensors.length > 1 ? "All sensors" : sensors[0].label}
          value={common ? String(draft[sensors[0].key]) : ""}
          options={common ? options : [{ value: "", label: "Different per sensor", disabled: true }, ...options]}
          onChange={(e) => editor.set(Object.fromEntries(sensors.map((s) => [s.key, Number(e.target.value)])))} />
      )}
      {editor && (!applied || sensors.length > 1) && (
        <details className="nc-freq__adjust">
          <summary>Adjust per sensor <ChevronDown aria-hidden="true" className="nc-more__chev" /></summary>
          <div className="nc-freq__fields">
            {sensors.map((s) => (
              <SelectField key={s.key} label={s.label} value={String(draft[s.key])}
                onChange={(e) => editor.set({ ...draft, [s.key]: Number(e.target.value) })} options={options} />
            ))}
            <p className="ngds-helper">One physical sensor has one interval for everything it measures. How often it reads doesn't change the wiring.</p>
          </div>
        </details>
      )}
    </div>
  );
}

export function Rows({ rows }: { rows: readonly TechnicalFact[] }) {
  return <dl className="nc-nc__rows">{rows.map(({ label, value, mono }) => (
    <div key={label}><dt>{label}</dt><dd>{mono ? <code>{value}</code> : value}</dd></div>
  ))}</dl>;
}

export function IntervalRow({ label, seconds }: { label: string; seconds: number }) {
  return <dl className="nc-nc__rows nc-nc__interval">
    <div><dt>{label}</dt><dd data-interval={seconds}>{intervalValue(seconds)}</dd></div>
  </dl>;
}

export function Actions({ cancel, disabled, busy }: { cancel: () => void; disabled: boolean; busy?: boolean }) {
  return <div className="nc-nc__buttons">
    <Button onClick={cancel} disabled={busy}>Cancel</Button>
    <Button variant="primary" type="submit" disabled={disabled}>Save</Button>
  </div>;
}
