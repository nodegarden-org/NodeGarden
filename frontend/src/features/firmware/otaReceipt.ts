import type { OtaRequestBinding, OtaUpdateRequest, OtaUpdateResponse } from "../../api/firmware";
import { MAX_UPDATE_NODES, type OtaRequestFlow } from "./otaRequestFlow";

// A receipt belongs to the confirmed browser history entry. It outlives
// reload, but is never input to a mutation or an unconfirmed selection.
export type Answer = Extract<OtaRequestFlow, { phase: "done" }>;
export type Receipt = Pick<Answer, "request"> | Answer;

export function validRequest(r: OtaUpdateRequest) {
  return /^ui-[a-f0-9]{32}$/.test(r?.request_key) && /^[a-f0-9]{64}$/.test(r.artifact_sha256)
    && Array.isArray(r.node_ids) && r.node_ids.length > 0 && r.node_ids.length <= MAX_UPDATE_NODES
    && r.node_ids.every(n => typeof n === "string" && n.length > 0 && n.length <= 128)
    && new Set(r.node_ids).size === r.node_ids.length;
}

/** The POST returns one verdict per target, in request order. A refusal
 * may name another request's operation that blocked this one. */
export function acceptedIds(request: OtaUpdateRequest, response: OtaUpdateResponse): string[] | null {
  if (!validRequest(request) || response?.artifact_sha256 !== request.artifact_sha256
    || !Array.isArray(response.results) || request.node_ids.length !== response.results.length) return null;
  const ids: string[] = [];
  for (const [i, r] of response.results.entries()) {
    if (r?.node_id !== request.node_ids[i]) return null;
    if (r.status === "already_current" || r.status === "rejected") continue;
    if ((r.status !== "created" && r.status !== "replayed") || !r.operation_id
      || r.operation_id !== r.operation?.operation_id || r.operation.artifact_sha256 !== request.artifact_sha256) return null;
    ids.push(r.operation_id);
  }
  return new Set(ids).size === ids.length ? ids : null;
}

/** Reconcile the immutable identity, not a node's most recent operation.
 * A lost answer can be fully reconstructed only if every target has its
 * own operation. Otherwise the missing verdicts remain unknown. */
export function reconcileRequest(key: string, binding: OtaRequestBinding, receipt?: Receipt) {
  const request = receipt?.request ?? binding;
  if (!validRequest(binding) || !validRequest(request) || request.request_key !== key || binding.request_key !== key
    || binding.artifact_sha256 !== request.artifact_sha256 || !Array.isArray(binding.operations)
    || binding.node_ids.length !== request.node_ids.length
    || !binding.node_ids.every(id => request.node_ids.includes(id))) return null;
  const operations = new Map<string, string>();
  for (const op of binding.operations) {
    if (!op?.operation_id || !binding.node_ids.includes(op.node_id) || operations.has(op.node_id)) return null;
    operations.set(op.node_id, op.operation_id);
  }
  const ids = request.node_ids.flatMap(id => operations.has(id) ? [operations.get(id)!] : []);
  if (!ids.length || new Set(ids).size !== ids.length) return null;
  if (receipt && "response" in receipt) {
    const accepted = acceptedIds(request, receipt.response);
    if (accepted?.length !== ids.length || receipt.response.results.some(r =>
      operations.get(r.node_id) !== (r.status === "created" || r.status === "replayed" ? r.operation_id : undefined))) return null;
  } else if (ids.length !== request.node_ids.length) return null;
  return ids;
}
