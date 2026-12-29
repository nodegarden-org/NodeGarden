import { ApiClientError } from "../../api/client";
import { getSetting, patchSetting, type HubSetting } from "../../api/settings";
import { settingDefinition } from "./settingsInventory";
import { isMediaRetentionKey, isSupportedValue, requiresRetentionConfirmation } from "./settingsModel";

type Value = number | string;
type Readback = {
  current: HubSetting;
  warning?: string;
};

export type SettingResult =
  | { kind: "invalid" | "unavailable" | "conflict" }
  | { kind: "rejected"; status: number }
  | { kind: "unknown"; warning?: string }
  | ({ kind: "unchanged" | "confirm" | "changed" | "confirmed" | "observed" } & Readback);

async function fresh(key: string): Promise<HubSetting | undefined> {
  try {
    const row = await getSetting(key);
    if (row?.setting_key === key && ["number", "string"].includes(typeof row.value)) {
      return row;
    }
  } catch {
    // A failed read is neither a rejection nor permission to resend.
  }
}

// A later check can establish the value without proving who wrote it.
export async function checkStoredValue(key: string, value: Value, warning?: string): Promise<SettingResult> {
  const current = await fresh(key);
  if (!current) return { kind: "unknown", warning };
  if (current.value !== value || current.unsupported_value) {
    return { kind: "changed", current, warning };
  }
  return { kind: "observed", current, warning };
}

/**
 * One operation per key. The caller owns per-field locking and query invalidation.
 * 'observed' only proves the current value. It cannot identify the writer.
 * The global notification gate uses the channel API, outside this workflow.
 */
export async function writeSetting(
  seen: HubSetting,
  value: Value,
  confirmation?: { from: number; to: number },
  onReadback?: () => void,
  canCommit?: () => boolean,
): Promise<SettingResult> {
  const key = seen.setting_key;
  const def = settingDefinition(key);
  if (!def || def.kind === "boolean" || !isSupportedValue(def, value)) return { kind: "invalid" };
  if (seen.value === value) return { kind: "unchanged", current: seen };

  let expectedValue: number | undefined;
  if (isMediaRetentionKey(key)) {
    // Revalidate even an apparent increase. A concurrent edit can turn it into a reduction.
    const current = await fresh(key);
    if (!current || typeof current.value !== "number" || !Number.isSafeInteger(current.value)) {
      return { kind: "unavailable" };
    }
    if (current.value === value) return { kind: "unchanged", current };
    if (current.value !== seen.value) return { kind: "changed", current };
    expectedValue = current.value;
    if (requiresRetentionConfirmation(key, current.value, value)
      && (confirmation?.from !== current.value || confirmation.to !== value)) {
      return { kind: "confirm", current };
    }
  }

  // The connection or a newer list can invalidate a retention decision
  // while the preflight GET is in flight.
  if (canCommit && !canCommit()) return { kind: "unavailable" };
  let acknowledged = false;
  let warning: string | undefined;
  try {
    const response = await patchSetting(key, value, expectedValue);
    if (response?.setting_key === key && response.value === value && !response.unsupported_value) {
      acknowledged = true;
      if (typeof response.warning === "string") warning = response.warning;
    }
  } catch (error) {
    if (expectedValue !== undefined && error instanceof ApiClientError && error.status === 409) {
      // No write occurred. Reconcile from a fresh GET, never replay the PATCH.
      onReadback?.();
      const current = await fresh(key);
      return current ? { kind: "changed", current } : { kind: "conflict" };
    }
    if (error instanceof ApiClientError && error.status !== null
      && [400, 404, 405, 409, 422].includes(error.status)) {
      return { kind: "rejected", status: error.status };
    }
  }

  onReadback?.();
  const result = await checkStoredValue(key, value, warning);
  return acknowledged && result.kind === "observed" ? { ...result, kind: "confirmed" } : result;
}
