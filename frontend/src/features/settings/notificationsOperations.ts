import type { QueryClient } from "@tanstack/react-query";
import { ApiClientError } from "../../api/client";
import {
  createTelegramChannel, deleteNotificationChannel, getNotificationChannels, patchNotificationChannel,
  setGlobalNotifications, testNotificationChannel, type NotificationChannel, type NotificationChannelsResponse,
} from "../../api/settings";
import { settingsKeys } from "../../hooks/useSettings";
import { describeTestOutcome } from "./settingsModel";

type Change =
  | { kind: "create"; label: string; enabled: boolean }
  | { kind: "replace"; id: string }
  | { kind: "rename"; id: string; label: string }
  | { kind: "toggle"; id: string; enabled: boolean }
  | { kind: "global"; enabled: boolean }
  | { kind: "test"; id: string; configVersion: number }
  | { kind: "delete"; id: string };
type Kind = Change["kind"];
export type Result = {
  kind: Kind;
  phase: "pending" | "unknown" | "error" | "done";
  message: string;
  created?: string;
  confirmed?: Change;
  configVersion?: number;
  testId?: string;
};
export const busy = (result?: Result) => result?.phase === "pending" || result?.phase === "unknown";

const storageKey = "nodegarden.settings.notifications.pending";
const uncertainty: Record<Kind, string> = {
  create: "The channel may have been added. Check the list before adding another.",
  replace: "The stored pair cannot be verified here. Use Send test to check the connection.",
  test: "Test outcome unknown. The message may have been sent.",
  delete: "Deletion unconfirmed. Check the channel list.",
  toggle: "Change unconfirmed. Check the channel switch.",
  rename: "Name change unconfirmed. Check the channel name.",
  global: "Change unconfirmed. Check the notification switch.",
};

function restore() {
  const results = new Map<string, Result>();
  try {
    for (const [slot, kind] of JSON.parse(sessionStorage.getItem(storageKey) ?? "[]")) {
      if (typeof slot === "string" && Object.hasOwn(uncertainty, kind)) {
        results.set(slot, { kind, phase: "unknown", message: uncertainty[kind as Kind] });
      }
    }
  } catch { /* Browser storage unavailable. Keep the live tab usable. */ }
  return results;
}

export function credentialError(token: string, chat: string) {
  if (!token.trim() || !chat.trim()) return "Enter both a bot token and a chat ID.";
  if ([...token.trim()].length > 512) return "Use a bot token of up to 512 characters.";
  if ([...chat.trim()].length > 128) return "Use a chat ID of up to 128 characters.";
}

// Only this synchronous step handles credentials. The API serialises them
// immediately. No React Query mutation, queued write or recovery payload.
type Pair = { bot_token: string; chat_id: string };
function send(action: Change, config?: Pair) {
  switch (action.kind) {
    case "create": return createTelegramChannel({ label: action.label, enabled: action.enabled, ...config! });
    case "replace": return patchNotificationChannel(action.id, { config });
    case "rename": return patchNotificationChannel(action.id, { label: action.label });
    case "toggle": return patchNotificationChannel(action.id, { enabled: action.enabled });
    case "global": return setGlobalNotifications(action.enabled);
    case "test": return testNotificationChannel(action.id, action.configVersion);
    case "delete": return deleteNotificationChannel(action.id);
  }
}

function matches(action: Change, row?: NotificationChannel) {
  switch (action.kind) {
    case "create": return row?.configured && row.label === action.label && row.enabled === action.enabled;
    case "rename": return row?.label === action.label;
    case "toggle": return row?.enabled === action.enabled;
    case "replace": return row?.configured === true;
  }
}

// A later GET may expose a replacement, deletion or newer test in another tab.
// Recovery notices stay visible until the user checks the channel.
export function visibleResults(results: Map<string, Result>, list?: NotificationChannelsResponse) {
  return new Map([...results].filter(([slot, result]) => {
    const change = result.confirmed;
    if (!change && !result.testId) return true;
    if (!list) return false;
    if (change?.kind === "global") return change.enabled === list.global_notifications_enabled;
    const row = list.items.find(item => item.channel_id === (result.created ?? slot));
    if (result.configVersion !== undefined && row?.config_version !== result.configVersion) return false;
    if (result.testId) return row?.last_test_id === result.testId && (result.phase !== "done" || row.configured);
    return change && (change.kind === "delete" ? !row : matches(change, row));
  }));
}

type Reply = Awaited<ReturnType<typeof send>>;

// A list can corroborate public fields only. Test success and replacement
// require a direct acknowledgement. Never guess a created ID from a label.
function reconcile(action: Change, reply: Reply, list?: NotificationChannelsResponse): Result {
  const { kind } = action;
  const unknown: Result = { kind, phase: "unknown", message: uncertainty[kind] };
  const changed: Result = { kind, phase: "error", message: "The hub now shows a different value. Check before trying again." };
  if (!list) return unknown;
  if (kind === "test") {
    if (!reply || typeof reply !== "object" || !("success" in reply) || typeof reply.success !== "boolean") return unknown;
    const row = list.items.find(item => item.channel_id === action.id);
    if (!row || reply.channel_id !== action.id || action.configVersion !== reply.config_version
      || row.config_version !== action.configVersion || !row.last_test_id || row.last_test_id !== reply.test_id
      || (reply.success && !row.configured)) {
      return { kind, phase: "error", message: "The channel or test has changed. Check the current state." };
    }
    const attempt = { kind, configVersion: action.configVersion, testId: reply.test_id } as const;
    // A transport failure can also mean that the acknowledgement was lost.
    if (!reply.success && reply.message !== "Not configured") {
      return { ...attempt, phase: "error", message: "Test message not confirmed. Check that the bot token and chat ID are current, then try again." };
    }
    const outcome = describeTestOutcome({
      success: reply.success, message: reply.message === "Not configured" ? "Not configured" : "",
    }, { globalEnabled: list.global_notifications_enabled, channelEnabled: row.enabled });
    return outcome.kind === "failure"
      ? { ...attempt, phase: "error", message: outcome.headline + " " + outcome.explanation }
      : { ...attempt, phase: "done", message: outcome.headline + " This confirms only the test." };
  }
  if (kind === "delete") {
    return reply === undefined && !list.items.some(row => row.channel_id === action.id)
      ? { kind, phase: "done", message: "Channel deleted." } : unknown;
  }
  if (!reply || typeof reply !== "object") return unknown;
  if (kind === "global") {
    if (!("global_notifications_enabled" in reply) || reply.global_notifications_enabled !== action.enabled) return unknown;
    if (list.global_notifications_enabled !== action.enabled) return changed;
  } else {
    if (!("channel_id" in reply) || "success" in reply || !reply.channel_id || ("id" in action && reply.channel_id !== action.id)
      || !matches(action, reply)) return unknown;
    const row = list.items.find(item => item.channel_id === reply.channel_id);
    if (!row || !matches(action, row)) return changed;
    if (kind === "create" || kind === "replace") {
      const configVersion = row.config_version;
      if (reply.config_version !== configVersion) return changed;
      return kind === "create"
        ? { kind, configVersion, phase: "done", created: reply.channel_id, message: "Channel added. Use Send test to check the connection." }
        : { kind, configVersion, phase: "done", message: "Credentials replaced. Send a test to check the connection." };
    }
  }
  return { kind, phase: "done", message: "Changes saved." };
}

export class NotificationOperations {
  private results = restore();
  private listeners = new Set<() => void>();
  private reads = Promise.resolve();

  read = () => this.results;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private publish(slot: string, result: Result) {
    this.results = new Map(this.results).set(slot, result);
    if (result.phase === "pending") {
      for (const [id, old] of this.results) {
        if (old.kind === "delete" && old.phase === "done") this.results.delete(id);
      }
    }
    // Only anonymous operation kinds and public IDs survive reload, including
    // an in-flight request interrupted between submission and acknowledgement.
    const pending = [...this.results].filter(([, state]) => busy(state)).map(([key, state]) => [key, state.kind]);
    try {
      if (pending.length) sessionStorage.setItem(storageKey, JSON.stringify(pending));
      else sessionStorage.removeItem(storageKey);
    } catch { /* The in-memory lock still applies. */ }
    this.listeners.forEach(listener => listener());
    return result;
  }

  // Serialise only the public refreshes. Every operation gets a GET started
  // after its own response. Discard any older list request before doing so.
  private refresh(cache: QueryClient) {
    const queryKey = settingsKeys.notifications();
    const read = this.reads.then(async () => {
      await cache.cancelQueries({ queryKey });
      return cache.fetchQuery({ queryKey, queryFn: getNotificationChannels, staleTime: 0, retry: false, networkMode: "always" });
    }).catch(() => undefined);
    this.reads = read.then(() => {});
    return read;
  }

  async check(cache: QueryClient, slot: string) {
    const state = this.results.get(slot);
    if (state?.phase !== "unknown") return;
    const { kind } = state;
    this.publish(slot, { kind, phase: "pending", message: "Checking channels…" });
    if (!await this.refresh(cache)) return this.publish(slot, state);
    const message = ["create", "replace", "test"].includes(kind)
      ? "Channels refreshed. " + uncertainty[kind] : "Channels refreshed. Check the current state.";
    return this.publish(slot, { kind, phase: "done", message });
  }

  change(cache: QueryClient, action: Change, config?: Pair) {
    const slot = "id" in action ? action.id : action.kind;
    if (busy(this.results.get(slot))) return;
    const { kind } = action;
    if ((kind === "create" || kind === "replace") && (!config || credentialError(config.bot_token, config.chat_id))) return;
    this.publish(slot, { kind, phase: "pending", message: kind === "test" ? "Sending test…"
      : kind === "delete" ? "Deleting…" : "Saving…" });
    return this.finish(cache, slot, action, send(action, config));
  }

  private async finish(cache: QueryClient, slot: string, action: Change, request: ReturnType<typeof send>) {
    const { kind } = action;
    let reply: Reply;
    try {
      reply = await request;
    } catch (error) {
      if (error instanceof ApiClientError && [400, 404, 405, 409, 413, 422].includes(error.status ?? 0)) {
        if (kind === "test" && (error.status === 404 || error.status === 409)) await this.refresh(cache);
        return this.publish(slot, { kind, phase: "error", message: "The hub rejected this request." +
          (kind === "replace" ? " Previous credentials are unchanged. Enter both details again."
            : kind === "create" ? " Enter both details again." : "") });
      }
      // The request may have reached the hub. A read cannot prove authorship.
      await this.refresh(cache);
      return this.publish(slot, { kind, phase: "unknown", message: uncertainty[kind] });
    }
    const result = reconcile(action, reply, await this.refresh(cache));
    if (result.phase === "done" && kind !== "test") result.confirmed = action;
    // A refresh can disclose the new ID before the create response arrives.
    // Never replace work that has already started on that channel.
    if (result.created && !this.results.has(result.created)) this.publish(result.created, result);
    return this.publish(slot, result);
  }
}
