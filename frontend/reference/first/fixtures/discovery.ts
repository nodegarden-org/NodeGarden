/**
 * FIXTURE ADAPTER — hardware connection evidence, discovery and identity
 * evidence (UX W09B.3, W09C.01–02).
 *
 * Stands in for what the hub and the browser can actually report: a
 * serial device visible to the hub, browser serial availability, and
 * nodes announcing themselves. The Node ID is the stable digital identity
 * (derived from the MAC on the hub-direct path). A board profile and a
 * signal strength never distinguish two identical units. All flashing in
 * the reference is explicitly simulated: no esptool, no Web Serial, no
 * device command.
 */

export type BoardIdentitySource = "reported" | "manual" | "unknown";

/** Board profiles the hub catalog knows (hub/nodegarden/boards/catalog.py). */
export const BOARD_PROFILES = {
  bp_devkit30: { name: "ESP32 DevKit 30-pin", layout: "DOIT ESP32 DEVKIT V1 (30-pin)", sensorPlanning: true, camera: false },
  bp_devkit38: { name: "ESP32 DevKit 38-pin", layout: "ESP32-DevKitC (38-pin)", sensorPlanning: true, camera: false },
  bp_firebeetle: { name: "DFRobot FireBeetle 2 ESP32-E", layout: "FireBeetle 2 ESP32-E", sensorPlanning: true, camera: false },
  bp_esp32cam: {
    name: "ESP32-CAM AI-Thinker",
    layout: "AI-Thinker ESP32-CAM",
    sensorPlanning: false,
    camera: true,
    planningNote: "The camera bus, microSD slot and console occupy nearly every exposed GPIO. NodeGarden does not plan sensors on this board in Standard Mode.",
  },
} as const;
export type BoardProfileId = keyof typeof BOARD_PROFILES;

/** Positive discovery evidence reported by the node (absence proves nothing). */
export type DiscoveryEvidence = { i2c: readonly string[]; onewire: Readonly<Record<string, readonly string[]>> };

export type DiscoveredNode = {
  nodeId: string;
  board: { profileId: BoardProfileId | null; source: BoardIdentitySource };
  firmware: string;
  firstSeen: string;
  lastSeen: string;
  /** Wi-Fi signal: a technical fact, never an identity. */
  rssi: number | null;
  discovered: DiscoveryEvidence;
  registrationGeneration: number;
  /** How the hub knows this node, as recorded facts. */
  evidence: readonly string[];
  /** Hub sequence of this node's latest announcement in this hub's lifetime (absent: before it). */
  announcedSeq?: number;
};

export type ConnectionEvidence = {
  /** A USB serial device the hub itself can see. */
  hubUsb: { state: "device_present"; port: string; chip: string } | { state: "none" };
  /** Web Serial in this browser: availability, not a device. */
  browserSerial: "supported" | "insecure_context" | "unsupported";
  /** Nodes already running NodeGarden firmware that announced themselves. */
  announced: number;
};

export type FlashPath = "hub_usb" | "browser_usb";

/** What a simulated flash produced, and whether identity continuity is qualified on that path. */
export type FlashResult = {
  path: FlashPath;
  /** Read during flashing; hub-direct derivation is existing evidence. */
  macSuffix: string | null;
  derivedNodeId: string | null;
  /** Only the hub-direct MAC read is a qualified identity link today (UX W09C.02). */
  identityLink: "verified" | "unverified";
};

export type HardwareScenario = {
  id: string;
  label: string;
  connection: ConnectionEvidence;
  /** Nodes visible before any flashing. */
  discovered: readonly DiscoveredNode[];
  /**
   * Authored simulated flash outcomes, each for ONE path and ONE confirmed
   * board, with the nodes that announce themselves after it boots. Any
   * other combination has no fixture: the reference says so and claims no
   * identity (UX W09C.02).
   */
  flashes: readonly FlashFixture[];
};

export type FlashFixture = { path: FlashPath; board: BoardProfileId; result: FlashResult; after: readonly DiscoveredNode[] };

const BOSCH: DiscoveryEvidence = { i2c: ["bme280"], onewire: {} };
const NOTHING: DiscoveryEvidence = { i2c: [], onewire: {} };

function node(nodeId: string, profileId: BoardProfileId | null, source: BoardIdentitySource, extra: Partial<DiscoveredNode> = {}): DiscoveredNode {
  return {
    nodeId,
    board: { profileId, source },
    firmware: "0.2.3 (build bcf202b)",
    firstSeen: "09:12 UTC",
    lastSeen: "a few seconds ago",
    rssi: -58,
    discovered: NOTHING,
    registrationGeneration: 1,
    evidence: [
      source === "reported" ? "Board profile reported by the node's firmware" : source === "manual" ? "Board profile confirmed by a person" : "Board profile not reported",
      "Node ID announced by the node itself",
    ],
    ...extra,
  };
}

/** A freshly flashed board, identified by the hub-direct MAC read. */
const FLASHED = node("B4E62D", "bp_devkit30", "reported", {
  discovered: BOSCH,
  firstSeen: "09:31 UTC",
  evidence: ["Board profile reported by the node's firmware", "Node ID announced by the node itself", "MAC …:E6:2D read by the hub during flashing; the announced Node ID matches"],
});

export const HARDWARE_SCENARIOS: readonly HardwareScenario[] = [
  {
    id: "hub_usb",
    label: "One board on the hub's USB (flash, identity verified)",
    connection: { hubUsb: { state: "device_present", port: "/dev/ttyUSB0", chip: "CP2102 USB-to-UART" }, browserSerial: "supported", announced: 0 },
    discovered: [],
    flashes: [{ path: "hub_usb", board: "bp_devkit30", result: { path: "hub_usb", macSuffix: "E6:2D", derivedNodeId: "B4E62D", identityLink: "verified" }, after: [FLASHED] }],
  },
  {
    id: "browser_usb",
    label: "Board on this computer's USB (flash, identity not linked)",
    connection: { hubUsb: { state: "none" }, browserSerial: "supported", announced: 1 },
    discovered: [node("3F02D8", "bp_devkit30", "reported", { rssi: -71, firstSeen: "yesterday" })],
    flashes: [{
      path: "browser_usb",
      board: "bp_devkit30",
      result: { path: "browser_usb", macSuffix: null, derivedNodeId: null, identityLink: "unverified" },
      after: [node("7C11A9", "bp_devkit30", "reported", { rssi: -49, firstSeen: "09:34 UTC", discovered: BOSCH })],
    }],
  },
  {
    id: "identical",
    label: "Already running: two identical DevKits and a FireBeetle",
    connection: { hubUsb: { state: "none" }, browserSerial: "insecure_context", announced: 3 },
    flashes: [],
    discovered: [
      node("90A1C4", "bp_devkit30", "reported", { rssi: -52, firstSeen: "09:05 UTC", discovered: BOSCH }),
      node("90A1F7", "bp_devkit30", "reported", { rssi: -50, firstSeen: "09:07 UTC" }),
      node("5D2E10", "bp_firebeetle", "reported", { rssi: -63, firstSeen: "08:58 UTC" }),
    ],
  },
  {
    id: "unknown_board",
    label: "Already running: board identity unknown",
    connection: { hubUsb: { state: "none" }, browserSerial: "unsupported", announced: 1 },
    flashes: [],
    discovered: [node("6E3B91", null, "unknown", { firmware: "0.2.1 (build 8d982bc)" })],
  },
  {
    id: "bmp280",
    label: "Already running: node reports a BMP280 (no humidity)",
    connection: { hubUsb: { state: "none" }, browserSerial: "supported", announced: 1 },
    flashes: [],
    discovered: [node("2A7F44", "bp_devkit30", "reported", { discovered: { i2c: ["bmp280"], onewire: {} } })],
  },
  {
    id: "camera",
    label: "Already running: AI-Thinker ESP32-CAM",
    connection: { hubUsb: { state: "none" }, browserSerial: "supported", announced: 1 },
    flashes: [],
    discovered: [node("C4B7E2", "bp_esp32cam", "reported", { rssi: -60 })],
  },
  {
    id: "none",
    label: "Nothing connected or announced",
    connection: { hubUsb: { state: "none" }, browserSerial: "unsupported", announced: 0 },
    discovered: [],
    flashes: [],
  },
];

export const hardwareScenario = (id: string | null | undefined) =>
  HARDWARE_SCENARIOS.find((s) => s.id === id) ?? HARDWARE_SCENARIOS[0];
