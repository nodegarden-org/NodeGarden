import { useEffect, useRef } from "react";
import type { JournalAlertItem } from "../../api/journal";
import type { MeasurementHistory } from "../../design-system/product/types";
import { alertClosureLabel, alertSeverityLabel, alertThresholdLabel } from "../alerts/alertEpisodePresentation";
import { lastTriggerLabel } from "./journalLinks";
import { contextText, longDate, shortTime } from "./journalUtils";
import "./Journal.css";

export function EpisodePanel({ item, name, unit, history }: {
  item: JournalAlertItem; name: string; unit: string; history?: MeasurementHistory;
}) {
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    // The board focuses Close on arrival. Reveal the historical evidence
    // first so the live reading cannot stand in for the trigger.
    panel.current?.focus({ preventScroll: true });
    panel.current?.scrollIntoView({ block: "nearest" });
  }, [item.item_id]);
  const { time, alert_episode: episode } = item;
  const threshold = alertThresholdLabel(episode.threshold_context, unit);
  const end = time.end_at;
  const value = end && history?.points.find(point => point.t === Date.parse(end))?.v;
  const repeated = Date.parse(episode.triggered_at) !== Date.parse(episode.last_triggered_at);
  return <>
    <section tabIndex={-1} ref={panel} className="jn-history jn-surface jn-nc" aria-label="Journal measurement evidence">
      <span className="jn-muted">Journal · {alertSeverityLabel(episode.severity)} · {time.timezone}</span>
      <h2>{episode.rule_name ?? item.title}</h2>
      <dl className="jn-nc__rows">
        <div><dt>Started</dt><dd>{longDate(time.effective_date)} · {shortTime(time.effective_at)}</dd></div>
        {repeated && Number.isFinite(episode.opening_value) &&
          <div><dt>{name} at first trigger</dt><dd>{episode.opening_value} {unit}</dd></div>}
        <div><dt>Last trigger</dt><dd>{lastTriggerLabel(item)}</dd></div>
        <div><dt>{name} at last trigger</dt><dd>{episode.trigger_value} {unit}</dd></div>
        {threshold && <div><dt>Rule at trigger</dt><dd>{threshold}</dd></div>}
        <div><dt>Episode</dt><dd>{episode.lifecycle_status === "open" ? "Ongoing" : alertClosureLabel(episode.closure_reason)}</dd></div>
        {history && end && <div>
          <dt>{episode.closure_reason === "measurement_recovered" ? "Recovered" : "Closed"}</dt>
          <dd>{shortTime(end)}{value != null && " · " + value + " " + unit}</dd>
        </div>}
      </dl>
      <p className="jn-muted">{history ? contextText(item)
        : "The episode retains its last trigger value. No signal history for this episode."}</p>
    </section>
    <h2 className="jn-current">Current channel</h2>
  </>;
}
