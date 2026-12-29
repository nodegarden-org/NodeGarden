import {
  CartesianGrid,
  Curve,
  type CurveProps,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Disclosure } from "../primitives/Disclosure";
import { ALL_DOTS_THROUGH, axisDomain, chartWindow, historyStats, historyTime, pointText, tickPrecision } from "./presentation";
import type { ConfiguredLimits, HistoryPoint, MeasurementHistory } from "./types";
import "./product.css";

type LimitLine = { value: number; label: string };

/** Leave room for the Y-axis on small displays. Long interval labels wrap. */
export function HistoryTooltip({ stamp, describe }: {
  stamp: (time: number) => string;
  describe: (point: HistoryPoint, id: string) => [string, string];
}) {
  return (
    <Tooltip
      labelFormatter={(t) => stamp(Number(t))}
      formatter={(_value, id, entry) => describe(entry.payload, String(id))}
      wrapperStyle={{ maxWidth: "calc(100% - 52px)" }}
      contentStyle={{
        whiteSpace: "normal",
        overflowWrap: "anywhere",
        background: "var(--bg-surface)",
        border: "var(--border-width) solid var(--border-strong)",
        borderRadius: "var(--radius-sm)",
        color: "var(--text-primary)",
      }}
    />
  );
}

/**
 * A break is a drawing instruction, never an extra timestamp in the data.
 * Dense series mark segment ends and isolated values in a single SVG path.
 * Interior dots would hide the solid/dashed distinction at this density.
 */
export function HistoryCurve({ samples, radius, points = [], ...props }: CurveProps & {
  samples: readonly HistoryPoint[];
  radius: number;
}) {
  const line = samples.some((point) => point.breakBefore)
    ? points.flatMap((point, i) => samples[i]?.breakBefore ? [{ x: null, y: null }, point] : [point])
    : points;
  return (
    <>
      <Curve {...props} points={line} />
      {samples.length > ALL_DOTS_THROUGH && (
        <path
          d={line.map(({ x, y }, i) => {
            if (x == null || y == null) return "";
            if (line[i - 1]?.y != null && line[i + 1]?.y != null) return "";
            return `M${x},${y}h0`;
          }).join("")}
          stroke={props.stroke} strokeWidth={radius * 2 + Number(props.strokeWidth)} strokeLinecap="round"
        />
      )}
    </>
  );
}

function limitLines(limits: ConfiguredLimits | undefined): LimitLine[] {
  if (!limits) return [];
  const lines: Array<LimitLine | null> = [
    limits.low !== undefined ? { value: limits.low, label: `Lower limit ${limits.low}` } : null,
    limits.high !== undefined ? { value: limits.high, label: `Upper limit ${limits.high}` } : null,
    limits.criticalLow !== undefined ? { value: limits.criticalLow, label: `Critical lower ${limits.criticalLow}` } : null,
    limits.criticalHigh !== undefined ? { value: limits.criticalHigh, label: `Critical upper ${limits.criticalHigh}` } : null,
  ];
  return lines.filter((line): line is LimitLine => line !== null);
}

/**
 * Expanded history (DS-C03, DS-C05). Uses the existing Recharts
 * dependency rather than a second chart stack. Real timestamps on a time
 * axis, gaps kept (`connectNulls={false}`), configured limits labelled,
 * and the same evidence as a keyboard-accessible table. Statistics
 * describe the supplied samples only.
 */
export function HistoryChart({
  name,
  unit,
  precision,
  history,
  limits,
  timeZone,
}: {
  name: string;
  unit: string;
  precision: number;
  history: MeasurementHistory;
  limits?: ConfiguredLimits;
  /** IANA zone for axis labels; the viewer's zone when omitted. */
  timeZone?: string;
}) {
  const stats = historyStats(history.points, history.resolution);
  if (!stats) {
    return <p className="ngds-helper">No interpreted history available.</p>;
  }
  const domain = chartWindow(history)!;
  const { tick, stamp } = historyTime(domain, timeZone, !!history.resolution);
  const intervals = history.resolution === "15m";
  const fmtValue = (v: number) => v.toFixed(precision);
  const unitText = unit ? ` ${unit}` : "";
  const lines = limitLines(limits);
  const values = history.points.flatMap((point) => point.v === null ? [] : [point.v]);
  const span = [...values, ...lines.map((line) => line.value)];
  const digits = history.resolution ? tickPrecision(span, precision) : precision;
  const axis = axisDomain(span, digits);
  const count = intervals
    ? `${stats.count} interval ${stats.count === 1 ? "mean" : "means"}${stats.samples ? ` · ${stats.samples} ${stats.samples === 1 ? "sample" : "samples"}` : ""}`
    : `${stats.count} ${stats.count === 1 ? "sample" : "samples"}`;
  const gap = history.resolution || history.points.some((p) => p.breakBefore)
    ? "Gaps in the readings are shown as breaks"
    : `${stats.gaps} missing ${stats.gaps === 1 ? "sample" : "samples"} shown as a gap`;
  const description = `${name}${unitText}, ${count} from ${stamp(domain[0])} to ${stamp(domain[1])}${stats.gaps ? `, ${gap}` : ""}.`;

  return (
    <div className="ngds-history">
      <figure className="ngds-chart" aria-label={description}>
        <ResponsiveContainer width="100%" height={220}>
          <LineChart data={[...history.points]} margin={{ top: 16, right: 16, bottom: 4, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--data-gridline)" strokeOpacity={0.35} />
            <XAxis
              dataKey="t"
              type="number"
              scale="time"
              domain={domain}
              tickFormatter={tick}
              stroke="var(--border-strong)"
              tick={{ fill: "var(--text-secondary)" }}
              minTickGap={24}
            />
            <YAxis
              domain={axis}
              allowDecimals={!history.resolution || digits > 0}
              tickCount={5}
              tickFormatter={(v: number) => v.toFixed(digits)}
              stroke="var(--border-strong)"
              tick={{ fill: "var(--text-secondary)" }}
              width={48}
            />
            {lines.map((line) => (
              <ReferenceLine
                key={line.label}
                y={line.value}
                stroke="var(--data-limit)"
                strokeDasharray="6 4"
                ifOverflow="extendDomain"
                label={{ value: line.label, position: "insideTopRight", fill: "var(--text-secondary)" }}
              />
            ))}
            <HistoryTooltip
              stamp={stamp}
              describe={(point) => [pointText(point, history, precision, unit, stamp), name]}
            />
            <Line
              type="linear"
              dataKey="v"
              stroke="var(--data-series-1)"
              strokeWidth={2.5}
              dot={history.points.length <= ALL_DOTS_THROUGH && { r: 3, fill: "var(--data-series-1)" }}
              shape={<HistoryCurve samples={history.points} radius={3} />}
              connectNulls={false}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </figure>
      <p className="ngds-helper">
        {history.label} · {intervals ? count : <>{stats.count} {stats.count === 1 ? "sample" : "samples"}</>}
        {stats.min !== undefined && <> · Min {fmtValue(stats.min)}{unitText}</>}
        {stats.max !== undefined && <> · Max {fmtValue(stats.max)}{unitText}</>}
        {lines.length > 0 && " · Dashed lines: configured limits"}
        {stats.gaps > 0 && ` · ${gap}`}
      </p>
      <Disclosure summary="Readings as a table" lazy={history.points.length > 200}>
        {() => <table className="ngds-table" style={{ overflowWrap: "anywhere" }}>
          <caption className="ngds-sr-only">{name} readings</caption>
          <thead>
            <tr><th scope="col">{intervals ? "Interval start" : "Time"}</th><th scope="col">{intervals ? "Interval" : "Value"}{unitText}</th></tr>
          </thead>
          <tbody>
            {history.points.map((point) => (
              <tr key={point.t}>
                <td>{stamp(point.t)}</td>
                <td>{pointText(point, history, precision, "", stamp)}</td>
              </tr>
            ))}
          </tbody>
        </table>}
      </Disclosure>
    </div>
  );
}
