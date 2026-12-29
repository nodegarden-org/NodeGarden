import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  XAxis,
  YAxis,
} from "recharts";
import { Clock, Cpu } from "lucide-react";
import { Disclosure } from "../primitives/Disclosure";
import { AssessmentStatus } from "./Assessment";
import { HistoryCurve, HistoryTooltip } from "./HistoryChart";
import {
  assessmentStyle,
  ALL_DOTS_THROUGH,
  axisDomain,
  axisLabel,
  chartWindow,
  compareLayout,
  disjointWindows,
  hasNumericHistory,
  historyTime,
  isCurrent,
  lastKnownOf,
  pointText,
  QUANTITY_OF,
  tickPrecision,
} from "./presentation";
import type { HistoryPoint, MeasurementPresentation } from "./types";
import "./product.css";

/** Series identity follows selection order, never assessment colour. */
const SERIES = [
  { stroke: "var(--data-series-1)", dash: undefined, line: "solid line" },
  { stroke: "var(--data-series-2)", dash: "6 4", line: "dashed line" },
] as const;

function samples(m: MeasurementPresentation): readonly HistoryPoint[] {
  return m.history?.points ?? [];
}

function values(m: MeasurementPresentation): number[] {
  return samples(m).map((p) => p.v).filter((v): v is number => Number.isFinite(v));
}

const PLAIN_SWATCH = "var(--border-strong)";

/**
 * Compact analysis header of a comparison: both channels side by side
 * where the board allows (wrapping below that), each with its own
 * identity and line pattern, value and unit, assessment, source and
 * freshness. Nothing is merged or ranked; a channel without numeric
 * history says that it is not drawn.
 */
export function CompareSummary({ first, second }: { first: MeasurementPresentation; second: MeasurementPresentation }) {
  return (
    <div className="ngds-compare__cards">
      {[first, second].map((m, index) => {
        const drawn = hasNumericHistory(m);
        const current = isCurrent(m.reading) && m.reading.status === "current";
        const lastKnown = lastKnownOf(m.reading);
        return (
          <section
            key={m.id}
            className="ngds-compare__slot"
            aria-label={m.name}
            data-series={index + 1}
            data-drawn={drawn}
            style={assessmentStyle(m.assessment.state)}
          >
            <p className="ngds-compare__name">
              {drawn && (
                <svg viewBox="0 0 32 8" aria-hidden="true" className="ngds-compare-legend__swatch">
                  <line x1="0" y1="4" x2="32" y2="4" stroke={SERIES[index].stroke} strokeWidth={2.5} strokeDasharray={SERIES[index].dash} />
                </svg>
              )}
              <span>{m.name}</span>
              {drawn
                ? <span className="ngds-sr-only">, {SERIES[index].line}</span>
                : <span className="ngds-helper">· no numeric history, not drawn</span>}
            </p>
            <p className="ngds-compare__value">
              {current && m.reading.status === "current" ? (
                <>
                  <span>{m.reading.display}</span>
                  {m.unit && <small>{m.unit}</small>}
                </>
              ) : (
                <>
                  <span aria-hidden="true">—</span>
                  <span className="ngds-sr-only">No current value</span>
                </>
              )}
            </p>
            {lastKnown && <p className="ngds-helper">Last known: {lastKnown}{m.unit ? ` ${m.unit}` : ""}</p>}
            <div className="ngds-compare__assessment">
              <AssessmentStatus assessment={m.assessment} />
              {m.assessment.state !== "ok" && <p className="ngds-helper">{m.assessment.reason}</p>}
            </div>
            <p className="ngds-compare__meta">
              <span><Cpu aria-hidden="true" /><span className="ngds-sr-only">Source: </span>{m.source}</span>
              <span><Clock aria-hidden="true" /><span className="ngds-sr-only">Freshness: </span>{m.freshness}</span>
            </p>
          </section>
        );
      })}
    </div>
  );
}

/**
 * Explicit comparison of two distinct channels (UX W06.1, DS-C05).
 *
 * - Same semantic quantity and unit: one shared Y-axis. Otherwise two
 *   labelled axes, EC left and pH right where both occur.
 * - One real time axis spanning both histories. Each series is drawn from
 *   its own samples at its own timestamps: nothing is aligned, resampled
 *   or interpolated, a null sample stays a gap, and a historical window
 *   stays where it was recorded.
 * - Series differ by line pattern and legend, not by status colour.
 * - A channel without numeric history (e.g. a low-water switch, or one
 *   waiting for its first reading) is named as not drawn; the other
 *   channel keeps its line and axis whichever was selected first.
 * - No statistic across the two series, no correlation, no conclusion.
 */
export function CompareChart({
  first,
  second,
  timeZone,
}: {
  first: MeasurementPresentation;
  second: MeasurementPresentation;
  timeZone?: string;
}) {
  const layout = compareLayout(first, second);
  const series = [first, second] as const;
  const domain = chartWindow(first.history, second.history);
  const detailed = series.some((m) => !!m.history?.resolution);
  const { tick, stamp } = historyTime(domain, timeZone, detailed);
  const identity = (m: MeasurementPresentation) => first.name === second.name ? `${m.name} · ${m.source}` : m.name;
  const sideOf = (m: MeasurementPresentation) => (layout.shared || m === layout.left ? "left" : "right");
  const leftValues = layout.shared ? [...values(first), ...values(second)] : values(layout.left);
  const rightValues = layout.shared ? [] : values(layout.right);
  const precision = Math.max(layout.left.precision, layout.shared ? layout.right.precision : 0);
  const leftDigits = detailed ? tickPrecision(leftValues, precision) : precision;
  const rightDigits = detailed ? tickPrecision(rightValues, layout.right.precision) : layout.right.precision;
  const leftDomain = axisDomain(leftValues, leftDigits);
  const rightDomain = axisDomain(rightValues, rightDigits);
  const missing = series.filter((m) => !hasNumericHistory(m));
  const disjoint = !missing.length && disjointWindows(samples(first), samples(second));
  // Count only the axes actually rendered. A compatible but absent series
  // does not share an axis, and two empty histories have none (§8.8 N2).
  const drawnAxes = Number(!!leftDomain) + Number(!!rightDomain);
  const shared = layout.shared && !missing.length;
  const single = drawnAxes === 1 && !shared ? series.find(hasNumericHistory) : undefined;
  const [a, b] = series.map((m) => m.quantity ?? QUANTITY_OF[m.kind]);
  const distinct = a !== "other" && b !== "other" && a !== b;

  const legend = series.map((m, i) => ({
    m,
    style: SERIES[i],
    drawn: hasNumericHistory(m),
    text: hasNumericHistory(m)
      ? `${identity(m)}: ${SERIES[i].line}, ${shared ? "shared axis" : `${sideOf(m)} axis`}`
      : `${identity(m)}: no numeric history, not drawn`,
  }));
  const axesText = drawnAxes === 0 ? ", no numeric history to compare"
    : shared
    ? `, one shared ${axisLabel(first)} axis`
    : single
      ? `, one ${axisLabel(single)} axis on the ${sideOf(single)}`
      : `, ${axisLabel(layout.left)} on the left axis and ${axisLabel(layout.right)} on the right axis`;
  const description = `Comparison of ${identity(first)} and ${identity(second)}`
    + axesText
    + (domain && drawnAxes ? `, ${stamp(domain[0])} to ${stamp(domain[1])}` : "")
    + (single ? `. ${missing.map(identity).join(" and ")} not drawn: no numeric history` : "")
    + (drawnAxes ? ". Each series uses its own timestamps; gaps are kept." : ".");

  function table() {
    // A lookup per channel, built once. Never align by index or forward-fill.
    const [a, b] = series.map((m) => new Map(samples(m).map((point) => [point.t, point])));
    const times = [...new Set([...a.keys(), ...b.keys()])].sort((x, y) => x - y);
    const cell = (m: MeasurementPresentation, point?: HistoryPoint) =>
      point && m.history ? pointText(point, m.history, m.precision, m.unit, stamp) : "—";
    return (
      <>
        <p className="ngds-helper">{detailed
          ? "Times identify individual readings or the start of a mean interval. “—” means there is no entry at that time."
          : "“No sample” is a recorded gap; “—” means the channel has no sample at that time."}</p>
        <table className="ngds-table" style={{ overflowWrap: "anywhere" }}>
          <caption className="ngds-sr-only">{identity(first)} and {identity(second)} readings by timestamp</caption>
          <thead>
            <tr><th scope="col">Time</th><th scope="col">{identity(first)}</th><th scope="col">{identity(second)}</th></tr>
          </thead>
          <tbody>
            {times.map((t) => (
              <tr key={t}><td>{stamp(t)}</td><td>{cell(first, a.get(t))}</td><td>{cell(second, b.get(t))}</td></tr>
            ))}
          </tbody>
        </table>
      </>
    );
  }

  return (
    <div className="ngds-history ngds-compare-chart" data-axes={shared ? "shared" : single ? "single" : drawnAxes ? "separate" : "none"} data-y-axes={drawnAxes}>
      {domain && (leftDomain || rightDomain) ? (
        <figure className="ngds-chart" aria-label={description}>
          <ResponsiveContainer width="100%" height={260}>
            <LineChart margin={{ top: 16, right: rightDomain ? 0 : 16, bottom: 4, left: leftDomain ? 0 : 16 }}>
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
              {leftDomain && (
                <YAxis
                  yAxisId="left"
                  orientation="left"
                  domain={leftDomain}
                  allowDecimals={!detailed || leftDigits > 0}
                  tickCount={5}
                  tickFormatter={(v: number) => v.toFixed(leftDigits)}
                  stroke="var(--border-strong)"
                  tick={{ fill: "var(--text-secondary)" }}
                  width={52}
                  label={{ value: axisLabel(layout.left), angle: -90, position: "insideLeft", fill: "var(--text-secondary)" }}
                />
              )}
              {rightDomain && (
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  domain={rightDomain}
                  allowDecimals={!detailed || rightDigits > 0}
                  tickCount={5}
                  tickFormatter={(v: number) => v.toFixed(rightDigits)}
                  stroke="var(--border-strong)"
                  tick={{ fill: "var(--text-secondary)" }}
                  width={52}
                  label={{ value: axisLabel(layout.right), angle: 90, position: "insideRight", fill: "var(--text-secondary)" }}
                />
              )}
              {detailed && (
                <HistoryTooltip
                  stamp={stamp}
                  describe={(point, id) => {
                    const m = id === first.id ? first : second;
                    return [pointText(point, m.history!, m.precision, m.unit, stamp), identity(m)];
                  }}
                />
              )}
              {legend.filter(({ drawn }) => drawn).map(({ m, style }) => (
                <Line
                  key={m.id}
                  data={[...samples(m)]}
                  yAxisId={sideOf(m)}
                  type="linear"
                  dataKey="v"
                  name={m.id}
                  stroke={style.stroke}
                  strokeDasharray={style.dash}
                  strokeWidth={2.5}
                  dot={samples(m).length <= ALL_DOTS_THROUGH && { r: 2.5, fill: style.stroke }}
                  shape={<HistoryCurve samples={samples(m)} radius={2.5} />}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </figure>
      ) : (
        <p className="ngds-helper" role="status" aria-label={description}>No interpreted history to compare.</p>
      )}
      <ul className="ngds-compare-legend" aria-label="Series">
        {legend.map(({ m, style, drawn, text }) => (
          <li key={m.id} data-drawn={drawn}>
            <svg viewBox="0 0 32 8" aria-hidden="true" className="ngds-compare-legend__swatch">
              {drawn
                ? <line x1="0" y1="4" x2="32" y2="4" stroke={style.stroke} strokeWidth={2.5} strokeDasharray={style.dash} />
                : <line x1="12" y1="4" x2="20" y2="4" stroke={PLAIN_SWATCH} strokeWidth={1.5} />}
            </svg>
            <span>{text}</span>
          </li>
        ))}
      </ul>
      <p className="ngds-helper">
        {!drawnAxes
          ? distinct ? "Different quantities: neither channel has numeric history here." : "Neither channel has numeric history."
          : shared
          ? "Same quantity and unit: one shared axis."
          : single
            ? `${distinct ? "Different quantities:" : "Here"} only ${identity(single)} has numeric history, so one axis is shown, labelled with its unit.`
            : distinct ? "Different quantities: separate axes, each labelled with its unit."
            : "Separate axes, each labelled with its quantity or unit."}
        {" "}Shown side by side for reading only; no correlation or cause is implied.
        {missing.map((m) => ` ${identity(m)} has no numeric history here, so it is not drawn.`).join("")}
        {disjoint && " The two histories do not overlap in time; the time axis spans both windows."}
      </p>
      <Disclosure summary="Both channels as a table" lazy={samples(first).length + samples(second).length > 200}>
        {table}
      </Disclosure>
    </div>
  );
}
