import type { ConfigurationDetail, ConfigPayload } from "../../api/nodeConfig";
import type { NodeSnapshot, NodeActionAvailabilityMap, ConfigRevision } from "../../api/nodeDetail";
import type { OperationSymbol } from "../firmware/OperationStage";
import { configActionCanRun, configLifecycleCopy } from "./configPresentation";

type Intervals = Record<string, number>;
type Actions = Pick<NodeActionAvailabilityMap, "config_push" | "config_validate">;
export type CameraBlock = NonNullable<ConfigPayload["camera"]>;
export const SENSOR_INTERVAL_PRESETS = [10, 30, 60, 300, 900] as const;
export const SENSOR_INTERVAL_MIN = 5;
export const SNAPSHOT_INTERVAL_PRESETS = [300, 600, 900, 1800, 3600] as const;
/** Supported Alpha choices (CAMERA_RUNTIME_CONTRACT.md §8 "Resolutions"; onboarding CameraConfigStep.tsx). */
export const SNAPSHOT_SIZES = [
  { value: "svga", label: "800 × 600", name: "SVGA" },
  { value: "vga", label: "640 × 480", name: "VGA" },
] as const;
export const LIVE_SIZES = [
  { value: "vga", label: "640 × 480", name: "VGA" },
  { value: "qvga", label: "320 × 240", name: "QVGA" },
] as const;


export function sameSettings(a: CameraBlock, b: CameraBlock) {
  return a.snapshot_interval === b.snapshot_interval && a.snapshot_resolution === b.snapshot_resolution &&
    a.stream_resolution === b.stream_resolution;
}

export function validCameraChange(base: CameraBlock, next: CameraBlock) {
  return next.storage_mode === "hub" &&
    !sameSettings(base, next) &&
    Number.isSafeInteger(next.snapshot_interval) && next.snapshot_interval > 0 &&
    (next.snapshot_interval === base.snapshot_interval || SNAPSHOT_INTERVAL_PRESETS.some(v => v === next.snapshot_interval)) &&
    (next.snapshot_resolution === base.snapshot_resolution || SNAPSHOT_SIZES.some(v => v.value === next.snapshot_resolution)) &&
    (next.stream_resolution === base.stream_resolution || LIVE_SIZES.some(v => v.value === next.stream_resolution));
}
export type Phase = "in_sync" | "pending_delivery" | "pending_ack" | "queued" | "rejected" | "expired" | "superseded" | "unknown" | "historical" | "unavailable";
export const STATUS: Record<Phase, [string, OperationSymbol]> = {
  in_sync: ["In sync", "confirmed"],
  pending_delivery: ["Pending delivery", "working"],
  pending_ack: ["Pending acknowledgement", "working"],
  queued: ["Queued until contact", "history"],
  rejected: ["Rejected", "attention"],
  expired: ["Expired", "attention"],
  superseded: ["Superseded", "history"],
  unknown: ["Unknown outcome", "checking"],
  historical: ["Historical evidence", "history"],
  unavailable: ["Configuration unavailable", "checking"],
};

export function sameIntervals(a: Intervals, b: Intervals) {
  return Object.keys(a).length === Object.keys(b).length && Object.keys(a).every((k) => a[k] === b[k]);
}

export function intervalOptions(power: string, applied: Intervals) {
  const min = power === "wired" ? SENSOR_INTERVAL_MIN : 300;
  // Offer only P3 presets plus legitimate values already in this revision.
  return [...new Set([...SENSOR_INTERVAL_PRESETS, ...Object.values(applied)])]
    .filter((n) => Number.isInteger(n) && n >= min && n <= Math.floor(0xffffffff / 1000)).sort((a, b) => a - b);
}

export function mayChange(phase: Phase, actions: Actions) {
  return (phase === "in_sync" || phase === "rejected" || phase === "expired") &&
    actions.config_validate.availability === "immediate" && configActionCanRun(actions.config_push);
}

export function explanation(phase: Phase, reason?: string | null) {
  switch (phase) {
    case "queued": return reason;
    case "pending_ack":
    case "pending_delivery":
    case "rejected": return configLifecycleCopy(phase)?.message;
    case "unknown": return "The hub cannot confirm the result. Keep the last confirmed values until fresh evidence arrives.";
    case "expired": return "The command expired without confirmation. The last confirmed values are shown.";
    case "superseded": return "A newer change replaced this request. Its result is unavailable.";
    case "historical": return "The hub is disconnected. Values and requests are last known.";
    case "unavailable": return "The hub has no current configuration evidence for this node.";
    default: return null;
  }
}

type Garden = { id: string; name: string };

const displayKey = (name: string) => name.normalize().trim().replace(/\s+/g, " ").toLowerCase();

/** Prefer a short readable end of the ID,
 * including any uniqueness suffix. Never number gardens by list order. */
export function gardenLabel(garden: Garden, gardens: readonly Garden[]) {
  const key = displayKey(garden.name);
  const peers = gardens.filter(g => g.id !== garden.id && displayKey(g.name) === key);
  if (!peers.length) return garden.name;
  const id = garden.id;
  const end = (id.match(/[^-]+(?:-\d+)?$/)?.[0] ?? id).slice(-10);
  const code = id === end || peers.some(g => g.id.endsWith(end)) ? id : "…" + end;
  return garden.name + " · #" + code;
}

export function cameraSummary(camera: CameraBlock) {
  const label = (value: string) => [...SNAPSHOT_SIZES, ...LIVE_SIZES].find(x => x.value === value)?.label ?? value.toUpperCase();
  return { snapshot: label(camera.snapshot_resolution), live: label(camera.stream_resolution) };
}

export function identityOf(node: NodeSnapshot) {
  return { name: node.name, garden_id: node.garden_id, system_id: node.system_id };
}

export function sameIdentity(base: ReturnType<typeof identityOf>, current: ReturnType<typeof identityOf>) {
  return base.name === current.name && base.garden_id === current.garden_id && base.system_id === current.system_id;
}

export function equivalent(a: unknown, b: unknown): boolean {
  if (Object.is(a,b)) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every(k => Object.hasOwn(b,k)
    && equivalent((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k]));
}

export type ConfigReceipt = {
  section: "intervals" | "camera";
  commandId: string;
  version: number;
  registration: string;
  expected: ConfigPayload;
  queued: string | null;
};

/** The read combines the Hub's current registration, revision, and matching
 * command. A successful POST alone never promotes a requested setting. */
export function configPhase(node: NodeSnapshot, revision: ConfigRevision | null, read: ConfigurationDetail | null,
  live: boolean, receipt?: Omit<ConfigReceipt, "section">): Phase {
  if (!live) return "historical";
  if (!read || !revision || node.registration_id !== read.registration_id ||
      !node.config || node.config.applied_version !== revision.config_version ||
      read.applied_version !== revision.config_version || !equivalent(read.applied_config, revision.body)) return "unavailable";
  const c = read.command;
  const v = read.desired_version;
  if (v === null || !read.desired_config) return "unknown";
  if (receipt && (receipt.registration !== read.registration_id || receipt.version !== v ||
      c?.command_id !== receipt.commandId || !equivalent(receipt.expected,read.desired_config))) {
    return receipt.version < v ? "superseded" : "unknown";
  }
  if (node.config.desired_version !== v || node.config.sync_status !== read.sync_status) return "unknown";
  if (c && (c.node_id !== node.node_id || c.cmd_type !== "config" || c.config_version !== v)) return "unknown";
  if (read.sync_status === "in_sync" && v === read.applied_version &&
      equivalent(read.desired_config,revision.body)) {
    if (receipt && (read.sent_version !== v || read.confirmation_source !== "cmd_ack" ||
      c?.delivery_status !== "completed" || c.ack_status !== "applied")) return "unknown";
    return "in_sync";
  }
  if (!c || v <= revision.config_version) return "unknown";
  if (c.delivery_status === "expired") return "expired";
  if (c.delivery_status === "superseded") return "superseded";
  if (read.sync_status === "rejected" && read.rejected_version === v && c.delivery_status === "failed" && c.ack_status === "rejected") return "rejected";
  if (read.sync_status === "pending_delivery" && c.delivery_status === "pending") return receipt?.queued ? "queued" : "pending_delivery";
  if (read.sync_status === "pending_ack" && read.sent_version === v && c.delivery_status === "sent") return "pending_ack";
  return "unknown";
}

export function publicConfiguration(config: ConfigPayload | null) {
  if (!config) return null;
  const { power_policy, sbm_enabled, power_io, battery_curve, intervals, camera } = config;
  const devices = Object.fromEntries(Object.entries(config.devices).map(([id, {type, pin, rom, params}]) => {
    const keys = ["pull","inverted","v_min","v_max","v_dry","v_wet","out_min","out_max","unit","max_voltage","min_voltage"];
    return [id, {type, pin, rom, params: params && Object.fromEntries(Object.entries(params)
      .filter(([k,v]) => keys.includes(k) && (typeof v !== "object" || v === null)))}];
  }));
  return {
    power_policy, sbm_enabled, power_io: power_io && {
      battery_adc_pin: power_io.battery_adc_pin, battery_voltage_divider: power_io.battery_voltage_divider, usb_detect_pin: power_io.usb_detect_pin,
    }, battery_curve, devices, intervals, camera: camera && {
      snapshot_interval: camera.snapshot_interval, snapshot_resolution: camera.snapshot_resolution,
      stream_resolution: camera.stream_resolution, storage_mode: camera.storage_mode,
    },
  };
}

export function intervalLabel(seconds: number): string {
  if (seconds < 60) return `every ${seconds} seconds`;
  if (seconds % 3600 === 0) return seconds === 3600 ? "every hour" : `every ${seconds / 3600} hours`;
  if (seconds % 60 === 0) return seconds === 60 ? "every minute" : `every ${seconds / 60} minutes`;
  return `every ${seconds} seconds`;
}
export function intervalValue(seconds: number): string {
  if (seconds % 3600 === 0) return `${seconds / 3600} ${seconds === 3600 ? "hour" : "hours"}`;
  if (seconds % 60 === 0 && seconds >= 60) return `${seconds / 60} ${seconds === 60 ? "minute" : "minutes"}`;
  return `${seconds} seconds`;
}
