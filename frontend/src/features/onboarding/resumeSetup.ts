import type { NodeCommand } from "../../api/commands";
import type { NodeConfigStateFull } from "../../api/nodes";
import type { ApplyAttempt } from "./applyModel";

// The latest config command and config state are generation-scoped Hub reads.
// A historical rejection alone must never stand in for a newer attempt.
export function resumeSetup(nodeId: string, state: NodeConfigStateFull, command?: NodeCommand): ApplyAttempt | null {
  if (!command || command.node_id !== nodeId || command.cmd_type !== "config"
    || command.config_version === null || command.config_version !== state.desired_version) return null;
  const running = (state.sync_status === "pending_delivery" || state.sync_status === "pending_ack")
    && (command.delivery_status === "pending" || command.delivery_status === "sent");
  const rejected = state.sync_status === "rejected" && state.rejected_version === command.config_version
    && command.ack_status === "rejected" && command.delivery_status === "failed";
  const expired = command.delivery_status === "expired" &&
    (state.sync_status === "pending_delivery" || state.sync_status === "pending_ack");
  return running || rejected || expired ? { commandId: command.command_id, configVersion: command.config_version } : null;
}
