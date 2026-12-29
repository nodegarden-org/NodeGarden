import { useLayoutEffect, useRef } from "react";
import { useLocation, useNavigationType } from "react-router-dom";
import { entryId, recall, remember } from "../../hooks/useEntryState";

type Position = { page: number; board: number; focus?: string; top?: number };
const area = ".ngds-spatial__board, .app-content";

function selector(element: HTMLElement) {
  if (element.id) return "#" + CSS.escape(element.id);
  for (const key of ["data-return-id", "data-open-id", "href", "aria-label"]) {
    const value = element.getAttribute(key);
    if (value) return "[" + key + "=" + CSS.escape(value) + "]";
  }
}

// Fleet and Gardens can arrive in either order. Restore the chosen link's
// place, even if the number of cards above it changed while viewing a detail.
function restoreLink(target: HTMLElement, top: number) {
  const delta = target.getBoundingClientRect().top - top;
  if (Math.abs(delta) >= 1) window.scrollBy(0, delta);
  const box = target.getBoundingClientRect();
  const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
  if (!target.contains(hit)) target.scrollIntoView({ block: "center" });
}

// Track both native page scrolling and the wide independent information board.
export function usePageReturn() {
  const { key, pathname, search, state } = useLocation();
  const navigation = useNavigationType();
  const lastPage = useRef<string | null>(null);
  useLayoutEffect(() => {
    const main = document.getElementById("ngds-main")!;
    const id = entryId({ pathname, key });
    const page = pathname + ":" + (pathname === "/journal" ? key : new URLSearchParams(search).get("tab") ?? "");
    const changed = (navigation === "PUSH" && state?.fromAttention === true)
      || (lastPage.current === null ? navigation === "PUSH" : lastPage.current !== page);
    lastPage.current = page;
    const saved = navigation === "POP" ? recall<Position | null>(id, null) : null;
    const board = () => main.querySelector<HTMLElement>(area);
    const position: Position = saved ? { ...saved } : { page: 0, board: 0 };
    const record = (target?: HTMLElement) => {
      if (target && main.contains(target)) {
        position.focus = selector(target);
        position.top = target.hasAttribute("data-return-id") ? target.getBoundingClientRect().top : undefined;
      }
      position.page = window.scrollY;
      position.board = board()?.scrollTop ?? 0;
      remember(id, position);
    };
    const focus = (e: Event) => {
      const el = e.target instanceof Element ? e.target.closest<HTMLElement>("button, a, input, select, textarea, [tabindex]") : null;
      if (el) record(el);
    };
    const scroll = (e: Event) => {
      if (e.target === document || e.target === board()) record();
    };
    function restore() {
      const panel = board();
      const target = saved?.focus
        ? main.querySelector<HTMLElement>(saved.focus + ':not([aria-hidden="true"])') : null;
      if (saved?.top !== undefined) {
        if (target) {
          target.focus({ preventScroll: true });
          restoreLink(target, saved.top);
        }
        // Keep the link in place until both reads settle or the user acts.
        if (!main.querySelector('[aria-busy="true"]')) observer.disconnect();
        return;
      }
      if (saved && ((!target && saved.focus) || (!panel && saved.board))) return;
      if (saved || changed) {
        if (panel) panel.scrollTop = saved?.board ?? 0;
        window.scrollTo(0, saved?.page ?? 0);
        // The measurement board owns its own focus and within-tab transitions.
        const heading = document.getElementById("page-title");
        if (!target && changed && !heading && !main.querySelector(".page") && !saved) return;
        const inTabs = main.contains(document.activeElement) && document.activeElement?.getAttribute("role") === "tab";
        const enter = changed && !inTabs && !new URLSearchParams(search).has("focus");
        // On Back, let the browser reveal a saved control in the independently
        // scrolling detail column. Keep the restored board and mobile page still.
        const column = target?.closest(".ngds-spatial[data-mode=detail] .ngds-spatial__anchor");
        const reveal = column && column.scrollHeight > column.clientHeight;
        (target ?? (enter ? heading ?? main : null))?.focus({ preventScroll: !reveal });
      }
      observer.disconnect();
    }
    const observer = new MutationObserver(restore);
    const anchored = saved?.top !== undefined;
    observer.observe(main, {
      childList: true, subtree: true,
      ...(anchored && { attributeFilter: ["aria-busy"] }),
    });
    restore();
    const stop = () => observer.disconnect();
    const limit = anchored ? undefined : window.setTimeout(stop, 5000);
    window.addEventListener("pointerdown", stop, true);
    window.addEventListener("keydown", stop, true);
    if (anchored) window.addEventListener("wheel", stop, true);
    window.addEventListener("scroll", scroll, true);
    main.addEventListener("focusin", focus);
    main.addEventListener("click", focus, true);
    return () => {
      observer.disconnect();
      clearTimeout(limit);
      window.removeEventListener("pointerdown", stop, true);
      window.removeEventListener("keydown", stop, true);
      window.removeEventListener("wheel", stop, true);
      window.removeEventListener("scroll", scroll, true);
      main.removeEventListener("focusin", focus);
      main.removeEventListener("click", focus, true);
    };
  }, [key, pathname, search, navigation, state]);
}
