import { useQuery } from "@tanstack/react-query";
import {
  getCurrentWiringPlan,
  previewWiringPlan,
  type WiringPlanRequest,
} from "../api/wiringPlan";

export const wiringPlanKeys = {
  all: ["wiringPlan"] as const,
  current: (nodeId: string) => [...wiringPlanKeys.all, "current", nodeId] as const,
  /**
   * The preview is keyed by the request and the node's resolved board context.
   *
   * The plan is a deterministic function of both. An unchanged selection is a
   * cache hit across rerenders, Back/Forward and step changes; a changed board
   * or selection is a different entry rather than a mutation of the old plan.
   * That keeps the returned plan unchanged without storing it a second time.
   */
  preview: (nodeId: string, boardContextKey: string, requestKey: string) =>
    [...wiringPlanKeys.all, "preview", nodeId, boardContextKey, requestKey] as const,
};

/**
 * Compute the plan for a request. A preview: it writes nothing and sends
 * nothing to the node.
 *
 * Disabled until the request is complete, because a partial request is not a
 * smaller question — it is a different one, and its refusal would be about
 * hardware the user has not finished choosing.
 */
export function useWiringPlanPreview(
  nodeId: string,
  request: WiringPlanRequest | null,
  requestKey: string | null,
  boardContextKey: string,
) {
  return useQuery({
    // The board is resolved server-side rather than carried in the request,
    // but it is still an input to the plan. A manual identity correction must
    // therefore create a new query instead of displaying the previous board's
    // cached wiring.
    queryKey: wiringPlanKeys.preview(nodeId, boardContextKey, requestKey ?? ""),
    queryFn: () => previewWiringPlan(nodeId, request!),
    enabled: !!request && !!requestKey,
    // A refusal is an answer about hardware, not a transient failure. Retrying
    // it four times only delays the explanation the user needs.
    retry: false,
    staleTime: Infinity,
    gcTime: Infinity,
  });
}

/** The plan for the node's applied config revision, or a truthful absence. */
export function useCurrentWiringPlan(nodeId: string | null | undefined) {
  return useQuery({
    queryKey: wiringPlanKeys.current(nodeId ?? ""),
    queryFn: ({signal}) => getCurrentWiringPlan(nodeId!, signal),
    staleTime: 0,
    enabled: !!nodeId,
  });
}
