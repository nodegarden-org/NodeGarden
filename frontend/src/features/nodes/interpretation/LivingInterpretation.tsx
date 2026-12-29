import { intervalValue } from "../configurationModel";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ArrowRight, Info, ChevronDown, CircleCheck, Droplets, FlaskConical, Loader, Radio, TriangleAlert, SlidersHorizontal } from "lucide-react";
import { Button, ButtonLink } from "../../../design-system/primitives/Button";
import { TextField } from "../../../design-system/primitives/Field";
import { Disclosure } from "../../../design-system/primitives/Disclosure";
import { StateNotice } from "../../../design-system/primitives/StateNotice";
import { WizardSteps } from "../../../design-system/product/Setup";
import { useNodeDetailState } from "../../../hooks/useNodeDetail";
import { useChannel } from "../../../providers/useWebSocket";
import type { ConfigRevision, MeasurementInventoryResponse, NodeActionAvailabilityMap, NodeSnapshot } from "../../../api/nodeDetail";
import { Title } from "../../firmware/FirmwarePrimitives";
import { OperationStage } from "../../firmware/OperationStage";
import { Card } from "../ConfigurationCard";
import { MeasurementIcon } from "../ConfigurationFields";
import type { ConfigSession } from "../useConfiguration";
import { STATUS, equivalent } from "../configurationModel";
import { useProbe, blocker, calibrating, type Row, type Context } from "./useProbe";
import { useRange, rememberedRange, type RangeContext } from "./useRange";
import { activePointIndex, derivePhase, formatCoefficient, type SensorInterpretationProfile } from "./interpretationModel";
import { ecCanonicalToDisplay } from "../../../lib/ecUnits";
import { profileFor, ec, procedure, comparison, currentMapping, referenceReadings, observe, ph, preview, referenceDigits, validateCapture, type Target } from "./livingModel";
import { ReferenceInput, type ReferenceChoice } from "./ReferenceInput";
import { RangeArt, ProbeArt, ReviewArt, SolutionArt } from "./ProbeArt";
import { rangeParams, output, previousOutput } from "./rangeModel";
import "./interpretation.css";

type Props = {
  node: NodeSnapshot;
  inventory: MeasurementInventoryResponse | null;
  appliedRevision: ConfigRevision | null;
  actions: NodeActionAvailabilityMap | null;
  live: boolean;
};

const sensorNames: Record<string, [string, string]> = {
  analog_ph: ["pH probe","ph"], analog_ec: ["EC probe","ec"],
  analog_soil: ["Soil moisture","soil_moisture"], generic_analog:["Analog sensor","generic_analog"],
};

function targets({ node, inventory, appliedRevision, actions, live }: Props) {
  if (node.provisioning_state !== "provisioned" || !inventory || !appliedRevision || inventory.registration_id !== node.registration_id ||
      inventory.node_id !== node.node_id || inventory.applied_version !== appliedRevision.config_version ||
      node.config?.applied_version !== appliedRevision.config_version) return [];
  const devices = Object.entries(appliedRevision.body.devices);
  return devices.flatMap(([device, {type,pin,params}]) => {
    const profile = profileFor(type);
    if (!profile || !sensorNames[type]) return [];
    const channels = inventory.items.filter(i=>i.device_id === device);
    if (channels.length !== 1) return [];
    const item = channels[0];
    const peers = devices.filter(([,d])=>d.type === type);
    const [title,icon] = sensorNames[type];
    const name = peers.length > 1 ? title+" "+(peers.findIndex(([k])=>device === k)+1) : title;
    const target: Target = { node:node.node_id, type, device, generation:node.registration_id,
      revision:appliedRevision.config_version, instance:pin == null ? device : "GPIO "+pin };
    const action = inventory.device_actions.find(d=>d.device_id === device)?.[profile.mode];
    const reason = !live || node.config?.sync_status !== "in_sync" || node.config.desired_version !== target.revision
      ? "Requires a connected hub and in-sync configuration."
      : action?.availability !== "immediate" ? action?.reason_message || "This action is not available."
      : profile.mode === "scaling" && !["immediate","queued_until_contact"].includes(actions?.config_push.availability ?? "")
        ? actions?.config_push.reason_message || "Configuration changes are unavailable." : null;
    return [{ node, item, target, profile, name, icon, params, live, reason, revision:appliedRevision, actions }];
  });
}

const configurationHref = (node: string) => "/nodes/"+encodeURIComponent(node)+"/config";

export function InterpretationCard(props: Props & { session?: ConfigSession }) {
  const navigate = useNavigate();
  const rows = targets(props);
  if (!rows.length) return null;
  return <Card title="Calibration & scaling" icon={<FlaskConical aria-hidden="true" />}>
    <ul className="nc-nc__sensors">{rows.map(({target, item, icon, name, params, profile, reason}) => {
      const scaling = profile.mode === "scaling";
      const soil = target.type === "analog_soil";
      const active = item.active_calibration;
      const workflow = item.calibration_workflow;
      const state = props.session?.state;
      const wanted = state?.desired_config?.devices[target.device];
      const requested = scaling && state?.desired_version && state.desired_version !== target.revision &&
        wanted?.type === target.type && !!wanted.params && !equivalent(wanted.params,params) ? wanted.params : null;
      const command = requested && state?.command?.config_version === state?.desired_version
        ? state?.command?.command_id : null;
      const resume = scaling ? !!command || (!!rememberedRange(target) && !requested) : !!workflow;
      const action = resume ? command || workflow?.state === "pending_apply" ? "View" : "Resume" :
        !scaling ? "Calibrate" : soil ? "Set moisture range" : "Set output range";
      function describe(p: Record<string,unknown>) {
        const low = p.out_min, high = p.out_max;
        if (typeof low !== "number" || typeof high !== "number" || !Number.isFinite(low)
            || !Number.isFinite(high) || typeof p.unit !== "string") return "Range unavailable";
        return soil && Math.min(low,high)===0 && Math.max(low,high)===100 && p.unit==="%"
          ? "Dry 0% · Wet 100%" : Math.min(low,high)+" to "+Math.max(low,high)+" "+p.unit;
      }
      const range = params ? "Applied · "+describe(params) : "Range not set";
      const description = scaling ? range : active ? "Calibrated · "+new Date(active.calibrated_at)
        .toLocaleDateString("en-GB",{timeZone:"UTC",dateStyle:"medium"}) : "No active calibration";
      const query = new URLSearchParams({registration:target.generation});
      if (command) {
        query.set("command",command);
        query.set("wanted",String(state?.desired_version));
      } else query.set("revision",String(target.revision));
      return <li key={target.device} data-range={scaling ? target.device : undefined} data-calibration={!scaling ? target.device : undefined}>
        <span aria-hidden="true">{target.type === "generic_analog" ? <SlidersHorizontal /> : <MeasurementIcon id={icon} />}</span>
        <div><strong>{name}</strong><span>{!props.live ? "Last known · " : ""}{description}</span>
          {requested && props.session && <span>Requested · {describe(requested)} · {STATUS[props.session.phase][0]}</span>}
          {workflow && <span>{workflow.state === "calibrating" ? "Calibration in progress" : "Pending application"}</span>}
          {reason && !resume && <span>{reason}</span>}
        </div>
        <button className="nc-sectionaction" type="button" aria-label={scaling ? undefined : action+" "+name}
          aria-disabled={!!reason && !resume} onClick={() => {
            if (!reason || resume) navigate(configurationHref(target.node)+"/interpret/"+encodeURIComponent(target.device)+"?"+query);
          }}>{action}</button>
      </li>;
    })}</ul>
  </Card>;
}

export function LivingInterpretation() {
  const {nodeId="", deviceId=""} = useParams();
  const [params] = useSearchParams();
  const detail = useNodeDetailState(nodeId);
  useChannel("nodes");
  useChannel("commands:"+nodeId);
  const node = detail.snapshot.data;
  const row = node && targets({node,inventory:detail.inventory.data ?? null, appliedRevision:detail.appliedConfig.data ?? null,
    actions:detail.assessment.data?.actions ?? null,
    live:detail.livingCurrent && detail.roster_is_current && detail.appliedConfig.isSuccess,
  }).find(t=>t.target.device===deviceId);
  if (!row && [detail.snapshot, detail.inventory, detail.appliedConfig].some(d=>d.isLoading))
    return <p role="status">Checking with your hub…</p>;
  if (!row || (params.has("registration") && params.get("registration") !== row.target.generation) ||
      (params.has("revision") && params.get("revision") !== String(row.target.revision))) return (
    <div className="ip-workspace ip-wizard">
      <StateNotice kind="partial" title="Sensor unavailable">Check the applied device and registration.</StateNotice>
      <ButtonLink href={configurationHref(nodeId)}>Back to Configuration</ButtonLink>
    </div>
  );
  const key = row.target.generation+"/"+deviceId;
  return row.profile.mode === "scaling" ? <RangeGuide key={key} context={row} /> : <ProbeGuide key={key} context={row} />;
}

function ProbeGuide({context}: {context: Context}) {
  const row = useProbe(context);
  if (row.loading) return <p role="status">Checking your calibration…</p>;
  return <Guide row={row} adapter={procedure(row.target) === ec ? conductivity : acidity} />;
}

const steps = ["Prepare", "References", "Review", "Apply", "Complete"];
function Progress({ at, scaling = false }: { at: number; scaling?: boolean }) {
  return <WizardSteps label={scaling ? "Range steps" : "Calibration steps"} steps={steps.map((label, i) => ({
    label, id: label, state: i < at ? "done" : i === at ? "current" : "upcoming",
  }))} />;
}

type Procedure = {
  profile: SensorInterpretationProfile;
  heading: string;
  art: (position?: number) => ReactNode;
  reviewArt: ReactNode;
  pointArt: (index: number) => ReactNode;
  instructions: string[];
  labels: string[];
  readings: typeof referenceReadings;
  signal: typeof observe;
  validate: typeof validateCapture;
  preview: typeof preview;
  requirements: string[];
  prompt: string;
  placeholder: string;
};
const acidity: Procedure = {
  profile: ph, heading: "Let's calibrate your pH probe.", art: point => <ProbeArt point={point} />,
  signal: observe, validate: validateCapture, preview,
  requirements: ["Two buffers with different pH values.", "Rinse and shake off excess water.", "Keep your node connected."],
  instructions: ["Place the probe in your first solution and let the reading settle.",
    "Rinse the probe, then place it in your second solution."],
  prompt: "What's the pH of your solution?",
  placeholder: "6.86",
  reviewArt: <ReviewArt />, pointArt: index => <SolutionArt index={index} />,
  labels: ["First solution", "Second solution"], readings: referenceReadings,
};

const conductivity: Procedure = {
  ...acidity, profile: ec, heading: "Let's calibrate your EC probe.",
  requirements: ["Two different known EC values.", "Rinse between solutions.", "Keep your node connected."],
  instructions: ec.points.map(p => p.instruction),
  prompt: "What's the EC of your solution?", placeholder: "1.720",
};
function Requirements({ lines }: { lines: string[] }) {
  return <div className="ip-panel ip-ip__prep">
    <p><FlaskConical aria-hidden="true" />{lines[0]}</p>
    <p><Droplets aria-hidden="true" />{lines[1]}</p>
    <p><Radio aria-hidden="true" />{lines[2]}</p>
  </div>;
}

function Prepare({ row, adapter }: { row: Row; adapter: Procedure }) {
  const p = adapter.profile;
  const reason = blocker(row);
  return <>
    {adapter.art()}
    <Title lead={p.lede.split(/(?<=\.) /)[0]}>{adapter.heading}</Title>
    <Requirements lines={adapter.requirements} />
    {p === ec && <p className="ngds-helper">Use the probe’s operating temperature. There’s no automatic temperature compensation.</p>}
    <Disclosure summary="Preparation instructions"><ol className="ip-list">{p.preparation.map(x => <li key={x}>{x}</li>)}</ol></Disclosure>
    {row.notice && <p role="status">{row.notice}</p>}
    {reason && !row.request && <p role="status">{reason}</p>}
    <Button block variant="primary" disabled={!!reason} onClick={() => row.send("start")}>
      {row.request ? "Starting calibration…" : p.startLabel}
    </Button>
  </>;
}

function Technical({ row }: { row: Row }) {
  const points = row.session?.reference_points ?? row.candidate?.saved.reference_points ?? [];
  const fit = preview(points);
  const s = row.session;
  const saved = row.candidate?.saved;
  const old = currentMapping(row.target, row.active);
  return <dl className="ip-ip__details">
    <dt>Device</dt><dd>{row.target.device} · {row.target.instance}</dd>
    <dt>Session</dt><dd>{s?.session_id ?? row.candidate?.session}</dd>
    {s && <>
      <dt>Raw ADC</dt><dd>{s.current_raw ?? "Waiting"}</dd>
      <dt>Samples</dt><dd>{s.samples_received}</dd>
      {s.stability && s.samples_received > 0 && <><dt>Drift</dt><dd>{s.stability.drift_percent}%</dd></>}
    </>}
    {points.map((p, i) => <div key={i}>
      <dt>Reference {i + 1}</dt><dd>{p.reference_value} {procedure(row.target).reference!.canonicalUnit} · ADC {p.raw_adc} · mean {p.stable_mean} · σ {p.stable_stddev}<br/>{p.confirmed_at}</dd>
    </div>)}
    {old && <><dt>Active slope / offset</dt><dd>{old.slope} / {old.offset}</dd></>}
    {fit && !saved && <><dt>Preview slope / offset</dt><dd>{formatCoefficient(fit.slope)} / {formatCoefficient(fit.offset)}</dd></>}
    {saved && <>
      <dt>Candidate</dt><dd>{saved.calibration_id}</dd>
      <dt>Saved slope / offset</dt><dd>{saved.slope} / {saved.offset}</dd>
      {saved.command.command_id && <><dt>Apply command</dt><dd>{saved.command.command_id}</dd></>}
    </>}
  </dl>;
}

function Signal({ row, adapter }: { row: Row; adapter: Procedure }) {
  const session = row.session!;
  const signal = adapter.signal(row.target, session, row.observation);
  const history = row.observation?.history ?? [];
  const ready = signal.state === "stable" && calibrating(row);
  const waiting = signal.state === "waiting";
  const warn = !ready && session.timeout_warning;
  const heading = warn ? "Still waiting for stability." : ready ? "Reading stable" :
    !waiting ? <>Stabilizing<span> your reading</span>…</> : session.status === "awaiting_stream" ? "Waiting for the node." : "Waiting for a new signal.";
  const showTrace = !waiting && history.length > 1;
  const low = Math.min(...history);
  const scale = Math.max(1, Math.max(...history) - low);
  return <div className="ip-panel ip-ip__signal" data-state={warn ? "warning" : signal.state}>
    <div key={showTrace ? "history" : "status"} className={showTrace ? "ip-ip__wave" : undefined}>
      <div role="status">
        {warn ? <TriangleAlert /> : ready ? <CircleCheck /> : waiting ? <Radio /> : <Loader className="ip-view__spin" />}
        <div><strong>{heading}</strong>
          {!waiting && <p className="ngds-helper">{warn ? "Check the probe and solution. The session is still open." :
            ready ? "Ready to capture." : "Keep the probe still."}</p>}
        </div>
      </div>
      {showTrace && <svg viewBox="0 0 300 80" preserveAspectRatio="none" role="img" aria-label="Recent signal samples">
        <polyline fill="none" stroke="currentColor" vectorEffect="non-scaling-stroke" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round"
          points={history.map((v,i) => [6 + 288 * i / (history.length - 1), 73 - 66 * (v - low) / scale].join(",")).join(" ")} />
      </svg>}
    </div>
  </div>;
}

function Capture({ row, adapter, index }: { row: Row; adapter: Procedure; index: number }) {
  const s = row.session!;
  const [choice, setChoice] = useState<ReferenceChoice>(null);
  const input = choice?.input ?? "";
  const p = adapter.profile;
  const spec = p.reference!;
  const point = p.points[index];
  const reason = !row.request && blocker(row);
  const busy = !!row.request || !!reason;
  const { enabled, value } = adapter.validate(row.target, s, row.observation, input, busy);
  const last = s.reference_points.at(-1);
  return <>
    {adapter.art(index)}
    <Title lead={adapter.instructions[index] ?? point.instruction}>Your {point.title.toLowerCase()}.</Title>
    {last && <p className="ip-ip__confirmed" role="status"><CircleCheck aria-hidden="true" />{p === ec ? referenceDigits(spec.formatDisplay(last.reference_value), spec) : last.reference_value} {spec.displayUnit} captured</p>}
    <Signal row={row} adapter={adapter} />
    {(reason || row.notice) && <p role="alert">{reason || row.notice}</p>}
    {p === ec && <p className="ngds-helper">{spec.helper}</p>}
    <ReferenceInput spec={p.reference} point={point} prompt={adapter.prompt} placeholder={adapter.placeholder}
      choice={choice} used={last?.reference_value} onChange={setChoice} busy={!!row.request} error={input && !value.ok ? value.message : undefined} />
    <Button block variant="primary" disabled={!enabled} onClick={() => row.send("capture", input)}>
      {row.request ? "Capturing reference…" : "Capture reference"}
    </Button>
  </>;
}

function Comparison({ row, unit }: { row: Row; unit: string }) {
  const lines = comparison(row.session!.reference_points, currentMapping(row.target, row.active) ? row.active : undefined);
  if (!lines) return <p>Comparison unavailable. Both calibration records need a usable reference range.</p>;
  const all = [...lines.next, ...(lines.current ?? [])];
  const lo = Math.min(...all);
  const span = Math.max(...all) - lo || 1;
  const y = (v: number) => 91 - 74 * ((v - lo) / span);
  const values = (v: number[]) => v.map(n => n.toFixed(2)).join(" → ") + " " + unit;
  return <div className="ip-panel ip-ip__chart">
    <svg viewBox="0 0 300 108" aria-hidden="true" fill="none" strokeWidth="1">
      {[17,54,91].map(n => <path key={n} d={'M14 ' + n + 'H286'} stroke="var(--border-subtle)" />)}
      {lines.current && <line x1="14" x2="286" y1={y(lines.current[0])} y2={y(lines.current[1])}
        stroke="var(--text-secondary)" strokeDasharray="6 5" strokeWidth="2.5" />}
      <line x1="14" x2="286" y1={y(lines.next[0])} y2={y(lines.next[1])} stroke="var(--info)" strokeWidth="3" />
      {lines.next.map((n,i) => <circle key={i} cx={i ? 286 : 14} cy={y(n)} r="4" fill="var(--info)" />)}
    </svg>
    {lines.current && <p>Current · dashed <strong>{values(lines.current)}</strong></p>}
    <p>Preview · solid <strong>{values(lines.next)}</strong></p>
    <span className="ngds-helper">From lower to higher signal within {lines.current ? "the shared range" : "your two references"}. The hub calculates the final calibration.</span>
  </div>;
}

function ReferenceCard({ reading, adapter, index }: {
  reading: ReturnType<typeof referenceReadings>[number]; adapter: Procedure; index: number;
}) {
  const { point, current, next } = reading;
  const spec = adapter.profile.reference!;
  const unit = spec.displayUnit;
  const display = adapter.profile === ec ? ecCanonicalToDisplay : (n: number) => n;
  const known = referenceDigits(String(display(point.reference_value)), spec);
  const digits = known.split(".")[1]?.length ?? 0;
  return <ComparisonCard art={adapter.pointArt(index)} label={adapter.labels[index]} known={known} unit={unit}
    current={current === null ? null : display(current).toFixed(digits)}
    next={next === null ? null : display(next).toFixed(digits)} />;
}

function ComparisonCard({ art, label, known, unit, current, next }: {
  art: ReactNode; label: string; known: string; unit: string; current: string | null; next: string | null;
}) {
  return <li className="ip-panel ip-ip__point">
    <div className="ip-ip__solution">
      {art}
      <span>{label} · <strong>{known} {unit}</strong></span>
    </div>
    {next !== null && current !== null && <div className="ip-ip__readings">
      <div><strong>{current}</strong><span>Current</span></div>
      <ArrowRight aria-hidden="true" />
      <div><strong>{next} <small>{unit}</small></strong><span>Preview</span></div>
    </div>}
  </li>;
}

function Review({ row, adapter }: { row: Row; adapter: Procedure }) {
  const points = row.session!.reference_points;
  const fit = adapter.preview(points);
  const readings = adapter.readings(row.target, points, row.active);
  const reason = blocker(row);
  return <>
    {adapter.reviewArt}
    <Title lead="Both reference points have been recorded.">Review your calibration.</Title>
    <section className="ip-rv__section">
      <h2 className="ip-rv__title">{fit && readings.some(r => r.current !== null)
        ? "How your readings will change" : "Your recorded references"}</h2>
      <ol className="ip-ip__points">{readings.map((reading,i) =>
        <ReferenceCard key={i} reading={reading} adapter={adapter} index={i} />)}</ol>
      {!fit ? <StateNotice kind="partial" title="These points cannot form a calibration">Start over with two different solutions.</StateNotice> :
        row.active && readings.some(r => r.current === null) &&
          <p className="ngds-helper">Current calibration details are unavailable for one or both signals.</p>}
    </section>
    <p className="ip-ip__note"><Info aria-hidden="true" />{row.active
      ? "Your current calibration stays active until your node confirms the new one."
      : "There is no active calibration yet. Your node must confirm the new one."}</p>
    {(reason || row.notice) && <p role="status">{reason || row.notice}</p>}
    <Button block variant="primary" disabled={!fit || !!reason} onClick={() => row.send("save")}>Save and apply</Button>
  </>;
}

function Decision({ row, invalidate, review }: { row: Row; invalidate?: boolean; review?: boolean }) {
  const [ask, setAsk] = useState(false);
  const label = invalidate ? "Invalidate pending calibration" : review ? "Start over" : "End session";
  if (!ask) return <button type="button" className="ip-textbutton" onClick={() => setAsk(true)}>{label}</button>;
  return <div className="ip-panel">
    <p role="status">{invalidate ? "Invalidate this pending record? This cannot recall a command already delivered to the node." :
      "End this calibration session and discard its references? Your current settings will stay unchanged."}</p>
    <Button variant="secondary" onClick={() => setAsk(false)}>{invalidate ? "Keep pending" : "Keep session"}</Button>
    <Button variant="secondary" onClick={() => row.send(invalidate ? "invalidate" : "abort")}>
      {invalidate ? "Confirm invalidation" : "End and discard"}
    </Button>
  </div>;
}

function Apply({ row, href, online }: { row: Row; href: string; online: boolean }) {
  const ref = useRef<HTMLHeadingElement>(null);
  const n = row.node;
  const unknown = !online || row.lost || row.result === "unknown";
  const done = !unknown && row.result === "confirmed";
  const invalid = !unknown && row.result === "invalid";
  const saving = row.request?.kind === "save";
  const view = unknown ? "unknown" : saving ? "saving" : row.request ? "invalidating" : row.result!;
  useLayoutEffect(() => { ref.current?.focus({ preventScroll: true }); window.scrollTo({ top: 0 }); }, []);
  const headline = done ? "Your sensor is calibrated." : unknown ? "Calibration outcome unknown." :
    invalid ? row.invalidated ? "Pending calibration discarded." : "Calibration rejected." :
    saving ? "Saving your calibration." : row.request ? "Invalidating the candidate." : "Applying your calibration.";
  const lead = done ? "Your hub confirmed the new active calibration." :
    unknown ? "The result could not be verified. Nothing will be sent again." :
    saving ? "Waiting for the hub to check both reference points." :
    row.request ? "Waiting for the hub to confirm invalidation." :
    (invalid ? "" : "Saved. Waiting for your node to confirm. ") +
    (row.active ? "Your previous calibration is still active." : "There is no active calibration yet.");
  return <>
    <div className="ip-workspace ip-editsteps"><Progress at={done ? 4 : 3} /></div>
    <OperationStage view={view} tone={done ? "confirmed" : invalid ? "attention" : unknown ? "checking" : "working"}
      symbol={done ? "confirmed" : invalid ? "attention" : unknown ? "checking" : "working"}
      entry={done ? "transition" : null} art={n} titleRef={ref}
      headline={headline} lead={lead} nodeName={n.name + " · " + row.target.device}
      gardenName={n.garden_name} systemName={null}
      status={done ? "Active" : invalid ? "Invalid candidate" : unknown ? "Unconfirmed" : saving ? "Saving" : "Pending application"}
      readings={null} actions={<div className="hw-done__actions">
        {online && unknown && !row.interrupted && <Button block variant="primary" onClick={() => row.check()}>Check outcome</Button>}
        <ButtonLink href={href} variant={done || invalid ? "primary" : "secondary"} onClick={() => row.dismiss()}>Back to Configuration</ButtonLink>
      </div>}
      notes={<>{row.notice && <p role="alert">{row.notice}</p>}{!unknown && !done && !invalid && !row.request && <><p className="ngds-helper">Leaving keeps this request pending.</p><Decision row={row} invalidate /></>}</>}
      technical={<Technical row={row} />} />
  </>;
}

function TechnicalDisclosure({ children }: { children: ReactNode }) {
  return <details className="ip-more ip-ip__technical">
    <summary>Technical information <ChevronDown className="ip-more__chev" aria-hidden="true" /></summary>
    {children}
  </details>;
}

function Guide({ row, adapter }: { row: Row; adapter: Procedure }) {
  const n = row.node;
  const online = row.online;
  const href = configurationHref(row.target.node);
  const s = row.session;
  const phase = derivePhase({ started: !!s, capturedCount: s?.reference_points.length ?? 0, applied: !!row.candidate });
  const index = activePointIndex(phase);
  if (row.candidateId || row.request?.kind === "save" || row.lost === "save")
    return <Apply row={row} online={online} href={href} />;
  // Explicit cache invalidation withdraws permission immediately.
  // Keep a matching input mounted while the fresh Hub answer is in flight.
  const interrupted = (!online && !s) || row.lost || row.interrupted || row.ended;
  return <div className="ip-workspace ip-wizard ip-ip" data-phase={phase}>
    <div className="ip-ip__back">
      <Link className="nc-sectionaction" to={href}>{s || row.request || row.lost ? "Leave" : "Cancel"}</Link>
      <span>{n.name} · {row.target.device}</span>
    </div>
    <Progress at={index !== null ? 1 : s ? 2 : 0} />
    {index !== null && <span className="ngds-sr-only">{adapter.profile.title} · Reference {index + 1} of {adapter.profile.points.length}</span>}
    {interrupted ? <>
      <Title lead={!online ? "Reconnect to check the session. Leaving does not cancel a request." :
        row.lost ? "The hub did not confirm the " + row.lost + " request. Check before continuing." :
        row.legacy ? "This session is missing the applied revision. End it before starting a new calibration." :
        row.ended ? "There is no longer a matching session on the hub." : "Check your session again before continuing."}>
        {row.lost ? "Request outcome unknown." : "Calibration interrupted."}
      </Title>
      {online && row.legacy && <Decision row={row} />}
      {online && <Button variant="primary" onClick={() => row.ended ? row.dismiss() : row.check()}>
        {row.ended ? "Return to preparation" : "Check session"}
      </Button>}
    </> : row.request?.kind === "abort" ? <Title>Ending this session…</Title> :
      index !== null ? <Capture key={s!.session_id+"/"+index} row={row} adapter={adapter} index={index} /> :
      s ? <Review row={row} adapter={adapter} /> : <Prepare row={row} adapter={adapter} />}
    {online && s && !row.request && !row.lost && <Decision row={row} review={phase === "review"} />}
    {(s || row.request) && !row.ended && !row.lost && !row.candidate && row.request?.kind !== "abort" && <p className="ngds-helper">Leaving does not end your session. Resume from Configuration.</p>}
    {s && !interrupted && row.request?.kind !== "abort" && <TechnicalDisclosure key={phase}>
      {phase === "review" && <Comparison row={row} unit={adapter.profile.reference!.canonicalUnit} />}
      <Technical row={row} />
    </TechnicalDisclosure>}
  </div>;
}

function RangeApply({ context, result }: { context: RangeContext; result: ReturnType<typeof useRange> }) {
  const { node: n, target: {node:id,device} } = context;
  const phase = result.outcome;
  const title = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => { title.current?.focus({ preventScroll: true }); window.scrollTo({ top: 0 }); }, []);
  const [status, symbol] = STATUS[phase];
  const done = phase === "in_sync";
  const waiting = ["pending_delivery","pending_ack","queued"].includes(phase);
  const applied = n.config?.applied_version;
  return <>
    <div className="ip-workspace ip-editsteps"><Progress scaling at={done ? 4 : 3} /></div>
    <OperationStage view={phase} tone={done ? "confirmed" : waiting ? "working" : "attention"}
      symbol={symbol} entry={done ? "transition" : null} art={n} titleRef={title}
      headline={done ? "Your range is applied." : waiting ? "Applying your range." : status}
      lead={done ? "Your node confirmed revision " + applied + "." :
        "Requested revision " + (result.receipt?.version ?? "unknown") + ". The last confirmed configuration is revision " + applied + "."}
      nodeName={n.name + " · " + device} gardenName={null} systemName={null}
      status={status} readings={null} actions={<div className="hw-done__actions">
        <ButtonLink variant="primary" href={configurationHref(id)}>Back to Configuration</ButtonLink></div>}
      notes={waiting ? "Leaving keeps your request pending." : null}
      technical={<p>{result.receipt?.commandId} · {JSON.stringify(result.receipt?.expected.devices[device].params)}</p>} />
  </>;
}

function RangeGuide({context}:{context:RangeContext}) {
  const {node:n,target:{node:id,device}} = context;
  const href = configurationHref(id);
  const [discard,ask] = useState(false);
  const result = useRange(context);
  const { d, pending, sample, previous, ready, blocked, change } = result;
  if (result.submitted) return <RangeApply context={context} result={result} />;
  const profile = profileFor(d.type)!;
  const soil = d.type === "analog_soil";
  const i = d.points.length;
  const point = profile.points[i];
  const prepare = d.phase === "prepare";
  const review = d.phase === "review";
  const unit = d.unit.trim();
  const params = rangeParams(d);
  const unchanged = !!params && equivalent(params,previous);
  const error = d.input.trim() && output(d) === null ? "Enter a number different from the first value." : undefined;
  const phase = prepare ? "prepare" : review ? "review" : "point" + i;
  const stale = result.stale;
  const issue = stale || !result.matched;
  return <div className="ip-workspace ip-wizard ip-ip" data-phase={phase}>
    <div className="ip-ip__back">
      <Link className="nc-sectionaction" to={href}>Leave</Link>
      <span>{n.name} · {device}</span>
    </div>
    <Progress scaling at={prepare ? 0 : review ? 2 : 1} />
    {result.notice && <p role="alert">{result.notice}</p>}
    {blocked ? <StateNotice kind="partial" title="Range editing unavailable">
      Check the connection and applied revision. This range needs the original, in-sync sensor.
    </StateNotice> : <>
      <RangeArt soil={soil} index={prepare || review ? undefined : i} />
      {prepare ? <>
        <Title lead={soil ? "Set a relative moisture scale for this soil, from dry to wet." : "Match two sensor readings to values you know."}>
          {soil ? "Let’s set your moisture range." : "Let's set your sensor's range."}
        </Title>
        <Requirements lines={soil ? ["Use the same soil at both points.", "Keep the electronics above the soil and dry.", "Keep your node connected."] :
          ["Know two reference values.", "Set the sensor to both conditions.", "Keep your node connected."]} />
        <Disclosure summary="Preparation instructions"><ol className="ip-list">{profile.preparation.map(x => <li key={x}>{x}</li>)}</ol></Disclosure>
        {!soil && <TextField label="What unit should your sensor use?" value={d.unit} placeholder="e.g. cm, V or %"
          onChange={e => change({ unit: e.target.value })} />}
        <Button block variant="primary" disabled={!unit} onClick={() => change({ phase: "waiting", unit })}>{profile.startLabel}</Button>
      </> : review ? <>
        <Title lead={soil ? "Moisture is relative to these two conditions, not a measurement of water volume." : "Both reference readings have been captured."}>Review your range.</Title>
        <ol className="ip-ip__points">{d.points.map((p,j) =>
          <ComparisonCard key={j} art={<RangeArt small soil={soil} index={j} />} label={profile.points[j].title}
            known={String(p.output)} unit={unit} current={previousOutput(previous,p.raw,unit)} next={params ? String(p.output) : null} />)}</ol>
        {previous && previous.unit !== unit && <p>The applied unit is {String(previous.unit)}. Values in different units aren’t compared.</p>}
        {!params && <p role="alert">Both readings have the same raw value. Start over with two distinct conditions.</p>}
        <p className="ip-ip__note"><Info />Your applied settings stay in effect until your node confirms the new range.</p>
        {unchanged && <p role="status">These references match your applied settings.</p>}
        <Button block variant="primary" disabled={!params || discard || unchanged || !result.matched || pending} onClick={() => result.submit("apply")}>Save and apply</Button>
      </> : <>
        <Title key={phase} lead={soil ? (i ? "Wet the same soil thoroughly. Keep the electronics dry and wait for the next reading." :
          "Place the blade in dry soil and wait for the next reading.") : point.instruction}>{point.title}.</Title>
        {i > 0 && <p className="ip-ip__confirmed"><CircleCheck />Reading captured · {d.points[0].output} {unit}</p>}
        <div className="ip-panel ip-ip__signal" data-state="waiting">
          <div role="status">{ready ? <CircleCheck /> : issue ? <TriangleAlert /> : <Radio />}
            <div><strong>{ready ? "Fresh reading available" : pending ? "Capturing reading…" : stale ? "Reading is stale" :
              issue ? "Reading unavailable" : "Waiting for the next reading"}</strong>
              <p className="ngds-helper">Reading interval · {intervalValue(context.revision.body.intervals[device])}</p>
            </div>
          </div>
          {issue && <p className="ngds-helper">Check the sensor and wait for a new reading from your node.</p>}
        </div>
        {soil ? <strong>{point.fixedValueLabel}</strong> :
          <TextField label={"Known value (" + unit + ")"} inputMode="decimal" value={d.input} error={error}
            disabled={pending} onChange={e => change({ input: e.target.value })} />}
        <Button block variant="primary" disabled={!ready || output(d) === null || discard}
          onClick={() => result.submit("capture")}>Capture reading</Button>
      </>}
    </>}
    {!pending && !prepare && context.live && (discard ?
      <div className="ip-panel"><p>Discard the captured readings and draft values?</p>
        <Button onClick={() => ask(false)}>Keep editing</Button>
        <Button onClick={() => { result.reset(); ask(false); }}>Discard range</Button>
      </div> : <button type="button" className="ip-textbutton" onClick={() => ask(true)}>Start over</button>)}
    {!prepare && <p className="ngds-helper">Leaving keeps this draft in memory. Resume from Configuration.</p>}
    {!prepare && <TechnicalDisclosure key={phase}>
      <dl className="ip-ip__details">
        <dt>Applied revision</dt><dd>{context.revision.config_version}</dd>
        {sample && <><dt>Latest raw</dt><dd>{sample.raw} · {sample.reading_time}</dd></>}
        {d.points.map((a,j) => <div key={j}><dt>{profile.points[j].title}</dt><dd>Raw {a.raw} · {a.reading_time}</dd></div>)}
        {previous && <><dt>Current</dt><dd>{JSON.stringify({v_min:previous.v_min,v_max:previous.v_max,out_min:previous.out_min,out_max:previous.out_max,unit:previous.unit})}</dd></>}
        {params && <><dt>Preview</dt><dd>{JSON.stringify(params)}</dd></>}
      </dl>
    </TechnicalDisclosure>}
  </div>;
}
