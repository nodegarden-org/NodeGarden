/**
 * The management reference's OTA FIXTURE HUB (P4.2), beside the P3 fixture
 * hub (../first/hub.ts) and the Fleet answers (./hub.ts).
 *
 * It answers the OTA routes the Firmware experience uses — `GET /api/ota`,
 * `POST /api/ota/update`, `GET /api/ota/operations/{id}` and
 * `POST /api/ota/nodes/{id}/reanchor` — from the Hub's own recorded answers
 * (model/otaHub.ts). Like the hub, it keeps its own operations going
 * whether or not the browser can reach it: "Next hub response" (or the
 * auto pace) moves every operation one recorded state on, and the P3
 * "Disconnect hub" control makes every route unreachable. A request is
 * evaluated per node in request order, a reused request key is replayed or
 * refused as a whole, exactly as ota/api.py does.
 *
 * Lives outside React, survives "Simulate reload", restarts with a real
 * browser reload. Reference only: no network, MQTT, USB or device command.
 */
import { useSyncExternalStore } from "react";
import type { OtaNodeStatus, OtaOperationDetail, OtaReanchorResponse, OtaStatus, OtaUpdateRequest, OtaUpdateResponse, OtaUpdateResult, OtaUploadResponse } from "../../src/api/firmware";
import { hub as p3 } from "../first/hub";
import { NEXT_EVENT } from "../first/params";
import { PACE_MS } from "../first/session";
import { FIXTURE_NOW, HUB_ARTIFACT, runtimeOf, seedOf } from "./fixtures/seeds";
import { caseOf, otaScenario, UPLOAD_FILES, type OtaScenario, type UploadChoice } from "./fixtures/otaScenarios";
import { libraryOf, type Library, type StoredFile } from "./model/library";
import type { FirmwareFacts } from "./model/fleet";
import {
  OTA_FIXTURE,
  OUTCOME_SCRIPTS,
  artifactOf,
  composeStatus,
  detailOf,
  isPending,
  opState,
  reanchorAccepted,
  results,
  summaryOf,
  updateResponse,
  type ArtifactCondition,
  type ArtifactIdentity,
  type HubError,
  type NodeCase,
  type NodeFacts,
  type OpRecord,
  type Outcome,
  type StoredArtifactRecord,
  type UploadAnswerKey,
} from "./model/otaHub";

/** Outcome of the next operations the reference creates (reference control). */
export type OutcomePlan = Outcome | "mixed";
const MIXED: readonly Outcome[] = ["success", "rolled_back", "success", "unknown", "failed", "success"];

export type OtaHubState = {
  scenario: string;
  /** The Workshop seed of the installation (its nodes' firmware and runtime facts). */
  workshop: string;
  plan: OutcomePlan;
  /** The scenario's hub-wide condition before any upload. */
  condition: ArtifactCondition;
  /** The newest upload this hub accepted: its file is the current one (the upload contract). */
  uploaded: UploadAnswerKey | null;
  /** The firmware store's files, oldest upload first (P4.2-OE1). */
  files: readonly StoredFile[];
  /** What the next upload answers (reference control). */
  uploadAnswer: UploadChoice;
  gate: boolean;
  cases: Readonly<Record<string, NodeCase>>;
  /** The node's newest operation (pending, or finished most recently). */
  current: Readonly<Record<string, OpRecord>>;
  /** The finished operation before it, if any. */
  last: Readonly<Record<string, OpRecord>>;
  /** Firmware a node reports after a USB reinstall (the hub's current file then). */
  reinstalled: Readonly<Record<string, ArtifactIdentity>>;
  /** Request keys the hub holds: what each named, and which nodes it created. */
  requests: Readonly<Record<string, { digest: string; created: readonly string[] }>>;
  next: { lose: boolean; conflict: boolean; busy: string | null; uploadOnReview: boolean; uploadPending: boolean };
  /** Hub responses until a recovered node reports from its new generation. */
  reporting: Readonly<Record<string, number>>;
  seq: number;
  /** The hub's clock (ms), moved by each hub response. */
  clock: number;
  trace: ReadonlyArray<{ seq: number; call: string; answer: string }>;
};

/** An error shaped as `api/client`'s ApiClientError (classified by shape, otaRequestFlow.ts). */
export type OtaClientError = Error & { name: "ApiClientError"; kind: "network" | "conflict" | "validation" | "not_found"; status: number | null; code: string | null };
/** What the client receives: an answer, or an error as `api/client` would raise it. */
export type HubAnswer<T> = { ok: true; body: T } | { ok: false; error: OtaClientError };

function clientError(kind: OtaClientError["kind"], status: number | null, code: string | null, message: string): OtaClientError {
  return Object.assign(new Error(message), { name: "ApiClientError" as const, kind, status, code });
}

// Initialised after the stored-file helpers below (fresh reads STORED_AT).
let state: OtaHubState;
let traceSeq = 0;
const listeners = new Set<() => void>();

/** When each stored file arrived (rebound like every hub timestamp; oldest release first). */
const STORED_AT: Readonly<Record<string, string>> = {
  "0.2.1": "2026-10-18T08:12:00Z",
  "0.2.2": "2026-11-02T09:14:00Z",
  "0.2.3|5e0f9a13": "2026-12-01T15:40:00Z",
  "0.2.3|b7e41c2a": "2026-12-09T11:05:00Z",
};
const storedAt = (version: string, build: string) => STORED_AT[`${version}|${build}`] ?? STORED_AT[version] ?? FIXTURE_NOW;

/** The store's files when a scenario's hub starts: the library hub's records, or the scenario's own file. */
function baseFiles(condition: ArtifactCondition): StoredFile[] {
  if (condition === "absent" || condition === "store_degraded" || condition === "store_failed") return [];
  if (condition === "usb_only") {
    // The USB-only scenario's hub holds one file: the hub's labels on bytes without an OTA identity.
    const m = OTA_FIXTURE.status.usb_only.current_firmware!;
    const v = OTA_FIXTURE.upload.usb_only.ota_v1;
    const record: StoredArtifactRecord = { manifest: m, upload_ota_v1: { compatible: v.compatible, reason_code: v.reason_code }, binding: { size: m.file_size, v1_incompatibility: v.reason_code } };
    return [{ record, uploadedAt: storedAt(m.version, m.build_hash), changelog: m.changelog }];
  }
  return OTA_FIXTURE.library.artifacts
    .map((record) => ({ record, uploadedAt: storedAt(record.manifest.version, record.manifest.build_hash), changelog: record.manifest.changelog }))
    .sort((a, b) => a.uploadedAt.localeCompare(b.uploadedAt));
}

function fresh(s: OtaScenario, plan: OutcomePlan, workshop: string, uploadAnswer: UploadChoice): OtaHubState {
  return {
    scenario: s.id,
    workshop,
    plan,
    condition: s.condition,
    uploaded: null,
    files: baseFiles(s.condition),
    uploadAnswer,
    gate: s.gate,
    cases: {},
    current: {},
    last: {},
    reinstalled: {},
    requests: {},
    next: { lose: !!s.next?.lose, conflict: !!s.next?.conflict, busy: s.next?.busy ?? null, uploadOnReview: !!s.next?.uploadOnReview, uploadPending: false },
    reporting: {},
    seq: 0,
    clock: Date.parse(FIXTURE_NOW),
    trace: [],
  };
}

state = fresh(otaScenario(null), "success", otaScenario(null).workshop, "compatible");

function commit(next: OtaHubState) {
  state = next;
  listeners.forEach((l) => l());
}

function traced(next: OtaHubState, call: string, answer: string): OtaHubState {
  traceSeq += 1;
  return { ...next, trace: [...next.trace, { seq: traceSeq, call, answer }].slice(-60) };
}

const iso = (ms: number) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");
const reachable = () => p3.get().connectivity === "connected";
const networkError = <T,>(): HubAnswer<T> => ({ ok: false, error: clientError("network", null, null, "The hub did not answer.") });
const hubError = <T,>(e: HubError): HubAnswer<T> => ({
  ok: false,
  error: clientError(e.status === 404 ? "not_found" : e.status === 409 ? "conflict" : "validation", e.status, e.body.detail.error, e.body.detail.message),
});

/* ---------- The installation, as the hub keeps it ---------- */

/** Every provisioned node: the seed's runtime facts, the installation's name and board. */
export function nodeFacts(s: OtaHubState = state): NodeFacts[] {
  const runtime = runtimeOf(seedOf(s.workshop).id);
  const seed = new Map(seedOf(s.workshop).nodes.map((n) => [n.nodeId, n]));
  return Object.values(p3.get().installation.nodes)
    .filter((n) => n.provisioning === "provisioned")
    .map((n) => {
      const r = runtime.get(n.nodeId);
      const sn = seed.get(n.nodeId);
      const flashed = s.reinstalled[n.nodeId];
      return {
        nodeId: n.nodeId,
        name: n.name,
        fw: flashed ? flashed.version : !sn ? HUB_ARTIFACT.version : sn.fw,
        fwBuild: flashed ? flashed.build_hash : !sn ? HUB_ARTIFACT.build_hash : sn.fwBuild,
        connectivity: r?.connectivity ?? "online",
        power: r?.power ?? "wired",
        battery: r?.battery ?? null,
        board: n.boardProfileId ?? "bp_devkit30",
      };
    });
}

function caseFor(s: OtaHubState, f: NodeFacts): NodeCase {
  const recorded = s.cases[f.nodeId];
  if (p3.get().installation.nodes[f.nodeId]?.configActive && (!recorded || recorded === "eligible" || recorded === "current")) return "config_pending";
  return recorded ?? caseOf({ fw: f.fw, fwBuild: f.fwBuild, power: f.power, connectivity: f.connectivity as never }, HUB_ARTIFACT);
}

/** `GET /api/ota` as the hub would answer it now (no reachability check). */
export function statusNow(s: OtaHubState = state): OtaStatus {
  const variant = hubWideOf(s);
  const file = variant.current_firmware ? s.files.find((f) => f.record.manifest.sha256 === variant.current_firmware!.sha256) : undefined;
  return composeStatus({
    variant,
    current: file ? { uploadedAt: file.uploadedAt, changelog: file.changelog } : null,
    gateOpen: s.gate,
    now: iso(s.clock),
    nodes: nodeFacts(s).map((facts) => ({ facts, kase: caseFor(s, facts), ops: { current: s.current[facts.nodeId] ?? null, last: s.last[facts.nodeId] ?? null } })),
  });
}

/** The hub's recorded hub-wide answer for the file that is current now. */
function hubWideOf(s: OtaHubState): OtaStatus {
  if (s.uploaded) return (s.condition === "store_degraded" ? OTA_FIXTURE.library.after_upload_degraded : OTA_FIXTURE.library.after_upload)[s.uploaded].status;
  return OTA_FIXTURE.status[s.condition];
}

/**
 * The library this reference shows (P4.2-OE1): the store's files, with the
 * read model deciding which one is current. A healthy store only: with a
 * degraded or failed store, nothing but the current file is shown.
 */
export function libraryNow(s: OtaHubState = state, status: OtaStatus = statusNow(s)): Library {
  return libraryOf(s.files, status, s.condition !== "store_degraded" && s.condition !== "store_failed");
}

/** The upload a choice answers with (store_failed refuses every upload). */
const answerOf = (s: OtaHubState): UploadChoice => (s.condition === "store_failed" ? "store_unverified" : s.uploadAnswer);

/** The effect of an accepted upload: the file is stored (once) and becomes the current one. */
function accept(s: OtaHubState, key: UploadAnswerKey, changelog: string | null): { next: OtaHubState; body: OtaUploadResponse } {
  const after = (s.condition === "store_degraded" ? OTA_FIXTURE.library.after_upload_degraded : OTA_FIXTURE.library.after_upload)[key];
  const m = after.status.current_firmware!;
  const before = statusNow(s);
  const stored = s.files.some((f) => f.record.manifest.sha256 === m.sha256);
  const record: StoredArtifactRecord = {
    manifest: { ...m, changelog },
    upload_ota_v1: { compatible: after.upload.ota_v1.compatible, reason_code: after.upload.ota_v1.reason_code },
    binding: { size: m.file_size, v1_incompatibility: after.upload.ota_v1.reason_code },
  };
  // Re-uploading a stored file republishes exactly it (firmware_store.py); its record is unchanged.
  const files = stored ? s.files : [...s.files, { record, uploadedAt: iso(s.clock), changelog }];
  const next = { ...s, uploaded: key, files };
  const body: OtaUploadResponse = {
    ...after.upload,
    // Rebound like the hub's own SQL (ota/api.py upload_firmware): the previous current version, and provisioned nodes on other labels.
    previous_version: before.current_firmware?.version ?? null,
    nodes_outdated: nodeFacts(next).filter((f) => f.fw !== m.version || f.fwBuild !== m.build_hash).length,
  };
  return { next, body };
}

const digestOf = (sha: string, ids: readonly string[]) => `${sha}|${[...new Set(ids)].sort().join(",")}`;

function nextOutcome(s: OtaHubState): Outcome {
  return s.plan === "mixed" ? MIXED[s.seq % MIXED.length] : s.plan;
}

function startOp(s: OtaHubState, nodeId: string, requestKey: string | null, outcome: Outcome, step = 0, artifact?: ArtifactIdentity): OtaHubState {
  const seq = s.seq + 1;
  const prev = s.current[nodeId];
  const op: OpRecord = { nodeId, seq, requestKey, script: OUTCOME_SCRIPTS[outcome], step: Math.min(step, OUTCOME_SCRIPTS[outcome].length - 1), createdAt: iso(s.clock), artifact };
  return {
    ...s,
    seq,
    current: { ...s.current, [nodeId]: op },
    last: prev ? { ...s.last, [nodeId]: prev } : s.last,
  };
}

/* ---------- The hub ---------- */

export const otaHub = {
  retire(id: string) {
    const omit = <T,>(map: Readonly<Record<string, T>>) => {
      const remaining = { ...map };
      delete remaining[id];
      return remaining;
    };
    commit({ ...state, current: omit(state.current), last: omit(state.last), cases: omit(state.cases),
      reporting: omit(state.reporting), reinstalled: omit(state.reinstalled),
      requests: Object.fromEntries(Object.entries(state.requests).map(([key, request]) =>
        [key, { ...request, created: request.created.filter(node => node !== id) }])) });
  },
  get: () => state,
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },

  /** A new fixture hub for a scenario, on the installation of a Workshop seed (after the P3 hub has it). */
  start(scenarioId: string, plan: OutcomePlan = state.plan, workshop: string = otaScenario(scenarioId).workshop) {
    pace();
    const s = otaScenario(scenarioId);
    let next = fresh(s, plan, workshop, state.uploadAnswer);
    next = { ...next, cases: { ...s.cases } };
    for (const r of s.running ?? []) next = startOp(next, r.nodeId, `ui-earlier-${r.nodeId.toLowerCase()}`, r.outcome, r.step);
    traceSeq = 0;
    commit(traced(next, "reference: new OTA fixture hub", `${s.label}${s.running?.length ? ` · ${s.running.length} operations already started` : ""}`));
  },

  setPlan(plan: OutcomePlan) {
    commit(traced({ ...state, plan }, "reference: outcome of new updates", plan));
  },

  setUploadAnswer(uploadAnswer: UploadChoice) {
    commit(traced({ ...state, uploadAnswer }, "reference: answer to the next upload", UPLOAD_FILES[uploadAnswer].label));
  },

  /** The library listing this reference models (no production route; A6). Reachability as every route. */
  library(): HubAnswer<Library> {
    if (!reachable()) return networkError();
    return { ok: true, body: libraryNow() };
  },

  /**
   * `POST /api/ota/upload`, with the reference file the band chose: the hub's
   * recorded answer for it. Accepted: the file becomes the hub's current
   * firmware (the upload contract), and existing operations keep the file
   * they named. No file is read and nothing leaves the browser.
   */
  upload(input: { changelog: string | null }): HubAnswer<OtaUploadResponse> {
    const choice = answerOf(state);
    const file = UPLOAD_FILES[choice];
    const call = `POST /api/ota/upload · ${file.file} · ${file.version}/${file.build}`;
    if (!reachable()) {
      commit(traced(state, call, "hub unreachable (nothing arrived)"));
      return networkError();
    }
    if (choice === "compatible" || choice === "usb_only") {
      const { next, body } = accept(state, choice, input.changelog);
      commit(traced(next, call, `200 · ${body.version} (${body.sha256.slice(0, 12)}…) is now the hub's firmware · ota_v1 ${body.ota_v1.compatible ? "compatible" : body.ota_v1.reason_code}`));
      return { ok: true, body };
    }
    const refusal = OTA_FIXTURE.library.upload_refused[choice];
    commit(traced(state, call, `${refusal.status} ${refusal.body.detail.error}`));
    return hubError(refusal);
  },

  /** `GET /api/ota`. */
  read(): HubAnswer<OtaStatus> {
    if (!reachable()) return networkError();
    return { ok: true, body: statusNow() };
  },

  /** `GET /api/ota/operations/{id}`. */
  operation(operationId: string): HubAnswer<OtaOperationDetail> {
    if (!reachable()) return networkError();
    const facts = new Map(nodeFacts().map((f) => [f.nodeId, f]));
    for (const op of [...Object.values(state.current), ...Object.values(state.last)]) {
      if (summaryOf(op).operation_id === operationId) return { ok: true, body: detailOf(op, facts.get(op.nodeId)!) };
    }
    return hubError({ status: 404, body: { detail: { error: "operation_not_found", message: "No such OTA operation." } } });
  },

  /** `POST /api/ota/update`: per node, in request order (ota/api.py trigger_update). */
  update(request: OtaUpdateRequest): HubAnswer<OtaUpdateResponse> {
    const call = `POST /api/ota/update · ${request.node_ids.length} node${request.node_ids.length === 1 ? "" : "s"} · key ${request.request_key.slice(0, 11)}… · sha ${request.artifact_sha256.slice(0, 12)}…`;
    if (!reachable()) {
      commit(traced(state, call, "hub unreachable (nothing arrived)"));
      return networkError();
    }
    let s = state;
    if (s.next.conflict) {
      // Reference: the hub holds this key for a different request.
      commit(traced({ ...s, next: { ...s.next, conflict: false } }, call, "409 idempotency_conflict (reference: key already used for another request)"));
      return hubError(OTA_FIXTURE.update.idempotency_conflict);
    }
    const digest = digestOf(request.artifact_sha256, request.node_ids);
    const held = s.requests[request.request_key];
    if (held && held.digest !== digest) {
      commit(traced(s, call, "409 idempotency_conflict"));
      return hubError(OTA_FIXTURE.update.idempotency_conflict);
    }
    // Any stored file, by its SHA-256 (ota/api.py _target_sha, operations.bind_artifact).
    const file = s.files.find((f) => f.record.manifest.sha256 === request.artifact_sha256);
    if (!file) {
      commit(traced(s, call, "404 artifact_not_found"));
      return hubError(OTA_FIXTURE.library.requests.unknown);
    }
    const named: ArtifactIdentity = { sha256: file.record.manifest.sha256, version: file.record.manifest.version, build_hash: file.record.manifest.build_hash };
    const notV1 = file.record.binding.v1_incompatibility !== null;
    if (s.next.busy) {
      // Reference: another command for this node started meanwhile.
      s = { ...s, cases: { ...s.cases, [s.next.busy]: "config_pending" }, next: { ...s.next, busy: null } };
    }
    const facts = new Map(nodeFacts(s).map((f) => [f.nodeId, f]));
    const list: OtaUpdateResult[] = [];
    const created: string[] = [];
    for (const nodeId of [...new Set(request.node_ids)]) {
      const f = facts.get(nodeId);
      if (!s.gate || !f) {
        list.push(results.closedGate(nodeId));
        continue;
      }
      if (held?.created.includes(nodeId)) {
        list.push(results.replayed(nodeId, summaryOf(s.current[nodeId])));
        continue;
      }
      // A v1 creation refuses a file that is not an OTA candidate before anything else (operations.create_operation).
      if (notV1) {
        list.push(results.rejectedNotV1(nodeId, caseFor(s, f)));
        continue;
      }
      const cur = s.current[nodeId];
      if (cur && isPending(cur)) {
        const unknown = opState(cur) === "unknown";
        list.push(results.rejected(nodeId, unknown ? "outcome_unknown" : "in_progress", summaryOf(cur)));
        continue;
      }
      const kase = caseFor(s, f);
      if (kase !== "eligible" && kase !== "current") {
        list.push(results.rejected(nodeId, kase, null));
        continue;
      }
      s = startOp(s, nodeId, request.request_key, nextOutcome(s), 0, named);
      created.push(nodeId);
      list.push(results.created(nodeId, summaryOf(s.current[nodeId])));
    }
    s = { ...s, requests: { ...s.requests, [request.request_key]: { digest, created: [...(held?.created ?? []), ...created] } } };
    const counts = list.reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.status]: (acc[r.status] ?? 0) + 1 }), {});
    const summary = Object.entries(counts).map(([k, v]) => `${v} ${k}`).join(" · ");
    if (s.next.lose) {
      // The hub did the work; its answer never reached the browser.
      commit(traced({ ...s, next: { ...s.next, lose: false } }, call, `202 · ${summary} — answer lost on the way (reference)`));
      return networkError();
    }
    commit(traced(s, call, `202 · ${summary}`));
    return { ok: true, body: updateResponse(request.artifact_sha256, s.gate, list) };
  },

  /** What the next upload answers, and whether this reference holds the hub's answer for it here. */
  uploadChoice(): { choice: UploadChoice; answerable: boolean } {
    const choice = answerOf(state);
    if (choice !== "identity_conflict") return { choice, answerable: true };
    // The recorded conflict needs the hub's own 0.2.3 file in a healthy store.
    const main = OTA_FIXTURE.status.ota_ready.current_firmware!.sha256;
    return { choice, answerable: state.condition !== "store_degraded" && state.files.some((f) => f.record.manifest.sha256 === main) };
  },

  /** `POST /api/ota/nodes/{id}/reanchor`: intent only; every precondition is the hub's. */
  reanchor(nodeId: string): HubAnswer<OtaReanchorResponse> {
    const call = `POST /api/ota/nodes/${nodeId}/reanchor`;
    if (!reachable()) {
      commit(traced(state, call, "hub unreachable (nothing arrived)"));
      return networkError();
    }
    const kase = state.cases[nodeId];
    if (kase === "fenced_reanchor") {
      const body = reanchorAccepted(nodeId, state.seq + 1);
      commit(traced({ ...state, seq: state.seq + 1, cases: { ...state.cases, [nodeId]: "reanchored" }, reporting: { ...state.reporting, [nodeId]: 2 } }, call, `200 · re-anchored · generation #${body.generation_number}`));
      return { ok: true, body };
    }
    const refusal = kase === "fenced_refused" ? OTA_FIXTURE.reanchor.no_live_session : OTA_FIXTURE.reanchor.not_fenced;
    commit(traced(state, call, `${refusal.status} ${refusal.body.detail.error}`));
    return hubError(refusal);
  },

  /** The simulated USB reinstall finished (D-6): the node announces itself for recovery. */
  reinstalled(nodeId: string) {
    const fw = artifactOf(statusNow()) ?? { sha256: "", version: HUB_ARTIFACT.version, build_hash: HUB_ARTIFACT.build_hash };
    commit(traced({ ...state, reinstalled: { ...state.reinstalled, [nodeId]: fw }, cases: { ...state.cases, [nodeId]: "reanchored" }, reporting: { ...state.reporting, [nodeId]: 2 } }, "reference: USB reinstall finished", `${nodeId} flashed with ${fw.version}; it reports in from its new generation after the next hub responses`));
  },

  /** The review opened (reference hook for "firmware changes during review"). */
  reviewOpened() {
    if (!state.next.uploadOnReview) return;
    commit({ ...state, next: { ...state.next, uploadOnReview: false, uploadPending: true } });
  },

  /** One hub response: every operation one recorded state on; recovered nodes report in. */
  tick() {
    let s: OtaHubState = { ...state, clock: state.clock + 10_000 };
    let changed = false;
    const current = { ...s.current };
    for (const [id, op] of Object.entries(current)) {
      if (op.step < op.script.length - 1) {
        current[id] = { ...op, step: op.step + 1 };
        changed = true;
      }
    }
    s = { ...s, current };
    const reporting = { ...s.reporting };
    const cases = { ...s.cases };
    for (const [id, n] of Object.entries(reporting)) {
      if (n <= 1) {
        delete reporting[id];
        delete cases[id];
        changed = true;
      } else reporting[id] = n - 1;
    }
    s = { ...s, reporting, cases };
    if (s.next.uploadPending) {
      // Another session uploads a newer file: it becomes the hub's current firmware.
      const { next } = accept({ ...s, next: { ...s.next, uploadPending: false } }, "compatible", OTA_FIXTURE.library.after_upload.compatible.status.current_firmware!.changelog);
      const m = OTA_FIXTURE.library.after_upload.compatible.upload;
      s = traced(next, "reference: another session uploaded firmware", `${m.version} (${m.sha256.slice(0, 12)}…) is now the hub's firmware`);
      changed = true;
    }
    if (changed) s = traced(s, "hub response", Object.values(current).map((op) => `${op.nodeId} ${opState(op)}`).slice(0, 6).join(" · ") || "no operation");
    commit(s);
  },
};

/**
 * The P3 pace drives the OTA hub too: one hub response per tick, or per
 * "Next hub response" when stepping. Started by the first OTA hub, so the
 * P2 and P3 journeys never run it.
 */
let paced = false;
function pace() {
  if (paced || typeof window === "undefined") return;
  paced = true;
  window.addEventListener(NEXT_EVENT, () => otaHub.tick());
  setInterval(() => {
    if (new URLSearchParams(window.location.search).get("pace") !== "step") otaHub.tick();
  }, PACE_MS);
}

export function useOtaHub(): OtaHubState {
  return useSyncExternalStore(otaHub.subscribe, otaHub.get, otaHub.get);
}

/** Installations whose firmware the OTA fixture hub runs: their Workshop follows it (P4.2-OE1). */
export const OTA_INSTALLATIONS: ReadonlySet<string> = new Set(["update", "update40"]);

/**
 * The firmware facts this hub reports, for the Workshop's Fleet answers and
 * Node Detail: the current file, and what each node runs (the read model's
 * labels, so an installed update shows there too). A store that can't
 * vouch for its file keeps the Fleet's own strict read of the published
 * labels (P4.1, not re-recorded); no file at all is "absent".
 */
export function firmwareFacts(s: OtaHubState = state): FirmwareFacts {
  const status = statusNow(s);
  const cur = status.current_firmware_state === "available" ? status.current_firmware : null;
  const artifact = cur
    ? { version: cur.version, build_hash: cur.build_hash }
    : status.current_firmware_state === "absent" ? null : { version: HUB_ARTIFACT.version, build_hash: HUB_ARTIFACT.build_hash };
  const byId = new Map(status.nodes.map((n) => [n.node_id, { version: n.fw_version, build: n.fw_build_hash }]));
  return { artifact, running: (id) => byId.get(id) ?? null };
}

/** Node entries by id, for screens. */
export function byId(status: OtaStatus): ReadonlyMap<string, OtaNodeStatus> {
  return new Map(status.nodes.map((n) => [n.node_id, n]));
}
