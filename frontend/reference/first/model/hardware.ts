/**
 * Adaptive hardware entry (UX W09B.3). Pure.
 *
 * Recommends from supplied connection evidence, never from install mode
 * alone, and never assumes the hub and this browser are separate
 * machines: a hub-visible USB device and browser serial permission are
 * different paths, not proof of different computers. Every path stays
 * visible with its actual availability.
 */
import type { ConnectionEvidence } from "../fixtures/discovery";
import type { FlashRecord, HubState } from "../hub";
import type { Draft, HardwarePath } from "../session";

export type PathOption = {
  id: HardwarePath;
  title: string;
  /** One short sentence on the selection card (owner revision OE2). */
  summary: string;
  /** The longer explanation, shown under "Connection details". */
  body: string;
  available: boolean;
  /** What the evidence says about this path right now (details). */
  evidence: string;
  /**
   * A concise factual indicator for the card face, or null. It restates
   * connection or discovery evidence only and never claims the board
   * itself is identified: a USB device is only a device.
   */
  indicator: { text: string; tone: "found" | "unavailable" } | null;
  /** Material prerequisites, shown under "Connection details". */
  requirements: string[];
  recommended: boolean;
};

/** Why a path is suggested; restates the evidence recommendedPath used. */
export const RECOMMENDATION_REASON: Record<HardwarePath, string> = {
  hub_usb: "Suggested because your hub sees a USB device.",
  browser_usb: "Suggested because this browser can use USB serial devices.",
  running: "Suggested because nodes are waiting to be set up on your network.",
};

const SAME_MACHINE = "If this computer is your hub, both USB options can apply; NodeGarden doesn't assume they're different machines.";
const NO_AUTO_INSTALL = "Nothing is installed until you confirm the board and agree.";

export function recommendedPath(c: ConnectionEvidence, unprovisioned: number): HardwarePath | null {
  if (c.hubUsb.state === "device_present") return "hub_usb";
  if (unprovisioned > 0) return "running";
  if (c.browserSerial === "supported") return "browser_usb";
  return null;
}

export function pathOptions(c: ConnectionEvidence, unprovisioned: number): PathOption[] {
  const rec = recommendedPath(c, unprovisioned);
  return [
    {
      id: "hub_usb",
      title: "Connected to your hub",
      summary: "Set up a node directly through your hub.",
      body: "Connect a new board to a USB port on the hub. The hub installs NodeGarden and reads the board's identity itself.",
      available: true,
      evidence: c.hubUsb.state === "device_present" ? `Your hub sees a USB serial device on ${c.hubUsb.port} (${c.hubUsb.chip}).` : "Your hub doesn't see a USB board right now. Plug one in and check again.",
      indicator: c.hubUsb.state === "device_present" ? { text: "USB device detected", tone: "found" } : null,
      requirements: ["A USB data cable between the board and the hub.", SAME_MACHINE, NO_AUTO_INSTALL],
      recommended: rec === "hub_usb",
    },
    {
      id: "browser_usb",
      title: "Connected to this computer",
      summary: "Set up a node from your browser.",
      body: "Connect a new board to the computer you're using now and install NodeGarden from this browser.",
      available: c.browserSerial === "supported",
      evidence: c.browserSerial === "supported"
        ? "This browser can talk to USB serial devices once you allow it."
        : c.browserSerial === "insecure_context"
          ? "Not available on this page: the browser allows USB only over a secure (HTTPS) connection to the hub."
          : "This browser can't talk to USB serial devices.",
      indicator: c.browserSerial === "insecure_context"
        ? { text: "Needs a secure (HTTPS) connection", tone: "unavailable" }
        : c.browserSerial === "unsupported"
          ? { text: "Not available in this browser", tone: "unavailable" }
          : null,
      requirements: [
        "A browser that can use USB serial devices, on a secure (HTTPS) connection to the hub.",
        "A USB data cable between the board and this computer.",
        SAME_MACHINE,
        NO_AUTO_INSTALL,
      ],
      recommended: rec === "browser_usb",
    },
    {
      id: "running",
      title: "Already running NodeGarden",
      summary: "Find a node on your network.",
      body: "The board already has NodeGarden firmware and is on your network.",
      available: true,
      evidence: unprovisioned > 0 ? `${unprovisioned} ${unprovisioned === 1 ? "node is" : "nodes are"} waiting to be set up on your network.` : "No unconfigured nodes have announced themselves yet.",
      indicator: unprovisioned > 0 ? { text: `${unprovisioned} ${unprovisioned === 1 ? "node" : "nodes"} waiting on your network`, tone: "found" } : null,
      requirements: ["The node is powered and on the same network as your hub."],
      recommended: rec === "running",
    },
  ];
}

/**
 * What THIS draft's simulated flash established, bound to the person's
 * selected path and confirmed board (UX W09C.02). Evidence from another
 * path, board or draft is not reused. A verified identity needs three
 * things: a path that reads the MAC, a node with the derived ID that
 * announced itself AFTER the flash, and the board it reports being the
 * board that was flashed. A successful flash answer alone is none of these.
 */
export type FlashEvidence =
  | { kind: "none" }
  /** Reference limitation: no recorded outcome for this path and board; nothing installed. */
  | { kind: "no_fixture"; record: FlashRecord }
  | { kind: "installed"; record: FlashRecord; verifiedNodeId: string | null };

export function flashEvidence(state: HubState, draft: Draft): FlashEvidence {
  const record = draft.flashSeq === null ? undefined : state.flashes.find((f) => f.seq === draft.flashSeq);
  if (!record || record.path !== draft.path || record.board !== draft.flashBoard) return { kind: "none" };
  if (!record.result) return { kind: "no_fixture", record };
  const id = record.result.identityLink === "verified" ? record.result.derivedNodeId : null;
  const node = id ? state.discovered[id] : undefined;
  const verified = !!node && (node.announcedSeq ?? 0) > record.seq && node.board.profileId === record.board;
  return { kind: "installed", record, verifiedNodeId: verified ? id : null };
}

/** Discovered nodes not yet provisioned on this hub. */
export function unprovisionedNodes(state: HubState) {
  return Object.values(state.discovered).filter((n) => state.installation.nodes[n.nodeId]?.provisioning !== "provisioned");
}

/** An editable name proposal that does not clash with existing nodes. */
export function proposedName(state: HubState, camera: boolean): string {
  const base = camera ? "Camera Node" : "Sensor Node";
  const taken = new Set(Object.values(state.installation.nodes).map((n) => n.name));
  for (let i = 1; ; i += 1) {
    const name = i === 1 ? base : `${base} ${i}`;
    if (!taken.has(name)) return name;
  }
}
