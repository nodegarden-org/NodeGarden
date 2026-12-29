import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import {
  ArrowUpRight, ChartNoAxesCombined, CheckCircle2, ChevronLeft, ChevronRight, Droplets, FlaskConical,
  Plus, SlidersHorizontal, TriangleAlert,
} from "lucide-react";
import { revealAction, shellBounds } from "../../../src/design-system/layout/clearance";
import { Button, IconButton, SelectField, StateNotice } from "../../../src/design-system";
import type { JournalFilterOption, JournalItem, JournalItemDetail } from "../../../src/api/journal";
import { alertClosureLabel, alertSeverityLabel } from "../../../src/features/alerts/alertEpisodePresentation";
import { JournalIcon } from "../../../src/features/journal/JournalIcons";
import { EVENT_FILTER_OPTIONS, TYPE_FILTER_OPTIONS, WEEKDAYS } from "../../../src/features/journal/journalOptions";
import {
  addDays, calendarDays, contextText, groupItemsByDate, isFutureDate, itemPresentation,
  longDate, monthKeyFromDate, monthLabel, parseDate, shortTime, ymd,
} from "../../../src/features/journal/journalUtils";
import { Title } from "../../first/screens/common";
import { authoredNote, closedInterval, initial, matches, moveMonth, readMonth, scopes, type Filters } from "../model/journal";
import { hubDay, type JournalSettings } from "../journalHub";
import { contextTarget, episodeOn, measurementTarget, validDay, type Topology } from "../model/journalLinks";
import { JournalComposer } from "./JournalComposer";
import "./journal.css";

type Month = ReturnType<typeof readMonth>;

function FilterBar({ filters, change, options, topology }: {
  topology: Topology;
  filters: Filters; change: (next: Filters) => void; options?: Month["options"];
}) {
  const [open, setOpen] = useState(false);
  const labelFor = (entity_type: typeof scopes[number], option: JournalFilterOption) =>
    contextTarget(topology, { ...option, entity_type }).label;
  const active = [
    filters.subtype !== "all" && TYPE_FILTER_OPTIONS.find(([key]) => key === filters.subtype)?.[1],
    ...scopes.map(key => filters[key] && labelFor(key, filters[key])),
  ].filter(Boolean);
  return (
    <>
      <div className="jn-bar jn-filterbar">
        <div className="ref-viewswitch" role="group" aria-label="Event type">
          {EVENT_FILTER_OPTIONS.map(([eventType, label]) => (
            <button key={eventType} type="button" aria-pressed={filters.eventType === eventType}
              onClick={() => change({ ...filters, eventType, subtype: eventType === "manual" ? filters.subtype : "all" })}>
              {eventType === "all" ? "All" : label}
            </button>
          ))}
        </div>
        <Button variant="ghost" aria-controls="jn-filters" aria-expanded={open}
          icon={<SlidersHorizontal aria-hidden="true" />} onClick={() => setOpen(!open)}>Filters</Button>
      </div>
      <div id="jn-filters" hidden={!open}>
        <div className="jn-fields">
          <SelectField label="Entry type" value={filters.subtype}
            options={TYPE_FILTER_OPTIONS.map(([value, label]) => ({ value, label }))}
            onChange={e => {
              const subtype = TYPE_FILTER_OPTIONS.find(([v]) => v === e.target.value)?.[0] ?? "all";
              change({ ...filters, subtype, eventType: subtype === "all" ? filters.eventType : "manual" });
            }} />
          {scopes.map(key => {
            const selected = filters[key];
            const choices = options?.[`${key}s`] ?? [];
            const visible = selected && !choices.some(o => o.entity_id === selected.entity_id) ? [selected, ...choices] : choices;
            return <SelectField key={key} label={key[0].toUpperCase() + key.slice(1)} value={selected?.entity_id ?? ""}
              options={[{ value: "", label: "All " + key + "s" }, ...visible.map(o => ({ value: o.entity_id, label: labelFor(key, o) }))]}
              onChange={e => change({
                ...filters, ...(key === "garden" && { system: undefined }), ...(key !== "node" && { node: undefined }),
                [key]: visible.find(o => o.entity_id === e.target.value),
              })} />;
          })}
        </div>
      </div>
      {active.length > 0 && <div className="jn-bar jn-muted">
        <span>{active.join(" · ")}</span><Button variant="ghost" onClick={() => change(initial)}>Clear filters</Button>
      </div>}
    </>
  );
}

function Markers({ rows }: { rows: JournalItem[] }) {
  // Give each kind a distinct shape before repeating any kind.
  const kinds = rows.map(item => itemPresentation(item).icon);
  const unique = [...new Set(kinds)];
  const shown = rows.length > 2 ? unique.slice(0, 2) : kinds;
  return (
    <span className="jn-marks" aria-hidden="true">
      {shown.map((kind, i) => kind === "bell-ring" ? <TriangleAlert key={i} /> :
        <i key={i} data-expect={kind === "clock-3" || undefined} />)}
      {rows.length > shown.length && <b>+</b>}
    </span>
  );
}

type Navigation = { selected: string; select: (date: string) => void };

function Calendar({ selected, select, today, zone, grouped, loading }: Navigation & {
  today: string; zone: string; grouped: Record<string, JournalItem[]>; loading: boolean;
}) {
  const month = monthKeyFromDate(selected);
  const grid = useRef<HTMLDivElement>(null);
  function move(event: KeyboardEvent, date: string) {
    const delta = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[event.key];
    if (!delta) return;
    event.preventDefault();
    select(ymd(addDays(parseDate(date), delta)));
    requestAnimationFrame(() => grid.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus());
  }
  return (
    <section className="jn-calendar jn-surface" aria-label="Calendar">
      <div className="jn-bar">
        <IconButton label="Previous month" onClick={() => select(moveMonth(selected, -1))}><ChevronLeft /></IconButton>
        <h2 aria-live="polite">{monthLabel(month)}</h2>
        <IconButton label="Next month" onClick={() => select(moveMonth(selected, 1))}><ChevronRight /></IconButton>
      </div>
      <div className="jn-grid" ref={grid} aria-busy={loading}>
        {WEEKDAYS.map(name => <span className="jn-weekday" aria-hidden="true" key={name}>{name[0]}</span>)}
        {calendarDays(month).map(({ date, day, inMonth }) => {
          const rows = grouped[date] ?? [];
          const labels = rows.map(row => itemPresentation(row).label);
          return (
            <button key={date} type="button" tabIndex={date === selected ? 0 : -1}
              data-outside={!inMonth || undefined} aria-label={[longDate(date), ...labels].join(", ")}
              aria-pressed={date === selected} aria-current={date === today ? "date" : undefined}
              onKeyDown={event => move(event, date)} onClick={() => select(date)}>
              <span>{day}</span><Markers rows={rows} />
            </button>
          );
        })}
      </div>
      <div className="jn-bar jn-foot">
        <span className="jn-muted">Hub · {zone}</span>
        <Button variant="ghost" onClick={() => select(today)}>Today</Button>
      </div>
    </section>
  );
}

function EntryFacts({ item, detail, actions }: { item: JournalItem; detail?: JournalItemDetail; actions: Actions }) {
  const target = item.item_type === "alert" && measurementTarget(item, actions.topology);
  const { time, context } = item;
  const note = item.item_type === "entry" && authoredNote(item, detail);
  const episode = item.item_type === "alert" && item.alert_episode;
  const interval = item.item_type === "alert" && closedInterval(item);
  const recovered = episode && episode.lifecycle_status === "resolved" && episode.closure_reason === "measurement_recovered";
  const start = time.precision === "datetime" && shortTime(time.effective_at);
  return (
    <div className="jn-evidence" onClick={event => {
      const link = (event.target as Element).closest("a");
      if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey) actions.remember(item.item_id, link.hash);
    }}>
      {note && <p className="jn-note">{note}</p>}
      {episode && <p className="jn-state" data-recovered={recovered || undefined}>
        {recovered && <CheckCircle2 aria-hidden="true" />}
        {episode.lifecycle_status === "open" ? "Ongoing" : alertClosureLabel(episode.closure_reason)}
      </p>}
      <div className="ref-nc">
        <dl className="ref-nc__rows">
          <div><dt>Date</dt><dd>{longDate(time.effective_date)}</dd></div>
          {start && <div><dt>{episode ? "Started" : "Time"}</dt><dd>{start}</dd></div>}
          {interval && <>
            <div><dt>{recovered ? "Recovered" : "Closed"}</dt>
              <dd>{interval.end.slice(0, 10) !== time.effective_date && longDate(interval.end.slice(0, 10)) + " · "}{shortTime(interval.end)}</dd>
            </div>
            <div><dt>Duration</dt><dd>{interval.duration}</dd></div>
          </>}
          {start && <div><dt>Time zone</dt><dd>{time.timezone}</dd></div>}
          {scopes.map(key => {
            const entity = context[key];
            if (!entity) return null;
            const { label, href } = contextTarget(actions.topology, entity);
            return <div key={key}>
              <dt>{key[0].toUpperCase() + key.slice(1)}</dt>
              <dd>{href ? <a className="jn-link" href={href}>{label}<ChevronRight aria-hidden="true" /></a> : label}</dd>
            </div>;
          })}
          {episode && episode.rule_name && <div><dt>Rule</dt><dd>{episode.rule_name}</dd></div>}
        </dl>
        {target ? <a className="jn-link jn-measure" href={target.href}>
          <ChartNoAxesCombined aria-hidden="true" />View measurement evidence<ArrowUpRight aria-hidden="true" />
        </a> : episode && <span className="ngds-helper">Historical measurement evidence unavailable.</span>}
      </div>
    </div>
  );
}

type Actions = {
  topology: Topology;
  remember: (id: string, href: string) => void;
  settings: JournalSettings; edit: (detail: JournalItemDetail) => void; opened?: string;
};

function Entry({ item, actions }: { item: JournalItem; actions: Actions }) {
  const row = actions.settings.book.get(item.item_id);
  const detail = item.item_type === "entry" && item.revision === row?.revision ? row : undefined;
  const { node, system, garden } = item.context;
  const where = node ?? system ?? garden;
  const place = where ? contextTarget(actions.topology, where).label : "Global journal";
  const episode = item.item_type === "alert" ? item.alert_episode : null;
  const { label, icon } = itemPresentation(item);
  const time = shortTime(item.time.effective_at);
  const end = item.time.end_at;
  const recovered = episode?.closure_reason === "measurement_recovered";
  return (
    <li data-item={item.item_id}>
      <details open={actions.opened === item.item_id || undefined}>
        <summary>
          <span className="jn-line">
            <span className="jn-icon" data-kind={icon} aria-hidden="true">
              {episode ? <TriangleAlert /> : item.subtype === "nutrient_change" ? <FlaskConical /> :
                item.subtype === "care" ? <Droplets /> : <JournalIcon name={icon} />}
            </span>
            <span className="jn-category">
              {episode ? label + " · " + alertSeverityLabel(episode.severity) + " · Read only" : TYPE_FILTER_OPTIONS.find(([v]) => v === item.subtype)?.[1]}
              {!where && " · " + contextText(item)}
            </span>
            <span className="jn-caption">
              <strong>{item.title}</strong>
              <span className="jn-muted">
                {icon === "clock-3" && "Expectation · "}{place}{time && " · " + time}
              </span>
            </span>
            <ChevronRight className="jn-more" aria-hidden="true" />
          </span>
          {item.body_preview && <span className="jn-preview">{item.body_preview}</span>}
          {episode && <span className="jn-preview" data-recovered={recovered || undefined}>
            {recovered && <CheckCircle2 aria-hidden="true" />}
            {episode.lifecycle_status === "open" ? alertSeverityLabel(episode.severity) + " · Ongoing" : alertClosureLabel(episode.closure_reason)}
            {end && " · " + (end.slice(0, 10) === item.time.effective_date ? "" : longDate(end.slice(0, 10)) + " ") + shortTime(end)}
          </span>}
        </summary>
        <EntryFacts item={item} detail={detail} actions={actions} />
        {actions.topology.installation && detail?.allowed_actions.includes("edit") && item.allowed_actions.includes("edit") &&
          <div className="jn-edit"><button className="ref-sectionaction" type="button"
            aria-haspopup="dialog" onClick={() => actions.edit(detail)}>Edit</button></div>}
      </details>
    </li>
  );
}

function DayPanel({ selected, select, rows, message, actions }: Navigation & { actions: Actions; rows: JournalItem[]; message: string }) {
  return (
    <section className="jn-day" aria-label="Selected day">
      <div className="jn-day-head">
        <h2 aria-live="polite">{parseDate(selected).toLocaleDateString("en-GB", {
          timeZone: "UTC", weekday: "long", day: "numeric", month: "short",
        })}</h2>
        <IconButton label="Previous day" onClick={() => select(ymd(addDays(parseDate(selected), -1)))}><ChevronLeft /></IconButton>
        <IconButton label="Next day" onClick={() => select(ymd(addDays(parseDate(selected), 1)))}><ChevronRight /></IconButton>
      </div>
      {rows.length
        ? <ol className="jn-surface">{rows.map(item => <Entry item={item} actions={actions} key={item.item_id} />)}</ol>
        : <div className="jn-surface jn-empty" role="status">{message}</div>}
    </section>
  );
}

type ReturnPoint = { scenario: string; selected: string; filters: Filters; id: string; href: string };
// Store the return point on this history entry only. A new dock visit is
// still a fresh global Journal, and no form contents enter history.
export function Journal({ connected, scenario, settings, entry, installation, target }: {
  installation?: Topology["installation"];
  target: { date?: string; event?: string; episode?: string };
  connected: boolean; scenario: string; settings: JournalSettings; entry?: string;
}) {
  const { book, zone: timezone } = settings;
  const today = hubDay(timezone);
  const topology = { world: settings.world, installation };
  const [back] = useState<ReturnPoint | undefined>(() => {
    const point = window.history.state?.jnReturn;
    return point?.scenario === scenario ? point : undefined;
  });
  const [selected, setSelected] = useState(() => back?.selected ?? book.get(entry ?? "")?.time.effective_date ??
    (validDay(target.date) ? target.date : today));
  const [filters, change] = useState<Filters>(() => back?.filters ??
    (target.event === "alerts" || target.episode ? { ...initial, eventType: "alerts" } : initial));
  function remember(id: string, href: string) {
    const jnReturn: ReturnPoint = { scenario, selected, filters, id, href };
    window.history.replaceState({ ...window.history.state, jnReturn }, "");
  }
  const [editor, setEditor] = useState<"new" | JournalItemDetail>();
  const [receipt, setReceipt] = useState<{ message: string; item?: JournalItemDetail }>();
  const [opened, setOpened] = useState(back?.id);
  const [entryLink, setEntryLink] = useState(back || target.episode ? undefined : entry);
  const skipEntryReveal = useRef(false);
  function select(day: string) {
    if (day !== selected) setEntryLink(undefined);
    setSelected(day);
  }
  const history = book.hasHistory;
  const month = monthKeyFromDate(selected);
  // Never borrow another month's markers, options or day rows during a slow read.
  const [ready, setReady] = useState("");
  useEffect(() => {
    if (scenario !== "slow" || !connected) return;
    const timer = window.setTimeout(() => setReady(month), 1800);
    return () => window.clearTimeout(timer);
  }, [scenario, month, connected]);
  const loading = scenario === "slow" && ready !== month;
  const result = connected && !loading ? book.month(month, timezone) : undefined;
  const partial = result?.sources.alerts === "unavailable";
  const items = result?.items.filter(row => matches(row, filters)) ?? [];
  const grouped = groupItemsByDate(items);
  const requested = !back && target.episode && target.date === selected && filters.eventType === "alerts"
    ? episodeOn(grouped[selected] ?? [], selected, target.episode) : undefined;
  // Only the unfiltered manual read can establish absence. A hidden row is not an arrival target.
  const lookup = entryLink && result?.sources.manual === "available";
  const linked = lookup ? result.items.find(row => row.item_type === "entry" && row.item_id === entryLink) : undefined;
  const arrival = back?.id ?? requested?.item_id ?? (linked && grouped[selected]?.includes(linked) ? linked.item_id : undefined);
  useEffect(() => {
    if (loading && entryLink) {
      // A gesture during the slow read takes precedence over the eventual arrival.
      const cancel = () => { skipEntryReveal.current = true; };
      window.addEventListener("scroll", cancel, { once: true });
      return () => window.removeEventListener("scroll", cancel);
    }
    if (!arrival || !connected || loading || (arrival === entryLink && skipEntryReveal.current)) return;
    const row = document.querySelector<HTMLElement>(".jn-day [data-item=" + CSS.escape(arrival) + "]");
    const link = Array.from(row?.querySelectorAll("a") ?? []).find(a => a.hash === back?.href);
    const el = link ?? row?.querySelector("summary");
    if (!el) return;
    let action = link ?? row?.querySelector<HTMLElement>(".jn-measure") ?? el;
    if (arrival === entryLink) {
      // Show the whole card when it fits. Keep the summary in view for long notes.
      const card = el.closest("details");
      const { top, bottom } = shellBounds(el);
      if (card && card.getBoundingClientRect().height <= bottom - top) action = card;
    }
    el.focus({ preventScroll: true });
    return revealAction(action, el);
  }, [arrival, back, connected, loading, entryLink]);
  const inMonth = (row: JournalItem) => monthKeyFromDate(row.time.effective_date) === month;
  const future = isFutureDate(selected, today);
  const message = loading ? "Loading " + monthLabel(month) + "…"
    : !history && !partial ? "Your growing story starts here."
    : partial && filters.eventType === "alerts" ? "Alert history unavailable."
    : !result?.items.some(inMonth) ? (partial ? "No manual entries this month." : "Nothing recorded this month.")
    : !items.some(inMonth) ? "Nothing matches these filters this month."
    : future ? "No expectations for this day." : "No entries for this day.";

  return (
    <div className="ref-workspace ref-journal">
      <header className="jn-bar">
        <Title>Journal</Title>
        {installation ? <Button variant="primary" icon={<Plus aria-hidden="true" />} disabled={!connected}
          aria-haspopup="dialog" onClick={() => setEditor("new")}>Add entry</Button> : <span className="jn-muted">Demo · Read only</span>}
      </header>
      {!connected ? <StateNotice kind="unavailable" title="Hub disconnected">Reconnect to see your journal.</StateNotice> : (
        <>
          <FilterBar topology={topology} filters={filters} change={next => {
            skipEntryReveal.current = true;
            change(next);
          }} options={result?.options} />
          {lookup && !linked && <StateNotice kind="info" title="Entry unavailable" />}
          {receipt && <div className="jn-bar" role="status">
            <span>{receipt.message}{receipt.item && !matches(receipt.item, filters) && " Hidden by your filters."}</span>
            <Button variant="ghost" onClick={() => setReceipt(undefined)}>Dismiss</Button>
          </div>}
          {partial && <StateNotice kind="info" title="Alert history unavailable">
            Manual entries are still available. Choose Manual to see them on their own.
          </StateNotice>}
          {!back && target.episode && !partial && !loading && filters.eventType === "alerts" &&
            (!validDay(target.date) || (selected === target.date && !requested)) &&
            <StateNotice kind="info" title="Episode unavailable">No matching episode on the requested hub day with these filters.</StateNotice>}
          <div className="jn-columns">
            <Calendar {...{ selected, select, today, grouped, loading }} zone={timezone} />
            <DayPanel actions={{ settings, edit: setEditor, remember, topology, opened: requested?.item_id ?? opened ?? linked?.item_id }} {...{ selected, select, message }} rows={grouped[selected] ?? []} />
          </div>
          <details className="jn-help">
            <summary>Journal guide</summary>
            <p>Dots mark manual entries, diamonds mark expectations and triangles mark alert episodes. A plus means more entries.</p>
            <p>Dates follow the hub in {timezone}. Use the arrow keys to move between days.</p>
          </details>
        </>
      )}
      {installation && editor && <JournalComposer {...settings} date={selected} connected={connected}
        item={editor === "new" ? undefined : editor}
        close={result => {
          setEditor(undefined);
          if (result) {
            setEntryLink(undefined);
            setReceipt(result);
            setOpened(result.item?.item_id);
            if (result.item) select(result.item.time.effective_date);
          }
        }} />}
    </div>
  );
}
