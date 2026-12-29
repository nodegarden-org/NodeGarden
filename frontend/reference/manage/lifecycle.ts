import type { NodeSnapshot, NodeActionAvailabilityMap, FreshnessAssessment } from "../../src/api/nodeDetail";
import type { HubState } from "../first/hub";
import type { Registration } from "./configurationHub";
import data from "./fixtures/technical-hub.json";

type RecordView = {
  snapshot: NodeSnapshot;
  generation: number;
  schedule: Pick<FreshnessAssessment, "sleep_schedule" | "sleep_phase" | "expected_contact_interval_seconds" | "next_expected_contact_at">;
  actions: Pick<NodeActionAvailabilityMap, "enter_on_demand_mode" | "enter_sleep_mode" | "view_history" | "remove_from_hub">;
};
const records = data.records as unknown as Record<string, Record<string, RecordView>>;

export function technicalRecord(seed: string, id: string, generation: number) {
  const view = records[seed]?.[id];
  return view && view.generation === generation && view.snapshot.node_id === id ? view : null;
}

export const outcomes = {
  success: "Confirmed", storage: "Storage failure", refused: "Request refused",
  lost: "Lost response · removed", retained: "Lost response · still registered",
};
export type Outcome = keyof typeof outcomes;
export type Removal = {
  id: string; name: string; generation: number; outcome: Outcome;
  phase: "pending" | "unknown" | "checking" | "storage" | "refused" | "retained" | "removed" | "changed";
};

export function removalAnswer(op: Removal, generation: number | undefined, connected: boolean): Removal["phase"] {
  if (!connected) return "unknown";
  if (generation !== op.generation) return "changed";
  if (op.phase === "checking") return op.outcome === "lost" || op.outcome === "success" ? "removed" : "retained";
  if (op.outcome === "lost" || op.outcome === "retained") return "unknown";
  return op.outcome === "success" ? "removed" : op.outcome;
}

export function desiredBody(state: HubState, id: string, r: Registration) {
  if (r.desired === r.applied) return r.profile.body;
  if (r.op?.version === r.desired && r.op.nodeId === id && r.op.generation === r.generation)
    return r.op.expected ?? { ...r.profile.body, intervals: r.op.requested };
  const op = r.hardwareCommand && state.operations[r.hardwareCommand];
  if (op && op.submission.edit && op.plan && op.attempt.generation === r.generation &&
      op.attempt.nodeId === id && op.attempt.configVersion === r.desired)
    return { ...op.submission.edit.settings, devices: op.plan.config_devices, intervals: op.plan.config_intervals };
  return null;
}

export function stamp(value: string | null) {
  return value ? new Date(value).toISOString().slice(0, 19).replace("T"," ") + " UTC" : "Unknown";
}
