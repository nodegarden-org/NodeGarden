import { intervalValue } from "./configurationModel";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Cable, ChevronRight, CircuitBoard, Clock, SlidersHorizontal } from "lucide-react";
import type { ConfigRevision, MeasurementInventoryResponse, NodeAssessmentResponse, NodeSnapshot } from "../../api/nodeDetail";
import type { ConfigPayload } from "../../api/nodeConfig";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { useMeasurements, useSensorRecipes } from "../../hooks/useSensorRecipes";
import { useCurrentWiringPlan } from "../../hooks/useWiringPlan";
import { StageSymbol } from "../firmware/OperationStage";
import { AlertRulesButton } from "../alerts/RuleScopeDialog";
import { Card } from "./ConfigurationCard";
import { Actions, IntervalRow, MeasurementIcon, ReadingFrequency, Rows } from "./ConfigurationFields";
import { CameraSettings } from "./CameraSettings";
import { IdentityCard } from "./IdentityCard";
import { Technical } from "./ConfigurationTechnical";
import { InterpretationCard } from "./interpretation/LivingInterpretation";
import { matchedPlan, hardwareIssue, hardwareAttemptUrl } from "./HardwareEditModel";
import { explanation, intervalOptions, sameIntervals, STATUS } from "./configurationModel";
import { useConfiguration, type ConfigSession } from "./useConfiguration";
import "./ConfigTab.css";

import type { CameraEditor } from "./useCameraEdit";

type Props = {
  cameraEditor: CameraEditor;
  node: NodeSnapshot;
  inventory: MeasurementInventoryResponse | null;
  actions: NodeAssessmentResponse["actions"] | null;
  assessment: NodeAssessmentResponse | null;
  live: boolean;
  appliedRevision: ConfigRevision | null;
  appliedRevisionState: "loading" | "current" | "reconciling" | "stale_due_to_error" | "error" | "absent" | "unknown";
  onRetryApplied: () => void;
};

export function ConfigTab({ cameraEditor, node, inventory, actions, assessment, live, appliedRevision, appliedRevisionState, onRetryApplied }: Props) {
  const current = live && appliedRevisionState === "current";
  const session = useConfiguration(node, appliedRevision, actions, current);
  const { phase, state, feedback, read } = session;
  const [label, symbol] = STATUS[phase];
  const applied = appliedRevision?.body ?? null;
  const note = explanation(phase,session.receipt?.queued);
  const retry = () => { onRetryApplied(); void read.refetch(); };
  const reason = actions?.config_push.reason_message;
  return <div className="nc-nc" data-phase={phase}>
    <div role="status" className="nc-nc__status" data-symbol={symbol}>
      <strong><StageSymbol symbol={symbol} />{read.isLoading ? "Checking configuration…" : read.isError ? "Configuration unavailable" : label}</strong>
      {appliedRevision && <span>{session.live ? "Applied" : "Last confirmed"} · revision {appliedRevision.config_version}</span>}
      {read.isError || appliedRevisionState === "error" || appliedRevisionState === "stale_due_to_error" ?
        <p>{applied ? "Previously loaded applied payload shown." : "The hub could not supply the applied configuration."} <button className="nc-sectionaction" onClick={retry}>Retry</button></p> :
        !read.isLoading && note && <p>{note}</p>}
      {phase === "rejected" && state?.command?.ack_reason && <p>Node reason · <code>{state.command.ack_reason}</code></p>}
      {phase === "pending_delivery" && reason && <p>{reason}</p>}
      {feedback && <p>{feedback}</p>}
    </div>
    <IdentityCard node={node} actions={actions} live={live} />
    {applied && Object.keys(applied.devices).length > 0 && <Sensors node={node} applied={applied} session={session} actions={actions} inventory={inventory}/>}
    <InterpretationCard session={session} node={node} inventory={inventory} appliedRevision={appliedRevision} actions={actions} live={session.live} />
    {applied?.camera && <CameraSettings editor={cameraEditor} applied={applied} node={node} session={session} actions={actions} />}
    <Technical node={node} live={live} actions={actions} assessment={assessment} appliedRevision={appliedRevision} session={session}
      rules={<AlertRulesButton context={{ scopeType: "node", scopeId: node.node_id, nodeId: node.node_id, systemId: node.system_id, gardenId: node.garden_id, label: node.name }} label="Manage rules…" />} />
  </div>;
}

type Sensor = { key: string; label: string; name: string; icon: string };

function Sensors({node, applied, session, actions, inventory}: Pick<Props, "node" | "actions" | "inventory"> & {
  applied: ConfigPayload; session: ConfigSession;
}) {
  const current = useCurrentWiringPlan(node.node_id);
  const plan = matchedPlan(node, current.data, applied);
  const recipes = useSensorRecipes().data?.items ?? [];
  const catalog = useMeasurements().data?.items ?? [];
  const devices = Object.entries(applied.devices);
  const sensors = devices.map(([key,{type}], index) => {
    const planned = plan?.devices.find(device => device.device_id === key && device.device_type === type);
    const choices = recipes.filter(row=>row.device_type === type);
    const recipe = choices.length === 1 ? choices[0] : undefined;
    const title = type === "generic_analog" ? "Analog sensor" : type === "float_switch" ? "Float switch" :
      type === "analog_ec" ? planned?.display_name ?? "EC probe" : /^[a-z]+\d+(?:[a-z]+\d+)*$/.test(type) ?
        type.toUpperCase() : recipe?.beginner_label ?? planned?.beginner_label ?? type;
    const copies = devices.filter(([,d])=>d.type === type);
    const name = copies.length === 1 ? title : title + " " + devices.slice(0,index+1).filter(([,d])=>d.type===type).length;
    const outputs = planned?.provides ?? recipe?.provides ?? [];
    const labels = outputs.length ? outputs.map(({measurement}) => measurement === "generic_analog" ? "Custom output" :
      catalog.find(item=>item.measurement===measurement)?.label ?? measurement) :
      inventory?.items.filter(row=>row.device_id===key).map(row=>row.display_name) ?? [];
    const description = labels.join(" · ");
    return {key,name,description,instance:planned?.instance_key ?? key,icon:outputs[0]?.measurement ?? type,
      label:labels.length>1 ? name+" ("+description+")" : name};
  });
  const { state, phase } = session;
  const issue = hardwareIssue(node,plan) || (!session.allowed || actions?.config_push.availability !== "immediate"
    ? actions?.config_push.reason_message || "Hardware changes require a current, confirmed configuration." : null);
  const base = "/nodes/"+encodeURIComponent(node.node_id)+"/config/";
  const desired = state?.desired_config;
  const command = state?.command;
  const changed = desired && (Object.keys(desired.devices).length !== devices.length ||
    devices.some(([key,d])=>desired.devices[key]?.type !== d.type || desired.devices[key]?.pin !== d.pin));
  return <>
    <Card title="Sensors & wiring" icon={<CircuitBoard aria-hidden="true" />} action={
      <Link className="nc-sectionaction" aria-label="Edit sensors and wiring" aria-disabled={!!issue}
        aria-describedby={issue ? "hardware-reason" : undefined} to={base+"hardware"} onClick={e=>{if(issue)e.preventDefault()}}>Edit</Link>}>
      <ul className="nc-nc__sensors">{sensors.map(s=><li key={s.key} data-instance={s.instance}>
        <span aria-hidden="true">{s.icon === "generic_analog" ? <SlidersHorizontal/> : <MeasurementIcon id={s.icon}/>}</span>
        <div><strong>{s.name}</strong><span>{s.description}</span></div>
      </li>)}</ul>
      {issue && <p className="ngds-helper" id="hardware-reason">{issue}</p>}
      {changed && command && state?.desired_version && phase !== "in_sync" && <p className="ngds-helper">
        Requested hardware · revision {state.desired_version}. The applied list cannot verify physical wiring.{" "}
        <Link to={hardwareAttemptUrl(node,command.command_id,state.desired_version)}>View outcome</Link></p>}
      {plan ? <Link className="nc-nc__wiring" to={base+"wiring"}><Cable aria-hidden="true"/>View wiring<ChevronRight aria-hidden="true"/></Link> :
        !current.isPending && <span className="ngds-helper">Stored plan unavailable for revision {node.config?.applied_version}.</span>}
    </Card>
    {sensors.every(s=>Number.isInteger(applied.intervals[s.key])) &&
      <Frequency applied={applied} session={session} sensors={sensors} reason={actions?.config_push.reason_message} />}
  </>;
}

function Frequency({ applied, session, sensors, reason }: {
  applied:ConfigPayload; session:ConfigSession; sensors:Sensor[]; reason?:string|null;
}) {
  const editor = useRef<HTMLFormElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const {intervals, power_policy} = applied;
  const [draft, edit] = useState<{values:ConfigPayload["intervals"];base:string}|null>(null);
  const {allowed,phase,base,state,busy} = session;
  const requested = state?.desired_config?.intervals;
  const dirty = !!draft && !sameIntervals(intervals,draft.values);
  const repeat = !!(draft && requested && sameIntervals(requested,draft.values));
  const stale = !!draft && draft.base !== base;
  useDraftGuard(dirty);
  const finish = () => { edit(null); requestAnimationFrame(()=>trigger.current?.focus({preventScroll:true})); };
  const frequency = <ReadingFrequency sensors={sensors} values={intervals}
    appliedIntervals={seconds=>seconds !== null ?
      <IntervalRow label={sensors.length>1 ? "Applied interval for every sensor" : "Applied interval"} seconds={seconds}/> :
      <dl className="nc-nc__intervals" aria-label="Applied intervals" data-interval="mixed">
        {sensors.map(s=><div key={s.key}><dt><MeasurementIcon id={s.icon}/>{s.name}</dt><dd>{intervalValue(intervals[s.key])}</dd></div>)}
      </dl>}
    editor={draft ? {draft:draft.values,set:values=>edit({...draft,values}),options:intervalOptions(power_policy,intervals)}:undefined}/>;
  return <Card title="Reading frequency" icon={<Clock aria-hidden="true" />} action={!draft &&
    <button type="button" className="nc-sectionaction" ref={trigger} aria-disabled={!allowed}
      onClick={()=>{if(allowed){edit({values:{...intervals},base});requestAnimationFrame(()=>editor.current?.querySelector("select")?.focus());}}}>Change</button>}>
    {draft ? <form ref={editor} onSubmit={e=>{
      e.preventDefault();
      if (allowed && dirty && !stale && !repeat) {
        void session.save("intervals",draft.base,{...applied,intervals:draft.values}).then(ok=>{ if(ok)finish(); });
      }
    }}>
      {frequency}
      {power_policy !== "wired" && <p className="ngds-helper">Battery operation requires at least 5 minutes between readings.</p>}
      {repeat && dirty && <p role="status">This is already the requested configuration. Choose a different interval.</p>}
      {stale && <p role="alert">Configuration changed. Cancel and reopen to review the latest settings.</p>}
      <Actions cancel={finish} busy={busy} disabled={!allowed || !dirty || stale || repeat}/>
    </form>:frequency}
    {session.live && reason && (allowed || !state?.command) && <p className="ngds-helper">{reason}</p>}
    {!draft && requested && !sameIntervals(intervals,requested) && sensors.every(s=>Number.isInteger(requested[s.key])) &&
      <div className="nc-nc__request">
        <strong>Requested · revision {state?.desired_version}</strong>
        <span className="nc-nc__local"><StageSymbol symbol={STATUS[phase][1]}/>{STATUS[phase][0]}</span>
        <Rows rows={sensors.map(s=>({label:s.name,value:intervalValue(requested[s.key])}))}/>
      </div>}
    {!draft && phase==="in_sync" && session.receipt?.section==="intervals" && <p className="nc-nc__feedback" role="status">The node confirmed revision {state?.applied_version}.</p>}
  </Card>;
}
