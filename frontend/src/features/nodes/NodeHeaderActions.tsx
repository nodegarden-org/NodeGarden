import { useDraftGuard } from "../../hooks/useDraftGuard";
import { RemoveRegistration } from "./RemoveRegistration";
import { gardenLabel, identityOf } from "./configurationModel";
import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRightLeft, Check, Info, LocateFixed, MapPin, MoreHorizontal, Pencil, Trash2, Usb, X } from "lucide-react";
import type { GardenListItem, CommandAcceptedResponse } from "../../api/types";
import type { ActionAvailability, NodeActionAvailabilityMap, NodeSnapshot } from "../../api/nodeDetail";
import { useFindNode, usePatchNode } from "../../hooks/useNodes";
import { nextTrapTarget } from "../alerts/dialogFocusModel";
import { actionWillQueue, isActionActivatable } from "./nodeDetailModel";
import "./NodeHeaderActions.css";

type NodeHeaderActionsProps = {
  node: NodeSnapshot;
  gardens: GardenListItem[];
  actions: NodeActionAvailabilityMap | null;
  onRename: () => void;
  onFindAccepted: (command: CommandAcceptedResponse) => void;
  onFindError: () => void;
};

type DialogName = "move" | "remove" | null;
const FOCUSABLE_SELECTOR = "button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex='-1'])";

export function NodeHeaderActions({ node, gardens, actions, onRename, onFindAccepted, onFindError }: NodeHeaderActionsProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [dialog, setDialog] = useState<DialogName>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const navigate = useNavigate();
  const patchNode = usePatchNode();
  const findNode = useFindNode();

  useMenuKeyboard(menuOpen, setMenuOpen, menuRef, triggerRef);
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 4000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  function availability(key: keyof NodeActionAvailabilityMap): ActionAvailability | null {
    return actions?.[key] ?? null;
  }

  return (
    <div className="nha-root">
      <div className="nha-menu-wrap">
        <button ref={triggerRef} className={`nha-menu-trigger ${menuOpen ? "nha-menu-trigger--open" : ""}`} type="button" onClick={() => setMenuOpen((open) => !open)} aria-haspopup="menu" aria-expanded={menuOpen} aria-label="Node identity actions" title="Node identity actions"><MoreHorizontal size={19} aria-hidden="true" /></button>
        {menuOpen && (
          <div className="nha-menu" ref={menuRef} role="menu" aria-label="Node identity actions">
            <AvailabilityMenuItem icon={<Pencil size={15} />} label="Rename" action={availability("rename_node")} onActivate={() => { setMenuOpen(false); setError(null); onRename(); }} />
            <AvailabilityMenuItem icon={<ArrowRightLeft size={15} />} label="Move" action={gardens.length === 0 ? null : availability("move_node")} unavailableReason={gardens.length === 0 ? "No garden destination is available." : undefined} onActivate={() => { setMenuOpen(false); setDialog("move"); setError(null); }} />
            <AvailabilityMenuItem
              icon={<LocateFixed size={15} />}
              label={findNode.isPending ? "Sending…" : availability("find") && actionWillQueue(availability("find")!) ? "Find — queue until contact" : "Find — blink its LED"}
              action={availability("find")}
              busy={findNode.isPending}
              onActivate={() => {
                setMenuOpen(false);
                setError(null);
                findNode.mutate(node.node_id, { onSuccess: onFindAccepted, onError: onFindError });
              }}
            />
            <div className="nha-menu-separator" />
            {/* Repairing a Node is a USB job, so this hands off to the flash
                page carrying this node's identity — same flow as a first
                install, with the reinstall contract shown before the erase.
                Deliberately not gated on the backend availability map: a Node
                that is offline or out of sync is exactly the one someone
                needs to reflash. */}
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                setError(null);
                navigate(`/firmware?reinstall_node=${encodeURIComponent(node.node_id)}`);
              }}
            >
              <Usb size={15} aria-hidden="true" />
              <span>
                <strong>Reinstall firmware</strong>
                <small>Needs a USB cable to this Node.</small>
              </span>
            </button>
            <AvailabilityMenuItem icon={<Trash2 size={15} />} label="Remove from Hub" action={availability("remove_from_hub")} danger onActivate={() => { setMenuOpen(false); setDialog("remove"); setError(null); }} />
          </div>
        )}
      </div>

      {toast && <div className="nha-toast" role="status"><Check size={15} aria-hidden="true" /> {toast}</div>}
      {error && dialog !== "move" && <div className="nha-error" role="alert">{error}</div>}

      {dialog === "move" && <MoveDialog node={node} gardens={gardens} saving={patchNode.isPending} error={error} returnFocusRef={triggerRef} onClose={() => { setDialog(null); setError(null); }} onMove={(gardenId, systemId, original) => {
        const garden = gardens.find((item) => item.garden_id === gardenId);
        if (!garden) return;
        const system = garden.systems.find((item) => item.system_id === systemId);
        setError(null);
        patchNode.mutate({ nodeId: node.node_id, update: { expected_registration_id: node.registration_id, expected_identity: identityOf(original), garden_id: gardenId, system_id: systemId } }, {
          onSuccess: () => { setDialog(null); setToast(`Moved to ${garden.name}${system ? ` · ${system.name}` : ""}`); },
          onError: () => setError("Could not move the node. Please check its assignment and try again."),
        });
      }} />}

      {dialog === "remove" && <RemoveRegistration key={node.registration_id} node={node} action={availability("remove_from_hub")} menuClose={()=>setDialog(null)}/>}
    </div>
  );
}

function AvailabilityMenuItem({ icon, label, action, onActivate, danger = false, busy = false, unavailableReason }: {
  icon: ReactNode;
  label: string;
  action: ActionAvailability | null;
  onActivate: () => void;
  danger?: boolean;
  busy?: boolean;
  unavailableReason?: string;
}) {
  const reasonId = useId();
  const available = !busy && Boolean(action && isActionActivatable(action));
  const reason = unavailableReason ?? action?.reason_message ?? (!action ? "Action availability is unavailable." : action.availability === "read_only" ? "This action is read-only." : null);
  return (
    <button
      className={danger ? "nha-danger" : undefined}
      type="button"
      role="menuitem"
      aria-disabled={!available}
      aria-describedby={reason ? reasonId : undefined}
      onClick={(event) => { if (!available) { event.preventDefault(); return; } onActivate(); }}
    >
      {icon}<span><strong>{label}</strong>{action?.availability === "queued_until_contact" && <small>Will be delivered when the node checks in.</small>}{reason && <small id={reasonId}>{reason}</small>}</span>
    </button>
  );
}

function MoveDialog({ node, gardens, saving, error, onClose, onMove, returnFocusRef }: {
  node: NodeSnapshot;
  gardens: GardenListItem[];
  saving: boolean;
  error: string | null;
  onClose: () => void;
  onMove: (gardenId: string, systemId: string | null, original: NodeSnapshot) => void;
  returnFocusRef: RefObject<HTMLElement | null>;
}) {
  const [original] = useState(node);
  const originalGardenId = original.garden_id ?? gardens[0]?.garden_id ?? "";
  const [gardenId, setGardenId] = useState(originalGardenId);
  const [systemId, setSystemId] = useState<string | null>(node.system_id);
  const dialogRef = useRef<HTMLDivElement>(null);
  useDialogFocus(dialogRef, onClose, returnFocusRef);
  useDraftGuard(gardenId !== original.garden_id || systemId !== original.system_id);
  const targetGarden = gardens.find((garden) => garden.garden_id === gardenId);
  if (!targetGarden) return <div role="alert">The destination is no longer available. <button onClick={onClose}>Close</button></div>;
  const currentGarden = gardens.find((garden) => garden.garden_id === node.garden_id);
  const currentSystem = currentGarden?.systems.find((system) => system.system_id === node.system_id);
  const targetSystem = targetGarden.systems.find((system) => system.system_id === systemId);
  const gardenChanged = gardenId !== node.garden_id;
  const unchanged = gardenId === node.garden_id && systemId === node.system_id;
  function selectGarden(nextGardenId: string) { setGardenId(nextGardenId); setSystemId(nextGardenId === node.garden_id ? node.system_id : null); }
  return (
    <div className="nha-scrim" onMouseDown={onClose}>
      <div className="nha-dialog" ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="nha-move-title" onMouseDown={(event) => event.stopPropagation()}>
        <header className="nha-dialog-head"><div><h2 id="nha-move-title">Move {node.name}</h2><p>Currently in {currentGarden?.name ?? node.garden_name ?? "an unavailable garden context"}{currentSystem || node.system_name ? ` · ${currentSystem?.name ?? node.system_name}` : ""}</p></div><button className="nha-icon-button" type="button" onClick={onClose} aria-label="Close move dialog"><X size={17} /></button></header>
        <div className="nha-dialog-body">
          <label className="nha-field"><span>Garden</span><select value={gardenId} onChange={(event) => selectGarden(event.target.value)}>{gardens.map((garden) => <option key={garden.garden_id} value={garden.garden_id}>{gardenLabel({id:garden.garden_id,name:garden.name},gardens.map(g=>({id:g.garden_id,name:g.name})))}</option>)}</select><small>A node always belongs to a garden.</small></label>
          <div className="nha-field"><span>System <em>optional</em></span>{targetGarden.systems.length > 0 ? <select value={systemId ?? ""} onChange={(event) => setSystemId(event.target.value || null)} aria-label="System"><option value="">Garden-wide — no system</option>{targetGarden.systems.map((system) => <option key={system.system_id} value={system.system_id}>{gardenLabel({id:system.system_id,name:system.name},targetGarden.systems.map(s=>({id:s.system_id,name:s.name})))}</option>)}</select> : <div className="nha-info"><Info size={15} /> {targetGarden.name} has no systems. The node will be garden-wide.</div>}</div>
          {gardenChanged && <div className="nha-consequence"><ArrowRightLeft size={16} /><span>Leaving {currentGarden?.name ?? node.garden_name} {currentSystem || node.system_name ? <>drops its <strong>{currentSystem?.name ?? node.system_name}</strong> assignment. </> : null}It will {targetSystem ? <>join <strong>{targetSystem.name}</strong></> : "be garden-wide"} in {targetGarden.name}.</span></div>}
          <div className="nha-note"><MapPin size={15} /> This is an immediate hub-side change. The node keeps running and its history moves with it.</div>
          {error && <div className="nha-error" role="alert">{error}</div>}
        </div>
        <footer className="nha-dialog-foot"><button className="ng-btn ng-btn--ghost" type="button" onClick={onClose}>Cancel</button><button className="ng-btn ng-btn--primary" type="button" disabled={unchanged || saving || (!!systemId && !targetSystem)} onClick={() => onMove(gardenId, systemId, original)}>{saving ? "Moving…" : unchanged ? "No change" : gardenChanged ? `Move to ${targetGarden.name}` : "Update system"}</button></footer>
      </div>
    </div>
  );
}

function useMenuKeyboard(open: boolean, setOpen: (open: boolean) => void, menuRef: RefObject<HTMLElement | null>, triggerRef: RefObject<HTMLButtonElement | null>) {
  useEffect(() => {
    if (!open) return;
    const menu = menuRef.current;
    menu?.querySelector<HTMLButtonElement>("button")?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") { event.preventDefault(); setOpen(false); triggerRef.current?.focus(); return; }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const items = [...(menu?.querySelectorAll<HTMLButtonElement>("button") ?? [])];
      if (items.length === 0) return;
      event.preventDefault();
      const current = items.indexOf(document.activeElement as HTMLButtonElement);
      const direction = event.key === "ArrowDown" ? 1 : -1;
      items[(current + direction + items.length) % items.length].focus();
    }
    function onPointer(event: MouseEvent) { const target = event.target as Node; if (!menu?.contains(target) && !triggerRef.current?.contains(target)) setOpen(false); }
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onPointer);
    return () => { document.removeEventListener("keydown", onKeyDown); document.removeEventListener("mousedown", onPointer); };
  }, [menuRef, open, setOpen, triggerRef]);
}

function useDialogFocus(dialogRef: RefObject<HTMLElement | null>, onClose: () => void, returnFocusRef: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const dialog = dialogRef.current;
    const returnFocusTarget = returnFocusRef.current;
    dialog?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR)?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") { event.preventDefault(); onClose(); return; }
      if (event.key !== "Tab" || !dialog) return;
      const focusable = [...dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)];
      const target = nextTrapTarget(focusable.length, focusable.indexOf(document.activeElement as HTMLElement), event.shiftKey);
      if (target !== null) { event.preventDefault(); focusable[target]?.focus(); }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => { document.removeEventListener("keydown", onKeyDown); returnFocusTarget?.focus(); };
  }, [dialogRef, onClose, returnFocusRef]);
}
