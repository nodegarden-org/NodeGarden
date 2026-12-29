/**
 * Pure presentation rules of the product components. They choose how
 * supplied facts are shown; none of them derives an assessment.
 */
import type { CSSProperties } from "react";
import type {
  AssessmentState,
  HistoryPoint,
  MeasurementHistory,
  MeasurementKind,
  MeasurementPresentation,
  MeasurementReading,
  WelcomeTone,
} from "./types";

export const ASSESSMENT_LABEL: Record<AssessmentState, string> = {
  ok: "No action needed",
  attention: "Needs attention",
  critical: "Critical",
  not_assessed: "Not assessed",
};

/** CSS role per state; assessment never reuses brand or selection roles. */
export const ASSESSMENT_COLOR: Record<AssessmentState, string> = {
  ok: "var(--assessment-ok)",
  attention: "var(--assessment-attention)",
  critical: "var(--assessment-critical)",
  not_assessed: "var(--assessment-not-assessed)",
};

/** Sets `--assessment-color` for a subtree from a supplied state. */
export function assessmentStyle(state: AssessmentState): CSSProperties {
  return { "--assessment-color": ASSESSMENT_COLOR[state] } as CSSProperties;
}

export type DensityPreference = "auto" | "standard" | "compact";
export type CardDensity = "standard" | "compact";
export type TreatmentPreference = "auto" | "instrument" | "trend" | "context";
export type Treatment = Exclude<TreatmentPreference, "auto">;

/**
 * Board density. The automatic rule is the accepted specimen's (compact
 * above four cards); the exact threshold and persistence remain OPEN
 * (DS-C01, UX O03), so this is a replaceable candidate.
 */
export const AUTO_COMPACT_ABOVE = 4;

export function resolveDensity(preference: DensityPreference, count: number): CardDensity {
  if (preference !== "auto") return preference;
  return count > AUTO_COMPACT_ABOVE ? "compact" : "standard";
}

/**
 * DS-C01: Compact is uniform and efficient (value + side-by-side trend);
 * Standard is specialised where meaningful (measurement-specific
 * instrument + trend). A reviewer may force a treatment in the gallery.
 */
export function resolveTreatment(preference: TreatmentPreference, density: CardDensity): Treatment {
  if (preference !== "auto") return preference;
  return density === "compact" ? "instrument" : "context";
}

export type Encoding =
  | { type: "humidity"; percent: number }
  | { type: "range"; value: number; low: number; high: number }
  | { type: "none" };

/**
 * Which measurement-specific instrument the data justifies (DS-C03).
 *
 * - Relative humidity in % may use a bounded 0–100 fill.
 * - A range bar only with both configured limits and a current value;
 *   the specimen omits it for a critical reading, whose emphasis is the
 *   reason.
 * - Everything else is a plain value with history. A low-water switch,
 *   pH or EC never get a fictitious scale.
 */
export function encodingFor(measurement: MeasurementPresentation): Encoding {
  const { reading, limits, kind, unit, assessment } = measurement;
  if (reading.status !== "current" || reading.value === undefined) return { type: "none" };
  const value = reading.value;
  if (!Number.isFinite(value)) return { type: "none" };
  if (kind === "relative_humidity" && (unit === "%" || unit === "%RH") && value >= 0 && value <= 100) {
    return { type: "humidity", percent: value };
  }
  if (
    assessment.state !== "critical"
    && limits?.low !== undefined
    && limits.high !== undefined
    && limits.low < limits.high
  ) {
    return { type: "range", value, low: limits.low, high: limits.high };
  }
  return { type: "none" };
}

export function isCurrent(reading: MeasurementReading): boolean {
  return reading.status === "current";
}

export function lastKnownOf(reading: MeasurementReading): string | undefined {
  return reading.status === "overdue" || reading.status === "unavailable"
    ? reading.lastKnown?.display
    : undefined;
}

export type HistoryStats = { count: number; min?: number; max?: number; gaps: number; samples?: number };

/** An interval mean is never evidence of its minimum, maximum or sample count. */
export function historyStats(points: readonly HistoryPoint[], resolution?: MeasurementHistory["resolution"]): HistoryStats | undefined {
  let count = 0, gaps = 0, samples = 0;
  let min = Infinity, max = -Infinity;
  const intervals = resolution === "15m";
  for (const point of points) {
    if (point.v === null || !Number.isFinite(point.v)) {
      gaps++;
      continue;
    }
    if (point.breakBefore) gaps++;
    count++;
    min = Math.min(min, intervals ? point.min ?? NaN : point.v);
    max = Math.max(max, intervals ? point.max ?? NaN : point.v);
    if (intervals) samples += point.count ?? NaN;
  }
  if (!count) return;
  const stats: HistoryStats = { count, gaps };
  if (Number.isFinite(min)) stats.min = min;
  if (Number.isFinite(max)) stats.max = max;
  if (intervals && Number.isSafeInteger(samples) && samples > 0) stats.samples = samples;
  return stats;
}

export function hasSamples(points: readonly HistoryPoint[] | undefined): boolean {
  return !!points && points.some((point) => Number.isFinite(point.v));
}

/**
 * Sparkline geometry in a fixed view box. Each run of samples becomes its
 * own segment; a null never joins its neighbours (DS-C03: no
 * interpolation of missing samples).
 */
export function sparklineSegments(
  points: readonly HistoryPoint[],
  width: number,
  height: number,
  inset = 3,
  start = points[0]?.t,
  end = points.at(-1)?.t ?? start,
): Array<Array<[number, number]>> {
  const values = points.map((p) => p.v).filter((v): v is number => Number.isFinite(v));
  if (values.length === 0 || points.length === 0) return [];
  let min = Math.min(...values);
  let max = Math.max(...values);
  const pad = Math.max((max - min) * 0.12, 0.01);
  min -= pad;
  max += pad;
  const x = (t: number) => end > start ? inset + (t - start) / (end - start) * (width - inset * 2) : width / 2;
  const y = (v: number) => inset + ((max - v) / (max - min)) * (height - inset * 2);
  const segments: Array<Array<[number, number]>> = [];
  let current: Array<[number, number]> = [];
  for (const point of points) {
    if (point.breakBefore || !Number.isFinite(point.v)) {
      if (current.length) segments.push(current);
      current = [];
    }
    if (point.v !== null && Number.isFinite(point.v)) current.push([round(x(point.t)), round(y(point.v))]);
  }
  if (current.length) segments.push(current);
  return segments;
}

function round(n: number): number {
  return Math.round(n * 100) / 100;
}

/* ---------------- Quantities, filters and Compare (P2) ---------------- */

/**
 * Semantic quantity of a channel kind. Temperatures of air, water and soil
 * are one quantity (same unit, comparable on one axis); pH and EC are not
 * interchangeable with anything else.
 */
export const QUANTITY_OF: Record<MeasurementKind, string> = {
  air_temperature: "temperature",
  water_temperature: "temperature",
  soil_temperature: "temperature",
  relative_humidity: "humidity",
  ph: "ph",
  ec: "ec",
  water_level_switch: "water_level",
  soil_moisture: "soil_moisture",
  generic: "other",
};

export const QUANTITY_LABEL: Record<string, string> = {
  temperature: "Temperature",
  humidity: "Humidity",
  ph: "pH",
  ec: "EC",
  water_level: "Water level",
  soil_moisture: "Soil moisture",
  pressure: "Pressure",
  illuminance: "Illuminance",
  other: "Other",
};

/** Same semantic quantity AND same unit: the only case for a shared axis. */
export function sameQuantity(a: MeasurementPresentation, b: MeasurementPresentation): boolean {
  const quantity = a.quantity ?? QUANTITY_OF[a.kind];
  return !!quantity && quantity !== "other" && quantity === (b.quantity ?? QUANTITY_OF[b.kind])
    && a.unit === b.unit && (quantity === "ph" || a.unit !== "");
}

/** True when the channel has at least one numeric sample to draw. */
export function hasNumericHistory(m: MeasurementPresentation): boolean {
  return hasSamples(m.history?.points);
}

/** Axis label: the unit, or the quantity name for dimensionless values. */
export function axisLabel(m: MeasurementPresentation): string {
  const quantity = QUANTITY_LABEL[m.quantity ?? QUANTITY_OF[m.kind]];
  return m.unit && m.unit !== quantity ? `${quantity} (${m.unit})` : quantity;
}

export type CompareLayout = {
  shared: boolean;
  /** Channel on the left axis; with a shared axis, the first selection. */
  left: MeasurementPresentation;
  right: MeasurementPresentation;
};

/**
 * Axis placement of an explicit two-channel comparison (UX W06.1, DS-C05):
 * the same semantic quantity shares one Y-axis; different quantities get
 * separate labelled axes, EC on the left and pH on the right where both
 * occur, otherwise the first selection on the left. Series identity is
 * independent of the side: it follows the selection order.
 */
export function compareLayout(first: MeasurementPresentation, second: MeasurementPresentation): CompareLayout {
  if (sameQuantity(first, second)) return { shared: true, left: first, right: second };
  if (first.kind === "ph" && second.kind === "ec") return { shared: false, left: second, right: first };
  return { shared: false, left: first, right: second };
}

/** Keep room for the unit label on fixed-width axes (e.g. EC in µS/cm).
 * Only the ticks use this precision. Readings retain their own precision. */
export function tickPrecision(values: readonly number[], precision: number) {
  const largest = values.reduce((n, v) => Math.max(n, Math.abs(v)), 0);
  return largest >= 100 ? 0 : largest >= 10 ? Math.min(1, precision) : precision;
}

/** Above this density, dots would obscure the line pattern on a phone. */
export const ALL_DOTS_THROUGH = 40;

/**
 * Value axis of supplied samples (and optional extra values such as
 * limits), padded and rounded to the channel's precision. Nothing is
 * extrapolated beyond the samples except the padding.
 */
export function axisDomain(values: readonly number[], precision: number): [number, number] | undefined {
  let lo = Infinity, hi = -Infinity;
  for (const value of values) {
    if (!Number.isFinite(value)) continue;
    lo = Math.min(lo, value);
    hi = Math.max(hi, value);
  }
  if (lo > hi) return;
  const pad = Math.max((hi - lo) * 0.12, 10 ** -precision);
  const step = 10 ** -Math.max(precision - 1, 0);
  return [Math.floor((lo - pad) / step) * step, Math.ceil((hi + pad) / step) * step];
}

/** Real time domain spanning both histories; no shared window is invented. */
export function timeDomain(...histories: ReadonlyArray<readonly HistoryPoint[] | undefined>): [number, number] | undefined {
  let start = Infinity, end = -Infinity;
  for (const points of histories) {
    for (const point of points ?? []) {
      start = Math.min(start, point.t);
      end = Math.max(end, point.t);
    }
  }
  if (start <= end) return [start, end];
}

/** Keep the selected window even when it has gaps at either edge. */
export function chartWindow(...histories: Array<MeasurementHistory | undefined>): [number, number] | undefined {
  let start = Infinity, end = -Infinity;
  for (const history of histories) {
    if (!history?.points.length) continue;
    // All-time queries start at the Unix epoch. Start the chart with the
    // first record in that case, keeping both channels on the same scale.
    start = Math.min(start, history.start || history.points[0].t);
    end = Math.max(end, history.end ?? history.points[history.points.length - 1].t);
  }
  if (start <= end) return [start, end];
}

/** Short ticks, precise evidence. UTC offsets distinguish repeated local hours. */
export function historyTime(domain: [number, number] | undefined, timeZone?: string, precise = false) {
  const date = new Intl.DateTimeFormat("en-GB", { timeZone });
  const multipleDays = domain && date.format(domain[0]) !== date.format(domain[1]);
  const tick = new Intl.DateTimeFormat("en-GB", {
    timeZone, hour: "2-digit", minute: "2-digit",
    ...(multipleDays && { day: "2-digit", month: "2-digit" }),
  });
  if (!multipleDays && !precise) return { tick: tick.format, stamp: tick.format };
  const options: Intl.DateTimeFormatOptions = {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "shortOffset",
  };
  const full = new Intl.DateTimeFormat("en-GB", options);
  const millis = new Intl.DateTimeFormat("en-GB", { ...options, fractionalSecondDigits: 3 });
  return { tick: tick.format, stamp: (t: number) => (t % 1000 ? millis : full).format(t) };
}

/** Same evidence in the tooltip and table, including clipped intervals. */
export function pointText(point: HistoryPoint, history: MeasurementHistory, precision: number, unit: string, stamp: (t: number) => string) {
  const gap = point.breakBefore ? "After gap · " : "";
  if (point.v === null || !Number.isFinite(point.v)) return history.resolution ? "No interpreted value" : "No sample";
  const value = (v: number) => v.toFixed(precision) + (unit ? ` ${unit}` : "");
  if (history.resolution !== "15m") return gap + value(point.v);
  const stats = [
    `${gap}Mean ${value(point.v)}${point.until === undefined ? "" : ` until ${stamp(point.until)}`}`,
    Number.isFinite(point.min) && `Min ${value(point.min!)}`,
    Number.isFinite(point.max) && `Max ${value(point.max!)}`,
    point.count !== undefined && `${point.count} ${point.count === 1 ? "sample" : "samples"}`,
    point.fromRaw && "From individual readings",
  ];
  return stats.filter(Boolean).join(" · ");
}

/** True when both histories have samples and their windows do not overlap. */
export function disjointWindows(a?: readonly HistoryPoint[], b?: readonly HistoryPoint[]): boolean {
  if (!a?.length || !b?.length) return false;
  const [a0, a1] = [a[0].t, a[a.length - 1].t];
  const [b0, b1] = [b[0].t, b[b.length - 1].t];
  return a1 < b0 || b1 < a0;
}

/* ---------------- Living Welcome (UX W01.1–2, DS-L03) ---------------- */

/** Headline per supplied tone: warm when calm, direct when it matters. */
export const WELCOME_HEADLINE: Record<WelcomeTone, string> = {
  calm: "Looking good.",
  attention: "A little attention.",
  critical: "Your garden needs you.",
  waiting: "Just getting started.",
  unknown: "Out of touch.",
  monitoring: "Monitoring your garden.",
  unavailable: "Current assessment unavailable",
};

const SHOWCASE_PRIORITY: Record<AssessmentState, number> = {
  critical: 0,
  attention: 1,
  not_assessed: 2,
  ok: 2,
};

/**
 * Showcase order (UX W01.2): critical, then needs attention, then the
 * others; ties keep the supplied order (stable). It orders the supplied
 * judgments; it does not make one.
 */
export function showcaseOrder<T extends { assessment: { state: AssessmentState } }>(items: readonly T[]): T[] {
  return items
    .map((item, index) => ({ item, index }))
    .sort((a, b) => SHOWCASE_PRIORITY[a.item.assessment.state] - SHOWCASE_PRIORITY[b.item.assessment.state] || a.index - b.index)
    .map(({ item }) => item);
}

/**
 * Equal dwell per Garden in the autoplaying showcase. PROVISIONAL
 * reference value (UX O03 open, owner review 6 s); reduced motion never
 * autoplays. One automatic pass visits every Garden once and comes to
 * rest on the first (highest-priority) Garden.
 */
export const SHOWCASE_DWELL_MS = 6000;
