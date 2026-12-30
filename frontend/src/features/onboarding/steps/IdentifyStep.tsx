import { useEffect, useId, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Check, CircleCheck } from "lucide-react";
import type { NodeSnapshot } from "../../../api/nodeDetail";
import type { GardenListItem } from "../../../api/types";
import { Button } from "../../../design-system/primitives/Button";
import { TextField } from "../../../design-system/primitives/Field";
import { useBoardProfiles } from "../../../hooks/useBoardProfiles";
import { nodeKeys, usePatchNode } from "../../../hooks/useNodes";
import { BoardIllustration } from "../../illustrations/Illustration";
import { identityOf } from "../../nodes/configurationModel";
import { BoardCatalog, BoardCues, BoardHelp, BoardIdentifyList } from "../BoardChoices";
import { boardTile } from "../boardTile";
import { NodeAnchor, Title } from "../FirstPieces";
import { Steps } from "../hardware/common";
import { boardKey, type setupCapability } from "../setupDraft";
import type { WizardData } from "../OnboardingWizard";
import { AssignStep } from "./AssignStep";

type Props = {
  node: NodeSnapshot;
  gardens: GardenListItem[];
  data: WizardData;
  onUpdate: (patch: Partial<WizardData>) => void;
  onConfirm: (node: NodeSnapshot) => void;
  onPick: () => void;
  onNext: () => void;
  capability: ReturnType<typeof setupCapability>;
  confirmed: boolean;
  connected: boolean;
};

type FocusTarget = "change" | "pick" | "focus" | "ask";

/** The board question belongs in the anchor. A person's choice can fill in
 * missing identity but cannot override a conflicting firmware report. */
export function IdentifyStep({node, data, onUpdate, onNext, onConfirm, onPick, gardens, confirmed, capability, connected}: Props) {
  const cache = useQueryClient();
  const profiles = useBoardProfiles();
  const patch = usePatchNode({networkMode:"always", retry:false});
  const saving = useRef(false);
  const [addingSystem, chooseNewSystem] = useState(false);
  const [picking, setPicking] = useState(false);
  const [choice, choose] = useState("");
  const [warning, warn] = useState("");
  const blockedId = useId();
  const askId = useId();
  const pickId = useId();
  const focusId = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const pendingFocus = useRef<FocusTarget | null>(null);
  const profilesList = profiles.data?.items ?? [];
  const reported = node.board_identity_source === "reported";
  const profile = node.board_identity_source !== "unknown"
    ? profilesList.find(p => p.board_profile_id === node.board_profile_id) : undefined;
  const chosen = profilesList.find(p => p.board_profile_id === choice);
  const shown = chosen ?? profile;
  const tile = shown && boardTile(shown);
  const conflict = reported && !!chosen && chosen.board_profile_id !== node.board_profile_id;
  const camera = capability === "camera";

  useEffect(() => {
    const target = pendingFocus.current;
    if (!target) return;
    const el = rootRef.current?.querySelector<HTMLElement>(`[data-focus-target="${target}"]`);
    if (el) {
      pendingFocus.current = null;
      el.focus();
    }
  });

  function openBoard(id: string) {
    onPick();
    pendingFocus.current = id ? "focus" : "pick";
    choose(id);
    setPicking(true);
    warn("");
  }
  function closeBoard(target: FocusTarget) {
    pendingFocus.current = target;
    setPicking(false);
    choose("");
    warn("");
  }
  function confirm() {
    if (conflict || !shown || saving.current) return;
    if (profile === shown) {
      closeBoard("change");
      onConfirm(node);
      return;
    }
    if (!connected || !navigator.onLine || reported) return;
    saving.current = true;
    warn("");
    const board = shown.board_profile_id;
    patch.mutate({nodeId:node.node_id, update:{
      board_profile_id:board, expected_registration_id:node.registration_id, expected_identity:identityOf(node),
    }}, {
      onSuccess: saved => {
        const latest = cache.getQueryData<NodeSnapshot>(nodeKeys.detail(node.node_id));
        if (!latest || latest.registration_id !== node.registration_id ||
            (boardKey(latest) !== boardKey(node) && boardKey(latest) !== boardKey(saved)) ||
            saved.node_id !== node.node_id || saved.registration_id !== node.registration_id ||
            saved.board_profile_id !== board || saved.board_identity_source !== "manual") {
          warn("The board or registration changed. Check the current node.");
          return;
        }
        cache.setQueryData(nodeKeys.detail(node.node_id), saved);
        closeBoard("change");
        onConfirm(saved);
      },
      onError: () => warn("Board change not confirmed. Check the current board before trying again."),
      onSettled: () => { saving.current = false; },
    });
  }

  const missing = [
    ...(!profile ? ["confirm which board this is"] : !confirmed ? ["check the board shown matches yours"]
      : !capability ? ["check this board’s setup support"] : []),
    ...(!data.name.trim() ? ["give the node a name"] : []),
    ...(!data.gardenId ? ["choose or create a Garden"] : []),
    ...(picking ? ["finish choosing the board, or cancel the change"] : []),
    ...(addingSystem ? ["create the system, or choose where the node goes"] : []),
  ];
  const confirmedShown = confirmed && !chosen;
  const status = chosen ? "Your choice · not confirmed yet" : reported ? "Reported by your node"
    : profile ? "Chosen earlier on your hub" : "Not reported by your node";
  return (
    <div ref={rootRef} className="fe-workspace fe-wizard fe-meet">
      <div className="fe-meet__intro">
        <Steps current="identify" cameraPath={camera}/>
        <Title lead="Give it a name and a place to grow.">Meet your node.</Title>
      </div>
      <NodeAnchor
        art={tile?.art ?? "node_generic"}
        artwork={<BoardIllustration node={shown && {board_profile_id:shown.board_profile_id, board_identity_source:"manual"}} large/>}
        name={data.name.trim() || "Your new node"}
        board={tile?.label ?? "Board unknown"}
        nodeId={node.node_id}
        status={confirmedShown
          ? <span className="fe-verified fe-idstatus" data-identity="confirmed"><CircleCheck aria-hidden/> Board confirmed</span>
          : <span className="fe-nodeanchor__pending fe-idstatus" data-identity={chosen ? "chosen" : node.board_identity_source}>{status}</span>}
        action={profile && !picking && confirmed
          ? <button type="button" className="fe-textbutton fe-nodeanchor__edit" data-focus-target="change" onClick={() => openBoard("")}>Change board</button> : undefined}
        details={<div className="fe-iddetails">
          {tile && <div className="fe-help__body" data-identify>
            <p className="fe-help__title">How to check your board</p>
            <BoardIdentifyList board={tile}/>
          </div>}
          <dl className="fe-dl">
            <dt>Node ID</dt><dd className="fe-mono">{node.node_id}</dd>
            <dt>Board</dt><dd>{reported ? "Reported by the node’s firmware" : profile ? "Confirmed by a person" : "Not reported"}</dd>
            <dt>First seen</dt><dd>{node.discovered_at}</dd>
            <dt>Last seen</dt><dd>{node.last_seen_at ?? "Unknown"}</dd>
            <dt>Firmware</dt><dd>{node.fw_version ?? "Unknown"}</dd>
            <dt>Registration</dt><dd>{node.registration_id}</dd>
            <dt>Installation</dt><dd>No verified link to an installation during this setup.</dd>
            <dt>Your confirmation</dt><dd>{confirmed ? "Confirmed by you" : "Not confirmed yet"}</dd>
          </dl>
        </div>}
      >
        {profile && !picking && <div className="fe-boardask" data-open={!confirmed} inert={confirmed}>
          <div className="fe-boardask__inner">
            <div className="fe-boardask__body">
              <h2 id={askId} className="fe-boardask__q">Does this match your board?</h2>
              <div className="fe-boardask__actions" role="group" aria-labelledby={askId}>
                <Button variant="secondary" className="fe-boardask__yes" icon={<Check aria-hidden/>} onClick={confirm}>Yes, it matches</Button>
                <Button variant="secondary" data-focus-target="ask" onClick={() => openBoard("")}>Different board</Button>
              </div>
            </div>
          </div>
        </div>}
        {profiles.isError && <Button variant="secondary" onClick={() => void profiles.refetch()}>Reload available boards</Button>}
        {!profiles.isLoading && (!profile || picking) && !chosen && (
          <section className="fe-boardpick" aria-labelledby={pickId}>
            <h2 id={pickId} tabIndex={-1} data-focus-target="pick" className="fe-boardask__q">{profile ? "Which board is it?" : "Which board is this node?"}</h2>
            {!profile && <p className="ngds-helper">Check the model printed on your board. Never guess.</p>}
            <BoardCatalog profiles={profilesList} onOpen={openBoard}/>
            <p className="ngds-helper">Illustrations are simplified and only help you recognise a board family. Guided wiring depends on the exact model.</p>
            {profile && <button type="button" className="fe-textbutton fe-boardpick__cancel" onClick={() => closeBoard(confirmed ? "change" : "ask")}>Cancel</button>}
          </section>
        )}
        {chosen && tile && (
          <section className="fe-boardpick fe-boardpick--focus" data-board={tile.id} aria-labelledby={focusId}>
            <h2 id={focusId} tabIndex={-1} data-focus-target="focus" className="fe-boardask__q">Does this match your board?</h2>
            <BoardCues board={tile}/>
            <BoardHelp board={tile}/>
            {conflict && <p role="alert">This conflicts with the board reported by the node. Return to Find your node and check its ID and installed firmware.</p>}
            {!connected && <p role="status">Board choice not sent. Reconnect to confirm.</p>}
            {warning && <p role="alert">{warning}</p>}
            <div className="fe-boardask__actions" role="group" aria-labelledby={focusId}>
              <Button variant="secondary" className="fe-boardask__yes" icon={<Check aria-hidden/>}
                disabled={patch.isPending || conflict || !connected} onClick={confirm}>Yes, it matches</Button>
              <Button variant="secondary" disabled={patch.isPending} onClick={() => openBoard("")}>Different board</Button>
            </div>
            {profile && <button type="button" className="fe-textbutton fe-boardpick__cancel" disabled={patch.isPending} onClick={() => closeBoard(confirmed ? "change" : "ask")}>Cancel</button>}
          </section>
        )}
      </NodeAnchor>
      <TextField label="Name" value={data.name} maxLength={100} onChange={e => onUpdate({name:e.target.value})}/>
      <AssignStep {...{data, gardens, onUpdate, addingSystem, chooseNewSystem, connected}}/>
      <div className="fe-wizard__next fe-wizard__next--block">
        <Button variant="primary" block disabled={missing.length > 0} aria-describedby={missing.length ? blockedId : undefined} onClick={onNext}>
          {camera ? "Set up the camera" : "Choose what to measure"}
        </Button>
        {missing.length > 0 && <p id={blockedId} className="fe-blocked">To continue: {missing.join(" · ")}.</p>}
        {camera && missing.length === 0 && <p className="ngds-helper">This board takes photos for your Garden; sensors aren't planned on it.</p>}
      </div>
    </div>
  );
}
