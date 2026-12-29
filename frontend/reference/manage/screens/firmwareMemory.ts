/**
 * What the Firmware pages keep in this browser's memory only (P4.2): the
 * person's node selection and the firmware file it was made for, the
 * firmware they selected in the library (P4.2-OE1), the last hub answer (shown as historical while the
 * hub does not answer), the answers to update requests made here, which
 * successes were already shown, and recovery started here. Keyed by the
 * page load (`ManagePageArgs.browserSession`), so "Simulate reload" loses
 * it the way a real reload does; a new fixture hub clears it. Never storage.
 *
 * Everything that must survive a reload is the hub's: operations re-enter
 * from `GET /api/ota` (pending_ota, latest_terminal_ota) and the update
 * page's address names the operations, never a client-side record.
 */
import type { OtaStatus, OtaUpdateResponse } from "../../../src/api/firmware";
import type { Library } from "../model/library";
import { otaHub, useOtaHub, type OtaHubState } from "../otaHub";

type Memory = {
  /** Selected nodes, and the SHA-256 of the firmware they were selected for (never carried to another file). */
  selected: { sha: string | null; ids: string[] };
  /** The library file the person chose; null: the hub's current firmware (OD-P42-1: this page load only). */
  firmware: string | null;
  /** Whether the person chose a file in this page load (a review for another file is then withdrawn). */
  chosen: boolean;
  last: { status: OtaStatus; library: Library | null; at: number } | null;
  results: Map<string, { response: OtaUpdateResponse; requestKey: string }>;
  shown: Set<string>;
  seenRunning: Set<string>;
  recovering: Map<string, "reanchor" | "usb">;
  read: { hub: OtaHubState; installation: object; value: OtaRead } | null;
};

let store = new WeakMap<object, Memory>();

function mem(session: object): Memory {
  let m = store.get(session);
  if (!m) {
    m = { selected: { sha: null, ids: [] }, firmware: null, chosen: false, last: null, results: new Map(), shown: new Set(), seenRunning: new Set(), recovering: new Map(), read: null };
    store.set(session, m);
  }
  return m;
}

/** A new fixture hub: nothing this browser remembered about the old one applies. */
export function resetFirmwareMemory() {
  store = new WeakMap();
}

export const fwMemory = {
  selected: (s: object): { sha: string | null; ids: string[] } => mem(s).selected,
  setSelected: (s: object, sha: string | null, ids: string[]) => { mem(s).selected = { sha, ids }; },
  /** The library file chosen in this page load (null: follow the hub's current firmware). */
  firmware: (s: object): string | null => mem(s).firmware,
  setFirmware: (s: object, sha: string | null) => { mem(s).firmware = sha; },
  /** The person chose a file in the library (an action, not a default). */
  chosen: (s: object): boolean => mem(s).chosen,
  markChosen: (s: object) => { mem(s).chosen = true; },
  /** The hub's answer to a request sent from this page load, by the operations it created. */
  result: (s: object, ops: string) => mem(s).results.get(ops),
  setResult: (s: object, ops: string, value: { response: OtaUpdateResponse; requestKey: string }) => { mem(s).results.set(ops, value); },
  /** Operations whose success this page load already showed (the transition plays once). */
  shown: (s: object, op: string) => mem(s).shown.has(op),
  markShown: (s: object, op: string) => { mem(s).shown.add(op); },
  /** Operations this page load saw still running (their success then arrives as a transition). */
  seenRunning: (s: object, op: string) => mem(s).seenRunning.has(op),
  markRunning: (s: object, op: string) => { mem(s).seenRunning.add(op); },
  /** Recovery started from this page load, until the person leaves its result. */
  recovering: (s: object, nodeId: string) => mem(s).recovering.get(nodeId) ?? null,
  setRecovering: (s: object, nodeId: string, kind: "reanchor" | "usb") => { mem(s).recovering.set(nodeId, kind); },
  clearRecovering: (s: object, nodeId: string) => { mem(s).recovering.delete(nodeId); },
};

export type OtaRead = { status: OtaStatus | null; library: Library | null; live: boolean; at: number | null };

/**
 * `GET /api/ota`, the canonical read model, whenever the hub has news
 * (the fixture's stand-in for the WebSocket nudge and the 30 s poll).
 * While the hub does not answer: the last answer, marked not live. One
 * answer object per hub state, so what is derived from it stays stable.
 */
export function useOtaRead(session: object, installation: object): OtaRead {
  return readFor(session, useOtaHub(), installation);
}

/** `installation`: the P3 hub's state (its nodes, and whether it is reachable) is part of the answer. */
function readFor(session: object, hub: OtaHubState, installation: object): OtaRead {
  const m = mem(session);
  if (m.read && m.read.hub === hub && m.read.installation === installation) return m.read.value;
  const answer = otaHub.read();
  let value: OtaRead;
  if (answer.ok) {
    const lib = otaHub.library();
    const library = lib.ok ? lib.body : null;
    m.last = { status: answer.body, library, at: hub.clock };
    value = { status: answer.body, library, live: true, at: hub.clock };
  } else {
    value = { status: m.last?.status ?? null, library: m.last?.library ?? null, live: false, at: m.last?.at ?? null };
  }
  m.read = { hub, installation, value };
  return value;
}

export function clockAt(ms: number | null): string {
  if (ms === null) return "an earlier time";
  const t = new Date(ms);
  return `${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")} UTC`;
}
