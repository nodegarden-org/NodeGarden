/** One immutable catalogue per wizard. Only the Hub defines the available sensors. */
import type { MeasurementOption, SensorRecipe } from "../../../api/sensorRecipes";
import type { PlannedDeviceRequest } from "../../../api/wiringPlan";

export type DiscoveryEvidence = { i2c: readonly string[]; onewire: Readonly<Record<string, readonly string[]>> };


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

export type IdentityMethod = { value: MatchMethod; label: string; description: string };

/** A claim as one presentable row: the statement answered, and how it is shown. */
type ClaimRow = { label: string; kind: ClaimKind; title: string; detail: string };

/**
 * What a catalog terminal pattern describes (P3-OE3): labels printed on
 * the board, unmarked wires, or wire colours. Wire colours are not
 * printed labels and never establish which wire is which.
 */
export type PatternKind = "printed" | "unmarked" | "wire_colours";

export type HardwareState =
  | { kind: "choose" }
  | { kind: "suggested"; name: string }
  | { kind: "confirmed"; name: string; count: number }
  | { kind: "not_matched" };

/**
 * A selected tile's hardware action (P3-OE3 final), from the resolution
 * and this node's evidence:
 *  - detected: the node's evidence alone resolved the sensor (nothing to
 *    confirm; opening Focus is optional);
 *  - detected_pending: the chip is identified, the breakout and supply
 *    still need the person (never shown as resolved);
 *  - confirmed: confirmed by the person;
 *  - suggested: proposed, not confirmed; choose / not_matched as before.
 */
export type HardwareAction =
  | { kind: "choose" }
  | { kind: "suggested"; name: string }
  | { kind: "detected_pending"; name: string }
  | { kind: "detected"; name: string; count: number }
  | { kind: "confirmed"; name: string; count: number }
  | { kind: "not_matched" };

/* ---------------- Chip-identified sensors (P3-OE4 §3.3) ---------------- */

/**
 * A selected sensor whose IDENTITY this node's evidence already
 * establishes (its chip report), and which only waits for the breakout
 * compatibility the chip can't tell: printed labels and supply. The person
 * is not asked to confirm the identity again; these remaining claims are
 * collected while preparing the hardware, before any plan is requested.
 * Nothing here confirms anything: the confirmation is still
 * `confirmPresented` with exactly these checks (R1/R2 binding unchanged).
 */
export type ChipIdentified = { key: string; measurement: string; recipe: SensorRecipe; claim: HardwareClaim; checks: HardwareCheck[]; ordinal: number; copies: number };

export function sensorCatalog(MEASUREMENTS: readonly MeasurementOption[], RECIPES: readonly SensorRecipe[]) {
  function recipe(recipeId: string): SensorRecipe {
    const found = RECIPES.find(r => r.recipe_id === recipeId);
    if (!found) throw new Error("The sensor is missing from the catalogue.");
    return found;
  }
  function measurement(id: string): MeasurementOption {
    const found = MEASUREMENTS.find(m => m.measurement === id);
    if (!found) throw new Error("The measurement is missing from the catalogue.");
    return found;
  }

  const emptyResolution = (): Resolution => ({ selected: [], choices: {}, instances: [], seededFor: null, checked: [], serials: 0 });

  /* ---------------- Catalog questions ---------------- */

  /** Hardware the catalog offers for a measurement in Standard setup, given positive evidence. */
  function offeredRecipes(measurementId: string, evidence: DiscoveryEvidence): MeasurementOption["recipes"] {
    return measurement(measurementId).recipes.filter((r) => {
      if (r.support_level === "standard") return true;
      // Detected-only hardware is offered only on positive evidence from this node.
      if (r.support_level === "detected_only") return detectedTypes(evidence).includes(r.device_type);
      return false;
    });
  }

  /** Catalog options left out of Standard setup, named honestly. */
  function notInStandard(measurementId: string, evidence: DiscoveryEvidence) {
    return measurement(measurementId).recipes.filter((r) => !offeredRecipes(measurementId, evidence).some((o) => o.recipe_id === r.recipe_id));
  }

  /**
   * Device types this node positively reported. A OneWire family counts only
   * with at least one ROM: firmware always sends `onewire.ds18b20: []`
   * (discovery doesn't enumerate the bus), and an empty list detects nothing.
   */
  function detectedTypes(evidence: DiscoveryEvidence): string[] {
    return [...evidence.i2c, ...Object.entries(evidence.onewire).filter(([, roms]) => roms.length > 0).map(([type]) => type)];
  }

  /** Whether this node's positive evidence may back an `auto_detected` claim for a recipe. */
  function detectionSupports(r: SensorRecipe, evidence: DiscoveryEvidence): boolean {
    return r.match_methods.includes("auto_detected") && detectedTypes(evidence).includes(r.interpretation.device_type);
  }

  /**
   * Evidence on this node that contradicts a recipe: the node reported a
   * different chip of the same family (BMP280 reported, BME280 claimed).
   */
  function contradictingEvidence(r: SensorRecipe, evidence: DiscoveryEvidence): string | null {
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
  function lookAlikes(r: SensorRecipe): SensorRecipe[] {
    const profile = r.identification?.visual_profile;
    if (!profile) return [];
    return RECIPES.filter((o) => o.recipe_id !== r.recipe_id && o.identification?.visual_profile === profile && o.interpretation.device_type !== r.interpretation.device_type);
  }

  /**
   * The ways this person can establish WHICH hardware it is, given this
   * node's evidence. Visual matching is offered only when nothing in the
   * catalog looks the same; a contradicting chip report leaves no way.
   */
  function identityMethods(r: SensorRecipe, evidence: DiscoveryEvidence): IdentityMethod[] {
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
  function lookAlikeNote(r: SensorRecipe): string | null {
    const alike = lookAlikes(r);
    if (alike.length === 0) return null;
    return `A ${alike.map((a) => a.compatibility_class_name).join(" or ")} looks the same but is a different chip, so its shape, labels and voltage can't tell you which one you have. Your node's chip detection, or the model named on its packaging or datasheet, can.`;
  }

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
  function identityChecks(r: SensorRecipe, method: MatchMethod, model?: string): string[] {
    return identityRows(r, method, model).map((x) => x.label);
  }
  const WIRE_COLOUR = /^(red|black|yellow|white|green|blue|brown|orange|grey|gray|purple)$/i;
  function patternKind(pattern: string): PatternKind {
    if (/unmarked/i.test(pattern)) return "unmarked";
    const parts = pattern.split("/").map((p) => p.trim());
    return parts.length > 1 && parts.every((p) => WIRE_COLOUR.test(p)) ? "wire_colours" : "printed";
  }

  /** Printed label patterns only (what the person can read on the hardware). */
  function printedLabels(r: SensorRecipe): string[] {
    return (r.identification?.terminal_patterns ?? []).filter((p) => patternKind(p) === "printed");
  }

  /** A statement (not a confirmation) for wire colours the catalog lists. */
  function wireColourNote(r: SensorRecipe): string | null {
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
  function breakoutChecks(r: SensorRecipe): string[] {
    return breakoutRows(r).map((x) => x.label);
  }

  /** The checks a person confirms for a visual match, from the recipe itself. */
  function visualChecks(r: SensorRecipe): string[] {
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
  function supplyChecks(r: SensorRecipe): string[] {
    return supplyRows(r).map((x) => x.label);
  }

  /** A statement (not a confirmation) for parts that take no power. */
  function supplyFact(r: SensorRecipe): string | null {
    return r.supply_rail === null ? "Takes no power: a passive contact the board only reads." : null;
  }

  /** Recipe outputs the person did not ask for, disclosed without rewriting intent. */
  function unselectedOutputs(r: SensorRecipe, selected: readonly string[]): string[] {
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
  function requiredChecks(s: Resolution, key: string, claim: HardwareClaim, evidence: DiscoveryEvidence): HardwareCheck[] {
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
  function setCheck(s: Resolution, id: string, on: boolean): Resolution {
    const rest = s.checked.filter((x) => x !== id);
    return { ...s, checked: on ? [...rest, id] : rest };
  }

  /** The inputs a confirmed match was made against. */
  function matchBasis(i: PhysicalInstance, r: SensorRecipe, claim: HardwareClaim, evidence: DiscoveryEvidence): string {
    return JSON.stringify([identityBasis(i, r, claim, evidence), breakoutBasis(i, r)]);
  }

  /** Whether this instance's confirmation still answers its current inputs. */
  function matchHolds(i: PhysicalInstance, evidence: DiscoveryEvidence): boolean {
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
  function revalidate(s: Resolution, evidence: DiscoveryEvidence): Resolution {
    if (s.instances.every((i) => !i.match || matchHolds(i, evidence))) return s;
    const instances = s.instances.map((i) => (i.match && !matchHolds(i, evidence) ? { ...i, match: null } : i));
    return { ...s, instances, choices: recompute(s.choices, instances) };
  }

  const serialOf = (id: string): number | null => {
    try { return (JSON.parse(JSON.parse(id)[0]) as [number])[0]; } catch { return null; }
  };

  /* ---------------- Transitions ---------------- */

  function nextKey(instances: readonly PhysicalInstance[], recipeId: string): string {
    const used = instances.filter((i) => i.recipeId === recipeId).map((i) => Number(i.key.split("#")[1]) || 0);
    return `${recipeId}#${(used.length ? Math.max(...used) : 0) + 1}`;
  }

  /** A new physical instance with a fresh serial. */
  function addInstance(s: Resolution, recipeId: string): { s: Resolution; key: string } {
    const key = nextKey([...s.instances, ...(s.installed ?? [])], recipeId);
    const serial = s.serials + 1;
    return { s: { ...s, serials: serial, instances: [...s.instances, { key, serial, recipeId, match: null }] }, key };
  }

  function toggleMeasurement(s: Resolution, m: string): Resolution {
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
  function selectMeasurement(s: Resolution, m: string, evidence: DiscoveryEvidence): Resolution {
    if (s.selected.includes(m)) return s;
    const next = toggleMeasurement(s, m);
    const offered = offeredRecipes(m, evidence);
    if (offered.length !== 1 || contradictingEvidence(recipe(offered[0].recipe_id), evidence)) return next;
    return autoResolve(proposeRecipe(next, m, offered[0].recipe_id), evidence);
  }

  /** Recipes this node's positive evidence names, for the detection summary. */
  function detectedRecipes(evidence: DiscoveryEvidence): SensorRecipe[] {
    const types = detectedTypes(evidence);
    return RECIPES.filter((r) => types.includes(r.interpretation.device_type) && r.match_methods.includes("auto_detected"));
  }

  /**
   * One-time seeding from POSITIVE discovery evidence for this node. Empty
   * evidence seeds nothing. After seeding, the selection belongs to the
   * person: re-running with the same node is a no-op.
   */
  function seedFromDiscovery(s: Resolution, nodeId: string, evidence: DiscoveryEvidence): Resolution {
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
  function proposeRecipe(s: Resolution, m: string, recipeId: string, another = false): Resolution {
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
  function confirmInstance(s: Resolution, key: string, claim: HardwareClaim, evidence: DiscoveryEvidence): Resolution {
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
  function confirmationClaim(r: SensorRecipe, evidence: DiscoveryEvidence): HardwareClaim | null {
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
  function detectionResolves(r: SensorRecipe, evidence: DiscoveryEvidence): boolean {
    return detectionSupports(r, evidence) && !contradictingEvidence(r, evidence) && breakoutRows(r).length === 0;
  }

  /** Instances this node's evidence fully resolves are confirmed from detection; nothing else changes. */
  function autoResolve(s: Resolution, evidence: DiscoveryEvidence): Resolution {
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
  function confirmPresented(s: Resolution, key: string, claim: HardwareClaim, presented: readonly string[], evidence: DiscoveryEvidence): Resolution {
    const required = requiredChecks(s, key, claim, evidence).map((c) => c.id);
    if (required.length === 0 || presented.length !== required.length || !required.every((id) => presented.includes(id))) return s;
    const next = confirmInstance({ ...s, checked: [...s.checked.filter((id) => !required.includes(id)), ...required] }, key, claim, evidence);
    return next.instances.find((i) => i.key === key)?.match ? next : s;
  }

  /** "Check again": the confirmation is withdrawn, and so are this instance's earlier ticks. */
  function unconfirmInstance(s: Resolution, key: string): Resolution {
    const target = s.instances.find((i) => i.key === key);
    if (!target) return s;
    const instances = s.instances.map((i) => (i.key === key ? { ...i, match: null } : i));
    return { ...s, instances, checked: s.checked.filter((id) => serialOf(id) !== target.serial), choices: recompute(s.choices, instances) };
  }

  /** "Mine looks different": withdraw this measurement from Standard planning. Never a `custom` match. */
  function declineMeasurement(s: Resolution, m: string): Resolution {
    return prune({ ...s, choices: { ...s.choices, [m]: { status: "declined", instanceKeys: [] } } });
  }

  function markUncertain(s: Resolution, m: string): Resolution {
    return prune({ ...s, choices: { ...s.choices, [m]: { status: "uncertain", instanceKeys: [] } } });
  }

  /** Remove one physical copy (multi-instance). */
  function removeInstance(s: Resolution, key: string): Resolution {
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

  function resolutionComplete(s: Resolution): { complete: boolean; blocking: string[] } {
    const blocking = s.selected.filter((m) => !["confirmed", "declined"].includes(s.choices[m]?.status ?? "unresolved"));
    const anyConfirmed = s.selected.some((m) => s.choices[m]?.status === "confirmed");
    return { complete: blocking.length === 0 && anyConfirmed, blocking };
  }

  function confirmedInstances(s: Resolution): PhysicalInstance[] {
    const used = new Set(s.selected.filter((m) => s.choices[m]?.status === "confirmed").flatMap((m) => s.choices[m].instanceKeys));
    return s.instances.filter((i) => used.has(i.key) && i.match);
  }

  /** The physical-device request the Hub WiringPlanner receives. No pins, buses or drivers. */
  function plannerRequest(s: Resolution, intervals: Readonly<Record<string, number>>, defaultInterval = 30): PlannedDeviceRequest[] {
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
  function physicalSummary(s: Resolution): Array<{ key: string; recipe: SensorRecipe; answers: string[]; also: string[]; ordinal: number; copies: number }> {
    const confirmed = confirmedInstances(s);
    return confirmed.map((i) => {
      const r = recipe(i.recipeId);
      const answers = s.selected.filter((m) => s.choices[m]?.status === "confirmed" && s.choices[m].instanceKeys.includes(i.key));
      return { key: i.key, recipe: r, answers, also: unselectedOutputs(r, s.selected), ordinal: Number(i.key.split("#")[1]) || confirmed.filter(c => c.recipeId === i.recipeId).indexOf(i) + 1, copies: confirmed.filter((c) => c.recipeId === i.recipeId).length };
    });
  }

  const GROUPS: ReadonlyArray<{ id: string; label: string; measurements: readonly string[] }> = [
    { id: "air", label: "Air & Climate", measurements: ["air_temperature", "humidity", "air_pressure"] },
    { id: "water", label: "Water & Nutrients", measurements: ["water_temperature", "ph", "ec", "water_level_switch"] },
    { id: "soil", label: "Soil", measurements: ["soil_moisture"] },
    { id: "light", label: "Light", measurements: ["light"] },
  ];

  function groupOf(measurement: string): string {
    return GROUPS.find((g) => g.measurements.includes(measurement))?.label ?? "Other measurements";
  }

  /**
   * Up front: the catalog's common (primary) measurements plus `pinned`
   * ones, in catalog order. Explore: everything else, by group, in group
   * order; groups with nothing left are omitted.
   */
  function workspaceLayout(pinned: readonly string[]): { common: string[]; explore: Array<{ label: string; measurements: string[] }> } {
    const all = MEASUREMENTS.map((m) => m.measurement);
    const common = MEASUREMENTS.filter((m) => m.tier === "primary" || pinned.includes(m.measurement)).map((m) => m.measurement);
    const rest = all.filter((m) => !common.includes(m));
    const labels = [...GROUPS.map((g) => g.label), "Other measurements"];
    const explore = labels
      .map((label) => ({ label, measurements: rest.filter((m) => groupOf(m) === label) }))
      .filter((g) => g.measurements.length > 0);
    return { common, explore };
  }

  /** Selected measurements the common grid would not show by itself. */
  function selectedBeyondCommon(r: Resolution): string[] {
    return r.selected.filter((m) => MEASUREMENTS.find((x) => x.measurement === m)?.tier !== "primary");
  }

  function hardwareAction(r: Resolution, measurement: string, evidence: DiscoveryEvidence): HardwareAction {
    const state = hardwareState(r, measurement);
    if (state.kind !== "suggested" && state.kind !== "confirmed") return state;
    const instances = r.choices[measurement].instanceKeys.map((k) => r.instances.find((i) => i.key === k)).filter((i) => !!i);
    const full = recipe(instances[0].recipeId);
    if (state.kind === "confirmed") {
      return instances.every((i) => i.match?.method === "auto_detected" && detectionResolves(full, evidence)) ? { ...state, kind: "detected" } : state;
    }
    return detectionSupports(full, evidence) && !contradictingEvidence(full, evidence) ? { kind: "detected_pending", name: state.name } : state;
  }

  /** What a selected tile's hardware action says, from the resolution only. */
  function hardwareState(r: Resolution, measurement: string): HardwareState {
    const c = r.choices[measurement];
    if (!c || c.instanceKeys.length === 0) return c?.status === "declined" ? { kind: "not_matched" } : { kind: "choose" };
    const first = r.instances.find((i) => i.key === c.instanceKeys[0]);
    if (!first) return { kind: "choose" };
    const name = shortName(recipe(first.recipeId));
    if (c.status === "confirmed") return { kind: "confirmed", name, count: c.instanceKeys.length };
    return { kind: "suggested", name };
  }

  /**
   * Whether the workspace offers "+ Add another sensor" for this recipe
   * (final polish). The catalog has no instance-count field, so this reads
   * its resource facts: each copy must take its OWN exclusive input (an ADC
   * pin, a one-probe-per-pin OneWire pin, a digital input). A sensor on a
   * shared bus with fixed addresses (I2C) is not offered: the catalog lists
   * the addresses but nothing here establishes which one each module uses.
   * Offering is not permission: the planner still decides whether a free
   * input exists and refuses what doesn't fit.
   */
  const PER_COPY_INPUTS = ["adc_input", "onewire_bus", "digital_input"];
  function additionalInstanceSupport(r: SensorRecipe): boolean {
    const res = r.resource_requirements;
    return r.support_level === "standard"
      && res.some((q) => q.sharing === "exclusive" && PER_COPY_INPUTS.includes(q.kind))
      && !res.some((q) => q.sharing === "shared" && /_bus$/.test(q.kind));
  }

  /**
   * What still blocks wiring, per PHYSICAL sensor (final polish): every
   * selected instance without a confirmed match, counted once however many
   * outputs it serves, with the first selected measurement it answers (to
   * open its Focus); and selected measurements with no sensor at all.
   */
  function outstanding(r: Resolution): { instances: Array<{ key: string; measurement: string; recipe: SensorRecipe; ordinal: number; copies: number }>; noSensor: string[] } {
    const seen = new Set<string>();
    const instances: Array<{ key: string; measurement: string; recipe: SensorRecipe; ordinal: number; copies: number }> = [];
    const noSensor: string[] = [];
    for (const m of r.selected) {
      const c = r.choices[m];
      if (!c || c.status === "declined") continue;
      if (c.instanceKeys.length === 0) { noSensor.push(m); continue; }
      for (const key of c.instanceKeys) {
        const i = r.instances.find((x) => x.key === key);
        if (!i || i.match || seen.has(key)) continue;
        seen.add(key);
        instances.push({ key, measurement: m, recipe: recipe(i.recipeId), ordinal: c.instanceKeys.indexOf(key) + 1, copies: c.instanceKeys.length });
      }
    }
    return { instances, noSensor };
  }

  function chipIdentified(r: Resolution, evidence: DiscoveryEvidence): ChipIdentified[] {
    const out: ChipIdentified[] = [];
    const seen = new Set<string>();
    for (const m of r.selected) {
      const c = r.choices[m];
      if (!c || c.status === "declined" || c.status === "uncertain") continue;
      for (const key of c.instanceKeys) {
        const i = r.instances.find((x) => x.key === key);
        if (!i || i.match || seen.has(key)) continue;
        const rec = recipe(i.recipeId);
        if (!detectionSupports(rec, evidence) || contradictingEvidence(rec, evidence)) continue;
        const claim = confirmationClaim(rec, evidence);
        if (claim?.method !== "auto_detected") continue;
        const checks = requiredChecks(r, key, claim, evidence);
        // Only compatibility may remain: an identity row would mean the chip report doesn't settle it.
        if (checks.length === 0 || checks.some((x) => x.group !== "breakout")) continue;
        seen.add(key);
        out.push({ key, measurement: m, recipe: rec, claim, checks, ordinal: c.instanceKeys.indexOf(key) + 1, copies: c.instanceKeys.length });
      }
    }
    return out;
  }

  /**
   * Whether wiring PREPARATION may open before every sensor is confirmed:
   * everything selected is confirmed, left out, or chip-identified and
   * waiting only for its compatibility claims, and at least one sensor is
   * chip-identified (otherwise the ordinary complete-resolution path
   * applies). The planner is not asked until those claims are confirmed,
   * so no wiring instruction can exist in this state.
   */
  function preparationPending(r: Resolution, evidence: DiscoveryEvidence): boolean {
    const pending = chipIdentified(r, evidence);
    if (pending.length === 0) return false;
    const waiting = new Set(pending.map((p) => p.key));
    return r.selected.every((m) => {
      const c = r.choices[m];
      if (!c) return false;
      if (c.status === "confirmed" || c.status === "declined") return true;
      if (c.status === "uncertain" || c.instanceKeys.length === 0) return false;
      return c.instanceKeys.every((k) => waiting.has(k) || !!r.instances.find((i) => i.key === k)?.match);
    });
  }
  return { findRecipe: (id:string) => RECIPES.find(r => r.recipe_id === id), hasMeasurement: (id:string) => MEASUREMENTS.some(m => m.measurement === id), recipe, measurement, catalogMeasurement: measurement, emptyResolution, offeredRecipes, notInStandard, detectedTypes, detectionSupports, contradictingEvidence, lookAlikes, identityMethods, lookAlikeNote, identityChecks, patternKind, printedLabels, wireColourNote, breakoutChecks, visualChecks, supplyChecks, supplyFact, unselectedOutputs, requiredChecks, setCheck, matchBasis, matchHolds, revalidate, toggleMeasurement, selectMeasurement, detectedRecipes, seedFromDiscovery, proposeRecipe, confirmInstance, confirmationClaim, detectionResolves, autoResolve, confirmPresented, unconfirmInstance, declineMeasurement, markUncertain, removeInstance, resolutionComplete, confirmedInstances, plannerRequest, physicalSummary, GROUPS, groupOf, workspaceLayout, selectedBeyondCommon, shortName, hardwareAction, hardwareState, additionalInstanceSupport, outstanding, chipIdentified, preparationPending };
}

export type SensorCatalog = ReturnType<typeof sensorCatalog>;
  /** A short hardware name for tile actions: the chip for identified chips, otherwise the plain label. */
export function shortName(r: SensorRecipe): string {
    const type = r.interpretation.device_type;
    return /^[a-z]+\d+(?:[a-z]+\d+)*$/.test(type) ? type.toUpperCase() : r.beginner_label;
  }
