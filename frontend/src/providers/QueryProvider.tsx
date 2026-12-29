import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Data is considered fresh for 30 seconds.
      // After that, it's refetched on next access.
      staleTime: 30_000,

      // Failed requests retry 2 times with exponential backoff.
      retry: 2,

      // Don't refetch when the browser tab regains focus.
      // We have WebSocket for live updates — no need for
      // aggressive polling on a local-network Pi.
      refetchOnWindowFocus: false,
    },
  },
});

export function QueryProvider({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={queryClient}>
      {children}
    </QueryClientProvider>
  );
}
