import { type ReactNode } from "react";
import { CircleCheck, Layers, Sprout } from "lucide-react";
import type { WiringPlan } from "../../../api/wiringPlan";
import { BoardIllustration } from "../../illustrations/Illustration";
import { SchematicArt } from "../../../design-system/product/SchematicArt";
import { Button } from "../../../design-system/primitives/Button";
import { Disclosure } from "../../../design-system/primitives/Disclosure";
import { StateNotice } from "../../../design-system/primitives/StateNotice";
import { useSensors, useWiring, type WizardProps } from "./context";
import type { Draft } from "./context";
import { boardArt, deviceNumber, lowerFirst } from "./wiringCatalog";
import { ReadingFrequency, SENSOR_INTERVAL_DEFAULT } from "../../nodes/ConfigurationFields";
import { Steps, Title } from "./common";
import { MeasurementIcon } from "./pieces";

import { SENSOR_INTERVAL_PRESETS } from "../../nodes/configurationModel";

export function Place({ icon, label, children, edit }: { edit?: () => void; icon: ReactNode; label: string; children: ReactNode }) {
  return (
    <div className="sw-rv-row">
      <span className="sw-rv-row__icon" aria-hidden="true">{icon}</span>
      <div className="sw-rv-row__text">
        <span className="sw-rv-row__label">{label}</span>
        <strong className="sw-rv-row__value">{children}</strong>
      </div>
      {edit && <button type="button" className="sw-link sw-rv-row__edit" onClick={edit} aria-label={`Change ${label.toLowerCase()}`}>Change</button>}
    </div>
  );
}

export function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="sw-review__row">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

export function ReviewScreen({draft,setDraft,busy,onMeasure,onWiring,submit,unchanged,live,setupPlace}:Pick<WizardProps, "draft"|"setDraft"|"busy"|"onMeasure"|"onWiring"|"submit"|"unchanged"|"live"> & {setupPlace?:{label:string;edit:()=>void}}) {
  const { physicalSummary, shortName, catalogMeasurement } = useSensors();
  const { wiringTasks } = useWiring();
  const { resolution, node } = draft;
  const sensors = draft.plan ? { plan:draft.plan } : null;
  const place = setupPlace?.label ?? node.garden_name + " · " + node.garden_id;
  const system = node.system_name && { name:setupPlace ? node.system_name : node.system_name + " · " + node.system_id };
  const summary = physicalSummary(resolution);
  const plan = draft.plan;
  const devices = new Map(plan?.devices.map(d => [d.instance_key, d]));
  if (!plan || !summary.length || summary.length !== plan.devices.length ||
      new Set(summary.map(s => s.key)).size !== summary.length ||
      summary.some(s => devices.get(s.key)?.recipe_id !== s.recipe.recipe_id)) {
    return <StateNotice kind="info" title="Check your sensors">
      The sensors don’t match the wiring plan. Review your selection before sending.
      <Button variant="primary" onClick={() => onMeasure()}>Review sensors</Button>
    </StateNotice>;
  }
  const interval = (key: string) => draft.intervals[key] ?? SENSOR_INTERVAL_DEFAULT;
  const intervals = Object.fromEntries(summary.map((s) => [s.key, interval(s.key)]));
  const notes = summary.filter((s) => s.recipe.interpretation.kind !== "ready");
  const name = draft.name.trim();
  const sensorName = (s: (typeof summary)[number]) => {
    const number = deviceNumber(plan, devices.get(s.key)!);
    return shortName(s.recipe) + (number ? ` ${number}` : "");
  };
  const tiles = summary.flatMap((s) => s.answers.map((m) => ({ key: `${s.key}:${m}`, m, instance: s.key, source: sensorName(s) })));
  const review = draft.review;
  const expert = !!review?.planWired;
  return (
    <div className="sw-workspace sw-wizard sw-rv">
      <Steps current="review" />
      <div className="sw-hero" data-tone="neutral">
        <span className="sw-hero__art" aria-hidden="true">{setupPlace ? <BoardIllustration node={node} large /> : <SchematicArt art={boardArt(node.board_profile_id)} decorative />}</span>
      </div>
      {draft.edit ? <Title lead={`Review your changes for ${name}.`}>Ready for a change.</Title>
        : <Title lead={`${name} is almost ready.`}>Ready to grow.</Title>}
      <p className="sw-rv__board">{node.board_display_name ?? "Your board"}</p>

      <section className="sw-rv__section" aria-label="Place">
        <Place icon={<Sprout />} label="Garden" edit={setupPlace?.edit}>{place}</Place>
        {system && <Place icon={<Layers />} label="System" edit={setupPlace?.edit}>{system.name}</Place>}
      </section>

      {draft.edit && sensors && <HardwareChanges before={draft.edit} after={sensors.plan} />}
      {sensors && (
        <>
          <section className="sw-rv__section" aria-labelledby="rv-measure">
            <div className="sw-rv__head">
              <h2 id="rv-measure" className="sw-rv__title">Your measurements</h2>
              <button type="button" className="sw-link" onClick={()=>onMeasure()} aria-label="Change measurements">Change</button>
            </div>
            <p className="sw-rv__sub">{tiles.length} {tiles.length === 1 ? "measurement" : "measurements"} from {summary.length} {summary.length === 1 ? "sensor" : "sensors"}</p>
            <ul className="sw-rv-tiles">
              {tiles.map((t) => (
                <li key={t.key} className="sw-rv-tile" data-instance={t.instance}>
                  <span className="sw-rv-tile__icon" aria-hidden="true"><MeasurementIcon id={t.m} /></span>
                  <strong className="sw-rv-tile__label">{catalogMeasurement(t.m).label}</strong>
                  <span className="sw-rv-tile__source">{t.source}</span>
                </li>
              ))}
            </ul>
            {resolution.selected.filter((m) => resolution.choices[m]?.status === "declined").map((m) => <p key={m} className="ngds-helper">{catalogMeasurement(m).label}: left out</p>)}
            {summary.filter((s) => s.also.length > 0).map((s) => <p key={s.key} className="ngds-helper">The {sensorName(s)} also reports {s.also.map((a) => lowerFirst(catalogMeasurement(a).label)).join(", ")}.</p>)}
            {!draft.edit && notes.map((s) => (
              <p key={`after-${s.key}`} className="ngds-helper">After setup: {s.recipe.interpretation.kind === "calibration" ? "calibrate" : "set the range of"} the {sensorName(s)} on its Node page. Until then its readings stay marked as uncalibrated. This doesn't block setup.</p>
            ))}
          </section>

          <section className="sw-rv__section" aria-labelledby="rv-wiring">
            <div className="sw-rv-row" data-wiring={expert ? "full_plan" : "guided"}>
              <span className="sw-rv-row__icon sw-rv-row__icon--ok" aria-hidden="true"><CircleCheck /></span>
              <div className="sw-rv-row__text">
                <strong id="rv-wiring" className="sw-rv-row__value">Wiring completed</strong>
                <span className="sw-rv-row__label">{expert ? "Wired from the full plan · " : ""}Checked by you · Node communicating again</span>
              </div>
              <button type="button" className="sw-link sw-rv-row__edit" onClick={onWiring} aria-label="Review wiring">Review</button>
            </div>
          </section>

          <section className="sw-rv__section" aria-labelledby="rv-freq">
            <h2 id="rv-freq" className="sw-rv__title">Reading frequency</h2>
            <ReadingFrequency
              sensors={summary.map((s) => ({
                key: s.key,
                label: `${sensorName(s)}${s.answers.length > 1 ? ` (${s.answers.map((a) => lowerFirst(catalogMeasurement(a).label)).join(", ")})` : ""}`,
              }))}
              values={intervals}
              editor={{ draft: intervals, options: draft.edit ? [...new Set([...SENSOR_INTERVAL_PRESETS, ...Object.values(draft.intervals)])].sort((a, b) => a - b) : undefined, set: (intervals) => setDraft({ ...draft, intervals: { ...draft.intervals, ...intervals } }) }}
            />
          </section>
        </>
      )}
      <Disclosure summary="Technical details">
        <dl className="sw-review">
          <Fact label="Node">{name} · <span className="sw-mono">{draft.nodeId}</span> · {node.board_display_name} ({node.board_identity_source === "manual" ? "confirmed by a person" : "reported by the node"})</Fact>
          <Fact label="Place">{place}{system ? ` · ${system.name}` : ""}</Fact>
          {sensors && (
            <Fact label="Wiring">
              {expert
                ? "The complete plan marked as wired by you from Full plan (no individual steps were marked)"
                : `${wiringTasks(sensors.plan).length} connection steps marked done by you`}
              , then the final check, finished by you. After you restored power, the node reported in again with the same Node ID. <span className="ngds-helper">Plan {sensors.plan.plan_fingerprint.slice(0, 12)}…</span>
            </Fact>
          )}
        </dl>
        <h3 className="sw-help__title">What will be sent</h3>
        <SentConfig plan={sensors?.plan ?? null} draft={draft} interval={interval} />
      </Disclosure>

      {unchanged && <StateNotice kind="info" title="No new device settings">
        The hub already has these device settings. It cannot save a different wiring plan by itself.
        No new revision or command will be created.
      </StateNotice>}
      {!unchanged && <div className="sw-wizard__next sw-wizard__next--block">
        {!live && <StateNotice kind="info" title="Changes not sent">Reconnect, then submit when you’re ready. Previously saved changes stay on the hub.</StateNotice>}
        <Button variant="primary" block disabled={!live} loading={busy} loadingLabel={draft.edit ? "Applying changes…" : "Starting setup…"} onClick={submit}>{draft.edit ? "Apply changes" : "Set up my node"}</Button>
      </div>}
    </div>
  );
}

function HardwareChanges({ before, after }: { before: WiringPlan; after: WiringPlan }) {
  const difference = (a: WiringPlan, b: WiringPlan) => a.devices.filter(d =>
    !b.devices.some(x => x.instance_key === d.instance_key && x.recipe_id === d.recipe_id));
  const describe = (plan: WiringPlan, devices: WiringPlan["devices"]) => devices.map(d => {
    const number = deviceNumber(plan, d);
    return d.display_name + (number ? " · " + number : "");
  }).join(", ");
  const added = difference(after, before);
  const removed = difference(before, after);
  return <section className="sw-rv__section" aria-label="Hardware changes">
    <h2 className="sw-rv__title">Hardware changes</h2>
    {added.length > 0 && <p><strong>Add</strong> · {describe(after, added)}</p>}
    {removed.length > 0 && <p><strong>Remove</strong> · {describe(before, removed)}</p>}
    <p className="ngds-helper">Your node keeps its history. Check calibration and scaling for any replacement before relying on its readings.</p>
  </section>;
}

function SentConfig({ plan, draft, interval }: { plan: WiringPlan | null; draft: Draft; interval: (key: string) => number }) {
  const { deviceName, wiringTasks } = useWiring();
  const connections = plan ? wiringTasks(plan).filter(task => task.kind === "connect") : [];
  return (
    <div className="sw-stack-tight">
      {draft.edit ? <p className="ngds-helper">One configuration for {draft.nodeId}. Name and placement stay unchanged.</p> :
        <p className="ngds-helper">The hub saves the name, Garden and optional System with one configuration for node {draft.nodeId}.</p>}
      {plan ? (
        <table className="sw-table">
          <thead><tr><th scope="col">Device</th><th scope="col">Type</th><th scope="col">Sensor → board</th><th scope="col">Interval</th></tr></thead>
          <tbody>
            {plan.devices.map((d) => {
              const cfg = plan.config_devices[d.device_id];
              return (
                <tr key={d.device_id}>
                  <td>{deviceName(plan, d)} <span className="sw-mono ngds-helper">{d.device_id}</span></td>
                  <td className="sw-mono">{cfg?.type}</td>
                  <td className="sw-mono">{connections.filter(t => t.device.instance_key === d.instance_key).map(t =>
                    <div key={t.id}>{t.terminal.terminal} → {t.boardLabel}{t.viaDistribution && " shared point"}</div>
                  )}</td>
                  <td>{interval(d.instance_key)} s</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : <p>No sensors.</p>}
    </div>
  );
}
