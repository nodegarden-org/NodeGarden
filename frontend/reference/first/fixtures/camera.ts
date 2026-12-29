/**
 * FIXTURE ADAPTER — camera runtime and live-view answers (P3-OE6).
 *
 * Stands in for what the hub can actually report about an ESP32-CAM
 * (docs/CAMERA_RUNTIME_CONTRACT.md §2, §5, §13, §17b): the node's
 * published camera runtime state (`hardware_info.camera`, then
 * `runtime_status.camera`), whether the node is reachable, and how the
 * hub's live-view relay would answer a viewer. Nothing here contacts a
 * node, opens a stream or captures an image. The preview frame is a
 * drawn, visibly labelled illustration, never media from a camera.
 */
import type { CameraFailureCode, CameraRuntimeState } from "../../../src/api/nodeDetail";

/** How the hub's live relay answers a start (the production taxonomy, §17b). */
export type LiveAnswer = "connects" | "stream_in_use" | "stream_connect_failed";

export type CameraScenario = {
  id: string;
  label: string;
  /** Published runtime state; null: the node has not reported one. */
  runtime: { state: CameraRuntimeState; sensor: string | null; failure_code: CameraFailureCode | null } | null;
  /** Whether the node is reachable after setup (offline is not a broken camera). */
  reachable: boolean;
  live: LiveAnswer;
};

export const CAMERA_SCENARIOS: readonly CameraScenario[] = [
  { id: "ready", label: "Camera ready (OV2640); live preview opens", runtime: { state: "ready", sensor: "OV2640", failure_code: null }, reachable: true, live: "connects" },
  { id: "busy", label: "Camera ready; live view already open elsewhere", runtime: { state: "ready", sensor: "OV2640", failure_code: null }, reachable: true, live: "stream_in_use" },
  { id: "stream_failed", label: "Camera ready; live view can't be opened", runtime: { state: "ready", sensor: "OV2640", failure_code: null }, reachable: true, live: "stream_connect_failed" },
  { id: "failed", label: "Camera failed: sensor not detected", runtime: { state: "failed", sensor: "OV2640", failure_code: "sensor_not_detected" }, reachable: true, live: "connects" },
  { id: "offline", label: "Node unreachable after setup", runtime: { state: "ready", sensor: "OV2640", failure_code: null }, reachable: false, live: "connects" },
  { id: "unknown", label: "No camera state reported yet", runtime: null, reachable: true, live: "connects" },
];

export const cameraScenario = (id: string | null | undefined) =>
  CAMERA_SCENARIOS.find((s) => s.id === id) ?? CAMERA_SCENARIOS[0];

/* A drawn stand-in for one live frame, labelled on the image itself. Not a token consumer: artwork. */
const frame = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480">
<defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#CFE0E6"/><stop offset="1" stop-color="#E8EFE9"/></linearGradient></defs>
<rect width="640" height="480" fill="url(#s)"/>
<rect y="330" width="640" height="150" fill="#A48D72"/>
<rect x="60" y="300" width="250" height="60" rx="8" fill="#7C5E45"/>
<g fill="#5E9156"><ellipse cx="110" cy="270" rx="34" ry="22"/><ellipse cx="160" cy="240" rx="30" ry="40"/><ellipse cx="215" cy="262" rx="36" ry="26"/><ellipse cx="265" cy="250" rx="28" ry="34"/></g>
<g fill="#C44B43"><circle cx="150" cy="262" r="9"/><circle cx="232" cy="270" r="8"/></g>
<rect x="380" y="250" width="200" height="100" rx="10" fill="#EEF1EC" stroke="#9FAFA4" stroke-width="3"/>
<g fill="#6E9E63"><ellipse cx="430" cy="240" rx="26" ry="20"/><ellipse cx="480" cy="226" rx="22" ry="30"/><ellipse cx="530" cy="242" rx="26" ry="18"/></g>
<rect x="16" y="16" width="408" height="40" rx="8" fill="#182431"/>
<text x="32" y="43" font-family="sans-serif" font-size="19" fill="#FFFFFF">SIMULATED PREVIEW · not a live image</text>
</svg>`;

export const FIXTURE_PREVIEW_FRAME = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(frame)}`;
