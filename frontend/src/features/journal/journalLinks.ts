import type {
  JournalAlertItem, JournalContextEntity, JournalItem, JournalListResponse,
} from "../../api/journal";
import type { GardenListItem, NodeListItem } from "../../api/types";
import type { Channel } from "../nodes/measurementBoard";
import { calendarDateInTimeZone } from "./journalUtils";

export type Topology = { gardens?: GardenListItem[]; nodes?: NodeListItem[] };

export function contextTarget(
  { gardens, nodes }: Topology, entity: JournalContextEntity, parent?: JournalContextEntity | null,
) {
  const { entity_type: kind, entity_id: id, snapshot_name, current_name } = entity;
  const name = snapshot_name || id;
  if (kind === "node" && !entity.registration_id) return { label: name + " (unavailable)", href: undefined };
  if (entity.availability !== "available") return { label: name + " (deleted)", href: undefined };

  // Keep the original parent and label. A current registration and a
  // matching name are different facts, especially after node replacement.
  let current = current_name;
  let href: string | undefined;
  const path = encodeURIComponent(id);
  if (kind === "garden") {
    const garden = gardens?.find(g => g.garden_id === id);
    if (garden) {
      current = garden.name;
      href = "/gardens/" + path;
    }
  } else if (kind === "system" && parent?.entity_type === "garden" && parent.availability === "available") {
    const garden = gardens?.find(g => g.garden_id === parent.entity_id);
    const system = garden?.systems.find(s => s.system_id === id);
    if (garden && system) {
      current = system.name;
      href = "/gardens/" + encodeURIComponent(garden.garden_id) + "/systems/" + path;
    }
  } else if (kind === "node" && entity.registration_id) {
    const node = nodes?.find(n => n.node_id === id);
    if (node?.registration_id === entity.registration_id && node.provisioning_state === "provisioned") {
      current = node.name;
      href = "/nodes/" + path + "?" + new URLSearchParams({ registration: entity.registration_id });
    } else {
      return { label: (snapshot_name || id) + " (unavailable)", href: undefined };
    }
  }
  return { label: current && current !== name ? name + " (now " + current + ")" : name, href };
}

export function validDay(day?: string | null): day is string {
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day) || day.startsWith("0000")) return false;
  const stamp = Date.parse(day + "T00:00:00Z");
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === day;
}

export function episodeOn(rows: readonly JournalItem[], day: string, id: string) {
  if (!id || !validDay(day)) return;
  const matches = rows.filter((row): row is JournalAlertItem => row.item_type === "alert" &&
    row.item_id === "alert:" + id && row.alert_episode.alert_event_id === id && row.time.effective_date === day);
  if (matches.length === 1) return matches[0];
}

export function lastTriggerLabel({ alert_episode, time }: JournalAlertItem) {
  const instant = Date.parse(alert_episode.last_triggered_at);
  if (!Number.isFinite(instant)) return "Unavailable";
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: time.timezone, day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
    }).format(instant);
  } catch {
    // Some browsers have older timezone data than the Hub.
    return new Date(instant).toISOString();
  }
}

// Subtract the complete instants across midnight and daylight saving changes.
// No derived duration for missing or contradictory evidence.
export function closedInterval({ time, alert_episode: episode }: JournalAlertItem) {
  if (episode.lifecycle_status !== "resolved" || time.precision !== "datetime" ||
    !time.effective_at || !time.end_at || !episode.resolved_at) return null;
  const end = Date.parse(time.end_at);
  if (end !== Date.parse(episode.resolved_at)) return null;
  const start = Date.parse(time.effective_at);
  if (start !== Date.parse(episode.triggered_at) || end < start) return null;
  const seconds = Math.floor((end - start) / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const duration = [hours && hours + " h", minutes && minutes + " min", seconds % 60 && seconds % 60 + " s"]
    .filter(Boolean).join(" ") || "0 s";
  return { end: time.end_at, duration };
}

// The Hub provides a binding only while the recorded registration, physical
// device, applied configuration, placement, channel and unit still agree.
function bindingFor({ item_id, time, context, alert_episode: e }: JournalAlertItem) {
  const binding = e.binding;
  if (!binding?.registration_id || !binding.device_id || !binding.measurement_id || !binding.unit ||
      !Number.isInteger(binding.applied_version) || binding.measurement_id !== e.measurement_id ||
      context.node?.entity_type !== "node" || context.node.availability !== "available" ||
      binding.registration_id !== context.node.registration_id ||
      context.garden?.entity_type !== "garden" || context.garden.availability !== "available" ||
      (context.system && (context.system.entity_type !== "system" || context.system.availability !== "available")) ||
      item_id !== "alert:" + e.alert_event_id || !e.alert_event_id || !time.effective_at ||
      time.effective_at.slice(0, 10) !== time.effective_date ||
      calendarDateInTimeZone(time.effective_at, time.timezone) !== time.effective_date ||
      Date.parse(time.effective_at) !== Date.parse(e.triggered_at) ||
      !Number.isFinite(e.trigger_value) || !(Date.parse(e.last_triggered_at) >= Date.parse(e.triggered_at))) return;
  return binding;
}

type Owner = Pick<NodeListItem, "node_id" | "registration_id" | "provisioning_state" | "garden_id" | "system_id">;
function sameOwner({ context }: JournalAlertItem, node: Owner) {
  return node.node_id === context.node?.entity_id && node.registration_id === context.node.registration_id &&
    node.provisioning_state === "provisioned" && node.garden_id === context.garden?.entity_id &&
    node.system_id === (context.system?.entity_id ?? null);
}

export function measurementTarget(item: JournalAlertItem, topology: Topology) {
  const binding = bindingFor(item);
  const { node, garden, system } = item.context;
  const owner = topology.nodes?.find(n => n.node_id === node?.entity_id);
  if (!binding || !owner || !sameOwner(item, owner) || !garden || !contextTarget(topology, garden).href ||
      (system && !contextTarget(topology, system, garden).href)) return;
  const query = new URLSearchParams({
    focus: binding.measurement_id, date: item.time.effective_date,
    episode: item.alert_episode.alert_event_id, registration: binding.registration_id,
  });
  return "/nodes/" + encodeURIComponent(owner.node_id) + "/readings?" + query;
}

// Re-read the requested day at the destination. A copied or stale URL cannot
// establish continuity with a replacement channel of the same name or ID.
export function episodeEvidence(
  result: JournalListResponse, day: string, id: string, channel: Channel,
) {
  if (result.range.date_from !== day || result.range.date_to !== day || result.sources.alerts !== "available") return;
  const item = episodeOn(result.items, day, id);
  if (!item || item.time.timezone !== result.timezone) return;
  const binding = bindingFor(item);
  const { node, inventory, item: reading } = channel;
  if (!binding || !sameOwner(item, node) || inventory.registration_id !== binding.registration_id ||
      inventory.node_id !== node.node_id || inventory.applied_revision_status !== "known" ||
      inventory.applied_version !== binding.applied_version || node.config?.applied_revision_status !== "known" ||
      node.config.applied_version !== binding.applied_version || channel.id !== binding.measurement_id ||
      reading.measurement_id !== binding.measurement_id || reading.device_id !== binding.device_id ||
      reading.unit !== binding.unit) return;
  const matches = inventory.items.filter(i => i.measurement_id === binding.measurement_id);
  if (matches.length !== 1 || matches[0].device_id !== binding.device_id || matches[0].unit !== binding.unit) return;
  return { item, unit: binding.unit, name: reading.display_name };
}
