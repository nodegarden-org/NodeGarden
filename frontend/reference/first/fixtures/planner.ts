/**
 * FIXTURE ADAPTER — authoritative wiring plans (UX W09C.10).
 *
 * `planner-output.json` is real Hub WiringPlanner output, generated and
 * drift-checked by `hub/tests/test_alpha_p3_reference_plans.py`. This
 * module only LOOKS UP the response for a request; it never computes a
 * pin, a net, a part or a fingerprint. A request without a fixture gets
 * an explicit reference-limitation answer, never a guessed plan.
 *
 * Board refusals come first, as in the planner (`_resolve_board` runs
 * before any request is read): an unknown board identity and a board
 * that is not Standard-plannable refuse whatever was asked for.
 *
 * Lookup is bound to the COMPLETE planner input that decides the plan:
 * the board profile AND its identity source (the hub puts `board`, with
 * its source, into the electrical projection, so a person-confirmed board
 * is a different input from a reported one), the electrical request
 * (recipe, version, instance key, match provenance) and the node's
 * discovery evidence for every claim it qualifies. A different input with
 * no recorded output is a reference limitation, never the nearest plan.
 *
 * Reading intervals are operational settings outside
 * the electrical projection (the `multi_interval_60` fixture proves the
 * fingerprint is unchanged), so the reference shows intervals from the
 * draft and never from a plan it did not request with them.
 */
import type { PlannedDeviceRequest, PlannerError, WiringPlan } from "../../../src/api/wiringPlan";
import { recipe } from "./catalog";
import plannerJson from "./planner-output.json";

export type Entry = {
  board_profile_id: string;
  board_identity_source: string;
  /** The node's discovery evidence the planner was given. */
  discovered: { i2c: string[]; onewire: Record<string, string[]> };
  request: PlannedDeviceRequest[];
  plan?: WiringPlan;
  refusal?: { errors: PlannerError[] };
};

export const PLANNER_FIXTURES = plannerJson as unknown as Record<string, Entry>;

export type PlannerResponse =
  | { kind: "plan"; plan: WiringPlan; fixture: string }
  | { kind: "refusal"; errors: PlannerError[]; fixture: string }
  /** Reference limitation, not a product state: no recorded planner output. */
  | { kind: "no_fixture" };

/** The electrical part of a request (no intervals), as a stable key. */
export function electricalKey(devices: readonly PlannedDeviceRequest[]): string {
  return JSON.stringify(
    [...devices]
      .sort((a, b) => a.instance_key.localeCompare(b.instance_key))
      .map((d) => [d.instance_key, d.recipe_id, d.recipe_version, d.match_provenance.match_method, d.match_provenance.visual_profile ?? null, d.match_provenance.reference ?? null]),
  );
}

/**
 * The hub checks an `auto_detected` claim, and any detected-only recipe,
 * against the node's own discovery evidence, so its answer depends on that
 * evidence: a recorded plan applies only when the evidence agrees for
 * every such claim.
 */
function sameDetection(entry: Entry, devices: readonly PlannedDeviceRequest[], evidence: { i2c: readonly string[] }): boolean {
  return devices
    .filter((d) => d.match_provenance.match_method === "auto_detected" || recipe(d.recipe_id).support_level === "detected_only")
    .every((d) => {
      const type = recipe(d.recipe_id).interpretation.device_type;
      return entry.discovered.i2c.includes(type) === evidence.i2c.includes(type);
    });
}

export function previewPlan(
  board: { profileId: string | null; source: string },
  devices: readonly PlannedDeviceRequest[],
  evidence: { i2c: readonly string[] } = { i2c: [] },
  entries: Record<string, Entry> = PLANNER_FIXTURES,
): PlannerResponse {
  if (board.source === "unknown" || !board.profileId) {
    return { kind: "refusal", errors: PLANNER_FIXTURES.refusal_unknown_board.refusal!.errors, fixture: "refusal_unknown_board" };
  }
  if (board.profileId === "bp_esp32cam") {
    return { kind: "refusal", errors: PLANNER_FIXTURES.refusal_esp32cam.refusal!.errors, fixture: "refusal_esp32cam" };
  }
  const key = electricalKey(devices);
  for (const [name, entry] of Object.entries(entries)) {
    if (name.startsWith("refusal_unknown") || name.startsWith("refusal_esp32cam")) continue;
    if (entry.board_profile_id !== board.profileId || entry.board_identity_source !== board.source) continue;
    if (electricalKey(entry.request) !== key || !sameDetection(entry, devices, evidence)) continue;
    if (entry.plan) return { kind: "plan", plan: entry.plan, fixture: name };
    if (entry.refusal) return { kind: "refusal", errors: entry.refusal.errors, fixture: name };
  }
  return { kind: "no_fixture" };
}

/** The request the planner fixtures were generated with, for reference shortcuts. */
export function fixtureRequest(name: string): PlannedDeviceRequest[] {
  return PLANNER_FIXTURES[name].request;
}

/**
 * The plan recorded for the same request on the 38-pin DevKit confirmed by
 * a person (`<fixture>@bp_devkit38`, real planner output). The fixture hub
 * uses it to decide whether its authored "board identity changed after
 * review" scenario has a recorded outcome. Null when none exists.
 */
export function boardChangedPlan(reviewedFixture: string): WiringPlan | null {
  return PLANNER_FIXTURES[`${reviewedFixture}@bp_devkit38`]?.plan ?? null;
}
