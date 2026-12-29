/**
 * Deterministic Home language (UX W01.1, P2 owner revision). The adapter
 * supplies the canonical pieces — the assessment reason as a code, the
 * configured measurement and object names, and a supported next step —
 * and these templates turn them into short, human sentences. Nothing here
 * judges: the tone and reason arrive with the assessment, limits keep
 * their configured meaning, and no diagnosis, corrective action or plant
 * condition is added. The same input always gives the same words.
 */

/** Canonical reason behind a Garden's welcome, as the assessment supplies it. */
export type WelcomeReason =
  /** No supplied reason for action. */
  | "none"
  | "no_nodes"
  | "camera_only"
  | "garden_clear"
  | "above_configured_range"
  | "below_configured_range"
  | "above_critical_limit"
  | "below_critical_limit"
  | "reading_overdue"
  | "awaiting_first_readings"
  /** P3: current readings, but no configured limits: neutral, nothing judged (UX S02). */
  | "readings_without_limits"
  /** P3: a sensor reported an error instead of a reading. */
  | "sensor_error"
  | "hub_unavailable";

export type WelcomeLanguageInput = {
  reason: WelcomeReason;
  /** Configured measurement name, e.g. "Reservoir pH A". */
  measurement?: string;
  /** Configured owner of the measurement: its System, else its Garden. */
  place?: string;
  /** Supplied overdue span, e.g. "about 3 hours". */
  overdue?: string;
  /** Supported next step: what to check, e.g. "reservoir". */
  check?: string;
  /** Hub unavailable: an alert on `measurement` was open at last contact. */
  lastKnownOpen?: boolean;
};

const reading = (i: WelcomeLanguageInput) => `The ${i.measurement} reading in your ${i.place}`;

/** One or two short sentences explaining the supplied state. */
export function welcomeExplanation(input: WelcomeLanguageInput): string {
  const check = input.check;
  switch (input.reason) {
    case "no_nodes":
      return "No nodes are set up in this garden yet.";
    case "camera_only":
      return "This garden has cameras only. There are no sensor readings to assess.";
    case "garden_clear":
      return "No active alerts in this garden.";
    case "above_configured_range":
    case "below_configured_range":
      return `${reading(input)} is ${input.reason === "above_configured_range" ? "above" : "below"} your configured range.`
        + (check ? ` Have a look at your ${check}.` : "");
    case "above_critical_limit":
    case "below_critical_limit":
      return `${reading(input)} is ${input.reason === "above_critical_limit" ? "above" : "below"} your critical limit.`
        + (check ? ` Check your ${check} now.` : "");
    case "reading_overdue":
      return `The ${input.measurement} reading from your ${input.place} is ${input.overdue ?? "overdue"}${input.overdue ? " overdue" : ""}.`;
    case "awaiting_first_readings":
      return `Waiting for the first readings from your ${input.place}.`;
    case "readings_without_limits":
      return `Readings from your ${input.place} are arriving. No limits are set yet, so nothing is judged.`;
    case "sensor_error":
      return `The ${input.measurement} sensor in your ${input.place} reported an error instead of a reading.`
        + (check ? ` Check its ${check}.` : "");
    case "hub_unavailable":
      return "Your hub is out of reach, so current readings can't be confirmed."
        + (input.lastKnownOpen && input.measurement ? ` The ${input.measurement} alert was still open at last contact.` : "");
    default:
      return "No current assessment is available for this garden.";
  }
}

/** Label of the supported next step that leads to the evidence. */
export function welcomeActionLabel(input: WelcomeLanguageInput): string | undefined {
  if (!input.measurement || input.reason === "no_nodes" || input.reason === "camera_only" || input.reason === "garden_clear") return undefined;
  if (input.reason === "hub_unavailable") return input.lastKnownOpen ? `Last known ${input.measurement}` : undefined;
  if (input.reason === "none" || input.reason === "awaiting_first_readings" || input.reason === "readings_without_limits") return undefined;
  return `Show ${input.measurement}`;
}
