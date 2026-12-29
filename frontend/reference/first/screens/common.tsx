import { useLayoutEffect, useRef, type ReactNode } from "react";
import { VisualAnchor, WizardSteps, type AnchorOperation } from "../../../src/design-system";
import { stepsFor } from "../model/steps";
import type { SetupStep } from "../../daily/router";
import { boardOf, cameraOnlyConfirmed } from "../model/guard";
import type { HubState } from "../hub";
import type { Draft } from "../session";

export const PAGE_TITLE_ID = "page-title";

/*
 * Input modality for page-entry focus (owner revision P3-OE1). A page
 * heading receives focus on entry for keyboard and screen-reader users;
 * its ring is meaningful only after keyboard use. Opened by touch or
 * pointer (or with no input yet, e.g. a link from another app), the
 * heading takes focus without a ring. Keyboard indication is unchanged.
 */
let keyboardUsed = false;
if (typeof window !== "undefined") {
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
    <div className="ref-title">
      <h1 id={PAGE_TITLE_ID} ref={ref} tabIndex={-1} className="ref-title__h">{children}</h1>
      {lead && <p className="ref-title__lead">{lead}</p>}
    </div>
  );
}

/**
 * The setup progress. With the hub state it also knows a confirmed
 * camera-only board (P3-OE6): its journey has four steps from Meet on.
 */
export function Steps({ draft, current, state }: { draft: Draft; current: SetupStep; state?: HubState }) {
  return <WizardSteps steps={stepsFor(draft, current, draft.intent === "camera" || (!!state && cameraOnlyConfirmed(draft, state)))} />;
}

/** The node's Visual Anchor during setup: identity first, no assessment yet. */
export function SetupAnchor({ draft, state, operation, description }: { draft: Draft; state: HubState; operation?: AnchorOperation; description?: string }) {
  const board = boardOf(draft, state);
  const art = board.profile?.camera ? "node_camera" : board.profile ? "node" : "node_generic";
  return (
    <VisualAnchor
      name={draft.name.trim() || "Your new node"}
      art={art}
      assessment={{ state: "not_assessed", reason: "Not set up yet" }}
      showAssessment={false}
      size="hero"
      operation={operation}
      description={description ?? (draft.nodeId ? `Node ID ${draft.nodeId}` : undefined)}
    />
  );
}

