/**
 * The OTA answers of the management reference's fixture hub, composed
 * from the Hub's own answers (P4.2, decision D-9).
 *
 * `ota-hub.json` is written by hub/tests/test_alpha_p4_ota_fixtures.py from
 * the real OTA routes: one live v1 node per readiness, one operation per
 * lifecycle state, request results, the artifact conditions and the
 * re-anchor answers. This module only REBINDS those answers to the
 * Workshop's installation: node identity and the runtime facts the hub
 * keeps per node (name, firmware labels, connectivity, power), operation
 * identities, the request key, and timestamps (shifted, so a phase keeps
 * its recorded spacing). Every state, reason code, explanation, outcome,
 * verdict and recovery answer is the Hub's, verbatim. `is_current` is
 * recomputed with the Hub's own label rule (ota/api.py), because the
 * labels are the seed's. Nothing here decides eligibility.
 *
 * Pure. Reference only: no network, no device command.
 */
import type {
  OtaFirmwareManifest,
  OtaNodeStatus,
  OtaOperationDetail,
  OtaOperationSummary,
  OtaReanchorResponse,
  OtaStatus,
  OtaUpdateResponse,
  OtaUpdateResult,
  OtaUploadResponse,
  OtaV1Verdict,
} from "../../../src/api/firmware";
import closedGateUpdate from "../../../src/api/__fixtures__/ota-update-closed-gate.json";
import fixture from "../fixtures/ota-hub.json";

/** Hub-wide artifact conditions the hub test produced. */
export type ArtifactCondition = "ota_ready" | "ota_ready_next" | "usb_only" | "absent" | "store_degraded" | "store_failed";
/** Node readiness cases the hub test produced (one live v1 node each). */
export type NodeCase =
  | "eligible" | "current" | "legacy" | "battery" | "stale" | "config_pending"
  | "fenced_reanchor" | "fenced_refused" | "reanchored" | "op_seq_exhausted"
  | "journal_not_ready" | "image_unconfirmed";
/** Operation states the hub test drove, plus the node's "already running" claim. */
export type OpState =
  | "queued" | "dispatched" | "downloading" | "installed" | "verifying" | "succeeded"
  | "unknown" | "rolled_back" | "failed" | "declined" | "expired" | "cancelled" | "abandoned"
  | "declined_already_current";

export type HubError = { status: number; body: { detail: { error: string; message: string } } };

type Fixture = {
  status: Record<ArtifactCondition | "closed_gate", OtaStatus>;
  nodes: Record<NodeCase, OtaNodeStatus>;
  reject: Record<string, OtaUpdateResult>;
  operations: Record<OpState, { node: OtaNodeStatus; detail: OtaOperationDetail; node_after_report?: OtaNodeStatus }>;
  update: {
    created: OtaUpdateResponse;
    replayed: OtaUpdateResponse;
    idempotency_conflict: HubError;
    rejected_in_progress: OtaUpdateResponse;
    rejected_unknown: OtaUpdateResponse;
  };
  reanchor: { accepted: OtaReanchorResponse; not_fenced: HubError; no_live_session: HubError };
  upload: { compatible: OtaUploadResponse; usb_only: OtaUploadResponse };
  /** A v1 or legacy node asked to install a stored file without an OTA identity (P4.2-OE1). */
  reject_usb: Record<string, OtaUpdateResult>;
  library: LibraryFixture;
};

/** One stored artifact as the hub test recorded it (P4.2-OE1; no production route lists these yet). */
export type StoredArtifactRecord = {
  manifest: OtaFirmwareManifest;
  /** The upload answer's early verdict (`ota_v1`), when the file arrived. */
  upload_ota_v1: OtaV1Verdict;
  /** `operations.bind_artifact`: what a request naming this SHA-256 is checked against. */
  binding: { size: number; v1_incompatibility: string | null };
};

export type UploadAnswerKey = "compatible" | "usb_only";
export type UploadRefusalKey = "identity_conflict" | "invalid_firmware" | "too_large" | "store_unverified";

type LibraryFixture = {
  current_sha256: string;
  artifacts: StoredArtifactRecord[];
  status: OtaStatus;
  requests: { older: OtaUpdateResponse; rebuild: OtaUpdateResponse; usb_older: OtaUpdateResponse; unknown: HubError };
  after_upload: Record<UploadAnswerKey, { upload: OtaUploadResponse; status: OtaStatus }>;
  after_upload_degraded: Record<UploadAnswerKey, { upload: OtaUploadResponse; status: OtaStatus }>;
  upload_refused: Record<UploadRefusalKey, HubError & { body: { detail: { max_bytes?: number } } }>;
};

export const OTA_FIXTURE = fixture as unknown as Fixture;
/** The hub test's node, which every template describes. */
export const TEMPLATE_NODE = OTA_FIXTURE.nodes.eligible.node_id;

/** How an operation the reference creates travels through the Hub's states. */
export type Outcome = "success" | "unknown" | "rolled_back" | "failed" | "declined" | "already_claim" | "expired" | "cancelled" | "abandoned";
export const OUTCOME_SCRIPTS: Record<Outcome, readonly OpState[]> = {
  success: ["queued", "dispatched", "downloading", "installed", "verifying", "succeeded"],
  unknown: ["queued", "dispatched", "unknown"],
  rolled_back: ["queued", "dispatched", "downloading", "installed", "rolled_back"],
  failed: ["queued", "dispatched", "downloading", "failed"],
  declined: ["queued", "dispatched", "declined"],
  already_claim: ["queued", "dispatched", "declined_already_current"],
  expired: ["queued", "expired"],
  cancelled: ["queued", "cancelled"],
  abandoned: ["queued", "dispatched", "abandoned"],
};

/** The runtime facts the hub keeps for a node (the seed's, as the Workshop shows them). */
export type NodeFacts = {
  nodeId: string;
  name: string;
  fw: string | null;
  fwBuild: string | null;
  connectivity: string;
  power: "wired" | "battery";
  battery: number | null;
  board: string;
};

/** One operation the fixture hub holds. */
export type OpRecord = {
  nodeId: string;
  /** Stable per fixture hub: the source of the operation and command identities. */
  seq: number;
  requestKey: string | null;
  script: readonly OpState[];
  step: number;
  /** ISO time the hub created it. */
  createdAt: string;
  /** The artifact the request named (the hub's recorded 0.2.3 when absent). */
  artifact?: ArtifactIdentity;
};

export type ArtifactIdentity = { sha256: string; version: string; build_hash: string };

export const opState = (op: OpRecord): OpState => op.script[Math.min(op.step, op.script.length - 1)];
const summaryState = (s: OpState) => (s === "declined_already_current" ? "declined" : s);
/** Still the node's pending operation (active, or unresolved and blocking). */
export function isPending(op: OpRecord): boolean {
  return OTA_FIXTURE.operations[opState(op)].node.pending_ota !== null;
}

const hex = (seed: number, len: number) => {
  let x = (seed * 2654435761) >>> 0;
  let out = "";
  while (out.length < len) {
    x = (x * 1103515245 + 12345) >>> 0;
    out += x.toString(16).padStart(8, "0");
  }
  return out.slice(0, len);
};
export const operationIdOf = (seq: number) => `ota_${hex(seq, 32)}`;
const commandIdOf = (seq: number) => `cmd_${hex(seq + 7919, 16)}`;
const generationOf = (nodeId: string) => `gen_${hex([...nodeId].reduce((a, c) => a * 31 + c.charCodeAt(0), 7), 32)}`;

const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$/;
const isoOut = (ms: number) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");

/** A copy with every timestamp moved by `ms`, so recorded phase spacing is kept. */
function shiftTimes<T>(value: T, ms: number): T {
  if (typeof value === "string") return (ISO.test(value) ? isoOut(Date.parse(value) + ms) : value) as T;
  if (Array.isArray(value)) return value.map((v) => shiftTimes(v, ms)) as T;
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, shiftTimes(v, ms)])) as T;
  }
  return value;
}

const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v)) as T;

/** The Hub's summary of one operation in its current state, rebound to this node and request. */
export function summaryOf(op: OpRecord): OtaOperationSummary {
  const t = OTA_FIXTURE.operations[opState(op)];
  const source = t.node.pending_ota ?? t.node.latest_terminal_ota!;
  const shifted = shiftTimes(clone(source), Date.parse(op.createdAt) - Date.parse(source.created_at));
  return {
    ...shifted,
    ...(op.artifact ? { artifact_sha256: op.artifact.sha256, target_version: op.artifact.version, target_build_hash: op.artifact.build_hash } : {}),
    state: summaryState(opState(op)) as OtaOperationSummary["state"],
    operation_id: operationIdOf(op.seq),
    command_id: source.command_id ? commandIdOf(op.seq) : null,
    node_generation: source.node_generation ? generationOf(op.nodeId) : null,
  };
}

/** `GET /api/ota/operations/{id}`, rebound. */
export function detailOf(op: OpRecord, facts: NodeFacts): OtaOperationDetail {
  const t = OTA_FIXTURE.operations[opState(op)].detail;
  const d = shiftTimes(clone(t), Date.parse(op.createdAt) - Date.parse(t.timestamps.created_at ?? t.events[t.events.length - 1]?.recorded_at ?? op.createdAt));
  return {
    ...d,
    operation_id: operationIdOf(op.seq),
    node_id: facts.nodeId,
    node_generation: d.node_generation ? generationOf(op.nodeId) : null,
    command_id: d.command_id ? commandIdOf(op.seq) : null,
    request_key: op.requestKey,
    artifact: op.artifact ? { ...d.artifact, ...op.artifact } : d.artifact,
    from_firmware: { version: facts.fw, build_hash: facts.fwBuild },
    target_policy: { ...d.target_policy, board_profile_id: facts.board },
  };
}

/** The hub's artifact identity in a status answer (null when none is available). */
export function artifactOf(status: OtaStatus) {
  return status.current_firmware ? { sha256: status.current_firmware.sha256, version: status.current_firmware.version, build_hash: status.current_firmware.build_hash } : null;
}

/** The template whose hub answer describes this node now. */
function baseTemplate(kase: NodeCase, current: OpRecord | null, gateOpen: boolean): OtaNodeStatus {
  if (!gateOpen) return OTA_FIXTURE.status.closed_gate.nodes[0];
  if (current) {
    const t = OTA_FIXTURE.operations[opState(current)];
    return opState(current) === "succeeded" && t.node_after_report ? t.node_after_report : t.node;
  }
  return OTA_FIXTURE.nodes[kase];
}

/** One node's entry of `GET /api/ota`, rebound to the seed's facts. */
export function nodeEntry(facts: NodeFacts, kase: NodeCase, ops: { current: OtaRecordPair["current"]; last: OtaRecordPair["last"] }, status: OtaStatus, gateOpen: boolean, now: string = FALLBACK_NOW): OtaNodeStatus {
  const base = clone(baseTemplate(kase, ops.current, gateOpen));
  const artifact = artifactOf(status);
  const running = base.ota_session?.running as Record<string, unknown> | null | undefined;
  // A report of the hub's own artifact keeps its labels; any other image carries the seed's.
  const reportsArtifact = running && typeof running.app_sha256 === "string" && running.app_sha256 === OTA_FIXTURE.status.ota_ready.current_firmware?.sha256;
  // After a confirmed install the node reports the artifact that operation named.
  const installed = reportsArtifact && ops.current?.artifact && opState(ops.current) === "succeeded" ? ops.current.artifact : null;
  if (running && installed) Object.assign(running, { app_sha256: installed.sha256, fw_version: installed.version, fw_build_hash: installed.build_hash });
  const fw = installed ? { version: installed.version, build: installed.build_hash }
    : reportsArtifact ? { version: OTA_FIXTURE.status.ota_ready.current_firmware!.version, build: OTA_FIXTURE.status.ota_ready.current_firmware!.build_hash }
      : { version: facts.fw, build: facts.fwBuild };
  if (running && !reportsArtifact) Object.assign(running, { fw_version: facts.fw, fw_build_hash: facts.fwBuild });
  const pending = ops.current && isPending(ops.current) ? summaryOf(ops.current) : null;
  const finished = ops.current && !pending ? summaryOf(ops.current) : ops.last ? summaryOf(ops.last) : null;
  const reasons = base.ota_eligibility.reason_codes;
  return {
    ...base,
    node_id: facts.nodeId,
    name: facts.name,
    fw_version: fw.version,
    fw_build_hash: fw.build,
    // The Hub's label rule (ota/api.py get_ota_status).
    is_current: artifact !== null && fw.version === artifact.version && fw.build === artifact.build_hash,
    connectivity_status: facts.connectivity,
    power_policy: facts.power,
    battery_percent: facts.power === "battery" ? facts.battery : null,
    ota_blocked_reason: reasons[0] ?? null,
    pending_ota: pending,
    latest_terminal_ota: finished,
    ota_session: base.ota_session && {
      ...base.ota_session,
      last_seen_at: base.ota_session.last_seen_at ? isoOut(Date.parse(now)) : null,
    },
  };
}
const FALLBACK_NOW = "2026-12-13T10:40:00Z";

export type OtaRecordPair = { current: OpRecord | null; last: OpRecord | null };

/**
 * `GET /api/ota` for the installation: the hub-wide answer and one entry per node, in the Hub's order.
 * `variant` is the hub's recorded hub-wide answer for the file that is current now (an upload moves
 * it, P4.2-OE1); its upload time and the notes given at upload are rebound like other timestamps.
 */
export function composeStatus(args: {
  variant: OtaStatus;
  gateOpen: boolean;
  nodes: ReadonlyArray<{ facts: NodeFacts; kase: NodeCase; ops: OtaRecordPair }>;
  now: string;
  current?: { uploadedAt: string; changelog: string | null } | null;
}): OtaStatus {
  const variant = args.variant;
  const hubWide: OtaStatus = {
    ...clone(variant),
    ota_support: args.gateOpen ? variant.ota_support : OTA_FIXTURE.status.closed_gate.ota_support,
    nodes: [],
  };
  if (hubWide.current_firmware) {
    hubWide.current_firmware.uploaded_at = args.current?.uploadedAt ?? args.now;
    if (args.current) hubWide.current_firmware.changelog = args.current.changelog;
  }
  const nodes = args.nodes.map((n) => nodeEntry(n.facts, n.kase, n.ops, hubWide, args.gateOpen, args.now));
  // The Hub's sort: outdated first, then by name.
  nodes.sort((a, b) => Number(a.is_current) - Number(b.is_current) || (a.name ?? "").localeCompare(b.name ?? ""));
  return { ...hubWide, nodes };
}

const rebindResult = (r: OtaUpdateResult, nodeId: string, op: OtaOperationSummary | null): OtaUpdateResult => ({
  ...clone(r),
  node_id: nodeId,
  operation_id: op ? op.operation_id : null,
  operation: r.operation ? op : null,
});

export const results = {
  created: (nodeId: string, op: OtaOperationSummary) => rebindResult(OTA_FIXTURE.update.created.results[0], nodeId, op),
  replayed: (nodeId: string, op: OtaOperationSummary) => rebindResult(OTA_FIXTURE.update.replayed.results[0], nodeId, op),
  /** A rejection exactly as the Hub answered it for a node in this case. */
  rejected(nodeId: string, kase: NodeCase | "in_progress" | "outcome_unknown", pending: OtaOperationSummary | null): OtaUpdateResult {
    const source = kase === "in_progress" ? OTA_FIXTURE.update.rejected_in_progress.results[0]
      : kase === "outcome_unknown" ? OTA_FIXTURE.update.rejected_unknown.results[0]
        : OTA_FIXTURE.reject[kase];
    return { ...clone(source), node_id: nodeId, operation_id: source.operation_id && pending ? pending.operation_id : null, operation: null };
  },
  closedGate: (nodeId: string): OtaUpdateResult => ({ ...clone((closedGateUpdate as OtaUpdateResponse).results[0]), node_id: nodeId }),
  /** A request naming a stored file without an OTA identity, as the Hub answered it for a node in this case (P4.2-OE1). */
  rejectedNotV1(nodeId: string, kase: NodeCase): OtaUpdateResult {
    const source = OTA_FIXTURE.reject_usb[kase] ?? OTA_FIXTURE.library.requests.usb_older.results[0];
    return { ...clone(source), node_id: nodeId, operation_id: null, operation: null };
  },
};

/** The response envelope of `POST /api/ota/update`. */
export function updateResponse(sha256: string, gateOpen: boolean, list: OtaUpdateResult[]): OtaUpdateResponse {
  return {
    artifact_sha256: sha256,
    ota_support: gateOpen ? OTA_FIXTURE.update.created.ota_support : OTA_FIXTURE.status.closed_gate.ota_support,
    results: list,
  };
}

export function reanchorAccepted(nodeId: string, seq: number): OtaReanchorResponse {
  return { ...clone(OTA_FIXTURE.reanchor.accepted), node_id: nodeId, generation: generationOf(`${nodeId}#${seq}`), config_command_id: commandIdOf(seq + 50000) };
}
