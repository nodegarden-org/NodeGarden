import type { CalibrationRecordDetail as RecordDetail, CalibrationReferencePoint as Point,
  CalibrationSession as Session, CalibrationSaveResult as Save } from "../../../src/api/calibration";
import { type ReferenceInputSpec, calibrationSignal, canCapture, previewFit, validateReferenceInput } from "../../../src/features/nodes/interpretation/interpretationModel";
import { interpretationByDeviceType } from "../../../src/features/nodes/interpretation/recipeProfile";
import { interpretationProfile } from "../../../src/features/nodes/interpretation/sensorProfiles";
import { RECIPES } from "../../first/fixtures/catalog";

const catalogue = interpretationByDeviceType(RECIPES);
export const profileFor = (type: string) => interpretationProfile(type, catalogue);
export const ph = profileFor("analog_ph")!;
export const ec = profileFor("analog_ec")!;
export const procedure = (target: Target) => target.type === ec.deviceType ? ec : ph;
export type Target = { type: string; node: string; generation: number; instance: string; device: string; revision: number };
export type Observation = Target & { session: string; index: number; samples: number; history: number[] };
export type Candidate = Target & { session: string; saved: Save };
export type Active = Pick<RecordDetail, "calibration_id" | "calibrated_at"> & { detail?: RecordDetail; awaitingReading?: boolean };
export const sameTarget = (a: Target, b: Target) => a.type === b.type && a.node === b.node && a.generation === b.generation &&
  a.device === b.device && a.instance === b.instance && a.revision === b.revision;

export function owns(t: Target, session: Session) {
  return session.device_id === t.device && session.sensor_class === t.type && t.type === procedure(t).deviceType && !!session.session_id;
}

/** A confirmation response still contains the previous stable window. Only
 * a subsequent hub observation for this exact point can unlock capture. */
export function observe(target: Target, s: Session, evidence?: Observation) {
  const valid = evidence && owns(target, s) && sameTarget(evidence, target) &&
    evidence.session === s.session_id && evidence.index === s.reference_points.length &&
    evidence.samples === s.samples_received && s.samples_received > 0;
  return calibrationSignal({
    raw: valid ? s.current_raw : null, streaming: !!valid && s.status !== "awaiting_stream",
    isStable: !!valid && s.status === "stable" && s.stability?.is_stable === true,
    samples: s.samples_received, driftPercent: s.stability?.drift_percent ?? null,
    timedOut: s.timeout_warning, stddev: null,
  });
}

// Mobile keyboards can emit either decimal separator. Keep the visible
// string intact and accept a single decimal mark, never grouping.
export function referenceDecimal(input: string) {
  const decimal = input.trim().replace(",", ".");
  return !decimal || /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(decimal) ? decimal : "NaN";
}

// Show at least the recipe's nominal precision without rounding a more
// precise confirmed value to a nearby shortcut.
export function referenceDigits(display: string, spec: ReferenceInputSpec) {
  const digits = spec.inputStep.split(".")[1]?.length ?? 0;
  const padded = Number(display).toFixed(digits);
  return Number(padded) === Number(display) ? padded : display;
}

export function referenceOptions(spec: ReferenceInputSpec) {
  return spec.presets.map(canonical => {
    const value = referenceDigits(spec.formatDisplay(canonical), spec);
    return { label: value, value };
  });
}

export function validateCapture(t: Target, s: Session, obs: Observation | undefined, input: string, busy: boolean) {
  const value = validateReferenceInput(referenceDecimal(input), procedure(t).reference!, s.reference_points[0]?.reference_value ?? null);
  const enabled = value.ok && Number.isFinite(value.canonical) && s.reference_points.length < procedure(t).points.length &&
    canCapture({ signal: observe(t, s, obs), busy, referenceReady: value.ok });
  return { value, enabled };
}

const captured = (p: Point) => ({ referenceValue: p.reference_value, raw: p.stable_mean, stddev: p.stable_stddev });
export function preview(points: Point[]) {
  if (points.length !== ph.points.length) return null;
  const [a, b] = points;
  const fit = previewFit(captured(a), captured(b));
  return fit.valid && a.reference_value !== b.reference_value && Number.isFinite(fit.slope) &&
    Number.isFinite(fit.offset) ? fit : null;
}

/** An active summary alone supplies no coefficients. Check the detailed
 * record before exposing its mapping, even in technical disclosure. */
export function currentMapping(target: Target, active?: Active) {
  const record = active?.detail;
  if (!record || record.status !== "active" || !record.calibration_id ||
      record.calibration_id !== active?.calibration_id || record.device_id !== target.device ||
      record.sensor_class !== target.type || !Number.isFinite(record.slope) ||
      !Number.isFinite(record.offset) || !preview(record.reference_points)) return;
  return record;
}

/** Keep the original point sequence. The curve endpoints are sorted by
 * signal for drawing and must never be zipped back onto these cards. */
export function referenceReadings(target: Target, points: Point[], active?: Active) {
  const proposed = preview(points);
  const old = currentMapping(target, active);
  const domain = old?.reference_points.map(p => p.stable_mean) ?? [];
  return points.map(point => {
    const raw = point.stable_mean;
    const current = old && raw >= Math.min(...domain) && raw <= Math.max(...domain)
      ? old.slope * raw + old.offset : null;
    const next = proposed ? proposed.slope * raw + proposed.offset : null;
    return { point, current: Number.isFinite(current) ? current : null, next: Number.isFinite(next) ? next : null };
  });
}

/** Draw both curves only over the intersection of the recorded raw domains. */
export function comparison(points: Point[], active?: Active) {
  const fit = preview(points);
  if (!fit) return null;
  const old = active?.detail;
  if (active && (!old || old.status !== "active" || old.calibration_id !== active.calibration_id ||
      old.reference_points.length !== 2)) return null;
  const sets = [points, ...(old ? [old.reference_points] : [])].map(set => set.map(p => p.stable_mean));
  const left = Math.max(...sets.map(s => Math.min(...s)));
  const right = Math.min(...sets.map(s => Math.max(...s)));
  if (!(left < right)) return null;
  const line = ({ slope, offset }: { slope: number; offset: number }) => [left * slope + offset, right * slope + offset];
  const next = line(fit);
  const current = old && line(old);
  return [...next, ...(current ?? [])].every(Number.isFinite) ? { left, right, next, current } : null;
}

/** Confirmation belongs to the persisted calibration record and active
 * inventory identity. A delivered command or configuration ACK cannot qualify. */
export function outcome(target: Target, candidate: Candidate, record?: RecordDetail, activeId?: string) {
  const c = candidate.saved;
  if (!record || c.status !== "pending_apply" || !sameTarget(target, candidate) || !c.calibration_id || record.calibration_id !== c.calibration_id ||
      record.device_id !== target.device || c.device_id !== target.device || record.sensor_class !== target.type ||
      c.sensor_class !== record.sensor_class || !candidate.session || record.session_context?.session_id !== candidate.session ||
      !preview(c.reference_points) || record.reference_points.length !== c.reference_points.length ||
      record.reference_points.some((point, i) => {
        const saved = c.reference_points[i];
        return point.raw_adc !== saved.raw_adc || point.stable_mean !== saved.stable_mean ||
          point.reference_value !== saved.reference_value || point.stable_stddev !== saved.stable_stddev ||
          point.confirmed_at !== saved.confirmed_at;
      }) || record.slope !== c.slope || record.offset !== c.offset) return "unknown";
  if (record.status === "active") return activeId === c.calibration_id ? "confirmed" : "unknown";
  if (record.status === "invalid") return activeId === c.calibration_id ? "unknown" : "invalid";
  return record.status === "pending_apply" && activeId !== c.calibration_id ? "pending" : "unknown";
}
