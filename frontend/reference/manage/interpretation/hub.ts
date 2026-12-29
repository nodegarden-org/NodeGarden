/** Reference only. P3 controls pace reads, never infer readiness or success
 * from elapsed time. A mutation and its authoritative answer are separate. */
import { useSyncExternalStore } from "react";
import type { CalibrationRecordDetail, CalibrationSession } from "../../../src/api/calibration";
import type { CalibrationWorkflow } from "../../../src/api/nodeDetail";
import { hub } from "../../first/hub";
import { channelRouteId } from "../../first/fixtures/installWorld";
import type { World } from "../../daily/world";
import type { Registration } from "../configurationHub";
import { alternative, conductivity, evidence, reservoir } from "./fixtures";
import { observe, outcome, owns, ph, ec, preview, validateCapture,
  type Active, type Candidate, type Observation, type Target } from "./model";

type Mutation = "start" | "capture" | "save" | "abort" | "invalidate";
export type Row = {
  target: Target; mode: string; active?: Active; previous?: Active[];
  session?: CalibrationSession; observation?: Observation; workflow?: CalibrationWorkflow;
  candidate?: Candidate; record?: CalibrationRecordDetail;
  result?: "confirmed" | "invalid" | "unknown" | "pending";
  request?: { kind: Mutation; input: string };
  lost?: Mutation; answer?: Row; notice?: string; refused?: boolean;
  interrupted?: boolean; ended?: boolean; invalidated?: boolean;
};
type Rows = Record<string, Row>;
let rows: Rows = {};
let serial = 0;
const listeners = new Set<() => void>();
const traceFor = (t: Target) => t.type === ec.deviceType ? conductivity.trace : evidence.trace;
const key = (t: Target) => t.node + "/" + t.device;
const fresh = () => hub.get().connectivity === "connected" && hub.get().context === "install";
export function current(row: Row) {
  const t = row.target;
  const n = hub.get().installation.nodes[t.node];
  return n?.generation === t.generation && n.appliedVersion === t.revision && n.provisioning === "provisioned" &&
    n.channels.some(c => c.instanceKey === t.instance && c.id === t.device && c.measurement === (t.type === ec.deviceType ? "ec" : "ph"));
}
export function pending(row: Row) {
  return !!row.candidate && row.result !== "confirmed" && row.result !== "invalid";
}
export function calibrating(row: Row) {
  // Inventory and the browser's uncertain mutation response are independent.
  const observed = row.answer ?? row;
  return observed.workflow?.state === "calibrating" && !!observed.session &&
    observed.workflow.session_id === observed.session.session_id && owns(row.target, observed.session) && !observed.ended && current(row) && fresh();
}
export function blocker(row: Row, all = rows) {
  const t = row.target;
  const trace = traceFor(t);
  if (!current(row)) return "The applied sensor or registration changed. Check Configuration.";
  if (!fresh()) return "Reconnect to your hub to check this device.";
  if (row.lost || row.request) return "Wait for the hub to confirm this request.";
  if (pending(row)) return trace.pending.reason_message;
  if (Object.values(all).some(r => r !== row && r.target.node === t.node &&
      (r.session || r.request?.kind === "start" || r.lost === "start"))) return trace.other.reason_message;
  const action = t.type === ec.deviceType ? conductivity.actions[t.node] : (alternative(row.mode, t.node) ?? evidence.normal).actions[t.device];
  if (action?.availability !== "immediate") return action?.reason_message ?? "No current device action.";
  if (hub.get().installation.nodes[t.node]?.configActive) return "Check the pending configuration before calibrating.";
  return null;
}
function started(row: Row): Row {
  const { target, mode, active } = row;
  const trace = traceFor(target);
  const session = { ...trace.start, device_id: target.device, session_id: "session-" + ++serial };
  const workflow = { ...trace.during.calibration_workflow, session_id: session.session_id };
  return { target, mode, active, session, workflow };
}
function commit(r: Row) {
  const old = rows[key(r.target)];
  if (old?.target.generation === r.target.generation && old.target.instance === r.target.instance) {
    const previous = old.active && old.active.calibration_id !== r.active?.calibration_id
      ? [old.active, ...(old.previous ?? [])] : old.previous;
    if (previous) r = { ...r, previous };
  }
  rows = { ...rows, [key(r.target)]: r };
  for (const notify of listeners) notify();
}
function sample(row: Row, frame: typeof evidence.trace.stable): Row {
  const s = row.session!;
  const index = s.reference_points.length;
  const samples = s.samples_received + frame.samples.length;
  const session = { ...frame.read, session_id: s.session_id, device_id: s.device_id, samples_received: samples,
    reference_points: s.reference_points, timeout_warning: s.timeout_warning };
  const observation = { ...row.target, session: s.session_id, index, samples,
    history: [...(row.observation?.history ?? []), ...frame.samples] };
  return { ...row, session, observation };
}
function nextObservation(row: Row): Row {
  const s = row.session!;
  const trace = traceFor(row.target);
  if (row.interrupted || row.ended || row.request || s.reference_points.length === ph.points.length) return row;
  const second = s.reference_points.length > 0;
  if (!row.observation) {
    if (second && row.mode === "close" && !row.refused) return sample(row, trace.close);
    return sample(row, second ? trace.moving : trace.settling);
  }
  // Replay a recorded moving window once, followed by a fresh stable
  // observation on the same point. No change to capture or session rules.
  if (s.status === "stable" && !second && row.mode === "loss")
    return sample({ ...row, mode: "active" }, trace.settling);
  if (s.status === "stable" || row.mode === "unstable") return row;
  if (row.mode === "timeout") return s.timeout_warning ? row : { ...row, session: { ...s, timeout_warning: trace.warning.timeout_warning } };
  if (row.mode === "ended") return { ...row, session: undefined, workflow: undefined, observation: undefined, ended: true };
  const next = sample(row, second ? trace.ready : trace.stable);
  if (row.mode === "stale") {
    const stale = { ...next.observation!, session: "previous-session" };
    return { ...row, interrupted: observe(row.target, next.session!, stale).state !== "stable" };
  }
  return next;
}
function saved(row: Row): Row {
  const s = row.session!;
  const trace = traceFor(row.target);
  const fit = preview(s.reference_points)!;
  // Bind submitted custom values to the recorded two-point response shape.
  // Server precision follows SessionManager.calculate_coefficients.
  const recorded = trace.saved.reference_points.every((p, i) => p.reference_value === s.reference_points[i].reference_value);
  const saved = { ...trace.saved, device_id: s.device_id, reference_points: s.reference_points,
    calibration_id: "candidate-" + ++serial, command: { ...trace.saved.command, command_id: "apply-" + serial },
    slope: recorded ? trace.saved.slope : Number(fit.slope.toFixed(6)),
    offset: recorded ? trace.saved.offset : Number(fit.offset.toFixed(4)) };
  const candidate = { ...row.target, saved, session: s.session_id };
  const record: CalibrationRecordDetail = { ...trace.candidate, calibration_id: saved.calibration_id,
    device_id: saved.device_id, reference_points: s.reference_points, slope: saved.slope, offset: saved.offset,
    session_context: { session_id: s.session_id, total_samples: s.samples_received } };
  const workflow = { ...trace.waiting.calibration_workflow, session_id: s.session_id,
    candidate_calibration_id: saved.calibration_id };
  return { target: row.target, mode: row.mode, active: row.active, candidate, record, workflow,
    result: outcome(row.target, candidate, record, row.active?.calibration_id) };
}
function matchesPending(r: Row) {
  return !!r.candidate && r.workflow?.state === "pending_apply" &&
    r.workflow.session_id === r.candidate.session &&
    r.workflow.candidate_calibration_id === r.candidate.saved.calibration_id;
}
function reconcile(row: Row, invalidate = false): Row {
  if (!matchesPending(row)) return { ...row, result: "unknown" };
  const trace = traceFor(row.target);
  const c = row.candidate!;
  const invalid = invalidate || row.mode === "rejected";
  const record: CalibrationRecordDetail = { ...row.record!, status: (invalid ? trace.rejected : trace.record).status };
  if (row.mode === "mismatch" && !invalidate) record.calibration_id = "unrelated-record";
  // Inventory is independent. Rebind only the identities from the two
  // recorded inventory replies (the prior id can also be absent).
  const inventory = (invalid ? trace.retained : trace.after).active_calibration;
  const activeId = inventory.calibration_id === trace.saved.calibration_id ? c.saved.calibration_id :
    inventory.calibration_id === trace.old.calibration_id ? row.active?.calibration_id : undefined;
  const result = outcome(row.target, c, record, activeId);
  if (result === "unknown") return { ...row, result };
  const active = result === "confirmed"
    ? { calibration_id: record.calibration_id, calibrated_at: record.calibrated_at, detail: record, awaitingReading: true } : row.active;
  return { ...row, record, result, active, workflow: undefined, invalidated: invalidate };
}
function respond(r: Row): Row {
  const { kind, input } = r.request!;
  const row = { ...r, request: undefined };
  const trace = traceFor(r.target);
  switch (kind) {
    case "start": return started(row);
    case "abort": return { target: row.target, mode: row.mode, active: row.active, notice: "Session ended. The captured references were discarded." };
    case "invalidate": return reconcile(row, true);
    case "save": return saved(row);
    case "capture": {
      const s = row.session!;
      const { value, enabled } = validateCapture(row.target, s, row.observation, input, false);
      if (!value.ok || !enabled) return { ...row, interrupted: true };
      const i = s.reference_points.length;
      if (i && row.mode === "close" && !row.refused)
        return { ...row, refused: true, observation: undefined, notice: trace.refusal.message };
      const answer = i === 0 ? trace.one : trace.two;
      const point = { ...answer.reference_points[i], reference_value: value.canonical };
      return { ...row, observation: undefined, notice: undefined,
        session: { ...s, reference_points: [...s.reference_points, point] } };
    }
  }
}
function canRequest(r: Row, kind: Mutation, input: string) {
  if (r.request || r.lost || !fresh() || !current(r)) return false;
  if (kind === "invalidate") return matchesPending(r) && r.result === "pending" && !!r.record && !!r.candidate &&
    outcome(r.target, r.candidate, r.record, r.active?.calibration_id) === "pending";
  if (kind === "start") return !r.session && !blocker(r);
  if (!r.session || !calibrating(r)) return false;
  if (kind === "abort") return true;
  if (r.interrupted || blocker(r)) return false;
  if (kind === "save") return !!preview(r.session.reference_points);
  return validateCapture(r.target, r.session, r.observation, input, false).enabled;
}

export const calibrationHub = {
  retire(id: string, generation: number) {
    rows = Object.fromEntries(Object.entries(rows).filter(([, { target }]) =>
      target.node !== id || target.generation !== generation));
    for (const notify of listeners) notify();
  },
  get: () => rows,
  subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; },
  reset(mode: string, registrations: Record<string, Registration>) {
    rows = {};
    for (const [node, r] of Object.entries(registrations)) {
      if (![reservoir, "90724A", "5C02B7", "3A11F0"].includes(node)) continue;
      for (const [instance, device] of Object.entries(r.profile.keys)) {
        const type = r.profile.body.devices[device].type;
        if (type !== ph.deviceType && (type !== ec.deviceType || device !== "ec_1" || !conductivity.actions[node])) continue;
        const trace = type === ec.deviceType ? conductivity.trace : evidence.trace;
        const target = { type, node, generation: r.generation, instance, device, revision: r.applied };
        const detail = { ...trace.old, ...trace.during.active_calibration, calibration_id: "old-" + node + "-" + device, device_id: device };
        const active = mode === "first" || device === "ph_2" ? undefined :
          { calibration_id: detail.calibration_id, calibrated_at: detail.calibrated_at, detail: mode === "missing" ? undefined : detail };
        const row = { target, mode, active };
        rows[key(target)] = mode === "busy" && device === "ph_2" ? started(row) : row;
      }
    }
  },
  // Only the interval-only operation can carry a known device forward.
  // Hardware replacements require new inventory evidence.
  intervalsApplied(node: string, previous: Registration, next: Registration) {
    if (next.phase !== "in_sync" || next.applied === previous.applied || !next.op || next.hardwareCommand) return;
    for (const r of Object.values(rows)) {
      const t = r.target;
      if (node !== t.node || previous.applied !== t.revision || next.generation !== t.generation ||
          next.profile.keys[t.instance] !== t.device) continue;
      const target = { ...t, revision: next.applied };
      if (!current({ ...r, target })) continue;
      const carry = (state: Row) => ({
        ...state, target, observation: undefined,
        candidate: state.candidate && { ...state.candidate, revision: next.applied },
      });
      commit({ ...carry(r), answer: r.answer && carry(r.answer) });
    }
  },
  request(r: Row, kind: Mutation, input = "") {
    if (rows[key(r.target)] !== r || !canRequest(r, kind, input)) return false;
    commit({ ...r, request: { kind, input }, notice: undefined });
    return true;
  },
  check(r: Row) {
    if (!fresh() || rows[key(r.target)] !== r || !current(r)) return;
    if (r.lost && r.answer) commit(r.answer);
    else if (r.result === "unknown" && r.mode === "unknown") commit(reconcile(r));
    else if (r.interrupted) commit({ ...r, interrupted: false, mode: r.mode === "stale" ? "active" : r.mode, observation: undefined });
  },
  dismiss(r: Row) {
    if (rows[key(r.target)] !== r || r.session || r.lost || r.request || pending(r)) return;
    commit({ target: r.target, mode: r.mode, active: r.active });
  },
  tick() {
    if (!fresh()) return;
    for (const row of Object.values(rows)) {
      if (!current(row) || row.lost) continue;
      if (row.request) {
        const answer = respond(row);
        commit(row.mode === "lost_" + row.request.kind
          ? { ...row, request: undefined, lost: row.request.kind, answer } : answer);
      } else if (row.session && calibrating(row)) {
        const next = nextObservation(row);
        if (next !== row) commit(next);
      } else if (row.result === "pending" && row.mode !== "pending") {
        commit(row.mode === "unknown" ? { ...row, result: "unknown" } : reconcile(row));
      }
    }
  },
};
// A cached stable window cannot qualify capture after a connection break.
hub.subscribe(() => {
  if (fresh()) return;
  for (const r of Object.values(rows)) {
    if (r.session && !r.lost && !r.request && !r.interrupted)
      commit({ ...r, observation: undefined, interrupted: true });
  }
});

export function useCalibration() {
  return useSyncExternalStore(calibrationHub.subscribe, calibrationHub.get, calibrationHub.get);
}

export function projection(world: World, all: Rows) {
  if (!fresh()) return world;
  const measurements = new Map(world.measurements);
  for (const r of Object.values(all)) {
    if (!current(r)) continue;
    const id = channelRouteId(r.target.node, r.target.device);
    const m = measurements.get(id);
    if (!m) continue;
    if (calibrating(r) && traceFor(r.target).during.state === "unknown") measurements.set(id, { ...m, reading: { status: "unavailable" },
      assessment: { state: "not_assessed", reason: "Calibrating this probe" }, freshness: "Calibration in progress" });
    else if (!r.active || r.active.awaitingReading) measurements.set(id, { ...m,
      reading: { status: r.active ? "waiting" : "calibration_required" },
      assessment: { state: "not_assessed", reason: r.active ? "Waiting for a reading with this calibration" : "Calibration required" },
      freshness: "No calibrated reading yet" });
  }
  return { ...world, measurements };
}
