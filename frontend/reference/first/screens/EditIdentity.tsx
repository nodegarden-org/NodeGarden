import { Button, ButtonLink, StateNotice } from "../../../src/design-system";
import { BOARD_PROFILES, type BoardProfileId } from "../fixtures/discovery";
import { hub, type HubState } from "../hub";
import { boardTile } from "../model/boards";
import { configurationHref, seedEdit, storedPlan } from "../model/edit";
import type { Draft } from "../session";
import { Title } from "./common";
import { BoardIdentifyList } from "./pieces";

/** Only the identity check from Meet. No assignment, discovery or writes. */
export function EditIdentity({ state, id, onReady }: { state: HubState; id: string; onReady: (d: Draft) => void }) {
  const n = state.installation.nodes[id];
  const plan = storedPlan(n);
  const board = plan?.board.board_profile_id;
  const report = state.discovered[id]?.board;
  const result = seedEdit(state, id);
  const missing = report?.source === "unknown" && state.params.seed?.hardware?.report(id);
  return <div className="ref-workspace ref-wizard">
    <Title lead={n?.name}>Check your board.</Title>
    {board && board in BOARD_PROFILES && <>
      <p>The applied plan uses {plan.board.display_name}. Check the printed markings on your board.</p>
      <BoardIdentifyList board={boardTile(board as BoardProfileId)} />
    </>}
    {"begin" in result
      ? <Button variant="primary" onClick={() => onReady(result.begin())}>Yes, that’s my board</Button>
      : missing ? <Button disabled={state.connectivity !== "connected"} onClick={() => hub.refreshIdentity(id)}>Check for a fresh board report</Button>
      : <StateNotice kind="partial" title="Board identity unavailable or conflicting">{result.reason} Keep the current configuration until the report matches.</StateNotice>}
    <ButtonLink href={configurationHref(id)}>Back to Configuration</ButtonLink>
  </div>;
}
