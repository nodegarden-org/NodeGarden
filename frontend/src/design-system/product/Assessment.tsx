import { CircleCheck, CircleMinus, OctagonAlert, TriangleAlert } from "lucide-react";
import { ASSESSMENT_LABEL, assessmentStyle } from "./presentation";
import type { AssessmentPresentation, AssessmentState } from "./types";
import "./product.css";

/**
 * Shape differs per state as well as colour, so the state never depends
 * on colour alone (UX S02, DS-Q01). The visible label always carries it.
 */
export function AssessmentIcon({ state }: { state: AssessmentState }) {
  switch (state) {
    case "ok":
      return <CircleCheck aria-hidden="true" />;
    case "not_assessed":
      return <CircleMinus aria-hidden="true" />;
    case "critical":
      return <OctagonAlert aria-hidden="true" />;
    default:
      return <TriangleAlert aria-hidden="true" />;
  }
}

/**
 * Compact status capsule used inside a measurement card (A4.3 rev 0.3).
 * When nothing is needed, the concrete reason replaces the label
 * visually, and the label stays available to assistive technology.
 */
export function AssessmentStatus({ assessment }: { assessment: AssessmentPresentation }) {
  const label = ASSESSMENT_LABEL[assessment.state];
  return (
    <span className="ngds-status" style={assessmentStyle(assessment.state)} data-state={assessment.state}>
      <AssessmentIcon state={assessment.state} />
      {assessment.state === "ok" ? (
        <span><span className="ngds-sr-only">{label}: </span>{assessment.reason}</span>
      ) : (
        <span>{label}</span>
      )}
    </span>
  );
}

/** Assessment headline with its reason, for object cards and anchors. */
export function AssessmentLine({
  assessment,
  historical = false,
}: {
  assessment: AssessmentPresentation;
  /** Mark a retained last-known judgment as history, not current state. */
  historical?: boolean;
}) {
  return (
    <div className="ngds-assessment" style={assessmentStyle(assessment.state)} data-state={assessment.state}>
      <p className="ngds-assessment__label">
        <AssessmentIcon state={assessment.state} />
        <span>{ASSESSMENT_LABEL[assessment.state]}</span>
        {historical && <span className="ngds-assessment__historical">Last known</span>}
      </p>
      <p className="ngds-assessment__reason">{assessment.reason}</p>
    </div>
  );
}
