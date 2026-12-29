/**
 * Select & Resolve (UX W09C.05–06). Pure state over the catalog.
 *
 * The grower's intent is measurements; the plan's input is PHYSICAL
 * sensor instances. One BME280 instance answers air temperature, humidity
 * and pressure and is planned, wired and interval-set once. Two soil
 * probes are two instances. A BMP280 is never offered for humidity
 * because the catalog does not list it there.
 *
 * Every match is explicit: a proposal (only option, or positive
 * discovery evidence) is not a confirmation. A confirmation has two
 * separate parts:
 *  - IDENTITY: which hardware it is. It needs evidence that tells it
 *    apart from every catalog recipe it looks like. Where the catalog
 *    lists a look-alike with another chip (BME280 vs BMP280 share one
 *    visual profile), shape, generic labels and voltage cannot identify
 *    it: only the node's chip detection or the named model can.
 *  - COMPATIBILITY: that this breakout matches the recipe electrically
 *    (printed labels, supply). Detection names the chip, never the
 *    breakout, so these are still confirmed by the person.
 * A passive part with no supply rail takes no power: nothing to confirm.
 * Absence of detection proves nothing and seeds nothing.
 *
 * Evidence binding (P3-R2): every check the person ticks, and every
 * confirmation made from those ticks, is bound to what it answers: the
 * physical instance (a serial never reused, even when a removed sensor's
 * key comes back), the recipe and its version, the claimed method and
 * named model, the recipe's breakout and supply facts, and the node's
 * relevant chip reports. A tick for one model is not a tick for another;
 * when an input changes, only the evidence that depended on it stops
 * counting. This is kept here, not in the page.
 *
 * Single deliberate confirmation (P3-OE3 final): the page no longer asks
 * how the person knows or has them tick each claim. The claim follows
 * from the node's evidence (`confirmationClaim`), every claim it needs is
 * presented as a row, and one "Confirm sensor" answers exactly those rows
 * (`confirmPresented`), through the same bound checks. Detection that
 * names only the chip leaves the breakout and supply claims to the
 * person; only detection that leaves nothing to confirm resolves a sensor
 * by itself (`detectionResolves`, no catalog recipe today).
 */
import type { PlannedDeviceRequest } from "../../../src/api/wiringPlan";
import type { DiscoveryEvidence } from "../fixtures/discovery";
import { MEASUREMENTS, RECIPES, measurement, recipe, type MeasurementOption, type SensorRecipe } from "../fixtures/catalog";

export type MatchMethod = "auto_detected" | "exact_reference" | "visual_match";

/** What the person claims about one physical sensor: how they know, and (for a named model) which. */
export type HardwareClaim =
  | { method: "visual_match"; visualProfile: string }
  | { method: "exact_reference"; manufacturer: string; model: string }
  | { method: "auto_detected" };

/** A claim the person confirmed, with the inputs it was confirmed against (`basis`). */
export type ConfirmedMatch = HardwareClaim & { basis: string };

/**
 * One physical sensor the person has. Identity: `recipe#ordinal`, stable
 * and internal; `serial` is never reused, so evidence for a removed sensor
 * never transfers to a new one with the same key.
 */
export type PhysicalInstance = {
  key: string;
  serial: number;
  recipeId: string;
  match: ConfirmedMatch | null;
};

/**
 * One claim the person answers. Its id carries everything its answer
 * depends on. `label` is the full statement (and part of the id); `kind`,
 * `title` and `detail` present it as one compact row (P3-OE3 final).
 */
export type ClaimKind = "model" | "form" | "labels" | "wires" | "supply";
export type HardwareCheck = { id: string; label: string; group: "identity" | "breakout"; kind: ClaimKind; title: string; detail: string };

export type ChoiceStatus = "unresolved" | "proposed" | "confirmed" | "declined" | "uncertain";

export type MeasurementChoice = {
  status: ChoiceStatus;
  /** Physical instances that answer this measurement. */
  instanceKeys: readonly string[];
};

export type Resolution = {
  /** Selected measurements, in selection order. */
  selected: readonly string[];
  choices: Readonly<Record<string, MeasurementChoice>>;
  instances: readonly PhysicalInstance[];
  /** Node whose discovery evidence already seeded intent (once per node). */
  seededFor: string | null;
  /** Ids of the checks ticked and not yet used by a confirmation. */
  checked: readonly string[];
  /** Last instance serial handed out. */
  serials: number;
  /** Never recycle an installed instance key in an edit. */
  installed?: readonly PhysicalInstance[];
};

export const emptyResolution = (): Resolution => ({ selected: [], choices: {}, instances: [], seededFor: null, checked: [], serials: 0 });

/* ---------------- Catalog questions ---------------- */

/** Hardware the catalog offers for a measurement in Standard setup, given positive evidence. */
export function offeredRecipes(measurementId: string, evidence: DiscoveryEvidence): MeasurementOption["recipes"] {
  return measurement(measurementId).recipes.filter((r) => {
    if (r.support_level === "standard") return true;
    // Detected-only hardware is offered only on positive evidence from this node.
    if (r.support_level === "detected_only") return detectedTypes(evidence).includes(r.device_type);
    return false;
  });
}

/** Catalog options left out of Standard setup, named honestly. */
export function notInStandard(measurementId: string, evidence: DiscoveryEvidence) {
  return measurement(measurementId).recipes.filter((r) => !offeredRecipes(measurementId, evidence).some((o) => o.recipe_id === r.recipe_id));
}

/**
 * Device types this node positively reported. A OneWire family counts only
 * with at least one ROM: firmware always sends `onewire.ds18b20: []`
 * (discovery doesn't enumerate the bus), and an empty list detects nothing.
 */
export function detectedTypes(evidence: DiscoveryEvidence): string[] {
  return [...evidence.i2c, ...Object.entries(evidence.onewire).filter(([, roms]) => roms.length > 0).map(([type]) => type)];
}

/** Whether this node's positive evidence may back an `auto_detected` claim for a recipe. */
export function detectionSupports(r: SensorRecipe, evidence: DiscoveryEvidence): boolean {
  return r.match_methods.includes("auto_detected") && detectedTypes(evidence).includes(r.interpretation.device_type);
}

/**
 * Evidence on this node that contradicts a recipe: the node reported a
 * different chip of the same family (BMP280 reported, BME280 claimed).
 */
export function contradictingEvidence(r: SensorRecipe, evidence: DiscoveryEvidence): string | null {
  const types = detectedTypes(evidence);
  if (types.includes(r.interpretation.device_type)) return null;
  const reported = lookAlikes(r).find((o) => types.includes(o.interpretation.device_type));
  if (!reported) return null;
  const chip = reported.interpretation.device_type.toUpperCase();
  return `Your node identified a ${chip} by its chip ID. It looks the same as a ${r.interpretation.device_type.toUpperCase()}, but it is a different chip${reported.usage_constraints.length ? ` (${reported.usage_constraints[0].note.split(".")[0].toLowerCase()})` : ""}. NodeGarden can't set it up as this sensor. Choose the ${chip} where it is offered, or leave this out.`;
}

/**
 * Catalog recipes that look the same (one visual profile) but are a
 * different chip. Read from the catalog, never a frontend list.
 */
export function lookAlikes(r: SensorRecipe): SensorRecipe[] {
  const profile = r.identification?.visual_profile;
  if (!profile) return [];
  return RECIPES.filter((o) => o.recipe_id !== r.recipe_id && o.identification?.visual_profile === profile && o.interpretation.device_type !== r.interpretation.device_type);
}

export type IdentityMethod = { value: MatchMethod; label: string; description: string };

/**
 * The ways this person can establish WHICH hardware it is, given this
 * node's evidence. Visual matching is offered only when nothing in the
 * catalog looks the same; a contradicting chip report leaves no way.
 */
export function identityMethods(r: SensorRecipe, evidence: DiscoveryEvidence): IdentityMethod[] {
  if (contradictingEvidence(r, evidence)) return [];
  const alike = lookAlikes(r);
  const out: IdentityMethod[] = [];
  if (detectionSupports(r, evidence)) out.push({ value: "auto_detected", label: "My node detected it", description: "Your node read the chip's ID. That names the chip; you still check the breakout." });
  if (r.match_methods.includes("visual_match") && r.identification && alike.length === 0) out.push({ value: "visual_match", label: "It looks like this", description: "Compare the shape and the printed labels." });
  if (r.match_methods.includes("exact_reference") && r.reference_hardware.length) {
    out.push({
      value: "exact_reference",
      label: "I have this exact model",
      description: alike.length ? `Named on the packaging, listing or datasheet: ${r.reference_hardware.map((h) => `${h.manufacturer} ${h.model}`).join(" · ")}` : r.reference_hardware.map((h) => `${h.manufacturer} ${h.model}`).join(" · "),
    });
  }
  return out;
}

/** Why a look-alike can't be told apart by eye, from the catalog (null when nothing looks the same). */
export function lookAlikeNote(r: SensorRecipe): string | null {
  const alike = lookAlikes(r);
  if (alike.length === 0) return null;
  return `A ${alike.map((a) => a.compatibility_class_name).join(" or ")} looks the same but is a different chip, so its shape, labels and voltage can't tell you which one you have. Your node's chip detection, or the model named on its packaging or datasheet, can.`;
}

/** A claim as one presentable row: the statement answered, and how it is shown. */
type ClaimRow = { label: string; kind: ClaimKind; title: string; detail: string };

/** Identity claims per method: what tells THIS hardware apart. A named model is named in its claim. */
function identityRows(r: SensorRecipe, method: MatchMethod, model?: string, title = "Model"): ClaimRow[] {
  if (method === "visual_match" && r.identification) {
    const form = r.identification.form_factor;
    return [{ label: `It looks like this: ${form}.`, kind: "form", title: "Its shape", detail: `${form}.` }];
  }
  if (method === "exact_reference") {
    const label = lookAlikes(r).length
      ? `Its packaging, listing or datasheet names ${model ?? "this model"}, not a ${lookAlikes(r).map((a) => a.interpretation.device_type.toUpperCase()).join(" or ")}.`
      : model ? `It is a ${model}.` : "It is this exact model.";
    return [{ label, kind: "model", title, detail: label }];
  }
  return [];
}

/** Identity checks per method: what tells THIS hardware apart. A named model is named in its check. */
export function identityChecks(r: SensorRecipe, method: MatchMethod, model?: string): string[] {
  return identityRows(r, method, model).map((x) => x.label);
}

/**
 * What a catalog terminal pattern describes (P3-OE3): labels printed on
 * the board, unmarked wires, or wire colours. Wire colours are not
 * printed labels and never establish which wire is which.
 */
export type PatternKind = "printed" | "unmarked" | "wire_colours";
const WIRE_COLOUR = /^(red|black|yellow|white|green|blue|brown|orange|grey|gray|purple)$/i;
export function patternKind(pattern: string): PatternKind {
  if (/unmarked/i.test(pattern)) return "unmarked";
  const parts = pattern.split("/").map((p) => p.trim());
  return parts.length > 1 && parts.every((p) => WIRE_COLOUR.test(p)) ? "wire_colours" : "printed";
}

/** Printed label patterns only (what the person can read on the hardware). */
export function printedLabels(r: SensorRecipe): string[] {
  return (r.identification?.terminal_patterns ?? []).filter((p) => patternKind(p) === "printed");
}

/** A statement (not a confirmation) for wire colours the catalog lists. */
export function wireColourNote(r: SensorRecipe): string | null {
  const colours = (r.identification?.terminal_patterns ?? []).filter((p) => patternKind(p) === "wire_colours");
  if (colours.length === 0) return null;
  return `Its wires are often ${colours.join(" or ")}. Colours vary between makers and aren't printed labels, so they don't tell you which wire is which.`;
}

/** Breakout compatibility a detection or a model name can't prove: labels and supply, as rows. */
function breakoutRows(r: SensorRecipe): ClaimRow[] {
  const patterns = r.identification?.terminal_patterns ?? [];
  const unmarkedWires = patterns.filter((p) => patternKind(p) === "unmarked");
  const printed = printedLabels(r);
  const labels: ClaimRow[] = unmarkedWires.length
    ? [{ label: `It has ${unmarkedWires.join(" or ")}.`, kind: "wires", title: "Its wires", detail: `${unmarkedWires.join(" or ").replace(/^./, (c) => c.toUpperCase())}.` }]
    : printed.length ? [{ label: `Its printed labels read ${printed.join(" or ")}.`, kind: "labels", title: "Printed labels", detail: printed.join("  or  ") }] : [];
  return [...labels, ...supplyRows(r)];
}

/** Breakout compatibility a detection or a model name can't prove: labels and supply. */
export function breakoutChecks(r: SensorRecipe): string[] {
  return breakoutRows(r).map((x) => x.label);
}

/** The checks a person confirms for a visual match, from the recipe itself. */
export function visualChecks(r: SensorRecipe): string[] {
  return [...identityChecks(r, "visual_match"), ...breakoutChecks(r)];
}

/**
 * Supply compatibility a person confirms; a part without a supply rail
 * has none (it takes no power). This is what the sensor supports, not how
 * it is wired: nothing is connected before Guided Wiring (P3-OE3 final).
 */
function supplyRows(r: SensorRecipe): ClaimRow[] {
  if (r.supply_rail === null) return [];
  return r.supply_rail === "3v3"
    ? [{ label: "It works from a 3.3 V supply, not only 5 V.", kind: "supply", title: "3.3 V compatible", detail: "It works from 3.3 V. You connect it to the board's 3V3 pin in the next step." }]
    : [{ label: `It works from ${r.supply_rail}.`, kind: "supply", title: `${r.supply_rail} compatible`, detail: `It works from ${r.supply_rail}.` }];
}

/** Supply checks a person confirms; a part without a supply rail has none (it takes no power). */
export function supplyChecks(r: SensorRecipe): string[] {
  return supplyRows(r).map((x) => x.label);
}

/** A statement (not a confirmation) for parts that take no power. */
export function supplyFact(r: SensorRecipe): string | null {
  return r.supply_rail === null ? "Takes no power: a passive contact the board only reads." : null;
}

/** Recipe outputs the person did not ask for, disclosed without rewriting intent. */
export function unselectedOutputs(r: SensorRecipe, selected: readonly string[]): string[] {
  return r.provides.map((p) => p.measurement).filter((m) => !selected.includes(m));
}

/* ---------------- Evidence binding (P3-R2) ---------------- */

const modelName = (claim: HardwareClaim) => (claim.method === "exact_reference" ? `${claim.manufacturer} ${claim.model}` : undefined);

/** The node's chip reports that bear on this recipe: its own chip, or a look-alike's. */
function relevantReports(r: SensorRecipe, evidence: DiscoveryEvidence): string[] {
  const types = new Set([r.interpretation.device_type, ...lookAlikes(r).map((a) => a.interpretation.device_type)]);
  return detectedTypes(evidence).filter((t) => types.has(t)).sort();
}

/** Inputs an identity answer depends on: instance, recipe, method, named model or profile, chip reports. */
function identityBasis(i: PhysicalInstance, r: SensorRecipe, claim: HardwareClaim, evidence: DiscoveryEvidence): string {
  const named = claim.method === "exact_reference" ? [claim.manufacturer, claim.model] : claim.method === "visual_match" ? [claim.visualProfile] : [];
  return JSON.stringify([i.serial, "identity", r.recipe_id, r.recipe_version, claim.method, named, relevantReports(r, evidence)]);
}

/** Inputs a breakout answer depends on: instance, recipe, printed labels, supply. Not the model or method. */
function breakoutBasis(i: PhysicalInstance, r: SensorRecipe): string {
  return JSON.stringify([i.serial, "breakout", r.recipe_id, r.recipe_version, r.identification?.terminal_patterns ?? [], r.supply_rail]);
}

function claimAllowed(r: SensorRecipe, claim: HardwareClaim, evidence: DiscoveryEvidence): boolean {
  if (!identityMethods(r, evidence).some((m) => m.value === claim.method)) return false;
  if (claim.method === "exact_reference") return r.reference_hardware.some((h) => h.manufacturer === claim.manufacturer && h.model === claim.model);
  if (claim.method === "visual_match") return r.identification?.visual_profile === claim.visualProfile;
  return true;
}

/**
 * The checks this claim needs for this instance on this node, each with an
 * id bound to its own inputs. None when the claim can't identify it here.
 */
export function requiredChecks(s: Resolution, key: string, claim: HardwareClaim, evidence: DiscoveryEvidence): HardwareCheck[] {
  const i = s.instances.find((x) => x.key === key);
  if (!i) return [];
  const r = recipe(i.recipeId);
  if (!claimAllowed(r, claim, evidence)) return [];
  const id = identityBasis(i, r, claim, evidence);
  const fit = breakoutBasis(i, r);
  return [
    ...identityRows(r, claim.method, modelName(claim), claim.method === "exact_reference" ? claim.model : undefined).map((row) => ({ ...row, id: JSON.stringify([id, row.label]), group: "identity" as const })),
    ...breakoutRows(r).map((row) => ({ ...row, id: JSON.stringify([fit, row.label]), group: "breakout" as const })),
  ];
}

/** Tick or untick one check (by its bound id). */
export function setCheck(s: Resolution, id: string, on: boolean): Resolution {
  const rest = s.checked.filter((x) => x !== id);
  return { ...s, checked: on ? [...rest, id] : rest };
}

/** The inputs a confirmed match was made against. */
export function matchBasis(i: PhysicalInstance, r: SensorRecipe, claim: HardwareClaim, evidence: DiscoveryEvidence): string {
  return JSON.stringify([identityBasis(i, r, claim, evidence), breakoutBasis(i, r)]);
}

/** Whether this instance's confirmation still answers its current inputs. */
export function matchHolds(i: PhysicalInstance, evidence: DiscoveryEvidence): boolean {
  if (!i.match) return false;
  const r = recipe(i.recipeId);
  const { basis, ...claim } = i.match;
  return claimAllowed(r, claim as HardwareClaim, evidence) && basis === matchBasis(i, r, claim as HardwareClaim, evidence);
}

/**
 * The resolution against this node's CURRENT evidence: a confirmation
 * whose inputs changed (a contradicting chip report, a detection gone)
 * no longer counts; every other answer is kept.
 */
export function revalidate(s: Resolution, evidence: DiscoveryEvidence): Resolution {
  if (s.instances.every((i) => !i.match || matchHolds(i, evidence))) return s;
  const instances = s.instances.map((i) => (i.match && !matchHolds(i, evidence) ? { ...i, match: null } : i));
  return { ...s, instances, choices: recompute(s.choices, instances) };
}

const serialOf = (id: string): number | null => {
  try { return (JSON.parse(JSON.parse(id)[0]) as [number])[0]; } catch { return null; }
};

/* ---------------- Transitions ---------------- */

function nextKey(instances: readonly PhysicalInstance[], recipeId: string): string {
  const used = instances.filter((i) => i.recipeId === recipeId).map((i) => Number(i.key.split("#")[1]));
  return `${recipeId}#${(used.length ? Math.max(...used) : 0) + 1}`;
}

/** A new physical instance with a fresh serial. */
function addInstance(s: Resolution, recipeId: string): { s: Resolution; key: string } {
  const key = nextKey([...s.instances, ...(s.installed ?? [])], recipeId);
  const serial = s.serials + 1;
  return { s: { ...s, serials: serial, instances: [...s.instances, { key, serial, recipeId, match: null }] }, key };
}

export function toggleMeasurement(s: Resolution, m: string): Resolution {
  if (s.selected.includes(m)) {
    const choices = { ...s.choices };
    delete choices[m];
    const selected = s.selected.filter((x) => x !== m);
    return prune({ ...s, selected, choices });
  }
  return { ...s, selected: [...s.selected, m], choices: { ...s.choices, [m]: { status: "unresolved", instanceKeys: [] } } };
}

/**
 * Select a measurement from the grid (P3-OE3). Intent only: it never
 * confirms hardware. Where the catalog offers exactly one supported
 * candidate here and nothing on this node contradicts it, that candidate
 * is PROPOSED (an existing physical sensor of that recipe is reused, as
 * in `proposeRecipe`). A reused sensor that was already confirmed answers
 * this measurement too; nothing new is confirmed by selecting.
 */
export function selectMeasurement(s: Resolution, m: string, evidence: DiscoveryEvidence): Resolution {
  if (s.selected.includes(m)) return s;
  const next = toggleMeasurement(s, m);
  const offered = offeredRecipes(m, evidence);
  if (offered.length !== 1 || contradictingEvidence(recipe(offered[0].recipe_id), evidence)) return next;
  return autoResolve(proposeRecipe(next, m, offered[0].recipe_id), evidence);
}

/** Recipes this node's positive evidence names, for the detection summary. */
export function detectedRecipes(evidence: DiscoveryEvidence): SensorRecipe[] {
  const types = detectedTypes(evidence);
  return RECIPES.filter((r) => types.includes(r.interpretation.device_type) && r.match_methods.includes("auto_detected"));
}

/**
 * One-time seeding from POSITIVE discovery evidence for this node. Empty
 * evidence seeds nothing. After seeding, the selection belongs to the
 * person: re-running with the same node is a no-op.
 */
export function seedFromDiscovery(s: Resolution, nodeId: string, evidence: DiscoveryEvidence): Resolution {
  if (s.seededFor === nodeId) return s;
  let next: Resolution = { ...s, seededFor: nodeId };
  for (const type of detectedTypes(evidence)) {
    const r = MEASUREMENTS.flatMap((m) => m.recipes).find((o) => o.device_type === type && (o.support_level === "standard" || o.support_level === "detected_only"));
    if (!r) continue;
    const full = recipe(r.recipe_id);
    const added = addInstance(next, full.recipe_id);
    next = added.s;
    const key = added.key;
    for (const p of full.provides) {
      if (!next.selected.includes(p.measurement)) next = { ...next, selected: [...next.selected, p.measurement] };
      next = { ...next, choices: { ...next.choices, [p.measurement]: { status: "proposed", instanceKeys: [key] } } };
    }
  }
  // Only where detection alone resolves the recipe (none in today's catalog); otherwise a proposal.
  return autoResolve(next, evidence);
}

/**
 * Propose a recipe for a measurement. A multi-output recipe already
 * present is reused (one physical sensor), unless `another` asks for an
 * additional physical copy.
 */
export function proposeRecipe(s: Resolution, m: string, recipeId: string, another = false): Resolution {
  let next = s;
  let key = !another ? s.instances.find((i) => i.recipeId === recipeId)?.key : undefined;
  if (!key) {
    const added = addInstance(s, recipeId);
    next = added.s;
    key = added.key;
  }
  const instances = next.instances;
  const current = s.choices[m];
  const keys = another && current ? [...current.instanceKeys.filter((k) => instances.find((i) => i.key === k)?.recipeId === recipeId), key] : [key];
  const status: ChoiceStatus = keys.every((k) => instances.find((i) => i.key === k)?.match) ? "confirmed" : "proposed";
  return prune({ ...next, choices: { ...s.choices, [m]: { status, instanceKeys: keys } } });
}

/**
 * The person confirmed one physical instance by its distinguishing
 * evidence. A method that can't identify it on this node (a visual match
 * of a look-alike, any claim against a contradicting chip report, a model
 * the recipe doesn't name) is refused here too, not only hidden in the
 * page. Every check this exact claim needs must be ticked FOR this claim:
 * a tick made for another model, method, instance or evidence doesn't
 * count. The ticks are used up by the confirmation.
 */
export function confirmInstance(s: Resolution, key: string, claim: HardwareClaim, evidence: DiscoveryEvidence): Resolution {
  const target = s.instances.find((i) => i.key === key);
  if (!target) return s;
  const r = recipe(target.recipeId);
  if (!claimAllowed(r, claim, evidence)) return s;
  if (!requiredChecks(s, key, claim, evidence).every((c) => s.checked.includes(c.id))) return s;
  const match: ConfirmedMatch = { ...claim, basis: matchBasis(target, r, claim, evidence) } as ConfirmedMatch;
  const instances = s.instances.map((i) => (i.key === key ? { ...i, match } : i));
  return { ...s, instances, checked: s.checked.filter((id) => serialOf(id) !== target.serial), choices: recompute(s.choices, instances) };
}

/* ---------------- Single deliberate confirmation (P3-OE3 final) ---------------- */

/**
 * The claim the page asks about, chosen from this node's evidence so the
 * person never picks an identification method:
 *  - the node's chip report, where it supports this recipe (identity is
 *    then established and never asked again);
 *  - the named model, where something in the catalog looks the same
 *    (shape and labels can't tell a BME280 from a BMP280);
 *  - the catalog's visual identification otherwise;
 *  - a single named model where the catalog gives nothing visual.
 * None when nothing available here identifies it (a contradicting chip
 * report, or no single answerable claim).
 */
export function confirmationClaim(r: SensorRecipe, evidence: DiscoveryEvidence): HardwareClaim | null {
  const methods = identityMethods(r, evidence).map((m) => m.value);
  const named = r.reference_hardware.length === 1 ? r.reference_hardware[0] : null;
  if (methods.includes("auto_detected")) return { method: "auto_detected" };
  if (lookAlikes(r).length) return methods.includes("exact_reference") && named ? { method: "exact_reference", manufacturer: named.manufacturer, model: named.model } : null;
  if (methods.includes("visual_match") && r.identification) return { method: "visual_match", visualProfile: r.identification.visual_profile };
  if (methods.includes("exact_reference") && named) return { method: "exact_reference", manufacturer: named.manufacturer, model: named.model };
  return null;
}

/**
 * Whether this node's evidence alone resolves the recipe: the chip report
 * identifies it AND the catalog leaves nothing for a person to confirm
 * (no breakout labels, no supply). No recipe in today's catalog qualifies:
 * firmware discovery reads only the Bosch chip ID (BME280 0x60, BMP280
 * 0x58), which names the chip and never the breakout or its supply.
 */
export function detectionResolves(r: SensorRecipe, evidence: DiscoveryEvidence): boolean {
  return detectionSupports(r, evidence) && !contradictingEvidence(r, evidence) && breakoutRows(r).length === 0;
}

/** Instances this node's evidence fully resolves are confirmed from detection; nothing else changes. */
export function autoResolve(s: Resolution, evidence: DiscoveryEvidence): Resolution {
  return s.instances.reduce((acc, i) => (!i.match && detectionResolves(recipe(i.recipeId), evidence) ? confirmInstance(acc, i.key, { method: "auto_detected" }, evidence) : acc), s);
}

/**
 * The person confirmed, with one deliberate action, exactly the claims the
 * page presented for this instance (`presented`: the ids of the rows
 * shown). Refused unless those are precisely the claims this instance,
 * recipe, claim and evidence need now: a row shown for another model,
 * method, instance or chip report, a row missing, or nothing to attest at
 * all confirms nothing. It answers those claims and confirms through
 * `confirmInstance`, so every R1/R2 binding rule still applies; ticks for
 * anything else are left as they are.
 */
export function confirmPresented(s: Resolution, key: string, claim: HardwareClaim, presented: readonly string[], evidence: DiscoveryEvidence): Resolution {
  const required = requiredChecks(s, key, claim, evidence).map((c) => c.id);
  if (required.length === 0 || presented.length !== required.length || !required.every((id) => presented.includes(id))) return s;
  const next = confirmInstance({ ...s, checked: [...s.checked.filter((id) => !required.includes(id)), ...required] }, key, claim, evidence);
  return next.instances.find((i) => i.key === key)?.match ? next : s;
}

/** "Check again": the confirmation is withdrawn, and so are this instance's earlier ticks. */
export function unconfirmInstance(s: Resolution, key: string): Resolution {
  const target = s.instances.find((i) => i.key === key);
  if (!target) return s;
  const instances = s.instances.map((i) => (i.key === key ? { ...i, match: null } : i));
  return { ...s, instances, checked: s.checked.filter((id) => serialOf(id) !== target.serial), choices: recompute(s.choices, instances) };
}

/** "Mine looks different": withdraw this measurement from Standard planning. Never a `custom` match. */
export function declineMeasurement(s: Resolution, m: string): Resolution {
  return prune({ ...s, choices: { ...s.choices, [m]: { status: "declined", instanceKeys: [] } } });
}

export function markUncertain(s: Resolution, m: string): Resolution {
  return prune({ ...s, choices: { ...s.choices, [m]: { status: "uncertain", instanceKeys: [] } } });
}

/** Remove one physical copy (multi-instance). */
export function removeInstance(s: Resolution, key: string): Resolution {
  const choices = Object.fromEntries(Object.entries(s.choices).map(([m, c]) => {
    const keys = c.instanceKeys.filter((k) => k !== key);
    return [m, keys.length === 0 && c.instanceKeys.length > 0 ? { status: "unresolved" as const, instanceKeys: [] } : { ...c, instanceKeys: keys }];
  }));
  return prune({ ...s, choices });
}

function recompute(choices: Resolution["choices"], instances: readonly PhysicalInstance[]): Resolution["choices"] {
  return Object.fromEntries(Object.entries(choices).map(([m, c]) => {
    if (c.status === "declined" || c.status === "uncertain" || c.instanceKeys.length === 0) return [m, c];
    const confirmed = c.instanceKeys.every((k) => instances.find((i) => i.key === k)?.match);
    return [m, { ...c, status: confirmed ? "confirmed" : "proposed" }];
  }));
}

/** Instances no measurement points at any more are dropped, with their ticks; keys stay stable otherwise. */
function prune(s: Resolution): Resolution {
  const used = new Set(Object.values(s.choices).flatMap((c) => c.instanceKeys));
  const instances = s.instances.filter((i) => used.has(i.key));
  const live = new Set(instances.map((i) => i.serial));
  const checked = s.checked.filter((id) => live.has(serialOf(id) ?? -1));
  return { ...s, instances, checked, choices: recompute(s.choices, instances) };
}

/* ---------------- Completion and planner request ---------------- */

export function resolutionComplete(s: Resolution): { complete: boolean; blocking: string[] } {
  const blocking = s.selected.filter((m) => !["confirmed", "declined"].includes(s.choices[m]?.status ?? "unresolved"));
  const anyConfirmed = s.selected.some((m) => s.choices[m]?.status === "confirmed");
  return { complete: blocking.length === 0 && anyConfirmed, blocking };
}

export function confirmedInstances(s: Resolution): PhysicalInstance[] {
  const used = new Set(s.selected.filter((m) => s.choices[m]?.status === "confirmed").flatMap((m) => s.choices[m].instanceKeys));
  return s.instances.filter((i) => used.has(i.key) && i.match);
}

/** The physical-device request the Hub WiringPlanner receives. No pins, buses or drivers. */
export function plannerRequest(s: Resolution, intervals: Readonly<Record<string, number>>, defaultInterval = 30): PlannedDeviceRequest[] {
  return confirmedInstances(s).map((i) => {
    const r = recipe(i.recipeId);
    const m = i.match!;
    return {
      instance_key: i.key,
      recipe_id: r.recipe_id,
      recipe_version: r.recipe_version,
      match_provenance: m.method === "visual_match"
        ? { match_method: "visual_match", visual_profile: m.visualProfile }
        : m.method === "exact_reference"
          ? { match_method: "exact_reference", reference: { manufacturer: m.manufacturer, model: m.model } }
          : { match_method: "auto_detected" },
      operational_settings: { interval_seconds: intervals[i.key] ?? defaultInterval },
    };
  });
}

/** Physical sensors in the request, each listed once with the measurements it answers. */
export function physicalSummary(s: Resolution): Array<{ key: string; recipe: SensorRecipe; answers: string[]; also: string[]; ordinal: number; copies: number }> {
  const confirmed = confirmedInstances(s);
  return confirmed.map((i) => {
    const r = recipe(i.recipeId);
    const answers = s.selected.filter((m) => s.choices[m]?.status === "confirmed" && s.choices[m].instanceKeys.includes(i.key));
    return { key: i.key, recipe: r, answers, also: unselectedOutputs(r, s.selected), ordinal: Number(i.key.split("#")[1]), copies: confirmed.filter((c) => c.recipeId === i.recipeId).length };
  });
}
