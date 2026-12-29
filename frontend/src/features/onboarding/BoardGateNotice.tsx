/**
 * The two truthful stops before any hardware question is asked.
 *
 * Both are checked against facts the API already serves, so neither costs a
 * failed plan request to discover. Asking someone to pick soil, pH and EC and
 * only then telling them this board cannot be planned is worse than saying so
 * on the way in — and it is avoidable.
 */

import { useState } from "react";
import { useBoardProfiles } from "../../hooks/useBoardProfiles";
import { usePatchNode } from "../../hooks/useNodes";
import { ApiClientError } from "../../api/client";
import type { BoardGate } from "./boardEligibility";

export function BoardGateNotice({
  nodeId,
  gate,
}: {
  nodeId: string;
  gate: Exclude<BoardGate, { state: "ok" } | { state: "loading" }>;
}) {
  if (gate.state === "not_plannable") {
    return (
      <div className="ob-gate">
        <h2>Guided sensor wiring is not available for this board yet</h2>
        <p className="ob-step-desc">
          {gate.note ??
            `NodeGarden does not lay out sensors on the ${gate.displayName} for you.`}
        </p>
        <p className="ob-hint">
          The node still works — it reports itself, takes firmware updates and
          can be named and assigned to a garden. What it cannot do yet is have
          NodeGarden choose where each sensor goes.
        </p>
      </div>
    );
  }
  return <ConfirmBoard nodeId={nodeId} suggested={gate.boardProfileId} />;
}

/**
 * Establish the board by hand.
 *
 * A legacy node can carry a `board_profile_id` that discovery once guessed.
 * That guess is offered as the pre-selected option because it is usually right,
 * and it is never applied silently: the whole point of the stop is that a
 * person confirms it.
 */
function ConfirmBoard({
  nodeId,
  suggested,
}: {
  nodeId: string;
  suggested: string | null;
}) {
  const profiles = useBoardProfiles();
  const patch = usePatchNode();
  const [choice, setChoice] = useState<string>(suggested ?? "");
  const [error, setError] = useState<string | null>(null);

  const items = profiles.data?.items ?? [];
  const selectId = `ob-board-confirm-${nodeId}`;

  async function confirm() {
    setError(null);
    try {
      await patch.mutateAsync({ nodeId, update: { board_profile_id: choice } });
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? err.message
          : "NodeGarden could not save the board.",
      );
    }
  }

  return (
    <div className="ob-gate">
      <h2>Confirm your board first</h2>
      <p className="ob-step-desc">
        NodeGarden is not certain which board this node is, and it will not
        guess. The same sensor connects to different pins on different boards,
        so wiring built on a guess would be wrong.
      </p>
      <p className="ob-hint">
        The board name is printed on the board itself, usually along one edge or
        on the underside.
      </p>

      <div className="ob-field-group">
        <label className="ob-label" htmlFor={selectId}>
          Which board is this?
        </label>
        <select
          id={selectId}
          className="ob-input"
          value={choice}
          onChange={(event) => setChoice(event.target.value)}
          disabled={profiles.isLoading || patch.isPending}
        >
          <option value="">Select a board…</option>
          {items.map((profile) => (
            <option key={profile.board_profile_id} value={profile.board_profile_id}>
              {profile.display_name}
              {profile.reference_layout ? ` — ${profile.reference_layout}` : ""}
            </option>
          ))}
        </select>
      </div>

      {error && <div className="ob-error">{error}</div>}

      <button
        type="button"
        className="ob-btn ob-btn--primary"
        onClick={confirm}
        disabled={!choice || patch.isPending}
      >
        {patch.isPending ? "Saving…" : "This is my board"}
      </button>
    </div>
  );
}
