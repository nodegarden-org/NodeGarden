import { useQuery } from "@tanstack/react-query";
import { getBoardProfiles, getBoardProfile } from "../api/boardProfiles";

export const boardProfileKeys = {
  all:    ["boardProfiles"] as const,
  list:   () => [...boardProfileKeys.all, "list"] as const,
  detail: (id: string) => [...boardProfileKeys.all, "detail", id] as const,
};

export function useBoardProfiles() {
  return useQuery({
    queryKey: boardProfileKeys.list(),
    queryFn: getBoardProfiles,
  });
}

export function useBoardProfile(profileId: string | null | undefined) {
  return useQuery({
    queryKey: boardProfileKeys.detail(profileId ?? ""),
    queryFn: () => getBoardProfile(profileId!),
    enabled: !!profileId,
  });
}
