import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { completeFirstRun, getSetupState } from "../api/setupState";

export const setupStateKeys = {
  all: ["setupState"] as const,
  detail: () => [...setupStateKeys.all, "detail"] as const,
};

export function useSetupState() {
  return useQuery({
    queryKey: setupStateKeys.detail(),
    queryFn: getSetupState,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
    refetchInterval: (q) => q.state.data?.show_first_run ? 10_000 : false,
    retry: false,
  });
}

export function useCompleteFirstRun() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: completeFirstRun,
    onSuccess: (state) => {
      queryClient.setQueryData(setupStateKeys.detail(), state);
    },
  });
}
