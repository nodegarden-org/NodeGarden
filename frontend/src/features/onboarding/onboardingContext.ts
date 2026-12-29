import type { GardenListItem } from "../../api/types";

export type OnboardingSelection = {
  gardenId: string | null;
  gardenName: string | null;
  gardenWasDormantAtSelection: boolean;
  systemId: string | null;
  systemName: string | null;
};

export function resolveOnboardingContext(
  gardenId: string | null,
  systemId: string | null,
  gardens: GardenListItem[],
): OnboardingSelection {
  const garden = gardens.find((item) => item.garden_id === gardenId);
  if (!garden) return emptyOnboardingSelection();
  const system = garden.systems.find((item) => item.system_id === systemId);
  return {
    gardenId: garden.garden_id,
    gardenName: garden.name,
    gardenWasDormantAtSelection: garden.node_count === 0,
    systemId: system?.system_id ?? null,
    systemName: system?.name ?? null,
  };
}

export function resolveOnboardingContextFromSearch(
  searchParams: URLSearchParams,
  gardens: GardenListItem[],
): OnboardingSelection {
  return resolveOnboardingContext(
    singleContextValue(searchParams, "garden_id"),
    singleContextValue(searchParams, "system_id"),
    gardens,
  );
}

export function applyOnboardingContextSnapshot(
  selection: OnboardingSelection,
  gardens: GardenListItem[],
  searchParams: URLSearchParams,
  initializeFromUrl: boolean,
): OnboardingSelection {
  return initializeFromUrl
    ? resolveOnboardingContextFromSearch(searchParams, gardens)
    : reconcileOnboardingSelection(selection, gardens);
}

export function reconcileOnboardingSelection(
  selection: OnboardingSelection,
  gardens: GardenListItem[],
): OnboardingSelection {
  if (!selection.gardenId) return selection;
  const garden = gardens.find((item) => item.garden_id === selection.gardenId);
  if (!garden) return emptyOnboardingSelection();
  if (!selection.systemId) {
    return {
      ...selection,
      gardenName: garden.name,
    };
  }
  const system = garden.systems.find((item) => item.system_id === selection.systemId);
  return system ? {
    ...selection,
    gardenName: garden.name,
    systemName: system.name,
  } : {
    ...selection,
    gardenName: garden.name,
    systemId: null,
    systemName: null,
  };
}

/**
 * Whether the URL context still has to be applied for `identity`
 * (node id + search). `consumed` is the identity the wizard has already
 * applied — either by initializing from the URL or because the user made a
 * deliberate assignment change under that same identity.
 */
export function shouldInitializeFromUrl(
  consumed: string | null,
  identity: string,
): boolean {
  return consumed !== identity;
}

/**
 * A deliberate garden/system change consumes the URL context: a later first
 * successful gardens response must reconcile that choice, never overwrite it
 * with the query parameters again.
 */
export function assignmentPatchConsumesUrlContext(
  patch: Partial<OnboardingSelection>,
): boolean {
  return "gardenId" in patch || "systemId" in patch;
}

export function onboardingSearch(searchParams: URLSearchParams): string {
  const query = searchParams.toString();
  return query ? `?${query}` : "";
}

function singleContextValue(
  searchParams: URLSearchParams,
  key: "garden_id" | "system_id",
): string | null {
  const values = searchParams.getAll(key);
  if (values.length !== 1 || values[0].length === 0) return null;
  return values[0];
}

function emptyOnboardingSelection(): OnboardingSelection {
  return {
    gardenId: null,
    gardenName: null,
    gardenWasDormantAtSelection: false,
    systemId: null,
    systemName: null,
  };
}
