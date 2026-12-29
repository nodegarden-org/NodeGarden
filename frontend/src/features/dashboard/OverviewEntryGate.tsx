import { useTheme } from "../../hooks/useTheme";
import type { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { ErrorState } from "../../components/ErrorState";
import { LoadingState } from "../../components/LoadingState";
import { useSetupState } from "../../hooks/useSetupState";
import { FirstRunPage } from "./FirstRunPage";
import { deriveOverviewEntryState } from "./entryStateModel";
import "./FirstRunPage.css";

export function OverviewEntryGate({ shell }: { shell: ReactNode }) {
  const setupState = useSetupState();
  const { theme, toggleTheme } = useTheme();
  const navigate = useNavigate();

  if (setupState.isLoading || (setupState.data?.show_first_run && setupState.isFetching && !setupState.isFetchedAfterMount)) {
    return (
      <main className="first-run-gate">
        <LoadingState message="Loading NodeGarden..." />
      </main>
    );
  }

  // A failed background refresh must not hide existing last-known evidence.
  if (!setupState.data || ((setupState.error || setupState.isPaused) && setupState.data.show_first_run)) {
    return (
      <main className="first-run-gate">
        <ErrorState
          error={setupState.error ?? new Error("Setup state is unavailable")}
          onRetry={() => void setupState.refetch()}
        />
      </main>
    );
  }

  const entryState = deriveOverviewEntryState({ setupState: setupState.data });
  if (entryState.state !== "first_run") return shell;

  // O05: starting or leaving the guide is reversible. Garden creation and
  // provisioning already end Welcome via GET /setup-state. Keep old markers.
  return (
    <FirstRunPage
      theme={theme} onTheme={toggleTheme} hub="connected"
      onExplore={() => window.location.assign("/explore")}
      onStart={() => navigate("/onboarding")}
    />
  );
}
