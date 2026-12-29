import { useEffect, useRef, useState } from "react";
import { useDsEnvironment } from "../context";
import { BrandMark } from "./Brand";
import "./layout.css";

/*
 * Arrival timing (PROVISIONAL design candidate, owner revision P3-OE1):
 * the composition settles (--motion-slow), holds, then fades into Home.
 * ARRIVAL_FADE_MS mirrors the CSS fade (--motion-slow × 1.75).
 * Total ≈ 1.7 s. Reduced motion: no animation, a shorter still hold.
 */
export const ARRIVAL_HOLD_MS = 1000;
export const ARRIVAL_FADE_MS = 700;
export const ARRIVAL_REDUCED_HOLD_MS = 900;
/** Fade after an explicit dismissal (mirrors --motion-fast). */
export const ARRIVAL_DISMISS_MS = 160;

type Phase = "shown" | "leaving" | "dismissed";

/**
 * Arrival overlay: a brief, full-viewport welcome that fades into the
 * page underneath. One implementation for every eligible entry (Home on
 * opening, the demo on entry); the page decides when it plays.
 *
 * The page underneath is rendered, readable by assistive technology and
 * operable from the first frame: the overlay is decorative (aria-hidden),
 * takes no focus and moves no focus. Any key, pointer, wheel or touch
 * dismisses it at once; the key itself is not swallowed, so Tab already
 * reaches the page's own controls. No progress or loading indicator:
 * nothing is waiting behind it.
 */
export function ArrivalOverlay({ message, onDone }: { message: string; onDone: () => void }) {
  const { reducedMotion } = useDsEnvironment();
  const [phase, setPhase] = useState<Phase>("shown");
  const done = useRef(onDone);
  useEffect(() => {
    done.current = onDone;
  });

  // Timeline: hold, then fade (or, under reduced motion, end without animation).
  useEffect(() => {
    if (phase !== "shown") return;
    const t = setTimeout(() => setPhase("leaving"), reducedMotion ? ARRIVAL_REDUCED_HOLD_MS : ARRIVAL_HOLD_MS);
    return () => clearTimeout(t);
  }, [phase, reducedMotion]);
  useEffect(() => {
    if (phase === "shown") return;
    const wait = reducedMotion ? 0 : phase === "dismissed" ? ARRIVAL_DISMISS_MS : ARRIVAL_FADE_MS;
    const t = setTimeout(() => done.current(), wait);
    return () => clearTimeout(t);
  }, [phase, reducedMotion]);

  // Immediate dismissal by any input; the event continues to the page.
  useEffect(() => {
    const dismiss = () => setPhase((p) => (p === "shown" || p === "leaving" ? "dismissed" : p));
    const events = ["keydown", "pointerdown", "wheel", "touchstart"] as const;
    for (const e of events) window.addEventListener(e, dismiss, { capture: true, passive: true });
    return () => {
      for (const e of events) window.removeEventListener(e, dismiss, { capture: true });
    };
  }, []);

  return (
    <div className="ngds-arrival" data-phase={phase} aria-hidden="true">
      <div className="ngds-arrival__content">
        <BrandMark className="ngds-arrival__mark" />
        <p className="ngds-arrival__message">{message}</p>
      </div>
    </div>
  );
}
