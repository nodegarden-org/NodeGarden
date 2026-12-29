import { apiJsonRequest } from "./client";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type HubSetting = {
  setting_key: string;
  value: number | string | boolean;
  description: string;
  updated_at: string;
  warning?: string;
  /** The stored value is no longer a supported choice; the runtime falls back. */
  unsupported_value?: boolean;
};

export type NotificationChannel = {
  channel_id: string;
  channel_type: string;
  label: string;
  enabled: boolean;
  configured: boolean;
  last_sent_at?: string | null;
  last_sent_current: boolean;
  config_version: number;
  last_test_id: string | null;
};

export type NotificationChannelsResponse = {
  items: NotificationChannel[];
  global_notifications_enabled: boolean;
};

export type CreateTelegramChannelInput = {
  label: string;
  bot_token: string;
  chat_id: string;
  enabled: boolean;
};

export type BrokerCredential = {
  role: string;
  username: string;
  status: string;
  created_at: string;
};

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------

// Order list reads and individual confirmations by request start, not arrival.
let settingsRead = 0;
export function nextSettingsRead() {
  return ++settingsRead;
}

function readSignal(signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(15000);
  return signal ? AbortSignal.any([signal, timeout]) : timeout;
}

export async function getSettings(signal?: AbortSignal) {
  const generation = nextSettingsRead();
  const response = await apiJsonRequest<{ items: HubSetting[] }>("/settings", { cache: "no-store", signal: readSignal(signal) });
  if (!Array.isArray(response?.items) || response.items.some(row => typeof row?.setting_key !== "string")) {
    throw new Error("Invalid settings list");
  }
  return { items: response.items, generation };
}

export function getSetting(key: string) {
  return apiJsonRequest<HubSetting>(`/settings/${encodeURIComponent(key)}`, { cache: "no-store", signal: AbortSignal.timeout(15000) });
}

export function patchSetting(key: string, value: number | string | boolean, expectedValue?: number) {
  return apiJsonRequest<HubSetting>(`/settings/${key}`, {
    method: "PATCH",
    signal: AbortSignal.timeout(15000),
    body: { value, expected_value: expectedValue },
  });
}

// ---------------------------------------------------------------------------
// Notification Channels
// ---------------------------------------------------------------------------

// Project the public list explicitly. No transport details or unexpected
// fields from a newer hub belong in the query cache.
export async function getNotificationChannels(): Promise<NotificationChannelsResponse> {
  try {
    const { items, global_notifications_enabled } = await apiJsonRequest<NotificationChannelsResponse>(
      "/settings/notifications", { cache: "no-store", signal: AbortSignal.timeout(15000) },
    );
    if (typeof global_notifications_enabled !== "boolean" || !Array.isArray(items)) throw new Error();
    const ids = new Set<string>();
    return {
      global_notifications_enabled,
      items: items.map(({ channel_id, channel_type, label, enabled, configured, last_sent_at,
        last_sent_current, config_version, last_test_id }) => {
        if (typeof channel_id !== "string" || !channel_id || ids.has(channel_id)
          || [".", "..", "global", "create", "add"].includes(channel_id)
          || channel_type !== "telegram" || typeof label !== "string"
          || typeof enabled !== "boolean" || typeof configured !== "boolean"
          || !Number.isSafeInteger(config_version) || config_version < 1
          || (last_test_id !== null && (typeof last_test_id !== "string" || !/^[a-f0-9]{32}$/.test(last_test_id)))
          || typeof last_sent_current !== "boolean"
          || (last_sent_at != null && typeof last_sent_at !== "string")) throw new Error();
        ids.add(channel_id);
        return { channel_id, channel_type, label, enabled, configured, last_sent_at,
          last_sent_current, config_version, last_test_id };
      }),
    };
  } catch {
    throw new Error("Notification settings unavailable.");
  }
}

export function setGlobalNotifications(enabled: boolean) {
  return apiJsonRequest<{ global_notifications_enabled: boolean }>(
    "/settings/notifications/global",
    { signal: AbortSignal.timeout(15000), method: "PATCH", body: { enabled } },
  );
}

export function createTelegramChannel(input: CreateTelegramChannelInput) {
  return apiJsonRequest<NotificationChannel>("/settings/notifications", {
    signal: AbortSignal.timeout(15000),
    method: "POST",
    body: {
      channel_type: "telegram",
      label: input.label,
      config: {
        bot_token: input.bot_token,
        chat_id: input.chat_id,
      },
      enabled: input.enabled,
    },
  });
}

/**
 * Update channel metadata and/or replace its credentials.
 *
 * `config` is a COMPLETE replacement credential object — secrets are
 * write-only, so there is no old value to merge against. Omitting it leaves
 * the existing credential untouched. The channel keeps its identity either
 * way: same channel_id, created_at and delivery history.
 */
export function patchNotificationChannel(
  channelId: string,
  update: Partial<Pick<NotificationChannel, "label" | "enabled">> & {
    config?: { bot_token: string; chat_id: string };
  },
) {
  return apiJsonRequest<NotificationChannel>(
    `/settings/notifications/${encodeURIComponent(channelId)}`,
    { signal: AbortSignal.timeout(15000), method: "PATCH", body: update },
  );
}

export function deleteNotificationChannel(channelId: string) {
  return apiJsonRequest<void>(`/settings/notifications/${encodeURIComponent(channelId)}`, {
    signal: AbortSignal.timeout(15000),
    method: "DELETE",
  });
}

export function testNotificationChannel(channelId: string, configVersion: number) {
  return apiJsonRequest<{
    channel_id: string; config_version: number; test_id: string; success: boolean; message: string;
  }>(
    `/settings/notifications/${encodeURIComponent(channelId)}/test`,
    { signal: AbortSignal.timeout(15000), method: "POST", body: { config_version: configVersion } },
  );
}

// ---------------------------------------------------------------------------
// Camera media storage
// ---------------------------------------------------------------------------

/**
 * Logical NodeGarden media usage, hub-wide. Deliberately carries no disk
 * capacity, free space or days-to-full: nothing measures those yet.
 */
export type MediaStorageSummary = {
  snapshot_count: number;
  snapshot_storage_bytes: number;
  timelapse_count: number;
  timelapse_storage_bytes: number;
  total_media_bytes: number;
  calculated_at?: string;
};

export function getMediaStorage(signal?: AbortSignal) {
  return apiJsonRequest<MediaStorageSummary>("/settings/media-storage", { cache: "no-store", signal: readSignal(signal) });
}

// ---------------------------------------------------------------------------
// Broker
// ---------------------------------------------------------------------------

export function getBrokerCredentials(signal?: AbortSignal) {
  return apiJsonRequest<{ items: BrokerCredential[] }>("/settings/broker", { cache: "no-store", signal: readSignal(signal) });
}

export function rotateBrokerCredential(role: string) {
  return apiJsonRequest<BrokerCredential & { warning?: string }>(
    "/settings/broker/rotate",
    { method: "POST", body: { role } },
  );
}
