/** Wire intent for the shared reference composer. Compare with the original
 * detail, never with a list preview, dirty flags or the current hub zone. */
import type {
  CreateJournalEntryRequest, JournalItemDetail, JournalScope, JournalSubtype, PatchJournalEntryRequest,
} from "../../../src/api/journal";
import { isFutureDate, shortTime, subtypeAllowsFuture } from "../../../src/features/journal/journalUtils";

export type Draft = {
  title: string; body: string; subtype: JournalSubtype;
  date: string; time: string; scope: JournalScope;
};

type Clock = { instant: string; zone: string };

function openingMinute(clock: Clock | undefined, today: string) {
  // Accept only an explicit instant. Never interpret a zone-less browser date.
  if (!clock?.zone || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/.test(clock.instant)) return "";
  const instant = Date.parse(clock.instant);
  if (!Number.isFinite(instant)) return "";
  try {
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: clock.zone, hourCycle: "h23", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit",
    }).formatToParts(instant);
    const local = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
    if ([local.year, local.month, local.day].join("-") !== today) return "";
    return local.hour + ":" + local.minute;
  } catch {
    return ""; // Unknown or unavailable IANA zone.
  }
}

export function newEntry(date: string, today: string, scope: JournalScope = { type: "global" }, clock?: Clock): Draft {
  const time = date === today ? openingMinute(clock, today) : "";
  return { title: "", body: "", subtype: isFutureDate(date, today) ? "expectation" : "note", date, time, scope };
}

export function editEntry(item: JournalItemDetail): Draft {
  const { node, system, garden } = item.context;
  const target = node ?? system ?? garden;
  return {
    title: item.title, body: item.body ?? "", subtype: item.subtype,
    date: item.time.effective_date, time: shortTime(item.time.effective_at) ?? "",
    scope: target ? { type: target.entity_type, id: target.entity_id } : { type: "global" },
  };
}

export const scopeKey = (scope: JournalScope) => scope.type + ":" + (scope.id ?? "");
export function createRequest(draft: Draft, key: string): CreateJournalEntryRequest {
  return {
    client_request_id: key, title: draft.title.trim(), body: draft.body || null, subtype: draft.subtype,
    effective: { date: draft.date, time: draft.time || null }, scope: draft.scope,
  };
}

export function patchRequest(item: JournalItemDetail, draft: Draft): PatchJournalEntryRequest | null {
  const initial = editEntry(item);
  const patch: PatchJournalEntryRequest = { expected_revision: item.revision };
  if (draft.title.trim() !== initial.title) patch.title = draft.title.trim();
  if (draft.subtype !== initial.subtype) patch.subtype = draft.subtype;
  if (draft.body !== initial.body) patch.body = draft.body || null;
  if (draft.date !== initial.date || draft.time !== initial.time) {
    patch.effective = { date: draft.date, time: draft.time || null };
  }
  if (scopeKey(draft.scope) !== scopeKey(initial.scope)) patch.scope = draft.scope;
  return Object.keys(patch).length === 1 ? null : patch;
}

export function invalidDraft(draft: Draft, today: string, original?: JournalItemDetail) {
  if (!draft.date) return "Choose a date.";
  // Let the hub compare an unchanged stored instant, even across a zone change.
  const storedInstant = original?.time.effective_at && !patchRequest(original, draft)?.effective;
  if (!storedInstant && isFutureDate(draft.date, today) && !subtypeAllowsFuture(draft.subtype)) {
    return "Only an expectation can be added for a future day. Change the type or date.";
  }
  if ([...draft.title.trim()].length > 160) return "Use up to 160 characters for the title.";
  if ([...draft.body].length > 20000) return "Use up to 20,000 characters for notes.";
  return "";
}
