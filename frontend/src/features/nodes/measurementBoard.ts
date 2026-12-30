import type { AlertRule } from "../../api/types";
import type { ConfigRevision, MeasurementInventoryItem, MeasurementInventoryResponse, NodeSnapshot } from "../../api/nodeDetail";
import type { BoardGroup } from "../../design-system/product/MeasurementBoard";
import type {
  ConfiguredLimits, MeasurementHistory, MeasurementKind, MeasurementPresentation, MeasurementReading,
} from "../../design-system/product/types";
import { formatRelativeTime, formatTimestamp } from "../../lib/formatters";
import { enabledRulesForMeasurement, formatScalar, presentInterpretation, presentReading } from "./nodeDetailPresentation";

export type Scope = { kind: "garden" | "system" | "node"; id: string };
export type BoardSource = {
  node: NodeSnapshot;
  inventory: MeasurementInventoryResponse;
  config?: ConfigRevision;
  current: boolean;
};
export type Channel = BoardSource & {
  id: string;
  item: MeasurementInventoryItem;
  source: string;
  interval?: number;
};

/** Inventory order and exact IDs, including direct garden nodes. No name-based joins. */
export function boardChannels(scope: Scope, sources: BoardSource[]) {
  const channels = new Map<string, Channel>();
  const groups = new Map<string, BoardGroup & { measurementIds: string[] }>();
  const seen = new Set<string>();
  for (const source of sources) {
    const { node, inventory, config } = source;
    const owner = scope.kind === "garden" ? node.garden_id : scope.kind === "system" ? node.system_id : node.node_id;
    if (owner !== scope.id || node.provisioning_state !== "provisioned" || seen.has(node.node_id)
      || node.node_id !== inventory.node_id || !node.registration_id || node.registration_id !== inventory.registration_id
      || inventory.coverage.status !== "known" || inventory.applied_revision_status !== "known") continue;
    seen.add(node.node_id);
    const groupBySystem = scope.kind === "garden" && node.system_id;
    const groupId = groupBySystem ? "system-" + node.system_id : "node-" + node.node_id;
    const group = groups.get(groupId) ?? {
      id: groupId, label: groupBySystem ? node.system_name ?? node.system_id! : node.name, measurementIds: [] as string[],
    };
    const names = new Set<string>();
    const repeated = new Set<string>();
    for (const item of inventory.items) {
      if (names.has(item.display_name)) repeated.add(item.display_name);
      names.add(item.display_name);
    }
    const matches = node.config?.applied_version === inventory.applied_version;
    const intervals = matches && config?.config_version === inventory.applied_version ? config.body.intervals : undefined;
    for (const item of inventory.items) {
      const id = scope.kind === "node" ? item.measurement_id
        : encodeURIComponent(node.node_id) + ":" + encodeURIComponent(item.measurement_id);
      const provenance = [node.name];
      if (scope.kind !== "node") provenance.push(node.node_id);
      if (repeated.has(item.display_name)) provenance.push(item.measurement_id);
      channels.set(id, {
        ...source, current: source.current && matches, item, id, source: provenance.join(" · "),
        interval: intervals?.[item.device_id],
      });
      group.measurementIds.push(id);
    }
    groups.set(groupId, group);
  }
  return { channels, groups: scope.kind === "node" ? undefined : [...groups.values()] };
}

export function measurementKind(item: Pick<MeasurementInventoryItem, "semantic_type" | "display_name">): MeasurementKind {
  switch (item.semantic_type) {
    case "acidity": return "ph";
    case "conductivity": return "ec";
    case "temperature": return "water_temperature"; // shared temperature quantity and thermometer
    case "humidity": return "relative_humidity";
    case "moisture": return "soil_moisture";
    case "state": return item.display_name === "Water level" ? "water_level_switch" : "generic";
    default: return "generic";
  }
}

export function rulesForChannel({ item, node }: Channel, rules: AlertRule[]) {
  return enabledRulesForMeasurement(rules, item.measurement_id).filter(rule => {
    if (rule.scope_type === "global") return true;
    if (!rule.scope_id) return false;
    if (rule.scope_type === "node") return rule.scope_id === node.node_id;
    if (rule.scope_type === "garden") return rule.scope_id === node.garden_id;
    return rule.scope_type === "system" && rule.scope_id === node.system_id;
  });
}

/** Only unambiguous boundaries can be rendered by the instrument. The rule
 * list retains every exact predicate, including equality and inside-range. */
export function configuredLimits(rules: AlertRule[]): ConfiguredLimits | undefined {
  const limits: ConfiguredLimits = { display: "" };
  const ambiguous = new Set<string>();
  for (const rule of rules) {
    if (rule.severity === "info") continue;
    const critical = rule.severity === "critical";
    const low = critical ? "criticalLow" : "low";
    const high = critical ? "criticalHigh" : "high";
    const op = rule.operator;
    const lower = op === "outside_range" ? rule.threshold_min : op === "lt" || op === "lte" ? rule.threshold_value : null;
    const upper = op === "outside_range" ? rule.threshold_max : op === "gt" || op === "gte" ? rule.threshold_value : null;
    for (const [key, value] of [[low, lower], [high, upper]] as const) {
      if (typeof value !== "number" || !Number.isFinite(value)) continue;
      if (limits[key] !== undefined && limits[key] !== value) ambiguous.add(key);
      limits[key] = value;
    }
  }
  if (ambiguous.size) return;
  if (limits.low !== undefined && limits.high !== undefined) limits.display = limits.low + "–" + limits.high;
  return Object.keys(limits).length > 1 ? limits : undefined;
}

export function presentChannel(channel: Channel, history?: MeasurementHistory, limits?: ConfiguredLimits): MeasurementPresentation {
  const { id, node, item, current, source } = channel;
  const { verdict, technical, valueKind, episodesUnavailable } = presentReading(item, node.node_id, current);
  const interpretation = presentInterpretation(item);
  const state = item.semantic_type === "state" || item.semantic_type === "boolean";
  const value = item.latest?.value;
  const display = interpretation.showsSemanticValue && value != null && !item.latest?.uncalibrated && !item.latest?.unscaled
    && (Number.isFinite(value) || state) ? formatScalar(value) : undefined;
  const lastKnown = display !== undefined && valueKind === "last" ? { display } : undefined;
  let reading: MeasurementReading;
  if (valueKind === "current" && display !== undefined) {
    reading = { status: "current", display, value: !state && typeof value === "number" ? value : undefined };
  } else if (verdict.historical) reading = { status: "unavailable", lastKnown };
  else if (!interpretation.showsSemanticValue) reading = { status: "calibration_required" };
  else if (item.state === "failed" || item.state === "unknown") reading = { status: "unavailable", lastKnown };
  else if (item.state === "stale" && (item.has_reported || item.living?.reason === "overdue")) reading = { status: "overdue", lastKnown };
  else reading = { status: item.has_reported ? "unavailable" : "waiting" };

  const when = item.latest?.timestamp ?? item.last_reported_at;
  let freshness = when && Number.isFinite(Date.parse(when))
    ? (reading.status === "current" ? "" : "Last reported ") + formatRelativeTime(when)
    : item.has_reported ? "Time unavailable" : "Never reported";
  let unit = item.unit;

  // Keep the Hub's breach value and time together. A conflicting buffered
  // sample stays in technical history and cannot stand in for this evidence.
  const evidence = item.threshold_evidence;
  if (evidence && interpretation.showsSemanticValue) {
    const timed = Number.isFinite(Date.parse(evidence.timestamp));
    const known = Number.isFinite(evidence.value) ? { display: formatScalar(evidence.value) } : undefined;
    if (current && !episodesUnavailable && item.state !== "failed"
        && evidence.current && evidence.receipt_time === false && timed && known) {
      reading = { status: "current", display: known.display, value: state ? undefined : evidence.value };
    } else {
      reading = { status: reading.status === "overdue" ? "overdue" : "unavailable", lastKnown: known };
    }
    unit = evidence.unit;
    freshness = !timed ? "Breach time unavailable" : evidence.receipt_time
      ? "Breach received " + formatTimestamp(evidence.timestamp) + " · Measurement time unconfirmed"
      : "Breach measured " + formatTimestamp(evidence.timestamp);
  }
  const reasons = [
    verdict.historical && verdict.label, verdict.reason, verdict.dataGap,
    item.state === "failed" && !verdict.reason.includes(technical.label)
      && !verdict.dataGap?.includes(technical.label) && technical.label,
    item.state === "failed" && technical.reason,
    item.state === "unknown" && technical.reason, interpretation.placeholder,
    interpretation.rawEvidence && "Raw signal " + interpretation.rawEvidence,
    episodesUnavailable && "Current alert episodes are unavailable.",
  ].filter(Boolean);
  return {
    id, name: item.display_name, source, freshness, reading, history, limits,
    assessment: { state: verdict.state, reason: [...new Set(reasons)].join(" · ") },
    unit: state || !interpretation.showsSemanticValue ? "" : unit ?? "",
    kind: measurementKind(item), precision: 2,
    quantity: item.semantic_type === "pressure" || item.semantic_type === "illuminance" ? item.semantic_type : undefined,
  };
}
