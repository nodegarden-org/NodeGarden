import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { BookPlus, Calendar, CalendarDays, ChevronDown, Clock3, Droplets, Ellipsis, Eye, FlaskConical, Flower2, MapPin, NotebookPen, Sprout, Trash2, X } from "lucide-react";
import { ApiClientError } from "../../api/client";
import {
  getJournalClock, getJournalItem, getJournalRequest,
  type JournalItemDetail, type JournalScope, type JournalSubtype,
} from "../../api/journal";
import { Button, IconButton } from "../../design-system/primitives/Button";
import { TextAreaField, TextField } from "../../design-system/primitives/Field";
import { ConfirmDialog } from "../../design-system/primitives/Dialog";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { entryId, recall, remember } from "../../hooks/useEntryState";
import {
  journalKeys, useCreateJournalEntry, useDeleteJournalEntry,
  useJournalContextSources, useJournalState, usePatchJournalEntry,
} from "../../hooks/useJournal";
import { useConnectionStatus } from "../../providers/useWebSocket";
import { TileToggle } from "../onboarding/hardware/TileToggle";
import { LIVE_SUBTYPES } from "./journalOptions";
import { calendarDateInTimeZone, longDate } from "./journalUtils";
import {
  createRequest, editEntry, intentFor, invalidDraft, newEntry, patchRequest, scopeKey,
  type CreateIntent, type Draft,
} from "./journalAuthor";
import { destinations } from "./journalDestinations";
import { recoverDraft, saveDraft, type Attempt, type DraftRecord } from "./journalRecovery";
import { JournalEditor, useJournalEditor, type CloseEditor, type EditorRequest, type Result } from "./useJournalEditor";
import "./journalComposer.css";

type Opening = EditorRequest & { origin: string; restored?: DraftRecord };

// Keep the modal outside the source board. A refresh, a missing object, or a
// replacement registration can unmount that entire board while editing.
export function JournalEditorProvider({ children }: { children: ReactNode }) {
  const location = useLocation();
  // A direct visit has Router's shared "default" key. Scope recovery to
  // the actual history entry, including on Garden, System and Node pages.
  const origin = useMemo(() => location.pathname + "." + (location.key === "default"
    ? globalThis.navigation?.currentEntry?.key ?? location.key : location.key), [location]);
  const receiver = useRef<CloseEditor>(undefined);
  const [active, setActive] = useState<Opening | undefined>(() => {
    if (location.key === "default" && !globalThis.navigation &&
      (performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined)?.type !== "reload") return;
    const restored = recoverDraft(origin);
    if (restored) return { origin, restored, date: restored.draft.date };
  });
  const [receipt, setReceipt] = useState<{ origin: string; id: string }>();
  if (active && active.origin !== origin) setActive(undefined);
  function close(result?: Result) {
    saveDraft();
    setActive(undefined);
    if (receiver.current && (!active?.restored || active.restored.origin === origin)) receiver.current(result);
    else if (result?.item) setReceipt({ origin, id: result.item.item_id });
  }
  function open(request: EditorRequest) {
    setReceipt(undefined);
    // Closing a lost POST is not consent to submit it again. Resume the
    // pending request before accepting another create, even from an object.
    const pending = recoverDraft();
    if (pending?.attempt?.kind === "create") {
      setActive({ origin, restored: pending, date: pending.draft.date });
    } else setActive({ ...request, origin });
  }
  function subscribe(callback?: CloseEditor) {
    receiver.current = callback;
    return () => { receiver.current = undefined; };
  }
  return <JournalEditor.Provider value={{ open, subscribe }}>
    {receipt?.origin === origin && <p role="status">Entry saved.{" "}
      <Link className="detail-link" to={journalHref(receipt.id)}>View journal</Link></p>}
    {children}
    {active?.origin === origin && <JournalComposer {...active} close={close} suspend={() => setActive(undefined)} />}
  </JournalEditor.Provider>;
}

const journalHref = (id: string) => "/journal?entry=" + encodeURIComponent(id);

export function ContextEntry({ scope }: { scope: JournalScope }) {
  const journal = useJournalState();
  const connected = useConnectionStatus() === "connected";
  const key = entryId(useLocation()) + ".journalReceipt." + scopeKey(scope);
  // Only the saved ID and date belong to history. The link survives Back
  // so the shell can restore focus without storing any authored content.
  type Receipt = { id: string; day: string; instant: string | null };
  const [receipt, setReceipt] = useState(() => recall<Receipt | null>(key, null));
  function show(next: Receipt | null) {
    remember(key, next);
    setReceipt(next);
  }
  const open = useJournalEditor(answer => {
    const item = answer?.item;
    if (item) show({ id: item.item_id, day: item.time.effective_date, instant: item.time.effective_at });
  });
  const day = receipt?.instant && journal.data && calendarDateInTimeZone(receipt.instant, journal.data.timezone);
  return <>
    <IconButton className="jn-context" label="Add journal entry" title="Add journal entry" aria-haspopup="dialog"
      disabled={!connected || !journal.data || journal.isError || (scope.type === "node" && !scope.expected_registration_id)}
      onClick={() => {
        if (!journal.data) return;
        show(null);
        open({ date: journal.data.today, scope });
      }}><BookPlus /></IconButton>
    {receipt && <span className="jn-receipt" role="status">Entry added.{" "}
      <Link className="detail-link" to={journalHref(receipt.id)}>View journal</Link>
      {" · " + longDate(day || receipt.day)}</span>}
  </>;
}

const tileOrder: JournalSubtype[] = ["note", "observation", "care", "nutrient_change", "planting", "repotting", "expectation", "other"];
const types = LIVE_SUBTYPES.map(([value, label]) => ({ value, label: value === "care" ? "Care" : label }))
  .sort((a, b) => tileOrder.indexOf(a.value) - tileOrder.indexOf(b.value));
const icons = {
  note: NotebookPen, observation: Eye, care: Droplets, planting: Sprout,
  nutrient_change: FlaskConical, repotting: Flower2, expectation: Clock3, other: Ellipsis,
};

function EntryType({ value, expanded, change, select }: {
  value: JournalSubtype; expanded: boolean; change: () => void; select: (type: JournalSubtype) => void;
}) {
  const Icon = icons[value];
  return <div className="jn-types" data-folded={!expanded || undefined}>
    <div className="jn-tiles" inert={!expanded}>
      <ul aria-label="Entry type" className="sw-mgrid">
        {types.map(type => {
          const TileIcon = icons[type.value];
          const selected = value === type.value;
          return <li key={type.value} className="sw-mtile" data-selected={selected || undefined}>
            <TileToggle selected={selected} onClick={() => select(type.value)}>
              <TileIcon aria-hidden="true" /><span className="sw-mtile__name">{type.label}</span>
            </TileToggle>
          </li>;
        })}
      </ul>
    </div>
    {!expanded && <div className="jn-chosen">
      <Icon aria-hidden="true" /><strong>{types.find(type => type.value === value)?.label}</strong>
      <button type="button" className="jn-sectionaction" onClick={change}>Change</button>
    </div>}
  </div>;
}

function DraftSummary({ draft, place }: { draft: Draft; place: string }) {
  return <div className="jn-revision">
    <strong>{draft.title}</strong>
    <span>{types.find(o => o.value === draft.subtype)?.label} · {draft.date} {draft.time} · {place}</span>
    {draft.body && <p>{draft.body}</p>}
  </div>;
}

function JournalComposer({ origin, date, scope, item, restored, close, suspend }: Opening & { close: CloseEditor; suspend: () => void }) {
  const cache = useQueryClient();
  const state = useJournalState(true);
  const sources = useJournalContextSources(true);
  const today = state.data?.today ?? restored?.today ?? date;
  const zone = state.data?.timezone ?? restored?.zone ?? "";
  const connected = useConnectionStatus() === "connected" && !!state.data && !state.isError;
  const create = useCreateJournalEntry();
  const edit = usePatchJournalEntry();
  const remove = useDeleteJournalEntry();
  const [base, setBase] = useState(item);
  const [opening, setOpening] = useState(() => item ? editEntry(item) : newEntry(date, today, scope));
  const [draft, setDraft] = useState(restored?.draft ?? opening);
  const [inputZone, setInputZone] = useState(restored?.zone ?? zone);
  const [previous, setPrevious] = useState(restored?.previous);
  const [expanded, expand] = useState(!item && !restored);
  const untouchedTitle = useRef(!item && !restored);
  const submitting = useRef(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const [confirm, setConfirm] = useState<"delete" | "discard">();
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState<JournalItemDetail>();
  const [attempt, setAttempt] = useState<Attempt | undefined>(restored?.attempt);
  const [pending, setPending] = useState(false);
  const [missing, setMissing] = useState(false);
  const [retry, setRetry] = useState(false);
  const request = useRef<{ draft: Draft; intent: CreateIntent } | undefined>(undefined);
  const form = useRef<HTMLFormElement>(null);
  const notice = useRef<HTMLDivElement>(null);
  const targets = destinations(sources.gardens.data?.items ?? [], sources.nodes.data?.items ?? [], base);
  const initial = base ? editEntry(base) : opening;
  const key = scopeKey(draft.scope);
  const place = (d: Draft) => targets.get(scopeKey(d.scope))?.label ?? (d.scope.id || "Global journal") + " (unavailable)";
  const patch = base && patchRequest(base, draft, zone);
  const unresolvedBase = !base && restored?.base;
  const dirty = !!(attempt || previous || unresolvedBase || JSON.stringify(initial) !== JSON.stringify(draft));
  const unavailable = (!base || patch?.scope) && draft.scope.type !== "global" && !targets.has(key);
  const retained = base && !patch?.effective;
  const zoneChanged = draft.time && !retained && inputZone !== zone;
  const problem = (zoneChanged && "The hub time zone changed from " + inputZone + ". Set or clear the time before saving.") ||
    invalidDraft(draft, today, base) || (unavailable && "This context is unavailable. Choose another to save.");
  const valid = !!draft.title.trim() && !problem && (!base || !!patch);
  const recovery = !!(attempt || unresolvedBase || conflict || missing);
  const blocked = !connected || pending || recovery;
  const zoneLabel = retained ? base.time.timezone : zone;
  const automaticTime = useRef(!item && !restored && date === today);
  const sample = useRef(!item && !restored && date === today);

  // Never substitute the browser clock or a previously cached Hub instant.
  useEffect(() => {
    if (!sample.current) return;
    const controller = new AbortController();
    const { signal } = controller;
    queueMicrotask(async () => {
      if (signal.aborted || !sample.current) return;
      try {
        const clock = await getJournalClock(signal);
        if (signal.aborted || !sample.current) return;
        sample.current = false;
        // A context action always means today. A calendar pick remains a
        // deliberate date, even if midnight fell between opening and reply.
        if (clock.timezone !== zone || clock.today !== today) void cache.invalidateQueries({ queryKey: journalKeys.state() });
        const day = scope ? clock.today : date;
        const { time, offset } = newEntry(day, clock.today, scope,
          clock.hub_now ? { instant: clock.hub_now, zone: clock.timezone } : undefined);
        setInputZone(clock.timezone);
        setOpening(current => ({ ...current, date: day, time, offset }));
        setDraft(current => ({ ...current, date: day, time, offset }));
      } catch { /* A missing sample leaves date-only precision. */ }
    });
    return () => controller.abort();
  }, [date, today, zone, scope, cache]);

  const source = restored?.origin ?? origin;
  const record = useMemo<DraftRecord>(() => ({
    origin: source, today, zone: inputZone, draft, previous, attempt,
    base: base ? { item_id: base.item_id, revision: base.revision } : restored?.base,
  }), [source, today, inputZone, draft, previous, attempt, base, restored]);
  useLayoutEffect(() => {
    if (!submitting.current) saveDraft(dirty ? record : undefined);
  }, [dirty, record]);

  const navigation = useRef<{ proceed: () => void; stay: () => void } | undefined>(undefined);
  const returnField = useRef<{ index: number; start?: number | null; end?: number | null } | null>(null);
  useDraftGuard(dirty || pending || !!confirm, (proceed, stay) => {
    if (submitting.current || confirm) return stay();
    navigation.current = { proceed, stay };
    cancel();
  });

  // A native modal keeps the shell inert and returns focus to the opener.
  // Only the fields scroll. Follow the visible viewport when a keyboard pans it.
  useLayoutEffect(() => {
    const panel = dialog.current;
    if (!panel || confirm) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    panel.showModal();
    const saved = returnField.current;
    returnField.current = null;
    if (saved) {
      const field = panel.querySelectorAll<HTMLElement>("input,textarea,select,button")[saved.index];
      field?.focus();
      if ((field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) &&
          saved.start != null && saved.end != null) field.setSelectionRange(saved.start, saved.end);
    }
    const view = window.visualViewport;
    function fit() {
      if (!view || !panel) return;
      const zoom = panel.getBoundingClientRect().width / panel.offsetWidth || 1;
      const height = view.height / zoom;
      const top = view.offsetTop / zoom;
      const wide = window.matchMedia("(min-width: 660px)").matches;
      panel.style.maxHeight = wide ? "min(52rem, " + height * .96 + "px)" : height + "px";
      panel.style.top = wide
        ? "calc(" + (top + height / 2) + "px - min(26rem, " + height * .48 + "px))"
        : top + "px";
      const active = panel.querySelector<HTMLElement>(":focus");
      if (active?.matches("input,textarea,select")) active.scrollIntoView({ block: "nearest" });
    }
    fit();
    view?.addEventListener("resize", fit);
    view?.addEventListener("scroll", fit);
    return () => {
      view?.removeEventListener("resize", fit);
      view?.removeEventListener("scroll", fit);
      document.body.style.overflow = previousOverflow;
      panel.close();
    };
  }, [confirm]);
  // An enlarged grid may have scrolled the title well past the compact row.
  // Reveal only a clipped input. Do not refocus it or reset its selection.
  function revealTitle() {
    const title = form.current?.querySelector<HTMLInputElement>('input[type="text"]:focus');
    if (title) title.scrollIntoView({ block: "nearest" });
  }
  useLayoutEffect(() => {
    if (!expanded) revealTitle();
  }, [expanded]);

  function selectType(subtype: JournalSubtype) {
    update({ subtype });
    expand(false);
    // Keep focus within the user gesture for mobile keyboards.
    if (untouchedTitle.current && !draft.title) form.current?.querySelector("input")?.focus({ preventScroll: true });
    else requestAnimationFrame(() => form.current?.querySelector<HTMLButtonElement>(".jn-chosen button")?.focus());
    untouchedTitle.current = false;
  }

  useEffect(() => {
    if (error || recovery) notice.current?.focus();
  }, [error, recovery]);

  function update(fields: Partial<Draft>) {
    setError("");
    setDraft(current => ({ ...current, ...fields }));
  }

  function changeDate(next: string) {
    sample.current = false;
    // Reuse only the still-untouched minute of this opening.
    if (automaticTime.current) {
      const original = next === opening.date && next === today;
      update({ date: next, time: original ? opening.time : "", offset: original ? opening.offset : undefined });
    } else update({ date: next, offset: undefined });
  }

  function changeTime(time: string) {
    sample.current = automaticTime.current = false;
    setInputZone(zone);
    update({ time, offset: undefined });
  }

  function captureFocus() {
    const field = document.activeElement;
    const inputs = dialog.current?.querySelectorAll("input,textarea,select,button");
    if (field && inputs) {
      const text = field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement;
      returnField.current = { index: Array.from(inputs).indexOf(field),
        start: text ? field.selectionStart : null, end: text ? field.selectionEnd : null };
    }
  }

  function cancel() {
    if (submitting.current) return;
    if (!dirty) return close();
    if (attempt?.kind === "create" && !retry && !missing && !navigation.current) return suspend();
    sample.current = false;
    if (!returnField.current) captureFocus();
    setConfirm("discard");
  }

  // The read path never writes, even after an ambiguous DELETE or reload.
  async function checkCurrent() {
    if (!connected || submitting.current) return;
    submitting.current = true;
    setPending(true);
    setError("");
    try {
      if (attempt?.kind === "create") {
        const saved = await getJournalRequest(attempt.key);
        if (!saved?.item_id) throw new Error();
        close({ message: "Entry added.", item: saved });
      } else if (record.base) {
        await readVersion(record.base);
      }
    } catch (reason) {
      if (attempt?.kind === "create" && reason instanceof ApiClientError && reason.status === 404) {
        setRetry(true);
      } else if (reason instanceof ApiClientError && (reason.status === 410 || reason.status === 404)) {
        setMissing(true);
      } else setError("Could not check the current journal. Your draft is still here.");
    } finally {
      void cache.invalidateQueries({ queryKey: journalKeys.all });
      setPending(false);
      submitting.current = false;
    }
  }

  async function readVersion(expected: { item_id: string; revision: number }) {
    const current = await getJournalItem(expected.item_id);
    if (current?.item_id !== expected.item_id || current.revision < expected.revision) throw new Error();
    setAttempt(undefined);
    if (current.revision !== expected.revision) {
      setConflict(current);
      setError("This entry changed on the hub. Compare your draft with the latest version.");
    } else {
      setBase(current);
      setError("The original revision is still on the hub. Review your changes before saving.");
    }
  }

  async function submit(deleting = false) {
    if (submitting.current || !connected || pending || (recovery && !retry) ||
        (deleting ? !base?.allowed_actions.includes("delete") : !valid && !retry)) return;
    sample.current = false;
    const next: Attempt = base ? { kind: deleting ? "delete" : "edit" } :
      attempt?.kind === "create" ? attempt : intentFor(draft, zone, request.current);
    if (!saveDraft({ ...record, attempt: next })) {
      setConfirm(undefined);
      setError("This tab cannot protect your draft on reload. Allow session storage before saving.");
      return;
    }
    submitting.current = true;
    setPending(true);
    setRetry(false);
    setError("");
    try {
      let saved: JournalItemDetail | undefined;
      if (next.kind === "create") {
        request.current = { draft, intent: next };
        saved = await create.mutateAsync(createRequest(draft, next.key, next.zone));
      } else if (base && deleting) {
        await remove.mutateAsync({ entryId: base.item_id, expectedRevision: base.revision });
      } else if (base && patch) {
        saved = await edit.mutateAsync({ entryId: base.item_id, update: patch });
      }
      if (!deleting && (!saved?.item_id || (base && saved.item_id !== base.item_id))) throw new Error();
      close({ message: deleting ? "Entry deleted." : base ? "Changes saved." : "Entry added.", item: saved });
    } catch (reason) {
      setAttempt(undefined);
      if (!(reason instanceof ApiClientError) || !reason.status || reason.status >= 500 || reason.status === 408) {
        setAttempt(next);
      } else if (base && reason.status === 409 && reason.code === "edit_conflict") {
        try { await readVersion(base); }
        catch (readError) {
          if (readError instanceof ApiClientError && readError.status === 404) setMissing(true);
          else {
            setAttempt(next);
            setError("This entry changed on the hub. Check the latest version before continuing.");
          }
        }
      } else if (reason.status === 410 || (reason.status === 404 && base && !patch?.scope)) {
        setMissing(true);
      } else {
        setError(reason.code === "future_journal_entry"
          ? "Only expectations can be ahead of the hub clock. Choose an earlier date or time."
          : reason.code === "timezone_changed" ? "The hub time zone changed. Check the date and time before saving."
          : reason.status === 409 || reason.status === 404 ? "The context changed. Check your selection."
          : "The hub refused this change. Check the entry and try again.");
      }
      void cache.invalidateQueries({ queryKey: journalKeys.all });
    } finally {
      submitting.current = false;
      setPending(false);
      setConfirm(undefined);
    }
  }

  if (confirm) {
    const deleting = confirm === "delete";
    return <ConfirmDialog destructive title={deleting ? "Delete entry?" : "Discard changes?"}
      confirmLabel={deleting ? "Delete entry" : "Discard changes"} pending={pending} pendingLabel="Deleting…"
      cancelLabel={deleting ? "Cancel" : "Keep editing"}
      onCancel={() => {
        navigation.current?.stay();
        navigation.current = undefined;
        setConfirm(undefined);
      }}
      onConfirm={() => {
        if (deleting) return void submit(true);
        const navigationRequest = navigation.current;
        navigation.current = undefined;
        close();
        navigationRequest?.proceed();
      }}>
      {deleting && base ? <p className="jn-confirm">“{base.title}” will be permanently removed from the journal. This cannot be undone.</p>
        : <p>{attempt && !missing ? "The outcome is unknown. Discarding loses the draft and its recovery details. Check the journal before entering anything again."
          : "Your unsaved changes will be lost."}</p>}
    </ConfirmDialog>;
  }

  const save = (header: boolean) => <Button variant="primary" type="submit" block={!header}
    disabled={!valid || !connected} loading={pending} loadingLabel="Saving…">
    {header ? "Save" : "Save entry"}
  </Button>;

  return <dialog className="ng-modal jn-composer" ref={dialog} aria-labelledby="jn-heading"
    onCancel={event => { event.preventDefault(); cancel(); }}
    onClick={event => { if (event.target === event.currentTarget) cancel(); }}>
    <form id="jn-compose" ref={form} onSubmit={event => { event.preventDefault(); void submit(); }}>
      <header className="jn-actions">
        <button type="button" className="jn-sectionaction" onPointerDown={captureFocus} onClick={cancel}
          disabled={pending}>{attempt ? "Close" : "Cancel"}</button>
        {!recovery && save(true)}
      </header>
      <div className="jn-scroll">
        <h2 id="jn-heading">{source !== origin ? "Previous entry" : base || unresolvedBase ? "Edit entry" : "Add entry"}</h2>
        {(error || recovery || !connected) && <div className="jn-feedback" ref={notice} tabIndex={-1} role="alert">
          {!connected ? "Hub disconnected. Your draft is still here." : missing
            ? "Entry no longer present on the hub. It will not be recreated."
            : error || (retry ? "No saved entry found. Retry the same request safely without adding a duplicate."
              : attempt && source !== origin ? "A save on another page needs checking. This is the original entry."
              : attempt ? "No response to the previous request. Check the current journal before trying another change."
              : "Draft restored. Check the original entry before continuing.")}
          {conflict && <><strong>Current version · {conflict.revision}</strong>
            <DraftSummary draft={editEntry(conflict)} place={place(editEntry(conflict))} />
            <span>Load this version to edit it. Your draft will stay available for comparison.</span></>}
          {connected && !missing && (conflict ? <Button variant="primary" onClick={() => {
            setPrevious(draft);
            setBase(conflict);
            setDraft(editEntry(conflict));
            expand(false);
            setError("");
            setConflict(undefined);
            requestAnimationFrame(() => form.current?.querySelector<HTMLButtonElement>(".jn-actions button")?.focus());
          }}>Load current version</Button> : retry ? <Button variant="primary" type="submit"
            loading={pending} loadingLabel="Saving…">Retry same entry</Button>
            : recovery && <Button variant="primary" loading={pending} loadingLabel="Checking…"
              onClick={() => void checkCurrent()}>Check journal</Button>)}
        </div>}
        {previous && <details><summary>Your earlier draft</summary>
          <DraftSummary draft={previous} place={place(previous)} />
        </details>}
        <fieldset disabled={blocked} className="jn-compose-fields"
          onTransitionEnd={event => { if (event.propertyName === "grid-template-rows") revealTitle(); }}>
          <EntryType value={draft.subtype} expanded={expanded} select={selectType} change={() => {
            expand(true);
            requestAnimationFrame(() => form.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus());
          }} />
          <TextField label="Title" required value={draft.title} placeholder="What happened?"
            onFocus={event => {
              if (!expanded) return;
              // Let the native tap place the caret before moving the field.
              const input = event.currentTarget;
              requestAnimationFrame(() => {
                if (document.activeElement === input) expand(false);
              });
            }}
            onChange={e => { untouchedTitle.current = false; expand(false); update({ title: e.target.value }); }} />
          <TextAreaField label="Notes (optional)" rows={2} placeholder="Add details…" value={draft.body}
            onChange={e => update({ body: e.target.value })} />
          <div className="jn-meta">
            <label><span><CalendarDays aria-hidden="true" />Date</span>
              <input className="ngds-input" type="date" required min="0001-01-01" max="9999-12-31"
                value={draft.date} onInput={() => { sample.current = false; }} onChange={e => changeDate(e.target.value)} />
              <Calendar className="jn-date-icon" aria-hidden="true" />
            </label>
            <div className="jn-time">
              <label><span><Clock3 aria-hidden="true" />Time (optional)</span>
                <input className="ngds-input" type="time" value={draft.time} onInput={() => { sample.current = false; }} onChange={e => changeTime(e.target.value)} /></label>
              {draft.time && <IconButton label="Clear time" title="Clear time" onClick={event => {
                changeTime("");
                if (event.detail === 0) form.current?.querySelector<HTMLInputElement>('input[type="time"]')?.focus();
              }}><X aria-hidden="true" /></IconButton>}
            </div>
            <label><span><MapPin aria-hidden="true" />Context</span>
              <span className="jn-place">
                <span aria-hidden="true">{place(draft)}</span><ChevronDown aria-hidden="true" />
                <select aria-label="Context" value={key} onChange={e => {
                  const target = targets.get(e.target.value);
                  if (target) update({ scope: target.scope });
                }}>
                  {!targets.has(key) && <option value={key}>{place(draft)}</option>}
                  {Array.from(targets, ([value, option]) => <option key={value} value={value}>{option.label}</option>)}
                </select>
              </span>
            </label>
          </div>
          <div className="ngds-helper">{retained && zoneLabel !== zone
            ? "Recorded in " + zoneLabel + ". Changing the date or time uses the hub’s current zone, " + zone + "."
            : "Hub time · " + zone}</div>
          {problem ? <p className="ngds-field__error" role="alert">{problem}</p> :
            draft.date > today && !retained && <p className="ngds-helper">Only an expectation can be added for a future day.</p>}
          {base?.allowed_actions.includes("delete") && <button type="button" className="jn-sectionaction jn-delete"
            onClick={() => { captureFocus(); setConfirm("delete"); }}><Trash2 aria-hidden="true" /> Delete entry</button>}
        </fieldset>
        {!recovery && save(false)}
      </div>
    </form>
  </dialog>;
}
