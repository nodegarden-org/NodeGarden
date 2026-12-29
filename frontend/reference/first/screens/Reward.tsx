/**
 * First Reading Reward as a temporary floating notification (owner
 * revision P3-OE5). Presentation only: which reward exists, for which
 * node and once per session stays with ../model/firstData.ts.
 *
 * - Fixed position, so appearing and leaving never reflow the page. On
 *   phones it floats above the bottom dock (safe-area aware); on wider
 *   screens it sits at the lower right, clear of the side dock and the
 *   attention panel.
 * - Announced once through a persistent polite live region; focus is
 *   never moved to it. The visible surface is a labelled region with a
 *   dismiss button, reachable by keyboard.
 * - Dismisses itself after REWARD_NOTIFICATION_MS. The timer pauses while
 *   the notification has focus or a pointer on it, and resumes with the
 *   time that was left. Escape or the button dismisses at once.
 * - A rerender with the same reward changes nothing; only a new reward
 *   (node and event) starts a new notification.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Camera, ChartLine, X } from "lucide-react";
import { REWARD_NOTIFICATION_MS, rewardCopy, rewardId, type Reward } from "../model/firstData";

/** Leave transition; matches --motion-fast. Zero under reduced motion (CSS has no transition then). */
const LEAVE_MS = 160;

export function RewardNotification({ reward, nodeName, onDismiss }: { reward: Reward | null; nodeName: string | null; onDismiss: (id: string) => void }) {
  const id = reward ? rewardId(reward) : null;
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
          className="ref-toast"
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
          <span className="ref-toast__icon" aria-hidden="true">{reward.kind === "snapshot" ? <Camera /> : <ChartLine />}</span>
          <div className="ref-toast__text">
            <strong className="ref-toast__title">{copy.title}</strong>
            <span className="ref-toast__body">{copy.body}</span>
          </div>
          <button type="button" className="ref-toast__close" aria-label="Dismiss notification" onClick={dismiss}><X aria-hidden="true" /></button>
        </section>
      )}
    </>
  );
}
