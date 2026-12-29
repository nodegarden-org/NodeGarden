import type { patchAlertRule, RuleMeasurements } from "../../api/alerts";
import type {
  AlertRule,
  AlertScopeType,
  GardenListItem,
  NodeListItem,
  RuleImpactPreviewResponse,
} from "../../api/types";

export type RuleMeasurementChoice = {
  key: string;
  label: string;
  unit: string | null;
  conflict: boolean;
  sources: string[];
};

// The Hub has already restricted these Applied Config channels to the scope.
// One exact wire key can reach different kinds of sensor on different nodes.
export function ruleMeasurementChoices({ items, unknown_config_node_count }: RuleMeasurements): RuleMeasurementChoice[] {
  const groups = new Map<string, RuleMeasurements["items"]>();
  for (const item of items) {
    const group = groups.get(item.measurement_id);
    if (group) group.push(item);
    else groups.set(item.measurement_id, [item]);
  }
  return [...groups].map(([key, group]) => {
    const first = group[0];
    const conflict = group.some(item => item.unit !== first.unit
      || item.semantic_type !== first.semantic_type || item.display_name !== first.display_name);
    return {
      key,
      label: conflict ? "Conflicting measurements" : first.display_name,
      sources: group.map(item => item.node_name || item.node_id),
      conflict,
      unit: conflict || unknown_config_node_count !== 0 ? null : first.unit,
    };
  });
}

type RuleUpdate = Parameters<typeof patchAlertRule>[1];
type RuleFields = Required<Omit<RuleUpdate, "expected_condition">>;

// Send only edits. Guard even a single limit against the full original condition.
export function changedRuleFields(saved: RuleFields, draft: RuleFields): RuleUpdate {
  const keys = Object.keys(draft) as (keyof RuleFields)[];
  const update: RuleUpdate = Object.fromEntries(
    keys.filter(key => saved[key] !== draft[key]).map(key => [key, draft[key]]),
  );
  const { measurement_id, operator, threshold_value, threshold_min, threshold_max } = saved;
  const original = { measurement_id, operator, threshold_value, threshold_min, threshold_max };
  if (Object.keys(original).some(key => key in update)) update.expected_condition = original;
  return update;
}

export type RuleScopeContext = {
  measurements?: (scope: AlertScopeType, id: string | null) => RuleMeasurementChoice[];
  scopeType: AlertScopeType;
  scopeId: string | null;
  label: string;
  gardenId?: string | null;
  systemId?: string | null;
  nodeId?: string | null;
};

export type RuleScopeOption = {
  scopeType: AlertScopeType;
  scopeId: string | null;
  label: string;
};

export function initialReachingFilter(context: RuleScopeContext): boolean {
  return context.scopeType !== "global";
}

export function newRuleScopeSelection(scopeType: AlertScopeType): {
  scope_type: AlertScopeType;
  scope_id: null;
} {
  return { scope_type: scopeType, scope_id: null };
}

export function normalizeRuleMeasurementId(measurementId: string): string {
  return measurementId.trim();
}

export function rulesReachingContext(
  rules: AlertRule[],
  context: RuleScopeContext,
  gardens: GardenListItem[],
  nodes: NodeListItem[],
): AlertRule[] {
  if (context.scopeType === "global") return rules;

  const direct = resolveContextIds(context, gardens, nodes);
  if (!direct.contextExists) {
    return rules.filter((rule) => rule.scope_type === "global");
  }
  const gardenSystemIds = new Set(
    gardens
      .find((garden) => garden.garden_id === direct.gardenId)
      ?.systems.map((system) => system.system_id) ?? [],
  );
  const gardenNodeIds = new Set(
    nodes
      .filter((node) => node.garden_id === direct.gardenId)
      .map((node) => node.node_id),
  );
  const systemNodeIds = new Set(
    nodes
      .filter((node) =>
        node.system_id === direct.systemId
        && node.garden_id === direct.gardenId)
      .map((node) => node.node_id),
  );

  return rules.filter((rule) => {
    if (rule.scope_type === "global") return true;
    if (context.scopeType === "garden") {
      if (rule.scope_type === "garden") return rule.scope_id === direct.gardenId;
      if (rule.scope_type === "system") return gardenSystemIds.has(rule.scope_id ?? "");
      return gardenNodeIds.has(rule.scope_id ?? "");
    }
    if (context.scopeType === "system") {
      if (rule.scope_type === "garden") return rule.scope_id === direct.gardenId;
      if (rule.scope_type === "system") return rule.scope_id === direct.systemId;
      return systemNodeIds.has(rule.scope_id ?? "");
    }
    if (rule.scope_type === "garden") return rule.scope_id === direct.gardenId;
    if (rule.scope_type === "system") return rule.scope_id === direct.systemId;
    return rule.scope_id === direct.nodeId;
  });
}

export function scopeOptions(
  gardens: GardenListItem[],
  nodes: NodeListItem[],
): RuleScopeOption[] {
  const options: RuleScopeOption[] = [
    { scopeType: "global", scopeId: null, label: "Everywhere" },
  ];
  for (const garden of gardens) {
    options.push({ scopeType: "garden", scopeId: garden.garden_id, label: garden.name });
    for (const system of garden.systems) {
      options.push({
        scopeType: "system",
        scopeId: system.system_id,
        label: `${garden.name} · ${system.name}`,
      });
    }
  }
  for (const node of nodes) {
    options.push({
      scopeType: "node",
      scopeId: node.node_id,
      label: node.name ?? node.node_id.slice(0, 8),
    });
  }
  return options;
}

export function scopeLabel(
  scopeType: AlertScopeType,
  scopeId: string | null,
  options: RuleScopeOption[],
): string {
  return options.find(
    (option) => option.scopeType === scopeType && option.scopeId === scopeId,
  )?.label ?? (scopeType === "global" ? "Everywhere" : `Unknown ${scopeType}`);
}

export function persistedRuleScopeValue(
  rule: Pick<AlertRule, "scope_type" | "scope_id">,
  options: RuleScopeOption[],
): string {
  return `${scopeLabel(rule.scope_type, rule.scope_id, options)} · ${rule.scope_type}`;
}

export function previewInputIsComplete(
  scopeType: AlertScopeType,
  scopeId: string | null,
  measurementId: string,
  options: RuleScopeOption[],
): boolean {
  const measurement = normalizeRuleMeasurementId(measurementId);
  return measurement.length > 0
    && measurement.length <= 100
    && scopeSelectionIsValid(scopeType, scopeId, options);
}

export function scopeSelectionIsValid(
  scopeType: AlertScopeType,
  scopeId: string | null,
  options: RuleScopeOption[],
): boolean {
  if (scopeType === "global") return scopeId === null;
  return options.some((option) =>
    option.scopeType === scopeType && option.scopeId === scopeId);
}

export type PreviewDisplayState = "pending" | "error" | "ready";

/**
 * What the impact block may claim right now.
 *
 * The network input is debounced, so a settled result can belong to an older
 * measurement id. While the debounced value trails the typed one, the block
 * stays pending instead of presenting a stale reach as current.
 */
export function previewDisplayState(
  currentMeasurementId: string,
  requestedMeasurementId: string,
  queryState: PreviewDisplayState,
): PreviewDisplayState {
  return normalizeRuleMeasurementId(currentMeasurementId) === requestedMeasurementId
    ? queryState
    : "pending";
}

export function impactCopy(result: RuleImpactPreviewResponse): {
  matched: string;
  unknown: string | null;
} {
  const totalNoun = result.total_provisioned_nodes === 1 ? "node" : "nodes";
  const matched = `${result.matched_node_count} of ${result.total_provisioned_nodes} ${totalNoun} will be watched.`;
  if (result.unknown_config_node_count === 0) return { matched, unknown: null };
  return {
    matched,
    unknown: result.unknown_config_node_count === 1
      ? "1 node could not be checked because its applied configuration is unavailable."
      : `${result.unknown_config_node_count} nodes could not be checked because their applied configurations are unavailable.`,
  };
}

function resolveContextIds(
  context: RuleScopeContext,
  gardens: GardenListItem[],
  nodes: NodeListItem[],
) {
  const nodeId = context.scopeType === "node" ? context.scopeId : null;
  const contextNode = nodeId
    ? nodes.find((node) => node.node_id === nodeId)
    : undefined;
  const requestedSystemId = context.scopeType === "node"
    ? contextNode?.system_id ?? null
    : context.scopeType === "system" ? context.scopeId : null;
  const systemGarden = requestedSystemId
    ? gardens.find((garden) => garden.systems.some((system) => system.system_id === requestedSystemId))
    : undefined;
  const nodeGarden = contextNode?.garden_id
    ? gardens.find((garden) => garden.garden_id === contextNode.garden_id)
    : undefined;
  const gardenId = context.scopeType === "node"
    ? nodeGarden?.garden_id ?? null
    : context.scopeType === "system"
      ? systemGarden?.garden_id ?? null
      : context.scopeType === "garden" ? context.scopeId : null;
  const systemId = context.scopeType === "node"
    ? systemGarden?.garden_id === gardenId ? requestedSystemId : null
    : requestedSystemId;
  const gardenExists = gardenId !== null
    && gardens.some((garden) => garden.garden_id === gardenId);
  return {
    gardenId,
    systemId,
    nodeId,
    contextExists: context.scopeType === "garden"
      ? gardenExists
      : context.scopeType === "system"
        ? Boolean(systemGarden && gardenExists)
        : Boolean(contextNode),
  };
}
