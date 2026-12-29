import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getNode } from "../../api/nodes";
import type { HubDirectFlashStatus } from "../../api/firmware";

type Props = {
  status: HubDirectFlashStatus;
  discover?: string;
  onFlashAnother: () => void;
};

/** How long to wait for a Node to join before saying so. */
const WAIT_SECONDS = 120;

/**
 * The two truths after a flash, kept apart.
 *
 * FIRMWARE INSTALLED means the plan was written and verified and the board
 * was reset. NODE ONLINE means it has since joined Wi-Fi and announced itself
 * to the hub. Conflating them is how the old UI told people their Node was
 * ready while it was still failing to reach the router with a mistyped
 * password.
 *
 * So the success state is stable and never revoked, and joining the network
 * is a separate, honestly-reported wait. If it times out, the flash is still
 * a success — the copy points at Wi-Fi, which is what is actually wrong.
 *
 * The wait is for a specific Node where possible: esptool reads the MAC
 * during the connect handshake, and the node id follows from it, so the page
 * can watch for that board rather than claiming the next arrival was it.
 */
export function NodeHandoff({ status, onFlashAnother, discover }: Props) {
  const expectedNodeId = status.detected_node_id;
  const board = status.board_profile_id;
  const isReinstall = status.intent === "reinstall";
  const [foundNodeId, setFoundNodeId] = useState<string | null>(null);
  const [waitedOut, setWaitedOut] = useState(false);
  const [elapsed, setElapsed] = useState(0);

  // A short ID match only narrows the search. Require a fresh contact,
  // reported board and registration even to offer a manual comparison.
  const finishedAt = status.finished_at;
  const flashedAt = finishedAt ? Date.parse(finishedAt) : NaN;

  useEffect(() => {
    let cancelled = false;
    const startedAt = Date.now();
    if (!expectedNodeId || !Number.isFinite(flashedAt)) return;

    async function look() {
      try {
        // When the node id is known, ask about that node directly.
        //
        // Watching the *discovered* list only works for a brand-new board. A
        // reinstalled node is recovered and promoted back to provisioned
        // within a second or two, so it passes through "discovered" faster
        // than any poll — on real hardware the page reported "has not joined
        // the Hub yet" about a node that had already rejoined and been fully
        // restored.
        if (expectedNodeId) {
          const node = await getNode(expectedNodeId);
          if (cancelled) return false;
          // Contact after the flash finished is what proves it came back,
          // rather than the node record simply still existing from before.
          const seen = node.last_seen_at ? Date.parse(node.last_seen_at) : 0;
          if (node.node_id === expectedNodeId && node.registration_id
              && node.board_identity_source === "reported" && node.board_profile_id === board
              && node.connectivity_status === "online" && seen > flashedAt
              && (isReinstall || Date.parse(node.discovered_at) > flashedAt)) {
            setFoundNodeId(expectedNodeId);
            return true;
          }
          return false;
        }

      } catch {
        // A 404 is the normal state while a new board is still booting, and a
        // failed poll is not evidence about the Node either way. Keep waiting.
      }
      return false;
    }

    let timer: number | undefined;
    const tick = async () => {
      const seconds = Math.floor((Date.now() - startedAt) / 1000);
      if (!cancelled) setElapsed(seconds);

      const found = await look();
      if (cancelled || found) return;

      if (seconds >= WAIT_SECONDS) {
        setWaitedOut(true);
        return;
      }
      timer = window.setTimeout(tick, 3000);
    };
    void tick();

    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [expectedNodeId, flashedAt, board, isReinstall]);

  return (
    <div className="fp-outcome fp-outcome--ok">
      {/* The checklist above already says every phase is done; repeating
          "Firmware installed" as a heading here said it twice. What this card
          adds is the part that is not finished yet — joining the network. */}
      <h3>Firmware installed — the Node was written and verified</h3>

      {!isReinstall && (
        <p>
          {expectedNodeId ? "Compare Node ID " + expectedNodeId + " and the reported board." : "No Node ID was read."} A short ID alone cannot identify the physical device.{" "}
          <Link to={discover ?? "/onboarding?path=running"}>Choose a node manually</Link>
        </p>
      )}
      {!expectedNodeId || !Number.isFinite(flashedAt) ? <p role="status">No matching announcement can be confirmed.</p> : foundNodeId ? (
        <div className="fp-handoff fp-handoff--found" role="status">
          <p>
            <strong>Node ID and board reported.</strong>{" "}
            {isReinstall
              ? "Check the current registration and restored settings."
              : "Choose the node to confirm its identity."}
          </p>
          <Link
            className="fp-flash-btn"
            to={
              isReinstall
                ? `/nodes/${encodeURIComponent(foundNodeId)}`
                : discover ?? "/onboarding?path=running"
            }
          >
            {isReinstall ? "Open this Node" : "Continue setup"}
          </Link>
        </div>
      ) : waitedOut ? (
        <div className="fp-handoff fp-handoff--waiting" role="status">
          <p>
            <strong>We couldn’t confirm a matching announcement. The Node may still be connecting.</strong> The firmware
            was installed successfully — this part is about the network.
          </p>
          <ul className="fp-next-steps">
            <li>Check the Wi-Fi name and password, then flash again.</li>
            <li>
              Make sure the network is 2.4 GHz — the Node cannot see 5 GHz.
            </li>
            <li>Unplug the Node and power it up again.</li>
          </ul>
          <button className="fp-flash-btn" type="button" onClick={onFlashAnother}>
            Flash again
          </button>
        </div>
      ) : (
        <div className="fp-handoff fp-handoff--waiting" aria-live="polite">
          <p>
            <span className="fp-spinner" aria-hidden="true" />
            Waiting for this Node to join the network…
          </p>
          <p className="fp-hint">
            {expectedNodeId
              ? `Watching for Node ${expectedNodeId}.`
              : "No matching ID was read."}{" "}
            This usually takes under a minute ({elapsed}s so far).
          </p>
        </div>
      )}

      {!foundNodeId && !waitedOut && (
        <button className="fp-link-btn" type="button" onClick={onFlashAnother}>
          Flash another Node
        </button>
      )}
    </div>
  );
}
