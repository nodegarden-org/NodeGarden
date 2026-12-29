/**
 * FIXTURE ADAPTER — the installation as the hub would project it for the
 * daily pages (UX W09C.15, W02–W07).
 *
 * The fixture hub's AUTHORED garden-health view of the actual
 * installation, in the P2 `World` shape, so the unchanged P2 Home, Garden,
 * System and Node pages render it. As in P2, judgments are authored here
 * (the hub's role) and never computed by a page:
 *
 *  - expected, never reported → Not assessed, "Waiting for first reading",
 *    scoped to that node and its channels; a Garden or System is
 *    "waiting" only when nothing in it has reported yet (P3-R1);
 *  - waiting is the warm state only when it is ELIGIBLE (W09C.15,
 *    OVERVIEW_ENTRY_STATE_CONTRACT §7, FLEET_CONTRACT §17, P3-R2): at least
 *    one provisioned node, expected measurements > 0, all of them never
 *    reported, none failed or unknown, every node in scope with a known
 *    applied configuration and in contact. No contact, an unknown or
 *    missing applied configuration, or a failure is never "waiting";
 *    absence of readings alone proves nothing;
 *  - expected measurements are the applied configuration's measurement
 *    identities, reconciled with the channel inventory: a missing
 *    expected channel is never "waiting", and an empty inventory is
 *    "camera only" only for a camera-capable board whose applied
 *    configuration has a camera block and expects no measurements;
 *  - an interpreted reading without configured limits → Not assessed (S02);
 *  - a raw calibration/scaling signal → Not assessed, visibly uncalibrated;
 *  - a sensor error → Needs attention with a next step;
 *  - hub unavailable → unknown, last known kept as history.
 *
 * It never imports the demo world (`../../daily/world.ts` is imported for
 * its TYPES only): installation and demo stay separate.
 */
import { gardenLabel } from "../model/gardenLabel";
import type {
  AssessmentPresentation,
  CameraPresentation,
  MeasurementKind,
  MeasurementPresentation,
  TechnicalFact,
  WelcomeLanguageInput,
  WelcomeTone,
} from "../../../src/design-system";
import { welcomeActionLabel, welcomeExplanation } from "../../../src/design-system";
import type { GardenRecord, NodeRecord, SystemRecord, World } from "../../daily/world";
import { FIXTURE_CAMERA_IMAGE } from "../../fixtures/cameraImage";
import type { HubState } from "../hub";
import { measurement as standardMeasurement } from "./catalog";

// An existing manual channel has no Standard onboarding recipe.
const catalogMeasurement = (id: string) => id === "generic_analog"
  ? { label: "Analog sensor", canonical_unit: null } : standardMeasurement(id);
import { BOARD_PROFILES, type BoardProfileId } from "./discovery";
import type { ExpectedMeasurement, InstallChannel, InstallNode } from "./installation";

const KIND: Record<string, MeasurementKind> = {
  air_temperature: "air_temperature",
  humidity: "relative_humidity",
  water_temperature: "water_temperature",
  ph: "ph",
  ec: "ec",
  soil_moisture: "soil_moisture",
  water_level_switch: "water_level_switch",
};
const PRECISION: Record<string, number> = { humidity: 0, light: 0, ph: 2, ec: 0, water_level_switch: 0 };

const NA = (reason: string): AssessmentPresentation => ({ state: "not_assessed", reason });

/** Route-safe object id of a node (the reference router is lowercase). */
export const nodeRouteId = (nodeId: string) => nodeId.toLowerCase();
export const channelRouteId = (nodeId: string, channelId: string) => `${nodeRouteId(nodeId)}-${channelId.replace(/_/g, "-")}`;

function channelName(node: InstallNode, channel: InstallChannel): string {
  const label = catalogMeasurement(channel.measurement).label;
  const same = node.channels.filter((c) => c.measurement === channel.measurement);
  return same.length > 1 ? `${label} ${same.indexOf(channel) + 1}` : label;
}

function measurementOf(node: InstallNode, channel: InstallChannel, place: string, hubUp: boolean): MeasurementPresentation {
  const catalog = catalogMeasurement(channel.measurement);
  const data = channel.data;
  const base = {
    id: channelRouteId(node.nodeId, channel.id),
    name: channelName(node, channel),
    kind: KIND[channel.measurement] ?? "generic",
    unit: catalog.canonical_unit && channel.measurement !== "soil_moisture" ? catalog.canonical_unit : "",
    precision: PRECISION[channel.measurement] ?? 1,
    source: `${node.name} · ${place}`,
  };
  if (!hubUp) {
    return {
      ...base,
      reading: { status: "unavailable", lastKnown: data.state === "reported" ? { display: data.display } : undefined },
      assessment: NA("Hub unavailable · current state unknown"),
      freshness: data.state === "reported" ? `Last known ${data.at}` : "Unknown",
    };
  }
  switch (data.state) {
    case "never_reported":
      return { ...base, reading: { status: "waiting" }, assessment: NA("Waiting for first reading"), freshness: "Never reported" };
    case "reported":
      return { ...base, reading: { status: "current", display: data.display, value: data.value }, assessment: NA("No limits configured yet"), freshness: `Reported ${data.at}` };
    case "raw_only":
      return {
        ...base,
        reading: { status: "calibration_required" },
        assessment: NA(data.needs === "scaling"
          ? "Raw signal received. Set the dry and wet range on Node Detail before it becomes a moisture value."
          : `Raw signal received. Calibrate on Node Detail before values mean ${catalog.label}.`),
        freshness: `Raw signal ${data.at}`,
      };
    case "failed":
      return { ...base, reading: { status: "waiting" }, assessment: { state: "attention", reason: "The sensor reported an error and no valid reading. Check this sensor's wiring." }, freshness: `Error ${data.at}` };
  }
}

/**
 * Canonical coverage facts of one node, as the hub derives them from its
 * applied configuration, liveness and measurement states. Expected
 * measurements are the applied configuration's measurement identities
 * (`instanceKey|id`), reconciled with the channel inventory; a channel the
 * configuration expects but the inventory lacks is `missing`.
 * `coverageKnown` is false when the hub can't say what the node should
 * report: no finished setup, no applied revision, or an applied revision
 * that doesn't state its expected measurements.
 */
type NodeCoverage = { nodeId: string; name: string; coverageKnown: boolean; contact: InstallNode["contact"]; expected: number; missing: number; neverReported: number; failed: number; unknown: number };

const identity = (m: Pick<ExpectedMeasurement, "id" | "instanceKey">) => `${m.instanceKey}|${m.id}`;

/** The applied configuration's expected measurements, or null when it doesn't state them. */
function expectedOf(n: InstallNode): readonly ExpectedMeasurement[] | null {
  const applied = n.provisioning === "provisioned" && n.appliedVersion !== null && n.applied !== null;
  return applied && Array.isArray(n.applied!.expected) ? n.applied!.expected : null;
}

function coverageOf(n: InstallNode): NodeCoverage {
  const expected = expectedOf(n);
  const inventory = new Map(n.channels.map((c) => [identity(c), c]));
  const present = (expected ?? []).map((e) => inventory.get(identity(e))).filter((c): c is InstallChannel => !!c);
  const count = (state: InstallChannel["data"]["state"]) => present.filter((c) => c.data.state === state).length;
  return {
    nodeId: n.nodeId,
    name: n.name,
    coverageKnown: expected !== null,
    contact: n.contact,
    expected: expected?.length ?? 0,
    missing: (expected?.length ?? 0) - present.length,
    neverReported: count("never_reported"),
    failed: n.channels.filter((c) => c.data.state === "failed").length,
    // The fixture has no technically-unknown measurement state; the fact is kept so the rule stays complete.
    unknown: 0,
  };
}

/**
 * Camera only needs explicit evidence: a camera-capable board, an applied
 * camera block and an applied configuration that expects no measurements.
 * An empty channel inventory alone is not it.
 */
export function cameraOnly(n: InstallNode): boolean {
  const expected = expectedOf(n);
  return expected !== null && expected.length === 0 && !!n.applied?.camera && BOARD_PROFILES[n.boardProfileId as BoardProfileId]?.camera === true;
}

/**
 * Why a scope (Garden, System or one node) is NOT eligible for the warm
 * waiting state, or null when it is. Checked in this order; the first
 * invalidator is the one named.
 */
type WaitingBlock = { kind: "no_contact" | "coverage_unknown" | "channels_missing" | "failed" | "not_waiting"; node?: NodeCoverage };

function waitingBlock(scope: readonly InstallNode[]): WaitingBlock | null {
  const facts = scope.map(coverageOf);
  const noContact = facts.find((f) => f.contact === "no_contact");
  if (noContact) return { kind: "no_contact", node: noContact };
  const unknownCoverage = facts.find((f) => !f.coverageKnown);
  if (unknownCoverage) return { kind: "coverage_unknown", node: unknownCoverage };
  const missing = facts.find((f) => f.missing > 0);
  if (missing) return { kind: "channels_missing", node: missing };
  if (facts.length === 0) return { kind: "not_waiting" };
  const failed = facts.find((f) => f.failed > 0 || f.unknown > 0);
  if (failed) return { kind: "failed", node: failed };
  const expected = facts.reduce((a, f) => a + f.expected, 0);
  const never = facts.reduce((a, f) => a + f.neverReported, 0);
  return expected > 0 && never === expected ? null : { kind: "not_waiting" };
}

/** The scope's honest state when waiting is blocked by contact or unknown coverage. */
function blockedHealth(block: WaitingBlock): { assessment: AssessmentPresentation; explanation: string } | null {
  if (block.kind === "no_contact") {
    return { assessment: NA(`No contact with ${block.node!.name} · current state unknown`), explanation: `Your hub has no contact with ${block.node!.name}, so it can't tell whether readings are on their way.` };
  }
  if (block.kind === "coverage_unknown") {
    return { assessment: NA(`Expected readings unknown for ${block.node!.name}`), explanation: `Your hub can't tell what ${block.node!.name} should be reporting yet, so it doesn't call this place waiting.` };
  }
  if (block.kind === "channels_missing") {
    const f = block.node!;
    return {
      assessment: NA(`Expected readings missing for ${f.name}`),
      explanation: `${f.name} should report ${f.expected} ${f.expected === 1 ? "measurement" : "measurements"}, but your hub has no channel for ${f.missing} of them, so it doesn't call this place waiting.`,
    };
  }
  return null;
}

type GardenHealth = { assessment: AssessmentPresentation; tone: WelcomeTone; input: WelcomeLanguageInput; evidence?: { nodeId: string; channelId: string }; explanation?: string };

/**
 * `scope`: every node assigned to the place, set up or not; the waiting
 * rule needs all of them (a node without a known applied configuration
 * is an invalidator, not an absence).
 */
function gardenHealth(name: string, scope: InstallNode[], hubUp: boolean): GardenHealth {
  if (!hubUp) return { assessment: NA("Hub unavailable · current state unknown"), tone: "unknown", input: { reason: "hub_unavailable" } };
  const nodes = scope;
  const provisioned = nodes.filter((n) => n.provisioning === "provisioned");
  if (provisioned.length === 0) return { assessment: NA("No nodes set up yet"), tone: "waiting", input: { reason: "no_nodes" } };
  const failedNode = provisioned.find((n) => n.channels.some((c) => c.data.state === "failed"));
  if (failedNode) {
    const ch = failedNode.channels.find((c) => c.data.state === "failed")!;
    return {
      assessment: { state: "attention", reason: `${failedNode.name}: a sensor reported an error` },
      tone: "attention",
      input: { reason: "sensor_error", measurement: channelName(failedNode, ch), place: name, check: "wiring" },
      evidence: { nodeId: failedNode.nodeId, channelId: ch.id },
    };
  }
  const channels = provisioned.flatMap((n) => n.channels);
  // Camera only from explicit capability and configuration evidence, never from an empty inventory.
  if (provisioned.every(cameraOnly)) return { assessment: NA("Camera only · media is evidence, not an assessed measurement"), tone: "waiting", input: { reason: "camera_only" } };
  // Only a place where NOTHING has reported yet is waiting as a whole; a
  // new node's wait stays on that node and its channels. And only when
  // the wait is eligible: no contact or unknown coverage is never waiting.
  if (channels.every((c) => c.data.state === "never_reported")) {
    const block = waitingBlock(nodes);
    if (!block) return { assessment: NA("Waiting for first readings"), tone: "waiting", input: { reason: "awaiting_first_readings", place: name } };
    const blocked = blockedHealth(block);
    if (blocked) return { assessment: blocked.assessment, tone: "unknown", input: { reason: "none", place: name }, explanation: blocked.explanation };
    return { assessment: NA("Not assessed yet"), tone: "unknown", input: { reason: "none", place: name }, explanation: "No readings have arrived yet, and nothing here can be judged." };
  }
  return { assessment: NA("No limits configured yet"), tone: "waiting", input: { reason: "readings_without_limits", place: name } };
}

/** One node waits (scoped) only when its own wait is eligible. */
const nodeWaits = (n: InstallNode) => waitingBlock([n]) === null;

function nodeAssessment(node: InstallNode, hubUp: boolean): AssessmentPresentation {
  if (!hubUp) return NA("Hub unavailable · current state unknown");
  if (node.provisioning !== "provisioned") return NA("Setup not finished");
  if (node.channels.some((c) => c.data.state === "failed")) return { state: "attention", reason: "A sensor reported an error and no valid reading" };
  if (cameraOnly(node)) return NA(node.snapshots.length ? "Camera only · media is evidence, not an assessed measurement" : "Camera only · waiting for its first stored snapshot");
  if (node.channels.every((c) => c.data.state === "never_reported")) {
    if (nodeWaits(node)) return NA("Waiting for first reading");
    return blockedHealth(waitingBlock([node])!)?.assessment ?? NA("Not assessed yet");
  }
  return NA("No limits configured yet");
}

function cameraOf(node: InstallNode, place: string): CameraPresentation | undefined {
  if (!node.applied?.camera) return undefined;
  const latest = node.snapshots.at(-1);
  return {
    name: node.name,
    context: `${place} · stored snapshots`,
    state: latest
      ? { status: "stored", src: FIXTURE_CAMERA_IMAGE, alt: `Fixture illustration standing in for ${node.name}'s stored snapshot`, capturedLabel: `stored ${latest.storedAt} · ${latest.resolution}` }
      : { status: "waiting" },
  };
}

export function buildInstallWorld(s: HubState): World {
  const hubUp = s.connectivity === "connected";
  const { installation } = s;
  const measurements = new Map<string, MeasurementPresentation>();
  const owner = new Map<string, string>();
  const nodes = new Map<string, NodeRecord>();
  const systems = new Map<string, SystemRecord>();
  const gardens: GardenRecord[] = [];
  const allNodes = Object.values(installation.nodes).filter((n) => n.provisioning === "provisioned");

  for (const g of installation.gardens) {
    const label = gardenLabel(g, installation.gardens);
    const gardenNodes = allNodes.filter((n) => n.gardenId === g.id);
    for (const n of gardenNodes) {
      const system = installation.systems.find((x) => x.id === n.systemId);
      const place = system?.name ?? label;
      const ms = n.channels.map((c) => measurementOf(n, c, place, hubUp));
      ms.forEach((m) => { measurements.set(m.id, m); owner.set(m.id, nodeRouteId(n.nodeId)); });
      const assessment = nodeAssessment(n, hubUp);
      const profile = BOARD_PROFILES[n.boardProfileId as BoardProfileId];
      const camera = !!n.applied?.camera;
      const facts: TechnicalFact[] = [
        { label: "Board", value: profile ? `${profile.name} (${s.discovered[n.nodeId]?.board.source ?? "reported"})` : "Not reported" },
        { label: "Connectivity", value: hubUp ? "Online" : "Unknown (hub unavailable)" },
        { label: "Last contact", value: hubUp ? "a few seconds ago" : "Unknown" },
        { label: "Power policy", value: "Wired" },
        { label: "Wi-Fi signal", value: hubUp ? `${s.discovered[n.nodeId]?.rssi ?? "—"} dBm` : "Unknown" },
        { label: "Firmware", value: s.discovered[n.nodeId]?.firmware ?? "Not reported" },
        { label: "Node ID", value: n.nodeId, mono: true },
      ];
      const summary = new Set(["Connectivity", "Last contact", "Power policy"]);
      nodes.set(nodeRouteId(n.nodeId), {
        id: nodeRouteId(n.nodeId),
        name: n.name,
        gardenId: g.id,
        systemId: n.systemId ?? undefined,
        art: camera ? "node_camera" : profile ? "node" : "node_generic",
        board: profile ? `${profile.name} (reported)` : "Not reported",
        hardwareId: n.nodeId,
        channelIds: ms.map((m) => m.id),
        camera: cameraOnly(n),
        assessment,
        card: {
          id: nodeRouteId(n.nodeId),
          kind: "node",
          name: n.name,
          context: `${place} · ${cameraOnly(n) ? "camera" : `${ms.length} ${ms.length === 1 ? "channel" : "channels"}`}`,
          art: camera ? "node_camera" : "node",
          assessment,
          preview: { label: "Connectivity", value: hubUp ? "Online" : "Unknown" },
          href: `#/nodes/${nodeRouteId(n.nodeId)}`,
        },
        facts: { title: `Technical facts · ${n.name}`, facts, summary: facts.filter((f) => summary.has(f.label)), details: facts.filter((f) => !summary.has(f.label)) },
        config: [
          { title: "Identity and assignment", rows: [{ label: "Name", value: n.name }, { label: "Garden", value: label }, { label: "System", value: system?.name ?? "None · direct Garden node" }, { label: "Node ID", value: n.nodeId, mono: true }] },
          { title: "Applied configuration", rows: [{ label: "Revision", value: `${n.appliedVersion ?? "none"} (registration generation ${n.generation})` }, { label: "Sensors", value: `${n.applied?.sensors ?? 0} physical` }, ...(n.applied?.camera ? [{ label: "Camera", value: `${n.applied.camera.snapshot_resolution.toUpperCase()} snapshots every ${n.applied.camera.snapshot_interval / 60} min · hub storage · ${n.applied.camera.stream_resolution.toUpperCase()} live` }] : [])] },
        ],
        cameraView: cameraOf(n, place),
        receiptCapable: hubUp && ms.some((m) => m.reading.status === "current"),
      });
    }
    // Every node assigned here, set up or not: the waiting rule needs them all.
    const scope = Object.values(installation.nodes).filter((n) => n.gardenId === g.id);
    for (const sys of installation.systems.filter((x) => x.gardenId === g.id)) {
      const ids = gardenNodes.filter((n) => n.systemId === sys.id).map((n) => nodeRouteId(n.nodeId));
      const health = gardenHealth(sys.name, scope.filter((n) => n.systemId === sys.id), hubUp);
      systems.set(sys.id, {
        id: sys.id,
        name: sys.name,
        gardenId: g.id,
        art: "raised_bed",
        assessment: health.assessment,
        nodeIds: ids,
        card: { id: sys.id, kind: "system", name: sys.name, context: `${ids.length} ${ids.length === 1 ? "node" : "nodes"}`, art: "raised_bed", assessment: health.assessment, href: `#/systems/${sys.id}` },
      });
    }
    const health = gardenHealth(g.name, scope, hubUp);
    const actionLabel = welcomeActionLabel(health.input);
    const cameraNode = gardenNodes.find((n) => n.applied?.camera && !n.systemId);
    gardens.push({
      id: g.id,
      name: g.name,
      art: g.art,
      description: `${installation.systems.filter((x) => x.gardenId === g.id).length} systems · ${gardenNodes.length} ${gardenNodes.length === 1 ? "node" : "nodes"}`,
      assessment: health.assessment,
      welcome: {
        id: g.id,
        name: label,
        art: g.art,
        assessment: health.assessment,
        tone: health.tone,
        explanation: health.explanation ?? welcomeExplanation(health.input),
        pills: [
          { label: health.assessment.state === "attention" ? "Sensor error" : health.tone === "unknown" ? "Current state unknown" : "Not assessed yet", state: health.assessment.state },
          { label: `${gardenNodes.length} ${gardenNodes.length === 1 ? "node" : "nodes"} set up` },
        ],
        href: `#/gardens/${g.id}`,
        action: actionLabel && health.evidence ? { label: actionLabel, href: `#/nodes/${nodeRouteId(health.evidence.nodeId)}?tab=measurements&focus=${channelRouteId(health.evidence.nodeId, health.evidence.channelId)}` } : undefined,
      },
      systemIds: installation.systems.filter((x) => x.gardenId === g.id).map((x) => x.id),
      directNodeIds: gardenNodes.filter((n) => !n.systemId).map((n) => nodeRouteId(n.nodeId)),
      camera: cameraNode ? { nodeId: nodeRouteId(cameraNode.nodeId), view: cameraOf(cameraNode, g.name)! } : undefined,
    });
  }

  const waiting = gardens.flatMap((g) => {
    if (g.assessment.reason === "Waiting for first readings") return [`${g.name} is waiting for its first readings, so it can't raise alerts yet.`];
    // Scoped: the nodes still waiting inside a Garden that already reports.
    return allNodes
      .filter((n) => n.gardenId === g.id && n.channels.length > 0 && n.channels.every((c) => c.data.state === "never_reported") && nodeWaits(n))
      .map((n) => `${n.name} in ${g.name} is waiting for its first reading.`);
  });
  return {
    scenario: "installation",
    hub: hubUp ? "connected" : "unavailable",
    attentionSummary: hubUp ? { state: "none", label: "no active alerts in current evidence" } : { state: "unknown", label: "current assessment unavailable, hub unavailable" },
    attention: [],
    coverage: hubUp ? [...waiting, "No alert rules are set up on this hub yet, so it won't raise alerts."] : [],
    gardens,
    systems,
    nodes,
    measurements,
    owner,
  };
}
