import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Cable, Check as CheckIcon, ChevronLeft, CircleCheck, CircleSlash, Merge, Minus, Plus, ScanSearch, Unplug, Zap } from "lucide-react";
import type { PlannedDevice, WiringPlan } from "../../../api/wiringPlan";
import type { ArtKind } from "../../../design-system/product/types";
import { SchematicArt } from "../../../design-system/product/SchematicArt";
import { Button } from "../../../design-system/primitives/Button";
import { Disclosure } from "../../../design-system/primitives/Disclosure";
import { StateNotice } from "../../../design-system/primitives/StateNotice";
import { useSensors, useWiring, type SelectionProps } from "./context";
import { Link } from "react-router-dom";
import { Checkbox } from "../../../design-system/primitives/Choice";
import { Tabs } from "../../../design-system/primitives/Tabs";
import type { NodeSnapshot } from "../../../api/nodeDetail";
import { boardArt, lowerFirst, type InspectionKind, type Material, type WiringReview, type WiringTask } from "./wiringCatalog";
import { useReturnEvidence } from "./useReturnEvidence";
import { PAGE_TITLE_ID, Steps, Title } from "./common";
type Phase = "prepare" | "orient" | "connect" | "check" | "power";
const PHASES: ReadonlyArray<{ id: Phase; label: string }> = [
  { id: "prepare", label: "Prepare" },
  { id: "orient", label: "Orient" },
  { id: "connect", label: "Connect" },
  { id: "check", label: "Check" },
  { id: "power", label: "Power up" },
];

function usePhaseOf(review: WiringReview, plan: WiringPlan): Phase | "done" {
  const { returnQualifies, requiredChecks, connectionsComplete } = useWiring();
  if (!review.prepared) return "prepare";
  if (!review.oriented) return "orient";
  if (!connectionsComplete(review, plan)) return "connect";
  // The final check ends only with its explicit attestation.
  if (requiredChecks(plan).some((c) => !review.checks.includes(c.id)) || !review.checksConfirmed) return "check";
  if (!returnQualifies(review, review.returned)) return "power";
  return "done";
}

type Materials = { ready:readonly string[]; toggleReady:(id:string)=>void };
export function WiringScreen(props: SelectionProps) {
  // Optional material marks: organisational help only, never evidence (kept while this page is open).
  const [ready, setReady] = useState<readonly string[]>([]);
  const toggleReady = (id: string) => setReady((r) => (r.includes(id) ? r.filter((x) => x !== id) : [...r, id]));
  const plan = props.draft.plan;
  if (!plan) return <Preparation {...props} ready={ready} toggleReady={toggleReady}/>;
  return <Workbench key={plan.plan_fingerprint} plan={plan} {...props} ready={ready} toggleReady={toggleReady}/>;
}

/** Placeholder art in a fixed frame; sensors and parts are drawn small on the shared canvas, so they are scaled up (data-art). */
function Art({ art, className }: { art: ArtKind; className: string }) {
  return <span className={className} data-art={art} aria-hidden="true"><SchematicArt art={art} decorative /></span>;
}

/* ---------------- Progress ---------------- */

function Progress({ current, shown, onShow }: { current: Phase | "done"; shown: Phase; onShow: (p: Phase) => void }) {
  const at = current === "done" ? PHASES.length : PHASES.findIndex((p) => p.id === current);
  return (
    <ol className="sw-progress" aria-label="Wiring progress">
      {PHASES.map((p, i) => {
        const state = i < at ? "done" : i === at ? "current" : "upcoming";
        const reachable = i <= at;
        const label = (
          <>
            <span className="sw-progress__bar" aria-hidden="true" />
            <span className="sw-progress__label">{p.label}</span>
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
    <section className="sw-materials" aria-labelledby="materials-title">
      <div className="sw-materials__head">
        <h2 id="materials-title" className="sw-materials__title">Your hardware</h2>
        <p className="sw-materials__count" aria-live="polite">{n} of {items.length} ready</p>
      </div>
      <ul className="sw-materials__grid">
        {items.map((m) => {
          const on = ready.includes(m.id);
          return (
            <li key={m.id}>
              <button type="button" className="sw-material" data-material={m.kind} aria-pressed={on} onClick={() => toggle(m.id)}>
                <span className="sw-material__mark" aria-hidden="true">{on && <CheckIcon />}</span>
                <Art className="sw-material__art" art={m.art} />
                <strong className="sw-material__name">{m.quantity > 1 ? `${m.quantity} × ` : ""}{m.name}</strong>
                <span className="sw-material__detail">{m.detail}</span>
              </button>
            </li>
          );
        })}
      </ul>
      <p className="sw-materials__hint">Tap a part to mark it as ready.</p>
    </section>
  );
}

function PowerOff({ checked, onChange }: { checked: boolean; onChange: (on: boolean) => void }) {
  const id = useId();
  return (
    <section className="sw-poweroff" aria-labelledby={id}>
      <Unplug aria-hidden="true" className="sw-poweroff__icon" />
      <div className="sw-poweroff__text">
        <h2 id={id} className="sw-poweroff__title">Disconnect your node</h2>
        <p>Unplug USB and all other power sources before wiring.</p>
      </div>
      <div className="sw-poweroff__check">
        <Checkbox label="All power is disconnected." checked={checked} onChange={(e) => onChange(e.target.checked)} />
      </div>
    </section>
  );
}

/* ---------------- Preparation before the plan (chip-identified sensors) ---------------- */

function Preparation({draft,setDraft,ready,toggleReady,onMeasure,onPlan,busy,live}: SelectionProps & Materials) {
  const { confirmPresented, resolutionComplete, shortName, chipIdentified, preparationPending, recipe } = useSensors();
  const { recipeArt } = useWiring();
  const { evidence, resolution:r, node } = draft;
  const pending = chipIdentified(r, evidence);
  // What is known before the plan: the board and each physical sensor. Parts and wires come with the plan.
  const used = new Set(r.selected.filter((m) => r.choices[m]?.status !== "declined").flatMap((m) => r.choices[m]?.instanceKeys ?? []));
  const byRecipe = new Map<string, number>();
  for (const i of r.instances) if (used.has(i.key)) byRecipe.set(i.recipeId, (byRecipe.get(i.recipeId) ?? 0) + 1);
  const items: Material[] = [
    { id: "board", kind: "board", art: boardArt(node.board_profile_id), name: (node.board_display_name ?? "Your board").replace(/\s\d+-pin$/, ""), detail: node.board_display_name?.match(/\d+-pin$/)?.[0] ?? "Your board", quantity: 1 },
    ...[...byRecipe].map(([rid, n]): Material => ({ id: `sensor:${rid}`, kind: "sensor", art: recipeArt(rid), name: shortName(recipe(rid)), detail: recipe(rid).beginner_label, quantity: n })),
  ];

  const confirm = (key: string) => {
    const c = pending.find((p) => p.key === key);
    if (!c) return;
    const resolution = confirmPresented(r, c.key, c.claim, c.checks.map((x) => x.id), evidence);
    const next = { ...draft, resolution, plan: null };
    if (preparationPending(resolution, evidence)) { setDraft(next); return; }
    if (!resolutionComplete(resolution).complete) { setDraft(next); onMeasure(); return; }
    onPlan(next);
  };

  return (
    <div className="sw-workspace sw-wizard sw-wiring" data-preparation>
      <Steps current="wiring" />
      <Progress current="prepare" shown="prepare" onShow={() => {}} />
      <Title lead="Gather everything you need to connect your sensors.">Let's get ready.</Title>
      <MaterialGrid items={items} ready={ready} toggle={toggleReady} />
      {pending.map((c) => {
        const name = `${shortName(c.recipe)}${c.copies > 1 ? ` ${c.ordinal}` : ""}`;
        const id = `chip-${c.key.replace(/[^a-z0-9]/gi, "-")}`;
        return (
          <section key={c.key} className="sw-chipcheck" data-chipcheck={c.key} aria-labelledby={id}>
            <Art className="sw-chipcheck__art" art={recipeArt(c.recipe.recipe_id)} />
            <div className="sw-chipcheck__text">
              <h2 id={id} className="sw-chipcheck__title">Check your {name} board</h2>
              <p>Your node already recognised its chip. Check the board it sits on:</p>
            </div>
            <ul className="sw-chipcheck__rows">
              {c.checks.map((x) => (
                <li key={x.id} data-claim={x.kind}>
                  {x.kind === "supply" ? <Zap aria-hidden="true" /> : <Cable aria-hidden="true" />}
                  <span><strong>{x.title}</strong><span>{x.detail}</span></span>
                </li>
              ))}
            </ul>
            <Button variant="secondary" block disabled={busy || !live} onClick={() => confirm(c.key)}>My {shortName(c.recipe)} matches</Button>
            <button type="button" className="sw-link sw-chipcheck__other" onClick={()=>onMeasure(c.key)}>Mine looks different</button>
          </section>
        );
      })}
      <p className="sw-wizard__aside ngds-helper">Your hub works out every connection once your sensors are checked. Nothing is wired before that.</p>
    </div>
  );
}

/** Inspection has no draft, wiring checklist, submission or hub writes. */
export function StoredWiring({node,plan,historical}:{node:NodeSnapshot;plan:WiringPlan|null;historical:boolean}) {
  const id = node.node_id;
  const [view, show] = useState("full");
  const heading = useRef<HTMLAnchorElement>(null);
  useEffect(() => { heading.current?.focus(); }, [id]);
  return <div className="sw-workspace sw-wizard sw-wiring" data-stored-plan={plan?.plan_fingerprint ?? "unavailable"}>
    <Link ref={heading} className="sw-link" to={`/nodes/${id}/config`}>← {node?.name ?? "Node"} · Configuration</Link>
    {plan ? <>
      <p className="ngds-helper" role="status">
        {historical ? "Historical plan" : "Stored plan"} · Applied revision {node.config?.applied_version} · Hub planner {plan.planner_version}
        <br />{plan.board.display_name} · {plan.board.board_identity_source === "reported" ? "Reported by node" : "Confirmed manually"}.
        {" "}For reference only. This plan cannot verify physical wiring.
      </p>
      <Tabs label="Stored wiring" selectedId={view} onSelect={show} tabs={[
        { id: "full", label: "Full plan", content: <FullPlan plan={plan} /> },
        { id: "inspect", label: "Connections", content: <div className="sw-guided">
          <Connect plan={plan} onFullPlan={() => { show("full"); window.scrollTo({ top: 0 }); }} />
        </div> },
      ]} />
    </> : <StateNotice kind="info" title="Stored plan unavailable">There is no matching plan for this registration and applied revision.</StateNotice>}
  </div>;
}

/* ---------------- The workbench over the current plan ---------------- */

function Workbench({plan,draft,setDraft,ready,toggleReady,onMeasure,onReview,onBoard,live}:SelectionProps & Materials & {plan:WiringPlan}) {
  const { reviewFor, changedConnections, wireFromPlan } = useWiring();
  const review = reviewFor(draft.review, plan, draft.nodeId);
  const setReview = (next: WiringReview) => setDraft({ ...draft, review: next, changedFrom: draft.changedFrom });
  const [view, setView] = useState("guided");
  const current = usePhaseOf(review, plan);
  const [shown, setShown] = useState<Phase | null>(null);
  const phase = shown ?? (current === "done" ? "power" : current);
  const changes = draft.changedFrom ? changedConnections(draft.changedFrom, plan) : [];
  const toFullPlan = () => { setView("full"); window.scrollTo({ top: 0 }); };

  return (
    <div className="sw-workspace sw-wizard sw-wiring">
      <Steps current="wiring" />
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
              <div className="sw-guided" data-phase={phase}>
                <Progress current={current} shown={phase} onShow={(p) => setShown(p === current ? null : p)} />
                {phase === "prepare" && <Prepare plan={plan} review={review} setReview={(r) => { setReview(r); setShown(null); }} ready={ready} toggleReady={toggleReady} />}
                {phase === "orient" && <Orient onBoard={onBoard} onMeasure={onMeasure} review={review} plan={plan} setReview={(r) => { setReview(r); setShown(null); }} />}
                {phase === "connect" && <Connect plan={plan} review={review} setReview={setReview} onFinished={() => setShown(null)} onFullPlan={toFullPlan} />}
                {phase === "check" && <FinalCheck plan={plan} review={review} setReview={setReview} onContinue={() => setShown(null)} onFullPlan={toFullPlan} />}
                {phase === "power" && <Power draft={draft} live={live} onReview={onReview} review={review} setReview={setReview} plan={plan} />}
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
  const { materials } = useWiring();
  const [off, setOff] = useState(review.prepared);
  return (
    <>
      <Title key="prepare" lead="Gather everything you need to connect your sensors.">Let's get ready.</Title>
      <MaterialGrid items={materials(plan)} ready={ready} toggle={toggleReady} />
      <PowerOff checked={off} onChange={setOff} />
      <div className="sw-wizard__next sw-wizard__next--block">
        <Button variant="primary" block disabled={!off} onClick={() => setReview({ ...review, prepared: true })}>Everything's ready</Button>
      </div>
    </>
  );
}

/* ---------------- Orient: find your connections ---------------- */

function Orient({ plan, review, setReview, onBoard, onMeasure }: { onBoard: ()=>void; onMeasure: ()=>void; plan: WiringPlan; review: WiringReview; setReview: (r: WiringReview) => void }) {
  const { terminalView, orientationGroups } = useWiring();
  const groups = orientationGroups(plan);
  return (
    <>
      <Title key="orient" lead="Match these markings to your hardware.">Find your connections.</Title>
      <ul className="sw-ogroups">
        {groups.map((g) => {
          const device = plan.devices.find((d) => d.instance_key === g.id);
          return (
            <li key={g.id} className="sw-ogroup" data-group={g.id} data-device={device?.instance_key}>
              <Art className="sw-ogroup__art" art={g.art} />
              <div className="sw-ogroup__head">
                <h2 className="sw-ogroup__name">{g.name}</h2>
                <p className="sw-ogroup__caption">{g.caption}</p>
              </div>
              {device ? (
                <ul className="sw-oterms" aria-label={`Markings on the ${lowerFirst(g.name)}`}>
                  {device.resolved_terminals.map((t) => {
                    const v = terminalView(device, t);
                    const alt = [...v.printedAliases, ...v.otherNames];
                    return (
                      <li key={t.terminal} className="sw-oterm" data-optional={v.optional || undefined} data-free={t.target.kind === "not_connected" || undefined}>
                        <strong className="sw-oterm__label">{v.label}</strong>
                        {alt.length > 0 && <span className="sw-oterm__alt">or {alt.join(" · ")}</span>}
                        {v.supply && <span className="sw-oterm__tag" data-tag="supply">3.3 V</span>}
                        {t.target.kind === "module_local" && <span className="sw-oterm__tag">On the sensor board</span>}
                        {v.optional && <span className="sw-oterm__tag">Only on some modules</span>}
                        {t.target.kind === "not_connected" && <span className="sw-oterm__tag" data-tag="free">Leave free</span>}
                      </li>
                    );
                  })}
                </ul>
              ) : g.terminals.length > 0 ? (
                <ul className="sw-oterms" aria-label={`Markings on the ${g.name}`}>
                  {g.terminals.map((t) => (
                    <li key={t.label} className="sw-oterm">
                      <strong className="sw-oterm__label">{t.label}</strong>
                      {t.supply && <span className="sw-oterm__tag" data-tag="supply">{t.supply}</span>}
                    </li>
                  ))}
                </ul>
              ) : null}
              {g.notes.map((n) => <p key={n} className="sw-ogroup__note">{n}</p>)}
            </li>
          );
        })}
      </ul>
      <p className="sw-wizard__aside ngds-helper">Match each marking by its name, not by where it sits.</p>
      <div className="sw-wizard__next sw-wizard__next--block">
        <Button variant="primary" block onClick={() => setReview({ ...review, oriented: true })}>I've found the connections</Button>
        <p className="ngds-helper">Missing a marking? Don't guess or use the nearest pin: go back and check <button type="button" className="sw-link sw-link--inline" onClick={onBoard}>your board</button> or <button type="button" className="sw-link sw-link--inline" onClick={()=>onMeasure()}>your sensors</button>.</p>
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
  part: <span className="sw-resistor" aria-hidden="true" />,
};

/** An endpoint: a printed label, or a shared point the person makes (shaped differently, never a board pin). */
function Chip({ children, shared = false }: { children: ReactNode; shared?: boolean }) {
  if (!shared) return <span className="sw-endchip">{children}</span>;
  return (
    <span className="sw-endchip" data-shared>
      <span className="sw-endchip__main"><Merge aria-hidden="true" />{children}</span>
      <span className="sw-endchip__sub">shared point</span>
    </span>
  );
}

function Line({ role }: { role: RowRole }) {
  return <span className="sw-endline" aria-hidden="true"><span className="sw-endline__glyph">{ROLE_GLYPH[role]}</span></span>;
}

function Connect({ plan, review, setReview, onFinished, onFullPlan }: { plan: WiringPlan; review?: WiringReview; setReview?: (r: WiringReview) => void; onFinished?: () => void; onFullPlan: () => void }) {
  const { wiringTasks, markConnected, reopenConnection, planBoardArt, taskGroups, taskHeading } = useWiring();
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
      <p className="sw-living__where">{lead}<span aria-hidden="true"> · </span>Connection {index + 1} of {tasks.length}</p>
      <Title key="connect">{taskHeading(active)}</Title>
      <section className="sw-living" data-group={group.id} aria-label={`${lead}, ${group.tasks.length} ${group.tasks.length === 1 ? "connection" : "connections"}`}>
        <div className="sw-living__ends" aria-hidden="true" data-part={active.kind === "part" || undefined}>
          <figure className="sw-living__end"><Art className="sw-living__art" art={group.art} /><figcaption>{group.id === "shared" ? "Shared points" : group.name}</figcaption></figure>
          {active.kind === "part" && <figure className="sw-living__end" data-end="part"><Art className="sw-living__art" art={/resistor/i.test(active.description) ? "part_resistor" : "sensor_generic"} /><figcaption>{active.description}</figcaption></figure>}
          <figure className="sw-living__end"><Art className="sw-living__art" art={planBoardArt(plan)} /><figcaption>{plan.board.display_name}</figcaption></figure>
        </div>
        <ol className="sw-living__rows">
          {group.tasks.map((t, i) => {
            const row = rowOf(t, plan);
            const state = t.id === active.id ? "current" : isDone(t.id) ? "done" : "upcoming";
            return (
              <li key={t.id} data-state={state} data-role={row.role}>
                <button type="button" className="sw-living__row" aria-current={state === "current" ? "step" : undefined} onClick={() => setActiveId(t.id)}>
                  <Chip shared={row.leftShared}>{row.left}</Chip>
                  <Line role={row.role} />
                  <Chip shared={row.rightShared}>{row.right}</Chip>
                  <span className="sw-living__tick" aria-hidden="true">{state === "done" && <CircleCheck />}</span>
                  <span className="ngds-sr-only">{`, step ${i + 1} of ${group.tasks.length}${state === "done" ? ", connected" : state === "current" ? ", current" : ""}`}</span>
                </button>
              </li>
            );
          })}
        </ol>
        <p className="sw-living__progress" aria-hidden="true">
          {group.tasks.map((t) => <span key={t.id} className="sw-living__dot" data-state={t.id === active.id ? "current" : isDone(t.id) ? "done" : "upcoming"} />)}
          <span className="sw-living__count">{own + 1} of {group.tasks.length}</span>
        </p>
      </section>
      <div className="sw-living__do" aria-live="polite">
        <TaskInstruction task={active} plan={plan} />
        {done && <p className="sw-verified"><CircleCheck aria-hidden="true" /> {review?.planWired ? "Wired from the full plan, as you said" : "You marked this connected"}</p>}
      </div>
      <div className="sw-wizard__next sw-wizard__next--block">
        {!review ? <>
          <Button variant="secondary" block onClick={() => index + 1 < tasks.length ? setActiveId(tasks[index + 1].id) : onFullPlan()}>
            {index + 1 < tasks.length ? "Next connection" : "Back to Full plan"}
          </Button>
          <div className="sw-living__more">
            <button type="button" className="sw-textbutton" disabled={!index} onClick={() => setActiveId(tasks[index - 1].id)}>Previous</button>
            <button type="button" className="sw-textbutton" onClick={onFullPlan}>Full plan</button>
          </div>
        </> : <>
        {done
          ? <Button variant="primary" block onClick={forward}>{openAfter(doneIds) || index < tasks.length - 1 ? "Next connection" : "Continue to final check"}</Button>
          : <Button variant="primary" block onClick={connected}>Connected</Button>}
        <div className="sw-living__more">
          <button type="button" className="sw-textbutton" disabled={index <= 0} onClick={() => setActiveId(tasks[index - 1].id)}><ChevronLeft aria-hidden="true" /> Previous</button>
          {done && setReview && !review.planWired && <button type="button" className="sw-textbutton" data-reopen onClick={() => setReview(reopenConnection(review, active.id))}>Not connected yet</button>}
          <button type="button" className="sw-textbutton" onClick={onFullPlan}>Full plan</button>
        </div>
        <p className="ngds-helper">NodeGarden can't see wires: “Connected” records that you made it.</p>
        </> }
      </div>
    </>
  );
}

function TaskInstruction({ task, plan }: { task: WiringTask; plan: WiringPlan }) {
  const { terminalView, colourHint, deviceName, partPlacement } = useWiring();
  if (task.kind === "distribution") {
    const n = task.net;
    const label = n.board_labels[0];
    return (
      <>
        <p className="sw-living__text">Join the {n.fanout} {label} wires from your sensors in one place, then run one wire from there to <strong className="sw-mono">{label}</strong> on the board.</p>
        <p className="ngds-helper">Your board has {n.board_pin_count} {label} {n.board_pin_count === 1 ? "pin" : "pins"} for {n.fanout} wires. A terminal block, a breadboard rail or a soldered splice all work.</p>
        <ul className="sw-living__members" aria-label={`Wires that join at the ${label} point`}>
          {n.members.map((m) => {
            const d = plan.devices.find((x) => x.instance_key === m.instance_key)!;
            return <li key={`${m.instance_key}-${m.terminal}`}>{deviceName(plan, d)} <strong className="sw-mono">{m.terminal}</strong></li>;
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
        <p className="sw-living__text">The <strong>{part.description}</strong> for the {lowerFirst(deviceName(plan, task.device))}. {partPlacement(plan, part)}</p>
        {why && <p className="ngds-helper">{why}</p>}
      </>
    );
  }
  const t = task.terminal;
  const v = terminalView(task.device, t);
  const target = task.viaDistribution ? <>your shared <strong className="sw-mono">{task.boardLabel}</strong> point</> : <><strong className="sw-mono">{task.boardLabel}</strong> on the board</>;
  return (
    <>
      <p className="sw-living__text">Sensor side · Run a wire from <strong className="sw-mono">{t.terminal}</strong>{v.printedAliases.length > 0 && <span className="ngds-helper"> (or {v.printedAliases.join(", ")})</span>} on the {lowerFirst(deviceName(plan, task.device))} to {target}.</p>
      {v.supply && <p className="sw-living__note"><Zap aria-hidden="true" /> {v.supply}.</p>}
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
  part: <span className="sw-resistor" aria-hidden="true" />,
  unconnected: <CircleSlash aria-hidden="true" />,
  distribution: <Merge aria-hidden="true" />,
  loose: <ScanSearch aria-hidden="true" />,
};

function FinalCheck({ plan, review, setReview, onContinue, onFullPlan }: { plan: WiringPlan; review: WiringReview; setReview: (r: WiringReview) => void; onContinue: () => void; onFullPlan: () => void }) {
  const { inspectionItems, attestInspection } = useWiring();
  const items = inspectionItems(plan);
  const attested = review.checksConfirmed && items.every((i) => review.checks.includes(i.id));
  return (
    <>
      <div className="sw-inspect__hero" aria-hidden="true"><ScanSearch /></div>
      <Title key="check" lead="Check your connections before powering up your node.">One last look.</Title>
      <ul className="sw-inspect" aria-label="What to check">
        {items.map((i) => (
          <li key={i.id} data-check={i.id} data-kind={i.kind}>
            <span className="sw-inspect__icon">{INSPECT_ICON[i.kind]}</span>
            <span className="sw-inspect__text"><strong>{i.title}</strong><span>{i.detail}</span></span>
          </li>
        ))}
      </ul>
      <button type="button" className="sw-textbutton sw-inspect__plan" onClick={onFullPlan}>See the full plan</button>
      <div className="sw-wizard__next sw-wizard__next--block">
        {attested ? (
          <>
            <p className="sw-verified"><CircleCheck aria-hidden="true" /> Checked by you</p>
            <Button variant="primary" block onClick={onContinue}>Continue to power up</Button>
          </>
        ) : (
          <>
            <p className="sw-inspect__attest" id="inspect-attest">Continue only when you've checked every point above against your hardware. NodeGarden can't see wires: this is your check.</p>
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
    <div className="sw-hero" data-tone={tone}>
      <span className="sw-hero__art" aria-hidden="true"><SchematicArt art={art} decorative /></span>
      {children}
    </div>
  );
}

function Power({draft,review,setReview,plan,live,onReview}: Pick<SelectionProps,"draft"|"live"|"onReview"> & { review:WiringReview; setReview:(r:WiringReview)=>void; plan:WiringPlan }) {
  const { reviewComplete, planBoardArt } = useWiring();
  const powered = review.powerMarker !== null;
  const {restore,returned,error,busy,hubUp}=useReturnEvidence(draft,review,setReview,live);
  const complete = reviewComplete({ ...review, returned }, plan, draft.nodeId);
  const name = draft.name.trim() || "your node";
  const art = planBoardArt(plan);

  if (!powered) {
    return (
      <div className="sw-power" data-power="off">
        <Hero art={art} tone="neutral" />
        <Title key="power" lead="Reconnect the power you unplugged before wiring: USB or your node's power supply.">Power up your node.</Title>
        <div className="sw-wizard__next sw-wizard__next--block">
          <Button variant="primary" block disabled={busy || !live} onClick={restore}>Power is back on</Button>
          {error && <p role="alert">{error}</p>}
        </div>
      </div>
    );
  }
  if (!returned || !hubUp) {
    return (
      <div className="sw-power" data-power="waiting">
        <Hero art={art} tone="working" />
        <Title key="waiting" lead={hubUp ? `Your hub is listening for ${name}. This usually takes a few seconds.` : "Your hub isn't reachable from this page right now."}>
          {hubUp ? "Waiting for your node…" : "Can't check right now"}
        </Title>
        <details className="sw-help sw-help--center">
          <summary>It isn't coming back</summary>
          <div className="sw-help__body">
            <p>Check that the power cable is firmly in and the power source is on. A node can take a little longer after a full power cut.</p>
            <p>Only a report after you restored power counts. An earlier sighting doesn't.</p>
            <p>If you unplugged it again, reconnect power and tell your hub once more.</p>
            {error && <p role="alert">{error}</p>}
            <Button variant="secondary" disabled={busy || !live} onClick={restore}>I reconnected power again</Button>
          </div>
        </details>
      </div>
    );
  }
  return (
    <div className="sw-power" data-power="back">
      <Hero art={art} tone="done"><CircleCheck aria-hidden="true" className="sw-hero__ok" /></Hero>
      <Title key="back" lead="Your hub can communicate with it again.">Your node is back online.</Title>
      <p className="sw-wizard__aside ngds-helper sw-power__note">It reported in with Node ID <span className="sw-mono">{draft.nodeId}</span> after you restored power. That shows it's reachable, not that every wire is right: readings will show that.</p>
      {complete && (
        <div className="sw-wizard__next sw-wizard__next--block">
          <Button variant="primary" block disabled={!hubUp} onClick={()=>onReview({...draft,review:{...review,returned}})}>Continue</Button>
        </div>
      )}
    </div>
  );
}

/* ---------------- Full plan: compact connection cards, the expert path ---------------- */

/** Full Plan: the same plan and identities as the guided steps, everything at once. */
function FullPlan({ plan, review, onWired, onGuided }: { plan: WiringPlan; review?: WiringReview; onWired?: (prepared: boolean) => void; onGuided?: () => void }) {
  const { catalogMeasurement } = useSensors();
  const { terminalView, powerNote, colourHint, measuresOf, recipeArt, deviceName, connectionsComplete, partPlacement } = useWiring();
/** Measurements one device answers, as words (multi-output sensors stay one device). */
const answers = (d: PlannedDevice) => measuresOf(d).map((m) => lowerFirst(catalogMeasurement(m).label)).join(", ");

  const [off, setOff] = useState(false);
  const distributed = plan.shared_nets.filter((n) => n.distribution_required);
  const isShared = (netId: string) => distributed.some((n) => n.net_id === netId);
  const wired = review && connectionsComplete(review, plan);
  return (
    <div className="sw-fullplan">
      <div className="sw-title">
        <h1 className="sw-title__h">Full plan</h1>
        <p className="sw-title__lead">Every connection for your {plan.board.display_name} at once.</p>
      </div>
      {distributed.length > 0 && (
        <section className="sw-pcard" aria-labelledby="pcard-shared" data-card="shared">
          <Art className="sw-pcard__art" art="part_junction" />
          <div className="sw-pcard__head">
            <h2 id="pcard-shared" className="sw-pcard__name">Shared connections</h2>
            <p className="sw-pcard__caption">More wires than board pins: join these first</p>
          </div>
          <ul className="sw-pcard__rows">
            {distributed.map((n) => (
              <li key={n.net_id} className="sw-pcard__row" data-role={n.kind}>
                <Chip shared>{n.board_labels[0]}</Chip>
                <Line role={n.kind === "power" ? "power" : "ground"} />
                <Chip>{n.board_labels[0]}</Chip>
                <span className="sw-pcard__sub">Joins {n.fanout} wires: {n.members.map((m) => `${deviceName(plan, plan.devices.find((d) => d.instance_key === m.instance_key)!)} ${m.terminal}`).join(", ")}</span>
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
          <section key={d.instance_key} className="sw-pcard" aria-labelledby={`pcard-${d.device_id}`} data-device={d.instance_key}>
            <Art className="sw-pcard__art" art={recipeArt(d.recipe_id)} />
            <div className="sw-pcard__head">
              <h2 id={`pcard-${d.device_id}`} className="sw-pcard__name">{deviceName(plan, d)}</h2>
              <p className="sw-pcard__caption">{d.display_name} · {answers(d)}</p>
            </div>
            <ul className="sw-pcard__rows">
              {d.resolved_terminals.filter((t) => !free.includes(t)).map((t) => {
                const v = terminalView(d, t);
                const target = t.target;
                const shared = target.kind === "shared_net" && isShared(target.net_id);
                const end = target.kind === "gpio" || target.kind === "shared_bus_line" ? target.board_label : target.kind === "shared_net" ? target.board_labels[0] : "";
                const role: RowRole = t.role === "power" ? "power" : t.role === "ground" ? "ground" : "signal";
                return (
                  <li key={t.terminal} className="sw-pcard__row" data-role={role} data-optional={v.optional || undefined}>
                    <Chip>{v.label}</Chip>
                    <Line role={role} />
                    <Chip shared={shared}>{end}</Chip>
                    <span className="sw-pcard__sub">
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
                  <li key={p.part_id} className="sw-pcard__row" data-role="part">
                    <Chip>{a?.kind === "sensor_terminal" ? a.terminal : "Part"}</Chip>
                    <Line role="part" />
                    <Chip shared={shared}>{b?.kind === "shared_net" ? b.board_labels[0] : "board"}</Chip>
                    <span className="sw-pcard__sub">{p.required ? "Required" : "Optional"}: {p.description}. {partPlacement(plan, p)}</span>
                  </li>
                );
              })}
            </ul>
            {free.length > 0 && (
              <ul className="sw-pcard__free" aria-label="Leave these free">
                {free.map((t) => {
                  const v = terminalView(d, t);
                  return (
                    <li key={t.terminal} className="sw-oterm" data-free data-optional={v.optional || undefined}>
                      <strong className="sw-oterm__label">{v.label}</strong>
                      <span className="sw-oterm__tag">{t.target.kind === "module_local" ? "on the sensor board" : v.optional ? "leave free, if present" : "leave free"}</span>
                    </li>
                  );
                })}
              </ul>
            )}
            <Disclosure summary="Details">
              <ul className="sw-list">
                {notes.map((n) => <li key={n}>{n}</li>)}
                {free.filter((t) => t.note).map((t) => <li key={`free-${t.terminal}`}>{t.terminal}: {t.note}</li>)}
                {coloured && <li>Wire colours vary between makers. Check your sensor's label or documentation; don't go by colour alone.</li>}
              </ul>
            </Disclosure>
          </section>
        );
      })}
      <Disclosure summary="Plan identity">
        <ul className="sw-list">
          {plan.shared_buses.map((b) => <li key={b.bus_id}>I2C bus on <span className="sw-mono">{b.lines.sda.board_label}/{b.lines.scl.board_label}</span>: {b.members.length} {b.members.length === 1 ? "device" : "devices"}</li>)}
          {plan.planner_facts.map((f, i) => <li key={i} className="ngds-helper">Planner fact: {f.code.replace(/_/g, " ")}</li>)}
          <li className="ngds-helper">Plan identity from your hub: <code>{plan.plan_fingerprint.slice(0, 12)}…</code> (opaque; any wiring change gives a new one)</li>
        </ul>
      </Disclosure>
      {!review || !onWired ? null : wired ? (
        <div className="sw-wizard__next sw-wizard__next--block">
          <Button variant="secondary" block onClick={onGuided}>Back to guided wiring</Button>
        </div>
      ) : (
        <section className="sw-expert" aria-labelledby="expert-title" data-expert>
          <h2 id="expert-title" className="sw-expert__title">Wired everything from this plan?</h2>
          {!review.prepared && <PowerOff checked={off} onChange={setOff} />}
          <p className="ngds-helper">Continue when you've found every connection above on your hardware and made each one. You'll check them all once more before powering up.</p>
          <Button variant="primary" block disabled={!review.prepared && !off} onClick={() => onWired(off)}>Continue to final check</Button>
        </section>
      )}
    </div>
  );
}
