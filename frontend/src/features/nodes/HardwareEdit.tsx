import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useLocation, useParams, useSearchParams } from "react-router-dom";
import { getConfigurationDetail } from "../../api/nodeConfig";
import type { NodeSnapshot } from "../../api/nodeDetail";
import { Button } from "../../design-system/primitives/Button";
import { nodeDetailKeys } from "../../hooks/nodeDetailKeys";
import { useLivingCurrent } from "../../hooks/useLivingCurrent";
import { useNodeAssessment, useNodeAppliedConfigRevision } from "../../hooks/useNodeDetail";
import { useNode } from "../../hooks/useNodes";
import { useBoardProfile } from "../../hooks/useBoardProfiles";
import { useCurrentWiringPlan, wiringPlanKeys } from "../../hooks/useWiringPlan";
import { useChannel } from "../../providers/useWebSocket";
import { OperationStage } from "../firmware/OperationStage";
import { boardGate } from "../onboarding/boardEligibility";
import { useOnboardingApply } from "../onboarding/useOnboardingApply";
import type { ApplyAttempt } from "../onboarding/applyModel";
import { SensorWizard } from "../onboarding/hardware/SensorWizard";
import { useCatalog } from "../onboarding/hardware/useCatalog";
import { SensorContext } from "../onboarding/hardware/context";
import { Steps } from "../onboarding/hardware/common";
import { StoredWiring } from "../onboarding/hardware/Wiring";
import { configPhase, mayChange } from "./configurationModel";
import { hardwareIssue, matchedPlan } from "./HardwareEditModel";

export function HardwareEdit() {
  const {nodeId = ""} = useParams();
  const {pathname} = useLocation();
  const [params] = useSearchParams();
  useChannel("nodes");
  useChannel("commands");
  const snapshot = useNode(nodeId);
  const node = snapshot.data;
  const current = useLivingCurrent(snapshot);
  const stored = pathname.replace(/\/$/,"").endsWith("/wiring");
  const paramsPresent = !stored && ["command","cv","registration","plan"].some(k=>params.has(k));
  const commandId = params.get("command");
  const configVersion = Number(params.get("cv"));
  const registration = params.get("registration");
  if (!node || node.node_id !== nodeId || !node.registration_id)
    return <Unavailable id={nodeId} loading={snapshot.isLoading}/>;
  if (!paramsPresent) return <HardwareWorkspace key={pathname} node={node} stored={stored} current={current}/>;
  if (!commandId || !Number.isSafeInteger(configVersion) || configVersion <= 0 ||
      !registration || registration !== node.registration_id)
    return <Unavailable id={nodeId} loading={false}/>;
  return <Following key={commandId} node={node} attempt={{commandId,configVersion}}
    fingerprint={params.get("plan")} current={current}/>;
}

function Unavailable({id,loading}:{id:string;loading:boolean}) {
  return <div className="sw-workspace sw-wizard">
    <p role="status">{loading ? "Checking hardware…" : "The hub could not confirm this registration and revision."}</p>
    <Link className="sw-link" to={`/nodes/${id}/config`}>Back to Configuration</Link>
  </div>;
}

function HardwareWorkspace({node,stored,current}:{node:NodeSnapshot;stored:boolean;current:boolean}) {
  const {node_id:id,registration_id:registration} = node;
  const {catalog,loading} = useCatalog();
  const assessment = useNodeAssessment(id,!stored);
  const profile = useBoardProfile(stored ? null : node.board_profile_id);
  const installed = useCurrentWiringPlan(id);
  const version = node.config?.applied_version ?? null;
  const revision = useNodeAppliedConfigRevision(id,version,!stored,registration);
  const detail = useQuery({
    queryKey:[...nodeDetailKeys.config(id),"configuration",registration],
    queryFn:({signal})=>getConfigurationDetail(id,signal),
    staleTime:0, retry:false, refetchInterval:30000,
  });
  const state = detail.data?.registration_id === registration ? detail.data : null;
  const p = matchedPlan(node,installed.data,state?.applied_version === version ? state.applied_config : null);
  const valid = p && catalog && p.devices.every(d=>
    catalog.sensors.findRecipe(d.recipe_id)?.recipe_version === d.recipe_version &&
    d.provides.every(o=>catalog.sensors.hasMeasurement(o.measurement))) ? p : null;
  const fresh = useLivingCurrent(installed,detail);
  const assessed = useLivingCurrent(assessment);
  const live = current && fresh && (stored || assessed);
  const pending = loading || installed.isLoading || detail.isLoading ||
    (!stored && (assessment.isLoading || profile.isLoading || revision.isLoading));
  // Only the initial read may replace the editor with a loading page.
  // A new registration starts independent reads while the old draft stays
  // visible and fenced until explicitly discarded.
  const [started, setStarted] = useState(false);
  if (!started && catalog && !pending) setStarted(true);
  if (!catalog || (pending && !started)) return <Unavailable id={id} loading={pending}/>;
  if (stored) return <SensorContext.Provider value={catalog}>
    <StoredWiring node={node} plan={valid} historical={!live || !!hardwareIssue(node,valid) || node.connectivity_status !== "online"}/>
  </SensorContext.Provider>;
  const actions = assessment.data?.registration_id === registration && assessment.data.applied_version === version
    ? assessment.data.actions : null;
  const phase = configPhase(node,revision.data ?? null,state,live);
  const gate = boardGate({identitySource:node.board_identity_source,profile:profile.data ?? null,profileLoading:false});
  const issue = hardwareIssue(node,valid) ??
    (gate.state !== "ok" || gate.profile.board_profile_id !== node.board_profile_id ?
      "Check the board before planning hardware." :
     !actions || !mayChange(phase,actions) || actions.config_push.availability !== "immediate" ? actions?.config_push.reason_message ?? "Check the current configuration before editing." : null);
  return <SensorWizard node={node} model={catalog} detail={state} plan={valid} live={live} issue={issue}/>;
}

function Following({node,attempt,fingerprint,current}:{
  node:NodeSnapshot; attempt:ApplyAttempt; fingerprint:string|null; current:boolean;
}) {
  const id = node.node_id;
  const cache = useQueryClient();
  const navigate = useNavigate();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const apply = useOnboardingApply({nodeId:id,attempt});
  const command = apply.command.data;
  const version = attempt.configVersion;
  const status = command?.delivery_status;
  const installed = useCurrentWiringPlan(id);
  const live = useLivingCurrent(apply.command,apply.configState);
  const planLive = useLivingCurrent(installed);
  useEffect(()=>{
    titleRef.current?.focus({preventScroll:true}); window.scrollTo({top:0});
  },[]);
  useEffect(()=>{
    if (status === "completed") void cache.invalidateQueries({queryKey:wiringPlanKeys.current(id)});
  },[status,id,cache]);
  const identified = current && live && command?.node_id === id &&
    command.command_id === attempt.commandId && command.cmd_type === "config" && command.config_version === version;
  const succeeded = identified && apply.phase.kind === "succeeded" && command.ack_status === "applied" &&
    node.config?.applied_version === version && node.config.confirmation_source === "cmd_ack" &&
    (!fingerprint || (planLive && installed.data?.registration_id === node.registration_id &&
      installed.data.config_version === version && installed.data.wiring_plan?.plan_fingerprint === fingerprint));
  const kind = !identified ? "unknown" : succeeded ? "succeeded" :
    (node.config?.desired_version ?? 0) > version ? "superseded" :
    status === "completed" ? "unknown" : apply.phase.kind;
  const active = kind === "sending" || kind === "waiting" || kind === "retrying";
  const checking = kind === "unknown";
  const headline = succeeded ? "Changes applied." : active ? "Applying your changes." :
    checking ? "Checking the outcome." : kind === "rejected" ? "The node rejected these changes." :
    kind === "expired" ? "The request expired." : kind === "superseded" ? "A newer revision took its place." :
    "Changes not applied.";
  return <>
    <div className="sw-workspace nc-workspace nc-editsteps"><Steps current="apply"/></div>
    <OperationStage view={kind} art={node} titleRef={titleRef} nodeName={node.name}
      gardenName={node.garden_name} systemName={node.system_name}
      tone={succeeded ? "confirmed" : checking ? "checking" : active ? "working" : "attention"}
      symbol={succeeded ? "confirmed" : checking ? "checking" : kind === "retrying" ? "retrying" : active ? "working" : "attention"}
      entry={succeeded ? "reveal" : null}
      headline={headline} lead={succeeded ? `Your node confirmed revision ${version}.` :
        active ? "Waiting for your node to confirm the requested configuration." :
        checking ? "Your hub cannot confirm this request yet. Nothing will be sent again." :
        "Check the current configuration before making further changes."}
      status={succeeded ? "Changes confirmed" : active ? "Applying changes" :
        checking ? "Checking" : kind === "superseded" ? "Superseded" :
        kind === "rejected" ? "Rejected" : kind === "expired" ? "Expired" : "Not confirmed"}
      readings={kind === "rejected" ? apply.presentation.body : null}
      actions={<div className="hw-done__actions"><Button variant={succeeded ? "primary" : "secondary"} block
        onClick={()=>navigate(`/nodes/${id}/config`)}>Back to Configuration</Button></div>}
      notes={<>{active && <p className="ngds-helper">Your hub will keep working if you leave.</p>}
        {!succeeded && <p className="ngds-helper">Applied values describe the last confirmed configuration. Check the physical wiring before use.</p>}</>}
      technical={<><p>Node {id} · Revision {version}</p><p>Command {attempt.commandId}</p>
        {identified && <p>{command.delivery_status} {command.ack_reason ?? command.failure_reason}</p>}</>}/>
  </>;
}
