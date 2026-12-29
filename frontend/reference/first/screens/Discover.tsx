/**
 * Find your node (UX W09C.01–02; owner revision P3-OE3).
 *
 * USB paths: an illustrative board grid, then Board Focus for the chosen
 * board: the person confirms the physical model, and only the deliberate
 * "Erase & install NodeGarden" action, with its warning beside it, is
 * consent to the SIMULATED install for exactly that board and path.
 * Choosing a tile, opening Focus or ticking the model check installs
 * nothing; ticking only reveals the warning and the action (OE3
 * refinement), and unticking hides them again. Another board drops the
 * check and the consent.
 *
 * Discovery: identity continuity from install to discovery is shown only
 * where this draft's install record, the path's MAC read and a later
 * announcement of the same board agree (../model/hardware.ts
 * `flashEvidence`). Several devices, including identical boards, are
 * chosen explicitly by Node ID; nothing is chosen automatically, least of
 * all "the newest". Other combinations are a stated reference limitation
 * without identity.
 */
import { useId, useState } from "react";
import { ChevronDown, ChevronLeft, ChevronRight, CircleCheck, Info, TriangleAlert } from "lucide-react";
import { Button, Checkbox, SchematicArt, StateNotice } from "../../../src/design-system";
import { BOARD_PROFILES, type BoardProfileId, type DiscoveredNode } from "../fixtures/discovery";
import { hub, useHub, type HubState } from "../hub";
import { withNode, type Draft } from "../session";
import { Steps, Title } from "./common";
import { BoardCatalog, BoardCues, BoardHelp, IdentityList } from "./pieces";
import { flashEvidence, unprovisionedNodes } from "../model/hardware";
import { boardArt, boardTile, type BoardTile } from "../model/boards";
import { go } from "../nav";

const PATH_NAME = { hub_usb: "your hub", browser_usb: "this computer", running: "your network" } as const;

export function DiscoverScreen({ state, draft, setDraft }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void }) {
  const path = draft.path ?? "running";
  const usb = path !== "running";
  const flash = flashEvidence(state, draft);

  if (usb && flash.kind === "none") {
    const noDevice = (path === "hub_usb" && state.hardware.connection.hubUsb.state !== "device_present") || (path === "browser_usb" && state.hardware.connection.browserSerial !== "supported");
    if (noDevice) {
      return (
        <div className="ref-workspace ref-wizard">
          <Steps draft={draft} current="discover" state={state} />
          <Title lead={`Connect the board to ${PATH_NAME[path]} first.`}>Find your node.</Title>
          <StateNotice kind="empty" title={path === "hub_usb" ? "Your hub doesn't see a USB board" : "No board connected to this computer yet"} live={false}>
            Plug the board in with a data-capable USB cable, then check again. If the board already runs NodeGarden, <a className="ref-link" href="#/start">choose “Already running NodeGarden”</a>.
          </StateNotice>
        </div>
      );
    }
    // Board Focus is keyed by board: another board starts with no model check.
    return draft.flashBoard && draft.flashBoard in BOARD_PROFILES
      ? <BoardFocus key={draft.flashBoard} board={boardTile(draft.flashBoard as BoardProfileId)} path={path} draft={draft} setDraft={setDraft} />
      : <BoardGrid path={path} draft={draft} setDraft={setDraft} />;
  }

  return <Discovery state={state} draft={draft} setDraft={setDraft} />;
}

/* ---------------- Board grid ---------------- */

function BoardGrid({ path, draft, setDraft }: { path: "hub_usb" | "browser_usb"; draft: Draft; setDraft: (d: Draft) => void }) {
  // Opening Focus records the board choice only: no model check, no consent, no install.
  const open = (id: BoardProfileId) => setDraft({ ...draft, flashBoard: id, flashConsent: false, flashSeq: null });
  return (
    <div className="ref-workspace ref-wizard">
      <Steps draft={draft} current="discover" />
      <Title lead={`Choose the board you've connected to ${PATH_NAME[path]}.`}>Find your node.</Title>
      <BoardCatalog onOpen={open} />
      <p className="ngds-helper ref-wizard__aside">Illustrations are simplified and only help you recognise a board family. <a className="ref-link" href="#/start">Use another connection</a></p>
    </div>
  );
}

/* ---------------- Board Focus ---------------- */

function BoardFocus({ board, path, draft, setDraft }: { board: BoardTile; path: "hub_usb" | "browser_usb"; draft: Draft; setDraft: (d: Draft) => void }) {
  // The person's check of the physical model, for THIS board only (the component is keyed by board).
  const [checked, setChecked] = useState(false);
  const questionId = useId();
  const offline = useHub().connectivity !== "connected" && path === "hub_usb";
  const warningId = useId();
  const back = () => setDraft({ ...draft, flashBoard: null, flashConsent: false, flashSeq: null });
  const install = () => {
    if (!checked || draft.flashBoard !== board.id) return;
    // The deliberate destructive action IS the consent, for exactly this path and board.
    const record = hub.simulateFlash({ path, board: board.id });
    setDraft(record ? { ...draft, flashConsent: true, flashSeq: record.seq } : { ...draft, flashConsent: false });
  };
  return (
    <div className="ref-workspace ref-wizard ref-boardfocus" data-board={board.id}>
      <Steps draft={draft} current="discover" />
      <button type="button" className="ref-backlink" onClick={back}><ChevronLeft aria-hidden="true" /> All boards</button>
      <div className="ref-boardfocus__hero">
        <span className="ref-boardfocus__art"><SchematicArt art={board.art} /></span>
        <Title lead={board.variant}>{board.model}</Title>
      </div>
      <section className="ref-boardfocus__match" aria-labelledby={questionId}>
        <h2 id={questionId} className="ref-boardfocus__q">Does this match the board in front of you?</h2>
        <BoardCues board={board} />
        <BoardHelp board={board} />
        <div className="ref-boardfocus__confirm" data-checked={checked || undefined}>
          {/* Ticking only reveals the install step; it never installs. */}
          <Checkbox label="This matches my board." checked={checked} aria-describedby={questionId} onChange={(e) => setChecked(e.target.checked)} />
        </div>
      </section>
      {checked && (
        <section className="ref-reveal ref-install" aria-label="Install NodeGarden">
          <div className="ref-reveal__inner">
            <p id={warningId} className="ref-erase-warning"><TriangleAlert aria-hidden="true" /> Installing NodeGarden replaces the existing firmware and data on this board.</p>
            {offline && <p role="status">Installation not sent. Reconnect to start.</p>}
            <Button variant="destructive" disabled={offline} block aria-describedby={warningId} onClick={install}>Erase & install NodeGarden</Button>
            <p className="ngds-helper ref-install__ref">Reference: simulated, nothing is flashed and no device is contacted.</p>
          </div>
        </section>
      )}
    </div>
  );
}

/* ---------------- Discovery ---------------- */

function Discovery({ state, draft, setDraft }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void }) {
  const path = draft.path ?? "running";
  const usb = path !== "running";
  const flash = flashEvidence(state, draft);
  const nodes = unprovisionedNodes(state);
  const verifiedId = flash.kind === "installed" ? flash.verifiedNodeId : null;
  const verified = verifiedId ? nodes.find((n) => n.nodeId === verifiedId) : undefined;
  const others = nodes.filter((n) => n !== verified);
  const twins = (n: DiscoveredNode) => !!n.board.profileId && nodes.filter((o) => o.board.profileId === n.board.profileId).length > 1;
  const choose = (nodeId: string) => {
    setDraft(withNode(draft, nodeId));
    go("#/setup/meet");
  };

  if (usb && flash.kind === "no_fixture") {
    return (
      <div className="ref-workspace ref-wizard">
        <Steps draft={draft} current="discover" state={state} />
        <Title>Find your node.</Title>
        <StateNotice kind="info" title="Reference limit: no simulated install for this combination" live>
          This reference has no recorded install of the {BOARD_PROFILES[flash.record.board].name} over {PATH_NAME[flash.record.path]}, so nothing was installed and no board identity is shown.
          <span className="ref-actions">
            <Button variant="secondary" onClick={() => setDraft({ ...draft, flashSeq: null, flashConsent: false })}>Choose the board again</Button>
            <a className="ref-link" href="#/start">Use another connection</a>
          </span>
        </StateNotice>
      </div>
    );
  }

  const title = usb ? "Which one is your board?" : "Find your node.";
  const lead = usb && flash.kind === "installed"
    ? flash.record.result?.identityLink === "verified"
      ? "NodeGarden is installed, but no node with the matching Node ID has appeared yet. Compare the Node ID with your board before you choose."
      : "NodeGarden is installed. This connection can't link your board to a node automatically, so choose it by its Node ID."
    : nodes.length > 1 ? "Choose the node you want to set up." : nodes.length === 1 ? "This node is ready to be set up." : "Waiting for a node to announce itself.";

  return (
    <div className="ref-workspace ref-wizard ref-discovery" data-found={verified ? "" : undefined}>
      <Steps draft={draft} current="discover" state={state} />
      {verified && flash.kind === "installed" ? (
        // Only where install, MAC read and announcement agree (flashEvidence): a small achievement.
        <>
          <div className="ref-success">
            <CircleCheck aria-hidden="true" className="ref-success__icon" />
            <Title lead="Your board is now running NodeGarden.">We found your node.</Title>
          </div>
          <FoundCard node={verified} macSuffix={flash.record.result?.macSuffix ?? null} />
          <Button variant="primary" block className="ref-found__go" onClick={() => choose(verified.nodeId)}>Meet your node</Button>
        </>
      ) : (
        <Title lead={lead}>{title}</Title>
      )}
      {nodes.length === 0 && (
        <StateNotice kind="empty" title="Nothing has announced itself" live={false}>
          Power the board and keep it within reach of your Wi-Fi; new nodes usually appear within a few seconds of starting. Not finding one isn't proof it's missing.
        </StateNotice>
      )}
      {others.length > 0 && (
        <section className="ref-nodelist" aria-labelledby="nodes-title">
          <h2 id="nodes-title" className={verified ? "ref-section__title" : "ngds-sr-only"}>{verified ? "Other nodes on your network" : `${others.length} ${others.length === 1 ? "node" : "nodes"} found`}</h2>
          <ul className="ref-nodecards">
            {others.map((n) => <NodeChoice key={n.nodeId} node={n} twin={twins(n)} onChoose={() => choose(n.nodeId)} />)}
          </ul>
          {others.length > 1 && (
            <details className="ref-help">
              <summary>How do I tell them apart?</summary>
              <ul className="ref-list">
                <li>Boards of the same model look alike, and Wi-Fi signal changes as you move them. The Node ID is what tells them apart.</li>
                <li>Write each Node ID on a label on its board, so you'll recognise it later.</li>
                <li>Making a board blink (Find Node) isn't available: no identification light is qualified for these boards yet.</li>
              </ul>
            </details>
          )}
        </section>
      )}
    </div>
  );
}

/** The newly installed, positively identified node: model first, variant and Node ID beneath. */
function FoundCard({ node, macSuffix }: { node: DiscoveredNode; macSuffix: string | null }) {
  const tile = node.board.profileId ? boardTile(node.board.profileId) : null;
  return (
    <section className="ref-found" data-node={node.nodeId} data-verified aria-labelledby="found-name">
      <span className="ref-found__art" aria-hidden="true"><SchematicArt art={boardArt(node.board.profileId)} decorative /></span>
      <div className="ref-found__text">
        <h2 id="found-name" className="ref-found__model">{tile?.model ?? "Your board"}</h2>
        <p className="ref-found__meta">
          {tile && <><span className="ref-found__variant">{tile.variant}</span><span aria-hidden="true"> · </span></>}
          <span className="ref-found__id"><span className="ngds-sr-only">Node ID </span><span className="ref-mono">{node.nodeId}</span></span>
        </p>
        <p className="ref-verified"><CircleCheck aria-hidden="true" /> Board matched</p>
      </div>
      <details className="ref-more ref-found__details">
        <summary><Info aria-hidden="true" className="ref-more__icon" /> Identity details <ChevronDown aria-hidden="true" className="ref-more__chev" /></summary>
        <IdentityList
          node={node}
          extra={<><dt>Install match</dt><dd>Your hub read the board's MAC address{macSuffix ? ` (…${macSuffix})` : ""} while installing. The Node ID derived from it announced itself afterwards, reporting the board you installed.</dd></>}
        />
      </details>
    </section>
  );
}

/** One discovered node, chosen explicitly. The card is the action; details sit beside it. */
function NodeChoice({ node, twin, onChoose }: { node: DiscoveredNode; twin: boolean; onChoose: () => void }) {
  const tile = node.board.profileId ? boardTile(node.board.profileId) : null;
  const titleId = useId();
  const hintId = useId();
  return (
    <li className="ref-nodecard" data-node={node.nodeId} data-twin={twin || undefined}>
      <button type="button" className="ref-nodecard__card" onClick={onChoose} aria-labelledby={titleId} aria-describedby={hintId}>
        <span className="ref-nodecard__art" aria-hidden="true"><SchematicArt art={boardArt(node.board.profileId)} decorative /></span>
        <span className="ref-nodecard__text">
          <span id={titleId} className="ref-nodecard__title">
            <span className="ref-nodecard__model">{tile ? `${tile.model} · ${tile.variant}` : "Board not reported"}</span>
            <span className="ref-nodecard__id"><span className="ngds-helper">Node ID</span> <span className="ref-mono">{node.nodeId}</span></span>
          </span>
          <span id={hintId} className="ref-nodecard__hint">
            {!tile ? "You'll confirm the board next." : twin ? "Same model as another node here: check the Node ID." : node.board.source === "reported" ? "Board reported by the node" : "Board confirmed by a person"}
          </span>
        </span>
        <ChevronRight aria-hidden="true" className="ref-conn__chevron" />
      </button>
      <details className="ref-conn__details">
        <summary>Identity details<span className="ngds-sr-only">: Node {node.nodeId}</span></summary>
        <div className="ref-conn__details-body"><IdentityList node={node} /></div>
      </details>
    </li>
  );
}
