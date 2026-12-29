/**
 * Meet your node (UX W09C.03; owner revision P3-OE3 and its visual
 * refinement): two decisions, a name and a place, under a freestanding
 * Node Visual Anchor.
 *
 * Board identity is asked for only where it isn't already established:
 * a board the person confirmed before installing, whose install has a
 * verified link to this node reporting that same board, is not asked
 * again (../model/guard.ts `boardConfirmation`). A running node, an
 * unlinked install, an unreported board or a board changed here needs
 * the person's check; an unknown board blocks guided sensor wiring.
 * Garden required, System optional, both creatable inline; what is
 * created is saved on the hub right away and stays if setup stops.
 *
 * P3-OE6 identity polish: the board confirmation lives in the Node Visual
 * Anchor, not in a separate card. A board still to be checked shows what
 * it rests on ("Reported by your node") and asks "Does this match your
 * board?" with two compact answers; confirming collapses the question
 * into "Board confirmed" with a secondary "Change board". "Different
 * board" and "Change board" open the illustrative board selection and
 * Board Focus shared with Find your node, inside the same anchor. The
 * green check means identity confirmed, never operational health.
 * Identification guidance and provenance (firmware report, installation,
 * the person's confirmation) stay under the collapsed "Identity details".
 */
import { gardenLabel } from "../model/gardenLabel";
import { useEffect, useId, useRef, useState } from "react";
import { Check, CircleCheck, Plus } from "lucide-react";
import { Button, TextField } from "../../../src/design-system";
import type { BoardProfileId } from "../fixtures/discovery";
import { hub, type HubState } from "../hub";
import { boardConfirmation, boardOf, meetComplete, systemsFor } from "../model/guard";
import { flashEvidence, proposedName } from "../model/hardware";
import { boardArt, boardTile } from "../model/boards";
import type { Draft } from "../session";
import { Steps, Title } from "./common";
import { BoardCatalog, BoardCues, BoardHelp, BoardIdentifyList, IdentityList, NodeAnchor, PickGrid } from "./pieces";
import { go } from "../nav";

const NEW = "__new__";
const PLUS = <Plus aria-hidden="true" />;
/** Where keyboard focus goes after a board action replaced the focused control. */
type FocusTarget = "change" | "pick" | "focus" | "ask";

export function MeetScreen({ state, draft, setDraft }: { state: HubState; draft: Draft; setDraft: (d: Draft) => void }) {
  const board = boardOf(draft, state);
  const confirmedBy = boardConfirmation(draft, state);
  const tile = board.profileId ? boardTile(board.profileId as BoardProfileId) : null;
  const [picking, setPicking] = useState(false);
  const [boardChoice, setBoardChoice] = useState<string>("");
  const [gardenName, setGardenName] = useState("");
  const [systemName, setSystemName] = useState("");
  const gardens = state.installation.gardens;
  const garden = gardens.find((g) => g.id === draft.gardenId);
  const systems = systemsFor(state.installation, draft.gardenId);
  const [gardenMode, setGardenMode] = useState<string>(draft.gardenId ?? (gardens.length ? gardens[0].id : NEW));
  const [systemMode, setSystemMode] = useState<string>(draft.systemId ?? "");
  const blockedId = useId();
  // A kept choice counts only while it is a System of the chosen Garden.
  const systemChoice = systemMode === NEW || systems.some((s) => s.id === systemMode) ? systemMode : "";

  useEffect(() => {
    if (!draft.name) setDraft({ ...draft, name: proposedName(state, !!board.profile?.camera) });
    if (!draft.gardenId && gardens.length && gardenMode !== NEW) setDraft({ ...draft, name: draft.name || proposedName(state, !!board.profile?.camera), gardenId: gardenMode });
    // Runs once per node: the proposal is a starting point the person edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft.nodeId]);

  const choosing = !board.profile || picking;
  // Board Focus inside the anchor: the tile the person opened, not yet confirmed.
  const chosen = choosing && boardChoice ? boardTile(boardChoice as BoardProfileId) : null;
  const shown = chosen ?? tile;
  const flash = flashEvidence(state, draft);
  const rootRef = useRef<HTMLDivElement>(null);
  const pendingFocus = useRef<FocusTarget | null>(null);
  const askId = useId();
  const pickId = useId();
  const focusId = useId();
  useEffect(() => {
    const target = pendingFocus.current;
    if (!target) return;
    pendingFocus.current = null;
    rootRef.current?.querySelector<HTMLElement>(`[data-focus-target="${target}"]`)?.focus();
  });

  const confirmShown = () => {
    if (!board.profile || confirmedBy) return;
    pendingFocus.current = "change";
    setDraft({ ...draft, boardChecked: true });
  };
  const startPicking = () => { pendingFocus.current = "pick"; setPicking(true); setBoardChoice(""); };
  const openTile = (id: BoardProfileId) => { pendingFocus.current = "focus"; setBoardChoice(id); };
  const backToGrid = () => { pendingFocus.current = "pick"; setBoardChoice(""); };
  const cancelPicking = () => { pendingFocus.current = confirmedBy ? "change" : "ask"; setPicking(false); setBoardChoice(""); };
  const confirmManual = () => {
    if (!draft.nodeId || !boardChoice) return;
    if (!hub.confirmBoard(draft.nodeId, boardChoice as BoardProfileId)) return;
    // A new board identity is a new planner input: the earlier plan and its
    // wiring review stop being current (../model/guard.ts `currentPlan`).
    pendingFocus.current = "change";
    setDraft({ ...draft, boardChecked: true, intent: null });
    setPicking(false);
    setBoardChoice("");
  };
  const createGarden = () => {
    const id = hub.createGarden(gardenName.trim());
    if (!id) return;
    setGardenMode(id);
    setSystemMode("");
    setGardenName("");
    setDraft({ ...draft, gardenId: id, systemId: null });
  };
  const createSystem = () => {
    if (!draft.gardenId) return;
    const id = hub.createSystem(draft.gardenId, systemName.trim());
    if (!id) return;
    setSystemMode(id);
    setSystemName("");
    setDraft({ ...draft, systemId: id });
  };

  const missing = [
    ...meetComplete(draft, state),
    ...(picking ? ["Finish choosing the board, or cancel the change."] : []),
    ...(systemMode === NEW ? ["Create the system, or choose where the node goes."] : []),
  ];
  const camera = !!board.profile && !board.profile.sensorPlanning && board.profile.camera;
  const next = () => {
    if (missing.length) return;
    if (camera) { setDraft({ ...draft, intent: "camera" }); go("#/setup/camera"); return; }
    setDraft({ ...draft, intent: "sensors" });
    go("#/setup/measure");
  };

  return (
    <div ref={rootRef} className="ref-workspace ref-wizard ref-meet">
      <NodeAnchor
        art={shown ? shown.art : boardArt(null)}
        name={draft.name.trim() || "Your new node"}
        board={shown ? shown.label : "Board unknown"}
        nodeId={draft.nodeId ?? ""}
        status={<IdentityStatus confirmed={!!confirmedBy && !chosen} chosen={!!chosen} source={board.profile ? board.source : "unknown"} />}
        action={board.profile && !picking && confirmedBy ? <button type="button" className="ref-textbutton ref-nodeanchor__edit" data-focus-target="change" onClick={startPicking}>Change board</button> : undefined}
        details={board.node ? (
          <div className="ref-iddetails">
            {shown && (
              <div className="ref-help__body" data-identify>
                <p className="ref-help__title">How to check your board</p>
                <BoardIdentifyList board={shown} />
              </div>
            )}
            <IdentityList node={board.node} extra={<>
              <dt>Installation</dt><dd>{installEvidence(flash, draft.nodeId)}</dd>
              <dt>Your confirmation</dt><dd>{confirmedBy === "install" ? "Confirmed when NodeGarden was installed on it" : confirmedBy === "person" ? "Confirmed by you" : "Not confirmed yet"}</dd>
            </>} />
          </div>
        ) : undefined}
      >
        {board.profile && !picking && (
          // The question collapses (it is not removed abruptly) once the board is confirmed; closed, it is inert and hidden.
          <div className="ref-boardask" data-open={!confirmedBy} inert={!!confirmedBy}>
            <div className="ref-boardask__inner">
              <div className="ref-boardask__body">
              <h2 id={askId} className="ref-boardask__q">Does this match your board?</h2>
              <div className="ref-boardask__actions" role="group" aria-labelledby={askId}>
                <Button variant="secondary" className="ref-boardask__yes" icon={<Check aria-hidden="true" />} onClick={confirmShown}>Yes, it matches</Button>
                <Button variant="secondary" data-focus-target="ask" onClick={startPicking}>Different board</Button>
              </div>
              </div>
            </div>
          </div>
        )}
        {choosing && !chosen && (
          <section className="ref-boardpick" aria-labelledby={pickId}>
            <h2 id={pickId} tabIndex={-1} data-focus-target="pick" className="ref-boardask__q">{board.profile ? "Which board is it?" : "Which board is this node?"}</h2>
            {!board.profile && <p className="ngds-helper">This node didn't report its board, and NodeGarden won't guess. Choose the model printed on it.</p>}
            <BoardCatalog onOpen={openTile} />
            <p className="ngds-helper">Illustrations are simplified and only help you recognise a board family. Not sure? Don't guess: guided sensor wiring stays unavailable until the board is known.</p>
            {picking && <button type="button" className="ref-textbutton ref-boardpick__cancel" onClick={cancelPicking}>Cancel</button>}
          </section>
        )}
        {chosen && (
          <section className="ref-boardpick ref-boardpick--focus" data-board={chosen.id} aria-labelledby={focusId}>
            <h2 id={focusId} tabIndex={-1} data-focus-target="focus" className="ref-boardask__q">Does this match your board?</h2>
            {state.connectivity !== "connected" && <p role="status">Board choice not sent. Reconnect to confirm.</p>}
            <BoardCues board={chosen} />
            <BoardHelp board={chosen} />
            <div className="ref-boardask__actions" role="group" aria-labelledby={focusId}>
              <Button variant="secondary" className="ref-boardask__yes" icon={<Check aria-hidden="true" />} disabled={state.connectivity !== "connected"} onClick={confirmManual}>Yes, it matches</Button>
              <Button variant="secondary" onClick={backToGrid}>Different board</Button>
            </div>
            {picking && <button type="button" className="ref-textbutton ref-boardpick__cancel" onClick={cancelPicking}>Cancel</button>}
          </section>
        )}
      </NodeAnchor>

      <div className="ref-meet__intro">
        <Steps draft={draft} current="meet" state={state} />
        <Title lead="Give it a name and a place to grow.">Meet your node.</Title>
      </div>

      <TextField label="Name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />

      {gardens.length === 0 ? (
        <section className="ref-place" aria-labelledby="first-garden">
          <h2 id="first-garden" className="ref-place__title">Where does it belong?</h2>
          <InlineCreate connected={state.connectivity === "connected"} label="Name your garden" placeholder="Kitchen Garden" value={gardenName} onChange={setGardenName} action="Create garden" onCreate={createGarden} />
        </section>
      ) : (
        <section className="ref-place">
          <PickGrid
            legend={<span className="ref-place__title">Where does it belong?</span>}
            name="garden"
            value={gardenMode}
            onChange={(value) => {
              setGardenMode(value);
              setSystemMode("");
              setDraft({ ...draft, gardenId: value === NEW ? null : value, systemId: null });
            }}
            options={[...gardens.map((g) => ({ value: g.id, label: gardenLabel(g, gardens), art: g.art })), { value: NEW, label: "Create a garden", icon: PLUS }]}
          />
          {gardenMode === NEW && <InlineCreate connected={state.connectivity === "connected"} label="New garden name" placeholder="Kitchen Garden" value={gardenName} onChange={setGardenName} action="Create garden" onCreate={createGarden} />}
        </section>
      )}

      {garden && (
        // Final polish: only real Systems of this Garden are choices. Nothing
        // is preselected; no System means the node belongs to the Garden
        // directly. Choosing the selected System again clears it.
        <section className="ref-place ref-place--systems" data-systems={systems.length}>
          <PickGrid
            legend={<span className="ref-place__subtitle">Choose a system <span className="ref-optional">(optional)</span></span>}
            name="system"
            size="compact"
            clearable
            value={systemChoice}
            onChange={(value) => {
              setSystemMode(value);
              setDraft({ ...draft, systemId: value === NEW || value === "" ? null : value });
            }}
            options={[
              ...systems.map((s) => ({ value: s.id, label: s.name, art: "raised_bed" as const })),
              { value: NEW, label: "Create a system", icon: PLUS },
            ]}
          />
          {systemMode === NEW && <InlineCreate connected={state.connectivity === "connected"} label="New system name" placeholder="Raised Bed" value={systemName} onChange={setSystemName} action="Create system" onCreate={createSystem} />}
        </section>
      )}

      <div className="ref-wizard__next ref-wizard__next--block">
        <Button variant="primary" block disabled={missing.length > 0 || !board.profile} aria-describedby={missing.length ? blockedId : undefined} onClick={next}>
          {camera ? "Set up the camera" : "Choose what to measure"}
        </Button>
        {missing.length > 0 && <p id={blockedId} className="ref-blocked">To continue: {missing.map((m) => m.replace(/\.$/, "").replace(/^./, (c) => c.toLowerCase())).join(" · ")}.</p>}
        {camera && missing.length === 0 && <p className="ngds-helper">This board takes photos for your Garden; sensors aren't planned on it.</p>}
      </div>
    </div>
  );
}

function InlineCreate({ connected, label, placeholder, value, onChange, action, onCreate }: { connected: boolean; label: string; placeholder: string; value: string; onChange: (v: string) => void; action: string; onCreate: () => void }) {
  return (
    <div className="ref-inline-create">
      <TextField label={label} value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder}
        helper={connected ? "Saved to your hub right away." : <span role="status">Not sent. Reconnect, then choose {action}.</span>} />
      <Button variant="secondary" disabled={!connected || !value.trim()} onClick={onCreate}>{action}</Button>
    </div>
  );
}

/** What the board identity rests on, in the anchor. The check is identity confirmation, not operational health. */
function IdentityStatus({ confirmed, chosen, source }: { confirmed: boolean; chosen: boolean; source: string }) {
  if (confirmed) return <span className="ref-verified ref-idstatus" data-identity="confirmed"><CircleCheck aria-hidden="true" /> Board confirmed</span>;
  const text = chosen ? "Your choice · not confirmed yet" : source === "reported" ? "Reported by your node" : source === "manual" ? "Chosen earlier on your hub" : "Not reported by your node";
  return <span className="ref-nodeanchor__pending ref-idstatus" data-identity={chosen ? "chosen" : source}>{text}</span>;
}

/** Installation evidence for Identity details: what this setup's install does and does not establish. */
function installEvidence(flash: ReturnType<typeof flashEvidence>, nodeId: string | null): string {
  if (flash.kind !== "installed") return "Not installed during this setup. The board shown comes from the node itself.";
  const name = boardTile(flash.record.board).name;
  if (flash.verifiedNodeId && flash.verifiedNodeId === nodeId) return `During this setup, NodeGarden was installed on your ${name}. The hub read its MAC address and this node announced the same board.`;
  return `During this setup, NodeGarden was installed on your ${name}, but nothing links that board to this node.`;
}
