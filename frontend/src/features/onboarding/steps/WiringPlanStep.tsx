/**
 * Step: the production visual guide for the real WiringPlan preview.
 *
 * This is where the measurement-first flow meets the hub. The plan comes from
 * `POST /api/nodes/{id}/wiring-plan` and nothing here recomputes any part of
 * it — no pins, no buses, no device ids, no config defaults. WiringGuide
 * renders that exact object and also produces its accessible text equivalent.
 */

import { useEffect, useRef } from "react";
import { LoadingState } from "../../../components/LoadingState";
import type { WiringPlan } from "../../../api/wiringPlan";
import { plannerRefusal } from "../../../api/wiringPlan";
import { WiringGuide } from "../../wiringGuide/WiringGuide";
import type { HardwareResolution } from "../hardwareResolution";
import { plannerProblems, type PlannerRemedy } from "../plannerErrors";

type Props = {
  plan: WiringPlan | undefined;
  isLoading: boolean;
  error: unknown;
  resolution: HardwareResolution;
  onRemedy: (remedy: PlannerRemedy) => void;
  onNext: () => void;
  onBack: () => void;
};

export function WiringPlanStep({
  plan,
  isLoading,
  error,
  resolution,
  onRemedy,
  onNext,
  onBack,
}: Props) {
  const refusals = plannerRefusal(error);
  const problems = refusals ? plannerProblems(refusals, resolution.measurements) : [];
  const errorFocus = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!isLoading && (problems.length > 0 || error != null)) {
      errorFocus.current?.focus();
    }
  }, [error, isLoading, problems.length]);

  return (
    <div className="ob-step-content">
      <h2>Wire your Node</h2>

      <p className="ob-step-desc">
        Connect the sensors as shown. NodeGarden already chose the safe pins for this board.
      </p>

      {isLoading && <LoadingState message="Working out how this connects..." />}

      {!isLoading && problems.length > 0 && (
        <div
          className="ob-problem-list"
          ref={errorFocus}
          role="alert"
          aria-live="assertive"
          tabIndex={-1}
        >
          {problems.map((problem, index) => (
            <div key={`${problem.code}-${index}`} className="ob-problem">
              <h3 className="ob-problem-title">{problem.title}</h3>
              <p className="ob-problem-body">{problem.body}</p>
              {problem.remedies.length > 0 && (
                <div className="ob-problem-actions">
                  {problem.remedies.map((remedy) => (
                    <button
                      key={`${remedy.kind}-${remedy.label}`}
                      type="button"
                      className="ob-btn ob-btn--secondary ob-btn--small"
                      onClick={() => onRemedy(remedy)}
                    >
                      {remedy.label}
                    </button>
                  ))}
                </div>
              )}
              {/* The hub's own words, kept but never leading. Useful in a bug
                  report; not something a grower should have to read. */}
              <details className="ob-problem-detail">
                <summary>Technical detail</summary>
                <p className="ob-problem-message">{problem.detail}</p>
                <pre className="ob-config-json">
                  {JSON.stringify({ code: problem.code, context: problem.context }, null, 2)}
                </pre>
              </details>
            </div>
          ))}
        </div>
      )}

      {!isLoading && !refusals && error != null && (
        <div
          className="ob-error"
          ref={errorFocus}
          role="alert"
          aria-live="assertive"
          tabIndex={-1}
        >
          NodeGarden could not reach the hub to work out the wiring. Check the
          connection and try again.
        </div>
      )}

      {!isLoading && plan && (
        <>
          <WiringGuide plan={plan} />
          <p className="ob-hint wg-continue-note">
            Continue moves to the next setup step. It does not claim that a connection has been detected or verified.
          </p>
        </>
      )}

      <div className="ob-nav">
        <button className="ob-btn ob-btn--secondary" onClick={onBack}>Back</button>
        <button
          className="ob-btn ob-btn--primary"
          onClick={onNext}
          disabled={!plan}
        >
          Continue
        </button>
      </div>
    </div>
  );
}
