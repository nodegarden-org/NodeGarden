import { confirmRemoval } from "./removalRequests";
import { useState, useSyncExternalStore } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { Button } from "../../design-system/primitives/Button";
import { buttonClass } from "../../design-system/primitives/buttonClass";
import { ConfirmDialog } from "../../design-system/primitives/Dialog";
import type { NodeSnapshot, ActionAvailability } from "../../api/nodeDetail";
import { ApiClientError } from "../../api/client";
import { getNode, deleteNode } from "../../api/nodes";
import { nodeDetailKeys } from "../../hooks/nodeDetailKeys";
import { removeNodeDetailQueries } from "../../providers/nodeDetailInvalidation";
import { WS_EVENT_MAP } from "../../providers/wsEventMap";
import { firmwareKeys } from "../../hooks/useFirmware";

type Phase = "pending" | "checking" | "storage" | "restored" | "recovery" | "media-busy" | "refused" | "retained" | "changed" | "unknown" | "removed";
// Keep in-flight and uncertain removals across navigation within this tab.
// A later registration of the same hardware has an independent identity.
const operations = new Map<string, Phase>();
const listeners = new Set<() => void>();
function subscribe(callback: () => void) {
  listeners.add(callback);
  return () => { listeners.delete(callback); };
}
const busy = (phase?: Phase) => phase === "pending" || phase === "checking" || phase === "unknown";

export function RemoveRegistration({node, action, menuClose}: {
  node: NodeSnapshot; action: ActionAvailability | null; menuClose?: () => void;
}) {
  const [open, setOpen] = useState(!!menuClose);
  const client = useQueryClient();
  const { node_id: id, name, registration_id: registration } = node;
  const key = id + "/" + registration;
  const phase = useSyncExternalStore(subscribe, () => operations.get(key), () => undefined);
  const message = action?.availability === "immediate" && registration ? null :
    action?.reason_message || "The hub has not confirmed that this node can be removed.";
  function set(next: Phase) {
    operations.set(key,next);
    for (const notify of listeners) notify();
  }
  async function check() {
    set("checking");
    const cache = () => client.getQueryData<NodeSnapshot>(nodeDetailKeys.node(id));
    const replaced = () => !!cache() && cache()?.registration_id !== registration;
    try {
      const active = await getNode(id);
      const changed = active.registration_id !== registration || active.node_id !== id;
      set(changed ? "changed" : "retained");
      if (changed) void client.invalidateQueries({ queryKey: nodeDetailKeys.node(id) });
    } catch (e) {
      if (!(e instanceof ApiClientError && e.status === 404)) { set("unknown"); return; }
      if (replaced()) { set("changed"); return; }
      set("removed");
      const rule = WS_EVENT_MAP.node_removed({node_id:id,garden_id:node.garden_id});
      for (const queryKey of [...rule.queryKeys,firmwareKeys.all]) void client.invalidateQueries({queryKey});
      removeNodeDetailQueries(client,id);
      confirmRemoval(id, registration);
    }
  }
  async function remove() {
    if (message || busy(operations.get(key))) return;
    set("pending");
    setOpen(false);
    try {
      await deleteNode(id,registration);
      await check();
    } catch (e) {
      if (e instanceof ApiClientError && e.code === "storage_failed") {
        const state = e.detail?.media_state;
        set(state === "media_removal_cancelled" ? "restored" : state === "media_restore_pending" ? "recovery" : "storage");
      } else if (e instanceof ApiClientError && e.code === "media_busy") set("media-busy");
      else if (e instanceof ApiClientError && e.status === 409 && e.code === "registration_changed") { set("changed"); void client.invalidateQueries({queryKey:nodeDetailKeys.node(id)}); }
      else if (e instanceof ApiClientError && e.status && e.status < 500 && e.status !== 404) set("refused");
      else set("unknown");
    } finally {
      void client.invalidateQueries({ queryKey: ["media-removals"] });
    }
  }
  const statusId = menuClose ? "menu-registration-status" : "registration-status";
  return <section className="nc-life" aria-label="Node registration">
    {!menuClose && <button type="button" className={buttonClass("destructive")} aria-disabled={!!message || busy(phase)}
      aria-describedby={statusId} onClick={() => { if (!message && !busy(phase)) setOpen(true); }}>
      <Trash2 aria-hidden="true"/><span>Remove from Hub</span>
    </button>}
    <div id={statusId} role="status">
      {message && <p>{message}</p>}
      {phase === "pending" && <p>Removing {name} from the hub…</p>}
      {phase === "checking" && <p>Checking the registration…</p>}
      {phase === "unknown" && <p>Removal outcome unknown. Check the registration before trying again.</p>}
      {phase === "media-busy" && <p>Camera media is busy. Wait for current work to finish and check its status before trying again.</p>}
      {phase === "restored" && <p>Removal stopped before any camera files were permanently deleted. Check storage and save the media you need before trying again.</p>}
      {phase === "recovery" && <p>Some camera files still need recovery. Keep storage connected and contact support. Do not retry removal.</p>}
      {phase === "storage" && <p>Storage failed. Some camera files may already be permanently deleted. Check the registration and contact support before trying again.</p>}
      {phase === "refused" && <p>The hub refused removal. The registration remains active.</p>}
      {phase === "retained" && <p>The hub confirmed this registration is still active. Check stored media before trying again.</p>}
      {phase === "changed" && <p>Registration changed. Review the current node in Hardware.</p>}
    </div>
    {phase === "unknown" && <Button onClick={()=>{if(operations.get(key)==="unknown") void check();}}>Check registration</Button>}
    {menuClose && !open && !busy(phase) && <Button onClick={menuClose}>Close</Button>}
    {open && <ConfirmDialog title={`Remove ${name} from Hub?`} destructive confirmLabel="Remove from Hub"
      description="All stored camera snapshots and timelapses will be permanently deleted, including media from previous reinstallations."
      error={message} onCancel={()=>{setOpen(false);menuClose?.();}} onConfirm={()=>void remove()}>
      <strong className="nc-life__warning">Deleted camera media cannot be restored.</strong>
      <p>Save the pictures and videos you need first. Once the registration ends, cleanup continues even if the Hub restarts.</p>
      <p>The hub ends the active registration, cancels active commands, ends sessions and invalidates pending calibrations. Other grow history follows its normal retention.</p>
      <p>The device stays as it is. It won’t be reset or reflashed. Automatic rediscovery is not guaranteed.</p>
    </ConfirmDialog>}
  </section>;
}
