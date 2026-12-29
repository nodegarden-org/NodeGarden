import {
  ArrowUpRight, ChartNoAxesCombined, CheckCircle2, ChevronLeft, ChevronRight, Droplets, FlaskConical, TriangleAlert,
} from "lucide-react";
import type { ComponentType, ReactNode } from "react";
import type { JournalContextEntity, JournalItem, JournalItemDetail } from "../../api/journal";
import { IconButton } from "../../design-system/primitives/Button";
import { alertClosureLabel, alertSeverityLabel, alertThresholdLabel } from "../alerts/alertEpisodePresentation";
import { JournalIcon } from "./JournalIcons";
import { closedInterval, contextTarget, lastTriggerLabel, measurementTarget, type Topology } from "./journalLinks";
import { TYPE_FILTER_OPTIONS } from "./journalOptions";
import { addDays, itemPresentation, longDate, parseDate, shortTime, ymd } from "./journalUtils";

type LinkProps = { to: string; className: string; children: ReactNode };
function Anchor({ to, ...props }: LinkProps) {
  return <a href={to} {...props} />;
}

// The static journal supplies only verified local links. Editor, router and
// retry capabilities belong to the installation workspace.
type Actions = {
  opened?: string;
  open: (id?: string) => void;
  detail?: JournalItemDetail;
} & ({
  local: {
    target?: string;
    context: (entity: JournalContextEntity, garden: JournalContextEntity | null) => string | undefined;
  };
} | {
  local?: never;
  topology: Topology;
  Link: ComponentType<LinkProps>;
  edit: (detail: JournalItemDetail) => void;
  detailLoading: boolean;
  detailError: boolean;
  retry: () => void;
});

function destination(actions: Actions, entity: JournalContextEntity, garden: JournalContextEntity | null) {
  return actions.local
    ? { label: entity.snapshot_name || entity.entity_id, href: actions.local.context(entity, garden) }
    : contextTarget(actions.topology, entity, garden);
}

function EntryFacts({ item, actions }: { item: JournalItem; actions: Actions }) {
  // Only the selected row may use the detail response. Never present a list
  // preview as the full note, even on a conflicting revision or failed read.
  const detail = item.item_type === "entry" && item.item_id === actions.detail?.item_id &&
    item.revision === actions.detail.revision && (actions.local || !actions.detailError) ? actions.detail : undefined;
  const Link = actions.local ? Anchor : actions.Link;
  const target = actions.local ? actions.local.target : item.item_type === "alert" && measurementTarget(item, actions.topology);
  const { time, context } = item;
  const episode = item.item_type === "alert" && item.alert_episode;
  const interval = item.item_type === "alert" && closedInterval(item);
  const recovered = episode && episode.lifecycle_status === "resolved" && episode.closure_reason === "measurement_recovered";
  const start = time.precision === "datetime" && shortTime(time.effective_at);
  const unit = actions.local && episode && episode.binding?.unit;
  const threshold = episode && (!target || unit) && alertThresholdLabel(episode.threshold_context, unit || null);
  return <>
    <div className="jn-evidence" aria-busy={item.item_type === "entry" && !actions.local && actions.detailLoading}>
      {item.item_type === "entry" && !detail && !actions.local && (actions.detailLoading
        ? <p role="status">Loading full entry…</p>
        : <p role="status">Could not verify this entry. <button type="button" className="jn-sectionaction" onClick={actions.retry}>Retry</button></p>)}
      {detail?.body && <p className="jn-note">{detail.body}</p>}
      {episode && <p className="jn-state" data-recovered={recovered || undefined}>
        {recovered && <CheckCircle2 aria-hidden="true" />}
        {episode.lifecycle_status === "open" ? "Ongoing" : alertClosureLabel(episode.closure_reason)}
      </p>}
      <div className="jn-nc">
        <dl className="jn-nc__rows">
          <div><dt>Date</dt><dd>{longDate(time.effective_date)}</dd></div>
          {start && <div><dt>{episode ? "Started" : "Time"}</dt><dd>{start}</dd></div>}
          {item.item_type === "alert" && <div><dt>Last trigger</dt><dd>{lastTriggerLabel(item)}</dd></div>}
          {interval && <>
            <div><dt>{recovered ? "Recovered" : "Closed"}</dt>
              <dd>{interval.end.slice(0, 10) !== time.effective_date && longDate(interval.end.slice(0, 10)) + " · "}{shortTime(interval.end)}</dd>
            </div>
            <div><dt>Duration</dt><dd>{interval.duration}</dd></div>
          </>}
          {start && <div><dt>Time zone</dt><dd>{time.timezone}</dd></div>}
          {(["garden", "system", "node"] as const).map(key => {
            const entity = context[key];
            if (!entity) return null;
            const { label, href } = destination(actions, entity, context.garden);
            return <div key={key}>
              <dt>{key[0].toUpperCase() + key.slice(1)}</dt>
              <dd>{href ? <Link className="jn-link" data-return-id={item.item_id + ":" + key} to={href}>
                {label}<ChevronRight aria-hidden="true" /></Link> : label}</dd>
            </div>;
          })}
          {episode && episode.rule_name && <div><dt>Rule</dt><dd>{episode.rule_name}</dd></div>}
          {episode && unit && <div><dt>Value at last trigger</dt><dd>{episode.trigger_value} {unit}</dd></div>}
          {episode && !unit && !target && Number.isFinite(episode.trigger_value) && <div><dt>Last value</dt><dd>{episode.trigger_value}</dd></div>}
          {threshold && <div><dt>Rule at trigger</dt><dd>{threshold}</dd></div>}
        </dl>
        {target ? <Link className="jn-link jn-measure" data-return-id={item.item_id + ":measurement"} to={target}>
          <ChartNoAxesCombined aria-hidden="true" />{episode ? "View measurement evidence" : "View measurement history"}<ArrowUpRight aria-hidden="true" />
        </Link> : episode && <span className="ngds-helper">Historical measurement evidence unavailable.</span>}
      </div>
    </div>
    {!actions.local && detail?.allowed_actions.includes("edit") && item.allowed_actions.includes("edit") &&
      <div className="jn-edit"><button className="jn-sectionaction" type="button"
        aria-haspopup="dialog" onClick={() => actions.edit(detail)}>Edit</button></div>}
  </>;
}

function Entry({ item, actions }: { item: JournalItem; actions: Actions }) {
  const { node, system, garden } = item.context;
  const where = node ?? system ?? garden;
  const episode = item.item_type === "alert" ? item.alert_episode : null;
  const place = where ? destination(actions, where, garden).label : episode ? "Location unavailable" : "Global journal";
  const { label, icon } = itemPresentation(item);
  const time = shortTime(item.time.effective_at);
  const end = episode?.lifecycle_status === "resolved" && item.time.end_at;
  const recovered = episode?.lifecycle_status === "resolved" && episode.closure_reason === "measurement_recovered";
  const open = actions.opened === item.item_id;
  return (
    <li data-item={item.item_id}>
      <details open={open}>
        <summary onClick={event => {
          event.preventDefault();
          actions.open(open ? undefined : item.item_id);
        }}>
          <span className="jn-line">
            <span className="jn-icon" data-kind={icon} aria-hidden="true">
              {episode ? <TriangleAlert /> : item.subtype === "nutrient_change" ? <FlaskConical /> :
                item.subtype === "care" ? <Droplets /> : <JournalIcon name={icon} />}
            </span>
            <span className="jn-category">
              {episode ? label + " · " + alertSeverityLabel(episode.severity) + " · Read only" : TYPE_FILTER_OPTIONS.find(([v]) => v === item.subtype)?.[1]}
              {!where && " · " + place}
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
        {open && <EntryFacts item={item} actions={actions} />}
      </details>
    </li>
  );
}

export function JournalDayPanel({ selected, select, rows, message, actions }: {
  selected: string; select: (date: string) => void; actions: Actions; rows: readonly JournalItem[]; message: string;
}) {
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
