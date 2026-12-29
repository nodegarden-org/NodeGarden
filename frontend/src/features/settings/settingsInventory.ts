/**
 * The curated Settings product inventory.
 *
 * Eight settings, named here on purpose. The page renders THIS list, never
 * whatever `GET /api/settings` happens to return: the API is readable far more
 * widely than a user may configure, and a seeded row is not a product control.
 * A future backend key must survive a product decision — an edit to this file —
 * before it can reach the surface. See docs/frontend/SETTINGS_CONTRACT.md §5,
 * §6 and §31.
 *
 * Retired and therefore absent: retention_days_raw, retention_days_downsampled
 * (InfluxDB policies are fixed at setup), ntp_sync_interval_wired /
 * ntp_sync_interval_battery (the firmware's SNTP daemon owns its own cadence)
 * and first_run_completed_at (setup-managed). The hub answers 405 for all of
 * them, so rendering one would only offer a control that cannot work.
 *
 * Ranges mirror hub/nodegarden/settings/contract.py. The backend remains the
 * validator of record; these bounds exist so the UI can refuse an impossible
 * value before spending a request, and are asserted against the hub contract by
 * scripts/test-settings-surface.mjs.
 */

export type SettingSectionId =
  | "data-storage"
  | "notifications"
  | "timelapse"
  | "node-connectivity"
  | "calibration";

export type SettingSurface = "standard" | "advanced";

type BaseDefinition = {
  key: string;
  /** Grower-facing label. Raw setting keys are never primary copy. */
  label: string;
  section: SettingSectionId;
  surface: SettingSurface;
  /** Sentence under the control: what changing it does, and when. */
  help?: string;
};

export type NumberSettingDefinition = BaseDefinition & {
  kind: "number";
  unit: "days" | "fps" | "seconds" | "intervals";
  min: number;
  max: number;
  /**
   * The curated Standard choices. The API range is wider and stays wider — a
   * stored value outside this list is shown as it is and remains saveable
   * through the custom path, never silently rounded to a preset (§12.1).
   */
  presets: number[];
  allowCustom: boolean;
  /** Reducing this makes stored media eligible for deletion at the next prune. */
  destructiveWhenReduced?: boolean;
};

export type ChoiceSettingDefinition = BaseDefinition & {
  kind: "choice";
  choices: { value: string; label: string }[];
};

export type BooleanSettingDefinition = BaseDefinition & {
  kind: "boolean";
  /**
   * The global gate is written through PATCH /api/settings/notifications/global,
   * which answers with the gate's real outcome and shares a projection with the
   * channel list. The generic per-key route would accept it too, but then the
   * channel list would keep reporting the old gate until it refetched.
   */
  writePath: "notifications-global";
};

export type SettingDefinition =
  | NumberSettingDefinition
  | ChoiceSettingDefinition
  | BooleanSettingDefinition;

// ── Standard ───────────────────────────────────────────────────

const GLOBAL_NOTIFICATIONS: BooleanSettingDefinition = {
  kind: "boolean",
  key: "global_notifications_enabled",
  label: "Send notifications",
  section: "notifications",
  surface: "standard",
  writePath: "notifications-global",
  help:
    "Turning this off stops delivery but does not stop alerts from triggering " +
    "or appearing inside NodeGarden.",
};

const SNAPSHOT_RETENTION: NumberSettingDefinition = {
  kind: "number",
  key: "snapshot_retention_days",
  label: "Keep snapshots for",
  section: "data-storage",
  surface: "standard",
  unit: "days",
  min: 7,
  max: 365,
  presets: [7, 30, 90, 180, 365],
  allowCustom: true,
  destructiveWhenReduced: true,
};

const TIMELAPSE_RETENTION: NumberSettingDefinition = {
  kind: "number",
  key: "timelapse_retention_days",
  label: "Keep timelapses for",
  section: "data-storage",
  surface: "standard",
  unit: "days",
  min: 7,
  max: 3650,
  presets: [30, 90, 180, 365],
  allowCustom: true,
  destructiveWhenReduced: true,
};

const TIMELAPSE_FPS: NumberSettingDefinition = {
  kind: "number",
  key: "timelapse_fps",
  label: "Frame rate",
  section: "timelapse",
  surface: "standard",
  unit: "fps",
  min: 1,
  max: 60,
  presets: [12, 24, 30],
  allowCustom: true,
};

const TIMELAPSE_RESOLUTION: ChoiceSettingDefinition = {
  kind: "choice",
  key: "timelapse_resolution",
  label: "Resolution",
  section: "timelapse",
  surface: "standard",
  choices: [
    { value: "640x480", label: "640 × 480" },
    { value: "1280x720", label: "1280 × 720 — HD" },
    { value: "1920x1080", label: "1920 × 1080 — Full HD" },
  ],
};

// ── Advanced ───────────────────────────────────────────────────

const MULTIPLIER: NumberSettingDefinition = {
  kind: "number",
  key: "multiplier",
  label: "Missed reporting intervals before offline",
  section: "node-connectivity",
  surface: "advanced",
  unit: "intervals",
  min: 1,
  max: 10,
  presets: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
  allowCustom: false,
};

const OFFLINE_GRACE: NumberSettingDefinition = {
  kind: "number",
  key: "offline_grace_seconds",
  label: "Extra offline grace period",
  section: "node-connectivity",
  surface: "advanced",
  unit: "seconds",
  min: 30,
  max: 600,
  presets: [30, 60, 120, 300, 600],
  allowCustom: true,
};

const CALIBRATION_TIMEOUT: NumberSettingDefinition = {
  kind: "number",
  key: "calibration_timeout_seconds",
  label: "Warn if calibration hasn't settled after",
  section: "calibration",
  surface: "advanced",
  unit: "seconds",
  min: 60,
  max: 1800,
  presets: [60, 120, 300, 600, 900, 1800],
  allowCustom: true,
  help:
    "This shows a warning in NodeGarden. It does not stop calibration or " +
    "change how the probe is calibrated.",
};

/** Every setting a user may change in Alpha. Closed list. */
export const SETTING_INVENTORY: SettingDefinition[] = [
  GLOBAL_NOTIFICATIONS,
  SNAPSHOT_RETENTION,
  TIMELAPSE_RETENTION,
  TIMELAPSE_FPS,
  TIMELAPSE_RESOLUTION,
  MULTIPLIER,
  OFFLINE_GRACE,
  CALIBRATION_TIMEOUT,
];

export const SETTING_KEYS: string[] = SETTING_INVENTORY.map((s) => s.key);

/** Reducing one of these deletes stored files at the next prune pass. */
export const MEDIA_RETENTION_KEYS = [
  SNAPSHOT_RETENTION.key,
  TIMELAPSE_RETENTION.key,
] as const;

export function settingDefinition(key: string): SettingDefinition | undefined {
  return SETTING_INVENTORY.find((setting) => setting.key === key);
}

export function numberSetting(key: string): NumberSettingDefinition {
  const definition = settingDefinition(key);
  if (!definition || definition.kind !== "number") {
    throw new Error(`${key} is not a numeric Settings control`);
  }
  return definition;
}

export function choiceSetting(key: string): ChoiceSettingDefinition {
  const definition = settingDefinition(key);
  if (!definition || definition.kind !== "choice") {
    throw new Error(`${key} is not a choice Settings control`);
  }
  return definition;
}

export const SNAPSHOT_RETENTION_KEY = SNAPSHOT_RETENTION.key;
export const TIMELAPSE_RETENTION_KEY = TIMELAPSE_RETENTION.key;
export const TIMELAPSE_FPS_KEY = TIMELAPSE_FPS.key;
export const TIMELAPSE_RESOLUTION_KEY = TIMELAPSE_RESOLUTION.key;
export const MULTIPLIER_KEY = MULTIPLIER.key;
export const OFFLINE_GRACE_KEY = OFFLINE_GRACE.key;
export const CALIBRATION_TIMEOUT_KEY = CALIBRATION_TIMEOUT.key;
export const GLOBAL_NOTIFICATIONS_KEY = GLOBAL_NOTIFICATIONS.key;
