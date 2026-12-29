import type {
  AlertClosureReason,
  AlertSeverity,
  AlertThresholdContext,
} from "../../api/types";

const SEVERITY_LABEL: Record<AlertSeverity, string> = {
  info: "Info",
  warning: "Warning",
  error: "Error",
  critical: "Critical",
};

const CLOSURE_COPY: Record<AlertClosureReason, string> = {
  measurement_recovered: "Returned to target",
  manual: "Closed manually",
  rule_disabled: "Closed when rule was disabled",
  rule_changed: "Closed when rule changed",
  rule_deleted: "Closed when rule was deleted",
  node_removed: "Closed when node was removed",
  node_moved: "Closed when node was moved",
  node_generation_changed: "Closed when node was reconfigured",
  topology_changed: "Closed after topology changed",
  legacy_duplicate: "Closed during lifecycle reconciliation",
};

export function alertSeverityLabel(severity: AlertSeverity): string {
  return SEVERITY_LABEL[severity];
}

export function alertSeverityTone(
  severity: AlertSeverity,
): "info" | "warning" | "danger" {
  if (severity === "critical") return "danger";
  if (severity === "error") return "warning";
  return severity;
}

export function alertThresholdLabel(
  context: AlertThresholdContext | null,
  unit: string | null,
): string | null {
  if (!context?.operator) return null;
  const suffix = unit ? ` ${unit}` : "";
  const scalar = formattedNumber(context.threshold_value);
  const minimum = formattedNumber(context.threshold_min);
  const maximum = formattedNumber(context.threshold_max);

  switch (context.operator) {
    case "lt": return scalar === null ? null : `Below ${scalar}${suffix}`;
    case "lte": return scalar === null ? null : `At or below ${scalar}${suffix}`;
    case "gt": return scalar === null ? null : `Above ${scalar}${suffix}`;
    case "gte": return scalar === null ? null : `At or above ${scalar}${suffix}`;
    case "eq": return scalar === null ? null : `Equal to ${scalar}${suffix}`;
    case "neq": return scalar === null ? null : `Not equal to ${scalar}${suffix}`;
    case "outside_range":
      return minimum === null || maximum === null
        ? null
        : `Outside ${minimum}–${maximum}${suffix}`;
    case "inside_range":
      return minimum === null || maximum === null
        ? null
        : `Inside ${minimum}–${maximum}${suffix}`;
  }
}

/** Unknown future reasons remain truthful without leaking a wire enum. */
export function alertClosureLabel(reason: string | null): string {
  if (!reason) return "Closed";
  return CLOSURE_COPY[reason as AlertClosureReason] ?? "Closed for a lifecycle change";
}

function formattedNumber(value: number | null | undefined): string | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
}
