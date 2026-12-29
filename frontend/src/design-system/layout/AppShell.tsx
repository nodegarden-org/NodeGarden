import { shellBounds } from "./clearance";
import { forwardRef, useCallback, useEffect, useId, useRef, useState, type FocusEvent, type HTMLAttributes, type PointerEvent as ReactPointerEvent, type ReactNode, type Ref } from "react";
import { Bell, CloudOff, FlaskConical, Moon, Sun, Wifi } from "lucide-react";
import type { DsTheme } from "../foundations";
import type { AttentionSummary, HubConnectivity } from "../product/types";
import { Brand } from "./Brand";
import "./layout.css";

/**
 * A dock destination (UX N01–N02, DS-L01). With `href` it is a real link.
 * Without one it is a destination that this build does not provide: it
 * stays visible and keyboard-discoverable, says so, and does nothing —
 * never a link to an empty placeholder page.
 */
export type DockItem = {
  id: string;
  label: string;
  icon: ReactNode;
  href?: string;
  /** This route is the destination itself. */
  current?: boolean;
  /** The current object lives under this destination (e.g. a Garden under Home). */
  section?: boolean;
  /** Why the destination is unavailable, e.g. "Arrives with P4". */
  unavailableNote?: string;
  /** Visual divider before this item (Settings). */
  dividerBefore?: boolean;
};

/** Downward travel required again after each reversal. */
const HEADER_HIDE_PX = 48;

/**
 * Mobile floating Utility Capsule (P2 owner polish; floating-capsule
 * experiment, PROVISIONAL). Below the 850 px candidate threshold the brand
 * stays in normal flow and scrolls away with the page; only the capsule
 * (with the disclosures it owns) floats at the top right. It fades away
 * after meaningful downward scrolling and returns on any upward scrolling.
 * It stays at the top of the page, while a disclosure it owns is open (the
 * Attention Panel, hub details: any `aria-expanded="true"` inside the
 * header) and while keyboard focus is in it. Only opacity and a short
 * transform change, so nothing reflows; scrolling stays native (passive
 * listener, one update per frame).
 */
function useAutoHideHeader() {
  const headerRef = useRef<HTMLElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const dockRef = useRef<HTMLElement>(null);
  const [hidden, setHidden] = useState(false);
  useEffect(() => {
    const narrow = window.matchMedia?.("(max-width: 849.98px)");
    let last = Math.max(0, window.scrollY);
    let travel = 0;
    let frame = 0;
    const update = () => {
      frame = 0;
      const header = headerRef.current;
      if (!header) return;
      // Ignore elastic overscroll at either end of the document.
      const doc = document.documentElement;
      const y = Math.max(0, Math.min(window.scrollY, doc.scrollHeight - doc.clientHeight));
      const delta = y - last;
      last = y;
      // Document position of the row (the floating layer makes the shell
      // frame the offset parent, so offsetTop would miss the band above).
      const start = (sentinelRef.current?.getBoundingClientRect().top ?? 0) + window.scrollY;
      const top = start + header.offsetHeight;
      if (narrow?.matches && dockRef.current) {
        // The reference band can still be above the row. The floating
        // layer starts at the row and sticks at the top of the viewport.
        const bottom = Math.max(0, start - y) + header.offsetHeight;
        const room = Math.max(0, dockRef.current.getBoundingClientRect().top - bottom);
        header.style.setProperty("--disclosure-room", `${room}px`);
      }
      const pinned = !narrow?.matches || y <= top || !!header.querySelector(":focus-visible")
        || !!header.querySelector('[aria-expanded="true"], [data-local-mode]');
      if (pinned || delta < 0) {
        travel = 0;
        setHidden(false);
      } else if (delta > 0) {
        travel += Math.min(delta, y - top);
        if (travel >= HEADER_HIDE_PX) setHidden(true);
      }
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    const observer = new ResizeObserver(schedule);
    const shell = headerRef.current?.parentElement;
    if (shell) observer.observe(shell);
    window.addEventListener("resize", schedule);
    window.addEventListener("scroll", schedule, { passive: true });
    schedule();
    narrow?.addEventListener?.("change", schedule);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", schedule);
      window.removeEventListener("scroll", schedule);
      narrow?.removeEventListener?.("change", schedule);
      if (frame) cancelAnimationFrame(frame);
    };
  }, []);
  const reveal = useCallback(() => setHidden(false), []);
  return { headerRef, sentinelRef, dockRef, hidden, reveal };
}

/** How long a dock label stays after a touch, before it fades (P4.1-OE1 §6). */
export const DOCK_LABEL_SHOW_MS = 1800;
/** The fade itself runs on --motion-base (≈250 ms; 0 ms with reduced motion); the label is removed after it. */
export const DOCK_LABEL_FADE_MS = 250;

/**
 * Touch shows a dock destination's label briefly, then fades it (owner
 * revision P4.1-OE1): one label and one timer at a time, so rapid taps
 * never leave an old label or timer behind. Mouse hover and keyboard
 * focus keep their own label behaviour in CSS.
 */
function useDockLabelFlash() {
  const [flash, setFlash] = useState<{ id: string; phase: "shown" | "fading" } | null>(null);
  const timers = useRef<number[]>([]);
  const clear = () => { timers.current.forEach((t) => window.clearTimeout(t)); timers.current = []; };
  useEffect(() => clear, []);
  const onPointerUp = (id: string, event: ReactPointerEvent) => {
    if (event.pointerType === "mouse") return;
    clear();
    setFlash({ id, phase: "shown" });
    timers.current = [
      window.setTimeout(() => setFlash({ id, phase: "fading" }), DOCK_LABEL_SHOW_MS),
      window.setTimeout(() => { setFlash(null); timers.current = []; }, DOCK_LABEL_SHOW_MS + DOCK_LABEL_FADE_MS),
    ];
  };
  const labelState = (id: string) => (flash?.id === id ? flash.phase : undefined);
  return { onPointerUp, labelState };
}

/**
 * Open AppShell (UX N02, DS-L01). Brand top-left links Home; the Utility
 * Capsule floats top-right; the dock floats vertically centred on the left
 * on wide screens and becomes a bottom dock with the same four direct
 * destinations on narrow screens (mobile overflow is OPEN, O02). No heavy
 * top bar, no blur, no entrance animation on route changes. On narrow
 * screens the brand scrolls with the page and only the capsule floats,
 * hiding while scrolling down (useAutoHideHeader).
 */
export function AppShell({
  brandHref,
  dock,
  utility,
  overlay,
  banner,
  children,
}: {
  brandHref: string;
  dock: readonly DockItem[];
  utility: ReactNode;
  /** Floating layer such as the Attention Panel; never reflows the page. */
  overlay?: ReactNode;
  /** Optional non-product band above the shell (reference tooling). */
  banner?: ReactNode;
  children: ReactNode;
}) {
  const { headerRef, sentinelRef, dockRef, hidden: headerHidden, reveal: revealHeader } = useAutoHideHeader();
  const dockLabel = useDockLabelFlash();

  // Keep keyboard focus clear of the floating capsule row and the bottom dock.
  // scroll-margin covers elements that are scrolled into view; a target that
  // is already partly visible is nudged clear here.
  // A press is not keyboard focus: scrolling while a pointer is down would
  // move the control away before it is released and lose the click
  // (P4.1-OE1 dock clearance). Keyboard and programmatic focus still move clear.
  const pointerDown = useRef(false);
  function keepFocusClear(event: FocusEvent<HTMLElement>) {
    if (pointerDown.current) return;
    const { top, bottom } = shellBounds(event.target);
    const target = event.target.getBoundingClientRect();
    if (target.height > window.innerHeight / 2) return; // whole regions such as tab panels
    const overlap = target.bottom - bottom;
    if (target.top < top && event.target.matches(":focus-visible")) {
      window.scrollBy({ top: target.top - top });
    } else if (overlap > 0) {
      window.scrollBy({ top: overlap });
    }
  }

  return (
    <div className="ngds-shell">
      {/* The fragment stays as a no-script fallback; with script the link
          moves focus itself, so a hash router never sees "#ngds-main". */}
      <a
        className="ngds-skip"
        href="#ngds-main"
        onClick={(event) => {
          const main = document.getElementById("ngds-main");
          if (!main) return;
          event.preventDefault();
          main.focus({ preventScroll: true });
          main.scrollIntoView({ block: "start" });
        }}
      >
        Skip to content
      </a>
      {banner}
      {/* Frame, track and float are layout-only (display: contents on wide
          screens). On narrow screens the track spans the page from the top
          row down, so the float can stick while the brand scrolls away; the
          capsule stays inside the header landmark. */}
      <div className="ngds-shell__frame">
        <div ref={sentinelRef} aria-hidden="true" />
        <header ref={headerRef} className="ngds-shell__header" data-hidden={headerHidden || undefined} onFocus={revealHeader}>
          <a className="ngds-brand" href={brandHref} aria-label="NodeGarden Home">
            <Brand />
          </a>
          <div className="ngds-shell__track">
            <div className="ngds-shell__float">
              {utility}
              {overlay}
            </div>
          </div>
        </header>
        <nav className="ngds-dock" aria-label="Main" ref={dockRef}>
          <ul className="ngds-dock__list">
            {dock.map((item) => (
              <li key={item.id} className="ngds-dock__item" data-divider={item.dividerBefore || undefined}>
                {item.href ? (
                  <a
                    className="ngds-dock__button"
                    href={item.href}
                    aria-current={item.current ? "page" : undefined}
                    data-section={item.section || undefined}
                    data-label={dockLabel.labelState(item.id)}
                    onPointerUp={(event) => dockLabel.onPointerUp(item.id, event)}
                  >
                    {item.icon}
                    <span className="ngds-dock__label">{item.label}</span>
                  </a>
                ) : (
                  <button
                    type="button"
                    className="ngds-dock__button"
                    aria-disabled="true"
                    data-unavailable="true"
                    data-label={dockLabel.labelState(item.id)}
                    onPointerUp={(event) => dockLabel.onPointerUp(item.id, event)}
                  >
                    {item.icon}
                    <span className="ngds-dock__label">
                      {item.label}
                      {item.unavailableNote && <span className="ngds-dock__note"> · {item.unavailableNote}</span>}
                    </span>
                  </button>
                )}
              </li>
            ))}
          </ul>
        </nav>
        <main
          id="ngds-main"
          className="ngds-shell__main"
          tabIndex={-1}
          onFocus={keepFocusClear}
          onPointerDownCapture={() => { pointerDown.current = true; }}
          onPointerUpCapture={() => { window.setTimeout(() => { pointerDown.current = false; }, 0); }}
          onPointerCancelCapture={() => { pointerDown.current = false; }}
        >
          {children}
        </main>
      </div>
    </div>
  );
}

/**
 * Utility Capsule (UX N02): hub connectivity, the attention bell and the
 * theme control, top-right on the brand row at every width. Connectivity
 * is a control: its icon shape and accessible name carry the state, the
 * state text shows where there is room (wide screens), and activating it
 * discloses the details (state, instance, what it means). The bell shows
 * current actionable attention as supplied, not an unread count; its
 * accessible name carries the summary, and the badge differs by shape as
 * well as colour.
 *
 * `mode` (P3, UX W09B.2) is a persistent, discreet context indicator such
 * as Demo mode: always visible while the context lasts, a control that
 * discloses what the context means and its supplied actions (for example
 * Start growing). It never changes hub connectivity or attention.
 */
export type CapsuleMode = {
  /** Short visible label, e.g. "Demo". */
  label: string;
  /** Accessible description, e.g. "Demo mode: illustrative gardens, not your hub". */
  description: string;
  /** Disclosed content: explanation and the supplied actions. */
  content: ReactNode;
};

export const UtilityCapsule = forwardRef(function UtilityCapsule(
  {
    hub,
    hubName,
    attention,
    panelId,
    panelOpen,
    onBell,
    theme,
    onTheme,
    mode,
  }: {
    hub: HubConnectivity | null;
    /** Local instance identity where meaningful, e.g. "nodegarden.local". */
    hubName?: string;
    attention: AttentionSummary;
    panelId: string;
    panelOpen: boolean;
    onBell: () => void;
    theme: DsTheme;
    onTheme: () => void;
    mode?: CapsuleMode;
  },
  bellRef: Ref<HTMLButtonElement>,
) {
  const connected = hub === "connected";
  const [details, setDetails] = useState<false | "hub" | "mode">(false);
  const detailsId = useId();
  const modeId = useId();
  const capsuleRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!details) return;
    const outside = (event: PointerEvent) => {
      if (!capsuleRef.current?.contains(event.target as Node)) setDetails(false);
    };
    const hide = () => setDetails(false);
    document.addEventListener("pointerdown", outside);
    if (hub === null) window.addEventListener("pagehide", hide);
    return () => {
      document.removeEventListener("pointerdown", outside);
      window.removeEventListener("pagehide", hide);
    };
  }, [details, hub]);
  const state = connected ? "Hub connected" : "Hub unavailable";
  return (
    <div
      ref={capsuleRef}
      className="ngds-capsule"
      role="group"
      data-local-mode={hub === null || undefined}
      aria-label={hub === null ? "Demo and global tools" : "Hub and global tools"}
      onBlur={event => {
        if (hub === null && event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setDetails(false);
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape" && details) {
          event.stopPropagation();
          setDetails(false);
          capsuleRef.current?.querySelector<HTMLButtonElement>('[aria-expanded="true"]')?.focus();
        }
      }}
    >
      {mode && (
        <>
          <button
            type="button"
            className="ngds-capsule__mode"
            aria-expanded={details === "mode"}
            aria-controls={modeId}
            aria-label={mode.description}
            onClick={() => setDetails((open) => (open === "mode" ? false : "mode"))}
          >
            <FlaskConical aria-hidden="true" />
            <span aria-hidden="true">{mode.label}</span>
          </button>
          <div id={modeId} className="ngds-capsule__details" role="group" aria-label={mode.description} hidden={details !== "mode"}>
            {mode.content}
          </div>
        </>
      )}
      {hub && <>
      <button
        type="button"
        className="ngds-capsule__hub"
        data-hub={hub}
        aria-expanded={details === "hub"}
        aria-controls={detailsId}
        onClick={() => setDetails((open) => (open === "hub" ? false : "hub"))}
      >
        {connected ? <Wifi aria-hidden="true" /> : <CloudOff aria-hidden="true" />}
        <span className="ngds-capsule__hub-text">
          <span className="ngds-capsule__hub-state">{state}</span>
          {hubName && <span className="ngds-capsule__hub-name"> · {hubName}</span>}
        </span>
      </button>
      <div id={detailsId} className="ngds-capsule__details" role="note" hidden={details !== "hub"}>
        <p className="ngds-capsule__details-state">{state}</p>
        {hubName && <p className="ngds-helper">{hubName}</p>}
        <p className="ngds-helper">
          {connected
            ? "Readings and alerts arrive from this hub."
            : "Current readings and alerts can't be confirmed. Values shown are the last known state."}
        </p>
      </div>
      </>}
      <button
        ref={bellRef}
        type="button"
        className="ngds-capsule__button"
        aria-label={`Attention: ${attention.label}`}
        aria-expanded={panelOpen}
        aria-controls={panelId}
        data-attention={attention.state}
        onClick={() => {
          setDetails(false);
          onBell();
        }}
      >
        <Bell aria-hidden="true" />
        {attention.state !== "none" && <span className="ngds-capsule__badge" data-attention={attention.state} aria-hidden="true" />}
      </button>
      <button
        type="button"
        className="ngds-capsule__button"
        aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"}
        onClick={onTheme}
      >
        {theme === "light" ? <Moon aria-hidden="true" /> : <Sun aria-hidden="true" />}
      </button>
    </div>
  );
});

/**
 * Persistent Visual Anchor + Information Board (UX N03, DS-L02). The
 * anchor slot is keyed by the object: while the key is unchanged (Home →
 * Garden of the same Garden, or tabs of one object) React keeps the same
 * anchor element in place and only the board changes. A different object
 * changes the anchor deliberately.
 */
export function SpatialLayout({
  anchorKey,
  anchor,
  mode,
  boardRef,
  slide,
  children,
  ...rest
}: Omit<HTMLAttributes<HTMLDivElement>, "className" | "children"> & {
  anchorKey: string;
  anchor: ReactNode;
  /** welcome: Home copy column; detail: scrollable Information Board. */
  mode: "welcome" | "detail";
  boardRef?: Ref<HTMLDivElement>;
  /** Showcase change on Home: the new anchor slides in from this side. */
  slide?: "next" | "prev";
  children: ReactNode;
}) {
  return (
    <div {...rest} className="ngds-spatial" data-mode={mode} data-slide={slide}>
      <div className="ngds-spatial__anchor" key={anchorKey} data-anchor-key={anchorKey}>{anchor}</div>
      <div className="ngds-spatial__board" ref={boardRef} data-mode={mode}>{children}</div>
    </div>
  );
}

/** Breadcrumb of the contextual hierarchy (UX N03). */
export function Breadcrumbs({ items }: { items: ReadonlyArray<{ label: string; href?: string }> }) {
  return (
    <nav className="ngds-crumbs" aria-label="Breadcrumb">
      <ol>
        {items.map((item, index) => (
          <li key={`${item.label}-${index}`}>
            {item.href && index < items.length - 1
              ? <a href={item.href}>{item.label}</a>
              : <span aria-current={index === items.length - 1 ? "page" : undefined}>{item.label}</span>}
          </li>
        ))}
      </ol>
    </nav>
  );
}
