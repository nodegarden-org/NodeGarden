import { useEffect, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { HashRouter } from "react-router-dom";
import { MutationCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { measurements } from "../rulePort";
import { RuleScopeDialog } from "../../../src/features/alerts/RuleScopeDialog";

// Use the original editor, query hooks, validation and mutation lifecycle.
// Only its wire reads/writes and live subscription are fixture ports.
export function GlobalRules({ close, bell }: { close: () => void; bell: RefObject<HTMLButtonElement | null> }) {
  const [refused, setRefused] = useState(false);
  const [client] = useState(() => new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    mutationCache: new MutationCache({
      onError: () => setRefused(true),
      onMutate: () => setRefused(false),
    }),
  }));
  useEffect(() => {
    window.addEventListener("hashchange", close);
    return () => window.removeEventListener("hashchange", close);
  }, [close]);
  const root = bell.current?.closest("[data-ngds]");
  if (!root) return null;
  return createPortal(<div className="ref-global-rules">
    <QueryClientProvider client={client}>
      <HashRouter>
        <RuleScopeDialog context={{ scopeType: "global", scopeId: null, label: "Everywhere", measurements }}
          onClose={close} returnFocusRef={bell} />
      </HashRouter>
    </QueryClientProvider>
    <p className="ngds-helper" role="status">
      {refused && "Change unavailable. "}Reference · Only the Notify switch on Cool reservoir can be saved.
    </p>
  </div>, root);
}
