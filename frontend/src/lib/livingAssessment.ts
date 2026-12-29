/** O01 is decided by the Hub. This adapter only names the supplied verdict. */
export type LivingAssessment = {
  status: "green" | "amber" | "red" | "neutral";
  reason: string;
  message: string;
  node_id: string | null;
  measurement_id: string | null;
  data_gap: string | null;
  open_alert_count: number;
};

// Same presentation states as the isolated P5 components.
const presentation = {
  green: { state: "ok", label: "All good" },
  amber: { state: "attention", label: "Needs attention" },
  red: { state: "critical", label: "Critical" },
  neutral: { state: "not_assessed", label: "Not assessed" },
} as const;

/** A legacy or incomplete response cannot attest a current verdict. */
export function isLiving(living: LivingAssessment | undefined): living is LivingAssessment {
  return !!living && Object.hasOwn(presentation, living.status)
    && typeof living.reason === "string" && living.reason.length > 0
    && typeof living.message === "string" && living.message.length > 0
    && (living.node_id === null || typeof living.node_id === "string")
    && (living.measurement_id === null || typeof living.measurement_id === "string")
    && (living.data_gap === null || typeof living.data_gap === "string")
    && Number.isInteger(living.open_alert_count) && living.open_alert_count >= 0;
}

export function presentLiving(living: LivingAssessment | undefined, current = true) {
  if (!isLiving(living)) {
    return {
      ...presentation.neutral,
      reason: "Assessment unavailable.",
      dataGap: null,
      historical: false,
      alerts: null,
    };
  }
  const { state, label } = presentation[living.status];
  const count = living.open_alert_count;
  return {
    state: current ? state : presentation.neutral.state,
    label: current ? label : `Last known · ${label}`,
    reason: living.message,
    dataGap: living.data_gap === living.message ? null : living.data_gap,
    historical: !current,
    alerts: count ? `${current ? "" : "Last known · "}${count} open alert${count === 1 ? "" : "s"}` : null,
  };
}
