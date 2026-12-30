import { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { onlineManager, useQuery } from "@tanstack/react-query";
import { Navigate, Link, useLocation, useParams, useSearchParams } from "react-router-dom";
import { getNodeCommands } from "../../api/commands";
import type { NodeSnapshot } from "../../api/nodeDetail";
import { getNode, getNodeConfigState } from "../../api/nodes";
import type { GardenListItem } from "../../api/types";
import { ErrorState } from "../../components/ErrorState";
import { LoadingState } from "../../components/LoadingState";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { useBoardProfile } from "../../hooks/useBoardProfiles";
import { useGardens } from "../../hooks/useGardens";
import { nodeKeys, useNodes } from "../../hooks/useNodes";
import { useChannel } from "../../providers/useWebSocket";
import type { ApplyAttempt } from "./applyModel";
import { SetupStepsContext, type Draft, type SetupStep } from "./hardware/context";
import { SetupSensors } from "./hardware/SetupSensors";
import { INITIAL_HARDWARE_STATE, type OnboardingHardwareState } from "./hardwareModel";
import { onboardingSearch, reconcileOnboardingSelection, type OnboardingSelection } from "./onboardingContext";
import { getReceipt } from "./receipt";
import { resumeSetup } from "./resumeSetup";
import { boardKey, clearAnswers, initialPlacement, proposedName, readAnswers, saveAnswers, setupCapability } from "./setupDraft";
import { SetupOutcome } from "./steps/ApplyStep";
import { CameraConfigStep } from "./steps/CameraConfigStep";
import { IdentifyStep } from "./steps/IdentifyStep";
import { ReviewStep } from "./steps/ReviewStep";
import "./first.css";

export type WizardData = OnboardingSelection & {
  retryOf?: string;
  name: string;
  powerPolicy: "wired";
  hardware: OnboardingHardwareState;
  intervalMode: "standard" | "custom";
  standardInterval: number;
  snapshotResolution: string;
  storageMode: string;
  snapshotInterval: number;
  streamResolution: string;
};

const defaults = {
  powerPolicy:"wired", hardware:INITIAL_HARDWARE_STATE, intervalMode:"standard", standardInterval:30,
  snapshotResolution: "svga", storageMode: "hub", snapshotInterval:900, streamResolution: "vga",
} as const;

function attemptFromSearch(params: URLSearchParams): ApplyAttempt | null {
  if (params.get("step") !== "apply") return null;
  const requestId = params.get("request") ?? "";
  const commandId = params.get("command") ?? "";
  const configVersion = Number(params.get("cv"));
  const identified = !!commandId && Number.isSafeInteger(configVersion) && configVersion > 0;
  if (!identified && !/^[a-f0-9]{32}$/.test(requestId)) return null;
  return {commandId:identified ? commandId : "", configVersion:identified ? configVersion : 0,
    ...(/^[a-f0-9]{32}$/.test(requestId) && {requestId})};
}
function attemptSearch(attempt: ApplyAttempt) {
  const params = new URLSearchParams({step:"apply"});
  if (attempt.commandId) {
    params.set("command", attempt.commandId);
    params.set("cv", String(attempt.configVersion));
  }
  if (attempt.requestId) params.set("request", attempt.requestId);
  return params.toString();
}

export default function OnboardingWizard() {
  const {nodeId} = useParams();
  const [params] = useSearchParams();
  if (!nodeId) return <Navigate replace to="/onboarding"/>;
  return params.get("resume") === "setup"
    ? <ResumeSetup nodeId={nodeId}/>
    : <Entry key={nodeId} nodeId={nodeId}/>;
}

// A deliberate Workshop continuation reads the latest matching command,
// including a rejection. It never re-submits the previous configuration.
function ResumeSetup({nodeId}: {nodeId:string}) {
  const result = useQuery({
    queryKey:["onboarding", "resume", nodeId], staleTime:0, gcTime:0, retry:false,
    queryFn:async () => {
      const [state, commands] = await Promise.all([
        getNodeConfigState(nodeId), getNodeCommands(nodeId, {cmdType:"config", limit:1}),
      ]);
      return resumeSetup(nodeId, state, commands.items[0]);
    },
  });
  if (result.isError) return <ErrorState error={result.error} onRetry={result.refetch}/>;
  if (result.isPaused || (result.isFetchedAfterMount && !result.data)) return <div className="fe-workspace fe-wizard">
    <p role="status">Your hub couldn’t confirm this setup. Nothing was sent.</p>
    <button className="fe-link" onClick={() => void result.refetch()}>Check again</button>
    <Link className="fe-link" to="/nodes">Back to Hardware</Link>
  </div>;
  if (!result.data || !result.isFetchedAfterMount) return <LoadingState message="Checking setup…"/>;
  return <Navigate to={{search:attemptSearch(result.data)}} replace/>;
}

function Entry({nodeId}: {nodeId:string}) {
  useChannel("nodes");
  useChannel("gardens");
  useChannel(`commands:${nodeId}`);
  const location = useLocation();
  const [params] = useSearchParams();
  const snapshot = useQuery({
    queryKey:nodeKeys.detail(nodeId), queryFn:() => getNode(nodeId),
    refetchOnMount:"always", retry:false,
  });
  const node = snapshot.data;
  const registration = node?.registration_id;
  // Keep the deliberate choice across the active-command check when leaving
  // Apply. A URL, a reload or a new registration cannot authorise a retry.
  const [retry, setRetry] = useState<{registration:string; command:string}>();
  // Re-read the address on navigation (including Back). A receipt written
  // by Review while waiting for POST must not unmount that request's owner.
  const watched = useMemo(() => attemptFromSearch(new URLSearchParams(location.search))
    ?? (registration ? getReceipt(nodeId, registration) : null), [location, nodeId, registration]);
  const active = useQuery({
    queryKey:["onboarding", "active", nodeId, registration], enabled:!!registration && !watched,
    staleTime:0, gcTime:0, retry:false,
    queryFn:() => getNodeCommands(nodeId, {cmdType:"config", active:true, limit:1}),
  });
  const gardens = useGardens();
  const nodes = useNodes();
  const context = new URLSearchParams();
  for (const key of ["garden_id","system_id"]) {
    const values = params.getAll(key);
    if (values.length === 1 && values[0]) context.set(key, values[0]);
  }
  if (!node || !snapshot.isFetchedAfterMount) {
    if (snapshot.error) return <ErrorState error={snapshot.error} onRetry={snapshot.refetch}/>;
    return <LoadingState message={snapshot.isPaused ? "Reconnect to check this node." : "Checking node…"}/>;
  }
  if (node.node_id !== nodeId || !registration) return <Changed/>;
  if (!watched) {
    if (active.error && !active.data) return <ErrorState error={active.error} onRetry={active.refetch}/>;
    if (!active.isFetchedAfterMount) return <LoadingState message={active.isPaused ? "Reconnect to check setup." : "Checking setup…"}/>;
    const command = active.data?.items[0];
    if (command?.config_version && command.node_id === nodeId && command.cmd_type === "config") {
      return <Navigate replace to={{search:attemptSearch({commandId:command.command_id, configVersion:command.config_version})}}/>;
    }
    if (!gardens.data && gardens.error) return <ErrorState error={gardens.error} onRetry={gardens.refetch}/>;
    if (!gardens.data) return <LoadingState message="Loading gardens…"/>;
  }
  return <Session key={registration} node={node} gardens={gardens.data?.items ?? []} watched={watched}
    retryOf={retry?.registration === registration ? retry.command : undefined}
    onRetry={command => setRetry(command ? {registration, command} : undefined)}
    defaultName={proposedName(node, nodes.data?.items ?? [])}
    available={snapshot.isSuccess && gardens.isSuccess && active.isSuccess} context={context}/>;
}

function Changed() {
  return <div className="fe-workspace fe-wizard">
    <StateNotice kind="partial" title="Check your node again">The registration or board changed. Check the Node ID before continuing.</StateNotice>
    <Link className="fe-link" to="/onboarding?path=running">Find your node</Link>
  </div>;
}

type Props = {
  node:NodeSnapshot;
  defaultName:string;
  gardens:GardenListItem[];
  watched:ApplyAttempt|null;
  retryOf?:string;
  onRetry:(command?:string)=>void;
  context:URLSearchParams;
  available:boolean;
};

function Session({node, defaultName, gardens, watched, context, available, retryOf, onRetry}: Props) {
  const [params, setSearchParams] = useSearchParams();
  const {key, state, pathname} = useLocation();
  const board = useBoardProfile(node.board_profile_id);
  const capability = setupCapability(node, board.data);
  const [changed] = useState(() => state?.selectedRegistration !== undefined &&
    (state.selectedRegistration !== node.registration_id || state.selectedBoard !== node.board_profile_id));
  const [online, setOnline] = useState(() => navigator.onLine && onlineManager.isOnline());
  useEffect(() => onlineManager.subscribe(setOnline), []);
  const connected = available && online;
  const [data, setData] = useState<WizardData>(() => {
    const navigation = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
    const saved = !watched && !changed ? readAnswers(node, key, navigation?.type === "reload") : null;
    return {...defaults, ...initialPlacement(node, gardens, context, saved),
      name:saved?.name ?? defaultName};
  });
  const [checked, setChecked] = useState<string | null>(null);
  const [intent, setIntent] = useState<"camera" | "measure" | null>(null);
  const [sensor, setSensor] = useState<Draft | null>(null);
  const identity = boardKey(node);
  const confirmed = checked === identity;

  // Untrusted navigation carries only placement suggestions. After the first
  // snapshot, reconcile IDs against live ownership without replaying the URL.
  // A successful creation may precede the refreshed list by one render.
  // An older list must never clear the ID just returned by the Hub.
  const [seenGardens, setSeenGardens] = useState(gardens);
  if (!watched && seenGardens !== gardens) {
    setSeenGardens(gardens);
    setData(prev => ({...prev, ...reconcileOnboardingSelection(prev, gardens)}));
  }
  const [seenBoard, setSeenBoard] = useState(identity);
  if (seenBoard !== identity) {
    setSeenBoard(identity);
    if (!confirmed) {
      setChecked(null);
      setIntent(null);
      setSensor(null);
      setData(prev => ({...prev, hardware:INITIAL_HARDWARE_STATE}));
    }
  }
  useLayoutEffect(() => {
    if (changed || watched || node.provisioning_state === "provisioned") clearAnswers();
    else saveAnswers(node, key, data);
  }, [changed, watched, node, key, data]);
  useLayoutEffect(() => clearAnswers, []);

  function move(next:SetupStep, replace = false) {
    const params = new URLSearchParams(context);
    params.set("step", next);
    setSearchParams(params, {replace});
  }
  function startApply(attempt:ApplyAttempt) {
    setSearchParams(attemptSearch(attempt));
  }
  const onUpdate = (patch:Partial<WizardData>) => setData(prev => ({...prev, ...patch}));

  if (watched) return <SetupOutcome node={node} attempt={watched}
    onReviewSetup={command => { onRetry(command); move("review", true); }}
    onReviewWiring={() => { onRetry(); move("wiring", true); }}/>;
  if (changed) return <Changed/>;
  if (node.provisioning_state === "provisioned") return <div className="fe-workspace fe-wizard">
    <StateNotice kind="info" title="Already set up">This node is part of your installation.</StateNotice>
    <Link className="fe-link" to={`/nodes/${encodeURIComponent(node.node_id)}`}>Open node</Link>
  </div>;

  const camera = capability === "camera" && confirmed;
  const ready = confirmed && intent === capability && intent !== null && !!data.name.trim() && data.gardenId !== null;
  const requested = params.get("step");
  // A direct Review link or a reload must come back to Meet on Browser Back,
  // even once the person has subsequently given their board confirmation.
  if (!confirmed && requested && requested !== "identify" && requested !== "assign") {
    const start = new URLSearchParams(context);
    start.set("step", "identify");
    return <Navigate replace state={state} to={{search:start.toString()}}/>;
  }
  const step = !ready || requested === "identify" || requested === "assign" || !requested
    ? "identify" : requested === "review" || requested === "intervals" ? "review"
    : camera ? "camera" : requested === "wiring" ? "wiring" : "measure";
  function confirm(current:NodeSnapshot) {
    const id = boardKey(current);
    if (checked !== id) {
      setSensor(null);
      setIntent(null);
      onUpdate({hardware:INITIAL_HARDWARE_STATE});
    }
    setChecked(id);
  }
  function choose() {
    if (!confirmed || !capability || !data.gardenId || !data.name.trim()) return;
    setIntent(capability);
    onUpdate({hardware:{...INITIAL_HARDWARE_STATE, sensorFreeChoice:capability === "camera"}});
    move(capability);
  }
  function href(target: SetupStep | "discover") {
    const search = new URLSearchParams(context);
    if (target === "discover") {
      search.set("path", "running");
      return "/onboarding" + onboardingSearch(search);
    }
    search.set("step", target);
    return pathname + onboardingSearch(search);
  }

  const reviewed = retryOf ? {...data, retryOf} : data;
  return <SetupStepsContext.Provider value={{camera, href}}>
    {step === "identify" ?
      <IdentifyStep {...{node, data, gardens, confirmed, capability, connected}} onConfirm={confirm} onNext={choose}
        onPick={() => setIntent(null)} onUpdate={patch => { setIntent(null); onUpdate(patch); }}/> :
      camera && step === "camera" ? <CameraConfigStep {...{node, data, onUpdate}} onNext={() => move("review")}/> :
      camera && step === "review" ? <ReviewStep {...{node, data:reviewed, onUpdate, setSensor}} sensor={null}
        onBack={() => move("camera")} onEdit={move} onApplyStarted={startApply} onWiringPlanChanged={() => move("identify")}/> :
      <SetupSensors {...{node, data:reviewed, onUpdate, sensor, setSensor, move, startApply}} live={connected}
        step={step === "wiring" || step === "review" ? step : "measure"}/>}
  </SetupStepsContext.Provider>;
}
