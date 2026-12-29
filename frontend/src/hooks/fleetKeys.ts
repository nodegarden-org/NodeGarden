import type { FleetFilters } from "../api/fleet";

export type FleetQueryFilters = FleetFilters;

/**
 * Canonical query-key authority for the Fleet operator read model.
 *
 * Realtime invalidation targets every GET /api/fleet list variant without
 * coupling the operator read model to the legacy node list.
 */
export const fleetKeys = {
  all: ["fleet"] as const,
  lists: () => [...fleetKeys.all, "list"] as const,
  list: (filters?: FleetQueryFilters) => [
    ...fleetKeys.lists(),
    filters ?? {},
  ] as const,
};
