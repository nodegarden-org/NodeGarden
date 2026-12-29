import {
  useInfiniteQuery,
  useQuery,
  useMutation,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { journalKeys } from "./useJournal";
import { nodeDetailKeys } from "./nodeDetailKeys";
import { gardenHealthKeys } from "./useGardenHealth";
import { ApiClientError } from "../api/client";
import type { AlertEventCursor } from "../api/types";
import {
  getAlertRules,
  getAlertRule,
  createAlertRule,
  patchAlertRule,
  deleteAlertRule,
  previewAlertRuleImpact,
  getAlertEvents,
} from "../api/alerts";

// ---------------------------------------------------------------------------
// Query key factory
// ---------------------------------------------------------------------------

export const alertKeys = {
  all:    ["alerts"] as const,
  rules:  () => [...alertKeys.all, "rules"] as const,
  rulesList: (filters?: Parameters<typeof getAlertRules>[0]) =>
    [...alertKeys.rules(), filters ?? {}] as const,
  rule:   (id: string) => [...alertKeys.all, "rule", id] as const,
  impactPreviews: () => [...alertKeys.all, "impact-preview"] as const,
  impactPreview: (input: Parameters<typeof previewAlertRuleImpact>[0]) =>
    [...alertKeys.impactPreviews(), input.scope_type, input.scope_id, input.measurement_id] as const,
  events: () => [...alertKeys.all, "events"] as const,
  attention: () => [...alertKeys.events(), "attention"] as const,
};

// ---------------------------------------------------------------------------
// Rules — queries
// ---------------------------------------------------------------------------

export function useAlertRules(
  filters?: Parameters<typeof getAlertRules>[0],
  options?: { enabled?: boolean },
) {
  return useQuery({
    queryKey: alertKeys.rulesList(filters),
    queryFn: () => getAlertRules(filters),
    enabled: options?.enabled,
  });
}

export function useAlertRule(ruleId: string) {
  return useQuery({
    queryKey: alertKeys.rule(ruleId),
    queryFn: () => getAlertRule(ruleId),
  });
}

export function useRuleImpactPreview(
  input: Parameters<typeof previewAlertRuleImpact>[0] | null,
) {
  const queryInput = input ?? {
    scope_type: "global" as const,
    scope_id: null,
    measurement_id: "",
  };
  return useQuery({
    queryKey: alertKeys.impactPreview(queryInput),
    queryFn: ({ signal }) => previewAlertRuleImpact(queryInput, signal),
    enabled: input !== null,
    staleTime: 0,
    retry: false,
  });
}

// ---------------------------------------------------------------------------
// Rules — mutations
// ---------------------------------------------------------------------------

// A rule change can affect the assessment even without opening or closing
// an episode. Reconcile local writes and WebSocket echoes identically.
export const ruleChangeKeys = [
  alertKeys.rules(),
  alertKeys.impactPreviews(),
  alertKeys.events(),
  journalKeys.lists(),
  nodeDetailKeys.root,
  gardenHealthKeys.detail(),
] as const;

function invalidateRuleChange(qc: QueryClient) {
  for (const queryKey of ruleChangeKeys) {
    void qc.cancelQueries({ queryKey });
    void qc.invalidateQueries({ queryKey });
  }
}

export function useCreateAlertRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: createAlertRule,
    onSuccess: () => {
      invalidateRuleChange(qc);
    },
  });
}

export function usePatchAlertRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      ruleId,
      update,
    }: {
      ruleId: string;
      update: Parameters<typeof patchAlertRule>[1];
    }) => patchAlertRule(ruleId, update),
    retry: false,
    onError: (error, { ruleId, update }) => {
      if (update.expected_condition && error instanceof ApiClientError && error.status === 409) {
        void qc.invalidateQueries({ queryKey: alertKeys.rules() });
        void qc.invalidateQueries({ queryKey: alertKeys.rule(ruleId) });
      }
    },
    onSuccess: (_data, { ruleId }) => {
      invalidateRuleChange(qc);
      qc.invalidateQueries({ queryKey: alertKeys.rule(ruleId) });
    },
  });
}

export function useDeleteAlertRule() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (ruleId: string) => deleteAlertRule(ruleId),
    onSuccess: () => {
      invalidateRuleChange(qc);
    },
  });
}

// ---------------------------------------------------------------------------
// Events — queries
// ---------------------------------------------------------------------------

/** Paged history only. Current episodes arrive with the measurement inventory. */
export function useInfiniteAlertEvents(
  filters?: Parameters<typeof getAlertEvents>[0],
  options?: { enabled?: boolean; registration?: string },
) {
  return useInfiniteQuery({
    queryKey: [...alertKeys.events(), "infinite", filters ?? {}, options?.registration],
    queryFn: ({ pageParam }) => getAlertEvents({
      ...filters,
      beforeTriggeredAt: pageParam?.before_triggered_at,
      beforeAlertEventId: pageParam?.before_alert_event_id,
    }),
    initialPageParam: null as AlertEventCursor | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
    enabled: options?.enabled,
  });
}

// Episodes have no client-side resolve mutation. Alpha closes them from
// physical recovery or Rule/topology reconciliation in the hub; the backend
// compatibility endpoint is not wired to any product surface.
