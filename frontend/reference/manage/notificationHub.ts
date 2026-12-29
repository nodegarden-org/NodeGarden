import type { NotificationChannel } from "../../src/api/settings";
import { describeTestOutcome } from "../../src/features/settings/settingsModel";
import { hubClock } from "./journalHub";
import fixture from "./fixtures/notification-hub.json";

export type Channel = Pick<NotificationChannel, "channel_id" | "label" | "channel_type" | "enabled" | "configured" | "last_sent_at">;
// Project the recorded sends onto this installation’s clock. Anchor a
// successful test at "now" and keep the elapsed time between all sends.
// The recorded wire responses stay intact, including null and failed sends.
const clockOffset = Date.parse(hubClock("UTC").instant) - Date.parse(fixture.sentAt);
export function notificationTime(sent: Channel["last_sent_at"]) {
  return sent ? new Date(Date.parse(sent) + clockOffset).toISOString().replace(".000Z", "Z") : null;
}

type List = { global_notifications_enabled: boolean; items: Channel[] };
type Change =
  | { kind: "global"; enabled: boolean }
  | { kind: "create"; label: string; enabled: boolean }
  | { kind: "rename"; id: string; label: string }
  | { kind: "toggle"; id: string; enabled: boolean }
  | { kind: "replace"; id: string }
  | { kind: "test" | "delete"; id: string };
type CredentialChange = Extract<Change, { kind: "create" | "replace" }>;
export type Result = {
  kind: Change["kind"];
  phase: "pending" | "unknown" | "error" | "done";
  message: string;
};
type Snapshot = List & { results: Record<string, Result | undefined> };
export const busy = (state?: Result) => state?.phase === "pending" || state?.phase === "unknown";

// The form checks the complete pair synchronously. Neither field travels
// into an async closure, a query key, or the simulated Hub's public data.
export function credentialError(token: string, chat: string) {
  if (!token.trim() || !chat.trim()) return "Enter both a bot token and a chat ID.";
  if ([...token.trim()].length > 512) return "Use a bot token of up to 512 characters.";
  if ([...chat.trim()].length > 128) return "Use a chat ID of up to 128 characters.";
}

const initial = {
  empty: fixture.empty, disabled: fixture.disabled, missing: fixture.missing,
  muted: fixture.muted, multiple: fixture.multiple,
};

// Single-writer reference. The write and public list read are separate.
// A read for one channel must not confirm another in-flight operation.
export class NotificationHub {
  private stored: List;
  private snapshot: Snapshot;
  private listeners = new Set<() => void>();
  private sequence: number;
  private online: () => boolean;
  private fault: string;
  private delay: number;

  constructor(mode = "typical", online = () => true) {
    const list = Object.hasOwn(initial,mode) ? initial[mode as keyof typeof initial] : fixture.typical;
    this.stored = { ...list };
    this.sequence = list.items.length;
    this.snapshot = { ...list, results: {} };
    this.online = online;
    this.delay = mode === "slow" ? 2000 : 300;
    this.fault = mode;
  }

  read = () => this.snapshot;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private publish(key: string, result: Result, fields: Partial<List> = {}) {
    this.snapshot = { ...this.snapshot, ...fields, results: { ...this.snapshot.results, [key]: result } };
    this.listeners.forEach(listener => listener());
  }

  private reconcile(key: string, result: Result) {
    const { items, global_notifications_enabled } = this.stored;
    if (key === "global") return this.publish(key, result, { global_notifications_enabled });
    const visible = this.snapshot.items;
    const refreshed = key === "create"
      ? [...visible, ...items.filter(item => !visible.some(c => c.channel_id === item.channel_id))]
      : visible.flatMap(item => item.channel_id === key ? items.filter(c => c.channel_id === key) : [item]);
    this.publish(key, result, { items: refreshed });
  }

  check(key: string) {
    const state = this.snapshot.results[key];
    if (!this.online() || state?.phase !== "unknown") return;
    const message = state.kind === "test" ? "Channels refreshed. Test outcome still unknown."
      : state.kind === "replace" ? "Channels refreshed. The stored pair cannot be verified here. Use Send test."
      : state.kind === "create" ? "Channels refreshed. Check the list before adding another channel."
      : "Channels refreshed from the hub.";
    const result: Result = { kind: state.kind, phase: "done", message };
    if (state.kind === "create" || state.kind === "delete") {
      this.snapshot = { ...this.snapshot, results: { ...this.snapshot.results, list: result } };
    }
    this.reconcile(key, result);
  }

  credentials(action: CredentialChange, token: string, chat: string) {
    return credentialError(token, chat) ?? this.perform(action);
  }

  change(action: Exclude<Change, CredentialChange>) {
    return this.perform(action);
  }

  private async perform(action: Change) {
    const { kind } = action;
    const key = "id" in action ? action.id : action.kind;
    if (!this.online() || busy(this.snapshot.results[key])) return;
    const channel = this.snapshot.items.find(c => c.channel_id === key);
    if ("id" in action && !channel) return;
    if ("label" in action && !action.label.trim()) {
      this.publish(key, { kind, phase: "error", message: "Enter a channel name." });
      return;
    }
    const fault = this.fault;
    if (fault === "reject" || fault === "failure" || fault === "lost"
      || (kind === "test" && (fault === "transport" || fault === "test-failed"))) this.fault = "";
    if (kind === "delete" || kind === "create") {
      this.snapshot = { ...this.snapshot, results: { ...this.snapshot.results, list: undefined } };
    }
    this.publish(key, { kind, phase: "pending", message: kind === "test" ? "Sending test…"
      : kind === "delete" ? "Deleting…" : "Saving…" });
    await new Promise<void>(resolve => setTimeout(resolve, this.delay));
    if (fault === "reject" || fault === "failure") {
      this.publish(key, { kind, phase: "error", message: (fault === "reject"
        ? "The hub rejected this request." : "The hub couldn’t complete this request.")
        + (kind === "replace" ? " Previous credentials are unchanged." : " No changes were saved.") });
      return;
    }

    let message = "Changes saved.";
    let created: string | undefined;
    let phase: Result["phase"] = "done";
    const update = (patch: Partial<Channel>) => {
      this.stored.items = this.stored.items.map(c => c.channel_id === key ? { ...c, ...patch } : c);
    };
    switch (action.kind) {
      case "global":
        this.stored.global_notifications_enabled = action.enabled;
        break;
      case "create":
        created = "nc_" + (++this.sequence).toString(16).padStart(16,"0");
        this.stored.items = [...this.stored.items, { ...fixture.newChannel, channel_id: created,
          label: action.label.trim(), enabled: action.enabled }];
        message = "Channel added. Use Send test to check the connection.";
        break;
      case "toggle": update({ enabled: action.enabled }); break;
      case "rename": update({ label: action.label.trim() }); break;
      case "replace":
        update({ configured: true });
        message = "Credentials replaced. Send a test to check the connection.";
        break;
      case "delete":
        this.stored.items = this.stored.items.filter(c => c.channel_id !== key);
        message = "Channel deleted.";
        break;
      case "test": {
        if (fault === "transport") break;
        const response = !channel?.configured ? fixture.unconfigured
          : fault === "test-failed" ? fixture.failure : fixture.sent;
        const outcome = describeTestOutcome(response, {
          globalEnabled: this.stored.global_notifications_enabled, channelEnabled: !!channel?.enabled,
        });
        if (outcome.kind === "failure") {
          phase = "error";
          message = outcome.headline + " " + outcome.explanation;
        } else {
          update({ last_sent_at: fixture.sentAt });
          message = outcome.headline + " This confirms only the simulated send.";
        }
      }
    }
    if (!this.online() || fault === "lost" || (kind === "test" && fault === "transport")) {
      this.publish(key, { kind, phase: "unknown", message: kind === "test"
        ? "No response. The test may have been sent." : "Outcome unknown. Check channels before trying again." });
      return;
    }
    if (kind === "create" || kind === "delete") {
      // Put feedback where the confirmed operation returns the user.
      const target = created ?? "list";
      this.snapshot = { ...this.snapshot, results: { ...this.snapshot.results,
        [target]: { kind, phase, message } } };
    }
    this.reconcile(key, { kind, phase, message });
    return { phase, created };
  }
}
