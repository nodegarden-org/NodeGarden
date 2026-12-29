import { guardHashLeave } from "../../daily/router";
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { BookPlus, Calendar, CalendarDays, ChevronDown, Clock3, Droplets, Ellipsis, Eye, FlaskConical, Flower2, MapPin, NotebookPen, Sprout, Trash2, X } from "lucide-react";
import type { JournalItemDetail, JournalScope, JournalSubtype } from "../../../src/api/journal";
import { Button, ConfirmDialog, IconButton, TextAreaField, TextField } from "../../../src/design-system";
import { TileToggle } from "../../shared/TileToggle";
import { LIVE_SUBTYPES } from "../../../src/features/journal/journalOptions";
import { longDate } from "../../../src/features/journal/journalUtils";
import { destinations, hubClock, hubDay, JournalRefusal, type JournalSettings } from "../journalHub";
import { createRequest, editEntry, invalidDraft, newEntry, patchRequest, scopeKey, type Draft } from "../model/journalAuthor";
import { contextName } from "../model/journal";
import "./journalComposer.css";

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
      <ul aria-label="Entry type" className="ref-mgrid">
        {types.map(type => {
          const TileIcon = icons[type.value];
          const selected = value === type.value;
          return <li key={type.value} className="ref-mtile" data-selected={selected || undefined}>
            <TileToggle selected={selected} onClick={() => select(type.value)}>
              <TileIcon aria-hidden="true" /><span className="ref-mtile__name">{type.label}</span>
            </TileToggle>
          </li>;
        })}
      </ul>
    </div>
    {!expanded && <div className="jn-chosen">
      <Icon aria-hidden="true" /><strong>{types.find(type => type.value === value)?.label}</strong>
      <button type="button" className="ref-sectionaction" onClick={change}>Change</button>
    </div>}
  </div>;
}

type Result = { message: string; item?: JournalItemDetail };
type Props = JournalSettings & {
  date: string; scope?: JournalScope; item?: JournalItemDetail; connected: boolean;
  close: (result?: Result) => void;
};

function DraftSummary({ draft, place }: { draft: Draft; place: string }) {
  return <div className="jn-revision">
    <strong>{draft.title}</strong>
    <span>{types.find(o => o.value === draft.subtype)?.label} · {draft.date} {draft.time} · {place}</span>
    {draft.body && <p>{draft.body}</p>}
  </div>;
}

/** One dialog for all create and edit paths. Only full detail seeds an edit. */
export function JournalComposer({ date, scope, item, connected, book, zone, mode, world, close }: Props) {
  const today = hubDay(zone);
  const [base, setBase] = useState(item);
  const [opening] = useState(() => item ? editEntry(item) :
    newEntry(date, today, scope, connected ? hubClock(zone) : undefined));
  const [draft, setDraft] = useState(opening);
  const automaticTime = useRef(!item && !!opening.time);
  const [previous, setPrevious] = useState<Draft>();
  const [expanded, expand] = useState(!item);
  const untouchedTitle = useRef(!item);
  const submitting = useRef(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const [confirm, setConfirm] = useState<"delete" | "discard">();
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState<JournalItemDetail>();
  const [lost, setLost] = useState<"create" | "edit" | "delete">();
  const [pending, setPending] = useState(false);
  const attempted = useRef(false);
  const [reconnect, setReconnect] = useState(false);
  const request = useRef<ReturnType<typeof createRequest> | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const notice = useRef<HTMLDivElement>(null);
  const targets = destinations(world);
  const initial = base ? editEntry(base) : opening;
  const key = scopeKey(draft.scope);
  const options = [...targets].map(([value, { label }]) => ({ value, label }));
  if (base) {
    const historical = base.context.node ?? base.context.system ?? base.context.garden;
    if (historical) {
      const original = scopeKey(initial.scope);
      const row = options.find(o => o.value === original);
      const label = historical.entity_type[0].toUpperCase() + historical.entity_type.slice(1) + " · " + contextName(historical);
      if (row) row.label = label;
      else options.push({ value: original, label });
    }
  }
  const place = (d: Draft) => options.find(o => o.value === scopeKey(d.scope))?.label ?? scopeKey(d.scope);
  const patch = base && patchRequest(base, draft);
  const dirty = base ? !!patch : JSON.stringify(initial) !== JSON.stringify(draft);
  const problem = invalidDraft(draft, today, base);
  const valid = !!draft.title.trim() && !problem && (!base || !!patch);
  const blocked = !connected || reconnect || pending || !!conflict || !!lost;
  const retained = base && !patch?.effective;
  const zoneLabel = retained ? base.time.timezone : zone;

  const navigation = useRef<(() => void) | undefined>(undefined);
  const returnField = useRef<{ index: number; start?: number | null; end?: number | null } | null>(null);
  const leave = useEffectEvent((proceed: () => void) => {
    if (submitting.current || confirm || lost) return true;
    // A clean modal may sit above a guarded inline edit. Remove it
    // before the underlying editor asks whether to leave.
    if (!dirty) { close(); return false; }
    cancel(proceed);
    return true;
  });
  useLayoutEffect(() => guardHashLeave(proceed => leave(proceed)), []);
  useEffect(() => {
    if (!dirty && !pending) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, pending]);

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
    if (error || lost || conflict) notice.current?.focus();
  }, [error, lost, conflict, confirm]);

  function update(fields: Partial<Draft>) {
    setError("");
    setDraft({ ...draft, ...fields });
  }

  function changeDate(next: string) {
    // A return to the opening day can reuse only its untouched original minute.
    if (automaticTime.current) update({ date: next, time: next === opening.date && next === today ? opening.time : "" });
    else update({ date: next });
  }

  function changeTime(time: string) {
    // Deliberate edits (including clearing or retyping the default) own the field.
    automaticTime.current = false;
    update({ time });
  }

  function cancel(proceed?: () => void) {
    if (submitting.current) return;
    if (lost) {
      close({ message: "Response lost. Check the refreshed journal before entering anything again." });
    } else if (dirty) {
      const field = document.activeElement;
      const inputs = dialog.current?.querySelectorAll("input,textarea,select,button");
      if (field && inputs) {
        const text = field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement;
        returnField.current = { index: Array.from(inputs).indexOf(field),
          start: text ? field.selectionStart : null, end: text ? field.selectionEnd : null };
      }
      navigation.current = proceed;
      setConfirm("discard");
    } else close();
  }

  function submit(deleting = false) {
    if (submitting.current || !connected || reconnect || pending || conflict || (lost && lost !== "create") || (!deleting && !valid)) return;
    submitting.current = true;
    setPending(true);
    setError("");
    const outcome = attempted.current ? "normal" : mode;
    attempted.current = true;
    // An explicit response boundary for the reference. No optimistic rows.
    window.setTimeout(() => {
      try {
        if (outcome === "offline") {
          setReconnect(true);
          throw new JournalRefusal("Hub disconnected before sending. Your draft is still here.");
        }
        if (outcome === "refused") throw new JournalRefusal(deleting ? "Delete refused. The entry is still here." : "The hub refused this save. Your changes are still here.");
        if (base && outcome === "conflict") {
          book.patch(base.item_id, { expected_revision: base.revision, title: "Updated on another device" }, zone, targets);
        }
        let saved: JournalItemDetail | undefined;
        if (deleting && base) book.remove(base);
        else if (base && patch) saved = book.patch(base.item_id, patch, zone, targets);
        else if (!base) {
          if (!request.current) {
            const id = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
            request.current = createRequest(draft, id);
          }
          saved = book.create(request.current, zone, targets);
        }
        if (outcome === "lost") {
          setLost(deleting ? "delete" : base ? "edit" : "create");
          return;
        }
        close({ message: deleting ? "Entry deleted." : base ? "Changes saved." : "Entry added.", item: saved });
      } catch (reason) {
        if (!(reason instanceof JournalRefusal)) throw reason;
        request.current = null;
        setError(reason.message);
        setConflict(reason.current);
      } finally {
        submitting.current = false;
        setPending(false);
        setConfirm(undefined);
      }
    }, 200);
  }

  if (confirm) {
    const deleting = confirm === "delete";
    return <ConfirmDialog destructive title={deleting ? "Delete entry?" : "Discard changes?"}
      confirmLabel={deleting ? "Delete entry" : "Discard changes"} pending={pending} pendingLabel="Deleting…"
      cancelLabel={deleting ? "Cancel" : "Keep editing"}
      onCancel={() => { navigation.current = undefined; setConfirm(undefined); }}
      onConfirm={() => {
        if (deleting) return submit(true);
        const proceed = navigation.current;
        navigation.current = undefined;
        close();
        proceed?.();
      }}>
      {deleting && base ? <p className="jn-confirm">“{base.title}” will be permanently removed from the journal. This cannot be undone.</p>
        : <p>Your unsaved changes will be lost.</p>}
    </ConfirmDialog>;
  }

  const retry = lost === "create";
  const readBack = lost && !retry;
  const recovery = reconnect || conflict || lost;
  const save = (header: boolean) => <Button key="save" variant="primary" type="submit" block={!header}
    disabled={!valid || !connected} loading={pending} loadingLabel="Saving…">
    {header ? "Save" : "Save entry"}
  </Button>;

  return <dialog className="ng-modal jn-composer" ref={dialog} aria-labelledby="jn-heading"
    onCancel={event => { event.preventDefault(); cancel(); }}
    onClick={event => { if (event.target === event.currentTarget) cancel(); }}>
    <form id="jn-compose" ref={form} onSubmit={event => { event.preventDefault(); submit(); }}>
      <header className="jn-actions">
        <button type="button" className="ref-sectionaction" onClick={() => cancel()} disabled={pending}>{lost ? "Close" : "Cancel"}</button>
        {!recovery && save(true)}
      </header>
      <div className="jn-scroll">
        <h2 id="jn-heading">{base ? "Edit entry" : "Add entry"}</h2>
        {(error || lost || !connected) && <div className="jn-feedback" ref={notice} tabIndex={-1} role="alert">
          {!connected ? "Hub disconnected. Your draft is still here." : lost
            ? retry ? "No response. Retry the same request safely without adding a duplicate."
              : "No response. Check the current journal before trying another change."
            : error}
          {conflict && <><strong>Current version · {conflict.revision}</strong>
            <DraftSummary draft={editEntry(conflict)} place={place(editEntry(conflict))} />
            <span>Load this version to edit it. Your draft will stay available for comparison.</span></>}
          {connected && (reconnect ? <Button key="connect" onClick={() => {
            setReconnect(false);
            setError("");
            requestAnimationFrame(() => form.current?.querySelector<HTMLButtonElement>(".jn-actions button")?.focus());
          }}>Reconnect</Button> : readBack ? <Button key="read" variant="primary" onClick={() => {
            const current = base && book.get(base.item_id);
            close({ item: current, message: current ? "Showing the current hub entry." : "Entry no longer present on the hub." });
          }}>Check journal</Button> : conflict ? <Button key="load" variant="primary" onClick={() => {
            setPrevious(draft);
            setBase(conflict);
            setDraft(editEntry(conflict));
            expand(false);
            setError("");
            setConflict(undefined);
            requestAnimationFrame(() => form.current?.querySelector<HTMLButtonElement>(".jn-actions button")?.focus());
          }}>Load current version</Button> : retry && <Button key="retry" variant="primary" type="submit"
            loading={pending} loadingLabel="Saving…">Retry same entry</Button>)}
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
                value={draft.date} onChange={e => changeDate(e.target.value)} />
              <Calendar className="jn-date-icon" aria-hidden="true" />
            </label>
            <div className="jn-time">
              <label><span><Clock3 aria-hidden="true" />Time (optional)</span>
                <input className="ngds-input" type="time" value={draft.time} onChange={e => changeTime(e.target.value)} /></label>
              {draft.time && <IconButton label="Clear time" title="Clear time" onClick={event => {
                changeTime("");
                if (event.detail === 0) form.current?.querySelector<HTMLInputElement>('input[type="time"]')?.focus();
              }}><X aria-hidden="true" /></IconButton>}
            </div>
            <label><span><MapPin aria-hidden="true" />Context</span>
              <span className="jn-place">
                <span aria-hidden="true">{place(draft)}</span><ChevronDown aria-hidden="true" />
                <select aria-label="Context" value={key} onChange={e => {
                  const context = targets.get(e.target.value)?.context;
                  const entity = context?.node ?? context?.system ?? context?.garden;
                  update({ scope: e.target.value === scopeKey(initial.scope) ? initial.scope :
                    entity ? { type: entity.entity_type, id: entity.entity_id } : { type: "global" } });
                }}>
                  {options.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
                </select>
              </span>
            </label>
          </div>
          <div className="ngds-helper">{retained && zoneLabel !== zone
            ? "Recorded in " + zoneLabel + ". Changing the date or time uses the hub’s current zone, " + zone + "."
            : "Hub time · " + zone}</div>
          {problem ? <p className="ngds-field__error" role="alert">{problem}</p> :
            draft.date > today && <p className="ngds-helper">Only an expectation can be added for a future day.</p>}
          {base?.allowed_actions.includes("delete") && <button type="button" className="ref-sectionaction jn-delete"
            onClick={() => setConfirm("delete")}><Trash2 aria-hidden="true" /> Delete entry</button>}
        </fieldset>
        {!recovery && save(false)}
      </div>
    </form>
  </dialog>;
}

export function ContextEntry({ settings, scope }: { settings: JournalSettings; scope: JournalScope }) {
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<Result>();
  const connected = settings.world.hub === "connected";
  return <>
    <IconButton className="jn-context" label="Add journal entry" title="Add journal entry" aria-haspopup="dialog" disabled={!connected}
      onClick={() => { setResult(undefined); setOpen(true); }}><BookPlus /></IconButton>
    {open && <JournalComposer {...settings} date={hubDay(settings.zone)} scope={scope} connected={connected}
      close={answer => { setOpen(false); setResult(answer); }} />}
    {result && <span className="jn-receipt" role="status">{result.message}{" "}
      <a className="ref-link" href={"#/journal" + (result.item ? "?entry=" + result.item.item_id : "")}>View journal</a>
      {result.item && " · " + longDate(result.item.time.effective_date)}</span>}
  </>;
}
