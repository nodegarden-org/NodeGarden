import type {
  FleetItem,
  FleetOperationalItem,
  FleetPlacement,
  FleetSetupItem,
  FleetTechnicalContext,
} from "../../api/fleet";

export type FleetPresentationFilters = {
  search: string;
  gardenId: string;
};

export function fleetDisplayName(item: FleetItem): string {
  return item.identity.display_name ?? item.identity.fallback_label;
}

export function fleetPlacementLabel(placement: FleetPlacement): string | null {
  if (!placement.garden_name) return null;
  if (placement.scope === "system" && placement.system_name) {
    return `${placement.garden_name} · ${placement.system_name}`;
  }
  if (placement.scope === "garden_wide") {
    return `${placement.garden_name} · Garden-wide`;
  }
  return null;
}

export function fleetPowerLabel(context: FleetTechnicalContext): string | null {
  if (!context.power_policy) return null;
  const policy = {
    wired: "Wired",
    battery: "Battery",
    backup: "Backup",
  }[context.power_policy];
  if (context.battery_percent === null) return policy;
  return `${policy} · ${Math.round(context.battery_percent)}%`;
}

export function filterFleetItems(
  items: FleetItem[],
  filters: FleetPresentationFilters,
): FleetItem[] {
  const query = filters.search.trim().toLocaleLowerCase();
  return items.filter((item) => {
    const matchesGarden = filters.gardenId === "all"
      || item.placement.garden_id === filters.gardenId;
    if (!matchesGarden) return false;
    if (!query) return true;
    return [
      item.identity.display_name,
      item.identity.fallback_label,
      item.placement.garden_name,
      item.placement.system_name,
    ].some((value) => value?.toLocaleLowerCase().includes(query));
  });
}

export function partitionFleetItems(items: FleetItem[]): {
  setup: FleetSetupItem[];
  operational: FleetOperationalItem[];
} {
  const setup: FleetSetupItem[] = [];
  const operational: FleetOperationalItem[] = [];
  for (const item of items) {
    if (item.section === "setup") setup.push(item);
    else operational.push(item);
  }
  return { setup, operational };
}

export function fleetGardenOptions(items: FleetItem[]): Array<[string, string]> {
  const gardens = new Map<string, string>();
  for (const item of items) {
    const { garden_id: id, garden_name: name } = item.placement;
    if (id && name) gardens.set(id, name);
  }
  return [...gardens].sort((left, right) => left[1].localeCompare(right[1]));
}
