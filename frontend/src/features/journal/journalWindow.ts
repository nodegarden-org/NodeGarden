import type {
  JournalEventType, JournalFilterOption, JournalItem, JournalItemDetail, JournalStateResponse, JournalListResponse,
} from "../../api/journal";
import type { JournalSubtypeFilter } from "./journalTypes";
import {
  addDays, calendarDateInTimeZone, calendarRange, monthKeyFromDate, monthStart, shiftMonth, ymd,
} from "./journalUtils";

export const scopes = ["garden", "system", "node"] as const;
export type Filters = {
  eventType: JournalEventType;
  subtype: JournalSubtypeFilter;
} & Partial<Record<typeof scopes[number], JournalFilterOption>>;
export const initial: Filters = { eventType: "all", subtype: "all" };

export function matches(item: JournalItem, filters: Filters) {
  const { eventType, subtype } = filters;
  return (eventType === "all" || (eventType === "alerts" ? item.item_type === "alert" : item.item_type === "entry"))
    && (subtype === "all" || item.subtype === subtype)
    && scopes.every(key => !filters[key] || filters[key]?.entity_id === item.context[key]?.entity_id)
    && (!filters.node || (filters.node.registration_id ?? null) === (item.context.node?.registration_id ?? null));
}

// Keep the selected day of month where possible, clamping at the last day.
export function moveMonth(selected: string, delta: number) {
  const month = shiftMonth(monthKeyFromDate(selected), delta);
  const end = ymd(addDays(monthStart(shiftMonth(month, 1)), -1));
  const date = month + selected.slice(7);
  return date > end ? end : date;
}

export function hubDay(item: JournalItemDetail, zone: string) {
  return item.time.effective_at
    ? calendarDateInTimeZone(item.time.effective_at, zone)
    : item.time.effective_date;
}

export function readWindow(data: JournalListResponse | undefined, month: string, zone: string, source: "manual" | "alerts") {
  const { dateFrom, dateTo } = calendarRange(month);
  if (!data || data.timezone !== zone || data.range.date_from !== dateFrom || data.range.date_to !== dateTo ||
      data.sources[source] !== "available") return;
  return data.items.filter(row => row.item_type === (source === "manual" ? "entry" : "alert")
    && row.time.effective_date >= dateFrom && row.time.effective_date <= dateTo);
}

export function emptyMessage(state: JournalStateResponse, selected: string, filters: Filters,
  manual?: JournalItem[], alerts?: JournalItem[]) {
  const filtered = filters.eventType !== "all" || filters.subtype !== "all" || scopes.some(key => filters[key]);
  const month = monthKeyFromDate(selected);
  const rows = [...manual ?? [], ...alerts ?? []].filter(row => monthKeyFromDate(row.time.effective_date) === month);
  if (!manual && !alerts) return "Journal unavailable.";
  if (!manual && filters.eventType !== "alerts") return "Manual entries unavailable.";
  if (!alerts && filters.eventType !== "manual") {
    return filters.eventType === "alerts" ? "Alert history unavailable." : "No manual entries for this day.";
  }
  if (!filtered && !rows.length && state.has_history === false && !state.has_any_items &&
      state.sources.manual === "available" && state.sources.alerts === "available") return "Your growing story starts here.";
  if (filtered && !rows.some(row => matches(row, filters))) return "Nothing matches these filters this month.";
  if (!rows.length) return "Nothing recorded this month.";
  return selected > state.today ? "No expectations for this day." : "No entries for this day.";
}
