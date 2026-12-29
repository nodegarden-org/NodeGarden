import { settingDefinition } from "../../src/features/settings/settingsInventory";
import { isSupportedValue, requiresRetentionConfirmation } from "../../src/features/settings/settingsModel";
import fixture from "./fixtures/media-hub.json";

type Value = string | number;
type Outcome = "idle" | "saving" | "reading" | "saved" | "unknown" | "error";
type RecordState = { value: Value; outcome: Outcome; message?: string };
type Records = Record<string, RecordState>;

// Separate fixture PATCH and GET phases survive route changes. Only keys
// present in this resource and the shared inventory can be changed.
export class SettingsHub {
  readonly mode: string;
  private stored: Record<string, Value>;
  private records: Records;
  private listeners = new Set<() => void>();
  private readonly online: () => boolean;
  private nextFault: string;
  private warnings = new Map<string, string>();

  constructor(mode: string, online: () => boolean, initial: Record<string, Value>) {
    this.online = online;
    this.mode = this.nextFault = mode;
    this.stored = { ...initial };
    this.records = Object.fromEntries(Object.entries(this.stored)
      .map(([key,value]) => [key, { value, outcome: "idle" }])) as Records;
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  read = () => this.records;

  private report(key: string, outcome: Outcome, message?: string, value = this.records[key].value) {
    this.records = { ...this.records, [key]: { outcome, message, value } };
    this.listeners.forEach(listener => listener());
  }

  // An uncertain response is resolved by reading the stored value, never by
  // resending the write. A refetch does not clear another field's pending state.
  refetch(key: string) {
    if (!this.online() || this.records[key]?.outcome !== "unknown") return;
    this.report(key, "saved", this.warnings.get(key), this.stored[key]);
  }

  async patch(key: string, value: Value, confirmedFrom?: Value) {
    const current = this.records[key];
    const definition = settingDefinition(key);
    if (!this.online() || !definition || !current || ["saving","reading","unknown"].includes(current.outcome)
      || value === current.value) return;
    if (!isSupportedValue(definition, value)) {
      this.report(key, "error", "Choose a supported value. The stored setting is unchanged.");
      return;
    }
    const reduction = requiresRetentionConfirmation(key, current.value, value);
    if (reduction && confirmedFrom !== current.value) return;

    const fault = this.nextFault;
    this.nextFault = "";
    this.report(key, "saving");
    await this.wait();
    if (fault === "reject" || fault === "failure") {
      this.report(key, "error", fault === "reject"
        ? "The hub rejected this value. Check the supported choices and try again."
        : "The hub couldn’t save this change. Try again.");
      return;
    }
    this.stored[key] = value;
    this.warnings.delete(key);
    if (reduction && (key === "snapshot_retention_days" || key === "timelapse_retention_days")) {
      this.warnings.set(key, fixture.warnings[key].replaceAll("{old}", String(current.value)).replaceAll("{new}", String(value)));
    }
    this.report(key, "reading");
    await this.wait();
    if (fault === "lost" || !this.online()) {
      this.report(key, "unknown", "Save outcome unknown. Check the hub before changing this setting again.");
      return;
    }
    this.report(key, "saved", this.warnings.get(key), this.stored[key]);
  }

  private wait() {
    return new Promise<void>(resolve => setTimeout(resolve, this.mode === "slow" ? 1800 : 180));
  }
}
