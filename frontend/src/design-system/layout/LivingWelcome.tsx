import { useEffect, useState, type ReactNode } from "react";
import { Activity, ArrowRight, Pause, Play } from "lucide-react";
import { useDsEnvironment } from "../context";
import { AssessmentIcon } from "../product/Assessment";
import { assessmentStyle, WELCOME_HEADLINE } from "../product/presentation";
import type { WelcomeGardenPresentation } from "../product/types";
import { buttonClass } from "../primitives/buttonClass";
import type { ShowcaseControl } from "./useShowcase";
import "./layout.css";

/** How long the entrance greeting stays before it folds away (PROVISIONAL). */
export const WELCOME_ENTRANCE_MS = 2400;

/**
 * Living Welcome v3 copy column (UX W01.1–2, DS-L03): assessment-led
 * headline, one concise explanation with at most one supported next
 * step, and a few pills, then the Garden dot selector. No measurement
 * values, cards, charts, All Gardens list or Explore button. The headline
 * follows the supplied tone; nothing here judges the Garden.
 *
 * `entrance` adds a brief greeting on the first Home entry. It sits above
 * the headline and folds away; everything else is present, readable and
 * usable from the first frame, so it never blocks or delays the
 * assessment. Under reduced motion it neither animates nor moves the
 * layout later: it stays until the visit ends. The page decides when it
 * plays (never again on return from a detail view).
 */
export function LivingWelcome({
  entrance = false,
  greeting = "Welcome back.",
  gardens,
  selected,
  onSelect,
  showcase,
  hint,
  headingId,
  slide,
}: {
  entrance?: boolean;
  greeting?: string;
  /** In showcase order (see showcaseOrder). */
  gardens: readonly WelcomeGardenPresentation[];
  selected: WelcomeGardenPresentation;
  onSelect: (id: string) => void;
  showcase?: ShowcaseControl;
  /** Brief global hint when another Garden needs attention. */
  hint?: ReactNode;
  headingId?: string;
  /** Direction of the last showcase change; animates the new Garden in. */
  slide?: "next" | "prev";
}) {
  const { reducedMotion } = useDsEnvironment();
  const [phase, setPhase] = useState<"shown" | "leaving" | "gone">(entrance ? "shown" : "gone");
  useEffect(() => {
    if (!entrance || reducedMotion) return;
    const leave = setTimeout(() => setPhase("leaving"), WELCOME_ENTRANCE_MS);
    const gone = setTimeout(() => setPhase("gone"), WELCOME_ENTRANCE_MS + 600);
    return () => {
      clearTimeout(leave);
      clearTimeout(gone);
    };
  }, [entrance, reducedMotion]);

  return (
    <div className="ngds-welcome" style={assessmentStyle(selected.assessment.state)} data-state={selected.assessment.state} data-tone={selected.tone}>
      {phase !== "gone" && (
        <div className="ngds-welcome__greeting" data-phase={phase} aria-hidden={phase === "leaving" || undefined}>
          <p>{greeting}</p>
        </div>
      )}
      <div className="ngds-welcome__copy" aria-live={showcase?.playing ? "off" : "polite"} aria-atomic="true">
        <div className="ngds-welcome__slide" key={selected.id} data-slide={slide}>
          <h1 className="ngds-welcome__headline" id={headingId} tabIndex={headingId ? -1 : undefined}>
            {WELCOME_HEADLINE[selected.tone]}
            <span className="ngds-sr-only"> {selected.name}.</span>
          </h1>
          <p className="ngds-welcome__explanation">{selected.explanation}</p>
          {selected.action && (
            <p className="ngds-welcome__action">
              <a className={buttonClass("secondary")} href={selected.action.href}>
                {selected.action.label}
                <ArrowRight aria-hidden="true" />
              </a>
            </p>
          )}
          <ul className="ngds-welcome__pills" aria-label="Status">
            {selected.pills.map((pill) => (
              <li
                key={pill.label}
                className="ngds-pill"
                data-state={pill.state}
                style={pill.state ? assessmentStyle(pill.state) : undefined}
              >
                {pill.state ? <AssessmentIcon state={pill.state} /> : <Activity aria-hidden="true" />}
                {pill.label}
              </li>
            ))}
          </ul>
        </div>
      </div>
      {gardens.length > 1 && (
        <div className="ngds-welcome__nav">
          <div className="ngds-dots" role="group" aria-label="Choose a garden">
            {gardens.map((garden) => (
              <button
                key={garden.id}
                type="button"
                className="ngds-dots__dot"
                aria-label={`Show ${garden.name}`}
                aria-pressed={garden.id === selected.id}
                onClick={() => onSelect(garden.id)}
              >
                <span aria-hidden="true" />
              </button>
            ))}
          </div>
          {showcase && (
            <button
              type="button"
              className="ngds-dots__pause"
              aria-label={showcase.paused ? "Play garden showcase" : "Pause garden showcase"}
              onClick={showcase.togglePause}
            >
              {showcase.paused ? <Play aria-hidden="true" /> : <Pause aria-hidden="true" />}
            </button>
          )}
        </div>
      )}
      <div className="ngds-welcome__hint">{hint}</div>
    </div>
  );
}
