import { Camera, ChevronDown, GripVertical, Tag } from "lucide-react";
import { BoardProfileIllustration } from "../illustrations/Illustration";
import { boardTile, type Profile } from "./boardTile";
const preferred = ["bp_devkit30", "bp_devkit38", "bp_esp32cam", "bp_firebeetle"];

type BoardTile = ReturnType<typeof boardTile>;

export function BoardPicture({ board }: { board: BoardTile }) {
  return <BoardProfileIllustration profileId={board.id} />;
}

export function BoardCatalog({ profiles, onOpen }: { profiles: Profile[]; onOpen: (id: string) => void }) {
  const boards = profiles.map(boardTile);
  const more = boards.filter(b => !preferred.includes(b.id));
  const tile = (board: BoardTile) => (
    <li key={board.id}>
      <button type="button" className="fe-boardtile" data-board={board.id} onClick={() => onOpen(board.id)}>
        <span className="fe-boardtile__art" aria-hidden="true"><BoardPicture board={board} /></span>
        <span className="fe-boardtile__model">{board.model}</span>
        <span className="fe-boardtile__variant">{board.variant}</span>
      </button>
    </li>
  );
  return (
    <>
      <ul className="fe-boardgrid" aria-label="Boards NodeGarden supports">
        {preferred.flatMap(id => boards.filter(b => b.id === id).map(tile))}
      </ul>
      <details className="fe-more fe-more--center" data-more-boards>
        <summary>More options <ChevronDown aria-hidden="true" className="fe-more__chev" /></summary>
        {more.length > 0
          ? <ul className="fe-boardgrid">{more.map(tile)}</ul>
          : <p className="ngds-helper fe-more__empty">These are all the boards available here.</p>}
      </details>
    </>
  );
}

export function BoardCues({ board }: { board: BoardTile }) {
  return (
    <ul className="fe-cues" aria-label="What to look for">
      <li data-cue="name"><Tag aria-hidden="true" /><span>Check the model name</span></li>
      {board.guidance && <li data-cue="pins"><GripVertical aria-hidden="true" /><span>{board.guidance.hint}</span></li>}
      {board.guidance?.role && <li data-cue="camera"><Camera aria-hidden="true" /><span>{board.guidance.role}</span></li>}
    </ul>
  );
}

export function BoardIdentifyList({ board }: { board: BoardTile }) {
  return (
    <ul className="fe-list">
      <li>Look for the model name on the board, on its packaging or in the shop listing. It should read “{board.name}”.</li>
      {board.guidance && <li>{board.guidance.recognise}</li>}
      <li>The illustration is simplified. It doesn't identify your board.</li>
    </ul>
  );
}

export function BoardHelp({ board }: { board: BoardTile }) {
  return (
    <details className="fe-help fe-help--center">
      <summary>Help me identify my board</summary>
      <BoardIdentifyList board={board} />
    </details>
  );
}
