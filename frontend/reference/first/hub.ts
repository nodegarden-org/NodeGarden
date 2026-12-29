/**
 * The FIXTURE HUB of the first experience: the one place that answers
 * like the hub would, over the fixture adapters in ./fixtures.
 *
 * It lives outside React on purpose. The browser session (wizard draft,
 * cached reads, observed events, rewards) is React state and is lost on a
 * simulated reload; the hub's own records (gardens, nodes, operations)
 * survive it, as a real hub's would. A real browser reload restarts this
 * module too, because the reference has no server: that limitation is
 * stated in the UI, never hidden.
 *
 * Every answer is appended to a trace, so each simulated transition is
 * deterministic and inspectable. No network, MQTT, USB, serial, flash
 * tool, persistent storage or device command is used.
 *
 * Invariants this adapter keeps (P3-R1):
 *  - Apply recomputes the plan from the hub's CURRENT board identity and
 *    evidence and refuses a stale expected fingerprint (409, no revision).
 *  - A simulated flash is recorded for one path and one confirmed board;
 *    other combinations have no fixture and produce no identity.
 *  - Communication after power-up is a fresh announcement after the
 *    person's power marker, never a cached discovery record.
 *  - Each submission carries a request key; reconciliation searches every
 *    persisted attempt, active and terminal.
 *  - The node's current registration and applied revision are hub state,
 *    separate from each attempt's command history.
 *  - Each attempt carries the identity of the configuration it applies
 *    (P3-R2), so a recovered attempt is matched to what it really sends.
 *  - In demo context every installation-changing call is refused here,
 *    at the adapter boundary, whatever page asked.
 *  - A live preview (P3-OE6) is a simulated lease, one viewer per node,
 *    released on every exit. It never creates an event, a snapshot, a
 *    submission or a configuration revision.
 */
import { editConflict, editPreview, sameRuntime, type EditBase, type HardwareSource } from "./model/edit";
import { useSyncExternalStore } from "react";
import type { PlannedDeviceRequest, WiringPlan } from "../../src/api/wiringPlan";
import { applyScenario, expandRead, type ApplyScenario, type OperationRead } from "./fixtures/apply";
import { cameraScenario, type CameraScenario } from "./fixtures/camera";
import { hardwareScenario, type BoardProfileId, type DiscoveredNode, type FlashPath, type FlashResult, type HardwareScenario } from "./fixtures/discovery";
import {
  FIRST_SAMPLE,
  initialInstallation,
  type ExpectedMeasurement,
  type InstallChannel,
  type InstallNode,
  type Installation,
  type InstallationScenarioId,
} from "./fixtures/installation";
import { previewPlan } from "./fixtures/planner";
import { applyView, isTerminalView } from "./model/apply";
import { guardStep } from "./model/guard";
import type { Draft } from "./session";
import { canonical, configIdentity, draftContent } from "./model/submission";

export type CameraSettings = {
  snapshot_resolution: "svga" | "vga";
  stream_resolution: "vga" | "qvga";
  snapshot_interval: number;
  storage_mode: "hub";
};

export type ConfigSubmission = {
  edit?: EditBase;
  nodeId: string;
  /** Client request identity: lets an ambiguous answer be reconciled without sending twice. */
  requestKey: string;
  metadata: { name: string; gardenId: string; systemId: string | null };
  /** The physical-device request and the fingerprint of the plan the person reviewed. */
  sensors: { request: readonly PlannedDeviceRequest[]; expectedFingerprint: string; intervals: Record<string, number> } | null;
  camera: CameraSettings | null;
};

/** One attempt. `configKey`: the identity of the configuration it applies (P3-R2), recorded by the hub. */
export type Attempt = { commandId: string; configVersion: number; generation: number; nodeId: string; fingerprint: string | null; configKey: string };

export type SubmitResult =
  | { status: 201; attempt: Attempt }
  | { status: 409; error: "wiring_plan_changed"; plan: WiringPlan | null; fixture: string | null }
  | { status: 409; error: "config_pending"; active: Attempt }
  | { status: 422; error: "validation"; message: string }
  /** Refused at the adapter: the demo context never changes the installation. */
  | { status: 403; error: "demo_context" }
  /** The request may or may not have reached the hub: reconcile before anything else. */
  | { status: "network_error" }
  | { status: "not_sent" };

type Operation = { attempt: Attempt; scenario: ApplyScenario; index: number; submission: ConfigSubmission; plan: WiringPlan | null };

/** One simulated flash, for one path and one board. `result: null`: no fixture, nothing installed. */
export type FlashRecord = { seq: number; path: FlashPath; board: BoardProfileId; result: FlashResult | null };

/** A node announced itself to the hub (fresh evidence, with its hub sequence). */
export type Announcement = { seq: number; nodeId: string; generation: number; after: "flash" | "power_restored" };

export type HubEvent = {
  seq: number;
  type: "sensor_reading" | "sensor_error" | "capture_ack" | "snapshot_available";
  nodeId: string;
  /** The channel whose canonical state this event changed (none when nothing changed). */
  channelId?: string;
  /** False when the event carried no reconcilable change (e.g. a stale duplicate). */
  changedState: boolean;
};

export type TraceEntry = { seq: number; call: string; answer: string };

/**
 * P4 (`?journey=manage`): an explicit installation for a new fixture hub,
 * replacing the installation scenario. Absent in P3, which is unchanged.
 */
export type HubSeed = { hardware?: HardwareSource; installation: Installation; discovered: readonly DiscoveredNode[] };

export type HubParams = { hardware: string; apply: string; installation: InstallationScenarioId; camera?: string; seed?: HubSeed };

/** How the simulated live relay answered a start (the production categories, CAMERA_RUNTIME_CONTRACT.md §17b). */
export type LiveOpenAnswer = { ok: true } | { ok: false; category: "camera_not_ready" | "node_unreachable" | "stream_in_use" | "stream_connect_failed" | "hub_unavailable" };

export type HubState = {
  params: HubParams;
  /** Reference context of the page: the demo never changes the installation. */
  context: "install" | "demo";
  hardware: HardwareScenario;
  flashes: readonly FlashRecord[];
  connectivity: "connected" | "unavailable";
  installation: Installation;
  /** Discovered nodes the hub knows; board identity may be confirmed by a person. */
  discovered: Readonly<Record<string, DiscoveredNode>>;
  /** Announcements received in this hub's lifetime, in order. */
  announcements: readonly Announcement[];
  /** Nodes a person said they re-powered, waiting to announce themselves. */
  pendingReturns: ReadonlyArray<{ nodeId: string; marker: number }>;
  operations: Readonly<Record<string, Operation>>;
  events: readonly HubEvent[];
  trace: readonly TraceEntry[];
  /** Sequence of the latest hub answer: markers and announcements compare against it. */
  now: number;
  /** How many config submissions reached the hub, per node (duplicate guard evidence). */
  submissions: Readonly<Record<string, number>>;
  /** Camera runtime and live-relay fixture (reference control, switchable without a new hub). */
  camera: CameraScenario;
  /** Simulated live-view leases: one per node, held by this browser (P3-OE6). */
  liveViews: ReadonlyArray<{ nodeId: string; attempt: number }>;
};

function initial(params: HubParams, context: HubState["context"]): HubState {
  const hardware = hardwareScenario(params.hardware);
  return {
    params,
    context,
    hardware,
    flashes: [],
    connectivity: "connected",
    installation: params.seed?.installation ?? initialInstallation(params.installation),
    discovered: Object.fromEntries([...hardware.discovered, ...(params.seed?.discovered ?? [])].map((n) => [n.nodeId, n])),
    announcements: [],
    pendingReturns: [],
    operations: {},
    events: [],
    trace: [],
    now: 0,
    submissions: {},
    camera: cameraScenario(params.camera),
    liveViews: [],
  };
}

/** Which fixture hub this is: operation ids restart with every new hub (reference bookkeeping only). */
let epoch = 0;
let state: HubState = initial({ hardware: "hub_usb", apply: "immediate", installation: "first_run" }, "install");
let seq = 0;
const listeners = new Set<() => void>();

function commit(next: HubState) {
  state = next;
  listeners.forEach((l) => l());
}

function traced(next: HubState, call: string, answer: string): HubState {
  seq += 1;
  return { ...next, now: seq, trace: [...next.trace, { seq, call, answer }].slice(-60) };
}

/** Installation-changing calls are refused in the demo context, at the adapter. */
function refusedInDemo(call: string): boolean {
  if (state.context !== "demo") return false;
  commit(traced(state, call, "refused: demo context (the demo never changes your installation)"));
  return true;
}

export const hub = {
  /** Drop only the confirmed generation from the connected management fixture. */
  retire(id: string, generation: number) {
    if (!state.params.seed || state.context !== "install" ||
        state.installation.nodes[id]?.generation !== generation) return false;
    const nodes = { ...state.installation.nodes };
    const discovered = { ...state.discovered };
    const submissions = { ...state.submissions };
    delete nodes[id];
    delete discovered[id];
    delete submissions[id];
    const keep = (entry: { nodeId: string }) => entry.nodeId !== id;
    commit(traced({ ...state, installation: { ...state.installation, nodes }, discovered, submissions,
      announcements: state.announcements.filter(keep), pendingReturns: state.pendingReturns.filter(keep),
      liveViews: state.liveViews.filter(keep), events: state.events.filter(keep),
      operations: Object.fromEntries(Object.entries(state.operations).filter(([, op]) => keep(op.attempt))),
    }, "Registration ended", id + " · generation " + generation));
    return true;
  },
  /** P4 fixture answers update the shared installation without a setup attempt. */
  reflectNode(id: string, generation: number, facts: Partial<Pick<InstallNode,
    "applied" | "channels" | "revision" | "name" | "gardenId" | "systemId" | "desiredVersion" | "appliedVersion" | "configRejected" | "configActive">>) {
    if (!state.params.seed || state.context !== "install" || state.installation.nodes[id]?.generation !== generation) return;
    commit(withNodeState(state, id, (node) => ({ ...node, ...facts })));
  },

  get: () => state,
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },

  /** Reference control: a new fixture hub for new scenario parameters (the page context is kept). */
  reset(params: HubParams) {
    seq = 0;
    epoch += 1;
    commit(initial(params, state.context));
  },

  /** Reference control: which authored outcome the next submission meets. Keeps every record. */
  epoch(): number {
    return epoch;
  },

  setApplyScenario(apply: string) {
    if (state.params.apply === apply) return;
    commit(traced({ ...state, params: { ...state.params, apply } }, "reference: apply outcome", apply));
  },

  /** Reference control: how the camera reports and how its live relay answers. Keeps every record. */
  setCameraScenario(id: string) {
    if (state.camera.id === id) return;
    const camera = cameraScenario(id);
    commit(traced({ ...state, camera, params: { ...state.params, camera: camera.id } }, "reference: camera runtime", camera.id));
  },

  /** Reference control: the page's context. Explicit leave/enter only. */
  setContext(context: HubState["context"]) {
    if (state.context === context) return;
    commit(traced({ ...state, context }, "reference: context", context));
  },

  setConnectivity(connectivity: "connected" | "unavailable") {
    commit(traced({ ...state, connectivity }, "reference: hub connectivity", connectivity));
  },

  /* ---------------- Setup state and topology ---------------- */

  setupState() {
    const { installation } = state;
    return { setupState: installation.setupState, gardens: installation.gardens.length, nodes: Object.values(installation.nodes).filter((n) => n.provisioning === "provisioned").length };
  },

  /** Persists immediately (UX W09C.03): a cancelled wizard may leave it behind. Null when refused. */
  createGarden(name: string): string | null {
    if (refusedInDemo(`POST /api/gardens {name: "${name}"}`)) return null;
    if (state.connectivity !== "connected") return null;
    const id = uniqueId(slug(name) || "garden", state.installation.gardens.map((g) => g.id));
    const installation = { ...state.installation, gardens: [...state.installation.gardens, { id, name, art: "garden_soil" as const }] };
    commit(traced({ ...state, installation }, `POST /api/gardens {name: "${name}"}`, `201 ${id}`));
    return id;
  },

  createSystem(gardenId: string, name: string): string | null {
    if (refusedInDemo(`POST /api/gardens/${gardenId}/systems {name: "${name}"}`)) return null;
    if (state.connectivity !== "connected") return null;
    const id = uniqueId(slug(name) || "system", state.installation.systems.map((s) => s.id));
    const installation = { ...state.installation, systems: [...state.installation.systems, { id, name, gardenId }] };
    commit(traced({ ...state, installation }, `POST /api/gardens/${gardenId}/systems {name: "${name}"}`, `201 ${id}`));
    return id;
  },

  /* ---------------- Hardware (simulated) ---------------- */

  /**
   * Simulated flash on the person's chosen path, for the board they
   * confirmed. Never touches a device. Only an authored combination
   * installs anything; the nodes it brings up announce themselves as
   * separate answers. Null when refused (demo).
   */
  simulateFlash(request: { path: FlashPath; board: BoardProfileId }): FlashRecord | null {
    const call = `SIMULATED flash via ${request.path} for ${request.board}`;
    if (refusedInDemo(call)) return null;
    if (request.path === "hub_usb" && state.connectivity !== "connected") return null;
    const hubSeesDevice = state.hardware.connection.hubUsb.state === "device_present";
    const fixture = state.hardware.flashes.find((f) => f.path === request.path && f.board === request.board && (f.path !== "hub_usb" || hubSeesDevice));
    if (!fixture) {
      const next = traced(state, call, "reference limitation: no recorded outcome for this path and board; nothing installed, no identity");
      const record: FlashRecord = { seq: next.now, ...request, result: null };
      commit({ ...next, flashes: [...next.flashes, record] });
      return record;
    }
    let next = traced(state, call, fixture.result.derivedNodeId ? `MAC …${fixture.result.macSuffix} → Node ID ${fixture.result.derivedNodeId}` : "installed; no identity link on this path");
    const record: FlashRecord = { seq: next.now, ...request, result: fixture.result };
    next = { ...next, flashes: [...next.flashes, record] };
    for (const n of fixture.after) next = announce(next, { nodeId: n.nodeId, generation: n.registrationGeneration }, "flash", n);
    commit(next);
    return record;
  },

  /** Optional management fixture for a missing report. Contradictions
   * cannot be resolved by claiming a different board in the browser. */
  refreshIdentity(id: string) {
    const report = state.params.seed?.hardware?.report(id);
    const node = state.installation.nodes[id];
    if (state.context !== "install" || state.connectivity !== "connected" || !report || report.nodeId !== id || !node ||
        report.registrationGeneration !== node.generation || report.board.profileId !== node.boardProfileId) return false;
    commit(traced({ ...state, discovered: { ...state.discovered, [id]: report } }, "GET node identity", "Fresh board report for " + id));
    return true;
  },

  /** A person confirmed the board model; recorded as `manual` identity. */
  confirmBoard(nodeId: string, profileId: BoardProfileId): boolean {
    const call = `PUT /api/nodes/${nodeId}/board-identity {${profileId}}`;
    if (refusedInDemo(call) || state.connectivity !== "connected") return false;
    const node = state.discovered[nodeId];
    if (!node) return false;
    const discovered = { ...state.discovered, [nodeId]: { ...node, board: { profileId, source: "manual" as const } } };
    commit(traced({ ...state, discovered }, call, "200 manual"));
    return true;
  },

  /**
   * The person says they reconnected power (testimony). Returns the hub
   * marker after which a fresh announcement counts as the node being back.
   */
  powerRestored(nodeId: string): number | null {
    const call = `person: power restored to ${nodeId}`;
    if (refusedInDemo(call)) return null;
    const next = traced(state, call, "recorded; waiting for a fresh announcement");
    commit({ ...next, pendingReturns: [...next.pendingReturns.filter((p) => p.nodeId !== nodeId), { nodeId, marker: next.now }] });
    return next.now;
  },

  /** First announcement of a node after a marker: fresh evidence only. */
  announcementAfter(nodeId: string, marker: number): Announcement | null {
    return state.announcements.find((a) => a.nodeId === nodeId && a.seq > marker) ?? null;
  },

  /* ---------------- Apply ---------------- */

  submitConfig(submission: ConfigSubmission, reviewed?: Draft): SubmitResult {
    const { nodeId, metadata } = submission;
    if (refusedInDemo(`POST /api/nodes/${nodeId}/config`)) return { status: 403, error: "demo_context" };
    // No transport attempt. Keep earlier placement and command evidence intact.
    if (state.connectivity !== "connected") return { status: "not_sent" };
    const edit = submission.edit;
    if (edit) {
      const existing = state.installation.nodes[nodeId];
      const conflict = editConflict(state, edit);
      const reviewedContent = reviewed?.edit && guardStep("review", reviewed, state).ok && draftContent(reviewed, state);
      if (!reviewedContent || configIdentity(reviewedContent) !== configIdentity(submission) ||
          canonical(reviewedContent.sensors?.intervals) !== canonical(submission.sensors?.intervals) ||
          conflict || edit.nodeId !== nodeId || !existing?.revision || !submission.sensors || submission.camera ||
          existing.name !== metadata.name || existing.gardenId !== metadata.gardenId || existing.systemId !== metadata.systemId ||
          submission.sensors.expectedFingerprint === edit.fingerprint ||
          Object.values(state.operations).some(op => op.submission.requestKey === submission.requestKey)) {
        return { status: 422, error: "validation", message: conflict ?? "Check the applied revision and change the hardware before sending." };
      }
    }
    let scenario = applyScenario(state.params.apply);
    let next: HubState = { ...state, submissions: { ...state.submissions, [nodeId]: (state.submissions[nodeId] ?? 0) + 1 } };
    if (edit && scenario.id === "rejected") {
      const target = submission.sensors!.request[0]?.instance_key;
      scenario = { ...scenario, reads: scenario.reads.map(step => "ack" in step && step.ack === "rejected"
        ? { ...step, ackReason: "sensor_init_failed: " + target } : step) };
    }
    // Metadata is written before the configuration is validated: a real,
    // documented partial effect (UX W09C.14), not rolled back on failure.
    if (!edit) {
      next = withNode(next, nodeId, metadata);
      next = traced(next, `PATCH /api/nodes/${nodeId} {name, garden, system}`, "200 (saved now, independent of the configuration outcome)");
    }

    const active = Object.values(next.operations).find((op) => op.attempt.nodeId === nodeId && !isTerminalOp(op, next));
    if (active) {
      commit(traced(next, `POST /api/nodes/${nodeId}/config`, `409 config_pending (${active.attempt.commandId} v${active.attempt.configVersion})`));
      return { status: 409, error: "config_pending", active: active.attempt };
    }
    // Authored refusals answer the first submission for a node only: after
    // the person corrects the cause, the next submission is created normally.
    const repeat = (next.submissions[nodeId] ?? 0) > 1;
    const known = next.discovered[nodeId];
    const sensors = submission.sensors;
    const changedIdentity = { profileId: "bp_devkit38", source: "manual" } as const;
    const boardChangeRecorded = !!sensors && !!known && (edit ? editPreview(next, edit, sensors.request, true) : previewPlan(changedIdentity, sensors.request, known.discovered)).kind === "plan";
    if ((scenario.submit.kind === "failed_before_command" && repeat) || (scenario.submit.kind === "plan_changed" && (repeat || !boardChangeRecorded))) {
      scenario = applyScenario("delayed");
    }
    if (edit && scenario.submit.kind === "plan_changed" && known?.board.profileId === changedIdentity.profileId) scenario = applyScenario("delayed");
    if (scenario.submit.kind === "plan_changed" && known) {
      // The authored cause: the hub's board identity changed after review (another session).
      next = { ...next, discovered: { ...next.discovered, [nodeId]: { ...known, board: { profileId: changedIdentity.profileId, source: changedIdentity.source } } } };
      if (edit) next = withNodeState(next, nodeId, n => ({ ...n, boardProfileId: changedIdentity.profileId }));
      next = traced(next, `PUT /api/nodes/${nodeId}/board-identity (another session)`, "200 bp_devkit38 manual");
    }

    // The hub recomputes the plan from ITS current board identity and
    // evidence; the reviewed fingerprint must still be that plan's.
    let plan: WiringPlan | null = null;
    if (sensors) {
      const node = next.discovered[nodeId];
      const current = edit ? editPreview(next, edit, sensors.request) : node ? previewPlan(node.board, sensors.request, node.discovered) : null;
      if (!current || current.kind !== "plan" || current.plan.plan_fingerprint !== sensors.expectedFingerprint) {
        const now = current?.kind === "plan" ? current : null;
        commit(traced(next, `POST /api/nodes/${nodeId}/config {expected_plan_fingerprint: ${sensors.expectedFingerprint.slice(0, 12)}…}`, `409 wiring_plan_changed${now ? ` (current ${now.plan.plan_fingerprint.slice(0, 12)}…)` : " (no current plan)"}; no revision, no command`));
        return { status: 409, error: "wiring_plan_changed", plan: now?.plan ?? null, fixture: now?.fixture ?? null };
      }
      plan = current.plan;
      if (edit && sameRuntime(state, edit, plan, sensors.intervals))
        return { status: 422, error: "validation", message: "These settings already exist. No new revision was created." };
    }
    if (scenario.submit.kind === "failed_before_command") {
      commit(traced(next, `POST /api/nodes/${nodeId}/config`, `422 ${scenario.submit.message}`));
      return { status: 422, error: "validation", message: scenario.submit.message };
    }

    const node = next.installation.nodes[nodeId];
    const attempt: Attempt = {
      commandId: `cmd-${(Object.keys(next.operations).length + 1).toString(16).padStart(4, "0")}`,
      configVersion: (node?.desiredVersion ?? node?.appliedVersion ?? 0) + 1,
      generation: node?.generation ?? 1,
      nodeId,
      fingerprint: plan?.plan_fingerprint ?? null,
      configKey: configIdentity(submission),
    };
    next = { ...next, operations: { ...next.operations, [attempt.commandId]: { attempt, scenario, index: 0, submission, plan } } };
    next = withNodeState(next, nodeId, (n) => ({ ...n, desiredVersion: attempt.configVersion, provisioning: n.provisioning === "provisioned" ? n.provisioning : "onboarding" }));
    // The first read may already carry the outcome (immediate confirmation).
    const first = scenario.reads[0];
    if (first) next = applyEffects(next, attempt.commandId, expandRead(first, attempt));
    if (scenario.submit.kind === "config_pending") {
      // Another tab (or an earlier click) already created this attempt.
      next = traced(next, `POST /api/nodes/${nodeId}/config (earlier, other session)`, `201 ${attempt.commandId} v${attempt.configVersion}`);
      commit(traced(next, `POST /api/nodes/${nodeId}/config`, `409 config_pending (${attempt.commandId} v${attempt.configVersion})`));
      return { status: 409, error: "config_pending", active: attempt };
    }
    if (scenario.submit.kind === "response_lost") {
      commit(traced(next, `POST /api/nodes/${nodeId}/config {request ${submission.requestKey}}`, `201 ${attempt.commandId} v${attempt.configVersion} (response lost in transit)`));
      return { status: "network_error" };
    }
    commit(traced(next, `POST /api/nodes/${nodeId}/config {request ${submission.requestKey}}`, `201 ${attempt.commandId} v${attempt.configVersion} gen ${attempt.generation}`));
    return { status: 201, attempt };
  },

  /**
   * Reconciliation after an ambiguous submission: every persisted attempt
   * for the node, active AND terminal, searched by request key. An
   * unreachable hub answers nothing, so the outcome stays unknown.
   */
  reconcileSubmission(nodeId: string, requestKey: string): { reach: "unreachable" } | { reach: "ok"; attempt: Attempt | null } {
    const call = `GET /api/nodes/${nodeId}/config-attempts?request=${requestKey}`;
    if (state.connectivity === "unavailable") {
      commit(traced(state, call, "hub unreachable"));
      return { reach: "unreachable" };
    }
    const op = Object.values(state.operations).find((o) => o.attempt.nodeId === nodeId && o.submission.requestKey === requestKey);
    commit(traced(state, call, op ? `found ${op.attempt.commandId} v${op.attempt.configVersion} (${isTerminalOp(op, state) ? "finished" : "active"})` : "no attempt with this request"));
    return { reach: "ok", attempt: op?.attempt ?? null };
  },

  /** Reads one attempt as the hub reports it now: its command, and the node's current state. */
  readOperation(commandId: string): OperationRead | null {
    return readOperationIn(state, commandId);
  },

  /** The scripted cached read a browser would still hold after a reload. */
  cachedRead(commandId: string): OperationRead | null {
    const op = state.operations[commandId];
    const step = op?.scenario.cachedBeforeReload;
    return op && step ? expandRead(step, op.attempt) : null;
  },

  /** The hub makes progress on its own; the page only observes it. */
  advance(commandId: string) {
    const op = state.operations[commandId];
    if (!op || isTerminalOp(op, state)) return;
    const index = Math.min(op.index + 1, op.scenario.reads.length - 1);
    let next: HubState = { ...state, operations: { ...state.operations, [commandId]: { ...op, index } } };
    next = applyEffects(next, commandId, expandRead(op.scenario.reads[index], op.attempt));
    const read = composeRead(next, next.operations[commandId]);
    commit(traced(next, `hub progress ${commandId}`, describeRead(read)));
  },

  /** Other hub work on its own pace: nodes a person re-powered announce themselves. */
  tick() {
    if (state.connectivity === "unavailable" || state.pendingReturns.length === 0) return;
    let next = state;
    for (const p of state.pendingReturns) {
      const known = next.discovered[p.nodeId];
      if (!known) continue;
      const generation = next.installation.nodes[p.nodeId]?.generation ?? known.registrationGeneration;
      next = announce(next, { nodeId: p.nodeId, generation }, "power_restored", known);
    }
    commit({ ...next, pendingReturns: [] });
  },

  isTerminal(commandId: string): boolean {
    const op = state.operations[commandId];
    return !op || isTerminalOp(op, state);
  },

  /* ---------------- First data (explicit fixture events) ---------------- */

  deliver(nodeId: string, type: HubEvent["type"], options: { unreconcilable?: boolean; generation?: number } = {}) {
    const node = state.installation.nodes[nodeId];
    if (!node || (options.generation !== undefined && node.generation !== options.generation) || refusedInDemo(`WS ${type} ${nodeId}`)) return;
    let changedNode: InstallNode = node;
    let channelId: string | undefined;
    if (!options.unreconcilable) {
      if (type === "sensor_reading" || type === "sensor_error") {
        const target = node.channels.find((c) => c.data.state === "never_reported" || c.data.state === "failed") ?? node.channels[0];
        if (target) {
          const sibling = node.channels.filter((c) => c.instanceKey === target.instanceKey);
          const channels = node.channels.map((c) => (sibling.includes(c) ? { ...c, data: type === "sensor_error" ? failed() : sample(c) } : c));
          // The same canonical data again is no change (a repeated report).
          if (JSON.stringify(channels) !== JSON.stringify(node.channels)) {
            changedNode = { ...node, channels };
            channelId = target.id;
          }
        }
      }
      if (type === "snapshot_available") {
        changedNode = { ...node, snapshots: [...node.snapshots, { id: `snap-${node.snapshots.length + 1}`, storedAt: "10:41 UTC", resolution: node.applied?.camera?.snapshot_resolution.toUpperCase() ?? "SVGA", bytes: 25210, file: "stored" }] };
      }
    }
    const changedState = changedNode !== node;
    const event: HubEvent = { seq: state.events.length + 1, type, nodeId, channelId, changedState };
    const installation = { ...state.installation, nodes: { ...state.installation.nodes, [nodeId]: changedNode } };
    commit(traced({ ...state, installation, events: [...state.events, event] }, `WS ${type} ${nodeId}${channelId ? ` ${channelId}` : ""}`, changedState ? "hub state changed" : "no reconcilable change"));
  },

  /* ---------------- Live preview (simulated, P3-OE6) ---------------- */

  /**
   * A viewer asks to start a live view. The answer follows the production
   * order: hub reachable, node reachable, camera ready, then the relay
   * (one viewer per node). No stream is opened: the lease is a record.
   */
  openLive(nodeId: string, attempt: number): LiveOpenAnswer {
    const call = `GET /api/nodes/${nodeId}/camera/stream (simulated, attempt ${attempt})`;
    if (refusedInDemo(call)) return { ok: false, category: "camera_not_ready" };
    const node = state.installation.nodes[nodeId];
    const answer: LiveOpenAnswer =
      state.connectivity === "unavailable" ? { ok: false, category: "hub_unavailable" }
        : !node?.applied?.camera || node.provisioning !== "provisioned" ? { ok: false, category: "camera_not_ready" }
          : !state.camera.reachable ? { ok: false, category: "node_unreachable" }
            : state.camera.runtime?.state !== "ready" ? { ok: false, category: "camera_not_ready" }
              : state.liveViews.some((v) => v.nodeId === nodeId) || state.camera.live === "stream_in_use" ? { ok: false, category: "stream_in_use" }
                : state.camera.live === "stream_connect_failed" ? { ok: false, category: "stream_connect_failed" }
                  : { ok: true };
    if (state.connectivity === "unavailable") return answer; // nothing reached the hub, nothing traced
    const liveViews = answer.ok ? [...state.liveViews, { nodeId, attempt }] : state.liveViews;
    commit(traced({ ...state, liveViews }, call, answer.ok ? "live view lease granted (no network, fixture frame)" : answer.category));
    return answer;
  },

  /** The viewer left: the lease is released. Idempotent. */
  closeLive(nodeId: string) {
    if (!state.liveViews.some((v) => v.nodeId === nodeId)) return;
    commit(traced({ ...state, liveViews: state.liveViews.filter((v) => v.nodeId !== nodeId) }, `close live view ${nodeId} (simulated)`, "lease released"));
  },
};

/** The same read, from a given hub state (pages render from the state they subscribed to). */
export function readOperationIn(s: HubState, commandId: string): OperationRead | null {
  const op = s.operations[commandId];
  return op ? composeRead(s, op) : null;
}

export function useHub(): HubState {
  return useSyncExternalStore(hub.subscribe, hub.get, hub.get);
}

/* ---------------- Internals ---------------- */

function announce(s: HubState, a: { nodeId: string; generation: number }, after: Announcement["after"], node: DiscoveredNode): HubState {
  const next = traced(s, `WS node announced ${a.nodeId}`, `gen ${a.generation} (${after === "flash" ? "after flashing" : "after power was restored"})`);
  const announcement: Announcement = { seq: next.now, nodeId: a.nodeId, generation: a.generation, after };
  return {
    ...next,
    announcements: [...next.announcements, announcement],
    discovered: { ...next.discovered, [a.nodeId]: { ...(next.discovered[a.nodeId] ?? node), lastSeen: "just now", announcedSeq: next.now } },
  };
}

/**
 * The read of one attempt: the attempt's own command record (its authored
 * history) and the node's CURRENT registration and configuration state.
 */
function composeRead(s: HubState, op: Operation): OperationRead {
  if (s.connectivity === "unavailable") return { reach: "unreachable" };
  const authored = expandRead(op.scenario.reads[Math.min(op.index, op.scenario.reads.length - 1)], op.attempt);
  if (authored.reach !== "ok") return authored;
  const node = s.installation.nodes[op.attempt.nodeId];
  if (!node) return authored;
  const desired = node.desiredVersion ?? 0;
  const c = authored.command;
  return {
    reach: "ok",
    command: c,
    config: {
      generation_id: node.generation,
      desired_version: desired,
      applied_version: node.appliedVersion,
      sync_status: node.appliedVersion !== null && node.appliedVersion === desired ? "in_sync" : c?.ack_status === "rejected" ? "rejected" : c?.delivery_status === "sent" ? "pending_ack" : "pending_delivery",
      confirmation_source: node.appliedVersion !== null ? node.confirmation : null,
    },
    node: { provisioning_state: node.provisioning, registration_generation: node.generation },
  };
}

function isTerminalOp(op: Operation, s: HubState): boolean {
  const read = composeRead(s, op);
  if (read.reach !== "ok") return false;
  return isTerminalView(applyView({ attempt: op.attempt, read }));
}

/**
 * The hub's own progress for one authored step, applied to the node's
 * current state. Idempotent. A step of an attempt from an older
 * registration never changes the current one.
 */
function applyEffects(s: HubState, commandId: string, read: OperationRead): HubState {
  const op = s.operations[commandId];
  if (read.reach !== "ok") return s;
  const nodeId = op.attempt.nodeId;
  const node = s.installation.nodes[nodeId];
  if (!node || node.generation !== op.attempt.generation) return s;

  if (read.node.registration_generation !== op.attempt.generation) {
    // The node re-registered: a new generation, back to discovered, no current configuration.
    const discoveredNode = s.discovered[nodeId];
    const moved: InstallNode = { ...node, provisioning: "discovered", generation: read.node.registration_generation, desiredVersion: null, appliedVersion: null, confirmation: null };
    return {
      ...s,
      installation: { ...s.installation, nodes: { ...s.installation.nodes, [nodeId]: moved } },
      discovered: discoveredNode ? { ...s.discovered, [nodeId]: { ...discoveredNode, registrationGeneration: read.node.registration_generation } } : s.discovered,
    };
  }

  let updated: InstallNode = node;
  if (read.config.desired_version > op.attempt.configVersion) {
    // Another session's newer revision is now the current desired one.
    updated = { ...updated, desiredVersion: Math.max(updated.desiredVersion ?? 0, read.config.desired_version) };
  }
  const source = read.config.confirmation_source;
  const edit = op.submission.edit;
  const qualifies = edit
    ? !!op.plan && commandId === op.attempt.commandId && op.attempt.nodeId === edit.nodeId &&
      op.attempt.configVersion === edit.desired + 1 && op.attempt.generation === edit.generation &&
      edit.applied === node.appliedVersion && op.attempt.configKey === configIdentity(op.submission) &&
      op.plan.plan_fingerprint === op.attempt.fingerprint && op.plan.node_id === nodeId &&
      applyView({ attempt: op.attempt, read }).kind === "succeeded"
    : source === "traffic_observed" || (source === "cmd_ack" && read.command?.ack_status === "applied");
  if (edit) updated = { ...updated, configActive: !isTerminalView(applyView({ attempt: op.attempt, read })),
    configRejected: read.command?.ack_status === "rejected" };
  if (read.config.applied_version === op.attempt.configVersion && read.node.provisioning_state === "provisioned" && qualifies && updated.desiredVersion === op.attempt.configVersion) {
    const plan = op.plan;
    // Existing measurement data and stored snapshots are the hub's history;
    // a configuration keeps what still exists under the same identity.
    // The applied configuration's expected measurement identities, then the channel inventory for them.
    const expected: ExpectedMeasurement[] = plan ? plan.devices.flatMap((d) => d.provides.map((p) => ({ id: p.measurement_id, measurement: p.measurement, instanceKey: d.instance_key }))) : [];
    const prior = new Map(node.channels.map((c) => [`${c.instanceKey}|${c.id}`, c]));
    const channels: InstallChannel[] = expected.map((e) => prior.get(`${e.instanceKey}|${e.id}`) ?? { ...e, data: { state: "never_reported" as const } });
    updated = {
      ...updated,
      provisioning: "provisioned",
      appliedVersion: op.attempt.configVersion,
      confirmation: source,
      ...(edit && plan && {
        revision: { generation: node.generation, config_version: op.attempt.configVersion, origin: "user_edit",
          body: { ...edit.settings, devices: plan.config_devices, intervals: plan.config_intervals }, wiring_plan: plan },
      }),
      applied: { sensors: plan?.devices.length ?? 0, expected, camera: op.submission.camera },
      channels,
      contact: "ok",
    };
    return { ...s, installation: { ...s.installation, setupState: "completed", nodes: { ...s.installation.nodes, [nodeId]: updated } } };
  }
  return updated === node ? s : { ...s, installation: { ...s.installation, nodes: { ...s.installation.nodes, [nodeId]: updated } } };
}

function withNode(s: HubState, nodeId: string, metadata: ConfigSubmission["metadata"]): HubState {
  const existing = s.installation.nodes[nodeId];
  const discovered = s.discovered[nodeId];
  const base: InstallNode = existing ?? {
    nodeId,
    name: metadata.name,
    gardenId: metadata.gardenId,
    systemId: metadata.systemId,
    boardProfileId: discovered?.board.profileId ?? "unknown",
    provisioning: "discovered",
    generation: discovered?.registrationGeneration ?? 1,
    desiredVersion: null,
    appliedVersion: null,
    confirmation: null,
    applied: null,
    channels: [],
    snapshots: [],
    contact: "ok",
  };
  const node = { ...base, name: metadata.name, gardenId: metadata.gardenId, systemId: metadata.systemId, boardProfileId: discovered?.board.profileId ?? base.boardProfileId };
  return { ...s, installation: { ...s.installation, nodes: { ...s.installation.nodes, [nodeId]: node } } };
}

function withNodeState(s: HubState, nodeId: string, change: (n: InstallNode) => InstallNode): HubState {
  const node = s.installation.nodes[nodeId];
  if (!node) return s;
  return { ...s, installation: { ...s.installation, nodes: { ...s.installation.nodes, [nodeId]: change(node) } } };
}

function sample(channel: InstallChannel): InstallChannel["data"] {
  const value = FIRST_SAMPLE[channel.measurement];
  if (!value) return { state: "raw_only", at: "10:41 UTC", needs: "calibration" };
  if ("raw" in value) return { state: "raw_only", at: "10:41 UTC", needs: value.raw };
  return { state: "reported", display: value.display, value: value.value, at: "10:41 UTC" };
}

function failed(): InstallChannel["data"] {
  return { state: "failed", error: "sensor_read_failed", at: "10:41 UTC" };
}

function describeRead(read: OperationRead): string {
  if (read.reach !== "ok") return "hub unreachable";
  if (!read.command) return `404 for generation (node at gen ${read.node.registration_generation})`;
  const c = read.command;
  return `${c.delivery_status}${c.ack_status ? ` ack=${c.ack_status}` : ""}${c.failure_reason ? ` (${c.failure_reason})` : ""} · attempts ${c.delivery_attempts} · applied v${read.config.applied_version ?? "–"} (${read.config.confirmation_source ?? "–"}) · ${read.node.provisioning_state}`;
}

function slug(name: string): string {
  return name.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40);
}

function uniqueId(base: string, taken: readonly string[]): string {
  let id = base;
  for (let n = 2; taken.includes(id); n += 1) id = `${base}-${n}`;
  return id;
}
