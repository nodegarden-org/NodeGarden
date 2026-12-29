import { ApiClientError } from "../../api/client";
import type { NodeCommand } from "../../api/commands";
import type {
  BatteryHistoryResponse,
  DiagnosticsHistoryResponse,
  HistoryGauge,
  NodeConfigSummary,
} from "../../api/nodeDetail";

/**
 * Node Info presentation model.
 *
 * Node Info explains canonical evidence; it never recomputes it. Nothing here
 * derives connectivity, trust, config sync, action availability or charging,
 * and no missing value is replaced by a default.
 */

// ---------------------------------------------------------------------------
// Single facts
// ---------------------------------------------------------------------------

export const UNAVAILABLE = "Unknown";

/** Nullable hardware evidence keeps all three of its states. */
export function presentNullableFlag(value: boolean | null | undefined): string {
  if (value === true) return "Yes";
  if (value === false) return "No";
  return UNAVAILABLE;
}

/** A count that is genuinely absent is unavailable, never zero. */
export function presentCounter(value: number | null | undefined): string {
  return typeof value === "number" ? String(value) : UNAVAILABLE;
}

export function presentNumber(
  value: number | null | undefined,
  unit: string,
  fractionDigits = 0,
): string {
  return typeof value === "number"
    ? `${value.toFixed(fractionDigits)}${unit}`
    : UNAVAILABLE;
}

export function presentText(value: string | null | undefined): string {
  const text = value?.trim();
  return text ? text : UNAVAILABLE;
}

export function presentBytes(value: number | null | undefined): string {
  if (typeof value !== "number") return UNAVAILABLE;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KiB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MiB`;
}

// ---------------------------------------------------------------------------
// Runtime, sleep and safe mode
// ---------------------------------------------------------------------------

export function presentRuntimeMode(mode: string | null): string {
  if (!mode) return UNAVAILABLE;
  if (mode === "safe_mode") return "Safe mode";
  if (mode === "on_demand") return "On demand";
  return mode.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
}

/**
 * A backend that honestly reports `unknown` is shown as unknown. Sleep is never
 * guessed from power policy, connectivity or an absent contact.
 */
export function presentSleepSchedule(schedule: string): string {
  if (schedule === "expected") return "Periodic check-ins expected";
  if (schedule === "not_expected") return "No sleep schedule";
  return UNAVAILABLE;
}

export function presentSleepPhase(phase: string): string {
  if (phase === "awake") return "Awake";
  if (phase === "sleeping") return "Sleeping";
  return UNAVAILABLE;
}

export function presentInterval(seconds: number | null): string {
  if (typeof seconds !== "number") return UNAVAILABLE;
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

// ---------------------------------------------------------------------------
// Applied identity
// ---------------------------------------------------------------------------

export type AppliedIdentityPresentation = {
  label: string;
  detail: string | null;
};

/**
 * `unknown` is never shown as `absent`, and a known version survives even when
 * its payload or coverage could not be evaluated.
 */
export function presentAppliedIdentity(
  config: NodeConfigSummary | null,
): AppliedIdentityPresentation {
  if (!config || config.applied_revision_status === "unknown") {
    return {
      label: UNAVAILABLE,
      detail: "The hub cannot currently name the applied revision.",
    };
  }
  if (config.applied_revision_status === "absent") {
    return { label: "None", detail: "No configuration has been applied to this node." };
  }
  return {
    label: config.applied_version === null ? "Known" : `v${config.applied_version}`,
    detail: null,
  };
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------

export type CommandLifecyclePresentation = {
  delivery: { label: string; tone: "neutral" | "attention" | "positive" | "danger" };
  /** Ack is a separate axis and is never folded into delivery. */
  ack: { label: string; tone: "neutral" | "attention" | "positive" | "danger" } | null;
  terminal_at: string | null;
  reason: string | null;
};

export function presentCommandLifecycle(command: NodeCommand): CommandLifecyclePresentation {
  return {
    delivery: deliveryPresentation(command.delivery_status),
    ack: command.ack_status === null ? null : ackPresentation(command.ack_status),
    terminal_at: command.terminal_at,
    reason: command.failure_reason ?? command.ack_reason ?? null,
  };
}

function deliveryPresentation(status: NodeCommand["delivery_status"]) {
  switch (status) {
    case "pending": return { label: "Pending", tone: "neutral" as const };
    case "sent": return { label: "Sent", tone: "attention" as const };
    case "completed": return { label: "Completed", tone: "positive" as const };
    case "failed": return { label: "Failed", tone: "danger" as const };
    case "expired": return { label: "Expired", tone: "danger" as const };
    case "superseded": return { label: "Superseded", tone: "neutral" as const };
    default: return { label: status, tone: "neutral" as const };
  }
}

function ackPresentation(status: NonNullable<NodeCommand["ack_status"]>) {
  switch (status) {
    case "applied": return { label: "Applied", tone: "positive" as const };
    case "rejected": return { label: "Rejected", tone: "danger" as const };
    case "started": return { label: "Started", tone: "attention" as const };
    case "already_current": return { label: "Already current", tone: "positive" as const };
    case "captured": return { label: "Captured", tone: "positive" as const };
    default: return { label: status, tone: "neutral" as const };
  }
}

/** Retry follows the command's own availability, never its delivery status. */
export function commandRetryActivatable(command: NodeCommand): boolean {
  return command.retry.availability === "immediate"
    || command.retry.availability === "queued_until_contact";
}

// ---------------------------------------------------------------------------
// History series
// ---------------------------------------------------------------------------

export type SeriesPoint = { timestamp: string; value: number | null };

export function isDownsampled(
  response: DiagnosticsHistoryResponse | BatteryHistoryResponse | undefined,
): boolean {
  return response?.resolution === "1h";
}

function gaugeValue(value: number | HistoryGauge | null | undefined, field: "mean" | "min" | "max") {
  if (value === null || value === undefined) return null;
  if (typeof value === "number") return field === "mean" ? value : null;
  return value[field] ?? null;
}

/**
 * A gauge series. Raw points carry a scalar, 1h buckets carry mean/min/max —
 * a missing field stays null so the chart shows the gap instead of a zero.
 */
export function gaugeSeries<TPoint extends { timestamp: string }>(
  points: TPoint[],
  read: (point: TPoint) => number | HistoryGauge | null,
  field: "mean" | "min" | "max" = "mean",
): SeriesPoint[] {
  return points.map((point) => ({
    timestamp: point.timestamp,
    value: gaugeValue(read(point), field),
  }));
}

export type CounterSegment = { points: SeriesPoint[] };

/**
 * A cumulative counter series, split into segments.
 *
 * A drop between two delivered values is a sequence boundary — a reset or wrap.
 * The line breaks there. No delta is computed, no negative value is shown, and
 * a counter is never averaged.
 */
export function counterSegments<TPoint extends { timestamp: string }>(
  points: TPoint[],
  read: (point: TPoint) => number | null,
): CounterSegment[] {
  const segments: CounterSegment[] = [];
  let current: SeriesPoint[] = [];
  let previous: number | null = null;

  for (const point of points) {
    const value = read(point);
    if (value === null) {
      if (current.length > 0) { segments.push({ points: current }); current = []; }
      previous = null;
      continue;
    }
    if (previous !== null && value < previous) {
      segments.push({ points: current });
      current = [];
    }
    current.push({ timestamp: point.timestamp, value });
    previous = value;
  }
  if (current.length > 0) segments.push({ points: current });
  return segments;
}

/** The value a cumulative counter last reported, or null when it never did. */
export function latestCounterValue<TPoint extends { timestamp: string }>(
  points: TPoint[],
  read: (point: TPoint) => number | null,
): number | null {
  for (let index = points.length - 1; index >= 0; index -= 1) {
    const value = read(points[index]);
    if (value !== null) return value;
  }
  return null;
}

/** Discrete boolean history — a state timeline, never a numeric mean. */
export type BooleanSpan = { start: string; end: string; value: boolean | null };

/**
 * Consecutive equal observations become one span, and `null` stays its own
 * unknown span instead of collapsing into `false`.
 */
export function booleanSpans<TPoint extends { timestamp: string }>(
  points: TPoint[],
  read: (point: TPoint) => boolean | null,
): BooleanSpan[] {
  const spans: BooleanSpan[] = [];
  for (const point of points) {
    const value = read(point);
    const previous = spans[spans.length - 1];
    if (previous && previous.value === value) {
      previous.end = point.timestamp;
      continue;
    }
    spans.push({ start: point.timestamp, end: point.timestamp, value });
  }
  return spans;
}

// ---------------------------------------------------------------------------
// History failure copy
// ---------------------------------------------------------------------------

export type HistoryErrorPresentation = {
  title: string;
  message: string;
  /** True when the user's explicit request itself has to change. */
  request_must_change: boolean;
};

/**
 * Telemetry being down, an over-large raw request and an ordinary failure are
 * three different answers — none of them is "no history", and an explicit raw
 * request is never silently downgraded to hourly.
 */
export function presentHistoryError(error: unknown): HistoryErrorPresentation {
  const { status, code, message } = readApiError(error);

  if (status === 503 || code === "telemetry_unavailable") {
    return {
      title: "Telemetry unavailable",
      message: message
        ?? "The hub could not reach its time-series store, so history cannot be read right now. Stored history is not lost.",
      request_must_change: false,
    };
  }
  if (status === 422) {
    return {
      title: "Range too large for raw resolution",
      message: message
        ?? "The hub refused this raw request because it covers too many points. Choose a shorter range or hourly resolution.",
      request_must_change: true,
    };
  }
  return {
    title: "History unavailable",
    message: message ?? "The history request failed.",
    request_must_change: false,
  };
}

/**
 * Read the canonical error fields. The shape is checked rather than the class,
 * so an error that crossed a module boundary is still understood.
 */
function readApiError(error: unknown): {
  status: number | null;
  code: string | null;
  message: string | null;
} {
  if (error instanceof ApiClientError) {
    return { status: error.status, code: error.code ?? null, message: error.message };
  }
  if (typeof error === "object" && error !== null) {
    const candidate = error as { status?: unknown; code?: unknown; message?: unknown };
    return {
      status: typeof candidate.status === "number" ? candidate.status : null,
      code: typeof candidate.code === "string" ? candidate.code : null,
      message: typeof candidate.message === "string" ? candidate.message : null,
    };
  }
  return { status: null, code: null, message: null };
}

// ---------------------------------------------------------------------------
// Events
// ---------------------------------------------------------------------------

/** Categories with a real producer today. */
export const TECHNICAL_EVENT_CATEGORIES = ["connectivity", "sensor", "lifecycle"] as const;

export function presentEventSeverity(
  severity: string,
): "neutral" | "attention" | "danger" | "positive" {
  if (severity === "critical" || severity === "error") return "danger";
  if (severity === "warning") return "attention";
  return "neutral";
}
