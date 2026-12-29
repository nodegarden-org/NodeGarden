/** Visible vertical space for keyboard focus and one-shot arrivals. The
 * desktop dock sits beside the content, only the mobile dock spans it. */
export function shellBounds(element: HTMLElement) {
  const shell = element.closest(".ngds-shell");
  const dock = shell?.querySelector(".ngds-dock")?.getBoundingClientRect();
  const header = shell?.querySelector<HTMLElement>(".ngds-shell__float");
  const sticky = header && getComputedStyle(header).position === "sticky";
  const view = window.visualViewport;
  const top = view?.offsetTop ?? 0;
  const bottom = top + (view?.height ?? window.innerHeight);
  return {
    top: top + (sticky ? header.offsetHeight : 0) + 8,
    bottom: dock && dock.width > dock.height ? Math.min(bottom, dock.top) - 8 : bottom - 8,
  };
}

/** A touch can keep :active through the click and even the next paint.
 * Wait for its release before positioning this arrival once. New input
 * takes precedence, including scrolling before the first frame. */
export function revealAction(action: HTMLElement, context: HTMLElement, focus = context) {
  const href = window.location.href;
  const pending = new AbortController();
  let frame = requestAnimationFrame(reveal);
  let loading: MutationObserver | undefined;
  function cancel() {
    cancelAnimationFrame(frame);
    loading?.disconnect();
    pending.abort();
  }
  function reveal() {
    if (window.location.href !== href || document.activeElement !== focus ||
        !action.isConnected || !context.isConnected) return cancel();
    // A production chart can arrive after the first paint. Wait for its
    // layout before revealing the picker, unless the user has moved on.
    if (action !== focus && context.getAttribute("aria-busy") === "true") {
      loading = new MutationObserver(() => {
        loading?.disconnect();
        frame = requestAnimationFrame(reveal);
      });
      loading.observe(context, { attributes: true, attributeFilter: ["aria-busy"] });
      return;
    }
    if (action.closest(".ngds-shell, [data-ngds]")?.querySelector(":active")) {
      frame = requestAnimationFrame(reveal);
      return;
    }
    cancel();
    positionAction(action, context);
  }
  for (const event of ["pointerdown", "touchmove", "wheel", "keydown", "pagehide"]) {
    window.addEventListener(event, cancel, { capture: true, passive: true, signal: pending.signal });
  }
  return cancel;
}

/** Keep the requested content and the action together if they fit.
 * Otherwise show the end of the content and the complete action.
 * Walk from the innermost scrolling board out, without smooth scrolling
 * or a persistent observer that could reverse a subsequent gesture. */
function positionAction(action: HTMLElement, context: HTMLElement) {
  const adjust = (top: number, bottom: number) => {
    const end = action.getBoundingClientRect();
    const start = context.getBoundingClientRect().top;
    const height = bottom - top;
    if (height <= 0) return 0;
    const first = end.bottom - start <= height ? start : end.top;
    if (end.bottom > bottom) return Math.ceil(end.bottom - bottom);
    if (first < top) return Math.floor(first - top);
    return 0;
  };
  for (let el = action.parentElement; el && el !== document.body; el = el.parentElement) {
    if (el.scrollHeight <= el.clientHeight || !/^(auto|scroll)$/.test(getComputedStyle(el).overflowY)) continue;
    const r = el.getBoundingClientRect();
    el.scrollTop += adjust(r.top + 8, r.bottom - 8);
  }
  const { top, bottom } = shellBounds(action);
  const by = adjust(top, bottom);
  if (by) window.scrollBy({ top: by, behavior: "instant" });
}
