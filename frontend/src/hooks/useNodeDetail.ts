import { useEffect, useMemo, useRef } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getNodeAssessment,
  getNodeBatteryHistory,
  getNodeConfigRevision,
  getNodeDiagnosticsHistory,
  getNodeMeasurementInventory,
  getNodeTechnicalEvents,
  type MeasurementInventoryResponse,
  type NodeAssessmentResponse,
  type NodeHistoryParams,
  type TechnicalEventCursor,
  type TechnicalEventParams,
} from "../api/nodeDetail";
import { GARDEN_HEALTH_REFETCH_INTERVAL_MS } from "./useGardenHealth";
import { isLiving, type LivingAssessment } from "../lib/livingAssessment";
import { hasReadingEvidence } from "../features/nodes/nodeDetailPresentation";
import { useNodeLivingCurrent } from "./useLivingCurrent";
import { useNode } from "./useNodes";
import { nodeDetailKeys } from "./nodeDetailKeys";
import {
  buildNodeTabRoster,
  deriveNodeRouteState,
  identitiesForResources,
  reconcileAppliedRevisions,
  registrationConflict,
  resourcePresentationState,
} from "../features/nodes/nodeDetailModel";

export function useNodeMeasurementInventory(nodeId: string, enabled = true) {
  return useQuery({
    queryKey: nodeDetailKeys.inventory(nodeId),
    queryFn: () => getNodeMeasurementInventory(nodeId),
    refetchInterval: GARDEN_HEALTH_REFETCH_INTERVAL_MS,
    retry: false,
    enabled: Boolean(nodeId) && enabled,
  });
}

export function useNodeAssessment(nodeId: string, enabled = true) {
  return useQuery({
    queryKey: nodeDetailKeys.assessment(nodeId),
    queryFn: () => getNodeAssessment(nodeId),
    refetchInterval: GARDEN_HEALTH_REFETCH_INTERVAL_MS,
    retry: false,
    enabled: Boolean(nodeId) && enabled,
  });
}

export function useNodeAppliedConfigRevision(
  nodeId: string,
  version: number | null,
  enabled = true,
  registration?: string,
) {
  return useQuery({
    queryKey: [...nodeDetailKeys.configRevision(nodeId, version), registration],
    queryFn: () => getNodeConfigRevision(nodeId, version!),
    enabled: Boolean(nodeId) && version !== null && enabled,
  });
}

/**
 * Diagnostics history. `enabled` keeps this off until the section that shows it
 * is actually open — it is a heavy query and Node Info must not pull it just
 * because the tab was reached.
 */
export function useNodeDiagnosticsHistory(
  nodeId: string,
  params: NodeHistoryParams,
  enabled = true,
) {
  return useQuery({
    queryKey: nodeDetailKeys.diagnosticsHistory(nodeId, params),
    queryFn: () => getNodeDiagnosticsHistory(nodeId, params),
    enabled: Boolean(nodeId) && enabled,
  });
}

export function useNodeBatteryHistory(
  nodeId: string,
  params: NodeHistoryParams,
  enabled = true,
) {
  return useQuery({
    queryKey: nodeDetailKeys.batteryHistory(nodeId, params),
    queryFn: () => getNodeBatteryHistory(nodeId, params),
    enabled: Boolean(nodeId) && enabled,
  });
}

/**
 * Technical events, paged by the hub's composite cursor. Older pages are asked
 * for with exactly the cursor the previous page returned.
 */
export function useNodeTechnicalEvents(
  nodeId: string,
  params: TechnicalEventParams,
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: nodeDetailKeys.eventsList(nodeId, params),
    queryFn: ({ pageParam }) => getNodeTechnicalEvents(nodeId, {
      ...params,
      beforeOccurredAt: pageParam?.before_occurred_at,
      beforeEventId: pageParam?.before_event_id,
    }),
    initialPageParam: null as TechnicalEventCursor | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
    enabled: Boolean(nodeId) && enabled,
  });
}

// Separate Hub reads may straddle a change even within one Applied revision.
// Compare their shared facts, not the age of a reading or the REST arrival order.
function sameVerdict(a: LivingAssessment, b: LivingAssessment) {
  return a.status === b.status && a.reason === b.reason && a.message === b.message
    && a.node_id === b.node_id && a.measurement_id === b.measurement_id
    && a.open_alert_count === b.open_alert_count && a.data_gap === b.data_gap;
}

// Keep an unconfirmed closure historical. Select a whole Hub response so
// the verdict stays paired with its own time and episode evidence.
function historicalSummary(readings: MeasurementInventoryResponse, report: NodeAssessmentResponse) {
  if (readings.living.open_alert_count && !report.living.open_alert_count) return readings;
  if (report.living.open_alert_count && !readings.living.open_alert_count) return report;
  if (readings.living.status === "green") return report;
  if (report.living.status === "green") return readings;
  return Date.parse(report.generated_at) > Date.parse(readings.generated_at) ? report : readings;
}

/**
 * Coordinates the three truth resources and Applied Config capability.
 * It never derives Trust, Completeness, liveness, counts, or action policy.
 */
export function useNodeDetailState(nodeId: string, verifyRegistration = false) {
  const queryClient = useQueryClient();
  const snapshot = useNode(nodeId, verifyRegistration);
  const provisioned = snapshot.data?.provisioning_state === "provisioned";
  const inventory = useNodeMeasurementInventory(nodeId, provisioned);
  const assessment = useNodeAssessment(nodeId, provisioned);
  const appliedVersion = snapshot.data?.config?.applied_revision_status === "known"
    ? snapshot.data.config.applied_version
    : null;
  const appliedConfig = useNodeAppliedConfigRevision(nodeId, appliedVersion, provisioned, snapshot.data?.registration_id);

  const reconciliation = useMemo(() => {
    if (!snapshot.data || !inventory.data || !assessment.data) return null;
    return reconcileAppliedRevisions(identitiesForResources({
      snapshot: snapshot.data,
      inventory: inventory.data,
      assessment: assessment.data,
    }));
  }, [assessment.data, inventory.data, snapshot.data]);

  const registrationChanged = registrationConflict(snapshot.data, inventory.data, assessment.data);
  const reconciling = registrationChanged || reconciliation?.state === "reconciling";
  const verified = useNodeLivingCurrent(nodeId, snapshot, inventory, assessment);
  const readings = inventory.data;
  const report = assessment.data;
  const verdictConflict = isLiving(readings?.living) && isLiving(report?.living)
    && !sameVerdict(readings.living, report.living);
  const observationConflict = verdictConflict || (snapshot.data && report && (
    snapshot.data.connectivity_status !== report.freshness.connectivity_status
    || snapshot.data.runtime_mode !== report.preconditions.power.runtime_mode
  ));
  // Current headings always use the rows' source.
  const summary = verdictConflict ? historicalSummary(readings, report) : readings?.living ? readings : report;
  // Exclude timestamps, readings and episode lists from the retry key.
  const reconciliationSignature = reconciling ? JSON.stringify([
    snapshot.data?.registration_id, snapshot.data?.config?.applied_version,
    inventory.data?.registration_id, inventory.data?.applied_revision_status, inventory.data?.applied_version,
    assessment.data?.registration_id, assessment.data?.applied_revision_status, assessment.data?.applied_version,
  ]) : observationConflict ? nodeId : null;

  const lastRefetchedMismatch = useRef<string | null>(null);
  useEffect(() => {
    // Let the other responses settle before a single targeted retry. A
    // transient agreement mid-refresh must not rearm a persistent mismatch.
    if (!reconciling && (snapshot.isFetching || inventory.isFetching || assessment.isFetching || !verified)) return;
    if (!reconciliationSignature) {
      lastRefetchedMismatch.current = null;
      return;
    }
    if (lastRefetchedMismatch.current === reconciliationSignature) return;
    lastRefetchedMismatch.current = reconciliationSignature;
    void snapshot.refetch();
    void inventory.refetch();
    void assessment.refetch();
    if (reconciling) {
      void queryClient.invalidateQueries({ queryKey: nodeDetailKeys.config(nodeId) });
      void queryClient.invalidateQueries({ queryKey: nodeDetailKeys.configRevisions(nodeId) });
    }
  }, [assessment, inventory, nodeId, queryClient, reconciling, reconciliationSignature, snapshot, verified]);

  const roster = useMemo(() => {
    const inventoryResource = inventory.data
      ? { state: inventory.isError ? "error" as const : "ready" as const, data: inventory.data }
      : inventory.isError
        ? { state: "error" as const }
        : { state: "loading" as const };

    const appliedIdentity = snapshot.data?.config?.applied_revision_status ?? "unknown";
    const cameraResource = appliedIdentity === "absent"
      ? { state: "ready" as const, data: "absent" as const }
      : appliedIdentity !== "known"
        ? { state: "error" as const }
        : appliedConfig.data
          ? {
              state: appliedConfig.isError ? "error" as const : "ready" as const,
              data: appliedConfig.data.body.camera === null ? "absent" as const : "present" as const,
            }
          : appliedConfig.isError
            ? { state: "error" as const }
            : { state: "loading" as const };

    return buildNodeTabRoster({
      provisioning_state: snapshot.data?.provisioning_state ?? "discovered",
      inventory: inventoryResource,
      applied_camera: cameraResource,
    });
  }, [appliedConfig.data, appliedConfig.isError, inventory.data, inventory.isError, snapshot.data]);

  return {
    registrationChanged,
    summary,
    livingCurrent: verified && !reconciling && !observationConflict
      && snapshot.data?.node_id === nodeId && Boolean(snapshot.data.registration_id)
      && isLiving(report?.living) && isLiving(readings?.living)
      && (readings.living.node_id === null || readings.living.node_id === nodeId)
      && readings.items.every((item) => hasReadingEvidence(item, nodeId)),
    snapshot,
    inventory,
    assessment,
    appliedConfig,
    reconciliation,
    roster,
    roster_is_current: provisioned
      && reconciliation?.state === "correlated"
      && !snapshot.isError
      && !inventory.isError
      && !(
        snapshot.data?.config?.applied_revision_status === "known"
        && appliedConfig.isError
      ),
    route: deriveNodeRouteState({
      nodeId,
      snapshot: snapshot.data,
      isPending: snapshot.isPending,
      error: snapshot.error,
    }),
    resource_states: {
      snapshot: resourcePresentationState({
        hasData: Boolean(snapshot.data),
        isPending: snapshot.isPending,
        isError: snapshot.isError,
        isReconciling: reconciling,
      }),
      inventory: resourcePresentationState({
        hasData: Boolean(inventory.data),
        isPending: inventory.isPending,
        isError: inventory.isError,
        isReconciling: reconciling,
      }),
      assessment: resourcePresentationState({
        hasData: Boolean(assessment.data),
        isPending: assessment.isPending,
        isError: assessment.isError,
        isReconciling: reconciling,
      }),
    },
  };
}
