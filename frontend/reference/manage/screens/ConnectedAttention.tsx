import { useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  BookOpen, ChartNoAxesCombined, ChevronDown, ChevronRight, CircleCheck, CircleSlash, Cpu, History, Radio, Settings, X,
} from "lucide-react";
import { AssessmentIcon, ButtonLink, IconButton, StateNotice } from "../../../src/design-system";
import { assessmentStyle } from "../../../src/design-system/product/presentation";
import { alertSeverityLabel, alertThresholdLabel } from "../../../src/features/alerts/alertEpisodePresentation";
import { AttentionContext } from "../../daily/useAttentionPanel";
import { objectHref } from "../../daily/world";
import { nodeRouteId } from "../../first/fixtures/installWorld";
import { MeasurementIcon } from "../../first/screens/pieces";
import type { attentionView } from "../attentionHub";
import { hubDay } from "../journalHub";
import { CLOSED_LIMIT, WINDOW_DAYS, closureLabel } from "../model/attention";
import { GlobalRules } from "./GlobalRules";
import "./journal.css";
import "./attention.css";

declare const __ATTENTION_RULE_FIXTURES__: boolean;
type View = ReturnType<typeof attentionView>;
type Row = View["active"][number];

// Use the Hub day, even across midnight in a different browser time zone.
function stamp(instant: string, zone: View["zone"], format: "short" | "day" | "full" = "full") {
  const date = new Date(instant);
  const day = date.toLocaleDateString("en-GB", { timeZone: zone, day: "numeric", month: "short" });
  const time = date.toLocaleTimeString("en-GB", { timeZone: zone, hour: "2-digit", minute: "2-digit" });
  const today = date.toLocaleDateString("sv-SE", { timeZone: zone }) === hubDay(zone);
  return <time dateTime={instant}>{format === "day" ? day : format === "short" && today ? time : day + " · " + time}</time>;
}

type Selection = { selected: string | null; select: (id: string | null) => void };

// One button owns the whole Journal row. Navigation and further disclosures
// live in its sibling so activating an action never toggles the row.
function Entry({ id, icon, title, meta, status, children, selection }: {
  id: string; icon: ReactNode; title: string; meta: ReactNode; status: ReactNode;
  children: ReactNode; selection: Selection;
}) {
  const expanded = selection.selected === id;
  const region = useId();
  const button = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const el = button.current;
    const panel = el?.closest<HTMLElement>(".ref-attention");
    if (!expanded || !el || !panel) return;
    // Folding an earlier row can move this button outside the scrollport.
    // Adjust only the panel, never the underlying page.
    const bounds = panel.getBoundingClientRect();
    const row = el.getBoundingClientRect();
    if (row.top < bounds.top || row.bottom > bounds.bottom) {
      panel.scrollTop += (row.top - bounds.top) * panel.offsetWidth / bounds.width;
    }
  }, [expanded]);
  return <>
    <button type="button" className="jn-line ap-entry" ref={button} aria-expanded={expanded}
      aria-controls={expanded ? region : undefined} onClick={() => selection.select(expanded ? null : id)}>
      <span className="jn-icon" aria-hidden="true">{icon}</span>
      <span className="jn-caption">
        <strong>{title}</strong>
        {!expanded && <span className="jn-muted">{meta}</span>}
        <span className="ap-state">{status}</span>
      </span>
      <ChevronRight aria-hidden className="jn-more" />
    </button>
    {expanded && <div className="ap-focus ref-nc" id={region}>{children}</div>}
  </>;
}

function Destination({ href, measurement }: { href: string; measurement?: string }) {
  const controls = useContext(AttentionContext)!;
  return <ButtonLink href={href} className="ap-destination" onClick={() => controls.onEvidence(href)}>
    {measurement ? <ChartNoAxesCombined aria-hidden /> : <Cpu aria-hidden />}
    {measurement ? "View measurement" : "View node"}
  </ButtonLink>;
}

function Trigger({ row }: { row: Row }) {
  const { event, unit, measurement, kind } = row;
  const threshold = event.threshold_context;
  const condition = alertThresholdLabel(threshold, unit ?? null);
  const value = Number.isFinite(event.trigger_value) ? event.trigger_value : null;
  if (value === null && !condition) return null;
  const lower = threshold?.operator === "lt";
  const upper = threshold?.operator === "gt";
  return <div className="ap-trigger">
    {measurement && kind && <h4><MeasurementIcon id={kind} />{measurement}</h4>}
    {value !== null && <>
      <p className="jn-muted">Reading at last trigger</p>
      <p className="ap-value"><strong>{value}</strong>{unit && " " + unit}</p>
    </>}
    {condition && <dl className="ref-nc__rows">
      <div>
        <dt>{lower ? "Lower limit" : upper ? "Upper limit" : "Rule at trigger"}</dt>
        <dd>{lower || upper ? [threshold.threshold_value, unit].filter(v => v != null && v !== "").join(" ") : condition}</dd>
      </div>
    </dl>}
  </div>;
}

function Episode({ row, view, selection }: { row: Row; view: View; selection: Selection }) {
  const { event: e, href, history, measurement, context, unit } = row;
  const { onClose } = useContext(AttentionContext)!;
  const closed = e.lifecycle_status === "resolved";
  const recovered = closed && e.closure_reason === "measurement_recovered";
  const lastKnown = !view.current && !closed;
  const state = e.severity === "critical" ? "critical" : e.severity === "warning" || e.severity === "error"
    ? "attention" : "not_assessed";
  const tone = recovered ? "ok" : closed || lastKnown ? "not_assessed" : state;
  const severity = e.severity === "warning" ? "Attention" : alertSeverityLabel(e.severity);
  const at = (instant: string) => stamp(instant, view.zone);
  const expanded = selection.selected === e.alert_event_id;
  const status = closed ? <>
    {closureLabel(e.closure_reason)}{!expanded && e.resolved_at && <> · {stamp(e.resolved_at, view.zone, "day")}</>}
  </> : <>
    {severity}
    {!expanded && Number.isFinite(e.trigger_value) && <> · {e.trigger_value}{unit && " " + unit} at trigger</>}
  </>;
  const icon = closed ? recovered ? <CircleCheck /> : <CircleSlash /> : lastKnown ? <History /> : <AssessmentIcon state={state} />;
  return <li data-episode={e.alert_event_id} style={assessmentStyle(tone)}
    data-status={closed ? "closed" : lastKnown ? "last_known" : "active"}
    data-closure={recovered ? "recovered" : e.closure_reason ?? undefined}>
    <Entry selection={selection} id={e.alert_event_id} icon={icon} title={e.title} status={status}
      meta={<>{context.at(-1)}{row.removed && " (removed)"}{!closed && <> · {stamp(e.triggered_at, view.zone, lastKnown ? "full" : "short")}</>}</>}>
      <Trigger row={row} />
      <dl className="ref-nc__rows">
        <div><dt>{closed || lastKnown ? "Started" : "Since"}</dt><dd>{at(e.triggered_at)}</dd></div>
        {e.resolved_at && <div><dt>{recovered ? "Recovered" : "Closed"}</dt><dd>{at(e.resolved_at)}</dd></div>}
        <div><dt>Location</dt><dd>{context.map((name, i) =>
          <div key={i}>{name}{row.removed && i === context.length - 1 && " (removed)"}</div>)}</dd></div>
      </dl>
      {!measurement && <p className="ngds-helper">Original measurement unavailable.</p>}
      {href && <Destination href={href} measurement={measurement} />}
      <details className="ap-tech">
        <summary>Technical information<ChevronDown aria-hidden /></summary>
        <dl className="ref-nc__rows">
          <div><dt>Last trigger</dt><dd>{at(e.last_triggered_at)}</dd></div>
          <div><dt>Time zone</dt><dd>{view.zone}</dd></div>
          {closed && <div><dt>Severity</dt><dd>{alertSeverityLabel(e.severity)}</dd></div>}
          {e.rule_name && e.rule_name !== e.title && <div><dt>Rule</dt><dd>{e.rule_name}</dd></div>}
          <div><dt>Signal</dt><dd>{e.measurement_id ?? "Unknown"}</dd></div>
        </dl>
        {history && <a className="ap-link" href={history} onClick={onClose}>Episode in Journal<ChevronRight aria-hidden /></a>}
      </details>
    </Entry>
  </li>;
}

function Contents({ view, onRules }: { view: View; onRules?: () => void }) {
  const { onClose, headingRef } = useContext(AttentionContext)!;
  const [selected, select] = useState<string | null>(null);
  const selection = { selected, select };
  const { active, closed, online, current, monitoring, activeComplete, closedComplete, recentCount, clear } = view;
  const history = (active[0] ?? closed[0])?.history ?? "#/journal?scenario=attention&event=alerts";
  const episode = (row: Row) => <Episode key={row.event.alert_event_id} row={row} view={view} selection={selection} />;
  return <>
    <div className="ngds-attention__head">
      <h2 id="attention-panel-title" ref={headingRef} tabIndex={-1} className="ngds-attention__heading">Attention</h2>
      <IconButton label="Close attention" onClick={onClose}><X /></IconButton>
    </div>
    {!online && <StateNotice kind="unavailable" title="Hub unavailable" live={false}>
      {active.length || closed.length ? "Showing the last known record. Current alerts are unknown."
        : "Current alerts are unknown. No retained episodes are available."}
    </StateNotice>}
    {online && !current && <p className="ap-notice">The original installation changed. Open episodes are last known only.</p>}
    {online && activeComplete && current && view.summary.state === "unknown" &&
      <p className="ap-notice">Current assessment unavailable.</p>}
    {!activeComplete && (online || active.length > 0) && <p className="ap-notice" role="status">
      {active.length ? "Partial active list. More episodes may exist." : "Active episodes unavailable."}
    </p>}
    {clear && <div className="ap-empty">
      <span aria-hidden="true"><CircleCheck /></span>
      <h3>No active alerts</h3>
      <p className="jn-muted">Based on your configured alert rules.</p>
    </div>}
    {active.length > 0 && <div className="ap-header">
      <h3>{current ? "Active" : "Last known, unresolved"}</h3>
      {activeComplete && <span>{active.length} {active.length === 1 ? "alert" : "alerts"}</span>}
    </div>}
    {(!!active.length || monitoring) && <ul className="ap-list">
      {active.map(episode)}
      {monitoring && <li className="ap-monitoring" style={assessmentStyle("attention")}>
        <Entry id="monitoring" icon={<Radio />} title={monitoring.message} selection={selection}
          meta={monitoring.garden_name} status="Monitoring">
          <p className="jn-muted">{monitoring.garden_name} · Hub assessment</p>
          <Destination href={objectHref("nodes", nodeRouteId(monitoring.node_id))} />
        </Entry>
      </li>}
    </ul>}
    {!closedComplete && (online || recentCount > 0) && <p className="ap-notice" role="status">
      {recentCount ? "Partial results. Newer closures may be missing." : "Closure history unavailable."}
    </p>}
    <details className="ap-recent" open={clear}>
      <summary>
        {!clear && <History aria-hidden />}
        <span>Recently closed</span>
        <span className="ap-window">{closedComplete && recentCount > CLOSED_LIMIT && <>{CLOSED_LIMIT} of {recentCount} · </>}
          {clear && "Last "}{WINDOW_DAYS} days</span>
        <ChevronDown aria-hidden />
      </summary>
      {closed.length ? <ul className="ap-list">{closed.map(episode)}</ul> :
        <p className="jn-muted">{!closedComplete ? "No closure records available." :
          online ? "No episodes closed in this window." : "No recent closures at last contact."}</p>}
    </details>
    <footer className="ap-footer">
      <a className="ap-link" href={history} onClick={onClose}>
        <BookOpen aria-hidden />Alert history<ChevronRight aria-hidden />
      </a>
      <details className="ap-settings">
        <summary><Settings aria-hidden />Alert settings<ChevronDown aria-hidden /></summary>
        {online && view.mode !== "services"
          ? <a className="ap-link" href="#/settings/notifications" onClick={onClose}>Delivery settings<ChevronRight aria-hidden /></a>
          : <p className="ngds-helper">Delivery settings unavailable</p>}
        {onRules ? <button className="ap-link" type="button" aria-haspopup="dialog" onClick={onRules}>
          Global rules<ChevronRight aria-hidden />
        </button> : <p className="ngds-helper">Global rules unavailable</p>}
        <details className="ap-tech">
          <summary>Technical information<ChevronDown aria-hidden /></summary>
          <p>{activeComplete ? current ? "Active list complete" : "Active list complete at last contact" : "Active list incomplete"}</p>
          <p>Up to {CLOSED_LIMIT} newest closures in {WINDOW_DAYS} days · {closedComplete
            ? online ? "Query complete" : "Query complete at last contact" : "Query incomplete"}</p>
          <p>Hub time · {view.zone}</p>
        </details>
      </details>
    </footer>
  </>;
}

/** Keep the P2 DS-L05 layout. Only the connected journey has cursor coverage,
 * a separate Monitoring source, the full closure vocabulary and destinations. */
export function ConnectedAttention({ view }: { view: View }) {
  const controls = useContext(AttentionContext)!;
  const [rules, setRules] = useState(false);
  const dismiss = useCallback(() => setRules(false), []);
  const { open, onClose, bellRef } = controls;
  const panel = useRef<HTMLElement>(null);
  // Account for the reference strip and for CSS zoom when converting
  // viewport coordinates back to local CSS pixels.
  useLayoutEffect(() => {
    const el = panel.current;
    if (!open || !el) return;
    el.scrollTop = 0;
    const dock = el.closest(".ngds-shell")?.querySelector(".ngds-dock");
    const fit = () => {
      const rect = el.getBoundingClientRect();
      const scale = rect.width / el.offsetWidth || 1;
      const narrow = window.matchMedia("(max-width: 849.98px)").matches;
      const bottom = narrow && dock ? dock.getBoundingClientRect().top : window.innerHeight;
      el.style.setProperty("--disclosure-room", Math.max(0, bottom - rect.top) / scale + "px");
    };
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(document.body);
    if (dock) observer.observe(dock);
    window.addEventListener("scroll", fit, { passive: true });
    window.addEventListener("resize", fit);
    return () => {
      observer.disconnect();
      window.removeEventListener("scroll", fit);
      window.removeEventListener("resize", fit);
    };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); onClose(); }
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [open, onClose]);
  const unavailable = !view.current || view.mode === "services" || view.mode === "uncached" ||
    typeof __ATTENTION_RULE_FIXTURES__ === "undefined";
  return <>
    <section ref={panel} id="attention-panel" className="ngds-attention ref-attention" aria-labelledby="attention-panel-title"
      hidden={!open} tabIndex={-1}>
      {open && <Contents view={view} onRules={unavailable ? undefined : () => { onClose(); setRules(true); }} />}
    </section>
    {rules && !unavailable && <GlobalRules close={dismiss} bell={bellRef} />}
  </>;
}
