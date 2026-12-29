import { Plus, Sprout } from "lucide-react";
import {
  useEffect,
  useRef,
  useState,
} from "react";
import { useLocation, useNavigate } from "react-router-dom";
import type { GardenHealthResponse } from "../../api/gardenHealth";
import { ErrorState } from "../../components/ErrorState";
import { LoadingState } from "../../components/LoadingState";
import { useLivingCurrent } from "../../hooks/useLivingCurrent";
import { useGardenHealth } from "../../hooks/useGardenHealth";
import { useGardens } from "../../hooks/useGardens";
import { useNodes } from "../../hooks/useNodes";
import { useChannel, useConnectionStatus } from "../../providers/useWebSocket";
import { LivingHome } from "./LivingHome";
import { coversGardens, welcomeGarden } from "./homePresentation";
import { Steward } from "./Steward";
import { deriveOverviewEntryState } from "./entryStateModel";
import {
  addFirstReadingRewardHolds,
  consumeFirstReadingHandoff,
  createOverviewFirstReadingTracker,
  expireFirstReadingRewardHold,
  scheduleFirstReadingRewardExpirations,
  type FirstReadingHandoff,
} from "./firstReadingSession";
import "./DashboardPage.css";

export default function DashboardPage() {
  const gardenHealth = useGardenHealth();
  const gardens = useGardens();
  const nodes = useNodes();
  const reconnecting = useConnectionStatus() === "reconnecting";
  const current = useLivingCurrent(gardenHealth, gardens) && coversGardens(gardenHealth.data, gardens.data?.items);
  const navigate = useNavigate();
  const location = useLocation();
  const previousResponse = useRef<GardenHealthResponse | null>(null);
  const [initialNavigationState] = useState(location.state);
  const navigationHandoffChecked = useRef(false);
  const handoff = useRef<FirstReadingHandoff | null>(null);
  const firstReadingTracker = useRef<ReturnType<
    typeof createOverviewFirstReadingTracker
  > | null>(null);
  if (firstReadingTracker.current === null) {
    firstReadingTracker.current = createOverviewFirstReadingTracker();
  }
  const [rewardHolds, setRewardHolds] = useState<ReadonlyMap<string, number>>(
    () => new Map(),
  );

  useChannel("nodes");

  const entryState = gardenHealth.data
    ? deriveOverviewEntryState({
      gardenHealth: gardenHealth.data,
      gardens: gardens.data?.items,
      current,
    })
    : null;
  const pageModel = entryState?.pageModel ?? null;

  useEffect(() => {
    if (navigationHandoffChecked.current) return;
    navigationHandoffChecked.current = true;
    const initialHandoff = consumeFirstReadingHandoff(initialNavigationState);
    handoff.current = initialHandoff;
    if (initialHandoff) {
      navigate(".", { replace: true, state: null });
    }
  }, [initialNavigationState, navigate]);

  useEffect(() => {
    if (!current || !gardenHealth.data) return;
    const newlyReported = firstReadingTracker.current!.observe(
      previousResponse.current,
      gardenHealth.data,
      handoff.current,
    );
    handoff.current = null;
    previousResponse.current = gardenHealth.data;
    if (newlyReported.length > 0) {
      setRewardHolds((current) => addFirstReadingRewardHolds(
        current,
        newlyReported,
      ));
    }
  }, [current, gardenHealth.data]);

  useEffect(() => {
    return scheduleFirstReadingRewardExpirations(
      rewardHolds,
      (gardenId, expiresAt) => setRewardHolds((current) =>
        expireFirstReadingRewardHold(current, gardenId, expiresAt)),
    );
  }, [rewardHolds]);

  const provisionedNodeIds = (nodes.data?.items ?? [])
    .filter((node) => node.provisioning_state === "provisioned")
    .map((node) => node.node_id);

  if (gardenHealth.isLoading || gardens.isLoading) {
    return (
      <div className="app-content">
        <LoadingState message="Loading overview..." />
      </div>
    );
  }

  const refreshError = gardenHealth.error ?? gardens.error;
  if (!pageModel || !gardenHealth.data) {
    return (
      <div className="app-content">
        <ErrorState
          error={refreshError ?? new Error("Overview data is unavailable")}
          onRetry={() => {
            void gardenHealth.refetch();
            void gardens.refetch();
          }}
        />
      </div>
    );
  }

  const noGardens = entryState?.state === "nothing_yet";
  if (noGardens) {
    return (
      <div className="page dashboard-page app-content">
        <Steward model={pageModel.steward} />
        <section className="overview-empty" aria-labelledby="overview-empty-title">
          <span className="overview-empty__icon" aria-hidden="true">
            <Sprout size={34} />
          </span>
          <h2 id="overview-empty-title">Your first garden starts with a node</h2>
          <p>
            Add an ESP sensor node and NodeGarden will create the garden around it.
            Nothing here yet — that's exactly where everyone begins.
          </p>
          <button
            className="ng-btn ng-btn--primary overview-empty__action"
            type="button"
            onClick={() => navigate("/onboarding")}
          >
            <Plus size={17} aria-hidden="true" /> Add your first node
          </button>
        </section>
      </div>
    );
  }

  if (!pageModel.gardens.length) {
    return <ErrorState error={refreshError ?? new Error("Current gardens cannot be confirmed.")}
      onRetry={() => { void gardenHealth.refetch(); void gardens.refetch(); }} />;
  }
  return (
    <>
      <LivingHome gardens={pageModel.gardens.map(garden =>
        welcomeGarden(garden, current && rewardHolds.has(garden.gardenId), reconnecting))}
        health={gardenHealth.data} list={gardens.data?.items} current={current} firstReading={!!initialNavigationState} />
      {provisionedNodeIds.map(nodeId => <NodeDataSubscription key={nodeId} nodeId={nodeId} />)}
    </>
  );
}

function NodeDataSubscription({ nodeId }: { nodeId: string }) {
  useChannel(`data:${nodeId}`);
  return null;
}
