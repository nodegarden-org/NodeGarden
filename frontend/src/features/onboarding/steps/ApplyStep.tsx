import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Scan } from "lucide-react";
import { ApiClientError } from "../../../api/client";
import { readSetup, type SetupDetail } from "../../../api/nodeConfig";
import type { NodeSnapshot } from "../../../api/nodeDetail";
import { getNode } from "../../../api/nodes";
import { Button } from "../../../design-system/primitives/Button";
import { useGardens } from "../../../hooks/useGardens";
import { setupStateKeys } from "../../../hooks/useSetupState";
import { useChannelEvent } from "../../../providers/useWebSocket";
import { OperationStage, type OperationEntry } from "../../firmware/OperationStage";
import { gardenLabel } from "../../nodes/configurationModel";
import type { ApplyAttempt } from "../applyModel";
import { releaseRequest } from "../receipt";
import { setupPhase, stageText, type SetupPhase } from "../setupPhase";
import { armFirstData, readFirstData, type FirstData } from "../firstData";
import "../first.css";

type Actions = { onReviewSetup: () => void; onReviewWiring: () => void };
type Props = {
  node: NodeSnapshot; attempt: ApplyAttempt;
  onReviewSetup: (retryOf?: string) => void;
  onReviewWiring: () => void;
};

export function SetupOutcome({node,attempt,onReviewSetup,onReviewWiring}: Props) {
  const id = node.node_id;
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: ["onboarding","outcome",id,node.registration_id,attempt],
    queryFn: async ({signal}) => {
      const read = await readSetup(id,attempt.requestId,signal);
      const fresh = await getNode(id);
      const phase = fresh.registration_id === node.registration_id
        ? setupPhase(fresh,attempt,read) : {kind:"attempt_gone"} as const;
      return {read,fresh,phase};
    },
    retry:false, staleTime:0, gcTime:0, refetchOnMount:"always",
    refetchInterval: q => {
      const kind = q.state.data?.phase.kind;
      return q.state.error || !kind || ["unknown","waiting","sending","retrying"].includes(kind) ? 3000 : false;
    },
  });
  const refresh = () => { void query.refetch({cancelRefetch:false}); };
  useChannelEvent(`commands:${id}`, "command_status_changed", refresh);
  useChannelEvent(`camera:${id}`, "camera_state_changed", refresh);
  useChannelEvent("nodes","config_sync_changed", p => { if (p.node_id === id) refresh(); });
  useChannelEvent("nodes","node_provisioned", p => { if (p.node_id === id) refresh(); });
  const result = query.isFetchedAfterMount && !query.isError && !query.isPaused ? query.data : undefined;
  const read = result?.read;
  const current = result?.fresh ?? node;
  const error = query.error;
  const absent = error instanceof ApiClientError && error.status === 404 && !attempt.commandId;
  const phase: SetupPhase = result?.phase ??
    (error instanceof ApiClientError && error.code === "config_changed" ? {kind:"superseded"} :
     error instanceof ApiClientError && error.status === 404 && attempt.commandId ? {kind:"attempt_gone"} :
     error || query.isPaused || !attempt.commandId ?
      {kind:"unknown",message:error instanceof ApiClientError && error.status === 404 ?
        "There is no record of this request in the current registration. Check Hardware before continuing." :
        error || query.isPaused ? "Your hub isn't reachable from this page." : "We're asking your hub whether the setup started."} :
      {kind:"preparing"});
  const success = phase.kind === "succeeded";
  const occasion = read?.command?.command_id;
  useEffect(() => {
    if (!occasion) return;
    for (const queryKey of [["nodes"],["gardens"],["gardenHealth"],["fleet"],["nodeConfigState",id],["commands",id],setupStateKeys.all])
      void qc.invalidateQueries({queryKey});
  },[qc,id,occasion,success]);
  useEffect(() => {
    if (success && read) releaseRequest(id,read.registration_id,read.request_id);
  },[id,read,success]);
  const gardens = (useGardens().data?.items ?? []).map(g => ({id:g.garden_id,name:g.name}));
  const garden = gardens.find(g => g.id === current.garden_id);
  const first = useQuery({
    queryKey:["onboarding","first-data",id,current.registration_id,read?.applied_version,current.camera_state],
    queryFn:() => readFirstData(current),
    enabled:success, retry:false, staleTime:0, gcTime:0, refetchInterval: q => q.state.data?.kind === "waiting" ? 5000 : false,
  });
  const leave = (go:()=>void) => {
    releaseRequest(id,current.registration_id,attempt.requestId ?? read?.request_id);
    go();
  };
  return <SetupStage node={current} phase={phase} read={read} name={current.name}
    garden={garden ? gardenLabel(garden,gardens) : current.garden_name} system={current.system_name}
    first={success && first.isFetchedAfterMount && !first.isError ? first.data : undefined}
    canReview={absent} onReviewWiring={() => leave(onReviewWiring)}
    onReviewSetup={() => leave(() => onReviewSetup(phase.kind === "expired" ? occasion : undefined))} />;
}

const shown = new Set<string>();
type Stage = Actions & {
  node:NodeSnapshot; phase:SetupPhase; name:string; garden:string|null; system:string|null;
  read?:SetupDetail; first?:FirstData; canReview?:boolean;
};

export function SetupStage({node, phase, canReview, read, first, name, garden, system, onReviewSetup, onReviewWiring}: Stage) {
  const navigate = useNavigate();
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => { heading.current?.focus({preventScroll:true}); window.scrollTo({top:0}); },[]);
  const command = read?.command;
  const camera = !!read?.desired_config?.camera || node.camera_capable === true;
  const text = stageText(phase,camera);
  const success = phase.kind === "succeeded";
  const active = !!command && ["waiting","sending","retrying"].includes(phase.kind);
  const [entry] = useState<OperationEntry>(() => command && shown.has(command.command_id) ? "settled" : success ? "reveal" : "transition");
  useEffect(() => { if (success && command) shown.add(command.command_id); },[success,command]);
  function goGarden() {
    if (!success || !node.garden_id || node.garden_id !== read?.garden_id) return;
    armFirstData(node, first);
    navigate(`/gardens/${encodeURIComponent(node.garden_id)}${camera ? "" : "?tab=readings"}`);
  }
  const review = phase.kind === "rejected" || phase.kind === "failed" || phase.kind === "expired";
  return <OperationStage view={phase.kind} tone={text.tone} symbol={text.symbol} entry={success ? entry : null}
    art={node} titleRef={heading} headline={text.headline} lead={text.lead} nodeName={name}
    gardenName={garden} systemName={system} status={text.status}
    readings={success ? first?.text ?? null : text.guidance} readingsKind={first?.kind}
    extra={success && camera && <Link className="fe-done__view" to={`/nodes/${node.node_id}/camera`}>
      <span className="fe-done__viewicon"><Scan aria-hidden="true" /></span>
      <span className="fe-done__viewtext"><strong>Camera view</strong>
        <span>{node.camera_state === "ready" ? "Check the view and adjust your camera." :
          node.camera_state === "failed" ? "The camera couldn’t start. Check its status." : "Waiting for the camera to report."}</span></span>
      <ChevronRight className="fe-done__viewchev" aria-hidden="true" />
    </Link>}
    actions={text.tone !== "working" && text.tone !== "checking" && <div className="hw-done__actions">
      {success && <>
        <Button variant="primary" block onClick={goGarden}>Go to my garden</Button>
        <Button variant="secondary" block onClick={() => navigate("/onboarding")}>Set up another node</Button>
      </>}
      {review && <Button variant="primary" block onClick={onReviewSetup}>{phase.kind === "expired" ? "Set up again" : "Review settings"}</Button>}
      {phase.kind === "rejected" && !camera && <Button variant="secondary" block onClick={onReviewWiring}>Check the wiring</Button>}
      {phase.kind === "plan_changed" && <Button variant="primary" block onClick={onReviewWiring}>Review the updated wiring</Button>}
      {phase.kind === "attempt_gone" && <Button variant="primary" block onClick={() => navigate("/onboarding?path=running")}>Find the node again</Button>}
      {phase.kind === "unsupported" && <Button block onClick={() => navigate("/")}>Back to home</Button>}
      {phase.kind === "superseded" && <Button block onClick={() => navigate("/")}>See your gardens</Button>}
    </div>}
    notes={<>
      {phase.kind === "unknown" && <p className="ngds-helper">
        <Link className="fe-link" to="/nodes">Check Hardware</Link>
        {canReview && <Button variant="secondary" block onClick={onReviewSetup}>Review settings</Button>}
      </p>}
      {active && <p className="ngds-helper">You can <Link className="fe-link" to="/">leave this page</Link>. Your hub keeps going.</p>}
      {read?.request_id && review && <p className="ngds-helper">Your hub saved the name and place. They stay saved.</p>}
    </>}
    technical={<dl className="fe-dl">
      <dt>Node</dt><dd>{node.node_id} · {node.board_display_name}</dd>
      <dt>Phase</dt><dd>{phase.kind}</dd>
      <dt>Command</dt><dd>{command?.command_id ?? "Not confirmed"}</dd>
      {command && <><dt>Delivery</dt><dd>{command.delivery_status} · {command.delivery_attempts} attempts</dd>
        <dt>Revision</dt><dd>{command.config_version}</dd>
        <dt>Confirmation</dt><dd>{read?.confirmation_source ?? "Not confirmed"}</dd>
        <dt>History</dt><dd>{command.ack_status ?? "No ACK"} {command.ack_reason ?? command.failure_reason}</dd></>}
    </dl>} />;
}
