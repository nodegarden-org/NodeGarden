import type { QueryClient } from "@tanstack/react-query";
import { alertKeys } from "../hooks/useAlerts";
import { gardenKeys, NODE_LIST_QUERY_FAMILY } from "../hooks/useGardens";
import { journalKeys } from "../hooks/useJournal";
import { firmwareKeys } from "../hooks/useFirmware";
import { fleetKeys } from "../hooks/fleetKeys";
import { gardenHealthKeys } from "../hooks/useGardenHealth";
import { nodeDetailKeys } from "../hooks/nodeDetailKeys";
import type { InvalidationRule } from "./wsEventMap";

// Invalidation alone reuses an initial fetch with no cached data. Cancel it
// before a reconnect refetch so a pre-gap response cannot confirm the new link.
export function cancelAssessmentReads(client: QueryClient) {
  return Promise.all([
    client.cancelQueries({ queryKey: alertKeys.all }),
    client.cancelQueries({ queryKey: gardenKeys.lists() }),
    client.cancelQueries({ queryKey: NODE_LIST_QUERY_FAMILY }),
    client.cancelQueries({ queryKey: journalKeys.lists() }),
    client.cancelQueries({ queryKey: fleetKeys.lists() }),
    client.cancelQueries({ queryKey: firmwareKeys.all }),
    client.cancelQueries({ queryKey: gardenHealthKeys.all }),
    client.cancelQueries({ queryKey: nodeDetailKeys.root }),
  ]);
}

export type InvalidationTimers = Map<
  string,
  ReturnType<typeof setTimeout>
>;

export function applyQueryInvalidation(
  rule: InvalidationRule,
  queryClient: QueryClient,
  timers: InvalidationTimers,
): void {
  if (rule.queryKeys.length === 0) return;

  for (const key of rule.queryKeys) {
    const serialized = JSON.stringify(key);
    const existing = timers.get(serialized);
    if (existing) {
      clearTimeout(existing);
      timers.delete(serialized);
    }

    // Cancel before invalidating. Otherwise TanStack can reuse an initial
    // request (also on an inactive route) and accept its pre-event result.
    // Coalesce the network reads, never the revocation of old evidence.
    if (key[0] === alertKeys.all[0]
        || key[0] === gardenKeys.all[0]
        || (key[0] === NODE_LIST_QUERY_FAMILY[0] && key[1] === NODE_LIST_QUERY_FAMILY[1])
        || (key[0] === journalKeys.all[0] && key[1] === journalKeys.lists()[1])
        || key[0] === firmwareKeys.all[0]
        || key[0] === fleetKeys.all[0]
        || key[0] === gardenHealthKeys.all[0]
        || (key[0] === nodeDetailKeys.root[0] && key[1] === nodeDetailKeys.root[1])) {
      void queryClient.cancelQueries({ queryKey: key });
      if (rule.debounceMs) {
        void queryClient.invalidateQueries({ queryKey: key, refetchType: "none" });
      }
    }

    if (!rule.debounceMs) {
      void queryClient.invalidateQueries({ queryKey: key });
      continue;
    }

    const timer = setTimeout(() => {
      timers.delete(serialized);
      void queryClient.invalidateQueries({ queryKey: key });
    }, rule.debounceMs);

    timers.set(serialized, timer);
  }
}

export function clearQueryInvalidationTimers(
  timers: InvalidationTimers,
): void {
  for (const timer of timers.values()) clearTimeout(timer);
  timers.clear();
}
