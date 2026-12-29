import type { JournalItem, JournalItemDetail, JournalSubtype } from "../../api/journal";
import {
  alertClosureLabel,
  alertSeverityLabel,
  alertSeverityTone,
} from "../alerts/alertEpisodePresentation";
import type {
  JournalCalendarDay,
  JournalItemPresentation,
} from "./journalTypes";

// Shared with the static calendar. Check the wire literal without importing the HTTP client.
const EXPECTATION_SUBTYPE: typeof import("../../api/journal").EXPECTATION_SUBTYPE = "expectation";

export const CALENDAR_DAY_COUNT = 42;

const ONE_DAY_MS = 24 * 60 * 60 * 1000;

type JournalEntryView = JournalItem | JournalItemDetail;

export function ymd(date: Date): string {
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}-${String(date.getUTCDate()).padStart(2, "0")}`;
}

export function localYmd(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

export function parseDate(dateString: string): Date {
  return new Date(`${dateString}T00:00:00Z`);
}

export function addDays(date: Date, count: number): Date {
  const copy = new Date(date);
  copy.setUTCDate(copy.getUTCDate() + count);
  return copy;
}

export function monthStart(monthKey: string): Date {
  return new Date(`${monthKey}-01T00:00:00Z`);
}

export function monthKeyFromDate(dateString: string): string {
  return dateString.slice(0, 7);
}

export function shiftMonth(monthKey: string, delta: number): string {
  const date = monthStart(monthKey);
  date.setUTCMonth(date.getUTCMonth() + delta);
  return ymd(date).slice(0, 7);
}

export function monthLabel(monthKey: string): string {
  return monthStart(monthKey).toLocaleDateString("en-GB", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function longDate(dateString: string): string {
  return parseDate(dateString).toLocaleDateString("en-GB", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function shortTime(iso: string | null | undefined): string | null {
  return iso ? iso.slice(11, 16) : null;
}

export function calendarDays(monthKey: string): JournalCalendarDay[] {
  const first = monthStart(monthKey);
  const mondayIndex = (first.getUTCDay() + 6) % 7;
  const start = addDays(first, -mondayIndex);

  return Array.from({ length: CALENDAR_DAY_COUNT }, (_, index) => {
    const date = addDays(start, index);
    return {
      date: ymd(date),
      inMonth: date.getUTCMonth() === first.getUTCMonth(),
      day: date.getUTCDate(),
    };
  });
}

export function calendarRange(monthKey: string): {
  dateFrom: string;
  dateTo: string;
} {
  const days = calendarDays(monthKey);
  return {
    dateFrom: days[0].date,
    dateTo: days[days.length - 1].date,
  };
}

export function calendarDateInTimeZone(
  instant: string,
  timeZone: string,
): string | null {
  const date = new Date(instant);
  if (Number.isNaN(date.getTime())) return null;

  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(date);
    const values = new Map(parts.map((part) => [part.type, part.value]));
    const year = values.get("year");
    const month = values.get("month");
    const day = values.get("day");
    return year && month && day ? `${year}-${month}-${day}` : null;
  } catch {
    return null;
  }
}

export function isBackdated(item: JournalItem): boolean {
  if (item.item_type === "alert") return false;
  if (item.time.effective_at) {
    return (
      new Date(item.time.recorded_at).getTime() -
        new Date(item.time.effective_at).getTime() >
      ONE_DAY_MS
    );
  }

  const recordedDate =
    calendarDateInTimeZone(
      item.time.recorded_at,
      item.time.timezone,
    ) ?? ymd(new Date(item.time.recorded_at));

  return (
    parseDate(recordedDate).getTime() -
      parseDate(item.time.effective_date).getTime() >
    ONE_DAY_MS
  );
}

function compareText(a: string, b: string) {
  return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * Canonical Journal order, identical to the backend read model: a day runs on
 * the clock, and items without a time carry no position within the day, so
 * they follow in a deterministic recording order.
 */
export function sortItems(a: JournalItem, b: JournalItem): number {
  const aEffectiveAt = a.time.effective_at;
  const bEffectiveAt = b.time.effective_at;
  const aTimed = Boolean(aEffectiveAt);
  const bTimed = Boolean(bEffectiveAt);

  if (aTimed !== bTimed) return aTimed ? -1 : 1;
  return (
    (aEffectiveAt && bEffectiveAt
      ? Date.parse(aEffectiveAt) - Date.parse(bEffectiveAt)
      : 0) ||
    compareText(a.time.recorded_at, b.time.recorded_at) ||
    compareText(a.item_type, b.item_type) ||
    compareText(a.item_id, b.item_id)
  );
}

export function isExpectation(item: JournalItem | JournalItemDetail): boolean {
  return item.item_type === "entry" && item.subtype === EXPECTATION_SUBTYPE;
}

/** Only expectations may be dated ahead of the hub's today. */
export function subtypeAllowsFuture(subtype: JournalSubtype): boolean {
  return subtype === EXPECTATION_SUBTYPE;
}

/**
 * Future means "after the hub's today". Only the day is decided here: the
 * hub owns the clock, so a time later today stays the backend's call rather
 * than a guess made against the browser's.
 */
export function isFutureDate(date: string, todayDate: string): boolean {
  return date > todayDate;
}

export function groupItemsByDate(
  items: readonly JournalItem[],
): Record<string, JournalItem[]> {
  const grouped: Record<string, JournalItem[]> = {};

  items.forEach((item) => {
    (grouped[item.time.effective_date] ??= []).push(item);
  });
  Object.values(grouped).forEach((rows) => rows.sort(sortItems));

  return grouped;
}

export function itemPresentation(item: JournalItem): JournalItemPresentation {
  if (item.item_type === "entry") {
    return isExpectation(item)
      ? { icon: "clock-3", tone: "expectation", label: "Expectation" }
      : { icon: "notebook-pen", tone: "entry", label: "Manual entry" };
  }
  return {
    icon: "bell-ring",
    tone: `alert-${alertSeverityTone(item.alert_episode.severity)}`,
    label: "Alert episode",
  };
}

export function contextText(item: Pick<JournalItem, "context">): string {
  const names = [
    item.context.garden,
    item.context.system,
    item.context.node,
  ]
    .map((entity) => entity?.snapshot_name || entity?.current_name)
    .filter((name): name is string => Boolean(name));
  return names.join(" · ") || "Global journal";
}

export function itemSummary(item: JournalEntryView): string {
  if (item.item_type === "alert") {
    return item.alert_episode.lifecycle_status === "open"
      ? `${alertSeverityLabel(item.alert_episode.severity)} · Ongoing`
      : `${alertSeverityLabel(item.alert_episode.severity)} · ${alertClosureLabel(item.alert_episode.closure_reason)}`;
  }
  return ("body" in item ? item.body : null) || item.body_preview || contextText(item);
}

export function alertIntervalLabel(item: JournalItem): string | null {
  if (item.item_type !== "alert" || !item.time.effective_at) return null;
  const start = shortTime(item.time.effective_at);
  if (item.alert_episode.lifecycle_status === "open" || !item.time.end_at) {
    return `${start} – ongoing`;
  }
  if (item.time.effective_at.slice(0, 10) === item.time.end_at.slice(0, 10)) {
    return `${start} – ${shortTime(item.time.end_at)}`;
  }
  const end = new Date(item.time.end_at).toLocaleDateString("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: item.time.timezone,
  });
  return `${start} – ${end}`;
}
