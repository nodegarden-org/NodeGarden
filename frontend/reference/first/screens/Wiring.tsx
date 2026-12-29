/**
 * Guided Wiring (UX W09C.07–10, DS-L04; owner redesign P3-OE4): an
 * interactive building instruction over the Hub's authoritative plan.
 * Two presentations of the SAME plan: Guided wiring (Prepare, Orient,
 * Connect, Check, Power up) and Full plan (every connection at once, the
 * expert path). Nothing here plans: labels, nets, parts and "leave free"
 * come from the plan, read through `terminalView` and the wiring model.
 *
 * Semantic Wiring: lines end at printed labels, never at a guessed pin
 * position (no board geometry is qualified). Wire colours are a hint,
 * never an identity. "Connected" means the person says so; NodeGarden
 * can't see wires and never claims to have checked one. Review evidence
 * belongs to this exact plan fingerprint and node: the final check is one
 * deliberate attestation of the concrete items shown, and after power is
 * restored only a FRESH announcement of the node counts. No restart is
 * claimed, and communicating again isn't proof every wire is right.
 *
 * Chip-identified sensors (P3-OE4 §3.3): while a detected sensor still
 * waits for its breakout checks, the page is preparation only. No plan is
 * requested or shown until those checks are confirmed here.
 */
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Cable, Check as CheckIcon, ChevronLeft, CircleCheck, CircleSlash, Merge, Minus, Plus, ScanSearch, Unplug, Zap } from "lucide-react";
import type { PlannedDevice, WiringPlan } from "../../../src/api/wiringPlan";
import { Button, Checkbox, Disclosure, SchematicArt, StateNotice, Tabs, type ArtKind } from "../../../src/design-system";
import { measurement as catalogMeasurement, recipe } from "../fixtures/catalog";
import { hub, type HubState } from "../hub";
import { boardOf, currentPlan, requestPlan, resolutionOf, wiringPreparation } from "../model/guard";
import { chipIdentified, preparationPending, shortName } from "../model/measure";
import { configurationHref, storedPlan } from "../model/edit";
import { boardArt } from "../model/boards";
import { confirmPresented, resolutionComplete } from "../model/resolve";
import {
  attestInspection,
  changedConnections,
  colourHint,
  connectionsComplete,
  deviceName,
  inspectionItems,
  markConnected,
  materials,
  measuresOf,
  orientationGroups,
  partPlacement,
  planBoardArt,
  powerNote,
  recipeArt,
  reopenConnection,
  requiredChecks,
  returnQualifies,
  reviewComplete,
  reviewFor,
  taskGroups,
  taskHeading,
  terminalView,
  wireFromPlan,
  wiringTasks,
  type InspectionKind,
  type Material,
  type WiringReview,
  type WiringTask,
} from "../model/wiring";
import type { Draft } from "../session";
import { PAGE_TITLE_ID, Steps, Title } from "./common";
import { go } from "../nav";
import { lowerFirst } from "../model/steps";

type Phase = "prepare" | "orient" | "connect" | "check" | "power";
const PHASES: ReadonlyArray<{ id: Phase; label: string }> = [
  { id: "prepare", label: "Prepare" },
  { id: "orient", label: "Orient" },
  { id: "connect", label: "Connect" },
  { id: "check", label: "Check" },
  { id: "power", label: "Power up" },
];

function phaseOf(review: WiringReview, plan: WiringPlan): Phase | "done" {
  if (!review.prepared) return "prepare";
  if (!review.oriented) return "orient";
  if (!connectionsComplete(review, plan)) return "connect";
  // The final check ends only with its explicit attestation.
  if (requiredChecks(plan).some((c) => !review.checks.includes(c.id)) || !review.checksConfirmed) return "check";
  if (!returnQualifies(review, review.returned)) return "power";
  return "done";
}

/** Measurements one device answers, as words (multi-output sensors stay one device). */
const answers = (d: PlannedDevice) => measuresOf(d).map((m) => lowerFirst(catalogMeasurement(m).label)).join(", ");

export function WiringScreen({ state, draft, setDraft }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void; pace: "auto" | "step" }) {
  // Optional material marks: organisational help only, never evidence (kept while this page is open).
  const [ready, setReady] = useState<readonly string[]>([]);
  const toggleReady = (id: string) => setReady((r) => (r.includes(id) ? r.filter((x) => x !== id) : [...r, id]));
  // The guard opens this page for the CURRENT plan, or for preparation only (../model/guard.ts).
  const planState = wiringPreparation(draft, state) ? null : currentPlan(draft, state);
  if (!planState) return <Preparation state={state} draft={draft} setDraft={setDraft} ready={ready} toggleReady={toggleReady} />;
  return <Workbench key={planState.plan.plan_fingerprint} plan={planState.plan} state={state} draft={draft} setDraft={setDraft} ready={ready} toggleReady={toggleReady} />;
}

/** Placeholder art in a fixed frame; sensors and parts are drawn small on the shared canvas, so they are scaled up (data-art). */
function Art({ art, className }: { art: ArtKind; className: string }) {
  return <span className={className} data-art={art} aria-hidden="true"><SchematicArt art={art} decorative /></span>;
}

/* ---------------- Progress ---------------- */

function Progress({ current, shown, onShow }: { current: Phase | "done"; shown: Phase; onShow: (p: Phase) => void }) {
  const at = current === "done" ? PHASES.length : PHASES.findIndex((p) => p.id === current);
  return (
    <ol className="ref-progress" aria-label="Wiring progress">
      {PHASES.map((p, i) => {
        const state = i < at ? "done" : i === at ? "current" : "upcoming";
        const reachable = i <= at;
        const label = (
          <>
            <span className="ref-progress__bar" aria-hidden="true" />
            <span className="ref-progress__label">{p.label}</span>
            <span className="ngds-sr-only">{state === "done" ? ", done" : state === "current" ? ", current" : ", not yet"}</span>
          </>
        );
        return (
          <li key={p.id} data-state={state} data-shown={p.id === shown || undefined}>
            {reachable
              ? <button type="button" aria-current={p.id === shown ? "step" : undefined} onClick={() => onShow(p.id)}>{label}</button>
              : <span aria-disabled="true">{label}</span>}
          </li>
        );
      })}
    </ol>
  );
}

/* ---------------- Materials ---------------- */

function MaterialGrid({ items, ready, toggle }: { items: readonly Material[]; ready: readonly string[]; toggle: (id: string) => void }) {
  const n = items.filter((m) => ready.includes(m.id)).length;
  return (
    <section className="ref-materials" aria-labelledby="materials-title">
      <div className="ref-materials__head">
        <h2 id="materials-title" className="ref-materials__title">Your hardware</h2>
        <p className="ref-materials__count" aria-live="polite">{n} of {items.length} ready</p>
      </div>
      <ul className="ref-materials__grid">
        {items.map((m) => {
          const on = ready.includes(m.id);
          return (
            <li key={m.id}>
              <button type="button" className="ref-material" data-material={m.kind} aria-pressed={on} onClick={() => toggle(m.id)}>
                <span className="ref-material__mark" aria-hidden="true">{on && <CheckIcon />}</span>
                <Art className="ref-material__art" art={m.art} />
                <strong className="ref-material__name">{m.quantity > 1 ? `${m.quantity} × ` : ""}{m.name}</strong>
                <span className="ref-material__detail">{m.detail}</span>
              </button>
            </li>
          );
        })}
      </ul>
      <p className="ref-materials__hint">Tap a part to mark it as ready.</p>
    </section>
  );
}

function PowerOff({ checked, onChange }: { checked: boolean; onChange: (on: boolean) => void }) {
  const id = useId();
  return (
    <section className="ref-poweroff" aria-labelledby={id}>
      <Unplug aria-hidden="true" className="ref-poweroff__icon" />
      <div className="ref-poweroff__text">
        <h2 id={id} className="ref-poweroff__title">Disconnect your node</h2>
        <p>Unplug USB and all other power sources before wiring.</p>
      </div>
      <div className="ref-poweroff__check">
        <Checkbox label="All power is disconnected." checked={checked} onChange={(e) => onChange(e.target.checked)} />
      </div>
    </section>
  );
}

/* ---------------- Preparation before the plan (chip-identified sensors) ---------------- */

function Preparation({ state, draft, setDraft, ready, toggleReady }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void; ready: readonly string[]; toggleReady: (id: string) => void }) {
  const board = boardOf(draft, state);
  const evidence = board.node?.discovered ?? { i2c: [], onewire: {} };
  const r = resolutionOf(draft, state);
  const pending = chipIdentified(r, evidence);
  // What is known before the plan: the board and each physical sensor. Parts and wires come with the plan.
  const used = new Set(r.selected.filter((m) => r.choices[m]?.status !== "declined").flatMap((m) => r.choices[m]?.instanceKeys ?? []));
  const byRecipe = new Map<string, number>();
  for (const i of r.instances) if (used.has(i.key)) byRecipe.set(i.recipeId, (byRecipe.get(i.recipeId) ?? 0) + 1);
  const items: Material[] = [
    { id: "board", kind: "board", art: boardArt(board.profileId), name: (board.profile?.name ?? "Your board").replace(/\s\d+-pin$/, ""), detail: board.profile?.name.match(/\d+-pin$/)?.[0] ?? "Your board", quantity: 1 },
    ...[...byRecipe].map(([rid, n]): Material => ({ id: `sensor:${rid}`, kind: "sensor", art: recipeArt(rid), name: shortName(recipe(rid)), detail: recipe(rid).beginner_label, quantity: n })),
  ];

  const confirm = (key: string) => {
    const c = pending.find((p) => p.key === key);
    if (!c) return;
    const resolution = confirmPresented(r, c.key, c.claim, c.checks.map((x) => x.id), evidence);
    let next: Draft = { ...draft, resolution, plan: null };
    if (preparationPending(resolution, evidence)) { setDraft(next); return; }
    // Every sensor is confirmed now: only then is the hub asked for the plan.
    if (!resolutionComplete(resolution).complete) { setDraft(next); go("#/setup/measure"); return; }
    const plan = requestPlan(next, state);
    next = { ...next, plan };
    setDraft(next);
    if (plan.kind !== "plan") go("#/setup/measure");
  };

  return (
    <div className="ref-workspace ref-wizard ref-wiring" data-preparation>
      <Steps draft={draft} current="wiring" />
      <Progress current="prepare" shown="prepare" onShow={() => {}} />
      <Title lead="Gather everything you need to connect your sensors.">Let's get ready.</Title>
      <MaterialGrid items={items} ready={ready} toggle={toggleReady} />
      {pending.map((c) => {
        const name = `${shortName(c.recipe)}${c.copies > 1 ? ` ${c.ordinal}` : ""}`;
        const id = `chip-${c.key.replace(/[^a-z0-9]/gi, "-")}`;
        return (
          <section key={c.key} className="ref-chipcheck" data-chipcheck={c.key} aria-labelledby={id}>
            <Art className="ref-chipcheck__art" art={recipeArt(c.recipe.recipe_id)} />
            <div className="ref-chipcheck__text">
              <h2 id={id} className="ref-chipcheck__title">Check your {name} board</h2>
              <p>Your node already recognised its chip. Check the board it sits on:</p>
            </div>
            <ul className="ref-chipcheck__rows">
              {c.checks.map((x) => (
                <li key={x.id} data-claim={x.kind}>
                  {x.kind === "supply" ? <Zap aria-hidden="true" /> : <Cable aria-hidden="true" />}
                  <span><strong>{x.title}</strong><span>{x.detail}</span></span>
                </li>
              ))}
            </ul>
            <Button variant="secondary" block onClick={() => confirm(c.key)}>My {shortName(c.recipe)} matches</Button>
            <a className="ref-link ref-chipcheck__other" href={`#/setup/measure?focus=${encodeURIComponent(c.key)}`}>Mine looks different</a>
          </section>
        );
      })}
      <p className="ref-wizard__aside ngds-helper">Your hub works out every connection once your sensors are checked. Nothing is wired before that.</p>
    </div>
  );
}

/** Inspection has no draft, wiring checklist, submission or hub writes. */
export function StoredWiring({ id, state }: { id: string; state: HubState }) {
  const [view, show] = useState("full");
  const node = state.installation.nodes[id];
  const plan = storedPlan(node);
  const report = state.discovered[id]?.board;
  const historical = state.connectivity !== "connected" || node?.boardProfileId !== plan?.board.board_profile_id ||
    report?.profileId !== plan?.board.board_profile_id || report?.source !== plan?.board.board_identity_source;
  const heading = useRef<HTMLAnchorElement>(null);
  useEffect(() => { heading.current?.focus(); }, [id]);
  return <div className="ref-workspace ref-wizard ref-wiring" data-stored-plan={plan?.plan_fingerprint ?? "unavailable"}>
    <a ref={heading} className="ref-link" href={configurationHref(id)}>← {node?.name ?? "Node"} · Configuration</a>
    {plan && node.revision ? <>
      <p className="ngds-helper" role="status">
        {historical ? "Historical plan" : "Stored plan"} · Applied revision {node.appliedVersion} · Hub planner {plan.planner_version}
        <br />{plan.board.display_name} · {plan.board.board_identity_source === "reported" ? "Reported by node" : "Confirmed manually"}.
        {" "}For reference only. This plan cannot verify physical wiring.
      </p>
      <Tabs label="Stored wiring" selectedId={view} onSelect={show} tabs={[
        { id: "full", label: "Full plan", content: <FullPlan plan={plan} /> },
        { id: "inspect", label: "Connections", content: <div className="ref-guided">
          <Connect plan={plan} onFullPlan={() => { show("full"); window.scrollTo({ top: 0 }); }} />
        </div> },
      ]} />
    </> : <StateNotice kind="info" title="Stored plan unavailable">There is no matching plan for this registration and applied revision.</StateNotice>}
  </div>;
}

/* ---------------- The workbench over the current plan ---------------- */

function Workbench({ plan, state, draft, setDraft, ready, toggleReady }: { plan: WiringPlan; state: HubState; draft: Draft; setDraft: (d: Draft) => void; ready: readonly string[]; toggleReady: (id: string) => void }) {
  const review = reviewFor(draft.review, plan, draft.nodeId);
  const setReview = (next: WiringReview) => setDraft({ ...draft, review: next, changedFrom: draft.changedFrom });
  const [view, setView] = useState("guided");
  const current = phaseOf(review, plan);
  const [shown, setShown] = useState<Phase | null>(null);
  const phase = shown ?? (current === "done" ? "power" : current);
  const changes = draft.changedFrom ? changedConnections(draft.changedFrom, plan) : [];
  const toFullPlan = () => { setView("full"); window.scrollTo({ top: 0 }); };

  return (
    <div className="ref-workspace ref-wizard ref-wiring">
      <Steps draft={draft} current="wiring" />
      {changes.length > 0 && (
        <StateNotice kind="partial" title="Your wiring plan changed">
          Your hub recalculated the plan, so your earlier review no longer applies. Changed connections: {changes.slice(0, 6).join("; ")}{changes.length > 6 ? ` and ${changes.length - 6} more` : ""}.
        </StateNotice>
      )}
      <Tabs
        label="Wiring views"
        selectedId={view}
        onSelect={setView}
        tabs={[
          {
            id: "guided",
            label: "Guided wiring",
            content: (
              <div className="ref-guided" data-phase={phase}>
                <Progress current={current} shown={phase} onShow={(p) => setShown(p === current ? null : p)} />
                {phase === "prepare" && <Prepare plan={plan} review={review} setReview={(r) => { setReview(r); setShown(null); }} ready={ready} toggleReady={toggleReady} />}
                {phase === "orient" && <Orient boardHref={draft.edit ? configurationHref(draft.edit.nodeId) : "#/setup/meet"} review={review} plan={plan} setReview={(r) => { setReview(r); setShown(null); }} />}
                {phase === "connect" && <Connect plan={plan} review={review} setReview={setReview} onFinished={() => setShown(null)} onFullPlan={toFullPlan} />}
                {phase === "check" && <FinalCheck plan={plan} review={review} setReview={setReview} onContinue={() => setShown(null)} onFullPlan={toFullPlan} />}
                {phase === "power" && <Power state={state} draft={draft} setDraft={setDraft} review={review} setReview={setReview} plan={plan} />}
              </div>
            ),
          },
          {
            id: "full",
            label: "Full plan",
            content: (
              <FullPlan
                plan={plan}
                review={review}
                onWired={(prepared) => { setReview(wireFromPlan({ ...review, prepared: review.prepared || prepared })); setShown(null); setView("guided"); window.scrollTo({ top: 0 }); }}
                onGuided={() => { setView("guided"); window.scrollTo({ top: 0 }); }}
              />
            ),
          },
        ]}
      />
    </div>
  );
}

function Prepare({ plan, review, setReview, ready, toggleReady }: { plan: WiringPlan; review: WiringReview; setReview: (r: WiringReview) => void; ready: readonly string[]; toggleReady: (id: string) => void }) {
  const [off, setOff] = useState(review.prepared);
  return (
    <>
      <Title key="prepare" lead="Gather everything you need to connect your sensors.">Let's get ready.</Title>
      <MaterialGrid items={materials(plan)} ready={ready} toggle={toggleReady} />
      <PowerOff checked={off} onChange={setOff} />
      <div className="ref-wizard__next ref-wizard__next--block">
        <Button variant="primary" block disabled={!off} onClick={() => setReview({ ...review, prepared: true })}>Everything's ready</Button>
      </div>
    </>
  );
}

/* ---------------- Orient: find your connections ---------------- */

function Orient({ plan, review, setReview, boardHref }: { boardHref: string; plan: WiringPlan; review: WiringReview; setReview: (r: WiringReview) => void }) {
  const groups = orientationGroups(plan);
  return (
    <>
      <Title key="orient" lead="Match these markings to your hardware.">Find your connections.</Title>
      <ul className="ref-ogroups">
        {groups.map((g) => {
          const device = plan.devices.find((d) => d.instance_key === g.id);
          return (
            <li key={g.id} className="ref-ogroup" data-group={g.id} data-device={device?.instance_key}>
              <Art className="ref-ogroup__art" art={g.art} />
              <div className="ref-ogroup__head">
                <h2 className="ref-ogroup__name">{g.name}</h2>
                <p className="ref-ogroup__caption">{g.caption}</p>
              </div>
              {device ? (
                <ul className="ref-oterms" aria-label={`Markings on the ${lowerFirst(g.name)}`}>
                  {device.resolved_terminals.map((t) => {
                    const v = terminalView(device, t);
                    const alt = [...v.printedAliases, ...v.otherNames];
                    return (
                      <li key={t.terminal} className="ref-oterm" data-optional={v.optional || undefined} data-free={t.target.kind === "not_connected" || undefined}>
                        <strong className="ref-oterm__label">{v.label}</strong>
                        {alt.length > 0 && <span className="ref-oterm__alt">or {alt.join(" · ")}</span>}
                        {v.supply && <span className="ref-oterm__tag" data-tag="supply">3.3 V</span>}
                        {t.target.kind === "module_local" && <span className="ref-oterm__tag">On the sensor board</span>}
                        {v.optional && <span className="ref-oterm__tag">Only on some modules</span>}
                        {t.target.kind === "not_connected" && <span className="ref-oterm__tag" data-tag="free">Leave free</span>}
                      </li>
                    );
                  })}
                </ul>
              ) : g.terminals.length > 0 ? (
                <ul className="ref-oterms" aria-label={`Markings on the ${g.name}`}>
                  {g.terminals.map((t) => (
                    <li key={t.label} className="ref-oterm">
                      <strong className="ref-oterm__label">{t.label}</strong>
                      {t.supply && <span className="ref-oterm__tag" data-tag="supply">{t.supply}</span>}
                    </li>
                  ))}
                </ul>
              ) : null}
              {g.notes.map((n) => <p key={n} className="ref-ogroup__note">{n}</p>)}
            </li>
          );
        })}
      </ul>
      <p className="ref-wizard__aside ngds-helper">Match each marking by its name, not by where it sits.</p>
      <div className="ref-wizard__next ref-wizard__next--block">
        <Button variant="primary" block onClick={() => setReview({ ...review, oriented: true })}>I've found the connections</Button>
        <p className="ngds-helper">Missing a marking? Don't guess or use the nearest pin: go back and check <a className="ref-link ref-link--inline" href={boardHref}>your board</a> or <a className="ref-link ref-link--inline" href="#/setup/measure">your sensors</a>.</p>
      </div>
    </>
  );
}

/* ---------------- Connect: the Living Plan, one connection at a time ---------------- */

type RowRole = "power" | "ground" | "signal" | "part";
type Row = { left: string; leftShared: boolean; right: string; rightShared: boolean; role: RowRole };

function rowOf(task: WiringTask, plan: WiringPlan): Row {
  if (task.kind === "distribution") {
    const label = task.net.board_labels[0];
    return { left: label, leftShared: true, right: label, rightShared: false, role: task.net.kind === "power" ? "power" : "ground" };
  }
  if (task.kind === "part") {
    const part = (task.device.external_parts ?? []).find((p) => `${task.device.instance_key}:part:${p.part_id}` === task.id);
    const [a, b] = part?.endpoints ?? [];
    const left = a?.kind === "sensor_terminal" ? a.terminal : task.ends[0];
    const shared = b?.kind === "shared_net" && plan.shared_nets.some((n) => n.net_id === b.net_id && n.distribution_required);
    const label = b?.kind === "shared_net" ? b.board_labels[0] : task.ends[1];
    return { left, leftShared: false, right: label, rightShared: shared, role: "part" };
  }
  return { left: task.terminal.terminal, leftShared: false, right: task.boardLabel, rightShared: task.viaDistribution, role: task.role === "part" ? "part" : task.role };
}

const ROLE_GLYPH: Record<RowRole, ReactNode> = {
  power: <Plus aria-hidden="true" />,
  ground: <Minus aria-hidden="true" />,
  signal: <Zap aria-hidden="true" />,
  part: <span className="ref-resistor" aria-hidden="true" />,
};

/** An endpoint: a printed label, or a shared point the person makes (shaped differently, never a board pin). */
function Chip({ children, shared = false }: { children: ReactNode; shared?: boolean }) {
  if (!shared) return <span className="ref-endchip">{children}</span>;
  return (
    <span className="ref-endchip" data-shared>
      <span className="ref-endchip__main"><Merge aria-hidden="true" />{children}</span>
      <span className="ref-endchip__sub">shared point</span>
    </span>
  );
}

function Line({ role }: { role: RowRole }) {
  return <span className="ref-endline" aria-hidden="true"><span className="ref-endline__glyph">{ROLE_GLYPH[role]}</span></span>;
}

function Connect({ plan, review, setReview, onFinished, onFullPlan }: { plan: WiringPlan; review?: WiringReview; setReview?: (r: WiringReview) => void; onFinished?: () => void; onFullPlan: () => void }) {
  const tasks = wiringTasks(plan);
  const groups = taskGroups(plan);
  const [activeId, setActiveId] = useState<string | null>(null);
  const isDone = (id: string) => review?.planWired === true || !!review?.done.includes(id);
  const active = tasks.find((t) => t.id === activeId) ?? tasks.find((t) => !isDone(t.id)) ?? tasks[tasks.length - 1];
  const index = tasks.indexOf(active);
  const group = groups.find((g) => g.tasks.some((t) => t.id === active.id))!;
  const done = isDone(active.id);
  const openAfter = (doneIds: readonly string[]) => tasks.slice(index + 1).find((t) => !doneIds.includes(t.id)) ?? tasks.find((t) => !doneIds.includes(t.id));
  const doneIds = review?.planWired ? tasks.map((t) => t.id) : review?.done ?? [];

  // A new connection is a new instruction: its heading takes focus (the composition stays in place).
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    document.getElementById(PAGE_TITLE_ID)?.focus();
  }, [active.id]);

  const connected = () => {
    if (!review || !setReview || !onFinished) return;
    const next = markConnected(review, active.id);
    setReview(next);
    const following = openAfter(next.done);
    if (following) setActiveId(following.id);
    else onFinished();
  };
  const forward = () => {
    if (!onFinished) return;
    const following = openAfter(doneIds);
    if (following) setActiveId(following.id);
    else if (index < tasks.length - 1) setActiveId(tasks[index + 1].id);
    else onFinished();
  };

  const lead = group.id === "shared" ? "Shared connections" : group.name;
  const own = group.tasks.findIndex((t) => t.id === active.id);
  return (
    <>
      <p className="ref-living__where">{lead}<span aria-hidden="true"> · </span>Connection {index + 1} of {tasks.length}</p>
      <Title key="connect">{taskHeading(active)}</Title>
      <section className="ref-living" data-group={group.id} aria-label={`${lead}, ${group.tasks.length} ${group.tasks.length === 1 ? "connection" : "connections"}`}>
        <div className="ref-living__ends" aria-hidden="true" data-part={active.kind === "part" || undefined}>
          <figure className="ref-living__end"><Art className="ref-living__art" art={group.art} /><figcaption>{group.id === "shared" ? "Shared points" : group.name}</figcaption></figure>
          {active.kind === "part" && <figure className="ref-living__end" data-end="part"><Art className="ref-living__art" art={/resistor/i.test(active.description) ? "part_resistor" : "sensor_generic"} /><figcaption>{active.description}</figcaption></figure>}
          <figure className="ref-living__end"><Art className="ref-living__art" art={planBoardArt(plan)} /><figcaption>{plan.board.display_name}</figcaption></figure>
        </div>
        <ol className="ref-living__rows">
          {group.tasks.map((t, i) => {
            const row = rowOf(t, plan);
            const state = t.id === active.id ? "current" : isDone(t.id) ? "done" : "upcoming";
            return (
              <li key={t.id} data-state={state} data-role={row.role}>
                <button type="button" className="ref-living__row" aria-current={state === "current" ? "step" : undefined} onClick={() => setActiveId(t.id)}>
                  <Chip shared={row.leftShared}>{row.left}</Chip>
                  <Line role={row.role} />
                  <Chip shared={row.rightShared}>{row.right}</Chip>
                  <span className="ref-living__tick" aria-hidden="true">{state === "done" && <CircleCheck />}</span>
                  <span className="ngds-sr-only">{`, step ${i + 1} of ${group.tasks.length}${state === "done" ? ", connected" : state === "current" ? ", current" : ""}`}</span>
                </button>
              </li>
            );
          })}
        </ol>
        <p className="ref-living__progress" aria-hidden="true">
          {group.tasks.map((t) => <span key={t.id} className="ref-living__dot" data-state={t.id === active.id ? "current" : isDone(t.id) ? "done" : "upcoming"} />)}
          <span className="ref-living__count">{own + 1} of {group.tasks.length}</span>
        </p>
      </section>
      <div className="ref-living__do" aria-live="polite">
        <TaskInstruction task={active} plan={plan} />
        {done && <p className="ref-verified"><CircleCheck aria-hidden="true" /> {review?.planWired ? "Wired from the full plan, as you said" : "You marked this connected"}</p>}
      </div>
      <div className="ref-wizard__next ref-wizard__next--block">
        {!review ? <>
          <Button variant="secondary" block onClick={() => index + 1 < tasks.length ? setActiveId(tasks[index + 1].id) : onFullPlan()}>
            {index + 1 < tasks.length ? "Next connection" : "Back to Full plan"}
          </Button>
          <div className="ref-living__more">
            <button type="button" className="ref-textbutton" disabled={!index} onClick={() => setActiveId(tasks[index - 1].id)}>Previous</button>
            <button type="button" className="ref-textbutton" onClick={onFullPlan}>Full plan</button>
          </div>
        </> : <>
        {done
          ? <Button variant="primary" block onClick={forward}>{openAfter(doneIds) || index < tasks.length - 1 ? "Next connection" : "Continue to final check"}</Button>
          : <Button variant="primary" block onClick={connected}>Connected</Button>}
        <div className="ref-living__more">
          <button type="button" className="ref-textbutton" disabled={index <= 0} onClick={() => setActiveId(tasks[index - 1].id)}><ChevronLeft aria-hidden="true" /> Previous</button>
          {done && setReview && !review.planWired && <button type="button" className="ref-textbutton" data-reopen onClick={() => setReview(reopenConnection(review, active.id))}>Not connected yet</button>}
          <button type="button" className="ref-textbutton" onClick={onFullPlan}>Full plan</button>
        </div>
        <p className="ngds-helper">NodeGarden can't see wires: “Connected” records that you made it.</p>
        </> }
      </div>
    </>
  );
}

function TaskInstruction({ task, plan }: { task: WiringTask; plan: WiringPlan }) {
  if (task.kind === "distribution") {
    const n = task.net;
    const label = n.board_labels[0];
    return (
      <>
        <p className="ref-living__text">Join the {n.fanout} {label} wires from your sensors in one place, then run one wire from there to <strong className="ref-mono">{label}</strong> on the board.</p>
        <p className="ngds-helper">Your board has {n.board_pin_count} {label} {n.board_pin_count === 1 ? "pin" : "pins"} for {n.fanout} wires. A terminal block, a breadboard rail or a soldered splice all work.</p>
        <ul className="ref-living__members" aria-label={`Wires that join at the ${label} point`}>
          {n.members.map((m) => {
            const d = plan.devices.find((x) => x.instance_key === m.instance_key)!;
            return <li key={`${m.instance_key}-${m.terminal}`}>{deviceName(plan, d)} <strong className="ref-mono">{m.terminal}</strong></li>;
          })}
        </ul>
      </>
    );
  }
  if (task.kind === "part") {
    const part = (task.device.external_parts ?? []).find((p) => `${task.device.instance_key}:part:${p.part_id}` === task.id)!;
    const why = part.placement_note.split(/(?<=\.)\s+/).slice(1).join(" ");
    return (
      <>
        <p className="ref-living__text">The <strong>{part.description}</strong> for the {lowerFirst(deviceName(plan, task.device))}. {partPlacement(plan, part)}</p>
        {why && <p className="ngds-helper">{why}</p>}
      </>
    );
  }
  const t = task.terminal;
  const v = terminalView(task.device, t);
  const target = task.viaDistribution ? <>your shared <strong className="ref-mono">{task.boardLabel}</strong> point</> : <><strong className="ref-mono">{task.boardLabel}</strong> on the board</>;
  return (
    <>
      <p className="ref-living__text">Sensor side · Run a wire from <strong className="ref-mono">{t.terminal}</strong>{v.printedAliases.length > 0 && <span className="ngds-helper"> (or {v.printedAliases.join(", ")})</span>} on the {lowerFirst(deviceName(plan, task.device))} to {target}.</p>
      {v.supply && <p className="ref-living__note"><Zap aria-hidden="true" /> {v.supply}.</p>}
      {v.otherNames.length > 0 && <p className="ngds-helper">Wire: {v.otherNames.join(", ")}.</p>}
      {v.wireColours.length > 0 && <p className="ngds-helper">This wire is often {v.wireColours.map((c) => c.toLowerCase()).join(" or ")}, but colours vary between makers. Check your sensor's label or documentation; don't go by colour alone.</p>}
      {t.note && !colourHint(t.note) && <p className="ngds-helper">{t.note}</p>}
    </>
  );
}

/* ---------------- Final check: one deliberate attestation ---------------- */

const INSPECT_ICON: Record<InspectionKind, ReactNode> = {
  labels: <Cable aria-hidden="true" />,
  supply: <Zap aria-hidden="true" />,
  part: <span className="ref-resistor" aria-hidden="true" />,
  unconnected: <CircleSlash aria-hidden="true" />,
  distribution: <Merge aria-hidden="true" />,
  loose: <ScanSearch aria-hidden="true" />,
};

function FinalCheck({ plan, review, setReview, onContinue, onFullPlan }: { plan: WiringPlan; review: WiringReview; setReview: (r: WiringReview) => void; onContinue: () => void; onFullPlan: () => void }) {
  const items = inspectionItems(plan);
  const attested = review.checksConfirmed && items.every((i) => review.checks.includes(i.id));
  return (
    <>
      <div className="ref-inspect__hero" aria-hidden="true"><ScanSearch /></div>
      <Title key="check" lead="Check your connections before powering up your node.">One last look.</Title>
      <ul className="ref-inspect" aria-label="What to check">
        {items.map((i) => (
          <li key={i.id} data-check={i.id} data-kind={i.kind}>
            <span className="ref-inspect__icon">{INSPECT_ICON[i.kind]}</span>
            <span className="ref-inspect__text"><strong>{i.title}</strong><span>{i.detail}</span></span>
          </li>
        ))}
      </ul>
      <button type="button" className="ref-textbutton ref-inspect__plan" onClick={onFullPlan}>See the full plan</button>
      <div className="ref-wizard__next ref-wizard__next--block">
        {attested ? (
          <>
            <p className="ref-verified"><CircleCheck aria-hidden="true" /> Checked by you</p>
            <Button variant="primary" block onClick={onContinue}>Continue to power up</Button>
          </>
        ) : (
          <>
            <p className="ref-inspect__attest" id="inspect-attest">Continue only when you've checked every point above against your hardware. NodeGarden can't see wires: this is your check.</p>
            <Button variant="primary" block aria-describedby="inspect-attest" onClick={() => { setReview(attestInspection(review, plan, items.map((i) => i.id))); onContinue(); }}>Everything is checked</Button>
          </>
        )}
      </div>
    </>
  );
}

/* ---------------- Power up and reconnection ---------------- */

function Hero({ art, tone, children }: { art: ArtKind; tone: "neutral" | "working" | "done"; children?: ReactNode }) {
  return (
    <div className="ref-hero" data-tone={tone}>
      <span className="ref-hero__art" aria-hidden="true"><SchematicArt art={art} decorative /></span>
      {children}
    </div>
  );
}

function Power({ state, draft, setDraft, review, setReview, plan }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void; review: WiringReview; setReview: (r: WiringReview) => void; plan: WiringPlan }) {
  const hubUp = state.connectivity === "connected";
  const powered = review.powerMarker !== null;
  // Only an announcement of THIS node after the power marker counts; the
  // discovery record from before power-up is not evidence that it came back.
  const fresh = review.powerMarker !== null && draft.nodeId ? state.announcements.find((a) => a.nodeId === draft.nodeId && a.seq > review.powerMarker! &&
    (!draft.edit || (a.generation === draft.edit.generation && a.after === "power_restored"))) ?? null : null;
  const returned = review.returned ?? (fresh && returnQualifies(review, fresh) ? { seq: fresh.seq, nodeId: fresh.nodeId } : null);
  const complete = reviewComplete({ ...review, returned }, plan, draft.nodeId);
  const name = draft.name.trim() || "your node";
  const restore = () => {
    if (!draft.nodeId) return;
    const marker = hub.powerRestored(draft.nodeId);
    if (marker !== null) setReview({ ...review, powerMarker: marker, returned: null });
  };
  const art = planBoardArt(plan);

  if (!powered) {
    return (
      <div className="ref-power" data-power="off">
        <Hero art={art} tone="neutral" />
        <Title key="power" lead="Reconnect the power you unplugged before wiring: USB or your node's power supply.">Power up your node.</Title>
        <div className="ref-wizard__next ref-wizard__next--block">
          <Button variant="primary" block onClick={restore}>Power is back on</Button>
        </div>
      </div>
    );
  }
  if (!returned) {
    return (
      <div className="ref-power" data-power="waiting">
        <Hero art={art} tone="working" />
        <Title key="waiting" lead={hubUp ? `Your hub is listening for ${name}. This usually takes a few seconds.` : "Your hub isn't reachable from this page right now."}>
          {hubUp ? "Waiting for your node…" : "Can't check right now"}
        </Title>
        <details className="ref-help ref-help--center">
          <summary>It isn't coming back</summary>
          <div className="ref-help__body">
            <p>Check that the power cable is firmly in and the power source is on. A node can take a little longer after a full power cut.</p>
            <p>Only an announcement after you restored power counts. An earlier sighting doesn't.</p>
            <p>If you unplugged it again, reconnect power and tell your hub once more.</p>
            <Button variant="secondary" onClick={restore}>I reconnected power again</Button>
          </div>
        </details>
      </div>
    );
  }
  return (
    <div className="ref-power" data-power="back">
      <Hero art={art} tone="done"><CircleCheck aria-hidden="true" className="ref-hero__ok" /></Hero>
      <Title key="back" lead="Your hub can communicate with it again.">Your node is back online.</Title>
      <p className="ref-wizard__aside ngds-helper ref-power__note">It announced itself with Node ID <span className="ref-mono">{draft.nodeId}</span> after you restored power. That shows it's reachable, not that every wire is right: readings will show that.</p>
      {complete && (
        <div className="ref-wizard__next ref-wizard__next--block">
          <Button variant="primary" block onClick={() => { setDraft({ ...draft, review: { ...review, returned } }); go("#/setup/review"); }}>Continue</Button>
        </div>
      )}
    </div>
  );
}

/* ---------------- Full plan: compact connection cards, the expert path ---------------- */

/** Full Plan: the same plan and identities as the guided steps, everything at once. */
function FullPlan({ plan, review, onWired, onGuided }: { plan: WiringPlan; review?: WiringReview; onWired?: (prepared: boolean) => void; onGuided?: () => void }) {
  const [off, setOff] = useState(false);
  const distributed = plan.shared_nets.filter((n) => n.distribution_required);
  const isShared = (netId: string) => distributed.some((n) => n.net_id === netId);
  const wired = review && connectionsComplete(review, plan);
  return (
    <div className="ref-fullplan">
      <div className="ref-title">
        <h1 className="ref-title__h">Full plan</h1>
        <p className="ref-title__lead">Every connection for your {plan.board.display_name} at once.</p>
      </div>
      {distributed.length > 0 && (
        <section className="ref-pcard" aria-labelledby="pcard-shared" data-card="shared">
          <Art className="ref-pcard__art" art="part_junction" />
          <div className="ref-pcard__head">
            <h2 id="pcard-shared" className="ref-pcard__name">Shared connections</h2>
            <p className="ref-pcard__caption">More wires than board pins: join these first</p>
          </div>
          <ul className="ref-pcard__rows">
            {distributed.map((n) => (
              <li key={n.net_id} className="ref-pcard__row" data-role={n.kind}>
                <Chip shared>{n.board_labels[0]}</Chip>
                <Line role={n.kind === "power" ? "power" : "ground"} />
                <Chip>{n.board_labels[0]}</Chip>
                <span className="ref-pcard__sub">Joins {n.fanout} wires: {n.members.map((m) => `${deviceName(plan, plan.devices.find((d) => d.instance_key === m.instance_key)!)} ${m.terminal}`).join(", ")}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {plan.devices.map((d) => {
        const free = d.resolved_terminals.filter((t) => t.target.kind === "not_connected" || t.target.kind === "module_local");
        const notes = [powerNote(d), ...d.resolved_terminals.filter((t) => t.note && !colourHint(t.note) && !free.includes(t)).map((t) => `${t.terminal}: ${t.note}`)];
        const coloured = d.resolved_terminals.some((t) => terminalView(d, t).wireColours.length > 0);
        return (
          <section key={d.instance_key} className="ref-pcard" aria-labelledby={`pcard-${d.device_id}`} data-device={d.instance_key}>
            <Art className="ref-pcard__art" art={recipeArt(d.recipe_id)} />
            <div className="ref-pcard__head">
              <h2 id={`pcard-${d.device_id}`} className="ref-pcard__name">{deviceName(plan, d)}</h2>
              <p className="ref-pcard__caption">{d.display_name} · {answers(d)}</p>
            </div>
            <ul className="ref-pcard__rows">
              {d.resolved_terminals.filter((t) => !free.includes(t)).map((t) => {
                const v = terminalView(d, t);
                const target = t.target;
                const shared = target.kind === "shared_net" && isShared(target.net_id);
                const end = target.kind === "gpio" || target.kind === "shared_bus_line" ? target.board_label : target.kind === "shared_net" ? target.board_labels[0] : "";
                const role: RowRole = t.role === "power" ? "power" : t.role === "ground" ? "ground" : "signal";
                return (
                  <li key={t.terminal} className="ref-pcard__row" data-role={role} data-optional={v.optional || undefined}>
                    <Chip>{v.label}</Chip>
                    <Line role={role} />
                    <Chip shared={shared}>{end}</Chip>
                    <span className="ref-pcard__sub">
                      Sensor side · {t.role.replace(/_/g, " ")}
                      {v.printedAliases.length > 0 && ` · also printed ${v.printedAliases.join(", ")}`}
                      {v.otherNames.length > 0 && ` · ${v.otherNames.join(", ")}`}
                      {v.supply && ` · ${v.supply}`}
                    </span>
                  </li>
                );
              })}
              {(d.external_parts ?? []).map((p) => {
                const [a, b] = p.endpoints;
                const shared = b?.kind === "shared_net" && isShared(b.net_id);
                return (
                  <li key={p.part_id} className="ref-pcard__row" data-role="part">
                    <Chip>{a?.kind === "sensor_terminal" ? a.terminal : "Part"}</Chip>
                    <Line role="part" />
                    <Chip shared={shared}>{b?.kind === "shared_net" ? b.board_labels[0] : "board"}</Chip>
                    <span className="ref-pcard__sub">{p.required ? "Required" : "Optional"}: {p.description}. {partPlacement(plan, p)}</span>
                  </li>
                );
              })}
            </ul>
            {free.length > 0 && (
              <ul className="ref-pcard__free" aria-label="Leave these free">
                {free.map((t) => {
                  const v = terminalView(d, t);
                  return (
                    <li key={t.terminal} className="ref-oterm" data-free data-optional={v.optional || undefined}>
                      <strong className="ref-oterm__label">{v.label}</strong>
                      <span className="ref-oterm__tag">{t.target.kind === "module_local" ? "on the sensor board" : v.optional ? "leave free, if present" : "leave free"}</span>
                    </li>
                  );
                })}
              </ul>
            )}
            <Disclosure summary="Details">
              <ul className="ref-list">
                {notes.map((n) => <li key={n}>{n}</li>)}
                {free.filter((t) => t.note).map((t) => <li key={`free-${t.terminal}`}>{t.terminal}: {t.note}</li>)}
                {coloured && <li>Wire colours vary between makers. Check your sensor's label or documentation; don't go by colour alone.</li>}
              </ul>
            </Disclosure>
          </section>
        );
      })}
      <Disclosure summary="Plan identity">
        <ul className="ref-list">
          {plan.shared_buses.map((b) => <li key={b.bus_id}>I2C bus on <span className="ref-mono">{b.lines.sda.board_label}/{b.lines.scl.board_label}</span>: {b.members.length} {b.members.length === 1 ? "device" : "devices"}</li>)}
          {plan.planner_facts.map((f, i) => <li key={i} className="ngds-helper">Planner fact: {f.code.replace(/_/g, " ")}</li>)}
          <li className="ngds-helper">Plan identity from your hub: <code>{plan.plan_fingerprint.slice(0, 12)}…</code> (opaque; any wiring change gives a new one)</li>
        </ul>
      </Disclosure>
      {!review || !onWired ? null : wired ? (
        <div className="ref-wizard__next ref-wizard__next--block">
          <Button variant="secondary" block onClick={onGuided}>Back to guided wiring</Button>
        </div>
      ) : (
        <section className="ref-expert" aria-labelledby="expert-title" data-expert>
          <h2 id="expert-title" className="ref-expert__title">Wired everything from this plan?</h2>
          {!review.prepared && <PowerOff checked={off} onChange={setOff} />}
          <p className="ngds-helper">Continue when you've found every connection above on your hardware and made each one. You'll check them all once more before powering up.</p>
          <Button variant="primary" block disabled={!review.prepared && !off} onClick={() => onWired(off)}>Continue to final check</Button>
        </section>
      )}
    </div>
  );
}
