/** P3 Review and P4 Node Detail share the same physical-device controls.
 * Displayed values can belong to a different revision than the editor. */
import type { ReactElement } from "react";
import { ChevronDown, Clock } from "lucide-react";
import { SelectField } from "../../src/design-system";
import { intervalLabel, intervalValue } from "../first/model/steps";
import { SENSOR_INTERVAL_DEFAULT, SENSOR_INTERVAL_PRESETS } from "../first/session";

type Sensor = { key: string; label: string };
type Values = Readonly<Record<string, number>>;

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
    <div className="ref-freq">
      {appliedIntervals ? appliedIntervals(uniform ? intervals[0] : null) : (
        <div className="ref-freq__now">
          <Clock aria-hidden="true" className="ref-freq__icon" />
          <div>
            <strong className="ref-freq__value" data-interval={uniform ? intervals[0] : "mixed"}>{uniform ? intervalValue(intervals[0]) : "Different per sensor"}</strong>
            <span className="ref-freq__label">{uniform ? `Reading interval${sensors.length > 1 ? " for every sensor" : ""}` : `From ${intervalLabel(Math.min(...intervals))} to ${intervalLabel(Math.max(...intervals))}`}</span>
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
        <details className="ref-freq__adjust">
          <summary>Adjust per sensor <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
          <div className="ref-freq__fields">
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
