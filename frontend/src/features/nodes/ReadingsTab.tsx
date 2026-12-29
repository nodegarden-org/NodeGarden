import { Bell, CalendarRange, Download, Grid3X3, LineChart as LineChartIcon } from "lucide-react";
import { useRef, useState } from "react";
import { historyIdentity, useReadingPreviews } from "./useReadingPreviews";
import { useLocation, useSearchParams } from "react-router-dom";
import type { AlertEvent, AlertRule } from "../../api/types";
import type { MeasurementInventoryItem, NodeSnapshot } from "../../api/nodeDetail";
import { MeasurementBoard, type BoardView } from "../../design-system/product/MeasurementBoard";
import "../../design-system/base.css";
import { useTheme } from "../../hooks/useTheme";
import { boardChannels, configuredLimits, presentChannel, rulesForChannel, type BoardSource, type Channel, type Scope } from "./measurementBoard";
import { channelHistory, exportMeasurementCsv, hourlyCells, windowForRange, type Series, type Range, type TimeWindow } from "./measurementHistory";
import { EmptyState } from "../../components/EmptyState";
import { ErrorState } from "../../components/ErrorState";
import { LoadingState } from "../../components/LoadingState";
import { JournalEvidence } from "../journal/JournalEvidence";
import { AlertRulesButton, RuleScopeDialog } from "../alerts/RuleScopeDialog";
import {
  alertClosureLabel,
  alertSeverityLabel,
  alertSeverityTone,
  alertThresholdLabel,
} from "../alerts/alertEpisodePresentation";
import { useAlertRules, useInfiniteAlertEvents } from "../../hooks/useAlerts";
import { useSensorHistory } from "../../hooks/useSensorData";
import { useChannelEvent } from "../../providers/useWebSocket";
import { formatRelativeTime } from "../../lib/formatters";
import {
  numericHistoryApplies,
  presentReading,
} from "./nodeDetailPresentation";
import "./ReadingsTab.css";

type InventoryPresentationState = "current" | "stale_due_to_error" | "reconciling";

const RANGE_OPTIONS: { value: Exclude<Range, "custom">; label: string }[] = [
  { value: "24h", label: "24h" },
  { value: "7d", label: "7d" },
  { value: "30d", label: "30d" },
  { value: "all", label: "All" },
];

export function ReadingsTab({ inventoryState, onRetryInventory, ...source }: BoardSource & {
  inventoryState: InventoryPresentationState;
  onRetryInventory: () => void;
}) {
  const { inventory } = source;
  const [params] = useSearchParams();
  const board = (
    <ReadingsBoard
      scope={{ kind: "node", id: source.node.node_id }}
      sources={[{ ...source, current: source.current && inventoryState === "current" }]}
    >
      {inventoryState === "stale_due_to_error" && (
        <ResourceNotice tone="neutral" title="Showing the previous measurement inventory">
          <span>Last generated {formatDateTime(inventory.generated_at)}. Refresh failed.</span>
          <button type="button" onClick={onRetryInventory}>Retry</button>
        </ResourceNotice>
      )}
      {inventoryState === "reconciling" && (
        <ResourceNotice tone="neutral" title="Updating node configuration…">
          <span>These readings are previous evidence until Snapshot, Inventory, and Assessment agree.</span>
        </ResourceNotice>
      )}
    </ReadingsBoard>
  );
  if (!params.has("episode")) return board;
  return <JournalEvidence key={JSON.stringify([params.get("date"), params.get("episode"), params.get("focus")])}
    params={params} source={source} inventoryReady={inventoryState === "current"}>{board}</JournalEvidence>;
}

function useDetailHistory(channel: Channel | undefined, window: TimeWindow, label: string, requestWindow: () => TimeWindow) {
  const numeric = !!channel && numericHistoryApplies(channel.item);
  const query = useSensorHistory({
    nodeId: channel?.node.node_id ?? "",
    measurementId: channel?.item.measurement_id,
    ...window, resolution: "auto",
  }, {
    enabled: numeric && channel.node.config?.applied_version === channel.inventory.applied_version,
    window: requestWindow,
    identity: channel ? JSON.stringify(historyIdentity(channel)) : "",
  });
  const series = query.isSuccess && numeric && channel.node.config?.applied_version === channel.inventory.applied_version
    ? channelHistory(query.data.response, channel, query.data.window, label) : undefined;
  let notice;
  if (numeric) {
    if (query.isError) notice = <ErrorState error={query.error} onRetry={query.refetch} />;
    else if (query.isLoading) notice = <LoadingState message="Loading reading history…" />;
    else if (!series) notice = <p role="status">History unavailable for this channel and configuration.</p>;
    else if (!series.points.length) notice = <EmptyState message="No readings in this time range." />;
    else if (!series.points.some(p => p.v !== null)) notice = <EmptyState message="No interpreted values in this time range." />;
  } else if (channel) {
    notice = <p className="ngds-helper">{channel.item.interpretation !== "READY"
      ? "No interpreted history yet." : "State measurement · no numeric history."}</p>;
  }
  return { series, notice, numeric, loading: query.isLoading, window: query.data?.window ?? window };
}

function rangeFromLink(params: URLSearchParams): Range {
  const selected = params.get("range");
  if (selected === "custom" && Date.parse(params.get("start") ?? "") < Date.parse(params.get("end") ?? "")) return "custom";
  return RANGE_OPTIONS.find(option => option.value === selected)?.value ?? "7d";
}

export function ReadingEvents({ node, received }: { node: NodeSnapshot; received: () => void }) {
  useChannelEvent(`data:${node.node_id}`, "sensor_reading", received);
  return null;
}

/** Every scope supplies reconciled inventory snapshots in ownership order. */
export function ReadingsBoard({ scope, sources, children }: {
  scope: Scope;
  sources: BoardSource[];
  children?: React.ReactNode;
}) {
  const { theme } = useTheme();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const { channels, groups } = boardChannels(scope, sources);
  const rows = [...channels.values()];
  const first = channels.get(params.get("focus") ?? "");
  const candidate = channels.get(params.get("compare") ?? "");
  const second = first && candidate !== first ? candidate : undefined;
  const boardView: BoardView = {
    focusId: first?.id, compareId: second?.id,
    quantity: params.get("quantity") || undefined, needsAction: params.get("action") === "1",
  };
  function changeView(next: BoardView) {
    const url = new URLSearchParams(params);
    for (const [key, value] of Object.entries({
      focus: next.focusId, compare: next.compareId, quantity: next.quantity, action: next.needsAction ? "1" : "",
    })) {
      if (value) url.set(key, value);
      else url.delete(key);
    }
    // Compare and a fresh Focus concern the live channels only. Back can
    // still return to the original verified single-channel episode.
    if (url.has("episode") && (next.compareId || next.focusId !== first?.id)) {
      url.delete("episode");
      url.delete("date");
    }
    const entering = (!first && next.focusId) || (!second && next.compareId);
    setParams(url, { replace: !entering, state: location.state, preventScrollReset: true });
  }

  const range = rangeFromLink(params);
  const [now, setNow] = useState(() => new Date());
  const window = range === "custom"
    ? { start: new Date(params.get("start")!).toISOString(), end: new Date(params.get("end")!).toISOString() }
    : windowForRange(range, now);
  const [customOpen, setCustomOpen] = useState(false);
  const [customDraft, setCustomDraft] = useState(() => ({ start: toLocalInput(window.start), end: toLocalInput(window.end) }));
  const [customError, setCustomError] = useState<string | null>(null);
  const [heatmap, setHeatmap] = useState<string>();
  // One window per burst, shared by both channels. wsEventMap already
  // schedules the refetch. Do not churn query keys on each arriving sample.
  const { preview, trends, latestEvent, received } = useReadingPreviews(rows, now, !first);
  function requestWindow() {
    const event = latestEvent.current;
    return range !== "custom" && event && event > now ? windowForRange(range, event) : window;
  }
  const label = range === "all" ? "All retained history" : range === "custom" ? "Custom window" : range;
  const primary = useDetailHistory(first, window, label, requestWindow);
  const other = useDetailHistory(second, window, label, requestWindow);
  const showHeatmap = !!first && first.id === heatmap && !second && primary.numeric;
  // One list covers the complete context, including secondary and direct
  // garden nodes. A matching channel ID alone never establishes rule scope.
  // A concurrent edit can close the episode and unmount its button during a save.
  // Keep the shared editor (including a refused draft) on the board.
  const [episodeEditor, setEpisodeEditor] = useState<{ rule: AlertRule; node: NodeSnapshot } | null>(null);
  const episodeTrigger = useRef<HTMLButtonElement>(null);
  const ruleQuery = useAlertRules({ enabled: true });
  const rulesLoading = ruleQuery.isLoading;
  const rulesUnavailable = ruleQuery.isError;
  function matchingRules(channel: Channel) {
    return rulesForChannel(channel, ruleQuery.data?.items ?? []);
  }
  const measurements = rows.map(channel => {
    const history = channel === first ? primary.series : channel === second ? other.series
      : preview(channel);
    const limits = rulesLoading || rulesUnavailable ? undefined : configuredLimits(matchingRules(channel));
    return presentChannel(channel, history, limits);
  });

  function selectRange(next: Range, custom?: TimeWindow) {
    const url = new URLSearchParams(params);
    url.set("range", next);
    if (custom) {
      url.set("start", custom.start);
      url.set("end", custom.end);
    } else {
      url.delete("start");
      url.delete("end");
    }
    setParams(url, { replace: true, state: location.state, preventScrollReset: true });
    setNow(new Date());
    setCustomOpen(false);
    setCustomError(null);
  }

  function openCustomWindow() {
    const selected = primary.window;
    setCustomDraft({ start: toLocalInput(selected.start), end: toLocalInput(selected.end) });
    setCustomError(null);
    setCustomOpen((open) => !open);
  }

  function applyCustomWindow() {
    const start = new Date(customDraft.start);
    const end = new Date(customDraft.end);
    if (!customDraft.start || !customDraft.end || Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
      setCustomError("Choose a valid start and end.");
      return;
    }
    if (start >= end) {
      setCustomError("The start must be before the end.");
      return;
    }
    selectRange("custom", { start: start.toISOString(), end: end.toISOString() });
  }

  return (
    <section className="nd-readings" tabIndex={-1} aria-labelledby="nd-readings-heading">
      {sources.map(({ node }) => <ReadingEvents key={node.node_id} node={node} received={() => received(node.node_id)} />)}
      <div className="nd-readings-toolbar" aria-label="Reading history controls">
        <div>
          <h2 id="nd-readings-heading">Readings</h2>
          <p>Detailed history loads when opened · automatic resolution</p>
        </div>
        <div className="nd-readings-ranges" role="group" aria-label="History time range">
          {RANGE_OPTIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              className={range === option.value ? "is-active" : ""}
              aria-pressed={range === option.value}
              onClick={() => selectRange(option.value)}
            >
              {option.label}
            </button>
          ))}
          <button
            type="button"
            className={range === "custom" || customOpen ? "is-active" : ""}
            aria-pressed={range === "custom"}
            aria-label="Choose a custom time range"
            onClick={openCustomWindow}
          >
            <CalendarRange size={15} aria-hidden="true" /> Custom
          </button>
        </div>
      </div>

      {customOpen && (
        <div className="nd-custom-window">
          <label><span>Start</span><input type="datetime-local" value={customDraft.start} onChange={(event) => setCustomDraft((draft) => ({ ...draft, start: event.target.value }))} /></label>
          <label><span>End</span><input type="datetime-local" value={customDraft.end} onChange={(event) => setCustomDraft((draft) => ({ ...draft, end: event.target.value }))} /></label>
          <button className="ng-btn ng-btn--primary" type="button" onClick={applyCustomWindow}>Apply window</button>
          <button className="ng-btn ng-btn--ghost" type="button" onClick={() => setCustomOpen(false)}>Cancel</button>
          {customError && <p role="alert">{customError}</p>}
        </div>
      )}

      {children}
      {!first && trends.isError && <ErrorState error={trends.error} onRetry={trends.refetch} />}
      {first && !second && (
        <div className="nd-reading-history-head">
          <div className="nd-reading-view-toggle" role="group" aria-label={`History view for ${first.item.display_name}`}>
            <button type="button" className={!showHeatmap ? "is-active" : ""} aria-pressed={!showHeatmap} onClick={() => setHeatmap(undefined)}><LineChartIcon size={14} aria-hidden="true" /> Chart</button>
            <button type="button" className={showHeatmap ? "is-active" : ""} aria-pressed={showHeatmap} onClick={() => setHeatmap(first.id)} disabled={!primary.numeric}><Grid3X3 size={14} aria-hidden="true" /> Heatmap</button>
          </div>
          <span>{primary.series && seriesLabel(primary.series)}</span>
        </div>
      )}
      <div data-ngds="" data-ngds-theme={theme}>
        <MeasurementBoard
          label="Measurements" measurements={measurements} groups={groups} filters compare
          view={boardView} onViewChange={changeView} historyPending={primary.loading}
          historyContent={primary.notice ?? (showHeatmap && primary.series
            ? <ReadingHeatmap item={first.item} points={primary.series.points} /> : undefined)}
        />
      </div>
      {second && first && [
        [first, primary] as const, [second, other] as const,
      ].map(([c, result]) => (
        <div key={c.id} className="nd-reading-history-head">
          <span>{c.item.display_name} · {c.source} {result.series && seriesLabel(result.series)}</span>
          {result.notice}
        </div>
      ))}
      {(first ? second ? [first, second] : [first] : rows).map(channel => {
        const { item, node, current } = channel;
        const { episodes, episodesUnavailable } = presentReading(item, node.node_id, current);
        return episodes.length > 0 && (
          <ActiveEpisodeBlock
            key={channel.id} item={item} episodes={episodes}
            onEdit={(rule, trigger) => {
              episodeTrigger.current = trigger;
              setEpisodeEditor({ rule, node });
            }}
            current={current && !episodesUnavailable}
            editableRule={current && !episodesUnavailable && !rulesUnavailable
              ? matchingRules(channel).find(rule => rule.alert_rule_id === episodes[0].alert_rule_id) ?? null : null}
          />
        );
      })}
      {episodeEditor && (
        <RuleScopeDialog
          context={{
            scopeType: "node",
            scopeId: episodeEditor.node.node_id,
            nodeId: episodeEditor.node.node_id,
            systemId: episodeEditor.node.system_id,
            gardenId: episodeEditor.node.garden_id,
            label: episodeEditor.node.name,
          }}
          initialRule={episodeEditor.rule}
          returnFocusRef={episodeTrigger}
          onClose={() => setEpisodeEditor(null)}
        />
      )}
      {first && !second && (
        <div className="nd-reading-body">
          <div className="nd-reading-detail">
            <div className="nd-reading-history-main">
              {primary.series?.points.some(p => p.v !== null) && (
                <button className="ng-btn ng-btn--ghost nd-reading-export" type="button" onClick={() => exportMeasurementCsv(first, primary.window, range, primary.series!)}>
                  <Download size={14} aria-hidden="true" /> Export this measurement and range
                </button>
              )}
              <RuleList node={first.node} item={first.item} rules={matchingRules(first)} loading={rulesLoading} unavailable={rulesUnavailable} onRetry={() => void ruleQuery.refetch()} />
            </div>
            <aside className="nd-reading-rail">
              <ChannelEvents channel={first} />
            </aside>
          </div>
        </div>
      )}
    </section>
  );
}

function seriesLabel(series: Series) {
  const start = series.start ? formatDateTime(new Date(series.start).toISOString()) + " – " : "All retained history through ";
  return [series.resolution === "raw" ? "Raw readings" : "15 min means",
    series.recovered && "includes intervals computed from raw readings",
    start + formatDateTime(new Date(series.end).toISOString())]
    .filter(Boolean).join(" · ");
}

function ChannelEvents({ channel: { item, node, current } }: { channel: Channel }) {
  const query = useInfiniteAlertEvents({
    nodeId: node.node_id, measurementId: item.measurement_id,
    lifecycleStatus: "resolved", limit: 20,
  }, { registration: node.registration_id });
  const { episodes, episodesUnavailable } = presentReading(item, node.node_id, current);
  return <EventList query={query} episodes={episodes} current={current && !episodesUnavailable} />;
}

function ActiveEpisodeBlock({ item, episodes, editableRule, current, onEdit }: {
  item: MeasurementInventoryItem;
  onEdit: (rule: AlertRule, trigger: HTMLButtonElement) => void;
  episodes: AlertEvent[];
  editableRule: AlertRule | null;
  current: boolean;
}) {
  const primary = episodes[0];
  const threshold = alertThresholdLabel(primary.threshold_context, item.unit);
  const additional = episodes.length - 1;
  const tone = current ? alertSeverityTone(primary.severity) : "neutral";

  return (
    <section
      className={`nd-active-episode nd-active-episode--${tone}`}
      role="status"
      aria-label={`${current ? "Open" : "Last known open"} alert episode for ${item.display_name}`}
    >
      <span className={`nd-episode-severity nd-episode-severity--${tone}`}>
        {alertSeverityLabel(primary.severity)}
      </span>
      <div className="nd-active-episode-main">
        <strong>{!current && "Last known · "}{primary.title}</strong>
        <p>
          {threshold && <span>{threshold}</span>}
          <time dateTime={primary.triggered_at} title={formatDateTime(primary.triggered_at)}>
            {current ? "Open since" : "Opened"} {formatRelativeTime(primary.triggered_at)}
          </time>
        </p>
        {Number.isFinite(primary.trigger_value) && (
          <small>Last trigger {formatNumber(primary.trigger_value)}{unitSuffix(item.unit)} · {formatDateTime(primary.last_triggered_at)}</small>
        )}
        <small>
          Rule: {primary.rule_name ?? "Unavailable"}
          {additional > 0 && ` · +${additional} additional ${additional === 1 ? "rule" : "rules"}`}
        </small>
      </div>
      {editableRule && (
        <button type="button" className="ng-btn ng-btn--ghost nd-active-episode-action"
          onClick={event => onEdit(editableRule, event.currentTarget)}>Edit rule</button>
      )}
    </section>
  );
}

function ReadingHeatmap({ item, points }: { item: MeasurementInventoryItem; points: Series["points"] }) {
  const cells = hourlyCells(points);
  return (
    <figure className="nd-reading-heatmap">
      <figcaption>{item.display_name} by hour of day. Each cell summarizes the selected time range; empty hours remain blank.</figcaption>
      <div className="nd-reading-heatmap-grid" role="img" aria-label={`${item.display_name} heatmap for 24 hours`}>
        {cells.map((cell) => <span key={cell.hour} className={`level-${cell.level}`} title={cell.value === null ? `${cell.hour}:00 — no data` : `${cell.hour}:00 — ${formatNumber(cell.value)}${unitSuffix(item.unit)}`}><i>{String(cell.hour).padStart(2, "0")}</i></span>)}
      </div>
    </figure>
  );
}

function RuleList({ node, item, rules, loading, unavailable, onRetry }: { node: NodeSnapshot; item: MeasurementInventoryItem; rules: AlertRule[]; loading: boolean; unavailable: boolean; onRetry: () => void }) {
  return (
    <section className="nd-reading-rail-section">
      <header><h3>Watched by</h3><AlertRulesButton context={{ scopeType: "node", scopeId: node.node_id, nodeId: node.node_id, systemId: node.system_id, gardenId: node.garden_id, label: node.name }} label="Manage rules" className="nd-reading-manage-rules" /></header>
      {loading ? <p>Loading alert rules…</p> : unavailable ? <p>Alert rules are unavailable. <button type="button" onClick={onRetry}>Retry</button></p> : rules.length === 0 ? <p>No enabled rules watch this measurement.</p> : (
        <ul>{rules.map((rule) => <li key={rule.alert_rule_id}><span className={`nd-rule-mark nd-rule-mark--${alertSeverityTone(rule.severity)}`} aria-hidden="true" /><span><strong>{conditionLabel(rule)}</strong><small>{scopeLabel(rule)} · {rule.name}</small></span>{rule.notify && <Bell size={13} aria-label="Notifications enabled" />}</li>)}</ul>
      )}
      <span className="nd-reading-rail-note">Exact measurement: <code>{item.measurement_id}</code></span>
    </section>
  );
}

function EventList({ query, episodes, current }: {
  query: ReturnType<typeof useInfiniteAlertEvents>;
  episodes: AlertEvent[];
  current: boolean;
}) {
  // A separate history request may span a closure while the inventory refreshes.
  // Show one record per episode. The paged resource never supplies an OPEN row.
  const openIds = new Set(episodes.map((event) => event.alert_event_id));
  const history = query.data?.pages.flatMap((page) => page.items) ?? [];
  const events = [...episodes, ...history.filter((event) =>
    event.lifecycle_status === "resolved" && !openIds.has(event.alert_event_id))];
  return (
    <section className="nd-reading-rail-section">
      <header><h3>Alert history</h3></header>
      {query.isPending && events.length === 0 ? <LoadingState message="Loading alert history…" /> : query.isError && events.length === 0 ? <ErrorState error={query.error} onRetry={query.refetch} /> : events.length === 0 ? <p>No alert events in history.</p> : (
        <ul>{events.map((event) => (
          <li key={event.alert_event_id}>
            <span className={`nd-episode-severity nd-episode-severity--${alertSeverityTone(event.severity)}`}>{alertSeverityLabel(event.severity)}</span>
            <span>
              <strong>{event.title}</strong>
              <small>Rule: {event.rule_name ?? "Unavailable"}</small>
              <small>Started {formatDateTime(event.triggered_at)}</small>
              <small>{event.lifecycle_status === "open"
                ? current ? "Open episode" : "Last known open episode"
                : `${event.resolved_at ? `Ended ${formatDateTime(event.resolved_at)}` : "Closed"} · ${alertClosureLabel(event.closure_reason)}`}</small>
            </span>
          </li>
        ))}</ul>
      )}
      {query.isError && events.length > 0 && <p role="alert">Older alert history could not be loaded. The episodes above remain available.</p>}
      {query.hasNextPage && (
        <button className="nd-alert-history-more" type="button" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
          {query.isFetchingNextPage ? "Loading…" : "Load older episodes"}
        </button>
      )}
    </section>
  );
}

function ResourceNotice({ tone, title, children }: { tone: "neutral"; title: string; children: React.ReactNode }) {
  return <div className={`nd-resource-notice nd-resource-notice--${tone}`} role="status"><strong>{title}</strong><span>{children}</span></div>;
}

function conditionLabel(rule: AlertRule): string {
  switch (rule.operator) {
    case "lt": return `< ${formatNumber(rule.threshold_value)}`;
    case "lte": return `≤ ${formatNumber(rule.threshold_value)}`;
    case "gt": return `> ${formatNumber(rule.threshold_value)}`;
    case "gte": return `≥ ${formatNumber(rule.threshold_value)}`;
    case "eq": return `= ${formatNumber(rule.threshold_value)}`;
    case "neq": return `≠ ${formatNumber(rule.threshold_value)}`;
    case "outside_range": return `outside ${formatNumber(rule.threshold_min)}–${formatNumber(rule.threshold_max)}`;
    case "inside_range": return `inside ${formatNumber(rule.threshold_min)}–${formatNumber(rule.threshold_max)}`;
  }
}

function scopeLabel(rule: AlertRule): string {
  if (rule.scope_type === "global") return "Everywhere";
  if (rule.scope_type === "garden") return rule.scope_name ? `Garden · ${rule.scope_name}` : "This garden";
  if (rule.scope_type === "system") return rule.scope_name ? `System · ${rule.scope_name}` : "This system";
  return rule.scope_name ? `Node · ${rule.scope_name}` : "This node";
}

function formatNumber(value: number | null): string { return value === null ? "—" : new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value); }
function unitSuffix(unit: string | null): string { return unit ? ` ${unit}` : ""; }
function formatDateTime(iso: string): string { return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); }
function toLocalInput(iso: string): string { const date = new Date(iso); return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16); }
