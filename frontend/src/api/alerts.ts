import { apiJsonRequest } from "./client";
import type { JournalAlertItem } from "./journal";
import type {
  ListResponse,
  PaginatedResponse,
  AlertRule,
  AlertEvent,
  AlertEventCursor,
  AlertOperator,
  AlertScopeType,
  AlertSeverity,
  RuleImpactPreviewRequest,
  RuleImpactPreviewResponse,
} from "./types";

// ---------------------------------------------------------------------------
// Rules
// ---------------------------------------------------------------------------

export function getAlertRules(filters?: {
  scopeType?: AlertScopeType;
  scopeId?: string;
  measurementId?: string;
  enabled?: boolean;
}) {
  return apiJsonRequest<ListResponse<AlertRule>>("/alerts/rules", {
    params: {
      scope_type: filters?.scopeType,
      scope_id: filters?.scopeId,
      measurement_id: filters?.measurementId,
      enabled: filters?.enabled !== undefined
        ? String(filters.enabled)
        : undefined,
    },
  });
}

export function getAlertRule(ruleId: string) {
  return apiJsonRequest<AlertRule>(`/alerts/rules/${ruleId}`);
}

export function createAlertRule(data: {
  name: string;
  measurement_id: string;
  operator: AlertOperator;
  threshold_value?: number | null;
  threshold_min?: number | null;
  threshold_max?: number | null;
  severity?: AlertSeverity;
  scope_type: AlertScopeType;
  scope_id?: string | null;
  enabled?: boolean;
  notify?: boolean;
  cooldown_seconds?: number | null;
}) {
  return apiJsonRequest<AlertRule>("/alerts/rules", {
    method: "POST",
    body: data,
  });
}

export function patchAlertRule(
  ruleId: string,
  update: Partial<{
    expected_condition: Pick<AlertRule,
      "measurement_id" | "operator" | "threshold_value" | "threshold_min" | "threshold_max">;
    name: string;
    measurement_id: string;
    operator: AlertOperator;
    threshold_value: number | null;
    threshold_min: number | null;
    threshold_max: number | null;
    severity: AlertSeverity;
    enabled: boolean;
    notify: boolean;
    cooldown_seconds: number | null;
  }>,
) {
  return apiJsonRequest<AlertRule>(`/alerts/rules/${ruleId}`, {
    method: "PATCH",
    body: update,
  });
}

export function deleteAlertRule(ruleId: string) {
  return apiJsonRequest<void>(`/alerts/rules/${ruleId}`, {
    method: "DELETE",
  });
}

export type RuleMeasurements = {
  items: {
    measurement_id: string;
    display_name: string;
    unit: string | null;
    semantic_type: string | null;
    node_id: string;
    node_name: string | null;
  }[];
  unknown_config_node_count: number;
};

export function getRuleMeasurements(scope: AlertScopeType, id: string | null, signal?: AbortSignal) {
  return apiJsonRequest<RuleMeasurements>("/alerts/rule-measurements", {
    params: { scope_type: scope, scope_id: id },
    cache: "no-store",
    signal,
  });
}

export function previewAlertRuleImpact(
  data: RuleImpactPreviewRequest,
  signal?: AbortSignal,
) {
  return apiJsonRequest<RuleImpactPreviewResponse>(
    "/alerts/rules/impact-preview",
    { method: "POST", body: data, signal },
  );
}

// ---------------------------------------------------------------------------
// Events
// ---------------------------------------------------------------------------

export type AttentionItem = JournalAlertItem & {
  alert_episode: { unit_snapshot: string | null };
};

type AttentionSection = {
  items: AttentionItem[];
  complete: boolean;
  // Recent totals include the entire window. At most ten rows are returned.
  total: number | null;
};

export type AttentionWindow = {
  attention_revision: string | null;
  verified_measurements: Record<string, { display_name: string; semantic_type: string | null }>;
  hub_now: string;
  timezone: string;
  active: AttentionSection;
  recent: AttentionSection;
};

export function getAttentionWindow(signal?: AbortSignal) {
  return apiJsonRequest<AttentionWindow>("/alerts/attention", { signal, cache: "no-store" });
}

export function getAlertEvents(filters?: {
  nodeId?: string;
  gardenId?: string;
  systemId?: string;
  lifecycleStatus?: string;
  severity?: string;
  alertRuleId?: string;
  measurementId?: string;
  limit?: number;
  beforeTriggeredAt?: string;
  beforeAlertEventId?: string;
}) {
  return apiJsonRequest<PaginatedResponse<AlertEvent, AlertEventCursor>>(
    "/alerts/events",
    {
      params: {
        node_id: filters?.nodeId,
        garden_id: filters?.gardenId,
        system_id: filters?.systemId,
        lifecycle_status: filters?.lifecycleStatus,
        severity: filters?.severity,
        alert_rule_id: filters?.alertRuleId,
        measurement_id: filters?.measurementId,
        limit: filters?.limit,
        before_triggered_at: filters?.beforeTriggeredAt,
        before_alert_event_id: filters?.beforeAlertEventId,
      },
    },
  );
}

// `POST /api/alerts/events/{id}/resolve` intentionally has no client wrapper.
// The endpoint remains for compatibility and debugging, but Alpha has no
// Manual Resolve UX, so exposing it here would invite one back.
