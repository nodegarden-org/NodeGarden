/**
 * Grower copy for structured planner refusals (ONBOARDING_MEASUREMENT_FIRST
 * "Planner and apply behavior"). Raw codes stay in Technical details.
 */
import type { PlannerError } from "../../../src/api/wiringPlan";

export function plannerCopy(errors: readonly PlannerError[]): { title: string; body: string } {
  const codes = errors.map((e) => e.code);
  if (errors.some((e) => JSON.stringify(e).includes("shared_water_interference")) || codes.includes("recipe_compatibility_conflict")) {
    return {
      title: "pH and EC can't share this node",
      body: "Measuring conductivity disturbs a pH probe in the same water, so readings would be wrong. Leave one of them out here and set it up on another node. A separate node doesn't guarantee isolation in every setup either.",
    };
  }
  if (codes.includes("detected_only_not_detected")) return { title: "This sensor can't be planned from its looks", body: "NodeGarden plans a BMP280 only when the node reports finding one, and this node didn't. Check the chip marking, or choose hardware NodeGarden can set up from its labels." };
  if (codes.includes("board_identity_required")) return { title: "Confirm the board first", body: "NodeGarden won't plan wiring for a board it doesn't know. Go back to Meet your node and choose the board model." };
  if (codes.includes("board_not_standard_plannable")) return { title: "No sensors on this board", body: "This board's pins are taken by its camera and storage. Set it up as a camera, or use another board for sensors." };
  if (codes.includes("resource_exhausted") || codes.includes("resource_unavailable")) return { title: "Too much for one board", body: "This board can't carry all the hardware you chose. Leave something out or use a second node." };
  return { title: "Your hub couldn't plan this", body: "Change your choices and try again. The technical reason is below." };
}
