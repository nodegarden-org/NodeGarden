/**
 * Which wizard steps are actually finished, and where an arriving URL may land.
 *
 * The wizard keeps its step in the URL so browser Back moves between steps
 * rather than leaving the wizard. The answers, however, are local React state:
 * a name typed on the first screen lives nowhere but memory. A hard refresh
 * therefore separates the two — the URL still says `?step=review`, and the
 * state behind it is empty.
 *
 * What that produced, before this module existed
 * ----------------------------------------------
 * Review rendered with a blank Name and no Garden, and its Apply button was
 * ENABLED, because the only completeness it checked was the wiring plan — and
 * an empty selection needs no plan. Pressing it PATCHed the node before any
 * config was validated, so the node's name was silently replaced with an empty
 * string and its system assignment cleared. The config push that followed was
 * correctly refused by the hub, which meant the visible outcome was a
 * confusing validation error and the invisible one was data loss on a real
 * record.
 *
 * The fix is not a server-side wizard session. It is to stop treating the URL
 * as evidence that the steps before it were completed: a step is reachable
 * only when everything it depends on is answered, and otherwise the wizard
 * sends the user to the earliest step that still needs them.
 *
 * Deliberately pure and deliberately not the only guard. The hub stays the
 * final authority on what a config may contain; this is the defence that keeps
 * a half-filled wizard from asking it in the first place.
 */

export type Step =
  | "identify"
  | "assign"
  | "measure"
  | "hardware"
  | "wiring"
  | "camera"
  | "intervals"
  | "review"
  | "apply";

/**
 * Everything step completeness depends on, flattened.
 *
 * Flattened on purpose: each field mirrors the predicate the step's own
 * "Continue" button already uses, so the two cannot drift into disagreeing
 * about what "finished" means.
 */
export type ProgressState = {
  /** IdentifyStep: `data.name.trim().length > 0`. */
  name: string;
  /** AssignStep: `data.gardenId !== null`. */
  gardenId: string | null;
  /** MeasureStep: at least one measurement ticked. */
  selectedMeasurements: readonly string[];
  /**
   * This node is on the supported camera-only path AND the user explicitly took
   * it. Both halves are required — see `stepComplete` for why.
   */
  cameraOnly: boolean;
  /** HardwareStep: every selected measurement answered by a plannable device. */
  hardwareComplete: boolean;
  /** WiringPlanStep: a plan came back. */
  planReady: boolean;
  /**
   * A plan is in flight. Not the same as "no plan": judging a step while its
   * answer is still arriving would bounce a user off Review every time the
   * preview refetched.
   */
  planPending: boolean;
};

export function stepComplete(step: Step, state: ProgressState): boolean {
  switch (step) {
    case "identify":
      return state.name.trim().length > 0;
    case "assign":
      return state.gardenId !== null;
    case "measure":
      // Measurement-first, with ONE exception, and it is a narrow one.
      //
      // A camera-only node has no sensors to select, and the ESP32-CAM's
      // exposed GPIOs are almost entirely claimed by the camera bus — the
      // Standard planner refuses the board outright. Requiring a measurement
      // there made the wizard's own "Continue without sensors" button lead to a
      // Review screen whose Apply was permanently blocked.
      //
      // The exception keys off an EXPLICIT decision on a board that really is
      // camera-only, never off `selectedMeasurements.length === 0`. That
      // distinction is the whole safety property: an empty selection is the
      // state every wizard starts in, so inferring consent from it would let a
      // half-filled form apply on any node. A normal node still cannot finish
      // this step without answering it.
      if (state.cameraOnly) return true;
      return state.selectedMeasurements.length > 0;
    case "hardware":
      return state.hardwareComplete;
    case "wiring":
      return state.planReady || state.planPending;
    // Neither of these can be left incomplete: both are pre-filled with
    // defaults the user may change but never has to supply.
    case "camera":
    case "intervals":
      return true;
    // Not requirements of their own — Review is the sum of what precedes it,
    // and Apply is governed by whether there is an operation to watch.
    case "review":
    case "apply":
      return true;
  }
}

/**
 * The earliest step in this node's flow that is still unanswered.
 *
 * ``steps`` is the wizard's own list, which already omits steps this node does
 * not need — a node with no camera has no camera step, and a selection needing
 * no hardware question has no hardware step.
 */
export function firstIncompleteStep(
  steps: readonly Step[],
  state: ProgressState,
): Step | null {
  return steps.find((step) => !stepComplete(step, state)) ?? null;
}

/**
 * Where a request for ``current`` should actually land, or null to stay put.
 *
 * Only ever sends the user BACKWARDS. A step later than the first gap is a
 * step whose answers do not exist; a step at or before it is somewhere they
 * are legitimately working, including one they deliberately returned to.
 *
 * ``apply`` is exempt. It is bound to a command id in the URL and reconstructs
 * from hub truth rather than from wizard state — a refresh mid-apply is a
 * supported recovery, not an incomplete form. When there is no command to
 * watch, the wizard drops that step to Review on its own, and Review is
 * governed by everything above.
 */
export function redirectStep(
  steps: readonly Step[],
  current: Step,
  state: ProgressState,
): Step | null {
  if (current === "apply") return null;
  const gap = firstIncompleteStep(steps, state);
  if (gap === null) return null;
  const gapIndex = steps.indexOf(gap);
  const currentIndex = steps.indexOf(current);
  if (gapIndex === -1 || currentIndex === -1) return null;
  return gapIndex < currentIndex ? gap : null;
}

/**
 * May the wizard start an apply at all?
 *
 * Defence in depth, and the reason it is a separate answer from
 * ``redirectStep``: the redirect governs where the user is, and this governs
 * what the button does. Apply is the step that writes — it renames the node
 * before it validates anything — so it does not get to rely on a navigation
 * guard having run first.
 */
export function applyBlockers(
  steps: readonly Step[],
  state: ProgressState,
): Step[] {
  return steps.filter(
    (step) => step !== "apply" && !stepComplete(step, state),
  );
}
