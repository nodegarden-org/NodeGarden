import { useId, useLayoutEffect, useRef, useState, type FocusEvent } from "react";
import { createPortal } from "react-dom";
import { Button } from "../../src/design-system";
import { guardHashLeave } from "../daily/router";
import "./draftGuard.css";

/** Inline forms keep their own DOM and state while the hash router waits.
 * Only the last control is remembered, never its value. */
export function useDraftGuard(dirty: boolean, reveal?: () => void) {
  const field = useRef<HTMLElement | null>(null);
  const finished = useRef(false);
  const [proceed, setProceed] = useState<() => void>();
  useLayoutEffect(() => {
    if (!dirty) return;
    finished.current = false;
    return guardHashLeave(resume => {
      if (finished.current) return false;
      setProceed(current => current ?? resume);
      return true;
    }, { retainPath: true });
  }, [dirty]);

  function remember(event: FocusEvent) {
    if (event.target instanceof HTMLElement && event.target.matches("input, select, [role=switch]")) {
      field.current = event.target;
    }
  }
  function finish() { finished.current = true; }
  function keep() {
    setProceed(undefined);
    if (field.current?.closest("[hidden]")) reveal?.();
    requestAnimationFrame(() => {
      field.current?.focus({ preventScroll: true });
      field.current?.scrollIntoView({ block: "center" });
    });
  }
  function discard() {
    finish();
    setProceed(undefined);
    proceed?.();
  }
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useLayoutEffect(() => {
    if (!proceed) return;
    const panel = dialog.current!;
    panel.showModal();
    return () => panel.close();
  }, [proceed]);

  // The editor may still own a draft inside an inactive tab panel.
  const decision = proceed && createPortal(
    <dialog className="ng-modal ref-draft-decision" ref={dialog} aria-labelledby={heading}
      onCancel={event => { event.preventDefault(); keep(); }}>
      <header className="ng-modal-head"><h2 id={heading}>Discard unsaved changes?</h2></header>
      <footer className="ng-modal-foot">
        <Button onClick={keep}>Keep editing</Button>
        <Button variant="destructive" onClick={discard}>Discard</Button>
      </footer>
    </dialog>,
    document.querySelector(".ngds-shell")!,
  );
  return { remember, finish, decision };
}
