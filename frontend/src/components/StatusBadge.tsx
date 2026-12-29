import "./StatusBadge.css";

type Props = {
  status: string;
};

const STATUS_LABELS: Record<string, string> = {
  online: "Online",
  stale: "Stale",
  offline: "Offline",
  unknown: "Unknown",

  // Config sync statuses
  in_sync: "In Sync",
  pending_delivery: "Pending",
  pending_ack: "Pending",
  rejected: "Rejected",

  // Provisioning states
  discovered: "Discovered",
  onboarding: "Onboarding",
  provisioned: "Provisioned",
};

const STATUS_COLORS: Record<string, string> = {
  online: "var(--color-ok)",
  stale: "var(--color-warning)",
  offline: "var(--color-error)",
  in_sync: "var(--color-ok)",
  pending_delivery: "var(--color-warning)",
  pending_ack: "var(--color-warning)",
  rejected: "var(--color-error)",
  discovered: "var(--color-warning)",
  provisioned: "var(--color-ok)",
};

export function StatusBadge({ status }: Props) {
  const label = STATUS_LABELS[status] ?? status;
  const color = STATUS_COLORS[status] ?? "var(--color-offline)";

  return (
    <span className="status-badge" style={{ "--badge-color": color } as React.CSSProperties}>
      <span className="status-badge-dot" />
      {label}
    </span>
  );
}
