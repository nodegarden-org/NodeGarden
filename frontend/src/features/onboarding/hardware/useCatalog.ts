import { useMemo } from "react";
import { useMeasurements, useSensorRecipes } from "../../../hooks/useSensorRecipes";
import { sensorCatalog } from "./sensorCatalog";
import { wiringCatalog } from "./wiringCatalog";

export function useCatalog() {
  const measurements = useMeasurements();
  const recipes = useSensorRecipes();
  const catalog = useMemo(() => {
    if (!measurements.data || !recipes.data) return null;
    const sensors = sensorCatalog(measurements.data.items,recipes.data.items);
    // An incomplete catalogue is not permission to substitute another module.
    if (measurements.data.items.some(m=>m.recipes.some(r=>!sensors.findRecipe(r.recipe_id)))) return null;
    return {sensors,wiring:wiringCatalog(sensors)};
  }, [measurements.data,recipes.data]);
  return {catalog, loading:measurements.isLoading || recipes.isLoading};
}
