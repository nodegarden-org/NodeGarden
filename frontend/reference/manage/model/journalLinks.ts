import type { JournalAlertItem, JournalContextEntity, JournalItem } from "../../../src/api/journal";
import { monthKeyFromDate } from "../../../src/features/journal/journalUtils";
import { evidenceHref, objectHref, type World } from "../../daily/world";
import { MEASUREMENTS } from "../../first/fixtures/catalog";
import { channelRouteId, nodeRouteId } from "../../first/fixtures/installWorld";
import type { HubState } from "../../first/hub";
import type { JournalSettings } from "../journalHub";
import attention from "../fixtures/attention-hub.json";
import connected from "../fixtures/journal-connected.json";
import { contextName } from "./journal";

export type Topology = { world: World; installation?: HubState["installation"] };

export function contextTarget({ world, installation }: Topology, entity: JournalContextEntity) {
  const { entity_type: kind, entity_id: id } = entity;
  const historical = { label: contextName(entity), href: undefined };
  if (entity.availability !== "available") return historical;
  const node = installation ? world.nodes.get(nodeRouteId(id))
    : [...world.nodes.values()].find(n => n.hardwareId === id);
  const record = kind === "garden" ? world.gardens.find(g => g.id === id)
    : kind === "system" ? world.systems.get(id)
    : node?.hardwareId === id && (installation ? installation.nodes[id]?.generation === 1 : world.scenario !== "installation") ? node : undefined;
  if (!record || !/^[a-z0-9-]+$/.test(record.id)) {
    return { label: (entity.snapshot_name ?? entity.current_name ?? id) + " (unavailable)", href: undefined };
  }
  // Snapshot names and parents come from the item. Only the live label and
  // route resolve against today's installation. D-7 uses System Detail.
  return {
    label: contextName({ ...entity, current_name: record.name }),
    href: objectHref(kind === "garden" ? "gardens" : kind === "system" ? "systems" : "nodes", record.id),
  };
}

export function validDay(day?: string): day is string {
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return false;
  const stamp = Date.parse(day + "T00:00:00Z");
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === day;
}

export function episodeOn(rows: JournalItem[], day: string, id: string) {
  return rows.find((row): row is JournalAlertItem => row.item_type === "alert" &&
    row.item_id === "alert:" + id && row.alert_episode.alert_event_id === id && row.time.effective_date === day);
}

// The Journal wire lacks a physical instance and generation token. Only the
// test-bound household registration has a proven channel/instance pairing.
// Never alias older ph_a or ph_b episodes to ph_1 by name or quantity.
export function measurementTarget(row: JournalAlertItem, topology: Topology) {
  const { world, installation } = topology;
  const { alert_episode: e, context, time } = row;
  const id = context.node?.entity_id;
  const panel = attention.journal.find(i => i.item_id === row.item_id);
  const source = panel?.alert_episode ?? connected.utcAlerts.find(i => i.item_id === row.item_id)?.alert_episode;
  if (!source || source.measurement_id !== e.measurement_id || source.triggered_at !== e.triggered_at ||
      source.last_triggered_at !== e.last_triggered_at || source.trigger_value !== e.trigger_value ||
      time.effective_at?.slice(0, 10) !== time.effective_date) return;
  if (!installation || !id || !context.node || !contextTarget(topology, context.node).href || world.hub !== "connected" ||
      row.item_id !== "alert:" + e.alert_event_id || !time.effective_at ||
      Date.parse(time.effective_at) !== Date.parse(e.triggered_at) ||
      !Number.isFinite(e.trigger_value) || !Number.isFinite(Date.parse(e.last_triggered_at))) return;
  const node = installation.nodes[id];
  const binding = panel
    ? Object.values(attention.bound).find(c => c.id === e.measurement_id)
    : connected.channel;
  if (!binding || id !== (panel ? attention.node : connected.node) || e.measurement_id !== binding.id || node.provisioning !== "provisioned" ||
      node.gardenId !== context.garden?.entity_id || node.systemId !== (context.system?.entity_id ?? null) ||
      !context.garden || !contextTarget(topology, context.garden).href ||
      (context.system && !contextTarget(topology, context.system).href)) return;
  const expected = node.applied?.expected.filter(c => c.id === binding.id);
  if (expected?.length !== 1 || expected[0].measurement !== binding.measurement ||
      expected[0].instanceKey !== binding.instanceKey) return;
  const route = nodeRouteId(id);
  const focus = channelRouteId(id, binding.id);
  const channels = node.channels.filter(c => channelRouteId(id, c.id) === focus);
  const [channel] = channels;
  const m = world.measurements.get(focus);
  if (channels.length !== 1 || channel.id !== binding.id || channel.measurement !== binding.measurement ||
      channel.instanceKey !== binding.instanceKey || world.owner.get(focus) !== route ||
      !world.nodes.get(route)?.channelIds.includes(focus) || m?.id !== focus) return;
  const query = new URLSearchParams({ episode: e.alert_event_id, date: time.effective_date });
  if (panel) query.set("source", "attention");
  // Episodes carry no unit. Only reuse this verified channel's canonical unit.
  const canonical = MEASUREMENTS.find(option => option.measurement === binding.measurement)?.canonical_unit;
  const episodeUnit = canonical && m.unit === canonical ? canonical : null;
  return { route, focus, measurement: m, episodeUnit, href: evidenceHref(route, focus) + "&" + query };
}

export function episodeRead({ book, zone }: Pick<JournalSettings, "book" | "zone">, day: string, id: string) {
  if (!validDay(day)) return;
  const result = book.month(monthKeyFromDate(day), zone);
  if (result.sources.alerts === "available") return episodeOn(result.items, day, id);
}
