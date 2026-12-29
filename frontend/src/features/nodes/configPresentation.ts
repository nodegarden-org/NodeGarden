import type { ConfigPayload } from "../../api/nodeConfig";
import type { NodeConfigStateFull } from "../../api/nodes";
import type { ActionAvailability } from "../../api/nodeDetail";

export function configLifecycleCopy(status: NodeConfigStateFull["sync_status"]): {
  title: string;
  message: string;
  tone: "neutral" | "attention" | "danger";
} | null {
  if (status === "in_sync") return null;
  if (status === "pending_delivery") return {
    title: "Desired configuration accepted",
    message: "The hub accepted the new desired configuration, but the node is still running the previous applied revision.",
    tone: "attention",
  };
  if (status === "pending_ack") return {
    title: "Waiting for node confirmation",
    message: "The configuration was delivered. The previous applied revision remains current until the node confirms it.",
    tone: "attention",
  };
  if (status === "rejected") return {
    title: "Desired configuration rejected",
    message: "The node did not apply the desired revision. The previous applied revision remains current.",
    tone: "danger",
  };
  if (status === "no_config") return {
    title: "No applied configuration",
    message: "Set up and validate a desired configuration. No applied devices or readings are assumed.",
    tone: "neutral",
  };
  return {
    title: "Configuration state unavailable",
    message: "The hub cannot currently confirm the relationship between desired and applied revisions.",
    tone: "neutral",
  };
}

export function configVersionsDiffer(
  desiredVersion: number | null,
  appliedVersion: number | null,
): boolean {
  return desiredVersion !== null && desiredVersion !== appliedVersion;
}

export function chooseConfigEditBase(
  desired: ConfigPayload | null,
  applied: ConfigPayload | null,
): ConfigPayload {
  if (desired) return structuredClone(desired);
  if (applied) return structuredClone(applied);
  return {
    power_policy: "wired",
    sbm_enabled: false,
    power_io: {
      battery_adc_pin: null,
      battery_voltage_divider: null,
      usb_detect_pin: null,
    },
    battery_curve: null,
    devices: {},
    intervals: {},
    camera: null,
  };
}

export function configActionCanRun(action: ActionAvailability | null): boolean {
  return action?.availability === "immediate"
    || action?.availability === "queued_until_contact";
}
