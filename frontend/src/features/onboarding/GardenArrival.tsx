import { useCallback, useEffect, useRef, useState } from "react";
import { Camera, ChartLine, X } from "lucide-react";
import type {NodeSnapshot} from "../../api/nodeDetail";
import { useChannelEvent } from "../../providers/useWebSocket";
import { consumeFirst, firstFor, readFirstData, reconcileFirst, type Reward } from "./firstData";
import "./first.css";

const REWARD_NOTIFICATION_MS = 7000;

export function GardenArrival({gardenId}:{gardenId:string}) {
  const [node] = useState(() => firstFor(gardenId));
  return node ? <FirstEvent node={node}/> : null;
}

function FirstEvent({node}:{node:NodeSnapshot}) {
  const [reward,setReward] = useState<Reward|null>(null);
  // Establish the baseline again at handoff. A reading that arrived while
  // the user was still on the completion screen must not be rewarded later.
  const armed = useRef(false);
  useEffect(() => {
    let current = true;
    consumeFirst(node);
    void readFirstData(node).then(state => {
      if (current) armed.current = state.kind === "waiting";
    }).catch(() => { armed.current = false; });
    return () => { current = false; armed.current = false; };
  },[node]);
  const channel = node.camera_configured ? "camera" : "data";
  useChannelEvent(`${channel}:${node.node_id}`, node.camera_configured ? "snapshot_available" : "sensor_reading",
    event => { if (armed.current) void reconcileFirst(node,event).then(r => { if (r) setReward(r); }).catch(() => {}); });
  const dismiss = useCallback(() => setReward(null),[]);
  return <RewardNotification reward={reward} nodeName={node.name} onDismiss={dismiss}/>;
}

function rewardCopy(r:Reward, name:string) {
  if (r.kind === "snapshot") return {title:"Your first snapshot is in.", body:`Received from ${name}. Stored on your hub.`};
  if (r.raw) return {title:"Your first signal is in.", body:`Raw signal from ${name}. Check calibration or scaling on the Node page.`};
  return {title:"Your first reading is in.",body:`Received from ${name}.`};
}

/** Leave transition; matches --motion-fast. Zero under reduced motion (CSS has no transition then). */
const LEAVE_MS = 160;

export function RewardNotification({ reward, nodeName, onDismiss }: { reward: Reward | null; nodeName: string | null; onDismiss: (id: string) => void }) {
  const id = reward ? reward.id : null;
  const copy = reward && nodeName ? rewardCopy(reward, nodeName) : null;
  const [leaving, setLeaving] = useState<string | null>(null);
  const hold = useRef({ focus: false, pointer: false });
  const timer = useRef<{ handle: ReturnType<typeof setTimeout> | null; started: number; left: number; id: string | null }>({ handle: null, started: 0, left: REWARD_NOTIFICATION_MS, id: null });
  const surface = useRef<HTMLElement>(null);

  const dismiss = useCallback(() => {
    if (!id) return;
    const t = timer.current;
    if (t.handle) clearTimeout(t.handle);
    t.handle = null;
    // Focus inside a closing notification returns to the page, not to nothing.
    if (surface.current?.contains(document.activeElement)) document.getElementById("ngds-main")?.focus({ preventScroll: true });
    setLeaving(id);
    setTimeout(() => onDismiss(id), LEAVE_MS);
  }, [id, onDismiss]);

  const run = useCallback(() => {
    const t = timer.current;
    if (t.handle || hold.current.focus || hold.current.pointer) return;
    t.started = Date.now();
    t.handle = setTimeout(dismiss, t.left);
  }, [dismiss]);
  const pause = useCallback(() => {
    const t = timer.current;
    if (!t.handle) return;
    clearTimeout(t.handle);
    t.handle = null;
    t.left = Math.max(0, t.left - (Date.now() - t.started));
  }, []);

  // A new reward starts its own full interval; the same one keeps running.
  useEffect(() => {
    const t = timer.current;
    if (!id) return;
    if (t.id !== id) {
      if (t.handle) clearTimeout(t.handle);
      timer.current = { handle: null, started: 0, left: REWARD_NOTIFICATION_MS, id };
      hold.current = { focus: false, pointer: false };
    }
    run();
    return () => {
      const now = timer.current;
      if (now.handle) {
        clearTimeout(now.handle);
        now.left = Math.max(0, now.left - (Date.now() - now.started));
        now.handle = null;
      }
    };
  }, [id, run]);

  useEffect(() => {
    if (!id) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) dismiss();
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  },[id,dismiss]);
  const visible = !!(id && copy && reward);
  return (
    <>
      {/* Persistent live region: present before the message, so it is announced once. */}
      <div className="ngds-sr-only" role="status" aria-live="polite" aria-atomic="true" data-reward-live>
        {visible && copy && leaving !== id ? `${copy.title} ${copy.body}` : ""}
      </div>
      {visible && reward && copy && (
        <section
          ref={surface}
          className="fe-toast"
          data-kind={reward.kind}
          data-raw={reward.raw || undefined}
          data-node={reward.nodeId}
          data-leaving={leaving === id || undefined}
          aria-label="Notification"
          onFocus={() => { hold.current.focus = true; pause(); }}
          onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) { hold.current.focus = false; run(); } }}
          onPointerEnter={() => { hold.current.pointer = true; pause(); }}
          onPointerLeave={() => { hold.current.pointer = false; run(); }}
          onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); dismiss(); } }}
        >
          <span className="fe-toast__icon" aria-hidden="true">{reward.kind === "snapshot" ? <Camera /> : <ChartLine />}</span>
          <div className="fe-toast__text">
            <strong className="fe-toast__title">{copy.title}</strong>
            <span className="fe-toast__body">{copy.body}</span>
          </div>
          <button type="button" className="fe-toast__close" aria-label="Dismiss notification" onClick={dismiss}><X aria-hidden="true" /></button>
        </section>
      )}
    </>
  );
}
