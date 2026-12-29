import { useCallback, useEffect, useState, type FocusEvent } from "react";
import { SHOWCASE_DWELL_MS } from "../product/presentation";

export type ShowcaseControl = {
  /** Autoplay is advancing the showcase right now. */
  playing: boolean;
  /** Paused by the viewer, by reduced motion, or at rest after one pass. */
  paused: boolean;
  /** The automatic pass came to rest on the Garden it started from. */
  finished: boolean;
  togglePause: () => void;
  /** A manual choice (dot, swipe, hint): selects and stops automatic advancement. */
  select: (id: string) => void;
  /** Ends automatic advancement without changing the selection, e.g. on leaving Home (stable). */
  stop: () => void;
  /** Hover/focus pause: spread onto the element that contains the showcase. */
  pauseHandlers: {
    onPointerEnter: () => void;
    onPointerLeave: () => void;
    onFocus: () => void;
    onBlur: (event: FocusEvent<HTMLElement>) => void;
  };
};

/**
 * Showcase rotation (UX W01.2). Equal dwell for every Garden, in the
 * supplied priority order. One automatic pass visits each Garden once and
 * comes to rest on the Garden it started from (the first in priority
 * order); Play starts another pass. It pauses while the pointer or
 * keyboard focus is in the showcase or the page is hidden; any manual
 * choice stops it; it never starts automatically under reduced motion.
 * Dwell and the single-pass policy are PROVISIONAL (O03).
 */
export function useShowcase({
  orderedIds,
  selectedId,
  onSelect,
  autoplay,
  reducedMotion,
  dwellMs = SHOWCASE_DWELL_MS,
}: {
  orderedIds: readonly string[];
  selectedId: string;
  onSelect: (id: string) => void;
  /** Allowed by the surrounding page (e.g. not while a detail view is open). */
  autoplay: boolean;
  reducedMotion: boolean;
  dwellMs?: number;
}): ShowcaseControl {
  const [manual, setManual] = useState<boolean | null>(null);
  const [advances, setAdvances] = useState(0);
  const [hover, setHover] = useState(false);
  const [focusWithin, setFocusWithin] = useState(false);
  const [hidden, setHidden] = useState(() => typeof document !== "undefined" && document.hidden);

  useEffect(() => {
    const onVisibility = () => setHidden(document.hidden);
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  const stop = useCallback(() => setManual(true), []);
  const finished = advances >= orderedIds.length;
  const paused = (manual ?? reducedMotion) || finished;
  const playing = autoplay && orderedIds.length > 1 && !paused && !hover && !focusWithin && !hidden;

  useEffect(() => {
    if (!playing) return;
    const timer = setTimeout(() => {
      const index = orderedIds.indexOf(selectedId);
      onSelect(orderedIds[(index + 1) % orderedIds.length]);
      setAdvances((n) => n + 1);
    }, dwellMs);
    return () => clearTimeout(timer);
  }, [playing, selectedId, orderedIds, onSelect, dwellMs]);

  return {
    playing,
    paused,
    finished,
    togglePause: () => {
      if (paused) {
        setManual(false);
        setAdvances(0);
      } else {
        setManual(true);
      }
    },
    select: (id) => {
      setManual(true);
      onSelect(id);
    },
    stop,
    pauseHandlers: {
      onPointerEnter: () => setHover(true),
      onPointerLeave: () => setHover(false),
      onFocus: () => setFocusWithin(true),
      onBlur: (event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocusWithin(false);
      },
    },
  };
}
