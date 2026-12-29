import type { CSSProperties, ReactNode } from "react";
import {
  CircleAlert,
  CircleCheck,
  CircleMinus,
  CloudOff,
  Hourglass,
  Inbox,
  Info,
} from "lucide-react";
import "./primitives.css";

/**
 * Content and feedback states (DS-C08, UX §16). Each is explicit: a
 * failed read is never an empty list, unavailable is never zero, and a
 * waiting state is neutral rather than green.
 */
export type ContentStateKind =
  | "loading"
  | "empty"
  | "waiting"
  | "partial"
  | "stale"
  | "unavailable"
  | "error"
  | "success"
  | "info";

const PRESENTATION: Record<ContentStateKind, { color: string; icon: ReactNode }> = {
  loading: { color: "var(--info)", icon: <span className="ngds-spinner" aria-hidden="true" /> },
  info: { color: "var(--info)", icon: <Info aria-hidden="true" /> },
  empty: { color: "var(--assessment-not-assessed)", icon: <Inbox aria-hidden="true" /> },
  waiting: { color: "var(--assessment-not-assessed)", icon: <Hourglass aria-hidden="true" /> },
  partial: { color: "var(--assessment-not-assessed)", icon: <CircleMinus aria-hidden="true" /> },
  stale: { color: "var(--assessment-not-assessed)", icon: <CircleMinus aria-hidden="true" /> },
  unavailable: { color: "var(--assessment-not-assessed)", icon: <CloudOff aria-hidden="true" /> },
  error: { color: "var(--assessment-critical)", icon: <CircleAlert aria-hidden="true" /> },
  success: { color: "var(--assessment-ok)", icon: <CircleCheck aria-hidden="true" /> },
};

export function StateNotice({
  kind,
  title,
  children,
  action,
  live = true,
}: {
  kind: ContentStateKind;
  title: string;
  children?: ReactNode;
  /** A real next step, e.g. Retry. Never a fake success. */
  action?: ReactNode;
  /** Announce changes; turn off for static, non-updating notices. */
  live?: boolean;
}) {
  const { color, icon } = PRESENTATION[kind];
  const role = !live ? undefined : kind === "error" ? "alert" : "status";
  return (
    <div
      className="ngds-notice"
      role={role}
      aria-busy={kind === "loading" || undefined}
      data-kind={kind}
      style={{ "--notice-color": color } as CSSProperties}
    >
      <span className="ngds-notice__icon">{icon}</span>
      <strong className="ngds-notice__title">{title}</strong>
      {(children || action) && (
        <div className="ngds-notice__body">
          {children && <span>{children}</span>}
          {action}
        </div>
      )}
    </div>
  );
}
