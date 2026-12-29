import type { SensorHistoryResponse, SensorPointDownsampled, SensorPointRaw } from "../../api/types";
import type { HistoryPoint, MeasurementHistory } from "../../design-system/product/types";
import type { Channel } from "./measurementBoard";

export type TimeWindow = { start: string; end: string };
export type Range = "24h" | "7d" | "30d" | "all" | "custom";
export const QUARTER = 900_000;
const DAY = 86_400_000;

export function windowForRange(range: Exclude<Range, "custom">, end: Date): TimeWindow {
  // Elapsed 24 hours even across DST. Discovery may postdate a confirmed reinstall.
  const start = range === "all" ? 0 : end.getTime() - DAY * ({ "24h": 1, "7d": 7, "30d": 30 })[range];
  return { start: new Date(start).toISOString(), end: end.toISOString() };
}

type Sample = HistoryPoint & { wire: SensorPointRaw | SensorPointDownsampled };
export type Series = MeasurementHistory & {
  points: Sample[];
  source: SensorHistoryResponse["source"];
  resolution: "raw" | "15m";
  start: number;
  end: number;
  recovered: boolean;
};

export function intervalEnd(t: number, end: number) {
  return Math.min(end, (Math.floor(t / QUARTER) + 1) * QUARTER);
}

/** Keep the original evidence alongside the chart value for single-series CSV. */
export function channelHistory(
  response: SensorHistoryResponse, channel: Channel, window: TimeWindow, label: string,
): Series | undefined {
  const { node, inventory, item, interval } = channel;
  const { resolution, source } = response;
  if (!(source === "raw" && resolution === "raw" || source === "downsampled" && resolution === "15m")
      || !Array.isArray(response.series)) return;
  const matches = response.series.filter((line) => line.node_id === node.node_id
    && line.measurement_id === item.measurement_id && line.unit === item.unit);
  const line = matches[0];
  if (matches.length > 1 || (line && (line.registration_id !== inventory.registration_id
    || line.applied_version !== inventory.applied_version || !Array.isArray(line.points)))) return;
  const start = Date.parse(window.start);
  const end = Date.parse(window.end);
  const points: Sample[] = [];
  for (const wire of line?.points ?? []) {
    const t = Date.parse(wire.time);
    if (!Number.isFinite(t)) continue;
    if (t < start || t >= end) continue;
    if (resolution === "raw" && "value" in wire) {
      const valid = !wire.uncalibrated && !wire.unscaled && Number.isFinite(wire.value);
      points.push({ t, v: valid ? wire.value : null, wire });
    } else if (resolution === "15m" && "mean_value" in wire) {
      const valid = Number.isFinite(wire.mean_value) && wire.sample_count != null && Number.isInteger(wire.sample_count) && wire.sample_count > 0;
      points.push({
        t, wire, until: intervalEnd(t, end), v: valid ? wire.mean_value : null, fromRaw: wire.from_raw,
        count: valid ? wire.sample_count ?? undefined : undefined,
        min: valid && Number.isFinite(wire.min_value) ? wire.min_value! : undefined,
        max: valid && Number.isFinite(wire.max_value) ? wire.max_value! : undefined,
      });
    } else return; // Row shape contradicts the selected resolution.
  }
  points.sort((a, b) => a.t - b.t);
  for (let i = 1; i < points.length; i++) {
    const before = points[i - 1];
    const point = points[i];
    if (before.t === point.t) return; // ambiguous timestamps, never sum or choose a device
    if (before.v === null || point.v === null) continue;
    // A visual break only, never a count of missed readings or an assessment.
    if (resolution === "15m" ? point.t > intervalEnd(before.t, end)
      : interval && point.t - before.t > interval * 1500) point.breakBefore = true;
  }
  return { points, label, source, resolution, start, end, recovered: points.some(p => p.fromRaw) };
}

export function hourlyCells(points: Series["points"]) {
  const buckets = Array.from({ length: 24 }, () => ({ weighted: 0, weight: 0 }));
  for (const point of points) {
    if (point.v === null) continue;
    const bucket = buckets[new Date(point.t).getHours()];
    const weight = point.count ?? 1;
    bucket.weighted += point.v * weight;
    bucket.weight += weight;
  }
  const values = buckets.map((bucket) => bucket.weight > 0 ? bucket.weighted / bucket.weight : null);
  const present = values.filter((value): value is number => value !== null);
  const min = Math.min(...present);
  const max = Math.max(...present);
  return values.map((value, hour) => ({
    hour, value,
    level: value === null ? 0 : max === min ? 3 : Math.floor(((value - min) / (max - min)) * 4) + 1,
  }));
}

function csvCell(value: unknown) {
  return '"' + String(value ?? "").replace(/"/g, '""') + '"';
}

export function measurementCsv(channel: Channel, window: TimeWindow, series: Series) {
  const { node, item } = channel;
  const fields = series.resolution === "raw"
    ? ["timestamp", "value", "raw", "uncalibrated", "unscaled", "runtime_mode"]
    : ["interval_start", "interval_end_exclusive", "mean", "min", "max", "count", "mean_raw", "from_raw"];
  const lines = [["node_id", "measurement_id", "unit", "start", "end_exclusive", "source", "resolution", "gap_before", ...fields].join(",")];
  for (const p of series.points) {
    const row = p.wire;
    const values = "value" in row
      ? [row.time, p.v, row.raw, row.uncalibrated, row.unscaled, row.runtime_mode]
      : [row.time, new Date(p.until!).toISOString(), p.v, p.min, p.max, p.count, row.mean_raw, !!p.fromRaw];
    lines.push([node.node_id, item.measurement_id, item.unit, window.start, window.end,
      series.source, series.resolution, !!p.breakBefore, ...values].map(csvCell).join(","));
  }
  return lines.join("\r\n");
}

export function exportMeasurementCsv(channel: Channel, window: TimeWindow, range: Range, series: Series) {
  const csv = measurementCsv(channel, window, series);
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = [channel.node.name, channel.item.measurement_id, range, series.source, series.resolution]
    .map(s => s.replace(/[^a-z0-9._-]+/gi, "-")).join("-") + ".csv";
  anchor.click();
  URL.revokeObjectURL(url);
}
