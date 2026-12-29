/**
 * The one post-provision interpretation interaction.
 *
 * pH calibration, EC calibration and soil range-setting all render through
 * this component. It owns the step progression, the live stability panel, the
 * reference control, capture, review, apply and the advanced disclosure.
 * Everything sensor-specific arrives as a SensorInterpretationProfile; every
 * backend difference arrives as an InterpretationAdapter.
 *
 * Beginner path deliberately shows: what to do, whether the sensor has
 * settled, and the reference value. Raw ADC counts, slope, offset, standard
 * deviation and drift live under "Advanced details" — they are troubleshooting
 * facts, not the task.
 */

import { useState, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  Info,
  Loader2,
  RotateCcw,
} from "lucide-react";
import type { ActionAvailability } from "../../../api/nodeDetail";
import { ModalDialog } from "../../../components/ModalDialog";
import {
  TRAIL_STEPS,
  activePointIndex,
  canCapture,
  derivePhase,
  formatCoefficient,
  previewFit,
  trailIndex,
  validateReferenceInput,
  type CapturedPoint,
  type LiveSignal,
  type SensorInterpretationProfile,
  type WizardPhase,
} from "./interpretationModel";
import "../CalibrationWizard.css";

export type InterpretationBlocker = {
  message: string;
  action?: { label: string; run: () => void };
};

export type InterpretationResult = {
  tone: "applied" | "pending" | "rejected";
  title: string;
  body: string;
  footnote: string | null;
};

/**
 * What a backend must provide. Calibration (session + coefficients) and
 * scaling (config params) still use different endpoints in this pass — the
 * adapter is where that difference stops.
 */
export type InterpretationAdapter = {
  loading: boolean;
  loadError: boolean;
  retry: () => void;
  /** Hub-derived availability for this device's interpretation action. */
  availability: ActionAvailability | null;
  /** Conditions that must clear before starting (pending record, other session…). */
  blockers: InterpretationBlocker[];
  /** Calibration: a session exists. Scaling: no session model, always true. */
  started: boolean;
  signal: LiveSignal;
  points: CapturedPoint[];
  result: InterpretationResult | null;
  busy: { start: boolean; capture: boolean; apply: boolean };
  errors: { start: string | null; capture: string | null; apply: string | null };
  start: () => void;
  /** `reference` is CANONICAL. Fixed-anchor profiles pass their fixed value. */
  capture: (pointIndex: 0 | 1, reference: number) => void;
  apply: () => void;
  startOver: () => void;
  /** Extra rows for the Advanced details disclosure. */
  advanced: { label: string; value: string }[];
  /** Overrides the profile's reference control (generic_analog supplies its own). */
  referenceOverride?: SensorInterpretationProfile["reference"];
  /** Extra controls rendered under the reference field (e.g. a custom unit). */
  referenceExtras?: ReactNode;
};

export function InterpretationWizard({
  profile,
  deviceId,
  adapter,
  onClose,
}: {
  profile: SensorInterpretationProfile;
  deviceId: string;
  adapter: InterpretationAdapter;
  onClose: () => void;
}) {
  const [referenceInput, setReferenceInput] = useState("");
  const [inputError, setInputError] = useState<string | null>(null);

  const reference = adapter.referenceOverride ?? profile.reference;
  const phase = derivePhase({
    started: adapter.started,
    capturedCount: adapter.points.length,
    applied: adapter.result !== null,
  });
  const pointIndex = activePointIndex(phase);

  function handleCapture(index: 0 | 1) {
    setInputError(null);
    const spec = profile.points[index];

    // Fixed semantic anchor (soil dry/wet): nothing to type or validate.
    if (spec.fixedValue !== null) {
      adapter.capture(index, spec.fixedValue);
      return;
    }
    if (!reference) return;

    const used = index === 1 ? adapter.points[0]?.referenceValue ?? null : null;
    const validation = validateReferenceInput(referenceInput, reference, used);
    if (!validation.ok) {
      setInputError(validation.message);
      return;
    }
    adapter.capture(index, validation.canonical);
    setReferenceInput("");
  }

  function handleStartOver() {
    setReferenceInput("");
    setInputError(null);
    adapter.startOver();
  }

  return (
    <ModalDialog
      title={profile.title}
      description={`${deviceId} · ${profile.subtitle}`}
      onClose={onClose}
    >
      {adapter.loading ? (
        <p className="calw-boundary" role="status">Loading the current state…</p>
      ) : adapter.loadError ? (
        <div className="calw-boundary" role="alert">
          <AlertTriangle size={18} />
          <div>
            <strong>This device's interpretation state is unavailable</strong>
            <p>Nothing has been assumed about the sensor. Retry to reconcile.</p>
            <button className="ng-btn ng-btn--ghost" type="button" onClick={adapter.retry}>
              Retry
            </button>
          </div>
        </div>
      ) : (
        <>
          <StepTrail phase={phase} capturedCount={adapter.points.length} labels={profile.trailLabels} />

          {phase === "prepare" && (
            <PrepareStep
              profile={profile}
              adapter={adapter}
              onStart={adapter.start}
            />
          )}

          {pointIndex !== null && (
            <ReferenceStep
              profile={profile}
              reference={reference}
              pointIndex={pointIndex}
              signal={adapter.signal}
              busy={adapter.busy.capture}
              serverError={adapter.errors.capture}
              inputError={inputError}
              referenceInput={referenceInput}
              usedReference={pointIndex === 1 ? adapter.points[0]?.referenceValue ?? null : null}
              advanced={adapter.advanced}
              extras={adapter.referenceExtras}
              onReferenceInput={(value) => { setReferenceInput(value); setInputError(null); }}
              onCapture={() => handleCapture(pointIndex)}
              onCancel={handleStartOver}
            />
          )}

          {phase === "review" && (
            <ReviewStep
              profile={profile}
              reference={reference}
              points={adapter.points}
              advanced={adapter.advanced}
              busy={adapter.busy.apply}
              error={adapter.errors.apply}
              onApply={adapter.apply}
              onStartOver={handleStartOver}
            />
          )}

          {phase === "result" && adapter.result && (
            <ResultStep result={adapter.result} advanced={adapter.advanced} onClose={onClose} />
          )}
        </>
      )}
    </ModalDialog>
  );
}

// ---------------------------------------------------------------------------
// Step trail
// ---------------------------------------------------------------------------

function StepTrail({ phase, capturedCount, labels }: {
  phase: WizardPhase;
  capturedCount: number;
  labels: [string, string];
}) {
  const steps = [TRAIL_STEPS[0], labels[0], labels[1], TRAIL_STEPS[3], TRAIL_STEPS[4]];
  const active = trailIndex(phase);
  return (
    <ol className="calw-trail" aria-label="Progress">
      {steps.map((label, index) => {
        const done =
          index < active ||
          (index === 1 && capturedCount >= 1) ||
          (index === 2 && capturedCount >= 2) ||
          phase === "result";
        const current = index === active && phase !== "result";
        return (
          <li
            key={label}
            className={`calw-trail-step${done ? " calw-trail-step--done" : ""}${current ? " calw-trail-step--active" : ""}`}
            aria-current={current ? "step" : undefined}
          >
            <span className="calw-trail-dot">{done ? <Check size={12} /> : index + 1}</span>
            <span className="calw-trail-label">{label}</span>
          </li>
        );
      })}
    </ol>
  );
}

// ---------------------------------------------------------------------------
// Prepare
// ---------------------------------------------------------------------------

function PrepareStep({ profile, adapter, onStart }: {
  profile: SensorInterpretationProfile;
  adapter: InterpretationAdapter;
  onStart: () => void;
}) {
  const available = adapter.availability?.availability === "immediate";
  const hardBlock = adapter.blockers.length > 0;
  return (
    <div className="calw-step">
      <p className="calw-lede">{profile.lede}</p>
      <ol className="calw-guided-list">
        {profile.preparation.map((line) => <li key={line}>{line}</li>)}
      </ol>

      {adapter.blockers.map((blocker) => (
        <div className="calw-banner calw-banner--warn" key={blocker.message}>
          <AlertTriangle size={16} />
          <div className="calw-banner-body">
            <span>{blocker.message}</span>
            {blocker.action && (
              <button
                className="ng-btn ng-btn--ghost calw-inline-btn"
                type="button"
                onClick={blocker.action.run}
                disabled={adapter.busy.start}
              >
                {blocker.action.label}
              </button>
            )}
          </div>
        </div>
      ))}

      {!available && adapter.availability?.reason_message && (
        <div className="calw-banner calw-banner--warn" id="calw-availability-reason">
          <Info size={16} />
          <span>{adapter.availability.reason_message}</span>
        </div>
      )}

      {adapter.errors.start && (
        <div className="calw-banner calw-banner--error" role="alert">
          <AlertTriangle size={16} />
          <span>{adapter.errors.start}</span>
        </div>
      )}

      <div className="calw-actions calw-actions--end">
        <button
          className="ng-btn ng-btn--primary"
          type="button"
          onClick={() => { if (available && !hardBlock) onStart(); }}
          disabled={adapter.busy.start || hardBlock}
          aria-disabled={!available}
          aria-describedby={!available ? "calw-availability-reason" : undefined}
        >
          {adapter.busy.start
            ? <><Loader2 size={15} className="calw-spin" /> Starting…</>
            : <>{profile.startLabel} <ArrowRight size={15} /></>}
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Reference capture
// ---------------------------------------------------------------------------

function ReferenceStep({
  profile,
  reference,
  pointIndex,
  signal,
  busy,
  serverError,
  inputError,
  referenceInput,
  usedReference,
  advanced,
  extras,
  onReferenceInput,
  onCapture,
  onCancel,
}: {
  profile: SensorInterpretationProfile;
  reference: SensorInterpretationProfile["reference"];
  pointIndex: 0 | 1;
  signal: LiveSignal;
  busy: boolean;
  serverError: string | null;
  inputError: string | null;
  referenceInput: string;
  usedReference: number | null;
  advanced: { label: string; value: string }[];
  extras: ReactNode;
  onReferenceInput: (value: string) => void;
  onCapture: () => void;
  onCancel: () => void;
}) {
  const spec = profile.points[pointIndex];
  const fixed = spec.fixedValue !== null;
  const typedValue = Number(referenceInput);
  const duplicate =
    !fixed && reference !== null && usedReference !== null &&
    referenceInput.trim() !== "" && Number.isFinite(typedValue) &&
    reference.toCanonical(typedValue) === usedReference;
  const referenceReady = fixed || (referenceInput.trim() !== "" && Number.isFinite(typedValue) && !duplicate);
  const captureEnabled = canCapture({ signal, referenceReady, busy });

  return (
    <div className="calw-step">
      <div className="calw-step-head">
        <h3 className="calw-step-title">{spec.title}</h3>
        <p className="calw-step-copy">{spec.instruction}</p>
      </div>

      {/* Stability is the hero. The raw count lives in Advanced details. */}
      <div className={`calw-reading calw-reading--${signal.state}`}>
        <span className="calw-reading-label">Sensor signal</span>
        <span className="calw-reading-value">
          {signal.state === "stable"
            ? <><CheckCircle2 size={22} aria-hidden="true" /> Stable</>
            : <><Loader2 size={22} className="calw-spin" aria-hidden="true" /> {signal.state === "waiting" ? "Waiting" : "Settling"}</>}
        </span>
        <span className="calw-reading-status">{signal.message}</span>
      </div>

      {signal.warning && (
        <div className="calw-banner calw-banner--warn" role="alert">
          <AlertTriangle size={16} />
          <span>{signal.warning}</span>
        </div>
      )}

      {fixed ? (
        <p className="calw-field-hint">
          This reference is fixed at <strong>{spec.fixedValueLabel}</strong> — capture the
          sensor's reading in this condition and NodeGarden records what it means.
        </p>
      ) : reference ? (
        <div className="calw-field">
          <label className="calw-field-label" htmlFor="interp-reference">
            {reference.label}
          </label>
          {reference.presets.length > 0 && (
            <div className="calw-chips">
              {reference.presets.map((canonical) => {
                const used = usedReference !== null && canonical === usedReference;
                const selected =
                  referenceInput.trim() !== "" && Number.isFinite(typedValue) &&
                  reference.toCanonical(typedValue) === canonical;
                return (
                  <button
                    key={canonical}
                    type="button"
                    className={`calw-chip${selected ? " calw-chip--selected" : ""}`}
                    onClick={() => onReferenceInput(reference.formatDisplay(canonical))}
                    disabled={used}
                    title={used ? "Already used for the first reference" : undefined}
                  >
                    {reference.formatDisplay(canonical)} {reference.displayUnit}
                  </button>
                );
              })}
            </div>
          )}
          <div className="calw-field-input">
            <input
              id="interp-reference"
              type="number"
              inputMode="decimal"
              step={reference.inputStep}
              value={referenceInput}
              onChange={(event) => onReferenceInput(event.target.value)}
              placeholder={reference.presets.length ? reference.formatDisplay(reference.presets[0]) : ""}
              aria-invalid={Boolean(inputError || duplicate)}
              aria-describedby="interp-reference-helper"
            />
            <span className="calw-field-unit">{reference.displayUnit}</span>
          </div>
          <p id="interp-reference-helper" className="calw-field-hint">{reference.helper}</p>
          {duplicate && (
            <p className="calw-field-hint calw-field-hint--warn">
              This matches the first reference. The two must differ to compute a result.
            </p>
          )}
        </div>
      ) : null}

      {extras}

      {(inputError || serverError) && (
        <div className="calw-banner calw-banner--error" role="alert">
          <AlertTriangle size={16} />
          <span>{inputError ?? serverError}</span>
        </div>
      )}

      <AdvancedDetails signal={signal} rows={advanced} />

      <div className="calw-actions">
        <button className="ng-btn ng-btn--ghost" type="button" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
        <button className="ng-btn ng-btn--primary" type="button" onClick={onCapture} disabled={!captureEnabled}>
          {busy
            ? <><Loader2 size={15} className="calw-spin" /> Capturing…</>
            : <><Check size={15} /> Capture {spec.title.toLowerCase()}</>}
        </button>
      </div>
      {signal.state !== "stable" && (
        <p className="calw-foot-hint">Capture unlocks once the reading is stable.</p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Review
// ---------------------------------------------------------------------------

function ReviewStep({
  profile,
  reference,
  points,
  advanced,
  busy,
  error,
  onApply,
  onStartOver,
}: {
  profile: SensorInterpretationProfile;
  reference: SensorInterpretationProfile["reference"];
  points: CapturedPoint[];
  advanced: { label: string; value: string }[];
  busy: boolean;
  error: string | null;
  onApply: () => void;
  onStartOver: () => void;
}) {
  const fit = previewFit(points[0], points[1]);
  const displayUnit = reference?.displayUnit ?? "";
  const format = (value: number) =>
    reference ? reference.formatDisplay(value) : String(value);

  return (
    <div className="calw-step">
      <div className="calw-step-head">
        <h3 className="calw-step-title">Review</h3>
        <p className="calw-step-copy">{profile.reviewCopy}</p>
      </div>

      <div className="calw-points">
        {points.map((point, index) => (
          <div key={index} className="calw-point-card">
            <span className="calw-point-tag">{profile.trailLabels[index]}</span>
            <span className="calw-point-value">
              {profile.points[index].fixedValueLabel ?? `${format(point.referenceValue)} ${displayUnit}`}
            </span>
          </div>
        ))}
      </div>

      {!fit.valid && (
        <div className="calw-banner calw-banner--error" role="alert">
          <AlertTriangle size={16} />
          <span>
            The sensor signal did not change between the two references, so no result can
            be computed. Start over and make sure the two conditions are clearly different.
          </span>
        </div>
      )}

      <AdvancedDetails
        rows={[
          ...points.map((point, index) => ({
            label: `${profile.trailLabels[index]} raw`,
            value: `${point.raw} ADC${point.stddev != null ? ` (σ ${point.stddev})` : ""}`,
          })),
          ...(fit.valid ? [
            { label: "slope", value: formatCoefficient(fit.slope) },
            { label: "offset", value: formatCoefficient(fit.offset) },
          ] : []),
          ...advanced,
        ]}
      />

      {error && (
        <div className="calw-banner calw-banner--error" role="alert">
          <AlertTriangle size={16} /><span>{error}</span>
        </div>
      )}

      <div className="calw-actions">
        <button className="ng-btn ng-btn--ghost" type="button" onClick={onStartOver} disabled={busy}>
          <RotateCcw size={15} /> Start over
        </button>
        <button className="ng-btn ng-btn--primary" type="button" onClick={onApply} disabled={busy || !fit.valid}>
          {busy ? <><Loader2 size={15} className="calw-spin" /> Saving…</> : profile.applyLabel}
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Result
// ---------------------------------------------------------------------------

function ResultStep({ result, advanced, onClose }: {
  result: InterpretationResult;
  advanced: { label: string; value: string }[];
  onClose: () => void;
}) {
  return (
    <div className="calw-step calw-step--result">
      <span className={`calw-result-icon calw-result-icon--${result.tone === "applied" ? "active" : result.tone === "rejected" ? "invalid" : "pending"}`}>
        {result.tone === "applied"
          ? <CheckCircle2 size={26} />
          : result.tone === "rejected"
            ? <AlertTriangle size={26} />
            : <Loader2 size={26} className="calw-spin" />}
      </span>
      <h3 className="calw-step-title">{result.title}</h3>
      <p className="calw-step-copy">{result.body}</p>

      <AdvancedDetails rows={advanced} />

      {result.footnote && (
        <p className="calw-foot-hint calw-foot-hint--center">{result.footnote}</p>
      )}

      <div className="calw-actions calw-actions--center">
        <button className="ng-btn ng-btn--primary" type="button" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Advanced disclosure — raw counts, statistics and coefficients live here only
// ---------------------------------------------------------------------------

function AdvancedDetails({ signal, rows }: {
  signal?: LiveSignal;
  rows: { label: string; value: string }[];
}) {
  const signalRows: { label: string; value: string }[] = [];
  if (signal) {
    if (signal.raw !== null) signalRows.push({ label: "Raw signal", value: `${signal.raw} ADC` });
    if (signal.detail.samples != null) signalRows.push({ label: "Samples", value: String(signal.detail.samples) });
    if (signal.detail.driftPercent != null) signalRows.push({ label: "Drift", value: `${signal.detail.driftPercent.toFixed(2)}%` });
    if (signal.detail.stddev != null) signalRows.push({ label: "Std deviation", value: signal.detail.stddev.toFixed(1) });
    if (signal.detail.ageSeconds != null) signalRows.push({ label: "Reading age", value: `${Math.round(signal.detail.ageSeconds)}s` });
  }
  const all = [...signalRows, ...rows];
  if (all.length === 0) return null;
  return (
    <details className="calw-advanced">
      <summary>Advanced details</summary>
      <dl className="calw-advanced-list">
        {all.map((row) => (
          <div key={`${row.label}:${row.value}`}>
            <dt>{row.label}</dt>
            <dd>{row.value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
