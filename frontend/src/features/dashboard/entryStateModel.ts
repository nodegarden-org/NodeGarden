import type { GardenHealthResponse } from "../../api/gardenHealth";
import type { SetupState } from "../../api/setupState";
import type { GardenListItem } from "../../api/types";
import {
  createOverviewPageModel,
  type OverviewPageModel,
} from "./dashboardModels";

export type OverviewEntryStateName =
  | "first_run"
  | "nothing_yet"
  | "dormant_gardens"
  | "waiting_for_first_reading"
  | "populated";

export type OverviewEntryPresentation = {
  state: OverviewEntryStateName;
  pageModel: OverviewPageModel | null;
};

type OverviewEntryFacts = {
  setupState?: SetupState;
  gardenHealth?: GardenHealthResponse;
  gardens?: GardenListItem[];
  current?: boolean;
};

export function isOverviewEntryRoute(pathname: string): boolean {
  return pathname === "/";
}

/**
 * One presentation-state boundary for the Overview entry journey.
 * Backend health/completeness facts remain canonical; this function only
 * chooses which frozen composition can represent them.
 */
export function deriveOverviewEntryState({
  setupState,
  gardenHealth,
  gardens,
  current,
}: OverviewEntryFacts): OverviewEntryPresentation {
  if (setupState?.show_first_run) {
    return { state: "first_run", pageModel: null };
  }

  if (gardenHealth && (gardens || current === false)) {
    const pageModel = createOverviewPageModel(gardenHealth, gardens, current);
    return { state: pageModel.stage, pageModel };
  }

  return { state: "populated", pageModel: null };
}
