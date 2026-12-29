/**
 * Format an ISO timestamp to a human-readable local string.
 * Example: "Apr 17, 14:32"
 */
export function formatTimestamp(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Format a relative time difference.
 * Example: "3 min ago", "2 hours ago", "just now"
 */
export function formatRelativeTime(iso: string | null): string {
  if (!iso) return "—";
  const seconds = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 10) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

/**
 * Whether a unit marks a binary digital sensor (generic_digital:
 * float switch, leak sensor, door contact). Firmware sends unit
 * "state" per the contract — if that ever changes to "" or "bool",
 * this is the single place to adjust.
 */
export function isStateUnit(unit: string): boolean {
  return unit === "state";
}

/**
 * Neutral labels for digital 0/1 values. Semantic labels
 * (open/closed, water present/absent) will come from hub-side
 * sensor presets later — until then this stays generic.
 */
export function formatStateValue(value: number | null): string {
  if (value === null) return "—";
  return value >= 0.5 ? "On" : "Off";
}

/**
 * Format a sensor value with its unit.
 * Example: "6.2 pH", "22.4 °C". Digital state values render as
 * "On"/"Off" instead of "1.0 state". generic_analog values carry
 * an arbitrary config-defined unit and format like any numeric.
 */
export function formatSensorValue(
  value: number | null,
  unit: string,
): string {
  if (value === null) return "—";
  if (isStateUnit(unit)) return formatStateValue(value);
  return `${value.toFixed(1)} ${unit}`;
}

/**
 * Format bytes into human-readable size.
 * Example: 245760 → "240 KB"
 *
 * Hub-wide media totals reach gigabytes, and "1433.6 MB" is a number nobody
 * reads — so the scale continues one step rather than stopping at MB.
 */
export function formatFileSize(bytes: number | null): string {
  if (bytes === null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}
