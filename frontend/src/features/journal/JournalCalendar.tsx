import { useRef, type KeyboardEvent } from "react";
import { ChevronLeft, ChevronRight, TriangleAlert } from "lucide-react";
import { Button, IconButton } from "../../design-system/primitives/Button";
import type { JournalItem } from "../../api/journal";
import { WEEKDAYS } from "./journalOptions";
import {
  addDays, calendarDays, itemPresentation, longDate, monthKeyFromDate, monthLabel, parseDate, ymd,
} from "./journalUtils";
import { moveMonth } from "./journalWindow";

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

export function JournalCalendar({ selected, select, today, zone, grouped, loading, example }: Navigation & {
  example?: boolean;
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
        <span className="jn-muted">{example ? "Example" : "Hub"} · {zone}</span>
        <Button variant="ghost" onClick={() => select(today)}>{example ? "Example day" : "Today"}</Button>
      </div>
    </section>
  );
}
