import { apiJsonRequest } from "./client";
import type {
  AlertClosureReason,
  AlertSeverity,
  AlertThresholdContext,
} from "./types";

export type JournalSubtype =
  | "note"
  | "observation"
  | "care"
  | "planting"
  | "nutrient_change"
  | "repotting"
  | "other"
  | "expectation";

/** The one subtype a grower may date ahead of the hub clock. */
export const EXPECTATION_SUBTYPE = "expectation" satisfies JournalSubtype;

export type JournalScopeType = "global" | "garden" | "system" | "node";
export type JournalEventType = "all" | "manual" | "alerts";
export type JournalSourceStatus = "available" | "unavailable" | "not_requested";

export type JournalContextEntity = {
  entity_type: "garden" | "system" | "node";
  registration_id?: string | null;
  entity_id: string;
  snapshot_name: string | null;
  current_name: string | null;
  availability: "available" | "deleted";
};

type JournalItemBase = {
  item_id: string;
  title: string;
  body_preview: string | null;
  time: {
    effective_date: string;
    effective_at: string | null;
    end_at?: string | null;
    precision: "date" | "datetime";
    recorded_at: string;
    timezone: string;
  };
  context: {
    garden: JournalContextEntity | null;
    system: JournalContextEntity | null;
    node: JournalContextEntity | null;
    related: JournalContextEntity[];
  };
  grow: null;
  media: unknown[];
  allowed_actions: Array<"open" | "edit" | "delete">;
};

export type JournalManualItem = JournalItemBase & {
  item_type: "entry";
  category: "activity";
  subtype: JournalSubtype;
  revision: number;
};

export type JournalAlertItem = JournalItemBase & {
  item_type: "alert";
  category: "alert";
  subtype: "alert_episode";
  revision: null;
  time: JournalItemBase["time"] & { end_at: string | null };
  alert_episode: {
    alert_event_id: string;
    alert_rule_id: string | null;
    rule_name: string | null;
    measurement_id: string | null;
    severity: AlertSeverity;
    /** Last trigger. Earlier hubs retain neither the opening value nor the binding. */
    trigger_value: number | null;
    opening_value?: number | null;
    binding?: {
      registration_id: string;
      applied_version: number;
      device_id: string;
      measurement_id: string;
      unit: string;
    } | null;
    threshold_context: AlertThresholdContext | null;
    lifecycle_status: "open" | "resolved";
    resolution_source: "auto" | "user" | null;
    closure_reason: AlertClosureReason | null;
    triggered_at: string;
    last_triggered_at: string;
    resolved_at: string | null;
  };
};

export type JournalItem = JournalManualItem | JournalAlertItem;
export type JournalItemDetail = JournalManualItem & { body: string | null };

export type JournalListFilters = {
  dateFrom: string;
  dateTo: string;
  gardenId?: string;
  systemId?: string;
  nodeId?: string;
  subtype?: JournalSubtype;
  eventType?: Exclude<JournalEventType, "all">;
};

export type JournalListResponse = {
  timezone: string;
  range: { date_from: string; date_to: string };
  items: JournalItem[];
  counts_by_date: Record<string, number>;
  sources: { manual: JournalSourceStatus; alerts: JournalSourceStatus };
};

export type JournalEffective = { date: string; time?: string | null; timezone?: string; offset?: string };
export type JournalScope = { type: JournalScopeType; id?: string | null; expected_registration_id?: string };

export type CreateJournalEntryRequest = {
  client_request_id: string;
  subtype: JournalSubtype;
  title: string;
  body?: string | null;
  effective: JournalEffective;
  scope: JournalScope;
};

export type PatchJournalEntryRequest = {
  expected_revision: number;
  subtype?: JournalSubtype;
  title?: string;
  body?: string | null;
  effective?: JournalEffective;
  scope?: JournalScope;
};

export type JournalStateResponse = {
  timezone: string;
  today: string;
  has_any_items: boolean;
  hub_now?: string | null;
  has_history?: boolean | null;
  sources: { manual: JournalSourceStatus; alerts: JournalSourceStatus };
};

export type JournalFilterOption = {
  registration_id?: string | null;
  entity_id: string;
  snapshot_name: string | null;
  current_name: string | null;
  availability: "available" | "deleted";
};

export type JournalFilterOptionsResponse = {
  timezone?: string;
  gardens: JournalFilterOption[];
  systems: JournalFilterOption[];
  nodes: JournalFilterOption[];
  subtypes: JournalSubtype[];
  sources: { manual: JournalSourceStatus; alerts: JournalSourceStatus };
};

export function getJournalState(signal?: AbortSignal) {
  return apiJsonRequest<JournalStateResponse>("/journal/state", { signal });
}

export function getJournalClock(signal?: AbortSignal) {
  return apiJsonRequest<JournalStateResponse>("/journal/state", {
    params: { include_clock: true }, signal,
  });
}

export function getJournalRequest(requestId: string, signal?: AbortSignal) {
  return apiJsonRequest<JournalItemDetail>(`/journal/requests/${encodeURIComponent(requestId)}`, { signal });
}

export function getJournalItems(filters: JournalListFilters, signal?: AbortSignal) {
  return apiJsonRequest<JournalListResponse>("/journal/items", {
    signal,
    params: {
      date_from: filters.dateFrom,
      date_to: filters.dateTo,
      garden_id: filters.gardenId,
      system_id: filters.systemId,
      node_id: filters.nodeId,
      subtype: filters.subtype,
      event_type: filters.eventType,
    },
  });
}

export function getJournalItem(itemId: string, signal?: AbortSignal) {
  return apiJsonRequest<JournalItemDetail>(`/journal/items/${encodeURIComponent(itemId)}`, { signal });
}

export function createJournalEntry(data: CreateJournalEntryRequest) {
  return apiJsonRequest<JournalItemDetail>("/journal/entries", {
    method: "POST",
    body: data,
  });
}

export function patchJournalEntry(entryId: string, update: PatchJournalEntryRequest) {
  return apiJsonRequest<JournalItemDetail>(`/journal/entries/${entryId}`, {
    method: "PATCH",
    body: update,
  });
}

export function deleteJournalEntry(entryId: string, expectedRevision: number) {
  return apiJsonRequest<void>(`/journal/entries/${entryId}`, {
    method: "DELETE", params: { expected_revision: expectedRevision },
  });
}

export function getJournalFilterOptions(
  dateFrom: string,
  dateTo: string,
  signal?: AbortSignal,
) {
  return apiJsonRequest<JournalFilterOptionsResponse>("/journal/filter-options", {
    signal,
    params: { date_from: dateFrom, date_to: dateTo },
  });
}
