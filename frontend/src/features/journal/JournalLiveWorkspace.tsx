import { useEffect, useRef, useState } from "react";
import { Plus } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { ApiClientError } from "../../api/client";
import type { JournalItemDetail } from "../../api/journal";
import { revealAction, shellBounds } from "../../design-system/layout/clearance";
import { Button } from "../../design-system/primitives/Button";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { entryId, recall, remember, useEntryState } from "../../hooks/useEntryState";
import {
  useJournalContextSources, useJournalFilterOptions, useJournalItem, useJournalItems, useJournalState,
} from "../../hooks/useJournal";
import { useChannel, useConnectionStatus } from "../../providers/useWebSocket";
import { JournalCalendar } from "./JournalCalendar";
import { JournalDayPanel } from "./JournalDayPanel";
import { JournalFilters } from "./JournalFilters";
import { episodeOn, validDay } from "./journalLinks";
import { calendarRange, groupItemsByDate, monthKeyFromDate, monthLabel } from "./journalUtils";
import { emptyMessage, hubDay, initial, matches, readWindow, type Filters } from "./journalWindow";
import { useJournalEditor } from "./useJournalEditor";
import "./Journal.css";

const alertsOnly: Filters = { ...initial, eventType: "alerts" };

type Visit = { day?: string; filters: Filters; opened?: string };
type Receipt = { message: string; item?: JournalItemDetail };

// usePageReturn owns Back (including the exact originating link). A fresh
// arrival can reveal one card, never scroll back over subsequent interaction.
function useArrival(id?: string) {
  const stopped = useRef(false);
  useEffect(() => {
    const stop = () => { stopped.current = true; };
    const events = ["pointerdown", "touchmove", "wheel", "keydown"];
    events.forEach(name => window.addEventListener(name, stop, true));
    return () => events.forEach(name => window.removeEventListener(name, stop, true));
  }, []);
  useEffect(() => {
    if (!id || stopped.current) return;
    const card = document.querySelector<HTMLElement>('.jn-day [data-item="' + CSS.escape(id) + '"] details');
    const summary = card?.querySelector("summary");
    if (!card || !summary) return;
    const { top, bottom } = shellBounds(summary);
    summary.focus({ preventScroll: true });
    const cancel = revealAction(card.offsetHeight <= bottom - top ? card : summary, summary);
    const frame = requestAnimationFrame(() => { stopped.current = true; });
    return () => { cancelAnimationFrame(frame); cancel(); };
  }, [id]);
}

export function JournalLiveWorkspace() {
  const location = useLocation();
  const [filtersOpen, setFiltersOpen] = useEntryState<boolean>("filtersOpen", false);
  const storage = entryId(location) + ".visit";
  const [back] = useState(() => recall<Visit | null>(storage, null));
  const [visit, setVisit] = useState<Visit | null>(back);
  const [receipt, setReceipt] = useState<Receipt>();
  const params = new URLSearchParams(location.search);
  const episode = params.get("episode");
  const date = params.get("date");
  const event = params.get("event");
  const entry = episode === null && event !== "alerts" ? params.get("entry") : null;
  const filters: Filters = visit?.filters ?? (event === "alerts" || episode !== null ? alertsOnly : initial);
  const connection = useConnectionStatus();
  useChannel("nodes");
  const connected = connection === "connected";
  const state = useJournalState();
  const zone = state.data?.timezone ?? "";
  const today = state.data?.today;
  const requested = visit ? visit.opened : entry;
  const manualId = requested?.startsWith("je_") ? requested : null;
  const detail = useJournalItem(manualId, connected);
  const record = detail.isSuccess && detail.data.item_id === manualId ? detail.data : undefined;
  const targetDay = !visit && record && zone ? hubDay(record, zone) : undefined;
  const selected = visit?.day ?? targetDay ?? (validDay(date) ? date : today);
  const month = monthKeyFromDate(selected ?? "");
  const locating = !visit && Boolean(manualId) && detail.isPending;
  const enabled = connected && !!selected && !!zone && !locating;
  const range = month ? calendarRange(month) : { dateFrom: "", dateTo: "" };
  const manual = useJournalItems({ ...range, eventType: "manual" }, enabled, zone);
  const alerts = useJournalItems({ ...range, eventType: "alerts" }, enabled, zone);
  const options = useJournalFilterOptions(range.dateFrom, range.dateTo, enabled, zone);
  const { gardens, nodes } = useJournalContextSources(connected);
  const topology = {
    gardens: gardens.isSuccess ? gardens.data.items : undefined,
    nodes: nodes.isSuccess ? nodes.data.items : undefined,
  };
  const entries = enabled && manual.isSuccess ? readWindow(manual.data, month, zone, "manual") : undefined;
  const episodes = enabled && alerts.isSuccess ? readWindow(alerts.data, month, zone, "alerts") : undefined;
  const choices = enabled && options.isSuccess && options.data.timezone === zone ? options.data : undefined;
  const loading = locating || manual.isPending || alerts.isPending;
  const grouped = groupItemsByDate([...entries ?? [], ...episodes ?? []].filter(row => matches(row, filters)));
  const rows = selected ? grouped[selected] ?? [] : [];
  const linked = !visit && episode !== null && event === "alerts" && validDay(date) && date === selected
    ? episodeOn(rows, date, episode) : undefined;
  const opened = visit?.opened ?? linked?.item_id ?? manualId ?? undefined;
  const row = rows.find(item => item.item_id === opened);
  const verified = row?.item_type === "entry" && record?.revision === row.revision && record.item_id === row.item_id
    ? record : undefined;
  const busy = loading || gardens.isPending || nodes.isPending || (!!manualId && detail.isPending);
  const confirmed = (verified && !detail.isFetching && !manual.isFetching) || (linked && !alerts.isFetching);
  useArrival(!back && !busy && connected && confirmed ? opened : undefined);

  // Persist only navigation choices, never a draft or the full detail.
  function choose(next: Visit) {
    setVisit(next);
    remember(storage, next);
  }
  useEffect(() => {
    if (!visit && selected && confirmed) remember(storage, { day: selected, filters, opened });
  }, [storage, visit, selected, filters, opened, confirmed]);
  function select(day: string) {
    choose({ day, filters });
    setReceipt(undefined);
  }
  const edit = useJournalEditor(answer => {
    if (!answer) return;
    setReceipt(answer);
    choose({ day: answer.item ? hubDay(answer.item, zone) ?? selected : selected, filters, opened: answer.item?.item_id });
  });
  function retry() {
    void state.refetch();
    if (manualId) void detail.refetch();
    if (enabled) {
      void manual.refetch();
      void alerts.refetch();
      void options.refetch();
    }
  }
  const unavailable = !visit && entry !== null && !!entries && !detail.isFetching &&
    detail.error instanceof ApiClientError && detail.error.status === 404;
  const retryAction = <Button variant="ghost" onClick={retry}>Retry</Button>;
  const ready = connected && state.isSuccess && !!today && !!selected;
  return (
    <div className="jn-workspace jn-journal" aria-busy={connected && busy}>
      <header className="jn-bar">
        <div className="jn-title"><h1 id="page-title" tabIndex={-1} className="jn-title__h">Journal</h1></div>
        <Button variant="primary" icon={<Plus aria-hidden="true" />} disabled={!ready}
          aria-haspopup="dialog" onClick={() => selected && edit({ date: selected })}>Add entry</Button>
      </header>
      {!ready ? (connection === "connecting" || (connected && state.isPending)
        ? <StateNotice kind="loading" title="Loading journal…" />
        : <StateNotice kind="unavailable" title={connected ? "Journal unavailable" : "Hub disconnected"}
            action={connected && retryAction}>Reconnect to see your journal.</StateNotice>) : (
        <>
          <JournalFilters topology={topology} filters={filters} options={choices} open={filtersOpen} setOpen={setFiltersOpen}
            change={next => choose({ day: selected, filters: next })} />
          {!visit && entry !== null && !manualId && <StateNotice kind="info" title="Invalid entry link" />}
          {unavailable && <StateNotice kind="info" title="Entry unavailable" />}
          {!visit && entry && !unavailable && detail.isError &&
            <StateNotice kind="error" title="Could not load entry" action={retryAction} />}
          {!visit && episode !== null && episodes && !alerts.isFetching && !linked &&
            <StateNotice kind="info" title="Episode unavailable">No matching episode on the requested hub day.</StateNotice>}
          {receipt && <div className="jn-bar" role="status">
            <span>{receipt.message}{receipt.item && !matches(receipt.item, filters) && " Hidden by your filters."}</span>
            <Button variant="ghost" onClick={() => setReceipt(undefined)}>Dismiss</Button>
          </div>}
          {enabled && !manual.isPending && !entries &&
            <StateNotice kind="error" title="Manual entries unavailable" action={retryAction} />}
          {enabled && !alerts.isPending && !episodes &&
            <StateNotice kind="info" title="Alert history unavailable" action={retryAction}>
              {entries && "Manual entries are still available. Choose Manual to see them on their own."}
            </StateNotice>}
          {enabled && !options.isPending && (!choices || choices.sources.alerts === "unavailable") &&
            <StateNotice kind="partial" title="Some filter options are unavailable" action={retryAction} />}
          <div className="jn-columns">
            <JournalCalendar {...{ selected, select, today, grouped, loading, zone }} />
            <JournalDayPanel {...{ selected, select, rows }}
              message={loading ? "Loading " + monthLabel(month) + "…" : emptyMessage(state.data, selected, filters, entries, episodes)}
              actions={{
                Link, topology, opened, open: id => choose({ day: selected, filters, opened: id }),
                edit: item => edit({ date: selected, item }), detail: verified,
                detailLoading: detail.isFetching, detailError: detail.isError, retry,
              }} />
          </div>
          <details className="jn-help">
            <summary>Journal guide</summary>
            <p>Dots mark manual entries, diamonds mark expectations and triangles mark alert episodes. A plus means more entries.</p>
            <p>Dates follow the hub in {zone}. Use the arrow keys to move between days.</p>
          </details>
        </>
      )}
    </div>
  );
}
