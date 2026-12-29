/** Read-only projection of the two independent /alerts/events queries.
 * Cursor order is start time, even for closed events. Never stop on age. */
import type { AlertEvent, AlertEventCursor, PaginatedResponse } from "../../../src/api/types";
import { alertClosureLabel } from "../../../src/features/alerts/alertEpisodePresentation";

type Status = AlertEvent["lifecycle_status"];
export type Page = Omit<PaginatedResponse<AlertEvent>, "next_cursor"> & { next_cursor?: AlertEventCursor | null };
export type Read = (status: Status, limit: number, before?: AlertEventCursor) => Page | undefined;

export const WINDOW_DAYS = 7;
export const CLOSED_LIMIT = 10;

function collect(status: Status, read: Read, limit: number, now: number) {
  const items: AlertEvent[] = [];
  const ids = new Set<string>();
  const incomplete = { items, complete: false };
  let before: AlertEventCursor | undefined;
  for (;;) {
    let answer;
    try { answer = read(status, limit, before); } catch { return incomplete; }
    if (!answer || !Array.isArray(answer.items) || answer.items.length > limit) return incomplete;
    for (const row of answer.items) {
      const id = row?.alert_event_id;
      const start = Date.parse(row?.triggered_at);
      const last = Date.parse(row?.last_triggered_at);
      if (!id || ids.has(id) || row.lifecycle_status !== status || !(start <= last && last <= now) ||
          (before && (row.triggered_at > before.before_triggered_at ||
            (row.triggered_at === before.before_triggered_at && id >= before.before_alert_event_id)))) return incomplete;
      if (status === "resolved") {
        const end = Date.parse(row.resolved_at ?? "");
        if (!(last <= end && end <= now)) return incomplete;
      } else if (row.resolved_at || row.closure_reason) return incomplete;
      items.push(row);
      ids.add(id);
      before = { before_triggered_at: row.triggered_at, before_alert_event_id: id };
    }
    const next = answer.next_cursor;
    if (answer.has_more === false && !next) return { items, complete: true };
    if (answer.has_more !== true || !answer.items.length || !before || !next ||
        next.before_triggered_at !== before.before_triggered_at ||
        next.before_alert_event_id !== before.before_alert_event_id) return incomplete;
  }
}

export function attentionWindow(instant: string, read: Read, limit = 200) {
  const now = Date.parse(instant);
  if (!Number.isInteger(limit) || limit < 1 || limit > 200 || !Number.isFinite(now)) {
    throw new RangeError("Invalid alert query bounds");
  }
  const active = collect("open", read, limit, now);
  const closed = collect("resolved", read, limit, now);
  // Separate queries are not an atomic snapshot. Suppress contradictory IDs
  // in both lists and require a fresh read before claiming completeness.
  const openIds = new Set(active.items.map(e => e.alert_event_id));
  const overlap = new Set(closed.items.filter(e => openIds.has(e.alert_event_id)).map(e => e.alert_event_id));
  const distinct = (e: AlertEvent) => !overlap.has(e.alert_event_id);
  const recent = closed.items.filter(e => distinct(e) && Date.parse(e.resolved_at!) >= now - WINDOW_DAYS * 86400000)
    .sort((a,b) => Date.parse(b.resolved_at!) - Date.parse(a.resolved_at!) ||
      (a.alert_event_id < b.alert_event_id ? 1 : -1));
  return {
    active: active.items.filter(distinct), activeComplete: active.complete && !overlap.size,
    closed: recent.slice(0, CLOSED_LIMIT), closedComplete: closed.complete && !overlap.size,
    recentCount: recent.length,
  };
}

export function closureLabel(reason: AlertEvent["closure_reason"]) {
  const text = alertClosureLabel(reason);
  if (reason === "manual") return text + " (legacy)";
  if (reason === "legacy_duplicate") return text + " (legacy duplicate)";
  if (reason === "node_generation_changed") return text + " (new generation)";
  return text;
}
