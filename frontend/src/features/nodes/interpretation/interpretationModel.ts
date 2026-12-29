/**
 * Sensor interpretation — the shared interaction core.
 *
 * pH calibration, EC calibration and soil "set moisture range" are one
 * interaction with different vocabulary:
 *
 *   Prepare → First reference → Second reference → Review → Apply
 *
 * and within each reference step the same loop: the sensor settles, the UI
 * says Stable, the user supplies or confirms a reference, the point is
 * captured. The user learns it once.
 *
 * Everything sensor-specific is DATA (a SensorInterpretationProfile), not a
 * branch: terminology, units, recommended references, whether custom values
 * are allowed, fixed reference labels, instructions, and the backend adapter.
 * A future SensorRecipe can supply exactly those fields without touching this
 * module or the component that renders it.
 *
 * This file is deliberately free of React so the state transitions can be
 * tested directly rather than through markup.
 */

// ---------------------------------------------------------------------------
// Profile — the per-sensor data a recipe will eventually provide
// ---------------------------------------------------------------------------

/** Which backend the profile applies through. The UI is identical either way. */
export type InterpretationMode = "calibration" | "scaling";

/**
 * The reference-value control for one wizard.
 *
 * ONE control, no "where did the truth come from?" question: NodeGarden does
 * not need to know whether 1.413 came off a bottle or a handheld meter.
 * `presets` are CANONICAL values; the control renders them via
 * `formatDisplay` and converts typed input with `toCanonical`.
 */
export type ReferenceInputSpec = {
  label: string;
  helper: string;
  /** Unit shown to the user (may differ from the canonical unit). */
  displayUnit: string;
  /** Unit actually sent to the API and stored. */
  canonicalUnit: string;
  inputStep: string;
  /** Recommended references, in CANONICAL units. */
  presets: number[];
  allowCustom: boolean;
  toCanonical: (displayValue: number) => number;
  formatDisplay: (canonicalValue: number) => string;
};

/** One of the two reference points a wizard captures. */
export type ReferencePointSpec = {
  /** Step heading, e.g. "Reference point 1 of 2" or "Dry reference". */
  title: string;
  /** What the user physically does before capturing. */
  instruction: string;
  /**
   * A fixed semantic anchor the user does NOT type — soil dry = 0 %,
   * wet = 100 %. Null means the user supplies the reference value.
   */
  fixedValue: number | null;
  fixedValueLabel: string | null;
  /** Backend anchor key for scaling mode ("dry" / "wet"). */
  anchorKey?: string;
};

export type SensorInterpretationProfile = {
  deviceType: string;
  mode: InterpretationMode;
  /** "Calibrate pH probe" / "Set moisture range" — product terminology. */
  title: string;
  subtitle: string;
  /** Primary verb, e.g. "Start calibration" / "Start setting the range". */
  startLabel: string;
  applyLabel: string;
  lede: string;
  preparation: string[];
  points: [ReferencePointSpec, ReferencePointSpec];
  /** Null when both points are fixed anchors (soil). */
  reference: ReferenceInputSpec | null;
  /** Step-trail labels for the two reference steps. */
  trailLabels: [string, string];
  reviewCopy: string;
  resultPendingCopy: string;
};

// ---------------------------------------------------------------------------
// Live signal — "is the sensor settled enough to capture?"
// ---------------------------------------------------------------------------

export type LiveSignalState = "waiting" | "settling" | "stable";

export type LiveSignal = {
  raw: number | null;
  state: LiveSignalState;
  /** One short line under the raw value. */
  message: string;
  /** Advanced-details facts. Never promoted to the main path. */
  detail: {
    samples?: number | null;
    driftPercent?: number | null;
    stddev?: number | null;
    ageSeconds?: number | null;
  };
  /** A blocking condition worth calling out (probe not settling, stale read). */
  warning: string | null;
};

export const WAITING_SIGNAL: LiveSignal = {
  raw: null,
  state: "waiting",
  message: "Waiting for the sensor to report…",
  detail: {},
  warning: null,
};

/**
 * Calibration-mode signal: a live ADC stream with hub-side stability
 * detection. Stability, not the raw number, is the headline.
 */
export function calibrationSignal(input: {
  raw: number | null;
  streaming: boolean;
  isStable: boolean;
  samples: number;
  driftPercent: number | null;
  stddev: number | null;
  timedOut: boolean;
}): LiveSignal {
  const warning = input.timedOut && !input.isStable
    ? "The reading still isn't settling. Check that the probe is fully submerged and the liquid is still."
    : null;
  if (!input.streaming || input.raw === null) {
    return { ...WAITING_SIGNAL, warning, message: "Waiting for the node to start streaming…" };
  }
  if (input.isStable) {
    return {
      raw: input.raw,
      state: "stable",
      message: "Stable — ready to capture",
      detail: { samples: input.samples, driftPercent: input.driftPercent, stddev: input.stddev },
      warning,
    };
  }
  return {
    raw: input.raw,
    state: "settling",
    message: "Settling…",
    detail: { samples: input.samples, driftPercent: input.driftPercent, stddev: input.stddev },
    warning,
  };
}

/**
 * Scaling-mode signal: no calibration stream exists, so "settled" means
 * "the node has published a reading recent enough for the hub to capture".
 * Same three states, same vocabulary, physically honest for this path.
 */
export function scalingSignal(input: {
  raw: number | null;
  ageSeconds: number | null;
  maxAgeSeconds: number;
}): LiveSignal {
  if (input.raw === null || input.ageSeconds === null) {
    return { ...WAITING_SIGNAL, message: "Waiting for the sensor to report a reading…" };
  }
  if (input.ageSeconds > input.maxAgeSeconds) {
    return {
      raw: input.raw,
      state: "settling",
      message: "Waiting for a fresher reading…",
      detail: { ageSeconds: input.ageSeconds },
      warning:
        "The last reading is older than the capture window. The node publishes on its reading interval — wait for the next one.",
    };
  }
  return {
    raw: input.raw,
    state: "stable",
    message: "Stable — ready to capture",
    detail: { ageSeconds: input.ageSeconds },
    warning: null,
  };
}

// ---------------------------------------------------------------------------
// Phase progression
// ---------------------------------------------------------------------------

export type WizardPhase = "prepare" | "point1" | "point2" | "review" | "result";

export function derivePhase(input: {
  /** Calibration: a session exists. Scaling: always true (no session model). */
  started: boolean;
  capturedCount: number;
  applied: boolean;
}): WizardPhase {
  if (input.applied) return "result";
  if (!input.started) return "prepare";
  if (input.capturedCount === 0) return "point1";
  if (input.capturedCount === 1) return "point2";
  return "review";
}

/** Zero-based index of the reference point the phase is working on. */
export function activePointIndex(phase: WizardPhase): 0 | 1 | null {
  if (phase === "point1") return 0;
  if (phase === "point2") return 1;
  return null;
}

export const TRAIL_STEPS = ["Prepare", "Point 1", "Point 2", "Review", "Done"] as const;

export function trailIndex(phase: WizardPhase): number {
  switch (phase) {
    case "prepare": return 0;
    case "point1": return 1;
    case "point2": return 2;
    case "review": return 3;
    case "result": return 4;
  }
}

// ---------------------------------------------------------------------------
// Reference value validation
// ---------------------------------------------------------------------------

export type ReferenceValidation =
  | { ok: true; canonical: number }
  | { ok: false; reason: "empty" | "not_a_number" | "duplicate"; message: string };

/**
 * Validate what the user typed against the profile's reference control.
 * Returns the CANONICAL value on success — the display number never escapes
 * this function.
 */
export function validateReferenceInput(
  input: string,
  spec: ReferenceInputSpec,
  alreadyUsedCanonical: number | null,
): ReferenceValidation {
  if (input.trim() === "") {
    return { ok: false, reason: "empty", message: `Enter the known ${spec.label.toLowerCase()} of the liquid the probe is in.` };
  }
  const displayValue = Number(input);
  if (!Number.isFinite(displayValue)) {
    return { ok: false, reason: "not_a_number", message: "Enter a number." };
  }
  const canonical = spec.toCanonical(displayValue);
  if (alreadyUsedCanonical !== null && canonical === alreadyUsedCanonical) {
    return {
      ok: false,
      reason: "duplicate",
      message: `This matches the first reference (${spec.formatDisplay(alreadyUsedCanonical)} ${spec.displayUnit}). The two references must differ.`,
    };
  }
  return { ok: true, canonical };
}

/** Capture is gated on stability first — the reference value second. */
export function canCapture(input: {
  signal: LiveSignal;
  referenceReady: boolean;
  busy: boolean;
}): boolean {
  return input.signal.state === "stable" && input.referenceReady && !input.busy;
}

// ---------------------------------------------------------------------------
// Captured points
// ---------------------------------------------------------------------------

export type CapturedPoint = {
  /** Canonical reference value this point represents. */
  referenceValue: number;
  /** Raw ADC count captured for it. */
  raw: number;
  stddev: number | null;
};

/** Preview of the linear fit two captured points produce. */
export type FitPreview = {
  valid: boolean;
  slope: number;
  offset: number;
};

export function previewFit(a: CapturedPoint, b: CapturedPoint): FitPreview {
  const rawSpan = b.raw - a.raw;
  if (rawSpan === 0) return { valid: false, slope: 0, offset: 0 };
  const slope = (b.referenceValue - a.referenceValue) / rawSpan;
  return { valid: true, slope, offset: a.referenceValue - slope * a.raw };
}

/** Six significant figures, trailing zeros trimmed — for advanced details. */
export function formatCoefficient(value: number): string {
  return String(Number(value.toPrecision(6)));
}
