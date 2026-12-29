import { useRef, type MouseEvent, type PointerEvent } from "react";

/** Minimum horizontal travel of a swipe, in CSS pixels. */
export const SWIPE_MIN_PX = 48;

/**
 * Horizontal touch swipe (Living Welcome showcase, P2 owner revision).
 * Touch and pen only; a mouse keeps its dots and keyboard. The element
 * using it sets `touch-action: pan-y pinch-zoom`, so vertical page
 * scrolling and zoom stay with the browser (a scroll cancels the
 * pointer) and only a clearly horizontal gesture counts. The click that
 * may follow a swipe is swallowed, so a swipe that starts on the Garden
 * illustration or name never enters the Garden.
 */
export function useSwipe(onSwipe: (direction: "next" | "prev") => void, enabled = true) {
  const start = useRef<{ x: number; y: number; id: number } | null>(null);
  const swiped = useRef(false);
  return {
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      swiped.current = false;
      if (!enabled || event.pointerType === "mouse") return;
      start.current = { x: event.clientX, y: event.clientY, id: event.pointerId };
    },
    onPointerUp: (event: PointerEvent<HTMLElement>) => {
      const from = start.current;
      start.current = null;
      if (!from || from.id !== event.pointerId) return;
      const dx = event.clientX - from.x;
      const dy = event.clientY - from.y;
      if (Math.abs(dx) < SWIPE_MIN_PX || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
      swiped.current = true;
      setTimeout(() => {
        swiped.current = false;
      }, 400);
      onSwipe(dx < 0 ? "next" : "prev");
    },
    onPointerCancel: () => {
      start.current = null;
    },
    onClickCapture: (event: MouseEvent<HTMLElement>) => {
      if (!swiped.current) return;
      swiped.current = false;
      event.preventDefault();
      event.stopPropagation();
    },
  };
}
