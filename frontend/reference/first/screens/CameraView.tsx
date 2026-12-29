/**
 * Find the perfect view (owner revision P3-OE6): an optional camera
 * positioning workspace, opened from Camera Completion after a confirmed
 * setup. It is not a wizard step and never blocks onboarding: "Do this
 * later" is always there, "I'm happy with the view" once a preview showed.
 *
 * REFERENCE BEHAVIOUR. The preview is simulated: the fixture hub grants a
 * lease (hub.openLive) and the stage shows a drawn, labelled fixture frame.
 * No node is contacted, no stream or network request is opened, nothing
 * is captured. Production (A6) reuses the qualified Camera Live View
 * (`GET /api/nodes/{id}/camera/live` availability, the multipart relay,
 * one viewer per node, release on every exit); see the OE6 decision record.
 *
 * Kept from the Camera Runtime Contract (§13, §17b, §17c):
 *  - the preview never starts by itself; it takes the camera while open;
 *  - only a camera whose runtime is `ready` can offer it, checked in the
 *    production order (hub, node reachability, camera state);
 *  - busy is calm and distinct; every live failure offers a retry, and a
 *    retry is a new attempt;
 *  - the lease is released on stop, on leaving (back, actions, navigation,
 *    unmount), when the page is hidden and when the camera stops being ready.
 *
 * A preview is not a snapshot: it creates no snapshot, event, reward,
 * assessment change or configuration submission, and its failure does not
 * touch the confirmed setup. The session state machine is the production
 * reducer (src/features/nodes/cameraPresentation.ts), reused.
 */
import { useEffect, useReducer, useState } from "react";
import { Camera, CameraOff, ChevronLeft, LoaderCircle, Move, Play, RotateCcw, Square, Users } from "lucide-react";
import { Button } from "../../../src/design-system";
import { IDLE_LIVE_SESSION, liveFailureMessage, liveSessionReducer } from "../../../src/features/nodes/cameraPresentation";
import type { Location } from "../../daily/router";
import { FIXTURE_PREVIEW_FRAME } from "../fixtures/camera";
import { hub, readOperationIn, type HubState } from "../hub";
import { applyView } from "../model/apply";
import { cameraNow, type CameraNow } from "../model/camera";
import { NEXT_EVENT } from "../params";
import { PACE_MS } from "../session";
import { Title } from "./common";
import { go } from "../nav";

/** Why the preview cannot be offered now, in grower language (production copy where it exists). */
function unavailableCopy(now: CameraNow): { title: string; body: string } | null {
  switch (now.kind) {
    case "ready": return null;
    case "failed": return { title: now.headline, body: [now.explanation, now.next_step].filter(Boolean).join(" ") };
    case "offline": return { title: "Your node isn't reachable right now", body: "The preview can open once your hub hears from it again. Check that it has power and Wi-Fi." };
    case "hub_unavailable": return { title: "Your hub isn't reachable right now", body: "The preview can open once your hub is back." };
    case "unknown": return { title: "Your camera hasn't reported yet", body: "The preview can open once your node reports that its camera started." };
    case "not_supported": return { title: "This node reports no camera", body: "Check that the node is set to the right board." };
  }
}

export function CameraViewScreen({ state, location, pace, onHandoff }: { state: HubState; location: Location; pace: "auto" | "step"; onHandoff: (nodeId: string) => void }) {
  const op = location.params.op;
  const operation = op ? state.operations[op] : undefined;
  const nodeId = operation?.attempt.nodeId ?? null;
  const node = nodeId ? state.installation.nodes[nodeId] : undefined;
  const garden = state.installation.gardens.find((g) => g.id === node?.gardenId);
  const read = op ? readOperationIn(state, op) : null;
  const confirmed = !!operation && applyView({ attempt: operation.attempt, read }).kind === "succeeded" && !!node?.applied?.camera;
  // A confirmed setup stays confirmed while the hub is briefly unreachable: the hub's record doesn't revert.
  const [qualified, setQualified] = useState(confirmed);
  if (confirmed && !qualified) setQualified(true);

  const now = cameraNow(state, nodeId);
  const blocked = unavailableCopy(now);
  const [session, dispatch] = useReducer(liveSessionReducer, IDLE_LIVE_SESSION);
  const [category, setCategory] = useState<string | null>(null);
  const [seen, setSeen] = useState(false);
  const live = session.kind === "live";
  if (live && !seen) setSeen(true);

  // Starting: the hub answers on its own pace (a timer, or the next step).
  const startingAttempt = session.kind === "starting" ? session.attempt : null;
  useEffect(() => {
    if (startingAttempt === null || !nodeId) return;
    const answer = () => {
      const a = hub.openLive(nodeId, startingAttempt);
      if (a.ok) dispatch({ type: "connected" });
      else if (a.category === "stream_in_use") dispatch({ type: "busy" });
      else { setCategory(a.category); dispatch({ type: "failed", category: a.category }); }
    };
    const t = pace === "auto" ? setTimeout(answer, PACE_MS) : undefined;
    window.addEventListener(NEXT_EVENT, answer, { once: true });
    return () => { if (t) clearTimeout(t); window.removeEventListener(NEXT_EVENT, answer); };
  }, [startingAttempt, nodeId, pace]);

  // The camera left `ready` (or the hub went away) under an open preview: back to idle, its state explains why.
  if (now.kind !== "ready" && session.kind !== "idle") dispatch({ type: "camera_lost" });
  // Release the lease whenever the preview is not showing, and on leaving.
  useEffect(() => { if (!live && nodeId) hub.closeLive(nodeId); }, [live, nodeId]);
  useEffect(() => () => { if (nodeId) hub.closeLive(nodeId); }, [nodeId]);
  useEffect(() => {
    const hidden = () => { if (document.visibilityState === "hidden") dispatch({ type: "stop" }); };
    document.addEventListener("visibilitychange", hidden);
    return () => document.removeEventListener("visibilitychange", hidden);
  }, []);

  if (!qualified || !node || !nodeId) {
    return (
      <div className="ref-workspace ref-wizard ref-view" data-view="not_available">
        <Title lead="The camera preview opens after a confirmed camera setup.">Find the perfect view.</Title>
        <a className="ref-link" href={op ? `#/setup/apply?op=${op}` : "#/"}>{op ? "See the setup" : "See your gardens"}</a>
      </div>
    );
  }

  const leave = () => {
    dispatch({ type: "stop" });
    hub.closeLive(nodeId);
    onHandoff(nodeId);
    go(garden ? `#/gardens/${garden.id}` : "#/");
  };
  const failure = session.kind === "failed" ? (category === "hub_unavailable" ? "Your hub isn't reachable right now." : liveFailureMessage(category)) : null;
  const status = session.kind === "starting" ? "Opening the preview…"
    : live ? "Showing a simulated preview. It isn't saved."
      : session.kind === "busy" ? liveFailureMessage("stream_in_use")
        : failure ?? (seen ? "Preview stopped." : "");

  return (
    <div className="ref-workspace ref-wizard ref-view" data-view={session.kind} data-camera={now.kind}>
      <a className="ref-backlink ref-view__back" href={`#/setup/apply?op=${op}`}><ChevronLeft aria-hidden="true" /> Back</a>
      <Title lead="Position your camera so you can watch your plants grow.">Find the perfect view.</Title>

      <div className="ref-view__stage" data-session={session.kind}>
        {live && (
          <figure className="ref-view__frame">
            <img src={FIXTURE_PREVIEW_FRAME} alt={`Simulated preview frame (reference fixture), not a live image from ${node.name}`} />
            <figcaption className="ref-view__tag">Simulated preview · reference</figcaption>
          </figure>
        )}
        {session.kind === "starting" && (
          <div className="ref-view__state"><LoaderCircle aria-hidden="true" className="ref-view__spin" /><strong>Opening the preview…</strong></div>
        )}
        {session.kind === "busy" && (
          <div className="ref-view__state">
            <Users aria-hidden="true" />
            <strong>{liveFailureMessage("stream_in_use")}</strong>
            <span>Only one person can watch this camera at a time. Close it there, then try again.</span>
            <Button variant="secondary" onClick={() => dispatch({ type: "start" })}><RotateCcw aria-hidden="true" /> Try again</Button>
          </div>
        )}
        {session.kind === "failed" && (
          <div className="ref-view__state">
            <CameraOff aria-hidden="true" />
            <strong>{failure}</strong>
            <span>Your setup is fine; only the preview didn't open.</span>
            <Button variant="secondary" onClick={() => dispatch({ type: "start" })}><RotateCcw aria-hidden="true" /> Try again</Button>
          </div>
        )}
        {session.kind === "idle" && (blocked ? (
          <div className="ref-view__state" data-blocked={now.kind}>
            <CameraOff aria-hidden="true" />
            <strong>{blocked.title}</strong>
            <span>{blocked.body}</span>
          </div>
        ) : (
          <div className="ref-view__state">
            <Camera aria-hidden="true" />
            <Button variant="secondary" onClick={() => { setCategory(null); dispatch({ type: "start" }); }}><Play aria-hidden="true" /> Start preview</Button>
            <span>Starts only when you ask, and uses the camera while it's open.</span>
          </div>
        ))}
      </div>
      {live && <Button variant="ghost" onClick={() => dispatch({ type: "stop" })}><Square aria-hidden="true" /> Stop preview</Button>}
      <p className="ngds-sr-only" role="status" aria-live="polite" data-preview-status>{status}</p>

      <div className="ref-view__tip">
        <Move aria-hidden="true" />
        <div>
          <strong>Adjust your camera</strong>
          <span>Move the camera until your plants are clearly visible.</span>
        </div>
      </div>

      <div className="ref-view__actions">
        {seen && <Button variant="primary" block onClick={leave}>I'm happy with the view</Button>}
        <Button variant="secondary" block onClick={leave}>Do this later</Button>
      </div>
      <p className="ngds-helper ref-view__note">The preview isn't saved to your snapshot history.</p>
      <p className="ngds-helper ref-view__note" data-reference-note>Reference: the preview is simulated with a drawn fixture frame. No stream is opened and nothing is sent to your node.</p>
    </div>
  );
}
