import { apiJsonRequest } from "./client";
import type {
  ListResponse,
  GardenListItem,
  GardenDetail,
  System,
} from "./types";

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

export function getGardens() {
  return apiJsonRequest<ListResponse<GardenListItem>>("/gardens");
}

export function getGarden(gardenId: string) {
  return apiJsonRequest<GardenDetail>(`/gardens/${gardenId}`);
}

// ---------------------------------------------------------------------------
// Mutations
// ---------------------------------------------------------------------------

export function createGarden(data: {
  name: string;
  description?: string;
}) {
  return apiJsonRequest<GardenListItem>("/gardens", {
    method: "POST",
    body: data,
  });
}

export function patchGarden(
  gardenId: string,
  update: { name?: string; description?: string | null; image_id?: string | null },
) {
  return apiJsonRequest<GardenListItem>(`/gardens/${gardenId}`, {
    method: "PATCH",
    body: update,
  });
}

export function deleteGarden(gardenId: string) {
  return apiJsonRequest<void>(`/gardens/${gardenId}`, {
    method: "DELETE",
  });
}

export function reorderGardens(order: string[]) {
  return apiJsonRequest<ListResponse<GardenListItem>>("/gardens/order", {
    method: "PUT",
    body: { order },
  });
}

// ---------------------------------------------------------------------------
// Systems (nested under gardens)
// ---------------------------------------------------------------------------

export function createSystem(gardenId: string, data: { name: string }) {
  return apiJsonRequest<System>(`/gardens/${gardenId}/systems`, {
    method: "POST",
    body: data,
  });
}

export function patchSystem(
  gardenId: string,
  systemId: string,
  update: { name?: string; image_id?: string | null },
) {
  return apiJsonRequest<System>(
    `/gardens/${gardenId}/systems/${systemId}`,
    { method: "PATCH", body: update },
  );
}

export function deleteSystem(gardenId: string, systemId: string) {
  return apiJsonRequest<void>(
    `/gardens/${gardenId}/systems/${systemId}`,
    { method: "DELETE" },
  );
}
