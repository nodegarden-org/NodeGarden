/**
 * Pure Settings presentation logic.
 *
 * Everything here is a function of stored truth: no fetching, no component
 * state, no timers. The rules that decide whether a save is destructive, what
 * the confirmation says, whether a stored value is still a supported choice and
 * how a failure reads are all testable without a browser — which is what makes
 * them provable in scripts/test-settings-surface.mjs.
 */

import type { BrokerCredential, MediaStorageSummary } from "../../api/settings";
import {
  MEDIA_RETENTION_KEYS,
  MULTIPLIER_KEY,
  OFFLINE_GRACE_KEY,
  numberSetting,
  type NumberSettingDefinition,
  type SettingDefinition,
} from "./settingsInventory";

// ---------------------------------------------------------------------------
// Value formatting
// ---------------------------------------------------------------------------

/** Human duration. Advanced settings are stored in seconds; nobody thinks in them. */
export function formatDurationSeconds(seconds: number): string {
  if (!Number.isFinite(seconds)) return "—";
  if (seconds % 60 === 0 && seconds >= 60) {
    const minutes = seconds / 60;
    return `${minutes} minute${minutes === 1 ? "" : "s"}`;
  }
  return `${seconds} second${seconds === 1 ? "" : "s"}`;
}

export function formatNumberSettingValue(
  definition: NumberSettingDefinition,
  value: number,
): string {
  switch (definition.unit) {
    case "days":
      return `${value} day${value === 1 ? "" : "s"}`;
    case "fps":
      return `${value} fps`;
    case "intervals":
      return `${value} interval${value === 1 ? "" : "s"}`;
    case "seconds":
      return formatDurationSeconds(value);
  }
}

/** The constraint in grower language — the same bounds the hub enforces. */
export function constraintSentence(definition: NumberSettingDefinition): string {
  const { min, max } = definition;
  switch (definition.unit) {
    case "days":
      return `Enter a whole number of days between ${min} and ${max}.`;
    case "fps":
      return `Enter a whole number of frames per second between ${min} and ${max}.`;
    case "intervals":
      return `Enter a whole number of intervals between ${min} and ${max}.`;
    case "seconds":
      return `Enter a whole number of seconds between ${min} and ${max}.`;
  }
}

// ---------------------------------------------------------------------------
// Stored value support
// ---------------------------------------------------------------------------

/**
 * Whether the stored value is still a value this product supports.
 *
 * The hub's `unsupported_value` flag is the authority; this mirrors its
 * validators so a control can decide, offline, whether it may offer the stored
 * value as a working choice.
 */
export function isSupportedValue(
  definition: SettingDefinition,
  value: unknown,
): boolean {
  if (definition.kind === "boolean") return typeof value === "boolean";
  if (definition.kind === "choice") {
    return definition.choices.some((choice) => choice.value === value);
  }
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    value >= definition.min &&
    value <= definition.max
  );
}

/**
 * A stored value the product no longer supports, as the UI must treat it:
 * shown, flagged, never rewritten by rendering. Only an explicit save fixes it.
 */
export function unsupportedValueNotice(
  definition: SettingDefinition,
  value: unknown,
): string {
  const shown = String(value);
  if (definition.key === "timelapse_resolution") {
    return (
      `This hub still stores ${shown}, which NodeGarden no longer supports. ` +
      "Timelapses render at 1280 × 720 until you choose a supported size below."
    );
  }
  return (
    `This hub still stores ${shown}, which is outside the supported range. ` +
    "Choose a supported value below to replace it."
  );
}

// ---------------------------------------------------------------------------
// Choice building
// ---------------------------------------------------------------------------

export type SettingOption = {
  value: number;
  label: string;
  /** True when the option exists only because it is the stored value. */
  storedOutsidePresets?: boolean;
};

/**
 * Curated presets, plus the stored value when it is valid but not a preset.
 *
 * 7 fps is a legal frame rate. A select that silently turned it into 12 would
 * rewrite a user's setting behind their back, so the true value is always
 * offered — and the custom path keeps every other in-range value reachable.
 */
export function numberOptions(
  definition: NumberSettingDefinition,
  storedValue: unknown,
): SettingOption[] {
  const options: SettingOption[] = definition.presets.map((preset) => ({
    value: preset,
    label: formatNumberSettingValue(definition, preset),
  }));
  if (
    typeof storedValue === "number" &&
    isSupportedValue(definition, storedValue) &&
    !definition.presets.includes(storedValue)
  ) {
    options.push({
      value: storedValue,
      label: formatNumberSettingValue(definition, storedValue),
      storedOutsidePresets: true,
    });
    options.sort((a, b) => a.value - b.value);
  }
  return options;
}

export type DraftValidation =
  | { ok: true; value: number }
  | { ok: false; message: string };

/** Client-side guard for the custom path. The hub still validates every write. */
export function validateNumberDraft(
  definition: NumberSettingDefinition,
  raw: string,
): DraftValidation {
  const text = raw.trim();
  if (text === "") {
    return { ok: false, message: constraintSentence(definition) };
  }
  if (!/^-?\d+$/.test(text)) {
    return { ok: false, message: constraintSentence(definition) };
  }
  const value = Number(text);
  if (value < definition.min || value > definition.max) {
    return { ok: false, message: constraintSentence(definition) };
  }
  return { ok: true, value };
}

// ---------------------------------------------------------------------------
// Retention confirmation
// ---------------------------------------------------------------------------

export function isMediaRetentionKey(key: string): boolean {
  return (MEDIA_RETENTION_KEYS as readonly string[]).includes(key);
}

/**
 * Confirmation is owed for a REDUCTION only.
 *
 * Lengthening retention keeps more media; leaving it alone changes nothing.
 * Asking either time would teach the user to dismiss the dialog that matters.
 */
export function requiresRetentionConfirmation(
  key: string,
  storedValue: unknown,
  nextValue: unknown,
): boolean {
  if (!isMediaRetentionKey(key)) return false;
  if (typeof storedValue !== "number" || typeof nextValue !== "number") return false;
  return nextValue < storedValue;
}

export type RetentionConfirmation = {
  title: string;
  summary: string;
  consequence: string;
  confirmLabel: string;
  cancelLabel: string;
};

const RETENTION_MEDIA: Record<string, { noun: string; plural: string; history: string }> = {
  snapshot_retention_days: {
    noun: "Snapshot",
    plural: "Snapshots",
    history: "snapshot history",
  },
  timelapse_retention_days: {
    noun: "Timelapse",
    plural: "Timelapses",
    history: "timelapse history",
  },
};

/**
 * The frozen confirmation copy (SETTINGS_CONTRACT §13).
 *
 * It names the media type, both values, what becomes deletable, when cleanup
 * runs and that it cannot be undone. It must not claim the PATCH itself deletes
 * anything: the RetentionPruner runs about once a day, and a user can check.
 */
export function retentionConfirmation(
  key: string,
  storedValue: number,
  nextValue: number,
): RetentionConfirmation {
  const media = RETENTION_MEDIA[key];
  return {
    title: `Reduce ${media.history}?`,
    summary:
      `You're changing ${media.noun.toLowerCase()} retention from ` +
      `${storedValue} days to ${nextValue} days.`,
    consequence:
      `${media.plural} older than ${nextValue} days may be removed during the ` +
      `next cleanup cycle. Deleted ${media.plural.toLowerCase()} cannot be recovered.`,
    confirmLabel: `Keep ${nextValue} days`,
    cancelLabel: "Cancel",
  };
}

// ---------------------------------------------------------------------------
// Liveness translation
// ---------------------------------------------------------------------------

/**
 * The relationship between the two connectivity settings, in product language.
 *
 * Deliberately relative: the threshold is multiplier × each node's own expected
 * interval (doubled for battery/backup nodes) plus the grace period, so no
 * single "nodes go offline after 90 seconds" sentence could be true.
 */
export function livenessSentence(
  multiplier: unknown,
  graceSeconds: unknown,
): string | null {
  const missed = numberSetting(MULTIPLIER_KEY);
  const grace = numberSetting(OFFLINE_GRACE_KEY);
  if (!isSupportedValue(missed, multiplier) || !isSupportedValue(grace, graceSeconds)) return null;
  const count = formatNumberSettingValue(missed, Number(multiplier));
  const extra = formatNumberSettingValue(grace, Number(graceSeconds));
  return `Contact becomes stale after ${count} plus ${extra} of grace. The hub marks the node offline at 3× that window.`;
}

export const LIVENESS_RELATIVITY_NOTE =
  "Each node has its own reporting interval. The hub doubles it for battery and backup nodes before adding grace.";

// ---------------------------------------------------------------------------
// Broker status
// ---------------------------------------------------------------------------

/**
 * Broker roles in product language. `node_shared` and `hub_internal` are MQTT
 * plumbing vocabulary; they stay available one disclosure deeper, never as the
 * label a grower has to read first.
 */
export function brokerCredentialLabel(role: string): string {
  if (role === "hub_internal") return "Hub connection credentials";
  if (role === "node_shared") return "Node connection credentials";
  return "Broker credentials";
}

// Only an authoritative, successful list can establish an absent role.
// Duplicates or incomplete data are not proof of a configured credential.
export function credentialFor(items: readonly BrokerCredential[] | undefined, role: string) {
  if (!Array.isArray(items) || items.some(row => typeof row?.role !== "string")) return undefined;
  const rows = items.filter(item => item.role === role);
  if (rows.length === 0) return null;
  const { status, username, created_at } = rows[0];
  if (rows.length !== 1 || status !== "active" || typeof username !== "string" || !username.trim()
    || typeof created_at !== "string" || !created_at.trim()) return undefined;
  return { role, status, username, created_at };
}

export function brokerStatusLabel(status: string): string {
  return status === "active" ? "Configured" : "Not configured";
}

// ---------------------------------------------------------------------------
// Media summary
// ---------------------------------------------------------------------------

export function formatMediaBytes(bytes: number) {
  const scale = bytes >= 1e9 ? 3 : bytes >= 1e6 ? 2 : bytes >= 1000 ? 1 : 0;
  return (bytes / 1000 ** scale).toFixed(scale === 3 ? 2 : 0) + " " + ["B", "kB", "MB", "GB"][scale];
}

export function validSummary(data: MediaStorageSummary | undefined): data is MediaStorageSummary {
  if (!data) return false;
  const { snapshot_count, snapshot_storage_bytes, timelapse_count, timelapse_storage_bytes, total_media_bytes } = data;
  return [snapshot_count, snapshot_storage_bytes, timelapse_count, timelapse_storage_bytes, total_media_bytes]
    .every(value => Number.isSafeInteger(value) && value >= 0)
    && total_media_bytes === snapshot_storage_bytes + timelapse_storage_bytes
    && (snapshot_count > 0 || snapshot_storage_bytes === 0)
    && (timelapse_count > 0 || timelapse_storage_bytes === 0)
    && (data.calculated_at === undefined || typeof data.calculated_at === "string");
}

export function isMediaSummaryEmpty(summary: MediaStorageSummary): boolean {
  return summary.snapshot_count === 0 && summary.timelapse_count === 0;
}

// ---------------------------------------------------------------------------
// Notification gates and test results
// ---------------------------------------------------------------------------

export const TEST_BYPASS_COPY =
  "Send test sends even when notifications are muted or this channel is disabled.";

/**
 * What a channel will do about AUTOMATIC delivery right now.
 *
 * Deliberately separate from the test result: automatic delivery needs the
 * global gate, the channel gate and usable credentials together, and a
 * successful test proves only the last one.
 */
export function channelDeliveryState(
  globalEnabled: boolean,
  channel: { enabled: boolean; configured: boolean },
): { tone: "ok" | "muted" | "blocked"; label: string } {
  if (!channel.configured) {
    return { tone: "blocked", label: "Needs credentials" };
  }
  if (!globalEnabled) {
    return { tone: "muted", label: "Notifications muted" };
  }
  if (!channel.enabled) {
    return { tone: "muted", label: "Channel disabled" };
  }
  return { tone: "ok", label: "Delivering alerts" };
}

export type TestOutcome =
  | { kind: "success"; headline: string; note: string | null }
  | { kind: "failure"; headline: string; explanation: string };

/**
 * A test result that says exactly what it proved.
 *
 * A successful test only proves the explicit send. Automatic delivery
 * also depends on both switches and the rule. Transport diagnostics can
 * include credentials, so keep them out of the presentation model.
 */
export function describeTestOutcome(
  result: { success: boolean; message: string },
  gates: { globalEnabled: boolean; channelEnabled: boolean },
): TestOutcome {
  if (result.success) {
    const blocked: string[] = [];
    if (!gates.globalEnabled) blocked.push("notifications are muted");
    if (!gates.channelEnabled) blocked.push("this channel is disabled");
    return {
      kind: "success",
      headline: "Test message sent.",
      note:
        blocked.length > 0
          ? `Automatic alerts still won't be delivered because ${blocked.join(" and ")}.`
          : null,
    };
  }
  if (/not configured/i.test(result.message)) {
    return {
      kind: "failure",
      headline: "Test message not sent.",
      explanation:
        "This channel has no usable credentials stored. Add them with Replace credentials, then test again.",
    };
  }
  return {
    kind: "failure",
    headline: "Test message not delivered.",
    explanation:
      "Telegram didn't accept the message. Check that the bot token and chat ID are current, then try again.",
  };
}
