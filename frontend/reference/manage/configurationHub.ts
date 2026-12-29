/** P4.3a fixture hub. The P3 clock steps recorded wire answers, even away
 * from Node Detail. Bind identities and revisions to the local installation,
 * and apply the requested interval, camera or scaling patch on confirmation. The fixture installation survives Simulate reload. */
import { useSyncExternalStore } from "react";
import { placementErrors, systemsFor } from "../first/model/guard";
import { applyView } from "../first/model/apply";
import { calibrationHub } from "./interpretation/hub";
import { alternative } from "./interpretation/fixtures";
import { revisionProfile } from "./fixtures/hardware";
import { hub } from "../first/hub";
import { seedOf } from "./fixtures/seeds";
import fixtures from "./fixtures/configuration-hub.json";
import { canonical } from "../first/model/submission";
import { sameSettings, validCameraChange } from "./model/cameraEdit";
import { applyRange, nextRange, rangeMatch, type RangeDraft } from "./interpretation/range";
import { patchBody, type ConfigBody, type Change, type CameraBlock, intervalOptions, mayChange, reconcile, sameIntervals, type Actions, type Attempt,
  type ConfigState, type Evidence, type Identity, type Intervals, type Phase } from "./model/configuration";
import { OTA_INSTALLATIONS, otaHub } from "./otaHub";
import { isPending } from "./model/otaHub";

export type ConfigOutcome = "applied" | "rejected" | "expired" | "unknown";
export type PatchOutcome = "saved" | "refused" | "lost";
type Profile = {
  body: ConfigBody;
  keys: Record<string, string>;
  actions: Actions;
  state: ConfigState;
};
type Stage = { command: Omit<Evidence["command"], "command_id" | "config_version" | "node_id">; state: ConfigState; push: Actions["config_push"] };
const data = fixtures as unknown as {
  installations: Record<string, Record<string, number>>;
  profiles: Profile[];
  stages: Record<"pending" | "sent" | Exclude<ConfigOutcome, "unknown">, Stage>;
  hold: Actions["config_push"];
};
type Metadata = { draft: Identity; state: "saving" | "saved" | "refused" | "unknown"; answer: PatchOutcome; message?: string };
type PastRevision = { version: number; command?: Evidence["command"]; hardwareCommand?: string; phase: Phase };
export type Registration = {
  previous?: PastRevision[];
  mode?: string;
  range?: RangeDraft;
  generation: number;
  profile: Profile;
  applied: number;
  desired: number;
  phase: Phase;
  hardwareCommand?: string;
  op?: Attempt & { outcome: ConfigOutcome };
  read?: Evidence;
  patch?: Metadata;
};
type Store = { seed: string; nodes: Record<string, Registration>; trace: string[] };
let store: Store = { seed: "", nodes: {}, trace: [] };
let sequence = 0;
const listeners = new Set<() => void>();
function commit(next: Store) {
  store = next;
  listeners.forEach((l) => l());
}
function current(id: string) {
  const s = hub.get();
  const r = store.nodes[id];
  if (s.context !== "install" || s.connectivity !== "connected" || !r ||
      s.installation.nodes[id]?.generation !== r.generation) return;
  return r;
}
function update(id: string, r: Registration, trace: string) {
  const old = store.nodes[id];
  if (old && old.generation === r.generation && old.desired !== r.desired && (old.read || old.hardwareCommand)) {
    const prior = { version: old.desired, command: old.read?.command, hardwareCommand: old.hardwareCommand, phase: old.phase };
    r = { ...r, previous: [prior, ...(old.previous ?? [])] };
  }
  commit({ ...store, nodes: { ...store.nodes, [id]: r }, trace: [...store.trace, id + " · " + trace].slice(-20) });
}
export function patchBusy(r: Registration) {
  return r.patch?.state === "saving" || r.patch?.state === "unknown";
}
export function actionsFor(id: string, r: Registration, beforePush = false): Actions {
  const ota = otaHub.get();
  const operation = ota.current[id];
  const hold = OTA_INSTALLATIONS.has(store.seed) && ota.workshop === store.seed && operation && isPending(operation);
  const actions = r.profile.actions;
  // A P4.2 scenario can also record an outstanding command from another client.
  if (OTA_INSTALLATIONS.has(store.seed) && ota.workshop === store.seed && ota.cases[id] === "config_pending") {
    return { ...actions, config_push: data.stages.pending.push };
  }
  const push = beforePush ? undefined : r.read?.command.delivery_status;
  return { ...actions, config_push: push === "pending" || push === "sent"
    ? data.stages[push].push : hold ? data.hold : actions.config_push };
}
export function validIdentity(value: Identity) {
  const { installation } = hub.get();
  return !placementErrors(value, installation).length && [...value.name.trim()].length <= 100 &&
    (value.systemId === null || systemsFor(installation, value.gardenId).some((s) => s.id === value.systemId));
}

/** Rebind the recorded config and command together. A desired read never
 * overwrites the last applied body, even when delivery returns 201. */
function receive(r: Registration, stage: keyof typeof data.stages): Registration {
  const op = r.op;
  if (!op) throw new Error("A configuration read requires an attempt");
  const answer = data.stages[stage];
  const version = (v: number | null) => v === 4 ? op.version : v === 3 ? r.applied : null;
  const s = answer.state;
  const body = s.applied_version === 4 && op.change ? patchBody(r.profile.body, op.change) : r.profile.body;
  const read: Evidence = {
    generation: r.generation,
    command: { ...answer.command, node_id: op.nodeId, command_id: op.commandId, config_version: op.version },
    state: { ...s, desired_version: version(s.desired_version), applied_version: version(s.applied_version),
      sent_version: version(s.sent_version), rejected_version: version(s.rejected_version) },
    revision: { body, config_version: version(s.applied_version)!,
      intervals: s.applied_version === 4 ? { ...op.requested } : r.profile.body.intervals },
  };
  const phase = reconcile(op, read, r.applied);
  if (phase !== "in_sync") return { ...r, phase, read };
  return { ...r, phase, read, applied: read.revision.config_version,
    profile: { ...r.profile, body: { ...body, intervals: read.revision.intervals } } };
}

function begin(id: string, r: Registration, requested: Intervals, outcome: ConfigOutcome, change?: Change) {
  const version = r.desired + 1;
  const op = { change, expected: change && patchBody(r.profile.body, change), nodeId: id, commandId: `config-${id}-${++sequence}`, generation: r.generation, version, requested: { ...requested }, outcome };
  const next = receive({ ...r, desired: version, op }, "pending");
  const push = actionsFor(id, r).config_push;
  return push.availability === "queued_until_contact" && push.reason_code !== "ota_unresolved" ? { ...next, phase: "queued" as const } : next;
}

function finishPatch(id: string, r: Registration, p: Metadata) {
  const { draft, answer } = p;
  if (p.state === "saving" && answer === "lost") {
    update(id, { ...r, patch: { ...p, state: "unknown" } }, "PATCH · response lost");
    return;
  }
  const old = hub.get().installation.nodes[id];
  if (answer === "refused" || !validIdentity(draft)) {
    const message = draft.systemId && (draft.systemId !== old.systemId || draft.gardenId !== old.gardenId)
      ? fixtures.metadata.refusal : draft.gardenId !== old.gardenId ? "Garden not found" : "Node not found";
    update(id, { ...r, patch: { ...p, state: "refused", message } }, "PATCH refused · " + message);
    return;
  }
  // The PATCH snapshot (or a subsequent GET after a lost response) is the
  // authority for all three fields. No command or revision is created.
  const snapshot = { ...fixtures.metadata.saved, node_id: id, name: draft.name.trim(),
    garden_id: draft.gardenId, system_id: draft.systemId };
  hub.reflectNode(snapshot.node_id, r.generation, { name: snapshot.name, gardenId: snapshot.garden_id, systemId: snapshot.system_id });
  update(id, { ...r, patch: { ...p, state: "saved" } }, (answer === "lost" ? "GET" : "PATCH") + " · node snapshot");
}

function submit(id: string, r: Registration, change: Change, outcome: ConfigOutcome) {
  const next = begin(id, r, r.profile.body.intervals, outcome, change);
  hub.reflectNode(id, r.generation, { desiredVersion: next.desired, configRejected: false, configActive: true });
  update(id, { ...next, hardwareCommand: undefined }, change.kind + " · " + next.op!.commandId + " · desired " + next.desired);
}

export const configurationHub = {
  retire(id: string, generation: number) {
    if (store.nodes[id]?.generation !== generation) return;
    const nodes = { ...store.nodes };
    delete nodes[id];
    commit({ ...store, nodes });
  },
  get: () => store,
  subscribe(fn: () => void) {
    listeners.add(fn);
    return () => { listeners.delete(fn); };
  },
  start(seed: string, mode = "active") {
    sequence = 0;
    const nodes: Store["nodes"] = {};
    for (const n of seedOf(seed).nodes) {
      const id = n.nodeId;
      const revision = hub.get().installation.nodes[id]?.revision;
      const initial = alternative(mode, id)?.profile ?? data.profiles[data.installations[seed]?.[id]];
      const planned = revision && initial ? revisionProfile(revision) : null;
      // Keep the Workshop sensor row order wherever the original keys are present.
      const order = [...new Set(n.channels.map(c => c.instanceKey))];
      const profile = planned ? { ...initial, ...planned, keys: Object.fromEntries(
        [...new Set([...order, ...Object.keys(planned.keys)])].filter(k => k in planned.keys).map(k => [k, planned.keys[k]])) } : initial;
      if (!profile) continue;
      const s = profile.state;
      const r: Registration = { mode, profile, generation: hub.get().installation.nodes[id].generation,
        applied: s.applied_version!, desired: s.desired_version!,
        phase: s.sync_status === "in_sync" && s.applied_version != null && s.applied_version === s.desired_version ? "in_sync" : "unavailable" };
      if (n.sync === "rejected" || (mode === "unsynced" && id === "4F21A0")) {
        const requested = Object.fromEntries(Object.keys(profile.body.devices).map((k) => [k, n.power === "battery" ? 900 : 60]));
        nodes[id] = receive(begin(id, r, requested, "rejected"), "rejected");
      } else nodes[id] = r;
    }
    commit({ seed, nodes, trace: [] });
  },
  patch(id: string, draft: Identity, answer: PatchOutcome) {
    const r = current(id);
    if (!r || patchBusy(r) || !validIdentity(draft)) return false;
    const old = hub.get().installation.nodes[id];
    const rename = old.name !== draft.name.trim();
    const move = old.gardenId !== draft.gardenId || old.systemId !== draft.systemId;
    const a = actionsFor(id, r);
    if ((!rename && !move) || (rename && a.rename_node.availability !== "immediate") ||
        (move && a.move_node.availability !== "immediate")) return false;
    update(id, { ...r, patch: { draft: { ...draft }, answer, state: "saving" } }, "PATCH /nodes/" + id);
    return true;
  },
  change(id: string, base: number, values: Intervals, outcome: ConfigOutcome) {
    const r = current(id);
    if (!r || r.desired !== base || !mayChange(r.phase, actionsFor(id, r))) return false;
    const { power_policy, intervals } = r.profile.body;
    const options = intervalOptions(power_policy, intervals);
    if (Object.keys(intervals).length !== Object.keys(values).length ||
        Object.keys(intervals).some((k) => !options.includes(values[k])) ||
        sameIntervals(values, intervals) || (r.op && sameIntervals(values, r.op.requested))) return false;
    const next = begin(id, r, values, outcome);
    hub.reflectNode(id, r.generation, { desiredVersion: next.desired, configRejected: false, configActive: true });
    update(id, { ...next, hardwareCommand: undefined }, `POST /config/validate · valid → POST /config · 201 · ${next.op!.commandId} · desired ${next.desired}`);
    return true;
  },
  camera(id: string, base: Registration, camera: CameraBlock, outcome: ConfigOutcome) {
    const r = current(id);
    const prior = r?.profile.body.camera;
    if (!r || r !== base || !prior || canonical(prior) !== canonical(hub.get().installation.nodes[id]?.applied?.camera) ||
        !mayChange(r.phase, actionsFor(id, r)) ||
        (r.op?.change?.kind === "camera" && sameSettings(r.op.change.camera, camera)) ||
        !validCameraChange(prior, camera) || hub.get().installation.nodes[id]?.appliedVersion !== r.applied) return false;
    submit(id, r, { kind: "camera", camera: { ...camera } }, outcome);
    return true;
  },
  range(id: string, base: Registration, draft?: RangeDraft) {
    const r = current(id);
    if (!r || r !== base || (draft && !rangeMatch(r, draft, id))) return false;
    update(id, { ...r, range: draft }, draft ? "Range · " + draft.phase : "Range · reset");
    return true;
  },
  scale(id: string, base: Registration, outcome: ConfigOutcome) {
    const r = current(id);
    const range = r?.range;
    if (!r || r !== base || !range || !rangeMatch(r, range, id) || !mayChange(r.phase, actionsFor(id, r))) return false;
    const params = applyRange(range);
    if (!params || canonical(params) === canonical(r.profile.body.devices[range.device].params)) return false;
    submit(id, { ...r, range: undefined }, { kind: "scaling", device: range.device, params }, outcome);
    return true;
  },
  tick() {
    for (const id of Object.keys(store.nodes)) {
      let r = current(id);
      if (!r) continue;
      if (patchBusy(r)) finishPatch(id, r, r.patch!);
      r = store.nodes[id];
      if (r.range && rangeMatch(r, r.range, id)) {
        const range = nextRange(r.range);
        if (range !== r.range) update(id, { ...r, range }, "Analog scaling · " + range.phase);
      }
      const op = r.op;
      if (!op || !["pending_delivery", "pending_ack", "queued"].includes(r.phase)) continue;
      const gate = actionsFor(id, r, true).config_push;
      const held = gate.reason_code === "ota_unresolved" || gate.availability === "blocked";
      if (held && r.phase !== "pending_ack" && op.outcome !== "expired") continue;
      const stage = op.outcome === "expired" ? "expired" : r.phase === "pending_ack" ? op.outcome : "sent";
      const next: Registration = stage === "unknown" ? { ...r, phase: "unknown" } : receive(r, stage);
      const rev = hub.get().installation.nodes[id]?.revision;
      const intervals = next.profile.body.intervals;
      const { applied, channels } = hub.get().installation.nodes[id];
      const change = next.phase === "in_sync" ? op.change : null;
      // Reuse the recorded physical plan only for a params-only update. The
      // hardware wizard must refuse edits it cannot round-trip losslessly.
      const devices = rev && change?.kind === "scaling" ? { ...rev.body.devices,
        [change.device]: { ...rev.body.devices[change.device], params: { ...change.params } } } : rev?.body.devices;
      hub.reflectNode(id, r.generation, {
        ...(change?.kind === "camera" && applied && { applied: { ...applied, camera: change.camera } }),
        ...(change?.kind === "scaling" && { channels: channels.map(c => c.id === change.device ?
          { ...c, data: { state: "never_reported" as const } } : c) }),
        appliedVersion: next.applied,
        ...(rev && next.phase === "in_sync" && { revision: { ...rev, config_version: next.applied,
          body: { ...rev.body, devices: devices!, intervals }, wiring_plan: { ...rev.wiring_plan, config_devices: devices!, config_intervals: intervals } } }), configRejected: next.phase === "rejected",
        configActive: next.phase === "pending_ack" || next.phase === "unknown" });
      if (!op.change) calibrationHub.intervalsApplied(id, r, next);
      update(id, next, `${op.commandId} · ${next.phase} · applied ${next.applied}`);
    }
  },
};
export function hardwareRefusal(id: string) {
  const r = current(id);
  if (!r || patchBusy(r)) return "Wait for confirmed node details.";
  const a = actionsFor(id, r);
  if (!mayChange(r.phase, a) || a.config_push.availability !== "immediate")
    return a.config_validate.reason_message || a.config_push.reason_message || "Wait for the current operation to finish.";
  return null;
}

// P3 owns operation history. Project its exact revision into the P4 cards
// even when the person leaves Apply. Never treat it as an interval POST.
hub.subscribe(() => {
  const state = hub.get();
  if (!state.params.seed?.hardware || state.connectivity !== "connected") return;
  for (const { submission, attempt } of Object.values(state.operations)) {
    if (!submission.edit) continue;
    const { nodeId: id, generation, commandId, configVersion } = attempt;
    const r = current(id);
    const n = state.installation.nodes[id];
    if (!r || !n.revision || generation !== r.generation || configVersion < r.desired ||
        (configVersion === r.desired && r.hardwareCommand !== commandId)) continue;
    const read = hub.readOperation(commandId);
    const view = applyView({ attempt, read });
    const phase: Phase = view.kind === "succeeded" && n.revision.config_version === configVersion ? "in_sync"
      : view.kind === "working" || view.kind === "retrying" ? (read?.reach === "ok" && read.command?.delivery_status === "sent" ? "pending_ack" : "pending_delivery")
      : view.kind === "expired" || view.kind === "rejected" || view.kind === "superseded" ? view.kind : "unknown";
    if (r.hardwareCommand === commandId && r.phase === phase) continue;
    update(id, { ...r, phase, hardwareCommand: commandId, desired: n.desiredVersion!, op: undefined, read: undefined,
      applied: n.revision.config_version, profile: { ...r.profile, ...revisionProfile(n.revision) } }, commandId + " · hardware · " + phase);
  }
});

export function useConfiguration() {
  return useSyncExternalStore(configurationHub.subscribe, configurationHub.get, configurationHub.get);
}
