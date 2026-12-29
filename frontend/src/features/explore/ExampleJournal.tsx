import { useEffect } from "react";
import type { JournalContextEntity, JournalItem } from "../../api/journal";
import { revealAction, shellBounds } from "../../design-system/layout/clearance";
import { JournalCalendar } from "../journal/JournalCalendar";
import { JournalDayPanel } from "../journal/JournalDayPanel";
import { JournalFilters } from "../journal/JournalFilters";
import { validDay } from "../journal/journalLinks";
import { EVENT_FILTER_OPTIONS, TYPE_FILTER_OPTIONS } from "../journal/journalOptions";
import { calendarDateInTimeZone, groupItemsByDate, monthKeyFromDate } from "../journal/journalUtils";
import { matches, scopes, type Filters } from "../journal/journalWindow";
import "../journal/Journal.css";
import { exampleHistory, exampleTime, exampleZone, gardens, nodes, systems } from "./exampleBook";
import type { ExamplePage } from "./exampleNavigation";

const today = calendarDateInTimeZone(new Date(exampleTime).toISOString(), exampleZone)!;

function choices(items: JournalItem[], key: typeof scopes[number]) {
  const unique = new Map<string, JournalContextEntity>();
  for (const item of items) {
    const entity = item.context[key];
    if (entity) unique.set(entity.entity_id, entity);
  }
  return [...unique.values()];
}

function context(entity: JournalContextEntity, garden: JournalContextEntity | null) {
  const { entity_id: id, entity_type: kind } = entity;
  if (entity.availability !== "available") return;
  if (kind === "garden" && !gardens.some(g => g.id === id)) return;
  if (kind === "system" && !systems.some(s => s.id === id && s.garden === garden?.entity_id)) return;
  if (kind === "node" && (entity.registration_id !== "example-" + id ||
    !nodes.some(n => n.id === id && n.garden === garden?.entity_id))) return;
  return "#/" + kind + "s/" + id;
}

// The two care entries link to their system and its full example day.
// An episode instead opens its recorded channel, retaining the trigger.
function measurement(item: JournalItem) {
  const { garden, system, node } = item.context;
  const systemHref = system && context(system, garden);
  if (!system || !systemHref) return;
  if (item.item_type === "alert") {
    const href = node && context(node, garden);
    const id = item.alert_episode.measurement_id;
    if (href && id) return href + "?focus=" + id + "&period=24h&episode=" + item.item_id;
    return;
  }
  const id = item.subtype === "care" ? "soil-moisture" : item.subtype === "nutrient_change" ? "nft-ec" : null;
  const channel = nodes.filter(n => n.system === system.entity_id).flatMap(n => n.channels).find(c => c.id === id);
  if (channel?.reading.status === "current" && channel.history?.points.some(point => point.v != null)) {
    return systemHref + "?focus=" + channel.id + "&period=24h";
  }
}

export function ExampleJournal({ page }: { page: Extract<ExamplePage, { kind: "journal" }> }) {
  const items = exampleHistory();
  const { query } = page;
  const date = query.get("date");
  const selected = validDay(date) && date >= "1001" && date < "9999" ? date : today;
  const options = { gardens: choices(items, "garden"), systems: choices(items, "system"), nodes: choices(items, "node") };
  const filters: Filters = {
    eventType: EVENT_FILTER_OPTIONS.find(([key]) => key === query.get("event"))?.[0] ?? "all",
    subtype: TYPE_FILTER_OPTIONS.find(([key]) => key === query.get("subtype"))?.[0] ?? "all",
  };
  for (const key of scopes) filters[key] = options[`${key}s`].find(o => o.entity_id === query.get(key));
  const expanded = query.get("filters") === "1";
  const grouped = groupItemsByDate(items.filter(item => matches(item, filters)));
  const rows = grouped[selected] ?? [];
  const opened = items.find(item => item.item_id === page.item && rows.includes(item));
  const message = monthKeyFromDate(selected) !== monthKeyFromDate(today) ? "Nothing recorded this month."
    : !Object.keys(grouped).length ? "Nothing matches these filters this month."
    : selected > today ? "No expectations for this day." : "No entries for this day.";

  // Keep navigation entirely in this document. Reopening from the dock
  // starts a fresh global view, Back and Reload retain the exact selection.
  function visit(day: string, next: Filters, item?: string, open = expanded) {
    const params = new URLSearchParams();
    if (day !== today) params.set("date", day);
    if (next.eventType !== "all") params.set("event", next.eventType);
    if (next.subtype !== "all") params.set("subtype", next.subtype);
    for (const key of scopes) if (next[key]) params.set(key, next[key].entity_id);
    if (open) params.set("filters", "1");
    if (item) params.set("item", item);
    const hash = "#/journal" + (params.size ? "?" + params : "");
    if (window.location.hash === hash) return;
    if (item && item !== page.item) window.location.assign(hash);
    else window.location.replace(hash);
  }
  const select = (day: string) => visit(day, filters);

  useEffect(() => {
    if (!opened || document.activeElement?.closest(".jn-evidence")) return;
    const card = document.querySelector<HTMLElement>(".jn-day details[open]");
    const summary = card?.querySelector("summary");
    if (!card || !summary) return;
    const { top, bottom } = shellBounds(summary);
    summary.focus({ preventScroll: true });
    return revealAction(card.offsetHeight <= bottom - top ? card : summary, summary);
  }, [opened]);

  return (
    <div className="jn-workspace jn-journal">
      <header className="jn-bar">
        <div className="jn-title"><h1 id="page-title" tabIndex={-1} className="jn-title__h">Journal</h1></div>
        <span className="jn-muted">Demo · Read only</span>
      </header>
      <JournalFilters {...{ filters, options }} open={expanded} setOpen={open => visit(selected, filters, opened?.item_id, open)}
        change={next => visit(selected, next)} />
      <div className="jn-columns">
        <JournalCalendar {...{ selected, select, today, grouped }} loading={false} zone={exampleZone} example />
        <JournalDayPanel {...{ selected, select, rows, message }} actions={{
          opened: opened?.item_id, open: id => visit(selected, filters, id),
          detail: opened?.item_type === "entry" ? opened : undefined,
          local: { context, target: opened && measurement(opened) },
        }} />
      </div>
      <details className="jn-help">
        <summary>Journal guide</summary>
        <p>Dots mark manual entries, diamonds mark expectations and triangles mark alert episodes. A plus means more entries.</p>
        <p>Dates follow the example day in {exampleZone}. Use the arrow keys to move between days.</p>
      </details>
    </div>
  );
}
