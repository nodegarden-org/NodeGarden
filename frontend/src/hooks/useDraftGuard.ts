import { useEffect, useLayoutEffect, useRef } from "react";
import { useBlocker } from "react-router-dom";

// React Router has one blocker per router. Editors only register their lifetime.
// A modal editor can present its own discard confirmation above an inline edit.
type Leave = (proceed: () => void, stay: () => void) => void;
const editors = new Map<symbol, Leave | undefined>();

export function useDraftGuard(dirty: boolean, leave?: Leave) {
  useLayoutEffect(() => {
    if (!dirty) return;
    const editor = Symbol();
    editors.set(editor, leave);
    return () => { editors.delete(editor); };
  }, [dirty, leave]);
}

const modal = () => [...editors.values()].find(handler => handler !== undefined);
const discard = () => window.confirm("Leave this page and discard unsaved changes?");

export function useDraftProtection() {
  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    if (!editors.size) return false;
    const different = currentLocation.pathname !== nextLocation.pathname ||
      currentLocation.search !== nextLocation.search;
    const newVisit = currentLocation.key !== nextLocation.key;
    if (modal()) return different || newVisit;
    // The Workshop also remounts on a fresh visit to the same route.
    return (different || (currentLocation.pathname === "/nodes" && newVisit)) && !discard();
  });
  const last = useRef<typeof blocker | null>(null);
  useEffect(() => {
    if (blocker.state !== "blocked" || last.current === blocker) return;
    last.current = blocker;
    const leave = modal();
    if (!leave) return blocker.reset();
    leave(() => {
      if (editors.size > 1 && !discard()) blocker.reset();
      else blocker.proceed();
    }, blocker.reset);
  }, [blocker]);

  useEffect(() => {
    function beforeUnload(event: BeforeUnloadEvent) {
      if (!editors.size) return;
      event.preventDefault();
      event.returnValue = true;
    }
    window.addEventListener("beforeunload", beforeUnload);
    return () => window.removeEventListener("beforeunload", beforeUnload);
  }, []);
}
