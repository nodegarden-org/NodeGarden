import { ApiClientError } from "../../api/client";
import type { NodeSnapshot } from "../../api/nodeDetail";
import { getNode } from "../../api/nodes";
import { pushConfig, validateConfig, type ConfigPayload, type SetupRequest } from "../../api/nodeConfig";
import { identityOf } from "../nodes/configurationModel";
import { sameBase } from "../nodes/HardwareEditModel";
import type { ApplyAttempt } from "./applyModel";
import { getReceipt, newRequestId, releaseRequest, rememberRequest } from "./receipt";

type Input = {
  node: NodeSnapshot;
  placement: Pick<SetupRequest, "name" | "garden_id" | "system_id" | "power_marker">;
  payload: ConfigPayload;
  retryOf?: string;
  current: (fresh: NodeSnapshot) => boolean;
};

export async function submitSetup({node, placement, payload, current, retryOf}: Input): Promise<ApplyAttempt> {
  const {node_id: id, registration_id: registration, board_identity_source: source} = node;
  const prior = getReceipt(id, registration);
  if (prior) return prior;
  if (!node.board_profile_id || (source !== "reported" && source !== "manual") || !registration ||
      !placement.name || !placement.garden_id || (!payload.camera && !payload.expected_plan_fingerprint))
    throw new Error("Check the board, name, garden and settings first.");
  const requestId = newRequestId();
  const config = {...payload, onboarding: {
    request_id: requestId, registration_id: registration, expected_identity: identityOf(node),
    ...(retryOf && {retry_of_command_id: retryOf}),
    applied_version: node.config?.applied_version ?? null, desired_version: node.config?.desired_version ?? null,
    board_profile_id: node.board_profile_id, board_identity_source: source, ...placement,
  }};
  const fresh = await getNode(id);
  if (!sameBase(node, fresh) || !current(fresh))
    throw new Error("The board, placement or settings changed. Check the latest values.");
  const validation = await validateConfig(id, config);
  if (!validation.valid || !validation.normalized ||
      (config.wiring_request && validation.wiring_plan?.plan_fingerprint !== config.expected_plan_fingerprint))
    throw new Error(validation.errors.map(e => e.message).join(" ") || "Check the connections and settings.");
  if (!current(fresh) || !navigator.onLine) throw new Error("Review changed or disconnected. Nothing sent.");
  const concurrent = getReceipt(id, registration);
  if (concurrent) return concurrent;

  // Commit the lookup key before crossing the only write boundary. A dropped
  // answer (even after completion) transitions to read-only reconciliation.
  rememberRequest(id, registration, requestId);
  const uncertain = {requestId, commandId: "", configVersion: 0};
  try {
    const result = await pushConfig(id, config);
    if (result.registration_id !== registration || result.request_id !== requestId ||
        !result.command?.command_id || !result.desired_version) return uncertain;
    return {requestId, commandId: result.command.command_id, configVersion: result.desired_version};
  } catch (error) {
    if (!(error instanceof ApiClientError) || !error.status || error.status >= 500 || error.status === 408)
      return uncertain;
    releaseRequest(id, registration, requestId);
    throw error;
  }
}
