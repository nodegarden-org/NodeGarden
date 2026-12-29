import type { JournalAlertItem } from "../../api/journal";
import { contextTarget, measurementTarget, validDay, type Topology } from "../journal/journalLinks";
import { calendarDateInTimeZone } from "../journal/journalUtils";

// Pass topology only for current, verified Hub reads. The destination still
// rechecks the physical channel and the retained trigger via episodeEvidence.
export function attentionTargets(item: JournalAlertItem, topology?: Topology) {
  const { alert_episode: episode, context, time } = item;
  const id = episode.alert_event_id;
  const date = time.effective_date;
  const anchor = id && item.item_id === "alert:" + id && validDay(date)
    && calendarDateInTimeZone(episode.triggered_at, time.timezone) === date
    && time.effective_at && Date.parse(time.effective_at) === Date.parse(episode.triggered_at);
  const history = anchor
    ? "/journal?" + new URLSearchParams({ event: "alerts", date, episode: id })
    : "/journal?event=alerts";
  const measurement = anchor && topology ? measurementTarget(item, topology) : undefined;
  const node = topology && context.node ? contextTarget(topology, context.node).href : undefined;
  return { history, measurement, node };
}
