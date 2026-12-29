import { useQuery } from "@tanstack/react-query";
import { getSettings, getNotificationChannels, getBrokerCredentials, getMediaStorage } from "../api/settings";

export const settingsKeys = {
  all:           ["settings"] as const,
  list:          () => [...settingsKeys.all, "list"] as const,
  notifications: () => [...settingsKeys.all, "notifications"] as const,
  broker:        () => [...settingsKeys.all, "broker"] as const,
  mediaStorage:  () => [...settingsKeys.all, "media-storage"] as const,
};

// Fresh reads are independent. A failed aggregate or broker request must
// never turn a successful settings read into a failed one.
const fresh = { retry: false, staleTime: 0 } as const;

export function useMediaStorage(offline: boolean) {
  return useQuery({
    ...fresh, enabled: !offline, queryKey: settingsKeys.mediaStorage(),
    queryFn: ({ signal }) => getMediaStorage(signal),
  });
}

export function useSettings(offline: boolean) {
  return useQuery({
    ...fresh, enabled: !offline, queryKey: settingsKeys.list(),
    queryFn: ({ signal }) => getSettings(signal),
  });
}

export function useNotificationChannels() {
  return useQuery({
    ...fresh, queryKey: settingsKeys.notifications(),
    queryFn: getNotificationChannels,
  });
}

export function useBrokerCredentials(offline: boolean) {
  return useQuery({
    ...fresh, enabled: !offline, queryKey: settingsKeys.broker(),
    queryFn: ({ signal }) => getBrokerCredentials(signal),
  });
}
