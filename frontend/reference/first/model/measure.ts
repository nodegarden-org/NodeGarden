/**
 * Select & Resolve workspace presentation (owner revision P3-OE3). Pure.
 *
 * Which measurements the workspace shows up front, and how the rest are
 * grouped under "Explore more measurements". Every measurement shown is
 * one the catalog lists; the groups only arrange them, and a measurement
 * no group names still appears (under "Other measurements"). Selected and
 * suggested measurements are kept up front once shown there, so a tile
 * never jumps away under the person's hand.
 */
import { MEASUREMENTS, recipe, type SensorRecipe } from "../fixtures/catalog";
import type { DiscoveryEvidence } from "../fixtures/discovery";
import { confirmationClaim, contradictingEvidence, detectionResolves, detectionSupports, requiredChecks, type HardwareCheck, type HardwareClaim, type Resolution } from "./resolve";

export const GROUPS: ReadonlyArray<{ id: string; label: string; measurements: readonly string[] }> = [
  { id: "air", label: "Air & Climate", measurements: ["air_temperature", "humidity", "air_pressure"] },
  { id: "water", label: "Water & Nutrients", measurements: ["water_temperature", "ph", "ec", "water_level_switch"] },
  { id: "soil", label: "Soil", measurements: ["soil_moisture"] },
  { id: "light", label: "Light", measurements: ["light"] },
];

export function groupOf(measurement: string): string {
  return GROUPS.find((g) => g.measurements.includes(measurement))?.label ?? "Other measurements";
}

/**
 * Up front: the catalog's common (primary) measurements plus `pinned`
 * ones, in catalog order. Explore: everything else, by group, in group
 * order; groups with nothing left are omitted.
 */
export function workspaceLayout(pinned: readonly string[]): { common: string[]; explore: Array<{ label: string; measurements: string[] }> } {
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
export function selectedBeyondCommon(r: Resolution): string[] {
  return r.selected.filter((m) => MEASUREMENTS.find((x) => x.measurement === m)?.tier !== "primary");
}

/** A short hardware name for tile actions: the chip for identified chips, otherwise the plain label. */
export function shortName(r: SensorRecipe): string {
  const type = r.interpretation.device_type;
  return /^[a-z]+\d+(?:[a-z]+\d+)*$/.test(type) ? type.toUpperCase() : r.beginner_label;
}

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

export function hardwareAction(r: Resolution, measurement: string, evidence: DiscoveryEvidence): HardwareAction {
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
export function hardwareState(r: Resolution, measurement: string): HardwareState {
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
export function additionalInstanceSupport(r: SensorRecipe): boolean {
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
export function outstanding(r: Resolution): { instances: Array<{ key: string; measurement: string; recipe: SensorRecipe; ordinal: number; copies: number }>; noSensor: string[] } {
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

export function chipIdentified(r: Resolution, evidence: DiscoveryEvidence): ChipIdentified[] {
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
export function preparationPending(r: Resolution, evidence: DiscoveryEvidence): boolean {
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
