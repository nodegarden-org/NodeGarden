import type { BrokerCredential } from "../../src/api/settings";
import {
  CALIBRATION_TIMEOUT_KEY, MULTIPLIER_KEY, OFFLINE_GRACE_KEY, numberSetting,
} from "../../src/features/settings/settingsInventory";
import { formatNumberSettingValue, isSupportedValue } from "../../src/features/settings/settingsModel";
import fixture from "./fixtures/advanced-hub.json";
import { SettingsHub } from "./settingsHub";

export const missed = numberSetting(MULTIPLIER_KEY);
export const grace = numberSetting(OFFLINE_GRACE_KEY);
export const warning = numberSetting(CALIBRATION_TIMEOUT_KEY);
export const roles = ["hub_internal", "node_shared"] as const;

export class AdvancedHub extends SettingsHub {
  readonly credentials: readonly BrokerCredential[];

  constructor(mode = "typical", online = () => true) {
    super(mode, online, mode === "custom" || mode === "legacy" ? fixture[mode] : fixture.defaults);
    this.credentials = mode === "partial" || mode === "empty" ? fixture[mode] : fixture.configured;
  }
}

// The runtime distinguishes the end of the reporting window from offline.
// The older livenessSentence helper compresses those two transitions into one.
export function connectivitySummary(intervals: unknown, seconds: unknown) {
  if (!isSupportedValue(missed, intervals) || !isSupportedValue(grace, seconds)) return null;
  const count = formatNumberSettingValue(missed, Number(intervals));
  const extra = formatNumberSettingValue(grace, Number(seconds));
  return "Contact becomes stale after " + count + " plus " + extra +
    " of grace. The hub marks the node offline at " + fixture.offline_multiple + "× that window.";
}

// GET /settings/broker lists active roles only. Absence is meaningful only
// after a successful read. Contradictory records cannot prove configuration.
export function credentialFor(items: readonly BrokerCredential[], role: typeof roles[number]) {
  const rows = items.filter(item => item.role === role);
  if (!rows.length) return null;
  if (rows.length !== 1 || rows[0].status !== "active") return undefined;
  const { username, created_at, status } = rows[0];
  return { role, username, created_at, status };
}
