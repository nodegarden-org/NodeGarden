import type { FlashContext } from "../../api/firmware";
import type { NodeSnapshot } from "../../api/nodeDetail";
import type { DiscoveredNodeItem } from "../../api/types";
import { isStandardFlashBoard } from "../firmware/boardGuidance";

export type HardwarePath = "hub_usb" | "browser_usb" | "running";

type Browser = "unsupported" | "insecure_context" | "supported";

export function serialSupport(): Browser {
  if (!window.isSecureContext) return "insecure_context";
  return "serial" in navigator && typeof navigator.serial?.requestPort === "function" ? "supported" : "unsupported";
}

export function installable(context: FlashContext) {
  return context.board_profiles.filter(profile =>
    isStandardFlashBoard(profile.board_profile_id) && context.firmware_targets?.some(
      target => target.target_id === profile.firmware_target && target.available,
    ));
}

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

export function pathOptions(context: FlashContext | undefined, browser: Browser, count: number | null): PathOption[] {
  const devices = context?.hub_usb_devices ?? [];
  const reason = !context ? "USB status unavailable" : !context.firmware_version || !context.firmware_build_hash ? "Firmware needed"
    : !installable(context).length ? "No available firmware target" : null;
  const serialReason = browser === "insecure_context" ? "Needs a secure (HTTPS) connection"
    : browser === "unsupported" ? "Not available in this browser" : reason;
  const rec = !reason && devices.length ? "hub_usb" : count ? "running" : !serialReason ? "browser_usb" : null;
  const unprovisioned = count ?? 0;
  return [
    {
      id: "hub_usb",
      title: "Connected to your hub",
      summary: "Set up a node directly through your hub.",
      body: "Connect a new board to a USB port on the hub. The hub can install NodeGarden. A USB device alone does not identify your board.",
      available: !reason,
      evidence: reason ?? (devices.length ? devices.map(d => d.port + " (" + d.description + ")").join(", ") : "Your hub doesn't see a USB device right now. Plug one in and check again."),
      indicator: reason ? { text: reason, tone: "unavailable" } : devices.length ? { text: "USB device detected", tone: "found" } : null,
      requirements: ["A USB data cable between the board and the hub.", SAME_MACHINE, NO_AUTO_INSTALL],
      recommended: rec === "hub_usb",
    },
    {
      id: "browser_usb",
      title: "Connected to this computer",
      summary: "Set up a node from your browser.",
      body: "Connect a new board to the computer you're using now and install NodeGarden from this browser.",
      available: !serialReason,
      evidence: browser === "supported"
        ? "This browser can talk to USB serial devices once you allow it."
        : browser === "insecure_context"
          ? "Not available on this page: the browser allows USB only over a secure (HTTPS) connection to the hub."
          : "This browser can't talk to USB serial devices.",
      indicator: serialReason ? { text: serialReason, tone: "unavailable" } : null,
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
      evidence: count === null ? "Discovery status unavailable." : unprovisioned > 0 ? `${unprovisioned} ${unprovisioned === 1 ? "node is" : "nodes are"} waiting to be set up on your network.` : "No unconfigured nodes have announced themselves yet.",
      indicator: unprovisioned > 0 ? { text: `${unprovisioned} ${unprovisioned === 1 ? "node" : "nodes"} waiting on your network`, tone: "found" } : null,
      requirements: ["The node is powered and on the same network as your hub."],
      recommended: rec === "running",
    },
  ];
}


// A reorder cannot change an explicit choice. A replaced registration,
// conflicting board, or ambiguous short ID invalidates it.
export function sameDiscovery(picked: DiscoveredNodeItem, list: DiscoveredNodeItem[], current: NodeSnapshot) {
  const matches = list.filter(item => item.node_id?.toLowerCase() === picked.node_id?.toLowerCase());
  return !!picked.node_id?.trim() && !!picked.registration_id && matches.length === 1
    && [matches[0], current].every(item => item.node_id === picked.node_id
      && item.registration_id === picked.registration_id
      && item.board_identity_source === picked.board_identity_source
      && item.board_profile_id === picked.board_profile_id
      && item.provisioning_state === picked.provisioning_state
      && (item.provisioning_state === "discovered" || item.provisioning_state === "onboarding"));
}

// Use the complete USB descriptor for the selected port, including the
// serial number when supplied. This identifies the port, never a board.
export function installKey(context: FlashContext, board: string, port?: string) {
  const devices = context.hub_usb_devices.filter(d => d.port === port);
  const profiles = installable(context).filter(p => p.board_profile_id === board);
  if (!context.firmware_build_hash || !context.firmware_version || profiles.length !== 1
      || (port !== undefined && (!port || devices.length !== 1))) return null;
  const d = devices[0];
  return JSON.stringify([board, profiles[0].firmware_target, context.firmware_build_hash, context.hub_address,
    d && [d.port, d.vid, d.pid, d.vendor, d.model, d.serial, d.description]]);
}
