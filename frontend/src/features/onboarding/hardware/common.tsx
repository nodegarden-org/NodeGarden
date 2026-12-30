import "../../../design-system/product/setup.css";
import { useContext, useLayoutEffect, useRef, type ReactNode } from "react";
import { CircleCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { SetupStepsContext, useSteps, type Step, type SetupStep } from "./context";

export const PAGE_TITLE_ID = "page-title";

/*
 * Input modality for page-entry focus (owner revision P3-OE1). A page
 * heading receives focus on entry for keyboard and screen-reader users;
 * its ring is meaningful only after keyboard use. Opened by touch or
 * pointer (or with no input yet, e.g. a link from another app), the
 * heading takes focus without a ring. Keyboard indication is unchanged.
 */
let keyboardUsed = false;
if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("keydown", (e) => { if (!e.metaKey && !e.ctrlKey && !e.altKey) keyboardUsed = true; }, true);
  window.addEventListener("pointerdown", () => { keyboardUsed = false; }, true);
}

/** The page heading; receives focus when the workspace opens (keyboard and screen readers). */
export function Title({ children, lead }: { children: ReactNode; lead?: ReactNode }) {
  const ref = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => {
    if (ref.current) {
      ref.current.dataset.focusRing = keyboardUsed ? "keyboard" : "none";
      ref.current.focus({ preventScroll: true });
    }
    window.scrollTo({ top: 0 });
  }, []);
  return (
    <div className="sw-title">
      <h1 id={PAGE_TITLE_ID} ref={ref} tabIndex={-1} className="sw-title__h">{children}</h1>
      {lead && <p className="sw-title__lead">{lead}</p>}
    </div>
  );
}

const setupNames = {
  discover: "Find your node", identify: "Meet your node", measure: "What to measure",
  wiring: "Wiring", camera: "Camera", review: "Review",
};
const names = {measure:"Measurements",wiring:"Wiring",review:"Review",apply:"Apply"};
const order = ["measure","wiring","review","apply"] as const;
export function Steps({current, cameraPath}: {
  current: Step | SetupStep | "discover";
  /** Identify can show the board's path before the user confirms it. */
  cameraPath?: boolean;
}) {
  const setup = useContext(SetupStepsContext);
  const go = useSteps();
  const path = (cameraPath ?? setup?.camera)
    ? ["discover", "identify", "camera", "review"] as const
    : ["discover", "identify", "measure", "wiring", "review"] as const;
  // Keep the Workshop's progress layout. Completed setup steps use router
  // links so keyboard navigation does not reload and discard the live draft.
  const steps = setup || current === "discover"
    ? path.map(id => ({id, label:setupNames[id], href:setup?.href(id), action:undefined}))
    : order.map(id => ({id, label:names[id], href:undefined, action:go && (() => go(id))}));
  const at = steps.findIndex(step => step.id === current);
  if (at < 0) return null;
  const previous = steps[at - 1];
  return <nav className="ngds-steps" aria-label="Setup steps">
    <p className="ngds-steps__compact ngds-helper">
      <span>Step {at+1} of {steps.length} · <strong>{steps[at].label}</strong></span>
      {previous?.href && <Link className="ngds-steps__back" to={previous.href}>
        Back<span className="ngds-sr-only"> to {previous.label}</span>
      </Link>}
    </p>
    <ol className="ngds-steps__list">{steps.map(({id,label,href,action},i)=><li key={id} className="ngds-steps__item" data-state={i<at?"done":i===at?"current":"upcoming"}>
      {i<at && href ? <Link to={href}><CircleCheck aria-hidden="true" />{label}</Link>
      : i<at && action ? <button type="button" className="sw-link" onClick={action}><CircleCheck aria-hidden="true" />{label}</button>
      : <span aria-current={i===at?"step":undefined}>{label}</span>}
    </li>)}</ol>
  </nav>;
}
