/**
 * Typed PRESENTATION data for the v2 product components.
 *
 * These types describe what a component renders, not how a fact is
 * derived. Assessment, reasons, limits, freshness and history are
 * supplied by an adapter: the canonical hub adapter in production (A6),
 * a deterministic fixture adapter in the reference gallery. Components
 * never compute a KISS assessment, never fill a missing value and never
 * invent history, thresholds or capabilities (UX S02–S05, DS-C03/C07).
 */

/** The four user-facing KISS states (UX S02). Information is not one. */
export type AssessmentState = "ok" | "attention" | "critical" | "not_assessed";

/** Canonical hub judgment of one object, with its concrete reason. */
export type AssessmentPresentation = {
  state: AssessmentState;
  /** e.g. "Above configured upper limit (6.5)". Always shown as text. */
  reason: string;
};

export type MeasurementKind =
  | "air_temperature"
  | "water_temperature"
  | "soil_temperature"
  | "relative_humidity"
  | "ph"
  | "ec"
  | "water_level_switch"
  | "soil_moisture"
  | "generic";

/** Display string of a value already formatted by the adapter. */
export type ValueDisplay = { display: string };

/**
 * What is known about the current value. Absent is not zero and stale is
 * not current (UX W04.1, DS-C04).
 */
export type MeasurementReading =
  /** A current interpreted value. `value` is present only when numeric. */
  | { status: "current"; display: string; value?: number }
  /** Expected channel, never reported. */
  | { status: "waiting" }
  /** Expected reading overdue; no current value. */
  | { status: "overdue"; lastKnown?: ValueDisplay }
  /** Hub unavailable; the current state is unknown. */
  | { status: "unavailable"; lastKnown?: ValueDisplay }
  /** A raw signal arrived but is not an interpreted reading. */
  | { status: "calibration_required" };

/** Only user-configured limits. Never inferred from crop art or defaults. */
export type ConfiguredLimits = {
  low?: number;
  high?: number;
  criticalLow?: number;
  criticalHigh?: number;
  /** e.g. "5.5–6.5" */
  display: string;
};

/** A reading or a 15-minute interval. Times are epoch milliseconds. */
export type HistoryPoint = {
  /** Sample time, or the beginning of the interval inside the query. */
  t: number;
  /** Interpreted value or interval mean. Null breaks the line. */
  v: number | null;
  /** A gap before this point without a known count of missing readings. */
  breakBefore?: boolean;
  min?: number;
  max?: number;
  count?: number;
  /** Exclusive end of the interval, clipped to the selected window. */
  until?: number;
  /** This interval was computed from individual readings on demand. */
  fromRaw?: boolean;
};

export type MeasurementHistory = {
  points: readonly HistoryPoint[];
  resolution?: "raw" | "15m";
  /** Selected window. Keep periods without readings visible. */
  start?: number;
  end?: number;
  /** e.g. "Last 35 min". */
  label: string;
};

export type MeasurementPresentation = {
  id: string;
  name: string;
  kind: MeasurementKind;
  /** Known quantities which use the generic icon. */
  quantity?: "pressure" | "illuminance";
  /** Unit symbol; empty for dimensionless values such as pH. */
  unit: string;
  /** Decimal places for axis ticks and statistics. */
  precision: number;
  reading: MeasurementReading;
  assessment: AssessmentPresentation;
  /** Provenance, e.g. "Reservoir Node · Strawberry Tower". */
  source: string;
  /** Freshness, e.g. "12 seconds ago" or "Never reported". */
  freshness: string;
  limits?: ConfiguredLimits;
  history?: MeasurementHistory;
};

export type ObjectKind = "garden" | "system" | "node";

/** Schematic placeholder art. Final assets are a later packet (DS-A02). */
export type ArtKind =
  | "garden_hydro"
  | "garden_soil"
  | "tower"
  | "nft"
  | "raised_bed"
  | "node"
  | "node_generic"
  /** Board-family placeholders for board selection (P3-OE3); never a pinout or identification evidence. */
  | "node_devkit38"
  | "node_firebeetle"
  /** Camera node board (schematic; P2). */
  | "node_camera"
  /** Living Bootstrap growth stages, one botanical identity (P3, UX W09A.2). */
  | "growth_seed"
  | "growth_roots"
  | "growth_young"
  | "growth_established"
  /** Sensor silhouettes by recipe visual family (P3); never a pinout. */
  | "sensor_breakout"
  | "sensor_probe"
  | "sensor_blade"
  | "sensor_interface"
  | "sensor_switch"
  | "sensor_generic"
  /** Wiring materials (P3-OE4): a resistor, loose wires, a shared connection point as a function. Never a product or a pinout. */
  | "part_resistor"
  | "part_wires"
  | "part_junction";

/**
 * Task-state presentation of an operation on the anchor (DS-M02, UX
 * W09C.12–13). Independent of assessment: a working aura is not health,
 * and "confirmed" is shown only on supplied proof of the applied revision.
 */
export type AnchorOperation = "working" | "confirmed" | "unknown";

export type ObjectCardPresentation = {
  id: string;
  kind: ObjectKind;
  name: string;
  /** Actual context, e.g. "Terrace Garden · 3 nodes". */
  context: string;
  art: ArtKind;
  assessment: AssessmentPresentation;
  /** One relevant preview fact supplied by the adapter. */
  preview?: { label: string; value: string };
  /** Canonical destination. Without it the card is not a link. */
  href?: string;
};

export type TechnicalFact = {
  label: string;
  value: string;
  /** True identifiers only (DS-F02). */
  mono?: boolean;
  /**
   * A canonical, actionable technical problem: never placed behind a
   * Technical details disclosure (P2 owner polish).
   */
  actionable?: boolean;
};

export type CameraState =
  | { status: "waiting" }
  | { status: "unavailable"; reason: string }
  | { status: "stored"; src: string; alt: string; capturedLabel: string };

export type CameraPresentation = {
  name: string;
  context: string;
  state: CameraState;
};

/* ---------------- Daily experience presentations (P2) ---------------- */

/**
 * Tone of the Living Welcome headline (UX W01.1). Supplied by the adapter
 * together with the assessment; the component only chooses the matching
 * copy, increasingly direct for attention and critical.
 */
export type WelcomeTone = "calm" | "attention" | "critical" | "waiting" | "unknown" | "monitoring" | "unavailable";

export type WelcomePill = {
  label: string;
  /** Assessment colour and icon of the pill; omit for a neutral fact. */
  state?: AssessmentState;
};

/** One Garden in the Living Welcome showcase (UX W01.1–2, DS-L03). */
export type WelcomeGardenPresentation = {
  id: string;
  name: string;
  art: ArtKind;
  assessment: AssessmentPresentation;
  tone: WelcomeTone;
  /** One concise explanation, e.g. "Reservoir pH A is above its configured range." */
  explanation: string;
  /** A few relevant status pills (no measurement values). */
  pills: readonly WelcomePill[];
  /** Canonical Garden Detail destination. */
  href: string;
  /**
   * One supported next step, e.g. the evidence of the open alert. Absent
   * when nothing needs doing: the Garden itself is the entry.
   */
  action?: { label: string; href: string };
};

/** Hub connectivity as reported to the shell (UX N02, DS-L01). */
export type HubConnectivity = "connected" | "unavailable";

/**
 * Bell indicator, supplied by the adapter: current actionable attention,
 * not an unread count and not a front-end rollup (UX W10C.1–2).
 */
export type AttentionSummary = {
  state: "none" | "attention" | "critical" | "unknown";
  /** Accessible description, e.g. "Critical: Terrace Garden". */
  label: string;
};

/** One Alert Episode projected into the Attention Panel (UX W10C). */
export type AttentionItemPresentation = {
  id: string;
  severity: "attention" | "critical";
  /** active: current; closed: recent history; last_known: unresolved before the hub became unavailable. */
  status: "active" | "closed" | "last_known";
  title: string;
  reason: string;
  /** Affected Garden, used for the cross-Garden hint. */
  gardenId: string;
  /** Garden · System · Node · Measurement, as known. */
  context: string;
  /** Value and threshold as known, e.g. "6.84 · upper limit 6.5". */
  evidence?: string;
  /** e.g. "Since 10:20 UTC" or "Opened 06:40 · closed 07:12 UTC". */
  timeLabel: string;
  /** Truthful closure reason for a closed episode. */
  closure?: string;
  /**
   * How a closed episode ended: a genuine recovery, or a rule that was
   * disabled or changed while it was open (not evidence of recovery).
   */
  closureKind?: "recovered" | "rule_disabled" | "rule_changed";
  /** Short affected object for the overview, e.g. "Strawberry Tower · Terrace Garden". */
  affected?: string;
  /** Short time for the overview, e.g. "Since 10:25 UTC"; `timeLabel` stays in the details. */
  when?: string;
  /** Canonical measurement identity of the evidence, where there is one. */
  measurementId?: string;
  /** Canonical evidence destination (Focus deep link where supported). */
  evidenceHref?: string;
};
