import { useQuery } from "@tanstack/react-query";
import {
  getMeasurements,
  getRecipeConflicts,
  getSensorRecipe,
  getSensorRecipes,
} from "../api/sensorRecipes";

export const sensorRecipeKeys = {
  all: ["sensorRecipes"] as const,
  list: () => [...sensorRecipeKeys.all, "list"] as const,
  detail: (id: string) => [...sensorRecipeKeys.all, "detail", id] as const,
  conflicts: (id: string) => [...sensorRecipeKeys.all, "conflicts", id] as const,
  measurements: () => ["measurements"] as const,
};

/**
 * The recipe catalog is static hub data — it changes only when the hub is
 * updated, so it never needs refetching within a session.
 */
const CATALOG_QUERY = {
  staleTime: Infinity,
  gcTime: Infinity,
} as const;

export function useSensorRecipes() {
  return useQuery({
    queryKey: sensorRecipeKeys.list(),
    queryFn: getSensorRecipes,
    ...CATALOG_QUERY,
  });
}

export function useSensorRecipe(recipeId: string | null | undefined) {
  return useQuery({
    queryKey: sensorRecipeKeys.detail(recipeId ?? ""),
    queryFn: () => getSensorRecipe(recipeId!),
    enabled: !!recipeId,
    ...CATALOG_QUERY,
  });
}

/** Which recipes Standard Mode refuses to plan alongside this one. */
export function useRecipeConflicts(recipeId: string | null | undefined) {
  return useQuery({
    queryKey: sensorRecipeKeys.conflicts(recipeId ?? ""),
    queryFn: () => getRecipeConflicts(recipeId!),
    enabled: !!recipeId,
    ...CATALOG_QUERY,
  });
}

/** The measurement vocabulary, each with the recipes that can deliver it. */
export function useMeasurements() {
  return useQuery({
    queryKey: sensorRecipeKeys.measurements(),
    queryFn: getMeasurements,
    ...CATALOG_QUERY,
  });
}
