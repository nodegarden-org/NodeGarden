import {
  useQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import {
  getGardens,
  getGarden,
  createGarden,
  patchGarden,
  deleteGarden,
  reorderGardens,
  createSystem,
  patchSystem,
  deleteSystem,
} from "../api/gardens";
import { alertKeys } from "./useAlerts";
import { gardenHealthKeys } from "./useGardenHealth";

// Literal rather than `nodeKeys.lists()`: useNodes already imports gardenKeys
// from here, and importing back would close the module cycle. The Pass B
// contract test asserts this stays equal to nodeKeys.lists().
export const NODE_LIST_QUERY_FAMILY = ["nodes", "list"] as const;

// ---------------------------------------------------------------------------
// Query key factory
// ---------------------------------------------------------------------------

export const gardenKeys = {
  all:    ["gardens"] as const,
  lists:  () => [...gardenKeys.all, "list"] as const,
  list:   () => [...gardenKeys.lists()] as const,
  detail: (id: string) => [...gardenKeys.all, "detail", id] as const,
};

// ---------------------------------------------------------------------------
// Query hooks
// ---------------------------------------------------------------------------

export function useGardens() {
  return useQuery({
    queryKey: gardenKeys.list(),
    queryFn: getGardens,
  });
}

export function useGarden(gardenId: string) {
  return useQuery({
    queryKey: gardenKeys.detail(gardenId),
    queryFn: () => getGarden(gardenId),
  });
}

// ---------------------------------------------------------------------------
// Mutation hooks
// ---------------------------------------------------------------------------

export function useCreateGarden() {
  const qc = useQueryClient();
  return useMutation({
    // Never queue an implicit creation when connectivity returns.
    networkMode: "always",
    retry: false,
    mutationFn: createGarden,
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: gardenKeys.lists() });
      qc.invalidateQueries({ queryKey: gardenKeys.detail(created.garden_id) });
      qc.invalidateQueries({ queryKey: gardenHealthKeys.detail() });
      qc.invalidateQueries({ queryKey: alertKeys.rules() });
      qc.invalidateQueries({ queryKey: alertKeys.impactPreviews() });
    },
  });
}

export function usePatchGarden() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      gardenId,
      update,
    }: {
      gardenId: string;
      update: Parameters<typeof patchGarden>[1];
    }) => patchGarden(gardenId, update),
    onSuccess: (_data, { gardenId, update }) => {
      qc.invalidateQueries({ queryKey: gardenKeys.lists() });
      qc.invalidateQueries({ queryKey: gardenKeys.detail(gardenId) });
      if (update.name !== undefined) {
        qc.invalidateQueries({ queryKey: gardenHealthKeys.detail() });
        qc.invalidateQueries({ queryKey: NODE_LIST_QUERY_FAMILY });
        qc.invalidateQueries({ queryKey: alertKeys.rules() });
      }
    },
  });
}

export function useDeleteGarden() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (gardenId: string) => deleteGarden(gardenId),
    onSuccess: (_data, gardenId) => {
      qc.invalidateQueries({ queryKey: gardenKeys.lists() });
      qc.invalidateQueries({ queryKey: gardenKeys.detail(gardenId) });
      qc.invalidateQueries({ queryKey: gardenHealthKeys.detail() });
      qc.invalidateQueries({ queryKey: NODE_LIST_QUERY_FAMILY });
      qc.invalidateQueries({ queryKey: alertKeys.rules() });
      qc.invalidateQueries({ queryKey: alertKeys.impactPreviews() });
    },
  });
}

export function useReorderGardens() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: reorderGardens,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: gardenKeys.lists() });
    },
  });
}

export function useCreateSystem() {
  const qc = useQueryClient();
  return useMutation({
    // Never queue an implicit creation when connectivity returns.
    networkMode: "always",
    retry: false,
    mutationFn: ({
      gardenId,
      name,
    }: {
      gardenId: string;
      name: string;
    }) => createSystem(gardenId, { name }),
    onSuccess: (_data, { gardenId }) => {
      qc.invalidateQueries({ queryKey: gardenKeys.lists() });
      qc.invalidateQueries({ queryKey: gardenKeys.detail(gardenId) });
      qc.invalidateQueries({ queryKey: gardenHealthKeys.detail() });
      qc.invalidateQueries({ queryKey: alertKeys.impactPreviews() });
    },
  });
}

export function usePatchSystem() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      gardenId,
      systemId,
      name,
    }: {
      gardenId: string;
      systemId: string;
      name: string;
    }) => patchSystem(gardenId, systemId, { name }),
    onSuccess: (_data, { gardenId }) => {
      qc.invalidateQueries({ queryKey: gardenKeys.detail(gardenId) });
      qc.invalidateQueries({ queryKey: gardenKeys.lists() });
      qc.invalidateQueries({ queryKey: gardenHealthKeys.detail() });
      qc.invalidateQueries({ queryKey: NODE_LIST_QUERY_FAMILY });
      qc.invalidateQueries({ queryKey: alertKeys.rules() });
    },
  });
}

export function useDeleteSystem() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      gardenId,
      systemId,
    }: {
      gardenId: string;
      systemId: string;
    }) => deleteSystem(gardenId, systemId),
    onSuccess: (_data, { gardenId }) => {
      qc.invalidateQueries({ queryKey: gardenKeys.detail(gardenId) });
      qc.invalidateQueries({ queryKey: gardenKeys.lists() });
      qc.invalidateQueries({ queryKey: gardenHealthKeys.detail() });
      qc.invalidateQueries({ queryKey: NODE_LIST_QUERY_FAMILY });
      qc.invalidateQueries({ queryKey: alertKeys.rules() });
      qc.invalidateQueries({ queryKey: alertKeys.impactPreviews() });
    },
  });
}
