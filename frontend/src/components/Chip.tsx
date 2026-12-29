import type { ReactNode } from "react";
import "./Chip.css";

export type ChipTone = "neutral" | "ok" | "warning" | "danger" | "offline";

type ChipProps = {
  children: ReactNode;
  icon?: ReactNode;
  tone?: ChipTone;
  title?: string;
};

export function Chip({
  children,
  icon,
  tone = "neutral",
  title,
}: ChipProps) {
  return (
    <span className={`ng-chip ng-chip--${tone}`} title={title}>
      {icon && <span className="ng-chip__icon" aria-hidden="true">{icon}</span>}
      <span>{children}</span>
    </span>
  );
}

export function ChipRow({
  children,
  label,
}: {
  children: ReactNode;
  label?: string;
}) {
  return (
    <div className="ng-chip-row" aria-label={label}>
      {children}
    </div>
  );
}
