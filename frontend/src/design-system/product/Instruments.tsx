import { useId } from "react";
import { sparklineSegments } from "./presentation";
import type { MeasurementHistory } from "./types";
import "./product.css";

const SPARK_W = 180;
const SPARK_H = 48;

/**
 * History glyph for a card. Gaps stay gaps, a lone sample is a point, and
 * the latest sample is marked. It is a glyph, not a chart: the Expanded
 * presentation carries axes, limits and the textual evidence.
 */
export function Sparkline({ points, start, end, description }: Pick<MeasurementHistory, "points" | "start" | "end"> & { description: string }) {
  const segments = sparklineSegments(points, SPARK_W, SPARK_H, 3, start, end);
  if (segments.length === 0) return null;
  const last = segments[segments.length - 1][segments[segments.length - 1].length - 1];
  return (
    <svg
      className="ngds-spark"
      viewBox={`0 0 ${SPARK_W} ${SPARK_H}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={description}
    >
      {segments.filter((s) => s.length > 1).map((segment, index) => (
        <path
          key={`a${index}`}
          className="ngds-spark__area"
          d={`M${segment[0][0]} ${SPARK_H} ${segment.map(([x, y]) => `L${x} ${y}`).join(" ")} L${segment[segment.length - 1][0]} ${SPARK_H}Z`}
        />
      ))}
      {segments.map((segment, index) => (
        segment.length > 1
          ? <path key={`l${index}`} className="ngds-spark__line" d={segment.map(([x, y], i) => `${i ? "L" : "M"}${x} ${y}`).join(" ")} />
          : index < segments.length - 1 && <circle key={`p${index}`} className="ngds-spark__point" cx={segment[0][0]} cy={segment[0][1]} r={2} />
      ))}
      <circle className="ngds-spark__point" cx={last[0]} cy={last[1]} r={2.3} />
    </svg>
  );
}

/**
 * Position of a current value against the user's configured range. Both
 * limits are labelled; the band is the configured range, not an ideal.
 */
export function RangeInstrument({
  value,
  low,
  high,
  unit,
  display,
}: {
  value: number;
  low: number;
  high: number;
  unit: string;
  display: string;
}) {
  let lo = Math.min(value, low);
  let hi = Math.max(value, high);
  const pad = (hi - lo) * 0.15;
  lo -= pad;
  hi += pad;
  const x = (n: number) => Math.round((8 + ((n - lo) / (hi - lo)) * 104) * 100) / 100;
  const unitText = unit ? ` ${unit}` : "";
  return (
    <div className="ngds-instrument">
      <svg viewBox="0 0 120 34" role="img" aria-label={`Configured range ${low} to ${high}${unitText}; measured ${value}${unitText}`}>
        <rect className="ngds-instrument__track" x={8} y={13} width={104} height={8} rx={4} />
        <rect className="ngds-instrument__band" x={x(low)} y={13} width={x(high) - x(low)} height={8} />
        <path className="ngds-instrument__bound" d={`M${x(low)} 10V24 M${x(high)} 10V24`} />
        <path className="ngds-instrument__marker" d={`M${x(value)} 5V29`} />
        <circle className="ngds-instrument__dot" cx={x(value)} cy={5} r={3} />
      </svg>
      <span className="ngds-instrument__label">{display}{unitText}<br />Configured range</span>
    </div>
  );
}

/** Bounded 0–100 % fill, valid only for relative humidity (DS-C03). */
export function HumidityInstrument({ percent }: { percent: number }) {
  const clipId = useId();
  const drop = "M45 5C35 20 24 31 24 42a21 21 0 0 0 42 0C66 31 55 20 45 5Z";
  return (
    <div className="ngds-instrument">
      <svg viewBox="0 0 90 60" role="img" aria-label={`Relative humidity ${percent} percent of 100 percent`}>
        <defs>
          <clipPath id={clipId}><path d={drop} /></clipPath>
        </defs>
        <path className="ngds-instrument__drop" d={drop} transform="translate(0 -3) scale(1 .92)" />
        <g transform="translate(0 -3) scale(1 .92)" clipPath={`url(#${clipId})`}>
          <rect className="ngds-instrument__fill" x={22} y={63 - (percent * 58) / 100} width={46} height={58} />
        </g>
      </svg>
      <span className="ngds-instrument__label">Relative humidity</span>
    </div>
  );
}
