/**
 * FIXTURE ADAPTER — the Firmware & OTA scenarios of the management
 * reference (P4.2, UX W08.2). Reference controls only: each scenario is
 * an installation (a Workshop seed), the hub's artifact condition, the OTA
 * gate, which of the Hub's recorded readiness cases describes a node
 * beyond its seed facts, operations another session already started, and
 * one-off hub behaviours (a lost answer, a key conflict, a node becoming
 * busy, a new upload during review). The answers themselves are the Hub's
 * (../model/otaHub.ts, ota-hub.json). Nothing here is product state.
 */
import type { ArtifactCondition, NodeCase, Outcome, UploadAnswerKey, UploadRefusalKey } from "../model/otaHub";
import type { SeedNode } from "./seeds";
import type { WorkshopScenarioId } from "./seeds";

export type OtaScenario = {
  id: string;
  label: string;
  group: "Fleet" | "Requests" | "Outcomes" | "Firmware on the hub" | "Recovery";
  workshop: Extract<WorkshopScenarioId, "update" | "update40">;
  condition: ArtifactCondition;
  gate: boolean;
  /** Readiness cases beyond the seed facts (fences, pending commands…). */
  cases?: Readonly<Record<string, NodeCase>>;
  /** Operations already started (by another session) when the hub starts: outcome and how far along. */
  running?: ReadonlyArray<{ nodeId: string; outcome: Outcome; step: number }>;
  /** Hub behaviours for the next request or review. */
  next?: { lose?: boolean; conflict?: boolean; busy?: string; uploadOnReview?: boolean };
  /** What the owner can try (shown in the band). */
  hint: string;
};

const UPDATE = { workshop: "update", condition: "ota_ready", gate: true } as const;
const LARGE = { workshop: "update40", condition: "ota_ready", gate: true } as const;

/** Wired, online nodes of the large fleet on older firmware (seed order). */
export const LARGE_READY: readonly string[] = [
  "8D0000", "8D01F3", "8D03E6", "8D07CC", "8D0BB2", "8D0F98", "8D118B", "8D137E", "8D1764", "8D1957",
  "8D1F30", "8D2123", "8D26FC", "8D28EF", "8D2AE2", "8D2EC8", "8D32AE", "8D3694", "8D3A7A", "8D3E60",
  "8D4053", "8D4246", "8D481F",
];

/** Nine nodes of the large fleet, one finished update each: every outcome to inspect. */
const EVERY_OUTCOME: ReadonlyArray<{ nodeId: string; outcome: Outcome; step: number }> = [
  { nodeId: "8D0000", outcome: "success", step: 9 },
  { nodeId: "8D01F3", outcome: "unknown", step: 9 },
  { nodeId: "8D03E6", outcome: "rolled_back", step: 9 },
  { nodeId: "8D07CC", outcome: "failed", step: 9 },
  { nodeId: "8D0BB2", outcome: "declined", step: 9 },
  { nodeId: "8D0F98", outcome: "already_claim", step: 9 },
  { nodeId: "8D118B", outcome: "expired", step: 9 },
  { nodeId: "8D137E", outcome: "cancelled", step: 9 },
  { nodeId: "8D1764", outcome: "abandoned", step: 9 },
];

export const OTA_SCENARIOS: readonly OtaScenario[] = [
  { id: "mixed", label: "Mixed fleet · 4 ready, 3 other", group: "Fleet", ...UPDATE, hint: "Select nodes (or Select all ready), review and update. Find firmware or Library opens the Firmware Library: an older release, a rebuild of 0.2.3, a USB-only file; search by version, build or SHA-256." },
  { id: "running_one", label: "One node updating", group: "Fleet", ...UPDATE, running: [{ nodeId: "7C1001", outcome: "success", step: 2 }], hint: "Open Reservoir Node from Updating: the Living Update re-enters from the hub's state." },
  { id: "running_many", label: "Several nodes updating · mixed outcomes ahead", group: "Fleet", ...UPDATE, running: [
    { nodeId: "7C1001", outcome: "success", step: 1 },
    { nodeId: "7C1002", outcome: "success", step: 3 },
    { nodeId: "7C1003", outcome: "rolled_back", step: 1 },
    { nodeId: "7C1005", outcome: "unknown", step: 0 },
  ], hint: "Step with Next hub response: counts and per-node outcomes follow the hub, never a fleet success." },
  { id: "large", label: "Large fleet · 40 nodes, 23 ready", group: "Fleet", ...LARGE, hint: "Select all ready, review and update many nodes at once." },
  { id: "large_running", label: "Large fleet · 20 updating", group: "Fleet", ...LARGE, running: Array.from({ length: 20 }, (_, i) => ({
    nodeId: LARGE_READY[i],
    outcome: (["success", "success", "success", "unknown", "success", "rolled_back"] as const)[i % 6],
    step: i % 4,
  })), hint: "Compact per-node cards for a large update; outcomes arrive one hub response at a time." },
  { id: "every_outcome", label: "Every finished outcome (large fleet)", group: "Outcomes", ...LARGE, running: EVERY_OUTCOME, hint: "Open each finished node (under Other nodes, or Last update beside a node that is ready again) to see its outcome: success, unknown, rollback, failure, decline, the node's own claim, expiry, cancellation and closure." },
  { id: "partial", label: "Partial acceptance · a node becomes busy", group: "Requests", ...UPDATE, next: { busy: "7C1002" }, hint: "Update all ready: Tower Climate is refused (a configuration change started), the others are created." },
  { id: "replayed", label: "Lost answer · the retry is replayed", group: "Requests", ...UPDATE, next: { lose: true }, hint: "Update: the first answer is lost; Try again sends the same request and the hub answers replayed." },
  { id: "conflict", label: "Request key conflict", group: "Requests", ...UPDATE, next: { conflict: true }, hint: "Update: the hub refuses the key; a new review creates a new request." },
  { id: "artifact_change", label: "Firmware changes during review", group: "Requests", ...UPDATE, next: { uploadOnReview: true }, hint: "Open the review: at the next hub response another session uploads 0.2.4, which becomes the hub's current firmware; a review of the current firmware is withdrawn." },
  { id: "closed", label: "Over-the-air updates disabled on this hub", group: "Firmware on the hub", ...UPDATE, gate: false, hint: "Every node says why; USB stays available." },
  { id: "no_artifact", label: "No firmware on the hub", group: "Firmware on the hub", ...UPDATE, condition: "absent", hint: "Nothing to update to; Upload firmware adds one." },
  { id: "usb_only", label: "USB-only firmware on the hub", group: "Firmware on the hub", ...UPDATE, condition: "usb_only", hint: "The firmware installs over USB only." },
  { id: "store_degraded", label: "Firmware unavailable · store degraded", group: "Firmware on the hub", ...UPDATE, condition: "store_degraded", hint: "The hub withholds firmware it cannot vouch for; the library isn't listed. An upload still publishes." },
  { id: "store_failed", label: "Firmware store check failed", group: "Firmware on the hub", ...UPDATE, condition: "store_failed", hint: "No firmware is served until a check succeeds; every upload is refused." },
  { id: "recovery", label: "Recovery · re-anchor, refusal and USB reinstall", group: "Recovery", ...UPDATE, cases: {
    "7C1003": "fenced_reanchor",
    "7C1002": "fenced_refused",
    "7C1005": "journal_not_ready",
  }, hint: "NFT Node: reconnect it to the hub. Tower Climate: recovery refused (no live session). Backyard Camera: reinstall over USB." },
  { id: "blocked", label: "Other blocking reasons", group: "Recovery", ...UPDATE, cases: {
    "7C1002": "config_pending",
    "7C1003": "op_seq_exhausted",
    "7C1005": "image_unconfirmed",
  }, hint: "Configuration pending, an exhausted update counter, and an unconfirmed running image." },
];

/**
 * What the next upload answers (reference control, P4.2-OE1): a reference
 * file, the labels it carries, and the hub's recorded answer for it
 * (`ota-hub.json` `library.after_upload` / `upload_refused`). No file is
 * read; the person's own file choice is simulated.
 */
export type UploadChoice = UploadAnswerKey | UploadRefusalKey;
export const UPLOAD_FILES: Readonly<Record<UploadChoice, { file: string; version: string; build: string; label: string }>> = {
  compatible: { file: "nodegarden-0.2.4-c51d8e07.bin", version: "0.2.4", build: "c51d8e07", label: "0.2.4 with an over-the-air identity (accepted)" },
  usb_only: { file: "nodegarden-0.2.4-e2f7b0c4.bin", version: "0.2.4", build: "e2f7b0c4", label: "0.2.4 without an over-the-air identity (accepted, USB only)" },
  identity_conflict: { file: "nodegarden-0.2.3-b7e41c2a.bin", version: "0.2.3", build: "b7e41c2a", label: "Other bytes under the hub's 0.2.3 labels (refused: identity conflict)" },
  invalid_firmware: { file: "garden-notes.bin", version: "0.2.5", build: "a1b2c3d4", label: "Not a firmware image (refused)" },
  too_large: { file: "nodegarden-0.2.5-a1b2c3d4.bin", version: "0.2.5", build: "a1b2c3d4", label: "Larger than any board can hold (refused)" },
  store_unverified: { file: "nodegarden-0.2.4-c51d8e07.bin", version: "0.2.4", build: "c51d8e07", label: "Any file while the store check fails (refused)" },
};
/** The choices the band offers (store_unverified is the store_failed scenario's own answer). */
export const UPLOAD_CHOICES: readonly UploadChoice[] = ["compatible", "usb_only", "identity_conflict", "invalid_firmware", "too_large"];

export function otaScenario(id: string | null | undefined): OtaScenario {
  return OTA_SCENARIOS.find((s) => s.id === id) ?? OTA_SCENARIOS[0];
}

/**
 * Which of the Hub's recorded readiness cases describes a seed node by its
 * facts alone. Fixture authoring, not product logic: the reference shows
 * each case only as the Hub answered it.
 */
export function caseOf(n: Pick<SeedNode, "fw" | "fwBuild" | "power" | "connectivity">, artifact: { version: string; build_hash: string }): NodeCase {
  if (n.fw === artifact.version && n.fwBuild === artifact.build_hash) return "current";
  if (n.fw?.startsWith("0.1.")) return "legacy";
  if (n.power === "battery") return "battery";
  if (n.connectivity !== "online") return "stale";
  return "eligible";
}
