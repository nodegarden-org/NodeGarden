/**
 * FIXTURE ADAPTER — the management reference's installations (UX W08.1).
 *
 * `workshop-seeds.json` is the single source. The hub binding test
 * (hub/tests/test_alpha_p4_reference_fixtures.py) seeds a real hub
 * database from the same records and writes the hub's own
 * `GET /api/fleet` answers to `fleet-hub.json`; this module builds the
 * fixture hub's installation (the P3 shape, so the accepted setup flow and
 * daily pages work unchanged) and the runtime facts the hub keeps per
 * node (contact, power, firmware). Nothing here classifies a node.
 *
 * Reference only: no hub connection, no device command.
 */
import type { HubSeed } from "../../first/hub";
import type { BoardProfileId, DiscoveredNode } from "../../first/fixtures/discovery";
import type { InstallChannel, InstallNode, Installation } from "../../first/fixtures/installation";
import seedsJson from "./workshop-seeds.json";

export type SeedChannel = { id: string; measurement: string; instanceKey: string; display: string; value: number };

/** One registration as the seed states it (the same record the hub test stores). */
export type SeedNode = {
  nodeId: string;
  name: string | null;
  gardenId: string | null;
  systemId: string | null;
  board: string;
  provisioning: "provisioned" | "onboarding" | "discovered";
  power: "wired" | "battery";
  battery: number | null;
  connectivity: "online" | "stale" | "offline" | "unknown";
  lastSeenMinutes: number;
  fw: string | null;
  fwBuild: string | null;
  sync: string;
  readings: "current" | "stale" | "awaiting" | "failed" | "none";
  camera: boolean;
  channels: readonly SeedChannel[];
  rssi: number;
  discoveredI2c: readonly string[];
};

export type Seed = {
  id: string;
  label: string;
  gardens: ReadonlyArray<{ id: string; name: string; art: "garden_hydro" | "garden_soil" }>;
  systems: ReadonlyArray<{ id: string; name: string; gardenId: string }>;
  nodes: readonly SeedNode[];
};

type SeedFile = { generated_at: string; artifact: { version: string; build_hash: string }; seeds: Seed[] };
const FILE = seedsJson as unknown as SeedFile;

export const FIXTURE_NOW = FILE.generated_at;
export const HUB_ARTIFACT = FILE.artifact;

export function seedOf(id: string): Seed {
  return FILE.seeds.find((s) => s.id === id) ?? FILE.seeds[0];
}

/**
 * Workshop scenarios: a seed, and optionally a setup another session has
 * already sent when the hub starts (`setup`), so its stages can be
 * stepped through without walking the wizard first.
 */
export const WORKSHOP_SCENARIOS = [
  { id: "household", seed: "household", label: "Terrace and Backyard · 8 nodes, one discovered" },
  { id: "setup_running", seed: "household", label: "Same, with a camera setup already sent (delayed confirmation)", setup: "delayed" },
  { id: "setup_rejected", seed: "household", label: "Same, with a camera setup the node rejects", setup: "rejected" },
  { id: "small", seed: "small", label: "Small garden · one node" },
  { id: "empty", seed: "empty", label: "No nodes yet" },
  { id: "fleet40", seed: "fleet40", label: "Large fleet · 40 nodes in three Gardens" },
  { id: "edge", seed: "edge", label: "Edge cases · long names, missing facts, several issues, two waiting setups" },
  // P4.2: installations whose nodes mostly run older firmware (Firmware & OTA).
  { id: "update", seed: "update", label: "Firmware day · 7 nodes, most on older firmware" },
  { id: "update40", seed: "update40", label: "Large firmware day · 40 nodes in three Gardens" },
] as const;
export type WorkshopScenarioId = (typeof WORKSHOP_SCENARIOS)[number]["id"];

export function workshopScenario(id: string | null | undefined) {
  return WORKSHOP_SCENARIOS.find((s) => s.id === id) ?? WORKSHOP_SCENARIOS[0];
}

/**
 * The camera board a setup-running scenario sends a configuration for. A
 * discovered node like any other (the P3 camera fixture's shape); it is
 * not in the seed, so its Fleet item is composed from hub templates.
 */
export const RUNNING_SETUP_NODE: DiscoveredNode = {
  nodeId: "C4B7E2",
  board: { profileId: "bp_esp32cam", source: "reported" },
  firmware: `${FILE.artifact.version} (build ${FILE.artifact.build_hash})`,
  firstSeen: "10:31 UTC",
  lastSeen: "10:39 UTC",
  rssi: -60,
  discovered: { i2c: [], onewire: {} },
  registrationGeneration: 1,
  evidence: ["Board profile reported by the node's firmware", "Node ID announced by the node itself"],
};

/** Runtime facts the hub keeps per node (Node Detail shows them; Fleet carries them in its answer). */
export type RuntimeFacts = {
  connectivity: SeedNode["connectivity"];
  lastSeenMinutes: number;
  power: SeedNode["power"];
  battery: number | null;
  firmware: string | null;
  /** The version alone ("0.2.3"), as a card shows it. */
  firmwareVersion: string | null;
  rssi: number;
  readings: SeedNode["readings"];
};

function channel(c: SeedChannel, node: SeedNode, at: string): InstallChannel {
  if (node.readings === "awaiting") return { id: c.id, measurement: c.measurement, instanceKey: c.instanceKey, data: { state: "never_reported" } };
  if (node.readings === "failed") return { id: c.id, measurement: c.measurement, instanceKey: c.instanceKey, data: { state: "failed", error: "sensor_read_failed", at } };
  return { id: c.id, measurement: c.measurement, instanceKey: c.instanceKey, data: { state: "reported", display: c.display, value: c.value, at } };
}

/** `hh:mm UTC` of the fixture clock minus some minutes. */
export function clockMinus(minutes: number): string {
  const t = new Date(Date.parse(FIXTURE_NOW) - minutes * 60_000);
  return `${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")} UTC`;
}

function installNode(n: SeedNode): InstallNode {
  const at = clockMinus(n.readings === "stale" ? n.lastSeenMinutes : 1);
  const provisioned = n.provisioning === "provisioned";
  return {
    nodeId: n.nodeId,
    name: n.name ?? `Node ${n.nodeId}`,
    gardenId: n.gardenId ?? "",
    systemId: n.systemId,
    boardProfileId: n.board,
    provisioning: n.provisioning,
    generation: 1,
    desiredVersion: provisioned ? (n.sync === "rejected" ? 4 : 3) : null,
    appliedVersion: provisioned ? 3 : null,
    confirmation: provisioned ? "cmd_ack" : null,
    applied: provisioned
      ? {
          sensors: new Set(n.channels.map((c) => c.instanceKey)).size,
          expected: n.channels.map((c) => ({ id: c.id, measurement: c.measurement, instanceKey: c.instanceKey })),
          camera: n.camera ? { snapshot_resolution: "svga", stream_resolution: "vga", snapshot_interval: 300, storage_mode: "hub" } : null,
        }
      : null,
    channels: n.channels.map((c) => channel(c, n, at)),
    snapshots: n.camera ? [{ id: "snap-1", storedAt: clockMinus(4), resolution: "SVGA", bytes: 25210, file: "stored" }] : [],
    contact: n.connectivity === "offline" ? "no_contact" : "ok",
  };
}

export function discoveredOf(n: SeedNode): DiscoveredNode {
  return {
    nodeId: n.nodeId,
    board: { profileId: (n.board as BoardProfileId) ?? null, source: "reported" },
    firmware: n.fw ? `${n.fw}${n.fwBuild ? ` (build ${n.fwBuild})` : ""}` : "Not reported",
    firstSeen: clockMinus(n.lastSeenMinutes + 30),
    lastSeen: clockMinus(n.lastSeenMinutes),
    rssi: n.rssi,
    discovered: { i2c: n.discoveredI2c, onewire: {} },
    registrationGeneration: 1,
    evidence: ["Board profile reported by the node's firmware", "Node ID announced by the node itself"],
  };
}

/**
 * The fixture hub's starting installation for a scenario. A discovered
 * node is a hub record but not yet part of the installation, exactly as
 * in P3; a node in setup is both.
 */
export function hubSeedOf(scenario: WorkshopScenarioId): HubSeed {
  const s = workshopScenario(scenario);
  const seed = seedOf(s.seed);
  const installation: Installation = {
    setupState: "completed",
    gardens: seed.gardens.map((g) => ({ ...g })),
    systems: seed.systems.map((x) => ({ ...x })),
    nodes: Object.fromEntries(seed.nodes.filter((n) => n.provisioning !== "discovered").map((n) => [n.nodeId, installNode(n)])),
  };
  const discovered = seed.nodes.filter((n) => n.provisioning !== "provisioned").map(discoveredOf);
  return { installation, discovered: "setup" in s ? [...discovered, RUNNING_SETUP_NODE] : discovered };
}

export function runtimeOf(seedId: string): ReadonlyMap<string, RuntimeFacts> {
  return new Map(seedOf(seedId).nodes.map((n) => [n.nodeId, {
    connectivity: n.connectivity,
    lastSeenMinutes: n.lastSeenMinutes,
    power: n.power,
    battery: n.battery,
    firmware: n.fw ? `${n.fw}${n.fwBuild ? ` (build ${n.fwBuild})` : ""}` : null,
    firmwareVersion: n.fw,
    rssi: n.rssi,
    readings: n.readings,
  }]));
}
