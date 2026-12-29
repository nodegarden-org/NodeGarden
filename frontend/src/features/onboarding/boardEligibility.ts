/**
 * Whether guided setup can run on this node's board — asked BEFORE the user
 * picks anything.
 *
 * Both facts are already served, so there is no reason to discover them by
 * failing a plan request: `board_identity_source` comes with the node and
 * `standard_planning` comes with the board profile. A wizard that lets someone
 * choose soil, pH and EC and only then says "not this board" wasted their time
 * and told them nothing they could have acted on earlier.
 *
 * This is the only board reasoning the frontend does. Gross eligibility — can
 * this board be planned at all — may be surfaced here. Whether two ADC pins
 * remain for a third analog sensor is the WiringPlanner's answer, and counting
 * pins here would be a second planner.
 */

import type { BoardProfileDetail } from "../../api/boardProfiles";
import type { BoardIdentitySource } from "../../api/types";

export type BoardGate =
  | { state: "loading" }
  /** The board has not been established. A stale `board_profile_id` may still
   *  be present on a legacy row; showing it is fine, wiring a probe because of
   *  it is not. */
  | { state: "identity_required"; boardProfileId: string | null }
  /** A real board NodeGarden does not plan sensors on — the ESP32-CAM. */
  | { state: "not_plannable"; displayName: string; reason: string | null; note: string | null }
  | { state: "ok"; profile: BoardProfileDetail };

export function boardGate({
  identitySource,
  profile,
  profileLoading,
}: {
  identitySource: BoardIdentitySource | null | undefined;
  profile: BoardProfileDetail | null;
  profileLoading: boolean;
}): BoardGate {
  // Identity first: a board nobody established cannot be checked for anything
  // else, and the profile it happens to point at is not evidence.
  if (identitySource !== "reported" && identitySource !== "manual") {
    return { state: "identity_required", boardProfileId: profile?.board_profile_id ?? null };
  }
  if (profileLoading || !profile) return { state: "loading" };

  const planning = profile.standard_planning;
  if (planning && !planning.enabled) {
    return {
      state: "not_plannable",
      displayName: profile.display_name,
      reason: planning.reason,
      note: planning.note,
    };
  }
  return { state: "ok", profile };
}
