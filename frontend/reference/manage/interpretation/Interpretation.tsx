import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, Info, ChevronDown, CircleCheck, Droplets, FlaskConical, Loader, Radio, TriangleAlert } from "lucide-react";
import { Button, ButtonLink, TextField, Disclosure, StateNotice, WizardSteps } from "../../../src/design-system";
import { activePointIndex, derivePhase, formatCoefficient, type SensorInterpretationProfile } from "../../../src/features/nodes/interpretation/interpretationModel";
import { useHub } from "../../first/hub";
import { configurationHref } from "../../first/model/edit";
import { boardArt } from "../../first/model/boards";
import { Title } from "../../first/screens/common";
import { OperationStage } from "../../shared/OperationStage";
import { blocker, calibrating, calibrationHub as service, current, useCalibration, type Row } from "./hub";
import { ecCanonicalToDisplay } from "../../../src/lib/ecUnits";
import { profileFor, ec, procedure, comparison, currentMapping, referenceReadings, observe, ph, preview, referenceDigits, validateCapture } from "./model";
import { ReferenceInput, type ReferenceChoice } from "./ReferenceInput";
import { RangeArt, ProbeArt, ReviewArt, SolutionArt } from "./ProbeArt";
import { canonical } from "../../first/model/submission";
import { intervalValue } from "../../first/model/steps";
import { configurationHub, useConfiguration, type ConfigOutcome, type Registration } from "../configurationHub";
import { applyRange, freshReading, newRange, output, previousOutput, rangeMatch, type RangeDraft } from "./range";
import { STATUS } from "../model/configuration";
import "./interpretation.css";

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
  service: Pick<typeof service, "request" | "check" | "dismiss">;
  preview: typeof preview;
  requirements: string[];
  prompt: string;
  placeholder: string;
};
const acidity: Procedure = {
  profile: ph, heading: "Let's calibrate your pH probe.", art: point => <ProbeArt point={point} />,
  signal: observe, validate: validateCapture, service, preview,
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
  return <div className="ref-panel ref-ip__prep">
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
    <Disclosure summary="Preparation instructions"><ol className="ref-list">{p.preparation.map(x => <li key={x}>{x}</li>)}</ol></Disclosure>
    {row.notice && <p role="status">{row.notice}</p>}
    {reason && !row.request && <p role="status">{reason}</p>}
    <Button block variant="primary" disabled={!!reason} onClick={() => adapter.service.request(row, "start")}>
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
  return <dl className="ref-ip__details">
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
      <dt>Apply command</dt><dd>{saved.command.command_id}</dd>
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
  return <div className="ref-panel ref-ip__signal" data-state={warn ? "warning" : signal.state}>
    <div key={showTrace ? "history" : "status"} className={showTrace ? "ref-ip__wave" : undefined}>
      <div role="status">
        {warn ? <TriangleAlert /> : ready ? <CircleCheck /> : waiting ? <Radio /> : <Loader className="ref-view__spin" />}
        <div><strong>{heading}</strong>
          {!waiting && <p className="ngds-helper">{warn ? "Check the probe and solution. The session is still open." :
            ready ? "Ready to capture." : "Keep the probe still."}</p>}
        </div>
      </div>
      {showTrace && <svg viewBox="0 0 300 80" preserveAspectRatio="none" role="img" aria-label="Recent fixture signal samples">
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
    {last && <p className="ref-ip__confirmed" role="status"><CircleCheck aria-hidden="true" />{p === ec ? referenceDigits(spec.formatDisplay(last.reference_value), spec) : last.reference_value} {spec.displayUnit} captured</p>}
    <Signal row={row} adapter={adapter} />
    {(reason || row.notice) && <p role="alert">{reason || row.notice}</p>}
    {p === ec && <p className="ngds-helper">{spec.helper}</p>}
    <ReferenceInput spec={p.reference} point={point} prompt={adapter.prompt} placeholder={adapter.placeholder}
      choice={choice} used={last?.reference_value} onChange={setChoice} busy={!!row.request} error={input && !value.ok ? value.message : undefined} />
    <Button block variant="primary" disabled={!enabled} onClick={() => adapter.service.request(row, "capture", input)}>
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
  return <div className="ref-panel ref-ip__chart">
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
  return <li className="ref-panel ref-ip__point">
    <div className="ref-ip__solution">
      {art}
      <span>{label} · <strong>{known} {unit}</strong></span>
    </div>
    {next !== null && current !== null && <div className="ref-ip__readings">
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
    <section className="ref-rv__section">
      <h2 className="ref-rv__title">{fit && readings.some(r => r.current !== null)
        ? "How your readings will change" : "Your recorded references"}</h2>
      <ol className="ref-ip__points">{readings.map((reading,i) =>
        <ReferenceCard key={i} reading={reading} adapter={adapter} index={i} />)}</ol>
      {!fit ? <StateNotice kind="partial" title="These points cannot form a calibration">Start over with two different solutions.</StateNotice> :
        row.active && readings.some(r => r.current === null) &&
          <p className="ngds-helper">Current calibration details are unavailable for one or both signals.</p>}
    </section>
    <p className="ref-ip__note"><Info aria-hidden="true" />{row.active
      ? "Your current calibration stays active until your node confirms the new one."
      : "There is no active calibration yet. Your node must confirm the new one."}</p>
    {reason && <p role="status">{reason}</p>}
    <Button block variant="primary" disabled={!fit || !!reason} onClick={() => adapter.service.request(row, "save")}>Save and apply</Button>
  </>;
}

function Decision({ row, invalidate, review }: { row: Row; invalidate?: boolean; review?: boolean }) {
  const [ask, setAsk] = useState(false);
  const label = invalidate ? "Invalidate pending calibration" : review ? "Start over" : "End session";
  if (!ask) return <button type="button" className="ref-textbutton" onClick={() => setAsk(true)}>{label}</button>;
  return <div className="ref-panel">
    <p role="status">{invalidate ? "Invalidate this pending record? This cannot recall a command already delivered to the node." :
      "End this calibration session and discard its references? Your current settings will stay unchanged."}</p>
    <Button variant="secondary" onClick={() => setAsk(false)}>{invalidate ? "Keep pending" : "Keep session"}</Button>
    <Button variant="secondary" onClick={() => service.request(row, invalidate ? "invalidate" : "abort")}>
      {invalidate ? "Confirm invalidation" : "End and discard"}
    </Button>
  </div>;
}

function Apply({ row, href, online }: { row: Row; href: string; online: boolean }) {
  const ref = useRef<HTMLHeadingElement>(null);
  const state = useHub();
  const n = state.installation.nodes[row.target.node];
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
    <div className="ref-workspace ref-editsteps"><Progress at={done ? 4 : 3} /></div>
    <OperationStage view={view} tone={done ? "confirmed" : invalid ? "attention" : unknown ? "checking" : "working"}
      symbol={done ? "confirmed" : invalid ? "attention" : unknown ? "checking" : "working"}
      entry={done ? "transition" : null} art={boardArt(n.boardProfileId)} titleRef={ref}
      headline={headline} lead={lead} nodeName={n.name + " · " + row.target.device}
      gardenName={state.installation.gardens.find(g => g.id === n.gardenId)?.name ?? null} systemName={null}
      status={done ? "Active" : invalid ? "Invalid candidate" : unknown ? "Unconfirmed" : saving ? "Saving" : "Pending application"}
      readings={null} actions={<div className="ref-done__actions">
        {online && unknown && row.mode !== "mismatch" && <Button block variant="primary" onClick={() => service.check(row)}>Check outcome</Button>}
        <ButtonLink href={href} variant={done || invalid ? "primary" : "secondary"} onClick={() => service.dismiss(row)}>Back to Configuration</ButtonLink>
      </div>}
      notes={!unknown && !done && !invalid && !row.request && <><p className="ngds-helper">Leaving keeps this request pending.</p><Decision row={row} invalidate /></>}
      technical={<Technical row={row} />} />
  </>;
}

function TechnicalDisclosure({ children }: { children: ReactNode }) {
  return <details className="ref-more ref-ip__technical">
    <summary>Technical information <ChevronDown className="ref-more__chev" aria-hidden="true" /></summary>
    {children}
  </details>;
}

function Guide({ row, adapter }: { row: Row; adapter: Procedure }) {
  const state = useHub();
  const n = state.installation.nodes[row.target.node];
  const online = state.connectivity === "connected";
  const href = configurationHref(row.target.node);
  const s = row.session;
  const phase = derivePhase({ started: !!s, capturedCount: s?.reference_points.length ?? 0, applied: !!row.candidate });
  const index = activePointIndex(phase);
  if (row.candidate || row.request?.kind === "save" || row.lost === "save")
    return <Apply row={row} online={online} href={href} />;
  const interrupted = !online || row.lost || row.interrupted || row.ended || (s && !calibrating(row));
  return <div className="ref-workspace ref-wizard ref-ip" data-phase={phase}>
    <div className="ref-ip__back">
      <a className="ref-sectionaction" href={href}>{s || row.request || row.lost ? "Leave" : "Cancel"}</a>
      <span>{n.name} · {row.target.device}</span>
    </div>
    <Progress at={index !== null ? 1 : s ? 2 : 0} />
    {index !== null && <span className="ngds-sr-only">{adapter.profile.title} · Reference {index + 1} of {adapter.profile.points.length}</span>}
    {interrupted ? <>
      <Title lead={!online ? "Reconnect to check the session. Leaving does not cancel a request." :
        row.lost ? "The hub did not confirm the " + row.lost + " request. Check before continuing." :
        row.ended ? "There is no longer a matching session on the hub." : "Check your session again before continuing."}>
        {row.lost ? "Request outcome unknown." : "Calibration interrupted."}
      </Title>
      {online && <Button variant="primary" onClick={() => row.ended ? service.dismiss(row) : service.check(row)}>
        {row.ended ? "Return to preparation" : "Check session"}
      </Button>}
    </> : row.request?.kind === "abort" ? <Title>Ending this session…</Title> :
      index !== null ? <Capture key={index} row={row} adapter={adapter} index={index} /> :
      s ? <Review row={row} adapter={adapter} /> : <Prepare row={row} adapter={adapter} />}
    {online && s && !row.request && !row.lost && <Decision row={row} review={phase === "review"} />}
    {(s || row.request) && !row.ended && !row.lost && !row.candidate && row.request?.kind !== "abort" && <p className="ngds-helper">Leaving does not end your session. Resume from Configuration.</p>}
    {s && !interrupted && row.request?.kind !== "abort" && <TechnicalDisclosure key={phase}>
      {phase === "review" && <Comparison row={row} unit={adapter.profile.reference!.canonicalUnit} />}
      <Technical row={row} />
    </TechnicalDisclosure>}
  </div>;
}

export function Interpretation({ id, device, outcome }: { id: string; device: string; outcome: ConfigOutcome }) {
  const row = useCalibration()[id + "/" + device];
  useHub();
  const registration = useConfiguration().nodes[id];
  if (registration && newRange(id, device, registration)) return <RangeGuide id={id} device={device} r={registration} outcome={outcome} />;
  if (!row || !current(row)) return <div className="ref-workspace ref-wizard">
    <StateNotice kind="partial" title="Calibration unavailable">Check the applied device and registration.</StateNotice>
    <ButtonLink href={row ? configurationHref(row.target.node) : "#/hardware"}>Go back</ButtonLink>
  </div>;
  return <Guide row={row} adapter={procedure(row.target) === ec ? conductivity : acidity} />;
}

function RangeApply({ id, r }: { id: string; r: Registration }) {
  const state = useHub();
  const n = state.installation.nodes[id];
  const title = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => { title.current?.focus({ preventScroll: true }); window.scrollTo({ top: 0 }); }, []);
  const phase = state.connectivity === "connected" ? r.phase : "historical";
  const [status, symbol] = STATUS[phase];
  const done = phase === "in_sync";
  const waiting = ["pending_delivery","pending_ack","queued"].includes(phase);
  const change = r.op?.change;
  if (change?.kind !== "scaling") return null;
  return <>
    <div className="ref-workspace ref-editsteps"><Progress scaling at={done ? 4 : 3} /></div>
    <OperationStage view={phase} tone={done ? "confirmed" : waiting ? "working" : "attention"}
      symbol={symbol} entry={done ? "transition" : null} art={boardArt(n.boardProfileId)} titleRef={title}
      headline={done ? "Your range is applied." : waiting ? "Applying your range." : status}
      lead={done ? "Your node confirmed revision " + r.applied + "." :
        "Requested revision " + r.desired + ". The last confirmed configuration is revision " + r.applied + "."}
      nodeName={n.name + " · " + change.device} gardenName={null} systemName={null}
      status={status} readings={null} actions={<div className="ref-done__actions">
        <ButtonLink variant="primary" href={configurationHref(id)}>Back to Configuration</ButtonLink></div>}
      notes={waiting ? "Leaving keeps your request pending." : null}
      technical={<p>{r.op?.commandId} · {JSON.stringify(change.params)}</p>} />
  </>;
}

function RangeGuide({ id, device, r, outcome }: { id: string; device: string; r: Registration; outcome: ConfigOutcome }) {
  const state = useHub();
  const n = state.installation.nodes[id];
  const href = configurationHref(id);
  const [discard, ask] = useState(false);
  const d = r.range ?? newRange(id,device,r)!;
  const pending = d.phase === "capturing";
  const sample = d.sample;
  // A render timer can expire evidence. Only a new fixture response supplies it.
  const [now, refresh] = useState(Date.now);
  useEffect(() => {
    if (!sample) return;
    const timer = window.setInterval(() => refresh(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [sample]);
  if (!r.range && r.op?.change?.kind === "scaling" && r.op.change.device === device)
    return <RangeApply id={id} r={r} />;
  const profile = profileFor(d.type)!;
  const soil = d.type === "analog_soil";
  const i = d.points.length;
  const point = profile.points[i];
  const ready = d.phase === "fresh" && freshReading(d, Math.max(now, sample?.received ?? now));
  const blocked = !rangeMatch(r,d,id) || d.device !== device;
  const prepare = d.phase === "prepare";
  const review = d.phase === "review";
  const unit = d.unit.trim();
  const params = applyRange(d);
  const previous = r.profile.body.devices[device].params;
  const unchanged = !!params && canonical(params) === canonical(previous);
  const change = (patch: Partial<RangeDraft>) => configurationHub.range(id,r,{ ...d, ...patch });
  const error = d.input.trim() && output(d) === null ? "Enter a number different from the first value." : undefined;
  const phase = prepare ? "prepare" : review ? "review" : "point" + i;
  const stale = d.phase === "stale" || d.phase === "fresh" && !ready;
  const issue = stale || d.phase === "missing" || d.phase === "conflict";
  return <div className="ref-workspace ref-wizard ref-ip" data-phase={phase}>
    <div className="ref-ip__back">
      <a className="ref-sectionaction" href={href}>Leave</a>
      <span>{n.name} · {device}</span>
    </div>
    <Progress scaling at={prepare ? 0 : review ? 2 : 1} />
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
        <Disclosure summary="Preparation instructions"><ol className="ref-list">{profile.preparation.map(x => <li key={x}>{x}</li>)}</ol></Disclosure>
        {!soil && <TextField label="What unit should your sensor use?" value={d.unit} placeholder="e.g. cm, V or %"
          onChange={e => change({ unit: e.target.value })} />}
        <Button block variant="primary" disabled={!unit} onClick={() => change({ phase: "waiting", unit })}>{profile.startLabel}</Button>
      </> : review ? <>
        <Title lead={soil ? "Moisture is relative to these two conditions, not a measurement of water volume." : "Both reference readings have been captured."}>Review your range.</Title>
        <ol className="ref-ip__points">{d.points.map((p,j) =>
          <ComparisonCard key={j} art={<RangeArt small soil={soil} index={j} />} label={profile.points[j].title}
            known={String(p.output)} unit={unit} current={previousOutput(previous,p.raw,unit)} next={params ? String(p.output) : null} />)}</ol>
        {previous && previous.unit !== unit && <p>The applied unit is {String(previous.unit)}. Values in different units aren’t compared.</p>}
        {!params && <p role="alert">Both readings have the same raw value. Start over with two distinct conditions.</p>}
        <p className="ref-ip__note"><Info />Your applied settings stay in effect until your node confirms the new range.</p>
        {unchanged && <p role="status">These references match your applied settings.</p>}
        <Button block variant="primary" disabled={!params || discard || unchanged} onClick={() => configurationHub.scale(id,r,outcome)}>Save and apply</Button>
      </> : <>
        <Title key={phase} lead={soil ? (i ? "Wet the same soil thoroughly. Keep the electronics dry and wait for the next reading." :
          "Place the blade in dry soil and wait for the next reading.") : point.instruction}>{point.title}.</Title>
        {i > 0 && <p className="ref-ip__confirmed"><CircleCheck />Reading captured · {d.points[0].output} {unit}</p>}
        <div className="ref-panel ref-ip__signal" data-state="waiting">
          <div role="status">{ready ? <CircleCheck /> : issue ? <TriangleAlert /> : <Radio />}
            <div><strong>{ready ? "Fresh reading available" : pending ? "Capturing reading…" : stale ? "Reading is stale" :
              issue ? "Reading unavailable" : "Waiting for the next reading"}</strong>
              <p className="ngds-helper">Reading interval · {intervalValue(r.profile.body.intervals[device])}</p>
            </div>
          </div>
          {issue && <p className="ngds-helper">No newer reading in this recording. Start over to replay the example.</p>}
        </div>
        {soil ? <strong>{point.fixedValueLabel}</strong> :
          <TextField label={"Known value (" + unit + ")"} inputMode="decimal" value={d.input} error={error}
            disabled={pending} onChange={e => change({ input: e.target.value })} />}
        <Button block variant="primary" disabled={!ready || output(d) === null || discard}
          onClick={() => { if (freshReading(d,Date.now())) change({ phase: "capturing" }); }}>Capture reading</Button>
      </>}
    </>}
    {!pending && r.range && state.connectivity === "connected" && (discard ?
      <div className="ref-panel"><p>Discard the captured readings and draft values?</p>
        <Button onClick={() => ask(false)}>Keep editing</Button>
        <Button onClick={() => { configurationHub.range(id,r); ask(false); }}>Discard range</Button>
      </div> : <button type="button" className="ref-textbutton" onClick={() => ask(true)}>Start over</button>)}
    {!prepare && <p className="ngds-helper">Leaving keeps this draft in memory. Resume from Configuration.</p>}
    {!prepare && <TechnicalDisclosure key={phase}>
      <dl className="ref-ip__details">
        <dt>Applied revision</dt><dd>{r.applied}</dd>
        {sample && <><dt>Latest raw</dt><dd>{sample.frame.response.raw} · {sample.frame.response.reading_time}</dd></>}
        {d.points.map((a,j) => <div key={j}><dt>{profile.points[j].title}</dt><dd>Raw {a.raw} · {a.reading_time}</dd></div>)}
        {previous && <><dt>Current</dt><dd>{JSON.stringify(previous)}</dd></>}
        {params && <><dt>Preview</dt><dd>{JSON.stringify(params)}</dd></>}
      </dl>
    </TechnicalDisclosure>}
  </div>;
}
