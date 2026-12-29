/**
 * Unified Living Apply and completion (UX W09C.12–15, DS-M02).
 *
 * The URL carries only an operation identity (`op`), re-read from the
 * hub; never a draft. Every view is derived from hub truth about that
 * one attempt (../model/apply.ts). No percentage, ETA or minimum dwell:
 * a confirmed result shows as soon as it is read. Leaving does not cancel.
 * An ambiguous submission is reconciled with the hub before anything is
 * sent again, and an unknown outcome stays unknown: the hub is asked for
 * the attempt with this request's key among ALL its persisted attempts,
 * active and finished. "No active attempt" proves nothing; only a hub
 * that answered and holds no attempt for the request does.
 *
 * Completion (owner revision P3-OE5): confirmed success is a centred
 * moment, not a receipt: the board, a green aura and a small check,
 * "You did it.", the node and its place, the first-data line and two
 * stacked actions. Every fact stays under Technical details. The aura and
 * check mean the configuration was confirmed; they say nothing about
 * plants, wiring or readings. Seen live from working or retrying, the
 * blue operation aura hands over to green; first seen on arrival, the
 * check appears once; reopened in this page after it was shown, the
 * settled state renders without replaying anything.
 *
 * Camera Completion (owner revision P3-OE6): the same moment with the
 * camera board and an optional "Find the perfect view" entry into the
 * positioning workspace (screens/CameraView.tsx). It is not a wizard
 * step. Its copy and the first-snapshot line follow the camera's runtime
 * state, not the configuration's success: a failed, unreachable or
 * unreported camera is said as such, and nothing promises a preview.
 *
 * Living Apply and recovery (owner revision P3-OE7): every state uses the
 * completion composition, as one component that stays mounted across
 * state changes, so the board keeps its size and place: working and
 * automatic retry (blue breathing aura), an unknown outcome (neutral,
 * steady), the states that need the person (restrained amber) and
 * replacement history (quiet). Copy, status, guidance and the one allowed
 * action come from ../model/living.ts; the views and recovery rules are
 * unchanged. No percentage, ETA or artificial progress.
 *
 * The composition itself is the shared OperationStage
 * (../../shared/OperationStage.tsx, P4 decision D-3), extracted unchanged
 * so the P4.2 Living Update renders the same presentation. Only the
 * presentation is shared; this screen keeps its own setup semantics.
 */
import { gardenLabel } from "../model/gardenLabel";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronRight, Scan } from "lucide-react";
import { Button, ButtonLink, StateNotice } from "../../../src/design-system";
import type { Location } from "../../daily/router";
import type { OperationRead } from "../fixtures/apply";
import { NEXT_EVENT } from "../params";
import { hub, readOperationIn, type HubState } from "../hub";
import { applyView, technicalPhase, type ApplyView } from "../model/apply";
import { livingPresentation, type LivingAction } from "../model/living";
import { OperationStage, type OperationEntry } from "../../shared/OperationStage";
import { boardArt } from "../model/boards";
import { cameraNow, previewEntryCopy, snapshotExpectation } from "../model/camera";
import { completionReadings, evidenceOf } from "../model/firstData";
import { BOARD_PROFILES, type BoardProfileId } from "../fixtures/discovery";
import { newDraft, PACE_MS, type Draft } from "../session";
import { configurationHref } from "../model/edit";
import { Steps, Title } from "./common";
import { go, replace } from "../nav";

/** Operations whose completion this page has already shown (per fixture hub): reopening one settles without a replay. */
const shownComplete = new Set<string>();
const shownKey = (op: string) => `${hub.epoch()}:${op}`;
/** How the completion first appears in this mount. */
type CompletionEntry = OperationEntry;

/** What this browser has read per operation; marked stale after a reload. */
export type ApplyCache = Record<string, { read: OperationRead; stale: boolean }>;

export function ApplyScreen({
  state,
  draft,
  setDraft,
  location,
  cache,
  onCache,
  pace,
  onHandoff,
  onReconciled,
}: {
  state: HubState;
  draft: Draft;
  setDraft: (d: Draft) => void;
  location: Location;
  cache: ApplyCache;
  onCache: (op: string, read: OperationRead) => void;
  pace: "auto" | "step";
  onHandoff: (nodeId: string) => void;
  /** The draft's submission `key` resolved to an attempt, or to none at all. */
  onReconciled: (key: string, commandId: string | null) => void;
}) {
  const { op, reconcile, outcome, req } = location.params;
  const [reconciled, setReconciled] = useState<"pending" | "none">("pending");

  // Ambiguous submission: ask the hub for THIS request among all its attempts before anything else.
  useEffect(() => {
    if (!reconcile || !req) return;
    let answered = false;
    const ask = () => {
      if (answered) return;
      const answer = hub.reconcileSubmission(reconcile, req);
      if (answer.reach === "unreachable") return; // still unknown; ask again on the hub's next answer
      answered = true;
      onReconciled(req, answer.attempt?.commandId ?? null);
      if (answer.attempt) replace(`#/setup/apply?op=${answer.attempt.commandId}&reconciled=1`);
      else setReconciled("none");
    };
    // The hub answers on its own pace: a timer in auto mode, the next step otherwise.
    const t = pace === "auto" ? setInterval(ask, PACE_MS) : undefined;
    window.addEventListener(NEXT_EVENT, ask);
    return () => {
      if (t) clearInterval(t);
      window.removeEventListener(NEXT_EVENT, ask);
    };
  }, [reconcile, req, pace, onReconciled]);

  const operation = op ? state.operations[op] : undefined;
  const attempt = operation?.attempt ?? null;
  const live = op ? readOperationIn(state, op) : null;

  // After a (simulated) reload the cached read is shown as stale until a fresh one arrives.
  const cached = op ? cache[op] : undefined;
  const [fresh, setFresh] = useState(!cached?.stale);
  useEffect(() => {
    if (fresh) return;
    const go = () => setFresh(true);
    const t = pace === "auto" ? setTimeout(go, PACE_MS) : undefined;
    window.addEventListener(NEXT_EVENT, go);
    return () => { if (t) clearTimeout(t); window.removeEventListener(NEXT_EVENT, go); };
  }, [fresh, pace]);
  const read = fresh ? live : cached?.read ?? null;
  const liveKey = live ? JSON.stringify(live) : "";
  useEffect(() => {
    if (op && fresh && live && live.reach === "ok") onCache(op, live);
    // Keyed by content: the read object is rebuilt on every hub change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [op, fresh, liveKey, onCache]);
  const lastKnown = op ? cache[op]?.read : undefined;

  const view: ApplyView = reconcile
    ? (reconciled === "none" ? { kind: "failed_before_command", message: "Your hub answered and holds no attempt for this request, active or finished: it never arrived. Nothing was set up; you can start it again from Review." } : applyView({ attempt: null, read: null, local: { kind: "ambiguous_submission" } }))
    : outcome === "local" && draft.localOutcome
      ? applyView({ attempt: null, read: null, local: draft.localOutcome })
      : applyView({ attempt, read, stale: !fresh });

  const nodeId = attempt?.nodeId ?? reconcile ?? draft.nodeId ?? "";
  const node = state.installation.nodes[nodeId];
  const edit = operation?.submission.edit ?? (reconcile
    ? Object.values(state.operations).find(x => x.submission.requestKey === req && x.attempt.nodeId === reconcile)?.submission.edit
    : outcome === "local" ? draft.edit : undefined);
  const garden = state.installation.gardens.find((g) => g.id === node?.gardenId) ?? state.installation.gardens.find((g) => g.id === draft.gardenId);
  const place = garden && gardenLabel(garden, state.installation.gardens);
  const system = state.installation.systems.find((s) => s.id === node?.systemId);
  const camera = !!node?.applied?.camera || (view.kind !== "succeeded" && draft.intent === "camera");
  const present = livingPresentation(view, { nodeName: node?.name ?? (draft.name || "your node"), gardenName: place ?? "your garden", neverArrived: !!reconcile && reconciled === "none", camera, sensors: !!attempt && !!state.operations[attempt.commandId]?.submission.sensors });
  const titleRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => { titleRef.current?.focus({ preventScroll: true }); }, [view.kind]);

  // How success enters: handed over from a live operation, first seen here, or already shown.
  const [entry, setEntry] = useState<CompletionEntry | null>(() => (view.kind !== "succeeded" ? null : op && shownComplete.has(shownKey(op)) ? "settled" : "reveal"));
  const [prevKind, setPrevKind] = useState(view.kind);
  if (prevKind !== view.kind) {
    setPrevKind(view.kind);
    if (view.kind === "succeeded" && entry === null) setEntry(prevKind === "working" || prevKind === "retrying" ? "transition" : op && shownComplete.has(shownKey(op)) ? "settled" : "reveal");
  }
  useEffect(() => { if (view.kind === "succeeded" && op) shownComplete.add(shownKey(op)); }, [view.kind, op]);

  if ((op && !operation) || (outcome === "local" && !draft.localOutcome)) {
    return (
      <div className="ref-workspace ref-narrow">
        <Title>This setup isn't known here</Title>
        <StateNotice kind="info" title="Nothing to resume" live={false}>
          Your hub has no setup with this identity. In this reference a real browser reload restarts the fixture hub as well; use “Simulate reload” in the reference band to keep the hub running.
        </StateNotice>
        <ButtonLink variant="primary" href="#/">Go home</ButtonLink>
      </div>
    );
  }

  const technical = (
    <>
      <dl className="ref-dl">
        {view.kind === "succeeded" && node && (
          <>
            <dt>Node identity</dt><dd>{node.name} · <span className="ref-mono">{node.nodeId}</span></dd>
            <dt>Place</dt><dd>{place}{system ? ` · ${system.name}` : ""}</dd>
            <dt>Confirmed</dt><dd>{view.confirmation === "traffic_observed" ? "By the configuration your node reported running (its acknowledgement didn't arrive)" : "By your node's acknowledgement"}</dd>
          </>
        )}
        <dt>Phase</dt><dd>{technicalPhase(view)}</dd>
        {view.kind === "unknown" && lastKnown && <><dt>Last known (historical)</dt><dd data-historical>{technicalPhase(applyView({ attempt, read: lastKnown }))}: what this browser saw earlier, not the current state</dd></>}
        <dt>Command</dt><dd className="ref-mono">{attempt?.commandId ?? "none"}</dd>
        <dt>Config revision</dt><dd>{attempt?.configVersion ?? "none"}</dd>
        <dt>Registration generation</dt><dd>{attempt?.generation ?? "—"}</dd>
        {read?.reach === "ok" && read.command && (
          <>
            <dt>{fresh ? "Delivery" : "Delivery (historical)"}</dt><dd>{read.command.delivery_status} · attempts {read.command.delivery_attempts}{read.command.failure_reason ? ` · ${read.command.failure_reason}` : ""}</dd>
            <dt>{fresh ? "Acknowledgement" : "Acknowledgement (historical)"}</dt><dd>{read.command.ack_status ?? "none"}{read.command.ack_reason ? ` (${read.command.ack_reason})` : ""}</dd>
          </>
        )}
        {read?.reach === "ok" && (
          <>
            <dt>{fresh ? "Config state" : "Config state (historical)"}</dt><dd>desired v{read.config.desired_version} · applied v{read.config.applied_version ?? "–"} · {read.config.sync_status}{read.config.confirmation_source ? ` · ${read.config.confirmation_source}` : ""}</dd>
            <dt>Node</dt><dd>{read.node.provisioning_state} · generation {read.node.registration_generation}</dd>
          </>
        )}
        <dt>Wiring plan</dt><dd className="ref-mono">{attempt?.fingerprint ? `${attempt.fingerprint.slice(0, 12)}…` : "none"}</dd>
        {view.kind === "failed_before_command" && <><dt>Refusal</dt><dd>{view.message}</dd></>}
        {view.kind === "rejected" && <><dt>Node's reason</dt><dd className="ref-mono">{view.reason ?? "not given"}</dd></>}
      </dl>
      <p className="ngds-helper">Your hub retries delivery itself (30 s acknowledgement deadline, then 5, 15, 30, 60 and 300 s apart, for up to 7 days). These are backend limits, not a promise of how long this takes.</p>
    </>
  );
  const sensors = (node?.applied?.sensors ?? 0) > 0 || draft.intent === "sensors";
  const actions = actionsFor(present.primary, present.secondary, {
    goGarden: () => {
      if (!node || !garden) return;
      onHandoff(node.nodeId);
      go(`#/gardens/${garden.id}${sensors && node.channels.length ? "?tab=measurements" : ""}`);
    },
    another: () => {
      setDraft(newDraft({ gardenId: garden?.id }));
      go(`#/start${garden ? `?garden=${garden.id}` : ""}`);
    },
    review: () => { go(draft.nodeId ? "#/setup/review" : "#/start"); },
    wiring: () => { go("#/setup/wiring"); },
    rediscover: () => { setDraft({ ...newDraft(draft.origin), path: "running" }); go("#/setup/discover"); },
  }, { canWiring: !!draft.nodeId && draft.nodeId === nodeId });

  const profile = node?.boardProfileId && node.boardProfileId in BOARD_PROFILES ? BOARD_PROFILES[node.boardProfileId as BoardProfileId] : null;
  const art = profile?.camera || camera ? "node_camera" : boardArt(node?.boardProfileId ?? (draft.nodeId ? state.discovered[draft.nodeId]?.board.profileId : null));
  let readings: { text: string; kind: string } | null = null;
  let extra: ReactNode = null;
  if (view.kind === "succeeded") {
    const evidence = node ? evidenceOf(node, state.connectivity === "connected") : null;
    // A camera node (P3-OE6): setup success is not camera readiness; both are said as they are.
    const now = node?.applied?.camera ? cameraNow(state, node?.nodeId) : null;
    readings = now && evidence ? snapshotExpectation(now, evidence.snapshots) : evidence ? completionReadings(evidence) : null;
    extra = now && op ? (
      <a className="ref-done__view" href={`#/setup/view?op=${op}`} data-camera={now.kind}>
        <span className="ref-done__viewicon" aria-hidden="true"><Scan /></span>
        <span className="ref-done__viewtext">
          <strong>Find the perfect view</strong>
          <span>{previewEntryCopy(now)}</span>
        </span>
        <ChevronRight aria-hidden="true" className="ref-done__viewchev" />
      </a>
    ) : null;
  }
  if (edit) {
    const target = configurationHref(edit.nodeId);
    const success = view.kind === "succeeded";
    const changed = view.kind === "plan_changed";
    const active = view.kind === "working" || view.kind === "retrying";
    const headline = success ? "Changes applied." : changed ? "Your wiring plan changed." :
      view.kind === "working" ? "Applying your changes." : view.kind === "unknown" ? "Checking the outcome." :
      view.kind === "rejected" ? "The node rejected these changes." : view.kind === "expired" ? "The request expired." :
      view.kind === "superseded" ? "A newer revision took its place." : view.kind === "generation_changed" ? "Registration changed." :
      view.kind === "failed_before_command" ? "Changes not sent." : present.headline;
    const lead = success ? `Your node confirmed revision ${attempt?.configVersion}.` :
      changed ? "No revision or command was created. Check the board and review all connections again." :
      active ? "Waiting for your node to confirm the requested configuration." :
      view.kind === "failed_before_command" ? view.message :
      view.kind === "unknown" ? "Your hub cannot confirm this request yet. Nothing will be sent again." :
      "Check the current configuration before making further changes.";
    return <>
      <div className="ref-workspace ref-editsteps"><Steps current="apply" draft={{ ...draft, edit }} /></div>
      <OperationStage view={view.kind} tone={present.tone} symbol={present.symbol}
        entry={success ? entry ?? "settled" : null} art={art} titleRef={titleRef}
        headline={headline} lead={lead} nodeName={node?.name ?? nodeId}
        gardenName={place ?? null} systemName={system?.name ?? null}
        status={success ? "Changes confirmed" : active ? "Applying changes" : view.kind === "rejected" ? "Rejected" :
          view.kind === "superseded" ? "Superseded" : present.status}
        readings={view.kind === "rejected" ? present.guidance : null}
        actions={<div className="ref-done__actions">
          {changed && draft.changedFrom && <Button variant="primary" block onClick={() => go("#/setup/wiring")}>Review the updated wiring</Button>}
          <ButtonLink variant={success ? "primary" : "secondary"} className="ngds-button--block" href={target}>Back to Configuration</ButtonLink>
        </div>}
        notes={<>
          {active && present.leaveSafe && <p className="ngds-helper">Your hub will keep working if you leave.</p>}
          {!success && <p className="ngds-helper">Applied values describe the last confirmed configuration. Check the physical wiring before use.</p>}
          {location.params.resumed && <p className="ngds-helper">Following the command already in progress.</p>}
          {location.params.reconciled && <p className="ngds-helper">Your hub found the original request. Nothing was sent twice.</p>}
        </>}
        technical={technical} />
    </>;
  }
  const terminalOther = !["succeeded", "working", "retrying", "unknown"].includes(view.kind) && !(view.kind === "failed_before_command" && reconcile);
  return (
    <OperationStage
      view={view.kind}
      tone={present.tone}
      symbol={present.symbol}
      entry={view.kind === "succeeded" ? entry ?? "settled" : null}
      art={art}
      titleRef={titleRef}
      headline={present.headline}
      lead={present.lead}
      nodeName={node?.name ?? (draft.name || "Your node")}
      gardenName={place ?? null}
      systemName={system?.name ?? null}
      status={present.status}
      readings={readings?.text ?? present.guidance}
      readingsKind={readings?.kind ?? (present.guidance ? "guidance" : undefined)}
      extra={extra}
      actions={actions}
      notes={(
        <>
          {view.kind === "plan_changed" && draft.changedFrom && <p className="ngds-helper">Your hub now knows this board as the ESP32 DevKit 38-pin, so the connections differ.</p>}
          {present.leaveSafe && <p className="ngds-helper ref-done__leave">You can <a className="ref-link" href="#/">leave this page</a>; your hub keeps going.</p>}
          {terminalOther && <p className="ngds-helper">Name and place were saved when you pressed Set up my node. They stay saved; nothing was rolled back.</p>}
          {location.params.resumed && <p className="ngds-helper">A setup for this node was already running, so this page {view.kind === "succeeded" ? "followed" : "follows"} it instead of starting a second one.</p>}
          {location.params.reconciled && <p className="ngds-helper">The earlier answer was lost, but your hub had started this setup. Nothing was sent twice.</p>}
        </>
      )}
      technical={technical}
    />
  );
}

/** The action the recovery rules allow for this view (../model/living.ts), and a second only where necessary. */
function actionsFor(primary: LivingAction, secondary: "wiring" | null, go: { goGarden: () => void; another: () => void; review: () => void; wiring: () => void; rediscover: () => void }, opts: { canWiring: boolean }) {
  const second = secondary === "wiring" && opts.canWiring ? <Button variant="secondary" block onClick={go.wiring}>Check the wiring</Button> : null;
  switch (primary) {
    case "garden":
      return (
        <div className="ref-done__actions">
          <Button variant="primary" block onClick={go.goGarden}>Go to my garden</Button>
          <Button variant="secondary" block onClick={go.another}>Set up another node</Button>
        </div>
      );
    case "review":
      return <div className="ref-done__actions"><Button variant="primary" block onClick={go.review}>Review settings</Button>{second}</div>;
    case "review_again":
      return <div className="ref-done__actions"><Button variant="primary" block onClick={go.review}>Set up again</Button></div>;
    case "wiring_changed":
      return <div className="ref-done__actions"><Button variant="primary" block onClick={go.wiring}>Review the updated wiring</Button></div>;
    case "rediscover":
      return <div className="ref-done__actions"><Button variant="primary" block onClick={go.rediscover}>Find the node again</Button></div>;
    case "gardens":
      return <div className="ref-done__actions"><ButtonLink variant="primary" className="ngds-button--block" href="#/">See your gardens</ButtonLink></div>;
    case "home":
      return <div className="ref-done__actions"><ButtonLink variant="secondary" className="ngds-button--block" href="#/">Back to home</ButtonLink></div>;
    default:
      // Working, retrying, unknown: no competing manual retry while the hub works or the outcome is open.
      return null;
  }
}
