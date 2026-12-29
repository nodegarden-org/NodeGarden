import type { AlertEvent, AlertRule } from "../../api/types";
import { isLiving, presentLiving } from "../../lib/livingAssessment";
import type {
  CompletenessAssessment,
  MeasurementInventoryItem,
  TrustAssessment,
} from "../../api/nodeDetail";

export type TrustPresentation = {
  label: string;
  message: string | null;
};

export function presentTrust(trust: TrustAssessment): TrustPresentation {
  const message = trust.primary_reason?.message ?? null;
  switch (trust.status) {
    case "reliable":
      return { label: "Reliable", message: null };
    case "attention":
      return { label: "Limited", message };
    case "unreliable":
      return { label: "Unreliable", message };
    case "unknown":
      return {
        label: "Unavailable",
        message: message ?? "NodeGarden cannot currently assess this instrument.",
      };
  }
}

export type CompletenessPresentation = {
  visible: boolean;
  label: string;
  message: string | null;
};

export function presentCompleteness(
  completeness: CompletenessAssessment,
): CompletenessPresentation {
  if (completeness.status === "complete" || completeness.status === "not_applicable") {
    return { visible: false, label: "", message: null };
  }
  if (completeness.status === "incomplete") {
    return {
      visible: true,
      label: "Evidence incomplete",
      message: completeness.primary_reason?.message ?? null,
    };
  }
  return {
    visible: true,
    label: "Evidence coverage unavailable",
    message: completeness.primary_reason?.message ?? null,
  };
}

export type ReadingTechnicalPresentation = {
  label: string;
  reason: string | null;
  valueKind: "current" | "last" | "none";
};

/**
 * Frozen technical-state priority. This maps canonical fields to copy; it
 * does not calculate a measurement state or consult node connectivity.
 */
export function presentReadingTechnicalState(
  item: MeasurementInventoryItem,
): ReadingTechnicalPresentation {
  // An uninterpreted sample can never supply a semantic number. An
  // unresolved episode is separate evidence, even during calibration.
  if (item.state !== "failed" && item.interpretation !== "READY") {
    const interpretation = presentInterpretation(item);
    return {
      label: interpretation.placeholder ?? "Interpretation required",
      reason: interpretation.note,
      valueKind: "none",
    };
  }
  if (item.state === "failed") {
    return {
      label: "Reading failed",
      reason: item.error?.message ?? null,
      valueKind: item.latest ? "last" : "none",
    };
  }
  if (!item.has_reported) {
    return {
      label: "No reading received",
      reason: null,
      valueKind: "none",
    };
  }
  if (item.state === "stale") {
    return {
      label: "Reading is stale",
      reason: null,
      valueKind: item.latest ? "last" : "none",
    };
  }
  if (item.state === "unknown") {
    return {
      label: "Reading status unavailable",
      reason: item.calibration_workflow?.state === "calibrating"
        ? "Calibration is in progress."
        : null,
      valueKind: item.latest ? "last" : "none",
    };
  }
  return {
    label: "Current reading",
    reason: null,
    valueKind: item.latest ? "current" : "none",
  };
}

function belongsToReading(event: AlertEvent, item: MeasurementInventoryItem, nodeId: string) {
  return event?.lifecycle_status === "open" && event.node_id === nodeId
    && event.measurement_id === item.measurement_id;
}

/** Check the wire binding only. Never derive a verdict from event counts. */
export function hasReadingEvidence(item: MeasurementInventoryItem, nodeId: string): boolean {
  return isLiving(item.living) && item.living.node_id === nodeId
    && item.living.measurement_id === item.measurement_id
    && Array.isArray(item.open_episodes)
    && item.open_episodes.length >= item.living.open_alert_count
    && item.open_episodes.every((event) => belongsToReading(event, item, nodeId));
}

/** Present the Hub decision and the actual sample as independent facts. */
export function presentReading(item: MeasurementInventoryItem, nodeId: string, current: boolean) {
  const technical = presentReadingTechnicalState(item);
  const complete = hasReadingEvidence(item, nodeId);
  const verified = current && complete;
  return {
    verdict: presentLiving(item.living, verified),
    episodes: complete ? item.open_episodes : Array.isArray(item.open_episodes)
      ? item.open_episodes.filter((event) => belongsToReading(event, item, nodeId)) : [],
    episodesUnavailable: !complete,
    technical,
    valueKind: !verified && technical.valueKind === "current" ? "last" : technical.valueKind,
  } as const;
}

export function numericHistoryApplies(item: MeasurementInventoryItem): boolean {
  // An uninterpreted measurement has no semantic series to chart. Its raw
  // evidence is shown on the card, not plotted under a pH/EC/% axis.
  if (item.interpretation !== "READY") return false;
  if (item.latest && typeof item.latest.value !== "number") return false;
  return item.semantic_type !== "state" && item.semantic_type !== "boolean";
}

// ---------------------------------------------------------------------------
// Interpretation presentation
// ---------------------------------------------------------------------------

export type InterpretationPresentation = {
  /** True when the row should show a real value in its unit. */
  showsSemanticValue: boolean;
  /** Replaces the value when interpretation is unavailable. */
  placeholder: string | null;
  /** Raw hardware evidence, shown because it is honest — never as the value. */
  rawEvidence: string | null;
  /** Label for the action that resolves it. */
  actionLabel: string | null;
  /** One-line explanation. */
  note: string | null;
};

/**
 * Node Detail's reading presentation for the canonical interpretation state.
 *
 * The rule this encodes: a raw ADC count is shown AS a raw ADC count, next to
 * a plain statement that interpretation is missing. It is never rendered as
 * "1723 pH". The state itself comes from the hub — nothing here re-derives it
 * from device type or calibration records.
 */
export function presentInterpretation(
  item: MeasurementInventoryItem,
): InterpretationPresentation {
  if (item.interpretation === "READY") {
    return {
      showsSemanticValue: true,
      placeholder: null,
      rawEvidence: null,
      actionLabel: null,
      note: null,
    };
  }
  const raw = item.latest?.raw;
  const rawEvidence = typeof raw === "number" ? `${raw} ADC` : null;
  if (item.interpretation === "CALIBRATION_REQUIRED") {
    return {
      showsSemanticValue: false,
      placeholder: "Calibration required",
      rawEvidence,
      actionLabel: "Calibrate",
      note: rawEvidence
        ? "Calibrate this sensor to interpret the raw signal."
        : "Calibrate this sensor to turn its signal into a reading.",
    };
  }
  const moisture = item.semantic_type === "moisture";
  return {
    showsSemanticValue: false,
    placeholder: moisture ? "Set moisture range" : "Set output range",
    rawEvidence,
    actionLabel: "Set range",
    note: rawEvidence
      ? "Set the sensor range to interpret the raw signal."
      : "Set this sensor's range to turn its signal into a reading.",
  };
}

export function enabledRulesForMeasurement(
  rules: AlertRule[],
  measurementId: string,
): AlertRule[] {
  return rules.filter((rule) => rule.enabled && rule.measurement_id === measurementId);
}

export function formatScalar(value: number | string | boolean): string {
  if (typeof value === "number") {
    return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
  }
  if (typeof value === "boolean") return value ? "True" : "False";
  return value;
}
