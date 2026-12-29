import type { QueryClient } from "@tanstack/react-query";
import { ApiClientError } from "../../api/client";
import { getGarden, patchGarden, patchSystem } from "../../api/gardens";
import type { GardenDetail, GardenListItem, ListResponse } from "../../api/types";
import { gardenKeys } from "../../hooks/useGardens";

// TanStack's mutation scope also serialises choices across dialog reopens
// and route remounts. The cache always holds the last confirmed image.
export function imageMutation(client: QueryClient, gardenId: string, systemId?: string) {
  const detail = gardenKeys.detail(gardenId);
  return {
    scope: { id: JSON.stringify(["illustration", gardenId, systemId]) },
    networkMode: "always" as const,
    async mutationFn(imageId: string) {
      const update = { image_id: imageId };
      try {
        const saved = systemId
          ? await patchSystem(gardenId, systemId, update)
          : await patchGarden(gardenId, update);
        if (saved?.image_id === imageId) return imageId;
      } catch (error) {
        if (error instanceof ApiClientError && error.status && error.status >= 400 && error.status < 500) {
          throw new Error("The hub declined this illustration.", { cause: error });
        }
      }
      // A dropped or incomplete reply may follow a successful write.
      // Read the authoritative value. Never replay a write on uncertainty.
      const garden = await getGarden(gardenId).catch(() => null);
      if (!garden) throw new Error("Could not confirm the illustration. Check the hub connection.");
      const saved = systemId ? garden.systems.find((s) => s.system_id === systemId) : garden;
      if (saved?.image_id !== imageId) throw new Error("The hub did not confirm this illustration.");
      return imageId;
    },
    onSuccess(imageId: string) {
      // Keep concurrent edits and embedded topology. Only merge image_id.
      function apply<T extends GardenListItem>(garden: T): T {
        if (garden.garden_id !== gardenId) return garden;
        if (!systemId) return { ...garden, image_id: imageId };
        const systems = garden.systems.map((s) => s.system_id === systemId ? { ...s, image_id: imageId } : s);
        return { ...garden, systems };
      }
      client.setQueryData<GardenDetail>(detail, (old) => old && apply(old));
      client.setQueryData<ListResponse<GardenListItem>>(gardenKeys.list(), (old) =>
        old && { items: old.items.map(apply) });
    },
    onSettled() {
      void client.invalidateQueries({ queryKey: gardenKeys.lists() });
      void client.invalidateQueries({ queryKey: detail });
    },
  };
}
