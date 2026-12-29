/** D-9 recordings from test_alpha_p4_calibration.py. Alternate installations
 * use the hub-validated manual profile, never an inferred wiring plan. */
import type { CalibrationRecordDetail, CalibrationSaveResult, CalibrationSession } from "../../../src/api/calibration";
import type { ActionAvailability, ActiveCalibration, CalibrationWorkflow } from "../../../src/api/nodeDetail";
import type { HubSeed } from "../../first/hub";
import type { Registration } from "../configurationHub";
import ranges from "../fixtures/ranges-camera.json";
import recorded from "../fixtures/calibration-hub.json";

export const modes = [
  ["generic", "Generic analog · first range"], ["scaled", "Generic analog · previous range"],
  ["soil", "Soil · decreasing signal"], ["increasing", "Soil · increasing signal"],
  ["equal", "Soil · identical anchors"], ["stale_reading", "Soil · stale reading"],
  ["missing_reading", "Soil · no reading"], ["unsynced", "Soil · configuration refused"],
  ["legacy", "Camera · retained settings"], ["failed", "Camera · failed to initialise"],
  ["queued", "Camera · offline queue"], ["camera", "Camera · configured"],
  ["active", "Recalibrate · active record"], ["first", "First calibration"], ["multiple", "Two pH probes"],
  ["busy", "Session on the other probe"], ["blocked", "Battery · on-demand required"],
  ["missing", "Old coefficients unavailable"], ["unstable", "Signal keeps moving"], ["loss", "Stability lost after selection"],
  ["timeout", "Stability timeout warning"], ["close", "Second signal too close"],
  ["rejected", "Candidate rejected"], ["pending", "Pending · hold for inspection"],
  ["unknown", "Application outcome unknown"], ["lost_start", "Start response lost"],
  ["lost_capture", "Capture response lost"], ["lost_save", "Save response lost"],
  ["lost_abort", "Abort response lost"], ["stale", "Stale stability evidence"],
  ["mismatch", "Different candidate record"], ["ended", "Session disappeared"],
].map(([value, label]) => ({ value, label }));
export const scenarioOf = (value: string | null) => modes.find(m => m.value === value)?.value ?? "active";
type Sample = { read: CalibrationSession; samples: number[] };
type Snapshot = { actions: Record<string, ActionAvailability>; profile: Registration["profile"] };
export const evidence = recorded as unknown as {
  normal: Pick<Snapshot, "actions">; blocked: Snapshot; multiple: Snapshot;
  trace: Record<"settling" | "stable" | "moving" | "ready" | "close", Sample> & {
    during: { state: string; calibration_workflow: CalibrationWorkflow; active_calibration: ActiveCalibration };
    waiting: { calibration_workflow: CalibrationWorkflow };
    after: { active_calibration: ActiveCalibration };
    retained: { active_calibration: ActiveCalibration };
    other: ActionAvailability; pending: ActionAvailability;
    start: CalibrationSession; warning: CalibrationSession; one: CalibrationSession; two: CalibrationSession;
    saved: CalibrationSaveResult; old: CalibrationRecordDetail;
    candidate: CalibrationRecordDetail; record: CalibrationRecordDetail; rejected: CalibrationRecordDetail;
    refusal: { message: string }; abort: string;
  };
};
export const bed = "4F21A0";
export const terrace = "C4A012";
export const moduleNode = (mode: string) => ["queued","camera","legacy","failed"].includes(mode) ? terrace :
  ["generic","scaled","soil","equal","increasing","stale_reading","missing_reading","unsynced"].includes(mode) ? bed : null;
export const conductivity = ranges.ec as unknown as { trace: typeof evidence.trace; actions: Record<string, ActionAvailability> };
export const reservoir = "90723C";
export function alternative(mode: string, id: string) {
  if (id === bed && (mode === "generic" || mode === "scaled")) return ranges[mode] as unknown as Snapshot;
  if (id === terrace && (mode === "legacy" || mode === "queued" || mode === "camera" || mode === "failed"))
    return ranges[mode === "failed" ? "camera" : mode] as unknown as Snapshot;
  if (id !== reservoir) return;
  if (mode === "multiple" || mode === "busy") return evidence.multiple;
  if (mode === "blocked") return evidence.blocked;
}

export function installationFor(seed: HubSeed, mode: string): HubSeed {
  const id = moduleNode(mode) ?? reservoir;
  const row = alternative(mode, id);
  const n = seed.installation.nodes[id];
  if (!row || !n) return seed;
  const expected = Object.entries(row.profile.keys).map(([instanceKey, id]) => ({ id, instanceKey, measurement: mode === "generic" || mode === "scaled" ? "generic_analog" : "ph" }));
  const node = { ...n, revision: undefined, applied: { sensors: expected.length, expected, camera: row.profile.body.camera ?? null },
    channels: expected.map(e => ({ ...e, data: { state: "never_reported" as const } })) };
  return { ...seed, installation: { ...seed.installation, nodes: { ...seed.installation.nodes, [id]: node } } };
}
