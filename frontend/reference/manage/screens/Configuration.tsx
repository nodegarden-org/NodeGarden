import { useDraftGuard } from "../../shared/useDraftGuard";
import { gardenLabel } from "../../first/model/gardenLabel";
import { replaceQuery } from "../../daily/router";
import { Card } from "./ConfigurationCard";
import { Technical, type TechnicalOptions } from "./Technical";
import { cameraScenario } from "../../first/fixtures/camera";
import { CameraTiles, SettingsFields } from "../../first/screens/Camera";
import { FIXTURE_CAMERA_IMAGE } from "../../fixtures/cameraImage";
import { cameraSummary, LIVE_SIZES, SNAPSHOT_SIZES } from "../../first/model/camera";
import { sameSettings, validCameraChange } from "../model/cameraEdit";
import { type CameraBlock } from "../model/configuration";
import { useRef, useState } from "react";
import { calibrationHub, useCalibration, blocker, current as matchesDevice, pending } from "../interpretation/hub";
import { newRange, rangeMatch } from "../interpretation/range";
import { profileFor } from "../interpretation/model";
import { SlidersHorizontal, FlaskConical, Cable, ChevronRight, Camera, ChevronDown, CircuitBoard, Clock, Tag } from "lucide-react";
import { Button, SelectField, TechnicalFacts, TextField, type TechnicalFact } from "../../../src/design-system";
import type { NodeRecord } from "../../daily/world";
import { go } from "../../first/nav";
import { seedEdit, storedPlan } from "../../first/model/edit";
import type { Draft } from "../../first/session";
import { useHub } from "../../first/hub";
import type { InstallChannel } from "../../first/fixtures/installation";
import { measurement, RECIPES } from "../../first/fixtures/catalog";
import { systemsFor } from "../../first/model/guard";
import { shortName } from "../../first/model/measure";
import { intervalValue } from "../../first/model/steps";
import { MeasurementIcon } from "../../first/screens/pieces";
import { StageSymbol } from "../../shared/OperationStage";
import { ReadingFrequency } from "../../shared/ReadingFrequency";
import { actionsFor, configurationHub, patchBusy, useConfiguration, validIdentity,
  type ConfigOutcome, type PatchOutcome, type Registration } from "../configurationHub";
import { explanation, intervalOptions, mayChange, sameIntervals, STATUS, type Identity, type Intervals } from "../model/configuration";
import { useOtaHub } from "../otaHub";
import "./configuration.css";

function Rows({ rows }: { rows: readonly TechnicalFact[] }) {
  return <dl className="ref-nc__rows">{rows.map(({ label, value, mono }) => (
    <div key={label}><dt>{label}</dt><dd>{mono ? <code>{value}</code> : value}</dd></div>
  ))}</dl>;
}

function IntervalRow({ label, seconds }: { label: string; seconds: number }) {
  return <dl className="ref-nc__rows ref-nc__interval">
    <div><dt>{label}</dt><dd data-interval={seconds}>{intervalValue(seconds)}</dd></div>
  </dl>;
}

function Actions({ cancel, disabled }: { cancel: () => void; disabled: boolean }) {
  return <div className="ref-nc__buttons">
    <Button onClick={cancel}>Cancel</Button>
    <Button variant="primary" type="submit" disabled={disabled}>Save</Button>
  </div>;
}

function IdentityCard({ node, r, answer }: { node: NodeRecord; r: Registration; answer: PatchOutcome }) {
  const { installation, connectivity } = useHub();
  const { rename_node: rename, move_node: move } = r.profile.actions;
  const [draft, edit] = useState<Identity | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const current = installation.nodes[node.hardwareId];
  const systems = systemsFor(installation, draft?.gardenId ?? null);
  const moving = draft && (draft.gardenId !== current.gardenId || draft.systemId !== current.systemId);
  const guard = useDraftGuard(!!draft && (!!moving || draft.name !== current.name),
    () => replaceQuery("/nodes/" + node.id, { tab: "configuration" }));
  const offline = connectivity !== "connected";
  const blocked = offline || patchBusy(r) || (rename.availability !== "immediate" && move.availability !== "immediate");
  const finish = () => {
    edit(null);
    requestAnimationFrame(() => trigger.current?.focus({ preventScroll: true }));
  };
  return (
    <Card title="Identity & placement" icon={<Tag aria-hidden="true" />} action={!draft &&
      <button type="button" className="ref-sectionaction" ref={trigger} aria-disabled={blocked}
        onClick={() => !blocked && edit({ name: current.name, gardenId: current.gardenId, systemId: current.systemId })}>Edit</button>}>
      {draft ? (
        <form onFocusCapture={guard.remember} onSubmit={(e) => {
          e.preventDefault();
          if (!blocked && configurationHub.patch(node.hardwareId, draft, answer)) finish();
        }}>
          <TextField label="Name" autoFocus required maxLength={100} disabled={rename.availability !== "immediate"}
            value={draft.name} onChange={(e) => edit({ ...draft, name: e.target.value })}
            error={draft.name.trim() ? undefined : "Give the node a name."} />
          <SelectField label="Garden" value={draft.gardenId} disabled={move.availability !== "immediate"}
            options={installation.gardens.map((g) => ({ value: g.id, label: gardenLabel(g, installation.gardens) }))}
            onChange={(e) => edit({ ...draft, gardenId: e.target.value, systemId: null })} />
          <SelectField label="System" value={draft.systemId ?? ""} disabled={move.availability !== "immediate"}
            options={[{ value: "", label: "Garden-wide · no System" }, ...systems.map((s) => ({ value: s.id, label: s.name }))]}
            onChange={(e) => edit({ ...draft, systemId: e.target.value || null })} />
          {moving && <p className="ngds-helper">The hub moves this node immediately. It keeps running and its history moves with it.</p>}
          <Actions cancel={finish} disabled={blocked || !validIdentity(draft) || (!moving && draft.name.trim() === current.name)} />
        </form>
      ) : <Rows rows={node.config[0].rows.filter((f) => f.label !== "Node ID")} />}
      {guard.decision}
      {rename.reason_message && <p>{rename.reason_message}</p>}
      {move.reason_message && <p>{move.reason_message}</p>}
      <div role="status" className="ref-nc__feedback" data-result={r.patch?.state}>
        {!draft && !offline && r.patch && ({
          saving: "Saving on the hub…", saved: "Saved on the hub.",
          refused: `The hub refused this change. ${r.patch.message}.`,
          unknown: "No answer from the hub. Checking the saved details before you can edit again.",
        })[r.patch.state]}
      </div>
    </Card>
  );
}

function physicalDevices(r: Registration, channels: readonly InstallChannel[]) {
  const instances = Object.keys(r.profile.keys);
  return instances.map((instance) => {
    const key = r.profile.keys[instance];
    const type = r.profile.body.devices[key].type;
    const recipes = RECIPES.filter((s) => s.device_type === type);
    // A device type alone doesn't identify an EC probe variant.
    const title = type === "generic_analog" ? "Analog sensor" : type === "float_switch" ? "Float switch" : recipes.length === 1 ? shortName(recipes[0]) : type === "analog_ec" ? "EC probe" : type;
    const copies = instances.filter(k => r.profile.body.devices[r.profile.keys[k]].type === type);
    const name = copies.length > 1 ? title + " " + (copies.indexOf(instance) + 1) : title;
    const measurements = channels.filter((c) => c.instanceKey === instance).map((c) => c.measurement === "generic_analog" ? { label: "Custom output", measurement: c.measurement } : measurement(c.measurement));
    const description = measurements.map((m) => m.label).join(" · ");
    return { key, instance, name, measurements, description, label: measurements.length > 1 ? `${name} (${description})` : name };
  });
}

function Frequency({ id, r, outcome, offline, sensors }: { sensors: ReturnType<typeof physicalDevices>; id: string; r: Registration; outcome: ConfigOutcome; offline: boolean }) {
  const editor = useRef<HTMLFormElement>(null);
  const { intervals, power_policy } = r.profile.body;
  const [draft, edit] = useState<Intervals | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const actions = actionsFor(id, r);
  const allowed = !offline && mayChange(r.phase, actions);
  const unchanged = draft && sameIntervals(intervals, draft);
  const repeat = draft && r.op && sameIntervals(r.op.requested, draft);
  const finish = () => {
    edit(null);
    requestAnimationFrame(() => trigger.current?.focus({ preventScroll: true }));
  };
  const frequency = <ReadingFrequency sensors={sensors} values={intervals}
    appliedIntervals={seconds => seconds !== null ?
      <IntervalRow label={sensors.length > 1 ? "Applied interval for every sensor" : "Applied interval"} seconds={seconds} /> :
      <dl className="ref-nc__intervals" aria-label="Applied intervals" data-interval="mixed">
        {sensors.map(s => <div key={s.instance}>
          <dt><MeasurementIcon id={s.measurements[0]?.measurement} />{s.name}</dt>
          <dd>{intervalValue(intervals[s.key])}</dd>
        </div>)}
      </dl>}
    editor={draft ? { draft, set: edit, options: intervalOptions(power_policy, intervals) } : undefined} />;
  const requested = r.op?.change ? undefined : r.op?.requested;
  const queue = actionsFor(id, r, true).config_push;
  return (
    <Card title="Reading frequency" icon={<Clock aria-hidden="true" />} action={!draft &&
      <button type="button" className="ref-sectionaction" ref={trigger} aria-disabled={!allowed}
        onClick={() => {
          if (!allowed) return;
          edit({ ...intervals });
          requestAnimationFrame(() => editor.current?.querySelector("select")?.focus());
        }}>Change</button>}>
      {draft ? (
        <form ref={editor} onSubmit={(e) => {
          e.preventDefault();
          if (allowed && configurationHub.change(id, r.desired, draft, outcome)) finish();
        }}>
          {frequency}
          {power_policy !== "wired" && <p className="ngds-helper">Battery operation requires at least 5 minutes between readings.</p>}
          {repeat && !unchanged && <p role="status">This is already the requested configuration. Choose a different interval.</p>}
          <Actions cancel={finish} disabled={!allowed || !!unchanged || !!repeat} />
        </form>
      ) : frequency}
      {!offline && allowed && queue.reason_message && <p className="ngds-helper">{queue.reason_message}</p>}
      {!offline && !allowed && !r.op && actions.config_push.reason_message && <p className="ngds-helper">{actions.config_push.reason_message}</p>}
      {!draft && requested && r.phase !== "in_sync" && (
        <div className="ref-nc__request">
          <strong>Requested · revision {r.desired}</strong>
          {!offline && <span className="ref-nc__local"><StageSymbol symbol={STATUS[r.phase][1]} />{STATUS[r.phase][0]}</span>}
          <Rows rows={sensors.map((s) => ({ label: s.name, value: intervalValue(requested[s.key]) }))} />
          {!offline && r.phase === "rejected" && r.read?.command.ack_reason && <p>Node reason · <code>{r.read.command.ack_reason}</code></p>}
        </div>
      )}
      {!draft && !offline && r.op && !r.op.change && r.phase === "in_sync" && <p className="ref-nc__feedback" role="status">The node confirmed revision {r.applied}.</p>}
    </Card>
  );
}

export function Configuration({ node, outcome, answer, start, removal = "success", partial = false }: Partial<TechnicalOptions> & { start: (draft: Draft) => void; node: NodeRecord; outcome: ConfigOutcome; answer: PatchOutcome }) {
  const state = useHub();
  const { connectivity, installation } = state;
  useOtaHub();
  const r = useConfiguration().nodes[node.hardwareId];
  const calibration = useCalibration();
  const offline = connectivity !== "connected";
  const current = installation.nodes[node.hardwareId];
  if (!r || !current || r.generation !== current.generation) return (
    <div className="ref-stack">
      <p role="status">{offline ? "Historical evidence" : "Configuration unavailable"} · No management record for this registration.</p>
      {node.config.map((s) => <TechnicalFacts key={s.title} title={s.title} facts={s.rows} />)}
    </div>
  );
  const gate = actionsFor(node.hardwareId, r, true).config_push;
  const phase = offline ? "historical" : gate.reason_code === "config_pending" && !r.op ? "unavailable" : r.phase;
  const [label, symbol] = STATUS[phase];
  const note = phase === "pending_delivery" && gate.reason_code === "ota_unresolved"
    ? gate.reason_message : explanation(phase, r.profile.actions.config_push.reason_message);
  const sensors = physicalDevices(r, current.channels);
  const targets = sensors.flatMap(s => {
    const profile = profileFor(r.profile.body.devices[s.key].type);
    return profile ? [{ ...s, profile }] : [];
  });
  const plan = storedPlan(current);
  const id = node.hardwareId;
  const edit = sensors.length ? seedEdit(state, id) : null;
  const operation = r.hardwareCommand && state.operations[r.hardwareCommand];
  const active = operation && ["pending_delivery", "pending_ack", "unknown"].includes(r.phase);
  const needsIdentity = !offline && plan && (state.discovered[id]?.board.profileId !== current.boardProfileId ||
    state.discovered[id]?.board.source !== plan.board.board_identity_source);
  const problem = edit && "reason" in edit ? edit.reason : null;
  const camera = current.applied?.camera && r.profile.body.camera;
  return (
    <div className="ref-nc" data-phase={phase}>
      <div role="status" className="ref-nc__status" data-symbol={symbol}>
        <strong><StageSymbol symbol={symbol} />{label}</strong>
        <span>{offline ? "Last confirmed" : "Applied"} · revision {r.applied}</span>
        {note && <p>{note}</p>}
      </div>
      <IdentityCard node={node} r={r} answer={answer} />
      {sensors.length > 0 && <>
        <Card title="Sensors & wiring" icon={<CircuitBoard aria-hidden="true" />} action={
          <button type="button" className="ref-sectionaction" aria-label="Edit sensors and wiring"
            aria-disabled={!!problem && !needsIdentity} aria-describedby={problem ? "hardware-reason" : undefined}
            onClick={() => { if (needsIdentity) go("#/setup/meet?identity=" + id);
              else if (edit && "begin" in edit) start(edit.begin()); }}>Edit</button>
        }>
          <ul className="ref-nc__sensors">{sensors.map((s) => (
            <li key={s.key} data-instance={s.instance}>
              <span aria-hidden="true">{r.profile.body.devices[s.key].type === "generic_analog" ? <SlidersHorizontal /> :
                <MeasurementIcon id={s.measurements[0]?.measurement} />}</span>
              <div><strong>{r.profile.body.devices[s.key].type === "analog_ec"
                ? plan?.devices.find(d => d.instance_key === s.instance)?.display_name ?? s.name : s.name}</strong><span>{s.description}</span></div>
            </li>
          ))}</ul>
          {problem && <p className="ngds-helper" id="hardware-reason">{problem}</p>}
          {operation && r.phase !== "in_sync" && <p className="ngds-helper">
            Requested hardware · revision {operation.attempt.configVersion}. The applied list cannot verify physical wiring.{" "}
            <a className="ref-link" href={"#/setup/apply?op=" + operation.attempt.commandId}>{active ? "Resume Apply" : "View outcome"}</a>
          </p>}
          <a className="ref-nc__wiring" aria-disabled={!plan} href={plan ? "#/setup/wiring?stored=" + id : undefined}>
            <Cable aria-hidden="true" />View wiring<ChevronRight aria-hidden="true" />
          </a>
          {!plan && <span className="ngds-helper">Stored plan unavailable for revision {r.applied}.</span>}
        </Card>
        <Frequency sensors={sensors} id={node.hardwareId} r={r} offline={offline} outcome={outcome} />
      </>}
      {!!targets.length && <Card title="Calibration & scaling" icon={<FlaskConical aria-hidden="true" />}>
        <ul className="ref-nc__sensors">{targets.map(t => {
          const range = newRange(id,t.key,r);
          if (range) {
            const running = r.op?.change?.kind === "scaling" && r.op.change.device === t.key && r.phase !== "in_sync";
            const reason = !rangeMatch(r,range,id) || !mayChange(r.phase,actionsFor(id,r));
            const params = r.profile.body.devices[t.key].params;
            const describe = (p: Record<string, unknown>) => range.type === "analog_soil"
              ? "Dry 0% · Wet 100%" : Math.min(Number(p.out_min), Number(p.out_max)) + " to " +
                Math.max(Number(p.out_min), Number(p.out_max)) + " " + p.unit;
            const name = range.type === "analog_soil" ? "Set moisture range" : "Set output range";
            return <li key={t.instance} data-range={t.key}>
              <span aria-hidden="true">{range.type === "generic_analog" ? <SlidersHorizontal /> :
                <MeasurementIcon id={t.measurements[0]?.measurement} />}</span>
              <div><strong>{t.name}</strong><span>{params ? "Applied · " + describe(params) : "Range not set"}</span>
                {running && r.op?.change?.kind === "scaling" && <span>Requested · {describe(r.op.change.params)} · {label}</span>}
                {reason && !running && <span>Requires a connected hub and in-sync configuration.</span>}
              </div>
              <button type="button" className="ref-sectionaction" aria-disabled={reason && !running && !r.range}
                onClick={() => {
                  if (!running && !r.range && (reason || !configurationHub.range(id,r,range))) return;
                  go("#/interpret?node=" + id + "&device=" + t.key);
                }}>{running ? "View" : r.range ? "Resume" : name}</button>
            </li>;
          }
          const row = calibration[id + "/" + t.key];
          const applicable = row && matchesDevice(row) && t.instance === row.target.instance;
          const reason = applicable && blocker(row);
          const resume = applicable && (row.session || row.request || row.lost || row.ended || pending(row));
          const action = resume ? row.session ? "Resume" : "View" : "Calibrate";
          const description = !applicable ? t.profile.mode === "scaling" ? "Analog scaling" : "Calibration details unavailable"
            : row.active ? "Calibrated · " + new Date(row.active.calibrated_at).toLocaleDateString("en-GB", { timeZone: "UTC", dateStyle: "medium" })
            : "No active calibration";
          return <li key={t.instance} data-calibration={t.key}>
            <span aria-hidden="true"><MeasurementIcon id={t.measurements[0]?.measurement} /></span>
            <div><strong>{t.name}</strong><span>{offline ? "Last known · " : ""}{description}</span>
              {resume && <span>{row.lost || row.result === "unknown" ? "Outcome unknown" : row.request ? "Request in progress"
                : row.session ? "Calibration in progress" : row.ended ? "Session interrupted" : "Pending application"}</span>}
              {applicable && row.result === "invalid" && <span>Candidate invalid</span>}
              {reason && !resume && <span>{reason}</span>}
            </div>
            {applicable && <button type="button" className="ref-sectionaction" aria-label={action + " " + t.name}
              aria-disabled={!!reason && !resume} onClick={() => {
                if (!reason || resume) {
                  if (!resume && row.result) calibrationHub.dismiss(row);
                  go("#/interpret?node=" + id + "&device=" + t.key);
                }
              }}>{action}</button>}
          </li>;
        })}</ul>
      </Card>}
      {camera && <CameraSettings id={id} camera={camera} r={r} offline={offline} outcome={outcome} />}
      <Technical id={id} r={r} partial={partial} removal={removal} />
    </div>
  );
}

function SizeComparison() {
  return <details className="ref-more ref-nc__compare">
    <summary>Compare image sizes <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
    <p className="ngds-helper">Example illustration at relative frame sizes. This is not a camera capture.</p>
    <div>{[...SNAPSHOT_SIZES, LIVE_SIZES[1]].map(size =>
      <figure key={size.value}>
        <img src={FIXTURE_CAMERA_IMAGE} alt="" width={Number(size.label.split(" ")[0])} />
        <figcaption>{size.label}</figcaption>
      </figure>)}</div>
  </details>;
}

function CameraSettings({ id, camera, r, offline, outcome }: {
  id: string; camera: CameraBlock; r: Registration; offline: boolean; outcome: ConfigOutcome;
}) {
  const [edit, setEdit] = useState<{ base: Registration; draft: CameraBlock } | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const actions = actionsFor(id,r);
  const allowed = !offline && mayChange(r.phase,actions);
  const request = r.op?.change;
  const requested = request?.kind === "camera" && request.camera;
  const repeated = !!(edit && requested && r.phase !== "in_sync" && sameSettings(requested,edit.draft));
  const finish = () => {
    setEdit(null);
    requestAnimationFrame(() => trigger.current?.focus({ preventScroll: true }));
  };
  const runtime = cameraScenario(r.mode === "failed" ? "failed" : "unknown").runtime;
  const legacy = camera.storage_mode !== "hub";
  return <Card title="Camera" icon={<Camera aria-hidden="true" />} action={!edit &&
    <button type="button" className="ref-sectionaction" aria-label="Edit camera" ref={trigger} aria-disabled={!allowed}
      onClick={() => {
        if (!allowed) return;
        setEdit({ base: r, draft: { ...camera, storage_mode: "hub" } });
        requestAnimationFrame(() => form.current?.querySelector("select")?.focus());
      }}>Edit</button>}>
    <CameraTiles camera={camera} />
    <div className="ref-nc__capture">
      <IntervalRow label="Capture frequency" seconds={camera.snapshot_interval} />
      <p className="ngds-helper">Automatic snapshots · stored on your hub</p>
    </div>
    {legacy && <p className="ngds-helper">Stored setting · {camera.storage_mode}. Only hub storage is available. Saving a change switches storage to Hub.</p>}
    {!offline && runtime?.state === "failed" && <p role="status">Camera failed to initialise. Stored images remain available.</p>}
    {!offline && actions.config_push.availability === "blocked" && actions.config_push.reason_message &&
      <p className="ngds-helper">{actions.config_push.reason_message}</p>}
    {edit && <form ref={form} onSubmit={event => {
      event.preventDefault();
      if (allowed && configurationHub.camera(id,edit.base,edit.draft,outcome)) finish();
    }}>
      {actions.config_push.availability === "queued_until_contact" &&
        <p className="ngds-helper">If you save, the hub will queue this change until the node makes contact.</p>}
      <SettingsFields existing={camera} camera={edit.draft}
        onChange={patch => setEdit({ ...edit, draft: { ...edit.draft, ...patch } })} />
      <p className="ngds-helper ref-nc__draft-sizes">
        Snapshots · {cameraSummary(edit.draft).snapshot}<br />
        Live view · {cameraSummary(edit.draft).live}
      </p>
      <SizeComparison />
      <p className="ngds-helper">Your node restarts when it accepts these settings. Snapshots stay on your hub.</p>
      {repeated && <p role="status">These settings are already the requested revision. Choose different settings.</p>}
      {edit.base !== r && <p role="alert">Configuration changed. Cancel and reopen to review the latest settings.</p>}
      <div className="ref-nc__buttons">
        <Button onClick={finish}>Cancel</Button>
        <Button variant="primary" type="submit" disabled={!allowed || edit.base !== r ||
          repeated || !validCameraChange(camera,edit.draft)}>Save changes</Button>
      </div>
    </form>}
    {requested && (r.phase === "in_sync" ? !offline && <p role="status">The node confirmed revision {r.applied}.</p> :
      <div className="ref-nc__request" role="status">
        <strong>Requested · revision {r.desired}</strong>
        <span className="ref-nc__local"><StageSymbol symbol={STATUS[offline ? "historical" : r.phase][1]} />{STATUS[offline ? "historical" : r.phase][0]}</span>
        <Rows rows={[{ label: "Snapshots", value: cameraSummary(requested).snapshot },
          { label: "Live view", value: cameraSummary(requested).live },
          { label: "Capture frequency", value: intervalValue(requested.snapshot_interval) }]} />
        {r.read?.command.ack_reason && <p>Node reason · {r.read.command.ack_reason}</p>}
      </div>)}
  </Card>;
}
