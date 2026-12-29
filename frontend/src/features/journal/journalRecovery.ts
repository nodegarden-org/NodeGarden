import type { JournalItemDetail } from "../../api/journal";
import type { CreateIntent, Draft } from "./journalAuthor";

export type Attempt = CreateIntent | { kind: "edit" | "delete" };
export type DraftRecord = {
  origin: string;
  today: string;
  zone: string;
  draft: Draft;
  previous?: Draft;
  base?: Pick<JournalItemDetail, "item_id" | "revision">;
  attempt?: Attempt;
};

// One tab, one live draft. Never put authored text in the URL, history
// state, diagnostics, or long-lived storage. Re-read the full base by ID.
const slot = "ng.journal.draft.v1";

export function recoverDraft(origin?: string): DraftRecord | undefined {
  try {
    const raw = sessionStorage.getItem(slot);
    const record: DraftRecord | null = raw && JSON.parse(raw);
    if (!record || (origin === undefined ? record.attempt?.kind !== "create" : record.origin !== origin)) return;
    if (record.draft?.scope && typeof record.draft.title === "string" &&
      typeof record.draft.body === "string" && typeof record.draft.date === "string") return record;
  } catch { /* Browser storage can be unavailable. */ }
}

export function saveDraft(record?: DraftRecord): boolean {
  try {
    if (record) sessionStorage.setItem(slot, JSON.stringify(record));
    else sessionStorage.removeItem(slot);
    return true;
  } catch { return false; }
}
