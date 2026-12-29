import type { RangeEvidence, ScalingParams } from "../../../api/analogScaling";
import { profileFor, referenceDecimal, type Target } from "./livingModel";

export type Point = { raw: number; reading_time: string; captured_at: string; output: number };
export type RangeDraft = Target & {
  phase: "prepare" | "waiting" | "review";
  unit: string; input: string; points: Point[];
};

export function emptyRange(target: Target, unit: string): RangeDraft {
  return { ...target, phase: "prepare", points: [], unit, input: "" };
}

export function output(d: RangeDraft) {
  const fixed = profileFor(d.type)?.points[d.points.length]?.fixedValue;
  const value = fixed ?? (d.input.trim() ? Number(referenceDecimal(d.input)) : NaN);
  return Number.isFinite(value) && value !== d.points[0]?.output ? value : null;
}

export function anchorsMatch(d: RangeDraft, evidence?: RangeEvidence) {
  if (!evidence || evidence.node_id !== d.node || evidence.device_id !== d.device
      || evidence.device_type !== d.type || evidence.applied_version !== d.revision
      || evidence.registration_id !== d.generation) return false;
  if (!d.points.length) return true;
  if (evidence.anchor_version !== d.revision || evidence.ready_to_apply !== (d.points.length === 2)) return false;
  return d.points.every((p,i) => {
    const which = i ? "wet" : "dry";
    const anchor = evidence.anchors[which];
    return evidence.captured[which] && anchor && Number.isFinite(p.raw)
      && anchor.raw === p.raw && anchor.reading_time === p.reading_time && anchor.captured_at === p.captured_at
      && Date.parse(p.captured_at) >= Date.parse(p.reading_time) - 999
      && Date.parse(p.captured_at) - Date.parse(p.reading_time) <= 60_000
      && (!i || Date.parse(p.reading_time) > Date.parse(d.points[0].captured_at));
  });
}

export function freshReading(d: RangeDraft, sample: RangeEvidence["latest"], elapsedMs: number) {
  return !!sample && d.points.length < 2 && Number.isFinite(sample.raw)
    && Number.isFinite(Date.parse(sample.reading_time))
    && (!d.points.length || Date.parse(sample.reading_time) > Date.parse(d.points[0].captured_at))
    && elapsedMs >= 0 && sample.age_seconds >= 0 && sample.age_seconds * 1000 + elapsedMs <= 60_000;
}

export function rangeParams(d: RangeDraft): ScalingParams | undefined {
  const [a,b] = d.points;
  if (d.phase !== "review" || d.points.length !== 2 || !d.unit.trim() ||
      a.raw === b.raw || a.output === b.output || d.type === "analog_soil" && d.unit !== "%") return;
  for (const [i, point] of d.points.entries()) {
    const fixed = profileFor(d.type)?.points[i].fixedValue;
    if (!Number.isFinite(point.output) || (fixed != null && fixed !== point.output)) return;
  }
  const [lo,hi] = a.raw < b.raw ? [a,b] : [b,a];
  return { v_min: lo.raw, v_max: hi.raw, out_min: lo.output, out_max: hi.output, unit: d.unit.trim() };
}
export function previousOutput(params: Record<string, unknown> | null | undefined, raw: number, unit: string) {
  if (!params || params.unit !== unit) return null;
  const { v_min: lo, v_max: hi, out_min: a, out_max: b } = params;
  if (typeof lo !== "number" || typeof hi !== "number" || typeof a !== "number" || typeof b !== "number" ||
      ![lo,hi,a,b].every(Number.isFinite) || hi <= lo || a === b || raw < lo || raw > hi) return null;
  const n = a + (b - a) * (raw - lo) / (hi - lo);
  return Number.isFinite(n) ? String(Number(n.toFixed(3))) : null;
}
