/**
 * Planner refusals, in words a grower can act on.
 *
 * The hub refuses with a code and a context, and its `message` is written for
 * whoever has to debug the planner. "resource_exhausted: this board cannot host
 * 8 devices needing adc_input" is precise and it is not a sentence anybody
 * should meet in onboarding.
 *
 * Every refusal here answers three questions, because a state that answers
 * fewer is a dead end:
 *
 *   what happened      in one line, without the code
 *   what it means      why the hub said no, in the user's terms
 *   what to do next    a concrete action, not "try again"
 *
 * The hub's own message is preserved under `detail` for an optional disclosure.
 * It is never the primary copy.
 */

import type { PlannerError, PlannerErrorCode } from "../../api/wiringPlan";
import type { MeasurementResolution } from "./hardwareResolution";

/** A next step the user can actually take from an error state. */
export type PlannerRemedy =
  | { kind: "measurements"; label: string }
  | { kind: "hardware"; label: string }
  | { kind: "board"; label: string }
  | { kind: "drop_measurement"; label: string; measurement: string };

export type PlannerProblem = {
  code: PlannerErrorCode;
  title: string;
  body: string;
  remedies: PlannerRemedy[];
  /** The hub's own words. Kept, but never shown first. */
  detail: string;
  context: Record<string, unknown>;
};

const BACK_TO_MEASUREMENTS: PlannerRemedy = {
  kind: "measurements",
  label: "Change what you're measuring",
};
const BACK_TO_HARDWARE: PlannerRemedy = {
  kind: "hardware",
  label: "Review your hardware",
};
const CONFIRM_BOARD: PlannerRemedy = { kind: "board", label: "Confirm your board" };

/** A stable, readable name for whichever measurement a recipe was chosen for. */
function measurementsForRecipes(
  recipeIds: unknown,
  resolution: MeasurementResolution[],
): MeasurementResolution[] {
  if (!Array.isArray(recipeIds)) return [];
  const wanted = new Set(recipeIds.filter((entry) => typeof entry === "string"));
  return resolution.filter(
    (entry) => entry.option !== null && wanted.has(entry.option.recipe_id),
  );
}

/**
 * Turn one refusal into something a first-time user can act on.
 *
 * `resolution` is passed so a conflict between two recipes can be offered back
 * as the measurements the user actually chose — "Remove pH" means something to
 * them; "remove ph_gravity_v2_compatible" does not.
 */
export function plannerProblem(
  error: PlannerError,
  resolution: MeasurementResolution[],
): PlannerProblem {
  const base = {
    code: error.code,
    detail: error.message,
    context: error.context,
  };

  switch (error.code) {
    case "board_identity_required":
      return {
        ...base,
        title: "Confirm your board first",
        body:
          "NodeGarden does not know for certain which board this node is, and " +
          "it will not guess — the wiring for one board is wrong for another.",
        remedies: [CONFIRM_BOARD],
      };

    case "board_not_standard_plannable":
      return {
        ...base,
        title: "Guided sensor wiring is not available for this board yet",
        body:
          "Almost every pin on this board is already spoken for by the parts " +
          "built into it, so NodeGarden cannot lay out sensors on it for you.",
        remedies: [],
      };

    case "recipe_compatibility_conflict":
      return conflictProblem(base, error, resolution);

    case "resource_exhausted":
    case "resource_unavailable":
      return exhaustionProblem(base, error);

    case "i2c_address_conflict":
      return {
        ...base,
        title: "Two of these sensors answer to the same address",
        body:
          "They would talk over each other on the same connection, and the " +
          "node could not tell which reading came from which. Only one of them " +
          "can be set up on this node.",
        remedies: [BACK_TO_MEASUREMENTS],
      };

    case "detected_only_not_detected":
      return {
        ...base,
        title: "This node did not find that sensor",
        body:
          "NodeGarden only sets this sensor up when the node reports finding " +
          "it, and this one did not. Check that it is connected, or choose a " +
          "sensor NodeGarden recommends instead.",
        remedies: [BACK_TO_MEASUREMENTS],
      };

    case "custom_hardware_requires_pro":
      return {
        ...base,
        title: "NodeGarden can't create a guided wiring plan for this hardware yet",
        body:
          "Guided setup only wires hardware it recognises — following a wiring " +
          "plan built for a different board is how sensors get damaged. Pick " +
          "one of the supported types, or set this sensor up on its own later.",
        remedies: [BACK_TO_HARDWARE, BACK_TO_MEASUREMENTS],
      };

    case "recipe_not_standard_supported":
      return {
        ...base,
        title: "This hardware isn't part of guided setup",
        body:
          "NodeGarden has not qualified this kind of hardware yet, so there is " +
          "no wiring it can honestly walk you through.",
        remedies: [BACK_TO_HARDWARE, BACK_TO_MEASUREMENTS],
      };

    case "recipe_version_mismatch":
      return {
        ...base,
        title: "The hardware list changed while you were setting up",
        body:
          "NodeGarden has updated what it knows about this hardware, so the " +
          "earlier selection may no longer describe it. Go back through your " +
          "sensors once and the new details will be used.",
        remedies: [BACK_TO_HARDWARE, BACK_TO_MEASUREMENTS],
      };

    case "invalid_match_provenance":
      return {
        ...base,
        title: "NodeGarden could not confirm this is the hardware it expects",
        body:
          "It will not apply a wiring plan on a match it cannot stand behind. " +
          "Go back and confirm which sensor you have.",
        remedies: [BACK_TO_HARDWARE, BACK_TO_MEASUREMENTS],
      };

    case "unknown_recipe":
    case "invalid_recipe_contract":
    case "config_projection_invalid":
      return {
        ...base,
        title: "NodeGarden could not finish the plan",
        body:
          "Something in its own hardware description did not hold up, so it " +
          "stopped rather than produce wiring it is not sure about. This is a " +
          "NodeGarden problem, not something you did wrong.",
        remedies: [BACK_TO_MEASUREMENTS],
      };

    case "empty_plan_request":
      return {
        ...base,
        title: "Nothing selected yet",
        body: "Choose at least one thing to measure and NodeGarden will plan it.",
        remedies: [BACK_TO_MEASUREMENTS],
      };

    case "duplicate_instance_key":
    case "invalid_operational_setting":
      return {
        ...base,
        title: "NodeGarden could not use these settings",
        body:
          "One of the values in this setup was not something the node can be " +
          "given. Go back a step and the setting will be rebuilt.",
        remedies: [BACK_TO_MEASUREMENTS],
      };
  }
}

/**
 * The pH-and-conductivity case, and any conflict that follows it.
 *
 * The rule is declared by one recipe and matched against a CATEGORY, so a
 * conductivity recipe added later inherits it without being named. The copy is
 * written from `reason_code` for the same reason.
 */
function conflictProblem(
  base: Pick<PlannerProblem, "code" | "detail" | "context">,
  error: PlannerError,
  resolution: MeasurementResolution[],
): PlannerProblem {
  const involved = measurementsForRecipes(error.context.recipes, resolution);
  const remedies: PlannerRemedy[] = involved.map((entry) => ({
    kind: "drop_measurement",
    measurement: entry.measurement,
    label: `Remove ${entry.label.toLowerCase()}`,
  }));

  if (error.context.reason_code === "shared_water_interference") {
    return {
      ...base,
      title: "These two sensors interfere with each other",
      body:
        "A conductivity sensor puts a small signal through the water, and a pH " +
        "probe is sensitive enough to read that signal instead of the water. " +
        "On one node, sharing one reservoir, the readings would be wrong. Set " +
        "them up on separate nodes, or drop one of them here.",
      remedies: [...remedies, BACK_TO_MEASUREMENTS],
    };
  }
  return {
    ...base,
    title: "These two sensors cannot share one node",
    body:
      "NodeGarden does not set this combination up together, because the " +
      "readings would not be trustworthy. Use a second node for one of them, " +
      "or drop one here.",
    remedies: [...remedies, BACK_TO_MEASUREMENTS],
  };
}

/** More sensors than the board can physically carry. */
function exhaustionProblem(
  base: Pick<PlannerProblem, "code" | "detail" | "context">,
  error: PlannerError,
): PlannerProblem {
  const requested = error.context.requested;
  const available = error.context.available;
  const counted =
    typeof requested === "number" && typeof available === "number"
      ? ` It has room for ${available} of this kind, and ${requested} were asked for.`
      : "";
  return {
    ...base,
    title: "This node cannot carry all of these sensors",
    body:
      "There are not enough free connections on this board for everything " +
      `selected.${counted} Remove one, or set some of them up on a second node.`,
    remedies: [BACK_TO_MEASUREMENTS],
  };
}

/** Every refusal in one response, most actionable first. */
export function plannerProblems(
  errors: PlannerError[],
  resolution: MeasurementResolution[],
): PlannerProblem[] {
  return errors.map((error) => plannerProblem(error, resolution));
}
