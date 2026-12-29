/**
 * FIXTURE ADAPTER — supported hardware and sensor recipes (UX W09C.05–06).
 *
 * The measurement vocabulary and the SensorRecipe catalog exactly as the
 * hub serves them (`GET /api/measurements`, `GET /api/sensor-recipes`).
 * The JSON files are the repository's existing API fixtures; the hub test
 * `hub/tests/test_alpha_p3_reference_plans.py` binds them to the live
 * catalog. The reference never adds, edits or infers a recipe: choices,
 * identification guidance and constraints are read from here.
 *
 * Type-only imports from src/api keep the shapes aligned with production
 * without bundling its HTTP client.
 */
import type { MeasurementOption, SensorRecipe } from "../../../src/api/sensorRecipes";
import measurementsJson from "../../../src/api/__fixtures__/measurements.json";
import recipesJson from "../../../src/api/__fixtures__/sensor-recipes.json";

export const MEASUREMENTS = (measurementsJson as { items: MeasurementOption[] }).items;
export const RECIPES = (recipesJson as unknown as { items: SensorRecipe[] }).items;

export function recipe(recipeId: string): SensorRecipe {
  const found = RECIPES.find((r) => r.recipe_id === recipeId);
  if (!found) throw new Error(`unknown recipe ${recipeId}`);
  return found;
}

export function measurement(id: string): MeasurementOption {
  const found = MEASUREMENTS.find((m) => m.measurement === id);
  if (!found) throw new Error(`unknown measurement ${id}`);
  return found;
}

export type { MeasurementOption, SensorRecipe };
