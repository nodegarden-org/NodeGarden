/**
 * Completion handoff and First Reading Reward (UX W09C.15–16). Pure.
 *
 * Provisioning success and first data are separate events. The reward is
 * the live, observed arrival of the FIRST qualifying reading of a node
 * this session handed off: a `sensor_reading` event, seen in this session
 * after the handoff, that changed one of the node's channels, where a
 * following canonical read shows that channel now holds a valid reading
 * or a raw signal, and where no channel of the node had qualifying data
 * at the handoff. A drop in "never reported" alone is not enough: a
 * sensor error also ends "never reported".
 *
 * Never a reward from: a `sensor_error`, an event that changed nothing,
 * a timer, a reload or remount (the session starts empty), data already
 * present at handoff, another node's event, or a node this session did
 * not set up. Each node is rewarded at most once per session. A raw
 * signal is rewarded as a raw signal: it says nothing about calibration.
 *
 * Camera (target extension, O09): a first stored snapshot qualifies only
 * when `snapshot_available` was seen AND the read shows a validated stored
 * resource (file and metadata). A capture acknowledgement never does.
 */
import type { HubEvent } from "../hub";
import type { InstallMeasurementState, InstallNode } from "../fixtures/installation";

export type NodeEvidence = {
  nodeId: string;
  provisioned: boolean;
  contact: "ok" | "no_contact" | "unknown";
  expected: number;
  neverReported: number;
  failed: number;
  /** Canonical state per channel id. */
  channels: Readonly<Record<string, InstallMeasurementState["state"]>>;
  snapshots: number;
  camera: boolean;
};

export function evidenceOf(node: InstallNode, hubUp: boolean): NodeEvidence {
  return {
    nodeId: node.nodeId,
    provisioned: node.provisioning === "provisioned",
    contact: hubUp ? node.contact : "unknown",
    expected: node.channels.length,
    neverReported: node.channels.filter((c) => c.data.state === "never_reported").length,
    failed: node.channels.filter((c) => c.data.state === "failed").length,
    channels: Object.fromEntries(node.channels.map((c) => [c.id, c.data.state])),
    snapshots: node.snapshots.filter((s) => s.file === "stored").length,
    camera: !!node.applied?.camera,
  };
}

/** A valid reading or a raw signal (uncalibrated, but data). Errors and absence are not. */
export const qualifyingData = (state: InstallMeasurementState["state"] | undefined) => state === "reported" || state === "raw_only";

/** Warm "waiting for first reading" only on qualifying evidence (OVERVIEW_ENTRY_STATE §7). */
export function waitingQualifies(e: NodeEvidence): boolean {
  return e.provisioned && e.contact === "ok" && e.expected > 0 && e.neverReported === e.expected && e.failed === 0;
}

export type RewardKind = "reading" | "snapshot";
/** `raw`: the first reading is a raw signal that still needs calibration or scaling. */
export type Reward = { nodeId: string; kind: RewardKind; eventSeq: number; raw?: boolean };
/** Stable identity of one reward: its node and the event that earned it. */
export const rewardId = (r: Reward) => `${r.nodeId}:${r.eventSeq}`;

type Pending = { kind: RewardKind; seq: number; channelId?: string };

export type RewardSession = {
  /** Nodes handed off by "Go to my garden" in THIS session (attribution). */
  attributed: readonly string[];
  /** Evidence when this session first observed each attributed node. */
  baseline: Readonly<Record<string, NodeEvidence>>;
  /** Last event sequence this session has processed. */
  lastSeq: number;
  /** Data events seen live in this session, per node, awaiting reconciliation. */
  pending: Readonly<Record<string, Pending>>;
  rewarded: readonly string[];
};

/** A new session (page load or remount) starts empty: nothing replays. */
export const newSession = (lastSeq: number): RewardSession => ({ attributed: [], baseline: {}, lastSeq, pending: {}, rewarded: [] });

/** Handoff from successful setup: attribute the node and record its state now. */
export function attribute(s: RewardSession, e: NodeEvidence): RewardSession {
  if (s.attributed.includes(e.nodeId)) return s;
  return { ...s, attributed: [...s.attributed, e.nodeId], baseline: { ...s.baseline, [e.nodeId]: e } };
}

/**
 * Consume new events, then reconcile against the current canonical
 * evidence. Returns at most one reward per node, ever, per session.
 */
export function observe(s: RewardSession, events: readonly HubEvent[], evidence: Readonly<Record<string, NodeEvidence>>): { session: RewardSession; rewards: Reward[] } {
  const pending: Record<string, Pending> = { ...s.pending };
  for (const ev of events) {
    if (ev.seq <= s.lastSeq || !s.attributed.includes(ev.nodeId) || !ev.changedState) continue;
    // Only a data event that changed one named channel can be a first reading.
    if (ev.type === "sensor_reading" && ev.channelId) pending[ev.nodeId] ??= { kind: "reading", seq: ev.seq, channelId: ev.channelId };
    if (ev.type === "snapshot_available") pending[ev.nodeId] ??= { kind: "snapshot", seq: ev.seq };
    // sensor_error and capture_ack never start a reward.
  }
  const rewards: Reward[] = [];
  const rewarded = [...s.rewarded];
  for (const [nodeId, p] of Object.entries(pending)) {
    const before = s.baseline[nodeId];
    const now = evidence[nodeId];
    // Reconciled either way: an event without a confirmed change is spent.
    delete pending[nodeId];
    if (!before || !now || rewarded.includes(nodeId)) continue;
    const hadData = Object.values(before.channels).some(qualifyingData);
    const channelNow = p.channelId ? now.channels[p.channelId] : undefined;
    const firstReading = p.kind === "reading" && before.expected > 0 && !hadData && before.channels[p.channelId!] !== undefined && !qualifyingData(before.channels[p.channelId!]) && qualifyingData(channelNow);
    const firstSnapshot = p.kind === "snapshot" && before.camera && before.snapshots === 0 && now.snapshots > 0;
    if (firstReading) {
      rewards.push({ nodeId, kind: "reading", eventSeq: p.seq, raw: channelNow === "raw_only" });
      rewarded.push(nodeId);
    } else if (firstSnapshot) {
      rewards.push({ nodeId, kind: "snapshot", eventSeq: p.seq });
      rewarded.push(nodeId);
    }
  }
  const lastSeq = Math.max(s.lastSeq, ...events.map((e) => e.seq));
  return { session: { ...s, pending, rewarded, lastSeq }, rewards };
}

/**
 * Visible duration of the historical in-page reward banner (~3.8 s). Kept
 * as that record; the floating notification (P3-OE5) uses
 * REWARD_NOTIFICATION_MS. Neither creates state.
 */
export const REWARD_VISIBLE_MS = 3800;
/**
 * Floating First Reading notification (P3-OE5): long enough to read two
 * short lines and reach the dismiss button. The timer pauses while the
 * notification has focus or a pointer on it.
 */
export const REWARD_NOTIFICATION_MS = 7000;

/**
 * Notification copy. It names one node and never the whole Garden: one
 * new node reporting doesn't make a Garden "live". A raw signal stays a
 * raw signal, and a snapshot is named only once it is stored.
 */
export function rewardCopy(r: Reward, nodeName: string): { title: string; body: string } {
  if (r.kind === "snapshot") return { title: "Your first snapshot is in.", body: `Received from ${nodeName}. Stored on your hub.` };
  if (r.raw) return { title: "Your first signal is in.", body: `Raw signal from ${nodeName}. Calibrate it on its Node page before the values mean anything.` };
  return { title: "Your first reading is in.", body: `Received from ${nodeName}.` };
}

/**
 * The completion screen's first-data line (P3-OE5), from the node's
 * canonical evidence now. It promises nothing it can't see: "will arrive"
 * only while readings are expected and none has failed; a reading or a
 * stored snapshot already there is said as such; a reported sensor
 * problem is named instead of a promise. Null: nothing to say.
 */
export type CompletionReadings = { kind: "pending" | "received" | "raw_received" | "problem" | "snapshot_pending" | "snapshot_stored"; text: string };
export function completionReadings(e: NodeEvidence): CompletionReadings | null {
  if (e.expected > 0) {
    const states = Object.values(e.channels);
    if (states.some((s) => s === "reported")) return { kind: "received", text: "Your first readings have arrived." };
    if (states.some((s) => s === "raw_only")) return { kind: "raw_received", text: "Its first raw signal has arrived. It needs calibrating before the values mean anything." };
    if (e.failed > 0) return { kind: "problem", text: "Your node reported a sensor problem instead of a reading. Its Node page shows which one." };
    return { kind: "pending", text: "Your first readings will arrive automatically." };
  }
  if (e.camera) {
    return e.snapshots > 0
      ? { kind: "snapshot_stored", text: "Its first snapshot is stored on your hub." }
      : { kind: "snapshot_pending", text: "Its first snapshot will arrive automatically." };
  }
  return null;
}
