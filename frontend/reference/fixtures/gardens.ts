/**
 * Deterministic FIXTURE ADAPTER for the P1 reference gallery.
 *
 * It stands in for the canonical hub adapter and authors, by hand, what
 * the hub would supply: assessments and reasons, limits, freshness and
 * history. Nothing here is computed from readings, and no parent
 * assessment is a rollup: every object judgment is written out per
 * scenario. In particular the "Not assessed" parents in the unassessed
 * scenario are authored fixture text, not a decision on UX O01.
 *
 * Fixture channels are examples (UX W02/03 acceptance fixture), not
 * claims about shipped hardware recipes. Nothing in this directory may be
 * imported by src/ (enforced by scripts/test-ds-v2-isolation.mjs).
 */
import type {
  ArtKind,
  AssessmentPresentation,
  CameraPresentation,
  HistoryPoint,
  MeasurementPresentation,
  ObjectCardPresentation,
  TechnicalFact,
} from "../../src/design-system";
import { FIXTURE_CAMERA_IMAGE } from "./cameraImage";

export const SCENARIOS = [
  { id: "normal", label: "Normal monitoring" },
  { id: "attention", label: "Needs attention" },
  { id: "critical", label: "Critical reading" },
  { id: "unassessed", label: "Unassessed (no limits)" },
  { id: "waiting", label: "Initial waiting" },
  { id: "overdue", label: "Overdue reading" },
  { id: "hub_unavailable", label: "Hub unavailable (historical values)" },
  { id: "calibration", label: "Calibration required" },
] as const;
export type ScenarioId = (typeof SCENARIOS)[number]["id"];

export const GARDENS = [
  { id: "terrace", label: "Terrace Garden" },
  { id: "backyard", label: "Backyard Garden" },
] as const;
export type GardenId = (typeof GARDENS)[number]["id"];

export type CameraOverride = "scenario" | "waiting" | "unavailable" | "stored";

export type GardenFixture = {
  id: GardenId;
  name: string;
  art: ArtKind;
  description: string;
  assessment: AssessmentPresentation;
  gardenCard: ObjectCardPresentation;
  systems: ObjectCardPresentation[];
  nodes: ObjectCardPresentation[];
  measurements: MeasurementPresentation[];
  facts: { title: string; facts: TechnicalFact[] };
  camera?: CameraPresentation;
  /** A system of this garden with no nodes yet, for the empty board. */
  emptySystemName: string;
};

/**
 * Fixed clock. Current samples sit in 5-minute slots 10:00–10:35 UTC and
 * "now" is 12 s after the last slot ("12 seconds ago").
 */
export const FIXTURE_TIME_ZONE = "UTC";
const T0 = Date.UTC(2026, 11, 8, 10, 0);
const SLOT = 5 * 60 * 1000;
export const FIXTURE_NOW = T0 + 7 * SLOT + 12_000;
/** Age of the retained reading in the overdue scenario ("Last reading 3 hours ago"). */
export const OVERDUE_AGE_MS = 3 * 60 * 60 * 1000;

function series(values: ReadonlyArray<number | null>): HistoryPoint[] {
  return values.map((v, i) => ({ t: T0 + i * SLOT, v }));
}

const LAST_35 = "Last 35 min";
const FRESH = "12 seconds ago";
const OK = (reason = "Within configured range"): AssessmentPresentation => ({ state: "ok", reason });
const NA = (reason: string): AssessmentPresentation => ({ state: "not_assessed", reason });
const ATTN = (reason: string): AssessmentPresentation => ({ state: "attention", reason });
const CRIT = (reason: string): AssessmentPresentation => ({ state: "critical", reason });

type Channel = MeasurementPresentation;

function current(display: string, value?: number) {
  return { status: "current" as const, display, value };
}

/* ---------------- Terrace Garden (W02/03 acceptance fixture) ---------------- */

function terraceChannels(): Channel[] {
  return [
    {
      id: "ph-a", name: "Reservoir pH A", kind: "ph", unit: "", precision: 2,
      reading: current("6.12", 6.12), assessment: OK(),
      source: "Reservoir Node · Strawberry Tower", freshness: FRESH,
      limits: { low: 5.5, high: 6.5, display: "5.5–6.5" },
      history: { points: series([5.98, 6.02, 6.05, null, 6.08, 6.1, 6.11, 6.12]), label: LAST_35 },
    },
    {
      id: "ph-b", name: "Reservoir pH B", kind: "ph", unit: "", precision: 2,
      reading: current("6.18", 6.18), assessment: OK(),
      source: "pH Node B · Strawberry Tower", freshness: FRESH,
      limits: { low: 5.5, high: 6.5, display: "5.5–6.5" },
      history: { points: series([6.14, 6.18, 6.2, 6.15, 6.16, 6.18, 6.17, 6.18]), label: LAST_35 },
    },
    {
      id: "ec-tower", name: "EC", kind: "ec", unit: "mS/cm", precision: 2,
      reading: current("1.42", 1.42), assessment: OK(),
      source: "EC Node · Strawberry Tower", freshness: FRESH,
      limits: { low: 1.1, high: 1.7, display: "1.1–1.7" },
      history: { points: series([1.35, 1.39, 1.38, 1.4, 1.43, 1.4, 1.43, 1.42]), label: LAST_35 },
    },
    {
      id: "water-temp", name: "Water temperature", kind: "water_temperature", unit: "°C", precision: 1,
      reading: current("21.8", 21.8), assessment: NA("No limits configured"),
      source: "Reservoir Node · Strawberry Tower", freshness: FRESH,
      history: { points: series([20.9, 21.1, 21.4, 21.5, 21.4, 21.6, 21.7, 21.8]), label: LAST_35 },
    },
    {
      // A qualified low-water switch, not continuous level sensing (W02/03).
      id: "water-level", name: "Reservoir low-water switch", kind: "water_level_switch", unit: "", precision: 0,
      reading: current("Above low mark"), assessment: OK("Low-water switch not triggered"),
      source: "Reservoir Node · Strawberry Tower", freshness: FRESH,
    },
    {
      id: "nft-ph", name: "NFT pH", kind: "ph", unit: "", precision: 2,
      reading: current("6.04", 6.04), assessment: OK(),
      source: "NFT Node · NFT Lettuce", freshness: "20 seconds ago",
      limits: { low: 5.5, high: 6.5, display: "5.5–6.5" },
      history: { points: series([6.0, 6.01, 6.03, 6.02, 6.05, 6.04, 6.03, 6.04]), label: LAST_35 },
    },
    {
      id: "nft-ec", name: "NFT EC", kind: "ec", unit: "mS/cm", precision: 2,
      reading: current("1.18", 1.18), assessment: OK(),
      source: "NFT Node · NFT Lettuce", freshness: "20 seconds ago",
      limits: { low: 0.8, high: 1.4, display: "0.8–1.4" },
      history: { points: series([1.15, 1.16, 1.18, 1.17, 1.19, 1.18, 1.18, 1.18]), label: LAST_35 },
    },
    {
      id: "air-temp", name: "Air temperature", kind: "air_temperature", unit: "°C", precision: 1,
      reading: current("24.2", 24.2), assessment: OK(),
      source: "Climate Node · Terrace Garden", freshness: "8 seconds ago",
      limits: { low: 18, high: 28, display: "18–28" },
      history: { points: series([23.2, 23.5, 23.4, 23.8, 24.0, null, 24.1, 24.2]), label: LAST_35 },
    },
    {
      id: "air-rh", name: "Air humidity", kind: "relative_humidity", unit: "%", precision: 0,
      reading: current("61", 61), assessment: NA("No limits configured"),
      source: "Climate Node · Terrace Garden", freshness: "8 seconds ago",
      history: { points: series([57, 58, 60, 59, 61, 60, 62, 61]), label: LAST_35 },
    },
  ];
}

/* ---------------- Backyard Garden (soil-based second fixture) ---------------- */

function backyardChannels(): Channel[] {
  return [
    {
      id: "soil-temp", name: "Soil temperature", kind: "soil_temperature", unit: "°C", precision: 1,
      reading: current("14.6", 14.6), assessment: OK(),
      source: "Bed Node · Raised Bed", freshness: "30 seconds ago",
      limits: { low: 8, high: 24, display: "8–24" },
      history: { points: series([14.1, 14.2, 14.2, 14.3, 14.4, 14.5, 14.5, 14.6]), label: LAST_35 },
    },
    {
      id: "soil-moisture", name: "Soil moisture", kind: "soil_moisture", unit: "%", precision: 0,
      reading: current("38", 38), assessment: NA("No limits configured"),
      source: "Bed Node · Raised Bed", freshness: "30 seconds ago",
      history: { points: series([41, 41, 40, 40, 39, null, 38, 38]), label: LAST_35 },
    },
    {
      id: "yard-air", name: "Air temperature", kind: "air_temperature", unit: "°C", precision: 1,
      reading: current("17.9", 17.9), assessment: OK(),
      source: "Weather Node · Backyard Garden", freshness: "15 seconds ago",
      limits: { low: 5, high: 35, display: "5–35" },
      history: { points: series([16.8, 17.0, 17.2, 17.3, 17.5, 17.6, 17.8, 17.9]), label: LAST_35 },
    },
    {
      id: "yard-rh", name: "Air humidity", kind: "relative_humidity", unit: "%", precision: 0,
      reading: current("72", 72), assessment: NA("No limits configured"),
      source: "Weather Node · Backyard Garden", freshness: "15 seconds ago",
      history: { points: series([75, 75, 74, 74, 73, 73, 72, 72]), label: LAST_35 },
    },
  ];
}

/* ---------------- Scenario transforms (authored, per channel) ---------------- */

type Focus = {
  channelId: string;
  attention: { display: string; value: number; tail: ReadonlyArray<number | null>; reason: string };
  critical: { display: string; value: number; tail: ReadonlyArray<number | null>; reason: string; criticalHigh: number };
  calibrationChannelId: string;
};

const TERRACE_FOCUS: Focus = {
  channelId: "ph-a",
  attention: { display: "6.84", value: 6.84, tail: [6.33, 6.4, null, 6.62, 6.76, 6.84], reason: "Above configured upper limit (6.5)" },
  critical: { display: "7.42", value: 7.42, tail: [6.33, 6.4, null, 6.82, 7.15, 7.42], reason: "Above configured critical limit (7.2)", criticalHigh: 7.2 },
  calibrationChannelId: "ec-tower",
};

const BACKYARD_FOCUS: Focus = {
  channelId: "soil-temp",
  attention: { display: "25.3", value: 25.3, tail: [22.0, 22.9, 23.6, 24.2, 24.8, 25.3], reason: "Above configured upper limit (24)" },
  critical: { display: "27.9", value: 27.9, tail: [23.4, 24.6, 25.9, 26.8, 27.4, 27.9], reason: "Above configured critical limit (27)", criticalHigh: 27 },
  calibrationChannelId: "soil-moisture",
};

function withTail(channel: Channel, tail: ReadonlyArray<number | null>): Channel["history"] {
  const head = (channel.history?.points ?? []).slice(0, 8 - tail.length).map((p) => p.v);
  return { points: series([...head, ...tail]), label: LAST_35 };
}

/**
 * The retained history of an overdue channel ends where its last reading
 * was taken, OVERDUE_AGE_MS before the current slots, and its label names
 * that window instead of "Last 35 min". Values and gaps are unchanged.
 */
function retainedHistory(history: Channel["history"]): Channel["history"] {
  if (!history) return undefined;
  const points = history.points.map((p) => ({ t: p.t - OVERDUE_AGE_MS, v: p.v }));
  const end = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: FIXTURE_TIME_ZONE })
    .format(points[points.length - 1].t);
  return { points, label: `35 min ending ${end} UTC` };
}

function applyScenario(channels: Channel[], focus: Focus, scenario: ScenarioId): Channel[] {
  return channels.map((channel): Channel => {
    const isFocus = channel.id === focus.channelId;
    switch (scenario) {
      case "attention":
        return isFocus
          ? { ...channel, reading: current(focus.attention.display, focus.attention.value), assessment: ATTN(focus.attention.reason), history: withTail(channel, focus.attention.tail) }
          : channel;
      case "critical":
        return isFocus
          ? {
              ...channel,
              reading: current(focus.critical.display, focus.critical.value),
              assessment: CRIT(focus.critical.reason),
              limits: { ...channel.limits!, criticalHigh: focus.critical.criticalHigh },
              history: withTail(channel, focus.critical.tail),
            }
          : channel;
      case "unassessed":
        return { ...channel, limits: undefined, assessment: NA("No limits configured") };
      case "waiting":
        return { ...channel, reading: { status: "waiting" }, assessment: NA("Waiting for first reading"), freshness: "Never reported", history: undefined };
      case "overdue":
        return isFocus && channel.reading.status === "current"
          ? { ...channel, reading: { status: "overdue", lastKnown: { display: channel.reading.display } }, assessment: ATTN("Expected reading overdue"), freshness: "Last reading 3 hours ago", history: retainedHistory(channel.history) }
          : channel;
      case "hub_unavailable": {
        // Built on the attention variant: the unresolved alert is retained
        // as history, and nothing looks calm or current.
        const base = isFocus
          ? { ...channel, reading: current(focus.attention.display, focus.attention.value), history: withTail(channel, focus.attention.tail) }
          : channel;
        const lastKnown = base.reading.status === "current" ? { display: base.reading.display } : undefined;
        return {
          ...base,
          reading: { status: "unavailable", lastKnown },
          assessment: NA(isFocus ? "Current state unknown · last known alert unresolved" : "Current evidence unavailable"),
          freshness: "Last known · 12 seconds before disconnect",
        };
      }
      case "calibration":
        return channel.id === focus.calibrationChannelId
          ? { ...channel, reading: { status: "calibration_required" }, assessment: ATTN("Calibration required"), freshness: "Raw sensor data received", history: undefined }
          : channel;
      default:
        return channel;
    }
  });
}

/* ---------------- Authored object assessments ---------------- */

type ObjectAssessments = { garden: AssessmentPresentation; focusSystem: AssessmentPresentation; focusNode: AssessmentPresentation; others: AssessmentPresentation };

function objectAssessments(garden: GardenId, scenario: ScenarioId): ObjectAssessments {
  const terrace = garden === "terrace";
  const channel = terrace ? "pH A" : "Soil temperature";
  const calibrated = terrace ? "EC Node" : "Bed Node";
  switch (scenario) {
    case "attention":
      return { garden: ATTN(`${terrace ? "Strawberry Tower" : "Raised Bed"} · ${channel} above limit`), focusSystem: ATTN(`${channel} above configured limit`), focusNode: ATTN(`${channel} above configured limit`), others: OK("Expected monitoring is working") };
    case "critical":
      return { garden: CRIT(`${terrace ? "Strawberry Tower" : "Raised Bed"} · ${channel} above critical limit`), focusSystem: CRIT(`${channel} above critical limit`), focusNode: CRIT(`${channel} above critical limit`), others: OK("Expected monitoring is working") };
    case "unassessed":
      return { garden: NA("No limits configured"), focusSystem: NA("No limits configured"), focusNode: NA("No limits configured"), others: NA("No limits configured") };
    case "waiting":
      return { garden: NA("Waiting for first readings"), focusSystem: NA("Waiting for first readings"), focusNode: NA("Waiting for first reading"), others: NA("Waiting for first reading") };
    case "overdue":
      return { garden: ATTN(`${channel} reading overdue`), focusSystem: ATTN(`${channel} reading overdue`), focusNode: ATTN("Expected reading overdue"), others: OK("Expected monitoring is working") };
    case "hub_unavailable":
      return { garden: NA(`Hub unavailable · last known ${channel} alert unresolved`), focusSystem: NA("Hub unavailable · current state unknown"), focusNode: NA("Hub unavailable · current state unknown"), others: NA("Hub unavailable · current state unknown") };
    case "calibration":
      return { garden: ATTN(`${calibrated} needs calibration`), focusSystem: ATTN(`${calibrated} needs calibration`), focusNode: OK("Expected monitoring is working"), others: OK("Expected monitoring is working") };
    default:
      return { garden: OK("Expected monitoring is working"), focusSystem: OK("Expected monitoring is working"), focusNode: OK("Expected monitoring is working"), others: OK("Expected monitoring is working") };
  }
}

function factsFor(scenario: ScenarioId, nodeName: string, nodeId: string): { title: string; facts: TechnicalFact[] } {
  const unavailable = scenario === "hub_unavailable";
  return {
    title: `Technical facts · ${nodeName}`,
    facts: [
      { label: "Connectivity", value: unavailable ? "Unknown (hub unavailable)" : "Online" },
      { label: "Last contact", value: unavailable ? "Before hub disconnect" : scenario === "waiting" ? "4 s ago" : "12 s ago" },
      { label: "Wi-Fi signal", value: unavailable ? "Unknown" : "−62 dBm" },
      { label: "Firmware", value: "0.2.2 (fixture)" },
      { label: "Power policy", value: "Wired" },
      { label: "Node ID", value: nodeId, mono: true },
    ],
  };
}

function cameraFor(scenario: ScenarioId, override: CameraOverride): CameraPresentation {
  const status = override !== "scenario" ? override
    : scenario === "waiting" ? "waiting"
      : scenario === "hub_unavailable" ? "unavailable"
        : "stored";
  const state: CameraPresentation["state"] = status === "stored"
    ? { status: "stored", src: FIXTURE_CAMERA_IMAGE, alt: "Fixture illustration standing in for a stored Terrace snapshot", capturedLabel: "10:30 (fixture)" }
    : status === "unavailable"
      ? { status: "unavailable", reason: scenario === "hub_unavailable" ? "Hub unavailable; no current capture state." : "Fixture capture failure; no current image." }
      : { status: "waiting" };
  return { name: "Terrace Camera", context: "Garden direct", state };
}

function card(id: string, kind: ObjectCardPresentation["kind"], name: string, context: string, art: ArtKind, assessment: AssessmentPresentation, preview?: ObjectCardPresentation["preview"]): ObjectCardPresentation {
  // No href: canonical object destinations arrive with P2 navigation, so
  // the cards stay static rather than linking to nowhere.
  return { id, kind, name, context, art, assessment, preview };
}

function previewOf(channels: Channel[], id: string, label: string): ObjectCardPresentation["preview"] {
  const reading = channels.find((c) => c.id === id)?.reading;
  const unit = channels.find((c) => c.id === id)?.unit;
  if (!reading) return undefined;
  if (reading.status === "current") return { label, value: `${reading.display}${unit ? ` ${unit}` : ""}` };
  if ((reading.status === "overdue" || reading.status === "unavailable") && reading.lastKnown) {
    return { label: `${label} (last known)`, value: `${reading.lastKnown.display}${unit ? ` ${unit}` : ""}` };
  }
  return { label, value: "—" };
}

export function buildGarden(id: GardenId, scenario: ScenarioId, cameraOverride: CameraOverride = "scenario"): GardenFixture {
  const a = objectAssessments(id, scenario);
  const connectivity = scenario === "hub_unavailable" ? "Unknown" : "Online";
  if (id === "terrace") {
    const measurements = applyScenario(terraceChannels(), TERRACE_FOCUS, scenario);
    return {
      id, name: "Terrace Garden", art: "garden_hydro",
      description: "2 systems · 6 nodes · Hydroponic fixture",
      assessment: a.garden,
      gardenCard: card("terrace", "garden", "Terrace Garden", "2 systems · 6 nodes", "garden_hydro", a.garden, previewOf(measurements, "air-temp", "Air temperature")),
      systems: [
        card("strawberry-tower", "system", "Strawberry Tower", "Terrace Garden · 3 nodes", "tower", a.focusSystem, previewOf(measurements, "ph-a", "pH A")),
        card("nft-lettuce", "system", "NFT Lettuce", "Terrace Garden · 1 node", "nft", a.others, previewOf(measurements, "nft-ph", "pH")),
      ],
      nodes: [
        card("reservoir-node", "node", "Reservoir Node", "Strawberry Tower · ESP32 DevKit", "node", a.focusNode, { label: "Connectivity", value: connectivity }),
        card("ec-node", "node", "EC Node", "Strawberry Tower · ESP32 DevKit", "node", scenario === "calibration" ? ATTN("Calibration required") : a.others, { label: "Connectivity", value: connectivity }),
        card("climate-node", "node", "Climate Node", "Terrace Garden · direct node · board not reported", "node_generic", a.others, { label: "Connectivity", value: connectivity }),
      ],
      measurements,
      facts: factsFor(scenario, "Reservoir Node", "90723C"),
      camera: cameraFor(scenario, cameraOverride),
      emptySystemName: "Herb Shelf (new system, no nodes yet)",
    };
  }
  const measurements = applyScenario(backyardChannels(), BACKYARD_FOCUS, scenario);
  return {
    id, name: "Backyard Garden", art: "garden_soil",
    description: "1 system · 2 nodes · Soil-based fixture",
    assessment: a.garden,
    gardenCard: card("backyard", "garden", "Backyard Garden", "1 system · 2 nodes", "garden_soil", a.garden, previewOf(measurements, "yard-air", "Air temperature")),
    systems: [
      card("raised-bed", "system", "Raised Bed", "Backyard Garden · 1 node", "raised_bed", a.focusSystem, previewOf(measurements, "soil-temp", "Soil temperature")),
    ],
    nodes: [
      card("bed-node", "node", "Bed Node", "Raised Bed · ESP32 DevKit", "node", scenario === "calibration" ? ATTN("Calibration required") : a.focusNode, { label: "Connectivity", value: connectivity }),
      card("weather-node", "node", "Weather Node", "Backyard Garden · direct node", "node", a.others, { label: "Connectivity", value: connectivity }),
    ],
    measurements,
    facts: factsFor(scenario, "Bed Node", "4F21A0"),
    camera: undefined,
    emptySystemName: "Compost Corner (new system, no nodes yet)",
  };
}

/* ---------------- P2 connected reference: shared access (additive) ----------------
   The connected Daily Experience (reference/daily) composes the same authored
   channels, scenario transforms, object judgments, facts and camera states.
   These exports change nothing above. */

export type { ObjectAssessments };

/** Authored channels of one Garden under one scenario. */
export function scenarioChannels(id: GardenId, scenario: ScenarioId): MeasurementPresentation[] {
  return id === "terrace"
    ? applyScenario(terraceChannels(), TERRACE_FOCUS, scenario)
    : applyScenario(backyardChannels(), BACKYARD_FOCUS, scenario);
}

/** Authored object judgments (not a rollup) of one Garden under one scenario. */
export function scenarioAssessments(id: GardenId, scenario: ScenarioId): ObjectAssessments {
  return objectAssessments(id, scenario);
}

export { cameraFor, factsFor, previewOf };
