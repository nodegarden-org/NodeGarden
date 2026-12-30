import type { NodeSnapshot } from "../../api/nodeDetail";
import type { SetupDetail } from "../../api/nodeConfig";
import { equivalent } from "../nodes/configurationModel";
import { applyPhase, type ApplyAttempt, type ApplyPhase } from "./applyModel";

export type SetupPhase = ApplyPhase | {kind: "unknown"; message: string};

export function setupPhase(node: NodeSnapshot, attempt: ApplyAttempt, read?: SetupDetail): SetupPhase {
  const unknown = {kind:"unknown", message:"Your hub hasn’t confirmed this setup yet."} as const;
  if (!read) return unknown;
  if (node.registration_id !== read.registration_id) return {kind:"attempt_gone"};
  const cmd = read.command;
  const version = read.desired_version;
  if (!cmd || !version || !read.desired_config || cmd.node_id !== node.node_id ||
      cmd.cmd_type !== "config" || cmd.config_version !== version || cmd.origin !== "user" || read.origin !== "onboarding" ||
      (attempt.requestId && read.request_id !== attempt.requestId)) return unknown;
  if (attempt.commandId && (cmd.command_id !== attempt.commandId || version !== attempt.configVersion))
    return {kind:"superseded"};
  if (!attempt.commandId && !attempt.requestId) return unknown;
  // Catch a concurrent move or revision change between the two fresh reads.
  if (read.confirmed && (node.provisioning_state !== "provisioned" ||
      read.name !== node.name || read.garden_id !== node.garden_id || read.system_id !== node.system_id ||
      version !== node.config?.desired_version || version !== node.config?.applied_version)) return unknown;
  if (read.confirmed && cmd.last_sent_at && read.provisioning_state === "provisioned" && read.garden_id &&
      read.applied_version === version && read.sync_status === "in_sync" &&
      equivalent(read.desired_config, read.applied_config) &&
      ((read.confirmation_source === "traffic_observed" &&
        (cmd.delivery_status === "failed" || cmd.delivery_status === "expired" ||
        (cmd.delivery_status === "superseded" && cmd.failure_reason === "confirmed_by_node"))) ||
      (read.confirmation_source === "cmd_ack" && cmd.delivery_status === "completed" && cmd.ack_status === "applied")))
    return {kind:"succeeded"};
  const phase = applyPhase({attempt,command:cmd,configState:read,provisioningState:read.provisioning_state});
  if (phase.kind === "succeeded" || cmd.failure_reason === "nvs_write_uncertain" || cmd.delivery_status === "completed" ||
      (cmd.delivery_status === "superseded" && cmd.failure_reason === "confirmed_by_node")) return unknown;
  if (phase.kind === "expired" && (read.can_retry_setup !== true || cmd.last_sent_at ||
      cmd.delivery_attempts !== 0 || cmd.ack_status || read.confirmed ||
      node.provisioning_state !== "onboarding" || node.config?.desired_version !== version)) {
    return {kind:"unknown",message:"This setup expired. Your hub can't rule out delivery. Reconnect the node and check Hardware before continuing."};
  }
  return phase;
}

export function stageText(phase: SetupPhase, camera: boolean) {
  const problem = (headline:string,lead:string,status:string,guidance:string) =>
    ({headline,lead,status,guidance,tone:"attention",symbol:"attention"} as const);
  switch (phase.kind) {
    case "unknown": return {headline:"Let's check on your node.",lead:phase.message,status:"Checking status",
      guidance:"Nothing will be sent again until we know what happened.",tone:"checking",symbol:"checking"} as const;
    case "retrying": return {headline:"Taking a little longer.",lead:"Your node hasn't responded yet.",status:"Retrying automatically",
      guidance:"NodeGarden is trying again automatically. Nothing for you to do.",tone:"working",symbol:"retrying"} as const;
    case "preparing": case "sending": case "waiting": return {headline:"Bringing your node to life.",lead:"We're getting your node ready.",
      status:"Setting up",guidance:"There’s nothing you need to do.",tone:"working",symbol:"working"} as const;
    case "succeeded": return {headline:"You did it.",lead:camera ? "A new perspective on your garden." : "Your node is ready to grow with you.",
      status:"Setup complete",guidance:null,tone:"confirmed",symbol:"confirmed"} as const;
    case "superseded": return {headline:"A newer setup took over.",lead:"Your hub now has a different configuration or placement.",
      status:"Setup changed",guidance:"Check the current configuration in Hardware.",tone:"neutral",symbol:"history"} as const;
    case "attempt_gone": return problem("Your node started over.", "This setup no longer belongs to this registration.", "Registered again", "Find your node again to check its identity.");
    case "rejected": return problem("Let's get this sorted.", "Your node couldn't apply these settings.", "Setup unsuccessful",
      camera ? "Check the camera settings and the board your node reported." :
      phase.reason?.includes("sensor") ? "A sensor couldn't start. Check its model and connections." : "Check your settings and wiring before continuing.");
    case "expired": return problem("Setup expired before delivery.", "Your hub never sent these settings to the node.", "Nothing sent",
      "Check power and connection. You can review and send the same settings again.");
    case "unsupported": return problem("This node needs a firmware update.", "Its firmware can't take this setup.", "Firmware update needed", "Check the firmware in Hardware.");
    case "plan_changed": return problem("Your wiring plan changed.", "Your hub recalculated the wiring after your review.", "Nothing sent", "Review the changed connections first.");
    case "failed": return problem("Let's get this sorted.", "Your hub couldn't accept these settings.", "Not started", phase.message);
  }
}
