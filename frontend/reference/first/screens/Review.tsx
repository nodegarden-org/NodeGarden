/**
 * Review (UX W09C.11; owner redesign P3-OE4): a calm, visual summary of
 * the newly configured node, each part correctable in its own workspace.
 * Intervals and camera settings are the only edits here, from valid
 * product options. Nothing is applied silently: "What will be sent" and
 * the technical facts stay under Technical details.
 *
 * Wiring is the person's testimony, never a verification: the summary
 * says what they attested (guided steps or the whole Full plan), that
 * they finished the final check, and that the node communicated again
 * after power-up. The plan identity stays in the technical details.
 *
 * One draft, one submission (P3-R1): the draft remembers the request it
 * sent and the attempt it created. Reopening Review follows that attempt
 * (or reconciles a lost answer) instead of sending a duplicate. A new
 * attempt is offered only when the earlier one's outcome allows it, and
 * only as an explicit choice.
 *
 * Submitted versus edited (P3-R2): the draft is associated with an attempt
 * it created or recovered (409 config_pending); the hub's record of that
 * attempt names the configuration it applies. An unchanged draft shows
 * that outcome; an edited one (an interval, a camera setting, other
 * sensors) can be sent as a new configuration once the outcome is final.
 *
 * Camera Review (owner redesign P3-OE6): the same composition with
 * Snapshot and Live view cards and a prominent Capture frequency. The
 * settings use the shared CameraSettingsFields on the one draft that
 * Camera setup edits too, and they are part of the configuration
 * identity, so the submission and duplicate rules above apply unchanged.
 */
import { gardenLabel } from "../model/gardenLabel";
import { useRef, useState, type ReactNode } from "react";
import { ChevronDown, CircleCheck, Layers, Sprout } from "lucide-react";
import type { WiringPlan } from "../../../src/api/wiringPlan";
import { Button, Disclosure, SchematicArt, StateNotice } from "../../../src/design-system";
import { measurement as catalogMeasurement } from "../fixtures/catalog";
import { hub, readOperationIn, type HubState } from "../hub";
import { sameRuntime } from "../model/edit";
import { applyView } from "../model/apply";
import { boardArt } from "../model/boards";
import { boardOf, currentPlan, planInput, resolutionOf } from "../model/guard";
import { shortName } from "../model/measure";
import { physicalSummary } from "../model/resolve";
import { appliedCopy, appliedState, associate, configIdentity, draftContent, submissionGate } from "../model/submission";
import { deviceName, wiringTasks } from "../model/wiring";
import { newRequestKey, SENSOR_INTERVAL_DEFAULT, SENSOR_INTERVAL_PRESETS, type Draft } from "../session";
import { cameraEvidence } from "../model/camera";
import { CameraSettingsFields, CameraTiles, CaptureFrequency } from "./Camera";
import { Steps, Title } from "./common";
import { MeasurementIcon } from "./pieces";
import { ReadingFrequency } from "../../shared/ReadingFrequency";
import { lowerFirst } from "../model/steps";
import { go } from "../nav";

/** A summary row: icon, label, value and an accessible Change link into the workspace it came from. */
function Place({ icon, label, children, edit }: { icon: ReactNode; label: string; children: ReactNode; edit?: string }) {
  return (
    <div className="ref-rv-row">
      <span className="ref-rv-row__icon" aria-hidden="true">{icon}</span>
      <div className="ref-rv-row__text">
        <span className="ref-rv-row__label">{label}</span>
        <strong className="ref-rv-row__value">{children}</strong>
      </div>
      {edit && <a className="ref-link ref-rv-row__edit" href={edit} aria-label={`Change ${label.toLowerCase()}`}>Change</a>}
    </div>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="ref-review__row">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

export function ReviewScreen({ state, draft, setDraft }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void }) {
  const board = boardOf(draft, state);
  const garden = state.installation.gardens.find((g) => g.id === draft.gardenId);
  const place = garden && gardenLabel(garden, state.installation.gardens);
  const system = state.installation.systems.find((s) => s.id === draft.systemId);
  const current = draft.intent === "sensors" ? currentPlan(draft, state) : null;
  const sensors = current ? { plan: current.plan, fixture: current.fixture } : null;
  const resolution = resolutionOf(draft, state);
  // What the draft would send now, and its configuration identity.
  const content = draftContent(draft, state);
  const draftKey = content ? configIdentity(content) : null;
  // The attempt this draft is associated with (created or recovered), read from the hub now.
  const prior = draft.submission;
  const priorAttempt = prior?.commandId ? state.operations[prior.commandId]?.attempt ?? null : null;
  const priorRead = priorAttempt ? readOperationIn(state, priorAttempt.commandId) : null;
  const priorView = priorAttempt ? applyView({ attempt: priorAttempt, read: priorRead }) : null;
  // What the node actually runs (applied revision), never inferred from the attempt having finished.
  const applied = priorAttempt ? appliedState(priorAttempt, priorRead) : null;
  const gate = submissionGate(prior, priorAttempt?.configKey ?? null, priorView, draftKey);
  const unchanged = draft.edit && current && content?.sensors && sameRuntime(state, draft.edit, current.plan, content.sensors.intervals);
  const mayStart = !unchanged && (gate.kind === "start" || gate.kind === "again") && !!content;
  const summary = physicalSummary(resolution);
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const interval = (key: string) => draft.intervals[key] ?? SENSOR_INTERVAL_DEFAULT;
  const intervals = Object.fromEntries(summary.map((s) => [s.key, interval(s.key)]));
  const notes = summary.filter((s) => s.recipe.interpretation.kind !== "ready");
  const name = draft.name.trim();
  const sensorName = (s: (typeof summary)[number]) => `${shortName(s.recipe)}${s.copies > 1 ? ` ${s.ordinal}` : ""}`;
  const tiles = summary.flatMap((s) => s.answers.map((m) => ({ key: `${s.key}:${m}`, m, instance: s.key, source: sensorName(s) })));
  const review = draft.review;
  const expert = !!review?.planWired;
  const camEvidence = draft.intent === "camera" ? cameraEvidence(state, draft.nodeId) : null;

  const submit = () => {
    if (state.connectivity !== "connected" || submitting.current || !draft.nodeId || !content || !mayStart) return; // one click, one submission
    submitting.current = true;
    setBusy(true);
    const requestKey = newRequestKey(draft);
    // The physical request and the reviewed plan's fingerprint: the hub recomputes and compares.
    const result = hub.submitConfig({ ...content, requestKey }, draft);
    if (result.status === 201) {
      setDraft({ ...draft, localOutcome: null, submission: associate(prior, requestKey, result) });
      go(`#/setup/apply?op=${result.attempt.commandId}`);
    } else if (result.status === 409 && result.error === "config_pending") {
      // The running attempt is this draft's now: Review follows it, and the
      // hub's record of it tells whether it applies this configuration.
      setDraft({ ...draft, localOutcome: null, submission: associate(prior, requestKey, result) });
      go(`#/setup/apply?op=${result.active.commandId}&resumed=1`);
    } else if (result.status === 409 && result.error === "wiring_plan_changed") {
      // The hub's current plan, for the hub's current input: the old review no longer applies.
      const after = hub.get();
      setDraft({
        ...draft,
        localOutcome: { kind: "plan_changed" },
        changedFrom: sensors?.plan ?? null,
        boardChecked: draft.edit ? false : draft.boardChecked,
        plan: result.plan && result.fixture ? { kind: "plan", plan: result.plan, fixture: result.fixture, input: planInput(draft, after) ?? "" } : null,
        review: null,
      });
      go("#/setup/apply?outcome=local");
    } else if (result.status === 422) {
      setDraft({ ...draft, localOutcome: { kind: "failed_before_command", message: result.message } });
      go("#/setup/apply?outcome=local");
    } else if (result.status === "network_error") {
      // Unknown: remember the request, reconcile it; never send it again by itself.
      setDraft({ ...draft, localOutcome: null, submission: associate(prior, requestKey, result) });
      go(`#/setup/apply?reconcile=${draft.nodeId}&req=${requestKey}`);
    }
    submitting.current = false;
    setBusy(false);
  };

  return (
    <div className="ref-workspace ref-wizard ref-rv">
      <Steps draft={draft} current="review" />
      <div className="ref-hero" data-tone="neutral">
        <span className="ref-hero__art" aria-hidden="true"><SchematicArt art={board.profile?.camera ? "node_camera" : boardArt(board.profileId)} decorative /></span>
      </div>
      {draft.edit ? <Title lead={`Review your changes for ${name}.`}>Ready for a change.</Title>
        : <Title lead={`${name} is almost ready.`}>Ready to grow.</Title>}
      <p className="ref-rv__board">{board.profile?.name ?? "Your board"}</p>

      <section className="ref-rv__section" aria-label="Place">
        <Place icon={<Sprout />} label="Garden" edit={draft.edit ? undefined : "#/setup/meet"}>{place}</Place>
        {system && <Place icon={<Layers />} label="System" edit={draft.edit ? undefined : "#/setup/meet"}>{system.name}</Place>}
      </section>

      {draft.edit && sensors && <HardwareChanges before={state.installation.nodes[draft.edit.nodeId].revision!.wiring_plan} after={sensors.plan} />}
      {sensors && (
        <>
          <section className="ref-rv__section" aria-labelledby="rv-measure">
            <div className="ref-rv__head">
              <h2 id="rv-measure" className="ref-rv__title">Your measurements</h2>
              <a className="ref-link" href="#/setup/measure" aria-label="Change measurements">Change</a>
            </div>
            <p className="ref-rv__sub">{tiles.length} {tiles.length === 1 ? "measurement" : "measurements"} from {summary.length} {summary.length === 1 ? "sensor" : "sensors"}</p>
            <ul className="ref-rv-tiles">
              {tiles.map((t) => (
                <li key={t.key} className="ref-rv-tile" data-instance={t.instance}>
                  <span className="ref-rv-tile__icon" aria-hidden="true"><MeasurementIcon id={t.m} /></span>
                  <strong className="ref-rv-tile__label">{catalogMeasurement(t.m).label}</strong>
                  <span className="ref-rv-tile__source">{t.source}</span>
                </li>
              ))}
            </ul>
            {resolution.selected.filter((m) => resolution.choices[m]?.status === "declined").map((m) => <p key={m} className="ngds-helper">{catalogMeasurement(m).label}: left out</p>)}
            {summary.filter((s) => s.also.length > 0).map((s) => <p key={s.key} className="ngds-helper">The {sensorName(s)} also reports {s.also.map((a) => lowerFirst(catalogMeasurement(a).label)).join(", ")}.</p>)}
            {!draft.edit && notes.map((s) => (
              <p key={`after-${s.key}`} className="ngds-helper">After setup: {s.recipe.interpretation.kind === "calibration" ? "calibrate" : "set the range of"} the {sensorName(s)} on its Node page. Until then its readings stay marked as uncalibrated. This doesn't block setup.</p>
            ))}
          </section>

          <section className="ref-rv__section" aria-labelledby="rv-wiring">
            <div className="ref-rv-row" data-wiring={expert ? "full_plan" : "guided"}>
              <span className="ref-rv-row__icon ref-rv-row__icon--ok" aria-hidden="true"><CircleCheck /></span>
              <div className="ref-rv-row__text">
                <strong id="rv-wiring" className="ref-rv-row__value">Wiring completed</strong>
                <span className="ref-rv-row__label">{expert ? "Wired from the full plan · " : ""}Checked by you · Node communicating again</span>
              </div>
              <a className="ref-link ref-rv-row__edit" href="#/setup/wiring" aria-label="Review wiring">Review</a>
            </div>
          </section>

          <section className="ref-rv__section" aria-labelledby="rv-freq">
            <h2 id="rv-freq" className="ref-rv__title">Reading frequency</h2>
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

      {draft.intent === "camera" && (
        <>
          <section className="ref-rv__section" aria-labelledby="rv-camera">
            <div className="ref-rv__head">
              <h2 id="rv-camera" className="ref-rv__title">Your camera</h2>
              <a className="ref-link" href="#/setup/camera" aria-label="Change camera">Change</a>
            </div>
            <CameraTiles camera={draft.camera} />
          </section>

          <section className="ref-rv__section" aria-labelledby="rv-capture">
            <h2 id="rv-capture" className="ref-rv__title">Capture frequency</h2>
            <div className="ref-freq">
              <CaptureFrequency seconds={draft.camera.snapshot_interval} />
              <details className="ref-freq__adjust">
                <summary>Adjust camera settings <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
                <CameraSettingsFields draft={draft} setDraft={setDraft} />
              </details>
            </div>
          </section>
        </>
      )}

      <Disclosure summary="Technical details">
        <dl className="ref-review">
          <Fact label="Node">{name} · <span className="ref-mono">{draft.nodeId}</span> · {board.profile?.name} ({board.source === "manual" ? "confirmed by a person" : "reported by the node"})</Fact>
          <Fact label="Place">{place}{system ? ` · ${system.name}` : ""}</Fact>
          {camEvidence && (
            <Fact label="Camera">
              {camEvidence.kind === "ready" ? `Reported started by the node${camEvidence.sensor ? ` (${camEvidence.sensor})` : ""}` : camEvidence.kind === "failed" ? `Reported failed by the node: ${camEvidence.headline} (${camEvidence.code})` : "Not reported by the node yet"}. Setup configures the camera; whether it runs and the first stored snapshot are separate facts.
            </Fact>
          )}
          {sensors && (
            <Fact label="Wiring">
              {expert
                ? "The complete plan marked as wired by you from Full plan (no individual steps were marked)"
                : `${wiringTasks(sensors.plan).length} connection steps marked done by you`}
              , then the final check, finished by you. After you restored power, the node announced itself again with the same Node ID. <span className="ngds-helper">Plan {sensors.plan.plan_fingerprint.slice(0, 12)}…</span>
            </Fact>
          )}
        </dl>
        <h3 className="ref-help__title">What will be sent</h3>
        <SentConfig plan={sensors?.plan ?? null} draft={draft} interval={interval} />
      </Disclosure>

      {draft.localOutcome?.kind === "failed_before_command" && <StateNotice kind="error" title="Your hub refused the last attempt">{draft.localOutcome.message}</StateNotice>}
      {gate.kind === "reconcile" && prior && (
        <StateNotice kind="info" title="Your last request's answer was lost" live={false}>
          Your hub may have started this setup. Check with it before anything is sent again.{" "}
          <a className="ref-link" href={`#/setup/apply?reconcile=${draft.nodeId}&req=${prior.key}`}>Check with your hub</a>
        </StateNotice>
      )}
      {(gate.kind === "done" || gate.kind === "in_progress") && prior?.commandId && (
        <StateNotice kind="info" title="This setup was already sent" live={false}>
          Your hub has it, so it won't be sent twice.{" "}
          {gate.kind === "in_progress" && gate.edited && "You changed settings since; you can send them once this one has finished. "}
          <a className="ref-link" href={`#/setup/apply?op=${prior.commandId}`}>{priorView?.kind === "succeeded" ? "See the result" : "See how it's going"}</a>
        </StateNotice>
      )}
      {gate.kind === "again" && gate.edited && prior?.commandId && (
        <StateNotice kind="info" title="You changed this setup" live={false}>
          {appliedCopy(applied)}{" "}
          <a className="ref-link" href={`#/setup/apply?op=${prior.commandId}`}>See that result</a>
        </StateNotice>
      )}
      {unchanged && <StateNotice kind="info" title="No new device settings">
        The hub already has these device settings. It cannot save a different wiring plan by itself.
        No new revision or command will be created.
      </StateNotice>}
      {mayStart && (
        <div className="ref-wizard__next ref-wizard__next--block">
          {state.connectivity !== "connected" && <StateNotice kind="info" title="Changes not sent">Reconnect, then submit when you’re ready. Previously saved changes stay on the hub.</StateNotice>}
          <Button variant="primary" block disabled={state.connectivity !== "connected"} loading={busy} loadingLabel={draft.edit ? "Applying changes…" : "Starting setup…"} onClick={submit}>{draft.edit ? "Apply changes" : gate.kind === "again" ? (gate.edited ? "Apply these changes" : "Set up again with these settings") : "Set up my node"}</Button>
          {gate.kind === "again" && <p className="ngds-helper">Sends a new configuration{gate.edited ? " with your changes" : ""}. The earlier attempt stays in its history.</p>}
        </div>
      )}
    </div>
  );
}

function HardwareChanges({ before, after }: { before: WiringPlan; after: WiringPlan }) {
  const difference = (a: WiringPlan, b: WiringPlan) => a.devices.filter(d =>
    !b.devices.some(x => x.instance_key === d.instance_key && x.recipe_id === d.recipe_id));
  const describe = (devices: WiringPlan["devices"]) => devices.map(d => {
    const number = d.instance_key.split("#")[1];
    return d.display_name + (number ? " · " + number : "");
  }).join(", ");
  const added = difference(after, before);
  const removed = difference(before, after);
  return <section className="ref-rv__section" aria-label="Hardware changes">
    <h2 className="ref-rv__title">Hardware changes</h2>
    {added.length > 0 && <p><strong>Add</strong> · {describe(added)}</p>}
    {removed.length > 0 && <p><strong>Remove</strong> · {describe(removed)}</p>}
    <p className="ngds-helper">Your node keeps its history. Check calibration and scaling for any replacement before relying on its readings.</p>
  </section>;
}

function SentConfig({ plan, draft, interval }: { plan: WiringPlan | null; draft: Draft; interval: (key: string) => number }) {
  return (
    <div className="ref-stack-tight">
      {draft.edit ? <p className="ngds-helper">One configuration for {draft.nodeId}. Name and placement stay unchanged.</p> :
        <p className="ngds-helper">Name, Garden and System are saved first. Then one configuration revision goes to node {draft.nodeId}:</p>}
      {plan ? (
        <table className="ref-table">
          <thead><tr><th scope="col">Device</th><th scope="col">Type</th><th scope="col">Pin</th><th scope="col">Interval</th></tr></thead>
          <tbody>
            {plan.devices.map((d) => {
              const cfg = plan.config_devices[d.device_id];
              return (
                <tr key={d.device_id}>
                  <td>{deviceName(plan, d)} <span className="ref-mono ngds-helper">{d.device_id}</span></td>
                  <td className="ref-mono">{cfg?.type}</td>
                  <td className="ref-mono">{cfg?.pin ?? "bus"}</td>
                  <td>{interval(d.instance_key)} s</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : <p>No sensors.</p>}
      {draft.intent === "camera" && <pre className="ref-pre">{JSON.stringify({ camera: draft.camera }, null, 2)}</pre>}
    </div>
  );
}
