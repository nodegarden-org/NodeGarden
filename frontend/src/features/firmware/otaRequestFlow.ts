import type { ApiClientError } from "../../api/client";
import type { OtaUpdateRequest, OtaUpdateResponse } from "../../api/firmware";

/**
 * One OTA update request, from confirmation to the hub's per-node answer.
 *
 * The request — nodes, artifact SHA-256 and request key — is built exactly
 * once, when the person confirms, and every retry sends that same object. The
 * hub recognises the key and answers `replayed` for nodes it already created
 * an operation for, so a retry after a lost response can never create a
 * second operation, and the artifact can never silently become whatever is
 * current by the time the retry arrives.
 */

/** The hub's own bound (`MAX_UPDATE_NODES`). */
export const MAX_UPDATE_NODES = 64;

const SHA256 = /^[0-9a-f]{64}$/;

/** The artifact a confirmation shows, and so the one the request names. */
export type OtaTargetArtifact = {
  sha256: string;
  version: string;
  build_hash: string;
};

export type OtaRequestError = {
  code: string | null;
  message: string;
  /**
   * Whether sending the same request again is meaningful: the hub may not
   * have answered (network, gateway, 5xx). A refusal of the request itself
   * (conflict, validation) is not retried — the same bytes would be refused
   * the same way.
   */
  retryable: boolean;
};

export type OtaRequestFlow =
  | { phase: "idle" }
  | { phase: "confirming"; nodeIds: string[]; artifact: OtaTargetArtifact }
  | { phase: "submitting"; request: OtaUpdateRequest; artifact: OtaTargetArtifact; attempt: number }
  | { phase: "failed"; request: OtaUpdateRequest; artifact: OtaTargetArtifact; attempt: number; error: OtaRequestError }
  | { phase: "done"; request: OtaUpdateRequest; artifact: OtaTargetArtifact; attempt: number; response: OtaUpdateResponse };

export type OtaRequestAction =
  | { type: "open"; nodeIds: string[]; artifact: OtaTargetArtifact }
  | { type: "cancel" }
  | { type: "confirm"; request: OtaUpdateRequest }
  | { type: "retry" }
  | { type: "succeeded"; response: OtaUpdateResponse }
  | { type: "failed"; error: OtaRequestError }
  | { type: "reset" };

export const IDLE: OtaRequestFlow = { phase: "idle" };

/**
 * A fresh key for one confirmed request: 128 random bits, as hex.
 *
 * `crypto.getRandomValues`, not `randomUUID`: the hub is served over plain
 * HTTP on the LAN, which is not a secure context, and `randomUUID` exists
 * only in secure contexts.
 */
export function newRequestKey(
  fill: (bytes: Uint8Array<ArrayBuffer>) => void = (bytes) => { crypto.getRandomValues(bytes); },
): string {
  const bytes = new Uint8Array(16);
  fill(bytes);
  return `ui-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

/** The request body, or an exception for a request the hub would refuse whole. */
export function buildUpdateRequest(
  nodeIds: readonly string[],
  artifactSha256: string,
  requestKey: string,
): OtaUpdateRequest {
  const unique = [...new Set(nodeIds)];
  if (unique.length === 0) throw new Error("Select at least one node.");
  if (unique.length > MAX_UPDATE_NODES) {
    throw new Error(`At most ${MAX_UPDATE_NODES} nodes per update request.`);
  }
  if (!SHA256.test(artifactSha256)) throw new Error("The firmware artifact has no valid SHA-256.");
  if (!/^[!-~]{1,128}$/.test(requestKey)) throw new Error("Invalid request key.");
  return { node_ids: unique, artifact_sha256: artifactSha256, request_key: requestKey };
}

/**
 * Transitions. Anything not listed leaves the state unchanged, which is what
 * makes a second click on Confirm, or a retry while a request is in flight, a
 * no-op rather than a second request.
 */
export function otaRequestReducer(state: OtaRequestFlow, action: OtaRequestAction): OtaRequestFlow {
  switch (action.type) {
    case "open":
      if (state.phase === "submitting") return state;
      return { phase: "confirming", nodeIds: [...new Set(action.nodeIds)], artifact: action.artifact };
    case "cancel":
      return state.phase === "confirming" ? IDLE : state;
    case "confirm":
      // Only the request built from what the confirmation showed.
      if (state.phase !== "confirming"
        || action.request.artifact_sha256 !== state.artifact.sha256) return state;
      return { phase: "submitting", request: action.request, artifact: state.artifact, attempt: 1 };
    case "retry":
      if (state.phase !== "failed" || !state.error.retryable) return state;
      return { phase: "submitting", request: state.request, artifact: state.artifact, attempt: state.attempt + 1 };
    case "succeeded":
      if (state.phase !== "submitting") return state;
      return { phase: "done", request: state.request, artifact: state.artifact, attempt: state.attempt, response: action.response };
    case "failed":
      if (state.phase !== "submitting") return state;
      return { phase: "failed", request: state.request, artifact: state.artifact, attempt: state.attempt, error: action.error };
    case "reset":
      return state.phase === "submitting" ? state : IDLE;
  }
}

const REQUEST_ERROR_MESSAGES: Record<string, string> = {
  idempotency_conflict:
    "The hub already holds a different request under this key. Start a new update instead.",
  no_firmware: "No firmware is available on the hub.",
  firmware_unavailable: "The hub cannot vouch for its current firmware right now.",
  artifact_not_found: "The selected firmware is no longer on the hub.",
  artifact_unreadable: "The hub could not read the firmware right now. Retrying sends the same request.",
  artifact_unavailable: "The selected firmware's bytes no longer match its SHA-256.",
  invalid_request: "The hub refused the request as malformed.",
  invalid_artifact: "The hub refused the firmware reference as malformed.",
  invalid_request_key: "The hub refused the request key as malformed.",
};

/** By shape, so a second copy of the client module (HMR, tests) still matches. */
function isApiClientError(error: unknown): error is ApiClientError {
  return error instanceof Error && error.name === "ApiClientError" && "kind" in error;
}

export function classifyRequestError(error: unknown): OtaRequestError {
  if (isApiClientError(error)) {
    const code = error.code ?? null;
    const retryable = error.kind === "network"
      || error.kind === "gateway"
      || error.kind === "server_error"
      || error.kind === "service_unavailable";
    const message = (code && REQUEST_ERROR_MESSAGES[code])
      ?? (retryable
        ? "The hub did not confirm the request. Retrying sends the same request, so nothing is created twice."
        : error.message);
    return { code, message, retryable };
  }
  return {
    code: null,
    message: "The request could not be sent. Retrying sends the same request.",
    retryable: true,
  };
}

export type OtaResultCounts = Record<"created" | "replayed" | "already_current" | "rejected", number>;

export function countResults(response: OtaUpdateResponse): OtaResultCounts {
  const counts: OtaResultCounts = { created: 0, replayed: 0, already_current: 0, rejected: 0 };
  for (const result of response.results) counts[result.status] += 1;
  return counts;
}

/** True when the hub's current artifact is no longer the one being asked for. */
export function artifactChanged(
  bound: OtaTargetArtifact,
  current: { sha256: string } | null | undefined,
): boolean {
  return current?.sha256 !== bound.sha256;
}
