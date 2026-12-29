/**
 * Living Apply presentation (owner revision P3-OE7). Pure.
 *
 * Every Living Apply state uses the accepted completion composition: the
 * board, an aura, a small status symbol, a centred headline and one
 * supporting sentence, the node and its place, one status line, one line
 * of guidance, the action the existing recovery rules allow, and
 * Technical details. This module only says how a view (../model/apply.ts
 * `applyView`) is presented; it never decides a view, and it never offers
 * an action the view doesn't allow (`newAttemptAllowed`).
 *
 * Tone is the setup operation's state, not plant health or the Node and
 * Garden assessment: `working` (blue, breathing while the hub works or
 * retries), `checking` (neutral, steady: the outcome isn't known),
 * `attention` (restrained amber: the person has something to do),
 * `neutral` (quiet: history or replacement, nothing failed) and
 * `confirmed` (the accepted green success).
 */
import { RECIPES } from "../fixtures/catalog";
import { applyCopy, newAttemptAllowed, type ApplyView } from "./apply";

export type LivingTone = "working" | "checking" | "attention" | "neutral" | "confirmed";
export type LivingSymbol = "working" | "retrying" | "checking" | "attention" | "history" | "confirmed";
/** The action the existing recovery rules allow for a view; `none` while the hub works or the outcome is unknown. */
export type LivingAction = "garden" | "review" | "review_again" | "wiring_changed" | "rediscover" | "gardens" | "home" | "none";

export type LivingPresentation = {
  tone: LivingTone;
  symbol: LivingSymbol;
  headline: string;
  lead: string;
  status: string;
  guidance: string | null;
  /** The person may leave: a persistent hub command exists and keeps going. */
  leaveSafe: boolean;
  primary: LivingAction;
  /** A second, only where necessary (a sensor that couldn't start: its wiring). */
  secondary: "wiring" | null;
};

/** A node's reason code in words a person can act on. Unknown codes are said as unknown, never guessed. */
export function rejectionReason(reason: string | null, sensors = true): { text: string; sensor: boolean } {
  if (!reason) return { text: "Your node didn't say why. Review your settings before trying again.", sensor: false };
  const init = /^sensor_init_failed:\s*([a-z0-9_]+)(?:#(\d+))?/.exec(reason);
  // A sensor problem is named only for a setup that plans sensors.
  if (init && sensors) {
    const r = RECIPES.find((x) => x.recipe_id === init[1]);
    const name = r ? r.beginner_label.replace(/^./, (c) => c.toLowerCase()) : "one of its sensors";
    return { text: `It couldn't start the ${name}${init[2] && r ? ` (${init[2]})` : ""}. Check its wiring, then review your settings before trying again.`, sensor: true };
  }
  return { text: "Review your settings before trying again.", sensor: false };
}

export function livingPresentation(v: ApplyView, ctx: { nodeName: string; gardenName: string; neverArrived?: boolean; camera?: boolean; sensors?: boolean }): LivingPresentation {
  const copy = applyCopy(v, ctx);
  const base = { headline: copy.headline, lead: copy.body, leaveSafe: false, secondary: null } as const;
  switch (v.kind) {
    case "working":
      return {
        ...base,
        tone: "working",
        symbol: "working",
        status: "Setting up",
        guidance: "Your setup is in progress.",
        // Background continuation only once a persistent command exists.
        leaveSafe: v.persistent,
        primary: "none",
      };
    case "retrying":
      return { ...base, tone: "working", symbol: "retrying", status: "Retrying automatically", guidance: "NodeGarden is trying again automatically. Nothing for you to do.", leaveSafe: true, primary: "none" };
    case "unknown":
      return {
        ...base,
        tone: "checking",
        symbol: "checking",
        status: v.why === "hub_unreachable" ? "Waiting for your hub" : "Checking status",
        guidance: "Nothing will be sent again until we know what happened.",
        primary: "none",
      };
    case "succeeded":
      return { ...base, lead: ctx.camera ? "A new perspective on your garden." : "Your node is ready to grow with you.", tone: "confirmed", symbol: "confirmed", status: "Setup complete", guidance: null, primary: "garden" };
    case "rejected": {
      const why = rejectionReason(v.reason, ctx.sensors ?? true);
      return { ...base, tone: "attention", symbol: "attention", status: "Setup unsuccessful", guidance: why.text, primary: "review", secondary: why.sensor ? "wiring" : null };
    }
    case "failed_before_command":
      return ctx.neverArrived
        ? { ...base, lead: "Your hub never received this setup.", tone: "attention", symbol: "attention", status: "Not started", guidance: "Nothing was set up. You can start it again from Review.", primary: "review" }
        : { ...base, tone: "attention", symbol: "attention", status: "Not started", guidance: "Nothing was sent to your node. Review your settings and try again.", primary: "review" };
    case "expired":
      return { ...base, tone: "attention", symbol: "attention", status: "No answer from your node", guidance: "Check that your node has power and a connection, then set it up again.", primary: "review_again" };
    case "unsupported":
      return { ...base, tone: "attention", symbol: "attention", status: "Firmware update needed", guidance: "Sending this setup again won't help. Firmware updates arrive with Hardware management.", primary: "home" };
    case "superseded":
      return { ...base, tone: "neutral", symbol: "history", status: "Replaced by a newer setup", guidance: "Look at its current configuration instead of sending this one again.", primary: "gardens" };
    case "generation_changed":
      return { ...base, tone: "attention", symbol: "attention", status: "Registered again", guidance: "This setup no longer belongs to it. Find your node again, then set it up.", primary: "rediscover" };
    case "plan_changed":
      return { ...base, tone: "attention", symbol: "attention", status: "Nothing sent", guidance: "Review the changed connections first.", primary: "wiring_changed" };
  }
}

/** Invariant helper for tests: an action that starts a new attempt is offered only where one is allowed. */
export function startsNewAttempt(a: LivingAction): boolean {
  return a === "review" || a === "review_again" || a === "wiring_changed" || a === "rediscover";
}
export { newAttemptAllowed };
