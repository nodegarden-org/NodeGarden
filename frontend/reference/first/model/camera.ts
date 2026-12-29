/**
 * Camera facts and wording of the first experience (P3-OE6). Pure.
 *
 * Three truths stay apart (docs/CAMERA_RUNTIME_CONTRACT.md §2): the board
 * CAN host a camera (profile), a camera IS configured (applied config),
 * and a camera actually STARTED (published runtime state). Only the third
 * makes a live view possible; a stored snapshot or a board id never does.
 *
 * Status and failure language are the production presenter's
 * (src/features/nodes/cameraPresentation.ts), reused, not copied, so the
 * reference and the Camera tab cannot disagree about what a state means.
 */
import { presentCameraStatus, type CameraStatus } from "../../../src/features/nodes/cameraPresentation";
import type { HubState } from "../hub";

/** Supported Alpha choices (CAMERA_RUNTIME_CONTRACT.md §8 "Resolutions"; onboarding CameraConfigStep.tsx). */
export const SNAPSHOT_SIZES = [
  { value: "svga", label: "800 × 600", name: "SVGA" },
  { value: "vga", label: "640 × 480", name: "VGA" },
] as const;
export const LIVE_SIZES = [
  { value: "vga", label: "640 × 480", name: "VGA" },
  { value: "qvga", label: "320 × 240", name: "QVGA" },
] as const;

export const sizeLabel = (v: string) => [...SNAPSHOT_SIZES, ...LIVE_SIZES].find((s) => s.value === v)?.label ?? v.toUpperCase();

/**
 * What the hub knows about this node's camera right now. `hub_unavailable`
 * comes first: without the hub nothing current can be said. Then the
 * production order: reachability before camera state.
 */
export type CameraNow = CameraStatus | { kind: "hub_unavailable" };

export function cameraNow(state: HubState, nodeId: string | null | undefined): CameraNow {
  if (state.connectivity === "unavailable") return { kind: "hub_unavailable" };
  const node = nodeId ? state.installation.nodes[nodeId] : undefined;
  const runtime = state.camera.runtime;
  return presentCameraStatus({
    configured: !!node?.applied?.camera,
    capable: true,
    state: runtime?.state ?? null,
    failure_code: runtime?.failure_code ?? null,
    sensor: runtime?.sensor ?? null,
    observed_at: runtime ? "just now" : null,
    connectivity: node && !state.camera.reachable ? "offline" : "online",
  });
}

/**
 * What the node reported about its camera before setup (`hardware_info.camera`,
 * published at startup before any camera config exists, §6). Evidence from
 * the node, not a check by a person.
 */
export type CameraEvidence =
  | { kind: "ready"; sensor: string | null }
  | { kind: "failed"; headline: string; explanation: string; next_step: string | null; code: string | null }
  | { kind: "not_reported" };

export function cameraEvidence(state: HubState, nodeId: string | null | undefined): CameraEvidence {
  const s = presentCameraStatus({
    configured: false,
    capable: true,
    state: nodeId ? state.camera.runtime?.state ?? null : null,
    failure_code: state.camera.runtime?.failure_code ?? null,
    sensor: state.camera.runtime?.sensor ?? null,
    observed_at: null,
    connectivity: "online",
  });
  if (s.kind === "ready") return { kind: "ready", sensor: s.sensor };
  if (s.kind === "failed") return { kind: "failed", headline: s.headline, explanation: s.explanation, next_step: s.next_step, code: s.failure_code };
  return { kind: "not_reported" };
}

/** The positioning entry on Completion: what it can honestly promise now. */
export function previewEntryCopy(now: CameraNow): string {
  switch (now.kind) {
    case "ready": return "Use a live preview to position your camera.";
    case "failed": return `${now.headline}. The preview needs a working camera.`;
    case "offline": return "Your node isn't reachable right now, so the preview can't open yet.";
    case "hub_unavailable": return "Your hub isn't reachable right now, so the preview can't open yet.";
    case "unknown": return "Your camera hasn't reported that it started yet. The preview opens once it has.";
    case "not_supported": return "This node reports that it has no camera.";
  }
}

/** The camera's first-snapshot line on Completion, from setup success AND runtime truth (no promises). */
export function snapshotExpectation(now: CameraNow, stored: number): { kind: string; text: string } {
  if (stored > 0) return { kind: "snapshot_stored", text: "Its first snapshot is stored on your hub." };
  switch (now.kind) {
    case "ready": return { kind: "snapshot_pending", text: "Its first snapshot will arrive automatically." };
    case "failed": return { kind: "snapshot_blocked", text: "No snapshots can be taken until the camera works." };
    case "offline": return { kind: "snapshot_offline", text: "Snapshots start once your node is reachable again." };
    case "hub_unavailable": return { kind: "snapshot_unknown", text: "Snapshots can't be confirmed while your hub is unreachable." };
    default: return { kind: "snapshot_unknown", text: "Its first snapshot arrives once the camera has started." };
  }
}

/** The settings a person sees, as values. */
export function cameraSummary(c: { snapshot_resolution: string; stream_resolution: string }) {
  return { snapshot: sizeLabel(c.snapshot_resolution), live: sizeLabel(c.stream_resolution) };
}
