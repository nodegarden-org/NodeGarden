/** Two read-only example gardens. Import from the isolated Explore view only.
 * All values, limits and outcomes are authored for one illustrative day.
 * No polling, real identifiers or effect on the installation. */
import type { JournalAlertItem, JournalContextEntity, JournalItemDetail } from "../../api/journal";
import type { MeasurementKind, MeasurementPresentation } from "../../design-system/product/types";

export const exampleTime = Date.parse("2026-06-18T16:00:00+02:00");
export const exampleZone = "Europe/Berlin";
const minutesAgo = (minutes: number) => exampleTime - minutes * 60_000;
// Journal timestamps carry the local offset, as supplied by the Hub.
// All authored events fall on the same Berlin summer day.
const iso = (minutes: number) => new Date(minutesAgo(minutes) + 2 * 3_600_000).toISOString().slice(0, 19) + "+02:00";

export const gardens = [
  { id: "terrace", name: "Terrace Garden", imageId: "garden.terrace" },
  { id: "backyard", name: "Backyard Garden", imageId: "garden.home" },
] as const;
export const systems = [
  { id: "strawberry-tower", garden: "terrace", name: "Strawberry Tower", imageId: "system.grow-tower.strawberry" },
  { id: "nft-lettuce", garden: "terrace", name: "NFT Lettuce", imageId: "system.nft-channel.lettuce" },
  { id: "raised-bed", garden: "backyard", name: "Raised Bed", imageId: "system.raised-bed.mixed" },
] as const;

type Garden = typeof gardens[number];
type System = typeof systems[number];
type Target = { id: string; name: string };
type Device = Target & {
  garden: Garden["id"];
  system: System["id"] | null;
  channels: readonly MeasurementPresentation[];
  camera?: true;
};

function series(
  id: string, name: string, kind: MeasurementKind, unit: string, precision: number,
  values: readonly (number | null)[], assessment: MeasurementPresentation["assessment"],
  limits?: MeasurementPresentation["limits"],
): MeasurementPresentation {
  // Irregular sample times. The final eight readings are five minutes apart.
  const offsets = [1440, 1200, 960, 720, 480, 360, 345, 245, 235, 220, 180, 130, 120, 90, 60, 35, 30, 25, 20, 15, 10, 5, 0];
  const value = values.at(-1);
  if (offsets.length !== values.length || value == null) throw new Error("Incomplete example " + id);
  return {
    id, name, kind, unit, precision, assessment, limits,
    reading: { status: "current", display: value.toFixed(precision), value },
    freshness: "16:00 · Example time", source: "",
    history: {
      label: "24 h · Example day", start: minutesAgo(1440), end: exampleTime + 1,
      resolution: "raw", points: values.map((v, i) => ({ t: minutesAgo(offsets[i]), v })),
    },
  };
}

const within = { state: "ok", reason: "Within configured limits" } as const;
const neutral = { state: "not_assessed", reason: "No limits configured" } as const;
const bounds = (low: number, high: number) => ({ low, high, display: low + "–" + high });
const ph = bounds(5.5, 6.5);

function at(device: Device): Device {
  const parent = device.system ? systems.find(s => s.id === device.system && s.garden === device.garden)
    : gardens.find(g => g.id === device.garden);
  if (!parent) throw new Error("Missing example location");
  return { ...device, channels: device.channels.map(c => ({ ...c, source: device.name + " · " + parent.name })) };
}

export const nodes: readonly Device[] = [
  at({ id: "reservoir-node", garden: "terrace", system: "strawberry-tower", name: "Reservoir Node", channels: [
    series("ph-a", "Reservoir pH A", "ph", "", 2,
      [6.19,6.21,6.16,6.18,6.14,6.12,6.12,6.08,6.06,6.05,6.02,6.02,6.01,6.00,5.99,5.98,6.02,6.05,null,6.08,6.10,6.11,6.12], within, ph),
    series("water-temp", "Water temperature", "water_temperature", "°C", 1,
      [22,21,20,19,18.6,18.9,19,19.5,19.6,19.7,20.1,20.2,20.2,20.4,20.7,20.9,21.1,21.4,21.5,21.4,21.6,21.7,21.8], neutral),
    { id: "water-level", name: "Reservoir low-water switch", kind: "water_level_switch", unit: "", precision: 0,
      reading: { status: "current", display: "Above low mark" }, assessment: { state: "ok", reason: "Low-water switch not triggered" },
      source: "", freshness: "16:00 · Example time" },
  ] }),
  at({ id: "ph-node-b", garden: "terrace", system: "strawberry-tower", name: "pH Node B", channels: [
    series("ph-b", "Reservoir pH B", "ph", "", 2,
      [6.25,6.28,6.24,6.23,6.22,6.18,6.18,6.15,6.15,6.14,6.10,6.10,6.12,6.12,6.14,6.14,6.18,6.20,6.15,6.16,6.18,6.17,6.18], within, ph),
  ] }),
  at({ id: "ec-node", garden: "terrace", system: "strawberry-tower", name: "EC Node", channels: [
    series("ec-tower", "EC", "ec", "mS/cm", 2,
      [1.32,1.31,1.33,1.34,1.37,1.36,1.38,1.39,1.38,1.4,1.36,1.35,1.36,1.36,1.35,1.35,1.39,1.38,1.40,1.43,1.40,1.43,1.42], within, bounds(1.1,1.7)),
  ] }),
  at({ id: "nft-node", garden: "terrace", system: "nft-lettuce", name: "NFT Node", channels: [
    series("nft-ph", "NFT pH", "ph", "", 2,
      [6.2,6.21,6.23,6.20,6.22,6.23,6.22,6.24,6.24,5.96,5.97,5.98,5.98,6,6.01,6,6.01,6.03,6.02,6.05,6.04,6.03,6.04], within, ph),
    series("nft-ec", "NFT EC", "ec", "mS/cm", 2,
      [1.27,1.28,1.31,1.34,1.36,1.38,1.4,1.46,null,1.13,1.14,1.15,1.16,1.15,1.16,1.15,1.16,1.18,1.17,1.19,1.18,1.18,1.18], within, bounds(0.8,1.4)),
  ] }),
  at({ id: "climate-node", garden: "terrace", system: null, name: "Climate Node", channels: [
    series("air-temp", "Air temperature", "air_temperature", "°C", 1,
      [25,22,20,19,19.5,20,20.3,21,21.2,21.4,22,22.4,22.6,23,23.1,23.2,23.5,23.4,23.8,24,null,24.1,24.2], within, bounds(18,28)),
    series("air-rh", "Air humidity", "relative_humidity", "%", 0,
      [54,57,64,69,72,69,67,65,66,64,62,60,61,60,59,57,58,60,59,61,60,62,61], neutral),
  ] }),
  at({ id: "terrace-camera", garden: "terrace", system: null, name: "Terrace Camera", channels: [], camera: true }),
  at({ id: "bed-node", garden: "backyard", system: "raised-bed", name: "Bed Node", channels: [
    series("soil-temp", "Soil temperature", "soil_temperature", "°C", 1,
      [14.3,14,12,11,12,15.2,15.1,13.4,13.5,13.6,13.7,13.8,13.8,13.9,14,14.1,14.2,14.2,14.3,14.4,14.5,14.5,14.6], within, bounds(8,24)),
    series("soil-moisture", "Soil moisture · relative", "soil_moisture", "%", 0,
      [39,37,35,34,32,31,31,30,30,30,29,28,null,44,43,41,41,40,40,39,null,38,38], neutral),
  ] }),
  at({ id: "weather-node", garden: "backyard", system: null, name: "Weather Node", channels: [
    series("yard-air", "Air temperature", "air_temperature", "°C", 1,
      [19,16,13,10,11,13,13.5,14,14.3,14.4,15,15.5,15.8,16,16.3,16.8,17,17.2,17.3,17.5,17.6,17.8,17.9], within, bounds(5,35)),
    series("yard-rh", "Air humidity", "relative_humidity", "%", 0,
      [70,73,81,86,88,84,86,82,80,81,80,78,77,76,76,75,75,74,74,73,73,72,72], neutral),
  ] }),
];

function entity(entity_type: JournalContextEntity["entity_type"], row: Target): JournalContextEntity {
  return { entity_type, entity_id: row.id, snapshot_name: row.name, current_name: row.name,
    availability: "available", ...(entity_type === "node" ? { registration_id: "example-" + row.id } : {}) };
}

function event(item_id: string, title: string, system: System, ago: number) {
  const g = gardens.find(g => g.id === system.garden)!;
  const stamp = iso(ago);
  return {
    item_id, title, body_preview: null, grow: null, media: [], allowed_actions: ["open"] as ["open"],
    time: { effective_date: "2026-06-18", effective_at: stamp, recorded_at: stamp,
      precision: "datetime" as const, timezone: exampleZone },
    context: { garden: entity("garden", g), system: entity("system", system), node: null, related: [] },
  };
}

function entry(id: string, title: string, system: System, ago: number,
  subtype: "nutrient_change" | "care", body: string): JournalItemDetail {
  return { ...event(id, title, system, ago), item_type: "entry", category: "activity",
    revision: 1, subtype, body, body_preview: body };
}

function closed(id: string, title: string, nodeId: string, channel: string, limit: number,
  trigger: number, value: number, end: number, closure: "measurement_recovered" | "rule_disabled"): JournalAlertItem {
  const n = nodes.find(n => n.id === nodeId)!;
  const system = systems.find(s => s.id === n.system)!;
  const item = event(id, title, system, trigger);
  const c = n.channels.find(c => c.id === channel)!;
  if (value <= limit || end >= trigger) throw new Error("Missing example evidence");
  return {
    ...item, item_type: "alert", category: "alert", subtype: "alert_episode", revision: null,
    time: { ...item.time, end_at: iso(end) }, context: { ...item.context, node: entity("node", n) },
    alert_episode: {
      alert_event_id: id, alert_rule_id: "example-rule-" + id, rule_name: title, measurement_id: channel,
      severity: "warning", trigger_value: value, opening_value: value,
      binding: { registration_id: "example-" + n.id, applied_version: 1,
        device_id: channel, measurement_id: channel, unit: c.unit },
      threshold_context: { operator: "gt", threshold_value: limit }, lifecycle_status: "resolved",
      resolution_source: "auto", closure_reason: closure, triggered_at: iso(trigger),
      last_triggered_at: iso(trigger), resolved_at: iso(end),
    },
  };
}

// A former, tighter rule on the raised bed was disabled at 10:15.
// It is distinct from the example's current 8–24 °C range.
const journal = [
  entry("demo-water", "Watered the raised bed", systems[2], 120, "care",
    "The top layer felt dry. I watered around the seedlings and checked the probe again half an hour later."),
  entry("demo-nutrients", "Changed the nutrient solution", systems[1], 235, "nutrient_change",
    "The EC had climbed since yesterday. I changed the solution and checked the channel after mixing."),
  closed("demo-nft-ec", "NFT EC above configured limit", "nft-node", "nft-ec", 1.4, 245, 1.46, 220, "measurement_recovered"),
  closed("demo-bed-rule", "Soil temperature above former limit", "bed-node", "soil-temp", 15, 360, 15.2, 345, "rule_disabled"),
] as const;

// Reuse for the demo bell, journal and evidence routes. A channel with no
// history cannot provide an example episode. Never consult the installation.
export function exampleHistory(devices: readonly Device[] = nodes) {
  return journal.filter(item => {
    if (item.item_type !== "alert") return true;
    const episode = item.alert_episode;
    const node = devices.find(n => n.id === item.context.node?.entity_id);
    const channel = node?.channels.find(c => c.id === episode.measurement_id);
    if (!node || node.garden !== item.context.garden?.entity_id || node.system !== item.context.system?.entity_id ||
        !channel || channel.reading.status === "waiting") return false;
    const points = channel.history?.points ?? [];
    if (episode.binding?.registration_id !== "example-" + node.id || episode.binding.unit !== channel.unit) return false;
    if (!points.some(p => p.v != null && p.t === Date.parse(episode.last_triggered_at) && p.v === episode.trigger_value)) return false;
    if (episode.closure_reason !== "measurement_recovered") return true;
    const high = episode.threshold_context?.threshold_value;
    const resolved = episode.resolved_at;
    return high != null && resolved != null && points.some(p =>
      p.t === Date.parse(resolved) && Number.isFinite(p.v) && p.v != null && p.v <= high);
  });
}
