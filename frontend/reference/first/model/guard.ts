/**
 * Setup step guards (UX W09C.10, W09C.14). Pure.
 *
 * A step opens only when this session's draft holds the evidence it
 * depends on. A deep link or a reload has no draft, so it cannot skip
 * identity, hardware confirmation or the wiring review.
 *
 * Plan identity (P3-R1): a plan in the draft answers ONE complete planner
 * input: node, board identity and its source, the node's relevant
 * discovery evidence and the electrical request. When any of these
 * changes, the plan and its wiring review are no longer current, wherever
 * the change came from. Names and reading intervals are not planner input
 * and change nothing here.
 */
import type { SetupStep } from "../../daily/router";
import { BOARD_PROFILES, type BoardProfileId } from "../fixtures/discovery";
import { electricalKey, previewPlan } from "../fixtures/planner";
import type { HubState } from "../hub";
import type { Draft, PlanState } from "../session";
import { detectedTypes, plannerRequest, resolutionComplete, revalidate, type Resolution } from "./resolve";
import { reviewComplete } from "./wiring";
import { editConflict, editPreview, sameHardware } from "./edit";
import { flashEvidence } from "./hardware";
import { preparationPending } from "./measure";

export type Guard = { ok: true } | { ok: false; reason: string; href: string; label: string };

export function boardOf(draft: Draft, state: HubState) {
  const node = draft.nodeId ? state.discovered[draft.nodeId] : undefined;
  const id = node?.board.profileId ?? null;
  return { node, profileId: id, profile: id ? BOARD_PROFILES[id as BoardProfileId] : null, source: node?.board.source ?? "unknown" };
}

/**
 * The draft's hardware answers against the node's CURRENT evidence: a
 * confirmation whose inputs changed no longer counts (P3-R2).
 */
export function resolutionOf(draft: Draft, state: HubState): Resolution {
  return revalidate(draft.resolution, boardOf(draft, state).node?.discovered ?? { i2c: [], onewire: {} });
}

/** The complete planner input of this draft against the hub's current state, as a key. */
export function planInput(draft: Draft, state: HubState): string | null {
  const board = boardOf(draft, state);
  if (!board.node) return null;
  return JSON.stringify([
    board.node.nodeId,
    board.profileId,
    board.source,
    [...detectedTypes(board.node.discovered)].sort(),
    electricalKey(plannerRequest(resolutionOf(draft, state), {})),
  ]);
}

/** The draft's planner answer, only while it answers the current input. */
export function currentPlanState(draft: Draft, state: HubState): PlanState | null {
  return draft.plan && draft.plan.input === planInput(draft, state) ? draft.plan : null;
}

/** The current plan, or null when there is none or it answers an older input. */
export function currentPlan(draft: Draft, state: HubState): Extract<PlanState, { kind: "plan" }> | null {
  const p = currentPlanState(draft, state);
  return p?.kind === "plan" ? p : null;
}

/** Wiring opens in preparation only: chip-identified sensors wait for their breakout checks (P3-OE4). */
export function wiringPreparation(draft: Draft, state: HubState): boolean {
  return preparationPending(resolutionOf(draft, state), boardOf(draft, state).node?.discovered ?? { i2c: [], onewire: {} });
}

/** Ask the (fixture) planner for the current input. Computes nothing itself. */
export function requestPlan(draft: Draft, state: HubState): PlanState {
  const board = boardOf(draft, state);
  const input = planInput(draft, state) ?? "";
  const answer = draft.edit ? editPreview(state, draft.edit, plannerRequest(resolutionOf(draft, state), draft.intervals)) : previewPlan({ profileId: board.profileId, source: board.source }, plannerRequest(resolutionOf(draft, state), draft.intervals), board.node?.discovered ?? { i2c: [], onewire: {} });
  if (answer.kind === "plan") return { kind: "plan", plan: answer.plan, fixture: answer.fixture, input };
  if (answer.kind === "refusal") return { kind: "refusal", errors: answer.errors, input };
  return { kind: "no_fixture", input };
}

/**
 * How this node's board identity is confirmed, if it is (P3-OE3).
 *  - "install": the person confirmed this physical board before installing,
 *    and this draft's install has a VERIFIED identity link to this node
 *    reporting that same board (`flashEvidence`). Asking again would only
 *    repeat the same evidence.
 *  - "person": the person checked the board shown, or chose it themselves.
 * Anything else (a running node, an unlinked install, a board changed
 * since) still needs the person's check.
 */
export function boardConfirmation(draft: Draft, state: HubState): "install" | "person" | "stored" | null {
  const board = boardOf(draft, state);
  if (!board.node || !board.profile) return null;
  if (draft.edit && draft.boardChecked && !draft.changedFrom) return "stored";
  if (draft.boardChecked) return "person";
  const flash = flashEvidence(state, draft);
  if (flash.kind === "installed" && flash.verifiedNodeId === draft.nodeId && flash.record.board === board.profileId) return "install";
  return null;
}

/** A confirmed board whose only Standard-mode journey is the camera (no sensor planning). */
export function cameraOnlyConfirmed(draft: Draft, state: HubState): boolean {
  const board = boardOf(draft, state);
  return !!board.profile && board.profile.camera && !board.profile.sensorPlanning && boardConfirmation(draft, state) !== null;
}

/** Shared by Meet and the management identity editor. */
export function systemsFor(installation: HubState["installation"], gardenId: string | null) {
  return installation.systems.filter((s) => s.gardenId === gardenId);
}

export function placementErrors(draft: Pick<Draft, "name" | "gardenId">, installation: HubState["installation"]) {
  const missing: string[] = [];
  if (!draft.name.trim()) missing.push("Give the node a name.");
  if (!draft.gardenId || !installation.gardens.some((g) => g.id === draft.gardenId)) missing.push("Choose or create a Garden.");
  return missing;
}

export function meetComplete(draft: Draft, state: HubState): string[] {
  const missing: string[] = [];
  const board = boardOf(draft, state);
  if (!board.node) missing.push("Choose a node.");
  if (!board.profile) missing.push("Confirm which board this is.");
  else if (!boardConfirmation(draft, state)) missing.push("Check the board shown matches yours.");
  missing.push(...placementErrors(draft, state.installation));
  return missing;
}

export function guardStep(step: SetupStep, draft: Draft, state: HubState): Guard {
  if (draft.edit && step !== "apply") {
    const b = draft.edit;
    const current = state.installation.nodes[b.nodeId];
    const board = boardOf(draft, state);
    const conflict = editConflict(state, b);
    const expectedBoard = draft.changedFrom && draft.plan?.kind === "plan"
      ? draft.plan.plan.board : current?.revision?.wiring_plan.board;
    if (conflict || !expectedBoard || board.profileId !== expectedBoard.board_profile_id ||
        board.source !== expectedBoard.board_identity_source || !["measure", "wiring", "review"].includes(step) || draft.nodeId !== b.nodeId ||
        draft.intent !== "sensors" || !board.profile?.sensorPlanning || board.profileId !== current.boardProfileId ||
        draft.gardenId !== current.gardenId || draft.systemId !== current.systemId || draft.name !== current.name ||
        !draft.boardChecked || !board.node) {
      return { ok: false, reason: conflict ?? "Check this node’s identity and placement before continuing.",
        href: "#/nodes/" + b.nodeId.toLowerCase() + "?tab=configuration", label: "Back to Configuration" };
    }
    if (step === "review") {
      const resolution = resolutionOf(draft, state);
      const returned = draft.review?.returned;
      if (!resolutionComplete(resolution).complete || sameHardware(resolution, current) ||
          !state.announcements.some(a => a.seq === returned?.seq && a.nodeId === b.nodeId &&
            a.generation === b.generation && a.after === "power_restored")) {
        return { ok: false, reason: "Review the changed hardware and reconnect this node first.", href: "#/setup/measure", label: "Measurements" };
      }
    }
  }
  const toDiscover: Guard = { ok: false, reason: "Choose the node to set up first.", href: "#/setup/discover", label: "Find your node" };
  if (step === "discover") return { ok: true };
  if (!draft.nodeId || !state.discovered[draft.nodeId]) return toDiscover;
  if (step === "meet") return { ok: true };
  const missing = meetComplete(draft, state);
  const toMeet: Guard = { ok: false, reason: missing.join(" ") || "Finish Meet your node first.", href: "#/setup/meet", label: "Meet your node" };
  if (missing.length) return toMeet;
  const board = boardOf(draft, state);
  if (step === "camera") {
    if (!board.profile?.camera) return { ...toMeet, reason: "This board has no qualified camera." };
    if (draft.intent !== "camera") return { ...toMeet, reason: "Choose camera setup explicitly first." };
    return { ok: true };
  }
  if (step === "measure") {
    if (!board.profile?.sensorPlanning) return { ...toMeet, reason: "Sensor setup isn't available on this board." };
    if (draft.intent !== "sensors") return { ...toMeet, reason: "Choose sensor setup first." };
    return { ok: true };
  }
  const outdated = draft.plan?.kind === "plan" && !currentPlan(draft, state);
  const toMeasure: Guard = {
    ok: false,
    reason: outdated
      ? "Your board or sensors changed since this wiring plan, so it no longer applies. Get an updated plan from your hub."
      : "Confirm your sensors and get a wiring plan from your hub first.",
    href: "#/setup/measure",
    label: "Choose what to measure",
  };
  if (step === "wiring") {
    // Preparation only (P3-OE4): chip-identified sensors still waiting for
    // their breakout checks. No plan is requested or shown in this state.
    if (draft.intent === "sensors" && wiringPreparation(draft, state)) return { ok: true };
    if (draft.intent !== "sensors" || !resolutionComplete(resolutionOf(draft, state)).complete || !currentPlan(draft, state)) return toMeasure;
    return { ok: true };
  }
  if (step === "review") {
    if (draft.intent === "camera") return board.profile?.camera ? { ok: true } : { ...toMeet, reason: "This board has no qualified camera." };
    const plan = currentPlan(draft, state);
    if (draft.intent !== "sensors" || !plan) return toMeasure;
    if (!reviewComplete(draft.review, plan.plan, draft.nodeId)) return { ok: false, reason: "Finish the wiring review for the current plan first, including the final check and powering up.", href: "#/setup/wiring", label: "Guided wiring" };
    return { ok: true };
  }
  return { ok: true };
}
