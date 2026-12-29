/** Alternate, planner-backed Workshop snapshots. The original manual
 * installations never acquire inferred recipes, models or plans. */
import type { HubSeed } from "../../first/hub";
import type { Entry } from "../../first/fixtures/planner";
import type { StoredRevision, HardwareSource } from "../../first/model/edit";
import type { Actions } from "../model/configuration";
import { discoveredOf, seedOf } from "./seeds";
import records from "./hardware-hub.json";

type RecordSet = { revision: StoredRevision; actions: Actions; previews: Record<string, Entry & { bases: string[] }> };
const installations = records as unknown as Record<string, RecordSet>;
export const evidenceOptions = [
  { value: "stored", label: "Stored plans · confirmed hardware" },
  { value: "manual", label: "Manual configurations · no plans" },
  { value: "missing", label: "Board report unavailable" },
  { value: "conflict", label: "Contradictory board report" },
  { value: "legacy", label: "Unrecognised configuration field" },
];

export function withHardware(seed: HubSeed, name: string, mode: string, refusal: HardwareSource["refusal"]): HubSeed {
  if (mode === "manual" || !["household", "small"].includes(name)) return seed;
  const nodes = { ...seed.installation.nodes };
  const discovered = [...seed.discovered];
  for (const item of seedOf(name).nodes) {
    const id = item.nodeId;
    const record = installations[id];
    if (!record) continue;
    const n = nodes[id];
    const revision = structuredClone(record.revision);
    if (mode === "legacy") Object.assign(revision.body, { legacy_option: true });
    const plan = revision.wiring_plan;
    const expected = plan.devices.flatMap(d => d.provides.map(p =>
      ({ id: p.measurement_id, measurement: p.measurement, instanceKey: d.instance_key })));
    const channels = expected.map(e => {
      const previous = n.channels.find(c => c.id === e.id && c.instanceKey === e.instanceKey && c.measurement === e.measurement);
      return previous ?? { ...e, data: { state: "never_reported" as const } };
    });
    nodes[id] = { ...n, revision, channels, applied: { sensors: plan.devices.length, expected, camera: null } };
    const report = discoveredOf(item);
    if (mode === "missing") report.board = { profileId: null, source: "unknown" };
    if (mode === "conflict") report.board = { profileId: "bp_esp32cam", source: "reported" };
    discovered.push(report);
  }
  return { installation: { ...seed.installation, nodes }, discovered, hardware: {
    refusal,
    report: id => {
      const item = seedOf(name).nodes.find(n => n.nodeId === id);
      return mode === "missing" && item && installations[id] ? discoveredOf(item) : null;
    },
    previews: (id, base) => Object.fromEntries(Object.entries(installations[id]?.previews ?? {})
      .filter(([, entry]) => entry.bases.includes(base))),
  } };
}

export function revisionProfile(revision: StoredRevision) {
  const p = revision.wiring_plan;
  return { body: revision.body, actions: installations[p.node_id].actions,
    keys: Object.fromEntries(p.devices.map(d => [d.instance_key, d.device_id])) };
}
