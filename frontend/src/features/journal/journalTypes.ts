import type { JournalEventType, JournalSubtype } from "../../api/journal";

export type JournalSubtypeFilter = "all" | JournalSubtype;
export type JournalEventTypeFilter = JournalEventType;

export type JournalCalendarDay = {
  date: string;
  inMonth: boolean;
  day: number;
};

export type JournalPresentationIcon =
  | "notebook-pen"
  | "bell-ring"
  | "clock-3";

export type JournalItemPresentation = {
  icon: JournalPresentationIcon;
  tone:
    | "entry"
    | "expectation"
    | "alert-info"
    | "alert-warning"
    | "alert-danger";
  label: "Manual entry" | "Expectation" | "Alert episode";
};

export type JournalSelectOption<TValue extends string = string> = readonly [
  value: TValue,
  label: string,
];

export type JournalEmptyStateType =
  | "first_run"
  | "filtered"
  | "alerts"
  | "empty_month";
