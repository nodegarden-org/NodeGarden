import type { AlertScopeType } from "../../../src/api/types";
import type { RuleMeasurementChoice } from "../../../src/features/alerts/ruleEditorModel";
import { MEASUREMENTS } from "../../first/fixtures/catalog";

type RuleNode = {
  nodeId: string;
  gardenId: string | null;
  systemId: string | null;
  name: string | null;
  channels: readonly { id: string; measurement: string }[];
};

// Use the same recorded topology as the rule port. Group by the wire key,
// never by quantity or instance. Only the Hub preview determines reach.
export function ruleMeasurements(nodes: readonly RuleNode[], scope: AlertScopeType, id: string | null) {
  const byKey = new Map<string, { kinds: Set<string>; sources: Set<string> }>();
  for (const node of nodes) {
    if (scope !== "global" && (!id || id !== (scope === "node" ? node.nodeId :
      scope === "garden" ? node.gardenId : node.systemId))) continue;
    for (const channel of node.channels) {
      const group = byKey.get(channel.id) ?? { kinds: new Set<string>(), sources: new Set<string>() };
      group.kinds.add(channel.measurement);
      group.sources.add(node.name || node.nodeId);
      byKey.set(channel.id, group);
    }
  }

  const choices: RuleMeasurementChoice[] = [];
  for (const [key, { kinds, sources }] of byKey) {
    const conflict = kinds.size > 1;
    const entry = conflict ? undefined : MEASUREMENTS.find(m => kinds.has(m.measurement));
    const label = conflict ? "Conflicting measurements" : entry?.label ?? "Unknown measurement";
    choices.push({ key, label, sources: [...sources], conflict, unit: entry?.canonical_unit || null });
  }
  return choices;
}
