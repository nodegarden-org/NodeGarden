/**
 * The browser session of the first experience: the wizard draft and what
 * this session has observed. It is React state only. It is not stored,
 * not written to the URL and cannot be rebuilt from a deep link or a
 * reload (UX W09C.14): the URL carries at most the identity of a hub
 * operation, which is re-read from the hub.
 */
import type { PlannerError, WiringPlan } from "../../src/api/wiringPlan";
import type { CameraSettings } from "./hub";
import { emptyResolution, type Resolution } from "./model/resolve";
import type { WiringReview } from "./model/wiring";

/** Compressed fixture time between fixture answers (the real services have their own schedules). */
export const PACE_MS = 1400;

export type HardwarePath = "hub_usb" | "browser_usb" | "running";

/**
 * The hub's answer for one planner input. `input` is the complete input
 * it answers (node, board identity and source, relevant evidence,
 * electrical request): a plan is current only while that input is.
 */
export type PlanState =
  | { kind: "plan"; plan: WiringPlan; fixture: string; input: string }
  | { kind: "refusal"; errors: PlannerError[]; input: string }
  | { kind: "no_fixture"; input: string };

/** Standard camera block from the product (CAMERA_RUNTIME_CONTRACT.md §8). */
export const CAMERA_DEFAULTS: CameraSettings = { snapshot_resolution: "svga", stream_resolution: "vga", snapshot_interval: 900, storage_mode: "hub" };
/** Sensor default and presets as the current product offers them (IntervalsStep.tsx); minimum 5 s wired. */
export const SENSOR_INTERVAL_DEFAULT = 30;
export const SENSOR_INTERVAL_PRESETS = [10, 30, 60, 300, 900] as const;
export const SENSOR_INTERVAL_MIN = 5;
export const SENSOR_INTERVAL_MAX = 3600;
export const SNAPSHOT_INTERVAL_PRESETS = [300, 600, 900, 1800, 3600] as const;

export type Draft = {
  edit?: import("./model/edit").EditBase;
  id: number;
  /** Garden/System the setup started from; prefilled, never immutable. */
  origin: { gardenId?: string; systemId?: string };
  path: HardwarePath | null;
  /** Board confirmed for flashing, and explicit consent for exactly that board. */
  flashBoard: string | null;
  flashConsent: boolean;
  /** The hub's record of THIS draft's simulated flash (path and board inside). */
  flashSeq: number | null;
  nodeId: string | null;
  name: string;
  gardenId: string | null;
  systemId: string | null;
  /** The person checked the board identity (reported or manual). */
  boardChecked: boolean;
  /** Explicit setup intent. Never inferred from an empty selection. */
  intent: "sensors" | "camera" | null;
  resolution: Resolution;
  intervals: Readonly<Record<string, number>>;
  plan: PlanState | null;
  /** A plan the hub recomputed at Apply that differs from the reviewed one. */
  changedFrom: WiringPlan | null;
  review: WiringReview | null;
  camera: CameraSettings;
  /** Local Apply outcomes that created no command. */
  localOutcome: { kind: "plan_changed" } | { kind: "failed_before_command"; message: string } | null;
  /**
   * The submission this draft made, by request key, and the attempt it is
   * associated with once known: the one it created, or the one the hub
   * said was already running (409 config_pending). Reopening Review follows
   * it instead of sending a duplicate; the hub's record of that attempt
   * says which configuration it applies, so later edits are told apart.
   * Only an explicit new submission replaces it.
   */
  submission: { key: string; commandId: string | null } | null;
};

let draftSeq = 0;

export function newDraft(origin: Draft["origin"] = {}): Draft {
  draftSeq += 1;
  return {
    id: draftSeq,
    origin,
    path: null,
    flashBoard: null,
    flashConsent: false,
    flashSeq: null,
    nodeId: null,
    name: "",
    gardenId: origin.gardenId ?? null,
    systemId: origin.systemId ?? null,
    boardChecked: false,
    intent: null,
    resolution: emptyResolution(),
    intervals: {},
    plan: null,
    changedFrom: null,
    review: null,
    camera: CAMERA_DEFAULTS,
    localOutcome: null,
    submission: null,
  };
}

let requestSeq = 0;

/** A new client request identity for one explicit submission. */
export function newRequestKey(draft: Draft): string {
  requestSeq += 1;
  return `req-${draft.id}-${requestSeq}`;
}

/** Choosing another node starts its setup clean (keeps only the intentional context). */
export function withNode(d: Draft, nodeId: string): Draft {
  if (d.nodeId === nodeId) return d;
  return { ...newDraft(d.origin), id: d.id, path: d.path, flashBoard: d.flashBoard, flashConsent: d.flashConsent, flashSeq: d.flashSeq, nodeId, gardenId: d.gardenId, systemId: d.systemId };
}
