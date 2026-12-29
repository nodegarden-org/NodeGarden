/** Ordinary LAST readings, separate from the probe session and stability stream. */
import type { ScalingParams } from "../../../src/api/analogScaling";
import type { Registration } from "../configurationHub";
import { hub } from "../../first/hub";
import { canonical } from "../../first/model/submission";
import recording from "../fixtures/ranges-camera.json";
import { bed } from "./fixtures";
import { profileFor, referenceDecimal } from "./model";

type Frame = typeof recording.soil.records[number];
type Anchor = NonNullable<Frame["status"]["anchors"]["dry"]>;
type Sample = { frame: Frame; received: number };
export type RangeDraft = {
  node: string; instance: string; device: string; type: string; revision: number; generation: number;
  mode: string; phase: "prepare" | "waiting" | "fresh" | "capturing" | "review" | "stale" | "missing" | "conflict";
  unit: string; input: string; points: (Anchor & { output: number })[]; sample?: Sample;
};
export function newRange(node: string, device: string, r: Registration): RangeDraft | undefined {
  const type = r.profile.body.devices[device]?.type;
  const instance = Object.keys(r.profile.keys).find(k => r.profile.keys[k] === device);
  if (node !== bed || !instance || !((type === "analog_soil" && device === "soil_1" && instance === "soil_capacitive_v12_compatible#1") ||
    (type === "generic_analog" && device === "analog_1" && instance === "generic_analog#1"))) return;
  return { node, device, instance, type, revision: r.applied, generation: r.generation, points: [],
    mode: r.mode ?? "soil", phase: "prepare", unit: type === "analog_soil" ? "%" : "", input: "" };
}

export function rangeMatch(r: Registration, draft: RangeDraft, id: string) {
  const state = hub.get();
  const node = state.installation.nodes[id];
  if (!newRange(id,draft.device,r) || draft.mode !== r.mode) return false;
  return state.connectivity === "connected" && node?.provisioning === "provisioned" &&
    id === draft.node && node.generation === draft.generation && draft.generation === r.generation &&
    r.applied === draft.revision && node.appliedVersion === draft.revision && r.desired === r.applied &&
    r.phase === "in_sync" && r.profile.keys[draft.instance] === draft.device &&
    r.profile.body.devices[draft.device]?.type === draft.type && node.channels.some(c =>
      c.id === draft.device && c.instanceKey === draft.instance);
}

function frames(d: RangeDraft) {
  const key = d.type === "generic_analog" ? (d.mode === "scaled" ? "scaled" : "generic") :
    d.mode === "equal" || d.mode === "increasing" ? d.mode : "soil";
  return recording[key].records;
}

export function output(d: RangeDraft) {
  const fixed = profileFor(d.type)?.points[d.points.length]?.fixedValue;
  const value = fixed ?? (d.input.trim() ? Number(referenceDecimal(d.input)) : NaN);
  return Number.isFinite(value) && value !== d.points[0]?.output ? value : null;
}

function anchorFor(d: RangeDraft, frame: Frame, index: number) {
  const { status, response } = frame;
  const which = index === 0 ? "dry" : "wet";
  const a = status.anchors[which];
  if (!a || response.device_id !== d.device || response.node_id !== d.node || response.point !== which ||
      status.device_id !== d.device || status.node_id !== d.node || status.device_type !== d.type ||
      !status.captured[which] || status.ready_to_apply !== (index === 1) ||
      !Number.isFinite(a.raw) || a.raw !== response.raw || a.reading_time !== response.reading_time ||
      !(response.age_seconds >= 0 && response.age_seconds <= recording.maxAge) ||
      !(Date.parse(a.captured_at) >= Date.parse(a.reading_time)) ||
      Date.parse(a.captured_at) - Date.parse(a.reading_time) > recording.maxAge * 1000) return;
  if (index === 1) {
    const first = d.points[0];
    if (!first || !status.anchors.dry || first.raw !== status.anchors.dry.raw ||
        first.reading_time !== status.anchors.dry.reading_time || first.captured_at !== status.anchors.dry.captured_at ||
        Date.parse(a.reading_time) <= Date.parse(first.captured_at)) return;
  }
  return a;
}

export function freshReading(d: RangeDraft, now: number) {
  if (!d.sample || d.points.length > 1) return false;
  const { received, frame } = d.sample;
  return now >= received && now - received <= (recording.maxAge - frame.response.age_seconds) * 1000 &&
    frame === frames(d)[d.points.length] && !!anchorFor(d, frame, d.points.length);
}

export function nextRange(d: RangeDraft, now = Date.now()): RangeDraft {
  if (d.phase === "waiting") {
    if (d.mode === "missing_reading") return { ...d, phase: "missing" };
    // A replay of the same LAST timestamp cannot refresh an expired sample.
    if (d.sample || d.mode === "stale_reading") return { ...d, phase: "stale" };
    const sample = { frame: frames(d)[d.points.length], received: now };
    return { ...d, sample, phase: freshReading({ ...d, sample }, now) ? "fresh" : "conflict" };
  }
  if (d.phase !== "capturing" && d.phase !== "fresh") return d;
  if (!freshReading(d, now)) return { ...d, phase: "stale" };
  if (d.phase === "fresh") return d;
  const a = anchorFor(d, d.sample!.frame, d.points.length);
  const value = output(d);
  if (!a || value === null) return { ...d, phase: "conflict" };
  return { ...d, points: [...d.points, { ...a, output: value }], input: "", sample: undefined,
    phase: d.points.length ? "review" : "waiting" };
}

export function applyRange(d: RangeDraft): ScalingParams | undefined {
  const [a,b] = d.points;
  if (d.phase !== "review" || d.points.length !== 2 || !d.unit.trim() ||
      a.raw === b.raw || a.output === b.output || d.type === "analog_soil" && d.unit !== "%") return;
  for (const [i, point] of d.points.entries()) {
    const expected = anchorFor(d, frames(d)[i], i);
    const fixed = profileFor(d.type)?.points[i].fixedValue;
    if (!expected || !Number.isFinite(point.output) || fixed != null && fixed !== point.output ||
      canonical({ ...expected, output: point.output }) !== canonical(point)) return;
  }
  const [lo,hi] = a.raw < b.raw ? [a,b] : [b,a];
  return { v_min: lo.raw, v_max: hi.raw, out_min: lo.output, out_max: hi.output, unit: d.unit.trim() };
}

export function previousOutput(params: Record<string, unknown> | undefined, raw: number, unit: string) {
  if (!params || params.unit !== unit) return null;
  const { v_min: lo, v_max: hi, out_min: a, out_max: b } = params;
  if (typeof lo !== "number" || typeof hi !== "number" || typeof a !== "number" || typeof b !== "number" ||
      ![lo,hi,a,b].every(Number.isFinite) || hi <= lo || a === b || raw < lo || raw > hi) return null;
  const n = a + (b - a) * (raw - lo) / (hi - lo);
  return Number.isFinite(n) ? String(Number(n.toFixed(3))) : null;
}
