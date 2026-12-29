import { apiJsonRequest } from "./client";

export type SetupState = {
  first_run_completed_at: string | null;
  has_gardens: boolean;
  has_provisioned_nodes: boolean;
  show_first_run: boolean;
};

export async function getSetupState() {
  const state = await apiJsonRequest<SetupState>("/setup-state");
  // A partial or contradictory answer cannot establish an empty installation.
  if (!state || typeof state.has_gardens !== "boolean" || typeof state.has_provisioned_nodes !== "boolean"
      || (state.first_run_completed_at !== null && !state.first_run_completed_at?.trim())
      || state.show_first_run !== (state.first_run_completed_at === null && !state.has_gardens && !state.has_provisioned_nodes)) {
    throw new Error("The hub could not confirm setup status.");
  }
  return state;
}

export function completeFirstRun() {
  return apiJsonRequest<SetupState>("/setup-state/complete", {
    method: "POST",
  });
}
