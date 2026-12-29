/** Setup step composition and wording helpers. Pure. */
import type { WizardStep } from "../../../src/design-system";
import type { SetupStep } from "../../daily/router";
import type { Draft } from "../session";

const LABEL: Record<SetupStep, string> = {
  discover: "Find your node",
  meet: "Meet your node",
  measure: "What to measure",
  camera: "Camera",
  wiring: "Wiring",
  review: "Review",
  apply: "Set up",
  view: "Camera view",
};

/**
 * The modules of this setup, composed by capability and explicit intent
 * (UX W09C.04). `cameraPath` (P3-OE6): the camera-only journey is
 * established, by explicit camera intent or by a confirmed board that
 * offers nothing else, so the progress shows its four steps. It decides
 * only what the progress shows; intent is still set by the person.
 */
export function stepsFor(draft: Draft, current: SetupStep, cameraPath = draft.intent === "camera"): WizardStep[] {
  const ids: SetupStep[] = draft.edit ? ["measure", "wiring", "review", "apply"] : cameraPath
    ? ["discover", "meet", "camera", "review"]
    : ["discover", "meet", "measure", "wiring", "review"];
  const at = ids.indexOf(current);
  return ids.map((id, i) => ({
    id,
    label: draft.edit && id === "measure" ? "Measurements" : draft.edit && id === "apply" ? "Apply" : LABEL[id],
    state: i < at ? "done" : i === at ? "current" : "upcoming",
    href: i < at && current !== "apply" ? `#/setup/${id}` : undefined,
  }));
}

/** Seconds as people say them. */
export function intervalLabel(seconds: number): string {
  if (seconds < 60) return `every ${seconds} seconds`;
  if (seconds % 3600 === 0) return seconds === 3600 ? "every hour" : `every ${seconds / 3600} hours`;
  if (seconds % 60 === 0) return seconds === 60 ? "every minute" : `every ${seconds / 60} minutes`;
  return `every ${seconds} seconds`;
}

/** Lowercase the first letter for use mid-sentence, keeping units like "pH" and "EC" intact. */
export function lowerFirst(text: string): string {
  return /^[A-Za-z][A-Z]/.test(text) ? text : text.charAt(0).toLowerCase() + text.slice(1);
}

/** An interval as a value ("30 seconds", "5 minutes", "1 hour"), for a prominent display. */
export function intervalValue(seconds: number): string {
  if (seconds % 3600 === 0) return `${seconds / 3600} ${seconds === 3600 ? "hour" : "hours"}`;
  if (seconds % 60 === 0 && seconds >= 60) return `${seconds / 60} ${seconds === 60 ? "minute" : "minutes"}`;
  return `${seconds} seconds`;
}
