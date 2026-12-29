import { useMemo, useSyncExternalStore, type ReactNode } from "react";
import { DsContext } from "./context";
import type { DsTheme } from "./foundations";
import "./tokens.css";
import "./base.css";

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

function subscribeReducedMotion(onChange: () => void): () => void {
  if (typeof window === "undefined" || !window.matchMedia) return () => {};
  const query = window.matchMedia(REDUCED_MOTION_QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

function osPrefersReducedMotion(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia
    && window.matchMedia(REDUCED_MOTION_QUERY).matches;
}

/** A reference scope selects its own theme from the shared palette.
 * Its explicit theme never writes the production document or storage. */
export function DesignSystemRoot({
  theme,
  forceReducedMotion = false,
  className,
  children,
}: {
  theme: DsTheme;
  /** Demonstrates reduced motion without changing the OS preference. */
  forceReducedMotion?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const osReduced = useSyncExternalStore(
    subscribeReducedMotion,
    osPrefersReducedMotion,
    () => false,
  );
  const reducedMotion = forceReducedMotion || osReduced;
  const environment = useMemo(() => ({ theme, reducedMotion }), [theme, reducedMotion]);

  return (
    <DsContext.Provider value={environment}>
      <div
        data-ngds="v2"
        data-ngds-theme={theme}
        data-ngds-motion={forceReducedMotion ? "reduce" : undefined}
        className={className}
      >
        {children}
      </div>
    </DsContext.Provider>
  );
}
