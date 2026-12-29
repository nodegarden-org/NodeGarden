import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { StateNotice } from "../../../design-system/primitives/StateNotice";
import { ApiClientError } from "../../../api/client";
import { getNode } from "../../../api/nodes";
import type { NodeSnapshot } from "../../../api/nodeDetail";
import { pushConfig, validateConfig, wiringPlanChanged, type ConfigurationDetail } from "../../../api/nodeConfig";
import { plannerRefusal, type PlannerError, type WiringPlan } from "../../../api/wiringPlan";
import { nodeDetailKeys } from "../../../hooks/nodeDetailKeys";
import { useDraftGuard } from "../../../hooks/useDraftGuard";
import { wiringPlanKeys } from "../../../hooks/useWiringPlan";
import { equivalent } from "../../nodes/configurationModel";
import {
  sameBase, sameHardware, sameRegistration, sameRuntime, hardwareAttemptUrl, hardwarePayload, seedHardware,
} from "../../nodes/HardwareEditModel";
import { SensorContext, StepsContext, type Catalog, type Draft, type Step, type WizardProps } from "./context";
import { SelectResolveScreen } from "./SelectResolve";
import { WiringScreen } from "./Wiring";
import { ReviewScreen } from "./Review";
import "./hardware.css";

import { previewDraft } from "./setupPlan";

type Props = {
  node:NodeSnapshot;
  model:Catalog;
  live:boolean;
  issue?:string|null;
  plan?:WiringPlan|null;
  detail?:ConfigurationDetail|null;
};

/** The Standard measurements, wiring, review and submission flow is shared.
 * Only first setup changes metadata. Editing pins the registration, board,
 * placement, confirmation and both versions for the lifetime of the draft. */
export function SensorWizard(props:Props) {
  const {model,node,plan} = props;
  const navigate = useNavigate();
  const [initial] = useState(() => plan ? seedHardware(node,plan ?? null,model.sensors) : null);
  if (!initial) return <div className="sw-workspace sw-wizard">
    <StateNotice kind="info" title="Hardware editing unavailable">
      {props.issue ?? "This revision contains settings or hardware that the wizard cannot preserve. The applied configuration is unchanged."}
    </StateNotice>
    <button type="button" className="sw-link" onClick={()=>navigate(`/nodes/${node.node_id}/config`)}>Back to Configuration</button>
  </div>;
  return <SensorContext.Provider value={model}><Journey {...props} initial={initial}/></SensorContext.Provider>;
}

function Journey({initial,model,node,live,detail,plan,issue}:Props & {initial:Draft}) {
  const navigate = useNavigate();
  const cache = useQueryClient();
  const [step,setStep] = useState<Step>("measure");
  const [focus,setFocus] = useState<string>();
  const [draft,put] = useState(initial);
  const [discard,ask] = useState(false);
  const [refusal,refuse] = useState<PlannerError[]|null>(null);
  const [message,report] = useState("");
  const [busy,wait] = useState(false);
  const [uncertain,lock] = useState(false);
  const [leave,exit] = useState<(()=>void)|null>(null);
  const mounted = useRef(false);
  const sending = useRef(false);
  const notice = useRef<HTMLDivElement>(null);
  const {sensors,wiring} = model;
  const {nodeId,edit} = draft;
  const dirty = draft !== initial;
  useDraftGuard(!leave && (dirty || busy));
  useLayoutEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;};},[]);
  // Release the route guard before an explicit discard or a confirmed hand-off.
  useEffect(()=>{leave?.();},[leave]);
  useEffect(()=>{if (message || refusal) notice.current?.focus();},[message,refusal]);

  const current = sameBase(initial.node,node) && (!edit || edit.plan_fingerprint === plan?.plan_fingerprint);
  const evidence = node.discovered_hardware ?? {i2c:[],onewire:{}};
  const verified = sensors.revalidate(draft.resolution,evidence);
  const changed = !current || verified !== draft.resolution;
  const issueNow = changed ? "The registration, board, sensor evidence, placement or configuration changed. Reopen the wizard to check the latest values." : issue;
  const canSend = !issueNow && live && !uncertain && !leave;
  const permission = useRef(canSend);
  useLayoutEffect(()=>{ permission.current=canSend; },[canSend]);
  const unchanged = !!(edit && draft.plan && detail?.desired_config && sameRuntime(draft.plan,draft.intervals,detail.desired_config));
  const close = () => {
    if (sending.current) return;
    if (dirty && !discard && !uncertain) { ask(true); return; }
    exit(()=>()=>navigate(`/nodes/${nodeId}/config`));
  };

  function move(next:Step, key?:string) {
    if (sending.current) return;
    setStep(next); setFocus(key); ask(false); refuse(null); report("");
  }
  function update(next:Draft) {
    if (sending.current) return;
    put(next); refuse(null); ask(false); report("");
  }

  async function request(next:Draft) {
    if (sending.current || !canSend || !sensors.resolutionComplete(next.resolution).complete) return;
    const devices = sensors.plannerRequest(next.resolution,next.intervals);
    if (edit && sameHardware(devices,edit)) { update(next); move("measure"); return; }
    sending.current=true; wait(true); report(""); refuse(null);
    try {
      const preview = await previewDraft(next, model, detail?.applied_config?.power_policy);
      if (!mounted.current) return;
      if (!permission.current) throw new Error("Recheck the current revision and connection.");
      put(preview);
      setStep("wiring");
    } catch (err) {
      if (!mounted.current) return;
      put({...next,plan:null,review:null}); setStep("measure"); setFocus(undefined);
      const errors = plannerRefusal(err);
      if (errors) refuse(errors);
      else report(err instanceof Error ? err.message : "Cannot retrieve the plan.");
    } finally {
      sending.current=false;
      if (mounted.current) wait(false);
    }
  }

  async function submit() {
    if (sending.current || !canSend || step !== "review" || unchanged || !draft.plan ||
        !sensors.resolutionComplete(verified).complete ||
        !wiring.reviewComplete(draft.review,draft.plan,nodeId)) return;
    const fp = draft.plan.plan_fingerprint;
    const payload = detail?.applied_config && hardwarePayload(draft,sensors,detail.applied_config);
    if (!payload) return;
    sending.current=true; wait(true); report("");
    let pushed = false;
    try {
      const fresh = await getNode(nodeId);
      if (!mounted.current) return;
      if (!permission.current || !sameRegistration(node,fresh) || (edit && !sameBase(node,fresh)) ||
          sensors.revalidate(verified,fresh.discovered_hardware ?? {i2c:[],onewire:{}}) !== verified)
        throw new Error("The node or its configuration changed. Check its latest settings.");
      const validation = await validateConfig(nodeId,payload);
      if (!mounted.current) return;
      if (!validation.valid || !validation.normalized || validation.wiring_plan?.plan_fingerprint !== fp)
        throw new Error(validation.errors.map(e=>e.message).join(" ") || "The hub cannot validate these connections.");
      const latest = cache.getQueryData<NodeSnapshot>(nodeDetailKeys.node(nodeId));
      if (!permission.current || !navigator.onLine || !latest || !sameRegistration(node,latest) || (edit && !sameBase(node,latest)))
        throw new Error("Check the current registration and revision before submitting.");
      pushed = true;
      const result = await pushConfig(nodeId,payload);
      if (!mounted.current) return;
      const now = cache.getQueryData<NodeSnapshot>(nodeDetailKeys.node(nodeId));
      if (!now || !sameRegistration(node,now)) throw new Error("Registration changed.");
      const command = result.command?.command_id;
      const version = result.desired_version;
      if (!command || !version || (edit && (result.registration_id !== node.registration_id ||
          version <= (node.config?.desired_version ?? 0) || result.wiring_plan?.plan_fingerprint !== fp ||
          !equivalent(validation.normalized,result.desired_config))))
        throw new Error("The hub has not confirmed a matching new command.");
      exit(()=>()=>navigate(hardwareAttemptUrl(node,command,version,fp),{replace:true}));
    } catch (err) {
      if (!mounted.current) return;
      if (wiringPlanChanged(err)) {
        put({...draft,changedFrom:draft.plan,plan:null,review:null}); setFocus(undefined); setStep("measure");
        report("Your wiring plan changed. No command was created. Check the board and review all connections again.");
      } else if (pushed && (!(err instanceof ApiClientError) || !err.status || err.status >= 500)) {
        lock(true); report("The hub has not confirmed this request. Check its status before making another change. Nothing will be sent again.");
      } else if (err instanceof ApiClientError && err.code === "interpretation_conflict") {
        report("This change would affect an existing calibration or scaling. Keep the original sensor and connections.");
      } else report(err instanceof Error ? err.message : "The request failed. Check the latest configuration.");
    } finally {
      if (pushed) for (const queryKey of [nodeDetailKeys.node(nodeId),nodeDetailKeys.config(nodeId),
        nodeDetailKeys.configRevisions(nodeId),nodeDetailKeys.commands(nodeId),wiringPlanKeys.current(nodeId)])
        void cache.invalidateQueries({queryKey});
      sending.current=false;
      if (mounted.current) wait(false);
    }
  }

  const props:WizardProps = {draft:{...draft,evidence},setDraft:update,busy,live:canSend,refusal,
    onMeasureFocus:focus,onMeasure:key=>move("measure",key),onBoard:close,onPrepare:()=>move("wiring"),
    onPlan:request,onReview:next=>{update(next);move("review");},onWiring:()=>move("wiring"),
    submit,unchanged};
  return <StepsContext.Provider value={move}>
    <div className="sw-workspace nc-workspace nc-editbar">
      {discard && <span role="status">Discard the draft? The applied configuration will stay unchanged.</span>}
      <button type="button" disabled={busy} className="nc-sectionaction" onClick={close}>
        {discard ? "Discard changes" : uncertain ? "Back to Configuration" : "Cancel"}
      </button>
      {discard ? <button type="button" className="nc-sectionaction" onClick={()=>ask(false)}>Keep editing</button> :
       <span>{draft.name} · Configuration</span>}
    </div>
    {(issueNow || !live || message || refusal) && <div className="sw-workspace sw-wizard" tabIndex={-1} ref={notice}>
      <StateNotice kind="partial" title={uncertain ? "Checking the outcome" : "Check before continuing"}>
        {message || issueNow || (refusal ? "Check your sensor selection below." : "Reconnect to your hub before continuing.")}
      </StateNotice>
    </div>}
    <div inert={busy || uncertain || !!leave || undefined}>
      {step === "measure" ? <SelectResolveScreen {...props}/> : step === "wiring" ?
        <WiringScreen {...props}/> : <ReviewScreen {...props}/>}
    </div>
  </StepsContext.Provider>;
}
