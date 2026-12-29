/**
 * Deterministic FIXTURE WORLD for the P2 connected Daily Experience.
 *
 * It extends the P1 fixture adapter (../fixtures/gardens.ts) with the
 * physical topology Garden → optional System → Node → Measurement (UX S01)
 * and with whole-hub scenarios in which each Garden has its own state. As
 * in P1, everything a hub would supply is AUTHORED here: object
 * judgments and reasons, welcome tone and copy, bell summary and Alert
 * Episodes. Nothing is computed from readings and no parent judgment is a
 * rollup (UX S03/O01 stays open). Channel values come unchanged from P1.
 *
 * Reference only: no hub connection, no device command, no configuration
 * write. Route strings are reference-only too (UX N01: exact routes OPEN).
 */
import type {
  ArtKind,
  AssessmentPresentation,
  AttentionItemPresentation,
  AttentionSummary,
  CameraPresentation,
  HubConnectivity,
  MeasurementPresentation,
  ObjectCardPresentation,
  TechnicalFact,
  WelcomeGardenPresentation,
  WelcomeLanguageInput,
  WelcomePill,
  WelcomeTone,
} from "../../src/design-system";
import { welcomeActionLabel, welcomeExplanation } from "../../src/design-system";
import {
  cameraFor,
  factsFor,
  scenarioAssessments,
  scenarioChannels,
  type GardenId,
  type ScenarioId,
} from "../fixtures/gardens";

/* ---------------- Scenarios (whole hub) ---------------- */

export const WORLD_SCENARIOS = [
  { id: "normal", label: "Normal monitoring", gardens: { terrace: "normal", backyard: "normal" } },
  { id: "attention", label: "Terrace needs attention (pH A vs pH B)", gardens: { terrace: "attention", backyard: "normal" } },
  { id: "critical", label: "Critical in Terrace, Backyard calm", gardens: { terrace: "critical", backyard: "normal" } },
  { id: "missing", label: "Missing evidence (overdue pH A, Backyard waiting)", gardens: { terrace: "overdue", backyard: "waiting" } },
  { id: "hub_unavailable", label: "Hub unavailable (last known only)", gardens: { terrace: "hub_unavailable", backyard: "hub_unavailable" } },
] as const satisfies ReadonlyArray<{ id: string; label: string; gardens: Record<GardenId, ScenarioId> }>;
export type WorldScenarioId = (typeof WORLD_SCENARIOS)[number]["id"];

/* ---------------- Topology (static) ---------------- */

type NodeSpec = {
  id: string;
  name: string;
  /** A fixture Garden here; any Garden id in the P3 installation world. */
  gardenId: string;
  systemId?: string;
  art: ArtKind;
  board: string;
  hardwareId: string;
  channelIds: readonly string[];
  camera?: boolean;
};

const SYSTEMS = [
  { id: "strawberry-tower", name: "Strawberry Tower", gardenId: "terrace", art: "tower", focus: true },
  { id: "nft-lettuce", name: "NFT Lettuce", gardenId: "terrace", art: "nft", focus: false },
  { id: "raised-bed", name: "Raised Bed", gardenId: "backyard", art: "raised_bed", focus: true },
] as const;

const NODES: readonly NodeSpec[] = [
  { id: "reservoir-node", name: "Reservoir Node", gardenId: "terrace", systemId: "strawberry-tower", art: "node", board: "ESP32 DevKit (reported)", hardwareId: "90723C", channelIds: ["ph-a", "water-temp", "water-level"] },
  { id: "ph-node-b", name: "pH Node B", gardenId: "terrace", systemId: "strawberry-tower", art: "node", board: "ESP32 DevKit (reported)", hardwareId: "90724A", channelIds: ["ph-b"] },
  { id: "ec-node", name: "EC Node", gardenId: "terrace", systemId: "strawberry-tower", art: "node", board: "ESP32 DevKit (reported)", hardwareId: "3A11F0", channelIds: ["ec-tower"] },
  { id: "nft-node", name: "NFT Node", gardenId: "terrace", systemId: "nft-lettuce", art: "node", board: "ESP32 DevKit (reported)", hardwareId: "5C02B7", channelIds: ["nft-ph", "nft-ec"] },
  { id: "climate-node", name: "Climate Node", gardenId: "terrace", art: "node_generic", board: "Not reported", hardwareId: "71E4C9", channelIds: ["air-temp", "air-rh"] },
  { id: "terrace-camera", name: "Terrace Camera", gardenId: "terrace", art: "node_camera", board: "ESP32-CAM (reported)", hardwareId: "C4A012", channelIds: [], camera: true },
  { id: "bed-node", name: "Bed Node", gardenId: "backyard", systemId: "raised-bed", art: "node", board: "ESP32 DevKit (reported)", hardwareId: "4F21A0", channelIds: ["soil-temp", "soil-moisture"] },
  { id: "weather-node", name: "Weather Node", gardenId: "backyard", art: "node", board: "ESP32 DevKit (reported)", hardwareId: "2B9D55", channelIds: ["yard-air", "yard-rh"] },
];

const FOCUS_NODE: Record<GardenId, string> = { terrace: "reservoir-node", backyard: "bed-node" };
/**
 * The channel each Garden's authored scenario is about, and the supported
 * next step for it (what to check). Authored, like every judgment here.
 */
const FOCUS_CHANNEL: Record<GardenId, { channelId: string; systemId: string; check: string }> = {
  terrace: { channelId: "ph-a", systemId: "strawberry-tower", check: "reservoir" },
  backyard: { channelId: "soil-temp", systemId: "raised-bed", check: "raised bed" },
};
const GARDEN_META: Record<GardenId, { name: string; art: ArtKind; description: string }> = {
  terrace: { name: "Terrace Garden", art: "garden_hydro", description: "2 systems · 6 nodes · Hydroponic fixture" },
  backyard: { name: "Backyard Garden", art: "garden_soil", description: "1 system · 2 nodes · Soil-based fixture" },
};
const GARDEN_ORDER: readonly GardenId[] = ["terrace", "backyard"];

/* ---------------- Routes (reference-only strings) ---------------- */

export type BoardQuery = { tab?: string; focus?: string; compare?: string };

export function objectHref(kind: "gardens" | "systems" | "nodes", id: string, query: BoardQuery = {}): string {
  const params = new URLSearchParams();
  if (query.tab) params.set("tab", query.tab);
  if (query.focus) params.set("focus", query.focus);
  if (query.compare) params.set("compare", query.compare);
  const q = params.toString();
  return `#/${kind}/${id}${q ? `?${q}` : ""}`;
}

/** Contextual measurement evidence: the owning Node's Measurements, focused. */
export function evidenceHref(nodeId: string, channelId: string): string {
  return objectHref("nodes", nodeId, { tab: "measurements", focus: channelId });
}

/* ---------------- World records ---------------- */

export type ConfigSection = { title: string; rows: readonly TechnicalFact[] };

export type NodeRecord = NodeSpec & {
  assessment: AssessmentPresentation;
  card: ObjectCardPresentation;
  /**
   * All technical facts (`facts`), split for Node Overview into the
   * everyday ones (`summary`: connectivity, last contact, power, and any
   * actionable problem) and diagnostic ones (`details`). Same values.
   */
  facts: { title: string; facts: TechnicalFact[]; summary: TechnicalFact[]; details: TechnicalFact[] };
  config: readonly ConfigSection[];
  cameraView?: CameraPresentation;
  /** A receipt could be genuine: hub connected and a current reading exists. */
  receiptCapable: boolean;
};

export type SystemRecord = {
  id: string;
  name: string;
  gardenId: string;
  art: ArtKind;
  assessment: AssessmentPresentation;
  card: ObjectCardPresentation;
  nodeIds: readonly string[];
};

export type GardenRecord = {
  /** A fixture Garden here; any Garden id in the P3 installation world. */
  id: string;
  name: string;
  art: ArtKind;
  description: string;
  assessment: AssessmentPresentation;
  welcome: WelcomeGardenPresentation;
  systemIds: readonly string[];
  directNodeIds: readonly string[];
  /** Garden-level camera and the Node that provides it. */
  camera?: { nodeId: string; view: CameraPresentation };
};

export type World = {
  /** A P2 fixture scenario, or the P3 installation projection. */
  scenario: WorldScenarioId | "installation";
  hub: HubConnectivity;
  attentionSummary: AttentionSummary;
  /** Alert Episodes as the hub would project them; independent of any selection. */
  attention: readonly AttentionItemPresentation[];
  /** Where alerting is incomplete, e.g. a Garden still waiting for first readings. */
  coverage: readonly string[];
  gardens: readonly GardenRecord[];
  systems: ReadonlyMap<string, SystemRecord>;
  nodes: ReadonlyMap<string, NodeRecord>;
  measurements: ReadonlyMap<string, MeasurementPresentation>;
  /** Channel id → owning Node id (provenance). */
  owner: ReadonlyMap<string, string>;
};

/** Facts Node Overview shows directly; the others sit under Technical details. */
const SUMMARY_FACTS = new Set(["Connectivity", "Last contact", "Power policy"]);
export const isSummaryFact = (f: TechnicalFact) => SUMMARY_FACTS.has(f.label) || !!f.actionable;

const NA = (reason: string): AssessmentPresentation => ({ state: "not_assessed", reason });

/* ---------------- Welcome (UX W01.1) ---------------- */

/** Canonical reason per authored Garden scenario; the words come from the DS templates. */
const WELCOME_CANON: Partial<Record<ScenarioId, { tone: WelcomeTone; reason: WelcomeLanguageInput["reason"] }>> & { normal: { tone: WelcomeTone; reason: WelcomeLanguageInput["reason"] } } = {
  normal: { tone: "calm", reason: "none" },
  attention: { tone: "attention", reason: "above_configured_range" },
  critical: { tone: "critical", reason: "above_critical_limit" },
  overdue: { tone: "attention", reason: "reading_overdue" },
  waiting: { tone: "waiting", reason: "awaiting_first_readings" },
  hub_unavailable: { tone: "unknown", reason: "hub_unavailable" },
};

function welcomeFor(
  id: GardenId,
  scenario: ScenarioId,
  assessment: AssessmentPresentation,
  nodeCount: number,
  channels: readonly MeasurementPresentation[],
): WelcomeGardenPresentation {
  const canon = WELCOME_CANON[scenario] ?? WELCOME_CANON.normal;
  const focus = FOCUS_CHANNEL[id];
  const input: WelcomeLanguageInput = {
    reason: scenario === "normal" && assessment.state === "ok" && nodeCount > 0 &&
      channels.some(c => c.assessment.state === "ok" && c.reading.status === "current")
      ? "garden_clear" : canon.reason,
    measurement: channels.find((c) => c.id === focus.channelId)?.name,
    place: canon.reason === "awaiting_first_readings" ? GARDEN_META[id].name : SYSTEMS.find((s) => s.id === focus.systemId)?.name,
    overdue: canon.reason === "reading_overdue" ? "about 3 hours" : undefined,
    check: focus.check,
    lastKnownOpen: canon.reason === "hub_unavailable",
  };
  const online = { label: `${nodeCount} nodes online` };
  const pills: Partial<Record<ScenarioId, WelcomePill[]>> & { normal: WelcomePill[] } = {
    normal: [{ label: "Monitoring active", state: "ok" }, online],
    attention: [{ label: "1 active alert", state: "attention" }, online],
    critical: [{ label: "1 critical alert", state: "critical" }, online],
    overdue: [{ label: "1 reading overdue", state: "attention" }, online],
    waiting: [{ label: "Not assessed yet", state: "not_assessed" }, { label: `${nodeCount} nodes connected` }],
    hub_unavailable: [{ label: "Current state unknown", state: "not_assessed" }, { label: "Last known alert unresolved" }],
  };
  const actionLabel = welcomeActionLabel(input);
  const ownerNode = NODES.find((n) => n.channelIds.includes(focus.channelId))!;
  return {
    id,
    name: GARDEN_META[id].name,
    art: GARDEN_META[id].art,
    assessment,
    tone: canon.tone,
    explanation: welcomeExplanation(input),
    pills: pills[scenario] ?? pills.normal,
    href: objectHref("gardens", id),
    action: actionLabel ? { label: actionLabel, href: evidenceHref(ownerNode.id, focus.channelId) } : undefined,
  };
}

/* ---------------- Authored Alert Episodes (UX W10C) ---------------- */

const CLOSED: readonly AttentionItemPresentation[] = [
  {
    id: "ep-nft-ec-0605",
    severity: "attention",
    status: "closed",
    title: "NFT EC above configured limit",
    reason: "Reading returned within the configured range.",
    gardenId: "terrace",
    context: "Terrace Garden · NFT Lettuce · NFT Node · NFT EC",
    affected: "NFT Lettuce · Terrace Garden",
    evidence: "Peak 1.46 mS/cm · upper limit 1.4",
    timeLabel: "Opened 05:40 · closed 06:05 UTC",
    when: "06:05 UTC",
    closure: "Recovered: later readings were within the configured range.",
    closureKind: "recovered",
    measurementId: "nft-ec",
    evidenceHref: evidenceHref("nft-node", "nft-ec"),
  },
  {
    id: "ep-soil-temp-rule",
    severity: "attention",
    status: "closed",
    title: "Soil temperature above configured limit",
    reason: "The alert rule was disabled while the episode was open.",
    gardenId: "backyard",
    context: "Backyard Garden · Raised Bed · Bed Node · Soil temperature",
    affected: "Raised Bed · Backyard Garden",
    timeLabel: "Opened 04:10 · closed 04:52 UTC",
    when: "04:52 UTC",
    closure: "Rule disabled. This is not evidence that the condition recovered.",
    closureKind: "rule_disabled",
    measurementId: "soil-temp",
    evidenceHref: evidenceHref("bed-node", "soil-temp"),
  },
];

/** Authored alerting coverage: a Garden without readings cannot raise alerts yet. */
function coverageFor(scenario: WorldScenarioId): string[] {
  return scenario === "missing" ? ["Backyard Garden is waiting for its first readings, so it can't raise alerts yet."] : [];
}

function attentionFor(scenario: WorldScenarioId): { summary: AttentionSummary; items: AttentionItemPresentation[] } {
  const phA = {
    gardenId: "terrace",
    context: "Terrace Garden · Strawberry Tower · Reservoir Node · Reservoir pH A",
    affected: "Strawberry Tower · Terrace Garden",
    measurementId: "ph-a",
    evidenceHref: evidenceHref("reservoir-node", "ph-a"),
  };
  switch (scenario) {
    case "attention":
      return {
        summary: { state: "attention", label: "Terrace Garden needs attention" },
        items: [{ id: "ep-ph-a", severity: "attention", status: "active", title: "Reservoir pH A above configured limit", reason: "Above configured upper limit (6.5).", evidence: "6.84 · upper limit 6.5", timeLabel: "Since 10:25 UTC", when: "Since 10:25 UTC", ...phA }, ...CLOSED],
      };
    case "critical":
      return {
        summary: { state: "critical", label: "critical alert in Terrace Garden" },
        items: [{ id: "ep-ph-a", severity: "critical", status: "active", title: "Reservoir pH A above critical limit", reason: "Above configured critical limit (7.2).", evidence: "7.42 · critical limit 7.2", timeLabel: "Critical since 10:35 UTC · above upper limit since 10:25 UTC", when: "Since 10:35 UTC", ...phA }, ...CLOSED],
      };
    case "missing":
      return {
        summary: { state: "attention", label: "Terrace Garden needs attention" },
        items: [{ id: "ep-ph-a-overdue", severity: "attention", status: "active", title: "Reservoir pH A reading overdue", reason: "Expected reading overdue.", evidence: "Last reading 6.12 at 07:35 UTC", timeLabel: "No reading for about 3 hours", when: "About 3 hours overdue", ...phA }, ...CLOSED],
      };
    case "hub_unavailable":
      // Both Gardens' fixtures retain an unresolved alert from before the
      // disconnect (the P1 hub_unavailable variant builds on the attention
      // variant), so the panel lists both episodes as last known.
      return {
        summary: { state: "unknown", label: "current assessment unavailable, hub unavailable" },
        items: [
          { id: "ep-ph-a", severity: "attention", status: "last_known", title: "Reservoir pH A above configured limit", reason: "Unresolved when the hub became unavailable; current state unknown.", evidence: "Last known 6.84 · upper limit 6.5", timeLabel: "Open since 10:25 UTC", when: "Open since 10:25 UTC", ...phA },
          {
            id: "ep-soil-temp",
            severity: "attention",
            status: "last_known",
            title: "Soil temperature above configured limit",
            reason: "Unresolved when the hub became unavailable; current state unknown.",
            gardenId: "backyard",
            context: "Backyard Garden · Raised Bed · Bed Node · Soil temperature",
            affected: "Raised Bed · Backyard Garden",
            evidence: "Last known 25.3 °C · upper limit 24",
            timeLabel: "Open since 10:25 UTC · rule re-enabled after the 04:52 closure",
            when: "Open since 10:25 UTC",
            measurementId: "soil-temp",
            evidenceHref: evidenceHref("bed-node", "soil-temp"),
          },
          ...CLOSED,
        ],
      };
    default:
      return { summary: { state: "none", label: "no active alerts in current evidence" }, items: [...CLOSED] };
  }
}

/* ---------------- Builder ---------------- */

function configFor(spec: NodeSpec, gardenName: string, systemName: string | undefined, channels: MeasurementPresentation[], facts: TechnicalFact[]): ConfigSection[] {
  const fact = (label: string) => facts.find((f) => f.label === label)?.value ?? "Not reported";
  const sections: ConfigSection[] = [
    {
      title: "Identity and assignment",
      rows: [
        { label: "Name", value: spec.name },
        { label: "Garden", value: gardenName },
        { label: "System", value: systemName ?? "None · direct Garden node" },
        { label: "Board profile", value: spec.board },
        { label: "Node ID", value: spec.hardwareId, mono: true },
      ],
    },
  ];
  if (channels.length > 0) {
    sections.push({
      title: "Sensor channels",
      rows: channels.map((c) => ({ label: c.name, value: c.limits ? `Limits ${c.limits.display}${c.unit ? ` ${c.unit}` : ""}` : "No limits configured" })),
    });
  }
  if (spec.camera) {
    sections.push({ title: "Camera", rows: [{ label: "Snapshots", value: "Stored on the hub (fixture)" }, { label: "Live view", value: "Not part of this reference" }] });
  }
  sections.push({
    title: "Firmware and power",
    rows: [
      { label: "Firmware", value: fact("Firmware") },
      { label: "Power policy", value: fact("Power policy") },
      { label: "Applied configuration", value: "Revision 3 (fixture)" },
    ],
  });
  return sections;
}

/** Builds the whole fixture world for one scenario. Pure and deterministic. */
export function buildWorld(scenario: WorldScenarioId): World {
  const spec = WORLD_SCENARIOS.find((s) => s.id === scenario) ?? WORLD_SCENARIOS[0];
  const hub: HubConnectivity = scenario === "hub_unavailable" ? "unavailable" : "connected";
  const measurements = new Map<string, MeasurementPresentation>();
  const owner = new Map<string, string>();
  const systems = new Map<string, SystemRecord>();
  const nodes = new Map<string, NodeRecord>();
  const gardens: GardenRecord[] = [];
  const { summary, items } = attentionFor(scenario);

  for (const gardenId of GARDEN_ORDER) {
    const gs: ScenarioId = spec.gardens[gardenId];
    const a = scenarioAssessments(gardenId, gs);
    const channels = scenarioChannels(gardenId, gs);
    channels.forEach((c) => measurements.set(c.id, c));
    const meta = GARDEN_META[gardenId];
    const gardenNodes = NODES.filter((n) => n.gardenId === gardenId);
    const connectivity = hub === "connected" ? "Online" : "Unknown";

    for (const n of gardenNodes) {
      n.channelIds.forEach((id) => owner.set(id, n.id));
      const own = channels.filter((c) => n.channelIds.includes(c.id));
      const assessment = n.camera
        ? hub === "connected" ? NA("Camera only · media is evidence, not an assessed measurement") : NA("Hub unavailable · current state unknown")
        : n.id === FOCUS_NODE[gardenId] ? a.focusNode : a.others;
      const system = SYSTEMS.find((s) => s.id === n.systemId);
      const baseFacts = factsFor(gs, n.name, n.hardwareId);
      const all: TechnicalFact[] = [{ label: "Board", value: n.board }, ...baseFacts.facts];
      const facts = { title: `Technical facts · ${n.name}`, facts: all, summary: all.filter(isSummaryFact), details: all.filter((f) => !isSummaryFact(f)) };
      const cameraView = n.camera ? { ...cameraFor(gs, "scenario"), name: n.name, context: "Garden direct · stored snapshots" } : undefined;
      nodes.set(n.id, {
        ...n,
        assessment,
        card: {
          id: n.id,
          kind: "node",
          name: n.name,
          context: `${system ? system.name : `${meta.name} · direct node`} · ${n.camera ? "camera" : `${n.channelIds.length} ${n.channelIds.length === 1 ? "channel" : "channels"}`}`,
          art: n.art,
          assessment,
          preview: { label: "Connectivity", value: connectivity },
          href: objectHref("nodes", n.id),
        },
        facts,
        config: configFor(n, meta.name, system?.name, own, facts.facts),
        cameraView,
        receiptCapable: hub === "connected" && !n.camera && own.some((c) => c.reading.status === "current"),
      });
    }

    const gardenSystems = SYSTEMS.filter((s) => s.gardenId === gardenId);
    for (const s of gardenSystems) {
      const assessment = s.focus ? a.focusSystem : a.others;
      const nodeIds = gardenNodes.filter((n) => n.systemId === s.id).map((n) => n.id);
      const channelCount = gardenNodes.filter((n) => n.systemId === s.id).reduce((sum, n) => sum + n.channelIds.length, 0);
      // O03 summary policy (provisional): an open or last-known episode on
      // one of the System's channels supplies the card's evidence; without
      // one the card shows System facts and the assessment, never a reading
      // picked to fill space.
      const open = items.find((i) => i.status !== "closed" && i.measurementId && nodeIds.includes(owner.get(i.measurementId) ?? ""));
      const openChannel = open?.measurementId ? channels.find((c) => c.id === open.measurementId) : undefined;
      systems.set(s.id, {
        id: s.id,
        name: s.name,
        gardenId,
        art: s.art,
        assessment,
        nodeIds,
        card: {
          id: s.id,
          kind: "system",
          name: s.name,
          context: `${nodeIds.length} ${nodeIds.length === 1 ? "node" : "nodes"} · ${channelCount} ${channelCount === 1 ? "channel" : "channels"}`,
          art: s.art,
          assessment,
          preview: open?.evidence && openChannel ? { label: openChannel.name, value: open.evidence } : undefined,
          href: objectHref("systems", s.id),
        },
      });
    }

    const cameraNode = gardenNodes.find((n) => n.camera && !n.systemId);
    gardens.push({
      id: gardenId,
      name: meta.name,
      art: meta.art,
      description: meta.description,
      assessment: a.garden,
      welcome: welcomeFor(gardenId, gs, a.garden, gardenNodes.length, channels),
      systemIds: gardenSystems.map((s) => s.id),
      directNodeIds: gardenNodes.filter((n) => !n.systemId).map((n) => n.id),
      camera: cameraNode ? { nodeId: cameraNode.id, view: nodes.get(cameraNode.id)!.cameraView! } : undefined,
    });
  }

  return deepFreeze({ scenario, hub, attentionSummary: summary, attention: items, coverage: coverageFor(scenario), gardens, systems, nodes, measurements, owner });
}

/** The reference never mutates the world; freezing makes any attempt fail loudly. */
function deepFreeze<T>(value: T): T {
  if (value && typeof value === "object" && !Object.isFrozen(value)) {
    if (value instanceof Map) value.forEach((v) => deepFreeze(v));
    else Object.values(value).forEach((v) => deepFreeze(v));
    Object.freeze(value);
  }
  return value;
}

/* ---------------- Scope queries (ownership, not aggregation) ---------------- */

export function gardenOf(world: World, id: string): GardenRecord | undefined {
  return world.gardens.find((g) => g.id === id);
}

export function channelsOfNodes(world: World, nodeIds: readonly string[]): MeasurementPresentation[] {
  return nodeIds.flatMap((id) => world.nodes.get(id)?.channelIds ?? []).map((id) => world.measurements.get(id)!).filter(Boolean);
}

/** Descendant channels of a Garden grouped by System, then direct nodes (UX W04.1). */
export function gardenBoard(world: World, garden: GardenRecord) {
  const groups = [
    ...garden.systemIds.map((sid) => {
      const system = world.systems.get(sid)!;
      return { id: sid, label: system.name, measurementIds: channelsOfNodes(world, system.nodeIds).map((m) => m.id) };
    }),
    { id: "direct", label: "Direct garden nodes", measurementIds: channelsOfNodes(world, garden.directNodeIds).map((m) => m.id) },
  ].filter((g) => g.measurementIds.length > 0);
  const measurements = groups.flatMap((g) => g.measurementIds).map((id) => world.measurements.get(id)!);
  return { groups, measurements };
}
