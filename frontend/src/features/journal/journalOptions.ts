import type { JournalSubtype } from "../../api/journal";
import type {
  JournalEventTypeFilter,
  JournalSelectOption,
  JournalSubtypeFilter,
} from "./journalTypes";

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** Subtypes that record something that already happened. */
export const RECORDED_SUBTYPES: ReadonlyArray<
  JournalSelectOption<JournalSubtype>
> = [
  ["note", "Note"],
  ["observation", "Observation"],
  ["care", "Care activity"],
  ["planting", "Planting"],
  ["nutrient_change", "Nutrient change"],
  ["repotting", "Repotting"],
  ["other", "Other"],
];

/**
 * The forward-looking subtype. An expectation is a plain authored record of
 * what the grower expects around a date — never a reminder, task, or
 * anything with a due/done lifecycle.
 */
export const EXPECTED_SUBTYPES: ReadonlyArray<
  JournalSelectOption<JournalSubtype>
> = [["expectation", "Expectation"]];

export const LIVE_SUBTYPES: ReadonlyArray<
  JournalSelectOption<JournalSubtype>
> = [...RECORDED_SUBTYPES, ...EXPECTED_SUBTYPES];

export const TYPE_FILTER_OPTIONS: ReadonlyArray<
  JournalSelectOption<JournalSubtypeFilter>
> = [["all", "All types"], ...LIVE_SUBTYPES];

export const EVENT_FILTER_OPTIONS: ReadonlyArray<
  JournalSelectOption<JournalEventTypeFilter>
> = [
  ["all", "All events"],
  ["manual", "Manual"],
  ["alerts", "Alerts"],
];
