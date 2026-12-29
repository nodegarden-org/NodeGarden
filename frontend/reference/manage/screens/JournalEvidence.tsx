import { useEffect, useRef } from "react";
import type { JournalAlertItem } from "../../../src/api/journal";
import { alertClosureLabel, alertSeverityLabel, alertThresholdLabel } from "../../../src/features/alerts/alertEpisodePresentation";
import { longDate, shortTime } from "../../../src/features/journal/journalUtils";

export function EpisodePanel({ item, name, unit }: { item: JournalAlertItem; name: string; unit: string | null }) {
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    // The standard board focuses Close on arrival. Start at the historical
    // evidence above it so the current reading cannot stand in for the event.
    panel.current?.focus({ preventScroll: true });
    panel.current?.scrollIntoView({ block: "nearest" });
  }, [item.item_id]);
  const { time, alert_episode: episode } = item;
  const last = new Intl.DateTimeFormat("en-GB", {
    timeZone: time.timezone, day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  }).format(new Date(episode.last_triggered_at));
  const threshold = alertThresholdLabel(episode.threshold_context, unit);
  return <>
    <section tabIndex={-1} ref={panel} className="jn-history jn-surface ref-nc" aria-label="Journal measurement evidence">
      <span className="jn-muted">Journal · {alertSeverityLabel(episode.severity)} · {time.timezone}</span>
      <h2>{episode.rule_name ?? item.title}</h2>
      <dl className="ref-nc__rows">
        <div><dt>Started</dt><dd>{longDate(time.effective_date)} · {shortTime(time.effective_at)}</dd></div>
        <div><dt>Last trigger</dt><dd>{last}</dd></div>
        <div><dt>{name} at last trigger</dt><dd>{episode.trigger_value}{unit && " " + unit}</dd></div>
        {threshold && <div><dt>Rule at trigger</dt><dd>{threshold}</dd></div>}
        <div><dt>Episode</dt><dd>{episode.lifecycle_status === "open" ? "Ongoing" : alertClosureLabel(episode.closure_reason)}</dd></div>
      </dl>
      <p className="jn-muted">The episode retains its last trigger value. No signal history for this episode.</p>
    </section>
    <h2 className="jn-current">Current channel</h2>
  </>;
}
