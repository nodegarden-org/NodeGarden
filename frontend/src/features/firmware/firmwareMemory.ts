import { useContext, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { keepPreviousData, onlineManager, useQuery, useQueryClient } from "@tanstack/react-query";
import { getFirmwareLibrary, type OtaStatus } from "../../api/firmware";
import { firmwareKeys } from "../../hooks/useFirmware";
import { livingCurrent } from "../../hooks/useLivingCurrent";
import { WSContext } from "../../providers/WebSocketContext";
import { OTA_STATUS_POLL_MS } from "./otaPresentation";
import type { Library } from "./library";

// Only a tab's current page load owns unconfirmed intent. Reloads recover
// operations from the Hub via their IDs, never by submitting a saved form.
export const session = {};

type Memory = {
  /** Selected nodes, and the SHA-256 of the firmware they were selected for (never carried to another file). */
  selected: { sha: string | null; ids: string[] };
  /** The library file the person chose; null: the hub's current firmware (OD-P42-1: this page load only). */
  firmware: string | null;
  /** Whether the person chose a file in this page load (a review for another file is then withdrawn). */
  chosen: boolean;
  shown: Set<string>;
  seenRunning: Set<string>;
  recovering: Map<string, string | null>;
};

const store = new WeakMap<object, Memory>();

function mem(session: object): Memory {
  let m = store.get(session);
  if (!m) {
    m = { selected: { sha: null, ids: [] }, firmware: null, chosen: false, shown: new Set(), seenRunning: new Set(), recovering: new Map() };
    store.set(session, m);
  }
  return m;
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
  /** Operations whose success this page load already showed (the transition plays once). */
  shown: (s: object, op: string) => mem(s).shown.has(op),
  markShown: (s: object, op: string) => { mem(s).shown.add(op); },
  /** Operations this page load saw still running (their success then arrives as a transition). */
  seenRunning: (s: object, op: string) => mem(s).seenRunning.has(op),
  markRunning: (s: object, op: string) => { mem(s).seenRunning.add(op); },
  /** Recovery started from this page load, until the person leaves its result. */
  recovering: (s: object, nodeId: string) => mem(s).recovering.get(nodeId),
  setRecovering: (s: object, nodeId: string, previousHello: string | null) => { mem(s).recovering.set(nodeId, previousHello); },
  clearRecovering: (s: object, nodeId: string) => { mem(s).recovering.delete(nodeId); },
};


export type OtaRead = {
  status: OtaStatus | null;
  library: Library | null;
  live: boolean;
  actionable: boolean;
  fetching: boolean;
  at: number | null;
  loading: boolean;
  refresh: () => void;
};

export function useOtaRead(explicit: string | null): OtaRead {
  const connection = useContext(WSContext);
  const client = useQueryClient();
  const [since, setSince] = useState<number | null>(() => onlineManager.isOnline() ? 0 : null);
  useEffect(() => onlineManager.subscribe(online => {
    if (!online) {
      void client.cancelQueries({ queryKey: firmwareKeys.all });
      void client.invalidateQueries({ queryKey: firmwareKeys.all, refetchType: "none" });
    }
    setSince(online ? Date.now() : null);
  }), [client]);
  const key = [...firmwareKeys.ota(), "library", explicit] as const;
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getFirmwareLibrary(explicit, signal),
    placeholderData: keepPreviousData,
    refetchInterval: OTA_STATUS_POLL_MS,
    refetchOnWindowFocus: true,
    retry: false,
    staleTime: 0,
  });
  const invalidated = useSyncExternalStore(client.getQueryCache().subscribe,
    () => client.getQueryState(key)?.isInvalidated ?? false);
  const live = !query.isPlaceholderData && query.isFetchedAfterMount
    && since !== null && connection !== null
    && livingCurrent(connection.status, Math.max(since, connection.reconnectedAt), [query]);
  const status = query.data ?? null;
  const library = useMemo(() => {
    if (!status) return null;
    if (status.library) return status.library;
    // Older hubs can still report their current file and operations.
    const current = status.current_firmware_state === "available" ? status.current_firmware : null;
    return { listable: false, entries: current ? [{
      ...current, current: true, verdict: status.current_firmware_ota_v1,
    }] : [] };
  }, [status]);
  return {
    // A normal operation event does not mean the hub disconnected. Hold
    // confirmation during reconciliation without interrupting its stage.
    status, library, live, actionable: live && !invalidated, fetching: query.isFetching, at: query.dataUpdatedAt || null,
    loading: query.isLoading || query.isPlaceholderData || (!query.isFetchedAfterMount && query.isFetching),
    refresh: () => { void query.refetch(); },
  };
}

export function clockAt(ms: number | null): string {
  if (ms === null) return "an earlier time";
  const t = new Date(ms);
  return `${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")} UTC`;
}
