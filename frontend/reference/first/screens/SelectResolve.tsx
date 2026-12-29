/**
 * Select & Resolve (UX W09C.05–06; owner revision P3-OE3): one central
 * measurement workspace and a single-level Sensor Focus. The OE3 visual
 * refinement made Focus a glanceable hero (large art, model name, type);
 * the final Sensor Interaction (P3-OE3 final) replaced the identification
 * questionnaire with compact catalog-derived rows and ONE deliberate
 * "Confirm sensor".
 *
 * Measurement intent and hardware confirmation are separate actions. A
 * tile's main surface selects or deselects the measurement and never
 * navigates; a selected tile offers a separate, single-line hardware
 * action. Selecting, or opening Focus, may PROPOSE the catalog's only
 * supported candidate (../model/resolve.ts); it never confirms. Several
 * candidates are illustrated tiles in the same Focus; a pick reveals that
 * sensor beneath them. The person never chooses how the hardware is
 * identified: the claim follows from the node's evidence
 * (`confirmationClaim`), every claim it needs is shown as a row, and the
 * one confirmation answers exactly those rows (`confirmPresented`), bound
 * to the physical instance as in R1/R2. A chip report establishes the
 * chip, never the breakout or its supply.
 *
 * Final polish: Sensor Focus is about ONE physical sensor. Adding another
 * copy is a workspace decision: a contextual management panel under the
 * tile lists each physical sensor and offers "+ Add another sensor" only
 * where the catalog gives every copy its own input
 * (`additionalInstanceSupport`); the planner still decides. "Mine looks
 * different" asks what differs and helps with exactly that, with honest
 * ways out (back to the supported sensor, another supported sensor, leave
 * it unresolved, or remove the measurement). What still blocks wiring is
 * summarised once, per physical sensor, beside Continue.
 */
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  Cable, ChevronDown, ChevronLeft, ChevronRight, CircleCheck, CircleDashed, CircleHelp, CircuitBoard, FileText, Package, Plus, Scan, ScanSearch, Search, Shapes, Store, Tag, Type, Zap,
} from "lucide-react";
import { TileToggle } from "../../shared/TileToggle";
import { Button, Disclosure, SchematicArt, StateNotice } from "../../../src/design-system";
import { measurement as catalogMeasurement, recipe, type SensorRecipe } from "../fixtures/catalog";
import { plannerCopy } from "../model/plannerCopy";
import type { HubState } from "../hub";
import { boardOf, currentPlanState, requestPlan, resolutionOf } from "../model/guard";
import {
  autoResolve,
  confirmationClaim,
  confirmPresented,
  contradictingEvidence,
  detectedRecipes,
  detectionResolves,
  detectionSupports,
  lookAlikeNote,
  notInStandard,
  offeredRecipes,
  patternKind,
  proposeRecipe,
  removeInstance,
  requiredChecks,
  resolutionComplete,
  seedFromDiscovery,
  selectMeasurement,
  supplyFact,
  toggleMeasurement,
  unconfirmInstance,
  wireColourNote,
  type ClaimKind,
  type Resolution,
} from "../model/resolve";
import { sameHardware } from "../model/edit";
import { physicalSummary } from "../model/resolve";
import { additionalInstanceSupport, chipIdentified, hardwareAction, outstanding, preparationPending, selectedBeyondCommon, shortName, workspaceLayout } from "../model/measure";
import { recipeArt } from "../model/wiring";
import type { Draft } from "../session";
import { Steps, Title } from "./common";
import { MeasurementIcon, PickGrid } from "./pieces";
import { go } from "../nav";
import { lowerFirst } from "../model/steps";


/** Plain-language descriptions (copy OPEN); the catalog note is used where none exists. */
const DESCRIPTION: Record<string, string> = {
  air_temperature: "How warm the air is.",
  humidity: "Moisture in the air.",
  water_temperature: "Reservoir water warmth.",
  ph: "Acidity of your solution.",
  ec: "Nutrient strength.",
  light: "How bright it is.",
  air_pressure: "Barometric pressure.",
  water_level_switch: "Water above or below a point.",
  soil_moisture: "How wet the soil is.",
};

type Evidence = { i2c: readonly string[]; onewire: Readonly<Record<string, readonly string[]>> };
/** What Sensor Focus is about: a measurement and, where chosen, ONE physical sensor of it. */
type FocusTarget = { m: string; key?: string; added?: boolean };

const union = (a: readonly string[], b: readonly string[]) => [...a, ...b.filter((x) => !a.includes(x))];
const WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];
const countWord = (n: number) => WORDS[n] ?? String(n);

export function SelectResolveScreen({ state, draft, setDraft }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void }) {
  const board = boardOf(draft, state);
  const evidence: Evidence = board.node?.discovered ?? { i2c: [], onewire: {} };
  // Answers against the node's current evidence: a confirmation whose inputs changed doesn't count.
  const r = resolutionOf(draft, state);
  // "Mine looks different" from wiring preparation opens that sensor's Focus directly (P3-OE4).
  const [focus, setFocus] = useState<FocusTarget | null>(() => {
    const key = new URLSearchParams(window.location.hash.split("?")[1] ?? "").get("focus");
    const m = key ? r.selected.find((x) => r.choices[x]?.instanceKeys.includes(key)) : undefined;
    return key && m ? { m, key } : null;
  });
  // The measurement whose sensor-management panel is open (final polish).
  const [manage, setManage] = useState<string | null>(null);
  const returnTo = useRef<{ selectors: string[]; y: number } | null>(null);
  const [exploreOpen, setExploreOpen] = useState(false);
  const [pinnedState, setPinned] = useState<string[]>([]);
  // While Explore is closed, selected and suggested measurements join the grid; while it is open nothing moves.
  const pinned = exploreOpen ? pinnedState : union(pinnedState, selectedBeyondCommon(r));
  const layout = workspaceLayout(pinned);

  useEffect(() => {
    if (draft.nodeId && r.seededFor !== draft.nodeId) setDraft({ ...draft, resolution: seedFromDiscovery(r, draft.nodeId, evidence) });
    // Seeding happens once per node; afterwards the selection belongs to the person.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft.nodeId]);
  // The deep link is used once: a reload or Back doesn't reopen it.
  useEffect(() => {
    if (/[?&]focus=/.test(window.location.hash)) window.history.replaceState(null, "", "#/setup/measure");
  }, []);
  // Back from Focus: the grid as it was (scroll), focus on where the person came from (or the nearest that still exists).
  useLayoutEffect(() => {
    if (focus || !returnTo.current) return;
    const { selectors, y } = returnTo.current;
    returnTo.current = null;
    window.scrollTo({ top: y });
    for (const s of selectors) {
      const el = document.querySelector<HTMLElement>(s);
      if (el) { el.focus({ preventScroll: true }); break; }
    }
  }, [focus]);

  // Any change to what is planned drops the previous plan; the review is bound to its fingerprint.
  const update = (resolution: Resolution) => setDraft({ ...draft, resolution, plan: null,
    ...(draft.edit && { review: null, localOutcome: null, changedFrom: null }) });
  const openFocus = (target: FocusTarget, from: string[]) => {
    const id = target.m;
    returnTo.current = { selectors: [...from, `[data-hw="${id}"]`, `[data-tile="${id}"]`, "[data-continue]"], y: window.scrollY };
    // The only supported, uncontradicted candidate is proposed directly: no intermediate selection.
    const offered = offeredRecipes(id, evidence);
    if (!target.key && r.selected.includes(id) && !r.choices[id]?.instanceKeys.length && offered.length === 1 && !contradictingEvidence(recipe(offered[0].recipe_id), evidence)) {
      update(autoResolve(proposeRecipe(r, id, offered[0].recipe_id), evidence));
    }
    setFocus(target);
  };
  const closeFocus = () => setFocus(null);
  /** A measurement's sensors are managed in the workspace once one is resolved and another copy is possible, or when there are several. */
  const manageable = (id: string) => {
    const keys = r.choices[id]?.instanceKeys ?? [];
    if (keys.length > 1) return true;
    const first = keys.length ? r.instances.find((i) => i.key === keys[0]) : undefined;
    return !!first?.match && additionalInstanceSupport(recipe(first.recipeId));
  };
  const addAnother = (id: string) => {
    const keys = r.choices[id]?.instanceKeys ?? [];
    const first = r.instances.find((i) => i.key === keys[0]);
    if (!first || !additionalInstanceSupport(recipe(first.recipeId))) return;
    // A NEW physical instance (fresh serial, no match): nothing is copied from the existing sensor.
    const next = proposeRecipe(r, id, first.recipeId, true);
    const key = next.choices[id].instanceKeys.at(-1)!;
    update(next);
    openFocus({ m: id, key, added: true }, [`[data-instance-row="${key}"]`, `[data-manage-add="${id}"]`]);
  };

  const { complete, blocking } = resolutionComplete(r);
  const unchanged = draft.edit && complete && sameHardware(r, state.installation.nodes[draft.edit.nodeId]);
  const retained = draft.edit ? physicalSummary(r).filter(s => s.also.length) : [];
  // Chip-identified sensors wait only for their breakout checks, collected while preparing to wire (P3-OE4 §3.3).
  const waiting = new Set(chipIdentified(r, evidence).map((c) => c.key));
  const prepare = !complete && preparationPending(r, evidence);
  const all = outstanding(r);
  const open = { ...all, instances: all.instances.filter((o) => !waiting.has(o.key)) };
  const planState = currentPlanState(draft, state);
  const outdated = draft.plan?.kind === "plan" && !planState;
  const continueToWiring = () => {
    const plan = requestPlan(draft, state);
    // An earlier plan for this node with different connections: name what changed on the wiring page.
    const before = draft.plan?.kind === "plan" && plan.kind === "plan" && draft.plan.plan.plan_fingerprint !== plan.plan.plan_fingerprint ? draft.plan.plan : null;
    setDraft({ ...draft, plan, changedFrom: before ?? (plan.kind === "plan" && draft.changedFrom?.plan_fingerprint !== plan.plan.plan_fingerprint ? draft.changedFrom : null) });
    if (plan.kind === "plan") go("#/setup/wiring");
  };
  // Preparation first: no plan is requested until the chip-identified sensors' breakout checks are confirmed.
  const continueToPreparation = () => go("#/setup/wiring");

  if (focus) {
    return (
      <div className="ref-workspace ref-wizard ref-measure">
        <Steps draft={draft} current="measure" />
        <SensorFocus key={`${focus.m}:${focus.key ?? ""}`} target={focus} r={r} evidence={evidence} update={update} onClose={closeFocus} />
      </div>
    );
  }

  const tile = (id: string) => {
    const panel = manage === id && r.selected.includes(id) && manageable(id);
    return [
      <MeasurementTile
        key={id}
        id={id}
        r={r}
        evidence={evidence}
        expanded={manageable(id) ? panel : undefined}
        onToggle={() => {
          if (r.selected.includes(id) && manage === id) setManage(null);
          update(r.selected.includes(id) ? toggleMeasurement(r, id) : selectMeasurement(r, id, evidence));
        }}
        onHardware={() => (manageable(id) ? setManage(panel ? null : id) : openFocus({ m: id }, []))}
      />,
      panel && (
        <ManagePanel
          key={`${id}:manage`}
          id={id}
          r={r}
          onOpen={(key) => openFocus({ m: id, key }, [`[data-instance-row="${key}"]`])}
          onAdd={() => addAnother(id)}
          update={update}
        />
      ),
    ].filter(Boolean);
  };
  const detected = detectedRecipes(evidence);
  const pendingCount = open.instances.length;
  const sentence = [
    pendingCount > 0 ? `${countWord(pendingCount)} ${pendingCount === 1 ? "sensor still needs" : "sensors still need"} confirmation.` : "",
    open.noSensor.length === 1 ? `${catalogMeasurement(open.noSensor[0]).label} still needs a sensor.` : open.noSensor.length > 1 ? `${countWord(open.noSensor.length)} measurements still need a sensor.` : "",
  ].filter(Boolean).join(" ");

  return (
    <div className="ref-workspace ref-wizard ref-measure">
      <Steps draft={draft} current="measure" />
      {draft.edit
        ? <Title lead="Your current sensors are selected. Tap a measurement to change it or its sensor name to check the hardware.">What do you want to measure?</Title>
        : <Title lead="Tap what matters to you. Then confirm the sensor for each one.">What do you want to measure?</Title>}
      {detected.length > 0 && <DetectionRow detected={detected} r={r} evidence={evidence} />}
      <ul className="ref-mgrid" aria-label="Measurements">{layout.common.flatMap(tile)}</ul>
      {layout.explore.length > 0 && (
        <details
          className="ref-help ref-explore"
          open={exploreOpen}
          onToggle={(e) => {
            const open = e.currentTarget.open;
            if (open === exploreOpen) return;
            // Opening freezes what is up front; closing brings what was chosen inside up front.
            setPinned(union(pinnedState, selectedBeyondCommon(r)));
            setExploreOpen(open);
          }}
        >
          <summary>Explore more measurements</summary>
          {layout.explore.map((g) => (
            <section key={g.label} className="ref-explore__group" aria-label={g.label}>
              <h2 className="ref-explore__title">{g.label}</h2>
              <ul className="ref-mgrid">{g.measurements.flatMap(tile)}</ul>
            </section>
          ))}
        </details>
      )}

      <div className="ref-wizard__next ref-wizard__next--block ref-measure__next">
        {r.selected.filter((m) => r.choices[m]?.status === "declined").map((m) => (
          <p key={m} className="ngds-helper">{catalogMeasurement(m).label} is left out: no supported sensor matched yours.</p>
        ))}
        {outdated && (
          <StateNotice kind="partial" title="Your wiring plan needs updating" live={false}>
            Something your hub plans with changed (the board, how it was identified, or your sensors), so the earlier plan and your wiring review no longer apply. Continue to get the updated plan.
          </StateNotice>
        )}
        {planState?.kind === "refusal" && (
          <StateNotice kind="error" title={plannerCopy(planState.errors).title}>
            {plannerCopy(planState.errors).body}
            <Disclosure summary="Technical details"><pre className="ref-pre">{planState.errors.map((e) => `${e.code}: ${e.message}`).join("\n")}</pre></Disclosure>
          </StateNotice>
        )}
        {planState?.kind === "no_fixture" && (
          <StateNotice kind="info" title="Reference limit: no recorded plan for this combination">
            {draft.edit
              ? "There is no recorded planner response for this node, applied plan and selection. Your applied configuration is unchanged."
              : "In the product your hub plans any supported combination. This reference only shows wiring plans the real planner produced in advance, on the ESP32 DevKit 30-pin as its firmware reports it and on the 38-pin DevKit confirmed by a person: each supported sensor alone; BME280 with a soil probe or a DS18B20; two soil probes; BME280, DS18B20, pH and two soil probes together; pH with EC (refused)."}
          </StateNotice>
        )}
        {/* What still blocks wiring, once, per physical sensor, with a way straight to each (final polish). */}
        {!complete && !prepare && (
          <div className="ref-outstanding" data-outstanding>
            <p id="measure-blocked" className="ref-blocked">
              {r.selected.length === 0 ? "Choose at least one measurement." : blocking.length > 0 && sentence ? sentence : "Confirm a sensor for at least one measurement."}
            </p>
            {r.selected.length > 0 && (open.instances.length > 0 || open.noSensor.length > 0) && (
              <ul className="ref-outstanding__list" aria-label="Still to resolve">
                {open.instances.map((o) => {
                  const label = `${sensorNames(o.recipe).name}${o.copies > 1 ? ` ${o.ordinal}` : ""}`;
                  return (
                    <li key={o.key}>
                      <button type="button" className="ref-chiplink" data-outstanding-key={o.key} onClick={() => openFocus({ m: o.measurement, key: o.key }, [`[data-outstanding-key="${o.key}"]`, "[data-outstanding] .ref-chiplink"])}>
                        {label}<span className="ngds-sr-only">: confirm this sensor</span><ChevronRight aria-hidden="true" />
                      </button>
                    </li>
                  );
                })}
                {open.noSensor.map((m) => (
                  <li key={m}>
                    <button type="button" className="ref-chiplink" data-outstanding-m={m} onClick={() => openFocus({ m }, [`[data-outstanding-m="${m}"]`, "[data-outstanding] .ref-chiplink"])}>
                      {catalogMeasurement(m).label}<span className="ngds-sr-only">: choose a sensor</span><ChevronRight aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {retained.map(s => <p className="ngds-helper" key={s.key}>{shortName(s.recipe)} still reports {s.also.map(m => catalogMeasurement(m).label).join(", ")}. Remove all its measurements to remove this sensor.</p>)}
        {unchanged && <p role="status" className="ngds-helper">No hardware changes yet.</p>}
        <Button variant="primary" block data-continue disabled={unchanged || (!complete && !prepare)} aria-describedby={!complete && !prepare ? "measure-blocked" : undefined} onClick={complete ? continueToWiring : continueToPreparation}>Continue to wiring</Button>
      </div>
    </div>
  );
}

/* ---------------- Workspace pieces ---------------- */

/**
 * One tile. Its hardware action is always ONE line (final polish): the
 * detection icon and "BME280 detected" (the word drops first when the tile
 * is narrow), the confirmation icon and name, "Choose sensor", or "2
 * sensors". The accessible name always carries the complete status.
 */
function MeasurementTile({ id, r, evidence, expanded, onToggle, onHardware }: {
  id: string;
  r: Resolution;
  evidence: Evidence;
  /** Defined when the action opens the management panel (aria-expanded); undefined when it opens Focus. */
  expanded?: boolean;
  onToggle: () => void;
  onHardware: () => void;
}) {
  const m = catalogMeasurement(id);
  const selected = r.selected.includes(id);
  const hw = hardwareAction(r, id, evidence);
  const hwId = useId();
  const keys = r.choices[id]?.instanceKeys ?? [];
  const many = keys.length > 1;
  const confirmedCount = keys.filter((k) => r.instances.find((i) => i.key === k)?.match).length;
  const detected = hw.kind === "detected" || hw.kind === "detected_pending";
  const name = many ? `${keys.length} sensors`
    : hw.kind === "confirmed" || detected ? hw.name
      : hw.kind === "suggested" ? `Check ${hw.name}` : hw.kind === "not_matched" ? "Not matched" : "Choose sensor";
  // What the action means for a screen reader; a detected chip with checks left is never "resolved".
  const status = many ? `, ${confirmedCount} of ${keys.length} confirmed`
    : hw.kind === "confirmed" ? " confirmed" : hw.kind === "detected" ? " detected by your node, nothing to confirm"
      : hw.kind === "detected_pending" ? " detected by its chip; you check its board while preparing to wire"
        : hw.kind === "not_matched" ? ": no supported sensor matched, choose again" : "";
  const icon = many ? (confirmedCount === keys.length ? <CircleCheck aria-hidden="true" /> : null)
    : hw.kind === "confirmed" ? <CircleCheck aria-hidden="true" /> : detected ? <ScanSearch aria-hidden="true" /> : null;
  return (
    <li className="ref-mtile" data-selected={selected || undefined} data-hw-state={selected ? hw.kind : undefined} data-hw-count={selected && many ? keys.length : undefined}>
      <TileToggle data-tile={id} selected={selected} aria-describedby={selected ? hwId : undefined} onClick={onToggle}>
        <span className="ref-mtile__icon"><MeasurementIcon id={id} /></span>
        <span className="ref-mtile__name">{m.label}</span>
        <span className="ref-mtile__desc">{DESCRIPTION[id] ?? m.note}</span>
      </TileToggle>
      {selected && (
        <button
          type="button"
          id={hwId}
          className="ref-mtile__hw"
          data-hw={id}
          data-all-confirmed={many && confirmedCount === keys.length ? "" : undefined}
          aria-expanded={expanded}
          aria-controls={expanded ? `manage-${id}` : undefined}
          title={detected && !many ? `${name} detected` : name}
          onClick={onHardware}
        >
          {icon}
          <span className="ref-mtile__hwname">
            {name}
            {detected && !many && <span className="ref-mtile__hwword" aria-hidden="true"> detected</span>}
            <span className="ngds-sr-only">{status}, sensor for {m.label}</span>
          </span>
          {expanded === undefined ? <ChevronRight aria-hidden="true" className="ref-mtile__go" /> : <ChevronDown aria-hidden="true" className="ref-mtile__go ref-mtile__go--panel" />}
        </button>
      )}
    </li>
  );
}

/**
 * The contextual sensor-management panel of one measurement (final
 * polish): spans the grid row beneath its tile. Each physical sensor is a
 * row of its own (inspect or resolve it in Focus, or remove it), and
 * "+ Add another sensor" appears only where the catalog gives each copy
 * its own input and one sensor is already confirmed.
 */
function ManagePanel({ id, r, onOpen, onAdd, update }: { id: string; r: Resolution; onOpen: (key: string) => void; onAdd: () => void; update: (r: Resolution) => void }) {
  const m = catalogMeasurement(id);
  const keys = r.choices[id]?.instanceKeys ?? [];
  const instances = keys.map((k) => r.instances.find((i) => i.key === k)).filter((i) => !!i);
  const first = instances[0];
  const can = !!first && additionalInstanceSupport(recipe(first.recipeId)) && instances.some((i) => i.match);
  const titleId = useId();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const remove = (key: string) => {
    update(removeInstance(r, key));
    // The removed row's button is gone: keep focus inside the panel.
    requestAnimationFrame(() => titleRef.current?.focus());
  };
  return (
    <li className="ref-manage" id={`manage-${id}`} data-manage={id}>
      <section className="ref-manage__inner" aria-labelledby={titleId}>
      <h3 id={titleId} ref={titleRef} tabIndex={-1} className="ref-manage__title">{m.label} sensors</h3>
      <ul className="ref-manage__list">
        {instances.map((i, n) => {
          const label = `${sensorNames(recipe(i.recipeId)).name}${instances.length > 1 ? ` ${n + 1}` : ""}`;
          return (
            <li key={i.key} className="ref-manage__item" data-instance={i.key} data-confirmed={i.match ? "" : undefined}>
              <button type="button" className="ref-manage__row" data-instance-row={i.key} onClick={() => onOpen(i.key)}>
                {i.match ? <CircleCheck aria-hidden="true" className="ref-manage__ok" /> : <CircleDashed aria-hidden="true" className="ref-manage__open" />}
                <span className="ref-manage__text">
                  <span className="ref-manage__name">{label}</span>
                  <span className="ref-manage__state">{i.match ? "Confirmed" : "Needs confirmation"}</span>
                </span>
                <ChevronRight aria-hidden="true" className="ref-manage__go" />
              </button>
              {instances.length > 1 && (
                <button type="button" className="ref-textbutton ref-manage__remove" onClick={() => remove(i.key)}>Remove<span className="ngds-sr-only"> {label}</span></button>
              )}
            </li>
          );
        })}
      </ul>
      {can && (
        <>
          <button type="button" className="ref-manage__add" data-manage-add={id} onClick={onAdd}><Plus aria-hidden="true" /> Add another sensor</button>
          <p className="ngds-helper ref-manage__note">Each one is identified on its own and needs its own pin. Your hub checks that they fit.</p>
        </>
      )}
      </section>
    </li>
  );
}

function DetectionRow({ detected, r, evidence }: { detected: ReturnType<typeof detectedRecipes>; r: Resolution; evidence: Evidence }) {
  const chips = detected.map((d) => d.interpretation.device_type.toUpperCase());
  const keys = new Set(r.instances.filter((i) => detected.some((d) => d.recipe_id === i.recipeId)).map((i) => i.key));
  const suggested = r.selected.filter((m) => r.choices[m]?.instanceKeys.some((k) => keys.has(k)));
  const pending = suggested.filter((m) => r.choices[m]?.status !== "confirmed");
  const names = (ms: string[]) => ms.map((m) => lowerFirst(catalogMeasurement(m).label)).join(", ");
  return (
    <details className="ref-detect">
      <summary>
        <ScanSearch aria-hidden="true" className="ref-detect__icon" />
        <span className="ref-detect__text"><strong>{chips.length > 1 ? "We've detected sensors" : "We've detected a sensor"}</strong><span className="ngds-helper">{chips.join(", ")}</span></span>
      </summary>
      <div className="ref-detect__body">
        <p>Your node reported {chips.length > 1 ? "these chips" : `a ${chips[0]}`} by chip ID{Object.values(evidence.onewire).some((roms) => roms.length > 0) ? " or bus scan" : ""}.</p>
        {suggested.length > 0 && <p>We suggested {names(suggested)} from it.</p>}
        {pending.length > 0 ? <p>Still to confirm: {names(pending)}. The chip ID names the chip, not the board it sits on, so you check its labels and supply.</p> : suggested.length > 0 ? <p>Confirmed by you.</p> : null}
        <p className="ngds-helper">Hardware your node didn't report may still be attached: not detecting it proves nothing.</p>
      </div>
    </details>
  );
}

/* ---------------- Sensor Focus ---------------- */

/**
 * Sensor naming: the chip or model as the name (a catalog parenthetical
 * such as "(budget)" moves to the subtitle), the kind of sensor beneath.
 */
function sensorNames(full: SensorRecipe): { name: string; type: string } {
  const short = shortName(full);
  const name = short.replace(/\s*\([^)]*\)$/, "");
  return { name, type: name === short && short !== full.beginner_label ? full.beginner_label : full.display_name };
}

const CLAIM_ICON: Record<ClaimKind, ReactNode> = {
  model: <Tag aria-hidden="true" />,
  form: <Shapes aria-hidden="true" />,
  labels: <Type aria-hidden="true" />,
  wires: <Cable aria-hidden="true" />,
  supply: <Zap aria-hidden="true" />,
};

/** Prefer an instant jump when the person asked for reduced motion. */
const scrollBehavior = (): ScrollBehavior => (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

function SensorFocus({ target, r, evidence, update, onClose }: { target: FocusTarget; r: Resolution; evidence: Evidence; update: (r: Resolution) => void; onClose: () => void }) {
  const id = target.m;
  const m = catalogMeasurement(id);
  const choice = r.choices[id] ?? { status: "unresolved" as const, instanceKeys: [] };
  const keys = choice.instanceKeys;
  const count = keys.length;
  // ONE physical sensor: the one asked for, else the first still open, else the first.
  const key = target.key && keys.includes(target.key) ? target.key : keys.find((k) => !r.instances.find((i) => i.key === k)?.match) ?? keys[0];
  const index = key ? keys.indexOf(key) : 0;
  const instance = key ? r.instances.find((i) => i.key === key) : undefined;
  const offered = offeredRecipes(id, evidence);
  const excluded = notInStandard(id, evidence);
  const chosen = instance?.recipeId;
  const full = chosen ? recipe(chosen) : offered.length === 1 ? recipe(offered[0].recipe_id) : null;
  const sharedWith = chosen && key ? r.selected.filter((other) => other !== id && r.choices[other]?.instanceKeys.includes(key)) : [];
  const selected = r.selected.includes(id);
  // Choosing between candidates replaces the measurement's sensor, so it is offered only while there is one.
  const single = count <= 1;
  const [gridOpen, setGridOpen] = useState(false);
  const showGrid = selected && single && offered.length > 1 && (!chosen || gridOpen);
  const names = full ? sensorNames(full) : null;
  const conflict = full ? contradictingEvidence(full, evidence) : null;
  const heroRef = useRef<HTMLHeadingElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const reveal = useRef<"hero" | "grid" | null>(null);
  const othersConfirmed = keys.some((k) => k !== key && r.instances.find((i) => i.key === k)?.match);

  // A target removed elsewhere (or cancelled): nothing to show here.
  useEffect(() => {
    if (target.key && !keys.includes(target.key)) onClose();
  });
  // After a pick (or "Choose different hardware"): bring what changed into view and move focus there.
  useEffect(() => {
    const el = reveal.current === "hero" ? heroRef.current : reveal.current === "grid" ? gridRef.current : null;
    if (el) bringIntoView(el);
  });
  function bringIntoView(el: HTMLElement) {
    reveal.current = null;
    // Next frame: after the card's own activation (focusing its radio), which would cancel a smooth scroll.
    requestAnimationFrame(() => {
      if (!el.isConnected) return;
      el.focus({ preventScroll: true });
      (el.closest(".ref-sensor") ?? el).scrollIntoView({ behavior: scrollBehavior(), block: "start" });
    });
  }

  const pick = (value: string) => {
    if (!single) return;
    reveal.current = "hero";
    setGridOpen(true);
    update(autoResolve(proposeRecipe(r, id, value), evidence));
  };
  const chooseOther = () => {
    reveal.current = "grid";
    // Already open (after a pick): nothing re-renders, so bring the tiles into view here.
    if (gridRef.current) bringIntoView(gridRef.current);
    else setGridOpen(true);
  };
  // Confirming this sensor completes the local task: back to the grid.
  const confirmed = (next: Resolution) => {
    update(next);
    if (key && next.instances.find((i) => i.key === key)?.match) onClose();
  };
  const removeMeasurement = () => {
    update(toggleMeasurement(r, id));
    onClose();
  };
  // Only this physical sensor; the others keep their identity and confirmation.
  const removeThis = () => {
    if (key) update(removeInstance(r, key));
    onClose();
  };

  return (
    <section className="ref-sfocus" aria-labelledby="page-title" data-measurement={id} data-instance={key}>
      <button type="button" className="ref-backlink" onClick={onClose}><ChevronLeft aria-hidden="true" /> What to measure</button>
      <div className="ref-sfocus__head">
        <span className="ref-mtile__icon"><MeasurementIcon id={id} /></span>
        <Title lead={DESCRIPTION[id] ?? m.note}>{m.label}</Title>
      </div>
      {!selected && <p className="ngds-helper">Not selected: choose it in the grid to measure it.</p>}

      {showGrid && (
        <div className="ref-sfocus__pick" ref={gridRef} tabIndex={-1} data-candidates>
          <PickGrid
            legend={<span className="ref-sfocus__q">Which sensor do you have?</span>}
            name={`recipe-${id}`}
            value={chosen ?? ""}
            onChange={pick}
            options={offered.map((o) => {
              const n = sensorNames(recipe(o.recipe_id));
              return { value: o.recipe_id, label: n.name, detail: detectionSupports(recipe(o.recipe_id), evidence) ? `${n.type} · reported by your node` : n.type, art: recipeArt(o.recipe_id) };
            })}
          />
          <details className="ref-more ref-more--center" data-more-sensors>
            <summary>More options <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
            {excluded.length > 0 ? (
              <ul className="ref-morelist">
                {excluded.map((e) => (
                  <li key={e.recipe_id}><strong>{e.display_name}</strong>: {e.support_level === "detected_only" ? "offered when your node reports its chip." : "not part of Standard setup."}</li>
                ))}
              </ul>
            ) : (
              <p className="ngds-helper ref-more__empty">These are all the sensors NodeGarden supports for {lowerFirst(m.label)} today.</p>
            )}
          </details>
          {!chosen && (
            <details className="ref-help ref-help--center">
              <summary>Help me identify my sensor</summary>
              <div className="ref-help__body">
                {offered.map((o) => {
                  const full2 = recipe(o.recipe_id);
                  return full2.identification ? <p key={o.recipe_id}><strong>{sensorNames(full2).name}, {lowerFirst(sensorNames(full2).type)}.</strong> {full2.identification.recognition}</p> : null;
                })}
                <p className="ngds-helper">Never decide by wire colours or a similar look alone: the next step checks the labels on your sensor.</p>
              </div>
            </details>
          )}
        </div>
      )}

      {selected && offered.length === 0 && (
        <>
          <StateNotice kind="empty" title="No supported sensor for this here" live={false}>
            We couldn't safely match your sensor. You can leave this measurement out for now and add it later.
          </StateNotice>
          <LeaveOut label={`Remove ${lowerFirst(m.label)} from this setup`} onRemove={removeMeasurement} onBack={onClose} />
        </>
      )}

      {full && names && (!showGrid || chosen) && (
        <div className={gridOpen ? "ref-sensor ref-sensor--reveal" : "ref-sensor"} data-recipe={full.recipe_id} key={full.recipe_id}>
          <span className="ref-sensor__art"><SchematicArt art={recipeArt(full.recipe_id)} /></span>
          <h2 className="ref-sensor__name" ref={heroRef} tabIndex={-1}>{names.name}{count > 1 ? ` ${index + 1}` : ""}</h2>
          <p className="ref-sensor__type">{names.type}</p>
          {detectionSupports(full, evidence) && !conflict
            ? <p className="ref-sensor__reported"><ScanSearch aria-hidden="true" /> Detected by your node</p>
            : offered.length === 1 && !conflict && single && <p className="ref-sensor__suggested">Suggested sensor</p>}
          {count > 1 && (
            <p className="ref-sensor__context" data-instance-context>
              {target.added && !instance?.match
                ? <>You're adding another {lowerFirst(m.label)} sensor (sensor {index + 1} of {count}). Check this one on its own{othersConfirmed ? ": the others stay confirmed" : ""}.</>
                : <>Sensor {index + 1} of {count} for {lowerFirst(m.label)}.</>}
            </p>
          )}
          {sharedWith.length > 0
            ? <p className="ref-sensor__also">Also your {sharedWith.map((s) => lowerFirst(catalogMeasurement(s).label)).join(" and ")} sensor: you confirm it once.</p>
            : full.provides.length > 1 && <p className="ref-sensor__also">One sensor for {full.provides.map((p) => lowerFirst(catalogMeasurement(p.measurement).label)).join(", ")}.</p>}
        </div>
      )}

      {/* Nothing proposed: the only candidate is contradicted by this node's chip report. */}
      {selected && full && !chosen && conflict && (
        <>
          <StateNotice kind="partial" title="Your node reported a different chip" live={false}>{conflict}</StateNotice>
          <LeaveOut label={`Remove ${lowerFirst(m.label)} from this setup`} onRemove={removeMeasurement} onBack={onClose} />
        </>
      )}

      {/* Normally proposed on opening; kept for a Focus reached with nothing proposed. */}
      {selected && full && !chosen && !conflict && offered.length === 1 && (
        <Button variant="primary" block onClick={() => update(autoResolve(proposeRecipe(r, id, full.recipe_id), evidence))}>Check this sensor</Button>
      )}

      {chosen && full && key && (
        <InstanceConfirm
          key={`${key}@${instance?.serial}`}
          instanceKey={key}
          index={index}
          count={count}
          added={!!target.added}
          r={r}
          evidence={evidence}
          update={update}
          onConfirm={confirmed}
          m={m.label}
          offered={single ? offered : []}
          excluded={excluded}
          onPick={single ? pick : undefined}
          onChooseOther={single && offered.length > 1 ? chooseOther : undefined}
          leaveOut={single
            ? { label: `Remove ${lowerFirst(m.label)} from this setup`, onRemove: removeMeasurement }
            : { label: target.added && !instance?.match ? "Cancel adding this sensor" : "Remove this sensor", onRemove: removeThis }}
          onBack={onClose}
        />
      )}
      {chosen && full && single && offered.length > 1 && !showGrid && (
        <div className="ref-sfocus__alts">
          <button type="button" className="ref-textbutton ref-sfocus__alt" onClick={chooseOther}>Choose different hardware</button>
        </div>
      )}
    </section>
  );
}

/** The ways out when a sensor can't be matched safely: never a false confirmation, never a silent removal. */
function LeaveOut({ label, onRemove, onBack }: { label: string; onRemove: () => void; onBack: () => void }) {
  return (
    <div className="ref-leaveout" data-leave-out>
      <Button variant="secondary" block onClick={onRemove}>{label}</Button>
      <button type="button" className="ref-textbutton" onClick={onBack}>Back to measurements (leave it unresolved)</button>
    </div>
  );
}

type Issue = "labels" | "looks" | "power" | "unsure";
const ROLE: Record<string, string> = { power: "Power", ground: "Ground", bus_clock: "Clock", bus_data: "Data", signal: "Signal", address_select: "Address", unused: "Not used" };
const WIRE_COLOUR = /^(red|black|yellow|white|green|blue|brown|orange|grey|gray|purple)$/i;

/**
 * "Mine looks different" (final polish): what differs, then help with
 * exactly that, inside this Focus. Only the categories this hardware has
 * facts for are offered; one is open at a time. Everything shown is the
 * catalog's: label names and their aliases (never positions or order),
 * the recognition text, look-alikes, the supply rail, documented models.
 * Every path ends in a real outcome. While a difference is open, the
 * proposed sensor can't be confirmed: the person returns to it explicitly.
 */
function MineLooksDifferent({ full, m, offered, excluded, evidence, issue, setIssue, onPick, onChooseOther, onReturn, leaveOut, onBack }: {
  full: SensorRecipe;
  m: string;
  offered: ReturnType<typeof offeredRecipes>;
  excluded: ReturnType<typeof notInStandard>;
  evidence: Evidence;
  issue: Issue | null;
  setIssue: (i: Issue | null) => void;
  onPick?: (recipeId: string) => void;
  onChooseOther?: () => void;
  onReturn: () => void;
  leaveOut: { label: string; onRemove: () => void };
  onBack: () => void;
}) {
  const [open, setOpen] = useState(false);
  const name = sensorNames(full).name;
  const ident = full.identification;
  const others = offered.filter((o) => o.recipe_id !== full.recipe_id).map((o) => recipe(o.recipe_id));
  const alike = lookAlikeNote(full);
  const qId = useId();
  const headRef = useRef<HTMLHeadingElement>(null);
  const rowsRef = useRef<HTMLUListElement>(null);
  const lastIssue = useRef<Issue | null>(null);
  const issues: Array<{ id: Issue; title: string; sub: string; icon: ReactNode }> = [
    ...(full.terminals.length > 0 ? [{ id: "labels" as const, title: "Different pin labels", sub: "The markings on my sensor are different.", icon: <CircuitBoard aria-hidden="true" /> }] : []),
    ...(ident ? [{ id: "looks" as const, title: "It looks different", sub: "The shape or connectors don't match.", icon: <Scan aria-hidden="true" /> }] : []),
    ...(full.supply_rail ? [{ id: "power" as const, title: "Different power requirements", sub: "I'm not sure about the voltage.", icon: <Zap aria-hidden="true" /> }] : []),
    ...(ident || full.reference_hardware.length > 0 ? [{ id: "unsure" as const, title: "I'm not sure which sensor I have", sub: "Help me identify it.", icon: <Search aria-hidden="true" /> }] : []),
  ];
  const choose = (i: Issue) => {
    lastIssue.current = i;
    setIssue(i);
    requestAnimationFrame(() => headRef.current?.focus());
  };
  const back = () => {
    setIssue(null);
    requestAnimationFrame(() => rowsRef.current?.querySelector<HTMLElement>(`[data-issue="${lastIssue.current}"]`)?.focus());
  };
  const current = issues.find((i) => i.id === issue);

  return (
    <details
      className="ref-help ref-differ"
      data-differ
      open={open}
      onToggle={(e) => {
        const now = e.currentTarget.open;
        if (now === open) return;
        setOpen(now);
        if (!now) setIssue(null);
      }}
    >
      <summary><CircleHelp aria-hidden="true" className="ref-differ__icon" /> Mine looks different</summary>
      <div className="ref-differ__body">
        {!current ? (
          <>
            <p id={qId} className="ref-differ__q">What's different about your sensor?</p>
            <ul className="ref-issues" aria-labelledby={qId} ref={rowsRef}>
              {issues.map((i) => (
                <li key={i.id}>
                  <button type="button" className="ref-issue" data-issue={i.id} onClick={() => choose(i.id)}>
                    <span className="ref-issue__icon">{i.icon}</span>
                    <span className="ref-issue__text"><strong className="ref-issue__title">{i.title}</strong><span className="ref-issue__sub">{i.sub}</span></span>
                    <ChevronRight aria-hidden="true" className="ref-issue__go" />
                  </button>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <section className="ref-issuepanel" data-issue-panel={current.id} aria-labelledby={`${qId}-h`}>
            <button type="button" className="ref-textbutton ref-issuepanel__back" onClick={back}><ChevronLeft aria-hidden="true" /> Other differences</button>
            <h3 id={`${qId}-h`} ref={headRef} tabIndex={-1} className="ref-issuepanel__title"><span className="ref-issue__icon">{current.icon}</span> {current.title}</h3>

            {current.id === "labels" && <PinLabels full={full} name={name} m={m} others={others} onPick={onPick} />}

            {current.id === "looks" && ident && (
              <>
                <p className="ref-issuepanel__lead"><strong>The supported {name}:</strong> {ident.recognition}</p>
                <p className="ngds-helper">Connects by {ident.connectors.join(" and ").toLowerCase()}.</p>
                {alike && <p data-lookalike>{alike}</p>}
                {others.length > 0 && onPick ? (
                  <PickGrid
                    legend={<span className="ref-issuepanel__sub">Other supported sensors for {lowerFirst(m)}</span>}
                    name={`alt-${full.recipe_id}`}
                    size="compact"
                    value=""
                    onChange={onPick}
                    options={others.map((o) => ({ value: o.recipe_id, label: sensorNames(o).name, detail: sensorNames(o).type, art: recipeArt(o.recipe_id) }))}
                  />
                ) : (
                  <p>{name} is the only sensor NodeGarden supports for {lowerFirst(m)} in Standard setup{excluded.length > 0 ? `; ${excluded.map((e) => e.display_name).join(", ")} isn't part of it` : ""}.</p>
                )}
                <p className="ngds-helper">A similar look never makes two sensors the same: labels and the model decide.</p>
              </>
            )}

            {current.id === "power" && (
              <>
                <dl className="ref-facts" data-power>
                  <dt>Needs</dt><dd>{full.supply_rail === "3v3" ? "Works from 3.3 V" : `Works from ${full.supply_rail}`}</dd>
                  {full.supply_rail === "3v3" && <><dt>Not supported</dt><dd>A module that only works from 5 V</dd></>}
                </dl>
                {full.supply_rail === "3v3" && <p>Your board powers it from its 3.3 V pin, so a 5 V-only module wouldn't get the supply it needs, even if it looks the same.</p>}
                <p className="ngds-helper">Check the voltage printed near its power pin, or the product listing. It has to include 3.3 V.</p>
                {(() => {
                  const otherRail = others.filter((o) => o.supply_rail !== full.supply_rail);
                  return otherRail.length > 0 && onChooseOther
                    ? <p>{otherRail.map((o) => sensorNames(o).name).join(", ")} {otherRail.length === 1 ? "runs" : "run"} from a different supply. <button type="button" className="ref-textbutton" onClick={onChooseOther}>See other sensors</button></p>
                    : <p data-no-alternative>None of the sensors NodeGarden supports for {lowerFirst(m)} {offered.length > 1 ? "run" : "runs"} from 5 V only.</p>;
                })()}
              </>
            )}

            {current.id === "unsure" && <WhereToLook full={full} name={name} alike={alike} evidence={evidence} />}

            <div className="ref-issuepanel__end" data-outcomes>
              <button type="button" className="ref-textbutton ref-issuepanel__return" data-return onClick={() => { setIssue(null); setOpen(false); onReturn(); }}>
                Mine matches after all: back to {name}
              </button>
              <p className="ref-issuepanel__nomatch"><strong>Still doesn't match?</strong> We couldn't safely match your sensor. You can leave this measurement out for now and add it later.</p>
              <LeaveOut label={leaveOut.label} onRemove={leaveOut.onRemove} onBack={onBack} />
            </div>
          </section>
        )}
      </div>
    </details>
  );
}

/**
 * The supported label names, one row per connection, with the catalog's
 * aliases. Names only: nothing here says where a pin sits or in which
 * order. Wire colours are not labels and are said to be unreliable.
 */
function PinLabels({ full, name, m, others, onPick }: { full: SensorRecipe; name: string; m: string; others: SensorRecipe[]; onPick?: (recipeId: string) => void }) {
  const unmarked = (full.identification?.terminal_patterns ?? []).filter((p) => patternKind(p) === "unmarked");
  const main = full.terminals.filter((t) => t.required);
  const extra = full.terminals.filter((t) => !t.required && (t.role === "address_select" || t.role === "unused"));
  const colours = wireColourNote(full);
  const labelsOf = (o: SensorRecipe) => o.terminals.filter((t) => t.required).map((t) => t.label);
  if (unmarked.length > 0) {
    return (
      <>
        <p className="ref-issuepanel__lead">The supported {name} has {unmarked.join(" or ")}: there are no labels to compare.</p>
        {main.map((t) => t.note).filter(Boolean).slice(0, 1).map((n) => <p key={n} className="ngds-helper">{n}</p>)}
      </>
    );
  }
  return (
    <>
      <p className="ref-issuepanel__lead">The supported {name} uses these label names. Yours should show one name from each row.</p>
      <ul className="ref-pinlabels" data-pinlabels>
        {main.map((t) => {
          const words = [t.label, ...t.alt_labels.filter((a) => !WIRE_COLOUR.test(a) && !/either/i.test(a))];
          return (
            <li key={t.label} data-role={t.role}>
              <span className="ref-pinlabels__role">{ROLE[t.role] ?? t.role}</span>
              <span className="ref-pinlabels__names">{words.map((w) => <span key={w} className="ref-pinchip">{w}</span>)}</span>
            </li>
          );
        })}
      </ul>
      {extra.length > 0 && <p className="ngds-helper">Some versions also have {extra.map((t) => t.label).join(" and ")}. NodeGarden leaves {extra.length > 1 ? "them" : "it"} unconnected.</p>}
      <p className="ngds-helper">These are label names, not positions on the board.</p>
      {colours && <p className="ngds-helper">{colours}</p>}
      {others.length > 0 && onPick && (
        <div className="ref-issuepanel__alts" data-label-alternatives>
          <p className="ref-issuepanel__sub">Other supported sensors for {lowerFirst(m)}</p>
          <ul className="ref-altlist">
            {others.map((o) => (
              <li key={o.recipe_id}>
                <span><strong>{sensorNames(o).name}</strong> <span className="ngds-helper">({lowerFirst(sensorNames(o).type)})</span>: <span className="ref-mono">{labelsOf(o).join(" ")}</span></span>
                <button type="button" className="ref-textbutton" onClick={() => onPick(o.recipe_id)}>Review {sensorNames(o).name}<span className="ngds-sr-only"> ({sensorNames(o).type})</span></button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

/** Where to find the model, and what sets this one apart: all from the catalog. */
function WhereToLook({ full, name, alike, evidence }: { full: SensorRecipe; name: string; alike: string | null; evidence: Evidence }) {
  const terms = [...new Set([...(/^[A-Z]+\d/.test(name) ? [name] : []), ...full.reference_hardware.map((h) => h.model)])];
  const chip = detectionSupports(full, evidence) && !contradictingEvidence(full, evidence);
  return (
    <>
      {terms.length > 0 && <p className="ref-issuepanel__lead">Look for <span className="ref-mono">{terms.join("  or  ")}</span>.</p>}
      {chip && <p className="ngds-helper">Your node already identified its {full.interpretation.device_type.toUpperCase()} chip: you only need to check the board it sits on.</p>}
      <ul className="ref-where" data-where>
        <li><Tag aria-hidden="true" /><span><strong>On the sensor</strong>Markings on the board, the chip or the probe's cable.</span></li>
        <li><Package aria-hidden="true" /><span><strong>Packaging</strong>The model name on the bag or box.</span></li>
        <li><Store aria-hidden="true" /><span><strong>Product listing</strong>The page of the shop you bought it from.</span></li>
        <li><FileText aria-hidden="true" /><span><strong>Manufacturer documentation</strong>The datasheet or product page.</span></li>
      </ul>
      {full.identification && <p><strong>What sets {name} apart:</strong> {full.identification.recognition}</p>}
      {alike && <p data-lookalike>{alike}</p>}
      {full.reference_hardware.length > 0 && (
        <p data-references className="ngds-helper">
          The catalog lists {full.reference_hardware.map((h) => `${h.manufacturer} ${h.model} (${h.role === "verified_reference" ? "verified reference" : "documented example"})`).join(" and ")}. A similar name or look doesn't make another module electrically the same.
        </p>
      )}
    </>
  );
}

function InstanceConfirm({ instanceKey, index, count, added, r, evidence, update, onConfirm, m, offered, excluded, onPick, onChooseOther, leaveOut, onBack }: {
  instanceKey: string;
  index: number;
  count: number;
  added: boolean;
  r: Resolution;
  evidence: Evidence;
  update: (r: Resolution) => void;
  onConfirm: (r: Resolution) => void;
  m: string;
  offered: ReturnType<typeof offeredRecipes>;
  excluded: ReturnType<typeof notInStandard>;
  onPick?: (recipeId: string) => void;
  onChooseOther?: () => void;
  leaveOut: { label: string; onRemove: () => void };
  onBack: () => void;
}) {
  const instance = r.instances.find((i) => i.key === instanceKey)!;
  const full = recipe(instance.recipeId);
  // The claim follows from this node's evidence; the person never picks an identification method.
  const claim = confirmationClaim(full, evidence);
  const conflict = contradictingEvidence(full, evidence);
  // Every claim this instance needs, each bound to this instance, claim and compatibility inputs (model).
  const rows = claim ? requiredChecks(r, instanceKey, claim, evidence) : [];
  const fact = supplyFact(full);
  const colours = wireColourNote(full);
  const chip = full.interpretation.device_type.toUpperCase();
  const name = `${sensorNames(full).name}${count > 1 ? ` ${index + 1}` : ""}`;
  const qId = useId();
  const noteId = useId();
  const qRef = useRef<HTMLHeadingElement>(null);
  // A difference the person named: while it is open, this sensor can't be confirmed.
  const [issue, setIssue] = useState<Issue | null>(null);

  if (instance.match) {
    const auto = instance.match.method === "auto_detected";
    const fully = auto && detectionResolves(full, evidence);
    const how = r.installed?.some(i => i.key === instanceKey && i.match === instance.match)
      ? "recorded in the applied plan" : fully ? "identified by your node: nothing to confirm"
      : auto ? "chip identified by your node, board details confirmed by you"
        : instance.match.method === "exact_reference" ? `as ${instance.match.manufacturer} ${instance.match.model}, board details confirmed by you`
          : "by its shape and board details, confirmed by you";
    return (
      <div className="ref-confirmed" data-instance={instanceKey}>
        <p><CircleCheck aria-hidden="true" className="ref-inline-icon" /> <strong>{name}</strong> {how}.</p>
        <div className="ref-actions">
          {!fully && <button type="button" className="ref-textbutton" onClick={() => update(unconfirmInstance(r, instanceKey))}>Check again</button>}
          {count > 1 && <button type="button" className="ref-textbutton" onClick={leaveOut.onRemove}>Remove this sensor</button>}
        </div>
      </div>
    );
  }

  if (conflict || !claim || rows.length === 0) {
    return (
      <div className="ref-identify" data-instance={instanceKey}>
        {conflict
          ? <StateNotice kind="partial" title="Your node reported a different chip" live={false}>{conflict}</StateNotice>
          : <StateNotice kind="info" title="Can't be identified here" live={false}>Nothing available here tells this hardware apart. We couldn't safely match your sensor. You can leave this measurement out for now and add it later.</StateNotice>}
        <LeaveOut label={leaveOut.label} onRemove={leaveOut.onRemove} onBack={onBack} />
      </div>
    );
  }

  const detected = claim.method === "auto_detected";
  return (
    <section className="ref-identify" data-instance={instanceKey} data-issue-open={issue ?? undefined} aria-labelledby={qId}>
      <h2 id={qId} ref={qRef} tabIndex={-1} className="ref-identify__q">{count > 1 ? `Does ${name} match your sensor?` : "Does this match your sensor?"}</h2>
      <p className="ref-identify__lead">{detected ? `Your node identified its ${chip} chip. Check the board it sits on against these details.` : "Check your sensor against these details before continuing."}</p>
      {detected && (
        <p className="ref-identify__established" data-established="chip">
          <ScanSearch aria-hidden="true" /> <span><strong>{chip} chip</strong> identified by your node</span>
        </p>
      )}
      <ul className="ref-claims" data-claims>
        {rows.map((c) => (
          <li key={c.id} data-claim={c.kind}>
            <span className="ref-claims__icon">{CLAIM_ICON[c.kind]}</span>
            <span className="ref-claims__text">
              <strong className="ref-claims__title">{c.title}</strong>
              <span className={c.kind === "labels" ? "ref-claims__detail ref-mono" : "ref-claims__detail"}>{c.detail}</span>
            </span>
          </li>
        ))}
      </ul>
      {fact && <p className="ngds-helper" data-supply="none">{fact}</p>}
      {colours && <p className="ngds-helper" data-wire-colours>{colours}</p>}
      <MineLooksDifferent
        full={full}
        m={m}
        offered={offered}
        excluded={excluded}
        evidence={evidence}
        issue={issue}
        setIssue={setIssue}
        onPick={onPick}
        onChooseOther={onChooseOther}
        onReturn={() => requestAnimationFrame(() => qRef.current?.focus())}
        leaveOut={leaveOut}
        onBack={onBack}
      />
      {issue === null ? (
        <>
          <p id={noteId} className="ref-identify__note">Confirm only if the details above match your sensor.</p>
          <Button variant="primary" block aria-describedby={noteId} onClick={() => onConfirm(confirmPresented(r, instanceKey, claim, rows.map((c) => c.id), evidence))}>
            {count > 1 ? `Confirm ${name}` : "Confirm sensor"}
          </Button>
        </>
      ) : (
        <p className="ref-identify__held" data-confirm-held>You said yours is different, so it can't be confirmed as {name} yet. Go back to it above if it matches after all.</p>
      )}
      {count > 1 && <button type="button" className="ref-textbutton" data-remove-instance onClick={leaveOut.onRemove}>{added ? "Cancel adding this sensor" : "Remove this sensor"}</button>}
    </section>
  );
}
