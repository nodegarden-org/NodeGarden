import type { AlertEvent } from "../../src/api/types";
import type { JournalAlertItem } from "../../src/api/journal";
import type { AttentionSummary } from "../../src/design-system/product/types";
import { channelRouteId, nodeRouteId } from "../first/fixtures/installWorld";
import fixture from "./fixtures/attention-hub.json";
import { attentionWindow, type Page, type Read } from "./model/attention";
import { contextTarget, measurementTarget, episodeRead, type Topology } from "./model/journalLinks";
import { hubClock, JournalBook, type Zone } from "./journalHub";

// Snapshot selectors are reference controls, independent of product navigation.
export function attentionSource(mode: string) {
  const open = ["quiet", "clear", "monitoring", "closures", "limit"].includes(mode) ? "blank"
    : ["paged", "partial", "cursor"].includes(mode) ? "many" : mode === "critical" ? "pair" : "single";
  const closed = mode === "quiet" ? "blank" : mode === "closures" ? "closures"
    : ["limit", "partial"].includes(mode) ? "archive" : "recent";
  const pages = { open: fixture.pages[open], resolved: fixture.pages[closed] } as Record<"open"|"resolved", Page[]>;
  // Journal is an independent bounded read, including rows beyond either panel limit.
  const ids = new Set([...pages.open, ...pages.resolved].flatMap(p => p.items.map(e => e.alert_event_id)));
  const rows = (fixture.journal as JournalAlertItem[]).filter(i => ids.has(i.alert_episode.alert_event_id));
  const book = mode === "uncached" ? new JournalBook("partial")
    : new JournalBook(mode === "typical" ? "history" : "connected", rows);
  const read: Read = (status, limit, before) => {
    if (limit !== 3 || mode === "failed" || mode === "uncached") return;
    if (before && mode === "partial") return;
    const stream = pages[status];
    const index = before ? stream.findIndex(p => p.next_cursor?.before_triggered_at === before.before_triggered_at &&
      p.next_cursor.before_alert_event_id === before.before_alert_event_id) + 1 : 0;
    if (before && !index) return;
    if (mode === "cursor" && status === "open") return { ...stream[index], next_cursor: null };
    return stream[index];
  };
  const window = attentionWindow(fixture.now, read, 3);
  const assessment = fixture.assessment[open === "blank" ? "quiet" : open === "single" ? "warning"
    : open === "pair" ? "critical" : "paged"];
  return { book, window, mode, assessment };
}

export type AttentionSource = ReturnType<typeof attentionSource>;

// The setup-only world assumes there are no rules. Remove that claim
// for the recorded global rule's reach, leaving assessment states alone.
export function withRuleContext({ world, installation }: Topology) {
  const node = installation?.nodes[fixture.node];
  const id = nodeRouteId(fixture.node);
  const signal = channelRouteId(fixture.node, fixture.rules.initial.items[0].measurement_id);
  const record = world.nodes.get(id);
  const reading = world.measurements.get(signal);
  if (!node || !record || !reading || world.owner.get(signal) !== id || node.generation !== 1) return world;
  const neutral = { state: "not_assessed" as const, reason: "Current assessment unavailable" };
  const setup = "No limits configured yet";
  const nodes = new Map(world.nodes);
  const systems = new Map(world.systems);
  const measurements = new Map(world.measurements);
  const system = node.systemId && systems.get(node.systemId);
  if (reading.assessment.reason === setup) measurements.set(signal, { ...reading, assessment: neutral });
  if (record.assessment.reason === setup) nodes.set(id, {
    ...record, assessment: neutral, card: { ...record.card, assessment: neutral },
  });
  if (system && system.assessment.reason === setup) systems.set(system.id, {
    ...system, assessment: neutral, card: { ...system.card, assessment: neutral },
  });
  const gardens = world.gardens.map(g => g.id === node.gardenId && g.assessment.reason === setup
    ? { ...g, assessment: neutral, welcome: { ...g.welcome, assessment: neutral, explanation: neutral.reason } } : g);
  return { ...world, nodes, systems, gardens, measurements };
}

export function attentionView(source: AttentionSource, topology: Topology, zone: Zone) {
  const { book, mode, window, assessment } = source;
  const { world, installation } = topology;
  const online = world.hub === "connected";
  const now = hubClock(zone).instant;
  const validAssessment = online && mode !== "uncached" && now === assessment.generated_at;
  const reason = assessment.reason;
  const node = installation?.nodes[reason.node_id];
  // D-8: an explicit Hub completeness finding, never inferred from contact.
  const monitoring = validAssessment && (mode === "monitoring" || mode === "failed") &&
    reason.type === "offline_node" && node?.generation === 1 && node.provisioning === "provisioned" &&
    node.gardenId === reason.garden_id && node.systemId === reason.system_id && node.contact === "no_contact" &&
    world.nodes.get(nodeRouteId(reason.node_id))?.hardwareId === reason.node_id
    ? reason : undefined;

  const project = (event: AlertEvent) => {
    const time = new Intl.DateTimeFormat("sv-SE", { timeZone: zone }).format(new Date(event.triggered_at));
    const row = episodeRead({ book, zone }, time, event.alert_event_id);
    const origin = row?.context.node;
    const episode = row?.alert_episode;
    const verified = row && origin && origin.entity_id === event.node_id && episode &&
      episode.measurement_id === event.measurement_id && episode.triggered_at === event.triggered_at &&
      episode.last_triggered_at === event.last_triggered_at && episode.trigger_value === event.trigger_value &&
      episode.lifecycle_status === event.lifecycle_status && episode.resolved_at === event.resolved_at &&
      episode.closure_reason === event.closure_reason;
    const history = verified ? "#/journal?scenario=attention&" + new URLSearchParams({
      date: time, event: "alerts", episode: event.alert_event_id,
    }) : undefined;
    const target = verified ? measurementTarget(row, topology) : undefined;
    const fallback = verified && online ? contextTarget(topology, origin).href : undefined;
    const info = verified ? [row.context.garden, row.context.system, origin].filter(Boolean)
      .map(c => c!.snapshot_name ?? c!.current_name ?? c!.entity_id) : [event.node_name ?? event.node_id];
    return { event, history, context: info, href: target?.href ?? fallback,
      measurement: target?.measurement.name, kind: target?.measurement.kind, unit: target?.measurement.unit,
      removed: verified && origin.availability === "deleted" };
  };
  const active = window.active.map(project);
  const closed = window.closed.map(project);
  const summary: AttentionSummary = { state: "unknown", label: "current attention unavailable" };
  // Never compute health from an event count. Only the matching Hub assessment
  // supplies a bell tone. Partial data cannot supply an all-clear.
  const current = online && active.every(i => i.measurement);
  const { status, primary_reason: primary } = assessment.health;
  const matched = primary?.type === "alert" && active.some(({ event, measurement }) =>
    measurement && event.node_id === primary.node_id && event.measurement_id === primary.measurement_id &&
    event.severity === primary.severity && event.title === primary.message);
  if (validAssessment && current && matched && (status === "red" || status === "yellow")) {
    summary.state = status === "red" ? "critical" : "attention";
    summary.label = (status === "red" ? "critical alert" : "active alert") + (window.activeComplete ? "" : ", partial list");
  } else if (monitoring) {
    summary.state = "attention";
    summary.label = "monitoring, " + monitoring.message;
  } else if (validAssessment && window.activeComplete && !active.length && status === "green") {
    summary.state = "none";
    summary.label = "no active alerts in current evidence";
  }
  // Silence is reassuring only when both queries and the assessment agree.
  const clear = summary.state === "none" && window.closedComplete && !monitoring;
  return { ...window, active, closed, online, current, monitoring, summary, zone, mode, clear };
}
