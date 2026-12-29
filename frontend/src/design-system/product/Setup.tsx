import { useEffect, useState, type ReactNode } from "react";
import { CircleCheck, CircleDot, Minus, Plus, Zap } from "lucide-react";
import { useDsEnvironment } from "../context";
import { SchematicArt, type GrowthPose } from "./SchematicArt";
import type { ArtKind } from "./types";
import "./setup.css";

/* ---------------- Semantic Wiring (UX W09C.09, DS-L04) ---------------- */

/** Electrical role of one connection, from the authoritative plan. */
export type WireRole = "power" | "ground" | "signal" | "part";

/**
 * One end of a connection: an object (sensor or board) and the printed
 * terminal label the line ends at. Labels come from the plan; the art is
 * an isolated illustration, never a pin position.
 */
export type WireEnd = {
  name: string;
  label: string;
  art?: ArtKind;
  /** Printed alternatives from the recipe, e.g. VIN or 3V3 for VCC. */
  aliases?: readonly string[];
};

const ROLE_TEXT: Record<WireRole, string> = { power: "Power", ground: "Ground", signal: "Data", part: "Part" };
const ROLE_ICON: Record<WireRole, ReactNode> = {
  power: <Plus aria-hidden="true" />,
  ground: <Minus aria-hidden="true" />,
  signal: <Zap aria-hidden="true" />,
  part: <CircleDot aria-hidden="true" />,
};

/**
 * Semantic connection module: sensor anchor, large authoritative terminal
 * labels and a line that ends at the labels, never at a guessed pin
 * coordinate. Role is carried by text, icon and line pattern (power
 * solid, ground double, data dotted); colour is illustrative only.
 *
 * `state="done"` means the person marked it; the component says so and
 * never claims that software verified a physical connection.
 * `animate` plays the meaningful sequence once (first terminal, second
 * terminal, connection); reduced motion shows the complete static step.
 */
export function SemanticConnection({
  from,
  to,
  role,
  state = "pending",
  animate = false,
  children,
}: {
  from: WireEnd;
  to: WireEnd;
  role: WireRole;
  state?: "pending" | "active" | "done";
  animate?: boolean;
  /** Plan notes for this connection, e.g. a shared rail or a voltage limit. */
  children?: ReactNode;
}) {
  return (
    // The frame is the size container: a container query cannot style its own container.
    <div className="ngds-wire-frame">
    <figure className="ngds-wire" data-role={role} data-state={state} data-animate={animate || undefined}>
      <div className="ngds-wire__end" data-end="from">
        {from.art && <span className="ngds-wire__art"><SchematicArt art={from.art} decorative /></span>}
        <span className="ngds-wire__object">{from.name}</span>
        <strong className="ngds-wire__label" data-step="1">{from.label}</strong>
        {from.aliases && from.aliases.length > 0 && <span className="ngds-helper">also printed {from.aliases.join(", ")}</span>}
      </div>
      <div className="ngds-wire__line" aria-hidden="true">
        <svg viewBox="0 0 100 12" preserveAspectRatio="none" focusable="false">
          <line className="ngds-wire__stroke" x1={0} y1={6} x2={100} y2={6} />
          {role === "ground" && <line className="ngds-wire__stroke ngds-wire__stroke--second" x1={0} y1={10} x2={100} y2={10} />}
        </svg>
        <span className="ngds-wire__role">{ROLE_ICON[role]}{ROLE_TEXT[role]}</span>
      </div>
      <div className="ngds-wire__end" data-end="to">
        {to.art && <span className="ngds-wire__art"><SchematicArt art={to.art} decorative /></span>}
        <span className="ngds-wire__object">{to.name}</span>
        <strong className="ngds-wire__label" data-step="2">{to.label}</strong>
        {to.aliases && to.aliases.length > 0 && <span className="ngds-helper">also printed {to.aliases.join(", ")}</span>}
      </div>
      <figcaption className="ngds-wire__caption">
        <span>
          <span className="ngds-sr-only">{ROLE_TEXT[role]} connection: </span>
          {from.name} <strong>{from.label}</strong> to {to.name} <strong>{to.label}</strong>.
        </span>
        {state === "done" && (
          <span className="ngds-wire__done"><CircleCheck aria-hidden="true" /> Marked as connected by you. NodeGarden can't see wires.</span>
        )}
        {children}
      </figcaption>
    </figure>
    </div>
  );
}

/* ---------------- Wizard steps ---------------- */

export type WizardStep = {
  id: string;
  label: string;
  state: "done" | "current" | "upcoming";
  /** Editable earlier step: a real link back into that workspace. */
  href?: string;
};

/**
 * Setup step list. Names where the person is and lets them return to an
 * earlier workspace; it is not a progress percentage and never suggests
 * how long anything takes.
 */
export function WizardSteps({ steps, label = "Setup steps" }: { steps: readonly WizardStep[]; label?: string }) {
  const current = steps.findIndex((s) => s.state === "current");
  return (
    <nav className="ngds-steps" aria-label={label}>
      {current >= 0 && (
        <p className="ngds-steps__compact ngds-helper">
          Step {current + 1} of {steps.length} · <strong>{steps[current].label}</strong>
        </p>
      )}
      <ol className="ngds-steps__list">
        {steps.map((step) => (
          <li key={step.id} className="ngds-steps__item" data-state={step.state}>
            {step.state === "done" && step.href
              ? <a href={step.href}><CircleCheck aria-hidden="true" />{step.label}</a>
              : <span aria-current={step.state === "current" ? "step" : undefined}>{step.label}</span>}
          </li>
        ))}
      </ol>
    </nav>
  );
}

/* ---------------- Living Bootstrap growth (UX W09A.2, DS-M02) ---------------- */

export type GrowthStage = 0 | 1 | 2 | 3;
const STAGE_ART: Record<GrowthStage, ArtKind> = {
  0: "growth_seed",
  1: "growth_roots",
  2: "growth_young",
  3: "growth_established",
};
/** Visual-only interval of the entry catch-up; never a backend stage. */
export const GROWTH_CATCHUP_STEP_MS = 280;

/**
 * Growth anchor of the Living Bootstrap. The stage illustrates the
 * startup evidence that is supplied; the text beside it carries the
 * actual state. Tone drives the aura: neutral and active breathe (still
 * checking or working), done and attention are steady. `frozen` stops all
 * motion when the status is stale. On entry the art may catch up from the
 * seed to the supplied stage; the intermediates are decorative and the
 * actual state and actions are rendered from the first frame.
 */
export function GrowthAnchor({
  stage,
  pose = "upright",
  tone,
  frozen = false,
  catchUp = true,
}: {
  stage: GrowthStage;
  pose?: GrowthPose;
  tone: "neutral" | "active" | "done" | "attention";
  frozen?: boolean;
  catchUp?: boolean;
}) {
  const { reducedMotion } = useDsEnvironment();
  const animate = catchUp && !reducedMotion && !frozen;
  // Catch-up counter, decorative only; the displayed stage never exceeds the supplied one.
  const [step, setStep] = useState(0);
  useEffect(() => {
    if (!animate || step >= stage) return;
    const timer = setTimeout(() => setStep((s) => s + 1), GROWTH_CATCHUP_STEP_MS);
    return () => clearTimeout(timer);
  }, [animate, step, stage]);
  const shown = (animate ? Math.min(step, stage) : stage) as GrowthStage;
  const settled = shown === stage;
  return (
    <div className="ngds-growth-anchor" data-tone={tone} data-frozen={frozen || undefined} data-stage={stage} data-shown={shown}>
      <span className="ngds-growth-anchor__aura" aria-hidden="true" />
      <SchematicArt art={STAGE_ART[settled ? stage : shown]} pose={settled ? pose : "upright"} decorative={!settled} />
    </div>
  );
}
