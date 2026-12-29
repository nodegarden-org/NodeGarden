import { useId, useState, type ReactNode } from "react";
import { ChevronLeft, TriangleAlert } from "lucide-react";
import type { FlashContext } from "../../api/firmware";
import { Button } from "../../design-system/primitives/Button";
import { Checkbox } from "../../design-system/primitives/Choice";
import { BoardCatalog, BoardCues, BoardHelp, BoardPicture } from "./BoardChoices";
import { boardTile } from "./boardTile";
import { Title } from "./FirstPieces";
import { installable } from "./connection";

// The Workshop still owns the port connection, credentials, flash, progress
// and recovery. P5 supplies the physical board check and explicit consent.
export function InstallBoard({ context, path, selected, select, canFlash, onInstall, port, children, busy }: {
  context: FlashContext;
  path: "your hub" | "this computer";
  selected: string;
  select: (id: string) => void;
  canFlash: boolean;
  onInstall: () => void;
  port?: ReactNode;
  children: ReactNode;
  busy?: boolean;
}) {
  const profiles = installable(context);
  const current = profiles.find(p => p.board_profile_id === selected);
  const question = useId();
  const warning = useId();
  const [checked, check] = useState(false);

  if (!current) return (
    <>
      <Title lead={"Choose the board you've connected to " + path + "."}>Find your node.</Title>
      {profiles.length ? <BoardCatalog profiles={profiles} onOpen={select} /> : <p role="status">No compatible firmware is available.</p>}
      <p className="ngds-helper fe-wizard__aside">Illustrations only help you recognise a board family.</p>
    </>
  );
  const board = boardTile(current);
  return (
    <>
      <button type="button" className="fe-backlink" disabled={busy} onClick={() => select("")}><ChevronLeft aria-hidden="true" /> All boards</button>
      <div className="fe-boardfocus__hero">
        <span className="fe-boardfocus__art"><BoardPicture board={board} /></span>
        <Title lead={board.variant}>{board.model}</Title>
      </div>
      <section className="fe-boardfocus__match" aria-labelledby={question}>
        <h2 id={question} className="fe-boardfocus__q">Does this match the board in front of you?</h2>
        <BoardCues board={board} />
        <BoardHelp board={board} />
        {port}
        <div className="fe-boardfocus__confirm" data-checked={checked || undefined}>
          <Checkbox label="This matches my board." checked={checked} disabled={busy} aria-describedby={question}
            onChange={e => check(e.target.checked)} />
        </div>
      </section>
      {checked && (
        <section className="fe-reveal fe-install" aria-label="Install NodeGarden">
          <div className="fe-reveal__inner">
            {children}
            <p id={warning} className="fe-erase-warning"><TriangleAlert aria-hidden="true" /> Installing NodeGarden replaces the existing firmware and data on this board.</p>
            <Button variant="destructive" disabled={!canFlash || busy} block aria-describedby={warning} onClick={onInstall}>
              {busy ? "Starting…" : "Erase & install NodeGarden"}
            </Button>
          </div>
        </section>
      )}
    </>
  );
}
