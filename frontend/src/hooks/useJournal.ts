import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { getGardens } from "../api/gardens";
import { getNodes } from "../api/nodes";
import {
  createJournalEntry,
  deleteJournalEntry,
  getJournalFilterOptions,
  getJournalItem,
  getJournalItems,
  getJournalClock,
  patchJournalEntry,
  type CreateJournalEntryRequest,
  type JournalListFilters,
  type PatchJournalEntryRequest,
} from "../api/journal";

export const journalKeys = {
  all: ["journal"] as const,
  lists: () => [...journalKeys.all, "list"] as const,
  list: (filters: JournalListFilters) => [...journalKeys.lists(), filters] as const,
  details: () => [...journalKeys.all, "detail"] as const,
  detail: (itemId: string) => [...journalKeys.details(), itemId] as const,
  filterOptions: () => [...journalKeys.all, "filter-options"] as const,
  filterOptionRange: (dateFrom: string, dateTo: string) =>
    [...journalKeys.filterOptions(), { dateFrom, dateTo }] as const,
  state: () => [...journalKeys.all, "state"] as const,
};

/** Hub-owned today plus whether the Journal has ever held anything. */
export function useJournalState(observeOnly = false) {
  return useQuery({
    queryKey: journalKeys.state(),
    queryFn: ({ signal }) => getJournalClock(signal),
    refetchInterval: 30_000,
    refetchOnWindowFocus: "always",
    // The editor samples its own opening minute exactly once.
    refetchOnMount: observeOnly ? false : "always",
  });
}

export function useJournalItems(filters: JournalListFilters, enabled: boolean, zone?: string) {
  return useQuery({
    queryKey: [...journalKeys.list(filters), zone],
    queryFn: ({ signal }) => getJournalItems(filters, signal),
    enabled,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
    refetchInterval: 30_000,
  });
}

export function useJournalItem(itemId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: journalKeys.detail(itemId ?? ""),
    queryFn: ({ signal }) => getJournalItem(itemId!, signal),
    enabled: enabled && Boolean(itemId),
    retry: false,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
    refetchInterval: 30_000,
  });
}

export function useJournalFilterOptions(
  dateFrom: string,
  dateTo: string,
  enabled: boolean,
  zone?: string,
) {
  return useQuery({
    queryKey: [...journalKeys.filterOptionRange(dateFrom, dateTo), zone],
    queryFn: ({ signal }) => getJournalFilterOptions(dateFrom, dateTo, signal),
    enabled,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
    refetchInterval: 30_000,
  });
}

export function useJournalContextSources(enabled: boolean) {
  const gardens = useQuery({
    queryKey: ["gardens", "list"],
    queryFn: getGardens,
    enabled,
  });
  const nodes = useQuery({
    queryKey: ["nodes", "list", {}],
    queryFn: () => getNodes(),
    enabled,
  });
  return { gardens, nodes };
}

function invalidateJournalCollections(qc: ReturnType<typeof useQueryClient>) {
  qc.invalidateQueries({ queryKey: journalKeys.lists() });
  qc.invalidateQueries({ queryKey: journalKeys.filterOptions() });
  // Visible contents and historical first use are separate facts.
  qc.invalidateQueries({ queryKey: journalKeys.state() });
}

export function useCreateJournalEntry() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: (data: CreateJournalEntryRequest) => createJournalEntry(data),
    onSuccess: (entry) => {
      qc.setQueryData(journalKeys.detail(entry.item_id), entry);
      invalidateJournalCollections(qc);
    },
  });
}

export function usePatchJournalEntry() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: ({ entryId, update }: {
      entryId: string;
      update: PatchJournalEntryRequest;
    }) => patchJournalEntry(entryId, update),
    onSuccess: (entry, { entryId }) => {
      qc.setQueryData(journalKeys.detail(entryId), entry);
      invalidateJournalCollections(qc);
    },
  });
}

export function useDeleteJournalEntry() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: ({ entryId, expectedRevision }: { entryId: string; expectedRevision: number }) =>
      deleteJournalEntry(entryId, expectedRevision),
    onSuccess: (_data, { entryId }) => {
      qc.removeQueries({ queryKey: journalKeys.detail(entryId) });
      invalidateJournalCollections(qc);
    },
  });
}
